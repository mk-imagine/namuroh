#!/usr/bin/env python3
"""Every manifest in the repository is in .github/dependabot.yml (ADR 0016).

Each service or tool adds its folders to dependabot.yml when it arrives. This
fails CI when one doesn't, so a new pin, such as the Rust `oracledb` crate in
a new service's Cargo.toml, still gets a PR for each new release (#72). It
also fails on a listed folder whose manifest is gone.

    check_coverage.py [ROOT]    exit 1 when a manifest's folder isn't listed, or a
                          listed folder has no such manifest

Manifests are the tracked files below, outside spikes/ and testdata/ folders.
compose.yaml isn't one: Oracle Free follows production by hand (ADR 0016).
Reads only the subset of YAML dependabot.yml uses. Standard library only.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

# Manifest file name -> Dependabot ecosystem.
MANIFESTS = {
    "Dockerfile": "docker",
    "go.mod": "gomod",
    "Cargo.toml": "cargo",
    "requirements.in": "pip",
    "package.json": "npm",
}
SKIPPED = ("spikes", "testdata")
CONFIG = ".github/dependabot.yml"

ECOSYSTEM = re.compile(r"^  - package-ecosystem:\s*(\S+)\s*$")
DIRECTORY = re.compile(r"^    directory:\s*\"?([^\"\s]+)\"?\s*$")
DIRECTORIES = re.compile(r"^    directories:\s*$")
ITEM = re.compile(r"^      - \"?([^\"\s]+)\"?\s*$")


def listed(config: str) -> dict[str, set[str]]:
    """Each ecosystem's folders, from dependabot.yml's text."""
    folders: dict[str, set[str]] = {}
    ecosystem = None
    in_list = False
    for line in config.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if m := ECOSYSTEM.match(line):
            ecosystem = m.group(1).strip("\"'")
            folders.setdefault(ecosystem, set())
            in_list = False
        elif ecosystem is None:
            continue
        elif m := DIRECTORY.match(line):
            folders[ecosystem].add(m.group(1))
            in_list = False
        elif DIRECTORIES.match(line):
            in_list = True
        elif in_list and (m := ITEM.match(line)):
            folders[ecosystem].add(m.group(1))
        else:
            in_list = False
    return folders


def manifests(paths: list[str]) -> dict[str, set[str]]:
    """Each ecosystem's folders, from the tracked files' paths."""
    found: dict[str, set[str]] = {}
    for path in paths:
        p = PurePosixPath(path)
        ecosystem = MANIFESTS.get(p.name)
        if ecosystem is None or any(part in SKIPPED for part in p.parts[:-1]):
            continue
        folder = "/" + str(p.parent) if str(p.parent) != "." else "/"
        found.setdefault(ecosystem, set()).add(folder)
    return found


def problems(config: str, paths: list[str]) -> list[str]:
    have = listed(config)
    want = manifests(paths)
    out = []
    for ecosystem in sorted(set(want) | set(have)):
        if ecosystem not in MANIFESTS.values():
            continue  # github-actions and the like: no manifest to find
        for folder in sorted(want.get(ecosystem, set()) - have.get(ecosystem, set())):
            out.append(f"{folder}: has a {ecosystem} manifest, but isn't in {CONFIG}'s {ecosystem} directories")
        for folder in sorted(have.get(ecosystem, set()) - want.get(ecosystem, set())):
            out.append(f"{folder}: in {CONFIG}'s {ecosystem} directories, but has no {ecosystem} manifest")
    return out


def main(argv: list[str]) -> int:
    root = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parents[2]
    paths = subprocess.run(
        ["git", "-C", str(root), "ls-files"], check=True, capture_output=True, text=True
    ).stdout.splitlines()
    found = problems((root / CONFIG).read_text(), paths)
    for problem in found:
        print(problem, file=sys.stderr)
    if found:
        return 1
    print(f"{CONFIG} lists every manifest's folder.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
