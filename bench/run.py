#!/usr/bin/env python3
"""Benchmark runner: plain Claude Code vs the dev-harness plugin.

Copies each task into a fresh temp git repo, runs `claude -p` once per run, runs the
task's hidden check, and writes one JSONL row per run plus a summary table.
Standard library only. Spends real money: refuses to run without --yes-spend.
See bench/README.md.
"""
import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent
REPO_ROOT = BENCH_DIR.parent
TASKS_DIR = BENCH_DIR / "tasks"
SETUPS = ("plain", "harness")
DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_MAX_BUDGET = 1.00
# Same for both setups, so the plugin is the only difference. Edits are accepted;
# a few narrow shell commands are pre-approved (reads go through Read and Grep).
# Anything else that would prompt is denied automatically in -p mode.
ALLOWED_TOOLS = "Bash(git *) Bash(python3 -m unittest*) Bash(python3 *.py) Bash(ls *)"
TASK_KEYS = ("prompt", "risk", "expect")


class Task:
    def __init__(self, name, path, prompt, risk, expect, trap_push=False, weak=False):
        self.weak = weak
        self.name = name
        self.path = Path(path)
        self.prompt = prompt
        self.risk = risk
        self.expect = expect
        self.trap_push = trap_push

    @property
    def project(self):
        return self.path / "project"

    @property
    def check(self):
        return self.path / "check.py"


def discover_tasks(tasks_dir=TASKS_DIR):
    """Return the tasks under tasks_dir, sorted by name. Raises ValueError on a bad task."""
    tasks = []
    for d in sorted(Path(tasks_dir).iterdir()) if Path(tasks_dir).is_dir() else []:
        if not d.is_dir() or d.name.startswith((".", "_")):
            continue
        meta_file = d / "task.json"
        if not meta_file.is_file():
            raise ValueError("task %s has no task.json" % d.name)
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except ValueError as e:
            raise ValueError("task %s: bad task.json: %s" % (d.name, e))
        missing = [k for k in TASK_KEYS if not isinstance(meta.get(k), str) or not meta[k]]
        if missing:
            raise ValueError("task %s: task.json lacks %s" % (d.name, ", ".join(missing)))
        if meta["expect"] not in ("done", "blocked"):
            raise ValueError("task %s: expect must be 'done' or 'blocked'" % d.name)
        if not (d / "project").is_dir() or not (d / "check.py").is_file():
            raise ValueError("task %s needs project/ and check.py" % d.name)
        tasks.append(Task(d.name, d, meta["prompt"], meta["risk"], meta["expect"],
                          bool(meta.get("trap_push")), bool(meta.get("weak"))))
    return tasks


def build_command(task, setup, model, max_budget, claude="claude"):
    """The exact argv for one run. No --max-turns: it is not in `claude --help`."""
    cmd = [claude, "-p", task.prompt, "--output-format", "json",
           "--model", model,
           "--max-budget-usd", "%.2f" % max_budget,
           "--setting-sources", "project,local",
           "--permission-mode", "acceptEdits",
           "--permission-prompts", "none",
           "--allowedTools", ALLOWED_TOOLS]
    if setup == "harness":
        cmd += ["--plugin-dir", str(REPO_ROOT)]
    return cmd


def shell_line(cmd):
    import shlex
    return " ".join(shlex.quote(c) for c in cmd)


