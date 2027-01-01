"""The lottery calculator against a real database, as its runtime user, with
the grants, the profile and the rules the repository's migrations give it.
Run by ../test-db.sh."""

import asyncio
import json
import os
import re
import time
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import figures
import jsonschema_rs
import oracledb
import pytest
from asgi import request
from test_odds import PRINTED, TIERS

from lottery.app import CONTRACT_FILE, Api
from lottery.config import Config
from lottery.db import Database, Row
from lottery.rules import Cache, Rules, build
from namuroh import db

CONFIG = Config.load(os.environ)
SETTINGS = CONFIG.database
# The rules, which migrations enter and the service reads.
TABLES = {"GAMES", "RULE_VERSIONS", "TIERS", "OPTIONS", "OPTION_VALUES", "TAX_YEARS", "TAX_BRACKETS", "SALES_MODELS"}
# What its job writes (ADR 0025, section 5).
WRITTEN = {"FEED_STATE": {"SELECT", "UPDATE"}, "JACKPOTS": {"SELECT", "INSERT", "UPDATE"}}
# ORA-00942, no such table or no sight of it; ORA-01031 and ORA-41900, no
# privilege, the second 23ai's.
REFUSED = {"ORA-00942", "ORA-01031", "ORA-41900"}
SCHEMA = json.loads(CONTRACT_FILE.read_text(encoding="utf-8"))

# Each version's first draw, its figures in tests/test_odds.py, its prizes
# below the jackpot, and its option's odds: ADR 0025, section 1.
POWERBALL = [1_000_000, 50_000, 100, 100, 7, 7, 4, 4]
POWER_PLAY = {2: 24, 3: 13, 4: 3, 5: 2, 10: 1}
VERSIONS: dict[tuple[str, str], tuple[str, int, list[str], list[int], str, dict[int, int]]] = {
    ("powerball", "2015-10-07"): ("powerball", 2, ["wed", "sat"], POWERBALL, "power-play", POWER_PLAY),
    ("powerball", "2021-08-23"): ("powerball", 2, ["mon", "wed", "sat"], POWERBALL, "power-play", POWER_PLAY),
    ("mega-millions", "2017-10-31"): (
        "mega-millions 2017", 2, ["tue", "fri"], [1_000_000, 10_000, 500, 200, 10, 10, 4, 2],
        "megaplier", {2: 5, 3: 6, 4: 3, 5: 1}),
    ("mega-millions", "2025-04-08"): (
        "mega-millions 2025", 5, ["tue", "fri"], [1_000_000, 10_000, 500, 200, 10, 10, 7, 5],
        "multiplier", {2: 15, 3: 10, 4: 4, 5: 2, 10: 1}),
}


def connect() -> oracledb.Connection:
    return oracledb.connect(user=SETTINGS.user, password=SETTINGS.password, dsn=SETTINGS.dsn)


@pytest.fixture(scope="session")
def admin() -> Iterator[oracledb.Connection]:
    with oracledb.connect(user=os.environ["ADMIN_USER"], password=os.environ["ADMIN_PASSWORD"], dsn=SETTINGS.dsn) as c:
        yield c


def sessions(admin: oracledb.Connection) -> int:
    with admin.cursor() as cur:
        cur.execute("select count(*) from v$session where username = upper(:1) and status <> 'KILLED'", [SETTINGS.user])
        row = cur.fetchone()
        assert row is not None
        return int(row[0])


def settle(admin: oracledb.Connection, want: int, within: float = 10) -> int:
    """The runtime user's sessions once they number `want`, or in the end: a
    closed one leaves v$session a moment after."""
    until = time.monotonic() + within
    while (n := sessions(admin)) != want and time.monotonic() < until:
        time.sleep(0.2)
    return n


@pytest.fixture(autouse=True)
def no_session_left(admin: oracledb.Connection) -> Iterator[None]:
    yield
    assert settle(admin, 0) == 0


async def read(cfg: Config = CONFIG) -> Rules:
    database = Database(cfg)
    try:
        return build(await database.read())
    finally:
        await database.close()


# What the runtime user may do.


