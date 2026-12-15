"""Production's realm is the local one minus its test-only parts (#92):
  python3 services/keycloak/realm_drift.py
The local realm adds test users (alice, carol) and the local-check client,
which never belong in a real environment. Both hold the user drill, disabled
and with no password, which only the restore drill enables, on its copy
(ADR 0009). Anything else that differs is
drift: change both files, or name the difference here. Standard library only.
"""

import json
import sys
from pathlib import Path

REALMS = Path(__file__).with_name("realm")
TEST_ONLY_CLIENTS = {"local-check"}
TEST_ONLY_USERS = {"alice", "carol"}


def production_from(local: dict) -> dict:
    r = dict(local)
    r["users"] = [u for u in r.get("users", []) if u["username"] not in TEST_ONLY_USERS]
    r["clients"] = [c for c in r["clients"] if c["clientId"] not in TEST_ONLY_CLIENTS]
    return r


def main() -> int:
    local = json.loads((REALMS / "local" / "namuroh.json").read_text())
    production = json.loads((REALMS / "production" / "namuroh.json").read_text())
    if production != production_from(local):
        print("realm_drift.py: production's realm isn't the local one minus its test users and "
              f"{', '.join(sorted(TEST_ONLY_CLIENTS))}", file=sys.stderr)
        return 1
    if any(u["username"] in TEST_ONLY_USERS or u.get("enabled") or u.get("credentials")
           for u in production.get("users", [])) or any(c["clientId"] in TEST_ONLY_CLIENTS for c in production["clients"]):
        print("realm_drift.py: production's realm holds a test-only part, or a user enabled or with a password",
              file=sys.stderr)
        return 1
    print("realm_drift.py: production's realm is the local one minus its test-only parts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
