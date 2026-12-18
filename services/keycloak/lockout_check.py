"""The namuroh realm's lockout (ADR 0017), run by test.sh against Keycloak
directly, not through Caddy, whose sign-in limit the browser test uses up
(#213). With the realm file's own values, which realm_drift.py holds
production's to:
- the live realm has the file's brute-force settings;
- carol, after failureFactor wrong passwords, is refused her right one, by
  the token endpoint and by the sign-in form, with the same answer as a
  wrong password: nothing tells a client the account is locked;
- a refresh token carol got before the lockout still works;
- after the first lockout's wait, waitIncrementSeconds, her password works;
- then she's locked again, and stays locked.
`lockout_check.py restarted`, after test.sh restarts Keycloak: she's still
locked, since Keycloak 26.8 keeps failures in its database.
`lockout_check.py unlocked`, after test.sh unlocks her with kcadm.sh, as
deploy/README.md's runbook does: her password works at once.
Failures are spaced past quickLoginCheckMilliSeconds, so the lockout seen is
failureFactor's, not the quick-login check's. Keycloak records each failure
in the background, so the checks wait for the admin API to report the
lockout before trying the right password.
"""

import base64
import hashlib
import html
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ENV = os.environ
KC = "http://keycloak:8080"
REALM = f"{KC}/realms/namuroh"
TOKEN_URL = f"{REALM}/protocol/openid-connect/token"
USER = "carol"
PASSWORD = ENV["KC_LOCAL_TEST_PASSWORD"]
WRONG = "not-" + secrets.token_urlsafe(12)
FILE = json.loads(Path(ENV.get("REALM_FILE", "/realm.json")).read_text())
SETTINGS = ("bruteForceProtected", "permanentLockout", "maxTemporaryLockouts", "bruteForceStrategy",
            "failureFactor", "waitIncrementSeconds", "maxFailureWaitSeconds", "maxDeltaTimeSeconds",
            "quickLoginCheckMilliSeconds", "minimumQuickLoginWaitSeconds")
SPACING = FILE["quickLoginCheckMilliSeconds"] / 1000 + 0.5
failures = []


def check(ok, what):
    print(f"{'PASS' if ok else 'FAIL'} {what}")
    if not ok:
        failures.append(what)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def request(url, fields=None, headers=None, method=None):
    data = urllib.parse.urlencode(fields).encode() if fields is not None else None
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with OPENER.open(req, timeout=30) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def token_grant(password):
    status, _, body = request(TOKEN_URL, {
        "grant_type": "password", "client_id": "local-check", "client_secret": ENV["KC_LOCAL_CHECK_SECRET"],
        "username": USER, "password": password, "scope": "openid"})
    return status, json.loads(body or b"{}")


def admin(method, path):
    _, _, body = request(f"{KC}/realms/master/protocol/openid-connect/token", {
        "grant_type": "password", "client_id": "admin-cli",
        "username": "bootstrap-admin", "password": ENV["KC_BOOTSTRAP_ADMIN_PASSWORD"]})
    t = json.loads(body)["access_token"]
    status, _, raw = request(f"{KC}/admin/realms/namuroh{path}", headers={"Authorization": f"Bearer {t}"},
                             method=method)
    return status, (json.loads(raw) if raw else None)


