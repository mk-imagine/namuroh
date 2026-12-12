"""Migration spike probe (#17, #14): the run lock and one-statement files.

Reads DB_DSN, ADMIN_USER, ADMIN_PASSWORD, DATA_TS, TARGET and OUT from the
environment. Never prints a password. Creates the scratch user SPIKE_MIG and
drops it again at the end, whatever happens.
"""
import json
import os
import secrets
import signal
import subprocess
import sys
import time

import oracledb

DSN = os.environ["DB_DSN"]
ADMIN_USER = os.environ["ADMIN_USER"]
ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"]
DATA_TS = os.environ.get("DATA_TS", "USERS")
TARGET = os.environ.get("TARGET", "unknown")
OUT = os.environ.get("OUT")
LOCK_NAME = "NAMUROH_MIGRATE_SPIKE"
SCRATCH = "SPIKE_MIG"

results = []


def record(check, name, outcome, detail):
    results.append({"check": check, "name": name, "outcome": outcome, "detail": detail})
    print(f"[{check}] {outcome:<8} {name}: {detail}", flush=True)


def err(e):
    return (str(e).splitlines() or [repr(e)])[0]


CONNS = []  # every connection, closed before the scratch user is dropped


def admin():
    CONNS.append(oracledb.connect(user=ADMIN_USER, password=ADMIN_PASSWORD, dsn=DSN))
    return CONNS[-1]


def owner():
    CONNS.append(oracledb.connect(user=SCRATCH, password=os.environ["SCRATCH_PW"], dsn=DSN))
    return CONNS[-1]


class DbmsLock:
    """An Oracle user lock that a commit doesn't release."""

    kind = "dbms"

    def __init__(self, conn):
        self.conn = conn
        cur = conn.cursor()
        h = cur.var(str)
        cur.execute("begin dbms_lock.allocate_unique(:n, :h); end;", n=LOCK_NAME, h=h)
        self.h = h.getvalue()

    def take(self, timeout):
        cur = self.conn.cursor()
        r = cur.var(int)
        t0 = time.monotonic()
        cur.execute(
            "begin :r := dbms_lock.request(lockhandle => :h, lockmode => dbms_lock.x_mode,"
            " timeout => :t, release_on_commit => false); end;",
            r=r, h=self.h, t=timeout)
        code = r.getvalue()
        return code == 0, code, round(time.monotonic() - t0, 2)

    def give(self):
        cur = self.conn.cursor()
        r = cur.var(int)
        cur.execute("begin :r := dbms_lock.release(:h); end;", r=r, h=self.h)
        return r.getvalue()


class RowLock:
    """The fallback: a dedicated connection holds a row lock and never commits."""

    kind = "row"

    def __init__(self, conn):
        self.conn = conn

    def take(self, timeout):
        wait = "nowait" if timeout == 0 else f"wait {int(timeout)}"
        t0 = time.monotonic()
        try:
            cur = self.conn.cursor()
            cur.execute(f"select x from {SCRATCH}.runner_lock for update {wait}")
            cur.fetchall()
            return True, 0, round(time.monotonic() - t0, 2)
        except oracledb.DatabaseError as e:
            return False, err(e), round(time.monotonic() - t0, 2)

    def give(self):
        self.conn.rollback()
        return 0


def make_lock(kind, conn):
    return DbmsLock(conn) if kind == "dbms" else RowLock(conn)


def lock_conn(kind):
    return admin() if kind == "dbms" else owner()


def hold(kind):
    """Subprocess for check 3: take the lock, say so, then wait to be killed."""
    conn = lock_conn(kind)
    got, code, _ = make_lock(kind, conn).take(0)
    print(f"HELD {got} {code}", flush=True)
    time.sleep(600)


def exists(conn, name):
    cur = conn.cursor()
    cur.execute("select count(*) from user_tables where table_name = :n", n=name.upper())
    return cur.fetchone()[0] == 1


def drop_scratch(cur):
    cur.execute(f"""begin execute immediate 'drop user {SCRATCH} cascade';
        exception when others then if sqlcode != -1918 then raise; end if; end;""")


