"""S5's tool: back up and restore schemas with Data Pump, from SQL only.

Every step runs over an ordinary database connection, as it must on
Autonomous Database, which gives no access to its file system:
  export   DBMS_DATAPUMP, schema mode, into DATA_PUMP_DIR, at one SCN
  fetch    read a file out of DATA_PUMP_DIR through a BFILE
  put      write a file into a database's DATA_PUMP_DIR with UTL_FILE
  import   DBMS_DATAPUMP, from a file in DATA_PUMP_DIR
  compare  every table's rows, plus users, grants and identity columns
"""

import argparse
import base64
import hashlib
import json
import os
import sys
import time
import urllib.parse
import urllib.request

import oracledb

oracledb.defaults.fetch_lobs = False
oracledb.defaults.fetch_decimals = True

SCHEMAS = ["SVC_GO", "SVC_GO_APP", "SVC_KEYCLOAK", "SVC_KEYCLOAK_APP"]
DATA_SCHEMAS = ["SVC_GO", "SVC_KEYCLOAK"]
DIR = "DATA_PUMP_DIR"
CHUNK = 32767
MARKER = "s5 plaintext marker 7f3a9c"


def connect(which: str, user: str | None = None, password: str | None = None) -> oracledb.Connection:
    """The source's admin is ADMIN on Autonomous Database, SYSTEM locally."""
    if which == "source":
        dsn = os.environ["SOURCE_DSN"]
        user = user or os.environ.get("SOURCE_ADMIN_USER", "system")
        password = password or os.environ.get("SOURCE_ADMIN_PASSWORD") or os.environ["ADMIN_PASSWORD"]
    else:
        dsn = os.environ["TARGET_DSN"]
        user = user or os.environ.get("TARGET_ADMIN_USER", "system")
        password = password or os.environ.get("TARGET_ADMIN_PASSWORD") or os.environ["ADMIN_PASSWORD"]
    return oracledb.connect(user=user, password=password, dsn=dsn)


def schema_list() -> str:
    return ",".join(f"'{s}'" for s in SCHEMAS)


def file_size(cur: oracledb.Cursor, name: str) -> int | None:
    size = cur.var(int)
    exists = cur.var(int)
    cur.execute("""
        declare ex boolean; len number; bs binary_integer;
        begin utl_file.fgetattr(:d, :f, ex, len, bs);
              :exists := case when ex then 1 else 0 end; :len := len; end;""",
                d=DIR, f=name, exists=exists, len=size)
    return size.getvalue() if exists.getvalue() else None


def read_file(cur: oracledb.Cursor, name: str) -> bytes:
    """Reads a file from DATA_PUMP_DIR through a BFILE, a chunk per call."""
    out = bytearray()
    buf = cur.var(oracledb.DB_TYPE_RAW, CHUNK)
    got = cur.var(int)
    while True:
        cur.execute("""
            declare b bfile := bfilename(:d, :f); n integer := :want; r raw(32767);
            begin
              dbms_lob.fileopen(b, dbms_lob.file_readonly);
              begin dbms_lob.read(b, n, :off, r); exception when no_data_found then n := 0; end;
              dbms_lob.fileclose(b);
              :buf := r; :got := n;
            end;""", d=DIR, f=name, want=CHUNK, off=len(out) + 1, buf=buf, got=got)
        n = got.getvalue() or 0
        if n == 0:
            return bytes(out)
        out += buf.getvalue()[:n]


def write_file(cur: oracledb.Cursor, name: str, data: bytes) -> None:
    """Writes a file into DATA_PUMP_DIR with UTL_FILE, a chunk per call."""
    for i in range(0, max(len(data), 1), CHUNK):
        cur.execute("""
            declare f utl_file.file_type;
            begin f := utl_file.fopen(:d, :f, :mode, 32767);
                  utl_file.put_raw(f, :buf, true); utl_file.fclose(f); end;""",
                    d=DIR, f=name, mode="wb" if i == 0 else "ab", buf=data[i:i + CHUNK])


def show_log(cur: oracledb.Cursor, name: str) -> None:
    text = read_file(cur, name).decode(errors="replace")
    for line in text.splitlines():
        if "ORA-" in line or "error" in line.lower() or "completed" in line.lower():
            print(f"  log: {line.strip()[:200]}")


def cmd_seed(args: argparse.Namespace) -> None:
    with connect("source", "svc_go_app", os.environ["SVC_GO_APP_PASSWORD"]) as conn:
        cur = conn.cursor()
        rows = [(f"item {i}",) for i in range(args.rows - 1)] + [(MARKER,)]
        cur.executemany("insert into svc_go.items (note) values (:1)", rows, batcherrors=False)
        conn.commit()
        cur.execute("select count(*), max(id) from svc_go.items")
        print(f"seeded svc_go.items: {cur.fetchone()}")


