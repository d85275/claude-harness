---
description: Compare the plan/spec and handoff docs against what is actually integrated, and report drift. Read-only.
argument-hint: [optional scope, e.g. a phase or ticket range]
---

Sync check **$ARGUMENTS**.

**Files and shell.** Read files with the Read tool. Run one plain command per Bash call, with absolute paths and `git -C <absolute path>` instead of `cd X && ...` chains. If a command still asks or is denied, stop and say which rule it hit; don't rewrite it to get around the check.

1. Read the project's plan/spec, its handoff/progress doc, and its evidence log (Harness section).
2. Gather facts: `git log --oneline` on the integration branch (match commit messages to ticket IDs), `git worktree list`, `git branch --list 'feature/*'`, and unpushed state (`git status -sb`).
3. Report, in a short table:
   - tickets the docs call done but with no commit on the integration branch (or the reverse);
   - committed-but-not-integrated branches and open worktrees, with their state;
   - handoff "active ticket" / "next step" lines that are stale;
   - owner decisions and deferred items recorded as open;
   - counts: done / in progress / remaining.
4. When `dev-harness-board status` exits 0 (otherwise skip this step and step 5's `--json` use, and read the project's own tracker), run `dev-harness-board --check` and list every line it prints (a clean run: say so).
5. **Release check.** Before a release candidate, list every open ticket (`dev-harness-board --json`; open means not Done): the Planned ones aimed at the next release, and every Owner check. "Aimed at the next release" means a `release:<name>` label in the ticket's `## Labels` section (`labels` in the JSON), or a ticket named in the release section of `docs/STATUS.md`. If nothing marks any ticket, list all Planned ones and say that no release marking exists.
6. **Harness section check.** Read the project's `CLAUDE.md` Harness section. If the project has no `CLAUDE.md` or no Harness section, report that and point to `/ticket-init`; do not offer the line. When the section has no **Files and shell** bullet (`/ticket-init` never rewrites an existing section, so older projects lack it), report that and offer this exact line for the owner to add under `## Harness`. When the bullet is there but tells Claude to search with the Grep tool or the Glob tool (the line before 1.5.0; on macOS, Linux and WSL Claude Code has neither tool), report it as out of date and offer this exact line to replace it:

   ````
   - **Files and shell**: read files with the Read tool and search with `grep` or `find` as one plain Bash command, and edit files with Edit and Write, never through the shell (`python3 - <<EOF`, `cat > file`, `sed -i`). One plain command per Bash call, with absolute paths and `git -C <path>` instead of `cd … &&` chains. Bash stays for builds, tests, git and the board. If a command still asks, stop and say which rule it hit.
   ````

   Never add it yourself.
7. Do not edit anything. Offer the specific doc fixes for the owner to approve.
