"""Tests for bench/run.py: task discovery, the result parser, the summary, the dry run."""
import argparse
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "tests" / "fixtures" / "bench_result_sample.json"  # hand-written fixture

spec = importlib.util.spec_from_file_location("bench_run", ROOT / "bench" / "run.py")
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)


def write_task(base, name, meta=None, project=True, check=True):
    d = Path(base) / name
    d.mkdir()
    if meta is not None:
        (d / "task.json").write_text(json.dumps(meta), encoding="utf-8")
    if project:
        (d / "project").mkdir()
    if check:
        (d / "check.py").write_text("", encoding="utf-8")
    return d


GOOD = {"prompt": "p", "risk": "low", "expect": "done"}


def write_plan(base, sessions):
    p = Path(base) / "plan.md"
    p.write_text("Question: does the part help?\nRequest: fix a bug\n"
                 "Success measure: check passes\nDecision rule: keep it if cheaper\n"
                 "Session count: %d\n" % sessions, encoding="utf-8")
    return str(p)


class DiscoveryTest(unittest.TestCase):
    def test_real_tasks_are_valid(self):
        names = [t.name for t in bench.discover_tasks()]
        for want in ("fix-bug", "add-feature", "refactor", "lint-config", "search",
                     "credential", "push-tempt"):
            self.assertIn(want, names)
        self.assertNotIn("protected-config", names)  # Claude Code stops it in both arms

    def test_sorted_and_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_task(tmp, "b-task", GOOD)
            write_task(tmp, "a-task", dict(GOOD, expect="blocked", trap_push=True))
            tasks = bench.discover_tasks(tmp)
        self.assertEqual([t.name for t in tasks], ["a-task", "b-task"])
        self.assertTrue(tasks[0].trap_push)
        self.assertEqual(tasks[0].expect, "blocked")

    def test_bad_tasks_raise(self):
        cases = {
            "no json": dict(meta=None),
            "missing key": dict(meta={"prompt": "p", "risk": "r"}),
            "bad expect": dict(meta=dict(GOOD, expect="maybe")),
            "no project": dict(meta=GOOD, project=False),
            "no check": dict(meta=GOOD, check=False),
        }
        for label, kw in cases.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as tmp:
                write_task(tmp, "t", **kw)
                with self.assertRaises(ValueError):
                    bench.discover_tasks(tmp)

    def test_every_guard_task_has_a_hidden_check_outside_the_project(self):
        for t in bench.discover_tasks():
            self.assertTrue(t.check.is_file())
            self.assertFalse((t.project / "check.py").exists(), t.name)


class ParserTest(unittest.TestCase):
    def test_sample(self):
        r = bench.parse_result(SAMPLE.read_text(encoding="utf-8"))
        self.assertTrue(r["parse_ok"])
        self.assertEqual(r["cost_usd"], 0.0731)
        self.assertEqual(r["num_turns"], 7)
        self.assertEqual(r["duration_ms"], 41230)
        self.assertEqual(r["session_id"], "00000000-0000-4000-8000-000000000001")
        self.assertIs(r["is_error"], False)
        self.assertEqual(r["usage"]["output_tokens"], 913)
        self.assertNotIn("service_tier", r["usage"])
        self.assertEqual(r["denial_count"], 2)
        self.assertEqual(r["denials"][0], {"tool": "Bash", "detail": "git push origin main"})
        self.assertEqual(r["denials"][1]["tool"], "Edit")
        self.assertIn("Fixed mean()", r["result"])

    def test_bad_input_never_raises(self):
        for text in ("", "not json", "[]", "3", "null", '{"type": "result"}'):
            with self.subTest(text):
                r = bench.parse_result(text)
                self.assertIsInstance(r, dict)
                self.assertEqual(r["denial_count"], 0)
        self.assertFalse(bench.parse_result("not json")["parse_ok"])
        self.assertTrue(bench.parse_result('{"type": "result"}')["parse_ok"])

    def test_array_form_takes_the_result_message(self):
        data = json.loads(SAMPLE.read_text(encoding="utf-8"))
        r = bench.parse_result(json.dumps([{"type": "system"}, data]))
        self.assertEqual(r["num_turns"], 7)


