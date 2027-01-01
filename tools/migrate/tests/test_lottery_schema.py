"""The lottery's constraints and its rows (ADR 0025, sections 1 and 2), against
a real database: Oracle Free, started by test.sh.

Its rules are entered by hand, by migrations, so the database refuses a wrong
row; the jackpots a job writes are held the same way (ADR 0025, section 5).
The repository's own migrations make the schema here, through the runner,
and each test puts in rows and rolls them back. Each constraint is shown to
take a right row and to refuse each kind of wrong one, by its name; a column
that may be null, and one that may not, are each tried with a null, since a
check accepts one. The rows' game, version and tax year are the tests' own, so
the rules the migrations enter don't meet them.

A row can keep every constraint and still hold a typing slip. So the last
tests recompute, from the rows the migrations entered, what the official rules
print of their own figures: odds, shares of sales, taxes.
"""

import os
import re
import secrets
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta
from fractions import Fraction
from math import comb
from pathlib import Path
from types import SimpleNamespace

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
    "sales_models": {"version_id": VERSION, "fitted_to": date(2026, 12, 26), "fitted_from": date(2025, 1, 1),
                     "draws": 310, "base_tickets": 7_700_000, "growth": 1.766, "low_factor": 0.76,
                     "high_factor": 1.39, "largest_jackpot_cents": 180_000_000_000, "source": "a test's",
                     "read_on": date(2026, 12, 29)},
    "feed_state": {"source": "test_source", "tried_ms": 1_798_797_600_000, "checked_ms": 1_798_797_605_000,
                   "failures": 0, "last_error": "a test's", "stopped_ms": 1_798_797_600_000, "stopped_why": "a test's"},
    # Saturday, read the day before its sales close.
    "jackpots": {"game_id": GAME, "draw_date": date(2027, 1, 2), "version_id": VERSION, "white_max": 69,
                 "special_max": 26, "first_draw": date(2015, 10, 7), "draw_days": "NNYNNYN",
                 "jackpot_cents": 12_300_000_000, "cash_cents": 5_000_000_000, "closes_ms": 1_798_945_200_000,
                 "fetched_ms": 1_798_797_605_000},
}
# What the migrations enter and the runtime user only reads: the rest a job
# writes.
ENTERED = [t for t in RIGHT if t not in ("feed_state", "jackpots")]
NULLABLE = {("tiers", "prize_cents"), ("options", "match5_cents"), ("options", "ten_x_max_cents"),
            *(("feed_state", c) for c in ("tried_ms", "checked_ms", "last_error", "stopped_ms", "stopped_why"))}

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
    # Fitted to one draw, and read on its day.
    ("sales_models", {"fitted_from": date(2026, 12, 26), "read_on": date(2026, 12, 26), "draws": 1}),
    ("sales_models", {"base_tickets": 1, "growth": 0.001, "low_factor": 0.01, "largest_jackpot_cents": 1}),
    ("sales_models", {"low_factor": 1, "high_factor": 1}),
    ("feed_state", {"source": "a" * 32, "tried_ms": None, "checked_ms": None, "last_error": None, "stopped_ms": None,
                    "stopped_why": None}),  # nothing read yet, and not stopped
    ("jackpots", {"draw_date": date(2015, 10, 7)}),  # the version's first draw
    ("jackpots", {"jackpot_cents": 1, "cash_cents": 1, "fetched_ms": 1, "closes_ms": 2}),
]