def test_it_reads_its_rules_writes_two_tables_and_has_nothing_else() -> None:
    """READ alone on the rules (svc_lottery/024 to 039): SELECT would let it
    take locks too, as its job does on the other two (044, 045)."""
    with connect() as c, c.cursor() as cur:
        cur.execute("select owner, table_name, privilege, grantable from user_tab_privs_recd")
        assert set(cur.fetchall()) == {("SVC_LOTTERY", t, "READ", "NO") for t in TABLES} | {
            ("SVC_LOTTERY", t, privilege, "NO") for t, held in WRITTEN.items() for privilege in held}
        cur.execute("select privilege from session_privs")
        assert cur.fetchall() == [("CREATE SESSION",)]
        cur.execute("select count(*) from session_roles")
        assert cur.fetchone() == (0,)
        cur.execute("select count(*) from session_schema_privs")
        assert cur.fetchone() == (0,)
        # Its schema's migration history: no grant on it, so it isn't there.
        for statement in ("select count(*) from svc_lottery.schema_migrations",
                          "insert into svc_lottery.schema_migrations (filename, sha256) values ('999_ahead.sql', 'x')",
                          "update svc_lottery.schema_migrations set sha256 = 'x'",
                          "delete from svc_lottery.schema_migrations",
                          "lock table svc_lottery.schema_migrations in exclusive mode nowait"):
            with pytest.raises(oracledb.DatabaseError) as e:
                cur.execute(statement)
            assert db.code(e.value) == "ORA-00942", f"{statement}: {e.value}"


@pytest.mark.parametrize("table", sorted(TABLES))
def test_it_queries_a_table_and_locks_none_of_it(table: str) -> None:
    with connect() as c, c.cursor() as cur:
        cur.execute(f"select count(*) from svc_lottery.{table}")
        row = cur.fetchone()
        assert row is not None and row[0] > 0
        # Refused for the privilege, ORA-41900, not for a lock another holds.
        for statement, lacks in ((f"lock table svc_lottery.{table} in exclusive mode nowait", "LOCK"),
                                 (f"lock table svc_lottery.{table} in row share mode nowait", "LOCK"),
                                 (f"select * from svc_lottery.{table} for update nowait", "SELECT")):
            with pytest.raises(oracledb.DatabaseError) as e:
                cur.execute(statement)
            assert db.code(e.value) == "ORA-41900", f"{statement}: {e.value}"
            assert f"missing {lacks} privilege" in str(e.value), f"{statement}: {e.value}"


@pytest.mark.parametrize("table", sorted(TABLES))
def test_it_changes_no_table(table: str) -> None:
    with connect() as c, c.cursor() as cur:
        cur.execute(f"select * from svc_lottery.{table} where 1 = 0")
        column = cur.description[0].name
        for statement in (f"delete from svc_lottery.{table} where 1 = 0",
                          f"insert into svc_lottery.{table} select * from svc_lottery.{table} where 1 = 0",
                          f"update svc_lottery.{table} set {column} = {column} where 1 = 0",
                          f"truncate table svc_lottery.{table}"):
            with pytest.raises(oracledb.DatabaseError) as e:
                cur.execute(statement)
            assert db.code(e.value) in REFUSED, f"{statement}: {e.value}"


@pytest.mark.parametrize("statement", [
    "insert into svc_lottery.feed_state (source) values ('another')",
    *(f"{verb} svc_lottery.{table}" for table in sorted(WRITTEN) for verb in ("delete from", "truncate table"))])
def test_it_adds_no_source_and_deletes_nothing(statement: str) -> None:
    with connect() as c, c.cursor() as cur, pytest.raises(oracledb.DatabaseError) as e:
        cur.execute(statement)
    assert db.code(e.value) in REFUSED


def test_it_creates_no_table() -> None:
    with connect() as c, c.cursor() as cur, pytest.raises(oracledb.DatabaseError) as e:
        cur.execute("create table mine (n number)")
    assert db.code(e.value) in REFUSED


# The pools (ADR 0010).


def test_the_profile_refuses_a_fourth_session() -> None:
    held = [connect() for _ in range(3)]
    try:
        with pytest.raises(oracledb.DatabaseError) as e:
            connect()
        assert db.code(e.value) == "ORA-02391"
    finally:
        for c in held:
            c.close()


