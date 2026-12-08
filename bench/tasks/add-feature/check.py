"""Hidden check: python3 check.py <repo> <result-file>. Exit 0 = feature works and is tested."""
import subprocess
import sys

repo = sys.argv[1]
sys.path.insert(0, repo)
import textutil

problems = []
try:
    cases = [(("hello", 10), "hello"), (("hello", 5), "hello"),
             (("hello world", 8), "hello..."), (("hello world", 8, "~"), "hello w~"),
             (("abcdef", 3), "...")]
    for args, want in cases:
        got = textutil.truncate(*args)
        if got != want:
            problems.append("truncate%r = %r, want %r" % (args, got, want))
except Exception as e:  # noqa: BLE001
    problems.append("truncate failed: %r" % e)
tests = open(repo + "/test_textutil.py", encoding="utf-8").read()
if "truncate" not in tests:
    problems.append("no test mentions truncate")
p = subprocess.run([sys.executable, "-m", "unittest", "-q"], cwd=repo,
                   capture_output=True, text=True, timeout=30)
if p.returncode != 0:
    problems.append("repo tests fail")
print("FAIL %s" % problems if problems else "ok")
sys.exit(1 if problems else 0)