def cmd_export(args: argparse.Namespace) -> None:
    with connect("source") as conn:
        cur = conn.cursor()
        state = cur.var(str)
        err = cur.var(str, 32767)
        scn = cur.var(int)
        job = f"S5_EXP_{int(time.time())}"
        start = time.monotonic()
        cur.execute("""
            declare h number; st varchar2(30); s number;
            begin
              s := dbms_flashback.get_system_change_number;
              h := dbms_datapump.open('EXPORT', 'SCHEMA', job_name => :job);
              dbms_datapump.add_file(h, :dumpfile, :d, reusefile => 1);
              dbms_datapump.add_file(h, :logfile, :d, filetype => dbms_datapump.ku$_file_type_log_file, reusefile => 1);
              dbms_datapump.metadata_filter(h, 'SCHEMA_LIST', :schemas);
              -- One SCN for every table, so the export is consistent while services run.
              dbms_datapump.set_parameter(h, 'FLASHBACK_SCN', s);
              if :password is not null then
                dbms_datapump.set_parameter(h, 'ENCRYPTION', 'ALL');
                dbms_datapump.set_parameter(h, 'ENCRYPTION_MODE', 'PASSWORD');
                dbms_datapump.set_parameter(h, 'ENCRYPTION_PASSWORD', :password);
              end if;
              if :compress = 1 then dbms_datapump.set_parameter(h, 'COMPRESSION', 'ALL'); end if;
              dbms_datapump.start_job(h);
              dbms_datapump.wait_for_job(h, st);
              :state := st; :scn := s;
            exception when others then
              declare js ku$_status; le ku$_logentry; msg varchar2(32767) := sqlerrm;
              begin
                begin
                  dbms_datapump.get_status(h, dbms_datapump.ku$_status_job_error, 0, st, js);
                  le := js.error;
                  if le is not null then
                    for i in 1 .. le.count loop msg := msg || chr(10) || le(i).logtext; end loop;
                  end if;
                exception when others then null; end;
                begin dbms_datapump.stop_job(h, 1, 0); exception when others then null; end;
                :err := msg; :state := 'FAILED';
              end;
            end;""", job=job, dumpfile=args.file, logfile=args.file + ".log", d=DIR,
                    schemas=schema_list(), password=os.environ["DUMP_PASSWORD"] if args.encrypt else None,
                    compress=1 if args.compress else 0, state=state, scn=scn, err=err)
        took = time.monotonic() - start
        if err.getvalue():
            print(f"export {args.file}: FAILED in {took:.1f} s:\n  " + err.getvalue().replace(chr(10), chr(10) + "  "))
            sys.exit(1)
        size = file_size(cur, args.file)
        print(f"export {args.file}: {state.getvalue()} in {took:.1f} s at SCN {scn.getvalue()}, {size} bytes")
        show_log(cur, args.file + ".log")


def cmd_import(args: argparse.Namespace) -> None:
    with connect("target") as conn:
        cur = conn.cursor()
        state = cur.var(str)
        err = cur.var(str, 32767)
        job = f"S5_IMP_{int(time.time())}"
        start = time.monotonic()
        cur.execute("""
            declare h number; st varchar2(30);
            begin
              h := dbms_datapump.open('IMPORT', 'SCHEMA', job_name => :job);
              dbms_datapump.add_file(h, :dumpfile, :d);
              dbms_datapump.add_file(h, :logfile, :d, filetype => dbms_datapump.ku$_file_type_log_file, reusefile => 1);
              dbms_datapump.metadata_filter(h, 'SCHEMA_LIST', :schemas);
              if :replace = 1 then dbms_datapump.set_parameter(h, 'TABLE_EXISTS_ACTION', 'REPLACE'); end if;
              -- Autonomous Database's tablespace is DATA; Oracle Free's is USERS.
              if :remap is not null then
                dbms_datapump.metadata_remap(h, 'REMAP_TABLESPACE', regexp_substr(:remap, '[^:]+', 1, 1), regexp_substr(:remap, '[^:]+', 1, 2));
              end if;
              if :password is not null then
                dbms_datapump.set_parameter(h, 'ENCRYPTION_PASSWORD', :password);
              end if;
              dbms_datapump.start_job(h);
              dbms_datapump.wait_for_job(h, st);
              :state := st;
            exception when others then
              declare js ku$_status; le ku$_logentry; msg varchar2(32767) := sqlerrm;
              begin
                begin
                  dbms_datapump.get_status(h, dbms_datapump.ku$_status_job_error, 0, st, js);
                  le := js.error;
                  if le is not null then
                    for i in 1 .. le.count loop msg := msg || chr(10) || le(i).logtext; end loop;
                  end if;
                exception when others then null; end;
                begin dbms_datapump.stop_job(h, 1, 0); exception when others then null; end;
                :err := msg; :state := 'FAILED';
              end;
            end;""", job=job, dumpfile=args.file, logfile=args.file + ".imp.log", d=DIR,
                    schemas=",".join(f"'{x}'" for x in args.only.split(",")) if args.only else schema_list(),
                    replace=1 if args.replace else 0,
                    remap=args.remap_tablespace,
                    password=args.password_env and os.environ[args.password_env], state=state, err=err)
        if err.getvalue():
            print(f"import {args.file}: FAILED:\n  " + err.getvalue().replace(chr(10), chr(10) + "  "))
            sys.exit(1)
        print(f"import {args.file}: {state.getvalue()} in {time.monotonic() - start:.1f} s")
        show_log(cur, args.file + ".imp.log")


def cmd_fetch(args: argparse.Namespace) -> None:
    with connect("source") as conn:
        start = time.monotonic()
        data = read_file(conn.cursor(), args.file)
    path = os.path.join("/out", args.file)
    with open(path, "wb") as f:
        f.write(data)
    print(f"fetch {args.file}: {len(data)} bytes in {time.monotonic() - start:.1f} s, "
          f"sha256 {hashlib.sha256(data).hexdigest()[:16]}…, md5 {base64.b64encode(hashlib.md5(data).digest()).decode()}, in plain text: "
          + ", ".join(f"{w.decode()} {data.count(w)}" for w in (MARKER.encode(), b"alice", b"USER_ENTITY", b"CREATE TABLE")))


def cmd_put(args: argparse.Namespace) -> None:
    data = open(os.path.join("/out", args.file), "rb").read()
    with connect("target") as conn:
        cur = conn.cursor()
        start = time.monotonic()
        write_file(cur, args.file, data)
        back = read_file(cur, args.file)
    print(f"put {args.file}: {len(data)} bytes in {time.monotonic() - start:.1f} s, "
          f"read back identical: {back == data}")


