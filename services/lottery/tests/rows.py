"""The tables as the driver gives them, for tests with no database: the two
games' four versions as ADR 0025 has them, a tax year and a sales model with
round figures of the tests' own. test-db/ reads the real rows."""

from datetime import datetime
from typing import Any

import msgspec

from lottery import db

RANKS = [(5, 1), (5, 0), (4, 1), (4, 0), (3, 1), (3, 0), (2, 1), (1, 1), (0, 1)]
PRIZES = {   # in dollars, below the jackpot
    1: (1_000_000, 50_000, 100, 100, 7, 7, 4, 4),
    2: (1_000_000, 50_000, 100, 100, 7, 7, 4, 4),
    3: (1_000_000, 10_000, 500, 200, 10, 10, 4, 2),
    4: (1_000_000, 10_000, 500, 200, 10, 10, 7, 5),
}
POWER_PLAY = [(2, 24, "N"), (3, 13, "N"), (4, 3, "N"), (5, 2, "N"), (10, 1, "Y")]
READ_ON = datetime(2026, 12, 19)

ROWS: dict[str, list[tuple[Any, ...]]] = {
    "games": [("powerball", "Powerball"), ("mega-millions", "Mega Millions")],
    # Out of order on purpose: the service sorts.
    "rule_versions": [
        (2, "powerball", datetime(2021, 8, 23), 200, 69, 26, "YNYNNYN", 30, 5.0, 1000, "The rules, 2021", READ_ON),
        (1, "powerball", datetime(2015, 10, 7), 200, 69, 26, "NNYNNYN", 30, 5.0, 1000, "The rules, 2015", READ_ON),
        (4, "mega-millions", datetime(2025, 4, 8), 500, 70, 24, "NYNNYNN", 30, 5.0, 1000, "The rules, 2025", READ_ON),
        (3, "mega-millions", datetime(2017, 10, 31), 200, 70, 25, "NYNNYNN", 30, 5.0, 1000, "The rules, 2017", READ_ON),
    ],
    "tiers": [
        (version, white, special, rank, None if rank == 1 else prizes[rank - 2] * 100)
        for version, prizes in PRIZES.items()
        for rank, (white, special) in reversed(list(enumerate(RANKS, 1)))
    ],
    "options": [
        (1, "power-play", 100, "Y", 200_000_000, 15_000_000_000),
        (2, "power-play", 100, "Y", 200_000_000, 15_000_000_000),
        (3, "megaplier", 100, "Y", None, None),
        (4, "multiplier", 0, "N", None, None),
    ],
    "option_values": [
        *((version, "power-play", *value) for version in (1, 2) for value in reversed(POWER_PLAY)),
        (3, "megaplier", 5, 1, "N"), (3, "megaplier", 4, 3, "N"), (3, "megaplier", 3, 6, "N"),
        (3, "megaplier", 2, 5, "N"),
        (4, "multiplier", 2, 15, "N"), (4, "multiplier", 3, 10, "N"), (4, "multiplier", 4, 4, "N"),
        (4, "multiplier", 5, 2, "N"), (4, "multiplier", 10, 1, "N"),
    ],
    "tax_years": [(2026, "single", 1_600_000, "The tables, 2026", READ_ON),
                  (2026, "joint", 3_200_000, "The tables, 2026", READ_ON)],
    "tax_brackets": [(2026, "single", 1_200_000, 12.0), (2026, "single", 0, 10.0),
                     (2026, "joint", 2_400_000, 12.0), (2026, "joint", 0, 10.0)],
    "sales_models": [
        (2, datetime(2026, 12, 1), datetime(2021, 8, 23), 100, 9_000_000, 1.5, 0.5, 2.0, 200_000_000_000,
         "The draws, to December", READ_ON),
        (2, datetime(2026, 6, 1), datetime(2021, 8, 23), 90, 8_000_000, 1.4, 0.5, 2.0, 200_000_000_000,
         "The draws, to June", READ_ON),
    ],
}


def tables(**changes: list[tuple[Any, ...]]) -> db.Tables:
    rows = {**ROWS, **changes}
    return db.Tables(
        games=msgspec.convert(rows["games"], list[db.GameRow]),
        rule_versions=msgspec.convert(rows["rule_versions"], list[db.VersionRow]),
        tiers=msgspec.convert(rows["tiers"], list[db.TierRow]),
        options=msgspec.convert(rows["options"], list[db.OptionRow]),
        option_values=msgspec.convert(rows["option_values"], list[db.OptionValueRow]),
        tax_years=msgspec.convert(rows["tax_years"], list[db.TaxYearRow]),
        tax_brackets=msgspec.convert(rows["tax_brackets"], list[db.TaxBracketRow]),
        sales_models=msgspec.convert(rows["sales_models"], list[db.SalesModelRow]),
    )
