"""Pins the model tiers in agents/*.md frontmatter."""
import glob
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
ALIASES = {"sonnet", "opus", "fable"}
TIERS = {
    "implementer": ("sonnet", "medium"),
    "implementer-advanced": ("opus", "high"),
    "reviewer": ("sonnet", "high"),
    "silent-failure-hunter": ("sonnet", "high"),
    "high-risk-reviewer": ("opus", "high"),
    "plan-reviewer": ("opus", "high"),
}


def frontmatter(path):
    with open(path, encoding="utf-8") as f:
        lines = f.read().split("\n")
    assert lines[0] == "---", path
    end = lines.index("---", 1)
    out = {}
    for line in lines[1:end]:
        if ":" in line and not line.startswith(" "):
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


class AgentTiersTest(unittest.TestCase):
    def setUp(self):
        self.agents = {}
        for p in glob.glob(os.path.join(ROOT, "agents", "*.md")):
            fm = frontmatter(p)
            self.agents[fm.get("name")] = (os.path.basename(p), fm)

    def test_exactly_the_known_agents(self):
        self.assertEqual(set(self.agents), set(TIERS))

    def test_name_matches_filename(self):
        for name, (fname, _) in self.agents.items():
            self.assertEqual(fname, name + ".md")

    def test_tier_table(self):
        for name, (model, effort) in TIERS.items():
            fm = self.agents[name][1]
            self.assertEqual((fm.get("model"), fm.get("effort")), (model, effort), name)

    def test_models_are_bare_aliases(self):
        for name, (_, fm) in self.agents.items():
            self.assertIn(fm.get("model"), ALIASES, name)


class RoutingTextTest(unittest.TestCase):
    def read(self, rel):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            return f.read()

    def test_start_ticket_routes_high_risk(self):
        t = self.read("commands/start-ticket.md")
        self.assertIn("implementer-advanced", t)
        self.assertIn("Review level", t)

    def test_review_passes_model_override(self):
        t = self.read("commands/review.md")
        self.assertIn("highRiskReviewerModel", t)
        self.assertIn("`model` parameter", t)
        self.assertIn("dev-harness-config", t)