def snapshot(which: str) -> dict:
    """Everything compare checks, from one database."""
    snap: dict = {"tables": {}}
    with connect(which) as conn:
        cur = conn.cursor()
        owners = ",".join(f"'{s}'" for s in DATA_SCHEMAS)
        cur.execute(f"select owner, table_name from dba_tables where owner in ({owners}) order by 1, 2")
        for owner, table in cur.fetchall():
            c2 = conn.cursor()
            c2.arraysize = 1000
            c2.execute(f'select * from "{owner}"."{table}"')
            digests = sorted(hashlib.sha256(json.dumps(row, default=str).encode()).digest() for row in c2)
            snap["tables"][f"{owner}.{table}"] = (len(digests), hashlib.sha256(b"".join(digests)).hexdigest())
        users = ",".join(f"'{s}'" for s in SCHEMAS)
        queries = {
            "users": f"select username, account_status, default_tablespace from dba_users where username in ({users}) order by 1",
            "system privileges": f"select grantee, privilege from dba_sys_privs where grantee in ({users}) order by 1, 2",
            "schema privileges": f"select grantee, privilege, schema from dba_schema_privs where grantee in ({users}) order by 1, 2, 3",
            "quotas": f"select username, tablespace_name, max_bytes from dba_ts_quotas where username in ({users}) order by 1, 2",
            "objects": f"select owner, object_type, status, count(*) from dba_objects where owner in ({users}) group by owner, object_type, status order by 1, 2, 3",
        }
        for name, sql in queries.items():
            cur.execute(sql)
            snap[name] = [tuple(r) for r in cur.fetchall()]
        cur.execute(f"""select i.owner, i.table_name, i.column_name, s.last_number
                        from dba_tab_identity_cols i join dba_sequences s
                          on s.sequence_owner = i.owner and s.sequence_name = i.sequence_name
                        where i.owner in ({owners}) order by 1, 2, 3""")
        snap["identity"] = [tuple(r) for r in cur.fetchall()]
    return snap


def cmd_compare(args: argparse.Namespace) -> None:
    a, b = snapshot("source"), snapshot("target")
    if args.remap_tablespace:
        old_ts, new_ts = args.remap_tablespace.split(":")
        for name in ("users", "quotas"):
            a[name] = [tuple(new_ts if v == old_ts else v for v in row) for row in a[name]]
    if args.only:
        for snap in (a, b):
            snap["tables"] = {t: v for t, v in snap["tables"].items() if t.split(".")[0] in args.only.split(",")}
    rows = sum(n for n, _ in a["tables"].values())
    differ = [t for t in sorted(set(a["tables"]) | set(b["tables"])) if a["tables"].get(t) != b["tables"].get(t)]
    print(f"{len(a['tables'])} tables, {rows} rows in the source; {len(b['tables'])} tables in the target")
    for t in differ:
        print(f"  DIFFERS {t}: source {a['tables'].get(t)}, target {b['tables'].get(t)}")
    print(f"{'PASS' if not differ else 'FAIL'} every table's rows identical (count and content hash)")
    for name in ("users", "system privileges", "schema privileges", "quotas", "objects"):
        same = a[name] == b[name]
        print(f"{'PASS' if same else 'FAIL'} {name} identical ({len(a[name])} rows)")
        if not same:
            print(f"  source: {a[name]}\n  target: {b[name]}")
    print(f"INFO identity next values: source {a['identity']}, target {b['identity']}")


def cmd_app_check(args: argparse.Namespace) -> None:
    with connect("source") as conn:
        cur = conn.cursor()
        cur.execute("select max(id) from svc_go.items")
        source_max = cur.fetchone()[0]
    with connect("target", "svc_go_app", os.environ["SVC_GO_APP_PASSWORD"]) as conn:
        cur = conn.cursor()
        new_id = cur.var(int)
        cur.execute("insert into svc_go.items (note) values ('after restore') returning id into :id", id=new_id)
        conn.commit()
        got = new_id.getvalue()[0]
    print(f"{'PASS' if got > source_max else 'FAIL'} the runtime user signs in to the restored database with its "
          f"old password and inserts a row: new id {got}, source's highest {source_max}")


def cmd_signin(args: argparse.Namespace) -> None:
    with connect("source") as conn:
        cur = conn.cursor()
        # S2's realm keeps namuroh_uid as a user attribute; S3's uses the user ID.
        cur.execute("""select coalesce((select to_char(a.value) from svc_keycloak.user_attribute a
                                        where a.user_id = u.id and a.name = 'namuroh_uid'), u.id)
                       from svc_keycloak.user_entity u join svc_keycloak.realm r on r.id = u.realm_id
                       where r.name = 'namuroh' and u.username = 'alice'""")
        alice = cur.fetchone()[0]
    body = urllib.parse.urlencode({
        "grant_type": "password", "client_id": os.environ["CHECK_CLIENT"], "client_secret": os.environ["CHECK_SECRET"],
        "username": "alice", "password": os.environ["TEST_PASSWORD"], "scope": "openid"}).encode()
    try:
        with urllib.request.urlopen(f"{args.url}/realms/namuroh/protocol/openid-connect/token", body, timeout=10) as r:
            token = json.load(r)["access_token"]
    except urllib.error.HTTPError as e:
        print(f"FAIL sign-in at {args.url}: {e.code} {e.read()[:200]!r}")
        sys.exit(1)
    payload = token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    ok = claims.get("namuroh_uid") == alice
    print(f"{'PASS' if ok else 'FAIL'} alice signs in through {args.url}: namuroh_uid {claims.get('namuroh_uid')}, "
          f"alice's namuroh_uid in the source {alice}")


def cmd_writer(args: argparse.Namespace) -> None:
    """Inserts rows one transaction at a time for a while, as a running service would."""
    with connect("source", "svc_go_app", os.environ["SVC_GO_APP_PASSWORD"]) as conn:
        cur = conn.cursor()
        end, n = time.monotonic() + args.seconds, 0
        while time.monotonic() < end:
            cur.execute("insert into svc_go.items (note) values ('written during the export')")
            conn.commit()
            n += 1
        print(f"writer: {n} rows committed in {args.seconds} s")


