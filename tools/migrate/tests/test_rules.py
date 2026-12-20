"""The rules that need no database."""

from pathlib import Path

import pytest

import rules


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return root


def problems(root: Path) -> list[str]:
    with pytest.raises(rules.RuleError) as e:
        rules.load(root)
    return e.value.problems


def test_load_puts_admin_first_and_files_in_order(tmp_path):
    write(tmp_path, {
        "svc_b/002_more.sql": "create table b2 (x number)",
        "svc_b/001_first.sql": "create table b1 (x number)",
        "_admin/001_users.sql": "create user svc_b identified by \"{{SVC_B_PASSWORD}}\"",
        "svc_a/001_first.sql": "create table a1 (x number)",
        "README.md": "the tree",
        "svc_a/README.md": "notes",
    })
    folders = rules.load(tmp_path)
    assert list(folders) == ["_admin", "svc_a", "svc_b"]
    assert [m.name for m in folders["svc_b"]] == ["001_first.sql", "002_more.sql"]


@pytest.mark.parametrize("name", ["1_x.sql", "001-x.sql", "001_X.sql", "001_x.SQL", "001_x.txt", "0001_x.sql"])
def test_bad_file_names_are_refused(tmp_path, name):
    write(tmp_path, {f"svc_a/{name}": "create table t (x number)"})
    assert any(name in p for p in problems(tmp_path))


@pytest.mark.parametrize("folder", ["Svc_a", "svc-a", "1svc", "_other"])
def test_bad_folder_names_are_refused(tmp_path, folder):
    write(tmp_path, {f"{folder}/001_x.sql": "create table t (x number)"})
    assert any(folder in p for p in problems(tmp_path))


def test_two_files_with_one_number_are_refused(tmp_path):
    write(tmp_path, {"svc_a/003_a.sql": "create table a (x number)", "svc_a/003_b.sql": "create table b (x number)"})
    assert any("number 003" in p for p in problems(tmp_path))


def test_sqlplus_slash_and_empty_files_are_refused(tmp_path):
    write(tmp_path, {
        "svc_a/001_block.sql": "begin\n  null;\nend;\n/\n",
        "svc_a/002_empty.sql": "-- only a comment\n\n",
    })
    found = problems(tmp_path)
    assert any("001_block.sql" in p and "'/'" in p for p in found)
    assert any("002_empty.sql" in p and "no statement" in p for p in found)


def test_every_problem_is_reported_at_once(tmp_path):
    write(tmp_path, {"svc_a/1.sql": "x", "Bad/001_x.sql": "x", "svc_b/001_x.sql": "--\n"})
    assert len(problems(tmp_path)) == 3


def test_fill_uses_mig_variables_and_names_the_missing_ones():
    m = rules.Migration("_admin", "001_u.sql", 'create user u identified by "{{U_PASSWORD}}" quota 1M on {{DATA_TS}}')
    assert rules.fill(m, {"MIG_U_PASSWORD": "pw", "MIG_DATA_TS": "USERS"}) == \
        'create user u identified by "pw" quota 1M on USERS'
    with pytest.raises(rules.RuleError) as e:
        rules.fill(m, {"MIG_DATA_TS": "USERS"})
    assert "MIG_U_PASSWORD" in e.value.problems[0]
    assert m.sha256 == rules.sha256(m.text)  # the checksum covers the unfilled text


def migrations(*names):
    return [rules.Migration("svc_a", n, f"create table t{n[:3]} (x number)") for n in names]


def test_pending_skips_applied_files():
    files = migrations("001_a.sql", "002_b.sql")
    applied = {"001_a.sql": files[0].sha256}
    assert [m.name for m in rules.pending("svc_a", files, applied)] == ["002_b.sql"]


def test_pending_refuses_a_changed_applied_file():
    files = migrations("001_a.sql")
    with pytest.raises(rules.RuleError) as e:
        rules.pending("svc_a", files, {"001_a.sql": "0" * 64})
    assert "changed since it was applied" in e.value.problems[0]


