#!/usr/bin/env python3
"""Which images changed since the last release (ADR 0011, #91, #92), for the
release workflow:

    changed.py BEFORE AFTER     prints, for $GITHUB_OUTPUT,
                                images=<JSON list> and record=true|false

BEFORE is the last release record's commit, not the push's own "before": a
run that GitHub cancelled while it waited, or one that failed, published no
record, so the next run releases its changes too. An image changed when a
file under one of its paths (images.json) changed between the two commits.
Every image is released when there is no usable BEFORE (no record yet, one
that didn't verify, or a manual run) or when images.json itself changed. A
record is published when any image is released, production's compose
file (under deploy/release/) changed, or one of the deployer's own files
the record carries (deploy/deployer/files.txt, or the list itself; #233).
Standard library only.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

IMAGES = Path(__file__).with_name("images.json")
DEPLOYER_LIST = "deploy/deployer/files.txt"
SHA = re.compile(r"^[0-9a-f]{40}$")
# What the record carries besides the digests (ADR 0011): production's
# compose file, and the deployer's own files (#233).
RECORD_FILES = "deploy/release/"


def deployer_files(text: str) -> set[str]:
    """The paths files.txt lists ("MODE PATH" lines), and the list itself."""
    lines = (line.split() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#"))
    return {parts[1] for parts in lines} | {DEPLOYER_LIST}


def changed_files(before: str, after: str) -> list[str] | None:
    """The files changed between two commits, or None if BEFORE isn't usable."""
    if not SHA.match(before) or set(before) == {"0"} or not SHA.match(after):
        return None
    if subprocess.run(["git", "cat-file", "-e", f"{before}^{{commit}}"], capture_output=True).returncode:
        return None
    out = subprocess.run(["git", "diff", "--name-only", before, after], capture_output=True, text=True, check=True)
    return [line for line in out.stdout.splitlines() if line]


def pick(images: list[dict], files: list[str] | None) -> list[dict]:
    if files is None or "tools/release/images.json" in files:
        return images
    return [i for i in images if any(f.startswith(p) for f in files for p in i["paths"])]


def needs_record(chosen: list[dict], files: list[str] | None, deployer: set[str] = frozenset()) -> bool:
    return bool(chosen) or files is None or any(f.startswith(RECORD_FILES) or f in deployer for f in files)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    images = json.loads(IMAGES.read_text())
    files = changed_files(argv[0], argv[1])
    chosen = pick(images, files)
    print("images=" + json.dumps(chosen, separators=(",", ":")))
    deployer = deployer_files((IMAGES.resolve().parents[2] / DEPLOYER_LIST).read_text())
    print(f"record={'true' if needs_record(chosen, files, deployer) else 'false'}")
    print(f"releasing: {', '.join(i['name'] for i in chosen) or 'nothing'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