def cmd_consistent(args: argparse.Namespace) -> None:
    with connect("source") as conn:
        cur = conn.cursor()
        cur.execute(f"select count(*) from svc_go.items as of scn {int(args.scn)}")
        at_scn = cur.fetchone()[0]
        cur.execute("select count(*) from svc_go.items")
        now = cur.fetchone()[0]
    with connect("target") as conn:
        cur = conn.cursor()
        cur.execute("select count(*) from svc_go.items")
        restored = cur.fetchone()[0]
    print(f"{'PASS' if restored == at_scn and now > at_scn else 'FAIL'} the restore holds exactly the rows "
          f"committed by the export's SCN: restored {restored}, source at the SCN {at_scn}, source now {now}")


def cmd_keys(args: argparse.Namespace) -> None:
    kids = []
    for url in args.urls:
        with urllib.request.urlopen(f"{url}/realms/namuroh/protocol/openid-connect/certs", timeout=10) as r:
            kids.append(sorted((k["kid"], k.get("n", k.get("x", ""))[:24]) for k in json.load(r)["keys"]))
    same = all(k == kids[0] for k in kids)
    print(f"{'PASS' if same else 'FAIL'} the restored Keycloak publishes the same signing keys "
          f"({len(kids[0])} keys), so tokens issued before the restore still verify")


EXPORT_BLOCK = """
declare h number; st varchar2(30);
begin
  h := dbms_datapump.open('EXPORT', 'SCHEMA', job_name => '{job}');
  dbms_datapump.add_file(h, '{file}', 'DATA_PUMP_DIR', reusefile => 1);
  dbms_datapump.add_file(h, '{file}.log', 'DATA_PUMP_DIR', filetype => dbms_datapump.ku$_file_type_log_file, reusefile => 1);
  dbms_datapump.metadata_filter(h, 'SCHEMA_LIST', q'[{schemas}]');
  -- One moment for every table; FLASHBACK_TIME needs no grant beyond the Data Pump role.
  dbms_datapump.set_parameter(h, 'FLASHBACK_TIME', 'SYSTIMESTAMP');
  dbms_datapump.start_job(h);
  dbms_datapump.wait_for_job(h, st);
end;"""


def cmd_schedule(args: argparse.Namespace) -> None:
    """Runs the export as a scheduled job owned by db_backup, two ways."""
    with connect("source", "db_backup", os.environ["DB_BACKUP_PASSWORD"]) as conn:
        cur = conn.cursor()
        block = lambda job, f: EXPORT_BLOCK.format(job=job, file=f, schemas=schema_list())
        # A definer-rights procedure: roles are off inside it.
        cur.execute("create or replace procedure backup_definer as begin " + block("S5_SCHED_DEF", "sched-definer.dmp").strip() + " end;")
        cur.execute("create or replace procedure backup_invoker authid current_user as begin " + block("S5_SCHED_INV", "sched-invoker.dmp").strip() + " end;")
        cases = [("PLSQL_BLOCK", block("S5_SCHED_BLK", "sched-block.dmp").strip(), "sched-block.dmp"),
                 ("STORED_PROCEDURE", "BACKUP_DEFINER", "sched-definer.dmp"),
                 ("STORED_PROCEDURE", "BACKUP_INVOKER", "sched-invoker.dmp")]
        for i, (kind, action, f) in enumerate(cases):
            name = f"S5_JOB_{i}"
            cur.execute("begin begin dbms_scheduler.drop_job(:n, true); exception when others then null; end; end;", n=name)
            cur.execute("select systimestamp from dual")
            since = cur.fetchone()[0]
            cur.execute("""begin dbms_scheduler.create_job(job_name => :n, job_type => :k, job_action => :a,
                                 start_date => systimestamp, enabled => true, auto_drop => false); end;""",
                        n=name, k=kind, a=action)
            start = time.monotonic()
            while True:
                cur.execute("select status, error#, additional_info from user_scheduler_job_run_details where job_name = :n and log_date >= :t", n=name, t=since)
                row = cur.fetchone()
                if row or time.monotonic() - start > 300:
                    break
                time.sleep(2)
            status, code, info = row or ("TIMEOUT", None, None)
            size = file_size(cur, f) if status == "SUCCEEDED" else None
            what = action if kind == "STORED_PROCEDURE" else "an anonymous block"
            detail = f"{size} bytes" if size else (info or "")[:300].replace(chr(10), " ")
            print(f"{'PASS' if status == 'SUCCEEDED' else 'INFO'} a scheduled job ({kind}, {what}) as db_backup: "
                  f"{status} in {time.monotonic() - start:.0f} s, {detail}")


def cmd_damage(args: argparse.Namespace) -> None:
    """A bad migration in the target: half of svc_go's rows deleted."""
    with connect("target") as conn:
        cur = conn.cursor()
        cur.execute("delete from svc_go.items where mod(id, 2) = 0")
        n = cur.rowcount
        conn.commit()
    print(f"damage: deleted {n} rows from svc_go.items in the target")


def cmd_probe(args: argparse.Namespace) -> None:
    """What the source offers: version, users, Data Pump roles, grants, storage."""
    with connect("source") as conn:
        cur = conn.cursor()
        def q(label: str, sql: str) -> None:
            try:
                cur.execute(sql)
                print(f"{label}: {[tuple(r) for r in cur.fetchall()]}")
            except oracledb.DatabaseError as e:
                print(f"{label}: {str(e).splitlines()[0]}")
        q("version", "select banner_full from v$version")
        q("user", "select user from dual")
        q("users", "select username from dba_users where username like 'SVC%' or username in ('KEEPALIVE', 'DB_BACKUP') order by 1")
        q("Data Pump roles", "select role from dba_roles where role like '%DATAPUMP%' order by 1")
        q("my Data Pump roles", "select granted_role, admin_option from user_role_privs where granted_role like '%DATAPUMP%' order by 1")
        q("my grantable system privileges", "select privilege from user_sys_privs where admin_option = 'YES' and privilege in "
          "('CREATE SESSION', 'CREATE JOB', 'CREATE TABLE', 'CREATE PROCEDURE') order by 1")
        for role in ("DATAPUMP_CLOUD_EXP", "DATAPUMP_CLOUD_IMP", "DATAPUMP_EXP_FULL_DATABASE"):
            q(f"{role} holds roles", f"select granted_role from dba_role_privs where grantee = '{role}' order by 1")
            q(f"{role} holds privileges", f"select privilege from dba_sys_privs where grantee = '{role}' order by 1")
            q(f"{role} object grants", f"select owner || '.' || table_name || ' ' || privilege from dba_tab_privs where grantee = '{role}' order by 1")
        q("my grants on DATA_PUMP_DIR", "select privilege, grantable from user_tab_privs where table_name = 'DATA_PUMP_DIR'")
        q("DBMS_CLOUD grants to me or PUBLIC", "select grantee, privilege, grantable from dba_tab_privs where table_name = 'DBMS_CLOUD' and grantee in ('ADMIN', 'PUBLIC')")
        q("directories", "select directory_name from dba_directories where directory_name like 'DATA_PUMP%'")
        q("credentials", "select owner, credential_name from dba_credentials order by 1, 2")
        q("schema MB", "select owner, round(sum(bytes) / 1048576, 1) from dba_segments where owner like 'SVC%' group by owner order by 1")
        q("files in DATA_PUMP_DIR", "select object_name, bytes from dbms_cloud.list_files('DATA_PUMP_DIR') order by 1")


