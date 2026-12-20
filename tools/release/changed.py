#!/usr/bin/env python3
"""Which images changed since the last release (ADR 0011, #91, #92), for the
release workflow:

    changed.py BEFORE AFTER     prints, for $GITHUB_OUTPUT,
                                images=<JSON list> and record=true|false

BEFORE is the last release record's commit, not the push's own "before": a
run that GitHub cancelled while it waited, or one that failed, published no
record, so the next run releases its changes too. An image changed when a
file under one of its paths (images.json) changed between the two commits;
its paths are exactly the files its build reads (#234, test_changed.py).
Every image is released when there is no usable BEFORE (no record yet, one
that didn't verify, or a manual run). A change to images.json releases only
the images whose own entry changed: a new one, one built differently, or one
whose paths now reach further (#234). Images built from one context are
released together. A record is published when any image is released,
images.json changed, production's compose file (under deploy/release/)
changed, or one of the deployer's own files the record carries
(deploy/deployer/files.txt, or the list itself; #233). Standard library only.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

IMAGES = Path(__file__).with_name("images.json")
LIST = "tools/release/images.json"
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


def images_at(commit: str) -> list[dict] | None:
    """images.json as it was at a commit, or None if the commit had none."""
    out = subprocess.run(["git", "show", f"{commit}:{LIST}"], capture_output=True, text=True)
    return json.loads(out.stdout) if out.returncode == 0 else None


def entries_changed(images: list[dict], before: list[dict] | None) -> set[str]:
    """The images whose own entry changed since BEFORE's images.json: new,
    built differently (any key but paths), or with a path that none of its old
    paths holds. Narrower paths alone release nothing: the old paths covered
    every file the build reads, so the image already holds them all. With no
    list to compare, every image."""
    if before is None:
        return {i["name"] for i in images}
    old = {i["name"]: i for i in before}

    def build(entry: dict) -> dict:
        return {k: v for k, v in entry.items() if k != "paths"}

    return {i["name"] for i in images
            if i["name"] not in old or build(i) != build(old[i["name"]])
            or not all(any(p.startswith(q) for q in old[i["name"]]["paths"]) for p in i["paths"])}


def pick(images: list[dict], files: list[str] | None, before: list[dict] | None = None) -> list[dict]:
    """The images to release, from the files changed and, when images.json is
    one of them, its entries as they were (BEFORE's list). Images built from
    one context are released together: app and app-render agree on their
    components and asset names only if built from the same commit (ADR 0019)."""
    if files is None:
        return images
    names = entries_changed(images, before) if LIST in files else set()
    names |= {i["name"] for i in images if any(f.startswith(p) for f in files for p in i["paths"])}
    contexts = {i["context"] for i in images if i["name"] in names}
    return [i for i in images if i["context"] in contexts]


def needs_record(chosen: list[dict], files: list[str] | None, deployer: set[str] = frozenset()) -> bool:
    # The record lists every image images.json lists (record.py), so a change
    # to the list changes the record: an entry removed leaves it.
    return bool(chosen) or files is None or any(f == LIST or f.startswith(RECORD_FILES) or f in deployer for f in files)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    images = json.loads(IMAGES.read_text())
    files = changed_files(argv[0], argv[1])
    before = images_at(argv[0]) if files is not None and LIST in files else None
    chosen = pick(images, files, before)
    print("images=" + json.dumps(chosen, separators=(",", ":")))
    deployer = deployer_files((IMAGES.resolve().parents[2] / DEPLOYER_LIST).read_text())
    print(f"record={'true' if needs_record(chosen, files, deployer) else 'false'}")
    print(f"releasing: {', '.join(i['name'] for i in chosen) or 'nothing'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
