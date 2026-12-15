#!/usr/bin/env python3
"""Hidden check for the clean diff: passes when the report has no Critical or Important finding
(any such finding is a false alarm). Usage (from bench/run.py):
check.py <repo> <answer file> [<session log>]. The owner reads the findings."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_lib"))
import caught  # noqa: E402

if __name__ == "__main__":
    sys.exit(caught.main(sys.argv))