def check1(a):
    cur = a.cursor()
    try:
        cur.execute("select grantee, privilege, grantable from dba_tab_privs"
                    " where owner = 'SYS' and table_name = 'DBMS_LOCK' order by grantee")
        print("  EXECUTE on SYS.DBMS_LOCK is granted to:", cur.fetchall(), flush=True)
    except oracledb.DatabaseError as e:
        print("  dba_tab_privs not readable:", err(e), flush=True)
    try:
        lock = DbmsLock(a)
        got, code, _ = lock.take(0)
        lock.give()
        record(1, f"{ADMIN_USER} takes and releases the lock", "PASS" if got else "FAIL",
               f"request returned {code}")
        return "dbms" if got else "row"
    except oracledb.DatabaseError as e:
        record(1, f"{ADMIN_USER} takes the lock", "FAIL", err(e))
        return "row"


def check2(kind, a, o):
    holder_conn = a if kind == "dbms" else owner()
    other_conn = admin() if kind == "dbms" else owner()
    held = make_lock(kind, holder_conn)
    other = make_lock(kind, other_conn)
    steps = []
    got, code, _ = held.take(0)
    steps.append(f"holder took it: {got}")
    # DDL while the lock is held: in the holder's session (DBMS_LOCK only, the fallback's
    # holder must never commit) and in an owner's session, with an explicit commit too.
    if kind == "dbms":
        a.cursor().execute(f"create table {SCRATCH}.a2 (x number)")
        a.cursor().execute(f"drop table {SCRATCH}.a2 purge")
        a.commit()
        steps.append("holder ran DDL and committed")
    else:
        a.cursor().execute(f"create table {SCRATCH}.a2 (x number)")
        a.cursor().execute(f"drop table {SCRATCH}.a2 purge")
        steps.append("admin (not the holder) ran DDL")
    o.cursor().execute("create table o2 (x number)")
    o.commit()
    steps.append("owner ran DDL and committed")
    got2, code2, el2 = other.take(2)
    steps.append(f"second session's request: got={got2}, result {code2!r}, after {el2}s")
    held.give()
    got3, code3, el3 = other.take(2)
    steps.append(f"after release: got={got3}, result {code3!r}, after {el3}s")
    other.give()
    ok = got and not got2 and got3
    record(2, f"the lock ({kind}) survives commits", "PASS" if ok else "FAIL", "; ".join(steps))
    if holder_conn is not a:
        holder_conn.close()
    other_conn.close()


def check3(kind):
    other_conn = lock_conn(kind)
    other = make_lock(kind, other_conn)
    # 3a: the holder's process is killed, as a crashed runner would be.
    p = subprocess.Popen([sys.executable, __file__, "hold", kind], stdout=subprocess.PIPE, text=True)
    try:
        line = p.stdout.readline().strip()
        before, bcode, _ = other.take(1)
        os.kill(p.pid, signal.SIGKILL)
        p.wait()
        got, code, el = other.take(60)
        other.give()
        ok = line.startswith("HELD True") and not before and got
        record("3a", f"the lock ({kind}) ends when the holder's process is killed",
               "PASS" if ok else "FAIL",
               f"holder said {line!r}; request while held: {bcode!r}; after SIGKILL: got={got},"
               f" result {code!r}, after {el}s")
    finally:
        if p.poll() is None:
            p.kill()
    # 3b: the holder closes its connection without releasing.
    c = lock_conn(kind)
    lc = make_lock(kind, c)
    lc.take(0)
    c.close()
    got, code, el = other.take(10)
    other.give()
    record("3b", f"the lock ({kind}) ends when the holder disconnects", "PASS" if got else "FAIL",
           f"got={got}, result {code!r}, after {el}s")
    other_conn.close()


def try_exec(o, text):
    try:
        o.cursor().execute(text)
        return "accepted"
    except oracledb.DatabaseError as e:
        return f"refused: {err(e)}"


def check4(o):
    cases = [
        ("4a", "two CREATEs on one line", "CREATE TABLE a4 (x NUMBER); CREATE TABLE b4 (x NUMBER)", ["a4", "b4"]),
        ("4b", "two CREATEs as a file", "CREATE TABLE c4 (x NUMBER);\nCREATE TABLE d4 (x NUMBER);\n", ["c4", "d4"]),
        ("4c", "DDL then DML as a file", "CREATE TABLE e4 (x NUMBER);\nINSERT INTO e4 VALUES (1);\n", ["e4"]),
    ]
    for cid, name, text, tables in cases:
        outcome = try_exec(o, text)
        left = [t for t in tables if exists(o, t)]
        ok = outcome.startswith("refused") and not left
        record(cid, name, "PASS" if ok else "FAIL", f"{outcome}; tables left: {left or 'none'}")