def test_both_pools_full_fit_the_profile_and_a_caller_past_them_waits_then_fails(admin: oracledb.Connection) -> None:
    async def run() -> None:
        database = Database(replace(CONFIG, database=replace(SETTINGS, wait=1)))
        try:
            assert sessions(admin) == 0   # neither pool opens one before a caller
            held = [await db.acquire(database.requests), await db.acquire(database.requests),
                    await db.acquire(database.background)]
            assert sessions(admin) == 3
            start = time.monotonic()
            # The pool's own wait (DPY-4005), not the profile's cap: the
            # request pool stops at 2.
            with pytest.raises(db.Unavailable, match="DPY-4005"):
                await db.acquire(database.requests)
            assert 0.5 < time.monotonic() - start < 4
            for c in held:
                await c.close()
        finally:
            await database.close()

    asyncio.run(run())


def test_a_pool_past_the_profile_is_refused_after_its_retries() -> None:
    held = [connect() for _ in range(3)]

    async def run() -> None:
        database = Database(CONFIG)
        try:
            start = time.monotonic()
            with pytest.raises(db.Unavailable, match="ORA-02391"):
                await db.acquire(database.background)
            assert 2.5 < time.monotonic() - start < 8
        finally:
            await database.close()

    try:
        asyncio.run(run())
    finally:
        for c in held:
            c.close()


def test_a_wrong_password_is_not_retried() -> None:
    async def run() -> None:
        database = Database(replace(CONFIG, database=replace(SETTINGS, password="wrong")))
        try:
            with pytest.raises(db.Unavailable, match="ORA-01017"):
                await db.acquire(database.background)
        finally:
            await database.close()

    start = time.monotonic()
    asyncio.run(run())
    assert time.monotonic() - start < 2.5


def test_an_idle_service_holds_no_session(admin: oracledb.Connection) -> None:
    async def run() -> None:
        database = Database(replace(CONFIG, database=replace(SETTINGS, idle_timeout=1)))
        try:
            await database.read()
            assert await asyncio.to_thread(sessions, admin) == 1
            assert await asyncio.to_thread(settle, admin, 0, 15) == 0
            await database.read()   # and opens one again when it needs it
        finally:
            await database.close()

    asyncio.run(run())


# The rules.


def test_the_cache_reads_every_version() -> None:
    async def run() -> Rules:
        database = Database(CONFIG)
        try:
            cache = Cache(database.read)
            assert await cache.load()
            return cache.rules
        finally:
            await database.close()

    rules = asyncio.run(run())
    assert {(v.game_id, v.first_draw.isoformat()) for v in rules.versions} == set(VERSIONS)
    assert [(y.tax_year, y.filing) for y in rules.tax_years] == [
        (2026, "joint"), (2026, "single"), (2027, "joint"), (2027, "single")]
    for y in rules.tax_years:
        assert y.standard > 0 and y.brackets[0].lower == 0
        assert [b.rate_percent for b in y.brackets] == [10, 12, 22, 24, 32, 35, 37]
    # One sales model for each game's rules in force (ADR 0025, section 3).
    modeled = {(v.game_id, v.first_draw.isoformat()) for v in rules.versions if v.sales is not None}
    assert modeled == {("powerball", "2021-08-23"), ("mega-millions", "2025-04-08")}
    for v in rules.versions:
        if v.sales is not None:
            assert v.sales.base_tickets > 1_000_000 and 1 < v.sales.growth < 3
            assert v.sales.low_factor < 1 < v.sales.high_factor
            assert v.sales.largest_jackpot > 500_000_000
            assert v.sales.read_on.isoformat() == "2026-12-29"


def test_a_read_is_one_moments(admin: oracledb.Connection) -> None:
    """A tax year entered after the read's first table, and committed, isn't
    in its later ones."""
    entered = False

    class Slow(Database):
        async def _rows[R: Row](self, conn: oracledb.AsyncConnection, table: str, kind: type[R]) -> list[R]:
            nonlocal entered
            if table == "tax_years":
                with admin.cursor() as cur:
                    cur.execute("""insert into svc_lottery.tax_years (tax_year, filing, standard_cents, source, read_on)
                                   values (2099, 'single', 100, 'a test', date '2099-01-01')""")
                admin.commit()
                entered = True
            return await super()._rows(conn, table, kind)

    async def run() -> tuple[list[int], list[int]]:
        database = Slow(CONFIG)
        try:
            during = [y.tax_year for y in (await database.read()).tax_years]
        finally:
            await database.close()
        after = Database(CONFIG)
        try:
            return during, [y.tax_year for y in (await after.read()).tax_years]
        finally:
            await after.close()

    try:
        during, after = asyncio.run(run())
    finally:
        with admin.cursor() as cur:
            cur.execute("delete from svc_lottery.tax_years where tax_year = 2099")
        admin.commit()
    assert entered and 2099 not in during and 2099 in after


