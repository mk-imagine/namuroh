"""The lottery's constraints (ADR 0025, section 2), against a real database:
Oracle Free, started by test.sh.

Its rules are entered by hand, by migrations, so the database refuses a wrong
row. The repository's own migrations make the schema here, through the runner,
and each test puts in rows and rolls them back. Each constraint is shown to
take a right row and to refuse each kind of wrong one, by its name; a column
that may be null, and one that may not, are each tried with a null, since a
check accepts one. The rows' game, version and tax year are the tests' own, so
the rules the migrations enter don't meet them.
"""

import os
import re
import secrets
import shutil
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import oracledb
import pytest

import migrate

pytestmark = pytest.mark.skipif(not os.environ.get("DB_DSN"), reason="needs a database (test.sh starts one)")

MIGRATIONS = Path("/migrations")  # in the image, from the repository's own (Dockerfile)
USERS = ("svc_lottery", "svc_lottery_app")
PROFILES = {"001_create_profile_svc_owner.sql": "svc_owner", "039_create_profile_svc_app_3.sql": "svc_app_3"}

GAME, VERSION, YEAR = "test-game", 999_999_999, 9999
# A right row for each table, in key order, each one's parents before it.
RIGHT = {
    "games": {"game_id": GAME, "name": "Test game"},
    "rule_versions": {"version_id": VERSION, "game_id": GAME, "first_draw": date(2015, 10, 7), "price_cents": 200,
                      "white_max": 69, "special_max": 26, "draw_days": "NNYNNYN", "annuity_payments": 30,
                      "annuity_rise_pct": 5, "annuity_round": 1000, "source": "a test's", "read_on": date(2026, 12, 20)},
    "tiers": {"version_id": VERSION, "white": 5, "special": 0, "rank": 2, "prize_cents": 100_000_000},
    "options": {"version_id": VERSION, "option_id": "power-play", "price_cents": 100, "drawn": "Y",
                "match5_cents": 200_000_000, "ten_x_max_cents": 15_000_000_000},
    "option_values": {"version_id": VERSION, "option_id": "power-play", "multiplier": 10, "weight": 1,
                      "conditional": "Y"},
    "tax_years": {"tax_year": YEAR, "filing": "single", "standard_cents": 1_610_000, "source": "a test's",
                  "read_on": date(2026, 12, 20)},
    "tax_brackets": {"tax_year": YEAR, "filing": "single", "lower_cents": 1_240_000, "rate_pct": 12},
}
NULLABLE = {("tiers", "prize_cents"), ("options", "match5_cents"), ("options", "ten_x_max_cents")}

# What else is right: the edges, and what may be absent.
ALSO_RIGHT = [
    ("games", {"game_id": "a"}),
    ("games", {"game_id": "7-" + "a" * 30}),  # 32 characters
    ("rule_versions", {"price_cents": 1, "white_max": 5, "special_max": 1}),
    ("rule_versions", {"draw_days": "YYYYYYY", "annuity_payments": 1, "annuity_rise_pct": 0, "annuity_round": 1}),
    # The week's first day and its last, each the only draw day.
    ("rule_versions", {"first_draw": date(2021, 8, 23), "draw_days": "YNNNNNN"}),
    ("rule_versions", {"first_draw": date(2021, 8, 29), "draw_days": "NNNNNNY"}),
    ("tiers", {"special": 1, "rank": 1, "prize_cents": None}),  # the jackpot
    ("tiers", {"white": 0, "special": 1, "rank": 9, "prize_cents": 1}),
    ("options", {"option_id": "multiplier", "price_cents": 0, "drawn": "N", "match5_cents": None,
                 "ten_x_max_cents": None}),  # included in the price, with nothing fixed
    ("option_values", {"multiplier": 1, "conditional": "N"}),
    ("tax_years", {"filing": "joint", "standard_cents": 1}),
    ("tax_brackets", {"lower_cents": 0, "rate_pct": 0.5}),  # the first bracket
    ("tax_brackets", {"rate_pct": 100}),
]

