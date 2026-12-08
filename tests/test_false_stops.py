"""CH-46: commands that stopped although they read no credential and weaken nothing. Each
narrowing covers one exact shape; its neighbours keep blocking or asking. End-to-end through
guard.py; rows for the Bash cases are also in tests/data/guard_corpus.txt.
Run: python3 -m unittest tests.test_false_stops"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_guard import GuardTestCase, load_guard, run  # noqa: E402

# A platform name that is not this one, and this one, for the weakening tests.
HERE = sys.platform
OTHER = "win32" if HERE != "win32" else "linux"
OTHER_OS = "nt" if os.name != "nt" else "posix"


class CredentialSearchTests(GuardTestCase):
    """A search whose pattern names a credential path, with no credential file operand."""

    PASS = [
        "grep '.env' README.md",  # the trigger
        'grep ".env" README.md',
        "grep .env README.md",
        "rg '.env' README.md",
        "grep -rn '.env' docs",
        "grep -n -- '.env' README.md",
        "grep -e '.env' README.md",
        "grep -i -e '.env' -e 'key.pem' docs/setup.md",
        "grep '.env' README.md -n",
        "rg -n 'AuthKey_AB.p8' docs",
        "grep 'service-account.json' README.md",
    ]
    STILL_BLOCK = [
        # a credential file operand, in every position
        "grep TOKEN .env", "grep -r x .env", "grep -e x -- .env", "rg x .env",
        "grep '.env' .env", "grep -e '.env' .env", "grep '.env' README.md .env",
        "grep '.env' .env.local", "grep '.env' config/key.pem", "grep '.env' ~/.ssh/id_rsa",
        "rg -n '.env' docs/.env", "grep -- '.env' .env",
        # patterns from a file, or an option that is not on the searcher's list
        "grep -f .env", "grep -f .env README.md",
        "rg --pre cat '.env' README.md", "rg -g .env TOKEN .", "grep -d read '.env' .env",
        # without argument reordering (POSIXLY_CORRECT), a pattern after a file is a file
        "grep README.md -e '.env'", "grep x README.md -e .env",
        # expansions, chains, pipes, redirects, other spellings of the searcher
        "grep x $(cat .env)", "grep x `cat .env`", "grep '.env' README.md; cat .env",
        "grep '.env' README.md && cat .env", "grep '.env' README.md | cat .env",
        "grep '.env' < .env", "grep '.env' README.md > out.txt; cat .env",
        "command grep '.env' .env", "/usr/bin/grep '.env' README.md .env",
        "sudo grep '.env' .env", "FOO=1 grep '.env' .env",
        "grep '.env' README.md\ncat .env", "grep '.env' README.md # .env",
        "xargs grep '.env' < list.txt .env",
    ]

    def test_search_pattern_is_not_a_read(self):
        for cmd in self.PASS:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd), "allow")

    def test_credential_operands_still_block(self):
        for cmd in self.STILL_BLOCK:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd), "block")

    def test_protected_paths_from_the_config(self):
        self.config(protectedPaths=["secrets/**"])
        self.assertEqual(self.bash("grep 'secrets/api' README.md"), "allow")
        self.assertEqual(self.bash("grep api secrets/api.txt"), "block")
        self.assertEqual(self.bash("grep 'secrets/api' secrets/api.txt"), "block")


class TemplateCopyTests(GuardTestCase):
    """`cp <template> <credential path>`: the template is read, the credential path is written."""

    PASS = [
        "cp .env.example .env",  # the trigger
        "cp .env.sample .env",
        "cp config/.env.template config/.env",
        "cp .env.example .env.local",
        "cp '.env.example' '.env'",
    ]
    STILL_BLOCK = [
        "cp .env .env.example", "cp .env /tmp/x", "mv .env x", "cp .env.local .env",
        "cp .env.example .env && cat .env", "cp .env.example .env; cat .env",
        "cp .env.example .env\ncat .env",
        "cp .env.example .env .env.local",  # three operands: the last is a folder, .env is read
        "cp -n .env.example .env", "cp -- .env.example .env", "cp -r .env.example .env",
        "cp .env.EXAMPLE .env",  # the template exemption is case-sensitive, as in matches()
        "cp .env.example/ .env", "cp *.example .env", "cp $SRC .env",
        "cp .env.example $(cat .env)", "mv .env.example .env", "rsync .env.example .env",
        "\\cp .env.example .env", "/bin/cp .env.example .env", "sudo cp .env.example .env",
    ]

    def test_copy_from_a_template_is_not_a_read(self):
        for cmd in self.PASS:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd), "allow")

    def test_copies_that_read_a_credential_still_block(self):
        for cmd in self.STILL_BLOCK:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd), "block")

    def test_copy_of_the_whole_folder_is_a_gap_as_before(self):
        # A recursive copy names no credential path, so the rule cannot see the .env it copies.
        # Unchanged by CH-46 (it passed on the base too); see docs/guards.md, known gaps.
        self.assertEqual(self.bash("cp -r . /tmp/x"), "allow")


class CertificateTests(GuardTestCase):
    """Not narrowed: a .pem name does not say whether the file is a certificate or a key."""

    def test_pem_reads_still_block(self):
        for cmd in ["openssl x509 -in cert.pem -noout -text", "openssl rsa -in key.pem",
                    "openssl pkey -in x.pem", "openssl x509 -in key.pem -noout -text",
                    "cat cert.pem", "grep BEGIN cert.pem"]:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd), "block")

    def test_pem_named_only_in_a_search_pattern_passes(self):
        self.assertEqual(self.bash("grep 'cert.pem' docs/tls.md"), "allow")


class GcloudFilterTests(GuardTestCase):
    """`--filter=update` is filter text; gcloud's own update, delete, deploy still ask."""

    PASS = [
        "gcloud compute instances list --filter=update",  # the trigger
        "gcloud logging read --filter=delete --limit=5",
        "gcloud compute operations list --filter=set-iam-policy",
        "gcloud run revisions list --filter=deploy --format=json",
    ]
    STILL_ASK = [
        "gcloud run services update demo", "gcloud run deploy demo",
        "gcloud compute instances delete vm1", "gcloud projects set-iam-policy p policy.json",
        "gcloud run services update-traffic demo --to-latest",
        "gcloud compute instances bulk-delete --name-pattern=x",
        "gcloud run services update demo --filter=update",
        "gcloud compute instances list --filter=update; gcloud compute instances delete vm1",
        "gcloud compute instances list --filter=update && gcloud run deploy demo",
        "gcloud compute instances list --filter=update\ngcloud run deploy demo",
        "gcloud compute instances list --filter=\"update\"",
        "gcloud compute instances list --filter='delete'",
        "gcloud compute instances list --filter= update",
        "gcloud compute instances list --filter update",
        "gcloud compute instances list --FILTER=update",
        "gcloud compute instances list --filter=x,update",
        "gcloud compute instances list --format=update",
        "gcloud compute instances list --filter=update update",
        # the filter text could become another command's verb at run time: only one inert
        # gcloud command, with nothing else on the line, is exempt
        "gcloud --version; echo --filter=delete | cut -d= -f2 | xargs gcloud compute instances",
        "gcloud --version; X=--filter=delete; gcloud compute instances ${X#--filter=} vm1",
        "gcloud compute instances list --filter=delete | xargs gcloud compute instances",
        "gcloud compute instances list --filter=update > out.txt",
        "gcloud compute instances list --filter=$(echo update)",
        "gcloud compute instances \"$V\" --filter=delete",
        "sudo gcloud compute instances list --filter=delete",
        "command gcloud compute instances list --filter=delete",
        "/usr/bin/gcloud compute instances list --filter=delete",
        "x gcloud compute instances list --filter=delete",
        "gcloud compute instances list --filter=delete # note",
    ]

    def test_filter_text_is_not_a_command(self):
        for cmd in self.PASS:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd), "allow")

    def test_real_verbs_still_ask(self):
        for cmd in self.STILL_ASK:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd), "ask")


