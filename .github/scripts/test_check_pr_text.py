"""Tests for check_pr_text.py. Run: python3 -m unittest discover -s .github/scripts"""
import pathlib
import unittest

from check_pr_text import is_fix, problems, required

TEMPLATE = (pathlib.Path(__file__).parents[1] / "pull_request_template.md").read_text(encoding="utf-8")
REQUIRED = required(TEMPLATE)

FILLED = """## Issue
Closes #12

## Why
The pools hold sessions while idle.

## Decisions
Follows ADR 0010.

## Risk and rollback
Low: a revert undoes it.

## Test plan
- [x] An idle pool holds no sessions after 60 s
"""


class CheckPrText(unittest.TestCase):
    def test_required_sections_come_from_the_template(self):
        self.assertEqual(REQUIRED, ["Issue", "Why", "Decisions", "Risk and rollback", "Test plan"])

    def test_a_fix_also_requires_how_to_reproduce(self):
        self.assertEqual(required(TEMPLATE, "fix: the drill's sign-in"),
                         ["Issue", "Why", "Decisions", "Risk and rollback", "How to reproduce", "Test plan"])

    def test_fix_titles(self):
        for title in ("fix: a", "fix(drill): a", "fix!: a", "  fix: a"):
            self.assertTrue(is_fix(title), title)
        for title in ("feat: a", "docs: fix the typo", "fixup: a", "fixes: a", "fix:a", ""):
            self.assertFalse(is_fix(title), title)

    def test_a_fix_without_how_to_reproduce_fails(self):
        names = required(TEMPLATE, "fix: a")
        self.assertEqual(problems(FILLED, names), ['The section "## How to reproduce" is missing.'])
        reproduced = FILLED.replace("## Test plan", "## How to reproduce\n1. Start it. It fails with X.\n\n## Test plan")
        self.assertEqual(problems(reproduced, names), [])

    def test_a_filled_body_passes(self):
        self.assertEqual(problems(FILLED, REQUIRED), [])

    def test_windows_line_endings_pass(self):
        # GitHub's web form sends the body with \r\n.
        self.assertEqual(problems(FILLED.replace("\n", "\r\n"), REQUIRED), [])

    def test_the_unfilled_template_fails_every_required_section_and_the_bare_close(self):
        found = problems(TEMPLATE, REQUIRED)
        for name in REQUIRED:
            if name != "Issue":  # it holds the bare "Closes #", reported once below
                self.assertIn(f'The section "## {name}" is empty.', found)
        self.assertTrue(any(m.startswith('"Closes #" names no issue') for m in found))
        self.assertEqual(len(found), len(REQUIRED))

    def test_an_empty_body_reports_every_section_missing(self):
        self.assertEqual(problems("", REQUIRED), [f'The section "## {n}" is missing.' for n in REQUIRED])

    def test_a_missing_section(self):
        body = FILLED.replace("## Why\nThe pools hold sessions while idle.\n\n", "")
        self.assertEqual(problems(body, REQUIRED), ['The section "## Why" is missing.'])

    def test_a_section_with_only_its_comment_is_empty(self):
        body = FILLED.replace("Follows ADR 0010.", "<!-- Required. Which recorded decision... -->")
        self.assertEqual(problems(body, REQUIRED), ['The section "## Decisions" is empty.'])

    def test_a_test_plan_with_only_a_blank_task_is_empty(self):
        body = FILLED.replace("- [x] An idle pool holds no sessions after 60 s", "- [ ]")
        self.assertEqual(problems(body, REQUIRED), ['The section "## Test plan" is empty.'])

    def test_an_unchecked_task_with_text_counts(self):
        body = FILLED.replace("- [x] An idle", "- [ ] An idle")
        self.assertEqual(problems(body, REQUIRED), [])

    def test_headings_inside_code_blocks_are_not_sections(self):
        body = FILLED.replace("Follows ADR 0010.", "None.\n\n```markdown\n## Why\n```")
        self.assertEqual(problems(body, REQUIRED), [])
        no_why = FILLED.replace("## Why\nThe pools hold sessions while idle.\n\n", "").replace(
            "Follows ADR 0010.", "Follows ADR 0010.\n\n```\n## Why\nfake\n```")
        self.assertEqual(problems(no_why, REQUIRED), ['The section "## Why" is missing.'])

    def test_no_issue_section_fails(self):
        body = FILLED.replace("## Issue\nCloses #12\n\n", "Closes #12\n\n")
        self.assertEqual(problems(body, REQUIRED), ['The section "## Issue" is missing.'])

    def test_issue_forms_pass(self):
        for lines in ("Closes #12", "Closes #198. LinkedIn sign-in moved to #214.",
                      "Part of #199: slice 1 of 3.", "Part of #199\nDepends on #216\nRelated to #195",
                      "None", "None."):
            body = FILLED.replace("Closes #12", lines)
            self.assertEqual(problems(body, REQUIRED), [], lines)

    def test_other_issue_lines_fail(self):
        for line in ("Fixes #12", "closes #12", "Part of 199", "- Closes #12", "See #12", "Stage 2 of the plan"):
            found = problems(FILLED.replace("Closes #12", line), REQUIRED)
            self.assertEqual(len(found), 1, line)
            self.assertIn("isn't one of its forms", found[0], line)

    def test_none_must_stand_alone(self):
        found = problems(FILLED.replace("Closes #12", "None\nRelated to #5"), REQUIRED)
        self.assertEqual(len(found), 1)
        self.assertIn('"None"', found[0])

    def test_other_closing_keywords_left_bare_fail(self):
        for keyword in ("Fixes #", "resolves #", "Closed #"):
            found = problems(FILLED.replace("## Test plan", keyword + "\n\n## Test plan"), REQUIRED)
            self.assertEqual(len(found), 1, keyword)


if __name__ == "__main__":
    unittest.main()
