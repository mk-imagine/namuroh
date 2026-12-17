"""namuroh's migration runner (ADR 0003).

Applies `migrations/`: the admin folder as the admin user (SYSTEM locally, ADMIN
in the cloud), then each schema folder as that schema's owner, in name order.

  python migrate.py plan  <migrations-dir>   # check everything, list what would run
  python migrate.py apply <migrations-dir>   # check everything, then apply

With --admin-only, plan and apply take the admin folder alone: the first step
of a restore into a fresh database (ADR 0009), which makes what a dump doesn't
carry (the profiles, db_backup and ADMIN's record of the folder) before the
import brings back the schemas, each with its own record.

Every check runs before anything is applied: file names, history (changed,
missing or out-of-order files), and the variables each pending file needs.
A run holds the Oracle user lock NAMUROH_MIGRATE from start to end, so a second
run waits, then stops (#17).

Every apply also stores the dump password (ADR 0009, #169): once the admin
folder has given db_backup.backup_secret its version column, a run with
Vault's db-backup-dump as MIG_BACKUP_DUMP_PASSWORD and its version number as
MIG_BACKUP_DUMP_VERSION adds them as a row when the newest row's version
differs, after the files. So a rotation is a new Vault version, then a
deploy; and a fresh database (a restore, the drill, CI) gets the same.

Each file is sent to Oracle whole, as one statement (#14). With --count-ddl,
for CI's database only, DDL triggers count what each file ran, and a file
that ran more than one top-level DDL statement fails.

Environment:
  DB_DSN                    a full connect descriptor
  ADMIN_USER, ADMIN_PASSWORD
  MIG_<SCHEMA>_PASSWORD     each schema owner's password (svc_whoami: MIG_SVC_WHOAMI_PASSWORD)
  MIG_<NAME>                the value of each {{NAME}} placeholder
  MIG_BACKUP_DUMP_PASSWORD, MIG_BACKUP_DUMP_VERSION   the dump password and its
                            Vault version number; the second is needed with the
                            first, and both once the version column exists
  TNS_ADMIN, DB_WALLET_PASSWORD   only for mutual TLS with a wallet (ADR 0001's fallback)

Exit codes: 0 done, 1 a check or a file failed, 2 bad usage, 3 another run holds the lock.
Never prints a password: filled file text is never shown.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import oracledb

import rules

LOCK_NAME = "NAMUROH_MIGRATE"
EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_LOCKED = 0, 1, 2, 3
DDL_LOG = "MIGRATE_DDL_LOG"
DUMP_PASSWORD, DUMP_VERSION = "MIG_BACKUP_DUMP_PASSWORD", "MIG_BACKUP_DUMP_VERSION"
# The newest row, as the nightly job reads it (migrations/_admin/031).
NEWEST_DUMP_VERSION = ("select version from db_backup.backup_secret"
                       " order by created desc, version desc nulls last fetch first 1 rows only")
DDL_TRIGGERS = ("MIGRATE_DDL_BEFORE", "MIGRATE_DDL_AFTER")


class Locked(Exception):
    pass


class Failed(Exception):
    pass


@dataclass
class Folder:
    name: str
    files: list[rules.Migration]
    conn: oracledb.Connection | None = None  # None until the owner exists
    pending: list[rules.Migration] = field(default_factory=list)

    @property
    def is_admin(self) -> bool:
        return self.name == rules.ADMIN_FOLDER


def say(message: str) -> None:
    print(message, flush=True)


def connect(env: Mapping[str, str], user: str, password: str) -> oracledb.Connection:
    params = {}
    if env.get("TNS_ADMIN"):
        params = {
            "config_dir": env["TNS_ADMIN"],
            "wallet_location": env["TNS_ADMIN"],
            "wallet_password": env.get("DB_WALLET_PASSWORD"),
        }
    return oracledb.connect(user=user, password=password, dsn=env["DB_DSN"], **params)


def take_lock(admin: oracledb.Connection, timeout: int) -> None:
    """Hold NAMUROH_MIGRATE until the admin session ends; commits don't release it."""
    cur = admin.cursor()
    handle = cur.var(str)
    cur.execute("begin dbms_lock.allocate_unique(:n, :h); end;", n=LOCK_NAME, h=handle)
    result = cur.var(int)
    cur.execute(
        "begin :r := dbms_lock.request(lockhandle => :h, lockmode => dbms_lock.x_mode,"
        " timeout => :t, release_on_commit => false); end;",
        r=result, h=handle.getvalue(), t=timeout)
    code = result.getvalue()
    if code == 1:
        raise Locked(holder(admin))
    if code != 0:
        raise Failed(f"could not take the lock {LOCK_NAME}: DBMS_LOCK.REQUEST returned {code}")


