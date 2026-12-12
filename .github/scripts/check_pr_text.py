"""Checks a pull request's text against the PR template.

The required sections are the template's headings whose instruction comment
starts with "Required", so the template is the one place they're listed.
The PR text comes from the PR_BODY environment variable, never from the
command line, so nothing in it is ever run.

Usage: PR_BODY=... python3 check_pr_text.py .github/pull_request_template.md
"""
import os
import re
import sys

COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
FENCE = re.compile(r"^\s*(```|~~~)")
EMPTY_TASK = re.compile(r"^\s*[-*] \[[ xX]\]\s*$")
BARE_CLOSE = re.compile(r"^\s*(close[sd]?|fix(e[sd])?|resolve[sd]?) #\s*$", re.IGNORECASE)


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


def required(template: str) -> list[str]:
    """The template's sections whose instruction comment starts with "Required"."""
    return [name for name, body in sections(template).items()
            if body.strip().startswith("<!-- Required")]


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
    return out


def main() -> int:
    template_path = sys.argv[1]
    with open(template_path, encoding="utf-8") as f:
        names = required(f.read())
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
