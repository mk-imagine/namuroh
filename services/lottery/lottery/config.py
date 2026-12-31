"""The service's settings (README.md, "Configuration")."""

from __future__ import annotations

from dataclasses import dataclass

from namuroh import config, db


@dataclass(frozen=True)
class Config:
    database: db.Settings
    schema: str
    pool_max: int   # the runtime user's profile cap, exactly (ADR 0010)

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
        )
