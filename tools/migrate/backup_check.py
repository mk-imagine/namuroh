"""The nightly backup's checks on Oracle Free (ADR 0009, #94), run by
apply-check.sh after the real migrations, in the runner's image:

- the job DB_BACKUP.NIGHTLY: 3:30 am Pacific, as db_backup, off locally;
- nobody signs in as db_backup (a schema-only account);
- the runner stored the dump password with its Vault version (#169);
- a run exports every SVC_ schema as of one moment, into DATA_PUMP_DIR,
  with a fingerprint at the same SCN that a restore of it matches;
- a run while a migration holds the run lock tries again in 15 minutes;
- so does a run without room (too few free sessions);
- 6 hours past its time, it gives up instead, saying why;
- the pre-upgrade backup (ADR 0004, #206), through the runner as the
  deployer runs it: nothing to back up before Keycloak's first owner run;
  then Keycloak's schema and its runtime user alone, under its own name,
  with a fingerprint of those alone, the nightly's still of everything;
  the run lock taken or too few sessions fail at once, with no retry; a
  wait that runs out fails, saying so; and an upgrade rolled back by
  restoring it in place: the schema's tables dropped, then imported, which
  matches its fingerprint again. Keycloak never ran here: a stand-in
  MIGRATION_MODEL and users table, and an "upgrade" that changes both and
  adds a table.

What Oracle Free can't do (encryption, compression, the upload, the
monthly copy) is backup_check_adb.py's, on namuroh-dev. Each run
here goes through a one-off scheduler job owned by db_backup, as the
nightly one does, so its roles are on as they'd be at night.
"""

