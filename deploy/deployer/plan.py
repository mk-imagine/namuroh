"""The deployer's reading of a release record (ADR 0011, ADR 0013, #92).

  plan.py images RELEASE_JSON REGISTRY
      prints "NAME REF" for each image the record lists, after checking each
      is REGISTRY/namuroh-NAME@sha256:<digest>
  plan.py check RESOLVED_JSON RELEASE_JSON SECRETS_DIR
      the allowlist: the record's compose file, as rendered in the sandbox
      (`docker compose config --format json`), may ask only for ordinary
      container settings

`check`'s exit 0 prints the plan as JSON: the secrets to fetch, the services to start
in order, the one-off steps (profile `deploy`), the project's networks, and
which of those are ways out of the VM (ADR 0021, "Egress").
Exit 1 prints each refusal on stderr. Refused, among others: privileged
mode, added capabilities, devices, host folders, the host's network or
process namespaces, any security option but no-new-privileges (#251), an
image the record doesn't list, a secret outside SECRETS_DIR or named for
the deployer itself (deployer-...), and any setting not on the lists
below. A secret NAME.version is NAME's Vault version number, which
the deployer writes from the same read as NAME's value (#169): NAME must be
handed over too. Standard library only.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

TOP = {"name", "services", "networks", "volumes", "secrets"}
SERVICE = {
    "image", "command", "entrypoint", "environment", "healthcheck", "depends_on", "networks",
    "ports", "expose", "volumes", "tmpfs", "secrets", "restart", "mem_limit", "mem_reservation",
    "memswap_limit", "cpus", "cpu_shares", "pids_limit", "user", "read_only", "init",
    "stop_grace_period", "stop_signal", "labels", "profiles", "hostname", "working_dir",
    "extra_hosts", "shm_size", "ulimits", "logging", "deploy", "pull_policy", "platform",
    "cap_drop", "attach", "security_opt",
}
# security_opt's one value (#251): it only takes privileges away. The rest,
# such as seccomp=unconfined, apparmor=unconfined or label=disable, would
# lift the VM's own confinement of a container.
SECURITY_OPTS = {"no-new-privileges:true"}
NETWORK = {"name", "ipam", "driver", "internal", "labels", "attachable", "enable_ipv6"}
# The networks the VM's firewall lets reach port 443, as production's compose
# file names them. The deployer checks both sides: these do, no other does.
WAYS_OUT = ("exit", "front")
VOLUME = {"name", "labels"}
SECRET = {"name", "file"}
SERVICE_VOLUME = {"type", "source", "target", "read_only", "volume", "tmpfs"}
LOGGING_DRIVERS = {"json-file", "local"}
DEPLOY = {"resources", "restart_policy"}
# Vault's names, as infra/'s vm_secret_names lists them (db-admin, ...),
# or one with .version, for its version number.
SECRET_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,62}(\.version)?$")
VERSION = ".version"
IMAGE_NAME = re.compile(r"^[a-z][a-z0-9-]{0,62}$")
# The deployer's own secrets, such as the registry token, never reach a
# container (ADR 0013).
RESERVED = re.compile(r"^deployer[-_]")


def check(resolved: dict, release: dict, secrets_dir: str) -> tuple[list[str], dict]:
    problems: list[str] = []
    bad = problems.append
    images = set(release.get("images", {}).values())
    for key in resolved:
        if key not in TOP and not key.startswith("x-"):
            bad(f"top level: {key} isn't allowed")

    networks = resolved.get("networks") or {}
    for name, net in networks.items():
        net = net or {}
        for key in net:
            if key not in NETWORK:
                bad(f"network {name}: {key} isn't allowed")
        if net.get("driver") not in (None, "bridge"):
            bad(f"network {name}: driver {net.get('driver')} isn't allowed")

    volumes = resolved.get("volumes") or {}
    for name, vol in volumes.items():
        for key in vol or {}:
            if key not in VOLUME:
                bad(f"volume {name}: {key} isn't allowed")

    secrets = resolved.get("secrets") or {}
    for name, sec in secrets.items():
        sec = sec or {}
        for key in sec:
            if key not in SECRET:
                bad(f"secret {name}: {key} isn't allowed")
        if not SECRET_NAME.match(name) or RESERVED.match(name):
            bad(f"secret {name}: not a name a service may have")
        if sec.get("file") != f"{secrets_dir}/{name}":
            bad(f"secret {name}: must be the deployer's file {secrets_dir}/{name}, not {sec.get('file')}")

    services = resolved.get("services") or {}
    if not services:
        bad("no services")
    for name, svc in services.items():
        where = f"service {name}"
        for key in svc:
            if key not in SERVICE:
                bad(f"{where}: {key} isn't allowed")
        if svc.get("image") not in images:
            bad(f"{where}: image {svc.get('image')} isn't one the record lists")
        for net in svc.get("networks") or {}:
            if net not in networks:
                bad(f"{where}: network {net} isn't the project's own")
        for v in svc.get("volumes") or []:
            for key in v:
                if key not in SERVICE_VOLUME:
                    bad(f"{where}: volume option {key} isn't allowed")
            if v.get("type") == "volume":
                if v.get("source") not in volumes:
                    bad(f"{where}: volume {v.get('source')} isn't one the file declares")
            elif v.get("type") != "tmpfs":
                bad(f"{where}: a {v.get('type')} mount isn't allowed: {v.get('source')} -> {v.get('target')}")
        for s in svc.get("secrets") or []:
            src = s.get("source")
            if src not in secrets:
                bad(f"{where}: secret {src} isn't declared")
            if s.get("target", f"/run/secrets/{src}") != f"/run/secrets/{src}" or set(s) - {"source", "target"}:
                bad(f"{where}: secret {src} must be mounted plainly at /run/secrets/{src}")
        for opt in svc.get("security_opt") or []:
            if opt not in SECURITY_OPTS:
                bad(f"{where}: security option {opt} isn't allowed")
        driver = (svc.get("logging") or {}).get("driver")
        if driver is not None and driver not in LOGGING_DRIVERS:
            bad(f"{where}: logging driver {driver} isn't allowed")
        for key in svc.get("deploy") or {}:
            if key not in DEPLOY:
                bad(f"{where}: deploy.{key} isn't allowed")
        for dep in svc.get("depends_on") or {}:
            if dep not in services:
                bad(f"{where}: depends on {dep}, which isn't a service")

    used = {s.get("source") for svc in services.values() for s in svc.get("secrets") or []}
    for name in sorted(n for n in used if isinstance(n, str) and n.endswith(VERSION)):
        if name.removesuffix(VERSION) not in used:
            bad(f"secret {name}: {name.removesuffix(VERSION)}'s version, so {name.removesuffix(VERSION)} must be handed over too")

    if problems:
        return problems, {}
    steps = [n for n, s in services.items() if "deploy" in (s.get("profiles") or [])]
    running = [n for n in order(services) if not services[n].get("profiles")]
    used = sorted({s["source"] for svc in services.values() for s in svc.get("secrets") or []})
    plan = {
        "secrets": used,
        "services": running,
        "steps": sorted(steps),
        "networks": sorted((net or {}).get("name", name) for name, net in networks.items()),
        "ways_out": sorted((networks[name] or {}).get("name", name) for name in WAYS_OUT if name in networks),
    }
    return [], plan


def order(services: dict) -> list[str]:
    """Services in dependency order, each after what it depends on; ties by
    name. A cycle is left to Compose, which refuses it."""
    done: list[str] = []
    seen: set[str] = set()

    def visit(n: str, path: tuple[str, ...]) -> None:
        if n in seen or n in path:
            return
        for dep in sorted(services[n].get("depends_on") or {}):
            if dep in services:
                visit(dep, path + (n,))
        seen.add(n)
        done.append(n)

    for n in sorted(services):
        visit(n, ())
    return done


def images(release: dict, registry: str) -> tuple[list[str], list[tuple[str, str]]]:
    problems, out = [], []
    listed = release.get("images")
    if not isinstance(listed, dict) or not listed:
        return ["release.json lists no images"], []
    for name, ref in sorted(listed.items()):
        if not IMAGE_NAME.match(name) or not isinstance(ref, str) or not re.fullmatch(
                rf"{re.escape(registry)}/namuroh-{re.escape(name)}@sha256:[0-9a-f]{{64}}", ref):
            problems.append(f"image {name}: not {registry}/namuroh-{name}@sha256:<digest>: {ref}")
        else:
            out.append((name, ref))
    return problems, out


def main(argv: list[str]) -> int:
    if argv[:1] == ["images"] and len(argv) == 3:
        problems, listed = images(json.loads(Path(argv[1]).read_text()), argv[2])
        for p in problems:
            print(f"plan.py: refused: {p}", file=sys.stderr)
        for name, ref in listed:
            print(name, ref)
        return 1 if problems else 0
    if argv[:1] != ["check"] or len(argv) != 4:
        print(__doc__, file=sys.stderr)
        return 2
    resolved = json.loads(Path(argv[1]).read_text())
    release = json.loads(Path(argv[2]).read_text())
    problems, plan = check(resolved, release, argv[3].rstrip("/"))
    for p in problems:
        print(f"plan.py: refused: {p}", file=sys.stderr)
    if problems:
        return 1
    json.dump(plan, sys.stdout)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