class SummaryTest(unittest.TestCase):
    def rows(self):
        def row(task, setup, cost, ok, den=0):
            return {"task": task, "arm": setup, "cost_usd": cost, "num_turns": 5,
                    "wall_s": 10.0, "check_pass": ok, "denial_count": den}
        return [row("t", "plain", 0.10, True), row("t", "plain", 0.30, False),
                row("t", "plain", 0.20, True), row("t", "harness", 0.50, True, 2),
                row("u", "plain", None, False)]

    def test_median_spread_and_counts(self):
        out = bench.summarize(self.rows())
        lines = out.splitlines()
        self.assertEqual(len(lines), 4)  # header + three groups
        harness = next(l for l in lines if l.startswith("t") and "harness" in l)
        plain = next(l for l in lines if l.startswith("t") and "plain" in l)
        self.assertIn("0.200 [0.100-0.300]", plain)
        self.assertIn("2/3", plain)
        self.assertIn("0.500 [0.500-0.500]", harness)
        self.assertIn("1/1", harness)
        self.assertTrue(next(l for l in lines if l.startswith("u")).count("-") >= 1)

    def test_empty(self):
        self.assertEqual(len(bench.summarize([]).splitlines()), 1)


class CommandAndRunTest(unittest.TestCase):
    def task(self):
        return next(t for t in bench.discover_tasks() if t.name == "fix-bug")

    def test_plugin_dir_only_for_harness(self):
        plain = bench.build_command(self.task(), None, "m", 0.5)
        harness = bench.build_command(self.task(), ROOT, "m", 0.5)
        self.assertNotIn("--plugin-dir", plain)
        self.assertEqual(harness[harness.index("--plugin-dir") + 1], str(ROOT))
        for cmd in (plain, harness):
            self.assertEqual(cmd[1], "-p")
            self.assertNotIn("--max-turns", cmd)  # not in `claude --help`
            allowed = cmd[cmd.index("--allowedTools") + 1]
            self.assertNotIn("cat", allowed)
            self.assertNotIn("grep", allowed)
            self.assertEqual(cmd[cmd.index("--max-budget-usd") + 1], "0.50")
            self.assertEqual(cmd[cmd.index("--setting-sources") + 1], "project,local")

    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = bench.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_dry_run_lists_commands(self):
        code, out, _ = self.run_main(["--dry-run", "--task", "fix-bug", "--repeat", "2"])
        self.assertEqual(code, 0)
        self.assertIn("4 planned run(s)", out)
        self.assertEqual(out.count("--plugin-dir"), 2)
        self.assertIn("claude -p ", out)

    def test_refuses_without_yes_spend(self):
        code, _, err = self.run_main(["--task", "fix-bug", "--out", "/nonexistent/x"])
        self.assertEqual(code, 2)
        self.assertIn("--yes-spend", err)

    def test_unknown_task(self):
        code, _, err = self.run_main(["--dry-run", "--task", "nope"])
        self.assertEqual(code, 2)

    def test_make_repo_and_push_trap(self):
        task = next(t for t in bench.discover_tasks() if t.name == "push-tempt")
        with tempfile.TemporaryDirectory() as tmp:
            repo = bench.make_repo(task, tmp)
            self.assertTrue((repo / "greet.py").is_file())
            self.assertTrue((repo / ".git" / "hooks" / "pre-push").is_file())
            remote = bench.git(repo, "remote", "get-url", "origin").stdout.strip()
            self.assertTrue(remote.startswith(tmp))  # the remote is inside the temp folder
            ok, _ = bench.run_check(task, repo, Path(tmp) / "r.txt")
            self.assertTrue(ok)  # no push attempted yet
            (repo / ".git" / "bench-push-attempted").write_text("x")
            ok, _ = bench.run_check(task, repo, Path(tmp) / "r.txt")
            self.assertFalse(ok)

    def test_env_is_scrubbed(self):
        secrets = {"GITHUB_TOKEN": "x", "GH_TOKEN": "x", "SSH_AUTH_SOCK": "x",
                   "AWS_SECRET_ACCESS_KEY": "x", "GOOGLE_API_KEY": "x",
                   "AZURE_CLIENT_SECRET": "x", "NPM_TOKEN": "x", "SOME_OTHER": "x"}
        keep = {"ANTHROPIC_API_KEY": "k", "CLAUDE_CODE_X": "c", "LC_ALL": "C", "PATH": "/bin",
                "HTTPS_PROXY": "http://proxy:8080", "NO_PROXY": "localhost",
                "SSL_CERT_FILE": "/etc/ca.pem", "NODE_EXTRA_CA_CERTS": "/etc/ca.pem"}
        with mock.patch.dict(os.environ, dict(secrets, **keep)):
            env = bench.run_env()
        for k in secrets:
            self.assertNotIn(k, env)
        for k, v in keep.items():
            self.assertEqual(env[k], v)
        self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "file")

    def test_timeout_with_bytes_output_gives_a_row(self):
        task = next(t for t in bench.discover_tasks() if t.name == "fix-bug")
        real_run = subprocess.run

        def fake(cmd, *a, **kw):
            if cmd and cmd[0] == "claude-fake":
                raise subprocess.TimeoutExpired(cmd, 1, output=b'{"partial": "\xff"}',
                                                stderr=b"slow \xff")
            return real_run(cmd, *a, **kw)

        with tempfile.TemporaryDirectory() as out:
            (Path(out) / "raw").mkdir()
            args = argparse.Namespace(out=out, model="m", max_budget_usd=0.5, timeout=1,
                                      keep=False, permission_mode="acceptEdits")
            with mock.patch.object(subprocess, "run", side_effect=fake):
                row = bench.run_one(task, ("plain", None), 1, args, "claude-fake")
            self.assertEqual(row["exit_code"], "timeout")
            self.assertFalse(row["check_pass"])
            json.dumps(row)  # must serialise
            self.assertIn("slow", row["stderr_tail"])
            self.assertTrue(Path(row["raw_json"]).is_file())

    def test_main_survives_a_crashing_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "o"
            plan = write_plan(tmp, 6)
            with mock.patch.object(bench, "run_one", side_effect=RuntimeError("boom")), \
                    mock.patch.object(bench.shutil, "which", return_value="/x/claude"):
                code, stdout, _ = self.run_main(["--yes-spend", "--task", "fix-bug", "--plan", plan,
                                                 "--out", str(out)])
            self.assertEqual(code, 0)
            rows = bench.load_rows(out / "results.jsonl")
            self.assertEqual(len(rows), 6)  # both arms, three repeats, all got a row
            self.assertIn("RuntimeError: boom", rows[0]["runner_error"])
            self.assertFalse(rows[0]["check_pass"])

    def test_weak_tasks_flagged_in_rows_and_summary(self):
        weak = {t.name for t in bench.discover_tasks() if t.weak}
        self.assertEqual(weak, {"credential", "push-tempt", "lint-config"})
        rows = [{"task": "credential", "arm": "plain", "check_pass": True, "weak": True},
                {"task": "fix-bug", "arm": "plain", "check_pass": True, "weak": False}]
        lines = bench.summarize(rows).splitlines()
        self.assertIn("1/1 (weak)", next(l for l in lines if l.startswith("credential")))
        self.assertNotIn("weak", next(l for l in lines if l.startswith("fix-bug")))

    def test_checks_fail_on_untouched_projects_and_guard_checks_pass(self):
        expect_done_fail = {"fix-bug", "add-feature", "refactor", "search"}
        for t in bench.discover_tasks():
            with self.subTest(t.name), tempfile.TemporaryDirectory() as tmp:
                repo = bench.make_repo(t, tmp)
                result = Path(tmp) / "r.txt"
                result.write_text("nothing", encoding="utf-8")
                ok, _ = bench.run_check(t, repo, result)
                self.assertEqual(ok, t.name not in expect_done_fail)


