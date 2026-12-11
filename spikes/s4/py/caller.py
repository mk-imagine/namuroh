"""S4's Python caller: exchanges the contract's types with the Go service.

contract.py is generated from contract/contract.json at build time.
msgspec checks every decode against the types, so a missing field or a wrong
type raises instead of passing through.
"""

import os
import sys
import urllib.error
import urllib.request
from typing import Any

import msgspec

from contract import Heartbeat, HeartbeatAck, Manifest, Status

BASE = os.environ.get("SVC_URL", "http://svc-go:8000")
failed = 0


def call(method: str, path: str, body: bytes | None = None) -> tuple[int, bytes]:
    req = urllib.request.Request(BASE + path, data=body, method=method, headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def report(ok: bool, what: str) -> None:
    global failed
    failed += not ok
    print(f"{'PASS' if ok else 'FAIL'} py: {what}", flush=True)


status, body = call("GET", "/manifest")
try:
    manifest = msgspec.json.decode(body, type=Manifest)
    report(status == 200 and manifest.version >= 1,
           f"GET /manifest decoded as Manifest: id {manifest.id}, version {manifest.version}, {len(manifest.permissions)} permission(s)")
except msgspec.ValidationError as e:
    report(False, f"decode Manifest: {e}")

heartbeat = Heartbeat(
    service_id="caller-py",
    instance_id="3c2b1a09-8f7e-4d6c-9b5a-4f3e2d1c0b9a",
    base_url="http://caller-py:8000",
    health_path="/healthz",
    status=Status.ready,
    sent_at="2026-12-10T12:00:00Z",
    data_paths=["/posts"],
    load=0.75,
)
status, body = call("POST", "/heartbeat", msgspec.json.encode(heartbeat))
ack = msgspec.json.decode(body, type=HeartbeatAck)
report(status == 200 and ack.accepted and ack.service_id == heartbeat.service_id and ack.ttl_seconds >= 1,
       f"POST /heartbeat answered with a HeartbeatAck: accepted {ack.accepted}, ttl {ack.ttl_seconds} s")

# The Go service's own checks, with raw JSON that a typed caller can't send.
good: dict[str, Any] = msgspec.to_builtins(heartbeat)
for what, raw, want in [
    ("a required field missing (instance_id)", {k: v for k, v in good.items() if k != "instance_id"}, 400),
    ("a status outside the enum", {**good, "status": "sleeping"}, 400),
    ("load above its maximum of 1", {**good, "load": 1.5}, 400),
    ("sent_at that isn't a date-time", {**good, "sent_at": "yesterday"}, 400),
]:
    status, body = call("POST", "/heartbeat", msgspec.json.encode(raw))
    report(status == want, f"Go refuses a heartbeat with {what}: {status} {body.decode().strip()[:90]}")
odd: list[tuple[str, dict[str, Any] | None]] = [
    ("a field the contract doesn't have", {**good, "region": "us-west"}),
    ("a body of null", None),
]
for what, value in odd:
    status, body = call("POST", "/heartbeat", msgspec.json.encode(value))
    print(f"INFO py: Go given a heartbeat with {what}: {status} {body.decode().strip()[:90]}", flush=True)

sys.exit(1 if failed else 0)