import json
import os
import re
import subprocess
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
        cur.execute("select fingerprint from db_backup.backup_log where name = :n", n=name)
        stored = json.loads(cur.fetchone()[0].read())
        check(bool(stored.get("tables")) and "SVC_WHOAMI.NOTES" in stored["tables"] and stored["users"],
              f"its fingerprint: {len(stored.get('tables', {}))} tables, {len(stored.get('users', []))} users,"
              f" at SCN {stored.get('scn')}")
        # The pages service's schema (Stage 2) is backed up and fingerprinted
        # with the rest, its Markdown (a CLOB) included, and both its users.
        check("SVC_PAGES.PAGES" in stored["tables"] and stored["tables"]["SVC_PAGES.PAGES"].split(":")[0] != "0"
              and {"SVC_PAGES", "SVC_PAGES_APP"} <= {u.split("|")[0] for u in stored["users"]},
              f"its fingerprint holds the pages schema, with its rows, and both its users:"
              f" {stored['tables'].get('SVC_PAGES.PAGES')}")
        # Its object grants too (_admin/038): the runtime user reads and
        # writes pages through grants on the table (svc_pages/004, 005), and
        # nothing else.
        writes = sorted(g for g in stored.get("object grants", []) if g.startswith("SVC_PAGES_APP|"))
        check(writes == [f"SVC_PAGES_APP|SVC_PAGES.PAGES|{p}" for p in ("DELETE", "INSERT", "SELECT", "UPDATE")],
              f"its fingerprint holds the pages runtime user's object grants: {writes}")
        # whoami's runtime user reads and adds notes through grants on the
        # table (svc_whoami/004), and nothing else.
        notes = sorted(g for g in stored.get("object grants", []) if g.startswith("SVC_WHOAMI_APP|"))
        check(notes == [f"SVC_WHOAMI_APP|SVC_WHOAMI.NOTES|{p}" for p in ("INSERT", "SELECT")],
              f"its fingerprint holds whoami's runtime user's object grants: {notes}")
        # Only Keycloak's runtime user holds schema privileges (ADR 0004): one
        # reaches the schema's migration history and every later table, so
        # every service's runtime user has object grants alone (#224).
        schema_wide = sorted(g for g in stored.get("schema grants", []) if not g.startswith("SVC_KEYCLOAK_APP|"))
        check(not schema_wide and any(g.startswith("SVC_KEYCLOAK_APP|") for g in stored.get("schema grants", [])),
              f"its fingerprint holds schema privileges for Keycloak's runtime user alone: others {schema_wide or 'none'}")
        # Quake watch's schema (Stage 3, ADR 0021): its quakes (none until the
        # job's first fetch) and its one seeded feed_state row, its binary
        # doubles and NUMBER(15) times hashed with the rest, and both users.
        check("SVC_QUAKES.QUAKES" in stored["tables"]
              and stored["tables"].get("SVC_QUAKES.FEED_STATE", "").split(":")[0] == "1"
              and {"SVC_QUAKES", "SVC_QUAKES_APP"} <= {u.split("|")[0] for u in stored["users"]},
              f"its fingerprint holds quake watch's schema, its feed_state row, and both its users:"
              f" quakes {stored['tables'].get('SVC_QUAKES.QUAKES')},"
              f" feed_state {stored['tables'].get('SVC_QUAKES.FEED_STATE')}")
        # Its runtime user's grants are object grants on its two tables alone
        # (svc_quakes/005, 006), and no schema privilege (#224): one would also
        # reach the schema's migration history.
        grants = sorted(g for g in stored.get("object grants", []) if g.startswith("SVC_QUAKES_APP|"))
        check(grants == ["SVC_QUAKES_APP|SVC_QUAKES.FEED_STATE|SELECT", "SVC_QUAKES_APP|SVC_QUAKES.FEED_STATE|UPDATE"]
              + [f"SVC_QUAKES_APP|SVC_QUAKES.QUAKES|{p}" for p in ("DELETE", "INSERT", "SELECT", "UPDATE")],
              f"its fingerprint holds quake watch's runtime user's object grants: {grants}")
        schema_wide = [g for g in stored.get("schema grants", []) if g.startswith("SVC_QUAKES_APP|")]
        check(not schema_wide, f"  ... and no schema privilege for it: {schema_wide or 'none'}")
        # The lottery's schema (Stage 4, ADR 0025): its eight tables of rules,
        # each with the rows its migrations enter, its one seeded feed_state
        # row, its jackpots (none until the job's first run) and its migration
        # history, and both its users.
        rules_of = [f"SVC_LOTTERY.{t}" for t in ("GAMES", "OPTIONS", "OPTION_VALUES", "RULE_VERSIONS", "SALES_MODELS",
                                                 "TAX_BRACKETS", "TAX_YEARS", "TIERS")]
        held = {t: v for t, v in stored["tables"].items() if t.startswith("SVC_LOTTERY.")}
        rows = {t: v.split(":")[0] for t, v in held.items()}
        check(set(held) == {*rules_of, "SVC_LOTTERY.FEED_STATE", "SVC_LOTTERY.JACKPOTS", "SVC_LOTTERY.SCHEMA_MIGRATIONS"}
              and all(n != "0" for t, n in rows.items() if t != "SVC_LOTTERY.JACKPOTS")
              and rows["SVC_LOTTERY.FEED_STATE"] == "1"
              and {"SVC_LOTTERY", "SVC_LOTTERY_APP"} <= {u.split("|")[0] for u in stored["users"]},
              "its fingerprint holds the lottery's schema, its eight tables of rules, its feed_state row, its jackpots"
              f" and its history, and both its users: {held}")
        # Its runtime user reads those eight alone, by object grants of READ,
        # not SELECT (svc_lottery/024 to 039); its job writes the other two,
        # and deletes from neither (044, 045); and no schema privilege (#224).
        grants = sorted(g for g in stored.get("object grants", []) if g.startswith("SVC_LOTTERY_APP|"))
        check(grants == sorted([*(f"SVC_LOTTERY_APP|{t}|READ" for t in rules_of),
                                *(f"SVC_LOTTERY_APP|SVC_LOTTERY.FEED_STATE|{p}" for p in ("SELECT", "UPDATE")),
                                *(f"SVC_LOTTERY_APP|SVC_LOTTERY.JACKPOTS|{p}" for p in ("INSERT", "SELECT", "UPDATE"))]),
              f"its fingerprint holds the lottery's runtime user's object grants: {grants}")
        schema_wide = [g for g in stored.get("schema grants", []) if g.startswith("SVC_LOTTERY_APP|")]
        check(not schema_wide, f"  ... and no schema privilege for it: {schema_wide or 'none'}")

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
        # A page's Markdown, changed in place, changes the fingerprint too.
        cur.execute("update svc_pages.pages set markdown = markdown || ' (changed)' where slug = 'about'")
        conn.commit()
        check(fingerprint()["tables"]["SVC_PAGES.PAGES"] != stored["tables"]["SVC_PAGES.PAGES"],
              "a page's Markdown changed after it changes the pages table's fingerprint")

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
        # Object grants come back with their tables: REPLACE drops each
        # table and creates it again with the dump's grants (#224).
        check(all(restored[k] == stored[k]
                  for k in ("users", "system grants", "schema grants", "object grants", "quotas", "objects")),
              "and so do the users, grants (object grants too), quotas and objects")
        cur.execute(f"revoke inherit privileges on user {ENV['ADMIN_USER']} from db_backup")

    # A migration holds the run lock: try again in 15 minutes.
    handle = cur.var(str)
    cur.execute("begin dbms_lock.allocate_unique('NAMUROH_MIGRATE', :h); end;", h=handle)
    got = cur.var(int)
    cur.execute("begin :r := dbms_lock.request(lockhandle => :h, lockmode => dbms_lock.x_mode, timeout => 5,"
                " release_on_commit => false); end;", r=got, h=handle.getvalue())
    _, outcome = run(conn, "p_bucket_uri => 'none'")
    check(outcome == "retry: a migration or another backup holds the run lock",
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

    # The pre-upgrade backup (ADR 0004, #206), as the deployer runs it.
    KEYCLOAK = "SVC_KEYCLOAK,SVC_KEYCLOAK_APP"

    def pre_upgrade(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "/app/migrate.py", "pre-upgrade-backup", *args],
                              env=os.environ, capture_output=True, text=True, timeout=900)

    got = pre_upgrade()
    check(got.returncode == 1 and "records no version yet: nothing to back up" in got.stderr,
          f"before Keycloak's first owner run, nothing to back up: {got.stderr.strip()}")

    # A stand-in for Keycloak's schema, as its owner run would leave it.
    cur.execute("create table svc_keycloak.migration_model (id varchar2(36) primary key, version varchar2(36),"
                " update_time number(19) default 0 not null)")
    cur.execute("insert into svc_keycloak.migration_model values ('m1', '26.8.2', 1)")
    cur.execute("create table svc_keycloak.user_entity (id varchar2(36) primary key, username varchar2(255),"
                " created_timestamp number(19), attrs clob)")
    cur.execute("insert into svc_keycloak.user_entity select 'u' || level, 'user' || level, level, rpad('x', 5000, 'y')"
                " from dual connect by level <= 50")
    conn.commit()
    # A flashback query, as the fingerprint's, refuses a table made moments
    # before its SCN (ORA-01466); wait until it doesn't, as a real schema,
    # made by an owner run long before, never would.
    for _ in range(60):
        try:
            cur.execute("select current_scn from v$database")
            scn = cur.fetchone()[0]
            for t in ("migration_model", "user_entity"):
                cur.execute(f"select count(*) from svc_keycloak.{t} as of scn :s", s=scn)
            break
        except oracledb.DatabaseError:
            time.sleep(1)

    t0 = time.time()
    got = pre_upgrade()
    found = re.search(r"backed up: DATA_PUMP_DIR, (keycloak-26\.8\.2-\S+)\.dmp", got.stdout)
    check(got.returncode == 0 and found is not None,
          f"a pre-upgrade backup, through the runner, in {time.time() - t0:.0f} s: {got.stdout.strip()} {got.stderr.strip()}")
    if found:
        name = found.group(1)
        cur.execute("select outcome, fingerprint from db_backup.backup_log where name = :n", n=name)
        outcome, fp = cur.fetchone()
        pre = json.loads(fp.read())
        check(outcome == f"done: {name}.dmp, kept in DATA_PUMP_DIR (no bucket)", f"  ... its outcome: {outcome}")
        # Its own migrations' record (svc_keycloak/), and the stand-in's tables.
        check(sorted(pre["tables"]) == ["SVC_KEYCLOAK.MIGRATION_MODEL", "SVC_KEYCLOAK.SCHEMA_MIGRATIONS",
                                        "SVC_KEYCLOAK.USER_ENTITY"]
              and sorted(u.split("|")[0] for u in pre["users"]) == ["SVC_KEYCLOAK", "SVC_KEYCLOAK_APP"]
              and all(g.split("|")[0] in ("SVC_KEYCLOAK", "SVC_KEYCLOAK_APP") for g in pre["schema grants"]),
              f"  ... its fingerprint holds Keycloak's schema and users alone: {sorted(pre['tables'])}, "
              f"{[u.split('|')[0] for u in pre['users']]}")
        cur.execute("select fingerprint from db_backup.backup_log where name not like 'keycloak-%'"
                    " and fingerprint is not null order by started desc fetch first 1 rows only")
        nightly = json.loads(cur.fetchone()[0].read())
        check("SVC_WHOAMI.NOTES" in nightly["tables"], "  ... while the nightly's still holds every schema")
        check(retry_jobs(conn) == [], "  ... and it left no retry job")

        # An "upgrade": the owner run changes a table, adds one, and records
        # its version; a user signs up after the backup.
        cur.execute("alter table svc_keycloak.user_entity add (email varchar2(255))")
        cur.execute("create table svc_keycloak.new_in_upgrade (id number primary key)")
        cur.execute("insert into svc_keycloak.migration_model values ('m2', '26.8.3', 2)")
        cur.execute("delete from svc_keycloak.user_entity where id in ('u1', 'u2')")
        cur.execute("insert into svc_keycloak.user_entity (id, username, created_timestamp) values ('u99', 'late', 99)")
        conn.commit()

        # Rolled back in place, with Keycloak stopped: its schema's tables
        # dropped, since an import replaces only the tables the dump holds,
        # then the owner schema imported. Its runtime user stays as it is.
        cur.execute(f"grant inherit privileges on user {ENV['ADMIN_USER']} to db_backup")
        cur.execute("""begin
                         for t in (select table_name from dba_tables where owner = 'SVC_KEYCLOAK') loop
                           execute immediate 'drop table svc_keycloak."' || t.table_name || '" cascade constraints purge';
                         end loop;
                       end;""")
        state = cur.var(str)
        errors = cur.var(str)
        cur.execute("""declare h number; st varchar2(30); s ku$_status; e varchar2(4000);
                       begin
                         h := dbms_datapump.open('IMPORT', 'SCHEMA');
                         dbms_datapump.add_file(h, :d, 'DATA_PUMP_DIR');
                         dbms_datapump.add_file(h, :l, 'DATA_PUMP_DIR', filetype => dbms_datapump.ku$_file_type_log_file,
                                                reusefile => 1);
                         dbms_datapump.metadata_filter(h, 'SCHEMA_EXPR', 'IN (''SVC_KEYCLOAK'')');
                         dbms_datapump.set_parameter(h, 'TABLE_EXISTS_ACTION', 'REPLACE');
                         dbms_datapump.start_job(h);
                         dbms_datapump.wait_for_job(h, st);
                         :st := st;
                       end;""", d=name + ".dmp", l=name + "-import.log", st=state)
        log = cur.var(oracledb.DB_TYPE_CLOB)
        cur.execute("""declare b bfile := bfilename('DATA_PUMP_DIR', :f); c clob; d integer := 1; s integer := 1;
                         l integer := 0; w integer;
                       begin dbms_lob.createtemporary(c, true); dbms_lob.fileopen(b);
                         dbms_lob.loadclobfromfile(c, b, dbms_lob.lobmaxsize, d, s, 0, l, w);
                         dbms_lob.fileclose(b); :c := c; end;""", f=name + "-import.log", c=log)
        text = log.getvalue().read()
        oras = sorted(set(re.findall(r"ORA-\d{5}", text)))
        check(state.getvalue() == "COMPLETED" and oras == ["ORA-31684"],
              f"rolled back in place: {state.getvalue()}, errors {oras} (ORA-31684: the user exists)")
        out = cur.var(oracledb.DB_TYPE_CLOB)
        cur.execute("begin :o := db_backup.fingerprint(null, :s); end;", o=out, s=KEYCLOAK)
        after = json.loads(out.getvalue().read())
        differ = [k for k in ("tables", "users", "system grants", "schema grants", "quotas", "objects")
                  if after[k] != pre[k]]
        check(not differ, f"  ... and Keycloak's schema matches the backup's fingerprint again; differing: {differ}")
        cur.execute("select max(version) keep (dense_rank last order by update_time) from svc_keycloak.migration_model")
        check(cur.fetchone()[0] == "26.8.2", "  ... at 26.8.2, its version before the upgrade")
        cur.execute(f"revoke inherit privileges on user {ENV['ADMIN_USER']} from db_backup")

    # Not now: the run lock taken, or too few sessions. No retry.
    lock_rc = cur.var(int)
    cur.execute("begin :r := dbms_lock.request(lockhandle => :h, lockmode => dbms_lock.x_mode, timeout => 5,"
                " release_on_commit => false); end;", r=lock_rc, h=handle.getvalue())
    t0 = time.time()
    res = pre_upgrade()
    check(res.returncode == 1 and "failed: a migration or another backup holds the run lock" in res.stderr,
          f"with the run lock taken, it fails at once ({time.time() - t0:.0f} s): {res.stderr.strip()}")
    check(retry_jobs(conn) == [], "  ... with no retry")
    cur.execute("begin :r := dbms_lock.release(:h); end;", r=lock_rc, h=handle.getvalue())
    _, outcome = run(conn, f"p_bucket_uri => 'none', p_min_free => 100000, p_schemas => '{KEYCLOAK}',"
                           " p_prefix => 'pre-upgrade/', p_retry => false")
    check(outcome.startswith("failed:") and outcome.endswith("100000 needed") and retry_jobs(conn) == [],
          f"without room, it fails at once, with no retry: {outcome}")
    _, outcome = run(conn, "p_bucket_uri => 'none', p_schemas => 'SVC_KEYCLOAK,SVC_NOBODY', p_retry => false")
    check(outcome == "failed: not every user listed exists: SVC_KEYCLOAK,SVC_NOBODY", f"a user that doesn't exist: {outcome}")

    # A wait that runs out: it says so, and the backup still finishes.
    res = pre_upgrade("--wait", "0")
    check(res.returncode == 1 and "didn't finish in 0 s" in res.stderr, f"a wait that runs out fails: {res.stderr.strip()}")
    late = re.search(r"name (keycloak-\S+)", res.stderr)
    deadline = time.time() + 300
    while late and time.time() < deadline:
        cur.execute("select outcome from db_backup.backup_log where name = :n and finished is not null", n=late.group(1))
        if row := cur.fetchone():
            check(row[0].startswith("done:"), f"  ... and the backup finishes on its own: {row[0]}")
            break
        time.sleep(2)

    # Back as it was, for the restore check after this.
    for t in ("migration_model", "user_entity"):
        cur.execute(f"drop table svc_keycloak.{t} purge")

print("ALL PASS" if not failures else f"{len(failures)} FAILED")
sys.exit(1 if failures else 0)