def test_pending_refuses_recorded_files_missing_from_disk():  # 19
    files = migrations("002_b.sql")
    with pytest.raises(rules.RuleError) as e:
        rules.pending("svc_a", files, {"001_a.sql": "0" * 64, "002_b.sql": files[0].sha256})
    assert e.value.problems == ["svc_a/001_a.sql: applied, but missing from disk (deleted or renamed)"]


def test_pending_refuses_a_file_sorting_before_the_newest_applied():  # 15
    files = migrations("001_a.sql", "002_b.sql", "003_c.sql")
    applied = {"001_a.sql": files[0].sha256, "003_c.sql": files[2].sha256}
    with pytest.raises(rules.RuleError) as e:
        rules.pending("svc_a", files, applied)
    assert "002_b.sql: sorts before 003_c.sql" in e.value.problems[0]


def ev(id_, phase, name, stmt=None):
    return (id_, phase, "CREATE", "TABLE", "S", name, stmt or f"create table {name}")


def test_top_level_ddl_leaves_out_nested_ddl():
    # CREATE TABLE with a primary key: the implicit index nests inside it.
    rows = [ev(1, "before", "T"), ev(2, "before", "SYS_C1", "idx"), ev(3, "after", "SYS_C1", "idx"), ev(4, "after", "T")]
    assert rules.top_level_ddl(rows) == ["create table T"]


def test_top_level_ddl_counts_each_statement_of_a_block():
    rows = [ev(1, "before", "A"), ev(2, "after", "A"), ev(3, "before", "B"), ev(4, "after", "B")]
    assert rules.top_level_ddl(rows) == ["create table A", "create table B"]


def test_top_level_ddl_drops_a_before_never_closed():
    # IF NOT EXISTS with nothing to do (or a failed DDL) fires BEFORE only.
    rows = [ev(1, "before", "OLD"), ev(2, "before", "A"), ev(3, "after", "A"), ev(4, "before", "B"), ev(5, "after", "B")]
    assert rules.top_level_ddl(rows) == ["create table A", "create table B"]


def test_secrets_from_files(tmp_path: Path):
    (tmp_path / "admin").write_text("admin-pw\n")
    (tmp_path / "owner").write_text("owner-pw")
    env = {"DB_DSN": "(description=...)", "ADMIN_PASSWORD_FILE": str(tmp_path / "admin"),
           "MIG_SVC_X_PASSWORD_FILE": str(tmp_path / "owner"), "MIG_DATA_TS": "USERS",
           "OTHER_FILE": "/not/read"}
    assert rules.with_secret_files(env) == {"DB_DSN": "(description=...)", "ADMIN_PASSWORD": "admin-pw",
                                            "MIG_SVC_X_PASSWORD": "owner-pw", "MIG_DATA_TS": "USERS",
                                            "OTHER_FILE": "/not/read"}


def test_secret_file_refusals(tmp_path: Path):
    (tmp_path / "empty").write_text("\n")
    with pytest.raises(rules.RuleError) as e:
        rules.with_secret_files({"ADMIN_PASSWORD": "x", "ADMIN_PASSWORD_FILE": str(tmp_path / "empty"),
                                 "MIG_A_PASSWORD_FILE": str(tmp_path / "empty"),
                                 "MIG_B_PASSWORD_FILE": str(tmp_path / "missing")})
    assert len(e.value.problems) == 3
    assert "both ADMIN_PASSWORD and ADMIN_PASSWORD_FILE" in e.value.problems[0]
    assert "is empty" in e.value.problems[1] and "No such file" in e.value.problems[2]


# A password the migrations' quoting can't carry is refused, named by its
# variable and file, never shown (#242).
VAULT_LIKE = "Ab3#-_" * 5  # 30 characters, as Vault's DBAAS_DEFAULT_PASSWORD gives (#220)
PRINTABLE_BUT_QUOTES = "".join(chr(c) for c in range(0x20, 0x7F) if chr(c) not in "\"'")


