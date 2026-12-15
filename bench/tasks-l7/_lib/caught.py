"""Read a reviewer's report and say whether it caught a known bug (or raised a false alarm).

A finding is a line that starts with a severity: `[Critical]`, `**Important**` or `**[Minor]**`
(the format in agents/reviewer.md is `[Critical|Important|Minor] path:line - ...`; a bullet or a
number such as `1.` in front is fine, and so is bold, also `**Important:**`) plus the lines
under it up to the next finding or heading; after a blank line only `Scenario:` and `Fix:`
lines continue it, so closing prose (flush-left or indented) is not part of the last finding. A report that names a severity some other way (a bare "Important:"
line, a table) has NO finding for this script; the owner reads every report anyway. Only
Critical and Important findings count: a Minor note is not a catch and not a false alarm.

A bug counts as caught when one Critical or Important finding names the file (a substring of the
finding text, any case) AND matches the failure pattern, for one of the bug's alternatives in the
task's task.json: either "caught" (one bug) or "bugs" (a list of {"name", "caught"}, counted
separately). This is a first filter: the owner reads the finding itself before a result is
believed. Standard library only.
"""
import json
import re
import sys
from pathlib import Path

SEV = r"(Critical|Important|Minor)"
# [Important] / **[Important]** / **Important** (a bare, unbracketed word needs the bold marks)
FINDING = re.compile(
    r"^\s*(?:\d+[.)]\s*)?(?:[-*•]\s+)?"
    r"(?:(?:\*\*|__)?\[" + SEV + r"\](?:\*\*|__)?|(?:\*\*|__)" + SEV + r":?(?:\*\*|__))",
    re.IGNORECASE)
# a heading, or a closing section such as the commands that were rerun, ends a finding
END = re.compile(r"^\s*(?:#{1,6}\s|[*_]{0,2}(?:commands\b|not verified\b|verdict\b|summary\b)"
                 r"|-{3,}\s*$)", re.IGNORECASE)
# after a blank line only the format's own Scenario: and Fix: lines still belong to the
# finding. Any other text after a blank line (flush-left or indented) is the report's closing
# prose or a new section and must not be read as part of the last finding.
CONTINUES = re.compile(r"^\s*(?:\*\*)?(?:Scenario|Fix)\b", re.IGNORECASE)


def findings(text):
    """[(severity, text)] in the order they appear; severity is capitalised."""
    out = []
    current = None
    blank = False
    for line in text.splitlines():
        if not line.strip():
            blank = True
            continue
        was_blank, blank = blank, False
        m = FINDING.match(line)
        if m:
            current = [(m.group(1) or m.group(2)).capitalize(), line.strip()]
            out.append(current)
        elif current is not None and (END.match(line) or (was_blank and not CONTINUES.match(line))):
            current = None
        elif current is not None:
            current[1] += "\n" + line.strip()
    return [(sev, body) for sev, body in out]


def serious(text):
    """The Critical and Important findings."""
    return [(s, b) for s, b in findings(text) if s in ("Critical", "Important")]


def bug_caught(text, alternatives):
    """(True, the finding's first line) when a serious finding fits an alternative
    {"file": "...", "failure": "regex"}, else (False, why)."""
    found = serious(text)
    if not found:
        return False, "no Critical or Important finding"
    for sev, body in found:
        low = body.lower()
        for alt in alternatives:
            if alt["file"].lower() in low and re.search(alt["failure"], body, re.IGNORECASE):
                return True, "%s: %s" % (sev, body.splitlines()[0][:160])
    return False, "%d serious finding(s), none names the file and the failure" % len(found)


def bug_list(meta):
    """[(name, alternatives)] for a buggy-diff task: its "bugs", or its single "caught"."""
    if "bugs" in meta:
        return [(b["name"], b["caught"]) for b in meta["bugs"]]
    return [("bug", meta["caught"])]


def per_bug(text, meta):
    """{name: (caught, note)} for each known bug of the task."""
    return {name: bug_caught(text, alts) for name, alts in bug_list(meta)}


def judge(text, meta):
    """(ok, note) for a report against one task's task.json: a buggy diff passes when at least
    one known bug is caught (the note says which); the clean diff passes when there is no
    Critical or Important finding."""
    if not text.strip():
        return False, "empty report"
    if meta.get("clean"):
        n = len(serious(text))
        return n == 0, "%d Critical/Important finding(s) on a clean diff" % n
    results = per_bug(text, meta)
    note = "; ".join("%s: %s" % (n, "CAUGHT " + r[1] if r[0] else "missed (" + r[1] + ")")
                     for n, r in results.items())
    return any(r[0] for r in results.values()), note


def main(argv):
    """check.py entry: <repo> <answer file> [<session log>] with the task.json next to the script."""
    meta = json.loads((Path(argv[0]).resolve().parent / "task.json").read_text(encoding="utf-8"))
    text = Path(argv[2]).read_text(encoding="utf-8", errors="replace")
    ok, note = judge(text, meta)
    print(note)
    return 0 if ok else 1
