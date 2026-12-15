Closes #

<!-- Name the issue this PR finishes; delete the line only if there is none. If another PR must merge first, add a line "Depends on #N". -->

## Why
<!-- Required, and the most important section. What problem does this solve, and why this approach over the alternatives? The diff shows what changed; only the author can say why. -->

## What changed
<!-- Optional; delete if the diff speaks for itself. Only what the diff doesn't make obvious. -->

## Out of scope
<!-- Optional; delete if nothing. What a reviewer might expect here that is left for later, and why. -->

## Decisions
<!-- Required. Which recorded decision this follows, changes or makes (an ADR in docs/adr/, or the plan's decisions table), or "None". A decision made or changed here is recorded in this same PR. -->

## Risk and rollback
<!-- Required. Two questions. What could break, or be exposed, when this ships? And does reverting this PR fully undo it?
If nothing is at risk and a revert undoes it, write "Low: a revert undoes it."
Otherwise, say what is at risk, what a revert leaves behind, and how to undo that.
Cases that usually need more than that:
- a migration (forward only: a revert leaves the schema changed)
- a breaking change to a contract, a schema or configuration
- new or changed secrets or grants, or something newly reachable from the network (a leaked secret stays leaked after a revert)
- a required deploy order, or a step run by hand -->

## How to reproduce
<!-- Required for a fix (a title starting "fix:"); otherwise delete. The steps that show the problem: where (local, namuroh-dev or production, and the release or commit), what was run, what happened, and what should have happened. Say whether the steps still fail without this PR. If they can be automated, add the test, and name it here and in the test plan. If the issue already has the steps, link it and add only what changed. -->

## Test plan
<!-- Required. Each item is a behavior that was checked. Leave unchecked what wasn't. -->
- [ ]