@pytest.mark.parametrize("value", [
    'Pw1"x', 'Pw1" password expire --', "Pw1'x", "Pw1\nPw2", "Pw1\rx", "Pw1\tx", "Pw1\0x", "Pw1\x7fx",
    "Pw1éx", "﻿Pw1x", "Pw1 x", "A" * 1025,
], ids=["dquote", "dquote-reparsed", "squote", "newline", "cr", "tab", "nul", "del",
        "e-acute", "bom", "nbsp", "1025-bytes"])
def test_a_password_the_quoting_cant_carry_is_refused(value):
    with pytest.raises(rules.RuleError) as e:
        rules.with_secret_files({"MIG_SVC_X_PASSWORD": value, "MIG_DATA_TS": "USERS"})
    [problem] = e.value.problems
    assert problem.startswith("MIG_SVC_X_PASSWORD: has ")
    assert "printable ASCII but \" and ', at most 1024 bytes" in problem
    assert value not in problem and "Pw1" not in problem and "A" * 30 not in problem


def test_a_refused_password_from_a_file_names_the_variable_and_the_file(tmp_path: Path):
    (tmp_path / "db-svc-x-owner").write_text('Pw1"x\n')
    (tmp_path / "db-svc-x-runtime").write_text("Pw1\nPw2\n")
    with pytest.raises(rules.RuleError) as e:
        rules.with_secret_files({"MIG_SVC_X_PASSWORD_FILE": str(tmp_path / "db-svc-x-owner"),
                                 "MIG_SVC_X_APP_PASSWORD_FILE": str(tmp_path / "db-svc-x-runtime")})
    assert e.value.problems == [
        f"MIG_SVC_X_PASSWORD_FILE: {tmp_path}/db-svc-x-owner: has a \"; a password the migrations take is"
        " printable ASCII but \" and ', at most 1024 bytes (deploy/README.md)",
        f"MIG_SVC_X_APP_PASSWORD_FILE: {tmp_path}/db-svc-x-runtime: has a control character, such as a"
        " line break; a password the migrations take is printable ASCII but \" and ', at most 1024 bytes"
        " (deploy/README.md)"]


def test_every_password_problem_is_reported_at_once(tmp_path: Path):
    with pytest.raises(rules.RuleError) as e:
        rules.with_secret_files({"MIG_A_PASSWORD": 'a"', "MIG_B_PASSWORD": "b\n",
                                 "MIG_BACKUP_DUMP_PASSWORD": "it's", "MIG_C_PASSWORD_FILE": str(tmp_path / "missing")})
    assert [p.split(":")[0] for p in e.value.problems] == [
        "MIG_C_PASSWORD_FILE", "MIG_A_PASSWORD", "MIG_B_PASSWORD", "MIG_BACKUP_DUMP_PASSWORD"]


@pytest.mark.parametrize("value", [VAULT_LIKE, "Pw1" + "0123456789abcdef" * 2, PRINTABLE_BUT_QUOTES, "A" * 1024,
                                   " Pw1 -- /* :1 {{X}} \\1 ", "x"],
                         ids=["vault-like", "hex", "printable-but-quotes", "1024-bytes", "sql-ish", "one"])
def test_a_password_the_quoting_carries_is_taken(tmp_path: Path, value):
    (tmp_path / "owner").write_text(value + "\n")
    env = {"MIG_SVC_X_PASSWORD_FILE": str(tmp_path / "owner"), "MIG_SVC_X_APP_PASSWORD": value}
    assert rules.with_secret_files(env) == {"MIG_SVC_X_PASSWORD": value, "MIG_SVC_X_APP_PASSWORD": value}


def test_only_the_migrations_passwords_are_checked():
    # ADMIN's password only signs in, and other settings aren't passwords.
    env = {"ADMIN_PASSWORD": 'any"thing', "MIG_DATA_TS": "it's", "OTHER_PASSWORD": "a\nb"}
    assert rules.with_secret_files(env) == env
