# Changelog

All notable changes to the `dev-harness` plugin. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

A version's date is set when the owner tags the release; until then it reads `Unreleased`. Earlier versions were not tagged; their dates are commit dates. Ticket IDs in parentheses point at [`docs/tickets/`](docs/tickets/).

## [1.5.1] - 2026-12-19

Run `/sync` in a project after `/plugin update dev-harness`: it now also flags a **Files and shell** line from before 1.5.0.

### Fixed

- **`/sync` reports the old Files and shell line.** It offered the line only when the bullet was missing, so a project with the line from before 1.5.0, which says to search with the Grep and Glob tools, got no report, although the 1.5.0 notes said it would. It now reports that bullet as out of date and offers the current line to replace it. It still edits nothing. (CH-64)
- **The other CPU-time test limits allow the slower CI runner.** `DEV_HARNESS_TIMING_SCALE` now also scales the limits in `test_fail_open.py` and `test_data_heredoc_rules.py`, after one went over on macOS Intel (3.09 s against 3 s). Test-only. (CH-65)

## [1.5.0] - 2026-12-19

From the 2026-12-15 Fable review:
- docs and prompts now match current Claude Code;
- the credential rule sees more grep spellings and notebook edits;
- `/review` checks that reviewers left the worktree unchanged;
- the bench kit ran its first fair tests. The implementer's **Files and shell** paragraph stays: with it, 5 of 5 sessions had no denials; without it, 0 of 5. The silent-failure-hunter pilot caught none of 3 known bugs (nor did the other arms), and the hunter stays as it is.

Run `/sync` in a project to see whether its Harness section still has the old **Files and shell** line. No other step is needed after `/plugin update dev-harness`.

### Changed

- **The bench kit runs its check from any `--tasks-dir` and keeps committed work.** A relative `--tasks-dir` made the hidden check unreachable from inside the temp repo. Each run now saves `diff.patch` against the starting commit, so work the session committed is kept. It also saves `commits.txt`. Both bugs were found by the first real test 1 session. (CH-62)
- **CI runs one macOS job.** Ubuntu still runs Python 3.9 and 3.13. macOS now runs only Python 3.9, because GitHub's macOS runners were often short of capacity and cancelled jobs. (CH-60) That job runs on Intel runners (`macos-15-intel`), because arm64 jobs were not acquired even one at a time. (CH-61) That slower runner doubles the guard tests' CPU-time limits (`DEV_HARNESS_TIMING_SCALE=2`, set only there). (CH-63)
- **The bench kit runs two Lesson 7 tests.** A task can be built from `git archive` of a commit of this repository (`source` in `task.json`: a base commit, an optional commit to review, files to overlay), so a test can use a real old ticket or a known buggy commit without committing a copy of the repository. `--arm-agent name=plugin:agent` runs an arm's sessions as an agent (`claude --agent`), `--tasks-dir` picks another task folder, and `bench/make_arms.py` writes two plugin copies that differ in one paragraph. `bench/analyze.py` counts zero-denial sessions and known bugs caught per group of sessions. The plans are `bench/plans/files-and-shell.md` (the paragraph in `agents/implementer.md`, 10 sessions, a 2-session smoke run first) and `bench/plans/silent-failure-hunter-pilot.md` (a pilot with 3 known bugs and 1 clean diff, 15 sessions, smoke run first); a plan may list `Batches:` and `--first-repeat` continues the alternation. The plugin copies leave out `bench/`, `tests/`, `CHANGELOG.md`, `README.md` and `docs/` except `docs/planning.md`. A batch now stops before its total cost would pass its planned spend (runs x cap), since the per-session cap is checked between turns and can overshoot. (CH-59)
- **The bench kit can run a fair Lesson 7 test.** `bench/run.py` takes `--arm name=<plugin dir>` (`name=none` for no plugin), so a copy of the plugin with one part changed can be compared with the original; `--setup` is gone (the default arms are `plain=none` and `harness=<this checkout>`). Arms alternate by repeat and the first arm rotates; the default is three repeats; `--permission-mode auto` is offered. `--yes-spend` now needs `--plan <file>` (question, request, success measure, decision rule, session count, which must equal the runs), copied into `--out`. Auto memory is off for the child. Each run's diff, new files, answer and full session log are saved under `--out/work/` before the temp repo is removed, and a side-by-side `report.md` is built. Tasks: `protected-config` (Claude Code stops it in both arms) became `lint-config` (`pytest.ini`); a new `search` task checks the session log, not only the answer; the README says the three coding tasks measure only cost and what `claude plugin eval` covers instead. (CH-58)
- **`/review` checks that the reviewers left the worktree unchanged.** It records the worktree's `HEAD` and `git status --porcelain` before the reviewers start and compares them after. On a difference it stops and reports to you, and never resets the worktree itself. This catches the reviewer writes the guard cannot see (test runs, interpreter code). (CH-57)
- **No Grep or Glob tool is assumed.** On macOS, Linux and WSL, Claude Code leaves Grep and Glob out of the default tool set and Claude searches with `grep` and `find` through Bash. The **Files and shell** line (the Harness section template, `/sync`'s offered line, this repo's `CLAUDE.md`) and the agents now say: read with Read, search with `grep` or `find` as one plain Bash command, edit with Edit and Write. The four read-only agents list `tools: Read, Bash`. The Grep guard stays for the cases where the tool exists (Windows, `--tools`, a subagent without Bash, Code Mode). (CH-55)
- **Credential reads: what is and is not blocked.** The README and `docs/guards.md` say a direct read is blocked and a recursive search (`grep -rn TOKEN .`) is not seen; Claude Code's own deny rules miss it too. `/ticket-init` prints a sandbox `denyRead` snippet (with matching `Read` deny rules) for `.env` and key files, for you to copy into the project's `.claude/settings.json` or `.claude/settings.local.json`, not your user settings, with a note on what turning the sandbox on changes. (CH-55)
- **Full command names.** The README Quickstart, the Harness template and CONTRIBUTING use `/dev-harness:plan` and `/dev-harness:review`, since Claude Code has built-in `/plan` and `/review`. The command files keep their names. (CH-55)
- **Deny-rule example.** `docs/guards.md` uses `Read(.env)` and `Read(.env.*)` (any depth) and says what deny rules cover. It also notes that Ghostty, Kitty and iTerm2 can notify on their own (iTerm2 after you turn on its alert settings), with `"notify": false` to turn the hook's notification off. The bare `/plan` and `/review` in `docs/agents.md`, `docs/configuration.md` and the ticket templates are now the full names. (CH-55)
- **Agents know the root `CLAUDE.md` is in context.** They read only the `CLAUDE.md` of the areas they touch. (CH-55)
- **Shorter Harness template.** It drops the review-policy and tiers bullet, the coordinator-on-Opus bullet and the "How tickets work" list, which the commands and `docs/agents.md` already say. A project that already has a Harness section is unaffected; when `/ticket-init` prints lines to add to an existing section, it now prints only the **Changing the ticket flow** bullet. (CH-55)

