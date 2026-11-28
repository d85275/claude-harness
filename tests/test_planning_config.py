"""CH-34: the optional `planning` object in harness.json, `dev-harness-config get planning`,
and the /plan findings text. The guard's own config must not change because of it."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "hooks", "scripts"))
import harness_config  # noqa: E402

GUARD = os.path.join(ROOT, "hooks", "scripts", "guard.py")
BIN = os.path.join(ROOT, "bin", "dev-harness-config")
DEFAULTS = {
    "findingsPath": "docs/plans/<yyyy-mm-dd>-<slug>.findings.md",
    "researchDir": "docs/plans/<yyyy-mm-dd>-<slug>.research/",
    "reviewPath": "docs/plans/<yyyy-mm-dd>-<slug>.review.md",
}
CUSTOM = {
    "findingsPath": "docs/features/<slug>/code-impact.md",
    "researchDir": "docs/features/<slug>/research/",
    "reviewPath": "docs/features/<slug>/plan-review.md",
}


def read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


class PlanningTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cwd = os.path.realpath(self.tmp.name)
        os.makedirs(os.path.join(self.cwd, ".claude"))
        os.makedirs(os.path.join(self.cwd, ".git"))
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CLAUDE_PROJECT_DIR", None)

    def write(self, data, folder=None):
        path = os.path.join(folder or self.cwd, ".claude", "harness.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))

    def planning(self, cwd=None):
        cfg, errors = harness_config.load_command_config(cwd or self.cwd)
        return cfg["planning"], errors


class DefaultsTest(PlanningTestCase):
    def test_defaults_are_pinned(self):
        self.assertEqual(harness_config.PLANNING_DEFAULTS, DEFAULTS)

    def test_no_file_gives_the_three_defaults(self):
        self.assertEqual(self.planning(), (DEFAULTS, []))

    def test_no_planning_object_gives_the_defaults(self):
        self.write({"pushPolicy": "deny", "tickets": {"archive": True}})
        self.assertEqual(self.planning(), (DEFAULTS, []))

    def test_partial_object_keeps_the_other_defaults(self):
        self.write({"planning": {"reviewPath": "docs/r/<slug>.md"}})
        planning, errors = self.planning()
        self.assertEqual(errors, [])
        self.assertEqual(planning, dict(DEFAULTS, reviewPath="docs/r/<slug>.md"))

    def test_custom_layout(self):
        self.write({"planning": CUSTOM})
        self.assertEqual(self.planning(), (CUSTOM, []))

    def test_results_are_not_shared_between_loads(self):
        self.planning()[0]["findingsPath"] = "changed"
        self.assertEqual(self.planning()[0], DEFAULTS)
        self.assertEqual(harness_config.PLANNING_DEFAULTS, DEFAULTS)


class GuardConfigUnchangedTest(PlanningTestCase):
    """The guard reads load_all/load_config: `planning` must not appear there or change any key."""

    def test_load_config_leaves_planning_out(self):
        self.write({"planning": CUSTOM})
        cfg, errors = harness_config.load_config(self.cwd)
        self.assertEqual((cfg, errors), (harness_config.DEFAULTS, []))
        cfg, errors, roots = harness_config.load_all(self.cwd)
        self.assertNotIn("planning", cfg)
        self.assertEqual(roots, [self.cwd])

    def test_every_other_key_is_the_same_in_both_loaders(self):
        self.write({"protectedPaths": ["k/**", 3], "pushPolicy": "deny", "notify": "x",
                    "tickets": {"archive": True}, "planning": {"findingsPath": "/abs.md", "x": 1}})
        plain, plain_errors = harness_config.load_config(self.cwd)
        cmd, cmd_errors = harness_config.load_command_config(self.cwd)
        self.assertEqual(plain_errors, cmd_errors)
        self.assertEqual({k: v for k, v in cmd.items() if k != "planning"}, plain)
        self.assertEqual(plain["protectedPaths"], ["k/**"])

    def test_planning_is_no_longer_an_unknown_key(self):
        self.write({"planning": DEFAULTS})
        self.assertEqual(harness_config.load_config(self.cwd)[1], [])

    def test_a_failure_in_the_planning_merge_does_not_reach_the_guard(self):
        self.write({"planning": CUSTOM, "protectedPaths": ["k/**"]})
        with mock.patch.object(harness_config, "_merge_planning", side_effect=RuntimeError("x")):
            cfg, errors = harness_config.load_config(self.cwd)
            self.assertEqual((cfg["protectedPaths"], errors), (["k/**"], []))
            cmd, cmd_errors = harness_config.load_command_config(self.cwd)
        self.assertEqual(cmd["planning"], DEFAULTS)
        self.assertEqual(len(cmd_errors), 1)
        self.assertIn("unexpected RuntimeError", cmd_errors[0])

    def guard(self, mode, tool_input):
        payload = json.dumps({"tool_input": tool_input, "cwd": self.cwd})
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
        env["TMPDIR"] = tempfile.mkdtemp(dir=self.cwd)  # a fresh warning marker folder
        return subprocess.run([sys.executable, "-I", GUARD, mode], input=payload,
                              capture_output=True, text=True, timeout=20, env=env)

    def test_guard_is_silent_with_a_valid_planning_object(self):
        self.write({"planning": CUSTOM})
        proc = self.guard("bash", {"command": "ls"})
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, "", ""))

    def test_guard_reports_a_bad_planning_value_and_still_blocks(self):
        self.write({"planning": {"findingsPath": "../outside.md"}, "protectedPaths": ["secret/**"]})
        proc = self.guard("bash", {"command": "ls"})
        self.assertEqual(proc.returncode, 0)
        self.assertIn("planning.findingsPath", json.loads(proc.stdout)["systemMessage"])
        proc = self.guard("bash", {"command": "cat secret/x"})
        self.assertEqual(proc.returncode, 2)
        proc = self.guard("read", {"file_path": os.path.join(self.cwd, "keys", "a.pem")})
        self.assertEqual(proc.returncode, 2)


class MergeTest(PlanningTestCase):
    def nested(self, data):
        pkg = os.path.join(self.cwd, "pkg")
        self.write(data, folder=pkg)
        os.environ["CLAUDE_PROJECT_DIR"] = self.cwd
        return pkg

    def test_root_and_nested_merge_per_key_first_wins(self):
        self.write({"planning": {"findingsPath": "root/<slug>.md"}})
        pkg = self.nested({"planning": {"findingsPath": "pkg/<slug>.md", "researchDir": "pkg/r/"}})
        planning, errors = self.planning(pkg)
        self.assertEqual(planning, {"findingsPath": "root/<slug>.md", "researchDir": "pkg/r/",
                                    "reviewPath": DEFAULTS["reviewPath"]})
        self.assertEqual(len(errors), 1)
        self.assertIn("configs differ", errors[0])

    def test_a_bad_root_value_falls_back_to_the_nested_file(self):
        self.write({"planning": {"findingsPath": "/abs/<slug>.md"}})
        pkg = self.nested({"planning": {"findingsPath": "pkg/<slug>.md"}})
        planning, errors = self.planning(pkg)
        self.assertEqual(planning["findingsPath"], "pkg/<slug>.md")
        self.assertTrue(any("planning.findingsPath" in e and "absolute" in e for e in errors))

    def test_nested_planning_without_a_root_object(self):
        self.write({"pushPolicy": "ask"})
        pkg = self.nested({"planning": {"reviewPath": "pkg/review.md"}})
        self.assertEqual(self.planning(pkg)[0]["reviewPath"], "pkg/review.md")


class ValidationTest(PlanningTestCase):
    def check_rejected(self, key, value, words):
        self.write({"planning": {key: value}})
        planning, errors = self.planning()
        self.assertEqual(planning, DEFAULTS, (key, value))
        self.assertEqual(len(errors), 1, (key, value, errors))
        self.assertIn(f"'planning.{key}'", errors[0])
        self.assertIn("using the default", errors[0])
        self.assertIn(words, errors[0])

    def test_wrong_types(self):
        for value in (5, None, True, [], ["docs/x.md"], {}, "", "   "):
            for key in DEFAULTS:
                with self.subTest(key=key, value=value):
                    self.check_rejected(key, value, "non-empty string")

    def test_absolute_paths(self):
        for value in ("/abs/<slug>.md", "~/plans/<slug>.md", "C:\\plans\\x.md", "c:/plans/x.md",
                      "\\\\server\\share\\x.md", "\\plans\\x.md"):
            with self.subTest(value=value):
                self.check_rejected("findingsPath", value, "absolute")

    def test_dot_dot_paths(self):
        for value in ("../x.md", "docs/../../x.md", "docs/..", "docs\\..\\x.md", "..",
                      "docs/plans/../<slug>.md"):
            with self.subTest(value=value):
                self.check_rejected("researchDir", value, "'..'")

    def test_leading_blanks_do_not_hide_an_absolute_or_dot_dot_path(self):
        for value, words in (("  /etc/x", "absolute"), (" ~/x", "absolute"),
                             ("  C:\\x.md", "absolute"), (" ../x.md", "'..'"),
                             ("docs/.. ", "'..'"), ("\t/etc", "control characters")):
            with self.subTest(value=value):
                self.check_rejected("findingsPath", value, words)

    def test_control_characters(self):
        for value in ("docs/\x00x.md", "docs/x.md\n", "docs/\nx.md", "docs/\rx.md", "docs/\tx.md",
                      "docs/\x1bx.md", "docs/\x7fx.md", "docs/\u202ex.md", "docs/\u200bx.md"):
            with self.subTest(value=value):
                self.check_rejected("reviewPath", value, "control characters")

    def test_variables(self):
        for value in ("$HOME/x.md", "docs/${HOME}/x.md", "docs/$(id)/x.md", "%USERPROFILE%\\x.md",
                      "docs/%APPDATA%/x.md"):
            with self.subTest(value=value):
                self.check_rejected("findingsPath", value, "'$' or a '%NAME%' variable")

    def test_scheme_prefix(self):
        for value in ("file:docs/x.md", "file:///etc/x", "https://example.invalid/x.md",
                      "docs:x.md", " file:x.md"):
            with self.subTest(value=value):
                self.check_rejected("researchDir", value, "'scheme:' form")

    def test_long_values_are_cut_in_the_message(self):
        value = "/" + "a" * 500
        self.write({"planning": {"findingsPath": value}})
        _, errors = self.planning()
        self.assertEqual(len(errors), 1)
        self.assertIn(repr(value[:80]) + "...", errors[0])
        self.assertNotIn("a" * 81, errors[0])

    def test_names_that_only_contain_dots_are_fine(self):
        for value in ("docs/..notes/<slug>.md", "docs/a..b.md", "./docs/<slug>.md", ".plans/x.md"):
            with self.subTest(value=value):
                self.write({"planning": {"findingsPath": value}})
                self.assertEqual(self.planning(), (dict(DEFAULTS, findingsPath=value), []))

    def test_unknown_key_is_reported_and_known_keys_apply(self):
        self.write({"planning": {"findingPath": "x.md", "reviewPath": "r.md"}})
        planning, errors = self.planning()
        self.assertEqual(planning, dict(DEFAULTS, reviewPath="r.md"))
        self.assertEqual(len(errors), 1)
        self.assertIn("unknown key 'planning.findingPath'", errors[0])

    def test_planning_that_is_not_an_object(self):
        for value in ([], "docs/plans", 3, None):
            with self.subTest(value=value):
                self.write({"planning": value})
                planning, errors = self.planning()
                self.assertEqual(planning, DEFAULTS)
                self.assertEqual(len(errors), 1)
                self.assertIn("'planning' must be an object", errors[0])

    def test_repeated_planning_key_is_reported(self):
        self.write('{"planning": {"reviewPath": "a.md", "reviewPath": "b.md"}}')
        planning, errors = self.planning()
        self.assertEqual(planning["reviewPath"], "b.md")
        self.assertEqual(len(errors), 1)
        self.assertIn("duplicate key 'planning.reviewPath'", errors[0])

    def test_errors_name_the_file(self):
        self.write({"planning": {"findingsPath": 1}})
        self.assertTrue(self.planning()[1][0].startswith(os.path.join(self.cwd, ".claude")))


class CliTest(PlanningTestCase):
    def run_cli(self, *args):
        env = {k: v for k, v in os.environ.items()
               if k not in ("CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR")}
        return subprocess.run([BIN, *args], cwd=self.cwd, env=env, capture_output=True, text=True)

    def test_get_planning_prints_the_defaults(self):
        r = self.run_cli("get", "planning")
        self.assertEqual((r.returncode, json.loads(r.stdout), r.stderr), (0, DEFAULTS, ""))

    def test_get_planning_prints_the_merged_object(self):
        self.write({"planning": {"findingsPath": CUSTOM["findingsPath"]}})
        r = self.run_cli("get", "planning")
        self.assertEqual((r.returncode, json.loads(r.stdout)),
                         (0, dict(DEFAULTS, findingsPath=CUSTOM["findingsPath"])))

    def test_bad_value_prints_the_default_and_warns(self):
        self.write({"planning": {"findingsPath": "../x.md"}})
        r = self.run_cli("get", "planning")
        self.assertEqual((r.returncode, json.loads(r.stdout)), (1, DEFAULTS))
        self.assertIn("planning.findingsPath", r.stderr)

    def test_other_keys_print_as_before(self):
        self.write({"highRiskReviewerModel": "fable", "planning": CUSTOM})
        r = self.run_cli("get", "highRiskReviewerModel")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "fable\n", ""))
        self.assertEqual(self.run_cli("get", "planning.findingsPath").returncode, 2)


class PlanCommandTextTest(unittest.TestCase):
    def test_plan_describes_the_findings_file(self):
        t = read("commands/plan.md")
        for phrase in ("findings file", "dev-harness-config get planning", "findingsPath",
                       "**Contradictions**", "`## F1`", "`UNVERIFIED`", "research folder",
                       "`researchDir`", "with links and short quotes",
                       "Each points to its `UNVERIFIED` findings entry",
                       "`<findings path>#f3`", "`Plan findings:` line under Scope",
                       "`<yyyy-mm-dd>`", "`<slug>`", "Before drafting the contract",
                       "update the task references once the contract is drafted",
                       "read it if it appears above as a real path; do not search for it",
                       "On exit 1 it still prints the value", "If the command fails, use the defaults"):
            self.assertIn(phrase, t)

    def test_plan_keeps_the_owner_gate(self):
        t = read("commands/plan.md")
        self.assertIn("Do not start implementation in this command", t)
        # CH-35: the plan draft and the review file join the findings file and research folder
        self.assertIn("the plan draft, the findings file, the research folder and the review file "
                      "are the only things written before approval", t)
        self.assertIn("Commit nothing", t)
        self.assertIn("After approval, write the contract down", t)

    def test_findings_come_before_the_contract(self):
        t = read("commands/plan.md")
        self.assertLess(t.index("write the **findings file**"), t.index("Draft the contract"))
        self.assertLess(t.index("Draft the contract"), t.index("After approval"))

    def test_review_file_is_only_mentioned(self):
        t = read("commands/plan.md")
        # CH-35: /plan-review writes the review file; /plan itself does not
        self.assertIn("`/plan-review` writes it (step 5), not you", t)


class TemplateTest(unittest.TestCase):
    LINE = ("Plan findings: links to the plan's findings entries this ticket relies on "
            "(`<findings path>#f3`), or delete this line.")

    def test_both_ticket_templates_have_the_line_under_scope(self):
        for rel in ("templates/ticket-template.md", "docs/tickets/TEMPLATE.md"):
            with self.subTest(template=rel):
                t = read(rel)
                self.assertEqual(t.count(self.LINE), 1)
                scope = t[t.index("## Scope"):t.index("## Done criteria")]
                self.assertIn(self.LINE, scope)
                self.assertEqual(len(re.findall(r"^## Findings$", t, re.M)), 1)

    def test_templates_stay_in_step(self):
        ours = read("docs/tickets/TEMPLATE.md")
        shipped = read("templates/ticket-template.md")
        shipped = shipped.replace("{{tickets-dir}}", "docs/tickets").replace(
            "{{tracker-path}}", "docs/tickets/tracker.md")
        self.assertEqual(ours, shipped)


class DocsTest(unittest.TestCase):
    def test_every_planning_key_and_default_is_documented(self):
        text = read("docs/configuration.md")
        for key, value in DEFAULTS.items():
            self.assertIn(f"`planning.{key}`", text)
            self.assertIn(f'`"{value}"`', text)
        self.assertIn("`planning`", text)
        self.assertIn("dev-harness-config get planning", text)

    def test_custom_layout_example(self):
        text = read("docs/configuration.md")
        block = text[text.index("### The `planning` keys"):]
        example = re.search(r"```json\n(.*?)```", block, re.S)
        self.assertIsNotNone(example)
        raw = json.loads(example.group(1))
        self.assertEqual(raw, {"planning": CUSTOM})

    def test_planning_page_covers_the_format(self):
        text = read("docs/planning.md")
        for phrase in ("Contradictions", "`UNVERIFIED`", "## F1", "research folder", "Unknowns",
                       "`Plan findings:`", "`## Findings` heading is a different thing"):
            self.assertIn(phrase, text)


if __name__ == "__main__":
    unittest.main()
