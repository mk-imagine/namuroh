"""Requests to an application in the same process, by the ASGI interface
uvicorn uses, so the tests need no server and no HTTP client."""

import asyncio
import json
from collections.abc import MutableMapping
from dataclasses import dataclass
from typing import Any

from starlette.types import ASGIApp


@dataclass(frozen=True)
class Answer:
    status: int
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body)


async def request(app: ASGIApp, method: str, path: str, query: bytes = b"",
                  chunks: tuple[bytes, ...] = (b"",), headers: dict[str, str] | None = None) -> Answer:
    """`path` as the router sees it, percent-decoded."""
    left = list(chunks)
    status, got, body = 0, {}, b""

    async def receive() -> MutableMapping[str, Any]:
        if not left:
            return {"type": "http.disconnect"}
        chunk = left.pop(0)
        return {"type": "http.request", "body": chunk, "more_body": bool(left)}

    async def send(message: MutableMapping[str, Any]) -> None:
        nonlocal status, got, body
        if message["type"] == "http.response.start":
            status = message["status"]
            got = {k.decode().lower(): v.decode() for k, v in message["headers"]}
        else:
            body += message.get("body", b"")

    scope: dict[str, Any] = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1", "method": method,
        "scheme": "http", "path": path, "raw_path": path.encode(), "root_path": "", "query_string": query,
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {"host": "test"}).items()],
        "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8080),
    }
    await app(scope, receive, send)
    return Answer(status, got, body)


def call(app: ASGIApp, method: str, path: str, query: bytes = b"", chunks: tuple[bytes, ...] = (b"",),
         headers: dict[str, str] | None = None) -> Answer:
    return asyncio.run(request(app, method, path, query, chunks, headers))
