"""The runner against a real database: Oracle Free, started by test.sh.

Skipped without DB_DSN, ADMIN_USER and ADMIN_PASSWORD. The database must be a
throwaway one: each test drops its schemas and the admin user's history table.
"""

import os
import secrets
import string
import subprocess
import sys
from pathlib import Path

import oracledb
import pytest

import migrate

pytestmark = pytest.mark.skipif(not os.environ.get("DB_DSN"), reason="needs a database (test.sh starts one)")

RUNNER = Path(migrate.__file__)
SCHEMAS = ("svc_t1", "svc_t2")


def admin():
    return oracledb.connect(user=os.environ["ADMIN_USER"], password=os.environ["ADMIN_PASSWORD"],
                            dsn=os.environ["DB_DSN"])


class Env(dict):
    """The environment, with a repr that hides it: pytest prints fixtures on failure."""

    def __repr__(self):
        return "<environment, passwords hidden>"


@pytest.fixture
def env():
    """A clean database and an environment with every password the tests use."""
    with admin() as conn:
        cur = conn.cursor()
        for s in (*SCHEMAS, "db_backup"):
            cur.execute(f"drop user if exists {s} cascade")
        cur.execute("drop table if exists schema_migrations purge")
    return Env({**os.environ, "MIG_DATA_TS": os.environ.get("DATA_TS", "USERS"),
                **{f"MIG_{s.upper()}_PASSWORD": "Pw1" + secrets.token_hex(10) for s in SCHEMAS}})


ADMIN_FILES = {
    "_admin/001_svc_t1.sql": 'create user svc_t1 identified by "{{SVC_T1_PASSWORD}}"\n'
                             "  default tablespace {{DATA_TS}} quota unlimited on {{DATA_TS}};\n",
    # ADR 0002's owner grants, plus CREATE PROCEDURE for the PL/SQL tests.
    "_admin/002_svc_t1_grants.sql": "grant create session, create table, create sequence, create view,"
                                    " create procedure to svc_t1;\n",
}


def tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return root


def run(root: Path, env: dict, *args: str) -> subprocess.CompletedProcess:
    cmd = [sys.executable, str(RUNNER), *(args or ("apply",)), str(root)]
    return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=300)


def tables(owner: str) -> set[str]:
    with admin() as conn:
        cur = conn.cursor()
        cur.execute("select table_name from all_tables where owner = :o", o=owner.upper())
        return {r[0] for r in cur.fetchall()} - {"SCHEMA_MIGRATIONS"}


def history(owner: str) -> list[str]:
    with admin() as conn:
        cur = conn.cursor()
        cur.execute(f"select filename from {owner}.schema_migrations order by filename")
        return [r[0] for r in cur.fetchall()]


def test_applies_admin_then_schemas_and_a_rerun_skips_everything(tmp_path, env):
    root = tree(tmp_path, {**ADMIN_FILES,
                           "svc_t1/001_items.sql": "create table items (id number generated always as identity"
                                                   " primary key, note varchar2(200));\n",
                           "svc_t1/002_seed.sql": "insert into items (note) values ('seeded')"})
    first = run(root, env)
    assert first.returncode == 0, first.stderr
    assert "applied svc_t1/002_seed.sql" in first.stdout
    assert tables("svc_t1") == {"ITEMS"}
    assert history("svc_t1") == ["001_items.sql", "002_seed.sql"]
    with admin() as conn:  # the DML file was committed with its record
        cur = conn.cursor()
        cur.execute("select count(*) from svc_t1.items")
        assert cur.fetchone()[0] == 1
    again = run(root, env)
    assert again.returncode == 0, again.stderr
    assert again.stdout.strip() == "nothing to apply"


def test_admin_only_applies_the_admin_folder_alone(tmp_path, env):  # ADR 0009, #52
    root = tree(tmp_path, {**ADMIN_FILES, "svc_t1/001_items.sql": "create table items (x number)",
                           "svc_t2/001_other.sql": "create table other (x number)"})
    # A schema folder's owner password isn't needed: only the admin folder runs.
    no_t2 = Env({k: v for k, v in env.items() if k != "MIG_SVC_T2_PASSWORD"})
    first = run(root, no_t2, "apply", "--admin-only")
    assert first.returncode == 0, first.stderr
    assert "applied _admin/002_svc_t1_grants.sql" in first.stdout
    assert "svc_t1/" not in first.stdout and "svc_t2/" not in first.stdout
    assert history(os.environ["ADMIN_USER"]) == ["001_svc_t1.sql", "002_svc_t1_grants.sql"]
    assert tables("svc_t1") == set()
    # The admin folder is recorded, so a full run takes up after it.
    plan = run(root, env, "plan")
    assert plan.stdout.split("\n")[:2] == ["pending svc_t1/001_items.sql", "pending svc_t2/001_other.sql"]


