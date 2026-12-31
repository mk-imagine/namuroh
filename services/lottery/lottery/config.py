"""The service's settings (README.md, "Configuration")."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from namuroh import config, db


def feed_url(env: config.Env) -> str | None:
    """The stopgap's switch, FEED, and its address, FEED_URL: None when off,
    the default. The address has no default, so only a file that names it can
    send a request there (ADR 0025, section 5)."""
    switch = env.get("FEED", "off")
    if switch not in ("on", "off"):
        raise config.ConfigError(f"FEED must be on or off, not {switch!r}")
    if switch == "off":
        return None
    url = config.required(env, "FEED_URL")
    try:
        parts = urlsplit(url)
        whole = parts.scheme in ("http", "https") and parts.hostname and parts.port != 0
    except ValueError:   # a port that isn't one
        whole = False
    if not whole or parts.query or parts.fragment:
        raise config.ConfigError(f"FEED_URL must be an http or https address with no query, not {url!r}")
    return url


@dataclass(frozen=True)
class Config:
    database: db.Settings
    schema: str
    pool_max: int          # the runtime user's profile cap, exactly (ADR 0010)
    feed_url: str | None   # None when the stopgap's switch is off

    @staticmethod
    def load(env: config.Env) -> Config:
        return Config(
            database=db.Settings(
                dsn=config.required(env, "DB_DSN"),
                user=config.required(env, "DB_USER"),
                password=config.secret(env, "DB_PASSWORD"),
                idle_timeout=config.number(env, "DB_IDLE_TIMEOUT", 60, 1),
                wait=config.number(env, "DB_REQUEST_WAIT", 5, 1),
            ),
            schema=config.schema_name(env, "DB_SCHEMA"),
            # At least 2: one for background work, and one for requests.
            pool_max=config.number(env, "DB_POOL_MAX", 3, 2),
            feed_url=feed_url(env),
        )
