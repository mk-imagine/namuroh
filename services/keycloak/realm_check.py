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


def admin_get(path):
    _, t = post(f"{KC}/realms/master/protocol/openid-connect/token", {
        "grant_type": "password", "client_id": "admin-cli",
        "username": "bootstrap-admin", "password": ENV["KC_BOOTSTRAP_ADMIN_PASSWORD"]})
    req = urllib.request.Request(f"{KC}/admin/realms/namuroh{path}",
                                 headers={"Authorization": f"Bearer {t['access_token']}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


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


phase = sys.argv[1]
if phase == "start":
    status, body = post(TOKEN_URL, {"grant_type": "password", "username": "alice",
                                    "password": ENV["KC_LOCAL_TEST_PASSWORD"], "scope": "openid", **CLIENT})
    check(status == 200, f"alice signs in: {status}")
    (STATE / "refresh").write_text(body["refresh_token"])
    (STATE / "gateway-id").write_text(gateway_id())
    check(groups() == ["whoami"], f"groups before: {groups()}")
elif phase in ("changed", "restored"):
    changed = phase == "changed"
    want_groups = ["notes", "whoami"] if changed else ["whoami"]
    want_name = "namuroh (changed)" if changed else "namuroh"
    check(groups() == want_groups, f"groups: {groups()}, want {want_groups}")
    name = admin_get("").get("displayName")
    check(name == want_name, f"display name: {name!r}, want {want_name!r}")
    check(gateway_id() == (STATE / "gateway-id").read_text(),
          "the gateway's client is the same one, not deleted and recreated")
    refresh_still_works()
else:
    sys.exit(f"usage: realm_check.py start|changed|restored, not {phase!r}")
sys.exit(1 if failures else 0)
