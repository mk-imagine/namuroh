"""CI's checks on a branch's migration changes, against the base branch (ADR 0003).

- #16: a migration already on the base branch is never edited, deleted or renamed.
- #15: each new migration sorts after every file already in its folder on the base
  branch, so all environments apply files in the same order. A branch that falls
  behind renumbers its files when it rebases.
- The static rules (names, numbering, no SQL*Plus '/'), on the branch's tree.

  python3 check_changes.py [--base origin/main] [--root migrations]

Needs git and the base branch's history. Standard library only. Exit 0 if clean, 1 if not.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path, PurePosixPath

import rules


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def check(base: str, root: str) -> list[str]:
    problems = []
    try:
        rules.load(Path(root))
    except rules.RuleError as e:
        problems.extend(e.problems)

    fork = git("merge-base", base, "HEAD").strip()
    changes = git("diff", "--name-status", "--no-renames", fork, "HEAD", "--", root).splitlines()
    on_base = set(git("ls-tree", "-r", "--name-only", base, "--", root).splitlines())
    for line in changes:
        status, path = line.split("\t", 1)
        p = PurePosixPath(path)
        if p.suffix != ".sql" or len(p.relative_to(root).parts) != 2:
            continue
        shown = str(p.relative_to(root))
        if status != "A":
            if path in on_base:
                verb = {"M": "edits", "D": "deletes or renames", "T": "changes"}.get(status, "changes")
                problems.append(f"{shown}: this branch {verb} a migration already on {base}; add a new file instead")
            continue
        folder = str(p.parent)
        newest = max((PurePosixPath(f).name for f in on_base
                      if str(PurePosixPath(f).parent) == folder and f.endswith(".sql")), default="")
        if p.name <= newest:
            problems.append(f"{shown}: must sort after {newest}, the newest in its folder on {base};"
                            " renumber it after rebasing")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a branch's migration changes (ADR 0003).")
    parser.add_argument("--base", default="origin/main", help="the base branch (default origin/main)")
    parser.add_argument("--root", default="migrations", help="the migrations folder (default migrations)")
    args = parser.parse_args(argv)
    problems = check(args.base, args.root)
    for p in problems:
        print(f"error: {p}", file=sys.stderr)
    if not problems:
        print(f"migration changes: ok against {args.base}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
