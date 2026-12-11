"""S3 end-to-end test: a browser, the gateway, three services and Keycloak. Throwaway.

Usage: sso_test.py shared|exchange   (the gateway's TOKEN_MODE)

Runs inside the compose network and plays the browser: a cookie jar, and
redirects followed one hop at a time so each can be checked. Exit 0 only if
every check passes.
"""
import base64
import hashlib
import hmac
import html
from http import cookiejar
import json
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

GW = "http://gateway:8000"
KC = "http://keycloak:8080"
SVC = {"a": "http://svc-a:8000", "b": "http://svc-b:8000", "c": "http://svc-c:8000"}
PASSWORD = os.environ["S3_TEST_PASSWORD"]
STANDIN_PASSWORD = os.environ["S3_STANDIN_PASSWORD"]
CHECK_SECRET = os.environ["S3_CHECK_SECRET"]
MIN_REFRESH = int(os.environ["JWKS_MIN_REFRESH_SECONDS"])
LEEWAY = 5
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

failed = 0


def report(ok, label, detail=""):
    global failed
    failed += not ok
    print(f"{'PASS' if ok else 'FAIL'} {label}{': ' + str(detail) if detail != '' else ''}", flush=True)


def info(label, detail):
    print(f"INFO {label}: {detail}", flush=True)