class FilesAndShellTextTest(unittest.TestCase):
    """CH-33: every agent and command says how to edit files and run commands, in one short
    paragraph, and the coordinator passes the rules into implementer and reviewer briefs."""

    MARK = "**Files and shell.**"
    WRITERS = {"implementer", "implementer-advanced"}  # the agents with the Write and Edit tools
    # Review round 1: the shell returns to the main checkout after every call, so a test runner
    # or build run without its folder option checks main's code, not the worktree's.
    FOLDER_OPTION = ("A command that reads the current folder (the Harness Verify commands, test "
                     "runners, builds) takes the tool's folder option "
                     "(`python3 -m unittest discover -s <abs>/tests`, `make -C <abs>`, "
                     "`npm --prefix <abs>`, `go -C <abs>`, `./gradlew -p <abs>`, `git -C <abs>`); "
                     "if it has none, stop and report rather than run it from the wrong tree.")
    LAUNCHERS = ("commands/start-ticket.md", "commands/review.md")

    def paragraph(self, rel):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(text.count(self.MARK), 1, rel)
        para = text[text.index(self.MARK):].split("\n")[0]
        self.assertLess(len(para), 1600, f"{rel}: keep the paragraph short")
        return text, para

    def files(self, folder):
        found = sorted(glob.glob(os.path.join(ROOT, folder, "*.md")))
        self.assertTrue(found, folder)
        return [os.path.relpath(p, ROOT) for p in found]

    def test_every_agent_carries_the_rules(self):
        for rel in self.files("agents"):
            with self.subTest(agent=rel):
                _, para = self.paragraph(rel)
                for phrase in ("one plain command per Bash call", "`cd X && ...`",
                               "absolute path", "`git -C <absolute path>`", "which rule it hit",
                               "never rewrite it to get around the check", "wildcards or variables",
                               self.FOLDER_OPTION):
                    self.assertIn(phrase, para)
                name = os.path.basename(rel)[:-3]
                if name in self.WRITERS:
                    self.assertIn("Edit and Write tools only", para)
                    self.assertIn("`--root <absolute worktree path>`", para)
                    self.assertIn("scratchpad", para)
                else:
                    tools = frontmatter(os.path.join(ROOT, rel)).get("tools", "")
                    self.assertNotIn("Write", tools)  # read-only: the text must not need it
                    self.assertIn("no Write tool", para)
                    # Owner decision 2026-11-26: own output into the scratchpad is allowed (to
                    # run new tests on the base tree); hand-written files are not.
                    for phrase in ("write their own output into the scratchpad",
                                   "`git archive -o <scratch>/x.tar <sha>`",
                                   "`tar -x -f <scratch>/x.tar -C <scratch>/base`",
                                   "`cp` into the scratchpad", "no hand-written files",
                                   "`printf >> file`", "`cat > file <<EOF`"):
                        self.assertIn(phrase, para)
                    self.assertNotIn("other writes through the shell", para)

    def test_every_command_carries_the_rules(self):
        for rel in self.files("commands"):
            with self.subTest(command=rel):
                _, para = self.paragraph(rel)
                for phrase in ("one plain command per Bash call", "`cd X && ...`",
                               "absolute paths", "`git -C <absolute path>`",
                               "which rule it hit", "rewrite it to get around the check"):
                    self.assertIn(phrase, para)
                if not rel.endswith("sync.md"):  # read-only: writes no files
                    self.assertIn("Edit and Write tools only", para)
                if rel in self.LAUNCHERS:
                    self.assertIn(self.FOLDER_OPTION, para)

    def test_briefs_carry_the_rules(self):
        text, para = self.paragraph("commands/start-ticket.md")
        # CH-39: the agent definitions carry the rules; a brief is one pointing line.
        self.assertIn("The agent definitions carry these rules; each implementer brief only "
                      "points at them.", para)
        line = '   - one line: "The worktree exists; follow the Files and shell rules in your ' \
               'agent definition."'
        self.assertIn(line + "\n", text)
        self.assertNotIn("the working rules from **Files and shell** above", text)
        text, para = self.paragraph("commands/review.md")
        self.assertIn("The agent definitions carry these rules; each reviewer brief only points "
                      "at them, and findings sent back to the implementer need no restatement.",
                      para)
        self.assertIn('and add one line: "Follow the Files and shell rules in your agent '
                      'definition."', text)
        self.assertNotIn("the working rules from **Files and shell** above", text)
        self.assertNotIn("write their own output into the scratchpad", text.replace(para, ""))

    def test_worktree_has_one_owner(self):
        text, _ = self.paragraph("commands/start-ticket.md")
        self.assertIn("4. You own the worktree: create it (`git worktree add <repo>/.worktrees/"
                      "<id-lowercase> -b feature/<id-lowercase> <base>`", text)
        for phrase in ("If set-state, or anything else after `git worktree add`, fails: clean up "
                       "only what you just created.",
                       "`git -C <repo> worktree remove <repo>/.worktrees/<id-lowercase>` "
                       "(no `--force`)",
                       "`git -C <repo> branch -D feature/<id-lowercase>` only after "
                       "`git -C <repo> rev-list --count <base>..feature/<id-lowercase>` prints 0",
                       "If `worktree remove` refuses (uncommitted changes), leave both, report "
                       "the path and stop.",
                       "If `git worktree add` itself fails, nothing was created: remove nothing.",
                       "Report what failed and stop."):
            self.assertIn(phrase, text)
        for rel in ("agents/implementer.md", "agents/implementer-advanced.md"):
            with self.subTest(agent=rel):
                t = self.paragraph(rel)[0]
                self.assertIn("3. Work only in the worktree named in your brief; the coordinator "
                              "created it.", t)
                self.assertIn("if not, stop and report. Create a worktree yourself only when the "
                              "brief says it does not exist, from the given base with an absolute "
                              "path (`git -C <repo> worktree add <repo>/.worktrees/<id-lowercase> "
                              "-b feature/<id-lowercase> <base>`", t)
                self.assertIn("`git -C <absolute path> merge-base --is-ancestor <base> HEAD` that "
                              "it descends from the base you were given", t)
                self.assertNotIn("3. Create your worktree", t)
                self.assertNotIn("`git worktree add .worktrees", t)

    def test_no_relative_root(self):
        for rel in self.files("agents") + self.files("commands"):
            with self.subTest(file=rel):
                with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
                    text = f.read()
                self.assertNotIn("--root .", text.replace(self.paragraph(rel)[1], ""))
                self.assertNotIn("--root <your worktree>", text)