def test_admin_only_goes_with_plan_or_apply(tmp_path, env):
    result = run(tree(tmp_path, ADMIN_FILES), env, "ahead", "--admin-only")
    assert result.returncode == 2
    assert "--admin-only goes with plan or apply" in result.stderr


def test_plan_lists_pending_files_and_applies_nothing(tmp_path, env):
    root = tree(tmp_path, {**ADMIN_FILES, "svc_t1/001_items.sql": "create table items (x number)"})
    result = run(root, env, "plan")
    assert result.returncode == 0, result.stderr
    assert result.stdout.split("\n")[:3] == ["pending _admin/001_svc_t1.sql", "pending _admin/002_svc_t1_grants.sql",
                                              "pending svc_t1/001_items.sql"]
    with admin() as conn:
        cur = conn.cursor()
        cur.execute("select count(*) from all_users where username = 'SVC_T1'")
        assert cur.fetchone()[0] == 0


def applied_once(tmp_path, env, extra=None) -> Path:
    root = tree(tmp_path, {**ADMIN_FILES, "svc_t1/001_a.sql": "create table a (x number)",
                           "svc_t1/003_c.sql": "create table c (x number)", **(extra or {})})
    assert run(root, env).returncode == 0
    return root


def test_a_changed_applied_file_is_refused_before_anything_runs(tmp_path, env):
    root = applied_once(tmp_path, env)
    tree(root, {"svc_t1/001_a.sql": "create table a (x number, y number)", "svc_t1/004_d.sql": "create table d (x number)"})
    result = run(root, env)
    assert result.returncode == 1
    assert "svc_t1/001_a.sql: changed since it was applied" in result.stderr
    assert tables("svc_t1") == {"A", "C"}  # 004 wasn't applied either


def test_a_file_sorting_before_the_newest_applied_is_refused(tmp_path, env):  # 15
    root = applied_once(tmp_path, env)
    tree(root, {"svc_t1/002_b.sql": "create table b (x number)"})
    result = run(root, env)
    assert result.returncode == 1
    assert "svc_t1/002_b.sql: sorts before 003_c.sql" in result.stderr


def test_a_recorded_file_missing_from_disk_is_refused(tmp_path, env):  # 19
    root = applied_once(tmp_path, env)
    (root / "svc_t1/001_a.sql").unlink()
    result = run(root, env)
    assert result.returncode == 1
    assert "svc_t1/001_a.sql: applied, but missing from disk" in result.stderr


def test_a_missing_variable_is_refused_before_anything_runs(tmp_path, env):
    root = tree(tmp_path, {**ADMIN_FILES, "svc_t1/001_a.sql": "create table a (x varchar2({{WIDTH}}))"})
    result = run(root, env)
    assert result.returncode == 1
    assert "svc_t1/001_a.sql: set MIG_WIDTH" in result.stderr
    with admin() as conn:  # not even the admin folder ran
        cur = conn.cursor()
        cur.execute("select count(*) from all_users where username = 'SVC_T1'")
        assert cur.fetchone()[0] == 0


def test_a_file_with_two_statements_fails_with_nothing_applied(tmp_path, env):  # 14
    root = tree(tmp_path, {**ADMIN_FILES, "svc_t1/001_a.sql": "create table a (x number)",
                           "svc_t1/002_two.sql": "create table b (x number);\ncreate table c (x number);\n",
                           "svc_t1/003_d.sql": "create table d (x number)"})
    result = run(root, env)
    assert result.returncode == 1
    assert "svc_t1/002_two.sql: ORA-03405" in result.stderr
    assert tables("svc_t1") == {"A"}
    assert history("svc_t1") == ["001_a.sql"]


def test_semicolons_plsql_and_procedures_run_as_written(tmp_path, env):
    root = tree(tmp_path, {**ADMIN_FILES,
                           "svc_t1/001_a.sql": "-- a comment;\ncreate table a (x number);\n",
                           "svc_t1/002_p.sql": "create or replace procedure p as\nbegin\n  null;\nend;\n",
                           "svc_t1/003_b.sql": "begin\n  execute immediate 'create table b (x number)';\nend;\n"})
    result = run(root, env, "apply", "--count-ddl")
    assert result.returncode == 0, result.stderr
    assert tables("svc_t1") == {"A", "B"}