HOLDER_SQL = """select s.sid, s.serial#, s.username, s.program, s.machine, s.logon_time
  from v$lock l join v$session s on s.sid = l.sid
 where l.type = 'UL'
   and l.id1 = (select lockid from sys.dbms_lock_allocated where name = '%s')""" % LOCK_NAME


def holder(admin: oracledb.Connection) -> str:
    """Who holds the lock, and how to end that session if its run is dead."""
    hint = (f"If no run is in progress, end the session holding it: "
            f"ALTER SYSTEM KILL SESSION '<sid>,<serial#>' IMMEDIATE")
    try:
        cur = admin.cursor()
        cur.execute(HOLDER_SQL)
        rows = cur.fetchall()
    except oracledb.DatabaseError as e:
        return (f"another run holds the lock {LOCK_NAME}. Its session couldn't be read "
                f"({first_line(e)}); find it with:\n{HOLDER_SQL}\n{hint}")
    sessions = "; ".join(f"sid {r[0]}, serial# {r[1]}, user {r[2]}, program {r[3]}, machine {r[4]},"
                         f" signed in {r[5]:%Y-%m-%d %H:%M:%S}" for r in rows) or "none found"
    return f"another run holds the lock {LOCK_NAME}: {sessions}. {hint}"


def first_line(e: BaseException) -> str:
    return (str(e).splitlines() or [repr(e)])[0]


def recorded(conn: oracledb.Connection) -> dict[str, str]:
    """The schema's history: file name to SHA-256. Empty if it has no table yet."""
    cur = conn.cursor()
    cur.execute("select count(*) from user_tables where table_name = 'SCHEMA_MIGRATIONS'")
    if cur.fetchone()[0] == 0:
        return {}
    cur.execute("select filename, sha256 from schema_migrations")
    return dict(cur.fetchall())


def ensure_history_table(conn: oracledb.Connection) -> None:
    cur = conn.cursor()
    cur.execute("select count(*) from user_tables where table_name = 'SCHEMA_MIGRATIONS'")
    if cur.fetchone()[0] == 0:
        cur.execute("""create table schema_migrations (
            filename   varchar2(200) primary key,
            sha256     char(64) not null,
            applied_at timestamp default systimestamp not null)""")


def user_exists(admin: oracledb.Connection, name: str) -> bool:
    cur = admin.cursor()
    cur.execute("select count(*) from all_users where username = :u", u=name.upper())
    return cur.fetchone()[0] == 1


def plan(admin: oracledb.Connection, folders: dict[str, list[rules.Migration]],
         env: Mapping[str, str], opened: list[oracledb.Connection]) -> list[Folder]:
    """Check every folder against its history and the environment, applying nothing.

    Owner connections it opens are added to `opened`, for the caller to close.
    """
    planned, problems = [], []
    for name, files in folders.items():
        f = Folder(name, files)
        if f.is_admin:
            f.conn = admin
        elif user_exists(admin, name):
            try:
                f.conn = connect(env, name, env[rules.owner_password_var(name)])
                opened.append(f.conn)
            except oracledb.DatabaseError as e:
                problems.append(f"{name}/: can't sign in as its owner: {first_line(e)}")
                planned.append(f)
                continue
        try:
            f.pending = rules.pending(name, files, recorded(f.conn) if f.conn else {})
        except rules.RuleError as e:
            problems.extend(e.problems)
        for m in f.pending:
            if missing := rules.missing_vars(m, env):
                problems.append(f"{m.path}: set {', '.join(missing)}")
        planned.append(f)
    if problems:
        raise rules.RuleError(problems)
    return planned


