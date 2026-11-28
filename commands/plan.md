---
description: Turn an intent into a task contract (scope, done-criteria, allowed files, verification, stop conditions) for the owner to approve before any implementation starts.
argument-hint: <what you want built or fixed> [--review]
---

Plan: **$ARGUMENTS**

**Files and shell.** Create and edit ticket, tracker and plan files with the Edit and Write tools only, never through the shell (`cat > file <<EOF`, `python3 - <<EOF`, `printf >> file`). Run one plain command per Bash call, with absolute paths and `git -C <absolute path>` instead of `cd X && ...` chains. If a command still asks or is denied, stop and say which rule it hit; don't rewrite it to get around the check.

1. Read the root `CLAUDE.md` (and its **Harness** section), relevant area `CLAUDE.md` files, and the code involved. If the project already has a spec or ticket covering this, use it and say which; do not invent a second source of truth.
2. Recover what you can from the code and docs before asking anything. Ask only about choices with materially different outcomes.
3. Before drafting the contract, write the **findings file**: what the code does today, with proof. Its path is `findingsPath` from `dev-harness-config get planning` (a JSON object of path patterns relative to the project root). On exit 1 it still prints the value: use it and pass the warnings on to the owner. If the command fails, use the defaults `docs/plans/<yyyy-mm-dd>-<slug>.findings.md` and `docs/plans/<yyyy-mm-dd>-<slug>.research/`. Fill in `<yyyy-mm-dd>` with today's date and `<slug>` with a short kebab-case name for this plan, the same in every path. The file holds:
   - **Contradictions** first: each place where the code disagrees with the spec, the plan or the owner's assumptions, with file and line, or `none found`.
   - One numbered entry per code area the plan touches, under a heading that is only its ID (`## F1`, `## F2`, ...), so links like `#f2` stay stable; never renumber. Each entry gives the file and line range; what the code does today (a short quote or an exact description); what must change and which task changes it (update the task references once the contract is drafted); the evidence for each design choice.
   - A claim the code does not prove is marked `UNVERIFIED`, with what would prove it.
   - Outside sources (docs, guidelines, store rules) go in the research folder (`researchDir`), with links and short quotes; the entry that relies on one links to it.

   The full format, with an example, is in `${CLAUDE_PLUGIN_ROOT}/docs/planning.md`; read it if it appears above as a real path; do not search for it (the rules above are enough). `reviewPath` names the plan review file; `/plan-review` writes it (step 5), not you.
4. Draft the contract, one section per task:
   - **Goal** - one sentence.
   - **Scope** - what changes; what explicitly does not.
   - **Files allowed** - paths or areas the implementer may touch.
   - **Done when** - testable acceptance criteria.
   - **Verify** - exact commands and the evidence each must produce.
   - **Risk** - `ordinary` or `high-risk` (using the project's categories) -> which reviewer, and which implementer (`high-risk` -> `implementer-advanced`). Mark `high-risk` when unsure, with a one-line reason.
   - **Depends on** - other tasks.
   - **Stop and ask if** - conditions that need the owner (new approvals, ambiguous requirements, production actions).
   - **Unknowns** - things you could not determine; keep them unknown, do not guess. Each points to its `UNVERIFIED` findings entry (`<findings path>#f4`).
5. **Plan review.** It runs when the arguments include `--review` (drop that flag from the intent) or when the owner accepts the offer in step 6. The review reads a file, so first write the drafted contract to the plan location (Harness section; default `docs/plans/<yyyy-mm-dd>-<slug>.md`), headed `Status: draft, not approved`. Then run `/plan-review` on that file; it launches the read-only `plan-reviewer` and saves the report to `reviewPath`. Fix each must-fix item by editing that same draft, then review again, or have the owner explicitly waive it. No ticket is written until the owner has read the review and approved. A plan with no review skips this step and writes no draft before approval.
6. Show the owner a short summary (tasks, risk levels, open questions, the findings file and its contradictions) and wait for approval or corrections. If the project has a ticket tracker and `dev-harness-board status` exits 0 (its Harness section names one, or `dev-harness-config get tickets` shows a `trackerPath` that exists), also propose the next free ticket ID for each task (read the tracker and `dev-harness-board --json`; keep the project's prefix and numbering). Do not start implementation in this command; the plan draft, the findings file, the research folder and the review file are the only things written before approval. If a review ran, show its verdict and must-fix list here too. For a plan with more than one task and no review yet, make the last line of this summary an offer to run the review (step 5); if the owner accepts, run it and show the summary again with the verdict.
7. After approval, write the contract down. If a draft exists, first apply the owner's step 6 corrections to it, then change its status line to `Status: approved <yyyy-mm-dd>`. Each task links the findings entries it relies on (`<findings path>#f3`, relative to the file that holds the link):
   - **With a ticket tracker (only when `dev-harness-board status` exits 0; otherwise use the next option and leave the tracker alone):** one ticket file per task in the ticket folder, made from the project's `TEMPLATE.md` (Status `planned`; the contract sections go under the template's headings: Scope, Done criteria, Allowed files, Review level, Depends on; the Verify and Stop-and-ask lines go under Scope and Done criteria; the findings links go on the `Plan findings:` line under Scope, added there if the template has none), and a `Planned` row for it in the tracker, linking the file. Write the tickets from the approved draft, which stays as the record. Run `dev-harness-board --check` to confirm the row and file agree. Commit nothing; the owner or coordinator commits before `/start-ticket`, which needs a clean main checkout.
   - **Without one:** write the contract to the project's plan location (Harness section; default `docs/plans/<yyyy-mm-dd>-<slug>.md`); an approved draft already is that file.
