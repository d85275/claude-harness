---
description: Launch an implementer agent for one approved ticket in its own worktree, with a short brief.
argument-hint: <ticket-id> [notes for this run]
---

Start ticket **$ARGUMENTS**.

Run the state and board steps below only when `dev-harness-board status` exits 0 (the project has opted in with a `tickets` section in its `harness.json`); otherwise skip them silently and follow the project's own Harness section.

**Files and shell.** Create and edit files with the Edit and Write tools only, never through the shell (`cat > file <<EOF`, `python3 - <<EOF`, `printf >> file`). Run one plain command per Bash call, with absolute paths, `git -C <absolute path>` and `--root <absolute worktree path>` instead of `cd X && ...` chains. A command that reads the current folder (the Harness Verify commands, test runners, builds) takes the tool's folder option (`python3 -m unittest discover -s <abs>/tests`, `make -C <abs>`, `npm --prefix <abs>`, `go -C <abs>`, `./gradlew -p <abs>`, `git -C <abs>`); if it has none, stop and report rather than run it from the wrong tree. Clean with the build tool's clean task, never `rm` with wildcards or variables. If a command still asks or is denied, stop and say which rule it hit; don't rewrite it to get around the check. The agent definitions carry these rules; each implementer brief only points at them.

1. Read the project's Harness section (root `CLAUDE.md`) and its handoff/progress doc. Confirm the ticket exists in the spec or plan, its dependencies are integrated, and no owner decision blocks it. If something blocks it, stop and report.
2. Check the machine: `git status --short` on the main checkout is clean; no stale worktree/branch with this ticket's name; enough free disk (`df -h /`). Note any other ticket currently running.
   Read the ticket's state first (`dev-harness-board --json`, or its tracker row). If it is `Done`, `Blocked` or `Deferred`, stop and ask the owner; continue only if they say so.
3. Read the ticket's **Review level**: `high-risk` -> agent `implementer-advanced`; anything else (or no level) -> `implementer`. A `self-review` ticket may instead be done by you in the worktree (step 4 still applies; same one commit, evidence and test rules); `/review` moves it up if the diff is not that light.
4. You own the worktree: create it (`git worktree add <repo>/.worktrees/<id-lowercase> -b feature/<id-lowercase> <base>`, `<repo>` being the main checkout's absolute path), then in it run `dev-harness-board set-state <ID> "In progress" --root <repo>/.worktrees/<id-lowercase>`. That edits the worktree's tracker row and the ticket's Status line only; main is untouched until close. Leave the edit uncommitted: the implementer's single commit carries it. The board shows the ticket as In progress.
   If set-state, or anything else after `git worktree add`, fails: clean up only what you just created. Run `git -C <repo> worktree remove <repo>/.worktrees/<id-lowercase>` (no `--force`), then `git -C <repo> branch -D feature/<id-lowercase>` only after `git -C <repo> rev-list --count <base>..feature/<id-lowercase>` prints 0. Remove nothing else. If `worktree remove` refuses (uncommitted changes), leave both, report the path and stop. If `git worktree add` itself fails, nothing was created: remove nothing. Report what failed and stop.
5. Launch that agent in the background with a brief containing only:
   - the ticket ID and where its spec/acceptance criteria live;
   - the worktree path and the base commit (`git rev-parse HEAD` on the integration branch);
   - owner decisions that apply to this ticket and are not yet in the docs;
   - if another ticket is running: its worktree, and "use your own build cache and devices; no machine-wide simulator/emulator resets";
   - anything unusual about this run;
   - one line: "The worktree exists; follow the Files and shell rules in your agent definition."
   Everything else (conventions, safety rules, evidence, commit, report format) is already in the agent definition and the project's CLAUDE.md; do not repeat it.
6. Tell the owner in one or two lines which agent started and why, and what happens next.