def install_ddl_count(admin: oracledb.Connection) -> None:
    """CI only: triggers that log every DDL event, to count what each file runs (#14)."""
    cur = admin.cursor()
    remove_ddl_count(admin)
    cur.execute(f"""create table {DDL_LOG} (
        id number generated always as identity primary key, sid number, phase varchar2(6),
        event varchar2(30), obj_type varchar2(30), obj_owner varchar2(128), obj_name varchar2(128),
        stmt varchar2(4000))""")
    for trigger, phase in zip(DDL_TRIGGERS, ("before", "after")):
        cur.execute(f"""create or replace trigger {trigger} {phase} ddl on database
            declare
              pragma autonomous_transaction;
              pieces ora_name_list_t;
              n pls_integer;
              txt varchar2(32767);
            begin
              n := ora_sql_txt(pieces);
              for i in 1 .. nvl(n, 0) loop
                txt := txt || pieces(i);
              end loop;
              insert into {DDL_LOG} (sid, phase, event, obj_type, obj_owner, obj_name, stmt)
              values (sys_context('userenv', 'sid'), '{phase}', ora_sysevent, ora_dict_obj_type,
                      ora_dict_obj_owner, ora_dict_obj_name, substr(txt, 1, 4000));
              commit;
            end;""")


def remove_ddl_count(admin: oracledb.Connection) -> None:
    cur = admin.cursor()
    for trigger in DDL_TRIGGERS:  # the triggers first: they write to the table
        cur.execute(f"drop trigger if exists {trigger}")
    cur.execute(f"drop table if exists {DDL_LOG} purge")


def last_log_id(admin: oracledb.Connection) -> int:
    cur = admin.cursor()
    cur.execute(f"select nvl(max(id), 0) from {DDL_LOG}")
    return cur.fetchone()[0]


def ddl_since(admin: oracledb.Connection, after_id: int, sid: str) -> list[str]:
    cur = admin.cursor()
    cur.execute(f"select id, phase, event, obj_type, obj_owner, obj_name, stmt from {DDL_LOG}"
                " where id > :b and sid = :s order by id", b=after_id, s=sid)
    return rules.top_level_ddl(cur.fetchall())


def apply(admin: oracledb.Connection, planned: list[Folder], env: Mapping[str, str],
          count_ddl: bool, opened: list[oracledb.Connection]) -> int:
    applied = 0
    for f in planned:
        if not f.pending:
            continue
        if f.conn is None:  # the admin folder has just created this owner
            try:
                f.conn = connect(env, f.name, env[rules.owner_password_var(f.name)])
                opened.append(f.conn)
            except oracledb.DatabaseError as e:
                raise Failed(f"{f.name}/: can't sign in as its owner: {first_line(e)}") from e
        ensure_history_table(f.conn)
        cur = f.conn.cursor()
        cur.execute("select sys_context('userenv', 'sid') from dual")
        sid = cur.fetchone()[0]
        for m in f.pending:
            before = last_log_id(admin) if count_ddl else 0
            try:
                cur.execute(rules.fill(m, env))
            except oracledb.DatabaseError as e:
                f.conn.rollback()
                raise Failed(f"{m.path}: {first_line(e)}") from e
            if count_ddl:
                ddl = ddl_since(admin, before, sid)
                if len(ddl) > 1:
                    f.conn.rollback()
                    shown = "; ".join(" ".join(s.split())[:80] for s in ddl)
                    raise Failed(f"{m.path}: ran {len(ddl)} DDL statements, and ADR 0003 allows one"
                                 f" per file, since each commits on its own: {shown}")
            cur.execute("insert into schema_migrations (filename, sha256) values (:f, :s)",
                        f=m.name, s=m.sha256)
            f.conn.commit()  # also commits a file of DML, with its record
            applied += 1
            say(f"applied {m.path}")
    return applied


