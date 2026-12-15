"""The restore drill's checks (ADR 0009, the drill, scripted; #51). drill.sh
runs it twice, in the release's migrate image, which carries python-oracledb
and the migrations:

  drill.py restore WORK    on the host's network: as ADMIN on the drill's
      fresh database, fetch the newest nightly dump and its fingerprint from
      the bucket, import it, fingerprint the copy with the nightly job's own
      function, and sign in as whoami's runtime user and write a row.
  drill.py keycloak WORK   on the drill's own Docker network, beside the
      release's Keycloak running on the copy: enable the realm's `drill` user
      with a random password, add a temporary password-login client, sign
      in, and compare the token's namuroh_uid and the signing keys.

WORK holds its inputs (drill.env, NAME=value; the secrets, one file each)
and gets its result, WORK/<step>.json: {"ok": bool, "checks": [[ok, what]]}.
Each check prints PASS or FAIL. No secret is printed.
"""

import base64
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ADMIN_MIGRATIONS = Path("/migrations/_admin")
FINGERPRINT_SQL = sorted(ADMIN_MIGRATIONS.glob("*_create_function_db_backup_fingerprint.sql"))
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


def statement(path: Path) -> str:
    """A migration's one statement (one per file, ADR 0003), its comment
    lines dropped."""
    lines = [l for l in path.read_text().splitlines() if not l.lstrip().startswith("--")]
    return "\n".join(lines).strip().rstrip("/").strip().rstrip(";").strip()


def profile_statements(folder: Path) -> list[str]:
    """The admin folder's profiles, in order. The dump carries each user with
    its profile's name, but not the profile (a schema-mode export has none),
    so a fresh database refuses every CREATE USER until they exist."""
    out = []
    for f in sorted(folder.glob("*.sql")):
        s = statement(f)
        if s.lower().split()[:2] in (["create", "profile"], ["alter", "profile"]):
            out.append(s)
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


def restore(work: Path) -> None:
    import oracledb
    s = settings(work)
    dsn, uri = s["DSN"], s["BUCKET_URI"]
    with connect("ADMIN", secret(work, "drill-admin"), dsn) as conn:
        cur = conn.cursor()
        # Its own resource principal: the drill compartment's dynamic group
        # may inspect and read the bucket, nothing more (ADR 0009).
        cur.execute("begin dbms_cloud_admin.enable_resource_principal(); end;")
        cur.execute("""select object_name, created from dbms_cloud.list_objects('OCI$RESOURCE_PRINCIPAL', :u)""",
                    u=uri + "nightly/")
        objects = {name: created for name, created in cur}
        dumps = sorted((created, name) for name, created in objects.items()
                       if name.endswith(".dmp") and name[:-4] + ".json" in objects)
        if not check(bool(dumps), "a nightly backup with its fingerprint is in the bucket"):
            return
        name = dumps[-1][1]
        base = name[:-4]
        print(f"restoring nightly/{name}, made {dumps[-1][0]}", flush=True)
        blob = cur.callfunc("dbms_cloud.get_object", oracledb.DB_TYPE_BLOB,
                            ["OCI$RESOURCE_PRINCIPAL", uri + "nightly/" + base + ".json"])
        source = json.loads(blob.read())
        for s in profile_statements(ADMIN_MIGRATIONS):
            cur.execute(s)
        cur.execute("""begin dbms_cloud.get_object(credential_name => 'OCI$RESOURCE_PRINCIPAL',
                         object_uri => :u, directory_name => 'DATA_PUMP_DIR'); end;""",
                    u=uri + "nightly/" + name)

        state = datapump(cur, """
            h := dbms_datapump.open('IMPORT', 'FULL');
            dbms_datapump.add_file(h, :d, 'DATA_PUMP_DIR');
            dbms_datapump.add_file(h, :l, 'DATA_PUMP_DIR', filetype => dbms_datapump.ku$_file_type_log_file,
                                   reusefile => 1);
            dbms_datapump.set_parameter(h, 'ENCRYPTION_PASSWORD', :p);""",
            d=name, l="drill-import.log", p=secret(work, "db-backup-dump"))
        try:
            log = read_log(cur, "drill-import.log")
            errors = sorted({line.split(":")[0] for line in log.splitlines() if line.startswith("ORA-")})
        except Exception as e:  # the log is evidence, not a check
            log, errors = "", [f"no log: {e}"]
        print(log[-4000:], flush=True)
        # A fresh database holds none of the dump's users, so no error is
        # expected at all, not even S5's ORA-31684.
        check(state == "COMPLETED" and not errors,
              f"the import completed without errors ({state.splitlines()[0] if state else 'no state'}"
              f"{'; ' + ', '.join(errors) if errors else ''})")

        # The same function the nightly job ran, from this release's
        # migrations, in a schema-only db_backup as in production.
        cur.execute("create user db_backup no authentication")
        cur.execute(FINGERPRINT_SQL[-1].read_text().strip().rstrip("/").strip())
        cur.execute("grant inherit privileges on user admin to db_backup")
        copy = json.loads(cur.callfunc("db_backup.fingerprint", oracledb.DB_TYPE_CLOB, []).read())
        compare(source, copy)

    try:
        with connect("SVC_WHOAMI_APP", secret(work, "db-svc-whoami-runtime"), dsn, tries=1) as conn:
            cur = conn.cursor()
            cur.execute("insert into svc_whoami.notes (owner_uid, text) values ('drill', 'restore drill')")
            conn.commit()
            cur.execute("select count(*) from svc_whoami.notes where owner_uid = 'drill'")
            check(cur.fetchone()[0] >= 1, "whoami's runtime user signs in to the copy and writes a row")
    except Exception as e:
        check(False, f"whoami's runtime user signs in to the copy and writes a row: {str(e).splitlines()[0]}")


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
    try:
        {"restore": restore, "keycloak": keycloak}[step](work)
    except Exception as e:  # a crash is a failed check, with its first line
        check(False, f"{step} ran to the end: {type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}")
    ok = bool(checks) and all(c[0] for c in checks)
    (work / "out" / f"{step}.json").write_text(json.dumps({"ok": ok, "checks": checks}))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
