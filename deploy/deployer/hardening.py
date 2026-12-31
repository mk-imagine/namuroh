"""Every service is locked down (#251, ADR 0011), in production's compose
file and in the local stack's; and in production's, each takes only its own
runtime secret (ADR 0002, ADR 0013).

  hardening.py RELEASE_JSON LOCAL_JSON

Each is its file as `docker compose config --format json` renders it, every
profile included; check-release.sh renders both, in the deployer's sandbox.
Each service in either file must set
  read_only: true                           a read-only root filesystem:
                                            what it writes goes to a tmpfs
                                            it lists, or to a named volume
  cap_drop: [ALL]                           no Linux capabilities
  security_opt: [no-new-privileges:true]    no privileges gained on exec,
                                            from a setuid program or a
                                            file capability
unless EXCEPTIONS below excuses it, with the reason. A service in both
files must set the same values for these, for tmpfs and for mem_limit, so
the local stack's tests run production's settings; and the gateway the same
SERVICES and PUBLIC_READS, so what the browser test finds public is what
production makes public.

In production's file, service X may take db-svc-X-runtime, its runtime
user's password, and no other secret unless SECRETS below names it, with
the reason: a new service that signs in as its own runtime user needs no
entry. Any other database secret, a schema owner's among them, is for a
one-off job (profile deploy) alone, whatever SECRETS says.

An exception for a service the file doesn't have, for a setting the service
sets after all, or for a secret it doesn't take, is refused too, so both
lists stay short and true. Exit 1 prints each problem on stderr. Not one of
the deployer's own files: CI runs it, through check-release.sh. Standard
library only.
"""

from __future__ import annotations

import json
import sys
from fnmatch import fnmatchcase
from pathlib import Path

RELEASE = "deploy/release/compose.yaml"
LOCAL = "compose.yaml"
REQUIRED = ("read_only", "cap_drop", "security_opt")
# Compared between the two files, for a service both run.
SAME = (*REQUIRED, "tmpfs", "mem_limit")
# And in a service's environment: what the web reaches, and what of it with
# no session.
SAME_ENVIRONMENT = {"gateway": ("SERVICES", "PUBLIC_READS")}
NO_NEW_PRIVILEGES = "no-new-privileges:true"

# Each file's services that can't take a setting: file -> service ->
# (the settings it's excused from, why). Keep it short: a service that only
# writes a folder takes a tmpfs there, not an exception.
EXCEPTIONS: dict[str, dict[str, tuple[frozenset[str], str]]] = {
    RELEASE: {},
    LOCAL: {
        "db": (frozenset(REQUIRED),
               "Oracle Free, the local stack's alone: its image writes its database, its logs and its"
               " sockets throughout its own folders, and each run starts from empty anyway. Production's"
               " database is Autonomous Database, in no container."),
    },
}

# What a service in production's file takes besides its own runtime secret:
# service -> (the secrets, * matching any run of characters, why).
SECRETS: dict[str, tuple[tuple[str, ...], str]] = {
    "migrate": (("db-*",),
                "The migrations sign in as ADMIN and as each schema's owner, and set every database user's"
                " password (ADR 0003)."),
    "keycloak-owner": (("db-svc-keycloak-owner", "keycloak-bootstrap-admin"),
                       "Keycloak's owner run creates and changes its tables, and its first admin (ADR 0004)."),
    "keycloak-config": (("keycloak-bootstrap-admin", "keycloak-client-gateway"),
                        "It signs in to Keycloak as the admin and sets the gateway's client secret (ADR 0004)."),
    "redis": (("redis-gateway",), "The password it asks the gateway for (ADR 0006)."),
    "gateway": (("keycloak-client-gateway", "redis-gateway"),
                "It signs in to Keycloak as its client, and to Redis (ADR 0006)."),
}


def sets(svc: dict, setting: str) -> bool:
    """Whether a rendered service sets a required setting as required."""
    if setting == "read_only":
        return svc.get("read_only") is True
    if setting == "cap_drop":
        return "ALL" in (svc.get("cap_drop") or [])
    if setting == "security_opt":
        return NO_NEW_PRIVILEGES in (svc.get("security_opt") or [])
    raise ValueError(setting)


