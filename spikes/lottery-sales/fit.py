#!/usr/bin/env python3
"""Ticket sales as a function of the advertised jackpot (ADR 0025, #201).

    fit.py PAGES [--package lottoreportlong.csv]

PAGES is a folder with LottoReport's yearly comparison pages, saved by hand
as salescomparison*.htm; the README says which. Prints the two models the
migration enters, and the checks the ADR quotes. Standard library only.
"""

import argparse
import csv
import datetime as dt
import re
from collections import defaultdict
from html.parser import HTMLParser
from math import exp, log
from pathlib import Path

POWERBALL_THREE_DRAWS = dt.date(2021, 8, 23)
MEGA_MILLIONS_FIVE_DOLLARS = dt.date(2025, 4, 8)
ODDS = {"powerball": 292_201_338, "mega-millions": 290_472_336}


class Cells(HTMLParser):
    """The page's rows; each cell is a list of lines, split at line breaks."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th"):
            self.cell = [""]
            if not self.rows:
                self.rows.append([])
            self.rows[-1].append(self.cell)
        elif tag in ("br", "p", "div") and self.cell is not None:
            self.cell.append("")

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            self.cell = None
        elif tag in ("p", "div") and self.cell is not None:
            self.cell.append("")

    def handle_data(self, data):
        if self.cell is not None:
            self.cell[-1] += " " + " ".join(data.split())


def jackpot(text):
    """The last figure given, in billions: "$1.7 $1.8 B" was revised to 1.8."""
    figures = re.findall(r"\d[\d,]*\.?\d*", text)
    value = float(figures[-1].replace(",", ""))
    return value if value < 10 else value / 1000


def sales(text):
    """The dollars sold, or None for a figure with a typing slip."""
    if re.search(r"\.\d{3},", text) or re.search(r",\d{1,2}$", text):
        return None
    return int(re.sub(r"\D", "", text))


def date(text):
    """The draw's date, or None. A year outside the pages' own is a slip of
    one digit (2035 for 2025, 2011 for 2021)."""
    match = re.search(r"(\d+)/(\d+)/(\d+)", text)
    if not match:
        return None
    month, day, year = (int(part) for part in match.groups())
    year += 2000
    year += 10 if year < 2021 else -10 if year > 2030 else 0
    return dt.date(year, month, day)


def read(folder):
    """{game: [(date, jackpot in billions, dollars)]}, each draw once: a
    year's page repeats the December before it."""
    draws = {"mega-millions": {}, "powerball": {}}
    for page in sorted(Path(folder).glob("salescomparison*.htm")):
        parser = Cells()
        parser.feed(page.read_text(encoding="latin-1"))
        for row in parser.rows:
            if not any(len(cell) > 20 for cell in row):
                continue
            # A lone "$" stands for the next draw, whose sales aren't known yet.
            columns = [[line.strip() for line in cell if re.search(r"\d|^\s*\$\s*$", line)] for cell in row]
            columns = [column for column in columns if column]
            if len(columns) != 6:
                raise SystemExit(f"{page.name}: {len(columns)} columns, not 6")
            for game, block in (("mega-millions", columns[:3]), ("powerball", columns[3:])):
                if len({len(column) for column in block}) != 1:
                    raise SystemExit(f"{page.name}: {game}'s columns differ in length")
                for when, sold, prize in zip(*block):
                    if sold == "$":
                        continue
                    if date(when) is None or sales(sold) is None:
                        print(f"left out, a typing slip: {page.name} {game} {when} {sold}")
                        continue
                    key = (jackpot(prize), sales(sold))
                    draws[game].setdefault(key, (date(when), *key))
    return {game: sorted(rows.values()) for game, rows in draws.items()}


def least_squares(rows, values):
    """The coefficients, by the normal equations."""
    size = len(rows[0])
    matrix = [
        [sum(row[i] * row[j] for row in rows) for j in range(size)] + [sum(row[i] * v for row, v in zip(rows, values))]
        for i in range(size)
    ]
    for i in range(size):
        pivot = max(range(i, size), key=lambda k: abs(matrix[k][i]))
        matrix[i], matrix[pivot] = matrix[pivot], matrix[i]
        for k in range(size):
            if k != i:
                factor = matrix[k][i] / matrix[i][i]
                matrix[k] = [x - factor * y for x, y in zip(matrix[k], matrix[i])]
    return [matrix[i][size] / matrix[i][i] for i in range(size)]


SHAPES = {
    "exponential": (lambda j: [1, j], True),
    "exponential, squared term": (lambda j: [1, j, j * j], True),
    "power law": (lambda j: [1, log(j)], True),
    "quadratic": (lambda j: [1, j, j * j], False),
}