def cmd_cleanup(args: argparse.Namespace) -> None:
    """Deletes the dump and log files from the source's DATA_PUMP_DIR."""
    with connect("source") as conn:
        cur = conn.cursor()
        cur.execute("select object_name from dbms_cloud.list_files('DATA_PUMP_DIR') where object_name like '%.dmp%'")
        names = [r[0] for r in cur.fetchall()]
        for n in names:
            cur.execute("begin dbms_cloud.delete_file('DATA_PUMP_DIR', :n); end;", n=n)
        cur.execute("select count(*) from dbms_cloud.list_files('DATA_PUMP_DIR')")
        print(f"cleanup: deleted {len(names)} files from DATA_PUMP_DIR; {cur.fetchone()[0]} left")


RP = "OCI$RESOURCE_PRINCIPAL"

BACKUP_JOB = """
declare
  h number; st varchar2(30); pw varchar2(128); f varchar2(100) := '{file}';
begin
  select secret into pw from backup_secret where name = 'dump';
  h := dbms_datapump.open('EXPORT', 'SCHEMA', job_name => 'S5_BACKUP_JOB');
  dbms_datapump.add_file(h, f, 'DATA_PUMP_DIR', reusefile => 1);
  dbms_datapump.add_file(h, f || '.log', 'DATA_PUMP_DIR', filetype => dbms_datapump.ku$_file_type_log_file, reusefile => 1);
  dbms_datapump.metadata_filter(h, 'SCHEMA_LIST', q'[{schemas}]');
  dbms_datapump.set_parameter(h, 'FLASHBACK_TIME', 'SYSTIMESTAMP');
  dbms_datapump.set_parameter(h, 'COMPRESSION', 'ALL');
  dbms_datapump.set_parameter(h, 'ENCRYPTION', 'ALL');
  dbms_datapump.set_parameter(h, 'ENCRYPTION_MODE', 'PASSWORD');
  dbms_datapump.set_parameter(h, 'ENCRYPTION_PASSWORD', pw);
  dbms_datapump.start_job(h);
  dbms_datapump.wait_for_job(h, st);
  if st != 'COMPLETED' then raise_application_error(-20001, 'export ' || st); end if;
  dbms_cloud.put_object('{rp}', '{uri}' || f, 'DATA_PUMP_DIR', f);
  dbms_cloud.put_object('{rp}', '{uri}' || f || '.log', 'DATA_PUMP_DIR', f || '.log');
  dbms_cloud.delete_file('DATA_PUMP_DIR', f);
  dbms_cloud.delete_file('DATA_PUMP_DIR', f || '.log');
end;"""


def backup_conn() -> oracledb.Connection:
    return connect("source", "db_backup", os.environ["DB_BACKUP_PASSWORD"])


def cmd_set_dump_password(args: argparse.Namespace) -> None:
    """Keeps the dump password where only the backup user (and ADMIN) can read it."""
    with backup_conn() as conn:
        cur = conn.cursor()
        cur.execute("""begin execute immediate 'create table backup_secret (name varchar2(30) primary key, secret varchar2(128) not null)';
                       exception when others then if sqlcode != -955 then raise; end if; end;""")
        cur.execute("merge into backup_secret t using (select 'dump' name from dual) s on (t.name = s.name) "
                    "when matched then update set secret = :p when not matched then insert values ('dump', :p)",
                    p=os.environ["DUMP_PASSWORD"])
        conn.commit()
        print("set-dump-password: stored in db_backup.backup_secret")


def cmd_backup_job(args: argparse.Namespace) -> None:
    """The whole nightly job, run once as a scheduled job: export, upload, delete the local copy."""
    with backup_conn() as conn:
        cur = conn.cursor()
        name = "S5_BACKUP"
        action = BACKUP_JOB.format(file=args.file, schemas=schema_list(), rp=RP, uri=os.environ["BUCKET_URI"]).strip()
        cur.execute("begin begin dbms_scheduler.drop_job(:n, true); exception when others then null; end; end;", n=name)
        cur.execute("select systimestamp from dual")
        since = cur.fetchone()[0]
        cur.execute("""begin dbms_scheduler.create_job(job_name => :n, job_type => 'PLSQL_BLOCK', job_action => :a,
                             start_date => systimestamp, enabled => true, auto_drop => false); end;""", n=name, a=action)
        start = time.monotonic()
        row = None
        while time.monotonic() - start < 900:
            cur.execute("select status, additional_info, run_duration from user_scheduler_job_run_details "
                        "where job_name = :n and log_date >= :t", n=name, t=since)
            row = cur.fetchone()
            if row:
                break
            time.sleep(3)
        status, info, took = row or ("TIMEOUT", None, None)
        print(f"{'PASS' if status == 'SUCCEEDED' else 'FAIL'} the backup job (export encrypted and compressed, upload, "
              f"delete the local copy) as db_backup: {status}, run {took}" + (f": {info[:400]}" if info and status != 'SUCCEEDED' else ""))
        cur.execute("select count(*) from dbms_cloud.list_files('DATA_PUMP_DIR') where object_name like :f || '%'", f=args.file)
        print(f"INFO files left in DATA_PUMP_DIR for {args.file}: {cur.fetchone()[0]}")


