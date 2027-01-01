"""A restore into a fresh database, on Oracle Free (ADR 0009, #52), run by
apply-check.sh after the real migrations, in the runner's image:
1. a nightly backup run exports every SVC_ schema, with its fingerprint;
2. the database is made fresh again: every SVC_ user, db_backup, the
   profiles and ADMIN's record of the admin folder dropped;
3. the admin folder alone runs (migrate.py apply --admin-only), making what
   a dump doesn't carry: the profiles, db_backup, and ADMIN's record; and
   stores the dump password with its version (#169);
4. the import brings back the schemas, each with its own record; its only
   errors are ORA-31684, one per service user the admin folder made;
5. the copy matches the backup's fingerprint, and whoami's, the pages
   service's, quake watch's and the lottery's runtime users sign in:
   whoami's adds and reads a note, pages' reads and writes a page, quake
   watch's reads and writes quakes and feed_state (each rolled back), the
   lottery's reads its rules and can't write or lock them, writes its
   feed_state and jackpots (rolled back) and can't delete from either, and
   none can touch its schema's migration history (#224);
6. a full migration run then finds nothing to apply.
The drill does the same on Autonomous Database, monthly (deploy/deployer/
drill.py). Destructive: only for apply-check.sh's throwaway database.
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, "/app")  # rules, for secrets given as files
import oracledb  # noqa: E402
import rules  # noqa: E402

ENV = rules.with_secret_files(os.environ)
MIGRATIONS = Path("/migrations")
failures: list[str] = []


def check(ok: bool, what: str) -> None:
    print(f"{'PASS' if ok else 'FAIL'} {what}", flush=True)
    if not ok:
        failures.append(what)


def admin() -> oracledb.Connection:
    return oracledb.connect(user=ENV["ADMIN_USER"], password=ENV["ADMIN_PASSWORD"], dsn=ENV["DB_DSN"])


def migrate(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "/app/migrate.py", *args, str(MIGRATIONS)],
                          env=os.environ, capture_output=True, text=True, timeout=600)


def backup(cur) -> tuple[str, str, dict]:
    """One run as the nightly job runs: a scheduler job owned by db_backup."""
    cur.execute("select count(*) from db_backup.backup_log where finished is not null")
    before = cur.fetchone()[0]
    cur.execute("""begin dbms_scheduler.create_job(job_name => 'DB_BACKUP.' || dbms_scheduler.generate_job_name('RESTORE_'),
                     job_type => 'PLSQL_BLOCK', job_action => q'[begin db_backup.nightly_backup(p_bucket_uri => 'none'); end;]',
                     enabled => true, auto_drop => true); end;""")
    t = time.time()
    while time.time() - t < 300:
        cur.execute("select count(*) from db_backup.backup_log where finished is not null")
        if cur.fetchone()[0] > before:
            break
        time.sleep(2)
    cur.execute("""select name, outcome, fingerprint from db_backup.backup_log where finished is not null
                   order by finished desc fetch first 1 rows only""")
    name, outcome, fp = cur.fetchone()
    return name, outcome, json.loads(fp.read()) if fp else {}


def created(kind: str) -> list[str]:
    """What the admin folder creates of a kind (user, profile), by name."""
    out = []
    for f in sorted((MIGRATIONS / rules.ADMIN_FOLDER).glob("*.sql")):
        m = re.search(rf"^\s*create\s+{kind}\s+(\w+)", f.read_text(), re.I | re.M)
        if m:
            out.append(m.group(1).upper())
    return out


def history_refused(c: oracledb.Connection, who: str, schema: str) -> None:
    """A runtime user can neither read nor write its schema's migration
    history: it has no grant on it at all, so Oracle says it doesn't exist
    (#224). Rolled back, so a grant that lets a write through changes
    nothing."""
    with c.cursor() as cur:
        for what, sql in (("read", f"select count(*) from {schema}.schema_migrations"),
                          ("insert into", f"insert into {schema}.schema_migrations (filename, sha256)"
                                          " values ('999_ahead.sql', 'x')"),
                          ("update", f"update {schema}.schema_migrations set sha256 = 'x'"),
                          ("delete from", f"delete from {schema}.schema_migrations")):
            try:
                cur.execute(sql)
                check(False, f"{who} runtime user can't {what} its schema's migration history: it could")
            except oracledb.DatabaseError as e:
                first = str(e).splitlines()[0]
                check(first.startswith("ORA-00942"), f"{who} runtime user can't {what} its schema's migration history: {first}")
        c.rollback()


def profiles() -> list[str]:
    return created("profile")


def make_fresh(cur) -> None:
    # Every user the admin folder makes, such as the keep-alive's: a fresh
    # database has none of them, and each holds its profile.
    cur.execute("select username from dba_users where username like 'SVC\\_%' escape '\\' or username = 'DB_BACKUP'")
    for u in sorted({u for (u,) in cur.fetchall()} | set(created("user"))):
        cur.execute(f'drop user if exists "{u}" cascade')
    for p in profiles():
        cur.execute(f"drop profile {p}")
    cur.execute("drop table if exists schema_migrations purge")


def import_dump(cur, name: str) -> tuple[str, str]:
    state = cur.var(str)
    cur.execute("""declare h number; st varchar2(30);
                   begin
                     h := dbms_datapump.open('IMPORT', 'FULL');
                     dbms_datapump.add_file(h, :d, 'DATA_PUMP_DIR');
                     dbms_datapump.add_file(h, :l, 'DATA_PUMP_DIR', filetype => dbms_datapump.ku$_file_type_log_file,
                                            reusefile => 1);
                     dbms_datapump.start_job(h);
                     dbms_datapump.wait_for_job(h, st);
                     :st := st;
                   end;""", d=name + ".dmp", l=name + "-restore.log", st=state)
    log = cur.var(oracledb.DB_TYPE_CLOB)
    cur.execute("""declare b bfile := bfilename('DATA_PUMP_DIR', :f); c clob; d integer := 1; s integer := 1;
                     l integer := 0; w integer;
                   begin dbms_lob.createtemporary(c, true); dbms_lob.fileopen(b);
                     dbms_lob.loadclobfromfile(c, b, dbms_lob.lobmaxsize, d, s, 0, l, w);
                     dbms_lob.fileclose(b); :c := c; end;""", f=name + "-restore.log", c=log)
    return state.getvalue(), log.getvalue().read()


with admin() as conn:
    cur = conn.cursor()
    name, outcome, stored = backup(cur)
    check(outcome.startswith("done:") and bool(stored), f"a backup run, with its fingerprint: {outcome}")
    users = [u.split("|")[0] for u in stored.get("users", [])]

    make_fresh(cur)
    cur.execute("select count(*) from dba_users where username like 'SVC\\_%' escape '\\' or username = 'DB_BACKUP'"
                " or username = 'KEEPALIVE'")
    check(cur.fetchone()[0] == 0, "the database made fresh: no service user, no db_backup or keepalive, no admin record")

applied = migrate("apply", "--admin-only")
admin_files = len(list((MIGRATIONS / rules.ADMIN_FOLDER).glob("*.sql")))
ran = [line.split()[1] for line in applied.stdout.splitlines() if line.startswith("applied ")]
check(applied.returncode == 0 and f"done: {admin_files} applied" in applied.stdout
      and len(ran) == admin_files and all(r.startswith(rules.ADMIN_FOLDER + "/") for r in ran),
      f"the admin folder alone runs: {applied.stdout.strip().splitlines()[-1:] or applied.stderr.strip()[-300:]}")
check(f"stored the dump password, version {ENV['MIG_BACKUP_DUMP_VERSION']}, for the backup job" in applied.stdout,
      "  ... and stores the dump password with its version, as the newest row")

with admin() as conn:
    cur = conn.cursor()
    state, log = import_dump(cur, name)
    errors = re.findall(r"^(ORA-\d+): (.*)$", log, re.M)
    codes = {code for code, _ in errors}
    existing = sorted(re.findall(r'ORA-31684: Object type USER:"(\w+)" already exists', log))
    check(codes <= {"ORA-31684"} and existing == sorted(users),
          f"the import's only errors are ORA-31684, one per service user ({', '.join(existing)}): "
          f"{state}; others {sorted(codes - {'ORA-31684'})}")
    if codes - {"ORA-31684"}:
        print("\n".join(f"{c}: {t}" for c, t in errors if c != "ORA-31684")[:3000])

    cur.execute(f"grant inherit privileges on user {ENV['ADMIN_USER']} to db_backup")
    out = cur.var(oracledb.DB_TYPE_CLOB)
    cur.execute("begin :o := db_backup.fingerprint(null); end;", o=out)
    restored = json.loads(out.getvalue().read())
    cur.execute(f"revoke inherit privileges on user {ENV['ADMIN_USER']} from db_backup")
    differ = sorted(k for k in set(stored) | set(restored) if k != "scn" and stored.get(k) != restored.get(k))
    check(not differ, f"the copy matches the backup's fingerprint (differing: {differ or 'none'})")

# whoami's runtime user: its object grant came back with the schema
# (svc_whoami/004), so it adds and reads a note, rolled back.
try:
    with oracledb.connect(user="svc_whoami_app", password=ENV["MIG_SVC_WHOAMI_APP_PASSWORD"], dsn=ENV["DB_DSN"]) as c:
        with c.cursor() as cur:
            note = cur.var(int)
            cur.execute("insert into svc_whoami.notes (owner_uid, text) values ('restore-check', 'n')"
                        " returning id into :n", n=note)
            cur.execute("select count(*) from svc_whoami.notes where id = :n", n=note.getvalue()[0])
            check(cur.fetchone() == (1,), "whoami's runtime user signs in to the copy, adds a note and reads it")
            c.rollback()
        history_refused(c, "whoami's", "svc_whoami")
except oracledb.DatabaseError as e:
    check(False, f"whoami's runtime user signs in to the copy, adds and reads a note: {str(e).splitlines()[0]}")

try:
    with oracledb.connect(user="svc_pages_app", password=ENV["MIG_SVC_PAGES_APP_PASSWORD"], dsn=ENV["DB_DSN"]) as c:
        with c.cursor() as cur:
            # Its object grants came back with the schema (svc_pages/004, 005).
            cur.execute("select title from svc_pages.pages where slug = 'about'")
            check(cur.fetchone() == ("About",), "the pages service's runtime user signs in to the copy and reads its page")
            cur.execute("insert into svc_pages.pages (slug, title, description, markdown) values ('restore-check', 't', 'd', 'm')")
            cur.execute("update svc_pages.pages set title = 'u' where slug = 'restore-check'")
            cur.execute("delete from svc_pages.pages where slug = 'restore-check'")
            check(cur.rowcount == 1, "the pages service's runtime user writes a page in the copy")
            c.rollback()
        history_refused(c, "the pages service's", "svc_pages")
except oracledb.DatabaseError as e:
    check(False, f"the pages service's runtime user signs in to the copy, reads and writes: {str(e).splitlines()[0]}")

# Quake watch's runtime user: its object grants came back with the schema
# (svc_quakes/005, 006), and they reach its two tables alone.
try:
    with oracledb.connect(user="svc_quakes_app", password=ENV["MIG_SVC_QUAKES_APP_PASSWORD"], dsn=ENV["DB_DSN"]) as c:
        with c.cursor() as cur:
            cur.execute("select count(*) from svc_quakes.quakes")
            cur.fetchone()
            cur.execute("select failures from svc_quakes.feed_state where source = 'usgs' for update nowait")
            check(cur.fetchone() == (0,), "quake watch's runtime user signs in to the copy and reads quakes and feed_state")
            cur.execute("update svc_quakes.feed_state set failures = failures + 1 where source = 'usgs'")
            check(cur.rowcount == 1, "quake watch's runtime user updates feed_state in the copy")
            cur.execute("""insert into svc_quakes.quakes (id, time_ms, updated_ms, mag, lon, lat, depth_km, url)
                           values ('restorecheck', 1, 1, 2.5, -122.5, 37.5, 10, 'https://example.invalid/')""")
            cur.execute("update svc_quakes.quakes set mag = 3.1 where id = 'restorecheck'")
            cur.execute("delete from svc_quakes.quakes where id = 'restorecheck'")
            check(cur.rowcount == 1, "quake watch's runtime user writes a quake in the copy")
            c.rollback()
        history_refused(c, "quake watch's", "svc_quakes")
except oracledb.DatabaseError as e:
    check(False, f"quake watch's runtime user signs in to the copy, reads and writes: {str(e).splitlines()[0]}")

# The lottery's runtime user: its object grants came back with the schema
# (svc_lottery/024 to 031), as READ on its rules, so a write or a lock lacks
# the privilege; and on the two tables its job writes (044, 045), without
# delete.
try:
    with oracledb.connect(user="svc_lottery_app", password=ENV["MIG_SVC_LOTTERY_APP_PASSWORD"], dsn=ENV["DB_DSN"]) as c:
        with c.cursor() as cur:
            cur.execute("select count(*) from svc_lottery.rule_versions")
            versions = cur.fetchone()[0]
            check(versions > 0, f"the lottery's runtime user signs in to the copy and reads rule_versions ({versions} rows)")
            # As its job does: the state locked before a write, and a draw's
            # jackpot added, then corrected. The draw is the oldest version's
            # first, long before any jackpot the job has kept.
            cur.execute("select failures from svc_lottery.feed_state where source = 'calottery' for update nowait")
            locked = cur.fetchall()
            cur.execute("update svc_lottery.feed_state set failures = failures + 1 where source = 'calottery'")
            check(len(locked) == 1 and cur.rowcount == 1,
                  "the lottery's runtime user locks feed_state in the copy and updates it")
            cur.execute("""insert into svc_lottery.jackpots (game_id, draw_date, version_id, white_max, special_max,
                                                             first_draw, draw_days, jackpot_cents, cash_cents,
                                                             closes_ms, fetched_ms)
                           select game_id, first_draw as draw_date, version_id, white_max, special_max, first_draw,
                                  draw_days, 2, 1, 2, 1
                             from svc_lottery.rule_versions
                            order by first_draw fetch first 1 row only""")
            added = cur.rowcount
            cur.execute("update svc_lottery.jackpots set jackpot_cents = 3 where draw_date = first_draw")
            check((added, cur.rowcount) == (1, 1),
                  "the lottery's runtime user adds a jackpot in the copy and corrects it")
            for what, sql in (("insert into tiers", "insert into svc_lottery.tiers (version_id, white, special, rank)"
                                                    " values (0, 5, 1, 1)"),
                              ("update tiers", "update svc_lottery.tiers set rank = 1"),
                              ("delete from tiers", "delete from svc_lottery.tiers"),
                              ("lock tiers", "lock table svc_lottery.tiers in exclusive mode nowait"),
                              ("select for update from tiers", "select * from svc_lottery.tiers for update nowait"),
                              ("delete from jackpots", "delete from svc_lottery.jackpots"),
                              ("insert into feed_state", "insert into svc_lottery.feed_state (source) values ('check')"),
                              ("delete from feed_state", "delete from svc_lottery.feed_state")):
                try:
                    cur.execute(sql)
                    check(False, f"the lottery's runtime user can't {what} in the copy: it could")
                except oracledb.DatabaseError as e:
                    first = str(e).splitlines()[0]
                    check(first.startswith("ORA-41900"),
                          f"the lottery's runtime user can't {what} in the copy: {first}")
            c.rollback()
        history_refused(c, "the lottery's", "svc_lottery")
except oracledb.DatabaseError as e:
    check(False, f"the lottery's runtime user signs in to the copy, reads and writes: {str(e).splitlines()[0]}")

again = migrate("apply")
check(again.returncode == 0 and again.stdout.strip() == "nothing to apply",
      f"a full migration run then finds nothing to apply: {again.stdout.strip()[-200:] or again.stderr.strip()[-300:]}")

print("ALL PASS" if not failures else f"{len(failures)} FAILED")
sys.exit(1 if failures else 0)
