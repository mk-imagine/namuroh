"""Follow-up to probe.py (check 7): does the server or the driver accept a trailing ';'?

Same environment as probe.py, whose helpers it reuses. Prints full error texts.
"""
import os
import secrets

import oracledb

import probe


def run(o, cid, name, text, table=None):
    try:
        o.cursor().execute(text)
        outcome = "accepted"
    except oracledb.DatabaseError as e:
        outcome = "refused: " + " | ".join(line.strip() for line in str(e).splitlines() if line.strip())
    extra = f"; table exists: {probe.exists(o, table)}" if table else ""
    print(f"[{cid}] {name}: {outcome}{extra}", flush=True)


def main():
    a = probe.admin()
    cur = a.cursor()
    os.environ["SCRATCH_PW"] = "Pw1" + secrets.token_hex(10)
    probe.drop_scratch(cur)
    cur.execute(f'create user {probe.SCRATCH} identified by "{os.environ["SCRATCH_PW"]}"'
                f" default tablespace {probe.DATA_TS} quota unlimited on {probe.DATA_TS}")
    cur.execute(f"grant create session, create table to {probe.SCRATCH}")
    o = probe.owner()
    try:
        # Dynamic SQL reaches the server's SQL parser with no driver in between.
        run(o, "7a", "server: EXECUTE IMMEDIATE of a CREATE ending in ;",
            "BEGIN EXECUTE IMMEDIATE 'CREATE TABLE t7a (x NUMBER);'; END;", "t7a")
        run(o, "7b", "server: EXECUTE IMMEDIATE of two CREATEs",
            "BEGIN EXECUTE IMMEDIATE 'CREATE TABLE t7b (x NUMBER); CREATE TABLE u7b (x NUMBER)'; END;", "t7b")
        run(o, "7c", "driver: ; then a comment line", "CREATE TABLE t7c (x NUMBER);\n-- the end\n", "t7c")
        run(o, "7d", "driver: a space before ;", "CREATE TABLE t7d (x NUMBER) ;", "t7d")
        run(o, "7e", "driver: two ;", "CREATE TABLE t7e (x NUMBER);;", "t7e")
        run(o, "7f", "driver: PL/SQL block with SQL*Plus's / (full error)", "BEGIN\n  NULL;\nEND;\n/\n")
    finally:
        for c in probe.CONNS:
            if c is not a:
                c.close()
        probe.drop_scratch(a.cursor())
        cur = a.cursor()
        cur.execute("select count(*) from all_users where username = :u", u=probe.SCRATCH)
        print(f"cleanup: {probe.SCRATCH} dropped: {cur.fetchone()[0] == 0}", flush=True)
        a.close()


if __name__ == "__main__":
    main()
