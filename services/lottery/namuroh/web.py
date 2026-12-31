"""What every service's HTTP layer shares, on Starlette (ADR 0008, "Python as
a server"): the contract's error shape, the refusals every handler can meet,
a body's size cap, and the application itself, which answers 401 to any path
or method it doesn't have, so a caller learns nothing about which exist."""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable, Sequence

import msgspec
from starlette.applications import Starlette
from starlette.requests import ClientDisconnect, Request
from starlette.responses import Response
from starlette.routing import Route

from . import log
from .check import BadRequest
from .db import Unavailable

MAX_BODY = 64 * 1024

type Handler = Callable[[Request], Awaitable[Response]]


def answer(body: msgspec.Struct, status: int = 200, headers: dict[str, str] | None = None) -> Response:
    """A generated Struct as JSON, so the type check sees every answer."""
    return Response(msgspec.json.encode(body), status_code=status, media_type="application/json", headers=headers)


def error(status: int, why: str) -> Response:
    """The error shape, the same in every contract."""
    headers = {"Cache-Control": "no-store"}
    if status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return Response(msgspec.json.encode({"error": why}), status_code=status, media_type="application/json",
                    headers=headers)


def guarded(handler: Handler) -> Handler:
    """A handler with the refusals they all share. A refused request is
    logged by the parameter and the rule it broke, never what was sent; an
    unexpected failure by its type and place."""

    @functools.wraps(handler)
    async def endpoint(request: Request) -> Response:
        try:
            return await handler(request)
        except BadRequest as e:
            log.info("refused", status=400, where=e.where, rule=e.rule)
            return error(400, e.why)
        except Unavailable:
            return error(503, "the database is unavailable")
        except Exception as e:
            log.error("request failed", **log.failure(e))
            return error(500, "internal error")

    return endpoint


async def read_body(request: Request, most: int = MAX_BODY) -> bytes:
    """The request's body, cut off as soon as it passes the cap, sent whole
    or chunked, as the gateway sends every write. uvicorn has no cap."""
    out = bytearray()
    try:
        async for chunk in request.stream():
            out += chunk
            if len(out) > most:
                raise BadRequest("body", "size", f"the body is over {most} bytes")
    except ClientDisconnect:
        raise BadRequest("body", "whole", "the body was cut off") from None
    return bytes(out)


async def _unknown(request: Request, exc: Exception) -> Response:
    log.info("refused", status=401, rule="no such route")
    return error(401, "unauthorized")


def application(routes: Sequence[Route]) -> Starlette:
    """The service's routes, each handler guarded by its caller."""
    app = Starlette(routes=routes, exception_handlers={404: _unknown, 405: _unknown})
    # By default Starlette answers /games/ with a redirect to /games, at the
    # service's own address inside the network, for any method.
    app.router.redirect_slashes = False
    return app
