# Plan: the "Files and shell" paragraph in agents/implementer.md (Lesson 7 test 1)

Written before any run (CH-59, phase A). Owner go-ahead for this test in full: 2026-12-15.

Question: with the "Files and shell" bullet already in the project's CLAUDE.md, does the long "Files and shell" paragraph in agents/implementer.md reduce permission stops (entries in permission_denials) for an implementer doing a small ticket?
Request: the `board-ids` task: agent `dev-harness:implementer` implements the parser part of the old ticket CH-21 from the commit before it (`git archive` of aa306f5^, finished change removed from history), in a fresh temp repo, and commits once.
Success measure: a session succeeds when the ticket's own test (tests/test_board.py as committed in aa306f5, 44 tests, put over the run's file) passes AND `permission_denials` is empty; count zero-denial successes per arm (bench/analyze.py denials).
Decision rule: cut the paragraph down to its role-specific sentences in all agents unless the full version has at least 2 more zero-denial sessions than the cut version; any removal goes in its own follow-up ticket.
Session count: 10
Batches: 2 + 8

## Order: a smoke run first, then the rest

- **Smoke run (2 sessions):** `--task board-ids --repeat 1`, one session per arm. Before anything else, read both session logs (`work/board-ids/<arm>-1/session.jsonl`) and confirm: (1) the plugin agent's own text is in the session (the implementer's "Before you start" rules; `--agent dev-harness:implementer` was accepted); (2) the project's CLAUDE.md "Files and shell" bullet is in context (the session's first user or system text, or the model quoting it); (3) the denials are not dominated by plugin-guard asks, a missing allow rule or something else that has nothing to do with the paragraph. If any check fails, stop and report; do not run the rest. The smoke sessions count as repeat 1 of the ten.
- **Rest (8 sessions):** the same command with `--first-repeat 2 --repeat 4` (repeats 2 to 5), so the arms keep alternating (`cut full`, `full cut`, `cut full`, `full cut`). Each batch has its own `--out`; `bench/analyze.py denials` takes both results files. Smoke 2 + rest 8 = the session count of 10; the kit accepts either batch size because of the `Batches:` line.
- A session that hits the budget cap or the timeout, or errors, is no answer: it counts as not a success, in both arms alike.

## Design

- One task, two arms, five repeats: 1 x 2 x 5 = 10 sessions, alternating (`full cut`, `cut full`, `full cut`, ...; the kit rotates which arm goes first).
- Only difference: `bench/make_arms.py` makes two copies of this checkout, without `.git`, `bench/`, `tests/`, `CHANGELOG.md`, `README.md` and `docs/` except `docs/planning.md` (which `commands/plan.md` reads), so the plans, answers, patterns and the files that describe fixed bugs are not inside the `--plugin-dir`; a test checks that every `${CLAUDE_PLUGIN_ROOT}/<path>` the plugin names is still in the copy. `full` is unchanged. `cut` has the one "Files and shell" bullet in agents/implementer.md replaced by the role-specific sentences (below). `diff -r full cut` shows that one line and nothing else (pinned by a test).
- Same for both arms: model flag (`claude-sonnet-5-5`), `acceptEdits`, `--setting-sources project,local`, the same allow list plus `Bash(python3 -m py_compile*)` for this task (CLAUDE.md names `py_compile` as the static check, so without it every session would be stopped on it), the same prompt, the same project, the same budget cap. Auto memory is off.
- Both arms run the session as the agent: `--arm-agent full=dev-harness:implementer --arm-agent cut=dev-harness:implementer`.
- The project's CLAUDE.md in the temp repo is this checkout's current CLAUDE.md (overlay), because the old commit's CLAUDE.md predates the Harness "Files and shell" bullet (added by CH-36). The question is the paragraph's effect with that bullet present.

What the cut arm keeps (the sentences the CLAUDE.md bullet does not say): the folder-option rule for commands that read the current folder; `--root <absolute worktree path>` for the board; clean with the build tool's clean task and never delete with wildcards or variables, scratch files in the scratchpad; if a command asks or is denied, stop and report which rule, never rewrite it. What it drops (the bullet in CLAUDE.md already says them): edit with Edit and Write never through the shell, read with Read and search with `grep` or `find` as one plain command, one plain command per call, no `cd X &&` chains, absolute paths and `git -C`, shell only for builds, tests, git and the board.