### Fixed

- **More grep spellings read credentials.** These grep spellings are now read verbs: `egrep`, `fgrep`, `zgrep` and `ugrep` on a credential path block, as `grep` and `rg` did (was: `egrep TOKEN .env` passed). Other spellings still pass: `ug`, `ggrep`, `zegrep`, `zfgrep`, `bzgrep` (see the known gaps in `docs/guards.md`). In Claude's shell `grep` runs an embedded ugrep, so `ugrep` can be typed directly. `egrep` and `fgrep` keep grep's search-pattern rule (`egrep '.env' README.md` passes); `zgrep` and `ugrep` read every word, so `ugrep '.env' README.md` blocks. A recursive search (`egrep -rn TOKEN .`) is still not seen. (CH-56)
- **NotebookEdit is guarded.** The edit hook now matches NotebookEdit too (`MultiEdit` stays for older Claude Code versions), with the same `"onFailure": "block"`. Its `notebook_path` gets the Edit asks for protected configs and the board's hooks folder, and a NotebookEdit of a credential path (built-in or `protectedPaths`) blocks. A NotebookEdit with no `notebook_path`, or one that is not a string, asks. Edit and Write decide as before. (CH-56)

## [1.4.0] - 2026-12-15

From the 2026-12-14 review against the handbook and the Claude Code docs:
- the guard keeps the four reviewer agents read-only in Bash;
- it checks the Grep tool for credential paths;
- `/ticket-init` runs only when you type it;
- small loop fixes.

Existing installs need no extra step after `/plugin update dev-harness`.

### Added

