## Harness

<!-- claude-harness reads this section. Keep it short and specific to this project. -->

- **Plans / spec**: `<plan or spec path>`. Ticket IDs look like `{{example-id}}`. `/dev-harness:plan` writes its findings file (what the code does today, with file:line proof) next to the plan, or where `planning` in `.claude/harness.json` says.
- **Handoff / progress doc**: `<handoff doc path>` - current state, active ticket, next step (`docs/STATUS.md` if you use it that way).
- **Evidence**: goes in the ticket file ("Evidence at close") with real commands and results.
- **Worktrees**: `.worktrees/<id-lowercase>` on `feature/<id-lowercase>`, from `{{integration-branch}}`. One commit per ticket, cherry-picked onto `{{integration-branch}}`.
- **Commit format**: `<type>(<area>): <id-lowercase> <summary>`.
- **Verify**:
  - focused: `<command for one test class/file>`
  - full (at gates or end of ticket): `<command>`
  - static: `<lint / format / validators>`
- **Build caches and devices**: shared cache `<path>`; parallel tickets use `<path>-<id>`; cleanup at close: `<commands>`.
- **High-risk categories** (use `high-risk-reviewer`): authentication/accounts, payments/entitlements, deletion/migration, security rules/secrets, shared backend contracts, release/signing.
- **Boundaries - stop and ask the owner**: production deploys, shared databases, store consoles, signing keys, anything outward-facing.
- **Files and shell**: read files with the Read tool and search with `grep` or `find` as one plain Bash command, and edit files with Edit and Write, never through the shell (`python3 - <<EOF`, `cat > file`, `sed -i`). One plain command per Bash call, with absolute paths and `git -C <path>` instead of `cd … &&` chains. Bash stays for builds, tests, git and the board. If a command still asks, stop and say which rule it hit.
- **Changing the ticket flow**: changes to the flow itself (states, the start/review/close steps, the board, git hooks, guards) go to the dev-harness plugin as a request to its maintainer, not into this project's own scripts. Do not copy or patch the board or the hooks here.