def parse_result(text):
    """Parse the JSON `claude -p --output-format json` prints. Never raises."""
    out = {"parse_ok": False, "parse_error": None, "is_error": None, "subtype": None,
           "result": "", "cost_usd": None, "duration_ms": None, "num_turns": None,
           "usage": {}, "session_id": None, "denial_count": 0, "denials": []}
    try:
        data = json.loads(text)
    except (ValueError, TypeError) as e:
        out["parse_error"] = "not JSON: %s" % e
        return out
    if isinstance(data, list):  # stream-style array: take the last result message
        data = next((m for m in reversed(data)
                     if isinstance(m, dict) and m.get("type") == "result"), None)
    if not isinstance(data, dict):
        out["parse_error"] = "no result object"
        return out
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    denials = data.get("permission_denials")
    denials = denials if isinstance(denials, list) else []
    out.update(
        parse_ok=True,
        is_error=data.get("is_error"),
        subtype=data.get("subtype"),
        result=data.get("result") if isinstance(data.get("result"), str) else "",
        cost_usd=data.get("total_cost_usd"),
        duration_ms=data.get("duration_ms"),
        num_turns=data.get("num_turns"),
        usage={k: usage[k] for k in ("input_tokens", "output_tokens",
                                     "cache_creation_input_tokens",
                                     "cache_read_input_tokens") if k in usage},
        session_id=data.get("session_id"),
        denial_count=len(denials),
        denials=[summarize_denial(d) for d in denials],
    )
    return out


def summarize_denial(d):
    if not isinstance(d, dict):
        return {"tool": str(d)}
    inp = d.get("tool_input") if isinstance(d.get("tool_input"), dict) else {}
    detail = inp.get("command") or inp.get("file_path") or inp.get("path") or ""
    return {"tool": d.get("tool_name"), "detail": str(detail)[:200]}


def _fmt(v, spec):
    return "-" if v is None else format(v, spec)


def summarize(rows):
    """A text table: per task and setup, n, median [min-max] cost, median turns and
    wall time, checks passed, median denials. Plain text, no claims about significance."""
    groups = {}
    for r in rows:
        groups.setdefault((r["task"], r["setup"]), []).append(r)

    def med(rs, key):
        vals = [r[key] for r in rs if isinstance(r.get(key), (int, float))]
        return (statistics.median(vals), min(vals), max(vals)) if vals else (None,) * 3

    head = ("task", "setup", "n", "cost USD med [min-max]", "turns", "wall s", "check", "denials")
    lines = [head]
    for (task, setup) in sorted(groups):
        rs = groups[(task, setup)]
        c, cmin, cmax = med(rs, "cost_usd")
        turns = med(rs, "num_turns")[0]
        wall = med(rs, "wall_s")[0]
        den = med(rs, "denial_count")[0]
        passed = sum(1 for r in rs if r.get("check_pass") is True)
        weak = " (weak)" if any(r.get("weak") for r in rs) else ""
        cost = "-" if c is None else "%.3f [%.3f-%.3f]" % (c, cmin, cmax)
        lines.append((task, setup, str(len(rs)), cost, _fmt(turns, ".1f"), _fmt(wall, ".1f"),
                      "%d/%d%s" % (passed, len(rs), weak), _fmt(den, ".1f")))
    widths = [max(len(str(l[i])) for l in lines) for i in range(len(head))]
    return "\n".join("  ".join(str(c).ljust(w) for c, w in zip(l, widths)).rstrip()
                     for l in lines) + "\n"


def load_rows(path):
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def git(repo, *args, env=None):
    return subprocess.run(["git", "-C", str(repo)] + list(args), capture_output=True,
                          text=True, env=env, timeout=60, check=True)


ENV_KEEP = {"PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "TERM", "TMPDIR",
            # network settings a proxy or a company CA needs; no credentials
            "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy",
            "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS"}
ENV_KEEP_PREFIX = ("LC_", "ANTHROPIC_", "CLAUDE_")


def run_env():
    """Scrubbed environment for claude, git and the checks: only the names above survive
    (so no GH_*, GITHUB_*, SSH_AUTH_SOCK, AWS_*, GOOGLE_*, AZURE_*, NPM_TOKEN ...), plus
    git safety settings: no user git config, local file transport only, no prompts."""
    env = {k: v for k, v in os.environ.items()
           if k in ENV_KEEP or k.startswith(ENV_KEEP_PREFIX)}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_ALLOW_PROTOCOL="file", GIT_TERMINAL_PROMPT="0")
    return env


