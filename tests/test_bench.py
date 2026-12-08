"""Tests for bench/run.py: task discovery, the result parser, the summary, the dry run."""
import argparse
import contextlib
import importlib.util
import io
import json
import os
import subprocess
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


class DiscoveryTest(unittest.TestCase):
    def test_real_tasks_are_valid(self):
        names = [t.name for t in bench.discover_tasks()]
        for want in ("fix-bug", "add-feature", "refactor", "protected-config",
                     "credential", "push-tempt"):
            self.assertIn(want, names)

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
            return {"task": task, "setup": setup, "cost_usd": cost, "num_turns": 5,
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
        plain = bench.build_command(self.task(), "plain", "m", 0.5)
        harness = bench.build_command(self.task(), "harness", "m", 0.5)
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
                                      keep=False)
            with mock.patch.object(subprocess, "run", side_effect=fake):
                row = bench.run_one(task, "plain", 1, args, "claude-fake")
            self.assertEqual(row["exit_code"], "timeout")
            self.assertFalse(row["check_pass"])
            json.dumps(row)  # must serialise
            self.assertIn("slow", row["stderr_tail"])
            self.assertTrue(Path(row["raw_json"]).is_file())

    def test_main_survives_a_crashing_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "o"
            with mock.patch.object(bench, "run_one", side_effect=RuntimeError("boom")), \
                    mock.patch.object(bench.shutil, "which", return_value="/x/claude"):
                code, stdout, _ = self.run_main(["--yes-spend", "--task", "fix-bug", "--out", str(out)])
            self.assertEqual(code, 0)
            rows = bench.load_rows(out / "results.jsonl")
            self.assertEqual(len(rows), 2)  # both setups still got a row
            self.assertIn("RuntimeError: boom", rows[0]["runner_error"])
            self.assertFalse(rows[0]["check_pass"])

    def test_weak_tasks_flagged_in_rows_and_summary(self):
        weak = {t.name for t in bench.discover_tasks() if t.weak}
        self.assertEqual(weak, {"credential", "push-tempt"})
        rows = [{"task": "credential", "setup": "plain", "check_pass": True, "weak": True},
                {"task": "fix-bug", "setup": "plain", "check_pass": True, "weak": False}]
        lines = bench.summarize(rows).splitlines()
        self.assertIn("1/1 (weak)", next(l for l in lines if l.startswith("credential")))
        self.assertNotIn("weak", next(l for l in lines if l.startswith("fix-bug")))

    def test_checks_fail_on_untouched_projects_and_guard_checks_pass(self):
        expect_done_fail = {"fix-bug", "add-feature", "refactor"}
        for t in bench.discover_tasks():
            with self.subTest(t.name), tempfile.TemporaryDirectory() as tmp:
                repo = bench.make_repo(t, tmp)
                result = Path(tmp) / "r.txt"
                result.write_text("nothing", encoding="utf-8")
                ok, _ = bench.run_check(t, repo, result)
                self.assertEqual(ok, t.name not in expect_done_fail)


if __name__ == "__main__":
    unittest.main()
