"""The fixtures the database tests share."""

import os
from collections.abc import Iterator

import oracledb
import pytest
from oracle import SETTINGS, settle


@pytest.fixture(scope="session")
def admin() -> Iterator[oracledb.Connection]:
    with oracledb.connect(user=os.environ["ADMIN_USER"], password=os.environ["ADMIN_PASSWORD"], dsn=SETTINGS.dsn) as c:
        yield c


@pytest.fixture(autouse=True)
def no_session_left(admin: oracledb.Connection) -> Iterator[None]:
    yield
    assert settle(admin, 0) == 0
