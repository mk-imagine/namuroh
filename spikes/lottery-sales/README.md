# Spike: ticket sales as a function of the jackpot

**Status (2026-12-29):** done. The lottery calculator estimates a draw's tickets from its jackpot, with this formula (ADR 0025). The script stays: it's run again once a year.

**Question:** can the number of tickets in a draw be estimated from the advertised jackpot, well enough to say how likely a jackpot is to be shared?

**Short answer:**
- Yes, within limits. Sales grow exponentially with the jackpot: tickets = `base_tickets` × e^(`growth` × jackpot in billions).
- A typical miss is a factor of 1.3 for Powerball, and 1.6 at $1 billion and up. For Mega Millions at $5, it's 1.14.
- Players respond less to the same jackpot every year, so an old fit overstates sales. It's refitted yearly, to the last two years.

## Run

1. Save these pages of LottoReport by hand, in one folder outside the repository, under their own names: [`salescomparison.htm`](https://www.lottoreport.com/salescomparison.htm) (the current year), and beside it `salescomparison25.htm`, `salescomparison2324.htm` and `salescomparison2122.htm`. A later year's pages are linked from the first. They hold both games' US sales and jackpot for every draw. The site states no terms, so its tables aren't copied here.
2. Run the fit, with Python's standard library alone:

   ```
   python3 spikes/lottery-sales/fit.py FOLDER
   ```

3. Enter the two models it prints by a migration, with `source` and `read_on`.

For the years before 2020, `--package` takes `lottoreportlong.dta` as a CSV file (pandas' `read_stata`, then `to_csv`). It's in `DataBase/cleaned/LottoReport/` of [Lockwood, Allcott, Taubinsky and Sial's replication package](https://zenodo.org/records/10850867), under CC BY 4.0.

The script leaves out a draw whose date or sales has a typing slip, and says so. It corrects a year that is one digit off, and counts once a draw that two pages repeat.

## Results

LottoReport's pages as read on 2026-12-29.

**The models:**

| | Draws | `base_tickets` | `growth` | 8 draws in 10 within | Largest jackpot | Typical miss |
|---|---|---|---|---|---|---|
| Powerball, 2025-01-01 to 2026-12-26 | 310 | 7,700,267 | 1.766 | ×0.76 to ×1.39 | $1.8 billion | ×1.28; ×1.61 at $1 billion and up (11 draws) |
| Mega Millions, 2025-04-08 to 2026-12-25 | 180 | 4,186,713 | 1.325 | ×0.88 to ×1.17 | $980 million | ×1.14 |

**Other shapes,** over 836 Powerball draws since August 23, 2021: the exponential's typical miss is ×1.32. With a squared term it's the same, a quadratic's is ×1.33 and a power law's ×1.51.

**Fitted to the two years before, tested on the year:**

| Year | Typical miss | At $1 billion and up |
|---|---|---|
| 2023 | ×1.35 | ×2.12 (6 draws) |
| 2024 | ×1.26 | ×1.11 (3) |
| 2025 | ×1.32 | ×1.47 (10) |
| 2026 | ×1.27 | ×1.46 (1) |

**Powerball's `growth`, fitted to one year at a time:**

| 2010 | 2011 | 2012 | 2013 | 2014 | 2015 | 2016 | 2017 | 2018 | 2019 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 4.8 | 5.8 | 5.5 | 5.4 | 4.8 | 5.0 | 3.1 | 4.4 | 3.4 | 3.2 | 2.2 | 1.9 | 1.9 | 1.9 | 1.5 |

ADR 0025's Evidence has the check against winner counts, and what the estimate does to a play's return. The returns were computed once, outside this script; the service's own math replaces them.

## Limits

- LottoReport is an unofficial site that names no source for its figures.
- It counts US sales. Plays sold in the UK, which share Powerball's jackpot from July 22, 2026, aren't in them.
- Only 11 of the 310 Powerball draws had a jackpot of $1 billion or more, and no Mega Millions draw has at the $5 price.
- The fit describes sales. It doesn't separate the jackpot's effect from the news, the season or the day of the week.
