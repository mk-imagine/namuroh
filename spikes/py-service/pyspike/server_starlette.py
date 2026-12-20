"""Candidate B: Starlette on uvicorn (ASGI, asyncio), the async pool.
Starlette gives the routing, path parameters, HEAD for each GET, the
request's stream and the lifespan; uvicorn (h11) the HTTP parsing, chunked
bodies included. The checks are the same modules as candidate A's.

How a request learns the user: @signed_in runs ADR 0007's check before the
handler and passes it the token's namuroh_uid, or answers 401 or 403 itself.
Starlette's own AuthenticationMiddleware would set request.user instead, but
its refusals are plain text, without WWW-Authenticate or the contract's
error shape, and it has no 403 apart from requires()."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import sys

import msgspec
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from . import check, db, liveness, log, token
from .config import Config, ConfigError


def respond(status: int, body, headers: dict | None = None) -> Response:
    return Response(msgspec.json.encode(body), status_code=status, media_type="application/json",
                    headers=headers)


def refused(r: token.Refused) -> Response:
    log.info("refused", status=r.status, why=r.why)
    if r.status == 401:
        return respond(401, {"error": "unauthorized"}, {"WWW-Authenticate": "Bearer"})
    return respond(r.status, {"error": "forbidden"})


class State:
    cfg: Config
    contract: check.Contract
    checker: token.Checker
    pool: db.AsyncPool


S = State()


def guarded(fn):
    """The refusals every handler shares, as candidate A's handle()."""
    @functools.wraps(fn)
    async def endpoint(request: Request) -> Response:
        try:
            return await fn(request)
        except check.BadRequest as e:
            return respond(400, {"error": e.why})
        except token.Refused as r:
            return refused(r)
        except db.Unavailable:
            return respond(503, {"error": "the database is unavailable"})
        except Exception as e:
            log.error("request failed", error=type(e).__name__, detail=str(e)[:200])
            return respond(500, {"error": "internal error"})
    return endpoint


async def user(request: Request) -> str:
    """ADR 0007's check; an unknown key ID's refresh waits on a thread, so the
    event loop never blocks on the issuer."""
    raw, kid = S.checker.header_kid(request.headers.get("authorization"))
    key = S.checker.keys.known(kid)
    if key is None:
        key = await asyncio.to_thread(S.checker.keys.get, kid)
    return S.checker.verify(raw, key)


def signed_in(fn):
    @functools.wraps(fn)
    async def endpoint(request: Request):
        return await fn(request, await user(request))
    return endpoint


async def read_body(request: Request) -> bytes:
    out = bytearray()
    async for chunk in request.stream():
        out += chunk
        if len(out) > check.MAX_BODY:
            raise check.BadRequest(f"the body is over {check.MAX_BODY} bytes")
    return bytes(out)


@guarded
async def list_games(request: Request) -> Response:
    q = S.contract.query("GameQuery", request.scope["query_string"].decode("latin-1"))
    limit = 50 if q.limit is msgspec.UNSET else q.limit
    max_price = None if q.max_price is msgspec.UNSET else q.max_price
    return respond(200, {"games": await S.pool.games(limit, max_price)})


@guarded
async def get_game(request: Request) -> Response:
    game = await S.pool.game(S.contract.param("GameId", request.path_params["game_id"]))
    return respond(200, game) if game else respond(404, {"error": "no such game"})


@guarded
@signed_in
async def picks(request: Request, uid: str) -> Response:
    if request.method == "GET":
        return respond(200, {"picks": await S.pool.picks(uid)})
    new = S.contract.body("NewPick", await read_body(request))
    return respond(201, await S.pool.save(uid, new))


async def unknown(request: Request, exc) -> Response:
    return refused(token.Refused(401, "no such route"))


async def watch_loop() -> None:
    """The spike's own instrument: logs when the event loop wakes over 0.5 s
    late, which tells a blocked loop from a slow database (README, "Memory
    and a short load")."""
    loop = asyncio.get_running_loop()
    while True:
        t = loop.time()
        await asyncio.sleep(0.1)
        late = loop.time() - t - 0.1
        if late > 0.5:
            log.warn("event loop late", ms=round(late * 1000))


@contextlib.asynccontextmanager
async def lifespan(app):
    keys = token.Keys(S.cfg.keys_url)
    await asyncio.to_thread(keys.start)
    S.contract = check.Contract(S.cfg.skip_schema_check)
    S.checker = token.Checker(keys, S.cfg.issuer, S.cfg.audience, S.cfg.group)
    S.pool = db.AsyncPool(S.cfg)
    watcher = asyncio.create_task(watch_loop())
    yield
    watcher.cancel()
    await S.pool.close()


app = Starlette(
    routes=[
        Route("/games", list_games, methods=["GET"]),
        Route("/games/{game_id}", get_game, methods=["GET"]),
        Route("/picks", picks, methods=["GET", "POST"]),
    ],
    exception_handlers={404: unknown, 405: unknown},
    lifespan=lifespan,
)


def main() -> None:
    try:
        S.cfg = Config.load()
    except ConfigError as e:
        log.error("configuration", error=str(e))
        sys.exit(2)
    server = uvicorn.Server(uvicorn.Config(
        app, host="0.0.0.0", port=8080, lifespan="on", log_config=None, access_log=False,
        server_header=False, timeout_graceful_shutdown=5))
    liveness.start(lambda: server.started and not server.should_exit)
    log.info("starting", port=8080, server="starlette", pool_max=S.cfg.pool_max,
             idle_timeout=S.cfg.idle_timeout, skip_schema_check=S.cfg.skip_schema_check)
    server.run()
    log.info("stopped")


if __name__ == "__main__":
    main()
