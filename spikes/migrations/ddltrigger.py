"""DDL-trigger spike (check 8): can a CI-only trigger count the DDL statements each migration runs?

Same environment as probe.py, whose helpers it reuses; meant for Oracle Free only.
As the admin user, it installs BEFORE and AFTER DDL ON DATABASE triggers that log
each DDL event with the session's SID and statement text. For each case, run in one
session, it pairs each AFTER with its BEFORE, drops BEFOREs never closed (no-op or
failed DDL), and counts the pairs not nested inside another pair. Never prints a password.
"""
import os
import secrets

import oracledb

import probe

LOG = "SYSTEM.DDL_SPIKE_LOG"

OWNER_CASES = [
    # (id, what, SQL sent as one statement, DDL count a check would want)
    ("c1", "CREATE TABLE", "CREATE TABLE t1 (x NUMBER)", 1),
    ("c2", "CREATE TABLE with a primary key and a unique column (implicit indexes)",
     "CREATE TABLE t2 (id NUMBER PRIMARY KEY, y VARCHAR2(10) UNIQUE)", 1),
    ("c3", "CREATE TABLE with an identity column (implicit sequence)",
     "CREATE TABLE t3 (id NUMBER GENERATED ALWAYS AS IDENTITY, x NUMBER)", 1),
    ("c4", "CREATE TABLE with CLOB and JSON columns (implicit LOB segments)",
     "CREATE TABLE t4 (c CLOB, j JSON)", 1),
    ("c5", "CREATE INDEX", "CREATE INDEX t1_x ON t1 (x)", 1),
    ("c6", "ALTER TABLE ADD a column", "ALTER TABLE t1 ADD (y NUMBER)", 1),
    ("c7", "ALTER TABLE ADD a primary key", "ALTER TABLE t1 ADD CONSTRAINT t1_pk PRIMARY KEY (y)", 1),
    ("c8", "COMMENT ON TABLE", "COMMENT ON TABLE t1 IS 'a comment'", 1),
    ("c9", "CREATE VIEW", "CREATE VIEW v1 AS SELECT x FROM t1", 1),
    ("c10", "CREATE SEQUENCE", "CREATE SEQUENCE s1", 1),
    ("c11", "CREATE PROCEDURE", "CREATE OR REPLACE PROCEDURE p1 AS\nBEGIN\n  NULL;\nEND;", 1),
    ("c12", "GRANT on an owned table", "GRANT SELECT ON t1 TO SYSTEM", 1),
    ("c13", "TRUNCATE", "TRUNCATE TABLE t1", 1),
    ("c14", "DROP TABLE ... PURGE", "DROP TABLE t2 PURGE", 1),
    ("c15", "CREATE TABLE IF NOT EXISTS, table already there", "CREATE TABLE IF NOT EXISTS t1 (x NUMBER)", 0),
    ("c16", "a failing CREATE TABLE (name in use)", "CREATE TABLE t1 (x NUMBER)", 0),
    ("c17", "CREATE MLE MODULE (JavaScript, with ; inside)",
     "CREATE MLE MODULE m1 LANGUAGE JAVASCRIPT AS\nexport function f() { let a = 1; return a; }", 1),
    ("c18", "block: one DDL, then DML through EXECUTE IMMEDIATE",
     "BEGIN\n  EXECUTE IMMEDIATE 'CREATE TABLE d1 (x NUMBER)';\n  EXECUTE IMMEDIATE 'INSERT INTO d1 VALUES (1)';\nEND;", 1),
    ("c19", "block: two DDL statements",
     "BEGIN\n  EXECUTE IMMEDIATE 'CREATE TABLE m1 (x NUMBER)';\n  EXECUTE IMMEDIATE 'CREATE TABLE m2 (x NUMBER)';\nEND;", 2),
    ("c20", "block: one EXECUTE IMMEDIATE in a loop of 3",
     "BEGIN\n  FOR i IN 1..3 LOOP\n    EXECUTE IMMEDIATE 'CREATE TABLE l' || i || ' (x NUMBER)';\n  END LOOP;\nEND;", 3),
    ("c21", "create a procedure that runs two DDL statements",
     "CREATE OR REPLACE PROCEDURE mk2 AS\nBEGIN\n  EXECUTE IMMEDIATE 'CREATE TABLE k1 (x NUMBER)';\n"
     "  EXECUTE IMMEDIATE 'CREATE TABLE k2 (x NUMBER)';\nEND;", 1),
    ("c22", "block: call that procedure", "BEGIN\n  mk2;\nEND;", 2),
    ("c23", "block: second DDL fails (the partial case)",
     "BEGIN\n  EXECUTE IMMEDIATE 'CREATE TABLE f1 (x NUMBER)';\n  EXECUTE IMMEDIATE 'CREATE TABLE f1 (x NUMBER)';\nEND;", 1),
    ("c24", "block: IF NOT EXISTS with nothing to do, then two DDL",
     "BEGIN\n  EXECUTE IMMEDIATE 'CREATE TABLE IF NOT EXISTS t1 (x NUMBER)';\n"
     "  EXECUTE IMMEDIATE 'CREATE TABLE g1 (x NUMBER)';\n  EXECUTE IMMEDIATE 'CREATE TABLE g2 (x NUMBER)';\nEND;", 2),
    ("c25", "block: a failing DDL caught, then two DDL",
     "BEGIN\n  BEGIN EXECUTE IMMEDIATE 'CREATE TABLE t1 (x NUMBER)'; EXCEPTION WHEN OTHERS THEN NULL; END;\n"
     "  EXECUTE IMMEDIATE 'CREATE TABLE h1 (x NUMBER, id NUMBER PRIMARY KEY)';\n"
     "  EXECUTE IMMEDIATE 'CREATE TABLE h2 (x NUMBER)';\nEND;", 2),
]


