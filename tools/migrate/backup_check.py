"""The nightly backup's checks on Oracle Free (ADR 0009, #94), run by
apply-check.sh after the real migrations, in the runner's image:

- the job DB_BACKUP.NIGHTLY: 3:30 am Pacific, as db_backup, off locally;
- nobody signs in as db_backup (a schema-only account);
- the runner stored the dump password with its Vault version (#169);
- a run exports every SVC_ schema as of one moment, into DATA_PUMP_DIR,
  with a fingerprint at the same SCN that a restore of it matches;
- a run while a migration holds the run lock tries again in 15 minutes;
- so does a run without room (too few free sessions);
- 6 hours past its time, it gives up instead, saying why.

What Oracle Free can't do (encryption, compression, the upload, the
monthly copy) is backup_check_adb.py's, on namuroh-dev. Each run
here goes through a one-off scheduler job owned by db_backup, as the
nightly one does, so its roles are on as they'd be at night.
"""

import os
import sys
import time

sys.path.insert(0, "/app")  # rules, for secrets given as files

import oracledb  # noqa: E402

import rules  # noqa: E402

ENV = rules.with_secret_files(os.environ)
failures: list[str] = []


def check(ok: bool, what: str) -> None:
    print(f"{'PASS' if ok else 'FAIL'} {what}", flush=True)
    if not ok:
        failures.append(what)


def admin() -> oracledb.Connection:
    return oracledb.connect(user=ENV["ADMIN_USER"], password=ENV["ADMIN_PASSWORD"], dsn=ENV["DB_DSN"])


def run(conn: oracledb.Connection, args: str, timeout: int = 300) -> tuple[str, str]:
    """Runs nightly_backup(args) as db_backup, through a one-off job, and
    returns its backup_log row's name and outcome."""
    cur = conn.cursor()
    cur.execute("select count(*) from db_backup.backup_log")
    before = cur.fetchone()[0]
    action = f"begin db_backup.nightly_backup({args}); end;"
    cur.execute("""begin dbms_scheduler.create_job(job_name => 'DB_BACKUP.' || dbms_scheduler.generate_job_name('CHECK_'),
                     job_type => 'PLSQL_BLOCK', job_action => :a, enabled => true, auto_drop => true); end;""",
                a=action)
    deadline = time.time() + timeout
    while time.time() < deadline:
        cur.execute("""select name, outcome from db_backup.backup_log
                        where finished is not null order by started desc fetch first 1 rows only""")
        row = cur.fetchone()
        cur.execute("select count(*) from db_backup.backup_log where finished is not null")
        if cur.fetchone()[0] > before:
            return row
        time.sleep(2)
    return ("", "timed out waiting for the run")


def retry_jobs(conn: oracledb.Connection) -> list[tuple]:
    cur = conn.cursor()
    cur.execute("""select job_name, round((cast(start_date as date) - sysdate) * 1440)
                     from dba_scheduler_jobs where owner = 'DB_BACKUP' and job_name like 'BACKUP\\_RETRY\\_%' escape '\\'""")
    return cur.fetchall()


def drop_retry_jobs(conn: oracledb.Connection) -> None:
    cur = conn.cursor()
    for (name, _) in retry_jobs(conn):
        cur.execute("begin dbms_scheduler.drop_job('DB_BACKUP.' || :n, force => true); end;", n=name)


