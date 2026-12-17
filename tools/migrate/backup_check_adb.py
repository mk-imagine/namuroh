"""The nightly backup on Autonomous Database (ADR 0009, #94, #49): what
Oracle Free can't show (backup_check.py has the rest). Run by hand against
namuroh-dev, never production, with the migrations applied there:

  docker build -q --build-context migrations=migrations -t namuroh-migrate tools/migrate
  docker run --rm --env-file <admin.env> --env-file <migrate.env> \
    -v "$PWD/tools/migrate/backup_check_adb.py:/check.py:ro" --entrypoint python namuroh-migrate /check.py

admin.env holds DB_DSN, ADMIN_USER and ADMIN_PASSWORD; migrate.env the
MIG_ settings the migrations were applied with, MIG_BACKUP_BUCKET_URI,
MIG_BACKUP_DUMP_PASSWORD and MIG_BACKUP_DUMP_VERSION among them. Each run leaves one backup in the
bucket, and one note in svc_whoami.notes the first time.

It checks, through one run as the nightly job runs it:
- the dump is uploaded under nightly/, and under monthly/ only if the
  month has none yet; its local copies are deleted;
- it names the dump password's version (#169): <name>.version beside it,
  and backup_log's password_version, both MIG_BACKUP_DUMP_VERSION;
- its header says compressed and encrypted, metadata and data;
- fetched back, it can't be read without the dump password, and can with it;
- the database can't overwrite or delete a backup (#49);
- the pre-upgrade backup of Keycloak's schema (#206), through the runner as
  the deployer runs it, which checks what it uploaded itself: under
  pre-upgrade/ alone, with its .log, .json and .version, no local copies;
  encrypted, and with the dump password, Keycloak's users and no other.
  It needs Keycloak's schema, as namuroh-dev's owner run left it.
"""

import os
import re
import subprocess
import sys
import time

import oracledb

BUCKET = os.environ["MIG_BACKUP_BUCKET_URI"]
DUMP_PW = os.environ["MIG_BACKUP_DUMP_PASSWORD"]
DUMP_VERSION = int(os.environ["MIG_BACKUP_DUMP_VERSION"])
MARKER = ("00000000-0000-4000-8000-000000000000", "backup check marker")
failures: list[str] = []


def check(ok: bool, what: str) -> None:
    print(f"{'PASS' if ok else 'FAIL'} {what}", flush=True)
    if not ok:
        failures.append(what)


def read_file(cur: oracledb.Cursor, name: str) -> str:
    out = cur.var(oracledb.DB_TYPE_CLOB)
    cur.execute("""declare b bfile := bfilename('DATA_PUMP_DIR', :f); c clob; d integer := 1; s integer := 1;
                     l integer := 0; w integer;
                   begin dbms_lob.createtemporary(c, true); dbms_lob.fileopen(b);
                     dbms_lob.loadclobfromfile(c, b, dbms_lob.lobmaxsize, d, s, 0, l, w);
                     dbms_lob.fileclose(b); :c := c; end;""", f=name, c=out)
    return out.getvalue().read()


def sqlfile(cur: oracledb.Cursor, dump: str, out: str, password: str | None) -> str:
    """Reads the dump's DDL into a SQL file, changing nothing in the
    database. Returns COMPLETED, or why Data Pump refused (its job's
    errors: the exception alone says only ORA-39002)."""
    result = cur.var(oracledb.DB_TYPE_CLOB)
    cur.execute("""declare h number; js varchar2(30); st ku$_status; s clob;
                   begin
                     h := dbms_datapump.open('SQL_FILE', 'FULL');
                     dbms_datapump.add_file(h, :d, 'DATA_PUMP_DIR');
                     dbms_datapump.add_file(h, :o, 'DATA_PUMP_DIR', filetype => dbms_datapump.ku$_file_type_sql_file,
                                            reusefile => 1);
                     if :p is not null then dbms_datapump.set_parameter(h, 'ENCRYPTION_PASSWORD', :p); end if;
                     begin
                       dbms_datapump.start_job(h);
                       dbms_datapump.wait_for_job(h, js);
                       s := js;
                     exception when others then
                       s := sqlerrm || chr(10);
                       dbms_datapump.get_status(h, dbms_datapump.ku$_status_job_error, -1, js, st);
                       if st.error is not null then
                         for i in 1 .. st.error.count loop s := s || st.error(i).logtext || chr(10); end loop;
                       end if;
                       begin dbms_datapump.detach(h); exception when others then null; end;
                     end;
                     :r := s;
                   end;""", d=dump, o=out, p=password, r=result)
    return result.getvalue().read().strip()


def delete_local(cur: oracledb.Cursor, *names: str) -> None:
    for f in names:
        try:
            cur.execute("begin dbms_cloud.delete_file('DATA_PUMP_DIR', :f); end;", f=f)
        except oracledb.DatabaseError:
            pass