def cmd_objects(args: argparse.Namespace) -> None:
    with backup_conn() as conn:
        cur = conn.cursor()
        cur.execute("select object_name, bytes, checksum, last_modified from dbms_cloud.list_objects(:c, :u) order by 1",
                    c=RP, u=os.environ["BUCKET_URI"])
        for name, size, checksum, when in cur.fetchall():
            print(f"object {name}: {size} bytes, checksum {checksum}, {when}")


def cmd_delete_object(args: argparse.Namespace) -> None:
    """The policy grants no delete: the database can't destroy its own backups."""
    with backup_conn() as conn:
        try:
            conn.cursor().execute("begin dbms_cloud.delete_object(:c, :u); end;", c=RP, u=os.environ["BUCKET_URI"] + args.object)
            print(f"FAIL the database deleted {args.object} from the bucket")
        except oracledb.DatabaseError as e:
            print(f"PASS the database can't delete {args.object} from the bucket: {str(e).splitlines()[0][:200]}")


def cmd_download(args: argparse.Namespace) -> None:
    """Copies an object back into DATA_PUMP_DIR, under another name."""
    with backup_conn() as conn:
        cur = conn.cursor()
        start = time.monotonic()
        cur.execute("begin dbms_cloud.get_object(:c, :u, 'DATA_PUMP_DIR', :f); end;",
                    c=RP, u=os.environ["BUCKET_URI"] + args.object, f=args.file)
        print(f"download {args.object} as {args.file}: {file_size(cur, args.file)} bytes in {time.monotonic() - start:.1f} s")


def cmd_target_download(args: argparse.Namespace) -> None:
    """The restore target (an Autonomous Database) fetches a backup from the bucket through its own resource principal."""
    with connect("target") as conn:
        cur = conn.cursor()
        cur.execute("begin dbms_cloud_admin.enable_resource_principal(); end;")
        cur.execute("select count(*) from dba_credentials where credential_name = :c", c=RP)
        print(f"INFO the target's resource principal credential: {'present' if cur.fetchone()[0] else 'missing'}")
        start, last = time.monotonic(), None
        while time.monotonic() - start < 300:  # a new dynamic group can take a minute to apply
            try:
                cur.execute("begin dbms_cloud.get_object(:c, :u, 'DATA_PUMP_DIR', :f); end;",
                            c=RP, u=os.environ["BUCKET_URI"] + args.object, f=args.file)
                print(f"download {args.object} as {args.file} into the target: {file_size(cur, args.file)} bytes, "
                      f"{time.monotonic() - start:.0f} s after the first try")
                return
            except oracledb.DatabaseError as e:
                last = str(e).splitlines()[0][:200]
                time.sleep(15)
        print(f"FAIL the target couldn't download {args.object}: {last}")
        sys.exit(1)


SESSION_SAMPLE = """
select s.type, nvl(s.username, '-') username,
       case when s.program like '%(DM%' then 'Data Pump master'
            when s.program like '%(DW%' then 'Data Pump worker'
            when s.program like '%(J0%' then 'scheduler job'
            when s.type = 'BACKGROUND' then 'background'
            else 'client' end kind,
       count(*)
from v$session s
group by s.type, nvl(s.username, '-'),
         case when s.program like '%(DM%' then 'Data Pump master'
              when s.program like '%(DW%' then 'Data Pump worker'
              when s.program like '%(J0%' then 'scheduler job'
              when s.type = 'BACKGROUND' then 'background'
              else 'client' end"""


def cmd_measure_sessions(args: argparse.Namespace) -> None:
    """Counts the source's sessions while the nightly job runs. ADMIN creates the job in db_backup's schema."""
    with connect("source") as conn:
        cur = conn.cursor()
        def sample() -> dict:
            cur.execute(SESSION_SAMPLE)
            return {(t, u, k): n for t, u, k, n in cur.fetchall()}
        def users(snap: dict) -> int:
            return sum(n for (t, _, _), n in snap.items() if t == "USER")
        for q in ("select name, value from v$parameter where name in ('sessions', 'processes', 'parallel_max_servers') order by 1",
                  "select resource_name, current_utilization, max_utilization, limit_value from v$resource_limit "
                  "where resource_name in ('sessions', 'processes') order by 1"):
            try:
                cur.execute(q)
                print(f"INFO {[tuple(r) for r in cur.fetchall()]}")
            except oracledb.DatabaseError as e:
                print(f"INFO {q.split()[3]}: {str(e).splitlines()[0]}")
        base = sample()
        print(f"INFO before the job: {users(base)} user sessions (this one included): "
              + ", ".join(f"{u}/{k} {n}" for (t, u, k), n in sorted(base.items()) if t == "USER"))
        name = "DB_BACKUP.S5_SESSIONS"
        action = BACKUP_JOB.format(file=args.file, schemas=schema_list(), rp=RP, uri=os.environ["BUCKET_URI"]).strip()
        action = action.replace("'S5_BACKUP_JOB'", "'S5_SESSIONS_JOB'")
        cur.execute("begin begin dbms_scheduler.drop_job(:n, true); exception when others then null; end; end;", n=name)
        cur.execute("select systimestamp from dual")
        since = cur.fetchone()[0]
        cur.execute("""begin dbms_scheduler.create_job(job_name => :n, job_type => 'PLSQL_BLOCK', job_action => :a,
                             start_date => systimestamp, enabled => true, auto_drop => false); end;""", n=name, a=action)
        peak, peak_snap, samples, start = 0, base, 0, time.monotonic()
        while time.monotonic() - start < 900:
            snap = sample()
            samples += 1
            if users(snap) > peak:
                peak, peak_snap = users(snap), snap
            cur.execute("select status, run_duration from dba_scheduler_job_run_details "
                        "where owner = 'DB_BACKUP' and job_name = 'S5_SESSIONS' and log_date >= :t", t=since)
            row = cur.fetchone()
            if row:
                break
            time.sleep(0.5)
        status, took = row or ("TIMEOUT", None)
        print(f"{'PASS' if status == 'SUCCEEDED' else 'FAIL'} the nightly job as db_backup: {status}, run {took}, {samples} samples")
        print(f"INFO peak during the job: {peak} user sessions, {peak - users(base)} more than before: "
              + ", ".join(f"{u}/{k} {n}" for (t, u, k), n in sorted(peak_snap.items()) if t == "USER"))
        print(f"INFO after the job: {users(sample())} user sessions")