def test_count_ddl_fails_a_block_with_two_ddl_and_removes_its_triggers(tmp_path, env):  # 14
    root = tree(tmp_path, {**ADMIN_FILES,
                           "svc_t1/001_pk.sql": "create table a (id number primary key, y number unique)",
                           "svc_t1/002_two.sql": "begin\n  execute immediate 'create table b (x number)';\n"
                                                 "  execute immediate 'create table c (x number)';\nend;\n"})
    result = run(root, env, "apply", "--count-ddl")
    assert result.returncode == 1
    assert "svc_t1/002_two.sql: ran 2 DDL statements" in result.stderr
    assert history("svc_t1") == ["001_pk.sql"]  # one table, its implicit indexes not counted
    with admin() as conn:
        cur = conn.cursor()
        cur.execute("select count(*) from user_triggers where trigger_name like 'MIGRATE_DDL_%'")
        assert cur.fetchone()[0] == 0
        cur.execute("select count(*) from user_tables where table_name = 'MIGRATE_DDL_LOG'")
        assert cur.fetchone()[0] == 0


def test_a_second_run_waits_then_stops_naming_the_holder(tmp_path, env):  # 17
    root = tree(tmp_path, {**ADMIN_FILES})
    with admin() as holder:
        migrate.take_lock(holder, 0)
        cur = holder.cursor()
        cur.execute("select sys_context('userenv', 'sid') from dual")
        sid = cur.fetchone()[0]
        result = run(root, env, "apply", "--lock-timeout", "2")
        assert result.returncode == 3
        assert "another run holds the lock NAMUROH_MIGRATE" in result.stderr
        assert f"sid {sid}," in result.stderr
    result = run(root, env)  # the holder's session ended, and the lock with it
    assert result.returncode == 0, result.stderr


def test_a_wrong_owner_password_is_refused_before_anything_runs(tmp_path, env):
    root = applied_once(tmp_path, env)
    tree(root, {"svc_t1/004_d.sql": "create table d (x number)"})
    result = run(root, Env({**env, "MIG_SVC_T1_PASSWORD": "Wrong1" + secrets.token_hex(6)}))
    assert result.returncode == 1
    assert "svc_t1/: can't sign in as its owner: ORA-01017" in result.stderr
    assert tables("svc_t1") == {"A", "C"}


# Passwords the migrations' quoting can and can't carry (#242), each as a
# file, as production hands them over (ADR 0013).
PRINTABLE_BUT_QUOTES = "".join(chr(c) for c in range(0x20, 0x7F) if chr(c) not in "\"'")


def vault_like() -> str:
    """30 characters as Vault's DBAAS_DEFAULT_PASSWORD gives them (#220):
    letters, digits, #, - and _, each kind at least once, in any order."""
    alphabet = string.ascii_letters + string.digits + "#-_"
    chars = list("Aa1#-_") + [secrets.choice(alphabet) for _ in range(24)]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def user_exists(name: str) -> bool:
    with admin() as conn:
        cur = conn.cursor()
        cur.execute("select count(*) from all_users where username = :u", u=name.upper())
        return cur.fetchone()[0] == 1


def admin_history_exists() -> bool:
    with admin() as conn:
        cur = conn.cursor()
        cur.execute("select count(*) from user_tables where table_name = 'SCHEMA_MIGRATIONS'")
        return cur.fetchone()[0] == 1


def with_secret(env: dict, var: str, path: Path, value: str) -> Env:
    path.write_text(value + "\n")
    return Env({**{k: v for k, v in env.items() if k != var}, f"{var}_FILE": str(path)})


@pytest.mark.parametrize("value, reason", [
    # Unchecked, this one creates svc_t1 with the password Pw1, expired: the
    # rest of its line is a comment.
    ('Pw1" password expire --', 'has a "'),
    ("Pw1abc\nPw1def", "has a control character, such as a line break"),
], ids=["double-quote", "newline"])
def test_a_password_the_quoting_cant_carry_is_refused_before_any_sql(tmp_path, env, value, reason):
    root = tree(tmp_path / "m", {**ADMIN_FILES, "svc_t1/001_items.sql": "create table items (x number)"})
    secret = tmp_path / "db-svc-t1-owner"
    bad = with_secret(env, "MIG_SVC_T1_PASSWORD", secret, value)
    for command in ("plan", "apply"):
        result = run(root, bad, command)
        assert result.returncode == 1, result.stdout
        assert result.stderr.startswith(f"error: MIG_SVC_T1_PASSWORD_FILE: {secret}: {reason};")
        assert result.stdout == "" and "Pw1" not in result.stderr
    assert not user_exists("svc_t1") and not admin_history_exists()


