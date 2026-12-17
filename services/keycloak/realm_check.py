"""Changing the realm after its first start (#20), run by test.sh in three
phases around two runs of keycloak-config-cli:

  realm_check.py start     sign alice in; record her refresh token and the
                           gateway client's internal ID
  realm_check.py changed   after a realm file with a new group and a new
                           display name: both are there, the client is the
                           same one (not deleted and recreated), and alice's
                           refresh token still works
  realm_check.py restored  after the original file again: the group is gone,
                           the display name is back, the client is the same,
                           and the refresh token still works
  realm_check.py console   edits by hand, as in the console (#171): raise
                           the realm's accessTokenLifespan, which the file
                           names, and add a key provider, which it doesn't
  realm_check.py reapplied after the same file again: the lifespan is the
                           file's, and the key provider is still there

State between phases is kept in STATE_DIR. Refresh tokens rotate, so each
phase saves the new one.
"""

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ENV = os.environ
KC = "http://keycloak:8080"
STATE = Path(ENV["STATE_DIR"])
failures = []


def check(ok, what):
    print(f"{'PASS' if ok else 'FAIL'} {what}")
    if not ok:
        failures.append(what)


def post(url, fields):
    data = urllib.parse.urlencode(fields).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=30) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def admin(method, path, body=None):
    _, t = post(f"{KC}/realms/master/protocol/openid-connect/token", {
        "grant_type": "password", "client_id": "admin-cli",
        "username": "bootstrap-admin", "password": ENV["KC_BOOTSTRAP_ADMIN_PASSWORD"]})
    headers = {"Authorization": f"Bearer {t['access_token']}"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{KC}/admin/realms/namuroh{path}", data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else None


def admin_get(path):
    return admin("GET", path)


TOKEN_URL = f"{KC}/realms/namuroh/protocol/openid-connect/token"
CLIENT = {"client_id": "local-check", "client_secret": ENV["KC_LOCAL_CHECK_SECRET"]}


def gateway_id():
    return admin_get("/clients?clientId=gateway")[0]["id"]


def refresh_still_works():
    status, body = post(TOKEN_URL, {"grant_type": "refresh_token",
                                    "refresh_token": (STATE / "refresh").read_text(), **CLIENT})
    check(status == 200 and "access_token" in body, f"alice's refresh token still works: {status}")
    if status == 200:
        (STATE / "refresh").write_text(body["refresh_token"])


def groups():
    return sorted(g["name"] for g in admin_get("/groups"))


# A setting the realm file names, and its value there, and its groups
# (test.sh mounts the local realm file at /realm.json).
FILE = json.loads(Path("/realm.json").read_text())
FILE_LIFESPAN = FILE["accessTokenLifespan"]
FILE_GROUPS = sorted(g["name"] for g in FILE["groups"])
# A key provider added by hand, as the signing key's rotation adds one
# (deploy/README.md, "Rotating Keycloak's signing key"). The file names no keys.
KEY_PROVIDER = "rotation-check"


def key_providers():
    return [c["name"] for c in admin_get("/components?type=org.keycloak.keys.KeyProvider")]


phase = sys.argv[1]
if phase == "start":
    status, body = post(TOKEN_URL, {"grant_type": "password", "username": "alice",
                                    "password": ENV["KC_LOCAL_TEST_PASSWORD"], "scope": "openid", **CLIENT})
    check(status == 200, f"alice signs in: {status}")
    (STATE / "refresh").write_text(body["refresh_token"])
    (STATE / "gateway-id").write_text(gateway_id())
    check(groups() == FILE_GROUPS, f"groups before: {groups()}, want {FILE_GROUPS}")
elif phase in ("changed", "restored"):
    changed = phase == "changed"
    want_groups = sorted(FILE_GROUPS + ["notes"]) if changed else FILE_GROUPS
    want_name = "namuroh (changed)" if changed else "namuroh"
    check(groups() == want_groups, f"groups: {groups()}, want {want_groups}")
    name = admin_get("").get("displayName")
    check(name == want_name, f"display name: {name!r}, want {want_name!r}")
    check(gateway_id() == (STATE / "gateway-id").read_text(),
          "the gateway's client is the same one, not deleted and recreated")
    refresh_still_works()
elif phase == "console":
    realm = admin_get("")
    check(realm["accessTokenLifespan"] == FILE_LIFESPAN,
          f"accessTokenLifespan before the edit: {realm['accessTokenLifespan']}, the file's {FILE_LIFESPAN}")
    realm["accessTokenLifespan"] = 3600
    admin("PUT", "", realm)
    lifespan = admin_get("")["accessTokenLifespan"]
    check(lifespan == 3600, f"accessTokenLifespan raised by hand: {lifespan}")
    admin("POST", "/components", {
        "name": KEY_PROVIDER, "providerId": "rsa-generated", "providerType": "org.keycloak.keys.KeyProvider",
        "parentId": realm["id"],
        "config": {"priority": ["50"], "active": ["false"], "enabled": ["true"], "keySize": ["2048"]}})
    check(KEY_PROVIDER in key_providers(), f"key provider {KEY_PROVIDER} added by hand")
elif phase == "reapplied":
    # #171: keycloak-config's import cache would skip an unchanged file, and
    # keep the hand edit.
    lifespan = admin_get("")["accessTokenLifespan"]
    check(lifespan == FILE_LIFESPAN,
          f"the same file again resets accessTokenLifespan: {lifespan}, want the file's {FILE_LIFESPAN}")
    check(KEY_PROVIDER in key_providers(), f"the key provider added by hand survives: {key_providers()}")
else:
    sys.exit(f"usage: realm_check.py start|changed|restored|console|reapplied, not {phase!r}")
sys.exit(1 if failures else 0)