with admin() as conn:
    cur = conn.cursor()

    # The job, as the migrations made it.
    cur.execute("""select enabled, repeat_interval, to_char(start_date, 'HH24:MI TZR'), job_action
                     from dba_scheduler_jobs where owner = 'DB_BACKUP' and job_name = 'NIGHTLY'""")
    job = cur.fetchone()
    check(job is not None and job[1] == "FREQ=DAILY;BYHOUR=3;BYMINUTE=30;BYSECOND=0"
          and job[2] == "03:30 AMERICA/LOS_ANGELES",
          f"DB_BACKUP.NIGHTLY runs daily at 3:30 am Pacific: {job and job[1:3]}")
    check(job is not None and job[0] == "FALSE" and "p_bucket_uri => 'none'" in job[3],
          f"locally it's off, with no bucket: enabled={job and job[0]}")

    # A schema-only account.
    cur.execute("select authentication_type from dba_users where username = 'DB_BACKUP'")
    check(cur.fetchone() == ("NONE",), "db_backup has no password: nobody signs in as it")

    # The dump password (#169): 019's first row has no version; the runner
    # stored the password again with its version, as the newest row.
    cur.execute("select password, version from db_backup.backup_secret order by created desc, version desc nulls last")
    rows = cur.fetchall()
    want = (ENV["MIG_BACKUP_DUMP_PASSWORD"], int(ENV["MIG_BACKUP_DUMP_VERSION"]))
    check(rows[:1] == [want] and [r[1] for r in rows] == [want[1], None],
          f"the runner stored the dump password with its version: versions {[r[1] for r in rows]}")

    # A real run: every SVC_ schema, as of one moment.
    name, outcome = run(conn, "p_bucket_uri => 'none'")
    check(outcome.startswith("done:"), f"a run exports, as db_backup: {outcome}")
    cur.execute("select password_version from db_backup.backup_log where name = :n", n=name)
    check(cur.fetchone() == (None,), "unencrypted, with no bucket, it names no password version")
    if outcome.startswith("done:"):
        cur.execute("select dbms_lob.fileexists(bfilename('DATA_PUMP_DIR', :f)) from dual", f=name + ".dmp")
        check(cur.fetchone()[0] == 1, f"its dump is in DATA_PUMP_DIR: {name}.dmp")
        log = cur.var(oracledb.DB_TYPE_CLOB)
        cur.execute("""declare b bfile := bfilename('DATA_PUMP_DIR', :f); c clob; d integer := 1; s integer := 1;
                         l integer := 0; w integer;
                       begin dbms_lob.createtemporary(c, true); dbms_lob.fileopen(b);
                         dbms_lob.loadclobfromfile(c, b, dbms_lob.lobmaxsize, d, s, 0, l, w);
                         dbms_lob.fileclose(b); :c := c; end;""", f=name + ".log", c=log)
        text = log.getvalue().read()
        # The log names a schema through its tables; the users themselves go
        # under SCHEMA_EXPORT/USER (runtime users own no tables).
        cur.execute("select distinct owner from dba_tables where owner like 'SVC\\_%' escape '\\' order by 1")
        owners = [r[0] for r in cur.fetchall()]
        check("successfully completed" in text and "SCHEMA_EXPORT/USER" in text
              and all(f'"{o}".' in text for o in owners),
              f"its log: completed, with the users, and every SVC_ schema's tables ({', '.join(owners)})")
        if failures and failures[-1].startswith("its log"):
            print(text[:2000])

        # Its fingerprint (ADR 0009, the drill): taken at the export's SCN, it
        # matches the database as of that SCN, not after a change; and after
        # the dump is restored in place, the restored tables match it.
        import json  # noqa: PLC0415
        cur.execute("select fingerprint from db_backup.backup_log where name = :n", n=name)
        stored = json.loads(cur.fetchone()[0].read())
        check(bool(stored.get("tables")) and "SVC_WHOAMI.NOTES" in stored["tables"] and stored["users"],
              f"its fingerprint: {len(stored.get('tables', {}))} tables, {len(stored.get('users', []))} users,"
              f" at SCN {stored.get('scn')}")

        # Calling db_backup's invoker-rights function directly, as ADMIN,
        # needs ADMIN to let it inherit ADMIN's privileges: for this check
        # only, revoked after. The job runs it as db_backup, and the drill
        # creates its own copy, so production never grants this.
        cur.execute(f"grant inherit privileges on user {ENV['ADMIN_USER']} to db_backup")

        def fingerprint(scn: str | None = None) -> dict:
            out = cur.var(oracledb.DB_TYPE_CLOB)
            cur.execute("begin :o := db_backup.fingerprint(:s); end;", o=out, s=scn)
            return json.loads(out.getvalue().read())

        check(fingerprint(stored["scn"]) == stored, "taken again as of its SCN, it's the same")
        cur.execute("insert into svc_whoami.notes (owner_uid, text) values ('check', 'after the backup')")
        conn.commit()
        now = fingerprint()
        check(now["tables"]["SVC_WHOAMI.NOTES"] != stored["tables"]["SVC_WHOAMI.NOTES"]
              and fingerprint(stored["scn"])["tables"] == stored["tables"],
              "a row written after it changes the table's fingerprint now, not as of the SCN")

        state = cur.var(str)
        cur.execute("""declare h number; st varchar2(30);
                       begin
                         h := dbms_datapump.open('IMPORT', 'SCHEMA');
                         dbms_datapump.add_file(h, :d, 'DATA_PUMP_DIR');
                         dbms_datapump.add_file(h, :l, 'DATA_PUMP_DIR', filetype => dbms_datapump.ku$_file_type_log_file,
                                                reusefile => 1);
                         dbms_datapump.set_parameter(h, 'TABLE_EXISTS_ACTION', 'REPLACE');
                         dbms_datapump.start_job(h);
                         dbms_datapump.wait_for_job(h, st);
                         :st := st;
                       end;""", d=name + ".dmp", l=name + "-import.log", st=state)
        restored = fingerprint()
        differ = [t for t in sorted(set(stored["tables"]) | set(restored["tables"]))
                  if stored["tables"].get(t) != restored["tables"].get(t)]
        check(state.getvalue() == "COMPLETED" and not differ,
              f"restored in place, every table matches the fingerprint: {state.getvalue()}, differing {differ}")
        check(all(restored[k] == stored[k] for k in ("users", "system grants", "schema grants", "quotas", "objects")),
              "and so do the users, grants, quotas and objects")
        cur.execute(f"revoke inherit privileges on user {ENV['ADMIN_USER']} from db_backup")

    # A migration holds the run lock: try again in 15 minutes.
    handle = cur.var(str)
    cur.execute("begin dbms_lock.allocate_unique('NAMUROH_MIGRATE', :h); end;", h=handle)
    got = cur.var(int)
    cur.execute("begin :r := dbms_lock.request(lockhandle => :h, lockmode => dbms_lock.x_mode, timeout => 5,"
                " release_on_commit => false); end;", r=got, h=handle.getvalue())
    _, outcome = run(conn, "p_bucket_uri => 'none'")
    check(outcome == "retry: a migration holds the run lock",
          f"while a migration holds the run lock, it waits: {outcome}")
    jobs = retry_jobs(conn)
    check(len(jobs) == 1 and 14 <= jobs[0][1] <= 16, f"and tries again in 15 minutes: {jobs}")
    cur.execute("begin :r := dbms_lock.release(:h); end;", r=got, h=handle.getvalue())
    drop_retry_jobs(conn)

    # No room: try again in 15 minutes.
    _, outcome = run(conn, "p_bucket_uri => 'none', p_min_free => 100000")
    check(outcome.startswith("retry:") and outcome.endswith("100000 needed"), f"without room, it waits: {outcome}")
    check(len(retry_jobs(conn)) == 1, "and tries again")
    drop_retry_jobs(conn)

    # 6 hours past its time: give up, saying why, with no further try.
    _, outcome = run(conn, "p_bucket_uri => 'none', p_min_free => 100000, p_due => systimestamp - interval '7' hour")
    check(outcome.startswith("failed:") and "gave up, 6 hours past its time" in outcome,
          f"6 hours past its time, it gives up: {outcome}")
    check(retry_jobs(conn) == [], "with no further try")

print("ALL PASS" if not failures else f"{len(failures)} FAILED")
sys.exit(1 if failures else 0)
