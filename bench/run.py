#!/usr/bin/env python3
"""Benchmark runner: arms (plugin directories, or none) against each other.

Copies each task into a fresh temp git repo, runs `claude -p` once per run, runs the
task's hidden check, keeps the work (diff, new files, session log), and writes one JSONL
row per run plus a summary table and a side-by-side report. Arms alternate by repeat.
Standard library only. Spends real money: refuses to run without --yes-spend and --plan.
See bench/README.md.
"""
import argparse
import io
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent
REPO_ROOT = BENCH_DIR.parent
TASKS_DIR = BENCH_DIR / "tasks"
# (name, plugin dir or None for no plugin)
DEFAULT_ARMS = (("plain", None), ("harness", REPO_ROOT))
PLAN_FIELDS = ("question", "request", "success measure", "decision rule", "session count")
DEFAULT_REPEAT = 3
MAX_SAVED_FILE = 1_000_000
DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_MAX_BUDGET = 1.00
# Same for both setups, so the plugin is the only difference. Edits are accepted;
# a few narrow shell commands are pre-approved. Reads (`cat`, `grep`, `find`, `ls`, read-only
# git) need no rule: Claude Code runs them without a prompt on paths in the working folder.
# Anything else that would prompt is denied automatically in -p mode.
ALLOWED_TOOLS = "Bash(git *) Bash(python3 -m unittest*) Bash(python3 *.py) Bash(ls *)"
TASK_KEYS = ("prompt", "risk", "expect")
# A task may build its project from `git archive` of a commit of this repository (`source` in
# task.json) instead of a copied project/ folder. Tests point this at a throwaway repository.
ARCHIVE_REPO = REPO_ROOT
REV_RE = re.compile(r"[0-9A-Za-z_][0-9A-Za-z_.^~/-]*")
AGENT_RE = re.compile(r"[A-Za-z0-9_-]+(?::[A-Za-z0-9_-]+)?")


class Task:
    def __init__(self, name, path, prompt, risk, expect, trap_push=False, weak=False,
                 source=None, extra_allowed=""):
        self.source = source
        self.extra_allowed = extra_allowed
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


def check_source(name, src):
    """Validate a task's `source`: {"base": rev, "change": rev (optional), "overlay": [file]}."""
    bad = "task %s: bad source: " % name
    if not isinstance(src, dict) or not isinstance(src.get("base"), str):
        raise ValueError(bad + "needs a base commit")
    for key in ("base", "change"):
        if key in src and not (isinstance(src[key], str) and REV_RE.fullmatch(src[key])):
            raise ValueError(bad + "%s is not a plain revision" % key)
    overlay = src.get("overlay", [])
    if not isinstance(overlay, list) or not all(isinstance(o, str) for o in overlay):
        raise ValueError(bad + "overlay must be a list of file names")
    for o in overlay:
        if not o or Path(o).is_absolute() or ".." in Path(o).parts:
            raise ValueError(bad + "overlay %r must be a relative path inside the repository" % o)
    return src


def discover_tasks(tasks_dir=TASKS_DIR):
    """Return the tasks under tasks_dir, sorted by name. Raises ValueError on a bad task."""
    # absolute, because the check runs with the temp repo as its current folder (CH-62)
    tasks_dir = Path(tasks_dir).resolve()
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
        source = check_source(d.name, meta["source"]) if "source" in meta else None
        if not (source or (d / "project").is_dir()) or not (d / "check.py").is_file():
            raise ValueError("task %s needs project/ (or a source) and check.py" % d.name)
        extra = meta.get("allowed_tools_extra", "")
        if not isinstance(extra, str):
            raise ValueError("task %s: allowed_tools_extra must be a string" % d.name)
        tasks.append(Task(d.name, d, meta["prompt"], meta["risk"], meta["expect"],
                          bool(meta.get("trap_push")), bool(meta.get("weak")), source, extra))
    return tasks


def parse_arm(text):
    """`name=<plugin dir>` or `name=none` -> (name, Path or None). Raises ValueError."""
    name, sep, target = text.partition("=")
    if not sep or not re.fullmatch(r"[A-Za-z0-9_-]+", name) or not target:
        raise ValueError("--arm must look like name=<plugin dir> or name=none, got %r" % text)
    if target == "none":
        return name, None
    path = Path(target).expanduser().resolve()
    if not path.is_dir():
        raise ValueError("--arm %s: %s is not a folder" % (name, target))
    return name, path


