"""Settings from the environment, as every service takes its own. A secret
comes as a file in production (ADR 0013): DB_PASSWORD_FILE instead of
DB_PASSWORD. Each service has its own Config, built with these."""

import re
from collections.abc import Mapping

NAME = re.compile(r"[a-z][a-z0-9_]{0,127}")
DIGITS = re.compile(r"[0-9]{1,9}")

type Env = Mapping[str, str]


class ConfigError(Exception):
    """A setting that's missing or wrong. Names it, never a secret's value."""


def required(env: Env, name: str) -> str:
    value = env.get(name)
    if not value:
        raise ConfigError(f"{name} must be set")
    return value


def secret(env: Env, name: str) -> str:
    """NAME itself, or the contents of the file NAME_FILE names, less its
    final newline."""
    value, path = env.get(name), env.get(name + "_FILE")
    if value is not None and path is not None:
        raise ConfigError(f"set {name} or {name}_FILE, not both")
    if path is not None:
        try:
            with open(path, encoding="utf-8") as f:
                value = f.read().rstrip("\r\n")
        except (OSError, UnicodeDecodeError) as e:
            raise ConfigError(f"{name}_FILE {path}: {getattr(e, 'strerror', None) or 'not UTF-8'}") from None
    if not value:
        raise ConfigError(f"{name} or {name}_FILE must be set")
    return value


def number(env: Env, name: str, default: int, least: int) -> int:
    raw = env.get(name)
    if raw is None:
        return default
    if not DIGITS.fullmatch(raw) or int(raw) < least:
        raise ConfigError(f"{name} must be a whole number of at least {least}, not {raw!r}")
    return int(raw)


def schema_name(env: Env, name: str) -> str:
    """A database schema's name, which goes into the SQL as it is, so only
    letters, digits and underscores pass."""
    value = required(env, name)
    if not NAME.fullmatch(value):
        raise ConfigError(f"{name} {value!r} isn't a schema name")
    return value