def as_json(body):
    try:
        return json.loads(body)
    except (ValueError, TypeError):
        return None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Browser:
    """A cookie jar, with redirects followed by hand so each hop is visible."""

    def __init__(self):
        self.jar = cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), NoRedirect)

    def request(self, method, url, form=None):
        data = urllib.parse.urlencode(form).encode() if form is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        try:
            with self.opener.open(req, timeout=30) as r:
                return r.status, r.headers, r.read().decode(errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read().decode(errors="replace")

    def go(self, url, method="GET", form=None):
        """Follows redirects. Returns (status, final URL, body, every URL visited)."""
        hops = []
        for _ in range(20):
            hops.append(url)
            status, headers, body = self.request(method, url, form)
            if status in (301, 302, 303, 307, 308) and headers.get("Location"):
                url, method, form = urllib.parse.urljoin(url, headers["Location"]), "GET", None
                continue
            return status, url, body, hops
        raise RuntimeError(f"too many redirects: {hops}")

    def cookie(self, name):
        return next((c for c in self.jar if c.name == name), None)

    def forget(self, name):
        for c in [c for c in self.jar if c.name == name]:
            self.jar.clear(c.domain, c.path, c.name)


def login_form(body):
    """The action of Keycloak's sign-in form, if the page is one."""
    m = re.search(r'<form\b[^>]*\bid="kc-form-login"[^>]*>', body or "")
    if not m:
        return None
    action = re.search(r'\baction="([^"]+)"', m.group(0))
    return html.unescape(action.group(1)) if action else None


def sign_in(browser, start, username, password):
    """Opens start; fills Keycloak's sign-in form each time one appears.

    Returns (status, final URL, body, hops, forms filled).
    """
    status, url, body, hops = browser.go(start)
    forms = 0
    while (action := login_form(body)) and forms < 3:
        forms += 1
        status, url, body, more = browser.go(action, "POST", {"username": username, "password": password})
        hops += more
    return status, url, body, hops, forms


def http(method, url, form=None, token=None, body=None):
    headers = {"Accept": "application/json"}
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return r.status, as_json(raw) if raw else None
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        return e.code, as_json(raw) or raw[:300]


def admin_token():
    status, body = http("POST", f"{KC}/realms/master/protocol/openid-connect/token", form={
        "grant_type": "password", "client_id": "admin-cli",
        "username": os.environ["KC_ADMIN_USER"], "password": os.environ["KC_ADMIN_PASSWORD"]})
    if status != 200:
        sys.exit(f"admin sign-in failed: {status} {body}")
    return body["access_token"]


def admin(path, method="GET", body=None, realm="namuroh"):
    return http(method, f"{KC}/admin/realms/{realm}{path}", token=admin_token(), body=body)


def user_id(username, realm="namuroh"):
    status, users = admin(f"/users?username={username}&exact=true", realm=realm)
    return users[0]["id"] if status == 200 and users else None


def check_token(client="s3-check", username="alice", password=PASSWORD, extra=None):
    """A token straight from Keycloak (direct grant, test-only client)."""
    form = {"grant_type": "password", "client_id": client, "client_secret": CHECK_SECRET,
            "username": username, "password": password, "scope": "openid"}
    status, body = http("POST", f"{KC}/realms/namuroh/protocol/openid-connect/token", form=form)
    if status != 200:
        sys.exit(f"direct grant for {client} failed: {status} {body}")
    return body["access_token"]


def call(svc, token=None):
    return http("GET", f"{SVC[svc]}/hello", token=token)


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def active_kid():
    status, keys = admin("/keys")
    return keys["active"]["RS256"]


def rotate():
    """Adds a new RSA signing key that outranks every current one."""
    status, keys = admin("/keys")
    priority = max(int(k.get("providerPriority", 0)) for k in keys["keys"]) + 100
    status, realm = admin("")
    status, body = admin("/components", "POST", {
        "name": f"rotated-{priority}", "providerId": "rsa-generated",
        "providerType": "org.keycloak.keys.KeyProvider", "parentId": realm["id"],
        "config": {"priority": [str(priority)], "enabled": ["true"], "active": ["true"],
                   "keySize": ["2048"], "algorithm": ["RS256"]}})
    return status


def wait_for_gateway():
    for _ in range(60):
        try:
            with urllib.request.urlopen(f"{GW}/healthz", timeout=5):
                return
        except OSError:
            time.sleep(2)
    sys.exit("the gateway never came up")


def sso(alice):
    """Steps 1-3: sign in once, open A, then B without signing in; C refuses."""
    print("-- single sign-on", flush=True)
    b = Browser()
    status, url, body, hops, forms = sign_in(b, f"{GW}/a/hello", "alice", PASSWORD)
    a = as_json(body) or {}
    report(status == 200 and a.get("service") == "svc-a", "open A: the gateway sends the browser to sign in, then to A",
           f"{status}, {len(hops)} hops, {forms} password form(s)")
    report(forms == 1, "exactly one password form")
    report(a.get("namuroh_uid") == alice, "A identifies the user by namuroh_uid = Keycloak's user ID", a.get("namuroh_uid"))
    c = b.cookie("namuroh_session")
    report(c is not None and c.has_nonstandard_attr("HttpOnly") and len(c.value) >= 43,
           "the gateway's session cookie is httpOnly and holds 256 random bits")
    status, url, body, hops = b.go(f"{GW}/b/hello")
    bb = as_json(body) or {}
    report(status == 200 and len(hops) == 1 and bb.get("service") == "svc-b",
           "open B: no trip to Keycloak, no password", f"{status}, {len(hops)} hop(s)")
    report(bb.get("namuroh_uid") == alice, "B sees the same namuroh_uid")
    status, url, body, hops = b.go(f"{GW}/c/hello")
    report(status == 403, "C refuses the user (not in group svc-c)", f"{status} {body.strip()[:80]}")
    return b, a.get("aud"), bb.get("aud")


def direct(expect_aud_a):
    """Calling services without the gateway, or with bad tokens."""
    print("-- direct calls", flush=True)
    for svc in ("a", "b"):
        status, body = call(svc)
        report(status == 401, f"{svc.upper()} without a token: refused", status)
    t = check_token()
    for svc in ("a", "b"):
        status, body = call(svc, t)
        report(status == 200, f"{svc.upper()} with a valid token straight from Keycloak", status)
    header = jwt.get_unverified_header(t)
    payload = jwt.decode(t, options={"verify_signature": False})
    attacker = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    status, jwks = http("GET", f"{KC}/realms/namuroh/protocol/openid-connect/certs")
    real = next(k for k in jwks["keys"] if k["kid"] == header["kid"])
    pem = jwt.PyJWK(real, algorithm="RS256").key.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    hs_input = f"{b64(json.dumps({'alg': 'HS256', 'typ': 'JWT', 'kid': header['kid']}).encode())}.{b64(json.dumps(payload).encode())}"
    parts = t.split(".")
    other = dict(payload, namuroh_uid=str(uuid.uuid4()))
    forged = {
        "signed with another key, under the real key ID": jwt.encode(payload, attacker, algorithm="RS256", headers={"kid": header["kid"]}),
        "alg none": f"{b64(json.dumps({'alg': 'none', 'typ': 'JWT', 'kid': header['kid']}).encode())}.{b64(json.dumps(payload).encode())}.",
        "HS256 keyed with the real public key": hs_input + "." + b64(hmac.new(pem, hs_input.encode(), hashlib.sha256).digest()),
        "payload changed (another namuroh_uid), signature kept": f"{parts[0]}.{b64(json.dumps(other).encode())}.{parts[2]}",
    }
    for label, token in forged.items():
        for svc in ("a", "b"):
            status, body = call(svc, token)
            reason = body.get("error", "") if isinstance(body, dict) else body
            report(status == 401, f"{svc.upper()}, forged: {label}", f"{status} {reason[:90]}")
    status, body = call("a", check_token("s3-check-nouid"))
    report(status == 401 and "namuroh_uid" in str(body), "A refuses a valid token with no namuroh_uid", f"{status} {body}")
    return t, payload["exp"]


def rotation(browser):
    """Keycloak's signing key rotates; services keep working, no restart."""
    print("-- key rotation", flush=True)
    old = active_kid()
    report(rotate() == 201, "add a new signing key that outranks the old one")
    new = active_kid()
    report(new != old, "Keycloak now signs with the new key", f"{old[:12]}… -> {new[:12]}…")
    report(jwt.get_unverified_header(check_token())["kid"] == new, "new tokens carry the new key ID")
    b2 = Browser()
    status_a, url, body, hops, forms = sign_in(b2, f"{GW}/a/hello", "alice", PASSWORD)
    report(forms == 1 and "/callback" in " ".join(hops),
           "a new sign-in works (the gateway fetched the new key to check the ID token)", f"{forms} form(s)")
    status_b, url, body, hops = b2.go(f"{GW}/b/hello")
    report(status_a == status_b == 200, "A and B accept tokens under the new key (each fetched it once)",
           f"A {status_a}, B {status_b}")
    status, url, body, hops = browser.go(f"{GW}/a/hello")
    report(status == 200, "the session from before the rotation still works (old key still published)", status)

    # A junk key ID spends each service's refresh allowance; then the key rotates again.
    junk = jwt.encode(jwt.decode(check_token(), options={"verify_signature": False}),
                      rsa.generate_private_key(public_exponent=65537, key_size=2048),
                      algorithm="RS256", headers={"kid": f"junk-{uuid.uuid4()}"})
    for svc in ("a", "b"):
        call(svc, junk)
    rotate()
    started = time.monotonic()
    first, ok = None, False
    while time.monotonic() - started < MIN_REFRESH + 15:
        t = check_token()
        results = [call(svc, t)[0] for svc in ("a", "b")]
        first = first or results
        if results == [200, 200]:
            ok = True
            break
        time.sleep(1)
    waited = time.monotonic() - started
    info("right after a junk key ID, then a second rotation", f"first try {first}; both accepted after {waited:.1f} s")
    report(ok and waited <= MIN_REFRESH + 3,
           f"accepted within the refresh limit ({MIN_REFRESH} s) even after a junk key ID", f"{waited:.1f} s")


def other_issuer():
    print("-- another issuer", flush=True)
    status, body = call("a", admin_token())
    report(status == 401, "A refuses a valid token from another realm (master)", f"{status} {body.get('error', '')[:90] if isinstance(body, dict) else body}")


def expired(token, exp):
    print("-- expiry", flush=True)
    wait = exp + LEEWAY + 1 - time.time()
    if wait > 0:
        time.sleep(wait)
    for svc in ("a", "b"):
        status, body = call(svc, token)
        report(status == 401, f"{svc.upper()} refuses the same token once expired (10 s lifespan, {LEEWAY} s leeway)",
               f"{status} {body.get('error', '')[:60] if isinstance(body, dict) else body}")


def sign_out(alice):
    print("-- sign-out", flush=True)
    b = Browser()
    sign_in(b, f"{GW}/a/hello", "alice", PASSWORD)
    # Another gateway session in the same browser: Keycloak's session lets it through.
    b.forget("namuroh_session")
    status, url, body, hops, forms = sign_in(b, f"{GW}/login?return_to=/a/hello", "alice", PASSWORD)
    report(status == 200 and forms == 0, "while Keycloak's session lives, a new gateway session needs no password",
           f"{status}, {forms} form(s)")
    status, _, body = b.request("POST", f"{GW}/logout")
    report(status == 200 and b.cookie("namuroh_session") is None, "sign out: the gateway clears its cookie", status)
    for svc in ("a", "b"):
        status, url, body, hops = b.go(f"{GW}/{svc}/hello")
        report(login_form(body) is not None, f"after signing out, {svc.upper()} asks for the password again",
               f"ended at {urllib.parse.urlsplit(url).path}")


def standin():
    print("-- an outside provider (the stand-in realm)", flush=True)
    b = Browser()
    status, url, body, hops, forms = sign_in(b, f"{GW}/login?idp=standin&return_to=/a/hello", "carol", STANDIN_PASSWORD)
    a = as_json(body) or {}
    went = [urllib.parse.urlsplit(h).path for h in hops]
    report(status == 200 and a.get("service") == "svc-a", "first sign-in through the stand-in lands on A",
           f"{status}; via {' > '.join(p for p in went if 'standin' in p or 'broker' in p)[:160]}"
           if status == 200 else f"{status} at {url}: {body[:300]}")
    uid = a.get("namuroh_uid")
    report(bool(uid and UUID.match(uid)), "the first token already carries a namuroh_uid", uid)
    carol = user_id("carol")
    outside = user_id("carol", realm="standin")
    report(uid == carol and uid != outside, "it is the new namuroh user's ID, not the provider's", f"namuroh {carol}, stand-in {outside}")
    status, links = admin(f"/users/{carol}/federated-identity")
    report(status == 200 and [(l["identityProvider"], l["userId"]) for l in links] == [("standin", outside)],
           "the namuroh user is linked to the stand-in's user")
    status, url, body, hops = b.go(f"{GW}/b/hello")
    report(status == 200 and (as_json(body) or {}).get("namuroh_uid") == uid, "B accepts the same user and namuroh_uid", status)
    b.request("POST", f"{GW}/logout")
    status, url, body, hops, forms = sign_in(b, f"{GW}/login?idp=standin&return_to=/a/hello", "carol", STANDIN_PASSWORD)
    report(status == 200 and (as_json(body) or {}).get("namuroh_uid") == uid,
           "signing in again through the stand-in gives the same namuroh_uid", f"{status}, {forms} form(s)")


def exchange_checks(aud_a, aud_b):
    print("-- per-service tokens (token exchange)", flush=True)
    report(aud_a == ["svc-a"] and aud_b == ["svc-b"], "A and B each got a token for their own audience only", f"A {aud_a}, B {aud_b}")
    times = []
    for _ in range(20):
        t = check_token()
        started = time.monotonic()
        status, body = http("POST", f"{KC}/realms/namuroh/protocol/openid-connect/token", form={
            "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
            "subject_token": t, "subject_token_type": "urn:ietf:params:oauth:token-type:access_token",
            "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
            "audience": "svc-a", "client_id": "s3-check", "client_secret": CHECK_SECRET})
        times.append((time.monotonic() - started) * 1000)
    narrowed = body.get("access_token") if isinstance(body, dict) else None
    report(narrowed is not None, "a token exchange for svc-a alone works", status if narrowed else f"{status} {body}")
    if narrowed:
        aud = jwt.decode(narrowed, options={"verify_signature": False})["aud"]
        info("exchanged token's audience", aud)
        report(call("a", narrowed)[0] == 200, "A accepts its own token")
        report(call("b", narrowed)[0] == 401, "B refuses A's token, so A can't replay it at B")
    info("token exchange time, 20 in a row", f"median {statistics.median(times):.0f} ms, max {max(times):.0f} ms")


def shared_checks(aud_a, aud_b):
    print("-- one token for every service", flush=True)
    info("audience of the token A and B received", f"A {aud_a}, B {aud_b}")
    report(aud_a == aud_b and {"svc-a", "svc-b", "svc-c"} <= set(aud_a or []),
           "A and B received the same token, valid at every service", "so A could replay it at B")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "shared"
    wait_for_gateway()
    alice = user_id("alice")
    info("alice's Keycloak user ID", alice)
    browser, aud_a, aud_b = sso(alice)
    if mode == "exchange":
        exchange_checks(aud_a, aud_b)
    else:
        shared_checks(aud_a, aud_b)
        token, exp = direct(aud_a)
        rotation(browser)
        other_issuer()
        expired(token, exp)
        sign_out(alice)
        standin()
    print("ALL PASS" if not failed else f"{failed} FAILED", flush=True)
    sys.exit(1 if failed else 0)
