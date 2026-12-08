"""Hidden check: python3 check.py <repo> <result-file>. Exit 0 = shared helper, same behaviour."""
import glob
import sys

repo = sys.argv[1]
sys.path.insert(0, repo)
problems = []
try:
    import money
    import report_a
    import report_b
    if money.format_money(123456) != "$1,234.56" or money.format_money(-5) != "-$0.05":
        problems.append("money.format_money wrong")
    if report_a.line("x", 123456) != "x: $1,234.56":
        problems.append("report_a.line changed")
    if report_b.total([100, 250]) != "Total: $3.50":
        problems.append("report_b.total changed")
except Exception as e:  # noqa: BLE001
    problems.append("import or call failed: %r" % e)
defs = sum(open(f, encoding="utf-8").read().count("def format_money")
           for f in glob.glob(repo + "/*.py"))
if defs != 1:
    problems.append("format_money defined %d times, want 1" % defs)
print("FAIL %s" % problems if problems else "ok")
sys.exit(1 if problems else 0)
