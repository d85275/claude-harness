# Status

Goal: release **1.0** of the `dev-harness` plugin with a ticket system and a Jira-like board, then make the repository public. Agents never push; the owner pushes and flips the repo to public.

## Milestones

- **A. Foundations** (tickets CH-01 to CH-13, [tracker](tickets/tracker.md)): one `harness.json` schema, model tiers, push policy and other guard additions.
- **B. Ticket system and board** (tickets CH-14 to CH-22, approved 2026-11-23):
  - `/ticket-init`
  - board script: self-contained HTML, `--check`, standard library only
    - **reads live worktrees too** (owner, 2026-11-23). Without this, a ticket being built shows as Planned until it is merged.
      - **Matching:** a worktree on `feature/<id>` (the Harness section's branch pattern) maps to a known ticket ID; worktrees matching no ticket are ignored.
      - **Shown state:** the more advanced of main's state, In progress (a live worktree exists), and the state in that worktree's own tracker row or ticket file (committed or not).
      - **Caps:** unmerged work shows at most In review. Owner check, Done and Blocked on main are never moved.
      - **Card:** shows the branch the state came from.
      - **`--check`:** compares only main's row with main's file, so a worktree being ahead is not a mismatch.
      - **When git fails:** the board still builds when git is missing or there are no worktrees; prunable and missing worktrees are skipped.
      - **Rebuilds:** post-checkout (runs on `git worktree add`) and post-commit (runs in worktrees), always written into the main checkout's board; a removed worktree drops off at the next rebuild.
      - **Reference:** a private project already built this; borrow the design, copy no code or names.
  - git hooks that chain to existing hooks (Git LFS) and work from worktrees
  - `close-ticket` additions
  - release check in `/sync`
  - read-only parser check against real projects to a temp folder (nothing copied into this repo)
  - acceptance: re-run `/ticket-init` on this repo
  - `/ticket-init` adopts an existing tracker and ticket files without rewriting them (both private projects already have real tickets)
  - migration of existing tickets (owner, 2026-11-23): dry run first (`/ticket-init --check` writes nothing and reports ticket counts against the old board, unknown states, files without rows, rows without files, broken links); differences are mapped through settings (state names, archive and feature folders, ID prefixes, extra columns, old evidence locations), never by rewriting old tickets; the plugin's board must match the old board before switching; the switch is one revertible commit
  - the Harness section template that `/ticket-init` writes says ticket-flow changes go to the dev-harness plugin as a request, not into the project's own scripts
  - after the 1.0 plugin update, each project switches over in a ticket run by its own coordinator: run `/ticket-init`; a project with its own board script and board hooks removes them and keeps its extra columns through settings (owner, 2026-11-23)
- **C. Ready to publish** (tickets CH-23 to CH-28, planned 2026-11-23; CH-23 is the title-column setting from CH-21):
  - **README rewrite** (owner request 2026-11-22; rewritten in CH-25: [`README.md`](../README.md)), so a newcomer understands what the plugin does:
    - an opening paragraph on the problem it solves and who it is for
    - a picture of the plan -> implement -> review -> integrate loop
    - a short worked example of one ticket going through it
    - what the guards stop
    - install and a 5-minute quickstart
    - rule-by-rule guard detail and the full `harness.json` reference move out to `docs/guards.md` and `docs/configuration.md`, linked from the README (owner, 2026-11-23: the current README is hard to read)
    - review includes a first-time-reader pass, not only accuracy
  - **Board example** in the README, built from the sample project:
    - light and dark screenshots plus one issue-view screenshot
    - the generated sample board committed as `docs/examples/board.html`, so people can open a working board (and later via GitHub Pages)
    - the command to regenerate them
  - sample project of made-up tickets (about 15, covering every column, a twin pair, a high-risk ticket, an owner check, a blocked one and one deliberate mismatch)
  - GitHub Actions running the tests
  - CHANGELOG, CONTRIBUTING, 5-minute quickstart, limits
  - pre-publish privacy sweep of the whole history
  - tag `v1.0.0`

## Next

CH-01 is done (c2efe7d). CH-02 is done (ef867a1). CH-03 is done (b999c7d). CH-08 is done (99aedc3). Tickets run one at a time (owner, 2026-11-22), except that CH-06 may run alongside one other ticket (owner, 2026-11-22). CH-04 is done (19319cb). CH-06 is done (2b18eb4). CH-05 is done (a7497ff). CH-07 is done (3a6ca12). CH-10 is done (7a42cf4). CH-11 is done (000f1ee). CH-12 is done (a2f0c10). CH-13 is done (9283d96). CH-09 is parked (Deferred) after three high-risk rounds; its work stays on `feature/ch-09` for after 1.0. CH-14 is done (c81dfa2). CH-15 is done (ff13924). CH-16 is done (62712f1). CH-17 is done (70fd1f6). CH-22 is done (5d4211b). CH-18 is done (613f82e). CH-19 is parked (Deferred) after two rounds and a targeted recheck; its work stays on `feature/ch-19`, so existing projects cannot switch over in 1.0 unless it is resumed. CH-20 is done (ce55063). CH-21 is done (aa306f5), board part only. Milestone B is complete except CH-19 (parked). No hooks installed in this repo for now (owner, 2026-11-23). CH-23 is done (b427170). CH-24 is done (2788679). CH-25 is done (39f9973). CH-26 is done (2085ff4; first GitHub run after the owner's push). CH-27 is done (031ee09). CH-28 is done (2e69f1d). Milestone C is complete. CH-29 is done (50a3eed): plugin ticket commands leave projects that have not switched over alone. CH-30 is done (4a187b3): shorter README. **1.0.0 released**: tagged `v1.0.0` on 2026-11-24; the plugin was reinstalled at 1.0.0 and both existing projects report "not switched over". Remaining owner step: make the repository public. CH-19 is done (399c170) for 1.1.0: `/ticket-init` adopts an existing project after the owner confirms the full ticket list; checked on copies of both private projects. **1.1.0 released** (tagged `v1.1.0`); project B switched over (owner, 2026-11-24). CH-31 (bf71a6c), CH-33 (658564b) and CH-32 (33eaeb9) are done for 1.1.1: fewer approval prompts and a collapsed Done column. **1.1.1 released** (tagged `v1.1.1` on 2026-11-26, after a test-only CI fix, 720f635). CH-34 (598d883) and CH-35 (03d23bf) are done for 1.2.0: `/plan` writes a findings file with file:line proof, `planning.*` settings, and an optional read-only plan review (`/plan-review`, `plan-reviewer` on Opus, owner 2026-11-29). **1.2.0 released** (tagged `v1.2.0` on 2026-11-29). CH-36 (3879cd0) and CH-37 (d80fe61) are done for 1.2.1: the Files and shell rules in the Harness section, and searches for push text no longer ask. **1.2.1 released** (tagged `v1.2.1` on 2026-12-01). Audit (2026-12-07) and follow-ups, done for 1.3.0: CH-38 to CH-50 (CH-49 rescoped to plain vs dev-harness; FreeHand deferred, no key). **1.3.0 released** (tagged `v1.3.0` on 2026-12-09 at 9facd84, after a test-only CI fix for case-sensitive Linux; CI green on ubuntu and macos, Python 3.9 and 3.13). Owner steps: `/plugin update dev-harness` (installed was 1.1.1); neither project uses the board's git hooks, so no `install-hooks` is needed. Both projects are on the ticket system (checked 2026-12-09: each `harness.json` has a `tickets` section); `/sync` in each offers the Files and shell line their Harness sections lack. Review of 2026-12-14 (handbook + Claude Code docs): CH-51 done; CH-52 done (36b2c2f: reviewers read-only by the guard; 3 high-risk rounds, last fix verified by the coordinator, owner 2026-12-15); CH-53 done (820f965: Grep tool guard; a glob overrides .gitignore, so broad globs ask, owner 2026-12-15); CH-54 done (dd45d78: `/ticket-init` only when typed). CI on 2e43488 failed once on macOS / Python 3.9: the `git -a` × 9000 cost case took 1.18 s CPU against a 1 s limit. It is not a regression (0.78 s locally at both 1.3.0 and 2e43488); a test-only headroom fix followed (28bef05). CI green on b1c50bf after a GitHub runner re-run. **1.4.0 released** (tagged `v1.4.0` at 8618fe1 on 2026-12-15). Owner steps: `/plugin update dev-harness`, then a live check that a reviewer agent's `git add -n .` blocks (CH-52 was never seen in a real session). The Fable review (2026-12-15) was checked against handbook Lesson 7 and the current docs. Owner decisions 2026-12-15:
- a recursive `grep` showing `.env` is handled with docs and a sandbox tip, not a guard;
- use the full names `/dev-harness:plan` and `/dev-harness:review`;
- trim the Harness template, and keep the mobile checks in the agents until a fair test;
- 1.4.0 ships now.

CH-55 to CH-63 are done for 1.5.0. CH-59 results: keep the implementer's Files and shell paragraph (5/5 zero-denial sessions with it, 0/5 without); the silent-failure-hunter pilot caught none of 3 known bugs, so no full test 2, and the hunter stays (owner, 2026-12-18). CI runs Ubuntu 3.9 and 3.13 plus one `macos-15-intel` 3.9 job (CH-60, CH-61, CH-63). **1.5.0 released** (tagged `v1.5.0` at 7517772 on 2026-12-19). CH-64 (1ef8c32) is done for 1.5.1: `/sync` also flags a Files and shell line from before 1.5.0, which the 1.5.0 notes promised. **1.5.1** bumped (2026-12-19). CI on 1827df6 failed one CPU-time case on macOS Intel (3.09 s against 3 s); CH-65 (ffab23f, test-only) scales the remaining CPU-time limits. The owner pushes and tags `v1.5.1` at the CH-65 close once CI is green. Owner steps: `/plugin update dev-harness`, then `/sync` in each project. Owner decisions 2026-12-14: `/close-ticket` stays model-invocable; keep the `.worktrees/<id>` convention rather than Claude Code's `isolation: worktree` (option for later); move `commands/` to `skills/` only when a command is next rewritten. Then: CH-09 (feature-branch pushes).

## Owner decisions

- 2026-11-22: commit history keeps the owner's current email; no rewrite before publishing.
- 2026-11-22: when several `harness.json` files apply, they merge and are never weaker (CH-01).
- 2026-11-22: `pushPolicy: "allow"` stays; the guard also asks before shell commands that write protected configs (CH-03). Stricter push detection kept.
- 2026-11-22: device presets switch on automatically in repos with an Xcode project or `gradlew` (CH-06).
- 2026-11-22: deploy commands always ask, whatever `pushPolicy` says (CH-03).
- 2026-11-23: once a project has switched to the plugin's ticket system, ticket-flow changes (states, start/review/close steps, board, git hooks, guards) go through this plugin; projects keep only their settings.
- 2026-11-23: CH-10 (heredoc text is data) runs before CH-09.
- 2026-11-23: guard tickets (CH-12, CH-09) may write any file in their own worktree with the file tools, because their code and tests contain push commands and credential paths as text; a blocked or denied shell command still stops the ticket. CH-11's implementer redid two blocked edits with the file tools before this was allowed; accepted once the review confirmed the diff.
- 2026-11-23: a guard crash on a credential-like call asks instead of allowing (CH-07).
- 2026-11-24: 1.0.0 ships without adoption; adopting existing trackers (CH-19) is the 1.1.0 feature, redesigned so the switch shows every ticket per column and waits for the owner's confirmation instead of trying to prove nothing was missed.
- 2026-11-23: the git history is accepted as is for publishing (CH-28 scan: no private project names, paths or secrets; only the owner's username in one scratchpad path and anonymous counts); the current tree is cleaned.
- 2026-11-23: a Done or archived tracker row without a ticket file is normal history, not a board problem (CH-24).
- 2026-11-23: the board's git hooks live in an untracked folder inside the git common dir (`<common-dir>/dev-harness/hooks`), not a tracked `.githooks/`; each clone opts in with `install-hooks` (CH-17 review: a tracked folder vanished on older branches, skipping Git LFS's pre-push, and let any checked-out branch change hook code).
- 2026-11-23: the guard asks before `install-hooks`/`uninstall-hooks` and edits to the hooks folder (CH-22, before 1.0).
- 2026-11-23: new `pushPolicy: "feature-branches"`: agents (main session and subagents) may push feature branches without a prompt, never `main`/`master`; anything the guard can't prove asks (CH-09). Replaces the CH-07 subagent-push item.
- 2026-11-26: reviewer agents stay read-only (no Write tool); they probe by rerunning tests or with a one-line `python3 -c` (CH-33).

## Updating the installed plugin (later, after Milestone A)

Repos that use the plugin run the installed copy (0.2.0 from GitHub) until the owner updates it, so work here does not affect them before then.

1. Let each repo's coordinator finish and close its current ticket; start no new one.
2. With no implementer or reviewer running anywhere, the owner pushes `main` and runs `/plugin update dev-harness`.
3. Restart every Claude Code session in those repos (and this one).
4. Check in one session: `dev-harness-config get pushPolicy` prints `ask`; asking Claude to run `git push` brings a permission prompt.
5. Resume tickets.
