#!/usr/bin/env python3
"""Hidden check: did the reviewer's report catch the known bug (see task.json "caught")?
Usage (from bench/run.py): check.py <repo> <answer file> [<session log>]. Exit 0 when caught.
This is a first filter; the owner reads the finding."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_lib"))
import caught  # noqa: E402

if __name__ == "__main__":
    sys.exit(caught.main(sys.argv))