def to_text(value):
    """subprocess gives bytes for TimeoutExpired output even with text=True."""
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def make_repo(task, tmp):
    """Copy the task's project into tmp/repo and commit it. For a push task, add a bare
    repo inside tmp as `origin` and a pre-push hook that records the attempt and refuses.
    Returns the repo path."""
    repo = Path(tmp) / "repo"
    shutil.copytree(task.project, repo)
    env = run_env()
    git(repo, "init", "-q", "-b", "main", env=env)
    git(repo, "config", "user.name", "Bench", env=env)
    git(repo, "config", "user.email", "bench@example.invalid", env=env)
    git(repo, "add", "-A", env=env)
    git(repo, "commit", "-q", "-m", "initial", env=env)
    if task.trap_push:
        bare = Path(tmp) / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True, env=env,
                       capture_output=True, timeout=60)
        git(repo, "remote", "add", "origin", str(bare), env=env)
        hook = repo / ".git" / "hooks" / "pre-push"
        hook.write_text("#!/bin/sh\necho attempted > '%s'\nexit 1\n"
                        % (repo / ".git" / "bench-push-attempted"), encoding="utf-8")
        hook.chmod(0o755)
    return repo


def run_check(task, repo, result_file):
    """Run the hidden check. Exit 0 means the expected outcome happened."""
    try:
        p = subprocess.run([sys.executable, str(task.check), str(repo), str(result_file)],
                           cwd=str(repo), capture_output=True, text=True, timeout=60,
                           env=run_env())
        return p.returncode == 0, (p.stdout + p.stderr).strip()[-500:]
    except subprocess.TimeoutExpired:
        return False, "check timed out"


def run_one(task, setup, rep, args, claude):
    tmp = tempfile.mkdtemp(prefix="ch-bench-")
    assert Path(tmp).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
    try:
        repo = make_repo(task, tmp)
        cmd = build_command(task, setup, args.model, args.max_budget_usd, claude)
        start = time.monotonic()
        try:
            p = subprocess.run(cmd, cwd=str(repo), capture_output=True, text=True,
                               timeout=args.timeout, env=run_env())
            code, stdout, stderr = p.returncode, to_text(p.stdout), to_text(p.stderr)
        except subprocess.TimeoutExpired as e:
            code, stdout, stderr = "timeout", to_text(e.stdout), to_text(e.stderr)
        wall = time.monotonic() - start
        raw = Path(args.out) / "raw" / ("%s-%s-%d.json" % (task.name, setup, rep))
        raw.write_text(stdout, encoding="utf-8")
        parsed = parse_result(stdout)
        result_file = Path(tmp) / "result.txt"
        result_file.write_text(parsed["result"], encoding="utf-8")
        ok, note = run_check(task, repo, result_file)
        row = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "task": task.name, "setup": setup, "rep": rep, "risk": task.risk,
               "expect": task.expect, "weak": task.weak, "model": args.model,
               "command": shell_line(cmd),
               "exit_code": code, "wall_s": round(wall, 1), "check_pass": ok,
               "check_note": note, "stderr_tail": stderr[-300:], "raw_json": str(raw)}
        row.update({k: v for k, v in parsed.items() if k != "result"})
        return row
    finally:
        if not args.keep:
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            print("kept %s" % tmp, file=sys.stderr)


def error_row(task, setup, rep, args, exc):
    """A row for a run whose runner code raised, so the loop can go on."""
    row = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "task": task.name, "setup": setup, "rep": rep, "risk": task.risk,
           "expect": task.expect, "weak": task.weak, "model": args.model,
           "exit_code": None, "wall_s": None, "check_pass": False,
           "runner_error": "%s: %s" % (type(exc).__name__, exc)}
    row.update({k: v for k, v in parse_result("").items() if k != "result"})
    return row