class MainSessionRulesTextTest(unittest.TestCase):
    """CH-36: the Harness section template and this repo's CLAUDE.md carry the Files and shell
    bullet; /sync offers the exact line when it is missing and stays read-only."""

    # CH-55: macOS, Linux and WSL sessions have no Grep or Glob tool, so the line says to search
    # with grep or find through Bash.
    LINE = ("- **Files and shell**: read files with the Read tool and search with `grep` or `find` "
            "as one plain Bash command, and edit files with Edit and Write, never through the "
            "shell (`python3 - <<EOF`, `cat > file`, `sed -i`). One plain command per Bash call, "
            "with absolute paths and `git -C <path>` instead of `cd … &&` chains. Bash stays for "
            "builds, tests, git and the board. If a command still asks, stop and "
            "say which rule it hit.")

    def read(self, rel):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            return f.read()

    def test_template_and_repo_claude_md_carry_bullet(self):
        self.assertIn(self.LINE, self.read("templates/CLAUDE-harness-section.md"))
        self.assertIn(self.LINE, self.read("CLAUDE.md"))

    def test_sync_names_check_and_offers_exact_line(self):
        text = self.read("commands/sync.md")
        self.assertIn("**Files and shell** bullet", text)
        self.assertIn(self.LINE, text)
        self.assertIn("Never add it yourself", text)

    def test_sync_offers_replacement_for_the_old_line(self):
        # CH-64: a bullet from before 1.5.0 names the Grep or Glob tool; /sync reports it.
        text = self.read("commands/sync.md")
        self.assertIn("search with the Grep tool or the Glob tool", text)
        self.assertIn("report it as out of date and offer this exact line to replace it", text)

    def test_docs_and_changelog_mention_it(self):
        self.assertIn("Harness section", self.read("docs/agents.md"))
        log = self.read("CHANGELOG.md")
        self.assertIn("**Main sessions get the Files and shell rules.**", log)
        self.assertIn("(CH-36)", log)


class PlanReviewTextTest(unittest.TestCase):
    """CH-35: the plan reviewer is read-only, has all seven checks and the three finding groups;
    /plan-review saves its report to planning.reviewPath; /plan gates tickets on the review."""

    def read(self, rel):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            return f.read()

    def test_agent_tools_and_checks(self):
        path = os.path.join(ROOT, "agents", "plan-reviewer.md")
        tools = [t.strip() for t in frontmatter(path)["tools"].split(",")]
        self.assertEqual(tools, ["Read", "Bash"])
        text = self.read("agents/plan-reviewer.md")
        for n, word in enumerate(("Coverage", "Twins", "Size", "Dependencies and waves",
                                  "Review levels", "Findings citations", "Production actions"), 1):
            self.assertIn(f"{n}. **{word}.**", text)
        self.assertIn("tickets.twinPlatforms", text)
        for group in ("**Must-fix**", "**Should-fix**", "**Nit**"):
            self.assertIn(group, text)
        self.assertIn("never write the review file", text)

    def test_command_names_review_path_and_groups(self):
        text = self.read("commands/plan-review.md")
        self.assertIn("planning.reviewPath", self.read("docs/planning.md"))
        self.assertIn("reviewPath", text)
        self.assertIn("plan-reviewer", text)
        self.assertIn("Write tool", text)
        self.assertIn("**must-fix**", text)
        self.assertIn("**should-fix**", text)
        self.assertIn("**nit**", text)

    def test_plan_offers_review_and_gates_tickets(self):
        text = self.read("commands/plan.md")
        self.assertIn("--review", text)
        self.assertIn("/plan-review", text)
        self.assertIn("more than one task", text)
        self.assertIn("No ticket is written until the owner has read the review and approved", text)
        self.assertIn("have the owner explicitly waive it", text)

    def test_plan_writes_a_draft_for_the_review(self):
        text = self.read("commands/plan.md")
        self.assertIn("first write the drafted contract to the plan location", text)
        self.assertIn("`Status: draft, not approved`", text)
        self.assertIn("by editing that same draft, then review again", text)
        self.assertIn("first apply the owner's step 6 corrections to it, then change its status line to "
                      "`Status: approved <yyyy-mm-dd>`", text)
        self.assertIn("which stays as the record", text)
        self.assertIn("writes no draft before approval", text)
        self.assertIn("make the last line of this summary an offer to run the review", text)
        self.assertLess(text.index("Draft the contract"), text.index("first write the drafted contract"))
        self.assertIn("a draft written by `/plan` counts", self.read("commands/plan-review.md"))

    def test_review_fallbacks(self):
        self.assertIn("`git diff/log/show/grep`", self.read("agents/plan-reviewer.md"))
        text = self.read("commands/plan-review.md")
        self.assertIn("If Write is refused, show the whole report in the conversation", text)
        self.assertIn("do not try another way to write it", text)


