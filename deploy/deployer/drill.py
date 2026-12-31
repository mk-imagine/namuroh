"""The restore drill's checks (ADR 0009, the drill, scripted; #51). drill.sh
runs it three times, in the release's migrate image, which carries
python-oracledb and the migrations:

  drill.py fetch WORK      on the host's network, on the drill's fresh
      database, a restore as ADR 0009 says to make one: the release's
      runner applies the admin folder alone (the profiles, db_backup and
      ADMIN's record, which a dump doesn't carry); then, as ADMIN, fetch the
      newest nightly dump, its fingerprint and its password's version
      (<name>.version, #169) from the bucket, into WORK/out/dump.json and
      fingerprint.json. drill.sh then reads exactly that version from Vault.
  drill.py restore WORK    then: import the dump with that password,
      fingerprint the copy with the nightly job's own function, sign in as
      whoami's runtime user and write a row, as the pages service's and read
      its pages and write one, uncommitted, as quake watch's and read its
      quakes and feed state and update the latter, uncommitted, and as the
      lottery's and read its rules, which it must be refused to change or
      lock, and update its feed state and add a jackpot, uncommitted, with
      quake watch's and the lottery's object grants named against the
      backup's; and last, a full migration run must find nothing to apply
      (#52).
  drill.py keycloak WORK   on the drill's own Docker network, beside the
      release's Keycloak running on the copy: enable the realm's `drill` user
      with a random password, add a temporary password-login client, sign
      in, and compare the token's namuroh_uid and the signing keys.

WORK holds its inputs (drill.env, NAME=value; the secrets, one file each),
each step's own (INPUTS), which drill.sh mounts each alone and read-only,
and gets its result in WORK/out, the one folder it may write:
<step>.json, {"ok": bool, "checks": [[ok, what]]}. Each check prints PASS
or FAIL. No secret is printed.

drill.sh also runs three helpers on the VM, as root, with no database:
  drill.py secret FILE     reads Oracle's CLI's secret bundle (JSON) on
      stdin; writes the value to FILE and its version number to FILE.version,
      each a new file, never through a link
  drill.py label WORK      prints the fetched dump's version, or nothing
      for a dump made before its version was recorded, from the one file
      root reads that a container wrote: never through a link
  drill.py inputs STEP     prints the files STEP reads, by their paths
      under WORK
"""

import base64
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

MIGRATIONS = Path("/migrations")
RUNNER = Path("/app/migrate.py")
checks: list[list] = []


def check(ok: bool, what: str) -> bool:
    print(f"{'PASS' if ok else 'FAIL'} {what}", flush=True)
    checks.append([bool(ok), what])
    return bool(ok)


def settings(work: Path) -> dict:
    out = {}
    for line in (work / "drill.env").read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            out[k] = v
    return out


def secret(work: Path, name: str) -> str:
    return (work / "secrets" / name).read_text().strip()


# The restore -----------------------------------------------------------------

def connect(user: str, password: str, dsn: str, tries: int = 10):
    import oracledb
    for i in range(tries):
        try:
            return oracledb.connect(user=user, password=password, dsn=dsn)
        except oracledb.DatabaseError:
            # A new database's access list can take a minute to apply.
            if i == tries - 1:
                raise
            time.sleep(30)


def datapump(cur, script: str, **binds) -> str:
    """Runs a Data Pump job; returns its state, or why it failed with the
    job's own error lines (the exception alone says only ORA-39002)."""
    import oracledb
    result = cur.var(oracledb.DB_TYPE_CLOB)
    cur.execute(f"""declare h number; js varchar2(30); st ku$_status; s clob;
                    begin
                      {script}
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
                    end;""", r=result, **binds)
    return result.getvalue().read().strip()


