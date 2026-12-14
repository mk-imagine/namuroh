#!/usr/bin/env python3
"""Which images a push to main changed (ADR 0011, #91), for the release
workflow's matrix:

    changed.py BEFORE AFTER     prints images=<JSON list> for $GITHUB_OUTPUT

An image changed when a file under one of its paths (images.json) changed
between the two commits. Every image is released when there is no usable
BEFORE (a first push, or a manual run) or when images.json itself changed.
Standard library only.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

IMAGES = Path(__file__).with_name("images.json")
SHA = re.compile(r"^[0-9a-f]{40}$")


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


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    images = json.loads(IMAGES.read_text())
    chosen = pick(images, changed_files(argv[0], argv[1]))
    print("images=" + json.dumps(chosen, separators=(",", ":")))
    print(f"releasing: {', '.join(i['name'] for i in chosen) or 'nothing'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