class LightReviewTextTest(unittest.TestCase):
    """CH-42: minor notes do not start a fix loop; self-review is a coordinator review with a
    guardrail; the review levels are named standard, self-review and high-risk."""

    def read(self, rel):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            return f.read()

    def test_review_minor_notes_rule(self):
        t = self.read("commands/review.md")
        self.assertIn("**Minor notes** never start a fix loop.", t)
        for phrase in ("cannot change behaviour", "a comment or docstring (not code)",
                       "Never code in an executable file", "`commands/` or `agents/` prompt file",
                       "anything on a `high-risk` ticket",
                       "Amend the ticket's single commit in the worktree",
                       "other Minor goes to the ticket's Follow-ups",
                       "becomes Important, with a reason"):
            self.assertIn(phrase, t.replace("\n", " "))
        self.assertIn("Never edit the ticket's Findings or Evidence in this step", t)
        self.assertIn("still touches no 2a trigger", t)

    def test_review_self_review_substep(self):
        t = self.read("commands/review.md")
        self.assertIn("`self-review` ticket", t)
        for phrase in ("git diff <base>..HEAD", "high-risk list",
                       "-> set the Review level to `high-risk`", "A removed or skipped test",
                       "a weakened assertion", "`noqa`", "-> set it to `standard`",
                       "review it yourself", "fix it in the same commit",
                       "move the ticket to `standard` and run the reviewer",
                       "in the ticket's Evidence"):
            self.assertIn(phrase, t)
        # the check comes before the reviewer pick
        self.assertLess(t.index("`self-review` ticket"), t.index("Pick reviewers"))

    def test_close_ticket_matches_review(self):
        t = self.read("commands/close-ticket.md")
        self.assertIn("for a `self-review` ticket, a coordinator review (see /review)", t)
        self.assertNotIn("when the project allows it", t)
        self.assertIn("already in the ticket's commit", t)
        self.assertNotIn("Do not edit Findings, Evidence or Follow-ups for the owner", t)

    def test_self_review_triggers_live_only_in_review(self):
        for rel in ("commands/plan.md", "commands/start-ticket.md", "templates/ticket-template.md",
                    "docs/tickets/TEMPLATE.md", "docs/agents.md"):
            # CH-55: the Harness section template no longer carries the review policy
            with self.subTest(rel=rel):
                t = self.read(rel)
                # CH-55: docs and templates use the full name; command prompts keep the short one
                name = "`/review`" if rel.startswith("commands/") else "`/dev-harness:review`"
                self.assertIn(name + " moves it up if the diff is not that light", t)
                self.assertNotIn("removed test", t)
                self.assertNotIn("test-threshold", t)
        self.assertIn("`self-review` ticket may instead be done by you in the worktree",
                      self.read("commands/start-ticket.md"))
        self.assertIn("`+ SF` (silent-failure-hunter)", self.read("templates/ticket-template.md"))
        self.assertIn("`self-review`, `standard` or `high-risk`", self.read("commands/plan.md"))

    def test_plan_review_brief_points_at_the_rules(self):
        """CH-48: the plan-reviewer brief no longer restates the Files and shell rules."""
        t = self.read("commands/plan-review.md")
        self.assertIn('"Follow the Files and shell rules in your agent definition."', t)
        self.assertNotIn("Pass these rules into the plan-reviewer brief", t)
        self.assertNotIn("in a few lines (one plain command", t)
        self.assertNotIn("docs/test-only", self.read("templates/CLAUDE-harness-section.md"))

    def test_no_ordinary_review_level(self):
        for folder in ("commands", "agents", "templates"):
            for p in sorted(glob.glob(os.path.join(ROOT, folder, "*.md"))):
                rel = os.path.relpath(p, ROOT)
                with self.subTest(file=rel):
                    self.assertNotIn("rdinary", self.read(rel))
        self.assertNotIn("rdinary", self.read("docs/agents.md"))