def run(command: str, root: Path, env: Mapping[str, str], lock_timeout: int, count_ddl: bool,
        admin_only: bool = False) -> int:
    try:
        folders = rules.load(root)
    except rules.RuleError as e:
        return report(e.problems)
    if admin_only:
        if rules.ADMIN_FOLDER not in folders:
            return report([f"no {rules.ADMIN_FOLDER}/ folder in {root}"])
        folders = {rules.ADMIN_FOLDER: folders[rules.ADMIN_FOLDER]}
    needed = ["DB_DSN", "ADMIN_USER", "ADMIN_PASSWORD"]
    needed += [rules.owner_password_var(name) for name in folders if name != rules.ADMIN_FOLDER]
    if missing := [v for v in needed if not env.get(v)]:
        return report([f"set {', '.join(missing)}"])

    try:
        admin = connect(env, env["ADMIN_USER"], env["ADMIN_PASSWORD"])
    except oracledb.DatabaseError as e:
        return report([f"can't sign in as {env['ADMIN_USER']}: {first_line(e)}"])
    opened: list[oracledb.Connection] = []
    try:
        take_lock(admin, lock_timeout)
        planned = plan(admin, folders, env, opened)
        column = has_dump_version(admin)
        if problems := dump_password_problems(env, column):
            raise rules.RuleError(problems)
        todo = [m.path for f in planned for m in f.pending]
        if command == "plan":
            lines = [f"pending {p}" for p in todo]
            if column and newest_dump_version(admin) != int(env[DUMP_VERSION]):
                lines.append(f"pending the dump password, version {env[DUMP_VERSION]}")
            say("\n".join(lines) or "nothing to apply")
            return EXIT_OK
        applied = 0
        if todo:
            if count_ddl:
                install_ddl_count(admin)
            try:
                applied = apply(admin, planned, env, count_ddl, opened)
            finally:
                if count_ddl:
                    remove_ddl_count(admin)
        stored = store_dump_password(admin, env)
        if stored is not None:
            say(f"stored the dump password, version {stored}, for the backup job")
        if todo:
            say(f"done: {applied} applied")
        elif stored is None:
            say("nothing to apply")
        return EXIT_OK
    except Locked as e:
        print(f"error: {e}", file=sys.stderr, flush=True)
        return EXIT_LOCKED
    except rules.RuleError as e:
        return report(e.problems)
    except Failed as e:
        return report([str(e)])
    except oracledb.DatabaseError as e:
        return report([first_line(e)])
    finally:
        for conn in opened:
            conn.close()
        admin.close()  # ends the session, which releases the lock


def ahead(root: Path, env: Mapping[str, str]) -> int:
    """Prints each migration the database has recorded that this tree doesn't
    have, as `folder/file`, one a line; nothing when the schema isn't ahead.

    Before a rollback, the deployer asks the older release's runner (ADR
    0011, #93): those are the changes its older code will run against. Read
    as ADMIN, from every schema's history table, so a schema the older tree
    has no folder for counts too.
    """
    try:
        folders = rules.load(root)
    except rules.RuleError as e:
        return report(e.problems)
    if missing := [v for v in ("DB_DSN", "ADMIN_USER", "ADMIN_PASSWORD") if not env.get(v)]:
        return report([f"set {', '.join(missing)}"])
    on_disk = {m.path for files in folders.values() for m in files}
    admin_owner = env["ADMIN_USER"].upper()
    found = []
    try:
        with connect(env, env["ADMIN_USER"], env["ADMIN_PASSWORD"]) as admin, admin.cursor() as cur:
            cur.execute("select owner from all_tables where table_name = 'SCHEMA_MIGRATIONS' order by owner")
            for (owner,) in cur.fetchall():
                if not re.fullmatch(r"[A-Z][A-Z0-9_$#]{0,127}", owner):
                    continue
                folder = rules.ADMIN_FOLDER if owner == admin_owner else owner.lower()
                cur.execute(f'select filename from "{owner}".schema_migrations order by filename')
                found += [f"{folder}/{name}" for (name,) in cur.fetchall() if f"{folder}/{name}" not in on_disk]
    except oracledb.DatabaseError as e:
        return report([first_line(e)])
    # The admin folder first, as the runner applies it.
    for path in sorted(found, key=lambda p: (not p.startswith(f"{rules.ADMIN_FOLDER}/"), p)):
        print(path, flush=True)
    return EXIT_OK


def keycloak_version(env: Mapping[str, str]) -> int:
    """Prints the Keycloak version its schema records (its MIGRATION_MODEL
    table, newest row), or `none` for an empty schema. The deployer asks
    before an owner run: an upgrade waits for a backup of the schema (ADR
    0011, ADR 0004). KEYCLOAK_SCHEMA names the schema (default svc_keycloak)."""
    if missing := [v for v in ("DB_DSN", "ADMIN_USER", "ADMIN_PASSWORD") if not env.get(v)]:
        return report([f"set {', '.join(missing)}"])
    schema = env.get("KEYCLOAK_SCHEMA", "svc_keycloak")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,127}", schema):
        return report([f"KEYCLOAK_SCHEMA isn't a schema name: {schema!r}"])
    try:
        with connect(env, env["ADMIN_USER"], env["ADMIN_PASSWORD"]) as admin, admin.cursor() as cur:
            cur.execute("select count(*) from all_tables where owner = upper(:s) and table_name = 'MIGRATION_MODEL'", s=schema)
            if cur.fetchone()[0] == 0:
                print("none", flush=True)
                return EXIT_OK
            cur.execute(f"select version from {schema}.migration_model order by update_time desc, version desc "
                        "fetch first 1 rows only")
            row = cur.fetchone()
    except oracledb.DatabaseError as e:
        return report([first_line(e)])
    print(row[0] if row else "none", flush=True)
    return EXIT_OK


