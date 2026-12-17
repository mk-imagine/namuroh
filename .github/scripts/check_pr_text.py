"""Checks a pull request's text against the PR template.

The required sections are the template's headings whose instruction comment
starts with "Required", so the template is the one place they're listed. A
comment starting "Required for a fix" makes its section required only when
the PR's title marks it a fix ("fix:" or "fix(scope):"), and optional
otherwise. The PR's text and title come from the PR_BODY and PR_TITLE
environment variables, never from the command line, so nothing in them is
ever run.

Usage: PR_BODY=... PR_TITLE=... python3 check_pr_text.py .github/pull_request_template.md
"""
import os
import re
import sys

COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
FENCE = re.compile(r"^\s*(```|~~~)")
EMPTY_TASK = re.compile(r"^\s*[-*] \[[ xX]\]\s*$")
FIX_TITLE = re.compile(r"^fix(\([^)]*\))?!?:\s")
BARE_CLOSE = re.compile(r"^\s*(close[sd]?|fix(e[sd])?|resolve[sd]?) #\s*$", re.IGNORECASE)
# The "Issue" section's lines: each names its relation and a number, or the
# section says "None" alone. The forms are the template's, so PRs read alike.
ISSUE = "Issue"
ISSUE_LINE = re.compile(r"^(Closes|Part of|Depends on|Related to) #\d+\b")
NO_ISSUE = re.compile(r"^None\.?$")


def sections(text: str) -> dict[str, str]:
    """Maps each "## " heading to the text under it, ignoring code blocks."""
    out: dict[str, str] = {}
    name, lines, in_fence = None, [], False
    for line in text.split("\n"):
        if FENCE.match(line):
            in_fence = not in_fence
        if line.startswith("## ") and not in_fence:
            if name is not None:
                out[name] = "\n".join(lines)
            name, lines = line[3:].strip(), []
        elif name is not None:
            lines.append(line)
    if name is not None:
        out[name] = "\n".join(lines)
    return out


def is_fix(title: str) -> bool:
    """Whether a PR's title marks it a fix, as this repo's titles do."""
    return bool(FIX_TITLE.match(title.strip()))


def required(template: str, title: str = "") -> list[str]:
    """The template's sections whose instruction comment starts with
    "Required"; those starting "Required for a fix" only for a fix."""
    out = []
    for name, body in sections(template).items():
        comment = body.strip()
        if comment.startswith("<!-- Required for a fix"):
            if is_fix(title):
                out.append(name)
        elif comment.startswith("<!-- Required"):
            out.append(name)
    return out


def problems(body: str, required_names: list[str]) -> list[str]:
    """What the PR text lacks, one message per problem."""
    text = COMMENT.sub("", body.replace("\r\n", "\n"))
    found = sections(text)
    out = []
    for name in required_names:
        if name not in found:
            out.append(f'The section "## {name}" is missing.')
        elif not any(line.strip() and not EMPTY_TASK.match(line) for line in found[name].split("\n")):
            out.append(f'The section "## {name}" is empty.')
    for line in text.split("\n"):
        if BARE_CLOSE.match(line):
            out.append(f'"{line.strip()}" names no issue: add its number, or delete the line.')
    if ISSUE in required_names and ISSUE in found:
        lines = [line.strip() for line in found[ISSUE].split("\n") if line.strip()]
        for line in lines:
            if BARE_CLOSE.match(line) or ISSUE_LINE.match(line) or (NO_ISSUE.match(line) and len(lines) == 1):
                continue
            out.append(f'"{line}" in "## {ISSUE}" isn\'t one of its forms: "Closes #N", "Part of #N",'
                       ' "Depends on #N", "Related to #N", or "None" alone.')
    return out


def main() -> int:
    template_path = sys.argv[1]
    with open(template_path, encoding="utf-8") as f:
        names = required(f.read(), os.environ.get("PR_TITLE", ""))
    if not names:
        print(f"::error title=PR text::{template_path} marks no section as Required, so there is nothing to check against.")
        return 1
    found = problems(os.environ.get("PR_BODY", ""), names)
    for message in found:
        print(f"::error title=PR text::{message}")
    if not found:
        print("The PR text fills in every required section: " + ", ".join(names) + ".")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