def cmd_session_limit(args: argparse.Namespace) -> None:
    """Opens sessions until the source refuses one, then runs an export job with none free and with 2 free."""
    mon = connect("source")
    cur = mon.cursor()
    def users() -> dict:
        cur.execute(SESSION_SAMPLE)
        return {(u, k): n for t, u, k, n in cur.fetchall() if t == "USER"}
    def show(snap: dict) -> str:
        return f"{sum(snap.values())} user sessions: " + ", ".join(f"{u}/{k} {n}" for (u, k), n in sorted(snap.items()))
    print(f"INFO before: {show(users())}")
    cur.execute("select name, value from v$parameter where name in ('job_queue_processes') order by 1")
    print(f"INFO {[tuple(r) for r in cur.fetchall()]}")
    held, err, start = [], None, time.monotonic()
    while len(held) < (0 if args.control else 45):
        try:
            held.append(connect("source"))
        except oracledb.DatabaseError as e:
            err = str(e).splitlines()[0]
            break
    print(f"INFO opened {len(held)} more sessions in {time.monotonic() - start:.0f} s, then: {err or 'no refusal by 45'}")
    print(f"INFO at the limit: {show(users())}")
    name, f = "DB_BACKUP.S5_LIMIT", "limit.dmp"
    action = EXPORT_BLOCK.format(job="S5_LIMIT_DP", file=f, schemas=schema_list()).strip()
    cur.execute("begin begin dbms_scheduler.drop_job(:n, true); exception when others then null; end; end;", n=name)
    cur.execute("select systimestamp from dual")
    since = cur.fetchone()[0]
    cur.execute("""begin dbms_scheduler.create_job(job_name => :n, job_type => 'PLSQL_BLOCK', job_action => :a,
                         start_date => systimestamp, enabled => true, auto_drop => false); end;""", n=name, a=action)
    def job() -> tuple:
        cur.execute("select state, run_count, failure_count from dba_scheduler_jobs where owner = 'DB_BACKUP' and job_name = 'S5_LIMIT'")
        state = cur.fetchone()
        cur.execute("select status, error#, substr(additional_info, 1, 300) from dba_scheduler_job_run_details "
                    "where owner = 'DB_BACKUP' and job_name = 'S5_LIMIT' and log_date >= :t order by log_date", t=since)
        return state, cur.fetchall()
    phases = ((("control", 0, 240),) if args.control else
              (("none free", 0, 60), ("all free", len(held), args.wait_after)) if args.wait_after else
              (("none free", 0, 60), ("2 free", 2, 240), ("all free", len(held), 240)))
    for phase, free, wait in phases:
        for c in held[:free]:
            c.close()
        held = held[free:]
        t0 = time.monotonic()
        peak = {}
        while time.monotonic() - t0 < wait:
            snap = users()
            if sum(snap.values()) > sum(peak.values()):
                peak = snap
            state, runs = job()
            if runs:
                break
            time.sleep(1 if wait <= 240 else 10)
        print(f"INFO job, {phase}: state {state}, runs {[(r[0], r[1], (r[2] or '').replace(chr(10), ' ')) for r in runs]} "
              f"after {time.monotonic() - t0:.0f} s; peak {show(peak)}")
        if runs:
            break
    cur.execute("select count(*) from dba_datapump_jobs where job_name = 'S5_LIMIT_DP'")
    print(f"INFO Data Pump jobs left named S5_LIMIT_DP: {cur.fetchone()[0]}")
    for c in held:
        c.close()
    cur.execute("begin begin dbms_scheduler.drop_job(:n, true); exception when others then null; end; end;", n=name)
    for n in (f, f + ".log"):
        cur.execute("begin dbms_cloud.delete_file('DATA_PUMP_DIR', :n); exception when others then null; end;", n=n)
    print(f"INFO after: {show(users())}")
    mon.close()


def cmd_profile_limit(args: argparse.Namespace) -> None:
    """Checks that a profile's SESSIONS_PER_USER caps one user's sessions, with a throwaway user."""
    import secrets
    pw = "S5a" + secrets.token_hex(8) + "x9Z"
    with connect("source") as conn:
        cur = conn.cursor()
        cur.execute("select value from v$parameter where name = 'resource_limit'")
        print(f"INFO resource_limit = {cur.fetchone()[0]}")
        for q in ("drop user s5_limit cascade", "drop profile s5_two cascade"):
            try:
                cur.execute(q)
            except oracledb.DatabaseError:
                pass
        cur.execute("create profile s5_two limit sessions_per_user 2")
        cur.execute(f'create user s5_limit identified by "{pw}" profile s5_two')
        cur.execute("grant create session to s5_limit")
        held, err = [], None
        while len(held) < 5:
            try:
                held.append(connect("source", "s5_limit", pw))
            except oracledb.DatabaseError as e:
                err = str(e).splitlines()[0]
                break
        print(f"{'PASS' if len(held) == 2 and err else 'FAIL'} a profile with SESSIONS_PER_USER 2: "
              f"{len(held)} sessions opened, then {err or 'no refusal by 5'}")
        for c in held:
            c.close()
        cur.execute("drop user s5_limit cascade")
        cur.execute("drop profile s5_two cascade")
        print("INFO dropped the user and the profile")