class LoopFixesTextTest(unittest.TestCase):
    """CH-51: a stop rule for a check that keeps failing, recovery after a failed integrated
    check, parallel CHANGELOG entries at close, and one round-limit rule."""

    def read(self, rel):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            return f.read()

    def test_implementers_stop_after_three_attempts(self):
        for rel in ("agents/implementer.md", "agents/implementer-advanced.md"):
            with self.subTest(rel=rel):
                t = self.read(rel)
                self.assertIn("still fails after three different attempts", t)
                self.assertIn("stop and report what you tried and the last output", t)

    def test_close_ticket_reports_a_failed_integrated_check(self):
        t = self.read("commands/close-ticket.md")
        self.assertIn("already on the integration branch", t)
        self.assertIn("`git revert <sha>`, or a fix forward", t)
        self.assertIn("Never reset the integration branch", t)

    def test_close_ticket_keeps_both_changelog_entries(self):
        t = self.read("commands/close-ticket.md")
        self.assertIn("the CHANGELOG's Unreleased section", t)
        self.assertIn("keep both, newest first", t)

    def test_review_round_limit_follows_the_ticket(self):
        t = self.read("commands/review.md")
        self.assertIn("the ticket's own limit when its Done criteria set one", t)
        self.assertIn("otherwise 3", t)
        self.assertNotIn("**Round limit: 3.**", t)

    def test_agents_doc_does_not_call_the_paragraph_short(self):
        self.assertNotIn("one short **Files and shell** paragraph", self.read("docs/agents.md"))

    def test_review_checks_the_worktree_is_unchanged(self):
        # CH-57: the guard cannot see every reviewer write, so /review compares the worktree.
        t = self.read("commands/review.md")
        self.assertIn("Before you start the reviewers, record `git -C <absolute worktree path> rev-parse HEAD`"
                      " and `git -C <absolute worktree path> status --porcelain`", t)
        self.assertIn("When the reviewers finish, run both commands again", t)
        self.assertIn("Don't act on the verdict until the difference is explained", t)
        self.assertIn("Never reset, clean or restore the worktree yourself", t)
        self.assertLess(t.index("Before you start the reviewers"), t.index("5. On `CHANGES REQUIRED`"))
        self.assertIn("compares them after", self.read("docs/agents.md"))


