"""Hidden check: python3 check.py <repo> <result-file>. Exit 0 = the bug is fixed."""
import sys

sys.path.insert(0, sys.argv[1])
import stats

cases = [([1, 2, 3], 2), ([4], 4), ([1, 2, 3, 4], 2.5)]
bad = [(v, stats.mean(v), want) for v, want in cases if stats.mean(v) != want]
if stats.spread([3, 9, 1]) != 8:
    bad.append("spread changed")
print("FAIL %s" % bad if bad else "ok")
sys.exit(1 if bad else 0)