def fit(pairs, shape="exponential"):
    """The coefficients, and tickets as a function of the jackpot."""
    terms, logs = SHAPES[shape]
    found = least_squares([terms(j) for j, _ in pairs], [log(t) if logs else t for _, t in pairs])

    def tickets(j):
        total = sum(c * x for c, x in zip(found, terms(j)))
        return exp(total) if logs else max(total, 1e5)

    return found, tickets


def miss(tickets, pairs):
    """The typical miss, as a factor: e to the root mean square of the logs."""
    errors = [log(tickets(j) / t) for j, t in pairs]
    return exp((sum(e * e for e in errors) / len(errors)) ** 0.5) if errors else float("nan")


def model(name, draws):
    pairs = [(j, t) for _, j, t in draws]
    (base, growth), tickets = fit(pairs)
    ratios = sorted(t / tickets(j) for j, t in pairs)
    low, high = ratios[len(ratios) // 10], ratios[9 * len(ratios) // 10]
    big = [(j, t) for j, t in pairs if j >= 1]
    print(
        f"{name}: {len(pairs)} draws, {draws[0][0]} to {draws[-1][0]}; base_tickets {exp(base):,.0f}, growth {growth:.3f}, "
        f"factors {low:.2f} and {high:.2f}, largest jackpot ${max(j for j, _ in pairs)} billion; "
        f"typical miss x{miss(tickets, pairs):.2f}" + (f", and x{miss(tickets, big):.2f} at $1 billion and up ({len(big)})" if big else "")
    )
    for j in (0.5, 1, 1.5, 2):
        others = tickets(j) / ODDS[name]
        print(f"  ${j} billion: {tickets(j) / 1e6:.0f} million tickets, {others:.2f} other winners, {1 - exp(-others):.0%} chance of sharing")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("pages")
    parser.add_argument("--package", help="the replication package's lottoreportlong.dta, as CSV")
    args = parser.parse_args()

    draws = read(args.pages)
    powerball = [(d, j, s / 2) for d, j, s in draws["powerball"] if d >= POWERBALL_THREE_DRAWS]
    mega = [(d, j, s / 5) for d, j, s in draws["mega-millions"] if d >= MEGA_MILLIONS_FIVE_DOLLARS]
    last = powerball[-1][0].year

    print("\nThe models to enter")
    model("powerball", [row for row in powerball if row[0].year >= last - 1])
    model("mega-millions", [row for row in mega if row[0].year >= last - 1])

    pairs = [(j, t) for _, j, t in powerball]
    print(f"\nThe shapes, over {len(pairs)} Powerball draws since {powerball[0][0]}: the typical miss")
    for shape in SHAPES:
        print(f"  {shape}: x{miss(fit(pairs, shape)[1], pairs):.2f}")

    print("\nFitted to the two years before, tested on the year")
    for year in range(2023, last + 1):
        _, tickets = fit([(j, t) for d, j, t in powerball if year - 2 <= d.year < year])
        tested = [(j, t) for d, j, t in powerball if d.year == year]
        big = [(j, t) for j, t in tested if j >= 1]
        print(f"  {year}: x{miss(tickets, tested):.2f}; at $1 billion and up x{miss(tickets, big):.2f} ({len(big)})")

    print("\nMillions of Powerball tickets a draw, by jackpot band")
    for low, high in ((0, 0.1), (0.1, 0.2), (0.2, 0.5), (0.5, 1), (1, 10)):
        band = [t for j, t in pairs if low <= j < high]
        print(f"  ${low} to {high} billion: {sum(band) / len(band) / 1e6:.1f} ({len(band)})")

    growth = {year: [(j, t) for d, j, t in powerball if d.year == year] for year in range(2022, last + 1)}
    if args.package:
        dollars, prize = defaultdict(float), {}
        with open(args.package, newline="", encoding="utf-8") as file:
            for row in csv.DictReader(file):
                if row["game"] == "pb" and row["state"] == "National" and row["sales"] and row["jackpot"]:
                    dollars[row["date"]] = float(row["sales"])
                    prize[row["date"]] = float(row["jackpot"]) / 1000
        for day, sold in dollars.items():
            if sold > 1e6 and day < "2020":
                # Powerball went from $1 to $2 on January 15, 2012.
                growth.setdefault(int(day[:4]), []).append((prize[day], sold / (1 if day < "2012-01-15" else 2)))
    print("\nPowerball's growth, fitted to one year at a time")
    for year in sorted(growth):
        print(f"  {year}: {fit(growth[year])[0][1]:.1f}")


if __name__ == "__main__":
    main()