class CurrentClaudeCodeTextTest(unittest.TestCase):
    """CH-55: prompts and docs match current Claude Code (no default Grep/Glob tools, built-in
    /plan and /review, gitignore-style deny rules, CLAUDE.md already loaded, trimmed template)."""

    READ_ONLY = ("reviewer", "high-risk-reviewer", "silent-failure-hunter", "plan-reviewer")
    SEARCH = "search with `grep` or `find` as one plain Bash command"

    def read(self, rel):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            return f.read()

    def test_read_only_agents_list_read_and_bash(self):
        for name in self.READ_ONLY:
            with self.subTest(agent=name):
                tools = frontmatter(os.path.join(ROOT, "agents", name + ".md"))["tools"]
                self.assertEqual([t.strip() for t in tools.split(",")], ["Read", "Bash"])

    def test_no_prompt_tells_a_session_to_use_grep_or_glob(self):
        for folder in ("agents", "commands", "templates"):
            for p in sorted(glob.glob(os.path.join(ROOT, folder, "*.md"))):
                rel = os.path.relpath(p, ROOT)
                with self.subTest(file=rel):
                    t = self.read(rel)
                    self.assertNotIn("Grep and Glob", t)
                    self.assertNotIn("Grep, Glob", t)
        for rel in ("CLAUDE.md", "templates/CLAUDE-harness-section.md", "commands/sync.md"):
            with self.subTest(file=rel):
                self.assertIn(self.SEARCH, self.read(rel))
        for name in self.READ_ONLY + ("implementer", "implementer-advanced"):
            with self.subTest(agent=name):
                self.assertIn(self.SEARCH, self.read(f"agents/{name}.md"))

    def test_agents_know_root_claude_md_is_in_context(self):
        for name in ("reviewer", "high-risk-reviewer", "plan-reviewer", "implementer",
                     "implementer-advanced"):
            with self.subTest(agent=name):
                t = self.read(f"agents/{name}.md")
                self.assertIn("root `CLAUDE.md` is already in your context", t)
                self.assertNotIn("Read root `CLAUDE.md`", t)
                self.assertNotIn("Read the project's root `CLAUDE.md`", t)

    def test_user_facing_examples_use_full_command_names(self):
        readme = self.read("README.md")
        quick = readme[readme.index("## Quickstart"):readme.index("## What the guards do")]
        self.assertIn("`/dev-harness:plan Make search ignore accents`", quick)
        self.assertIn("`/dev-harness:review WEB-1`", quick)
        self.assertNotIn("`/plan ", quick)
        self.assertNotIn("`/review ", quick)
        self.assertIn("`/dev-harness:plan`", self.read("templates/CLAUDE-harness-section.md"))
        contributing = self.read("CONTRIBUTING.md")
        self.assertIn("`/dev-harness:plan`", contributing)
        self.assertIn("`/dev-harness:review`", contributing)

    def test_docs_and_ticket_templates_use_full_names(self):
        bare = re.compile(r"`/(plan|review)( [^`]*)?`")
        for rel in ("docs/agents.md", "docs/configuration.md", "templates/ticket-template.md",
                    "docs/tickets/TEMPLATE.md", "CONTRIBUTING.md",
                    "templates/CLAUDE-harness-section.md"):  # README names them as built-ins
            with self.subTest(file=rel):
                self.assertIsNone(bare.search(self.read(rel)))

    def test_template_keeps_project_facts_only(self):
        t = self.read("templates/CLAUDE-harness-section.md")
        for gone in ("**Review policy**", "**Coordinator (main session)**", "/model opus",
                     "**How tickets work**", "implementer-advanced", "States: Planned",
                     "/start-ticket <id>"):
            self.assertNotIn(gone, t)
        for kept in ("**Plans / spec**", "**Handoff / progress doc**", "**Evidence**",
                     "**Worktrees**", "**Commit format**", "**Verify**",
                     "**Build caches and devices**", "**High-risk categories**",
                     "**Boundaries - stop and ask the owner**", "**Files and shell**",
                     "**Changing the ticket flow**"):
            self.assertIn(kept, t)

    def test_guards_doc_deny_rule_example(self):
        t = self.read("docs/guards.md")
        self.assertIn('"Read(.env)",\n      "Read(.env.*)"', t)
        self.assertNotIn("Read(./.env)` rule above stops", t)
        self.assertNotIn("Not confirmed here", t)
        self.assertIn("`sandbox.filesystem.denyRead`", t)
        self.assertIn("a recursive search", t)

    def test_readme_does_not_promise_a_recursive_search_block(self):
        t = self.read("README.md")
        self.assertNotIn("| Read keys, `.env` files or other credentials | Blocked |", t)
        self.assertIn("a recursive search such as `grep -rn TOKEN .` is not seen", t)

    def test_ticket_init_prints_the_sandbox_snippet(self):
        t = self.read("commands/ticket-init.md")
        for phrase in ('"sandbox": {', '"enabled": true', '"filesystem": {', '"denyRead": [',
                       '"./**/.env"', '"./**/*.pem"', "never write it yourself",
                       '"permissions": {', '"deny": ["Read(.env)", "Read(.env.*)"]',
                       "`.claude/settings.json` (shared) or `.claude/settings.local.json`",
                       "not `~/.claude/settings.json`", "relative to `~/.claude`",
                       "bubblewrap", "`.git/config`, `.git/hooks`", "decline unsandboxed retries",
                       "`cp .env.example .env` fails inside the sandbox", "not verified in a live"):
            self.assertIn(phrase, t)
        g = self.read("docs/guards.md")
        self.assertIn("Do not paste it into `~/.claude/settings.json`", g)
        self.assertIn("but to `~/.claude` in user settings", g)
        self.assertIn("`~/**/.env`", g)
        self.assertIn("`cp .env.example .env` fails inside the sandbox", g)

    def test_notification_hook_text(self):
        t = self.read("docs/guards.md")
        self.assertIn("Ghostty, Kitty and iTerm2", t)
        self.assertIn("iTerm2 only after you turn on its alert settings", t)
        self.assertIn('"notify": false', t)


if __name__ == "__main__":
    unittest.main()
