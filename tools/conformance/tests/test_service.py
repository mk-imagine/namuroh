"""The suite, run as it ships against a stand-in for fixture/'s service
(service.py), for the checks ADR 0008's revision of 2026-12-28 adds (#201):
that a service with nothing wrong passes them, that each fault fails the
checks that name it and no other, and that every request carries its
operation's required query parameters. In a process of its own each time, as
run_suite.py runs it; all in the suite's container, with no network."""

import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixture"
SUITE = HERE.parent / "suite"
sys.path.insert(0, str(SUITE))

import issuer  # noqa: E402  the suite's, for a key to sign with
from service import FAULTS, serve  # noqa: E402

VALUE = "GET /games/{name}/value"


@pytest.fixture(scope="module")
def keys(tmp_path_factory):
    folder = tmp_path_factory.mktemp("keys")
    issuer.new_key("k1", folder)
    return folder


def run(server, keys, *files, contract=FIXTURE):
    """Runs the suite's files, or all of them, against the service; its
    outcomes, "passed", "skipped" or "failed" by (file, test), and its output."""
    report = keys / "report.xml"
    report.unlink(missing_ok=True)
    env = {**os.environ, "TARGET_URL": server.url, "CONTRACT_DIR": str(contract), "KEYS_DIR": str(keys),
           "ISSUER": "https://issuer.test", "AUDIENCE": "fixture", "GROUP": "fixture"}
    done = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "--tb=short",
                           f"--junitxml={report}", *(str(SUITE / f) for f in files or ["."])],
                          env=env, capture_output=True, text=True, timeout=120)
    outcomes = {}
    for case in ET.parse(report).iter("testcase") if report.exists() else ():
        kinds = {child.tag for child in case}
        outcomes[case.get("classname").split(".")[-1], case.get("name")] = \
            "failed" if kinds & {"failure", "error"} else "skipped" if "skipped" in kinds else "passed"
    return outcomes, done.stdout + done.stderr


def failed(outcomes) -> set[str]:
    """What the failed tests are for: their names' part in brackets."""
    return {test.partition("[")[2].removesuffix("]") for (_, test), outcome in outcomes.items()
            if outcome == "failed"}


def test_a_right_service_passes(keys):
    with serve() as server:
        outcomes, output = run(server, keys, "test_query.py", "test_public.py")
    assert outcomes and failed(outcomes) == set(), output


# Each fault, and all it should fail.
CAUGHT = {
    "a missing required parameter ignored": {
        f"{VALUE}: no jackpot", *(f"{method} /plays/{{name}}: no year" for method in ("GET", "PUT", "DELETE"))},
    "the order ignored": {
        f"{VALUE}: cash over jackpot", f"{VALUE}: min_share over max_share",
        f"{VALUE}: min_share over max_share's default", f"{VALUE}: max_share under min_share's default"},
    "the order checked only between values sent": {
        f"{VALUE}: min_share over max_share's default", f"{VALUE}: max_share under min_share's default"},
    "an equal value refused": {
        f"{VALUE}?cash=10000000000&jackpot=10000000000", f"{VALUE}?jackpot=1000000&cash=1000000",
        f"{VALUE}?min_share=100&max_share=100", f"{VALUE}?max_share=0&min_share=0"},
    "a date checked by its pattern alone": {f"{VALUE}: on an impossible date"},
    "a date cut from a date and time": {f"{VALUE}: on a date with a time"},
    "a date with any separator": {f"{VALUE}: on a date with another separator"},
    "an enum ignored": {f"{VALUE}: filing outside its enum"},
    "an enum read in any case": {f"{VALUE}: filing outside its enum"},
}


def test_every_fault_has_its_checks():
    assert set(CAUGHT) == FAULTS


@pytest.mark.parametrize("fault", CAUGHT)
def test_a_fault_fails_its_checks_and_no_other(keys, fault):
    with serve(fault) as server:
        outcomes, output = run(server, keys, "test_query.py", "test_public.py")
    assert failed(outcomes) == CAUGHT[fault], output


def test_every_request_carries_the_required_parameters(keys):
    """The whole suite, whose files each call the secured operations: the
    token checks, bodies, conditional writes, paths, queries and answers. The
    stand-in checks no token, so many of them fail; what counts is what they
    sent. The only requests without a required parameter are the checks that
    leave it out, one an operation."""
    with serve() as server:
        outcomes, output = run(server, keys)
    calling = {file for (file, test), outcome in outcomes.items() if "/plays/{name}" in test and outcome != "skipped"}
    assert calling == {p.stem for p in SUITE.glob("test_*.py")}, output
    without = []
    for request in server.requests:
        method, address = request.split(" ")
        required = {"games": "jackpot", "plays": "year"}.get(address.split("/")[1])
        if required and required not in parse_qs(urlsplit(address).query):
            without.append(request)
    assert sorted(without) == ["DELETE /plays/game-a", "GET /games/game-a/value",
                               "GET /plays/game-a", "PUT /plays/game-a"]


def test_a_required_parameter_with_no_example_stops_the_suite(keys, tmp_path):
    shutil.copy(FIXTURE / "contract.json", tmp_path)
    openapi = yaml.safe_load((FIXTURE / "openapi.yaml").read_text())
    del openapi["paths"]["/plays/{name}"]["parameters"][1]["example"]
    (tmp_path / "openapi.yaml").write_text(yaml.safe_dump(openapi))
    with serve() as server:
        outcomes, output = run(server, keys, contract=tmp_path)
    assert "/plays/{name}: query parameter 'year' needs an example" in output
    assert not outcomes and server.requests == []