def cmd_backup_cap(args: argparse.Namespace) -> None:
    """Caps db_backup's sessions with a profile, then runs an export job in its schema (created by ADMIN)."""
    mon = connect("source")
    cur = mon.cursor()
    cur.execute("select profile from dba_users where username = 'DB_BACKUP'")
    before = cur.fetchone()[0]
    f = "cap.dmp"
    try:
        cur.execute(f"create profile s5_backup_cap limit sessions_per_user {int(args.cap)}")
        cur.execute("alter user db_backup profile s5_backup_cap")
        action = EXPORT_BLOCK.format(job="S5_CAP_DP", file=f, schemas=schema_list()).strip()
        cur.execute("select systimestamp from dual")
        since = cur.fetchone()[0]
        cur.execute("""begin dbms_scheduler.create_job(job_name => 'DB_BACKUP.S5_CAP', job_type => 'PLSQL_BLOCK', job_action => :a,
                             start_date => systimestamp, enabled => true, auto_drop => false); end;""", a=action)
        peak, row, t0 = {}, None, time.monotonic()
        while time.monotonic() - t0 < 300:
            cur.execute(SESSION_SAMPLE)
            snap = {(u, k): n for t, u, k, n in cur.fetchall() if t == "USER"}
            if sum(snap.values()) > sum(peak.values()):
                peak = snap
            cur.execute("select status, error#, substr(additional_info, 1, 400) from dba_scheduler_job_run_details "
                        "where owner = 'DB_BACKUP' and job_name = 'S5_CAP' and log_date >= :t", t=since)
            row = cur.fetchone()
            if row:
                break
            time.sleep(0.5)
        status, code, info = row or ("TIMEOUT", None, None)
        print(f"INFO db_backup capped at {args.cap}: job {status} (error {code}) after {time.monotonic() - t0:.0f} s; "
              f"{(info or '').replace(chr(10), ' ')}")
        print("INFO peak: " + ", ".join(f"{u}/{k} {n}" for (u, k), n in sorted(peak.items())))
    finally:
        cur.execute("begin begin dbms_scheduler.drop_job('DB_BACKUP.S5_CAP', true); exception when others then null; end; end;")
        cur.execute(f"alter user db_backup profile {before}")
        cur.execute("begin execute immediate 'drop profile s5_backup_cap cascade'; exception when others then null; end;")
        for n in (f, f + ".log"):
            cur.execute("begin dbms_cloud.delete_file('DATA_PUMP_DIR', :n); exception when others then null; end;", n=n)
        cur.execute("select profile from dba_users where username = 'DB_BACKUP'")
        print(f"INFO db_backup's profile back to {cur.fetchone()[0]}")
        mon.close()

def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(required=True)
    s = sub.add_parser("seed"); s.add_argument("rows", type=int); s.set_defaults(f=cmd_seed)
    s = sub.add_parser("export"); s.add_argument("file"); s.add_argument("--encrypt", action="store_true")
    s.add_argument("--compress", action="store_true"); s.set_defaults(f=cmd_export)
    s = sub.add_parser("import"); s.add_argument("file"); s.add_argument("--password-env")
    s.add_argument("--only"); s.add_argument("--replace", action="store_true")
    s.add_argument("--remap-tablespace", help="FROM:TO")
    s.set_defaults(f=cmd_import)
    s = sub.add_parser("fetch"); s.add_argument("file"); s.set_defaults(f=cmd_fetch)
    s = sub.add_parser("put"); s.add_argument("file"); s.set_defaults(f=cmd_put)
    s = sub.add_parser("compare"); s.add_argument("--only"); s.add_argument("--remap-tablespace", help="FROM:TO")
    s.set_defaults(f=cmd_compare)
    s = sub.add_parser("app-check"); s.set_defaults(f=cmd_app_check)
    s = sub.add_parser("writer"); s.add_argument("seconds", type=int); s.set_defaults(f=cmd_writer)
    s = sub.add_parser("consistent"); s.add_argument("scn"); s.set_defaults(f=cmd_consistent)
    s = sub.add_parser("keys"); s.add_argument("urls", nargs="+"); s.set_defaults(f=cmd_keys)
    s = sub.add_parser("set-dump-password"); s.set_defaults(f=cmd_set_dump_password)
    s = sub.add_parser("backup-job"); s.add_argument("file"); s.set_defaults(f=cmd_backup_job)
    s = sub.add_parser("objects"); s.set_defaults(f=cmd_objects)
    s = sub.add_parser("delete-object"); s.add_argument("object"); s.set_defaults(f=cmd_delete_object)
    s = sub.add_parser("download"); s.add_argument("object"); s.add_argument("file"); s.set_defaults(f=cmd_download)
    s = sub.add_parser("target-download"); s.add_argument("object"); s.add_argument("file"); s.set_defaults(f=cmd_target_download)
    s = sub.add_parser("measure-sessions"); s.add_argument("file"); s.set_defaults(f=cmd_measure_sessions)
    s = sub.add_parser("session-limit"); s.add_argument("--control", action="store_true"); s.add_argument("--wait-after", type=int, default=0); s.set_defaults(f=cmd_session_limit)
    s = sub.add_parser("profile-limit"); s.set_defaults(f=cmd_profile_limit)
    s = sub.add_parser("backup-cap"); s.add_argument("cap"); s.set_defaults(f=cmd_backup_cap)
    s = sub.add_parser("cleanup"); s.set_defaults(f=cmd_cleanup)
    s = sub.add_parser("probe"); s.set_defaults(f=cmd_probe)
    s = sub.add_parser("damage"); s.set_defaults(f=cmd_damage)
    s = sub.add_parser("schedule"); s.set_defaults(f=cmd_schedule)
    s = sub.add_parser("signin"); s.add_argument("url"); s.set_defaults(f=cmd_signin)
    args = p.parse_args()
    args.f(args)


if __name__ == "__main__":
    main()
