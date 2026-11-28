---
description: Have a fresh, read-only agent review a drafted plan and its findings file before any ticket is written. Saves the report to planning.reviewPath.
argument-hint: <plan or findings path>
---

Review the plan: **$ARGUMENTS**

**Files and shell.** Create and edit files with the Edit and Write tools only, never through the shell (`cat > file <<EOF`, `python3 - <<EOF`, `printf >> file`). Run one plain command per Bash call, with absolute paths and `git -C <absolute path>` instead of `cd X && ...` chains. If a command still asks or is denied, stop and say which rule it hit; don't rewrite it to get around the check. Pass these rules into the plan-reviewer brief.

1. The argument is a plan file (a draft written by `/plan` counts) or its findings file. Find both (the findings file is `<slug>.findings.md` next to the plan, or the path `dev-harness-config get planning` prints as `findingsPath`). Find the spec the plan answers to. Stop and ask if there is no plan yet (use `/plan` first).
2. Get the review path: `reviewPath` from `dev-harness-config get planning`, with `<yyyy-mm-dd>` and `<slug>` filled in the same way `/plan` did (the plan's own date and slug). On exit 1 it still prints the value: use it and tell the owner the warnings. If the command fails, use `docs/plans/<yyyy-mm-dd>-<slug>.review.md`.
3. Launch the `plan-reviewer` agent (a fresh agent; never the one that wrote the plan) with: the absolute plan, findings and spec paths, the project root, any owner decisions that bind the plan, and the working rules from **Files and shell** above in a few lines (one plain command per Bash call, absolute paths, no hand-written files through the shell, a denied command is reported, not worked around). Its checklist is in its agent file.
4. The agent has no Write tool. Save its report to the review path with the Write tool, unchanged except for a heading with the date and the plan path. A re-run after a revision overwrites the file; the owner has the earlier report in the conversation and in git if it was committed. If Write is refused, show the whole report in the conversation and tell the owner where it should go; do not try another way to write it.
5. Show the owner the verdict and the **must-fix** list in full, then the counts of **should-fix** and **nit** and the review path. Do not fix the plan, write tickets or commit in this command; the owner decides which must-fix items are fixed (re-run `/plan-review` after) and which are waived.