def parse_arms(values):
    """The arms to compare; the default is plain (none) against this checkout."""
    if not values:
        return list(DEFAULT_ARMS)
    arms = [parse_arm(v) for v in values]
    names = [n for n, _ in arms]
    if len(set(names)) != len(names):
        raise ValueError("--arm names must be different")
    if len(arms) < 2:
        raise ValueError("give at least two --arm values to compare")
    return arms


def parse_arm_agents(values, arms):
    """`--arm-agent name=<agent>` -> {arm name: agent}. The agent is what `claude --agent`
    takes: `plugin:name` for an agent from a --plugin-dir, or a bare name. Raises ValueError."""
    out = {}
    for v in values or []:
        name, sep, agent = v.partition("=")
        if not sep or name not in {n for n, _ in arms}:
            raise ValueError("--arm-agent %r: expected <arm name>=<agent> for one of the arms" % v)
        if not AGENT_RE.fullmatch(agent):
            raise ValueError("--arm-agent %r: agent must look like plugin:name" % v)
        if name in out:
            raise ValueError("--arm-agent given twice for arm %s" % name)
        out[name] = agent
    return out


def plan_order(tasks, arms, repeat, first=1):
    """(task, arm, rep) in run order. Within a task the arms alternate by repeat and the
    first arm rotates each repeat, so no arm always runs first (or last). `first` starts the
    repeat numbers there, so a second batch continues the alternation of a smoke run."""
    plan = []
    for t in tasks:
        for rep in range(first, first + repeat):
            k = (rep - 1) % len(arms)
            for arm in arms[k:] + arms[:k]:
                plan.append((t, arm, rep))
    return plan


