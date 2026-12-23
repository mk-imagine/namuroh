#!/usr/bin/env python3
"""Candidate 3: fail when tools/browser's Playwright image and pip pin disagree.

The image (the Dockerfile's FROM tag, vX.Y.Z-<distro>) holds the browser
builds; the pip package (requirements.in, and requirements.txt compiled from
it) names the builds it launches. A release moves both, so the three versions
must be equal (#243, #264). Standard library only; reads three files, no
Docker and no network.

    python3 spikes/playwright-pairing/check_pairing.py               # this checkout
    python3 spikes/playwright-pairing/check_pairing.py --root DIR    # another tree

Exit 0 when they agree, 1 when they don't or a version can't be found.
"""

import argparse
import re
import sys
from pathlib import Path

BROWSER = Path("tools/browser")
IMAGE = "mcr.microsoft.com/playwright/python"
FROM = re.compile(
    r"^FROM\s+" + re.escape(IMAGE) + r":v(?P<version>\d+\.\d+\.\d+)(?:-[a-z]+)?(?:@sha256:[0-9a-f]{64})?\s*$",
    re.MULTILINE,
)
PIN = re.compile(r"^playwright==(?P<version>\S+?)(?:\s|\\|$)", re.MULTILINE)


def versions(root: Path) -> dict[str, str | None]:
    """Each source's Playwright version, or None where it isn't found."""
    found: dict[str, str | None] = {}
    dockerfile = (root / BROWSER / "Dockerfile").read_text()
    m = FROM.search(dockerfile)
    found["Dockerfile FROM tag"] = m["version"] if m else None
    for name in ("requirements.in", "requirements.txt"):
        m = PIN.search((root / BROWSER / name).read_text())
        found[f"{name} pin"] = m["version"] if m else None
    return found


def problems(found: dict[str, str | None]) -> list[str]:
    missing = [source for source, version in found.items() if version is None]
    if missing:
        return [f"no Playwright version found in: {', '.join(missing)}"]
    if len(set(found.values())) > 1:
        listed = "; ".join(f"{source} {version}" for source, version in found.items())
        return [
            f"Playwright's versions disagree ({listed}). The image's browsers and "
            "the pip package must be the same release: move both in one PR."
        ]
    return []


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args(argv)
    found = versions(args.root)
    for source, version in found.items():
        print(f"{source}: {version}")
    errors = problems(found)
    for error in errors:
        print(f"FAIL: {error}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