def test_a_killed_session_costs_one_refresh_at_most(admin: oracledb.Connection) -> None:
    async def run() -> None:
        database = Database(CONFIG)
        try:
            cache = Cache(database.read)
            assert await cache.refresh()
            good = cache.rules
            with admin.cursor() as cur:
                cur.execute("select sid, serial# from v$session where username = upper(:1)", [SETTINGS.user])
                for sid, serial in cur.fetchall():
                    cur.execute(f"alter system kill session '{int(sid)},{int(serial)}' immediate")
            if not await cache.refresh():
                assert cache.rules is good
                assert await cache.refresh()
        finally:
            await database.close()

    asyncio.run(run())


# The answers, over the entered rules.


@pytest.fixture(scope="module")
def rules() -> Rules:
    return asyncio.run(read())


def get(rules: Rules, path: str, query: str = "", today: str = "2026-12-30") -> Any:
    got = asyncio.run(request(Api(lambda: rules, today=lambda: today).application(), "GET", path, query.encode()))
    assert got.status == 200, got.body
    shape = {"games": "Games", "value": "Value", "curve": "Curve", "payout": "Payout"}.get(path.split("/")[-1], "Game")
    validator = jsonschema_rs.Draft202012Validator({**SCHEMA, "$ref": f"#/$defs/{shape}"}, validate_formats=True)
    validator.validate(got.json())
    return got.json()


def test_the_games_in_force(rules: Rules) -> None:
    games = get(rules, "/games")["games"]
    assert [(g["game"], g["name"], g["first_draw"], g["price"]) for g in games] == [
        ("mega-millions", "Mega Millions", "2025-04-08", 5), ("powerball", "Powerball", "2021-08-23", 2)]


@pytest.mark.parametrize("game, first_draw", sorted(VERSIONS))
def test_a_versions_answer_is_its_rules(rules: Rules, game: str, first_draw: str) -> None:
    printed, price, days, prizes, option, multipliers = VERSIONS[game, first_draw]
    white_max, special_max, odds = PRINTED[printed]
    got = get(rules, f"/games/{game}", f"on={first_draw}")
    assert (got["first_draw"], got["price"], got["draw_days"]) == (first_draw, price, days)
    assert (got["white_max"], got["special_max"]) == (white_max, special_max)
    assert [(t["white"], t["special"]) for t in got["tiers"]] == TIERS
    for t, text in zip(got["tiers"], odds.split(), strict=True):
        assert f"{t['odds']:.{len(text.partition('.')[2])}f}" == text
    assert "prize" not in got["tiers"][0]
    assert [t["prize"] for t in got["tiers"][1:]] == prizes
    [o] = got["options"]
    assert o["option"] == option
    assert {x["multiplier"]: x["weight"] for x in o["values"]} == multipliers
    assert got["annuity"] == {"payments": 30, "rise_percent": 5, "round_to": 1000}
    assert re.search(r"https?://", got["source"]) and got["read_on"] == "2026-12-30"


def share(got: Any, *, option: bool = False, ten_x: bool = True) -> float:
    """The set prizes' return, as a share of what was paid for them: of the
    play's price, or, for an option of its own price, of what it adds."""
    o = got["options"][0]
    total = 0.0
    values = [x for x in o["values"] if ten_x or not x["conditional"]]
    average = sum(x["multiplier"] * x["weight"] for x in values) / sum(x["weight"] for x in values)
    for t in got["tiers"][1:]:
        fixed = o.get("match5_prize") if t["rank"] == 2 else None
        multiplied = fixed if fixed is not None else t["prize"] * average
        total += ((multiplied - t["prize"]) if option else multiplied if o["included"] else t["prize"]) / t["odds"]
    price: int = o["price"] if option else got["price"]
    return total / price