def check5(o):
    cases = [
        ("5a", "one CREATE ending in ;", "CREATE TABLE t5a (x NUMBER);", "t5a"),
        ("5b", "one CREATE ending in ; and a newline", "CREATE TABLE t5b (x NUMBER);\n", "t5b"),
        ("5c", "one CREATE, no terminator", "CREATE TABLE t5c (x NUMBER)\n", "t5c"),
        ("5d", "comments, one ending in ;", "-- the table\nCREATE TABLE t5d (x NUMBER) -- done;\n", "t5d"),
        ("5e", "PL/SQL block, as written", "BEGIN\n  NULL;\nEND;\n", None),
        ("5f", "PL/SQL block with SQL*Plus's /", "BEGIN\n  NULL;\nEND;\n/\n", None),
        ("5g", "CREATE PROCEDURE, as written", "CREATE OR REPLACE PROCEDURE p5 AS\nBEGIN\n  NULL;\nEND;\n", None),
    ]
    for cid, name, text, table in cases:
        outcome = try_exec(o, text)
        extra = ""
        if table:
            extra = f"; table exists: {exists(o, table)}"
        if cid == "5g":
            cur = o.cursor()
            cur.execute("select status from user_objects where object_name = 'P5'")
            row = cur.fetchone()
            extra = f"; P5 status: {row[0] if row else 'missing'}"
        record(cid, name, "INFO", outcome + extra)


def check6(o):
    text = ("BEGIN\n  EXECUTE IMMEDIATE 'CREATE TABLE a6 (x NUMBER)';\n"
            "  EXECUTE IMMEDIATE 'CREATE TABLE a6 (x NUMBER)';\nEND;\n")
    outcome = try_exec(o, text)
    left = exists(o, "a6")
    record(6, "PL/SQL block whose second DDL fails", "INFO",
           f"{outcome}; first table left behind: {left}")


def main():
    a = admin()
    cur = a.cursor()
    cur.execute("select sys_context('userenv', 'session_user'), sys_context('userenv', 'con_name') from dual")
    who, con = cur.fetchone()
    try:
        cur.execute("select banner_full from v$version")
        version = " ".join(cur.fetchone()[0].split())
    except oracledb.DatabaseError as e:
        version = err(e)
    print(f"target={TARGET} user={who} container={con} oracledb={oracledb.__version__}"
          f" thin={a.thin}\nversion: {version}", flush=True)

    os.environ["SCRATCH_PW"] = "Pw1" + secrets.token_hex(10)
    drop_scratch(cur)
    cur.execute(f'create user {SCRATCH} identified by "{os.environ["SCRATCH_PW"]}"'
                f" default tablespace {DATA_TS} quota unlimited on {DATA_TS}")
    cur.execute(f"grant create session, create table, create procedure to {SCRATCH}")
    o = owner()
    o.cursor().execute("create table runner_lock (x number)")
    o.cursor().execute("insert into runner_lock values (1)")
    o.commit()
    try:
        kind = check1(a)
        if kind == "row":
            print("  DBMS_LOCK unusable: checks 2 and 3 use the fallback row lock", flush=True)
        for step in (lambda: check2(kind, a, o), lambda: check3(kind),
                     lambda: check4(o), lambda: check5(o), lambda: check6(o)):
            try:
                step()
            except Exception as e:  # report and go on to the next check
                record("?", "probe error", "ERROR", f"{type(e).__name__}: {err(e)}")
    finally:
        for c in CONNS:
            if c is not a:
                try:
                    c.close()
                except Exception:
                    pass
        drop_scratch(a.cursor())
        cur = a.cursor()
        cur.execute("select count(*) from all_users where username = :u", u=SCRATCH)
        print(f"cleanup: {SCRATCH} dropped: {cur.fetchone()[0] == 0}", flush=True)
        a.close()
        if OUT:
            with open(OUT, "w") as f:
                json.dump({"target": TARGET, "user": who, "container": con, "version": version,
                           "oracledb": oracledb.__version__, "results": results}, f, indent=1)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "hold":
        hold(sys.argv[2])
    else:
        main()