def test_todays_passwords_and_every_character_allowed_still_work(tmp_path, env):
    """Vault's generated passwords, as production's are (#220), and one with
    every character the runner takes: each creates its user and signs in."""
    root = tree(tmp_path / "m", {**ADMIN_FILES,
                                 "_admin/003_svc_t2.sql": 'create user svc_t2 identified by "{{SVC_T2_PASSWORD}}"',
                                 "_admin/004_svc_t2_grants.sql": "grant create session to svc_t2",
                                 "svc_t1/001_items.sql": "create table items (x number)"})
    owner, every = vault_like(), PRINTABLE_BUT_QUOTES
    good = with_secret(env, "MIG_SVC_T1_PASSWORD", tmp_path / "db-svc-t1-owner", owner)
    good = with_secret(good, "MIG_SVC_T2_PASSWORD", tmp_path / "db-svc-t2-runtime", every)
    result = run(root, good)
    assert result.returncode == 0, result.stderr
    assert "applied svc_t1/001_items.sql" in result.stdout  # signed in as svc_t1, with owner
    assert tables("svc_t1") == {"ITEMS"}
    for user, password in (("svc_t1", owner), ("svc_t2", every)):
        oracledb.connect(user=user, password=password, dsn=os.environ["DB_DSN"]).close()


def keycloak_version(env: dict) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(RUNNER), "keycloak-version"], env={**env, "KEYCLOAK_SCHEMA": "svc_t1"},
                          capture_output=True, text=True, timeout=120)


def test_keycloak_version_is_none_then_the_newest_recorded(tmp_path, env):
    """The deployer's question before an owner run (ADR 0011): the version
    Keycloak's schema records, from its MIGRATION_MODEL table."""
    assert run(tree(tmp_path, ADMIN_FILES), env).returncode == 0
    got = keycloak_version(env)
    assert (got.returncode, got.stdout) == (0, "none\n"), got.stderr
    with admin() as conn:
        cur = conn.cursor()
        cur.execute("create table svc_t1.migration_model (id varchar2(36) primary key,"
                    " version varchar2(36), update_time number(19) default 0 not null)")
        got = keycloak_version(env)
        assert (got.returncode, got.stdout) == (0, "none\n"), got.stderr
        cur.executemany("insert into svc_t1.migration_model values (:1, :2, :3)",
                        [("a", "26.7.1", 1000), ("b", "26.8.2", 2000)])
        conn.commit()
    got = keycloak_version(env)
    assert (got.returncode, got.stdout) == (0, "26.8.2\n"), got.stderr


def test_keycloak_version_refuses_an_odd_schema_name(env):
    got = subprocess.run([sys.executable, str(RUNNER), "keycloak-version"], env={**env, "KEYCLOAK_SCHEMA": "x; drop"},
                         capture_output=True, text=True, timeout=60)
    assert got.returncode == migrate.EXIT_FAILED and "isn't a schema name" in got.stderr


def test_ahead_lists_what_the_database_has_and_the_tree_does_not(tmp_path, env):
    """Before a rollback (ADR 0011, #93): the migrations an older tree lacks."""
    full = tree(tmp_path / "full", {**ADMIN_FILES, "svc_t1/001_notes.sql": "create table notes (id number primary key);\n",
                                    "svc_t1/002_tags.sql": "create table tags (id number primary key);\n"})
    assert run(full, env).returncode == 0
    older = tree(tmp_path / "older", {**ADMIN_FILES, "svc_t1/001_notes.sql": "create table notes (id number primary key);\n"})
    ahead = lambda root: subprocess.run([sys.executable, str(RUNNER), "ahead", str(root)], env=env,  # noqa: E731
                                        capture_output=True, text=True, timeout=120)
    got = ahead(older)
    assert (got.returncode, got.stdout) == (0, "svc_t1/002_tags.sql\n"), got.stderr
    got = ahead(full)
    assert (got.returncode, got.stdout) == (0, ""), got.stderr
    oldest = tree(tmp_path / "oldest", {"_admin/001_svc_t1.sql": ADMIN_FILES["_admin/001_svc_t1.sql"]})
    got = ahead(oldest)
    assert got.returncode == 0 and got.stdout.splitlines() == [
        "_admin/002_svc_t1_grants.sql", "svc_t1/001_notes.sql", "svc_t1/002_tags.sql"], (got.stdout, got.stderr)