def deco(text):
    return text + "\ndef test_a():\n    pass\n"


class PlatformSkipTests(GuardTestCase):
    """A unittest skipIf / skipUnless on a platform condition that leaves the test running on
    this machine is not a weakening; every other skip still asks."""

    def edit(self, new, old="def test_a():\n    pass\n"):
        return run("edit", {"file_path": "tests/test_a.py", "old_string": old,
                            "new_string": new}, self.cwd)

    def test_platform_skip_that_runs_here_passes(self):
        cases = [
            f'@unittest.skipIf(sys.platform == "{OTHER}", "not on {OTHER}")',
            f"@unittest.skipIf(sys.platform=='{OTHER}','x')",
            f'@unittest.skipUnless(sys.platform == "{HERE}", "only here")',
            f'@unittest.skipIf(sys.platform != "{HERE}", "only here")',
            f'@unittest.skipIf(not sys.platform.startswith("{HERE}"), "only here")',
            f'@unittest.skipUnless(sys.platform.startswith("{HERE[:3]}"), "only here")',
            f'@unittest.skipIf(sys.platform.startswith("{OTHER}"), "not there")',
            f'@unittest.skipIf(os.name == "{OTHER_OS}", "posix paths")',
            f'@unittest.skipUnless(os.name == "{os.name}", "x")',
            '@unittest.skipIf(platform.system() == "Plan9", "x")',
            f'@unittest.skipIf(\n    sys.platform == "{OTHER}",\n    "multi-line")',
            f'    @unittest.skipIf(sys.platform == "{OTHER}", "a method")  ',
        ]
        for line in cases:
            with self.subTest(line=line):
                self.assertEqual(self.edit(deco(line)), "allow")

    def test_other_skips_still_ask(self):
        cases = [
            '@unittest.skip("broken")', "@unittest.skip", '@skip("x")',
            '@unittest.skipIf(True, "off")', '@unittest.skipIf(1, "off")',
            '@unittest.skipUnless(False, "off")', '@unittest.skipUnless(0, "off")',
            "@pytest.mark.skip", '@pytest.mark.skip(reason="x")', "@pytest.mark.xfail",
            # a platform skip that switches the test off on this machine
            f'@unittest.skipIf(sys.platform == "{HERE}", "not here")',
            f'@unittest.skipUnless(sys.platform == "{OTHER}", "only there")',
            f'@unittest.skipIf(sys.platform != "{OTHER}", "only there")',
            f'@unittest.skipIf(sys.platform.startswith("{HERE}"), "not here")',
            f'@unittest.skipUnless(not sys.platform.startswith("{HERE}"), "x")',
            f'@unittest.skipIf(os.name == "{os.name}", "x")',
            # anything beyond one platform test, a plain reason and the end of the line
            f'@unittest.skipIf(sys.platform == "{OTHER}" or True, "x")',
            f'@unittest.skipIf(True or sys.platform == "{OTHER}", "x")',
            f'@unittest.skipIf(sys.platform == "{OTHER}", reason="x")',
            f'@unittest.skipIf(sys.platform == "{OTHER}", "x" + why)',
            f'@unittest.skipIf(sys.platform == "{OTHER}", "x\\" or True or \\"")',
            f'@unittest.skipIf(sys.platform == "{OTHER}", "x") or unittest.skip("y")',
            f'@unittest.skipIf(sys.platform == "{OTHER}", "x")  # noqa',
            f'@unittest.skipIf(sys.platform == "{OTHER}", "x"); x = 1',
            f'@unittest.skipIf(sys.platform == f"{{x}}", "x")',
            f'@unittest.skipIf(sys.platform == "{OTHER}")',
            f'@unittest.skipIf(SKIP, "x")', '@unittest.skipIf(not_on_ci(), "x")',
            f'@unittest.skipIf(sys.platform in ("{OTHER}",), "x")',
            f'@skipIf(sys.platform == "{OTHER}", "imported name")',
            f'@unittest.skipIf(sys.platform == "{OTHER}", "x")\n@unittest.skip("y")',
            f'@unittest.skipIf(sys.version_info < (3, 9), "x")',
        ]
        for line in cases:
            with self.subTest(line=line):
                self.assertEqual(self.edit(deco(line)), "ask")

    def test_end_of_an_edit_piece_is_not_the_end_of_the_line(self):
        # The file may go on after new_string on the same line (`PLACEHOLDER and
        # unittest.skip("y")`), so an Edit or MultiEdit piece needs its own newline after the
        # reason; only a Write's content ends where the file ends.
        skip = f'@unittest.skipIf(sys.platform == "{OTHER}", "x")'
        self.assertEqual(self.edit(skip, "PLACEHOLDER"), "ask")
        self.assertEqual(self.edit(skip + "  ", "PLACEHOLDER"), "ask")
        self.assertEqual(run("edit", {"file_path": "tests/test_a.py", "edits": [
            {"old_string": "PLACEHOLDER", "new_string": skip}]}, self.cwd), "ask")
        self.assertEqual(self.edit(skip + "\n", "PLACEHOLDER\n"), "allow")
        self.assertEqual(self.edit(skip + "\r\n", "PLACEHOLDER\r\n"), "allow")
        self.assertEqual(run("edit", {"file_path": "test_c.py", "content": skip}, self.cwd),
                         "allow")  # a Write: the file ends there

    def test_newline_joining_multiedit_pieces_is_not_a_line_end(self):
        skip = f'@unittest.skipIf(sys.platform == "{OTHER}", "x")'

        def multi(*pieces):
            return run("edit", {"file_path": "tests/test_a.py", "edits": [
                {"old_string": f"P{i}", "new_string": p} for i, p in enumerate(pieces)]},
                self.cwd)
        self.assertEqual(multi(skip, "x = 1"), "ask")
        self.assertEqual(multi(skip + "  ", "x = 1"), "ask")
        self.assertEqual(multi("x = 1", skip), "ask")
        self.assertEqual(multi(skip + "\n", "x = 1"), "allow")
        self.assertEqual(multi("x = 1", skip + "\ndef test_a():"), "allow")

    def test_a_platform_skip_at_the_end_of_old_string_hides_nothing(self):
        skip = f'@unittest.skipIf(sys.platform == "{OTHER}", "x")'
        self.assertEqual(self.edit(skip + '\n@unittest.skip("y")', skip), "ask")

    def test_turning_a_platform_skip_on_here_asks(self):
        old = deco(f'@unittest.skipIf(sys.platform == "{OTHER}", "x")')
        new = deco(f'@unittest.skipIf(sys.platform == "{HERE}", "x")')
        self.assertEqual(self.edit(new, old), "ask")
        self.assertEqual(self.edit(old, new), "allow")  # removing a skip that ran here

    def test_write_and_multiedit(self):
        path = os.path.join(self.cwd, "test_b.py")
        with open(path, "w") as f:
            f.write("import unittest\n")
        good = f'import unittest\n@unittest.skipIf(sys.platform == "{OTHER}", "x")\n'
        bad = f'import unittest\n@unittest.skipIf(sys.platform == "{HERE}", "x")\n'
        self.assertEqual(run("edit", {"file_path": "test_b.py", "content": good}, self.cwd),
                         "allow")
        self.assertEqual(run("edit", {"file_path": "test_b.py", "content": bad}, self.cwd), "ask")
        self.assertEqual(run("edit", {"file_path": "a.py", "edits": [
            {"old_string": "x", "new_string": bad}]}, self.cwd), "ask")

    def test_project_markers_still_count_platform_skips(self):
        line = deco(f'@unittest.skipIf(sys.platform == "{OTHER}", "x")')
        self.config(weakeningMarkers=[r"@unittest\.skipIf"])
        self.assertEqual(self.edit(line), "ask")
        self.config(weakeningMarkers=[r"@(unittest\.)?skip"])  # spelled as the built-in one
        self.assertEqual(self.edit(line), "ask")


