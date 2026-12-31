"""What every service's HTTP layer shares (namuroh.web)."""

import json
from pathlib import Path

import msgspec
import pytest
from asgi import call
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from namuroh import web
from namuroh.check import Contract
from namuroh.db import Unavailable


class Size(msgspec.Struct):
    size: int


async def size(request: Request) -> Response:
    return web.answer(Size(len(await web.read_body(request, most=10))))


async def broken(request: Request) -> Response:
    raise ValueError("SECRET")


async def unavailable(request: Request) -> Response:
    raise Unavailable("ORA-02391")


async def picky(request: Request) -> Response:
    Contract(Path(__file__).with_name("shapes.json")).param("game", "GameId", "SECRET")
    return web.answer(Size(0))


APP = web.application([
    Route("/size", web.guarded(size), methods=["POST"]),
    Route("/broken", web.guarded(broken), methods=["GET"]),
    Route("/unavailable", web.guarded(unavailable), methods=["GET"]),
    Route("/picky", web.guarded(picky), methods=["GET"]),
])


@pytest.mark.parametrize("method, path", [
    ("GET", "/"), ("GET", "/nothing"), ("GET", "/broken/"), ("GET", "/broken\n"), ("GET", "//broken"),
    ("POST", "/broken"), ("DELETE", "/broken"), ("OPTIONS", "/broken"), ("GET", "/size"), ("GET", "/size/"),
    ("TRACE", "/nothing"),
])
def test_any_other_path_or_method_is_401(method: str, path: str) -> None:
    got = call(APP, method, path)
    assert (got.status, got.json()) == (401, {"error": "unauthorized"})
    assert got.headers["www-authenticate"] == "Bearer"
    assert got.headers["cache-control"] == "no-store"
    assert "allow" not in got.headers and "location" not in got.headers


@pytest.mark.parametrize("path, status, why", [
    ("/broken", 500, "internal error"),
    ("/unavailable", 503, "the database is unavailable"),
])
def test_failures_have_the_error_shape(path: str, status: int, why: str) -> None:
    got = call(APP, "GET", path)
    assert (got.status, got.json()) == (status, {"error": why})
    assert got.headers["content-type"] == "application/json"
    assert got.headers["cache-control"] == "no-store"


def test_logs_a_failure_by_type_and_place(capsys: pytest.CaptureFixture[str]) -> None:
    call(APP, "GET", "/broken")
    out = capsys.readouterr().out
    line = json.loads(out)
    assert (line["level"], line["msg"], line["error"]) == ("ERROR", "request failed", "ValueError")
    assert "test_web.py:" in line["at"]
    assert "SECRET" not in out


def test_logs_a_refusal_by_parameter_and_rule(capsys: pytest.CaptureFixture[str]) -> None:
    got = call(APP, "GET", "/picky")
    out = capsys.readouterr().out
    line = json.loads(out)
    assert got.status == 400
    assert (line["where"], line["rule"]) == ("game", "pattern")
    assert "SECRET" not in out and "SECRET" not in got.body.decode()


def test_a_body_stops_at_the_cap() -> None:
    assert call(APP, "POST", "/size", chunks=(b"12345", b"67890")).json() == {"size": 10}
    # Refused at the first chunk past the cap, with more still to come.
    assert call(APP, "POST", "/size", chunks=(b"12345", b"678901", b"x" * 100)).status == 400
    assert call(APP, "POST", "/size", chunks=(b"x" * 11,)).status == 400


def test_a_body_cut_off_is_refused() -> None:
    assert call(APP, "POST", "/size", chunks=()).status == 400