def read_log(cur, name: str) -> str:
    import oracledb
    out = cur.var(oracledb.DB_TYPE_CLOB)
    cur.execute("""declare b bfile := bfilename('DATA_PUMP_DIR', :f); c clob; d integer := 1; s integer := 1;
                     l integer := 0; w integer;
                   begin dbms_lob.createtemporary(c, true); dbms_lob.fileopen(b);
                     dbms_lob.loadclobfromfile(c, b, dbms_lob.lobmaxsize, d, s, 0, l, w);
                     dbms_lob.fileclose(b); :c := c; end;""", f=name, c=out)
    return out.getvalue().read()


# The runner's secret files, by its setting for each, as production's migrate
# service gives them (deploy/release/compose.yaml).
RUNNER_SECRETS = {
    "ADMIN_PASSWORD_FILE": "drill-admin",
    "MIG_SVC_WHOAMI_PASSWORD_FILE": "db-svc-whoami-owner",
    "MIG_SVC_WHOAMI_APP_PASSWORD_FILE": "db-svc-whoami-runtime",
    "MIG_SVC_KEYCLOAK_PASSWORD_FILE": "db-svc-keycloak-owner",
    "MIG_SVC_KEYCLOAK_APP_PASSWORD_FILE": "db-svc-keycloak-runtime",
    "MIG_SVC_PAGES_PASSWORD_FILE": "db-svc-pages-owner",
    "MIG_SVC_PAGES_APP_PASSWORD_FILE": "db-svc-pages-runtime",
    "MIG_SVC_QUAKES_PASSWORD_FILE": "db-svc-quakes-owner",
    "MIG_SVC_QUAKES_APP_PASSWORD_FILE": "db-svc-quakes-runtime",
    "MIG_SVC_LOTTERY_PASSWORD_FILE": "db-svc-lottery-owner",
    "MIG_SVC_LOTTERY_APP_PASSWORD_FILE": "db-svc-lottery-runtime",
    "MIG_BACKUP_DUMP_PASSWORD_FILE": "db-backup-dump",
    "MIG_BACKUP_DUMP_VERSION_FILE": "db-backup-dump.version",
    "MIG_KEEPALIVE_PASSWORD_FILE": "db-keepalive",
}
_runner = [f"secrets/{name}" for name in RUNNER_SECRETS.values()]
# What each step reads, by its path under WORK: drill.sh gives the step's
# container these alone, each read-only, and WORK/out (drill.py inputs).
INPUTS = {
    "fetch": ["drill.env", *_runner],
    "restore": ["drill.env", *_runner, "secrets/dump-password"],
    "keycloak": ["drill.env", "secrets/keycloak-bootstrap-admin", "production-certs.json"],
}


def runner_env(work: Path, dsn: str) -> dict[str, str]:
    """The runner's settings on the drill's copy, as production's migrate
    service gives them (deploy/release/compose.yaml), each secret as a file.
    The copy's backup job stays off, with no bucket: a drill never writes
    to production's backups."""
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "DB_DSN": dsn,
        "ADMIN_USER": "ADMIN",
        "MIG_DATA_TS": "DATA",
        "MIG_BACKUP_BUCKET_URI": "none",
        "MIG_BACKUP_JOB_ENABLED": "FALSE",
        **{setting: str(work / "secrets" / name) for setting, name in RUNNER_SECRETS.items()},
    }


def migrate(work: Path, dsn: str, *args: str) -> subprocess.CompletedProcess:
    """The release's own runner. Its output names files, never a secret."""
    out = subprocess.run([sys.executable, str(RUNNER), *args, str(MIGRATIONS)], env=runner_env(work, dsn),
                         capture_output=True, text=True, timeout=1800)
    print(out.stdout[-4000:], out.stderr[-4000:], sep="", flush=True)
    return out