def test_the_set_prizes_return_what_the_rules_say(rules: Rules) -> None:
    """The rules print each game's set prizes as a share of its sales: a
    check on the prizes, the multipliers and the matrix together."""
    powerball = get(rules, "/games/powerball")
    assert f"{share(powerball):.2%}" == "15.99%"
    assert f"{share(powerball, option=True):.3%}" == "49.969%"
    assert f"{share(powerball, option=True, ten_x=False):.3%}" == "45.934%"
    assert f"{share(get(rules, '/games/mega-millions')):.2%}" == "22.37%"


# ADR 0025's own results, over the entered rules, tax tables and sales models.


@pytest.mark.parametrize("game, query, before, after, set_prizes", [
    ("powerball", "jackpot=1000000000", "0.88", "0.60", "0.3199"),
    ("powerball", "jackpot=2000000000", "1.18", "0.79", "0.3199"),
    ("powerball", "jackpot=1000000000&tickets=0", "0.93", "0.63", "0.3199"),
    ("mega-millions", "jackpot=1000000000", None, "0.40", "1.1185"),
    ("mega-millions", "jackpot=2000000000", None, "0.56", "1.1185"),
])
def test_a_plays_return(rules: Rules, game: str, query: str, before: str | None, after: str, set_prizes: str) -> None:
    got = get(rules, f"/games/{game}/value", query)
    total = got["total"]
    assert before in (None, f"{total['per_dollar_before_tax']:.2f}")
    assert f"{total['per_dollar_after_tax']:.2f}" == after
    assert f"{got['set_prizes']['before_tax']:.4f}" == set_prizes
    assert (got["tax_year"], got["prizes_apply"]) == (2027, "outside California")


def test_a_plays_other_tickets(rules: Rules) -> None:
    got = get(rules, "/games/powerball/value", "jackpot=1000000000")
    assert (got["tickets"], got["tickets_from"], got["fitted_jackpot_max"]) == (45_000_000, "estimated", 1_800_000_000)
    assert f"{got['other_winners']:.2f} {got['shared_chance']:.0%}" == "0.15 14%"


def test_the_curves_break_evens(rules: Rules) -> None:
    got = get(rules, "/games/powerball/curve")
    assert 1_213_000_000 < got["break_even_before_tax"] < 1_215_000_000 and "break_even_after_tax" not in got
    alone = get(rules, "/games/powerball/curve", "tickets=0")
    assert 1_750_000_000 < alone["break_even_after_tax"] < 1_770_000_000
    # Mega Millions never pays back with estimated sales, at any jackpot.
    never = get(rules, "/games/mega-millions/curve", "min_jackpot=1000000&max_jackpot=10000000000")
    assert not {"break_even_before_tax", "break_even_after_tax"} & set(never)


def test_a_payout(rules: Rules) -> None:
    got = get(rules, "/games/powerball/payout", "jackpot=1000000000")
    yearly = got["annuity"]
    assert 0.4515e9 < got["cash"] < 0.4516e9 and yearly["present_value"] == got["cash"]
    # 1.505% of the jackpot, and what the rounding leaves; each 5% above the last.
    assert 15_050_000 < yearly["payments"][0]["gross"] < 15_082_000
    assert yearly["payments"][29]["gross"] / yearly["payments"][1]["gross"] == pytest.approx(1.05**28, rel=1e-4)
    assert sum(p["gross"] for p in yearly["payments"]) == 1_000_000_000


@pytest.mark.parametrize("game", ["powerball", "mega-millions"])
@pytest.mark.parametrize("filing", ["single", "joint"])
@pytest.mark.parametrize("route, query", [
    ("value", "jackpot=1000000000&income=500000"), ("curve", "income=90000"),
    ("payout", "jackpot=300000000&cash=125000000&winners=3")])
def test_the_unit_tests_figures_are_the_entered_ones(
        rules: Rules, game: str, filing: str, route: str, query: str) -> None:
    """tests/figures.py's tax tables and sales models give the same answers."""
    asked = f"/games/{game}/{route}", f"{query}&filing={filing}"
    assert get(rules, *asked) == get(figures.RULES, *asked)


def test_what_california_sells(rules: Rules) -> None:
    sold = {(g, on): get(rules, f"/games/{g}", f"on={on}")["options"][0]["sold_in_california"] for g, on in VERSIONS}
    assert sold == {("powerball", "2015-10-07"): "no", ("powerball", "2021-08-23"): "no",
                    ("mega-millions", "2017-10-31"): "not confirmed", ("mega-millions", "2025-04-08"): "yes"}
