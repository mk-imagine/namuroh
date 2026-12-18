"""The spike against the local stack's Keycloak: real exchanged tokens, as the
gateway gets them (ADR 0006), checked by the Rust spike. Standard
library only. Run by keycloak-check.sh; prints claims, never a token.

- alice signs in (local-check, direct grant), and her token is exchanged for
  whoami's audience alone, as the gateway does;
- the service accepts the exchanged token, saves and lists a place, and
  refuses a malformed body with 400;
- carol, in no group, is refused with 403; a token without whoami's
  audience, with 401.
"""

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

KC = "http://keycloak:8080/realms/namuroh/protocol/openid-connect/token"
SVC = "http://quakes:8080"
failures = []


def secret(name):
    with open(f"/run/secrets/{name}", encoding="utf-8") as f:
        return f.read().removesuffix("\n")


CLIENT = {"client_id": "local-check", "client_secret": secret("kc_local_check_secret")}


def check(ok, what):
    print(f"{'PASS' if ok else 'FAIL'} {what}")
    if not ok:
        failures.append(what)


def post_form(fields):
    data = urllib.parse.urlencode({**CLIENT, **fields}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(KC, data=data), timeout=30) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def sign_in(user):
    status, body = post_form({"grant_type": "password", "username": user,
                              "password": secret("kc_local_test_password"), "scope": "openid"})
    assert status == 200, f"{user} can't sign in: {status} {body}"
    return body["access_token"]


def exchange(token, audience):
    return post_form({"grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                      "subject_token": token,
                      "subject_token_type": "urn:ietf:params:oauth:token-type:access_token",
                      "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
                      "audience": audience})


def claims(token):
    body = token.split(".")[1]
    c = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    return {k: c.get(k) for k in ("iss", "aud", "azp", "namuroh_uid", "groups")} | {"lifetime": c["exp"] - c["iat"]}


def call(method, path, token, body=None, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(SVC + path, data=data, method=method,
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


for _ in range(60):  # the service may still be starting
    try:
        urllib.request.urlopen(SVC + "/places", timeout=2)
    except urllib.error.HTTPError:
        break
    except OSError:
        time.sleep(1)

alice = sign_in("alice")
status, ex = exchange(alice, "whoami")
check(status == 200, f"alice's token is exchanged for whoami's audience: {status}")
token = ex["access_token"]
c = claims(token)
print(f"     exchanged token's claims: {c}")
check(c["aud"] in ("whoami", ["whoami"]), f"its audience is whoami alone: {c['aud']}")

status, body = call("GET", "/places", token)
check(status == 200 and body == {"places": []}, f"GET /places accepts it, none yet: {status} {body}")
place = {"name": "home", "latitude": 37.77, "longitude": -122.42, "radius_km": 100}
status, saved = call("POST", "/places", token, place)
check(status == 201 and saved.get("latitude") == 37.77, f"POST /places saves one, coordinates as numbers: {status} {saved}")
status, body = call("GET", "/places", token)
check(status == 200 and [p["id"] for p in body.get("places", [])] == [saved.get("id")], f"GET /places lists it: {status} {body}")
status, body = call("POST", "/places", token, {**place, "latitude": 91})
check(status == 400, f"POST /places with latitude 91: {status} {body}")
status, body = call("POST", "/places", token, raw=b"null")
check(status == 400, f"POST /places with null: {status} {body}")

status, ex = exchange(alice, "account")
if status == 200:
    status, body = call("GET", "/places", ex["access_token"])
    check(status == 401, f"a token exchanged for another audience (account) is refused: {status} {body}")
else:
    print(f"     (exchange for audience account refused by Keycloak: {status} {ex.get('error')})")

carol = sign_in("carol")
status, ex = exchange(carol, "whoami")
tok = ex["access_token"] if status == 200 else carol
status, body = call("GET", "/places", tok)
check(status == 403, f"carol, in no group, is refused: {status} {body}")

print("ALL PASS" if not failures else f"{len(failures)} FAILED")
sys.exit(1 if failures else 0)
