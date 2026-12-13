"""The session budget's check (#61) against a real database: Oracle Free,
started by test.sh. Each test creates its own users and profiles, and drops
them afterward."""

import os
import secrets

import oracledb
import pytest

import session_budget

pytestmark = pytest.mark.skipif(not os.environ.get("DB_DSN"), reason="needs a database (test.sh starts one)")


def admin():
    return oracledb.connect(user=os.environ["ADMIN_USER"], password=os.environ["ADMIN_PASSWORD"],
                            dsn=os.environ["DB_DSN"])


@pytest.fixture
def db():
    """Creates users and profiles for one test, and drops them afterward."""
    users, profiles = [], []
    conn = admin()
    cur = conn.cursor()

    def profile(name, sessions):
        cur.execute(f"create profile {name} limit sessions_per_user {sessions}")
        profiles.append(name)

    def user(name, profile_name=None):
        clause = f" profile {profile_name}" if profile_name else ""
        cur.execute(f'create user {name} identified by "Pw1{secrets.token_hex(10)}"{clause}')
        users.append(name)

    yield conn, profile, user
    for u in users:
        cur.execute(f"drop user if exists {u} cascade")
    for p in profiles:
        cur.execute(f"drop profile {p}")
    conn.close()


def mine(found, names):
    return [p for p in found if any(n.upper() in p for n in names)]


def test_within_budget(db):
    conn, profile, user = db
    profile("svc_app_3", 3)
    user("svc_tb_a_app", "svc_app_3")
    user("svc_tb_b_app", "svc_app_3")
    found, total = session_budget.problems(conn)
    assert not any("add up" in p for p in found)
    assert not mine(found, ["svc_tb_a_app", "svc_tb_b_app", "svc_app_3"])
    assert total >= 6


def test_over_budget(db):
    conn, profile, user = db
    profile("svc_app_4", 4)
    for i in range(6):  # 24
        user(f"svc_tb_{i}_app", "svc_app_4")
    found, total = session_budget.problems(conn)
    assert total >= 24
    assert any("add up to" in p and "over the 22" in p for p in found), found


def test_profile_name_must_match_its_cap(db):
    conn, profile, user = db
    profile("svc_app_5", 2)
    user("svc_tb_c_app", "svc_app_5")
    found, _ = session_budget.problems(conn)
    assert any("SVC_APP_5 caps sessions at 2, not 5" in p for p in found), found


def test_user_without_a_capped_profile(db):
    conn, _, user = db
    user("svc_tb_d_app")  # DEFAULT: unlimited sessions
    found, _ = session_budget.problems(conn)
    assert any("SVC_TB_D_APP has profile DEFAULT" in p for p in found), found