HOW = {
    "read_only": "read_only isn't true: give what it writes a tmpfs, or a named volume",
    "cap_drop": "cap_drop doesn't drop ALL",
    "security_opt": f"security_opt doesn't hold {NO_NEW_PRIVILEGES}",
}


def same(value):
    """A setting's value, for comparing two files: a list's order doesn't
    matter."""
    return sorted(value) if isinstance(value, list) else value


def compared(name: str, svc: dict) -> dict:
    """What a service both files run must set the same in each."""
    env = svc.get("environment") or {}
    return {s: same(svc.get(s)) for s in SAME} | {s: env.get(s) for s in SAME_ENVIRONMENT.get(name, ())}


def check_secrets(services: dict, excused: dict = SECRETS) -> list[str]:
    """Each service in production's file takes only its own runtime secret,
    or what SECRETS names."""
    problems: list[str] = []
    bad = problems.append
    for name, svc in sorted(services.items()):
        own = f"db-svc-{name}-runtime"
        taken = sorted({s.get("source") for s in svc.get("secrets") or []})
        patterns, _ = excused.get(name, ((), ""))
        for secret in taken:
            if secret == own:
                continue
            if not any(fnmatchcase(secret, p) for p in patterns):
                bad(f"{RELEASE}: service {name} takes secret {secret}: a service takes only its own runtime"
                    f" secret, {own}; or name it in hardening.py's SECRETS, with the reason")
            elif secret.startswith("db-") and "deploy" not in (svc.get("profiles") or []):
                bad(f"{RELEASE}: service {name} takes secret {secret}, which only a one-off job"
                    " (profile deploy) may")
        for p in patterns:
            if not any(fnmatchcase(secret, p) for secret in taken):
                bad(f"{RELEASE}: service {name} takes no secret {p}: remove it from hardening.py's SECRETS")
    for name in sorted(set(excused) - set(services)):
        bad(f"{RELEASE}: hardening.py's SECRETS names service {name}, which the file doesn't have")
    return problems


def check(files: dict[str, dict], exceptions: dict = EXCEPTIONS, secrets: dict = SECRETS) -> list[str]:
    """files maps each file's name (RELEASE, LOCAL) to its rendering."""
    problems: list[str] = []
    bad = problems.append
    for name, resolved in files.items():
        services = resolved.get("services") or {}
        excused = exceptions.get(name, {})
        for svc_name, svc in sorted(services.items()):
            skip, _ = excused.get(svc_name, (frozenset(), ""))
            for setting in REQUIRED:
                if setting in skip:
                    if sets(svc, setting):
                        bad(f"{name}: service {svc_name} sets {setting}: remove its exception in hardening.py")
                elif not sets(svc, setting):
                    bad(f"{name}: service {svc_name}: {HOW[setting]}; or excuse it in hardening.py's"
                        " EXCEPTIONS, with the reason")
        for svc_name in sorted(set(excused) - set(services)):
            bad(f"{name}: hardening.py excuses service {svc_name}, which the file doesn't have")

    release = (files.get(RELEASE) or {}).get("services") or {}
    local = (files.get(LOCAL) or {}).get("services") or {}
    problems += check_secrets(release, secrets)
    for svc_name in sorted(set(release) & set(local)):
        ours, theirs = compared(svc_name, local[svc_name]), compared(svc_name, release[svc_name])
        for setting in ours:
            if ours[setting] != theirs[setting]:
                bad(f"service {svc_name}: {setting} is {json.dumps(theirs[setting])} in {RELEASE} but"
                    f" {json.dumps(ours[setting])} in {LOCAL}: the local stack's tests must run production's settings")
    return problems


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    files = {RELEASE: json.loads(Path(argv[0]).read_text()), LOCAL: json.loads(Path(argv[1]).read_text())}
    problems = check(files)
    for p in problems:
        print(f"hardening.py: {p}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