class PlatformEvaluationTests(unittest.TestCase):
    """The condition is worked out for the machine the guard runs on, not read as text."""

    @classmethod
    def setUpClass(cls):
        cls.guard = load_guard()

    def added(self, line):
        return self.guard.added_weakening("", deco(line))

    def test_same_text_decides_by_platform(self):
        line = '@unittest.skipIf(sys.platform == "win32", "posix only")'
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertEqual(self.added(line), [])
        with mock.patch.object(sys, "platform", "win32"):
            self.assertEqual(self.added(line), [self.guard.SKIP_MARKER])

    def test_platform_system(self):
        line = '@unittest.skipUnless(platform.system() == "Linux", "x")'
        import platform
        with mock.patch.object(platform, "system", return_value="Linux"):
            self.assertEqual(self.added(line), [])
        with mock.patch.object(platform, "system", return_value="Darwin"):
            self.assertEqual(self.added(line), [self.guard.SKIP_MARKER])

    def test_an_error_counts_as_a_skip(self):
        line = '@unittest.skipUnless(platform.system() == "Linux", "x")'
        import platform
        with mock.patch.object(platform, "system", side_effect=OSError):
            self.assertEqual(self.added(line), [self.guard.SKIP_MARKER])

    def test_skip_marker_is_the_built_in_one(self):
        self.assertIn(self.guard.SKIP_MARKER, self.guard.WEAKENING_MARKERS)


if __name__ == "__main__":
    unittest.main()
