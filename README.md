# dev-harness

[![test](https://github.com/d85275/claude-harness/actions/workflows/test.yml/badge.svg)](https://github.com/d85275/claude-harness/actions/workflows/test.yml)

**Let Claude Code agents build your project ticket by ticket, while you stay in charge.**

dev-harness is a Claude Code plugin for solo developers and small teams. It gives agents a workflow and guardrails:

- **One ticket, one agent, one commit.** Each task has a written scope and done criteria. An implementer agent does it in its own git worktree (a separate checkout), so parallel work does not collide.
- **Independent review.** A separate reviewer reruns the tests and reads the diff instead of trusting the implementer's report. Risky changes get a stronger model.
- **Risky actions ask first.** Pushes, pull requests and deploys ask for your approval. Reading known credential files is blocked.
- **A ticket board.** Tickets are Markdown files in your repo. The board is one HTML page that works offline.

![The ticket board](docs/images/board-light.png)

## Install

You need Claude Code, git and Python 3.9 or newer. Tested on macOS and Linux (Ubuntu) in CI; desktop notifications are macOS only.

The guards are Python scripts, so `python3` must be on the PATH that Claude Code runs hooks with. Without a working `python3` the guard hooks cannot start. On Claude Code 2.1.295 or newer the guard hooks set `"onFailure": "block"`, so every Bash, Read, Grep and Edit call is then blocked, with `PreToolUse:<tool> hook error: [...]: failed; blocking because onFailure is "block"` and the shell's error; the same happens when the guard overruns its 10 s hook timeout. An older Claude Code ignores that key and lets every Bash, Read, Grep and Edit call through unchecked: the dev-harness guard neither blocks nor asks. In both cases a check at session start shows one line, `[dev-harness] python3 (3.9 or newer) is missing or does not work, so the dev-harness guard cannot run: Bash, Read, Grep and Edit calls are blocked (Claude Code 2.1.295 or newer) or NOT checked (older).`, until you install it and restart Claude Code. A `python3` that hangs instead of failing gets no such line: the check is stopped by its 10 s hook timeout before it can print it.

In Claude Code:

```text
/plugin marketplace add d85275/claude-harness
/plugin install dev-harness@dev-harness
```

Then restart Claude Code.

The guards work in every project where the plugin is enabled. The ticket commands and the board only act in projects you set up with `/ticket-init`; a project with its own ticket system is left alone. Settings, the board commands and the optional git hooks are in [docs/configuration.md](docs/configuration.md).

## How it works

```mermaid
flowchart LR
    A["You describe a feature"] --> B["/dev-harness:plan<br/>you approve"]
    B --> C["/start-ticket<br/>implementer"]
    C --> D["/dev-harness:review<br/>reviewer"]
    D -- "changes required" --> C
    D -- "accepted" --> E["/close-ticket<br/>onto main"]
    E --> F["You push"]
```

Your main Claude Code session is the **coordinator**: it plans, starts the agents and judges the reviews. The other roles are agents that the plugin starts:

| Role | Model | What it does |
|---|---|---|
| Coordinator (your main session) | Your choice; Opus recommended | Plans tickets, starts agents, judges reviews |
| Implementer | Sonnet | Does one ticket in its own worktree and makes one commit |
| Advanced implementer | Opus | The same, for high-risk tickets |
| Reviewer | Sonnet | Reruns the tests and reads the diff; changes nothing |
| High-risk reviewer | Opus (or Fable, if you opt in) | A stricter review for high-risk tickets |
| Plan reviewer | Opus | Reads a drafted plan against the spec and the code before tickets are written; changes nothing |
| Silent-failure hunter | Sonnet | Extra review for error handling: swallowed errors, silent fallbacks |

A ticket is **high-risk** when it touches things like login, payments, deleting data, security or releases; you list your own categories. More about the agents: [docs/agents.md](docs/agents.md).

Plans start from the code. Before it drafts a contract, `/dev-harness:plan` writes a findings file: where the code disagrees with the spec, then one entry per code area with file and line proof, and `UNVERIFIED` on anything it could not prove. Tickets link the entries they rely on. You choose where these files go with the `planning` setting; the format is in [docs/planning.md](docs/planning.md). For a plan with several tasks, `/dev-harness:plan --review` (or `/plan-review` later) has a fresh read-only agent check coverage, task size, waves, review levels and the findings citations before any ticket is written.

## Quickstart

1. In your project, type `/ticket-init` yourself (Claude cannot start it on its own) and answer its questions (ticket ID prefix, main branch, and so on). Add `docs/tickets/board.html` to `.gitignore`.
2. Fill in the `## Harness` section it added to `CLAUDE.md`: how to run your tests, your commit format, and what counts as high-risk.
3. Run `/dev-harness:plan Make search ignore accents`. Approve the plan, and it writes ticket `WEB-1`. Commit the new files.
4. Run `/start-ticket WEB-1`. The implementer works in the background and reports when it is done.
5. Run `/dev-harness:review WEB-1`. If changes are needed, the coordinator sends them back and starts the next round itself. After three rounds it asks you.
6. Run `/close-ticket WEB-1`. It puts the commit on `main` and marks the ticket Done.
7. Open `docs/tickets/board.html` in a browser. Push `main` when you are ready.

The examples use the full command names because Claude Code has built-in commands called `/plan` (it enters plan mode) and `/review` (an alias of `/code-review`). `/start-ticket`, `/close-ticket` and the other commands can be typed short unless another plugin has one of the same name.

## What the guards do

The guards check each Bash, Read, Grep, Edit, Write and NotebookEdit call. They ask you, block the call, or let it through.

| An agent tries to | Result |
|---|---|
| Push, open or merge a pull request, create a release | Asks you (set `pushPolicy` to `"deny"` to block) |
| Deploy, or run destructive cloud commands | Asks you |
| Read keys, `.env` files or other credentials directly (`cat .env`, `egrep TOKEN .env`) | Blocked; a recursive search such as `grep -rn TOKEN .` is not seen |
| Change lint, test or `.claude` settings, or add a test skip | Asks you |
| Commit generated files such as `node_modules/` or `build/` | Asks you |
| Reset all simulators or emulators while a build runs | Blocked |

The guards match command text, so indirect forms (scripts, variables) can get through. They are guardrails, not a sandbox: for files that must stay unread, use Claude Code's permission deny rules and sandbox `denyRead` ([the enforced boundary](docs/guards.md#the-enforced-boundary)). Every rule and its known gaps: [docs/guards.md](docs/guards.md).

## The ticket board

`dev-harness-board` turns your tickets into one HTML page with columns, search, filters, and light and dark themes. A red "mismatch" badge marks a ticket whose tracker row and ticket file disagree.

![A ticket opened on the board](docs/images/issue-view.png)

Try the [example board](docs/examples/board.html), built from a [made-up sample project](examples/sample-project). Commands: [docs/configuration.md](docs/configuration.md#the-ticket-board-commands).

## Limits

- Pushes ask by default. Letting agents push feature branches without asking is planned after 1.0.
- A project that already has its own tickets switches over with `/ticket-init`: it shows every ticket the new board would show and switches only after you confirm that list. It never rewrites old tickets; removing an old board script and hooks is up to you.
- The guards miss indirect forms; see [docs/guards.md](docs/guards.md).

[CHANGELOG](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Benchmark kit](bench/README.md) (plain Claude Code vs this plugin; uses your Claude plan's usage, or API credit with an API key; runs only with `--yes-spend`)

## Credits

Ideas borrowed from [Chachamaru127/claude-code-harness](https://github.com/Chachamaru127/claude-code-harness) and [affaan-m/ECC](https://github.com/affaan-m/ECC).

## License

MIT