def unexpected_errors(log: str, users: list[str]) -> list[str]:
    """The import log's errors, but for those a restore expects: the admin
    folder made each service user first, so the import reports the user as
    existing (ORA-31684), once per user the dump carries, and, on Autonomous
    Database, skips its password history for the same reason (ORA-39111)."""
    existing = set(re.findall(r'^ORA-31684: Object type USER:"(\w+)" already exists', log, re.M))
    expected = (r'ORA-31684: Object type USER:"(\w+)" already exists$',
                r'ORA-39111: Dependent object type PASSWORD_HISTORY:"(\w+)" skipped,'
                r' base object type USER:"\1" already exists$')
    errors = [line.strip() for line in log.splitlines() if line.startswith("ORA-")]
    out = [e for e in errors
           if not any((m := re.match(p, e)) and m.group(1) in users for p in expected)]
    if missing := sorted(set(users) - existing):
        out.append(f"no ORA-31684 for {', '.join(missing)}: the admin folder didn't make them")
    return out


def compare(source: dict, copy: dict) -> None:
    # Everything but the SCN, which is the source's own.
    for key in sorted((set(source) | set(copy)) - {"scn"}):
        a, b = source.get(key), copy.get(key)
        if a == b:
            check(True, f"the copy's {key} match the backup's ({len(a) if a is not None else 0})")
            continue
        if isinstance(a, dict) and isinstance(b, dict):
            diff = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
        else:
            sa, sb = set(a or []), set(b or [])
            diff = [f"-{x}" for x in sorted(sa - sb)] + [f"+{x}" for x in sorted(sb - sa)]
        check(False, f"the copy's {key} differ from the backup's: {', '.join(diff[:20])}")


def object_grants(fingerprint: dict, grantee: str) -> list[str]:
    """A fingerprint's object grants to one user (_admin/038), in order."""
    return sorted(g for g in fingerprint.get("object grants") or [] if g.split("|")[0] == grantee)


def refused(cur, sql: str, *codes: str) -> tuple[bool, str]:
    """Whether the database refuses SQL with one of CODES, and what it said.
    Any other error isn't that refusal, so it doesn't count as one."""
    try:
        cur.execute(sql)
    except Exception as e:
        first = (str(e).splitlines() or [""])[0]
        return first.startswith(codes), first
    return False, "it wasn't refused"


def newest_dump(objects: dict) -> str | None:
    """The newest nightly dump with its fingerprint, by the time it was
    made, from the listing's {name: created}."""
    dumps = sorted((created, name) for name, created in objects.items()
                   if name.endswith(".dmp") and name[:-4] + ".json" in objects)
    return dumps[-1][1] if dumps else None


def version_of(text: str) -> int:
    """A dump's label (<name>.version, written by the nightly job): db-backup-
    dump's Vault version number, alone."""
    if not re.fullmatch(r"[1-9][0-9]{0,9}", text.strip()):
        raise ValueError(f"not a version number: {text.strip()[:40]!r}")
    return int(text.strip())


def fetch(work: Path) -> None:
    import oracledb
    s = settings(work)
    dsn, uri = s["DSN"], s["BUCKET_URI"]
    # 1. The admin folder alone, as a restore into a fresh database begins
    # (ADR 0009, #52): the profiles, db_backup with its job (off) and its
    # dump password, the resource principal, and ADMIN's record.
    connect("ADMIN", secret(work, "drill-admin"), dsn).close()  # waits until it takes sign-ins
    first = migrate(work, dsn, "apply", "--admin-only")
    if not check(first.returncode == 0, "the release's runner applies the admin folder alone"):
        return

    with connect("ADMIN", secret(work, "drill-admin"), dsn) as conn:
        cur = conn.cursor()
        # The resource principal: the drill compartment's dynamic group may
        # inspect and read the bucket, nothing more (ADR 0009).
        cur.execute("""select object_name, created from dbms_cloud.list_objects('OCI$RESOURCE_PRINCIPAL', :u)""",
                    u=uri + "nightly/")
        objects = {name: created for name, created in cur}
        name = newest_dump(objects)
        if not check(name is not None, "a nightly backup with its fingerprint is in the bucket"):
            return
        base = name[:-4]

        def get(object_name: str) -> bytes:
            return cur.callfunc("dbms_cloud.get_object", oracledb.DB_TYPE_BLOB,
                                ["OCI$RESOURCE_PRINCIPAL", uri + "nightly/" + object_name]).read()

        # Its password's version (#169). A dump made before the job recorded
        # one has none, and drill.sh tries the current version.
        version = None
        if base + ".version" in objects:
            try:
                version = version_of(get(base + ".version").decode())
            except ValueError as e:
                check(False, f"nightly/{base}.version names the dump password's version: {e}")
                return
        print(f"restoring nightly/{name}, made {objects[name]}, "
              + (f"with the dump password's version {version}" if version
                 else "with no version label"), flush=True)
        (work / "out" / "fingerprint.json").write_bytes(get(base + ".json"))
        cur.execute("""begin dbms_cloud.get_object(credential_name => 'OCI$RESOURCE_PRINCIPAL',
                         object_uri => :u, directory_name => 'DATA_PUMP_DIR'); end;""",
                    u=uri + "nightly/" + name)
        (work / "out" / "dump.json").write_text(json.dumps({"name": name, "version": version}))
        check(True, f"nightly/{name} fetched, with its fingerprint")


