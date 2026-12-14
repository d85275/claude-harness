"""CH-52: the guard keeps the reviewer agents read-only. For a Bash call whose hook input names a
read-only reviewer agent (`agent_type`), git commands that change a repository and shell writes
outside the scratchpad / TMPDIR block, and a command the guard cannot read asks. Other agents and
the main session decide as before.
Run: python3 -m unittest tests.test_reviewer_readonly"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "hooks", "scripts")
GUARD = os.path.join(SCRIPTS, "guard.py")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, HERE)
import bash_rules  # noqa: E402
import test_guard_corpus  # noqa: E402

AGENTS = ("dev-harness:reviewer", "dev-harness:high-risk-reviewer",
          "dev-harness:silent-failure-hunter", "dev-harness:plan-reviewer")
# The main session (no agent_type, or a falsy one) and every other agent: unchanged.
OTHERS = (None, "", 0, False, "dev-harness:implementer", "dev-harness:implementer-advanced",
          "reviewer", "high-risk-reviewer", "Explore", "general-purpose", "my-plugin:reviewer",
          "DEV-HARNESS:REVIEWER", " dev-harness:reviewer")
UID = os.getuid() if hasattr(os, "getuid") else 0
RANK = {"allow": 0, "ask": 1, "block": 2}

# {proj}: the project (cwd), {wt}: a worktree in it, {scratch}: the session scratchpad
# (scratchpad_dir), {tmpdir}: TMPDIR of the hook, {home}: HOME, {claude}: /tmp/claude-<uid>.
BLOCKED_GIT = [
    "git commit -m x",
    'git -C {wt} commit -am "fix: x"',
    "git reset --hard HEAD~1",
    "git -C {wt} checkout main",
    "git checkout -- hooks/x.py",
    "git restore hooks/x.py",
    "git restore --staged hooks/x.py",
    "git switch -c other",
    "git rebase main",
    "git cherry-pick abc123",
    "git revert HEAD",
    "git merge feature/ab-01",
    "git am {scratch}/x.patch",
    "git apply {scratch}/x.patch",
    "git apply --check {scratch}/x.patch",
    "git stash",
    "git stash pop",
    "git stash push -m wip",
    "git stash drop",
    "git stash clear",
    "git branch -d feature/x",
    "git branch -D feature/x",
    "git branch -m old new",
    "git branch -M new",
    "git branch -f main HEAD~1",
    "git branch -c a b",
    "git branch --delete feature/x",
    "git branch --del feature/x",
    "git branch -u origin/main",
    "git branch newbranch",
    "git branch newbranch HEAD~1",
    "git branch -a feature/x",
    "git branch --sort=x newbranch",
    "git branch --no-merged -D feature/x",
    "git branch --frob",
    "git tag v1.0",
    "git tag -a v1.0 -m release",
    "git tag -d v1.0",
    "git tag --delete v1.0",
    "git tag -f v1.0 HEAD",
    "git tag --sort=v:refname v2.0",
    "git tag -v v1.0",
    "git worktree add {proj}/.worktrees/x -b feature/x",
    "git worktree remove {wt}",
    "git worktree move {wt} {proj}/y",
    "git worktree prune",
    "git worktree lock {wt}",
    "git worktree frob",
    "git worktree",
    "git push",
    "git push origin HEAD",
    "git -C {wt} push origin feature/ab-01",
    "git fetch origin",
    "git pull",
    "git update-ref refs/heads/main HEAD~1",
    "git config user.name x",
    "git config user.name",
    "git config --global user.email x@example.invalid",
    "git config --unset user.name",
    "git config --add remote.origin.fetch x",
    "git config set user.name x",
    "git config unset user.name",
    "git config -e",
    "git config --frob",
    "git config user.name list",
    "git config --global user.name get",
    "git -C {wt} config remote.origin.url list",
    "git config --repl user.email get",
    "git config --uns user.name",
    "git config get user.name x",
    "git config --list user.name x",
    "git notes add -m x",
    "git clean -fdx",
    "git rm hooks/x.py",
    "git mv a b",
    "git add -A",
    "git -C {wt} add hooks/x.py",
    # git options, spellings and wrappers
    "git -c core.pager=cat commit -m x",
    "git --config-env=core.editor=EDITOR commit",
    "git --git-dir={proj}/.git --work-tree={proj} commit -m x",
    "git --git-dir {proj}/.git add .",
    "git --no-pager -C {wt} reset --hard",
    "git -C {wt} -C sub add .",
    "git COMMIT -m x",
    "git Stash",
    "'git' commit -m x",
    "\\git commit -m x",
    "/usr/bin/git commit -m x",
    "git-commit -m x",
    "env GIT_DIR=x git commit -m x",
    "GIT_DIR={proj}/.git git add .",
    "timeout 60 git push",
    "nice -n 5 git add .",
    "nohup git add . &",
    "command git commit -m x",
    "exec git commit -m x",
    "time git commit -m x",
    "! git commit -m x",
    "{{ git add .; }}",
    "if true; then git add .; fi",
    "(cd {wt} && git add .)",
    "git -C {wt} status && git -C {wt} commit -m x",
    "git -C {wt} log | head -1; git stash",
    "git -C {wt} diff > {scratch}/d.patch; git -C {wt} apply -R {scratch}/d.patch",
    # nested shell text, and commands the guard cannot otherwise read
    "sh -c 'git commit -m x'",
    'bash -lc "git -C {wt} reset --hard"',
    "bash -c 'bash -c \"git add .\"'",
    "zsh -c 'cd {wt}; git checkout main'",
    'bash -c -- "git commit -m x"',
    'bash -ce -- "git add ."',
    'zsh -c -- "git reset --hard"',
    'env sh -c -- "git add ."',
    'timeout 5 bash -c - "git reset --hard"',
    'xargs bash -c -- "git add ."',
    'bash -c -o pipefail "git commit"',
    'bash -c +O extglob "git reset --hard"',
    'zsh -c -o errexit "git commit"',
    'bash -c -O extglob -- "git commit"',
    'bash -cO extglob "git commit"',
    'bash -co pipefail "git commit"',
    'dash -c -o errexit "git commit"',
    'ksh -c -o errexit "git commit"',
    "eval git add .",
    'git commit -m "$(date)"',
    "git commit -m \"$(printf 'a\\nb')\" && echo ok",
    "echo `date` && git add .",
    "git commit -F - <<'EOF'\nfeat: x\nEOF",
    "bash <<'EOF'\ngit add .\nEOF",
    "echo x | xargs git rm",
    "git ls-files | xargs -0 git add",
    "find {wt} -name '*.pyc' -exec git rm {{}} +",
]
BLOCKED_WRITES = [
    "echo x > {proj}/notes.txt",
    "echo x >> {wt}/hooks/x.py",
    "printf x 2> {proj}/err.log",
    "ls &> {proj}/ls.txt",
    "ls >| {proj}/ls.txt",
    "cat {wt}/x 1>{proj}/y",
    "TMPDIR={scratch}/t python3 -m unittest discover -s {wt}/tests > {proj}/out.txt 2>&1",
    "echo x > notes.txt",
    "{{ echo a; echo b; }} > {proj}/x",
    "> {proj}/x",
    ": > {proj}/x",
    "exec 3>{proj}/x",
    "cat <<EOF > {proj}/x\nhello\nEOF",
    "cat > {proj}/x <<'EOF'\nhello\nEOF",
    "cp {scratch}/x.py {wt}/hooks/x.py",
    "cp -r {scratch}/copy {proj}/copy",
    "cp -t {proj} {scratch}/a",
    "cp --target-directory={proj} {scratch}/a",
    "cp --target={proj} {scratch}/a",
    "cp {scratch}/a {proj}/x > /dev/null",
    "cp {scratch}/a {proj}/x 2>/dev/null",
    "mv {scratch}/a {proj}/a",
    "mv {proj}/a {scratch}/a",
    "rm {proj}/notes.txt",
    "rm -rf {wt}/build",
    "rm -f {proj}/*.pyc",
    "rm -- {proj}/x",
    "rm {scratch}/x 2 >/dev/null",
    "rmdir {proj}/empty",
    "unlink {proj}/x",
    "touch {proj}/x",
    "touch -r {scratch}/a {proj}/x",
    "mkdir -p {proj}/d",
    "mkdir -m 755 {proj}/d",
    "tee {proj}/x",
    "ls | tee -a {wt}/log.txt",
    "sed -i -e 's/a/b/' {wt}/hooks/x.py",
    "sed -i.bak 's/a/b/' {wt}/hooks/x.py",
    "sed --in-place=.bak 's/a/b/' {wt}/hooks/x.py",
    "sed -n -i -e p {wt}/hooks/x.py",
    "sed -i -es/a/b/ {wt}/hooks/x.py",
    "sed -i -e's/a/b/' {wt}/hooks/x.py",
    "sed -i -E --expression=s/a/b/ {wt}/hooks/x.py",
    "chmod +x {proj}/x",
    "chmod -R 755 {proj}/d",
    "chmod -w {proj}/x",
    "chown me {proj}/x",
    "chgrp staff {proj}/x",
    "truncate -s 0 {proj}/x",
    "dd if={scratch}/a of={proj}/b",
    "ln -s {scratch}/a {proj}/link",
    "install -m 644 {scratch}/a {proj}/a",
    "install -d {proj}/d",
    "shred -u {proj}/x",
    "tar -x -f {scratch}/base.tar -C {proj}",
    "tar xzf {scratch}/a.tgz",
    "tar -xf {scratch}/a.tar -C {scratch} -C ../../proj",
    "tar -cf {proj}/a.tar {wt}",
    "tar --create --file={proj}/a.tar {wt}",
    "gtar -xf {scratch}/a.tar -C {proj}",
    "bsdtar -xf {scratch}/a.tar -C {proj}",
    "gcp {scratch}/a {proj}/b",
    "grm {proj}/x",
    "gtouch {proj}/x",
    "gsed -i -e 's/a/b/' {proj}/x",
    "git archive -o {proj}/base.tar HEAD",
    "git -C {wt} archive --output={wt}/x.tar HEAD",
    "git -C {wt} archive --o={wt}/x.tar HEAD",
    "git -C {wt} archive -o x.tar HEAD",
    "git -C {wt} archive -o{proj}/x.tar HEAD",
    "git -C {wt} diff --output={proj}/d.patch",
    "git -C {wt} log -p --outp {proj}/d.patch",
    "cp {scratch}/a ~/a",
    "cp {scratch}/a {home}/a",
    "cp {scratch}/a {scratch}/link/a",
    "bash -c 'echo x > {proj}/x'",
    "sh -c 'rm -rf {wt}'",
    "sh -c -- 'rm -rf {wt}'",
    'sh -ec -o errexit "rm -rf {wt}"',
    'timeout 5 bash -c -o pipefail "rm -rf {wt}"',
    'bash -c -o pipefail "echo x > {wt}/f"',
    'dash -c -o errexit "rm -rf {wt}"',
    'ksh -c -o errexit "rm -rf {wt}"',
    "cp -S {scratch}/a {wt}/f",
    "cp -pS {scratch}/a {wt}/f",
    "cp -RS {scratch}/a {wt}/",
    "install -S /etc/hosts {wt}/f",
    "ginstall -D {scratch}/a {wt}/f",
    "ginstall -T {scratch}/a {wt}/f",
    "cp /etc/hosts \"5\">/dev/null; ls 5>/dev/null",
    "cp /etc/hosts '5'>/dev/null; ls 5>/dev/null",
    "cp /etc/hosts \\5>/dev/null; ls 5>/dev/null",
    "cp /etc/hosts \"5\" >/dev/null",
    "env FOO=1 rm {proj}/x",
    "timeout 5 rm {proj}/x",
    "RM {proj}/x",
    "$'\\x72m' {proj}/x",
    "r\\m {proj}/x",
    "time -p rm {proj}/x",
    "env -i rm {proj}/x",
    "rm -rf {claude}",
    "rm -rf {claude}/*",
    "cp {wt}/x {claude}/other-session/scratchpad/y",
    "cp {scratch}/a {tmpdir}/../proj/a",
    "cp {scratch}/a /etc/x",
    "cp {scratch}/a /dev/sda",
]
# Reads and the probes a reviewer runs (see agents/reviewer.md, Files and shell): allowed.
ALLOWED = [
    "git -C {wt} diff",
    "git -C {wt} diff 1c49857..HEAD --stat",
    "git -C {wt} diff 1c49857 -- hooks tests",
    "git -C {wt} log --oneline -5",
    "git -C {wt} log --format='%H %s' -3",
    "git -C {wt} show HEAD --stat",
    "git -C {wt} show HEAD:hooks/scripts/guard.py",
    "git -C {wt} status --short",
    "git -C {wt} rev-parse --abbrev-ref HEAD",
    "git -C {wt} ls-files hooks",
    "git -C {wt} cat-file -p HEAD",
    "git -C {wt} merge-base --is-ancestor 1c49857 HEAD",
    "git -C {wt} cherry main",
    "git -C {wt} blame hooks/scripts/guard.py",
    "git -C {wt} grep -n reviewer",
    "git -C {wt} archive -o {scratch}/base.tar 1c49857 hooks tests",
    "git -C {wt} archive --output={scratch}/x.tar HEAD",
    "git -C {wt} archive --format=tar HEAD > {scratch}/x.tar",
    "git -C {wt} diff --output={scratch}/d.patch",
    "git -C {wt} show HEAD:hooks/x.py > {scratch}/x.py",
    "git branch --list",
    "git branch",
    "git branch -a",
    "git branch -vv",
    "git branch --show-current",
    "git branch --contains HEAD",
    "git branch --merged main",
    "git branch --list 'feature/*'",
    "git -C {wt} worktree list",
    "git worktree list --porcelain",
    "git config --get user.name",
    "git config --list",
    "git config -l --show-origin",
    "git config get user.name",
    "git config --file {wt}/.gitmodules --get-regexp path",
    "git stash list",
    "git stash show -p",
    "git tag",
    "git tag -l 'v*'",
    "git tag -n",
    "git tag -n5 'v*'",
    "git tag --contains HEAD",
    "git tag --sort=v:refname",
    "git branch --no-merged main",
    "git branch --sort -committerdate",
    "git branch --sort=-committerdate --format=x",
    "git -C {wt} range-diff 1c49857..HEAD~1 1c49857..HEAD",
    "git for-each-ref refs/heads",
    "git show-ref",
    "git name-rev HEAD",
    "cp -S {scratch}/a {scratch}/b",
    'bash -c -o pipefail "git -C {wt} log -1 | head"',
    "sh -c -- 'ls {wt}'",
    "git --no-pager log -1",
    "git -C {wt} ls-tree HEAD",
    "git rev-list --count HEAD",
    "git describe --tags",
    "git help status",
    "git --version",
    "git",
    "TMPDIR={scratch}/t python3 -m unittest discover -s {wt}/tests",
    "TMPDIR={scratch}/t python3 -m unittest discover -s {scratch}/base/tests > {scratch}/base.txt"
    " 2>&1",
    "python3 -m unittest tests.test_guard",
    "python3 -m py_compile {wt}/hooks/scripts/guard.py",
    "mkdir -p {scratch}/base",
    "tar -x -f {scratch}/base.tar -C {scratch}/base",
    "tar -xf {scratch}/base.tar -C {scratch}/base",
    "tar -tf {scratch}/base.tar",
    "tar -czf {scratch}/a.tgz -C {wt} hooks",
    "cp {wt}/tests/test_x.py {scratch}/base/tests/",
    "cp -r {wt}/hooks {scratch}/copy",
    "cp {wt}/x {tmpdir}/y",
    "python3 -I -c 'import json; print(json.dumps({{\"a\": 1}}))'",
    "python3 -I -c 'print(2 > 1)'",
    "python3 -I -c \"print({{1, 2}})\"",
    "python3 -I {wt}/hooks/scripts/guard.py bash < {scratch}/in.json",
    "ls -la {wt} | head",
    "grep -rn reviewer {wt}/docs",
    "grep -n 'git commit' {wt}/docs/agents.md",
    "wc -l {wt}/hooks/scripts/guard.py",
    "diff {wt}/a {scratch}/b",
    "echo done > /dev/null",
    "cat {wt}/x 2>/dev/null | head -5",
    "ls {wt} >&2",
    "rm -f {scratch}/x 2>/dev/null",
    "touch {scratch}/marker",
    "sort -u {wt}/x | head",
    "uniq {wt}/x",
    "sed -n '1,20p' {wt}/x",
    "find {wt} -name '*.py' -newer {wt}/x",
    "find {wt} -name '*.py' -exec grep -l reviewer {{}} +",
    "dev-harness-board status --root {wt}",
    "make -C {wt} test",
    "./gradlew -p {wt} test",
    "npm --prefix {wt} test",
    "xcodebuild -scheme App -derivedDataPath {scratch}/dd test",
    "curl -fsSL https://example.invalid/x | head",
    "gh pr view 12",
    "cd {scratch} && ls",
    "echo x > {scratch}/link-free/y",
]
# The guard cannot tell: ask (fail closed).
ASKED = [
    "git frobnicate",
    "git reflog",
    "git -c core.pager=less log",
    "GIT_PAGER=less git log",
    "HOME={scratch} git log",
    "XDG_CONFIG_HOME={scratch} git status",
    "git Log",
    "git -C {wt} bisect start",
    "git archive --remote=origin HEAD",
    "git grep -O reviewer",
    "git -C $WT archive -o x.tar HEAD",
    "xargs git < {scratch}/args",
    "PATH=/x; git status",
    "HOME={scratch}; git log",
    "export HOME={scratch}",
    "export XDG_CONFIG_HOME={scratch}",
    "export PATH=/x:$PATH",
    "PATH={scratch} ls",
    "cp {scratch}/a $OUT",
    'rm "$X"',
    "eval 'ls'",
    "source {scratch}/x.sh",
    "bash {scratch}/x.sh",
    "cat {scratch}/x.sh | sh",
    "python3 - <<'EOF'\nprint(1)\nEOF",
    'echo "$(ls)" > {scratch}/x',
    "cat <(ls) > {scratch}/x",
    "echo ${{HOME}} > {scratch}/x",
    'cd "$D" && rm x',
    "cd - && rm x",
    "cd {scratch} && cp a b",
    "cd {proj} && rm x",
    "xargs rm < {scratch}/list",
    "find {wt} -name '*.pyc' -delete",
    "find {wt} -exec rm {{}} +",
    "ln -s {scratch}/a {scratch}/link2",
    "cp -l {wt}/x {scratch}/y",
    "cp --link {wt}/x {scratch}/y",
    "cp -s {wt}/x {scratch}/y",
    "cp {scratch}/a \";\" {proj}/x",
    "curl -o {scratch}/x https://example.invalid",
    "wget https://example.invalid",
    "patch -p1 < {scratch}/x.patch",
    "vim {wt}/x",
    "sed -i 's/a/b/' {scratch}/x",
    "sed -n 'w {scratch}/out' {wt}/x",
    "perl -pi -e 's/a/b/' {scratch}/x",
    "gawk -i inplace '{{print}}' {scratch}/x",
    "sort -o {scratch}/s.txt {wt}/x",
    "sort --output={proj}/s.txt {wt}/x",
    "uniq {scratch}/a {proj}/b",
    "xxd -r {scratch}/a {proj}/b",
    "base64 -d -o {proj}/b {scratch}/a",
    "mktemp -d",
    "mktemp {proj}/tmp.XXXXXX",
    "rsync -a {scratch}/ {proj}/copy",
    "/usr/bin/time -o {proj}/t.txt ls",
    "unzip {scratch}/a.zip -d {proj}",
    "unzip -l {scratch}/a.zip",
    "zip -r {proj}/a.zip {wt}",
    "gzip {proj}/a.txt",
    "gzip -dc {scratch}/a.gz",
    "pax -r -f {scratch}/a.pax",
    "cpio -i < {scratch}/a.cpio",
    "plutil -convert xml1 {proj}/x.plist",
    "gh pr checkout 12",
    "gh repo sync",
    "caffeinate rm {proj}/x",
    "sudo rm {proj}/x",
    "grep -n \">\" {wt}/x",
    "cp {{a,b}} {scratch}/",
    "rm {scratch}/$(echo x)",
    "env -S 'rm x'",
    "env -iS 'rm x'",
    'bash -oO pipefail extglob -c "ls"',
    "bash -c -o",
    "/usr/bin/time -po {proj}/t.txt ls",
    "(( x = 1 > 2 ))",
    "[[ a > b ]]",
    "tar -xPf {scratch}/a.tar",
    "tar -x -f {scratch}/a.tar -s ',^,../,'",
    "echo 'unclosed",
]


def load_guard():
    spec = importlib.util.spec_from_file_location("guard_reviewer_under_test", GUARD)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, os.path.abspath(SCRIPTS))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.pop(0)
    return module


class ReviewerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.guard = load_guard()

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.proj = os.path.join(self.tmp, "proj")
        self.wt = os.path.join(self.proj, ".worktrees", "ab-01")
        self.scratch = os.path.join(self.tmp, "scratch")
        self.tmpdir = os.path.join(self.tmp, "tmpdir")
        self.home = os.path.join(self.tmp, "home")
        for d in (self.wt, os.path.join(self.proj, ".claude"), self.scratch, self.tmpdir,
                  self.home, os.path.join(self.scratch, "link-free")):
            os.makedirs(d, exist_ok=True)
        os.symlink(self.proj, os.path.join(self.scratch, "link"))  # a link out of the scratchpad
        # When the tests themselves run under /tmp/claude-<uid> (TMPDIR set to a scratchpad), the
        # project is inside that root, so the guard rightly leaves it out (test_root_holding_cwd).
        claude = os.path.realpath(f"/tmp/claude-{UID}")
        self.claude_usable = not (self.tmp == claude or self.tmp.startswith(claude + "/"))
        self.claude_roots = [f"/tmp/claude-{UID}"] if self.claude_usable else []
        env = mock.patch.dict(os.environ, {"TMPDIR": self.tmpdir, "HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        for key in ("CLAUDE_PROJECT_DIR", "CDPATH"):
            os.environ.pop(key, None)

    def fill(self, cmd):
        return cmd.format(proj=self.proj, wt=self.wt, scratch=self.scratch, tmpdir=self.tmpdir,
                          home=self.home, claude=f"/tmp/claude-{UID}")

    def decide(self, cmd, agent, scratchpad=True, cwd=None):
        """(decision, message) of guard.py bash, in this process."""
        g = self.guard
        cwd = cwd or self.proj
        data = {"tool_input": {"command": cmd}, "cwd": cwd}
        if agent is not None:
            data["agent_type"] = agent
        if scratchpad:
            data["scratchpad_dir"] = self.scratch
        cfg = g.load_config(cwd)
        out, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                g.guard_bash(data, cfg)
        except SystemExit as e:
            if e.code == 2:
                return "block", err.getvalue()
            if '"ask"' in out.getvalue():
                return "ask", json.loads(out.getvalue())["hookSpecificOutput"][
                    "permissionDecisionReason"]
        return "allow", ""

    def before(self, cmd):
        """The decision of the rules every caller gets (bash_rules.check, unchanged by CH-52)."""
        g = self.guard
        cfg = g.load_config(self.proj)
        result = bash_rules.check(cmd, cfg, self.proj, g.PROJECT_ROOTS)
        return result[0] if result else "allow"


class ReviewerBlocksTests(ReviewerCase):
    def test_git_writes_block_for_every_reviewer(self):
        for agent in AGENTS:
            for raw in BLOCKED_GIT:
                cmd = self.fill(raw)
                with self.subTest(agent=agent, cmd=cmd[:90]):
                    decision, message = self.decide(cmd, agent)
                    self.assertEqual(decision, "block", message)
                    self.assertIn("read-only", message)

    def test_writes_outside_the_scratchpad_block_for_every_reviewer(self):
        for agent in AGENTS:
            for raw in BLOCKED_WRITES:
                cmd = self.fill(raw)
                with self.subTest(agent=agent, cmd=cmd[:90]):
                    decision, message = self.decide(cmd, agent)
                    self.assertEqual(decision, "block", message)
                    self.assertIn("outside the scratchpad", message)

    def test_reads_and_scratchpad_probes_pass(self):
        for agent in AGENTS:
            for raw in ALLOWED:
                cmd = self.fill(raw)
                with self.subTest(agent=agent, cmd=cmd[:90]):
                    self.assertEqual(self.decide(cmd, agent), ("allow", ""))

    def test_what_it_cannot_tell_asks(self):
        for agent in AGENTS:
            for raw in ASKED:
                cmd = self.fill(raw)
                with self.subTest(agent=agent, cmd=cmd[:90]):
                    decision, message = self.decide(cmd, agent)
                    self.assertEqual(decision, "ask", message)

    def test_existing_blocks_and_asks_stay(self):
        """The branch only adds: a credential read still blocks, a push that asks for everyone
        blocks for a reviewer."""
        agent = AGENTS[0]
        self.assertEqual(self.decide(f"cat {self.proj}/.env", agent)[0], "block")
        self.assertEqual(self.decide("cat .env > /dev/null", agent)[0], "block")
        self.assertEqual(self.decide("git push origin HEAD", None)[0], "ask")
        self.assertEqual(self.decide("git push origin HEAD", agent)[0], "block")
        self.assertEqual(self.decide("firebase deploy", agent)[0], "ask")
        self.assertEqual(self.decide(f"cp {self.wt}/x {self.proj}/.claude/settings.json",
                                     agent)[0], "block")

    def test_agent_type_that_is_not_a_string_asks(self):
        for agent in (["dev-harness:reviewer"], {"name": "dev-harness:reviewer"}, 7, True):
            with self.subTest(agent=agent):
                decision, message = self.decide("ls", agent)
                self.assertEqual(decision, "ask")
                self.assertIn("agent_type", message)
        # a block from the other rules stays a block
        self.assertEqual(self.decide("cat .env", ["dev-harness:reviewer"])[0], "block")


class OtherAgentsUnchangedTests(ReviewerCase):
    def test_same_commands_decide_as_before(self):
        for raw in BLOCKED_GIT + BLOCKED_WRITES + ALLOWED + ASKED:
            cmd = self.fill(raw)
            expected = self.before(cmd)
            for agent in OTHERS:
                with self.subTest(agent=agent, cmd=cmd[:90]):
                    self.assertEqual(self.decide(cmd, agent)[0], expected)

    def test_main_session_examples(self):
        self.assertEqual(self.decide("git commit -m x", None)[0], "allow")
        self.assertEqual(self.decide(self.fill("echo x > {proj}/x"), None)[0], "allow")
        self.assertEqual(self.decide("git reset --hard", "dev-harness:implementer")[0], "allow")


class CorpusDiffTests(ReviewerCase):
    """Every row of the guard corpus (tests/data/guard_corpus.txt) in two of its setups: every
    other agent type decides exactly as the main session, and a reviewer never more loosely."""

    def test_corpus(self):
        stricter, entries = 0, 0
        with mock.patch.object(bash_rules, "other_build_running", return_value=True):
            for setup in ("none", "deny"):
                d = os.path.join(self.tmp, "corpus-" + setup)
                os.makedirs(os.path.join(d, ".claude"))
                os.makedirs(os.path.join(d, "App.xcodeproj"))
                open(os.path.join(d, "gradlew"), "w").close()
                if setup == "deny":
                    with open(os.path.join(d, ".claude", "harness.json"), "w") as f:
                        json.dump({"pushPolicy": "deny"}, f)
                for number, _, darwin, cmd in test_guard_corpus.load_corpus():
                    if darwin and sys.platform != "darwin":
                        continue
                    entries += 1
                    base = self.decide(cmd, None, cwd=d)[0]
                    for agent in OTHERS[1:] + AGENTS:
                        with self.subTest(setup=setup, line=number, agent=agent):
                            decision = self.decide(cmd, agent, cwd=d)[0]
                            if agent in AGENTS:
                                self.assertGreaterEqual(RANK[decision], RANK[base])
                                stricter += RANK[decision] > RANK[base]
                            else:
                                self.assertEqual(decision, base)
        self.assertGreater(stricter, 0)
        print(f"[ch52 corpus] {entries} entry runs (2 setups), {len(OTHERS) - 1} other agent types "
              f"identical to the main session; {stricter} reviewer decisions stricter, 0 looser",
              file=sys.stderr)


class ProbeSessionTests(ReviewerCase):
    """A realistic reviewer session, in order, shaped like the probes in this repo's recent
    tickets: read the diff, rerun the tests, build a base tree in the scratchpad and run the new
    tests against it. Every probe passes; the two slips at the end block."""

    SESSION = [
        ("git -C {wt} log --oneline -3", "allow"),
        ("git -C {wt} diff 1c49857..HEAD --stat", "allow"),
        ("git -C {wt} show HEAD -- hooks/scripts/reviewer_rules.py", "allow"),
        ("git -C {wt} merge-base --is-ancestor 1c49857 HEAD", "allow"),
        ("TMPDIR={scratch}/ch52 python3 -m unittest discover -s {wt}/tests", "allow"),
        ("python3 -m py_compile {wt}/hooks/scripts/guard.py", "allow"),
        ("mkdir -p {scratch}/base", "allow"),
        ("git -C {wt} archive -o {scratch}/base.tar 1c49857 hooks tests", "allow"),
        ("tar -x -f {scratch}/base.tar -C {scratch}/base", "allow"),
        ("cp {wt}/tests/test_reviewer_readonly.py {scratch}/base/tests/", "allow"),
        ("TMPDIR={scratch}/ch52 python3 -m unittest discover -s {scratch}/base/tests "
         "> {scratch}/base-run.txt 2>&1", "allow"),
        ("tail -5 {scratch}/base-run.txt", "allow"),
        ("python3 -I -c 'import sys; print(sys.version)'", "allow"),
        ("grep -n 'agent_type' {wt}/hooks/scripts/guard.py", "allow"),
        ("git -C {wt} status --short", "allow"),
        ("git -C {wt} stash", "block"),
        ("cp {scratch}/base/tests/test_reviewer_readonly.py {wt}/tests/", "block"),
    ]

    def test_session(self):
        for agent in AGENTS:
            for raw, expected in self.SESSION:
                cmd = self.fill(raw)
                with self.subTest(agent=agent, cmd=cmd[:90]):
                    self.assertEqual(self.decide(cmd, agent)[0], expected)


class WriteRootsTests(ReviewerCase):
    def roots(self, tmpdir=None, scratchpad=None, cwd=None):
        import reviewer_rules
        env = {"TMPDIR": tmpdir} if tmpdir else {}
        with mock.patch.dict(os.environ, env):
            if not tmpdir:
                os.environ.pop("TMPDIR", None)
            data = {} if scratchpad is None else {"scratchpad_dir": scratchpad}
            return [shown for _, _, shown in reviewer_rules.write_roots(data, cwd or self.proj)]

    def test_candidates(self):
        """The Claude temp root only when there is no usable scratchpad_dir."""
        self.assertEqual(self.roots(self.tmpdir, self.scratch), [self.tmpdir, self.scratch])
        self.assertEqual(self.roots(scratchpad=self.scratch), [self.scratch])
        self.assertEqual(self.roots(self.tmpdir), [self.tmpdir] + self.claude_roots)
        self.assertEqual(self.roots(), self.claude_roots)

    def test_unsafe_roots_are_left_out(self):
        for bad in ("/", self.proj, self.tmp, self.wt, os.path.join(self.proj, "tmp"), self.home,
                    os.path.dirname(self.home), "relative/tmp", "", "/x\0y"):
            with self.subTest(root=bad):
                self.assertEqual(self.roots(scratchpad=bad), self.claude_roots)
                if bad and "\0" not in bad:  # os.environ cannot hold a NUL
                    self.assertEqual(self.roots(tmpdir=bad), self.claude_roots)
        for bad in (7, ["/x"], {"a": 1}, None):
            with self.subTest(root=bad):
                self.assertEqual(self.roots(scratchpad=bad), self.claude_roots)

    def test_root_holding_cwd(self):
        """A temp root that holds the working directory is left out, also the Claude one."""
        inside = os.path.join(f"/tmp/claude-{UID}", "x", "proj")
        self.assertEqual(self.roots(cwd=inside), [])
        self.assertEqual(self.roots(tmpdir=self.tmp, scratchpad=self.scratch), [self.scratch])

    def test_temp_root(self):
        agent = AGENTS[0]
        for scratchpad in (True, False):
            with self.subTest(scratchpad=scratchpad):
                self.assertEqual(self.decide(f"rm -rf /tmp/claude-{UID}", agent,
                                             scratchpad)[0], "block")
        self.assertEqual(self.decide(f"touch /tmp/claude-{UID}/x", agent)[0], "block")
        self.assertEqual(self.decide(f"mkdir -p {self.scratch}", agent)[0], "allow")
        if self.claude_usable:  # no scratchpad_dir: the Claude temp root is the fallback
            self.assertEqual(self.decide(f"touch /tmp/claude-{UID}/x", agent, False)[0], "allow")

    def test_without_a_scratchpad_field_or_tmpdir(self):
        os.environ.pop("TMPDIR", None)
        cmd = f"cp {self.wt}/x {self.scratch}/y"
        self.assertEqual(self.decide(cmd, AGENTS[0], scratchpad=False)[0], "block")
        self.assertEqual(self.decide(cmd, AGENTS[0], scratchpad=True)[0], "allow")


class EndToEndTests(unittest.TestCase):
    """guard.py as Claude Code runs it: python3 -I, hook input on stdin."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.proj = os.path.join(self.tmp, "proj")
        self.scratch = os.path.join(self.tmp, "scratch")
        self.markers = os.path.join(self.tmp, "markers")
        for d in (self.proj, self.scratch, self.markers):
            os.makedirs(d)

    def run_guard(self, cmd, agent):
        payload = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": self.proj,
                   "scratchpad_dir": self.scratch, "hook_event_name": "PreToolUse"}
        if agent is not None:
            payload["agent_type"] = agent
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PROJECT_DIR", "CDPATH")}
        env.update(TMPDIR=self.markers, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        done = subprocess.run([sys.executable, "-I", GUARD, "bash"], input=json.dumps(payload),
                              capture_output=True, text=True, env=env, timeout=60)
        if done.returncode == 2:
            return "block"
        self.assertEqual(done.returncode, 0, done.stderr)
        if not done.stdout.strip():
            return "allow"
        return json.loads(done.stdout).get("hookSpecificOutput", {}).get("permissionDecision",
                                                                         "allow")

    def test_reviewer_agent_type_from_the_hook_input(self):
        for agent in AGENTS:
            with self.subTest(agent=agent):
                self.assertEqual(self.run_guard("git commit -m x", agent), "block")
                self.assertEqual(self.run_guard(f"echo x > {self.proj}/x", agent), "block")
                self.assertEqual(self.run_guard(f"echo x > {self.scratch}/x", agent), "allow")
                self.assertEqual(self.run_guard(f"echo x > {self.markers}/x", agent), "allow")
                self.assertEqual(self.run_guard(f"git -C {self.proj} diff", agent), "allow")
                self.assertEqual(self.run_guard("git frobnicate", agent), "ask")

    def test_main_session_and_implementer_unchanged(self):
        for agent in (None, "dev-harness:implementer"):
            with self.subTest(agent=agent):
                self.assertEqual(self.run_guard("git commit -m x", agent), "allow")
                self.assertEqual(self.run_guard(f"echo x > {self.proj}/x", agent), "allow")

    def test_large_commands_decide_within_the_deadline(self):
        """A command just under the 256 KB cap answers well before the 7 s deadline (the hook
        timeout is 10 s), and never allows a write it could not finish checking."""
        size = bash_rules.shell_scan.LONGEST_COMMAND - 100
        shapes = {
            "words": "echo " + "a " * (size // 2),
            "rm operands": "rm " + f"{self.proj}/a " * (size // (len(self.proj) + 3)),
            "redirects": f"ls 2>/dev/null >{self.scratch}/x; " * (size // (len(self.scratch)
                                                                           + 24)),
            "segments": "ls; " * (size // 4),
            "digits": "echo " + "2 " * ((size - 300) // 2) + f"> {self.proj}/x",
            "wrapper chain": "env time nohup xargs " * ((size - 300) // 21)
            + f"rm {self.proj}/x",
            "env chain": "env " * ((size - 300) // 4) + f"rm {self.proj}/x",
        }
        for label, cmd in shapes.items():
            cmd = cmd[:size]
            with self.subTest(shape=label, size=len(cmd)):
                start = time.monotonic()
                decision = self.run_guard(cmd, AGENTS[0])
                seconds = time.monotonic() - start
                self.assertLess(seconds, 7, f"{label}: {seconds:.2f} s")
                if label in ("rm operands", "digits", "wrapper chain", "env chain"):
                    self.assertIn(decision, ("ask", "block"))
                print(f"[ch52 timing] {label}: {len(cmd)} chars, {decision}, {seconds:.2f} s",
                      file=sys.stderr)


if __name__ == "__main__":
    unittest.main()
