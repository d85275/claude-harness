# Guards, rule by rule

This page is the detail behind the guard summary in the [README](../README.md). It lists what each guard rule stops, how it matches, and what it cannot see (the known gaps). The settings that change the rules are in [configuration.md](configuration.md).

Every rule is a hook script in `hooks/scripts/`. Each one either asks you at a permission prompt, blocks the call, or lets it through. Tests: `python3 -m unittest discover -s tests`.

## What the guard does not promise

Hooks are best-effort guardrails, not a sandbox. Claude Code permission deny rules and its sandbox are the hard boundary; keep them for anything that must never happen (see [The enforced boundary](#the-enforced-boundary) below). A Bash command too large to check (over the check's work budget, a single word over 32 KB, or over 256 KB in all) asks: "command too large to check; approve manually".

By default, Claude Code lets a call through when its PreToolUse hook crashes, exits with an error, prints bad JSON or times out. So for Bash, Read and Edit/Write the guard asks whenever it cannot check: hook input it cannot read, a crash anywhere in the guard, or a check that does not finish within one overall deadline of 7 s (the hook timeout is 10 s). Every pass shares that deadline (the credential pass, the shell checks, every `git` and `pgrep` call); a step that would run past it is cut short, and the call asks "the guard ran out of time". Something that hangs without a timeout of its own (a FIFO in place of a file, a stuck network folder) is answered by a watchdog half a second after the deadline: "the guard did not finish within 7 s". The Notification hook only warns. A Write over an existing file larger than 8 MB asks ("too large to check") without reading it, and so does a Write over a file that is not a regular file (a FIFO, a device such as `/dev/null`, a folder: "not a regular file"). Hook input whose `tool_input` is missing or not an object, or whose `command` (Bash) or `file_path` (Read, Edit/Write) is present but not a string, asks ("hook input: ...; this call was not checked"). A `.claude/harness.json` that cannot be used at all asks on every call until it is fixed (see [configuration.md](configuration.md#keys)). What remains is the hook itself failing: `python3` is missing or cannot start, one long regex or decode over a very large input keeps the guard busy (neither the deadline nor the watchdog can answer then), or the machine is so loaded that the guard cannot answer within the 10 s hook timeout. For that, the three PreToolUse hooks set Claude Code's `"onFailure": "block"`: from Claude Code v2.1.295 such a failure blocks the call ("PreToolUse:Bash hook error: ...: failed; blocking because onFailure is "block"", or "timed out; blocking ..."). An older Claude Code ignores the key and still loads and runs the guard hooks as before (tried on 2.1.75, 2.1.197 and 2.1.294), but there it allows the call when the hook fails. The Notification and SessionStart hooks keep the default. When `python3` is missing, a check at session start also shows one line ("python3 ... is missing or does not work ... Bash, Read and Edit calls are blocked (Claude Code 2.1.295 or newer) or NOT checked (older)").

## Rules

The rules run on every Bash, Read and Edit/Write call. "Asks" means a permission prompt for you; "blocks" means the call is refused.

### Bash: credential reads

- **Stops:** Reading keys, keystores, `.p8` files, service-account JSON, `.env` files and SSH private keys (the `.pub` files pass), plus your `protectedPaths`, with `cat`, `cp`, `grep` and similar.
- **Ask or block:** Blocks.
- **Known gaps:** This rule is a tripwire for honest mistakes, not a barrier: it matches a read verb and a credential path as separate shell words, so many reads are not seen. Among them: interpreter code (`python3 -c "print(open('.env').read())"`, or `open('.env')` in a `python3 - <<'EOF'` heredoc), `source .env` or `. .env`, `sh -c "cat .env"`, `git show HEAD:.env`, a symlink or copy under another name, a read inside `$(...)` in double quotes, and a script written in one command and run in a later one or by an indirect runner. Use Claude Code's permission deny rules and sandbox for credentials that must stay unread (see [The enforced boundary](#the-enforced-boundary)).

#### Details

Blocks `cat`/`cp`/`grep`/... on keys, keystores, `.p8`, service-account JSON, `.env`, SSH private keys (`id_rsa`, `id_dsa`, `id_ecdsa`, `id_ed25519` and the `-sk` variants, in any folder; the `.pub` files pass) (plus `protectedPaths`). On a file system that ignores letter case (macOS by default), a path matches in any letter case (`cat .ENV` blocks), as for protected configs. On macOS paths always fold, as before. Elsewhere the guard also folds when a probe of the working directory, made on each call without writing anything (an entry's name is looked up with its letters in the other case), finds that its file system ignores case. The probe only adds folding: a case-sensitive volume on macOS still folds, since a path may lie on another volume that ignores case; the `.example`, `.sample` and `.template` exemption still needs that exact lower-case ending. Shell punctuation glued to a word (`$(cat .env)`, a backtick read, `{ cat .env; }`) is ignored when matching. A path that appears only in the body of a plain-data heredoc (the same rule as for protected configs below: `cat > file`, `cat >> file`, `tee file`, `git commit -F -`, `git tag -F -`, quoted delimiter or no `$`/backtick in the body, nothing piped onward, the file not named again later) is text being written, not a read, and passes; a path anywhere else in the same command still blocks, at any size. Nothing is exempt over 256 KB, or when the command has a carriage return, a `#` or `${` outside the bodies, an `alias`, a `cat`/`tee`/`git` function, a `PATH=` or `hash` change, `mkfifo` or an `exec` redirect, or a heredoc writing under `/dev/` or `/proc/`. A file written this way and then run is caught only when the same command names the file again (`sh run.sh`); a later command, or an indirect runner (`make`, a glob such as `sh *.sh`, a dotfile that a shell sources, a git hook) is not seen. Interpreter code is not read as a read: a heredoc body that runs as code (`python3 - <<'EOF'`, `node - <<'EOF'`) blocks only when a credential path stands as its own shell word in it (`print(".env")` passes, `x = .env` blocks), so `open('.env')` there passes; and a read inside `$(...)` in double quotes (`echo "$(cat .env)"`) is one shell word and is not matched.

### Bash: publishing

- **Stops:** `git push`, `gh pr create/merge`, `gh repo create/delete`, `gh release create`, `gh gist create` (and gh's `new` aliases). A plain search whose pattern names one (`grep -n "git push" notes.md`) passes; see inert search text under Push policy below.
- **Ask or block:** Asks, blocks, or leaves it to your permission rules, as `pushPolicy` says (default: ask).
- **Known gaps:** See Push policy below: variables, aliases, scripts, `gh api` and some other push forms are not detected.

### Bash: deploys and destructive cloud commands

- **Stops:** `firebase deploy` and destructive Firebase, gcloud, terraform and kubectl commands, plus your `askCommands`. Text about them in a plain-data heredoc body (a checklist being written) passes.
- **Ask or block:** Always asks, whatever `pushPolicy` says.
- **Known gaps:** Detection matches text; scripts that deploy are not seen unless you add them to `askCommands`. A file written by a data heredoc and then run without being named (through a glob, `make` reading a Makefile, `npm test` reading package.json, or a multi-line group piped to a shell) is not seen.

#### Details

Matches `firebase deploy` (and `firestore:delete`, `functions:delete`, `functions:config:set`, `hosting:disable`, `use`), a line with `gcloud` followed by `deploy`, `delete`, `set-iam-policy` or `update`, `terraform apply/destroy`, `kubectl apply/delete`, and each `askCommands` entry as literal text, with backslash-newline continuations joined (`firebase \` + `deploy`). Text that lies entirely inside the body of a plain-data heredoc (a ticket or release checklist written with `cat > docs/release.md <<'EOF'` that mentions `gcloud run services update`) is text being written and passes, under the same conditions as in the credential reads rule: nothing is exempt over 256 KB, or when the command has a carriage return, a `#` or `${` outside the bodies, an `alias`, a `cat`/`tee`/`git` function, a `PATH=` or `hash` change, `mkfifo` or an `exec` redirect, or a heredoc writing under `/dev/` or `/proc/`. The same command still asks when it runs for real: outside the body (before it, after the closing delimiter, or after `;` or `&&` on the heredoc line), in a body that runs as code (`python3 - <<'EOF'`, `sh <<'EOF'`, `cat <<'EOF' | bash`, an unquoted body with `$(...)` or backticks), inside `bash -c '...'`, or in a file written and then named again in the same command (`sh run.sh`).

### Bash: git stash and `core.hooksPath`

- **Stops:** A `git stash` that changes the stash or working tree when the repo has more than one worktree (they share one stash), and any change to `core.hooksPath`.
- **Ask or block:** Asks.
- **Known gaps:** Git aliases, commands built from variables, scripts, editing `.git/config` directly, and a `cd` into another repo before the stash.

#### Details

Asks before a `git stash` that changes the stash or the working tree (bare, `push`, `save`, `pop`, `apply`, `drop`, `clear`, ...) when the repo has more than one worktree, because every worktree shares one stash and another agent could pop it (`git -C <dir>` counts `<dir>`'s repo; `list` and `show` always pass). It runs `git worktree list --porcelain` (2 s timeout) only then; if git cannot count, it asks ("could not count worktrees"). Also asks before `git config core.hooksPath ...` (any scope, `--unset`, `--unset-all`, any letter case) and `git -c core.hooksPath=... <cmd>`, since the setting replaces `.git/hooks` and silently disables hooks such as Git LFS's pre-push; reads (`--get`, `--list`, the key alone) pass. Known gaps: git aliases, commands built from variables, scripts, editing `.git/config` directly, and a `cd` into another repo before the stash (the worktree count is taken where the command starts; `git -C` is followed).

### Bash and Edit/Write: the board's git hooks

- **Stops:** `dev-harness-board install-hooks` and `uninstall-hooks`, and writes to the board's hooks folder.
- **Ask or block:** Asks, under every `pushPolicy`.
- **Known gaps:** A symlink into the folder, a `cd` into it followed by a relative write, commands built from variables.

#### Details

Asks, under every `pushPolicy`, before `dev-harness-board install-hooks` or `uninstall-hooks` (any path to the command, `python3 .../dev-harness-board`, after `&&`, `;`, `env`, `command`, in `bash -c` text), because they change `core.hooksPath` in their own `git config` call, which the rule above cannot see. `--check` (and `--json`, or no subcommand) passes. Also asks before Edit/Write, or a shell write (redirect, `cp`, `mv`, `rm`, `sed -i`, `tee`, `chmod`, ...), on a path ending `dev-harness/hooks/<file>` (the untracked folder `<git dir>/dev-harness/hooks`); reading it passes. Shell writes are matched for the folder itself and the files directly in it; Edit/Write ask at any depth below it. A command's quote or shell punctuation glued to the words (`` `dev-harness-board install-hooks` ``, `$(...)`, `{...}`) is stripped, which also makes `` `git config --unset core.hooksPath` `` and `$(git config --unset core.hooksPath)` ask. The folder is matched by path shape, not by asking git, so nothing runs and it cannot time out; a path like `x/dev-harness/hooks/y` outside a git dir asks too (a harmless extra prompt): a checkout whose own path contains `dev-harness/hooks/`, such as the plugin's own repo, gets an extra Edit prompt for files under it. Known gaps: a symlink into the folder, a `cd` into it followed by a relative write, commands built from variables.

### Bash: commits of generated files

- **Stops:** A `git commit` that would add generated-looking files (`node_modules/`, `build/`, `dist/`, `.gradle/`, `DerivedData/`, `__pycache__/`, `.worktrees/`, `*.pyc`, the board output, ignored files).
- **Ask or block:** Asks.
- **Known gaps:** `git add -A && git commit` in one command, and commits made through aliases, scripts or other tools.

#### Details

Asks before a `git commit` (also `-am`, `--all`, `git -C <dir> commit`, chained after other commands, inside `sh -c`) when it would add files that look generated: anything under `node_modules/`, `build/`, `dist/`, `.gradle/`, `DerivedData/`, `__pycache__/` or `.worktrees/`, `*.pyc`, `*.class`, `*.o`, the configured board output (`tickets.boardPath`), or a file `.gitignore` would ignore (force-added; `git check-ignore --no-index`). Folder names match at any depth (`app/build/x` asks). The prompt lists up to 10 paths. Only newly added files count: modifications, deletions and `git commit --amend --no-edit` with nothing new pass. It runs `git rev-parse`, `git diff --cached --no-renames --name-only --diff-filter=A` (so a rename or copy into `dist/` counts as an add) and `git check-ignore` (one shared 3 s deadline) only when a commit is detected, in the repo the commit targets (`git -C` is followed). If git fails or times out, the commit asks: hits already found are listed with a warning ("could not check staged files: ..."), and with no hits it asks "could not check staged files (...); approve manually". One exception: a git error in an existing folder that is in no repository at all (no `.git` or `HEAD` in it or any parent folder, and no `GIT_DIR` or `GIT_WORK_TREE` in the hook's own environment; an `export` inside the command is not seen) is allowed with that warning, since the commit fails there too. Each `git -C` folder is checked separately, up to 4; a command that commits in more than 4 folders asks without running git ("git commit in N folders ... approve manually"). A commit after a `cd`, or with `--git-dir`, `--work-tree`, `GIT_DIR=` or `GIT_WORK_TREE=`, cannot be checked: it is allowed and says so in a warning. If an earlier rule in the same command already asks (push, stash, `core.hooksPath`, protected config), the commit's files are not checked separately. Known gaps: `git add -A && git commit` in one command (the hook runs before the add, so it sees only what was staged earlier), and commits made through aliases, scripts or other tools.

### Bash: writes to protected configs

- **Stops:** Shell writes, moves, copies, deletes and mode changes of `.claude/harness.json`, `.claude/settings*.json`, lint and test configs and your `protectedConfigs`.
- **Ask or block:** Asks. Reads pass.
- **Known gaps:** Paths built from variables, scripts, `tar`, `patch`, `git apply`, `git stash pop` with one worktree, formatters such as `prettier --write`; a `#` that the scanner misreads inside `${...}` can hide a write (a known gap). A glob given to `rm`, `cp`, `mv`, `chmod` and similar is checked against the files on disk when the hook runs (see Globs below).

#### Details

Asks when a command looks like it writes to, moves, copies over, deletes or changes the mode of a protected config (`.claude/harness.json`, `.claude/settings*.json`, lint/test configs, `protectedConfigs`): redirections (`>`, `>>`, `>|`, `&>`), `tee`, `sed -i`/`perl -i`/`ruby -i`/`gawk -i inplace`, `cp`/`mv`/`install`/`ln`/`rsync`/`dd of=`/`truncate`/`rm`/`chmod`/`chown`/`touch`/`unzip`, editors (`vim`, `ed`, ...), `git checkout/restore` of the working tree, `sh -c`/`bash -c`/`eval` bodies and shell heredocs, and interpreter code (`python -c`, `node -e`, `ruby -e`, `perl -e`, `python3 - <<EOF`) that names the path. It also counts the config's folder (`rm -rf .claude`, `cp x .claude/`), globs (`.claude/*.json`) a recursive copy into a folder that holds one (`cp -R src/. .`), `git update-index --assume-unchanged`/`--skip-worktree`, and a `cd`/`git -C` earlier in the same command; on a file system that ignores letter case (probed as in the credential reads rule), any letter case. Heredoc bodies are checked as commands, except plain data: the body of `git commit -F -`, `git tag -F -`, `cat > file`, `cat >> file` or `tee file`, with a quoted delimiter (or no `$`/backtick in the body), found closed, on a line that pipes nothing onward, and (for `cat`/`tee`) writing a file the rest of the command does not name again, so a script written and then run is checked. Before the word checks, `#` comments are removed on lines without `$(`, backticks or `((`; the scanner can misread quotes nested inside `${...}` or a multi-line `$(...)` and remove too much. No heredoc body is exempt, for push and config writes alike, when the command has a carriage return, a `#` or `${` outside the bodies, an `alias`, a `cat`/`tee`/`git` function, a `PATH=` or `hash` change, `mkfifo` or an `exec` redirect, or a heredoc writing under `/dev/` or `/proc/` (the same conditions as in the credential reads rule): every push and config match counts. A protected-config write hidden by a `#` that the scanner misreads inside `${...}` is therefore still caught when a data heredoc is present; without one, the `#` comment removal above can still hide it (`echo "${x:-"a # b"}"; rm .claude/settings.json`, a known gap). Reads pass: `cat`, `grep`, `jq`, `git diff`, `git restore --staged`, `python3 -m json.tool`, test runners given `--config`. Interpreter code that names a config asks even when it only reads it. A word made only of `*` (`2 * 3`, `a ** 2`, `import *`) is not read as a glob only in python (`python`, `python3`, `python3.x`) or node code that is the whole command, with python or node as the command word, written as a bare name (not `./python3`, and not after `env`, `sudo`, `nice`, `xargs`, `VAR=` or `sh -s`), and for a heredoc only `python3 - <<EOF` or `python3 <<EOF` (not `python3 x.py <<EOF`, whose body is the script's input): one simple command with no `|`, `;`, `&&`, `||`, `&`, subshell or redirection other than its own heredoc, nothing after that heredoc, no `$`, backtick or backslash-newline outside single quotes (or in a heredoc body whose delimiter is unquoted), and none of these words anywhere in it, in any letter case and also inside longer words: `system`, `popen`, `subprocess`, `shell`, `exec`, `spawn`, `glob` (not `global` or `globals`), `fnmatch`, `child_process`, `rimraf`, `del` (as a whole word), `deleteSync`, `minimatch`, `micromatch`, `picomatch`, or a backtick; any other bare `*` in interpreter code, and any other glob there (`'*.xml'`, `'build/*'`, `'**/lint.xml'`), asks. This catches common shell writes, not all of them: paths built from variables, scripts, interpreter output read by the shell (`source`, `eval`) and glob libraries, `tar`, `patch`, `git apply`, `git stash pop` in a repo with a single worktree (with several, every stash asks; see Git stash and `core.hooksPath` above), formatters such as `prettier --write`, and other indirect paths get through.

#### Globs

The base rule is the name rule above: a glob asks when it could match a protected config by name (`*.xml` could be `**/lint.xml`), wherever it is written. On one narrow path the guard looks in the folder instead, and asks only when a real path is a protected config. Everything outside that path keeps the name rule, and every check below fails closed: when it cannot decide, it asks.

**When the folder is looked at.** All of these must hold, or the name rule applies:

- the glob is an argument of `rm`, `unlink`, `cp`, `mv`, `ln`, `install`, `touch`, `truncate`, `chmod`, `chown` or `chgrp`, as the first word of the command, spelled exactly so (no `sudo`, `env`, path, `NAME=` prefix or keyword in front);
- the glob is a plain word: no `**`, `[...]`, `..` part, variable, `~`, quotes, braces or other shell syntax, and not joined to other shell text (`x$(...)dir/*.xml`, a zsh qualifier such as `*.xml(D)`);
- the command line is a flat list of simple commands joined by `;`, `&&`, `||`, `|` or newlines, with redirections. Any other syntax asks: `if`, `then`, `while`, `until`, `for`, `select`, `case`, `function`, `{ }`, `( )`, `!`, `time`, `[[`, `coproc`, `&` (background), `|&`, a `NAME=` prefix, `$(...)`, backticks, process substitution, `${...}`, a `#`, a carriage return, an `alias`, a function definition, a `PATH=` or `hash` change, nested shell text (`sh -c`, `eval`), or a heredoc whose body is read as commands or code;
- every other simple command in the line is on these allow-lists, judged by its exact first word (anything else asks):
  - readers and removers: `echo`, `printf` (not `-v`), `true`, `false`, `test`, `[`, `ls`, `cat`, `head`, `tail`, `wc`, `grep`, `rg` (not `--pre`), `sort` (not `-o`, `--output` or `--compress-program`), `uniq` (one file at most), `date`, `sleep`, `pwd`, `which`, `rm`, `rmdir`, `unlink`;
  - build and test runners, and git reads, take plain arguments only (owner rule): every word after the runner is letters, digits and `_:.,/+@-` (no `=`, quotes, spaces, `~` or `^`), none is `-`, `/dev/...` or `/proc/...`, the runner does not read stdin (no pipe into it, no `<`, `<<<` or heredoc), and a word starting with `-` must be on that runner's exact list (anything else, including a shortened long option such as `--outp`, asks). Task, target and subcommand names are plain words. The runners: `./gradlew`, `gradlew`, `gradle` (`--info`, `-i`, `--stacktrace`, `-s`, `--offline`, `--no-daemon`, `-q`, `--quiet`, `--continue`, `--warn`, `-w`, `--parallel`, `--rerun-tasks`, `--dry-run`, `-m`, `--build-cache`, `--no-build-cache`); `make` (`-k`, `-s`, `-n`, `-B`, `-j`, `-jN`, `--keep-going`, `--silent`); `xcodebuild` (`-scheme`, `-project`, `-workspace`, `-configuration`, `-sdk`, `-quiet`, `-target`, `-alltargets`, `-list`, `-showBuildSettings`); `pytest` and `python3 -m pytest` (`-q`, `-x`, `-v`, `-vv`, `-s`, `-k`, `--lf`, `--ff`); `python3 -m unittest` (`-v`, `-q`, `-f`, `-b`, `-k`, `-s`, `-t`, `-p`); `npm` `test`/`run <name>`, `pnpm`/`yarn` `test`, and `npm`/`pnpm`/`yarn` `install`/`ci`/`i` with no word after them (no options; `npm install ./app` links a folder and `yarn run` or `pnpm run` falls back to any installed CLI, so they ask); `swift build`/`test` (`--parallel`, `-v`, `--verbose`, `-q`, `--quiet`); `cargo build`/`test` (`--release`, `-q`, `--quiet`, `-v`, `--verbose`, `--all`, `--workspace`, `--lib`, `--bins`, `--tests`, `--no-fail-fast`, `--locked`, `--offline`, `--frozen`); `go build`/`test` (`-v`, `-race`, `-short`, `-cover`, `-failfast`, `-count`, `-run`);
  - `git` read subcommands right after `git` (`status`, `log`, `diff`, `show`, `rev-parse`, `ls-files`, `ls-tree`, `blame`, `describe`, `shortlog`, `grep`, `cat-file`, `rev-list`, `merge-base`, `help`, `version`), so no `-c`, `-C`, `--config-env` or other option before the subcommand, with the plain-argument rule above and options from this list: `--oneline`, `--stat`, `--short`, `--porcelain`, `-s`, `--name-only`, `--name-status`, `-b`, `--cached`, `--staged`, `--no-color`, `--graph`, `--decorate`, `--all`, `-p`, `--patch`, `--abbrev-commit`, `-q`, `--quiet`, `--exit-code`, `--numstat`, `--shortstat`, `--branch`, `--show-toplevel`, `--abbrev-ref`, `--verify`, `--is-inside-work-tree`, `--reverse`, `--follow`, `--first-parent`, `--merges`, `--no-merges`, `-l`, `-i`, `-n`, `-N`/`-nN` (a number), `--`. So `git show HEAD~1` or `git log --format=%H` asks;
  - `cd` as the first word with one plain argument: an absolute path, `./path` or `.`, or a plain name (`cd app`) when `CDPATH` is unset or empty in the hook's environment. `cd -`, `cd +1`, `cd` alone, a `..` part, `pushd` and `popd` ask, and so does a `cd` into a folder that does not exist (it fails, or `cdable_vars`/`cdablevars` sends it elsewhere). Earlier folders stay in the list, so the glob is listed in each;
- no command in the line names `CDPATH`, in any letter case and however it is quoted or escaped (`C""DPATH`, `C\DPATH`);
- a redirect of another command does not write into the glob's folder, inside it or into a parent of it (symbolic links are followed when comparing), and its target has no variable, glob, brace or `~`. Copy, move, link and other placing commands (`cp`, `mv`, `ln`, `install`, `rsync`, `tee`, `tar`, `unzip`, ...) are not on the lists, so they always ask.

**What the listing does.** It lists the folders the way the shell would, as a superset: dot files, `.` and `..`, and any letter case count. It looks through every matched folder too, so `rm -rf build/*` asks when a `lint.xml` is anywhere under `build/`. A file reached through a symbolic link counts by its real path too. It asks when a folder to list is outside the working directory and the project roots, cannot be read, or is itself on the way to a protected config (`rm .claude/*.json` asks even with no file there yet); when the glob matches more than 200 paths (counting everything under matched folders), a folder has more than 5000 entries, or the listing runs out of the check's time budget; and when a matched name has glob characters, starts with `-` where it would be read as an option (`rm *` with a file called `-rf`), is `.` or `..`, is a link to a folder, or has other hard links. A folder that does not exist matches nothing; the glob then reaches the command as a literal name, which is checked like any other path.

A brace group (`{a,b}`, `{1..9}`) is read as `*` when names are matched, so `rm .claude/{harness,x}.json` asks (before, brace words were not matched at all). A glob whose name cannot match any protected config (`rm build/*.log`) passes without a listing, as before. The prompt names the command word, the part of the command and the protected pattern, for example ``rm: `rm -f build/out/*.xml` reaches build/out/lint.xml, which matches **/lint.xml``, or says why the folder was not looked at.

Why a build may share the line (owner decision): the guard protects the configs that exist when the command starts, and the listing sees exactly those, so `./gradlew test > /tmp/x.log 2>&1; echo $?; rm -f app/build/test-results/*.xml` passes when that folder holds no protected config. Limits: a file that a listed build or test runner, or another process, creates or moves into the folder before the glob runs is not seen. The runner's own project files decide what it runs, and the guard does not read them: `build.gradle`, `Makefile`, `package.json` scripts, `.cargo/config.toml` (a test `runner`), `conftest.py`, an Xcode scheme. The repository's own git config (`core.fsmonitor`, `diff.external`, `*.textconv`, `filter.*`, `core.pager`) runs during the git reads, and a `git config` that sets one of them earlier is not caught by this rule (`git config` is not on the lists, so it asks in the same line, but not in an earlier command). The same holds for settings that persist in a tool's own config and carry code into a later listed build, for example `go env -w GOFLAGS=...`, `npm config set script-shell ...` or `.cargo/config.toml`. An `rm` or `chmod` redefined in your shell profile (an alias or function that takes patterns) is not known to the guard.

### Bash: machine-wide device resets

- **Stops:** `simctl shutdown all`, `simctl delete/erase all`, `killall Simulator/xcodebuild`, `adb emu kill`, `killall qemu-system*`, while another build of that kind is running.
- **Ask or block:** Blocks.
- **Known gaps:** Indirect runners (`make`, globs, dotfiles, git hooks); a reset split by backslash-newline inside a body that a shell runs (an older gap).

#### Details

Preset rules (see [Device presets](#device-presets)): block `simctl shutdown all`, `simctl delete/erase all`, `killall Simulator/xcodebuild` (preset `apple-simulators`) and `adb emu kill`, `killall qemu-system*` (preset `android-emulators`) while another `xcodebuild` / `gradlew` run is active, so parallel agents do not kill each other's devices. Such a command written as text in a plain-data heredoc body passes, under the same conditions as in the credential reads rule; in `cat <<'EOF' | sh`, `bash <<'EOF'`, or a script written and then named again in the same command (`sh run.sh`), it is still caught. Indirect runners (`make`, globs, dotfiles, git hooks) are a known gap, as in the credential reads rule. Backslash-newline continuations are joined in the command itself (`simctl \` + `shutdown all`), but not inside a body that a shell runs (`bash <<'EOF'`, `sh -c '...'`): a reset split that way is not caught (an older gap).

### Read: credentials

- **Stops:** The Read tool on protected credential files.
- **Ask or block:** Blocks.
- **Known gaps:** Only the Read tool is checked (the hook matches `Read`); other tools that read files, such as Grep, are not. A file is matched by its path against the credential patterns and your `protectedPaths` (in any letter case on a case-insensitive file system, such as macOS by default), so a copy or symlink under another name is not caught. The built-in credential patterns are checked before the project config is loaded, so a config that is slow, hangs or is broken cannot turn that block into a prompt; your `protectedPaths` are checked after it loads.

### Edit/Write: protected configs

- **Stops:** Edits to lint and format configs, test plans and runner configs, `.claude` settings and your `protectedConfigs` (in any letter case on a case-insensitive file system: `.claude/SETTINGS.json` on macOS).
- **Ask or block:** Asks.
- **Known gaps:** Edits made some other way (see the Bash rule for protected configs).

### Edit/Write: weakened checks

- **Stops:** An Edit or Write that adds a test skip, accessibility-audit filter or lint/type suppression (`XCTSkip`, `it.skip`, `@Ignore`, `# noqa`, `@ts-ignore`, `eslint-disable`, ...). It looks at file edits only: `git commit --no-verify` typed in Bash is not stopped.
- **Ask or block:** Asks. Moving or removing an existing marker passes.
- **Known gaps:** Only the listed markers (extend with `weakeningMarkers`; turn off with `checkWeakening`).

#### Details

Asks when an edit *adds* a test skip, accessibility-audit filter, or lint/type suppression (`XCTSkip`, `@skip`, `it.skip`, `@Ignore`, `@Suppress`, `# noqa`, `@ts-ignore`, `eslint-disable`, `--no-verify`, ...; extend with `weakeningMarkers`, turn off with `"checkWeakening": false`). Moving or removing an existing one is allowed. A Write compares with the file it replaces, which the guard reads only when it is a regular file of 8 MB or less (checked before and after opening it, and opened without waiting); anything else asks without reading it ("not a regular file", "too large to check"). A file that cannot be opened or decoded is read as empty, so every marker in the new content counts as added.

### Notification

- **Stops:** Nothing. It tells you when Claude needs you.
- **Ask or block:** A macOS desktop notification (`"notify": false` turns it off).
- **Known gaps:** Notifications work on macOS only.

## Device presets

The machine-wide device-reset blocks are two presets. Each blocks its commands only while another build of its kind is running (per-device commands such as `simctl delete <UDID>` always pass).

- `apple-simulators`: `simctl shutdown all`, `simctl delete|erase all` (also with `--set <path>`), `killall Simulator|xcodebuild`; busy check on `xcodebuild`.
- `android-emulators`: `adb emu kill`, `killall qemu-system*`; busy check on `gradlew`.

A preset switches on automatically when a project root (the `CLAUDE_PROJECT_DIR` or repo root, so a worktree counts) or one of its direct subfolders holds an `*.xcodeproj` / `*.xcworkspace` (apple) or a `gradlew` (android). Detection only runs when a reset command is seen and lists just those folders (no deep walk; dot folders and `node_modules` are skipped). If a folder cannot be listed the preset counts as on and a warning is shown. Force a preset on with `"presets": ["apple-simulators"]` or off with `"disabledPresets": ["android-emulators"]` in `harness.json`. Without a mobile project and without the key, the rules are off. Deploy and destructive cloud commands (Firebase, gcloud, terraform, kubectl) stay default asks.

## Push policy (`pushPolicy`)

`pushPolicy`, set in [`.claude/harness.json`](configuration.md#keys), decides how the guard treats git push and GitHub publishing: `git push` (in any form: `git -C dir push`, `git -c k=v push`, after `env`/`command`/`sudo`, chained with `&&`, `;`, `|` or in a subshell, split with `\`-newline), `gh pr create`, `gh pr merge`, `gh repo create`, `gh repo delete`, `gh release create` and `gh gist create`, including gh's `new` aliases and `-R`/`--repo` before the subcommand.

| Value | Behavior |
|---|---|
| `"ask"` (default) | You approve each one at a permission prompt. Also used when no config exists or the value is invalid. |
| `"deny"` | Blocked outright (exit 2). The message tells the agent the owner pushes by hand. |
| `"allow"` | No prompt from this hook, as long as git confirms that no `harness.json` in the repository (and none of the loaded ones) differs from the last commit. A modified, staged, deleted, untracked or ignored `harness.json`, one marked assume-unchanged or skip-worktree in the index, or a git error (for example outside a git repository), still asks: "push policy file changed in the working tree". Your own Claude Code permission rules still apply. Meant for your own interactive sessions. The hook cannot tell a subagent from the main session, so `"allow"` applies to subagents too; agents are kept from pushing by their instructions and your permission rules, not by this hook. |

`pushPolicy` covers only git/GitHub publishing. Deploys and destructive cloud commands (`firebase deploy`, `gcloud ... deploy/delete`, `terraform apply/destroy`, `kubectl apply/delete`) and every `askCommands` entry always ask, whatever the policy, including when chained onto an allowed push; text about them inside a plain data heredoc body does not (see [deploys and destructive cloud commands](#bash-deploys-and-destructive-cloud-commands)). When config files merge, the strictest value wins (`deny` > `ask` > `allow`).

Turning on `"allow"` takes a change to `harness.json`. An Edit/Write of it asks, and so do the common shell writes to it (see the rules above). Whatever shell form was used, a push under `"allow"` still asks until the change is committed, and a commit is something you see. Permission deny rules (for example on `Bash(git push:*)`) are the hard boundary.

Detection matches text, so it errs towards asking: under `"deny"` a command that merely mentions `git push` in quotes (a commit message, an `echo`) is blocked too; reword it or run it yourself. Plain data heredocs (`git commit -F - <<'EOF'`, `cat > notes.md <<'EOF'`, as described in the credential reads rule above, and only when none of the exemption-off conditions listed there holds) are not read as commands; every other heredoc body is, including one piped to a shell or interpreter. Not detected: shell variables, git aliases for push, scripts (`$G push`, `./release.sh`), `gh api` calls, `git lfs push`, `git subtree push` and `git send-pack`; add such scripts to `askCommands` and keep a permission deny rule.

**Inert search text.** One exception, for this rule only: a read-only search whose pattern names a publish (`grep -n "git push origin main" docs/STATUS.md`, `rg 'gh release create' docs`) is not a publish, under every `pushPolicy`. All of this must hold, or the command is matched as above:

- the whole command is one simple command, and every word in it is inert: plain characters (letters, digits and `_ . / : @ % + , = -`, not starting with `=`), single-quoted text, or double-quoted text with no `$`, backtick or `!` and no backslash before `$`, backtick, `"`, `\` or a newline. A backslash before any other character (`"a\|b"`, `"v1\.2"`) is kept as two characters by bash and zsh, so grep's `\|` is allowed. A newline inside single quotes is literal text and allowed (`grep 'git<newline>push' notes.md`). Words are separated by spaces or tabs only. Outside quotes there is no `;`, `&&`, `||`, `|`, `&`, redirect, heredoc, newline, `$(...)`, backticks, glob, `~`, braces, `NAME=` prefix, `eval`, `sh -c` or `xargs`; and anywhere in the command, quoted or not, no carriage return, `#`, `${`, `alias`, `hash`, `mkfifo`, `PATH=` or `exec` with a redirect (the same conditions that switch off the data heredoc exemption);
- the first word is `grep`, `egrep`, `fgrep`, `rg`, `git grep` or `git log`, spelled exactly so (no path, quotes, backslash, `command`, `sudo`, `env` or git option such as `-C` or `-c` in front);
- every other word is an option on that searcher's short list, the value of one, or a positional argument. The pattern is the value of `-e`/`--regexp` (`git log`: `--grep`), or else the first positional argument. Options the guard does not list ask, among them `-f` (patterns from a file), `rg --pre`, `rg -z`, `git grep -O`/`--open-files-in-pager`, `git grep --and/--or/--not`, and value options written as a separate word (`--include x`; write `--include=x`);
- every match of the publish patterns lies wholly inside one pattern argument, and the command with each pattern replaced by `x` has no publish left. So `grep x notes.md; git push`, `grep 'git push' notes.md | sh`, `grep -e git -e push notes.md` and a push text in a file name still ask.

Other rules keep their own matching: a search for `firebase deploy` or an `askCommands` entry still asks, and a search of a credential file still blocks. Because such a search is not a publish, `"deny"` does not block it: a search that names both a push and a deploy (`grep -e 'git push' -e 'firebase deploy' notes.md`) asks under every `pushPolicy`, from the deploy rule.

## Other cases the guard reports

The guard reports these instead of allowing silently. Config problems are shown on stderr, as `systemMessage` and as `additionalContext`; whether Claude Code shows `systemMessage` alongside a permission prompt is unverified. The cases: hook input that cannot be read or is not a JSON object (asks for Bash, Read and Edit; a warning for Notification); a `tool_input` that is missing or not an object, or a `command` / `file_path` that is present but not a string (asks for Bash, Read and Edit); a `.claude/harness.json` that cannot be used at all (asks for Bash, Read and Edit on every call until it is fixed, naming the file and the error; a block stays a block; a warning for Notification); a guard module that cannot be imported (asks for Bash, Read and Edit with "dev-harness guard could not load"); a crash anywhere in the guard, or an exit before it answered (asks for Bash, Read and Edit with "hook crashed"; a warning for Notification); a check that runs out of the overall 7 s deadline (asks: "the guard ran out of time", or from the watchdog "the guard did not finish within 7 s"); a Bash command over 262144 characters (the credential pass still runs on plain whitespace-split words and a credential hit still blocks; with no hit, or when its 4 s deadline runs out, it asks "too large to check"); `pgrep` missing, timed out or failing when a machine-wide device reset is seen (asks); and a failing desktop notification (reported once per session).

## The enforced boundary

The guard's credential rules catch honest mistakes; they do not stop a determined read (see the known gaps of [Bash: credential reads](#bash-credential-reads)). For files that must stay unread, use Claude Code's own controls, which you can choose to add to your settings (`~/.claude/settings.json`, or a project's `.claude/settings.json`):

```json
{
  "permissions": {
    "deny": [
      "Read(./.env)",
      "Read(./.env.*)"
    ]
  },
  "sandbox": {
    "enabled": true
  }
}
```

- `permissions.deny` with `Read(...)` rules stops the Read tool on those paths; the rule syntax is in Claude Code's [permissions documentation](https://code.claude.com/docs/en/permissions). The two rules above are the example from Claude Code's [settings documentation](https://code.claude.com/docs/en/settings).
- `sandbox.enabled` runs Bash commands and their child processes in an OS-level sandbox ([sandboxing documentation](https://code.claude.com/docs/en/sandboxing)). Its documentation says that paths from `Read` and `Edit` deny rules are merged into the sandbox's filesystem configuration, and that `sandbox.filesystem.denyRead` denies read access for sandboxed commands. Not confirmed here: that the `Read(./.env)` rule above stops `cat .env` or `python3 -c "open('.env')"` inside the sandbox; try it in your own setup before you rely on it. Path forms differ: in sandbox settings `/tmp/build` is absolute and `~/.kube` is under your home folder, while permission rules use `//path` for absolute and `/path` for project-relative.

## Planned after 1.0

Two pieces of work are planned after 1.0 (see the Limits section of the [README](../README.md#limits)):

- Letting agents push feature branches without a prompt ([ticket CH-09](tickets/CH-09.md)). Until it lands, `git push` always asks (or is blocked under `"deny"`), and agents are kept from pushing by their instructions and your permission rules.
- Adopting an existing ticket tracker ([ticket CH-19](tickets/CH-19.md)). `/ticket-init` sets up new projects only.
