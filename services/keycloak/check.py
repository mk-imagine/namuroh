"""Keycloak's checks in the local stack (#86), run by test.sh in the migration
runner's image, which has python-oracledb.

From an empty database, after the migrations and the owner run:
- alice signs in, and her access token carries ADR 0005's claims: the
  issuer, whoami's audience, a 5-minute expiry, her Keycloak user ID as
  namuroh_uid, and groups ["whoami"];
- whoami accepts that token and names her by it; carol, in no group, is
  refused with 403 (new users get no groups, ADR 0005);
- the realm's user drill, enabled and given a password as the restore drill
  does on its copy (ADR 0009), signs in; then it's disabled again;
- the runtime user holds exactly Keycloak's 5 sessions, the owner none, and
  a sixth is refused.
`check.py rights`, run after Keycloak stops: the runtime user can't change
Keycloak's tables.
"""

import base64
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import oracledb

ENV = os.environ
KC = "http://keycloak:8080"
REALM = f"{KC}/realms/namuroh"
# The issuer is Keycloak's public name, through Caddy, whatever URL a token
# was asked for on (KC_HOSTNAME).
ISSUER = ENV.get("ISSUER", "https://auth.namuroh.test/realms/namuroh")
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
failures = []


def check(ok, what):
    print(f"{'PASS' if ok else 'FAIL'} {what}")
    if not ok:
        failures.append(what)


def post_form(url, fields):
    data = urllib.parse.urlencode(fields).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=30) as r:
        return json.load(r)


def get(url, token):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def sign_in(username):
    return post_form(f"{REALM}/protocol/openid-connect/token", {
        "grant_type": "password", "client_id": "local-check", "client_secret": ENV["KC_LOCAL_CHECK_SECRET"],
        "username": username, "password": ENV["KC_LOCAL_TEST_PASSWORD"], "scope": "openid",
    })["access_token"]


def claims(token):
    body = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def admin_token():
    return post_form(f"{KC}/realms/master/protocol/openid-connect/token", {
        "grant_type": "password", "client_id": "admin-cli",
        "username": "bootstrap-admin", "password": ENV["KC_BOOTSTRAP_ADMIN_PASSWORD"],
    })["access_token"]


def user_id(username):
    _, users = get(f"{KC}/admin/realms/namuroh/users?exact=true&username={username}", admin_token())
    return users[0]["id"]


def put(url, token, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="PUT", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def secret(name):
    """NAME, or the file NAME_FILE names, as the migrate service now hands
    secrets over (ADR 0013)."""
    path = ENV.get(f"{name}_FILE")
    if path:
        with open(path, encoding="utf-8") as f:
            return f.read().removesuffix("\n")
    return ENV[name]


def db(user, password):
    return oracledb.connect(user=user, password=password, dsn=ENV["DB_DSN"])


if sys.argv[1:] == ["rights"]:
    with db("svc_keycloak_app", ENV["SVC_KEYCLOAK_APP_PASSWORD"]) as conn:
        cur = conn.cursor()
        for ddl in ("create table svc_keycloak.extra (id number)", "drop table svc_keycloak.user_entity"):
            try:
                cur.execute(ddl)
                check(False, f"the runtime user can't run {ddl}")
            except oracledb.DatabaseError as e:
                check("ORA-01031" in str(e), f"the runtime user can't run {ddl}: {str(e).splitlines()[0]}")
    sys.exit(1 if failures else 0)

# Claims (ADR 0005).
token = sign_in("alice")
c = claims(token)
alice = user_id("alice")
check(c.get("iss") == ISSUER, f"iss is the realm's public URL: {c.get('iss')}")
aud = c.get("aud") if isinstance(c.get("aud"), list) else [c.get("aud")]
check("whoami" in aud, f"aud includes whoami: {c.get('aud')}")
check(c.get("exp", 0) - c.get("iat", 0) == 300, f"the token lasts 5 minutes: {c.get('exp', 0) - c.get('iat', 0)} s")
check(bool(UUID.match(c.get("namuroh_uid", ""))) and c["namuroh_uid"] == alice,
      f"namuroh_uid is alice's Keycloak user ID: {c.get('namuroh_uid')} vs {alice}")
check(c.get("groups") == ["whoami"], f"groups is [\"whoami\"]: {c.get('groups')}")

# whoami, end to end: the signature, the issuer, the audience and the group.
status, me = 0, {}
for _ in range(30):  # whoami may still be starting
    try:
        status, me = get("http://whoami:8080/me", token)
        break
    except (urllib.error.URLError, ConnectionError):
        time.sleep(1)
check(status == 200 and me.get("namuroh_uid") == alice, f"whoami accepts alice's token and names her: {status} {me}")
status, body = get("http://whoami:8080/notes", token)
check(status == 200 and body == {"notes": []}, f"alice has no notes yet: {status} {body}")
status, body = get("http://whoami:8080/me", sign_in("carol"))
check(status == 403, f"carol, in no group, is refused: {status} {body}")

# The restore drill's sign-in (ADR 0009), as drill.py does it on its copy:
# drill, disabled in the realm file, is enabled, given a password, and signs
# in with a password grant. Keycloak refuses a password grant to a user whose
# profile is incomplete by the realm's user profile ("Account is not fully
# set up"), so the realm file gives drill a whole one. Disabled again after.
admin = admin_token()
drill = user_id("drill")
users = f"{KC}/admin/realms/namuroh/users"
password = secrets.token_urlsafe(24)
status = put(f"{users}/{drill}", admin, {"enabled": True})
check(status == 204, f"drill is enabled: {status}")
status = put(f"{users}/{drill}/reset-password", admin, {"type": "password", "value": password, "temporary": False})
check(status == 204, f"drill gets a password: {status}")
try:
    t = post_form(f"{REALM}/protocol/openid-connect/token", {
        "grant_type": "password", "client_id": "local-check", "client_secret": ENV["KC_LOCAL_CHECK_SECRET"],
        "username": "drill", "password": password, "scope": "openid"})
    status, got = 200, claims(t["access_token"]).get("namuroh_uid")
except urllib.error.HTTPError as e:
    status, got = e.code, e.read().decode(errors="replace")[:200]
check(status == 200 and got == drill, f"drill signs in, as the restore drill does, as itself: {status} {got}")
status = put(f"{users}/{drill}", admin, {"enabled": False})
check(status == 204, f"drill is disabled again: {status}")

# Sessions (ADR 0010) and rights (ADR 0004), as the admin user.
with db(ENV["ADMIN_USER"], secret("ADMIN_PASSWORD")) as conn:
    cur = conn.cursor()
    cur.execute("select username, count(*) from v$session where username like 'SVC_KEYCLOAK%' group by username")
    sessions = dict(cur.fetchall())
check(sessions.get("SVC_KEYCLOAK_APP") == 5, f"the runtime user holds its 5 sessions: {sessions}")
check("SVC_KEYCLOAK" not in sessions, f"the owner holds none: {sessions}")

# A sixth session for the runtime user is refused by its profile (ADR 0010).
try:
    db("svc_keycloak_app", ENV["SVC_KEYCLOAK_APP_PASSWORD"]).close()
    check(False, "a sixth session for the runtime user is refused")
except oracledb.DatabaseError as e:
    check("ORA-02391" in str(e), f"a sixth session for the runtime user is refused: {str(e).splitlines()[0]}")

print("ALL PASS" if not failures else f"{len(failures)} FAILED")
sys.exit(1 if failures else 0)
