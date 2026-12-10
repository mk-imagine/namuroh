"""S1 spike pass check: each service signs in as its runtime user, writes
and reads its own schema, cannot read the other's, and cannot change table
definitions. Exit 0 only if every check passes."""
import json
import sys
import urllib.request

SERVICES = {"svc-go": "http://svc-go:8080", "svc-rust": "http://svc-rust:8080"}


def call(method, url):
    req = urllib.request.Request(url, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


failed = 0
for name, base in SERVICES.items():
    for label, method, path, ok in [
        ("health", "GET", "/health",
         lambda b: b.get("ok") is True and str(b.get("user", "")).endswith("_APP")),
        ("roundtrip", "POST", "/roundtrip", lambda b: b.get("ok") is True),
        ("isolation", "GET", "/isolation", lambda b: b.get("blocked") is True),
        ("no ddl", "GET", "/ddl", lambda b: b.get("blocked") is True),
    ]:
        status, body = call(method, base + path)
        passed = status == 200 and ok(body)
        failed += not passed
        print(f"{'PASS' if passed else 'FAIL'} {name} {label}: {status} {body}")

print("ALL PASS" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