# The dump password (ADR 0009, #169): the admin folder's table, as 018, 019
# and 029 make it, and the runner storing Vault's version at every apply.
DUMP_FILES = {
    "_admin/001_db_backup.sql": "create user db_backup no authentication quota unlimited on {{DATA_TS}}",
    "_admin/002_secret.sql": "create table db_backup.backup_secret (created timestamp with time zone"
                             " default systimestamp not null, password varchar2(128) not null)",
    "_admin/003_first.sql": "insert into db_backup.backup_secret (password) values ('{{BACKUP_DUMP_PASSWORD}}')",
    "_admin/004_version.sql": "alter table db_backup.backup_secret add (version number)",
}


def dump(env: dict, password: str | None, version: str | None) -> Env:
    out = Env({k: v for k, v in env.items() if k not in (migrate.DUMP_PASSWORD, migrate.DUMP_VERSION)})
    if password is not None:
        out[migrate.DUMP_PASSWORD] = password
    if version is not None:
        out[migrate.DUMP_VERSION] = version
    return out


def stored() -> list[tuple]:
    """backup_secret's rows, newest first, as the nightly job orders them."""
    with admin() as conn:
        cur = conn.cursor()
        cur.execute("select password, version from db_backup.backup_secret"
                    " order by created desc, version desc nulls last")
        return cur.fetchall()


def test_a_fresh_database_stores_the_dump_password_with_its_version(tmp_path, env):
    root = tree(tmp_path, DUMP_FILES)
    first = run(root, dump(env, "Pw1", "1"))
    assert first.returncode == 0, first.stderr
    assert first.stdout.splitlines()[-2:] == ["stored the dump password, version 1, for the backup job",
                                              "done: 4 applied"]
    assert stored() == [("Pw1", 1), ("Pw1", None)]  # 019's first row has none
    again = run(root, dump(env, "Pw1", "1"))
    assert (again.returncode, again.stdout.strip()) == (0, "nothing to apply"), again.stderr
    assert len(stored()) == 2


def test_a_new_vault_version_is_stored_by_the_next_run_alone(tmp_path, env):
    """A rotation: a new Vault version, then a deploy, with no migration."""
    root = tree(tmp_path, DUMP_FILES)
    assert run(root, dump(env, "Pw1", "1")).returncode == 0
    plan = run(root, dump(env, "Pw2", "2"), "plan")
    assert (plan.returncode, plan.stdout.strip()) == (0, "pending the dump password, version 2"), plan.stderr
    assert stored()[0] == ("Pw1", 1)
    rotated = run(root, dump(env, "Pw2", "2"))
    assert (rotated.returncode, rotated.stdout.strip()) == (
        0, "stored the dump password, version 2, for the backup job"), rotated.stderr
    assert stored()[0] == ("Pw2", 2)
    # Version 1 promoted back in Vault: stored again, and the job follows it.
    back = run(root, dump(env, "Pw1", "1"))
    assert back.returncode == 0, back.stderr
    assert stored()[0] == ("Pw1", 1) and len(stored()) == 4


def test_admin_only_stores_it_too(tmp_path, env):  # a restore's first step
    root = tree(tmp_path, {**DUMP_FILES, "svc_t1/001_a.sql": "create table a (x number)"})
    result = run(root, dump(env, "Pw3", "3"), "apply", "--admin-only")
    assert result.returncode == 0, result.stderr
    assert stored()[0] == ("Pw3", 3)


def test_a_password_without_its_version_is_refused_before_anything_runs(tmp_path, env):
    root = tree(tmp_path, DUMP_FILES)
    result = run(root, dump(env, "Pw1", None))
    assert result.returncode == 1
    assert "set MIG_BACKUP_DUMP_VERSION, db-backup-dump's Vault version number" in result.stderr
    with admin() as conn:
        cur = conn.cursor()
        cur.execute("select count(*) from all_users where username = 'DB_BACKUP'")
        assert cur.fetchone()[0] == 0


def test_once_the_column_exists_both_are_needed(tmp_path, env):
    root = tree(tmp_path, DUMP_FILES)
    assert run(root, dump(env, "Pw1", "1")).returncode == 0
    result = run(root, dump(env, None, None))
    assert result.returncode == 1
    assert "set MIG_BACKUP_DUMP_VERSION" in result.stderr and "set MIG_BACKUP_DUMP_PASSWORD" in result.stderr
    odd = run(root, dump(env, "Pw1", "1.5"))
    assert odd.returncode == 1 and "MIG_BACKUP_DUMP_VERSION is a Vault version number, not '1.5'" in odd.stderr
    assert len(stored()) == 2
