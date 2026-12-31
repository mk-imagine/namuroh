"""The container's own probe (namuroh.liveness, namuroh.healthcheck)."""

import http.client

import pytest

from namuroh import healthcheck, liveness


def get(port: int, path: str) -> int:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("GET", path)
        return conn.getresponse().status
    finally:
        conn.close()


def test_the_probe_follows_the_api(capfd: pytest.CaptureFixture[str]) -> None:
    listening = True
    server = liveness.start(lambda: listening, ("127.0.0.1", 0))
    port = server.server_address[1]
    try:
        assert get(port, "/") == 200
        assert get(port, "/other") == 503
        assert healthcheck.main(("127.0.0.1", port)) == 0
        listening = False
        assert get(port, "/") == 503
        assert healthcheck.main(("127.0.0.1", port)) == 1
    finally:
        server.shutdown()
        server.server_close()
    assert healthcheck.main(("127.0.0.1", port)) == 1
    assert capfd.readouterr() == ("", "")


def test_a_path_of_the_services_own() -> None:
    line: str | None = None
    server = liveness.start(lambda: False, ("127.0.0.1", 0), {"/feed": lambda: line})
    address = ("127.0.0.1", int(server.server_address[1]))
    try:
        assert get(address[1], "/feed") == 503 and liveness.ask("/feed", address) is None
        line = "on 13.4 0"
        assert liveness.ask("/feed", address) == line   # whether or not the API listens
        assert get(address[1], "/") == 503
    finally:
        server.shutdown()
        server.server_close()
    assert liveness.ask("/feed", address) is None


def test_the_probe_is_on_the_loopback_alone() -> None:
    assert liveness.ADDRESS[0] == "127.0.0.1"
