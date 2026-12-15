# Agents and models

The plugin's agents, the model each one runs on, and how work is routed to them. The loop they take part in is described in the [README](../README.md#how-it-works).

| Role | Model / effort | Used for |
|---|---|---|
| Coordinator (your main session) | Your choice; Opus recommended | Planning, routing, review decisions, docs upkeep |
| `implementer` | Sonnet / medium | `standard` tickets |
| `implementer-advanced` | Opus / high | Tickets marked high-risk |
| `reviewer` | Sonnet / high | `standard` tickets |
| `plan-reviewer` | Opus / high | A drafted plan with more than one task, before tickets are written |
| `silent-failure-hunter` | Sonnet / high | Error handling, offline, sync and recovery changes |
| `high-risk-reviewer` | Opus / high; Fable if you set `highRiskReviewerModel` to `"fable"` | Identity, payments, deletion, security, shared contracts, releases |

## What each agent does

- **implementer**: one ticket, one worktree, one commit. Reports what it verified, what it did not run, and what was not possible.
- **implementer-advanced**: the same rules for high-risk tickets, with extra care for guards, credentials, git hooks and release.
- **reviewer**: read-only. Does not trust the implementer's report and judges only against the ticket's criteria.
- **high-risk-reviewer**: read-only senior review for identity, payments, deletion, security, shared contracts and release.
- **plan-reviewer**: read-only review of a plan and its findings file, not of a diff. Runs through `/plan-review` (or `/dev-harness:plan --review`), which saves its report to `planning.reviewPath`, since the agent has no Write tool. It runs on Opus because one missed plan defect is copied into every ticket built on it. Checks and report format: [planning.md](planning.md#plan-review).
- **silent-failure-hunter**: read-only second look for swallowed errors, catch-all fallbacks, and "unknown" collapsed into a definite answer.

The four reviewer agents are read-only through the guard, not only through their instructions. Claude Code tells the guard which agent makes a Bash call (`agent_type`, such as `dev-harness:reviewer`). For these four, the guard lets through only git's read forms (`diff`, `log`, `show`, `status`, `stash list`, `worktree list`, `config --get`, ...) and blocks every other git command, blocks shell writes outside the session scratchpad and `TMPDIR`, and asks when it cannot tell or when a writer's output is not one it places (`sort -o`, `mktemp`, `unzip`, ...). Their probes still pass: `git diff`, `log` and `show`, test runs, and `git archive`, `tar -x` and `cp` into the scratchpad. A program that writes files by itself, such as a test run or `python3 -c` code, is not seen. To catch those writes, `/dev-harness:review` records the worktree's `HEAD` and `git status --porcelain` before the reviewers start and compares them after. On a difference it stops and reports to you, and it never resets the worktree itself. The implementers and your main session are not affected. Details: [guards.md](guards.md#bash-read-only-reviewer-agents).

## Files and shell

Every agent and command carries one **Files and shell** paragraph, so ticket work runs without a stream of approval prompts. Files are created and edited with the Edit and Write tools, never through the shell (`cat > file <<EOF`, `python3 - <<EOF`, `printf >> file`). Files are read with the Read tool and searched with `grep` or `find` as one plain Bash command: on macOS, Linux and WSL, Claude Code leaves the Glob and Grep tools out of the default tool set (its tools reference, Glob tool behavior), so the read-only agents list `tools: Read, Bash`. Each Bash call runs one plain command; since a subagent's shell returns to its start folder between calls, paths are absolute (`git -C <absolute path>`, `--root <absolute worktree path>`) instead of `cd X && ...` chains, and a command that reads the current folder (test runners, builds, the Harness Verify commands) takes the tool's folder option (`python3 -m unittest discover -s <abs>/tests`, `make -C <abs>`, `npm --prefix <abs>`); without one the agent stops and reports, since it would otherwise test the main checkout instead of the worktree. Clean-up uses the build tool's clean task, not `rm` with wildcards or variables, and scratch files stay in the scratchpad. A command that still asks or is denied stops the work and is reported with the rule it hit, never rewritten to get around the check. The reviewers have no Write tool: they probe by rerunning tests or with a short `python3 -c`, may run plain commands that write their own output into the scratchpad (test results, `git archive -o`, `tar -x -C`, `cp`), for example to run new tests against the base tree, and list a probe that needs a hand-written file as not verified. Agent definitions are the subagent's system prompt and the project `CLAUDE.md` reaches it by default, so `/start-ticket` and `/dev-harness:review` do not restate the rules in a brief: each brief carries one line pointing at them. `/start-ticket` owns the worktree: it creates it, and if `set-state` or a later step fails it removes only that worktree (no `--force`) and its branch (`git branch -D`, only when the branch has no commits over the base), then reports and stops. The implementer checks the worktree named in its brief exists and is on `feature/<id>` at the base, stops and reports if not, and creates one (absolute path) only when the brief says it does not exist. The project's root `CLAUDE.md` already reaches every agent (a subagent gets every level of the CLAUDE.md hierarchy the main conversation loads), so the agents read only the `CLAUDE.md` of each area they touch. A project's main session gets the same rules from the **Files and shell** bullet of the Harness section in its `CLAUDE.md` (the template writes it; `/sync` offers the line to projects that lack it).

## Why these models

Model names are aliases, never pinned versions, so new releases are picked up. There is no Haiku tier: routine implementation and review run on Sonnet, and Opus is used where a missed bug costs the most. Fable is another Anthropic model, used only as an opt-in for the high-risk reviewer (`highRiskReviewerModel`, see [configuration.md](configuration.md#keys)).

The plugin cannot set your main session's model. Opus is recommended for the coordinator because it makes the judgment calls, and a mistake there passes through every later step.

## Routing and the upgrade rule

`/start-ticket` picks the implementer from the ticket's review level. `/dev-harness:review` picks reviewers from the diff, not from the implementer's report. An implementer that finds its change riskier than planned says so in its report. The coordinator then marks the ticket `high-risk`, so review goes to `high-risk-reviewer`. Whether to redo the work with `implementer-advanced` is the owner's call. `/dev-harness:plan` marks a ticket `high-risk` when it is unsure, with a one-line reason.

A `self-review` ticket (small, low-risk, no high-risk category) may be implemented by the coordinator, and `/dev-harness:review` reviews it itself instead of launching a reviewer. `/dev-harness:review` moves it up if the diff is not that light. Minor reviewer notes do not start a fix loop; `/dev-harness:review` says which the coordinator may fix itself, and the rest go to Follow-ups.

Findings go back to the same implementer, which amends its one commit. After three rounds of "changes required" the coordinator stops and asks the owner.
