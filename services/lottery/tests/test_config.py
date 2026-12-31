"""The settings (lottery.config, namuroh.config)."""

from pathlib import Path

import pytest

from lottery.config import Config
from namuroh.config import ConfigError

GOOD = {"DB_DSN": "db:1521/FREEPDB1", "DB_USER": "svc_lottery_app", "DB_PASSWORD": "SECRET", "DB_SCHEMA": "svc_lottery"}


def test_defaults() -> None:
    cfg = Config.load(GOOD)
    assert (cfg.schema, cfg.pool_max, cfg.database.idle_timeout, cfg.database.wait) == ("svc_lottery", 3, 60, 5)
    assert cfg.database.password == "SECRET"


def test_a_password_from_its_file(tmp_path: Path) -> None:
    path = tmp_path / "password"
    path.write_text("SECRET\n", encoding="utf-8")
    env = {k: v for k, v in GOOD.items() if k != "DB_PASSWORD"} | {"DB_PASSWORD_FILE": str(path)}
    assert Config.load(env).database.password == "SECRET"


@pytest.mark.parametrize("change, named", [
    ({"DB_DSN": ""}, "DB_DSN"),
    ({"DB_USER": ""}, "DB_USER"),
    ({"DB_PASSWORD": ""}, "DB_PASSWORD"),
    ({"DB_PASSWORD_FILE": "/run/secrets/x"}, "DB_PASSWORD"),
    ({"DB_SCHEMA": "svc_lottery.games; drop"}, "DB_SCHEMA"),
    ({"DB_SCHEMA": "svc_lottery\n"}, "DB_SCHEMA"),
    ({"DB_POOL_MAX": "1"}, "DB_POOL_MAX"),
    ({"DB_POOL_MAX": "3.0"}, "DB_POOL_MAX"),
    ({"DB_POOL_MAX": "\u0663"}, "DB_POOL_MAX"),
    ({"DB_IDLE_TIMEOUT": "0"}, "DB_IDLE_TIMEOUT"),
    ({"DB_REQUEST_WAIT": "-1"}, "DB_REQUEST_WAIT"),
])
def test_refuses(change: dict[str, str], named: str) -> None:
    with pytest.raises(ConfigError) as e:
        Config.load({**GOOD, **change})
    assert named in str(e.value) and "SECRET" not in str(e.value)


def test_a_password_file_that_is_missing() -> None:
    env = {k: v for k, v in GOOD.items() if k != "DB_PASSWORD"} | {"DB_PASSWORD_FILE": "/nonexistent"}
    with pytest.raises(ConfigError, match="DB_PASSWORD_FILE /nonexistent"):
        Config.load(env)


def test_the_password_is_not_in_its_repr() -> None:
    assert "SECRET" not in repr(Config.load(GOOD))
