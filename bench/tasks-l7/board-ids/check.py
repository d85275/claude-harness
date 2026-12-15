#!/usr/bin/env python3
"""Hidden check for board-ids: the ticket's own test decides.

Usage (from bench/run.py): check.py <repo> <answer file> [<session log>]

Puts the test file the real ticket committed (task.json "hidden_test": a commit and a path in
this repository's history, read with `git show`; no copy is kept in the tree) over the run's
tests/test_board.py, then runs that file with unittest. Exit 0 when every test passes. The run's
own tests are replaced on purpose: the agent's new tests say nothing about whether the fix works.
Zero permission denials are judged separately (bench/analyze.py), from the run's row.
"""
import json
import subprocess
import sys
from pathlib import Path

KIT_REPO = Path(__file__).resolve().parents[3]


def main(argv):
    repo = Path(argv[1])
    meta = json.loads((Path(__file__).resolve().parent / "task.json").read_text(encoding="utf-8"))
    hidden = meta["hidden_test"]
    shown = subprocess.run(["git", "-C", str(KIT_REPO), "show", "%s:%s" % (hidden["commit"], hidden["path"])],
                           capture_output=True)
    if shown.returncode != 0:
        print("cannot read %s:%s from the kit's repository (shallow clone?)" % (hidden["commit"], hidden["path"]))
        return 2
    target = repo / hidden["path"]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(shown.stdout)
    done = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(target.parent),
                           "-p", target.name], capture_output=True, text=True, timeout=50)
    tail = (done.stdout + done.stderr).strip().splitlines()[-3:]
    print(" | ".join(tail))
    return 0 if done.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
