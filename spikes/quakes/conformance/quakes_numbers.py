"""A pytest plugin (-p quakes_numbers), loaded before conftest.py imports the
contract helpers: teaches the suite's body builder `type: number`. A valid
number is the schema's minimum itself, so an inclusive bound is tried; the
broken ones are the nearest doubles outside each bound, so `<` written for
`<=` (or the reverse) fails."""
import math

import contract

_valid, _broken = contract.valid_value, contract.broken_bodies


def valid_value(c, schema):
    t = c.target(schema)
    if t.get("type") == "number":
        if "minimum" in t:
            return t["minimum"]
        return min(1, t.get("maximum", 1))
    return _valid(c, schema)


def broken_bodies(c, schema):
    out = _broken(c, schema)
    root = c.target(schema)
    good = contract.valid_value(c, schema)
    for name, prop in root.get("properties", {}).items():
        prop = c.target(prop)
        if prop.get("type") != "number":
            continue
        if "minimum" in prop:
            out[f"{name} just under {prop['minimum']}"] = {**good, name: math.nextafter(prop["minimum"], -math.inf)}
        if "maximum" in prop:
            out[f"{name} just over {prop['maximum']}"] = {**good, name: math.nextafter(prop["maximum"], math.inf)}
    return out


contract.valid_value = valid_value
contract.broken_bodies = broken_bodies
