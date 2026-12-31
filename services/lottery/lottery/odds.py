"""A play's odds, from its game's matrix alone (ADR 0025, section 3): 5 of
`white_max` white numbers, and 1 of `special_max` special ones. Exact, as
fractions; pure functions, with no rounding until the answer."""

from fractions import Fraction
from math import comb


def chance(white_max: int, special_max: int, white: int, special: bool) -> Fraction:
    """The chance that a play matches exactly `white` of the 5 white numbers
    drawn, and the special number or not:
    C(5, w) C(W - 5, 5 - w) / C(W, 5), times 1/S or (S - 1)/S."""
    whites = Fraction(comb(5, white) * comb(white_max - 5, 5 - white), comb(white_max, 5))
    return whites * Fraction(1 if special else special_max - 1, special_max)


def one_in(white_max: int, special_max: int, white: int, special: bool) -> float:
    """The same as odds: 1 play in this many."""
    return float(1 / chance(white_max, special_max, white, special))
