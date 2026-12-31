"""The odds from the matrix, against the odds the games' rules print (ADR
0025, section 1: the Powerball Group Rules, and the Mega Millions rules of
2025 and 2017), at the digits they print."""

from fractions import Fraction

import pytest

from lottery import odds

# White numbers matched, and whether the special one is.
TIERS = [(5, True), (5, False), (4, True), (4, False), (3, True), (3, False), (2, True), (1, True), (0, True)]
PRINTED = {
    "powerball": (69, 26, "292201338 11688053.52 913129.18 36525.17 14494.11 579.76 701.33 91.98 38.32"),
    "mega-millions 2025": (70, 24, "290472336 12629232 893761.03 38859.18 13965.02 607.17 665.00 85.81 35.17"),
    "mega-millions 2017": (70, 25, "302575350 12607306 931001 38792 14547 606 693 89 37"),
}


@pytest.mark.parametrize("white_max, special_max, printed", PRINTED.values(), ids=PRINTED.keys())
def test_the_printed_odds(white_max: int, special_max: int, printed: str) -> None:
    for (white, special), text in zip(TIERS, printed.split(), strict=True):
        digits = len(text.partition(".")[2])
        assert f"{odds.one_in(white_max, special_max, white, special):.{digits}f}" == text


@pytest.mark.parametrize("white_max, special_max", [(69, 26), (70, 24), (70, 25)])
def test_every_outcome_adds_up_to_one(white_max: int, special_max: int) -> None:
    assert sum(odds.chance(white_max, special_max, w, s) for w in range(6) for s in (True, False)) == Fraction(1)
