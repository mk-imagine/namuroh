"""S2 spike checks against Keycloak and its Oracle schema. Throwaway.

Usage: check.py <command> [args]
  db              character set; Keycloak's tables, size and sessions
  realm           the realm file's clients, groups and user, via the Admin API
  claims          tokens carry namuroh_uid and groups; saves a refresh token
  account         the user cannot change namuroh_uid through the account API
  restart         after a restart: the saved refresh token still works
  metrics         JVM memory, GC and threads from the management port
  burst N C       N password sign-ins, C at a time; polls sessions and heap
  alice-id        print alice's Keycloak user ID
  collide EXPECT  create a user while the first new IDs are alice's (uid-retry
                  add-on); EXPECT is refused, retried or exhausted
  all             db realm claims account metrics

Exit 0 only if every check in the command passes.
"""
import base64
import json
import os
import secrets
import statistics
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import oracledb

KC = os.environ["KC_URL"]
REALM = "namuroh"
ISSUER = os.environ["KC_ISSUER"]
METRICS = os.environ["KC_METRICS_URL"]
USER, UID = "alice", "6f1c2a9e-8b4d-4e7a-9c3f-5d2b7e1a0c48"
EXPECT_GROUPS = ["svc-a", "svc-b"]
REFRESH_FILE = "/out/refresh.json"

failed = 0


def report(ok, label, detail=""):
    global failed
    failed += not ok
    print(f"{'PASS' if ok else 'FAIL'} {label}{': ' + str(detail) if detail else ''}")


def http(method, url, form=None, body=None, token=None):
    headers = {"Accept": "application/json"}
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw.decode(errors="replace")[:300]


def token_url(realm):
    return f"{KC}/realms/{realm}/protocol/openid-connect/token"


def sign_in_as(username, password):
    return http("POST", token_url(REALM), form={
        "grant_type": "password", "client_id": "s2-check",
        "client_secret": os.environ["S2_CHECK_SECRET"],
        "username": username, "password": password, "scope": "openid"})


def sign_in():
    return sign_in_as(USER, os.environ["S2_TEST_PASSWORD"])


def admin_token():
    status, body = http("POST", token_url("master"), form={
        "grant_type": "password", "client_id": "admin-cli",
        "username": os.environ["KC_ADMIN_USER"],
        "password": os.environ["KC_ADMIN_PASSWORD"]})
    if status != 200:
        sys.exit(f"admin sign-in failed: {status} {body}")
    return body["access_token"]


def admin(path):
    return http("GET", f"{KC}/admin/realms/{REALM}{path}", token=admin_token())


def claims_of(jwt):
    part = jwt.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def db():
    return oracledb.connect(user=os.environ["DB_USER"],
                            password=os.environ["DB_PASSWORD"],
                            dsn=os.environ["DB_DSN"])


def kc_sessions(cur):
    # The owner, or the runtime user when Keycloak runs as one (open question 2).
    cur.execute("select count(*) from v$session where username in ('SVC_KEYCLOAK', 'SVC_KEYCLOAK_APP')")
    return cur.fetchone()[0]


def check_db():
    with db() as conn:
        cur = conn.cursor()
        cur.execute("select parameter, value from nls_database_parameters "
                    "where parameter in ('NLS_CHARACTERSET', 'NLS_NCHAR_CHARACTERSET')")
        cs = dict(cur.fetchall())
        report(cs == {"NLS_CHARACTERSET": "AL32UTF8", "NLS_NCHAR_CHARACTERSET": "AL16UTF16"},
               "character set", cs)
        cur.execute("select count(*) from dba_tables where owner = 'SVC_KEYCLOAK'")
        tables = cur.fetchone()[0]
        cur.execute("select nvl(sum(bytes), 0) from dba_segments where owner = 'SVC_KEYCLOAK'")
        size = cur.fetchone()[0]
        print(f"INFO svc_keycloak: {tables} tables, {size / 2**20:.1f} MiB")
        n = kc_sessions(cur)
        report(n <= 5, "database sessions held by Keycloak <= 5", n)


def check_realm():
    status, realm = admin("")
    report(status == 200 and realm.get("realm") == REALM, "realm exists", status)
    for cid in ("gateway", "s2-check"):
        status, found = admin(f"/clients?clientId={cid}")
        report(status == 200 and len(found) == 1, f"client {cid}")
    status, groups = admin("/groups")
    names = sorted(g["name"] for g in groups) if status == 200 else groups
    report(names == ["svc-a", "svc-b", "svc-c"], "groups", names)
    status, users = admin(f"/users?username={USER}&exact=true&briefRepresentation=false")
    user = users[0] if status == 200 and users else {}
    report(user.get("attributes", {}).get("namuroh_uid") == [UID], "user namuroh_uid",
           user.get("attributes"))
    status, ug = admin(f"/users/{user.get('id')}/groups")
    report(sorted(g["name"] for g in ug) == EXPECT_GROUPS if status == 200 else False,
           "user groups", [g["name"] for g in ug] if status == 200 else ug)