with oracledb.connect(user=os.environ["ADMIN_USER"], password=os.environ["ADMIN_PASSWORD"],
                      dsn=os.environ["DB_DSN"]) as conn:
    cur = conn.cursor()

    # A row for a restore drill to find.
    cur.execute("select count(*) from svc_whoami.notes where owner_uid = :u", u=MARKER[0])
    if cur.fetchone()[0] == 0:
        cur.execute("insert into svc_whoami.notes (owner_uid, text) values (:u, :t)", u=MARKER[0], t=MARKER[1])
        conn.commit()

    cur.execute("""select count(*) from dbms_cloud.list_objects('OCI$RESOURCE_PRINCIPAL', :b)
                    where object_name like 'monthly/namuroh-' || to_char(sys_extract_utc(systimestamp), 'YYYY-MM') || '-%.dmp'""",
                b=BUCKET)
    month_had_one = cur.fetchone()[0] > 0

    # One run, as the nightly job runs: a job owned by db_backup.
    cur.execute("select count(*) from db_backup.backup_log where finished is not null")
    before = cur.fetchone()[0]
    t0 = time.time()
    cur.execute("""begin dbms_scheduler.create_job(job_name => 'DB_BACKUP.' || dbms_scheduler.generate_job_name('CHECK_'),
                     job_type => 'PLSQL_BLOCK', job_action => :a, enabled => true, auto_drop => true); end;""",
                a="begin db_backup.nightly_backup(p_bucket_uri => " + "'" + BUCKET.replace("'", "''") + "'); end;")
    row = None
    while row is None and time.time() - t0 < 1200:
        time.sleep(5)
        cur.execute("select count(*) from db_backup.backup_log where finished is not null")
        if cur.fetchone()[0] > before:
            cur.execute("""select name, outcome from db_backup.backup_log
                            where finished is not null order by started desc fetch first 1 rows only""")
            row = cur.fetchone()
    if row is None:
        check(False, "the run finished within 20 minutes")
        sys.exit(1)
    name, outcome = row
    want = f"done: nightly/{name}.dmp" + ("" if month_had_one else ", and monthly/")
    check(outcome == want, f"a run as db_backup, in {time.time() - t0:.0f} s: {outcome}")

    cur.execute("""select object_name, bytes from dbms_cloud.list_objects('OCI$RESOURCE_PRINCIPAL', :b)
                    where object_name like '%/' || :n || '.%' order by 1""", b=BUCKET, n=name)
    objects = dict(cur.fetchall())
    for k, v in objects.items():
        print(f"     {k}: {v} bytes")
    check(f"nightly/{name}.dmp" in objects, "the dump is in the bucket under nightly/")
    check((f"monthly/{name}.dmp" in objects) != month_had_one,
          "and under monthly/ only as the month's first" + (" (the month had one)" if month_had_one else ""))
    cur.execute("select count(*) from table(dbms_cloud.list_files('DATA_PUMP_DIR')) where object_name like :n || '%'",
                n=name)
    check(cur.fetchone()[0] == 0, "its local copies are deleted from DATA_PUMP_DIR")

    # The password's version (#169), beside the dump and in backup_log.
    for folder in ["nightly"] + ([] if month_had_one else ["monthly"]):
        label = None
        if f"{folder}/{name}.version" in objects:
            label = cur.callfunc("dbms_cloud.get_object", oracledb.DB_TYPE_BLOB,
                                 ["OCI$RESOURCE_PRINCIPAL", f"{BUCKET}{folder}/{name}.version"]).read().decode()
        check(label == str(DUMP_VERSION), f"{folder}/{name}.version names the dump password's version: {label!r}")
    cur.execute("select password_version from db_backup.backup_log where name = :n", n=name)
    check(cur.fetchone() == (DUMP_VERSION,), f"and backup_log does too: {DUMP_VERSION}")

    # Fetched back, as a restore would.
    local = f"check-{name}.dmp"
    cur.execute("""begin dbms_cloud.get_object(credential_name => 'OCI$RESOURCE_PRINCIPAL', object_uri => :u,
                     directory_name => 'DATA_PUMP_DIR', file_name => :f); end;""",
                u=f"{BUCKET}nightly/{name}.dmp", f=local)
    try:
        # The header's items (DBMS_DATAPUMP.GET_DUMPFILE_INFO): 14 and 18,
        # metadata and data compressed; 19 and 20, metadata and data
        # encrypted.
        info = cur.var(oracledb.DB_TYPE_CLOB)
        cur.execute("""declare t ku$_dumpfile_info; ft number; s clob := '';
                       begin dbms_datapump.get_dumpfile_info(:f, 'DATA_PUMP_DIR', t, ft);
                         for i in 1 .. t.count loop
                           if t(i).item_code in (14, 18, 19, 20) then s := s || t(i).item_code || '=' || t(i).value || ' '; end if;
                         end loop;
                         :s := s; end;""", f=local, s=info)
        header = dict(p.split("=", 1) for p in info.getvalue().read().split())
        check(header.get("14") == "1" and header.get("18") == "1", f"its header says compressed: {header}")
        check(header.get("19") == "1" and header.get("20") == "1", "and encrypted, metadata and data")

        refused = sqlfile(cur, local, "check-nopw.sql", None)
        check("ORA-39174" in refused, f"without the dump password it can't be read: {refused.splitlines()[-1]}")
        state = sqlfile(cur, local, "check-pw.sql", DUMP_PW)
        ddl = read_file(cur, "check-pw.sql") if state == "COMPLETED" else ""
        check(state == "COMPLETED" and 'CREATE TABLE "SVC_WHOAMI"."NOTES"' in ddl and 'CREATE USER "SVC_KEYCLOAK"' in ddl,
              f"with it, it reads back, every schema: {state.splitlines()[-1]}")

        # #49: what the database wrote, it can't replace or remove.
        try:
            cur.execute("""begin dbms_cloud.put_object(credential_name => 'OCI$RESOURCE_PRINCIPAL', object_uri => :u,
                             directory_name => 'DATA_PUMP_DIR', file_name => :f); end;""",
                        u=f"{BUCKET}nightly/{name}.dmp", f=local)
            check(False, "an overwrite of a backup is refused: it was allowed")
        except oracledb.DatabaseError as e:
            check(True, f"an overwrite of a backup is refused: {str(e).splitlines()[0][:60]}")
        try:
            cur.execute("begin dbms_cloud.delete_object(credential_name => 'OCI$RESOURCE_PRINCIPAL', object_uri => :u); end;",
                        u=f"{BUCKET}nightly/{name}.log")
            check(False, "a delete of a backup is refused: it was allowed")
        except oracledb.DatabaseError as e:
            check(True, f"a delete of a backup is refused: {str(e).splitlines()[0][:60]}")
    finally:
        delete_local(cur, local, "check-nopw.sql", "check-pw.sql")

    # The pre-upgrade backup (#206), as the deployer runs it.
    t0 = time.time()
    got = subprocess.run([sys.executable, "/app/migrate.py", "pre-upgrade-backup"], capture_output=True, text=True,
                         timeout=900)
    found = re.search(r"backed up: pre-upgrade/(keycloak-\S+)\.dmp", got.stdout)
    check(got.returncode == 0 and found is not None,
          f"a pre-upgrade backup, in {time.time() - t0:.0f} s, its own checks passed: {got.stdout.strip()} {got.stderr.strip()}")
    if found:
        pre = found.group(1)
        cur.execute("""select object_name from dbms_cloud.list_objects('OCI$RESOURCE_PRINCIPAL', :b)
                        where object_name like '%/' || :n || '.%' order by 1""", b=BUCKET, n=pre)
        names = [r[0] for r in cur.fetchall()]
        check(names == [f"pre-upgrade/{pre}.{x}" for x in ("dmp", "json", "log", "version")],
              f"  ... under pre-upgrade/ alone, with its log, fingerprint and version: {names}")
        cur.execute("select count(*) from table(dbms_cloud.list_files('DATA_PUMP_DIR')) where object_name like :n || '%'",
                    n=pre)
        check(cur.fetchone()[0] == 0, "  ... no local copies left")
        local = f"check-{pre}.dmp"
        cur.execute("""begin dbms_cloud.get_object(credential_name => 'OCI$RESOURCE_PRINCIPAL', object_uri => :u,
                         directory_name => 'DATA_PUMP_DIR', file_name => :f); end;""",
                    u=f"{BUCKET}pre-upgrade/{pre}.dmp", f=local)
        try:
            refused = sqlfile(cur, local, "check-pre-nopw.sql", None)
            check("ORA-39174" in refused, "  ... unreadable without the dump password")
            state = sqlfile(cur, local, "check-pre-pw.sql", DUMP_PW)
            ddl = read_file(cur, "check-pre-pw.sql") if state == "COMPLETED" else ""
            check(state == "COMPLETED" and 'CREATE USER "SVC_KEYCLOAK"' in ddl and 'CREATE USER "SVC_KEYCLOAK_APP"' in ddl
                  and '"SVC_WHOAMI"' not in ddl, f"  ... readable with it: Keycloak's users, and no other: {state.splitlines()[-1]}")
        finally:
            delete_local(cur, local, "check-pre-nopw.sql", "check-pre-pw.sql")

print("ALL PASS" if not failures else f"{len(failures)} FAILED")
sys.exit(1 if failures else 0)
