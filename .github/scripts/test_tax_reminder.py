"""Tests for tax_reminder.py, with a stand-in for gh: none reaches GitHub.
Run: python3 -m unittest discover -s .github/scripts"""
import json
import os
import re
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

import tax_reminder
from tax_reminder import MIGRATIONS, entered, remind

ROOT = MIGRATIONS.parents[1]
# A migration's form, as 040_insert_tax_2027.sql has it.
TAX = """-- {year}'s federal income tax.
begin
  insert into tax_years (tax_year, filing, standard_cents, source, read_on) values
    ({year}, 'single', 1660000, 'Rev. Proc., Internal Revenue Service: https://www.irs.gov/x.pdf', date '2026-12-31'),
    ({year}, '{second}', 3320000, 'Rev. Proc., Internal Revenue Service: https://www.irs.gov/x.pdf', date '2026-12-31');
  insert into tax_brackets (tax_year, filing, lower_cents, rate_pct) values
    ({year}, 'single', 0, 10),
    ({year}, 'joint', 0, 10);
end;
"""


class GitHub:
    """gh, over a list of open issues."""

    def __init__(self, *titles):
        self.titles, self.opened = list(titles), []

    def __call__(self, *args, text=None):
        if args[:2] == ("issue", "list"):
            assert args[2:] == ("--state", "open", "--limit", "1000", "--json", "title"), args
            return json.dumps([{"title": t} for t in self.titles])
        assert args[:3] == ("issue", "create", "--title") and args[4:] == ("--body-file", "-"), args
        self.titles.append(args[3])
        self.opened.append((args[3], text))
        return "https://github.com/owner/name/issues/1\n"


class Entered(unittest.TestCase):
    def years(self, *files):
        with tempfile.TemporaryDirectory() as folder:
            for i, text in enumerate(files):
                Path(folder, f"{i:03}_insert.sql").write_text(text, encoding="utf-8")
            return entered(Path(folder))

    def test_the_years_the_migrations_enter(self):
        self.assertEqual(self.years(TAX.format(year=2026, second="joint"), "create table t (n number);",
                                    TAX.format(year=2027, second="joint")), {2026, 2027})
        self.assertEqual(self.years(), set())

    def test_a_year_needs_both_filing_statuses(self):
        self.assertEqual(self.years(TAX.format(year=2028, second="single")), set())

    def test_a_year_in_a_comment_or_in_another_table_isnt_entered(self):
        text = TAX.format(year=2028, second="joint")
        self.assertEqual(self.years("".join(f"-- {line}\n" for line in text.split("\n"))), set())
        self.assertEqual(self.years(text.replace("into tax_years", "into tax_drafts")), set())

    def test_this_repositorys_migrations(self):
        """Each file named for a year's tax is read as entering it, so one
        written in another form fails here, not as a needless issue."""
        named = {int(m[1]) for f in MIGRATIONS.glob("*.sql") if (m := re.search(r"_insert_tax_(\d{4})\.sql$", f.name))}
        self.assertLessEqual({2026, 2027}, named)
        self.assertEqual(entered(MIGRATIONS), named)


class Remind(unittest.TestCase):
    def test_entered_opens_nothing(self):
        github = GitHub()
        self.assertIn("2028's tax is entered", remind(2028, {2027, 2028}, True, github))
        self.assertEqual(github.opened, [])

    def test_missing_opens_one_issue_however_often_it_runs(self):
        github = GitHub("Something else", tax_reminder.TITLE.format(year=2027))
        self.assertEqual(remind(2028, {2026, 2027}, True, github), "Opened https://github.com/owner/name/issues/1")
        for _ in range(5):
            self.assertIn("already open", remind(2028, {2026, 2027}, True, github))
        [(title, body)] = github.opened
        self.assertIn("2028", title)
        self.assertIn("2028", body)

    def test_closed_with_the_tax_still_missing_it_opens_again(self):
        github = GitHub()
        remind(2028, {2027}, True, github)
        github.titles.clear()
        remind(2028, {2027}, True, github)
        self.assertEqual(len(github.opened), 2)

    def test_by_hand_it_only_prints_the_issue(self):
        github = GitHub()
        said = remind(2028, {2027}, False, github)
        self.assertIn("would be opened", said)
        self.assertIn("040_insert_tax_2027.sql", said)
        self.assertEqual(github.opened, [])

    def test_no_year_at_all_is_a_check_that_reads_the_wrong_place(self):
        github = GitHub()
        with self.assertRaises(SystemExit):
            remind(2028, set(), True, github)
        self.assertEqual(github.opened, [])

    def test_a_list_gh_cant_give_opens_nothing(self):
        calls = []

        def refused(*args, text=None):
            calls.append(args[:2])
            raise subprocess.CalledProcessError(1, "gh")

        with self.assertRaises(subprocess.CalledProcessError):
            remind(2028, {2027}, True, refused)
        self.assertEqual(calls, [("issue", "list")])

    def test_what_gh_is_given_and_its_failure(self):
        """The command itself, with a program in gh's place."""
        with tempfile.TemporaryDirectory() as folder:
            program = Path(folder, "gh")
            program.write_text('#!/bin/sh\necho "$1 $2|$3"; cat; exit "$FAILS"\n', encoding="utf-8")
            program.chmod(0o755)
            path = f"{folder}:{os.environ['PATH']}"
            with mock.patch.dict(os.environ, PATH=path, FAILS="0"):
                self.assertEqual(tax_reminder.gh("issue", "create", "a title; $HOME", text="the body"),
                                 "issue create|a title; $HOME\nthe body")
            with mock.patch.dict(os.environ, PATH=path, FAILS="1"), self.assertRaises(subprocess.CalledProcessError):
                tax_reminder.gh("issue", "create", "a title", text="the body")

    def test_it_asks_about_next_year(self):
        for now, year in (("2027-11-15", 2028), ("2027-12-31", 2028), ("2028-01-01", 2029)):
            clock = mock.Mock(**{"now.return_value": datetime.fromisoformat(f"{now}T16:23:00+00:00")})
            with (mock.patch.object(tax_reminder, "remind", return_value="") as asked,
                  mock.patch.object(tax_reminder, "datetime", clock), mock.patch("sys.argv", ["x", "--open", "true"]),
                  mock.patch("builtins.print")):
                tax_reminder.main()
            clock.now.assert_called_once_with(UTC)
            asked.assert_called_once_with(year, entered(MIGRATIONS), True)


class Body(unittest.TestCase):
    TEXT = tax_reminder.BODY.format(year=2028)

    def test_it_names_no_person_and_mentions_none(self):
        self.assertNotIn("@", self.TEXT)

    def test_what_it_points_at_is_there(self):
        """Each path in the repository, and each name given in a file."""
        for path in re.findall(r"`((?:\.github|migrations|services|spikes|tools)/[^`]+)`", self.TEXT):
            self.assertTrue((ROOT / path).exists(), path)
        for name in ("040_insert_tax_2027.sql", "023_insert_sales_models_2026.sql"):
            self.assertIn(name, self.TEXT)
            self.assertTrue((MIGRATIONS / name).exists(), name)


if __name__ == "__main__":
    unittest.main()