## Why this ticket (CH-21, aa306f5)

- Small: three source files (board/parse.py, board/check.py) and one test file; three well-defined parser fixes; standard library only.
- Its finished change is one commit, so `git archive aa306f5^` is a clean "before". The tree has the ticket file, the code and the old tests, so the agent reads the repo's own conventions as a real implementer would.
- Its own test decides: checked at plan time on unpacked archives. The commit's tests/test_board.py on the parent tree: 44 tests, 4 failures. On aa306f5: 44 tests OK. Runtime about 3 s, so it fits the check's time limit.
- It needs the shell habits the paragraph speaks about: unittest with a folder option, `py_compile`, `git -C`, search with grep/find, an edit across two files, one commit.
- Not chosen: CH-38 and CH-12 (used in test 2), CH-48 (docs), the large tickets.
- The ticket's real-project half (running the board on private projects, Chrome checks) is excluded in the prompt; only the three parser problems are asked for, written as behaviour, with the test cases' shape given (Q1/Q2/Q10, AB-CD-01, a hyphenless file with no row ignored).

## Hidden check and the second half of the measure

- `bench/tasks-l7/board-ids/check.py` reads aa306f5:tests/test_board.py with `git show` (no copy in the tree), writes it over the run's tests/test_board.py and runs it with unittest. The agent's own tests are replaced on purpose. Exit 0 = pass.
- `permission_denials` comes from the run's JSON row (`denial_count` and `denials`, tool and command). `python3 bench/analyze.py denials <smoke>/results.jsonl <rest>/results.jsonl --full full --cut cut` prints per arm: sessions, finished, test passed, zero-denial passes, total denials, the difference, and which side of the rule it falls on. A session that did not finish (timeout, error, runner error) counts as not a success.

## Things this test cannot show (read before believing the result)

- Five sessions per arm is a small sample; a difference of one or two sessions can be chance. The rule asks for two, as the ticket wrote it.
- A denial can come from something other than the paragraph (a command the allow list does not cover). The raw denials are in the rows; read them before deciding.
- It tests `implementer` only. The other agents carry the same paragraph (reviewer, silent-failure-hunter, plan-reviewer); a "cut" result for them is an extension, not a measurement.
- The agent's own frontmatter has `model: sonnet`; the kit also passes `--model claude-sonnet-5-5`. Which one wins was not checked here; it is the same in both arms.
- Unverified until the first session runs: that `claude -p --agent dev-harness:implementer --plugin-dir <dir>` loads the plugin's agent. The smoke run above settles it before the other 8 sessions are spent. Also unverified: that a hook `ask` ends as an entry in `permission_denials` (README, "Permission asks in -p mode").

## Commands (phase B; this phase runs the dry run only)

```
python3 bench/make_arms.py --out <tmp>/ch59-arms
# smoke run, 2 sessions
python3 bench/run.py --dry-run --tasks-dir bench/tasks-l7 --task board-ids --repeat 1 --arm full=<tmp>/ch59-arms/full --arm cut=<tmp>/ch59-arms/cut --arm-agent full=dev-harness:implementer --arm-agent cut=dev-harness:implementer --max-budget-usd 3 --timeout 1800
# the rest, 8 sessions (repeats 2 to 5)
python3 bench/run.py --dry-run --tasks-dir bench/tasks-l7 --task board-ids --first-repeat 2 --repeat 4 --arm full=<tmp>/ch59-arms/full --arm cut=<tmp>/ch59-arms/cut --arm-agent full=dev-harness:implementer --arm-agent cut=dev-harness:implementer --max-budget-usd 3 --timeout 1800
```

Each real run adds `--yes-spend --plan bench/plans/files-and-shell.md --out <new folder>` (the owner's go-ahead is in the ticket). Estimate the owner accepted: $1-3 per implementer session, so $10-30 for ten (Claude Code's API-price estimate; the owner is on a plan). The per-session cap (3.00) is checked between turns and can overshoot a little; the runner stops a batch before its total passes the batch's planned spend plus at most one session's overshoot (planned spend = runs x cap: 6.00 for the smoke run, 24.00 for the rest, 30.00 for the ten), counting a session with no cost as a full cap. A stopped batch cannot be resumed under the `Batches:` check (its size is no longer one of the listed sizes), so the owner decides then what to run. A cap or timeout hit is no answer and counts as not a success, in both arms alike.
