"""Writes a changed copy of the contract, for S4's tests: mutate.py <change> <out-dir>."""
import json
import shutil
import sys
from pathlib import Path

change, out = sys.argv[1], Path(sys.argv[2])
here = Path(__file__).parent / "contract"
c = json.loads((here / "contract.json").read_text())
d = c["$defs"]


def add_required(name: str, field: str, schema: dict) -> None:
    d[name]["properties"][field] = schema
    d[name]["required"].append(field)


if change == "rename":  # a field renamed: Heartbeat.service_id becomes service
    hb = d["Heartbeat"]
    hb["properties"] = {("service" if k == "service_id" else k): v for k, v in hb["properties"].items()}
    hb["required"] = ["service" if k == "service_id" else k for k in hb["required"]]
elif change == "request-required":  # a new required field in a request
    add_required("Heartbeat", "region", {"type": "string"})
elif change == "response-required":  # a new required field in a response
    add_required("Manifest", "owner", {"type": "string"})
elif change == "type-change":  # a field's type changed: integer to string
    d["HeartbeatAck"]["properties"]["ttl_seconds"] = {"type": "string"}
elif change == "optional-field":  # a compatible change, for the out-of-date check
    d["Heartbeat"]["properties"]["zone"] = {"type": "string"}
elif change == "strict":  # closed objects: no fields beyond the contract's
    for name in ("Manifest", "Heartbeat", "HeartbeatAck"):
        d[name]["additionalProperties"] = False
else:
    sys.exit(f"unknown change {change}")

out.mkdir(parents=True, exist_ok=True)
(out / "contract.json").write_text(json.dumps(c, indent=2) + "\n")
shutil.copy(here / "openapi.yaml", out / "openapi.yaml")