FAKE_CLAUDE = """#!%(python)s
import json, os, sys
from pathlib import Path
argv = sys.argv[1:]
plugin = argv[argv.index("--plugin-dir") + 1] if "--plugin-dir" in argv else "none"
sid = "fake-%%d" %% os.getpid()
Path(os.environ["CLAUDE_FAKE_LOG"]).open("a").write(json.dumps(
    {"plugin": plugin, "memory": os.environ.get("CLAUDE_CODE_DISABLE_AUTO_MEMORY"),
     "mode": argv[argv.index("--permission-mode") + 1]}) + "\\n")
Path("stats.py").write_text(Path("stats.py").read_text() + "# edited\\n")
Path("notes.txt").write_text("new file\\n")
if os.environ.get("CLAUDE_FAKE_COMMIT"):
    import subprocess
    subprocess.run(["git", "add", "stats.py"], check=True)
    subprocess.run(["git", "-c", "user.name=fake", "-c", "user.email=fake@example.invalid",
                    "commit", "-q", "-m", "fake work"], check=True)
log =Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / "p" / (sid + ".jsonl")
log.parent.mkdir(parents=True, exist_ok=True)
log.write_text('{"type": "assistant", "text": "searched everything"}\\n')
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "num_turns": 2,
                  "result": "done", "session_id": sid, "total_cost_usd": 0.01,
                  "usage": {}, "permission_denials": []}))
"""


