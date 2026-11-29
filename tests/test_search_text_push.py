"""CH-37: a read-only search whose pattern names a publish (`grep -n "git push origin main" notes`)
is not a publish. Only an inert pattern argument of a searcher that is the whole command is
exempt; everything else keeps asking (or is blocked under "deny"). End-to-end rows are in
tests/data/guard_corpus.txt. Run: python3 -m unittest tests.test_search_text_push"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "hooks", "scripts"))
import bash_rules  # noqa: E402
import shell_scan  # noqa: E402

# The owner's trigger, made generic: a double-quoted grep BRE with `\*` and `\|`.
TRIGGER = ('grep -n "1.4.0 release\\*\\*\\|git push origin main v1.4.0\\|build the bundle from '
           'the tag" /work/app/docs/STATUS.md')

SEARCHES = [
    TRIGGER,
    'grep -n "git push origin main" docs/STATUS.md',
    "rg 'gh release create' docs",
    "grep -rn 'git push' README.md",
    "rg 'gh pr create' -n",
    "egrep 'git push|gh pr merge' notes.md",
    'fgrep "gh repo delete" a.txt',
    "grep git-push notes.md",  # a plain unquoted word
    "grep -e 'git push' -e \"gh pr create\" -n docs",
    "grep -e'git push' notes.md",
    "grep -ie 'git push' notes.md",
    "grep --regexp='git push' notes.md",
    "grep --regexp 'gh gist create' notes.md",
    "grep -A 3 -i \"git push\" notes.md",
    "grep -C2 -rn 'git push' docs",
    "grep -rn --include='*.md' 'git push' docs",
    "grep -- 'git push' notes.md",
    "grep 'git push' notes.md -n",
    "grep \"git push\\.\" notes.md",
    "grep 'it'\"'\"'s git push' notes.md",  # adjacent quoted pieces
    "rg -t md -g '*.md' 'git push' docs",
    "rg -n --glob='*.md' 'gh release new' docs",
    "git grep -n 'git push'",
    "git grep -e \"gh release create\" -- docs",
    "git log --grep 'git push' --oneline",
    "git log --grep=\"gh pr merge\" -n 5",
    "git log -i --grep='git push' -5 main",
    "\tgrep  'git push'  notes.md ",
    "grep 'git\npush' notes.md",  # a newline inside single quotes is literal text
]

STILL_PUBLISH = [
    # expansions and quoting the reader does not place
    'grep "$(git push)" notes.md', "grep \"`git push`\" notes.md", "grep `git push` notes.md",
    "grep $(git push) notes.md", "grep \"${X}git push\" notes.md", "grep $'git push' notes.md",
    "grep \"git push\\$x\" notes.md", "grep \"a\\\\|git push\" notes.md",
    "grep \"git push\\\"\" notes.md", "grep \"git push!\" notes.md", "grep 'git push' ~/notes.md",
    "grep 'git push' *.md", "grep 'git push' {a,b}.md", "grep 'git push' =notes",
    "grep \"git push\" notes.md # done", "grep '#1 git push' notes.md",
    "grep 'alias git push' notes.md", "grep 'git push",
    # eval, nested shells, xargs, pipes, chains and heredocs
    "eval grep 'git push' notes.md", "eval \"grep x notes.md; git push\"",
    "sh -c \"grep x notes.md; git push\"", "bash -c 'grep \"git push\" notes.md'",
    "grep x notes.md; git push", "grep x notes.md && git push", "grep x notes.md || git push",
    "grep x notes.md & git push", "grep x notes.md\ngit push", "grep 'git push' notes.md\n",
    "grep -l 'git push' notes.md | xargs git push", "xargs git push",
    "grep 'git push' notes.md | sh", "grep 'git push' notes.md | bash -s",
    "rg 'gh pr create' -n | sh", "grep 'git push' notes.md > out.txt", "grep 'git push' < notes.md",
    "sh <<'EOF'\ngrep 'git push' notes.md\nEOF",
    "cat <<'EOF' | sh\ngrep x notes.md; git push\nEOF",
    "grep 'git push' notes.md <<'EOF'\nx\nEOF",
    # a real push in every position
    "git push", "git push && grep 'git push' notes.md", "grep 'git push' notes.md && git push",
    "grep 'git push' notes.md; git push origin main", "(grep 'git push' notes.md); git push",
    "git push origin main; grep 'git push' notes.md",
    # the searcher is not the first word, or not spelled exactly so
    "command grep 'git push' notes.md", "sudo grep 'git push' notes.md",
    "env grep 'git push' notes.md", "FOO=1 grep 'git push' notes.md",
    "/usr/bin/grep 'git push' notes.md", "'grep' 'git push' notes.md", "\\grep 'git push' notes.md",
    "GREP 'git push' notes.md", "timeout 5 grep 'git push' notes.md",
    "GIT_PAGER='git push' git log --grep x", "git -C repo grep 'git push'",
    "git -c alias.grep='!git push' grep x", "git --no-pager grep 'git push'",
    # options the reader cannot place, or forms it does not know
    "grep -f 'git push' notes.md", "grep -e 'git push' -f pats notes.md",
    "grep --include 'git push' notes.md", "grep --reg 'git push' notes.md",
    "grep -A 'git push' notes.md", "grep -A x 'git push' notes.md", "grep -A² 'git push' x",
    "grep 'git push' -e", "grep 'git push' --regexp", "grep --regexp=x 'git push'",
    "grep -3 'git push' notes.md", "grep -d skip 'git push' notes.md",
    "rg --pre 'git push' notes.md", "rg --pre='git push' x notes.md", "rg -z 'git push' notes.md",
    "rg -r 'git push' x notes.md", "rg --pre-glob '*' 'git push' notes.md",
    "git grep -O'git push' x", "git grep --open-files-in-pager='git push' x",
    "git grep 'git push' --and -e x", "git grep -f pats 'git push'",
    "git log --grep 'git push' -S x", "git log -ip --grep 'git push'",
    "git log --author 'git push'", "git log 'git push'",
    # publish text outside the pattern word, or across words
    "grep x git push", "grep 'git push' git push", "grep git push",
    "grep -e git -e push notes.md", "grep -- x git -a -b -c -d -e -f -g -h -i push",
    "grep -e x 'git push'", "rg -g 'git push' x notes.md",
]


class SearchTextPushTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cwd = os.path.realpath(self._tmp.name)

    def decide(self, cmd, policy):
        result = bash_rules.check(cmd, {"pushPolicy": policy}, self.cwd, [self.cwd])
        return result[0] if result else "allow"

    def test_searches_for_publish_text_pass(self):
        for policy in ("ask", "deny"):
            for cmd in SEARCHES:
                with self.subTest(policy=policy, cmd=cmd):
                    self.assertEqual(self.decide(cmd, policy), "allow")

    def test_the_rest_still_asks_or_blocks(self):
        for policy, expected in (("ask", "ask"), ("deny", "block")):
            for cmd in STILL_PUBLISH:
                with self.subTest(policy=policy, cmd=cmd):
                    self.assertEqual(self.decide(cmd, policy), expected)

    def test_other_rules_keep_their_matching(self):
        # deploys and askCommands, credentials and protected configs are untouched
        self.assertEqual(self.decide("grep 'firebase deploy' notes.md", "ask"), "ask")
        self.assertEqual(self.decide("grep 'git push' .env", "ask"), "block")
        result = bash_rules.check("grep 'git push' notes.md",
                                  {"pushPolicy": "ask", "askCommands": ["git push"]},
                                  self.cwd, [self.cwd])
        self.assertEqual(result and result[0], "ask")

    def test_exempt_search_naming_a_deploy_asks_even_under_deny(self):
        # Review round 1: the search is not a publish, so "deny" does not block it; the deploy
        # and askCommands rules still match their own text and ask, under every policy.
        cmd = "grep -e 'git push' -e 'firebase deploy' notes.md"
        for policy in ("ask", "deny"):
            with self.subTest(policy=policy):
                self.assertEqual(self.decide(cmd, policy), "ask")
        for policy in ("ask", "deny"):
            with self.subTest(policy=policy, askCommands=True):
                result = bash_rules.check("grep -e 'git push' -e './deploy.sh' notes.md",
                                          {"pushPolicy": policy, "askCommands": ["./deploy.sh"]},
                                          self.cwd, [self.cwd])
                self.assertEqual(result and result[0], "ask")

    def test_scanner_disagreement_asks(self):
        real = shell_scan.shell_words

        def extra_word(text):
            return real(text) + ["x"]
        with mock.patch.object(shell_scan, "shell_words", side_effect=extra_word):
            self.assertEqual(self.decide("grep 'git push' notes.md", "ask"), "ask")

    def test_an_error_in_the_second_check_asks(self):
        real = bash_rules.ShellCheck

        class Failing(real):
            def run(self, cmd):
                if "git push" not in cmd:  # the check of the text with the pattern replaced
                    raise RuntimeError("boom")
                return super().run(cmd)
        with mock.patch.object(bash_rules, "ShellCheck", Failing):
            self.assertEqual(self.decide("grep 'git push' notes.md", "ask"), "ask")

    def test_carriage_return_asks(self):
        self.assertEqual(self.decide("grep 'git push' notes.md\r", "ask"), "ask")
        self.assertEqual(self.decide("grep 'git push\r' notes.md", "ask"), "ask")


if __name__ == "__main__":
    unittest.main()