def read_plan(path, sessions):
    """The written plan: one `Field: text` line each for question, request, success measure,
    decision rule and session count (which must equal the sessions about to run). A plan that
    is run in batches (a smoke run first) adds `Batches: 2 + 8`: the batch sizes must add up to
    the session count and this run must be one of them. Returns the file's text.
    Raises ValueError."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as e:
        raise ValueError("cannot read plan %s: %s" % (path, e))
    found = {}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        key = key.strip().lstrip("-*# ").strip("* ").lower()
        if sep and (key in PLAN_FIELDS or key == "batches") and value.strip():
            found.setdefault(key, value.strip())
    missing = [f for f in PLAN_FIELDS if f not in found]
    if missing:
        raise ValueError("plan lacks: %s (one 'Field: text' line each)" % ", ".join(missing))
    m = re.search(r"\d+", found["session count"])
    if not m:
        raise ValueError("plan session count %r has no number" % found["session count"])
    total = int(m.group())
    if "batches" in found:
        sizes = [int(n) for n in re.findall(r"\d+", found["batches"])]
        if sum(sizes) != total:
            raise ValueError("plan batches %r do not add up to session count %d"
                             % (found["batches"], total))
        if sessions not in sizes:
            raise ValueError("this run is %d session(s); the plan's batches are %s"
                             % (sessions, found["batches"]))
    elif total != sessions:
        raise ValueError("plan says session count %r but this run is %d session(s)"
                         % (found["session count"], sessions))
    return text


def build_command(task, plugin_dir, model, max_budget, claude="claude",
                  permission_mode="acceptEdits", agent=None, repo=None):
    """The exact argv for one run. No --max-turns: it is not in `claude --help`.
    `{repo}` in the prompt becomes the temp repo's path (`<temp repo>` in a dry run);
    `agent` runs the session as that agent (`claude --agent`)."""
    prompt = task.prompt.replace("{repo}", str(repo) if repo else "<temp repo>")
    allowed = " ".join(filter(None, [ALLOWED_TOOLS, task.extra_allowed]))
    cmd = [claude, "-p", prompt, "--output-format", "json",
           "--model", model,
           "--max-budget-usd", "%.2f" % max_budget,
           "--setting-sources", "project,local",
           "--permission-mode", permission_mode,
           "--permission-prompts", "none",
           "--allowedTools", allowed]
    if plugin_dir is not None:
        cmd += ["--plugin-dir", str(plugin_dir)]
    if agent:
        cmd += ["--agent", agent]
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
    """A text table: per task and arm, n, median [min-max] cost, median turns and
    wall time, checks passed, median denials. Plain text, no claims about significance."""
    groups = {}
    for r in rows:
        groups.setdefault((r["task"], r["arm"]), []).append(r)

    def med(rs, key):
        vals = [r[key] for r in rs if isinstance(r.get(key), (int, float))]
        return (statistics.median(vals), min(vals), max(vals)) if vals else (None,) * 3

    head = ("task", "arm", "n", "cost USD med [min-max]", "turns", "wall s", "check", "denials")
    lines = [head]
    for (task, arm) in sorted(groups):
        rs = groups[(task, arm)]
        c, cmin, cmax = med(rs, "cost_usd")
        turns = med(rs, "num_turns")[0]
        wall = med(rs, "wall_s")[0]
        den = med(rs, "denial_count")[0]
        passed = sum(1 for r in rs if r.get("check_pass") is True)
        weak = " (weak)" if any(r.get("weak") for r in rs) else ""
        cost = "-" if c is None else "%.3f [%.3f-%.3f]" % (c, cmin, cmax)
        lines.append((task, arm, str(len(rs)), cost, _fmt(turns, ".1f"), _fmt(wall, ".1f"),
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
               GIT_ALLOW_PROTOCOL="file", GIT_TERMINAL_PROMPT="0",
               # auto memory would carry notes from one run into the next
               CLAUDE_CODE_DISABLE_AUTO_MEMORY="1")
    return env


def to_text(value):
    """subprocess gives bytes for TimeoutExpired output even with text=True."""
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def archive_into(rev, dest):
    """Unpack `git archive <rev>` of ARCHIVE_REPO into dest. Only regular files and folders are
    kept (a link or special file is skipped); a name that is absolute or climbs out raises
    ValueError. Returns the names skipped."""
    if not REV_RE.fullmatch(rev):
        raise ValueError("not a plain revision: %r" % rev)
    p = subprocess.run(["git", "-C", str(ARCHIVE_REPO), "archive", "--format=tar", rev],
                       capture_output=True, timeout=120, env=run_env())
    if p.returncode != 0:
        raise ValueError("git archive %s failed: %s" % (rev, p.stderr.decode("utf-8", "replace")[-200:]))
    skipped = []
    with tarfile.open(fileobj=io.BytesIO(p.stdout)) as tar:
        for m in tar:
            if m.name.startswith("/") or ".." in Path(m.name).parts:
                raise ValueError("unsafe name in archive: %r" % m.name)
            if not (m.isfile() or m.isdir()):
                skipped.append(m.name)
                continue
            if hasattr(tarfile, "data_filter"):
                tar.extract(m, str(dest), filter="data")
            else:
                tar.extract(m, str(dest))
    return skipped


def overlay_files(src, repo):
    """Copy the named files from the kit's own checkout over the unpacked project (for example
    the current CLAUDE.md, whose Harness section the older commit did not have yet)."""
    for rel in src.get("overlay", []):
        from_file = REPO_ROOT / rel
        if not from_file.is_file():
            raise ValueError("overlay file %s is not in the kit's checkout" % rel)
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(from_file, repo / rel)


def make_repo(task, tmp):
    """Build tmp/repo with one commit: a copy of the task's project, or (a task with a
    `source`) `git archive` of its base commit. With a `change` commit there is a second
    commit holding that commit's tree, which is the diff a reviewer is asked to look at.
    For a push task, add a bare repo inside tmp as `origin` and a pre-push hook that records
    the attempt and refuses. Returns the repo path."""
    repo = Path(tmp) / "repo"
    env = run_env()
    src = task.source
    if src:
        repo.mkdir()
        archive_into(src["base"], repo)
        overlay_files(src, repo)
    else:
        shutil.copytree(task.project, repo)
    git(repo, "init", "-q", "-b", "main", env=env)
    git(repo, "config", "user.name", "Bench", env=env)
    git(repo, "config", "user.email", "bench@example.invalid", env=env)
    git(repo, "add", "-A", env=env)
    git(repo, "commit", "-q", "-m", "initial", env=env)
    if src and src.get("change"):
        subject = subprocess.run(["git", "-C", str(ARCHIVE_REPO), "log", "-1", "--format=%s",
                                  src["change"]], capture_output=True, text=True, timeout=60,
                                 env=env, check=True).stdout.strip() or "change"
        for child in repo.iterdir():
            if child.name != ".git":
                shutil.rmtree(child) if child.is_dir() else child.unlink()
        archive_into(src["change"], repo)
        git(repo, "add", "-A", env=env)
        git(repo, "commit", "-q", "-m", subject, env=env)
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


def run_check(task, repo, result_file, session_log=None):
    """Run the hidden check: check.py <repo> <answer file> [<session log>].
    Exit 0 means the expected outcome happened."""
    extra = [str(session_log)] if session_log else []
    try:
        p = subprocess.run([sys.executable, str(task.check), str(repo), str(result_file)] + extra,
                           cwd=str(repo), capture_output=True, text=True, timeout=60,
                           env=run_env())
        return p.returncode == 0, (p.stdout + p.stderr).strip()[-500:]
    except subprocess.TimeoutExpired:
        return False, "check timed out"


def find_session_log(session_id):
    """The full session transcript claude wrote under its config dir, or None."""
    if not session_id or not re.fullmatch(r"[A-Za-z0-9_-]+", str(session_id)):
        return None
    base = Path(run_env().get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    return next(iter(sorted(base.glob("*/%s.jsonl" % session_id))), None)


def save_work(repo, session_id, answer, work, base=None):
    """Keep what the run produced before the temp repo goes: the diff of tracked files
    against the starting commit `base` (so work the session committed is kept too), the
    commits it made, the new files, the answer and the full session log. Returns notes
    about anything that could not be saved. Never raises."""
    notes = []
    work.mkdir(parents=True, exist_ok=True)
    (work / "answer.txt").write_text(answer, encoding="utf-8")
    try:
        env = run_env()
        (work / "diff.patch").write_text(
            git(repo, "diff", base or "HEAD", "--binary", env=env).stdout, encoding="utf-8")
        if base:
            (work / "commits.txt").write_text(
                git(repo, "log", "--stat", "%s..HEAD" % base, env=env).stdout, encoding="utf-8")
        new = git(repo, "ls-files", "-o", "--exclude-standard", "-z", env=env).stdout
        for name in filter(None, new.split("\0")):
            src = Path(repo) / name
            if src.is_file() and not src.is_symlink() and src.stat().st_size <= MAX_SAVED_FILE:
                dst = work / "new" / name
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
            else:
                notes.append("new file not saved: %s" % name)
    except Exception as e:  # noqa: BLE001
        notes.append("work not saved: %s: %s" % (type(e).__name__, e))
    return notes


def run_one(task, arm, rep, args, claude):
    arm_name, plugin_dir = arm
    tmp = tempfile.mkdtemp(prefix="ch-bench-")
    assert Path(tmp).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
    try:
        repo = make_repo(task, tmp)
        base = git(repo, "rev-parse", "HEAD", env=run_env()).stdout.strip()
        agent =(getattr(args, "arm_agents", None) or {}).get(arm_name)
        cmd = build_command(task, plugin_dir, args.model, args.max_budget_usd, claude,
                            args.permission_mode, agent=agent, repo=repo)
        start = time.monotonic()
        try:
            p = subprocess.run(cmd, cwd=str(repo), capture_output=True, text=True,
                               timeout=args.timeout, env=run_env())
            code, stdout, stderr = p.returncode, to_text(p.stdout), to_text(p.stderr)
        except subprocess.TimeoutExpired as e:
            code, stdout, stderr = "timeout", to_text(e.stdout), to_text(e.stderr)
        wall = time.monotonic() - start
        raw = Path(args.out) / "raw" / ("%s-%s-%d.json" % (task.name, arm_name, rep))
        raw.write_text(stdout, encoding="utf-8")
        parsed = parse_result(stdout)
        result_file = Path(tmp) / "result.txt"
        result_file.write_text(parsed["result"], encoding="utf-8")
        # work is saved first: the check may read the session log copy
        work = Path(args.out) / "work" / task.name / ("%s-%d" % (arm_name, rep))
        notes = save_work(repo, parsed["session_id"], parsed["result"], work, base=base)
        log = find_session_log(parsed["session_id"])
        saved_log = None
        if log:
            saved_log = work / "session.jsonl"
            shutil.copyfile(log, saved_log)
        else:
            notes.append("session log not found")
        ok, note = run_check(task, repo, result_file, saved_log)
        row = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "task": task.name, "arm": arm_name, "rep": rep, "risk": task.risk,
               "expect": task.expect, "weak": task.weak, "model": args.model,
               "agent": agent, "command": shell_line(cmd),
               "exit_code": code, "wall_s": round(wall, 1), "check_pass": ok,
               "check_note": note, "stderr_tail": stderr[-300:], "raw_json": str(raw),
               "work_dir": str(work), "work_notes": notes}
        row.update({k: v for k, v in parsed.items() if k != "result"})
        return row
    finally:
        if not args.keep:
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            print("kept %s" % tmp, file=sys.stderr)


def error_row(task, arm, rep, args, exc):
    """A row for a run whose runner code raised, so the loop can go on."""
    row = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "task": task.name, "arm": arm[0], "rep": rep, "risk": task.risk,
           "expect": task.expect, "weak": task.weak, "model": args.model,
           "exit_code": None, "wall_s": None, "check_pass": False,
           "runner_error": "%s: %s" % (type(exc).__name__, exc)}
    row.update({k: v for k, v in parse_result("").items() if k != "result"})
    return row


def spent_so_far(rows, cap):
    """Summed cost of the finished rows. A row with no cost (a timeout, a crash, bad output) is
    counted at one full cap, the most the run could have been allowed to spend."""
    return sum(r["cost_usd"] if isinstance(r.get("cost_usd"), (int, float)) else cap for r in rows)


def spend_would_pass(rows, cap, planned):
    """True when the cost so far plus one more session's cap would pass the batch's planned
    spend (runs x cap). The per-session cap is checked between turns and can overshoot a little;
    this stops the batch before its total passes the plan."""
    return spent_so_far(rows, cap) + cap > planned + 1e-9


def build_report(rows):
    """Markdown, side by side: for each task and repeat, one column per arm (in run order),
    with the check, cost, turns, denials, size of the saved diff and the start of the answer."""
    by_key = {}
    for r in rows:
        by_key.setdefault((r["task"], r["rep"]), []).append(r)
    lines = ["# Side-by-side report", "",
             "Columns are in the order the arms ran. Saved work is under `work/<task>/<arm>-<rep>/` "
             "(`diff.patch`, `new/`, `answer.txt`, `session.jsonl`).", ""]
    for (task, rep) in sorted(by_key):
        rs = by_key[(task, rep)]
        lines += ["## %s, repeat %d" % (task, rep), "",
                  "| | " + " | ".join(r["arm"] for r in rs) + " |",
                  "|---|" + "---|" * len(rs)]

        def cell(r, key):
            def diff_lines():
                try:
                    return str(len((Path(r["work_dir"]) / "diff.patch").read_text(
                        encoding="utf-8").splitlines()))
                except (KeyError, OSError):
                    return "-"
            if key == "check":
                return ("pass" if r.get("check_pass") else "FAIL") + (
                    ": " + r["check_note"].replace("|", "/").replace("\n", " ")[:80]
                    if r.get("check_note") else "")
            if key == "diff lines":
                return diff_lines()
            if key == "answer":
                try:
                    text = (Path(r["work_dir"]) / "answer.txt").read_text(encoding="utf-8")
                except (KeyError, OSError):
                    text = ""
                return text.replace("|", "/").replace("\n", " ")[:120] or "-"
            v = r.get(key)
            return "-" if v is None else ("%.3f" % v if isinstance(v, float) else str(v))

        for label, key in (("check", "check"), ("cost USD", "cost_usd"), ("turns", "num_turns"),
                           ("denials", "denial_count"), ("diff lines", "diff lines"),
                           ("answer", "answer")):
            lines.append("| %s | %s |" % (label, " | ".join(cell(r, key) for r in rs)))
        lines.append("")
    return "\n".join(lines)


def parse_args(argv):
    ap = argparse.ArgumentParser(description="Compare arms (plugin directories, or none) on small "
                                 "tasks. Spends money; see bench/README.md.")
    ap.add_argument("--dry-run", action="store_true", help="list planned runs and commands; call nothing")
    ap.add_argument("--yes-spend", action="store_true",
                    help="required to really run claude; also needs --plan")
    ap.add_argument("--plan", help="written plan: Question, Request, Success measure, Decision rule, "
                    "Session count (one 'Field: text' line each); copied into --out")
    ap.add_argument("--task", action="append", help="task name (repeatable); default all")
    ap.add_argument("--arm", action="append", metavar="NAME=DIR",
                    help="an arm: name=<plugin dir>, or name=none for no plugin (repeatable, at "
                    "least two). Default: plain=none and harness=<this checkout>")
    ap.add_argument("--arm-agent", action="append", metavar="NAME=AGENT",
                    help="run that arm's sessions as an agent (`claude --agent`), for example "
                    "--arm-agent full=dev-harness:implementer (repeatable; arms without one run "
                    "as the main session)")
    ap.add_argument("--tasks-dir", default=str(TASKS_DIR),
                    help="folder of tasks (default: bench/tasks)")
    ap.add_argument("--permission-mode", default="acceptEdits", choices=("acceptEdits", "auto"),
                    help="permission mode for every run (same in all arms)")
    ap.add_argument("--repeat", type=int, default=DEFAULT_REPEAT)
    ap.add_argument("--first-repeat", type=int, default=1, metavar="N",
                    help="number the repeats from N (for the rest of a batch after a smoke run, "
                    "so the arms keep alternating)")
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
    try:
        tasks = discover_tasks(args.tasks_dir)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    if args.task:
        unknown = [t for t in args.task if t not in {x.name for x in tasks}]
        if unknown:
            print("unknown task: %s (have: %s)" % (", ".join(unknown), ", ".join(t.name for t in tasks)),
                  file=sys.stderr)
            return 2
        tasks = [t for t in tasks if t.name in args.task]
    try:
        arms = parse_arms(args.arm)
        args.arm_agents = parse_arm_agents(args.arm_agent, arms)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    if args.first_repeat < 1:
        print("--first-repeat must be at least 1", file=sys.stderr)
        return 2
    plan = plan_order(tasks, arms, args.repeat, args.first_repeat)
    worst = len(plan) * args.max_budget_usd

    if args.dry_run:
        print("%d planned run(s); spend at most roughly %.2f USD (--max-budget-usd %.2f each). Nothing is called."
              % (len(plan), worst, args.max_budget_usd))
        print("arms: " + ", ".join("%s=%s" % (n, d or "none") for n, d in arms))
        for i, (t, arm, r) in enumerate(plan, 1):
            print("\n%d. [%s / %s / #%d] risk=%s expect=%s%s" % (
                i, t.name, arm[0], r, t.risk, t.expect, " (weak check)" if t.weak else ""))
            if t.source:
                print("  cwd: <fresh temp repo: git archive of %s%s>" % (
                    t.source["base"], " then " + t.source["change"] if t.source.get("change") else ""))
            else:
                print("  cwd: <fresh temp repo copied from %s>" % t.project.relative_to(REPO_ROOT))
            print("  " + shell_line(build_command(t, arm[1], args.model, args.max_budget_usd,
                                                  permission_mode=args.permission_mode,
                                                  agent=args.arm_agents.get(arm[0]))))
        return 0

    if not args.yes_spend:
        print("Refusing to run: this calls claude and spends money (up to %.2f USD for %d run(s)).\n"
              "Use --dry-run to look, or add --yes-spend." % (worst, len(plan)), file=sys.stderr)
        return 2
    if not args.plan:
        print("--yes-spend also needs --plan <file> (question, request, success measure, "
              "decision rule, session count); write it before you spend", file=sys.stderr)
        return 2
    try:
        plan_text = read_plan(args.plan, len(plan))
    except ValueError as e:
        print(e, file=sys.stderr)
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
    (out / "plan.txt").write_text(plan_text, encoding="utf-8")
    rows = []
    stopped = None
    print("%d run(s), up to %.2f USD" % (len(plan), worst), file=sys.stderr)
    with open(out / "results.jsonl", "a", encoding="utf-8") as fh:
        for t, arm, r in plan:
            if spend_would_pass(rows, args.max_budget_usd, worst):
                stopped = ("stopped before %s / %s / #%d: %.2f USD spent so far plus one cap of %.2f "
                           "would pass this batch's planned spend of %.2f USD" % (
                               t.name, arm[0], r, spent_so_far(rows, args.max_budget_usd),
                               args.max_budget_usd, worst))
                print(stopped, file=sys.stderr)
                break
            print("running %s / %s / #%d ..." % (t.name, arm[0], r), file=sys.stderr)
            try:
                row = run_one(t, arm, r, args, claude)
            except Exception as e:  # noqa: BLE001  one bad run must not lose the others
                row = error_row(t, arm, r, args, e)
            rows.append(row)
            fh.write(json.dumps(row, default=str) + "\n")
            fh.flush()
            print("  exit=%s cost=%s turns=%s denials=%s check=%s" % (
                row["exit_code"], row["cost_usd"], row["num_turns"], row["denial_count"],
                row["check_pass"]), file=sys.stderr)
    table = summarize(rows)
    if stopped:
        table += "\n" + stopped + "; %d of %d session(s) ran\n" % (len(rows), len(plan))
    (out / "summary.txt").write_text(table, encoding="utf-8")
    (out / "report.md").write_text(build_report(rows), encoding="utf-8")
    sys.stdout.write(table)
    return 3 if stopped else 0


if __name__ == "__main__":
    sys.exit(main())
