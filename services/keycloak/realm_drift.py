"""Production's realm is the local one minus its test-only parts (#92):
  python3 services/keycloak/realm_drift.py
The local realm adds test users (alice, carol, bob) and the local-check
client, which never belong in a real environment, and the admin group, which
the app shows its admin area to (ADR 0018): production's waits on a decision
to add it there too, and bob is its member here. Both hold the user drill, disabled
and with no password, which only the restore drill enables, on its copy
(ADR 0009). Anything else that differs is
drift: change both files, or name the difference here. The master realm's
file (master.json) is the same in both, frontendUrl included: the admin
console is at http://localhost:8081 locally as in production (#141), and
the owner run (owner-run.sh) sets the same URL first.
Standard library only.
"""

import json
import sys
from pathlib import Path

REALMS = Path(__file__).with_name("realm")
TEST_ONLY_CLIENTS = {"local-check"}
TEST_ONLY_USERS = {"alice", "carol", "bob"}
TEST_ONLY_GROUPS = {"admin"}


def production_from(local: dict) -> dict:
    r = dict(local)
    r["users"] = [u for u in r.get("users", []) if u["username"] not in TEST_ONLY_USERS]
    r["clients"] = [c for c in r["clients"] if c["clientId"] not in TEST_ONLY_CLIENTS]
    r["groups"] = [g for g in r.get("groups", []) if g["name"] not in TEST_ONLY_GROUPS]
    return r


def main() -> int:
    local = json.loads((REALMS / "local" / "namuroh.json").read_text())
    production = json.loads((REALMS / "production" / "namuroh.json").read_text())
    if production != production_from(local):
        print("realm_drift.py: production's realm isn't the local one minus its test users and "
              f"{', '.join(sorted(TEST_ONLY_CLIENTS))}", file=sys.stderr)
        return 1
    if any(u["username"] in TEST_ONLY_USERS or u.get("enabled") or u.get("credentials")
           for u in production.get("users", [])) or any(c["clientId"] in TEST_ONLY_CLIENTS for c in production["clients"]) \
            or any(g["name"] in TEST_ONLY_GROUPS for g in production.get("groups", [])):
        print("realm_drift.py: production's realm holds a test-only part, or a user enabled or with a password",
              file=sys.stderr)
        return 1
    print("realm_drift.py: production's realm is the local one minus its test-only parts")
    if json.loads((REALMS / "local" / "master.json").read_text()) != \
            json.loads((REALMS / "production" / "master.json").read_text()):
        print("realm_drift.py: the master realm's file differs between local and production", file=sys.stderr)
        return 1
    print("realm_drift.py: the master realm's file is the same in both")
    url = json.loads((REALMS / "production" / "master.json").read_text())["attributes"]["frontendUrl"]
    if f"attributes.frontendUrl={url}" not in REALMS.with_name("owner-run.sh").read_text():
        print(f"realm_drift.py: owner-run.sh doesn't set the master realm's frontendUrl to {url}", file=sys.stderr)
        return 1
    print("realm_drift.py: the owner run sets the same frontendUrl")
    return 0


if __name__ == "__main__":
    sys.exit(main())