A_TIME = datetime(2015, 10, 7, 0, 0, 1)
# Each wrong row: what differs from the right one, and the check that says so.
WRONG = [
    *[(table, {column: name}, check)
      for table, column, check in (("games", "game_id", "GAMES_GAME_ID_SHAPE"),
                                   ("options", "option_id", "OPTIONS_OPTION_ID_SHAPE"))
      for name in ("Power-play", "power_play", "power play", "pöwer", "power-play\n", "\n", "power\nplay")],
    *[("feed_state", {"source": name}, "FEED_STATE_SOURCE_SHAPE")
      for name in ("Source", "test-source", "test source", "sökt", "test_source\n", "\n", "test\nsource")],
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
    # The days in their order, or its checks would refuse these too.
    ("sales_models", {"fitted_from": datetime(2025, 1, 1, 0, 0, 1)}, "SALES_MODELS_FITTED_FROM_WHOLE_DAY"),
    ("sales_models", {"fitted_to": datetime(2026, 12, 26, 0, 0, 1)}, "SALES_MODELS_FITTED_TO_WHOLE_DAY"),
    ("sales_models", {"read_on": datetime(2026, 12, 29, 0, 0, 1)}, "SALES_MODELS_READ_ON_WHOLE_DAY"),
    ("sales_models", {"fitted_from": date(2026, 12, 27)}, "SALES_MODELS_FITTED_ORDER"),
    ("sales_models", {"read_on": date(2026, 12, 25)}, "SALES_MODELS_READ_AFTER"),
    ("sales_models", {"draws": 0}, "SALES_MODELS_DRAWS_RANGE"),
    ("sales_models", {"base_tickets": 0}, "SALES_MODELS_BASE_RANGE"),
    ("sales_models", {"growth": 0}, "SALES_MODELS_GROWTH_RANGE"),
    ("sales_models", {"growth": -1.766}, "SALES_MODELS_GROWTH_RANGE"),
    ("sales_models", {"low_factor": 0}, "SALES_MODELS_LOW_RANGE"),
    ("sales_models", {"low_factor": 1.01}, "SALES_MODELS_LOW_RANGE"),
    ("sales_models", {"high_factor": 0.99}, "SALES_MODELS_HIGH_RANGE"),
    ("sales_models", {"largest_jackpot_cents": 0}, "SALES_MODELS_LARGEST_RANGE"),
    ("feed_state", {"failures": -1}, "FEED_STATE_FAILURES_RANGE"),
    ("feed_state", {"stopped_ms": None}, "FEED_STATE_STOPPED_WHOLE"),
    ("feed_state", {"stopped_why": None}, "FEED_STATE_STOPPED_WHOLE"),
    ("jackpots", {"draw_date": datetime(2027, 1, 2, 0, 0, 1)}, "JACKPOTS_DRAW_DATE_WHOLE_DAY"),
    ("jackpots", {"cash_cents": 0}, "JACKPOTS_CASH_RANGE"),
    ("jackpots", {"cash_cents": -1}, "JACKPOTS_CASH_RANGE"),
    ("jackpots", {"cash_cents": 12_300_000_001}, "JACKPOTS_CASH_RANGE"),  # above the jackpot
    ("jackpots", {"jackpot_cents": 0}, "JACKPOTS_CASH_RANGE"),
    ("jackpots", {"jackpot_cents": 0, "cash_cents": 0}, "JACKPOTS_CASH_RANGE"),
    ("jackpots", {"jackpot_cents": -1, "cash_cents": -1}, "JACKPOTS_CASH_RANGE"),
    ("jackpots", {"fetched_ms": 0}, "JACKPOTS_FETCHED_RANGE"),
    ("jackpots", {"fetched_ms": 1_798_945_200_000}, "JACKPOTS_READ_BEFORE_CLOSE"),  # as the sales close
    ("jackpots", {"fetched_ms": 1_798_945_200_001}, "JACKPOTS_READ_BEFORE_CLOSE"),
    ("jackpots", {"draw_date": date(2015, 10, 3)}, "JACKPOTS_AFTER_FIRST_DRAW"),  # the Saturday before
    ("jackpots", {"draw_date": date(2027, 1, 1)}, "JACKPOTS_DRAW_DAY"),  # a Friday
    ("jackpots", {"draw_date": date(2027, 1, 3)}, "JACKPOTS_DRAW_DAY"),  # a Sunday
]
# A row whose parent isn't there.
ORPHANS = [
    ("rule_versions", {"game_id": "no-such-game"}, "RULE_VERSIONS_GAME"),
    ("tiers", {"version_id": 999_999_998}, "TIERS_VERSION"),
    ("options", {"version_id": 999_999_998}, "OPTIONS_VERSION"),
    ("option_values", {"option_id": "megaplier"}, "OPTION_VALUES_OPTION"),
    ("tax_brackets", {"filing": "joint"}, "TAX_BRACKETS_TAX_YEAR"),
    ("sales_models", {"version_id": 999_999_998}, "SALES_MODELS_VERSION"),
    # The version is there, and each of its bounds is another's.
    *[("jackpots", change, "JACKPOTS_VERSION")
      for change in ({"version_id": 999_999_998}, {"game_id": "no-such-game"}, {"white_max": 75}, {"special_max": 25},
                     {"first_draw": date(2015, 10, 10)}, {"draw_days": "YNYNNYN"})],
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
    ("sales_models", {"growth": 1.5}, "SALES_MODELS_PK"),
    ("feed_state", {"failures": 1}, "FEED_STATE_PK"),
    ("jackpots", {"jackpot_cents": 13_000_000_000, "cash_cents": 5_300_000_000}, "JACKPOTS_PK"),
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


def test_a_jackpots_key_is_its_game_and_its_draw(cur):
    with_parents(cur, "jackpots")
    insert(cur, "jackpots", RIGHT["jackpots"])
    insert(cur, "jackpots", {**RIGHT["jackpots"], "draw_date": date(2027, 1, 6)})  # the game's next
    other = {"game_id": "other-game", "version_id": VERSION - 2}
    insert(cur, "games", {"game_id": other["game_id"], "name": "Other game"})
    insert(cur, "rule_versions", {**RIGHT["rule_versions"], **other})
    insert(cur, "jackpots", {**RIGHT["jackpots"], **other})  # another game's, the same day


@pytest.mark.parametrize("table, column", [("games", "game_id"), ("options", "option_id"), ("feed_state", "source")])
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


def test_read_replaces_select_and_every_table_stays_readable(owner):
    """From SELECT alone, as 016 leaves the runtime user and as a dump older
    than 024 restores it, 024 to 039 end on READ alone. They're applied one at
    a time, since the running service reads on meanwhile, and a run may stop
    after any of them: after each, every table has one or the other. Then all
    again, each revoke finding nothing to revoke, as the runner may (ADR
    0003)."""
    files = sorted(f for f in (MIGRATIONS / "svc_lottery").glob("*.sql") if f.name[4:].startswith(("grant_", "revoke_")))
    tables = {t.upper() for t in ENTERED}
    with owner.cursor() as cur:
        def held() -> set[tuple[str, str, str]]:
            cur.execute("select grantee, table_name, privilege from user_tab_privs_made where type = 'TABLE'")
            return {grant for grant in cur.fetchall() if grant[1] in tables}

        for f in files:
            if f.name < "024":
                cur.execute(f.read_text(encoding="utf-8"))
        for table in tables:
            cur.execute(f"revoke read on {table} from svc_lottery_app")
        assert held() == {("SVC_LOTTERY_APP", t, "SELECT") for t in tables}
        for _ in range(2):
            for f in files:
                if "024" <= f.name < "040":
                    cur.execute(f.read_text(encoding="utf-8"))
                    readable = {t for _, t, privilege in held() if privilege in ("READ", "SELECT")}
                    assert readable == tables, f"after {f.name}, unreadable: {tables - readable}"
            assert held() == {("SVC_LOTTERY_APP", t, "READ") for t in tables}


# The rows the migrations enter, against what their sources print. Odds and
# shares are strings, as printed, so the last digit says how exact each is: the
# documents round, some up and some down, so a unit of that digit is allowed.

# The tiers as every document lists them, from the jackpot down.
MATCHES = [(5, 1), (5, 0), (4, 1), (4, 0), (3, 1), (3, 0), (2, 1), (1, 1), (0, 1)]
MONDAY, TUESDAY, WEDNESDAY, FRIDAY, SATURDAY = 0, 1, 2, 4, 5
# Powerball Group Rules, 2022: Rules 36.3 and 37; Rule F, with the 10X; E(1).
POWERBALL = {
    "odds": ["292201338.0000", "11688053.5200", "913129.1813", "36525.1673", "14494.1140", "579.7646", "701.3281",
             "91.9775", "38.3239"],
    "overall": "24.8671",
    "prizes": [1_000_000, 50_000, 100, 100, 7, 7, 4, 4],
    "shares": ["4.2779", "2.7378", "0.1369", "0.3450", "0.6037", "0.4990", "2.1744", "5.2187"],
    "option": ("power-play", 1, "Y", 2_000_000, 150_000_000),
    "chances": {2: 24, 3: 13, 4: 3, 5: 2, 10: 1}, "of": 43,
}
# By version: its game, first draw and draw days, and its rules' figures.
PRINTED = {
    1: {"game": "powerball", "first_draw": date(2015, 10, 7), "days": {WEDNESDAY, SATURDAY}, **POWERBALL},
    2: {"game": "powerball", "first_draw": date(2021, 8, 23), "days": {MONDAY, WEDNESDAY, SATURDAY}, **POWERBALL},
    # M2G2 Rules, 2020: Rules 36.3 and 37, Rules B to F.
    3: {"game": "mega-millions", "first_draw": date(2017, 10, 31), "days": {TUESDAY, FRIDAY},
        "odds": ["302575350", "12607306", "931001", "38792", "14547", "606", "693", "89", "37"],
        "overall": "24",
        "prizes": [1_000_000, 10_000, 500, 200, 10, 10, 4, 2],
        "shares": ["3.9659", "0.5371", "0.6445", "0.6875", "0.8249", "0.7218", "2.2376", "2.7298"],
        "option": ("megaplier", 1, "Y", None, None),
        "chances": {2: 5, 3: 6, 4: 3, 5: 1}, "of": 15},
    # M2G2 Rules, 2025: Rules 37 and 38. The eighth tier's odds are
    # Washington's (WSR 25-03-131): Kentucky's copy has 86.8066, a misprint.
    4: {"game": "mega-millions", "first_draw": date(2025, 4, 8), "days": {TUESDAY, FRIDAY},
        "odds": ["290472336.0000", "12629232.0000", "893761.0338", "38859.1754", "13965.0162", "607.1746", "665.0008",
                 "85.8066", "35.1666"],
        "overall": "23.0737",
        "prizes": [1_000_000, 10_000, 500, 200, 10, 10, 7, 5],
        "shares": ["4.7509", "0.6713", "0.7720", "0.8593", "0.9882", "0.9023", "4.8947", "8.5308"],
        "option": ("multiplier", 0, "N", None, None),
        "chances": {2: 15, 3: 10, 4: 4, 5: 2, 10: 1}, "of": 32},
}
# By year and filing: the deduction, and each bracket as its rate, the income it
# starts at, and the tax on that income. From Rev. Proc. 2025-32 (4.14 and
# 4.01), and Rev. Proc. 2026-35 (3.15 and 3.01).
TAX = {
    (2026, "single"): ("16100", [(10, "0", "0"), (12, "12400", "1240"), (22, "50400", "5800"), (24, "105700", "17966"),
                                 (32, "201775", "41024"), (35, "256225", "58448"), (37, "640600", "192979.25")]),
    (2026, "joint"): ("32200", [(10, "0", "0"), (12, "24800", "2480"), (22, "100800", "11600"), (24, "211400", "35932"),
                                (32, "403550", "82048"), (35, "512450", "116896"), (37, "768700", "206583.50")]),
    (2027, "single"): ("16600", [(10, "0", "0"), (12, "12800", "1280"), (22, "52025", "5987"), (24, "109125", "18549"),
                                 (32, "208325", "42357"), (35, "264550", "60349"), (37, "661375", "199237.75")]),
    (2027, "joint"): ("33200", [(10, "0", "0"), (12, "25600", "2560"), (22, "104050", "11974"), (24, "218250", "37098"),
                                (32, "416650", "84714"), (35, "529100", "120698"), (37, "793650", "213290.50")]),
}
# spikes/lottery-sales/README.md, "The models"; the base is entered to three
# figures. By version: from, to, draws, base, growth, the factors, the largest
# jackpot in dollars, and how many of the draws between were left out.
FITTED = {
    2: (date(2025, 1, 1), date(2026, 12, 26), 310, 7_700_267, 1.766, 0.76, 1.39, 1_800_000_000, 1),
    4: (date(2025, 4, 8), date(2026, 12, 25), 180, 4_186_713, 1.325, 0.88, 1.17, 980_000_000, 0),
}


def as_printed(value: Fraction, printed: str) -> bool:
    """Whether a value is the printed figure, to a unit of its last digit."""
    return abs(value - Fraction(printed)) < Fraction(1, 10 ** len(printed.partition(".")[2]))


@pytest.fixture(scope="module")
def entered(owner):
    """Every row the migrations entered, by table."""
    with owner.cursor() as cur:
        tables = {}
        for table in RIGHT:
            cur.execute(f"select * from {table}")
            names = [c.name.lower() for c in cur.description]
            tables[table] = [SimpleNamespace(**dict(zip(names, row))) for row in cur.fetchall()]
    owner.rollback()
    return SimpleNamespace(**tables)


@pytest.fixture(params=PRINTED, ids=lambda v: f"{PRINTED[v]['game']}-{PRINTED[v]['first_draw']}")
def version(request, entered):
    """One version: its row, its tiers from the jackpot down, its option and
    its multipliers, and what its rules print."""
    of = {t: [r for r in getattr(entered, t) if r.version_id == request.param]
          for t in ("rule_versions", "tiers", "options", "option_values")}
    assert len(of["rule_versions"]) == len(of["options"]) == 1
    return SimpleNamespace(rules=of["rule_versions"][0], tiers=sorted(of["tiers"], key=lambda t: t.rank),
                           option=of["options"][0], values=of["option_values"], printed=PRINTED[request.param])


def chance(rules, tier) -> Fraction:
    """A play's chance of the tier, from the matrix (ADR 0025, section 3)."""
    whites = Fraction(comb(5, tier.white) * comb(rules.white_max - 5, 5 - tier.white), comb(rules.white_max, 5))
    return whites * Fraction(1 if tier.special else rules.special_max - 1, rules.special_max)


def mean_multiplier(values) -> Fraction:
    return Fraction(sum(v.multiplier * v.weight for v in values), sum(v.weight for v in values))


def test_the_games_and_versions_are_the_ones_checked_here(entered):
    """A version a later migration enters needs its rules' figures here too."""
    assert {g.game_id: g.name for g in entered.games} == {"powerball": "Powerball", "mega-millions": "Mega Millions"}
    assert {v.version_id for v in entered.rule_versions} == set(PRINTED)
    assert {(t.tax_year, t.filing) for t in entered.tax_years} == set(TAX)
    assert {m.version_id for m in entered.sales_models} == set(FITTED)


def test_the_feed_starts_with_nothing_read_and_not_stopped(entered):
    [state] = entered.feed_state
    assert vars(state) == {"source": "calottery", "tried_ms": None, "checked_ms": None, "failures": 0,
                           "last_error": None, "stopped_ms": None, "stopped_why": None}
    assert entered.jackpots == []


def test_a_versions_days_and_annuity(version):
    rules, printed = version.rules, version.printed
    assert (rules.game_id, rules.first_draw.date()) == (printed["game"], printed["first_draw"])
    assert {day for day, drawn in enumerate(rules.draw_days) if drawn == "Y"} == printed["days"]
    assert (rules.annuity_payments, rules.annuity_rise_pct, rules.annuity_round) == (30, 5, 1000)


def test_a_versions_odds_are_the_ones_its_rules_print(version):
    assert [(t.rank, (t.white, t.special)) for t in version.tiers] == list(enumerate(MATCHES, 1))
    chances = [chance(version.rules, t) for t in version.tiers]
    for match, p, printed in zip(MATCHES, chances, version.printed["odds"], strict=True):
        assert as_printed(1 / p, printed), f"{match}: 1 in {float(1 / p):.4f}, printed {printed}"
    assert as_printed(1 / sum(chances), version.printed["overall"]), float(1 / sum(chances))


def test_a_versions_set_prizes_return_the_share_of_sales_its_rules_print(version):
    """Tier by tier, so a slip in any prize or the price shows. A multiplier
    the price includes is in the printed shares, at its mean. A share has too
    few digits to show a slip in the last ones of $1,000,000, so the prizes
    are compared too."""
    assert [t.prize_cents for t in version.tiers] == [None, *(100 * p for p in version.printed["prizes"])]
    times = mean_multiplier(version.values) if version.option.price_cents == 0 else 1
    shares = [100 * chance(version.rules, t) * t.prize_cents * times / version.rules.price_cents
              for t in version.tiers if t.rank > 1]
    for match, share, printed in zip(MATCHES[1:], shares, version.printed["shares"], strict=True):
        assert as_printed(share, printed), f"{match}: {float(share):.4f}% of sales, printed {printed}%"


@pytest.mark.parametrize("version, total", [(1, "15.99"), (2, "15.99"), (3, "12.35"), (4, "22.37")],
                         indirect=["version"])
def test_the_set_prizes_together_return_the_rules_share(version, total):
    """ADR 0025's own check. The 2017 rules' shares add up to 12.3491%."""
    times = mean_multiplier(version.values) if version.option.price_cents == 0 else 1
    share = 100 * sum(chance(version.rules, t) * t.prize_cents for t in version.tiers if t.rank > 1) * times
    assert f"{float(share / version.rules.price_cents):.2f}" == total


def test_an_option_is_as_its_rules_say(version):
    option, name = version.option, version.printed["option"]
    dollars = [None if cents is None else Fraction(cents, 100) for cents in
               (option.price_cents, option.match5_cents, option.ten_x_max_cents)]
    assert (option.option_id, dollars[0], option.drawn, *dollars[1:]) == name
    assert {v.multiplier: v.weight for v in version.values} == version.printed["chances"]
    assert sum(v.weight for v in version.values) == version.printed["of"]
    # Power Play's 10X alone waits on the jackpot; without it, 42 are left.
    assert {v.multiplier for v in version.values if v.conditional == "Y"} == ({10} if name[0] == "power-play" else set())


@pytest.mark.parametrize("version", [1, 2], indirect=True)
@pytest.mark.parametrize("ten_x, printed", [(True, "49.969"), (False, "45.934")])
def test_power_play_returns_what_its_rules_print(version, ten_x, printed):
    """Rule E(1): what it adds to the set prizes, as a share of its own
    price, with the 10X in play and without. It holds the weights, the fixed
    Match 5 and the option's price together."""
    times = mean_multiplier([v for v in version.values if ten_x or v.conditional == "N"])
    added = sum(chance(version.rules, t)
                * ((version.option.match5_cents if (t.white, t.special) == (5, 0) else t.prize_cents * times)
                   - t.prize_cents)
                for t in version.tiers if t.rank > 1)
    assert as_printed(100 * added / version.option.price_cents, printed)


@pytest.mark.parametrize("game, on, version_id", [
    ("powerball", date(2015, 10, 6), None),
    ("powerball", date(2015, 10, 7), 1),
    ("powerball", date(2021, 8, 22), 1),
    ("powerball", date(2021, 8, 23), 2),
    ("powerball", date(2026, 12, 30), 2),
    ("mega-millions", date(2017, 10, 30), None),
    ("mega-millions", date(2017, 10, 31), 3),
    ("mega-millions", date(2025, 4, 7), 3),
    ("mega-millions", date(2025, 4, 8), 4),
    ("mega-millions", date(2026, 12, 30), 4),
])
def test_the_version_in_force_is_the_latest_begun(cur, game, on, version_id):
    cur.execute("""select version_id from rule_versions where game_id = :g and first_draw <= :d
                    order by first_draw desc fetch first 1 row only""", g=game, d=on)
    assert cur.fetchone() == (version_id and (version_id,))


@pytest.mark.parametrize("year, filing", TAX)
def test_a_years_tax_is_the_one_the_irs_prints(entered, year, filing):
    """Each bracket's start, and the tax on it worked out from the brackets
    below: contiguous from 0, every rate counts in the next one's figure."""
    deduction, printed = TAX[year, filing]
    assert [Fraction(t.standard_cents, 100) for t in entered.tax_years
            if (t.tax_year, t.filing) == (year, filing)] == [Fraction(deduction)]
    brackets = sorted((Fraction(b.lower_cents, 100), Fraction(str(b.rate_pct)))
                      for b in entered.tax_brackets if (b.tax_year, b.filing) == (year, filing))
    tax, so_far = Fraction(0), []
    for i, (lower, rate) in enumerate(brackets):
        if i:
            below, its_rate = brackets[i - 1]
            tax += (lower - below) * its_rate / 100
        so_far.append((rate, lower, tax))
    assert so_far == [(rate, Fraction(lower), Fraction(owed)) for rate, lower, owed in printed]


@pytest.mark.parametrize("version_id", FITTED)
def test_a_sales_model_is_the_one_fitted(entered, version_id):
    since, to, draws, base, growth, low, high, largest, left_out = FITTED[version_id]
    [m] = [m for m in entered.sales_models if m.version_id == version_id]
    assert (m.fitted_from.date(), m.fitted_to.date(), m.draws) == (since, to, draws)
    assert (m.base_tickets, m.growth, m.low_factor, m.high_factor) == (int(float(f"{base:.3g}")), growth, low, high)
    assert m.largest_jackpot_cents == 100 * largest
    # Fitted within its version, to the draws its days allow.
    [rules] = [v for v in entered.rule_versions if v.version_id == version_id]
    assert m.fitted_from >= rules.first_draw
    days = [m.fitted_from + timedelta(n) for n in range((m.fitted_to - m.fitted_from).days + 1)]
    drawn = [d for d in days if rules.draw_days[d.weekday()] == "Y"]
    assert (drawn[0], drawn[-1], len(drawn)) == (m.fitted_from, m.fitted_to, m.draws + left_out)


def test_every_source_has_its_address_and_its_day(entered):
    for row in (*entered.rule_versions, *entered.tax_years, *entered.sales_models):
        assert "https://" in row.source, row
        assert date(2026, 12, 1) <= row.read_on.date() <= date.today(), row