def read_theirs(path: Path, limit: int = 65536) -> str:
    """A file a container wrote, as root reads it on the VM: never through a
    link, which the container could point anywhere, and only a regular file
    (a FIFO would hang the read), of at most LIMIT bytes. Its folder is one
    only root can change (drill.sh), so the last part is the only one to
    guard."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as e:
        why = "a link, not followed" if os.path.islink(path) else e.strerror
        raise ValueError(f"{path}: {why}") from None
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError(f"{path}: not a regular file")
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{path}: over {limit} bytes")
    return data.decode()


def label(work: Path) -> str:
    """For drill.sh: the fetched dump's version, or "" for none."""
    version = json.loads(read_theirs(work / "out" / "dump.json"))["version"]
    return "" if version is None else str(version_of(str(version)))


def write_new(path: Path, data: bytes) -> None:
    """A new file of root's, 0600: never over one already there, nor through
    a link (O_EXCL), so it is always the file just made."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def read_bundle(bundle: str, out: Path) -> None:
    """For drill.sh: Oracle's CLI's secret bundle, as JSON, to the value in
    OUT and its version number in OUT.version, each a new file. Prints
    neither."""
    data = json.loads(bundle)["data"]
    value = base64.b64decode(data["secret-bundle-content"]["content"])
    version = version_of(str(data["version-number"]))
    write_new(out, value)
    write_new(out.with_name(out.name + ".version"), f"{version}\n".encode())


def restore(work: Path) -> None:
    import oracledb
    s = settings(work)
    dsn = s["DSN"]
    name = json.loads((work / "out" / "dump.json").read_text())["name"]
    source = json.loads((work / "out" / "fingerprint.json").read_text())
    with connect("ADMIN", secret(work, "drill-admin"), dsn) as conn:
        cur = conn.cursor()
        # 2. The import: every schema, with its own record of its folder,
        # opened with the dump's own password version (drill.sh).
        state = datapump(cur, """
            h := dbms_datapump.open('IMPORT', 'FULL');
            dbms_datapump.add_file(h, :d, 'DATA_PUMP_DIR');
            dbms_datapump.add_file(h, :l, 'DATA_PUMP_DIR', filetype => dbms_datapump.ku$_file_type_log_file,
                                   reusefile => 1);
            dbms_datapump.set_parameter(h, 'ENCRYPTION_PASSWORD', :p);""",
            d=name, l="drill-import.log", p=secret(work, "dump-password"))
        users = [u.split("|")[0] for u in source.get("users", [])]
        try:
            log = read_log(cur, "drill-import.log")
            errors = unexpected_errors(log, users)
        except Exception as e:  # the log is evidence, not a check
            log, errors = "", [f"no log: {e}"]
        print(log[-4000:], flush=True)
        state_line = state.splitlines()[0] if state else "no state"
        check(state == "COMPLETED" and not errors,
              f"the import completed, its only errors ORA-31684 for the {len(users)} users the admin folder made"
              f" ({state_line}{'; ' + '; '.join(errors[:5]) if errors else ''})")

        # 3. The copy against the backup's fingerprint, with the function the
        # admin folder made, as the nightly job ran it.
        cur.execute("grant inherit privileges on user admin to db_backup")
        copy = json.loads(cur.callfunc("db_backup.fingerprint", oracledb.DB_TYPE_CLOB, []).read())
        cur.execute("revoke inherit privileges on user admin from db_backup")
        compare(source, copy)
        # compare() covers every object grant; quake watch's and the lottery's
        # runtime users', by name, as they're all each has (svc_quakes/005,
        # 006; svc_lottery/024 to 045; #224).
        for user in ("SVC_QUAKES_APP", "SVC_LOTTERY_APP"):
            want, got = object_grants(source, user), object_grants(copy, user)
            check(bool(want) and got == want,
                  f"the copy's object grants to {user} match the backup's ({len(got)}; backup {len(want)})")

    try:
        with connect("SVC_WHOAMI_APP", secret(work, "db-svc-whoami-runtime"), dsn, tries=1) as conn:
            cur = conn.cursor()
            cur.execute("insert into svc_whoami.notes (owner_uid, text) values ('drill', 'restore drill')")
            conn.commit()
            cur.execute("select count(*) from svc_whoami.notes where owner_uid = 'drill'")
            check(cur.fetchone()[0] >= 1, "whoami's runtime user signs in to the copy and writes a row")
    except Exception as e:
        check(False, f"whoami's runtime user signs in to the copy and writes a row: {str(e).splitlines()[0]}")
    try:
        with connect("SVC_PAGES_APP", secret(work, "db-svc-pages-runtime"), dsn, tries=1) as conn:
            cur = conn.cursor()
            # Its pages, drafts included: until a page is real, production
            # publishes none, but the migrations' first page is always there.
            cur.execute("select count(*) from svc_pages.pages")
            check(cur.fetchone()[0] >= 1, "the pages service's runtime user signs in to the copy and reads its pages")
            # And writes them, through the object grant the dump carries
            # (svc_pages/004): a page made, changed and deleted, uncommitted.
            cur.execute("insert into svc_pages.pages (slug, title, description, markdown) values ('drill', 't', 'd', 'm')")
            cur.execute("update svc_pages.pages set title = 'u' where slug = 'drill'")
            cur.execute("delete from svc_pages.pages where slug = 'drill'")
            check(cur.rowcount == 1, "the pages service's runtime user writes a page in the copy")
            conn.rollback()
    except Exception as e:
        check(False, f"the pages service's runtime user signs in to the copy, reads and writes: {str(e).splitlines()[0]}")
    try:
        with connect("SVC_QUAKES_APP", secret(work, "db-svc-quakes-runtime"), dsn, tries=1) as conn:
            cur = conn.cursor()
            # Its quakes (the last 30 days', or none) and the feed's state row,
            # locked as the job locks it before a write.
            cur.execute("select count(*) from svc_quakes.quakes")
            cur.fetchone()
            cur.execute("select checked_ms from svc_quakes.feed_state where source = 'usgs' for update nowait")
            check(len(cur.fetchall()) == 1, "quake watch's runtime user signs in to the copy and reads quakes and feed_state")
            # And writes the state, through its object grant (svc_quakes/006),
            # uncommitted.
            cur.execute("update svc_quakes.feed_state set failures = failures + 1 where source = 'usgs'")
            check(cur.rowcount == 1, "quake watch's runtime user updates feed_state in the copy")
            conn.rollback()
    except Exception as e:
        check(False, f"quake watch's runtime user signs in to the copy, reads and writes: {str(e).splitlines()[0]}")
    try:
        with connect("SVC_LOTTERY_APP", secret(work, "db-svc-lottery-runtime"), dsn, tries=1) as conn:
            cur = conn.cursor()
            # Its rules, however many are entered.
            cur.execute("select count(*) from svc_lottery.rule_versions")
            check(True, "the lottery's runtime user signs in to the copy and reads rule_versions"
                        f" ({cur.fetchone()[0]} rows)")
            # And writes what its job writes, through its object grants
            # (svc_lottery/044, 045): the state row, locked first, and a
            # jackpot, for the oldest version's first draw, long before any
            # the job has kept. Uncommitted.
            cur.execute("select tried_ms from svc_lottery.feed_state where source = 'calottery' for update nowait")
            locked = cur.fetchall()
            cur.execute("update svc_lottery.feed_state set failures = failures + 1 where source = 'calottery'")
            check(len(locked) == 1 and cur.rowcount == 1, "the lottery's runtime user updates feed_state in the copy")
            cur.execute("""insert into svc_lottery.jackpots (game_id, draw_date, version_id, white_max, special_max,
                                                             first_draw, draw_days, jackpot_cents, cash_cents,
                                                             closes_ms, fetched_ms)
                           select game_id, first_draw as draw_date, version_id, white_max, special_max, first_draw,
                                  draw_days, 2, 1, 2, 1
                             from svc_lottery.rule_versions
                            order by first_draw fetch first 1 row only""")
            check(cur.rowcount == 1, "the lottery's runtime user adds a jackpot in the copy")
            # And nothing more. A write to a table it only reads, a lock on
            # one, or a delete of a jackpot, lacks the privilege, ORA-41900,
            # or ORA-01031 as older versions say it. The migration history,
            # where it has no grant at all, doesn't exist to it (#224). Rolled
            # back, so one that gets through changes nothing.
            for what, sql, codes in (
                    ("write to tiers", "insert into svc_lottery.tiers (version_id, white, special, rank)"
                                       " values (0, 5, 1, 1)", ("ORA-41900", "ORA-01031")),
                    ("lock tiers", "lock table svc_lottery.tiers in exclusive mode nowait", ("ORA-41900", "ORA-01031")),
                    ("select tiers for update", "select * from svc_lottery.tiers for update nowait",
                     ("ORA-41900", "ORA-01031")),
                    ("delete a jackpot", "delete from svc_lottery.jackpots", ("ORA-41900", "ORA-01031")),
                    ("read its migration history", "select count(*) from svc_lottery.schema_migrations",
                     ("ORA-00942",)),
                    ("write to its migration history", "insert into svc_lottery.schema_migrations (filename, sha256)"
                                                       " values ('999_drill.sql', 'x')", ("ORA-00942",))):
                ok, said = refused(cur, sql, *codes)
                check(ok, f"the lottery's runtime user can't {what} in the copy: {said}")
            conn.rollback()
    except Exception as e:
        check(False, f"the lottery's runtime user signs in to the copy, reads and writes: {str(e).splitlines()[0]}")

    # 4. The next deploy's run: every folder recorded, nothing to apply (#52).
    again = migrate(work, dsn, "apply")
    check(again.returncode == 0 and again.stdout.strip() == "nothing to apply",
          f"a full migration run on the copy finds nothing to apply: {again.stdout.strip()[-200:]}")


# Keycloak --------------------------------------------------------------------

def http(method: str, url: str, token: str | None = None, form: dict | None = None,
         body: object | None = None) -> tuple[int, object]:
    headers, data = {}, None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            text = r.read()
            return r.status, (json.loads(text) if text else None)
    except urllib.error.HTTPError as e:
        return e.code, None


def claims(jwt: str) -> dict:
    part = jwt.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def keys_of(certs: dict) -> list:
    return sorted((k.get("kid"), k.get("kty"), k.get("alg"), k.get("use"), k.get("n"), k.get("e"),
                   tuple(k.get("x5c") or [])) for k in certs.get("keys", []))


def keycloak(work: Path) -> None:
    s = settings(work)
    kc = s["KEYCLOAK_URL"]
    for _ in range(60):
        try:
            with urllib.request.urlopen(s["KEYCLOAK_HEALTH"], timeout=5) as r:
                if r.status == 200:
                    break
        except Exception:
            pass
        time.sleep(5)
    else:
        check(False, "the copy's Keycloak became ready (validate only, as its runtime user)")
        return
    check(True, "the copy's Keycloak became ready (validate only, as its runtime user)")

    status, t = http("POST", f"{kc}/realms/master/protocol/openid-connect/token", form={
        "grant_type": "password", "client_id": "admin-cli",
        "username": "bootstrap-admin", "password": secret(work, "keycloak-bootstrap-admin")})
    if not check(status == 200, f"the bootstrap admin signs in to the copy's Keycloak ({status})"):
        return
    admin = t["access_token"]
    api = f"{kc}/admin/realms/namuroh"

    status, users = http("GET", f"{api}/users?username=drill&exact=true", admin)
    if not check(status == 200 and len(users or []) == 1 and not users[0]["enabled"],
                 "the copy holds the realm's user drill, disabled"):
        return
    uid = users[0]["id"]
    password = secrets.token_urlsafe(24)
    http("PUT", f"{api}/users/{uid}", admin, body={"enabled": True})
    status, _ = http("PUT", f"{api}/users/{uid}/reset-password", admin,
                     body={"type": "password", "value": password, "temporary": False})
    check(status == 204, f"drill gets a password on the copy only ({status})")

    # A temporary client allowing password sign-in, with the gateway's own
    # namuroh_uid mapper as restored, so the copy's mapper is what's tested.
    status, gw = http("GET", f"{api}/clients?clientId=gateway", admin)
    mapper = next((m for m in (gw[0].get("protocolMappers") or []) if m["name"] == "namuroh_uid"), None) \
        if status == 200 and gw else None
    if not check(mapper is not None, "the copy's gateway client has its namuroh_uid mapper"):
        return
    mapper = {k: v for k, v in mapper.items() if k != "id"}
    status, _ = http("POST", f"{api}/clients", admin, body={
        "clientId": "drill-check", "publicClient": True, "directAccessGrantsEnabled": True,
        "standardFlowEnabled": False, "protocolMappers": [mapper]})
    check(status == 201, f"a temporary password-login client is added on the copy ({status})")

    status, t = http("POST", f"{kc}/realms/namuroh/protocol/openid-connect/token", form={
        "grant_type": "password", "client_id": "drill-check", "scope": "openid",
        "username": "drill", "password": password})
    if check(status == 200, f"drill signs in through the copy's Keycloak ({status})"):
        got = claims(t["access_token"]).get("namuroh_uid")
        check(got == uid, f"the token's namuroh_uid is drill's ID ({'same' if got == uid else got})")

    status, certs = http("GET", f"{kc}/realms/namuroh/protocol/openid-connect/certs")
    production = json.loads((work / "production-certs.json").read_text())
    same = status == 200 and keys_of(certs) == keys_of(production) and keys_of(production)
    check(bool(same), f"the copy's Keycloak serves production's signing keys ({len(keys_of(production))})")


def main() -> int:
    step, work = sys.argv[1], Path(sys.argv[2])
    # The helpers drill.sh runs on the VM, with no checks of their own.
    if step == "secret":
        read_bundle(sys.stdin.read(), work)
        return 0
    if step == "label":
        try:
            print(label(work))
        except ValueError as e:
            print(f"drill.py label: {e}", file=sys.stderr)
            return 1
        return 0
    if step == "inputs":
        print("\n".join(INPUTS[sys.argv[2]]))
        return 0
    try:
        {"fetch": fetch, "restore": restore, "keycloak": keycloak}[step](work)
    except Exception as e:  # a crash is a failed check, with its first line
        check(False, f"{step} ran to the end: {type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}")
    ok = bool(checks) and all(c[0] for c in checks)
    (work / "out" / f"{step}.json").write_text(json.dumps({"ok": ok, "checks": checks}))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
