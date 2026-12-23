#!/usr/bin/env python3
"""Keeps Keycloak's Oracle driver files at the version Keycloak names (ADR 0016).

Keycloak's own pom.xml names the driver it tests each release with, as its
`oracle-jdbc.version` property. The driver files (`ojdbc17`, `orai18n`) in
services/keycloak/Dockerfile must be that version, for the Keycloak release on
the Dockerfile's FROM line.

    driver.py check  DOCKERFILE   exit 1 when the driver differs from Keycloak's
    driver.py update DOCKERFILE   rewrite both ADD lines (URL and checksum) to
                                  Keycloak's version; exit 3 when nothing changed

`update` downloads both jars from Maven Central and checks each against the
SHA-256 Central publishes beside it; a jar without one is refused.

The Dockerfile is untrusted text when this runs on a Dependabot PR (ADR 0016's
workflow): the Keycloak tag must match a strict version pattern before it goes
into a URL, and only its release part (26.8.2 of 26.8.2-4) ever does. Standard library only.
"""

from __future__ import annotations

import hashlib
import http.client
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

# A release (26.8.2), or quay.io's rebuild of one (26.8.2-4): the same Keycloak
# on a newer base image, under a tag that never moves. The plain tag moves to
# the newest rebuild. Only the release part ever goes into a URL.
TAG = re.compile(r"^(?P<release>\d{1,3}\.\d{1,3}\.\d{1,3})(?:-\d{1,3})?$")
VERSION = re.compile(r"^\d{1,3}(\.\d{1,3}){3,4}$")
FROM = re.compile(r"^FROM quay\.io/keycloak/keycloak:([^@\s]+)@sha256:[0-9a-f]{64}\s*$", re.MULTILINE)
ARTIFACTS = {
    "ojdbc17": "com/oracle/database/jdbc/ojdbc17",
    "orai18n": "com/oracle/database/nls/orai18n",
}
CENTRAL = "https://repo1.maven.org/maven2"
POM = "https://raw.githubusercontent.com/keycloak/keycloak/{tag}/pom.xml"
POM_VERSION = re.compile(r"<oracle-jdbc\.version>([^<]+)</oracle-jdbc\.version>")

Fetch = Callable[[str], bytes]


class DriverError(Exception):
    pass


def fetch(url: str) -> bytes:
    """GETs a URL, retried up to 3 times: a dropped connection isn't a failed
    check, and a truncated jar would fail its checksum anyway."""
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError:
            raise
        except (OSError, http.client.HTTPException):
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))
    raise AssertionError("unreachable")


@dataclass
class Pins:
    tag: str
    versions: dict[str, str]  # artifact -> version in its ADD URL


def add_line(artifact: str) -> re.Pattern[str]:
    """The `--checksum=` line and the URL line of one artifact's ADD."""
    path = re.escape(ARTIFACTS[artifact])
    return re.compile(
        r"--checksum=sha256:(?P<sum>[0-9a-f]{64}) \\\n"
        rf"(?P<indent>\s*){re.escape(CENTRAL)}/{path}/(?P<v1>[^/]+)/{artifact}-(?P<v2>[^/]+)\.jar",
    )


def read(dockerfile: str) -> Pins:
    froms = FROM.findall(dockerfile)
    if len(froms) != 1:
        raise DriverError("want exactly one `FROM quay.io/keycloak/keycloak:<tag>@sha256:<digest>` line")
    tag = froms[0]
    if not TAG.match(tag):
        raise DriverError(f"Keycloak's tag {tag!r} isn't a version such as 26.8.2 or 26.8.2-4")
    versions = {}
    for artifact in ARTIFACTS:
        found = list(add_line(artifact).finditer(dockerfile))
        if len(found) != 1:
            raise DriverError(f"want exactly one ADD --checksum line for {artifact}")
        m = found[0]
        if m["v1"] != m["v2"] or not VERSION.match(m["v1"]):
            raise DriverError(f"{artifact}'s URL holds no clear version")
        versions[artifact] = m["v1"]
    return Pins(tag, versions)


def named_version(tag: str, get: Fetch = fetch) -> str:
    """The driver version Keycloak's pom.xml names for this release: a
    rebuild's is its release's, since only the base image changed."""
    m = TAG.match(tag)
    if not m:
        raise DriverError(f"Keycloak's tag {tag!r} isn't a version such as 26.8.2 or 26.8.2-4")
    release = m["release"]
    pom = get(POM.format(tag=release)).decode()
    found = POM_VERSION.findall(pom)
    if len(found) != 1 or not VERSION.match(found[0]):
        raise DriverError(f"Keycloak {release}'s pom.xml names no clear oracle-jdbc.version")
    return found[0]


def jar_sha256(artifact: str, version: str, get: Fetch = fetch) -> str:
    """Downloads a jar and checks it against Central's published SHA-256."""
    base = f"{CENTRAL}/{ARTIFACTS[artifact]}/{version}/{artifact}-{version}.jar"
    try:
        published = get(base + ".sha256").decode().split()[0].strip().lower()
    except Exception as e:  # noqa: BLE001 - any failure means no checksum to trust
        raise DriverError(f"{artifact} {version}: Central publishes no SHA-256 ({e})") from e
    if not re.fullmatch(r"[0-9a-f]{64}", published):
        raise DriverError(f"{artifact} {version}: Central's SHA-256 file holds no SHA-256")
    actual = hashlib.sha256(get(base)).hexdigest()
    if actual != published:
        raise DriverError(f"{artifact} {version}: the jar's SHA-256 is {actual}, Central publishes {published}")
    return actual


def check(dockerfile: str, get: Fetch = fetch) -> list[str]:
    pins = read(dockerfile)
    want = named_version(pins.tag, get)
    return [
        f"{artifact} is {have}, but Keycloak {pins.tag} names {want} (ADR 0016: run driver.py update)"
        for artifact, have in pins.versions.items()
        if have != want
    ]


def update(dockerfile: str, get: Fetch = fetch) -> tuple[str, str]:
    """The Dockerfile with both driver files at Keycloak's version, and that version."""
    pins = read(dockerfile)
    want = named_version(pins.tag, get)
    out = dockerfile
    for artifact in ARTIFACTS:
        if pins.versions[artifact] == want:
            continue
        digest = jar_sha256(artifact, want, get)

        def repl(m: re.Match[str], artifact: str = artifact, digest: str = digest) -> str:
            return (
                f"--checksum=sha256:{digest} \\\n"
                f"{m['indent']}{CENTRAL}/{ARTIFACTS[artifact]}/{want}/{artifact}-{want}.jar"
            )

        out = add_line(artifact).sub(repl, out, count=1)
    return out, want


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in ("check", "update"):
        print(__doc__, file=sys.stderr)
        return 2
    path = Path(argv[1])
    text = path.read_text()
    try:
        if argv[0] == "check":
            problems = check(text)
            for p in problems:
                print(f"driver check: {p}", file=sys.stderr)
            if not problems:
                pins = read(text)
                print(f"driver check: Keycloak {pins.tag} names {pins.versions['ojdbc17']}, as pinned")
            return 1 if problems else 0
        new, version = update(text)
        if new == text:
            print(f"driver update: already at {version}, as Keycloak names")
            return 3
        path.write_text(new)
        print(f"driver update: now {version}, as Keycloak {read(new).tag} names")
        return 0
    except DriverError as e:
        print(f"driver: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
