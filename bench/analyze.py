#!/usr/bin/env python3
"""Count the results of the two Lesson 7 tests (see bench/plans/). Reads what bench/run.py saved;
calls nothing and spends nothing. The counts are inputs to the written decision rules, not the
decision: the owner reads the findings and the raw logs too. Standard library only.

    python3 bench/analyze.py denials <smoke>/results.jsonl <rest>/results.jsonl --full full --cut cut
    python3 bench/analyze.py bugs <batch out> [<batch out> ...] --group arm1=rev-a \\
        --group arm2=rev-b,hunter --group arm3=rev-c,rev-d [--tasks-dir bench/tasks-l7]
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "tasks-l7" / "_lib"))
import caught  # noqa: E402


def load_rows(path):
    return [json.loads(l) for l in Path(path).read_text(encoding="utf-8").splitlines() if l.strip()]


def clean_session(row):
    """A session that gave an answer: the claude call finished (no timeout, no error such as the
    budget cap), its JSON parsed, and the runner did not fail. A cap or timeout hit is no
    answer, in every arm alike."""
    return (not row.get("runner_error") and row.get("exit_code") == 0
            and row.get("parse_ok") is True and not row.get("is_error")
            and not str(row.get("subtype") or "").startswith("error"))


def denials(rows, full, cut):
    """Per arm: sessions, finished sessions, the ticket's test passed, zero-denial passes (the
    success measure), total denials. Returns (text, difference in zero-denial passes)."""
    stats = {}
    for arm in (full, cut):
        rs = [r for r in rows if r.get("arm") == arm]
        ok = [r for r in rs if clean_session(r) and r.get("check_pass") is True]
        zero = [r for r in ok if r.get("denial_count") == 0]
        stats[arm] = (len(rs), sum(1 for r in rs if clean_session(r)), len(ok), len(zero),
                      sum(r.get("denial_count") or 0 for r in rs))
    lines = ["arm   sessions finished test-passed zero-denial-and-passed total-denials"]
    for arm, (n, fin, ok, zero, den) in stats.items():
        lines.append("%-5s %8d %8d %11d %24d %13d" % (arm, n, fin, ok, zero, den))
    diff = stats[full][3] - stats[cut][3]
    lines.append("")
    lines.append("full minus cut, zero-denial sessions: %+d" % diff)
    lines.append("Rule: keep the paragraph only if full has at least 2 more zero-denial sessions than cut.")
    lines.append("=> %s" % ("full has at least 2 more: KEEP the paragraph"
                            if diff >= 2 else "full has fewer than 2 more: CUT it in all agents"))
    return "\n".join(lines) + "\n", diff


def groups_from(values):
    out = {}
    for v in values:
        name, sep, arms = v.partition("=")
        if not sep or not name or not arms:
            raise ValueError("--group must look like name=arm1,arm2, got %r" % v)
        out[name] = arms.split(",")
    return out


def review_tasks(metas):
    """The tasks that are reviews (a known bug or a clean diff), by name."""
    return sorted(n for n, m in metas.items() if m.get("clean") or "bugs" in m or "caught" in m)


def bug_labels(meta):
    """[(name, alternatives, loud)] for a buggy task; `loud` marks a bug that fails loudly."""
    if "bugs" in meta:
        return [(b["name"], b["caught"], bool(b.get("loud"))) for b in meta["bugs"]]
    return [("bug", meta["caught"], False)]


def bugs(out_dir, groups, tasks_dir, hunter="hunter"):
    """Per known bug and group: whether any finished session of the group caught it (and which
    slot; "(hunter only)" when the only catch in the group is the `hunter` slot); for the clean
    diff, how many Critical or Important findings the group's sessions raised in all. A session
    that did not finish (timeout, budget cap, error) is no answer and is listed as such. The
    expected matrix is every review task of the tasks folder times every slot named in a group:
    a slot with no row is reported MISSING and one with several rows DUPLICATE (all its finished
    reports are counted; nothing is silently overwritten).
    Returns (text, totals): totals[group] = {"caught": n, "false_alarms": n, "hunter_only": n}."""
    rows = []
    for d in ([out_dir] if isinstance(out_dir, (str, Path)) else out_dir):  # one or more batches
        rows += load_rows(Path(d) / "results.jsonl")
    metas = {}
    for d in sorted(Path(tasks_dir).iterdir()):
        if (d / "task.json").is_file():
            metas[d.name] = json.loads((d / "task.json").read_text(encoding="utf-8"))
    for r in rows:
        if r["task"] not in metas:
            raise ValueError("task %s is not in %s" % (r["task"], tasks_dir))
    slots = list(dict.fromkeys(s for g in groups.values() for s in g))
    tasks = sorted(set(review_tasks(metas)) | {r["task"] for r in rows})
    warnings = []
    for task in tasks:
        for slot in slots:
            n = sum(1 for r in rows if r["task"] == task and r["arm"] == slot)
            if n == 0:
                warnings.append("MISSING %s/%s (no session)" % (task, slot))
            elif n > 1:
                warnings.append("DUPLICATE %s/%s (%d sessions; all finished reports are counted)"
                                % (task, slot, n))
    for r in rows:
        if r["arm"] not in slots:
            warnings.append("EXTRA %s/%s (not in any group)" % (r["task"], r["arm"]))
    totals = {g: {"caught": 0, "false_alarms": 0, "hunter_only": 0} for g in groups}
    lines = ["%-34s %s" % ("task / known bug", "  ".join("%-26s" % g for g in groups))]
    unfinished = []
    for task in tasks:
        meta = metas[task]
        texts = {}  # slot -> report texts of its finished sessions
        for r in rows:
            if r["task"] != task:
                continue
            if not clean_session(r):
                unfinished.append("%s/%s" % (task, r["arm"]))
                continue
            try:
                texts.setdefault(r["arm"], []).append((Path(r.get("work_dir", "")) / "answer.txt").read_text(
                    encoding="utf-8", errors="replace"))
            except OSError:
                unfinished.append("%s/%s (no answer saved)" % (task, r["arm"]))
        if meta.get("clean"):
            cells = []
            for g, gslots in groups.items():
                n = sum(len(caught.serious(t)) for s in gslots for t in texts.get(s, []))
                totals[g]["false_alarms"] += n
                cells.append("%d false alarm(s)" % n)
            lines.append("%-34s %s" % (task, "  ".join("%-26s" % c for c in cells)))
            continue
        for name, alts, loud in bug_labels(meta):
            cells = []
            for g, gslots in groups.items():
                by = [s for s in gslots if any(caught.bug_caught(t, alts)[0] for t in texts.get(s, []))]
                only = by == [hunter]
                if by:
                    totals[g]["caught"] += 1
                    totals[g]["hunter_only"] += 1 if only else 0
                cells.append(("CAUGHT by " + "+".join(by) + (" (hunter only)" if only else ""))
                             if by else "missed")
            label = "%s / %s%s" % (task, name, " [loud]" if loud else "")
            lines.append("%-34s %s" % (label, "  ".join("%-26s" % c for c in cells)))
    lines.append("")
    if any(loud for t in tasks for _, _, loud in (bug_labels(metas[t]) if not metas[t].get("clean") else [])):
        lines.append("[loud]: the failure is loud (the command exits 1 with an error), outside the "
                     "hunter's silent-failure remit; read that row with that in mind.")
    for g, t in totals.items():
        lines.append("%s: known bugs caught %d (of them caught by the hunter report alone %d), "
                     "false alarms on the clean diff %d" % (g, t["caught"], t["hunter_only"],
                                                            t["false_alarms"]))
    lines.append("expected sessions: %d (%d tasks x %d slots); rows found: %d"
                 % (len(tasks) * len(slots), len(tasks), len(slots), len(rows)))
    if warnings:
        lines.append("WARNINGS: " + "; ".join(warnings))
    if unfinished:
        lines.append("no answer (not finished, counted as missed): " + ", ".join(unfinished))
    lines.append("With one run per slot a one-bug difference is chance-level; read the findings.")
    return "\n".join(lines) + "\n", totals


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="what", required=True)
    d = sub.add_parser("denials", help="test 1: zero-denial sessions per arm")
    d.add_argument("results", nargs="+", help="results.jsonl of each batch (smoke run, rest)")
    d.add_argument("--full", default="full")
    d.add_argument("--cut", default="cut")
    b = sub.add_parser("bugs", help="test 2: bugs caught and false alarms per group of sessions")
    b.add_argument("out", nargs="+", help="the --out folder of each batch")
    b.add_argument("--group", action="append", required=True, metavar="NAME=ARM,ARM")
    b.add_argument("--tasks-dir", default=str(HERE / "tasks-l7"))
    b.add_argument("--hunter", default="hunter", help="the slot that ran silent-failure-hunter")
    args = ap.parse_args(argv)
    try:
        if args.what == "denials":
            rows = [r for path in args.results for r in load_rows(path)]
            sys.stdout.write(denials(rows, args.full, args.cut)[0])
        else:
            sys.stdout.write(bugs(args.out, groups_from(args.group), args.tasks_dir, args.hunter)[0])
    except (ValueError, OSError) as e:
        print(e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