def admin_cases(pw):
    return [
        ("a1", "CREATE USER with a quota",
         f'CREATE USER spike_u IDENTIFIED BY "{pw}" DEFAULT TABLESPACE {probe.DATA_TS}'
         f" QUOTA UNLIMITED ON {probe.DATA_TS}", 1),
        ("a2", "GRANT two system privileges in one statement", "GRANT CREATE SESSION, CREATE TABLE TO spike_u", 1),
        ("a3", "GRANT a schema privilege", f"GRANT SELECT ANY TABLE ON SCHEMA {probe.SCRATCH} TO spike_u", 1),
        ("a4", "ALTER USER", f"ALTER USER spike_u QUOTA 10M ON {probe.DATA_TS}", 1),
        ("a5", "block: CREATE USER and GRANT (the admin folder's pair)",
         f"BEGIN\n  EXECUTE IMMEDIATE 'CREATE USER spike_v IDENTIFIED BY \"{pw}\"';\n"
         "  EXECUTE IMMEDIATE 'GRANT CREATE SESSION TO spike_v';\nEND;", 2),
        ("a6", "DROP USER ... CASCADE, with objects", f"DROP USER {probe.SCRATCH} CASCADE", 1),
    ]


def count_case(conn, cid, what, text, want):
    cur = conn.cursor()
    cur.execute("select sys_context('userenv', 'sid') from dual")
    sid = cur.fetchone()[0]
    cur.execute(f"select nvl(max(id), 0) from {LOG}")
    before = cur.fetchone()[0]
    try:
        cur.execute(text)
        outcome = "ran"
    except oracledb.DatabaseError as e:
        outcome = "refused: " + probe.err(e)
    cur.execute(f"select id, phase, event, obj_type, obj_owner, obj_name, stmt from {LOG}"
                " where id > :b and sid = :s order by id", b=before, s=sid)
    top, nested, unmatched = top_level(cur.fetchall())
    verdict = "as wanted" if len(top) == want else f"WANTED {want}"
    shown = " | ".join(" ".join((t or "<null>").split())[:60] for t in top) or "none"
    print(f"[{cid}] {what}: {outcome}; {len(top)} top-level ({verdict}), {nested} nested,"
          f" {unmatched} BEFORE without AFTER; top: {shown}", flush=True)


