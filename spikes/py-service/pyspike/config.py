"""The service's settings, from the environment, as quake watch takes its own
(services/quakes/src/config.rs). A secret comes as a file in production
(ADR 0013): DB_PASSWORD_FILE instead of DB_PASSWORD."""

import os
import re
from dataclasses import dataclass

NAME = re.compile(r"^[a-z][a-z0-9_]{0,127}$")


class ConfigError(Exception):
    pass


def _secret(env: dict, name: str) -> str:
    value, path = env.get(name), env.get(name + "_FILE")
    if value is not None and path is not None:
        raise ConfigError(f"set {name} or {name}_FILE, not both")
    if path is not None:
        try:
            with open(path, encoding="utf-8") as f:
                return f.read().rstrip("\r\n")
        except OSError as e:
            raise ConfigError(f"{name}_FILE {path}: {e.strerror}") from None
    if value is None:
        raise ConfigError(f"{name} or {name}_FILE must be set")
    return value


def _number(env: dict, name: str, default: int, least: int) -> int:
    raw = env.get(name)
    if raw is None:
        return default
    if not raw.isdigit() or int(raw) < least:
        raise ConfigError(f"{name} must be a whole number of at least {least}, not {raw!r}")
    return int(raw)


@dataclass(frozen=True)
class Config:
    issuer: str
    keys_url: str
    audience: str
    group: str
    dsn: str
    user: str
    password: str
    schema: str
    pool_max: int        # the runtime user's profile cap, exactly (ADR 0010)
    idle_timeout: int    # seconds before an idle session is closed
    request_wait: int    # seconds a request waits for a session, then 503
    skip_schema_check: bool   # a mutation for the spike: msgspec's types alone

    @staticmethod
    def load(env: dict | None = None) -> "Config":
        env = dict(os.environ if env is None else env)
        try:
            required = {n: env[n] for n in ("TOKEN_ISSUER", "TOKEN_KEYS_URL", "TOKEN_AUDIENCE",
                                            "TOKEN_GROUP", "DB_DSN", "DB_USER")}
        except KeyError as e:
            raise ConfigError(f"{e.args[0]} must be set") from None
        schema = env.get("DB_SCHEMA", "svc_pyspike")
        if not NAME.match(schema):
            raise ConfigError(f"DB_SCHEMA {schema!r} isn't a schema name")
        return Config(
            issuer=required["TOKEN_ISSUER"], keys_url=required["TOKEN_KEYS_URL"],
            audience=required["TOKEN_AUDIENCE"], group=required["TOKEN_GROUP"],
            dsn=required["DB_DSN"], user=required["DB_USER"], password=_secret(env, "DB_PASSWORD"),
            schema=schema,
            pool_max=_number(env, "DB_POOL_MAX", 3, 1),
            idle_timeout=_number(env, "DB_IDLE_TIMEOUT", 60, 1),
            request_wait=_number(env, "DB_REQUEST_WAIT", 5, 1),
            skip_schema_check=env.get("SKIP_SCHEMA_CHECK") == "1",
        )