def form_sign_in(password):
    """Keycloak's sign-in form, as a browser meets it from the gateway's
    /login: the error message it shows, or 'signed in' when it sends the
    browser back with a code. Keycloak's cookies are Secure and this is
    plain HTTP inside the network, so they're carried by hand."""
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = urllib.parse.urlencode({
        "client_id": "gateway", "response_type": "code", "scope": "openid",
        "redirect_uri": ENV["KC_GATEWAY_REDIRECT_URI"], "state": secrets.token_urlsafe(16),
        "code_challenge": challenge, "code_challenge_method": "S256"})
    status, headers, body = request(f"{REALM}/protocol/openid-connect/auth?{query}")
    cookies = "; ".join(c.split(";", 1)[0] for c in headers.get_all("Set-Cookie") or [])
    page = body.decode()
    action = re.search(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', page)
    if status != 200 or not action:
        return f"no sign-in form ({status})"
    # The form posts to Keycloak's public name, Caddy's; here, Keycloak itself.
    url = urllib.parse.urlsplit(html.unescape(action.group(1)))
    url = f"{KC}{url.path}?{url.query}"
    status, headers, body = request(url, {"username": USER, "password": password, "credentialId": ""},
                                    headers={"Cookie": cookies})
    if status in (302, 303) and "code=" in (headers.get("Location") or ""):
        return "signed in"
    page = body.decode()
    # keycloak.v2's login.ftl: a field's error, or the page's alert.
    errors = re.findall(r'id="input-error-[^"]*"[^>]*>\s*<span[^>]*>(.*?)</span>', page, re.S)
    errors += re.findall(r'class="[^"]*kc-feedback-text[^"]*"[^>]*>(.*?)</span>', page, re.S)
    # The same message may show in more than one place: each once.
    shown = dict.fromkeys(html.unescape(re.sub(r"\s+", " ", e)).strip() for e in errors)
    return " | ".join(shown) or f"no message ({status})"


def user_id():
    _, users = admin("GET", f"/users?exact=true&username={USER}")
    return users[0]["id"]


def locked_state(uid):
    _, state = admin("GET", f"/attack-detection/brute-force/users/{uid}")
    return state


def wait_locked(uid, n):
    """Until Keycloak has recorded n failures and the lockout."""
    for _ in range(50):
        state = locked_state(uid)
        if state.get("numFailures") == n and state.get("disabled"):
            return state
        time.sleep(0.2)
    return locked_state(uid)


def fail_until_locked(uid, form_first):
    """failureFactor wrong passwords, spaced past the quick-login check;
    returns the answers a wrong password got, from the token endpoint and,
    if form_first, the form."""
    grant_answer = form_answer = None
    n = FILE["failureFactor"]
    for i in range(n):
        if i:
            time.sleep(SPACING)
        if form_first and i == 0:
            form_answer = form_sign_in(WRONG)
        else:
            grant_answer = token_grant(WRONG)
        if i < n - 1:
            # Not locked before the last one: the lockout is failureFactor's.
            for _ in range(10):
                if locked_state(uid).get("numFailures") == i + 1:
                    break
                time.sleep(0.1)
    state = wait_locked(uid, n)
    check(state.get("disabled") is True and state.get("numFailures") == n,
          f"after {n} wrong passwords, {USER} is locked: {state}")
    return grant_answer, form_answer


uid = user_id()
if sys.argv[1:] == ["restarted"]:
    state = locked_state(uid)
    check(state.get("disabled") is True and state.get("numFailures") == FILE["failureFactor"],
          f"after Keycloak restarts, {USER} is still locked: {state}")
    sys.exit(1 if failures else 0)
if sys.argv[1:] == ["unlocked"]:
    state = locked_state(uid)
    check(state.get("disabled") is False and state.get("numFailures") == 0, f"kcadm.sh unlocked {USER}: {state}")
    status, _ = token_grant(PASSWORD)
    check(status == 200, f"unlocked, {USER}'s password works at once: {status}")
    sys.exit(1 if failures else 0)

_, live = admin("GET", "")
got = {k: live.get(k) for k in SETTINGS}
want = {k: FILE.get(k) for k in SETTINGS}
check(got == want, f"the live realm has the file's brute-force settings: {got}")
check(locked_state(uid).get("disabled") is False, f"{USER} isn't locked to begin with")

# A session from before the lockout.
status, before = token_grant(PASSWORD)
check(status == 200, f"{USER} signs in before the lockout: {status}")

wrong_grant, wrong_form = fail_until_locked(uid, form_first=True)
locked_at = time.time()
check(wrong_grant[0] == 400 and wrong_grant[1].get("error") == "invalid_grant",
      f"a wrong password, at the token endpoint: {wrong_grant}")
check(wrong_form == "Invalid username or password.", f"a wrong password, at the form: {wrong_form!r}")

right_grant = token_grant(PASSWORD)
check(right_grant == wrong_grant,
      f"locked, the right password gets a wrong one's answer at the token endpoint: {right_grant}")
right_form = form_sign_in(PASSWORD)
check(right_form == wrong_form, f"locked, the right password gets a wrong one's answer at the form: {right_form!r}")
state = locked_state(uid)
check(state.get("numFailures") == FILE["failureFactor"],
      f"tries while locked aren't counted, and aren't checked: {state.get('numFailures')} failures")

status, _, body = request(TOKEN_URL, {
    "grant_type": "refresh_token", "client_id": "local-check", "client_secret": ENV["KC_LOCAL_CHECK_SECRET"],
    "refresh_token": before["refresh_token"]})
check(status == 200, f"locked, a refresh token from before still works: {status}")

# The first lockout lasts waitIncrementSeconds.
wait = FILE["waitIncrementSeconds"]
time.sleep(max(0.0, locked_at + wait + 2 - time.time()))
status, _ = token_grant(PASSWORD)
check(status == 200, f"after {wait} s, {USER}'s password works again: {status}")
state = locked_state(uid)
check(state.get("disabled") is False and state.get("numFailures") == 0,
      f"and her sign-in clears the failures: {state}")

# Locked again, for test.sh to restart Keycloak, then unlock her as
# deploy/README.md's runbook does.
time.sleep(SPACING)
fail_until_locked(uid, form_first=False)

print("ALL PASS" if not failures else f"{len(failures)} FAILED")
sys.exit(1 if failures else 0)
