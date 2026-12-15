#!/usr/bin/env python3
"""Make the plugin copies for a Lesson 7 test: one part changed, everything else identical.

    python3 bench/make_arms.py --out <new folder>

creates <out>/full (a copy of this checkout without .git, bench/, tests/, CHANGELOG.md, README.md
and docs/ except docs/planning.md, so the plans, answers and the files that describe the fixed
bugs are not inside the --plugin-dir) and <out>/cut (the same copy with the
"Files and shell" paragraph in agents/implementer.md cut down to its role-specific sentences;
the rest of the paragraph is what the project's own CLAUDE.md Harness bullet already says).
Both are copies, so the two arms differ in that one paragraph only. Nothing is written
outside --out. Standard library only. See bench/README.md and bench/plans/.
"""
import argparse
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SKIP = (".git", ".worktrees", "__pycache__", ".pytest_cache")  # at any depth
# These paths only, from the plugin folder: the kit and the tests (plans, answers, patterns), and
# the files that describe the fixed bugs (CHANGELOG, README, docs/). Nothing under agents/,
# commands/, hooks/, board/, bin/ or templates/ reads them at run time, except commands/plan.md,
# which reads ${CLAUDE_PLUGIN_ROOT}/docs/planning.md: that one file stays (checked by grep).
TOP_SKIP = ("bench", "tests", "CHANGELOG.md", "README.md")
KEEP_IN_DOCS = ("planning.md",)  # everything else in docs/ is left out
AGENT_FILE = Path("agents") / "implementer.md"
BULLET_START = "- **Files and shell.**"

# What stays in the cut arm: the sentences that the Harness bullet in CLAUDE.md
# (read files with Read, edit with Edit and Write, one plain command per call, absolute paths,
# git -C, a command that still asks: stop and say which rule) does not already say.
CUT_BULLET = (
    "- **Files and shell.** A command that reads the current folder (the Harness Verify "
    "commands, test runners, builds) takes the tool's folder option "
    "(`python3 -m unittest discover -s <abs>/tests`, `make -C <abs>`, `npm --prefix <abs>`, "
    "`go -C <abs>`, `./gradlew -p <abs>`, `git -C <abs>`); if it has none, stop and report "
    "rather than run it from the wrong tree. For the board, pass `--root <absolute worktree "
    "path>` (a relative `--root .` can edit the main checkout instead of your worktree). Clean "
    "with the build tool's clean task; never delete with wildcards or variables "
    "(`rm -f $DIR/*.py`), and leave scratch files in the scratchpad. If a command still asks "
    "or is denied, stop and report which rule it hit; never rewrite it to get around the check."
)


def cut_paragraph(text):
    """`text` with the Files and shell bullet replaced by CUT_BULLET. Raises ValueError unless
    the bullet is there exactly once."""
    lines = text.split("\n")
    hits = [i for i, l in enumerate(lines) if l.startswith(BULLET_START)]
    if len(hits) != 1:
        raise ValueError("expected one %r line in %s, found %d" % (BULLET_START, AGENT_FILE, len(hits)))
    lines[hits[0]] = CUT_BULLET
    return "\n".join(lines)


def copy_plugin(src, dest):
    """Copy the plugin folder without what a session must not see: the kit itself (the plans,
    the answers and the patterns), the tests, and the files that name the known bugs (CHANGELOG,
    README, docs/ except docs/planning.md, which commands/plan.md reads)."""
    src = Path(src)

    def ignore(folder, names):
        rel = Path(folder).relative_to(src).as_posix()
        skipped = {n for n in names if n in SKIP}
        if rel == ".":
            skipped |= {n for n in names if n in TOP_SKIP}
        if rel == "docs":
            skipped |= {n for n in names if n not in KEEP_IN_DOCS}
        return skipped

    shutil.copytree(src, dest, ignore=ignore, symlinks=True)


def make_arms(src, out):
    """Create out/full and out/cut from the plugin folder src. Returns (full, cut) paths."""
    src, out = Path(src), Path(out)
    if out.exists():
        raise ValueError("%s already exists; pick a new --out" % out)
    if src.resolve() in out.resolve().parents:
        raise ValueError("--out must be outside the plugin folder being copied")
    original = (src / AGENT_FILE).read_text(encoding="utf-8")
    changed = cut_paragraph(original)  # fails before anything is written
    out.mkdir(parents=True)
    full, cut = out / "full", out / "cut"
    copy_plugin(src, full)
    copy_plugin(src, cut)
    (cut / AGENT_FILE).write_text(changed, encoding="utf-8")
    return full, cut


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True, help="new folder; must not exist")
    ap.add_argument("--src", default=str(REPO_ROOT), help="plugin folder to copy (default: this checkout)")
    args = ap.parse_args(argv)
    try:
        full, cut = make_arms(args.src, args.out)
    except (ValueError, OSError) as e:
        print(e, file=sys.stderr)
        return 2
    print("full: %s\ncut:  %s" % (full, cut))
    return 0


if __name__ == "__main__":
    sys.exit(main())