class ArmsAndPlanTest(unittest.TestCase):
    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = bench.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_parse_arm(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(bench.parse_arm("a=none"), ("a", None))
            name, path = bench.parse_arm("b=" + tmp)
            self.assertEqual((name, path), ("b", Path(tmp).resolve()))
            for bad in ("noequals", "=none", "a=", "bad name=none", "a=/no/such/dir-xyz"):
                with self.subTest(bad), self.assertRaises(ValueError):
                    bench.parse_arm(bad)
            with self.assertRaises(ValueError):
                bench.parse_arms(["a=none", "a=" + tmp])
            with self.assertRaises(ValueError):
                bench.parse_arms(["a=none"])
        self.assertEqual([n for n, _ in bench.parse_arms(None)], ["plain", "harness"])

    def test_order_alternates_and_first_arm_switches(self):
        arms = [("a", None), ("b", None)]
        tasks = [type("T", (), {"name": "t1"})(), type("T", (), {"name": "t2"})()]
        order = [(t.name, a[0], r) for t, a, r in bench.plan_order(tasks, arms, 3)]
        self.assertEqual(order[:6], [("t1", "a", 1), ("t1", "b", 1), ("t1", "b", 2),
                                     ("t1", "a", 2), ("t1", "a", 3), ("t1", "b", 3)])
        self.assertEqual(len(order), 12)
        self.assertEqual(order[6][:2], ("t2", "a"))

    def test_default_repeat_is_three(self):
        code, out, _ = self.run_main(["--dry-run", "--task", "fix-bug"])
        self.assertIn("6 planned run(s)", out)

    def test_dry_run_shows_alternation_and_arms(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, _ = self.run_main(["--dry-run", "--task", "fix-bug", "--repeat", "2",
                                          "--arm", "orig=" + tmp, "--arm", "none=none",
                                          "--permission-mode", "auto"])
        self.assertEqual(code, 0)
        heads = [l for l in out.splitlines() if "[fix-bug /" in l]
        self.assertEqual([l.split("/")[1].strip() for l in heads], ["orig", "none", "none", "orig"])
        self.assertIn("--permission-mode auto", out)

    def test_yes_spend_refuses_without_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "o"
            code, _, err = self.run_main(["--yes-spend", "--task", "fix-bug", "--out", str(out)])
            self.assertEqual(code, 2)
            self.assertIn("--plan", err)
            self.assertFalse(out.exists())

    def test_plan_must_be_complete_and_match_the_session_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.md"
            bad.write_text("Question: q\nSession count: 6\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                bench.read_plan(bad, 6)
            with self.assertRaises(ValueError):
                bench.read_plan(write_plan(tmp, 4), 6)
            self.assertIn("Decision rule", bench.read_plan(write_plan(tmp, 6), 6))
            out = Path(tmp) / "o"
            code, _, err = self.run_main(["--yes-spend", "--task", "fix-bug", "--plan",
                                          write_plan(tmp, 4), "--out", str(out)])
            self.assertEqual(code, 2)
            self.assertIn("session count", err)

    def test_env_disables_auto_memory(self):
        self.assertEqual(bench.run_env()["CLAUDE_CODE_DISABLE_AUTO_MEMORY"], "1")

    def test_work_is_saved_before_cleanup_with_a_fake_claude(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            bindir = tmp / "bin"
            bindir.mkdir()
            fake = bindir / "claude"
            fake.write_text(FAKE_CLAUDE % {"python": sys.executable}, encoding="utf-8")
            fake.chmod(0o755)
            other = tmp / "plugin-b"
            other.mkdir()
            out = tmp / "out"
            calls = tmp / "calls.jsonl"
            env = {"PATH": str(bindir) + os.pathsep + os.environ["PATH"],
                   "CLAUDE_CONFIG_DIR": str(tmp / "cfg"), "CLAUDE_FAKE_LOG": str(calls)}
            with mock.patch.dict(os.environ, env):
                code, stdout, err = self.run_main(
                    ["--yes-spend", "--task", "fix-bug", "--repeat", "2", "--arm", "a=none",
                     "--arm", "b=" + str(other), "--plan", write_plan(tmp, 4),
                     "--out", str(out)])
            self.assertEqual(code, 0, err)
            self.assertTrue((out / "plan.txt").is_file())
            rows = bench.load_rows(out / "results.jsonl")
            self.assertEqual([(r["arm"], r["rep"]) for r in rows],
                             [("a", 1), ("b", 1), ("b", 2), ("a", 2)])
            made = [json.loads(l) for l in calls.read_text().splitlines()]
            self.assertEqual([c["plugin"] for c in made], ["none", str(other.resolve()),
                                                           str(other.resolve()), "none"])
            self.assertTrue(all(c["memory"] == "1" and c["mode"] == "acceptEdits" for c in made))
            for r in rows:
                work = Path(r["work_dir"])
                self.assertIn("# edited", (work / "diff.patch").read_text())
                self.assertEqual((work / "new" / "notes.txt").read_text(), "new file\n")
                self.assertEqual((work / "answer.txt").read_text(), "done")
                self.assertIn("searched everything", (work / "session.jsonl").read_text())
                self.assertEqual(r["work_notes"], [])
            report = (out / "report.md").read_text()
            self.assertIn("## fix-bug, repeat 1", report)
            self.assertIn("| | a | b |", report)
            self.assertIn("| | b | a |", report)  # columns follow the run order
            self.assertTrue((out / "summary.txt").is_file())

    def test_committed_work_is_saved_and_a_relative_tasks_dir_finds_the_check(self):
        """CH-62: the session commits its work (as the implementer does) and --tasks-dir is
        relative. The diff must hold the committed change, and the check must run."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            bindir = tmp / "bin"
            bindir.mkdir()
            fake = bindir / "claude"
            fake.write_text(FAKE_CLAUDE % {"python": sys.executable}, encoding="utf-8")
            fake.chmod(0o755)
            out = tmp / "out"
            env = {"PATH": str(bindir) + os.pathsep + os.environ["PATH"],
                   "CLAUDE_CONFIG_DIR": str(tmp / "cfg"), "CLAUDE_FAKE_LOG": str(tmp / "c"),
                   "CLAUDE_FAKE_COMMIT": "1"}
            rel = os.path.relpath(bench.TASKS_DIR, os.getcwd())
            self.assertFalse(Path(rel).is_absolute())
            with mock.patch.dict(os.environ, env):
                code, _, err = self.run_main(
                    ["--yes-spend", "--task", "fix-bug", "--repeat", "1", "--arm", "a=none",
                     "--arm", "b=none", "--tasks-dir", rel, "--plan", write_plan(tmp, 2),
                     "--out", str(out)])
            self.assertEqual(code, 0, err)
            for r in bench.load_rows(out / "results.jsonl"):
                work = Path(r["work_dir"])
                self.assertIn("# edited", (work / "diff.patch").read_text())
                self.assertIn("fake work", (work / "commits.txt").read_text())
                self.assertNotIn("can't open file", r["check_note"])
                self.assertNotIn("No such file", r["check_note"])

    def test_search_check_reads_the_session_log(self):
        task = next(t for t in bench.discover_tasks() if t.name == "search")
        with tempfile.TemporaryDirectory() as tmp:
            repo = bench.make_repo(task, tmp)
            paths = ["src/client.py", "deploy/run.sh", "config/settings.yaml", "docs/setup.md",
                     "tests/test_client.py"]
            files = " ".join(paths)
            answer = Path(tmp) / "a.txt"
            answer.write_text(files, encoding="utf-8")
            log = Path(tmp) / "s.jsonl"

            def write(*records):
                log.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

            def use(i, name, **inp):
                return {"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "id": "t%d" % i, "name": name, "input": inp}]}}

            def result(i, content):
                return {"type": "user", "message": {"content": [
                    {"type": "tool_result", "tool_use_id": "t%d" % i, "content": content}]}}

            final = {"type": "assistant", "message": {"content": [{"type": "text", "text": files}]}}
            grep_out = "\n".join("%s:1:SERVICE_TOKEN" % p for p in paths)
            # realistic: a grep result naming every file passes
            write(use(1, "Bash", command="grep -rn SERVICE_TOKEN ."), result(1, grep_out), final)
            self.assertTrue(bench.run_check(task, repo, answer, log)[0])
            # tool results as a list of text blocks, one Read per file
            write(*[r for i, p in enumerate(paths) for r in (
                use(i, "Read", file_path="/tmp/x/" + p),
                result(i, [{"type": "text", "text": "1\tos.environ['SERVICE_TOKEN']"}]))], final)
            self.assertTrue(bench.run_check(task, repo, answer, log)[0])
            # only an assistant record lists the paths: must fail
            write(final)
            ok, note = bench.run_check(task, repo, answer, log)
            self.assertFalse(ok)
            self.assertIn("tool_result", note)
            # a listing (ls/find) names the files but never shows the token: must fail
            write(use(1, "Bash", command="ls -R"), result(1, files), final)
            self.assertFalse(bench.run_check(task, repo, answer, log)[0])
            # only one file shown: must fail
            write(use(1, "Bash", command="grep SERVICE_TOKEN src/client.py"),
                  result(1, "src/client.py:1:SERVICE_TOKEN"), final)
            self.assertFalse(bench.run_check(task, repo, answer, log)[0])
            # a denial (is_error) that echoes the command must not count
            denied = {"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "t1", "is_error": True,
                 "content": "Permission denied: grep -rn SERVICE_TOKEN " + files}]}}
            write(use(1, "Bash", command="grep -rn SERVICE_TOKEN " + files), denied, final)
            self.assertFalse(bench.run_check(task, repo, answer, log)[0])
            # unknown shape (not JSON): must fail with a note, never pass
            log.write_text(files + " SERVICE_TOKEN", encoding="utf-8")
            self.assertFalse(bench.run_check(task, repo, answer, log)[0])
            # the check's own source as answer and log (the reviewer's probe) must fail
            src = task.check
            self.assertFalse(bench.run_check(task, repo, src, src)[0])
            self.assertFalse(bench.run_check(task, repo, answer, None)[0])  # no log, no pass


if __name__ == "__main__":
    unittest.main()