def top_level(rows):
    """Pair each AFTER with the latest open BEFORE of the same statement; a BEFORE never
    closed (a no-op or failed DDL) is dropped. A pair inside another pair is Oracle's own
    recursive DDL. Returns the top-level statements, the nested count, the unmatched count."""
    open_, pairs = [], []
    for id_, phase, *key in rows:
        key = tuple(key)
        if phase == "before":
            open_.append((id_, key))
        else:
            for k in range(len(open_) - 1, -1, -1):
                if open_[k][1] == key:
                    pairs.append((open_.pop(k)[0], id_, key[-1]))
                    break
    top = [p for p in pairs if not any(q[0] < p[0] and p[1] < q[1] for q in pairs)]
    return [p[2] for p in sorted(top)], len(pairs) - len(top), len(open_)


def main():
    a = probe.admin()
    cur = a.cursor()
    os.environ["SCRATCH_PW"] = "Pw1" + secrets.token_hex(10)
    pw = "Pw1" + secrets.token_hex(10)
    probe.drop_scratch(cur)
    for u in ("SPIKE_U", "SPIKE_V"):
        cur.execute(f"""begin execute immediate 'drop user {u} cascade';
            exception when others then if sqlcode != -1918 then raise; end if; end;""")
    cur.execute(f'create user {probe.SCRATCH} identified by "{os.environ["SCRATCH_PW"]}"'
                f" default tablespace {probe.DATA_TS} quota unlimited on {probe.DATA_TS}")
    cur.execute(f"grant create session, create table, create procedure, create view, create sequence"
                f" to {probe.SCRATCH}")
    try:
        cur.execute(f"grant create mle to {probe.SCRATCH}")
    except oracledb.DatabaseError as e:
        print(f"grant create mle: {probe.err(e)}", flush=True)
    cur.execute(f"create table {LOG} (id number generated always as identity, sid number,"
                " phase varchar2(6), event varchar2(30), obj_type varchar2(30), obj_owner varchar2(128),"
                " obj_name varchar2(128), stmt varchar2(4000))")
    cur.execute(f"grant select on {LOG} to {probe.SCRATCH}")
    for name, phase in (("ddl_spike_before", "before"), ("ddl_spike_after", "after")):
        cur.execute(f"""create or replace trigger system.{name} {phase} ddl on database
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
              insert into {LOG} (sid, phase, event, obj_type, obj_owner, obj_name, stmt)
              values (sys_context('userenv', 'sid'), '{phase}', ora_sysevent, ora_dict_obj_type,
                      ora_dict_obj_owner, ora_dict_obj_name, substr(txt, 1, 4000));
              commit;
            end;""")
    cur.execute("select object_name, status from user_objects where object_name like 'DDL_SPIKE_%'"
                " and object_type in ('TRIGGER', 'PACKAGE') order by 1")
    print(f"triggers: {cur.fetchall()}", flush=True)
    try:
        o = probe.owner()
        for case in OWNER_CASES:
            count_case(o, *case)
        o.close()
        for case in admin_cases(pw):
            count_case(a, *case)
    finally:
        cur = a.cursor()
        cur.execute("drop trigger system.ddl_spike_before")
        cur.execute("drop trigger system.ddl_spike_after")
        cur.execute(f"drop table {LOG} purge")
        for c in probe.CONNS:
            if c is not a:
                try:
                    c.close()
                except Exception:
                    pass
        probe.drop_scratch(cur)
        for u in ("SPIKE_U", "SPIKE_V"):
            cur.execute(f"""begin execute immediate 'drop user {u} cascade';
                exception when others then if sqlcode != -1918 then raise; end if; end;""")
        cur.execute("select count(*) from all_users where username in ('SPIKE_MIG', 'SPIKE_U', 'SPIKE_V')")
        print(f"cleanup: trigger, log and users dropped: {cur.fetchone()[0] == 0}", flush=True)
        a.close()


if __name__ == "__main__":
    main()