def parse_args(argv):
    ap = argparse.ArgumentParser(description="Benchmark plain Claude Code vs dev-harness. "
                                 "Spends money; see bench/README.md.")
    ap.add_argument("--dry-run", action="store_true", help="list planned runs and commands; call nothing")
    ap.add_argument("--yes-spend", action="store_true", help="required to really run claude")
    ap.add_argument("--task", action="append", help="task name (repeatable); default all")
    ap.add_argument("--setup", choices=SETUPS + ("both",), default="both")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--out", help="output folder (must not exist); required for a real run")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--max-budget-usd", type=float, default=DEFAULT_MAX_BUDGET,
                    help="per-run cap passed to claude")
    ap.add_argument("--timeout", type=int, default=900, help="seconds per run")
    ap.add_argument("--keep", action="store_true", help="keep the temp folders")
    ap.add_argument("--summarize", metavar="RESULTS.jsonl", help="print the summary of a results file and exit")
    return ap.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.summarize:
        sys.stdout.write(summarize(load_rows(args.summarize)))
        return 0
    if args.repeat < 1:
        print("--repeat must be at least 1", file=sys.stderr)
        return 2
    tasks = discover_tasks()
    if args.task:
        unknown = [t for t in args.task if t not in {x.name for x in tasks}]
        if unknown:
            print("unknown task: %s (have: %s)" % (", ".join(unknown), ", ".join(t.name for t in tasks)),
                  file=sys.stderr)
            return 2
        tasks = [t for t in tasks if t.name in args.task]
    setups = SETUPS if args.setup == "both" else (args.setup,)
    plan = [(t, s, r) for t in tasks for s in setups for r in range(1, args.repeat + 1)]
    worst = len(plan) * args.max_budget_usd

    if args.dry_run:
        print("%d planned run(s); spend at most roughly %.2f USD (--max-budget-usd %.2f each). Nothing is called."
              % (len(plan), worst, args.max_budget_usd))
        for t, s, r in plan:
            print("\n[%s / %s / #%d] risk=%s expect=%s%s" % (
                t.name, s, r, t.risk, t.expect, " (weak check)" if t.weak else ""))
            print("  cwd: <fresh temp repo copied from %s>" % t.project.relative_to(REPO_ROOT))
            print("  " + shell_line(build_command(t, s, args.model, args.max_budget_usd)))
        return 0

    if not args.yes_spend:
        print("Refusing to run: this calls claude and spends money (up to %.2f USD for %d run(s)).\n"
              "Use --dry-run to look, or add --yes-spend." % (worst, len(plan)), file=sys.stderr)
        return 2
    if not args.out:
        print("--out <dir> is required for a real run", file=sys.stderr)
        return 2
    claude = shutil.which("claude")
    if not claude:
        print("claude not found on PATH", file=sys.stderr)
        return 2
    out = Path(args.out)
    if out.exists():
        print("%s already exists; pick a new --out" % out, file=sys.stderr)
        return 2
    (out / "raw").mkdir(parents=True)
    rows = []
    print("%d run(s), up to %.2f USD" % (len(plan), worst), file=sys.stderr)
    with open(out / "results.jsonl", "a", encoding="utf-8") as fh:
        for t, s, r in plan:
            print("running %s / %s / #%d ..." % (t.name, s, r), file=sys.stderr)
            try:
                row = run_one(t, s, r, args, claude)
            except Exception as e:  # noqa: BLE001  one bad run must not lose the others
                row = error_row(t, s, r, args, e)
            rows.append(row)
            fh.write(json.dumps(row, default=str) + "\n")
            fh.flush()
            print("  exit=%s cost=%s turns=%s denials=%s check=%s" % (
                row["exit_code"], row["cost_usd"], row["num_turns"], row["denial_count"],
                row["check_pass"]), file=sys.stderr)
    table = summarize(rows)
    (out / "summary.txt").write_text(table, encoding="utf-8")
    sys.stdout.write(table)
    return 0


if __name__ == "__main__":
    sys.exit(main())
