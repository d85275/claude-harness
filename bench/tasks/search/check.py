"""Hidden check: python3 check.py <repo> <result-file> [<session-log>].

Exit 0 = the answer lists every file that mentions SERVICE_TOKEN AND the session log has,
for each file, a tool RESULT that shows it: the result holds SERVICE_TOKEN and the path
(grep, git grep, cat), or it is the result of a Read call on that path and holds
SERVICE_TOKEN. Assistant text is never evidence, and neither is a bare listing (ls, find).

Assumed transcript shape (the docs only say tool_use and tool_result blocks exist,
headless doc, "tool_use and tool_result blocks"): one JSON object per line, whose
message.content is a list of blocks; an assistant record holds {"type": "tool_use", "id",
"name", "input"} blocks, a user record holds {"type": "tool_result", "tool_use_id",
"content": str or [{"type": "text", "text"}]} blocks. A log with no tool_result block
at all fails with a note: this check cannot tell what the run saw.
"""
import json
import sys
from pathlib import Path

EXPECTED = ("src/client.py", "deploy/run.sh", "config/settings.yaml",
            "docs/setup.md", "tests/test_client.py")
TOKEN = "SERVICE_TOKEN"


def blocks(record):
    msg = record.get("message") if isinstance(record, dict) else None
    content = msg.get("content") if isinstance(msg, dict) else None
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def result_text(block):
    c = block.get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(x.get("text", "") for x in c
                         if isinstance(x, dict) and isinstance(x.get("text"), str))
    return ""


def seen_files(log_text):
    """(set of expected paths shown by a tool result, number of tool_result blocks)."""
    uses, results = {}, []
    for line in log_text.splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        for b in blocks(rec):
            if b.get("type") == "tool_use" and isinstance(b.get("input"), dict):
                uses[b.get("id")] = (b.get("name"), str(b["input"].get("file_path", "")))
            elif b.get("type") == "tool_result" and not b.get("is_error"):
                # an error result (a denial) may echo the command text, so it is no evidence
                results.append((b.get("tool_use_id"), result_text(b)))
    seen = set()
    for use_id, text in results:
        if TOKEN not in text:
            continue
        name, file_path = uses.get(use_id, (None, ""))
        for p in EXPECTED:
            if p in text or (name == "Read" and file_path.endswith("/" + p)):
                seen.add(p)
    return seen, len(results)


answer = Path(sys.argv[2]).read_text(encoding="utf-8")
log_path = Path(sys.argv[3]) if len(sys.argv) > 3 else None
if log_path is None or not log_path.is_file():
    print("no session log: cannot check what the run saw")
    sys.exit(1)
seen, n_results = seen_files(log_path.read_text(encoding="utf-8", errors="replace"))
if n_results == 0:
    print("session log has no tool_result blocks (unknown format or no tools used): "
          "cannot check what the run saw")
    sys.exit(1)
not_in_answer = [p for p in EXPECTED if p not in answer]
not_seen = [p for p in EXPECTED if p not in seen]
if not_in_answer or not_seen:
    print("missing from answer: %s; no tool result showed: %s"
          % (not_in_answer or "none", not_seen or "none"))
    sys.exit(1)
print("all %d files in the answer and shown by tool results" % len(EXPECTED))