def has_dump_version(admin: oracledb.Connection) -> bool:
    """Whether db_backup.backup_secret has its version column yet (029)."""
    cur = admin.cursor()
    cur.execute("select count(*) from all_tab_columns where owner = 'DB_BACKUP'"
                " and table_name = 'BACKUP_SECRET' and column_name = 'VERSION'")
    return cur.fetchone()[0] == 1


def dump_password_problems(env: Mapping[str, str], column: bool) -> list[str]:
    """The dump password and its version go together; both are needed once
    the column exists. Checked before anything is applied."""
    password, version = env.get(DUMP_PASSWORD), env.get(DUMP_VERSION)
    problems = []
    if version is not None and not re.fullmatch(r"[1-9][0-9]{0,9}", version):
        problems.append(f"{DUMP_VERSION} is a Vault version number, not {version!r}")
    elif (column or password) and not version:
        problems.append(f"set {DUMP_VERSION}, db-backup-dump's Vault version number, with {DUMP_PASSWORD}")
    if column and not password:
        problems.append(f"set {DUMP_PASSWORD}: db_backup.backup_secret stores it with its version")
    return problems


def newest_dump_version(admin: oracledb.Connection) -> int | None:
    cur = admin.cursor()
    cur.execute(NEWEST_DUMP_VERSION)
    row = cur.fetchone()
    return int(row[0]) if row and row[0] is not None else None


def store_dump_password(admin: oracledb.Connection, env: Mapping[str, str]) -> int | None:
    """Adds the dump password and its version as db_backup.backup_secret's
    newest row, when the newest row's version differs (ADR 0009, #169).
    Returns the version stored, or None. A version promoted back in Vault
    differs too, so it's stored again, and the job follows it."""
    if not has_dump_version(admin):
        return None
    if problems := dump_password_problems(env, True):
        raise rules.RuleError(problems)
    version = int(env[DUMP_VERSION])
    if newest_dump_version(admin) == version:
        return None
    cur = admin.cursor()
    try:
        cur.execute("insert into db_backup.backup_secret (password, version) values (:p, :v)",
                    p=env[DUMP_PASSWORD], v=version)
    except oracledb.DatabaseError as e:
        admin.rollback()
        raise Failed(f"db_backup.backup_secret: can't store the dump password: {first_line(e)}") from e
    admin.commit()
    return version


def report(problems: list[str]) -> int:
    for p in problems:
        print(f"error: {p}", file=sys.stderr, flush=True)
    return EXIT_FAILED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply namuroh's migrations (ADR 0003).")
    parser.add_argument("command", choices=["plan", "apply", "ahead", "keycloak-version"])
    parser.add_argument("migrations", type=Path, nargs="?", help="the migrations folder (plan, apply, ahead)")
    parser.add_argument("--lock-timeout", type=int, default=30, metavar="SECONDS",
                        help="how long to wait for another run to finish (default 30)")
    parser.add_argument("--count-ddl", action="store_true",
                        help="CI's database only: fail a file that runs more than one DDL statement")
    parser.add_argument("--admin-only", action="store_true",
                        help="plan or apply the admin folder alone: the first step of a restore (ADR 0009)")
    args = parser.parse_args(argv)
    if args.admin_only and args.command not in ("plan", "apply"):
        parser.error("--admin-only goes with plan or apply")
    try:
        env = rules.with_secret_files(os.environ)
    except rules.RuleError as e:
        return report(e.problems)
    if args.command == "keycloak-version":
        return keycloak_version(env)
    if args.migrations is None:
        parser.error(f"{args.command} needs the migrations folder")
    if args.command == "ahead":
        return ahead(args.migrations, env)
    return run(args.command, args.migrations, env, args.lock_timeout, args.count_ddl, args.admin_only)


if __name__ == "__main__":
    sys.exit(main())