def check_token_claims(body, label):
    for kind in ("access_token", "id_token"):
        if kind not in body:
            report(False, f"{label} {kind} present")
            continue
        c = claims_of(body[kind])
        report(c.get("iss") == ISSUER, f"{label} {kind} iss", c.get("iss"))
        report(c.get("namuroh_uid") == UID, f"{label} {kind} namuroh_uid", c.get("namuroh_uid"))
        report(sorted(c.get("groups", [])) == EXPECT_GROUPS, f"{label} {kind} groups",
               c.get("groups"))
    return claims_of(body["access_token"]) if "access_token" in body else {}


def check_claims():
    status, body = sign_in()
    report(status == 200, "sign in (password grant, s2-check)", status)
    if status != 200:
        print(body)
        return
    c = check_token_claims(body, "sign-in")
    print(f"INFO access token: sub={c.get('sub')} aud={c.get('aud')} "
          f"lifetime={c.get('exp', 0) - c.get('iat', 0)}s keys={sorted(c)}")
    with open(REFRESH_FILE, "w") as f:
        json.dump({"refresh_token": body["refresh_token"], "sid": c.get("sid")}, f)
    print(f"INFO saved a refresh token for the restart check (session {c.get('sid')})")


def check_account():
    status, body = sign_in()
    token = body["access_token"]
    url = f"{KC}/realms/{REALM}/account/"
    status, me = http("GET", url, token=token)
    report(status == 200, "account API reachable with the user's token", status)
    if status != 200:
        print(me)
        return
    me["attributes"] = dict(me.get("attributes") or {}, namuroh_uid=["00000000-0000-4000-8000-000000000000"])
    status, resp = http("POST", url, body=me, token=token)
    print(f"INFO account API update with a new namuroh_uid: {status} {resp}")
    _, users = admin(f"/users?username={USER}&exact=true&briefRepresentation=false")
    report(users[0]["attributes"].get("namuroh_uid") == [UID],
           "namuroh_uid unchanged after the user's attempt", users[0]["attributes"].get("namuroh_uid"))


def check_restart():
    with open(REFRESH_FILE) as f:
        saved = json.load(f)
    status, body = http("POST", token_url(REALM), form={
        "grant_type": "refresh_token", "client_id": "s2-check",
        "client_secret": os.environ["S2_CHECK_SECRET"],
        "refresh_token": saved["refresh_token"]})
    report(status == 200, "refresh token from before the restart still works", status)
    if status == 200:
        c = check_token_claims(body, "refreshed")
        report(c.get("sid") == saved["sid"], "same session as before the restart", c.get("sid"))
    else:
        print(body)
    check_realm()


def metrics():
    with urllib.request.urlopen(METRICS, timeout=30) as r:
        text = r.read().decode()
    out = {}
    for line in text.splitlines():
        if line.startswith("#") or " " not in line:
            continue
        name, value = line.rsplit(" ", 1)
        try:
            v = float(value)
        except ValueError:
            continue
        base = name.split("{")[0]
        if base in ("jvm_memory_used_bytes", "jvm_memory_committed_bytes", "jvm_memory_max_bytes"):
            area = "heap" if 'area="heap"' in name else "nonheap"
            if v > 0:
                out[f"{base}.{area}"] = out.get(f"{base}.{area}", 0) + v
        elif base in ("jvm_gc_live_data_size_bytes", "jvm_gc_max_data_size_bytes",
                      "jvm_threads_live_threads", "process_resident_memory_bytes"):
            out[base] = v
        elif base in ("jvm_gc_pause_seconds_sum", "jvm_gc_pause_seconds_count"):
            out[base] = out.get(base, 0) + v
    return out


def show_metrics():
    m = metrics()
    mib = lambda k: f"{m.get(k, 0) / 2**20:.0f} MiB"
    print(f"INFO heap used {mib('jvm_memory_used_bytes.heap')}, committed "
          f"{mib('jvm_memory_committed_bytes.heap')}, max {mib('jvm_memory_max_bytes.heap')}; "
          f"live after GC {mib('jvm_gc_live_data_size_bytes')}; non-heap used "
          f"{mib('jvm_memory_used_bytes.nonheap')}; threads {m.get('jvm_threads_live_threads', 0):.0f}; "
          f"GC pauses {m.get('jvm_gc_pause_seconds_count', 0):.0f} totaling "
          f"{m.get('jvm_gc_pause_seconds_sum', 0):.2f}s")
    report("jvm_memory_used_bytes.heap" in m, "metrics readable")