A_TIME = datetime(2015, 10, 7, 0, 0, 1)
# Each wrong row: what differs from the right one, and the check that says so.
WRONG = [
    *[(table, {column: name}, check)
      for table, column, check in (("games", "game_id", "GAMES_GAME_ID_SHAPE"),
                                   ("options", "option_id", "OPTIONS_OPTION_ID_SHAPE"))
      for name in ("Power-play", "power_play", "power play", "pöwer", "power-play\n", "\n", "power\nplay")],
    ("rule_versions", {"first_draw": A_TIME}, "RULE_VERSIONS_FIRST_DRAW_WHOLE_DAY"),
    ("rule_versions", {"price_cents": 0}, "RULE_VERSIONS_PRICE_RANGE"),
    ("rule_versions", {"price_cents": -200}, "RULE_VERSIONS_PRICE_RANGE"),
    ("rule_versions", {"white_max": 4}, "RULE_VERSIONS_WHITE_MAX_RANGE"),
    ("rule_versions", {"special_max": 0}, "RULE_VERSIONS_SPECIAL_MAX_RANGE"),
    ("rule_versions", {"draw_days": "NNYNNY"}, "RULE_VERSIONS_DRAW_DAYS_SHAPE"),
    ("rule_versions", {"draw_days": "NNYNNY\n"}, "RULE_VERSIONS_DRAW_DAYS_SHAPE"),
    # The first draw's own day right, or its check would refuse these too.
    ("rule_versions", {"draw_days": "nnYnnyn"}, "RULE_VERSIONS_DRAW_DAYS_SHAPE"),
    ("rule_versions", {"draw_days": "NNYNNSN"}, "RULE_VERSIONS_DRAW_DAYS_SHAPE"),
    ("rule_versions", {"first_draw": date(2015, 10, 8)}, "RULE_VERSIONS_FIRST_DRAW_DAY"),  # a Thursday
    ("rule_versions", {"draw_days": "NYNNYNN"}, "RULE_VERSIONS_FIRST_DRAW_DAY"),  # not the Wednesday it is
    ("rule_versions", {"first_draw": date(2021, 8, 29), "draw_days": "YYYYYYN"}, "RULE_VERSIONS_FIRST_DRAW_DAY"),
    ("rule_versions", {"annuity_payments": 0}, "RULE_VERSIONS_PAYMENTS_RANGE"),
    ("rule_versions", {"annuity_rise_pct": -5}, "RULE_VERSIONS_RISE_RANGE"),
    ("rule_versions", {"annuity_round": 0}, "RULE_VERSIONS_ROUND_RANGE"),
    ("rule_versions", {"read_on": A_TIME}, "RULE_VERSIONS_READ_ON_WHOLE_DAY"),
    ("tiers", {"white": 6}, "TIERS_WHITE_RANGE"),
    ("tiers", {"white": -1}, "TIERS_WHITE_RANGE"),
    ("tiers", {"special": 2}, "TIERS_SPECIAL_RANGE"),
    ("tiers", {"special": -1}, "TIERS_SPECIAL_RANGE"),
    ("tiers", {"rank": 0}, "TIERS_RANK_PRIZE"),
    ("tiers", {"rank": 0, "prize_cents": None}, "TIERS_RANK_PRIZE"),
    ("tiers", {"rank": 1}, "TIERS_RANK_PRIZE"),  # a jackpot with an amount
    ("tiers", {"prize_cents": None}, "TIERS_RANK_PRIZE"),  # a lower tier without one
    ("tiers", {"prize_cents": 0}, "TIERS_RANK_PRIZE"),
    ("tiers", {"prize_cents": -1}, "TIERS_RANK_PRIZE"),
    ("options", {"price_cents": -1}, "OPTIONS_PRICE_RANGE"),
    ("options", {"drawn": "y"}, "OPTIONS_DRAWN_FLAG"),
    ("options", {"match5_cents": 0}, "OPTIONS_MATCH5_RANGE"),
    ("options", {"ten_x_max_cents": 0}, "OPTIONS_TEN_X_MAX_RANGE"),
    ("option_values", {"multiplier": 0}, "OPTION_VALUES_MULTIPLIER_RANGE"),
    ("option_values", {"weight": 0}, "OPTION_VALUES_WEIGHT_RANGE"),
    ("option_values", {"conditional": "T"}, "OPTION_VALUES_CONDITIONAL_FLAG"),
    ("tax_years", {"tax_year": 26}, "TAX_YEARS_TAX_YEAR_RANGE"),
    ("tax_years", {"filing": "Single"}, "TAX_YEARS_FILING_KNOWN"),
    ("tax_years", {"filing": "head"}, "TAX_YEARS_FILING_KNOWN"),
    ("tax_years", {"standard_cents": 0}, "TAX_YEARS_STANDARD_RANGE"),
    ("tax_years", {"read_on": A_TIME}, "TAX_YEARS_READ_ON_WHOLE_DAY"),
    ("tax_brackets", {"lower_cents": -1}, "TAX_BRACKETS_LOWER_RANGE"),
    ("tax_brackets", {"rate_pct": 0}, "TAX_BRACKETS_RATE_RANGE"),
    ("tax_brackets", {"rate_pct": 100.01}, "TAX_BRACKETS_RATE_RANGE"),
]
# A row whose parent isn't there.
ORPHANS = [
    ("rule_versions", {"game_id": "no-such-game"}, "RULE_VERSIONS_GAME"),
    ("tiers", {"version_id": 999_999_998}, "TIERS_VERSION"),
    ("options", {"version_id": 999_999_998}, "OPTIONS_VERSION"),
    ("option_values", {"option_id": "megaplier"}, "OPTION_VALUES_OPTION"),
    ("tax_brackets", {"filing": "joint"}, "TAX_BRACKETS_TAX_YEAR"),
]
# A second row under a key already taken, the rest of it different.
REPEATS = [
    ("games", {"name": "Another"}, "GAMES_PK"),
    ("rule_versions", {"first_draw": date(2021, 8, 23), "draw_days": "YNYNNYN"}, "RULE_VERSIONS_PK"),
    ("rule_versions", {"version_id": 999_999_998}, "RULE_VERSIONS_GAME_FIRST_DRAW"),
    ("tiers", {"rank": 3}, "TIERS_PK"),
    ("tiers", {"white": 4, "special": 1}, "TIERS_RANK_ONCE"),
    ("options", {"price_cents": 200}, "OPTIONS_PK"),
    ("option_values", {"weight": 2}, "OPTION_VALUES_PK"),
    ("tax_years", {"standard_cents": 1}, "TAX_YEARS_PK"),
    ("tax_brackets", {"rate_pct": 10}, "TAX_BRACKETS_PK"),
]