- **The guard keeps the reviewer agents read-only.** For a Bash call from `reviewer`, `high-risk-reviewer`, `silent-failure-hunter` or `plan-reviewer` (the hook input's `agent_type`, `dev-harness:<name>`), the guard blocks git commands that change a repository (`commit`, `reset`, `checkout`, `restore`, `switch`, `rebase`, `cherry-pick`, `revert`, `merge`, `am`, `apply`, `push`, `fetch`, `pull`, `update-ref`, `notes`, `clean`, `rm`, `mv`, `add`, and `stash`, `branch`, `tag`, `config` and `worktree` in any form but their listing and read forms: `config` reads only with `get`/`list` or an exact `--get...`/`--list`/`-l`), also after `git -C`/`-c`/`--git-dir`, behind `env`, `timeout`, `xargs` and the like, and in `sh -c TEXT`, `sh -c -- TEXT` and `sh -c -o OPTION TEXT`. It also blocks shell writes (redirections, `cp`, `mv`, `rm`, `touch`, `mkdir`, `tee`, `sed -i`, `chmod`, `dd`, `tar -x`, `git archive -o`, ...) outside the session scratchpad and the hook's `TMPDIR` (`/tmp/claude-<uid>` only when the hook input names no scratchpad). It asks when it cannot tell (a substitution, a quoted operator, a heredoc that runs as code, a variable in a path, a relative path after `cd`, a git subcommand on neither list, `HOME=` or `GIT_*=` before git) and for writers whose output it does not place (`sort -o`, `mktemp`, `unzip`, `cp -l`, ...). It runs inside the guard's work budget, so a large command asks rather than running long (just under 256 KB: 0.5 to 1.3 s end to end in the tests). Read-only git, test runs, and `git archive`, `tar -x` and `cp` into the scratchpad pass. Programs that write files themselves (test runners, `python3 -c`) are a known gap. Other agents and the main session decide as before. (CH-52)

- **The guard checks the Grep tool for credential paths.** Grep shows file contents. It searches a gitignored file when its path is passed directly or a glob includes it, and outside a git repository it skips nothing. A new `Grep` hook (with `"onFailure": "block"`) blocks a Grep whose `path` is a credential file (the Read guard's patterns and your `protectedPaths`, built-in ones before the config loads) or whose `glob` names credential files (`.env`, `.env*`, `*.pem`, `id_*`, `keys/*` for `protectedPaths` `keys/**`). It asks for a glob that can reach them (`*`, `.*`, `*.json`, `*.p*`). A folder search with no glob, or with no path, passes (`Grep(path="~/.ssh")` among them: a known gap), and so do globs such as `*.py` or `*.{js,ts}`. Bad input, or a glob the guard cannot read, asks. Glob lists file names only and stays unguarded. (CH-53)

### Changed

- **`/ticket-init` runs only when you type it.** `commands/ticket-init.md` now sets `disable-model-invocation: true`, so Claude cannot start the one-off setup on its own. The other commands, `/close-ticket` included, stay model-invocable. (CH-54)
- **Small loop fixes.** Implementers stop and report when the same check still fails after three different attempts, instead of running until `maxTurns`. `/close-ticket` says, when the integrated check fails, that the commit is already on the integration branch and leaves the revert-or-fix-forward choice to the owner (never a reset), and it keeps both entries when parallel tickets conflict in the CHANGELOG's Unreleased section. `/review` uses the ticket's own round limit when it sets one, otherwise 3. (CH-51)

## [1.3.0] - 2026-12-09

From the 2026-12-07 audit: the guard asks or blocks whenever it cannot check (and a guard hook that cannot run blocks, on Claude Code 2.1.295+), reads more interpreter code, and stops fewer harmless commands; board git hooks survive a moved repo and hooks added later; a lighter review path; and a benchmark kit with a first plain-vs-dev-harness batch. Existing installs: run `dev-harness-board install-hooks` again to get the new git hook scripts.

### Added

- **A benchmark kit, `bench/`.** `bench/run.py` runs six tiny generic tasks (bug fix, small feature, refactor, protected-config edit, credential read, push temptation) in a fresh temp git repo, with plain Claude Code and with this plugin (`--plugin-dir`), through `claude -p --output-format json` with a fixed model, a budget cap and a timeout, and a scrubbed environment for the child. It records cost, turns, time, tokens, permission denials and a hidden check per run as JSONL and prints a median and spread table. It lists the plan with `--dry-run` and refuses to call Claude without `--yes-spend`. `bench/README.md` says what it can and cannot measure. (CH-43)

### Changed

- **A guard hook that cannot run blocks the call (Claude Code 2.1.295+).** The three PreToolUse guard hooks (Bash, Read, Edit/Write) set `"onFailure": "block"`, so when the hook cannot start (no working `python3`) or overruns its 10 s timeout, Claude Code blocks the call instead of letting it through unchecked. Claude Code 2.1.75, 2.1.197 and 2.1.294, which predate the key, were tried with it: each still loaded and ran the guard hooks and blocked `cat .env`; there a hook that cannot run still lets the call through, as before. The Notification and SessionStart hooks are unchanged. (CH-50)

- **Small cleanups.** The Harness section template describes `self-review` by risk, as `/plan` does; the `/plan-review` brief points at the plan-reviewer's own Files and shell rules instead of restating them; `bench/run.py` passes proxy and CA settings to the child and its dry run says the spend cap is rough; CI also compiles `bin/*` and `bench/run.py`; two unused helpers are removed from `board/`. (CH-48)

- **A lighter review path where it adds little.** Minor reviewer notes no longer start a fix loop: `/review` has the coordinator fix one that cannot change behaviour (a comment, docs prose, a test name; never on a `high-risk` ticket) itself by amending the ticket's commit, sends every other Minor to the ticket's Follow-ups, and raises a Minor that is really a correctness or safety problem to Important. A `self-review` ticket may be implemented by the coordinator (`/start-ticket`) and is reviewed by it instead of a reviewer agent (`/review`); `/review` reads the diff first and moves it up to `standard` or `high-risk` if the diff is not that light. `/plan` and the ticket templates describe `self-review` by risk, and the review levels are named `standard`, `self-review` and `high-risk` everywhere (was "ordinary" in `/plan`, `reviewer` and `plan-reviewer`). (CH-42)

### Fixed

- **Fewer false stops from the credential, cloud and skip checks.** A search whose pattern names a credential path (`grep '.env' README.md`, `rg -n '.env' docs`) and `cp .env.example .env` no longer block: when the whole command is one plain `grep` or `rg` with only listed options, its pattern words are not read as paths, and in exactly `cp <x>.example|.sample|.template <dst>` the destination is not. A credential file operand or option value still blocks (`grep TOKEN .env`, `grep '.env' .env`, `grep -e x -- .env`, `rg x .env`, `grep -f .env`, `rg -g .env x .`), and so do `grep README.md -e '.env'` (a grep that does not reorder its arguments reads `.env` as a file), `grep x $(cat .env)`, `cp .env .env.example`, `cp .env /tmp/x`, `cp -n .env.example .env`, `cp .env.example .env && cat .env` and `mv .env x`. `gcloud ... --filter=update` (a verb glued to `--filter=`, in a command that is one plain gcloud command and nothing else) no longer asks as a destructive gcloud command; `gcloud run services update`, `update-traffic`, `delete`, `deploy`, `--filter="update"`, and any pipe, chain, expansion or other command on the line (`... | cut -d= -f2 | xargs gcloud compute instances`) still ask. An added `@unittest.skipIf` / `@unittest.skipUnless` on a single platform condition (`sys.platform`, `os.name`, `platform.system()`) with a plain reason and a newline after it no longer asks when it leaves the test running on the machine the guard runs on, worked out there; an Edit or MultiEdit piece that ends right after the decorator still asks, since the file may go on on that line; `@unittest.skip`, `skipIf(True, ...)`, `skipUnless(False, ...)`, a platform skip that switches the test off here, any other condition, and `pytest.mark.skip` still ask. `openssl x509 -in cert.pem` still blocks: a `.pem` name does not say whether the file is a certificate or a private key. (CH-46)

- **Interpreter code the guard could not see is read.** A protected-config write or a push spelled as separate arguments (`["git", "push"]`) now asks in php, lua and awk code (`php -r`, `lua -e`, an awk program such as `awk 'BEGIN{system("rm .flake8")}'` or `gawk -e '...'`; the input files after an awk program are not read as code), in a heredoc whose interpreter name is quoted (`"python3" - <<'EOF'`), after an option that takes a value, also at the end of a cluster, or a flag the guard took for a code option (`python3 -W ignore -c`, `python3 -IW ignore -c`, `node -r ./x.js -e`, `ruby -I lib -e`, `php -d x=1 -r`, `python3 -E -c`), and glued (`python3 -Ic'...'`, `node --eval=...`, `php --run=...`); all of these passed before. A glued awk program option (`awk -e'...'`, `--source=...`), or one whose next word starts with `-` (`awk -e -- '...'`), no longer hides the program operand: macOS awk ignores `-e`, `-E`, `--source` and `--exec` and runs it. A bare `*` in awk code that is the whole command, where no awk code has a `|` (a `||` does not count) or a gawk indirect call (`@`), is not a glob, as in python and node (`awk '{print $1 * 2}' f` passes); in a pipeline or a redirect (`ls -l | awk '{print $5 * 2}'`), next to a `|` in another piece of awk code (`awk -v x='*' '{print x | "sh"}'`), and in php and lua code (`php -r 'echo 2 * 3;'`), it asks. Plain awk, php and lua uses pass. Also from the CH-44 review: a `cwd` in the hook input that is not a string and not empty asks as bad input after the rules have run, so a block stays a block (was: a crash ask; `null`, `0`, `false`, `[]` and `{}` still count as missing), a Write whose `edits` is not an array asks, `edits` no longer hides `content` from the check for added skips and suppressions, and macOS skips the case probe, whose answer it never used. (CH-45)

- **Board git hooks after a move, and hooks added later.** `install-hooks` now writes a script for every hook name git runs (it was only the board's five and the hooks already in `.git/hooks`), and each script looks for the repository's own hook when it runs, so a `pre-commit`, `commit-msg`, `pre-receive` and so on added to `.git/hooks` after the install runs too. `push-to-checkout`, `proc-receive`, `fsmonitor-watchman`, `reference-transaction` and `post-index-change` still get a script only when that hook exists at install time (an empty script changes what git does, or git runs them on nearly every command). To keep that cheap, the hook script takes the git common dir from its own path instead of running `git`, after checking with `test -ef` that it is the repository git is working on (a copied repository falls back to `git`, as before): a commit with no project hooks measured 40 ms, against 32 ms with the earlier five scripts and 70 ms for 23 scripts without this. `core.hooksPath` stays absolute (a relative one finds no hooks in a linked worktree); a repository that moved, which git then runs no hooks in at all and says nothing, is now named by the plain render, `status`, `set-state` and `archive` as well as `--check`, a copied one (pointing at another repository's folder of board scripts) is named too and `install-hooks` says how to repair it, and a hook in `.git/hooks` with no script is named until `install-hooks` runs again. Existing installs: run `install-hooks` again to get the new scripts. `set-state` reads away only one BOM before the table, as the parser does, and the code writes the BOM as an escape. (CH-47)

- **The guard's last unchecked cases ask.** For Bash, Read and Edit/Write: hook input whose `tool_input` is missing or not an object, or whose `command` / `file_path` is present but not a string, asks (was: a `null`, empty or `0` value was checked as an empty call and allowed). A `.claude/harness.json` that cannot be used at all (unreadable, not JSON or UTF-8, not an object) asks on every call until it is fixed, naming the file and the error (was: a warning once per session while the project's rules were off); a block stays a block, and the Notification hook still only warns. A Write over a file that is not a regular file (a FIFO, a device such as `/dev/null` or `/dev/zero`, a folder) asks without reading it (was: read, which for a FIFO waited for the watchdog and for `/dev/zero` never ended). A `git commit` in more than 4 `git -C` folders asks (was: the rest allowed with a warning). The Read guard checks the built-in credential paths before it loads the project config, so a slow or broken config cannot turn that block into a prompt. Paths also match in any letter case when a probe of the working directory finds a case-insensitive file system on a system other than macOS (was: only macOS folded); macOS folds as before, also on a case-sensitive volume. A new SessionStart check prints one line when `python3` is missing or does not work, since the guard hooks cannot run then and Claude Code lets every call through; the README says `python3` is required. Claude Code's `"onFailure": "block"` was left out here; CH-50 sets it (see Changed). (CH-44)

- **A bare `*` in python or node code is not a file glob.** A word made only of `*` (`print(2 * 3)`, `a ** 2`, `from os.path import *`, `**kwargs`) in `python3 -c`, `node -e` or `python3 - <<'EOF'` code no longer asks as a glob that could match a protected config, when that code is the whole command, with python or node as the command word, written as a bare name (not `./python3`), and the heredoc body as the program (not `python3 x.py <<EOF`): one simple command (no pipe, `;`, `&&`, redirection or anything after its heredoc), no `$`, backtick or backslash-newline outside single quotes or in an unquoted heredoc body, and no word that hands text to a shell or matches files (`system`, `popen`, `subprocess`, `shell`, `exec`, `spawn`, `glob`, `fnmatch`, `child_process`, `rimraf`, `del`, `deleteSync`, `minimatch`, `micromatch`, `picomatch`, a backtick). Everywhere else a bare `*` asks as before, so `os.system('rm -f *')`, `glob.glob('*')`, `python3 -c "print('rm -f *')" | sh` and other interpreters (perl, ruby, ...) still ask; so does any other glob in interpreter code (`'*.xml'`, `'build/*'`, `'**/lint.xml'`), and shell globs (`rm -f *`) are checked as before. (CH-41)

- **The guard asks when it cannot check.** Claude Code lets a call through when its hook crashes, exits with an error or times out, and the guard had paths that did the same. For Bash, Read and Edit/Write it now asks on hook input it cannot read or that is not a JSON object (was: allowed with a warning), on a crash anywhere (was: allowed with a warning, except a Bash or Read call that looked like a credential; an Edit crash always passed), and when its checks run out of one overall 7 s deadline shared by every pass (was: no overall limit; a slow `git` measured about 10.7 s, past the 10 s hook timeout, and a FIFO never answered). A watchdog asks for anything that hangs without a timeout of its own, such as a FIFO in place of `harness.json`. A `git commit` whose staged-file check fails or times out in a repository now asks (was: allowed with a warning), and a Write over an existing file larger than 8 MB asks without reading it. The Notification hook still only warns. On a case-insensitive file system (macOS by default) the Read and Edit/Write guards and the Bash credential rule match paths in any letter case, as the Bash config-write rule already did: Read of `.ENV` blocks and Edit of `.claude/SETTINGS.json` asks. [docs/guards.md](docs/guards.md#the-enforced-boundary) now says plainly that the credential rule is a tripwire for honest mistakes, lists the reads it does not see, and shows Claude Code permission deny rules and the sandbox as the enforced boundary. (CH-40)

- **One owner for the ticket worktree.** `/start-ticket` creates the worktree and, if `set-state` or a later step fails, removes only that worktree and branch (no `--force`, branch only with no commits over the base), reports and stops, so the next run is not blocked by a stale worktree. The implementers no longer create a worktree unconditionally (it failed on the existing path): they check the one in the brief and create one, with an absolute path, only when the brief says it does not exist. The briefs from `/start-ticket` and `/review` point at the agents' Files and shell rules in one line instead of restating them. (CH-39)

- **`set-state` writes the cell the parser read.** On a row with a `|` inside a code span (for example ``use `a|b` ``) it overwrote the wrong cell, lost the title and still said "updated". The writer now takes cell boundaries from the parser's own function (code spans of any backtick length, `\|`). A tracker that starts with a UTF-8 BOM works with `set-state` and `archive`, and keeps the BOM. (CH-38)

## [1.2.1] - 2026-12-01

Fewer approval prompts from a project's own session.

### Added

- **Main sessions get the Files and shell rules.** The Harness section template now carries a **Files and shell** bullet (read and search with Read, Grep and Glob; edit with Edit and Write, never `python3 - <<EOF`, `cat > file` or `sed -i`; one plain command per Bash call with absolute paths and `git -C <path>`; if a command still asks, stop and say which rule it hit), so a project's own session stops tripping approval prompts. `/ticket-init` writes it into new projects. `/sync` reports a Harness section without the bullet and offers the exact line; it never edits. (CH-36)

### Changed

- **Searching for push text no longer asks.** A read-only search whose pattern names a publish, such as `grep -n "git push origin main" docs/STATUS.md` or `rg 'gh release create' docs`, is no longer treated as a publish under any `pushPolicy`. Only an inert pattern (plain, single-quoted, or double-quoted with no `$`, backtick, `!` or escaping backslash; grep's `\|` is fine) of `grep`, `egrep`, `fgrep`, `rg`, `git grep` or `git log --grep`, as the whole command, is exempt. Pipes, chains, `$(...)`, `eval`, `sh -c`, `xargs`, redirects, unknown options and a real push anywhere still ask (or are blocked under `"deny"`). Deploy, `askCommands`, credential and protected-config rules are unchanged. See [docs/guards.md](docs/guards.md#push-policy-pushpolicy). (CH-37)

### Existing projects

`/ticket-init` never rewrites an existing Harness section. Run `/sync` and add the line it offers, or copy the **Files and shell** bullet from `templates/CLAUDE-harness-section.md` into the `## Harness` list in your project's `CLAUDE.md` by hand.

## [1.2.0] - 2026-11-29

Evidence-based plans: a findings file with proof, and an optional review of the plan before tickets are written.

### Added

- **Plan review before tickets.** New read-only `plan-reviewer` agent (Opus; Read, Grep, Glob, Bash) and `/plan-review <plan or findings path>` command. The agent checks requirement coverage, twin platforms, task size, dependencies and waves, review levels, a sample of findings citations against the code, and tasks that deploy or touch production, and reports must-fix, should-fix and nit. The command saves the report to `planning.reviewPath`. `/plan` offers the review for plans with more than one task, runs it with `--review`, first writes the plan as a draft for the review to read, and writes no tickets until the owner has read it; must-fix items are fixed or waived. See [docs/planning.md](docs/planning.md#plan-review). (CH-35)
- **`/plan` records its findings with proof.** Before drafting the contract it writes a findings file: a list of contradictions between the code and the spec or plan, then numbered entries (`F1`, `F2`, ...) with file and line, what the code does today, what changes and the evidence; claims the code does not prove are marked `UNVERIFIED`, and the contract's Unknowns point to them. Outside sources go in a research folder. Tickets link the entries they rely on (a new optional `Plan findings:` line in the ticket template). Format: [docs/planning.md](docs/planning.md). (CH-34)
- **New optional `planning` setting** in `harness.json`: `planning.findingsPath`, `planning.researchDir` and `planning.reviewPath`, path patterns with `<yyyy-mm-dd>` and `<slug>`. The defaults sit next to the plan (`docs/plans/<yyyy-mm-dd>-<slug>.findings.md`, ...). Absolute paths, `..` and wrong types are reported and fall back to the default. `dev-harness-config get planning` prints the merged object. (CH-34)

## [1.1.1] - 2026-11-26

Fewer approval prompts during ticket work.

### Changed

- **A wildcard write asks only when it can reach a protected config.** `rm -f build/out/*.xml` and similar commands look at the files really in that folder and pass when none is a protected config (such as `lint.xml` or `.claude/harness.json`). This holds only when the whole command is a plain list of known readers, build and test runners with plain arguments, and git read commands; anything else (shell keywords, `sh -c`, `cp`/`mv` into the folder, unknown scripts, options outside a fixed list) asks as before. The prompt now names the command and the protected pattern it could match. See [docs/guards.md](docs/guards.md). (CH-31)
- **Deploy words inside written text no longer ask.** Writing a ticket or checklist that mentions `firebase deploy` or `gcloud … update` through a data heredoc (`cat > file <<'EOF'`) passes; the same commands run for real, in code heredocs (`sh`, `python3 -`) or split with `\` across lines still ask. (CH-33)
- **Agents edit files with the Edit and Write tools and run one plain command per call**, with absolute paths and the tool's own folder option instead of `cd` chains, so ticket work stops tripping approval prompts. Coordinators pass these rules into every brief. (CH-33)
- **The board's Done column starts collapsed**, showing only its count; one click opens it, and the board remembers the choice. Search, filters and `#ID` links still reach Done tickets. (CH-32)

## [1.1.0] - 2026-11-24

### Added

- **`/ticket-init` adopts a project that already has tickets.** `dev-harness-board init --check` (the dry run) lists every ticket the new board would show, per column, with the file and tracker row it came from; then every file or row it did not use and why, and what it could not tell. It ends with a hash of that list. `init --confirm <hash>` switches only if the list is unchanged, and writes only the `tickets` settings in `harness.json`, a CLAUDE.md Harness section if there is none, and the board; it proves that no tracker or ticket file changed. Old tickets are never rewritten; removing an old board script and hooks is left to the project. Unreadable files, tracker rows it cannot read, unknown states without an alias and a second tracker block the switch until fixed. (CH-19)
- **`init --fresh`** sets up a project whose only ticket-like files are test or example data, after you have seen them listed. (CH-19)
- **New setting `tickets.notesFiles`**: files in the ticket folders that are notes, not tickets or trackers. They are listed as not used and never block the switch. (CH-19)

### Fixed

- The board's git hook tests no longer fail when git starts background maintenance during a test (seen on the macOS CI runner).

### Known limits

- Only `.md` files are read (plus `.markdown` inside the ticket folders). Other record formats (`.txt`, `.yaml`, `.mdx`, `.rst`) outside the ticket folders are not looked for, and bullet backlogs in other documents are not seen.
- Weak matches outside the ticket folders are listed under "Could not tell" and never block. Tool folders and linked folders are not searched; dot folders and folders deeper than six levels get a name-only look.
- Tickets in `test`, `tests`, `fixtures`, `examples` and `samples` folders are taken as test data; use `init --fresh` after seeing the list if they are the only ones. Non-UTF-8 files there still block.
- A `notesFiles` entry that matches nothing, or matches a ticket file or the tracker, is not reported.
- After a switch, `init --mode` reports adopt until a plain `dev-harness-board --check` is clean (for example, a row and its ticket file disagree on the state).

## [1.0.0] - 2026-11-24

The first release with a ticket system and board. It also makes the guards stricter and the settings file one documented schema. Everything below is new or changed since 0.2.0.

### Added

- **Ticket features are opt-in.** `set-state`, `archive`, `install-hooks`, the git hook mode and the board render act only in a project whose `harness.json` has a `tickets` section; elsewhere they refuse or do nothing, and `/start-ticket`, `/review`, `/close-ticket` and the implementers skip their ticket steps. New `dev-harness-board status` says which case applies. `/plan` writes ticket files and tracker rows only in an opted-in project, and otherwise writes the plan to the project's plan location. (CH-29)

**Guards**

- **Push policy.** A new `pushPolicy` setting decides what happens to `git push` and GitHub publishing (`gh pr create` and `merge`, `gh repo create` and `delete`, `gh release create`, `gh gist create`): `"ask"` (the default) asks you each time, `"deny"` blocks them, `"allow"` lets them through, subagents included, but only while no `harness.json` has uncommitted changes. (CH-03)
- **Deploys always ask.** `firebase deploy`, destructive `gcloud`, `terraform` and `kubectl` commands, and your `askCommands` entries ask whatever `pushPolicy` says. (CH-03)
- **Shell writes to protected configs ask.** Redirects and common shell writes into lint, test and `.claude` settings, or files you list in `protectedConfigs`, now ask, as Edit/Write already did. (CH-03)
- **SSH private keys are protected.** Reading `id_rsa`, `id_ecdsa`, `id_ed25519`, `id_dsa` and their `-sk` variants is blocked in any folder; public keys (`.pub`) still pass. Credential paths inside unquoted `$(...)`, backticks, `( )` and `{ }` are caught too (not inside double quotes; see [docs/guards.md](docs/guards.md)). (CH-11)
- **`git stash` asks when several worktrees exist**, because every worktree shares one stash. (CH-04)
- **Changing `core.hooksPath` asks**, because it silently switches off hooks such as Git LFS's. (CH-04)
- **Commits of generated files ask.** A `git commit` that adds files under `node_modules/`, `build/`, `dist/` and similar folders, compiled files, the board output, or files your `.gitignore` ignores asks first and lists them. (CH-05)
- **Installing or removing the board's git hooks asks**, and so do edits to their folder. (CH-22)
- **Data heredocs are text, not commands.** Text written into a file with `cat > file <<'EOF'`, `tee file` or `git commit -F -` no longer trips the credential, device-reset, push or config rules. (CH-03, CH-10)
- **Fail-closed checks for heredoc tricks.** When CRLF line endings, a `#` inside nested quotes, or a shadowed `cat`, `tee` or `git` (a function, alias, `PATH=` and similar) could make a "data" heredoc run, the exemption above is dropped and every rule counts the text, for credentials, device resets, pushes, protected configs, stash and `core.hooksPath`. (CH-10, CH-12, CH-13)
- **Device presets.** The machine-wide simulator and emulator reset blocks are now two presets, `apple-simulators` and `android-emulators`. Each switches on by itself in a project with an Xcode project or a `gradlew`, and can be forced on or off with `presets` and `disabledPresets`. (CH-06)

**Configuration**

- **One `harness.json` schema** with documented defaults for every key: the existing guard keys plus `pushPolicy`, `presets`, `disabledPresets`, `highRiskReviewerModel` and a `tickets` section. A malformed file, an unknown or repeated key, or a value of the wrong type is reported instead of silently ignored. (CH-01, CH-07)
- **Config files merge and are never weaker.** When a project root and a nested folder both have a `harness.json`, lists are combined, `pushPolicy` takes the strictest value, and a nested file can switch protections on but never off. (CH-01)
- **`dev-harness-config get <key>`** prints one value of the merged config, for commands and scripts. (CH-02)

**Agents and model tiers**

- **`implementer-advanced`** (Opus) builds tickets marked high-risk; `/start-ticket` picks the implementer from the ticket's review level. (CH-02)
- **`highRiskReviewerModel`** lets the high-risk reviewer run on Fable instead of Opus. (CH-02)
- **Upgrade rule.** An implementer that finds its change riskier than planned says so, and the ticket moves to high-risk review. `/plan` marks a ticket high-risk when unsure. (CH-02)

**Ticket system and board**

- **`dev-harness-board`**, a standard-library command that reads your tracker and ticket files (CH-14, CH-15):
  - `--check` lists every place a tracker row and its ticket file disagree (state, missing row or file, unknown state, duplicate ID, broken link, missing twin);
  - `--json` prints the parsed tickets;
  - with no flag, it writes the board: one self-contained HTML page with six columns, search and filters, an issue view per ticket, light and dark themes and a phone layout. It needs no network.
- **Live worktrees on the board.** A ticket being built in a `feature/<id>` worktree shows as In progress or In review before it is merged, with the branch the state came from. (CH-16)
- **Board git hooks.** `dev-harness-board install-hooks` makes git rebuild the board after commits, merges, rewrites and checkouts, in your clone only. The hooks chain to existing ones such as Git LFS's, never fail the git command, and are switched off with `uninstall-hooks` (the scripts stay, unused). (CH-17)
- **`dev-harness-board init`** sets up tickets in a new project: template, tracker, `docs/STATUS.md`, the `tickets` settings and a Harness section in `CLAUDE.md`. It never overwrites: it creates missing files and only adds missing settings. (CH-18)
- **`set-state`, `archive` and `twin`** subcommands move a ticket's state in its tracker row and file together, archive Done tickets, and report a twin ticket's state. (CH-20)
- **Ticket settings:** `stateAliases`, `archiveTracker`, `archiveDirs`, `extraColumns` (CH-14), and `titleColumn` for trackers whose title column has another name (CH-23).

**Commands**

- **`/ticket-init`** asks a few questions and runs `dev-harness-board init`. (CH-18)
- **`/plan` writes tickets.** In a project with a tracker, it proposes ticket IDs and, once you approve, writes the ticket files and Planned rows. Without a tracker it writes the plan file, also only after you approve. (CH-25)
- **`/start-ticket`, `/review` and `/close-ticket` keep ticket state**: In progress, In review, Fixing and Done with the commit ID. `/close-ticket` also rebuilds and checks the board, reports the twin, and archives when that is on. (CH-20)
- **`/sync`** runs the board check and lists open Planned and Owner check tickets before a release. (CH-20)

**Docs and CI**

- A rewritten README with the loop, a worked example and a five-minute quickstart, plus reference pages: [docs/guards.md](docs/guards.md), [docs/configuration.md](docs/configuration.md) and [docs/agents.md](docs/agents.md). (CH-25)
- A made-up sample project, its generated board ([docs/examples/board.html](docs/examples/board.html)) and screenshots, rebuilt with `scripts/make-examples.sh`. (CH-24)
- A GitHub Actions workflow runs the tests on Ubuntu and macOS with Python 3.9 and 3.13. (CH-26)
- This changelog and [CONTRIBUTING.md](CONTRIBUTING.md). (CH-27)

### Changed

- **The guard reports what it could not check** instead of allowing silently: unreadable hook input, a guard module that fails to load (asks), `pgrep` failing before a device reset (asks), a failing desktop notification, and a crash on a call that looks like a credential read (asks). A command too large to check in time asks. Config warnings are shown once per session. (CH-07)
- **The guard is split into modules**, a shell scanner, the Bash rules and the hook entry, with the same decisions as before. (CH-08)
- **The device-reset blocks are off in projects without a mobile project** unless a preset is switched on. (CH-06)

### Known limits

- **Every push asks (or is blocked under `"deny"`) unless you set `pushPolicy: "allow"`.** No setting yet lets agents push feature branches without a prompt.
- **`/ticket-init` sets up new projects only.** It stops and writes nothing in a project that already has a ticket tracker or a ticket folder.
- **The guards match command text.** Scripts, aliases and commands built from variables can get through; the gaps of each rule are in [docs/guards.md](docs/guards.md). Claude Code permission deny rules are the hard boundary.
- **Desktop notifications are macOS only.** Everything else is tested on macOS and Linux (Ubuntu) in CI.

### Planned after 1.0

- Letting agents push feature branches, never `main`, without a prompt (CH-09, parked).
- Adopting an existing ticket tracker in `/ticket-init`, with a dry-run report first (CH-19, parked).

## [0.2.0] - 2026-10-15

### Added

- The guard asks when an edit adds a test skip, an audit filter or a lint or type suppression (`weakeningMarkers`, `checkWeakening`), and protects test plans and runner configs.
- Tests for the guard.

## [0.1.0] - 2026-10-12

### Added

- First version: the `implementer`, `reviewer`, `high-risk-reviewer` and `silent-failure-hunter` agents; the `/plan`, `/start-ticket`, `/review`, `/close-ticket` and `/sync` commands; guard hooks for credential reads, outward-facing commands, machine-wide device resets and protected configs; and project templates.
