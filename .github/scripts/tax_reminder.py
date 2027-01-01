"""Opens one issue when the next year's federal tax isn't entered in the
lottery calculator (ADR 0025, section 1). The issue also asks for the yearly
refit of its ticket sales. tax-reminder.yaml runs this from mid-November.

It reads this repository alone: whether a migration enters next year's tax.
GitHub's own CLI, gh, lists the open issues and opens the new one; a failure
of either fails the run, and is never read as "none is open". A title names
its year, so the year's issue is opened again only once it's closed with the
tax still missing.

Usage: GH_REPO=owner/name python3 tax_reminder.py --open true|false
With false, it says what it would do, and prints the issue.
"""
import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations" / "svc_lottery"
COMMENT = re.compile(r"--.*")
INSERT = re.compile(r"insert\s+into\s+tax_years\b(.*?);", re.IGNORECASE | re.DOTALL)
ROW = re.compile(r"\(\s*(\d{4})\s*,\s*'(single|joint)'")

TITLE = "The lottery calculator: {year}'s federal tax, and the yearly refit of its ticket sales"
BODY = """\
{year}'s federal tax isn't entered in the lottery calculator (ADR 0025, sections 1 and 3). Entered early, it waits: the service uses it from January 1, {year}. Until it's entered, the service goes on with the newest year it has, and from January 1 the page says so.

`.github/workflows/tax-reminder.yaml` opened this issue, and opens no second one while it's open.

### 1. {year}'s tax, once the IRS has published it, usually in October or November

- [ ] Read the IRS's two documents, both on irs.gov, and compare them figure by figure: the revenue procedure with {year}'s inflation adjustments, and the news release that announces it. For 2027 they were [Rev. Proc. 2026-35](https://www.irs.gov/pub/irs-drop/rp-26-35.pdf) and IR-2026-133. If they disagree, enter nothing until it's clear why.
- [ ] Enter the brackets and the standard deductions, single and joint, in a new migration in `migrations/svc_lottery/`. The model is `040_insert_tax_2027.sql`: one block for both tables, amounts in cents, with the source and the day it was read.
- [ ] Add {year} to the tests that hold the printed figures:
  - `TAX` in `tools/migrate/tests/test_lottery_schema.py`, with the tax the IRS prints beside each bracket;
  - `TAX` in `services/lottery/tests/figures.py`, then the figures in `test_tax.py` and `test_annuity.py` beside it;
  - the years in `services/lottery/test-db/test_db.py`.
- [ ] Add the source to ADR 0025, section 1, and to the sources in `services/lottery/README.md`.
- [ ] Leave `services/app/src/lottery/example.json` for step 3: until January 1, the live answers are still the old year's.

### 2. The refit of the ticket sales

- [ ] Follow `spikes/lottery-sales/README.md`: save the sales pages by hand, run `fit.py` on them, and write its results there. If the script is no longer in that folder, it's under the tag `archive/spike-lottery-sales`.
- [ ] Enter the models it prints in a new migration, with `023_insert_sales_models_2026.sql` as the model. They're used as soon as they're deployed.
- [ ] Change `FITTED` in `tools/migrate/tests/test_lottery_schema.py`, `sales_models` in `services/lottery/tests/figures.py`, and ADR 0025's figures to match.
- [ ] In the same pull request, write the page's worked example again, and look at what changed: `EXAMPLE_OUT=services/app/src/lottery/example.json tools/browser/test.sh`. That run fails once, on the comparison with the old one.

### 3. From January 1, {year}

- [ ] Write the worked example again, by the same command, now at {year}'s tax, and change the year in `tools/browser/test_lottery.py`. No test fails until it's done: this issue is the only reminder.
- [ ] Close this issue.
"""


def entered(migrations: Path) -> set[int]:
    """The years whose tax a migration enters, single and joint."""
    rows = {
        (int(year), filing)
        for file in migrations.glob("*.sql")
        for values in INSERT.findall(COMMENT.sub("", file.read_text(encoding="utf-8")))
        for year, filing in ROW.findall(values)
    }
    return {year for year, _ in rows if {(year, "single"), (year, "joint")} <= rows}


def gh(*args: str, text: str | None = None) -> str:
    return subprocess.run(["gh", *args], input=text, check=True, text=True, stdout=subprocess.PIPE).stdout


def remind(year: int, years: set[int], opening: bool, gh: Callable[..., str] = gh) -> str:
    """Opens the year's issue if it's needed. Returns what it did."""
    if not years:
        raise SystemExit(f"no migration in {MIGRATIONS} enters any year's tax, so this check reads the wrong place")
    if year in years:
        return f"{year}'s tax is entered: nothing to open."
    title = TITLE.format(year=year)
    issues = json.loads(gh("issue", "list", "--state", "open", "--limit", "1000", "--json", "title"))
    if any(issue["title"] == title for issue in issues):
        return f"{year}'s tax isn't entered, and its issue is already open."
    body = BODY.format(year=year)
    if not opening:
        return f"{year}'s tax isn't entered. This issue would be opened:\n\n{title}\n\n{body}"
    return "Opened " + gh("issue", "create", "--title", title, "--body-file", "-", text=body).strip()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--open", choices=("true", "false"), required=True)
    opening = parser.parse_args().open == "true"
    print(remind(datetime.now(UTC).year + 1, entered(MIGRATIONS), opening))
    return 0


if __name__ == "__main__":
    sys.exit(main())