def admin():
    return oracledb.connect(user=os.environ["ADMIN_USER"], password=os.environ["ADMIN_PASSWORD"],
                            dsn=os.environ["DB_DSN"])


def clean() -> None:
    with admin() as conn:
        cur = conn.cursor()
        for user in USERS:
            cur.execute(f"drop user if exists {user} cascade")
        for profile in PROFILES.values():
            cur.execute("select count(*) from dba_profiles where profile = :p", p=profile.upper())
            if cur.fetchone()[0]:
                cur.execute(f"drop profile {profile}")
        cur.execute("drop table if exists schema_migrations purge")


@pytest.fixture(scope="module")
def owner(tmp_path_factory):
    """The schema as the repository's migrations make it, and its owner's
    connection. Of the admin folder, the lottery's files and the two profiles
    they name."""
    root = tmp_path_factory.mktemp("migrations")
    (root / "_admin").mkdir()
    for f in (MIGRATIONS / "_admin").glob("*.sql"):
        if "svc_lottery" in f.name or f.name in PROFILES:
            shutil.copy(f, root / "_admin")
    shutil.copytree(MIGRATIONS / "svc_lottery", root / "svc_lottery")
    clean()
    passwords = {f"MIG_{user.upper()}_PASSWORD": "Pw1" + secrets.token_hex(10) for user in USERS}
    result = subprocess.run([sys.executable, migrate.__file__, "apply", "--count-ddl", str(root)],
                            env={**os.environ, "MIG_DATA_TS": os.environ.get("DATA_TS", "USERS"), **passwords},
                            capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stderr
    with oracledb.connect(user="svc_lottery", password=passwords["MIG_SVC_LOTTERY_PASSWORD"],
                          dsn=os.environ["DB_DSN"]) as conn:
        yield conn
    clean()


@pytest.fixture
def cur(owner):
    with owner.cursor() as cursor:
        yield cursor
    owner.rollback()


def insert(cur, table: str, row: dict) -> None:
    cur.execute(f"insert into {table} ({', '.join(row)}) values ({', '.join(f':{i + 1}' for i in range(len(row)))})",
                list(row.values()))


def with_parents(cur, table: str) -> None:
    """The right rows of the tables before TABLE, which hold its parents."""
    for name, row in RIGHT.items():
        if name == table:
            return
        insert(cur, name, row)


def refusal(cur, table: str, row: dict) -> str:
    """The database's error for a row it must refuse."""
    with pytest.raises(oracledb.DatabaseError) as e:
        insert(cur, table, row)
    return str(e.value).splitlines()[0]


def label(value) -> str | None:
    return ",".join(f"{k}={v!r}" for k, v in value.items()) if isinstance(value, dict) else None


@pytest.mark.parametrize("table, change", [*((t, {}) for t in RIGHT), *ALSO_RIGHT], ids=label)
def test_a_right_row_goes_in(cur, table, change):
    with_parents(cur, table)
    insert(cur, table, {**RIGHT[table], **change})
    assert cur.rowcount == 1


@pytest.mark.parametrize("table, change, check", WRONG, ids=label)
def test_a_wrong_row_is_refused_by_the_check_that_names_it(cur, table, change, check):
    with_parents(cur, table)
    said = refusal(cur, table, {**RIGHT[table], **change})
    assert said.startswith("ORA-02290") and f"(SVC_LOTTERY.{check})" in said, said


@pytest.mark.parametrize("table, column", [(t, c) for t, row in RIGHT.items() for c in row if (t, c) not in NULLABLE])
def test_a_column_that_must_have_a_value_refuses_a_null(cur, table, column):
    with_parents(cur, table)
    said = refusal(cur, table, {**RIGHT[table], column: None})
    assert said.startswith("ORA-01400") and f'"{table.upper()}"."{column.upper()}"' in said, said


@pytest.mark.parametrize("table, change, key", ORPHANS, ids=label)
def test_a_row_without_its_parent_is_refused(cur, table, change, key):
    with_parents(cur, table)
    said = refusal(cur, table, {**RIGHT[table], **change})
    assert said.startswith("ORA-02291") and f"(SVC_LOTTERY.{key})" in said, said


@pytest.mark.parametrize("table, change, key", REPEATS, ids=label)
def test_a_second_row_under_one_key_is_refused(cur, table, change, key):
    with_parents(cur, table)
    insert(cur, table, RIGHT[table])
    said = refusal(cur, table, {**RIGHT[table], **change})
    assert said.startswith("ORA-00001") and f"(SVC_LOTTERY.{key})" in said, said


@pytest.mark.parametrize("table, column", [("games", "game_id"), ("options", "option_id")])
def test_a_name_past_32_characters_is_refused(cur, table, column):
    with_parents(cur, table)
    said = refusal(cur, table, {**RIGHT[table], column: "a" * 33})
    assert said.startswith("ORA-12899") and f'"{column.upper()}"' in said, said


def test_a_later_table_can_reference_a_versions_bounds(owner):
    """What rule_versions_bounds is for: a draw that carries its version's
    bounds can't carry others. Oracle refuses a foreign key to columns that
    no unique constraint holds (ORA-02270)."""
    columns = "version_id, game_id, white_max, special_max, first_draw, draw_days"
    with owner.cursor() as cur:
        cur.execute(f"create table draws_check as select {columns} from rule_versions where 1 = 0")
        try:
            cur.execute(f"alter table draws_check add constraint draws_check_version foreign key ({columns})"
                        f" references rule_versions ({columns})")
            with_parents(cur, "tiers")
            draw = {c: RIGHT["rule_versions"][c] for c in columns.split(", ")}
            insert(cur, "draws_check", draw)
            assert "(SVC_LOTTERY.DRAWS_CHECK_VERSION)" in refusal(cur, "draws_check", {**draw, "white_max": 75})
        finally:
            owner.rollback()
            cur.execute("drop table draws_check purge")


def test_every_constraint_is_tried_above(owner):
    """A constraint a later migration adds needs its wrong rows here too, and
    a name of its own: Oracle's (SYS_C...) says nothing in an error."""
    with owner.cursor() as cur:
        cur.execute("""select constraint_name, generated, search_condition_vc from user_constraints
                        where table_name <> 'SCHEMA_MIGRATIONS'""")
        rows = [r for r in cur.fetchall() if not re.fullmatch(r'"\w+" IS NOT NULL', r[2] or "")]
    assert not [name for name, generated, _ in rows if generated != "USER NAME"]
    tried = {name for cases in (WRONG, ORPHANS, REPEATS) for _, _, name in cases} | {"RULE_VERSIONS_BOUNDS"}
    assert {name for name, _, _ in rows} == tried