def burst(n, c):
    stop = threading.Event()
    peak = {"sessions": 0, "heap": 0}

    def poll():
        with db() as conn:
            cur = conn.cursor()
            while not stop.is_set():
                peak["sessions"] = max(peak["sessions"], kc_sessions(cur))
                try:
                    peak["heap"] = max(peak["heap"], metrics().get("jvm_memory_used_bytes.heap", 0))
                except OSError:
                    pass
                time.sleep(0.5)

    def one(_):
        t = time.perf_counter()
        status, _ = sign_in()
        return status, (time.perf_counter() - t) * 1000

    poller = threading.Thread(target=poll, daemon=True)
    poller.start()
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=c) as pool:
        results = list(pool.map(one, range(n)))
    wall = time.perf_counter() - t0
    stop.set()
    poller.join()
    ok = [ms for s, ms in results if s == 200]
    bad = [s for s, _ in results if s != 200]
    q = statistics.quantiles(ok, n=20) if len(ok) >= 20 else [0] * 19
    print(f"INFO burst {n} sign-ins, {c} at a time: {wall:.1f}s, {len(ok) / wall:.1f}/s; "
          f"median {statistics.median(ok) if ok else 0:.0f} ms, p95 {q[18]:.0f} ms, "
          f"max {max(ok) if ok else 0:.0f} ms; peak heap {peak['heap'] / 2**20:.0f} MiB")
    report(not bad, "every sign-in succeeded", f"{len(bad)} failed {sorted(set(bad))}" if bad else "")
    report(peak["sessions"] <= 5, "database sessions held by Keycloak <= 5 during the burst",
           peak["sessions"])
    status, cl = admin("/clients?clientId=s2-check")
    status, count = admin(f"/clients/{cl[0]['id']}/session-count")
    print(f"INFO user sessions for s2-check now: {count}")
    show_metrics()


def user_id(username, token):
    status, users = http("GET", f"{KC}/admin/realms/{REALM}/users?username={username}&exact=true", token=token)
    return users[0]["id"] if status == 200 and users else None


def user_rows(cur, alice):
    """The realm's user count, and the owner and credentials of alice's ID, from the database."""
    cur.execute("""select count(*) from svc_keycloak.user_entity
                   where realm_id = (select id from svc_keycloak.realm where name = :r)""", r=REALM)
    count = cur.fetchone()[0]
    cur.execute("select username from svc_keycloak.user_entity where id = :i", i=alice)
    owner = [r[0] for r in cur]
    cur.execute("select id, type, created_date from svc_keycloak.credential where user_id = :i order by id", i=alice)
    return count, owner, cur.fetchall()


def check_collide(expect):
    """Create a user while the provider hands out alice's ID first (UID_TEST_FIRST_IDS).

    refused: UID_MAX_ATTEMPTS=0, Keycloak's own behavior. retried: fewer forced
    collisions than attempts. exhausted: every attempt collides.
    """
    token = admin_token()
    alice = user_id(USER, token)
    name = f"collide-{expect}-{int(time.time())}"
    password = secrets.token_urlsafe(18)
    with db() as conn:
        cur = conn.cursor()
        count0, owner0, creds0 = user_rows(cur, alice)
        status, body = http("POST", f"{KC}/admin/realms/{REALM}/users", token=token, body={
            "username": name, "enabled": True, "emailVerified": True,
            "email": f"{name}@example.invalid", "firstName": "Collide", "lastName": "Test",
            "credentials": [{"type": "password", "value": password, "temporary": False}]})
        count1, owner1, creds1 = user_rows(cur, alice)
    new_id = user_id(name, token)
    want = {"refused": 409, "retried": 201, "exhausted": 400}[expect]
    report(status == want, f"create {name}", f"HTTP {status} (want {want}){' ' + str(body) if body else ''}")
    report(owner1 == owner0 == [USER] and creds1 == creds0, "alice's ID still belongs to alice, credentials unchanged",
           f"owner {owner1}, {len(creds1)} credential(s)")
    status, tokens = sign_in()
    report(status == 200 and claims_of(tokens["access_token"])["sub"] == alice, "alice still signs in, sub is alice's ID")
    if expect == "retried":
        report(new_id not in (None, alice) and count1 == count0 + 1, "the new user got a different ID",
               f"{new_id}; {count0} -> {count1} users")
        status, tokens = sign_in_as(name, password)
        report(status == 200 and claims_of(tokens["access_token"])["sub"] == new_id, "the new user signs in, sub is the new ID")
    else:
        report(new_id is None and count1 == count0, "no user created", f"{count0} -> {count1} users")
    if new_id:
        http("DELETE", f"{KC}/admin/realms/{REALM}/users/{new_id}", token=token)


COMMANDS = {"db": check_db, "realm": check_realm, "claims": check_claims,
            "account": check_account, "restart": check_restart, "metrics": show_metrics}

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    if cmd == "burst":
        burst(int(sys.argv[2]), int(sys.argv[3]))
    elif cmd == "alice-id":
        print(user_id(USER, admin_token()))
        sys.exit(0)
    elif cmd == "collide":
        check_collide(sys.argv[2])
    elif cmd == "all":
        for name in ("db", "realm", "claims", "account", "metrics"):
            print(f"-- {name}")
            COMMANDS[name]()
    else:
        COMMANDS[cmd]()
    print("ALL PASS" if not failed else f"{failed} FAILED")
    sys.exit(1 if failed else 0)
