"""Writes a release record (ADR 0011, #92): the commit, and one digest for
every image in images.json, for the deployer to deploy whole; and the
version of the deployer's own files the record carries in deployer/ (#233,
deployer-files.sh), which the deployer installs.

  record.py PREVIOUS_RELEASE_JSON|none RELEASED COMMIT REGISTRY DEPLOYER_VERSION > release.json

RELEASED holds one line per image this run released: "NAME REF@sha256:...".
Every other image keeps its digest from the previous record. With no
previous record (the first, or one that didn't verify), the run must have
released every image. RELEASE_IMAGES names another images.json (tests).
"""

import json
import os
import re
import sys
from pathlib import Path

IMAGES = Path(os.environ.get("RELEASE_IMAGES", Path(__file__).with_name("images.json")))
COMMIT = re.compile(r"^[0-9a-f]{40}$")
DIGEST = re.compile(r"^[0-9a-f]{64}$")


class RecordError(Exception):
    pass


def ref_pattern(registry: str, name: str) -> re.Pattern:
    return re.compile(rf"^{re.escape(registry)}/namuroh-{re.escape(name)}@sha256:[0-9a-f]{{64}}$")


def build(names: list[str], previous: dict | None, released: dict[str, str], commit: str, registry: str,
          deployer: str) -> dict:
    if not COMMIT.match(commit):
        raise RecordError(f"not a full commit ID: {commit!r}")
    if not DIGEST.match(deployer):
        raise RecordError(f"not the deployer's files' version, a SHA-256: {deployer!r}")
    for name in released:
        if name not in names:
            raise RecordError(f"released an image images.json doesn't list: {name}")
    kept = (previous or {}).get("images", {})
    images = {}
    for name in names:
        ref = released.get(name) or kept.get(name)
        if ref is None:
            raise RecordError(f"no digest for {name}: no earlier record holds it, so release every image (a manual run)")
        if not ref_pattern(registry, name).match(ref):
            raise RecordError(f"{name}'s image isn't {registry}/namuroh-{name}@sha256:<digest>: {ref}")
        images[name] = ref
    return {"commit": commit, "deployer": {"version": deployer}, "images": images}


def read_released(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        name, ref = line.split()
        if name in out:
            raise RecordError(f"{name} released twice")
        out[name] = ref
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 5:
        print(__doc__, file=sys.stderr)
        return 2
    previous_path, released_path, commit, registry, deployer = argv
    names = [i["name"] for i in json.loads(IMAGES.read_text())]
    previous = None if previous_path == "none" else json.loads(Path(previous_path).read_text())
    try:
        record = build(names, previous, read_released(Path(released_path)), commit, registry, deployer)
    except RecordError as e:
        print(f"record.py: {e}", file=sys.stderr)
        return 1
    json.dump(record, sys.stdout, indent=2, sort_keys=True)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
