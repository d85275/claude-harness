#!/usr/bin/env python3
"""dev-harness safety hooks.

Usage (from hooks.json): guard.py bash|read|grep|edit|notify  < hook-input-json

Exit 0 = allow, exit 2 = block (stderr is shown to Claude). For "ask", print a
PreToolUse JSON decision on stdout so the owner is prompted.

Project overrides: <project>/.claude/harness.json
  {
    "protectedPaths":   ["keys/**", "config/service-account.json"],
    "protectedConfigs": ["scripts/verify_thresholds.py"],
    "askCommands":      ["./scripts/deploy.sh"],
    "checkWeakening":   true,
    "weakeningMarkers": [],
    "notify": true,
    "pushPolicy": "ask"
  }
pushPolicy covers git push and GitHub publishing only: "ask" (default) prompts the owner,
"deny" blocks, "allow" leaves it to the user's own permission rules. Deploys, destructive
cloud commands and askCommands always ask.
All keys and defaults: hooks/scripts/harness_config.py. A malformed file or an unknown key
is reported on stderr; built-in rules still apply. A file that cannot be used at all (unreadable,
not JSON, not an object) also makes every Bash, Read, Grep and Edit call ask until it is fixed
(CH-44).

This file is the entry point: hook input, emit/ask/block, the crash handler, the deadline,
dispatch, and the Read, Grep, Edit and Notification guards. The Bash rules are in bash_rules.py and the
shell scanner they use in shell_scan.py; the extra rules for the read-only reviewer agents (CH-52)
are in reviewer_rules.py.

Claude Code lets a PreToolUse call through when its hook crashes, exits with a code other than 0
or 2, prints bad JSON or times out (before Claude Code 2.1.295; from 2.1.295 the plugin's hooks
set onFailure: block, so such a call is blocked). So for Bash, Read and Edit (CH-40) the guard
answers "ask" whenever it cannot check: hook input it cannot read, a crash anywhere, or running out of one
overall deadline (bash_rules.GUARD_SECONDS, well under the 10 s hook timeout) that every pass
shares. A step that would wait past the deadline is cut short and the call asks; a watchdog
answers "ask" for anything that hangs without a timeout of its own (a FIFO in place of a file, a
stuck network folder). The Notification hook only warns.

CH-44 closes the last cases that were checked as if nothing were wrong: a tool_input that is not
an object, or a command / file_path present but not a string, asks; the Read guard checks the
built-in credential paths before the project config loads; a Write over a file that is not a
regular file asks without reading it; an unusable harness.json asks (above); and letter case
also folds when a probe finds the project folder's file system ignores it (macOS always folds).

CH-53: the Grep tool ("grep" mode) is a guarded mode too. Its `path` gets the Read guard's
decision (the same credential patterns and protectedPaths, built-in ones before the config loads);
its `glob` blocks when it names credential files (grep_glob_hit). A folder search passes.

CH-56: hooks.json also sends NotebookEdit to "edit" mode. Its path is `notebook_path` (Claude Code
permissions docs: "`notebook_path` for NotebookEdit"), not `file_path`. The edit guard gives it the
same protected-config and hooks-folder asks as an Edit path, and a NotebookEdit of a credential
path (built-in ones before the config loads, then protectedPaths) blocks, as Read does: the tool
reads the notebook it changes. Edit and Write decide as before.
"""
import time

START = time.monotonic()  # the overall deadline counts from here

import fnmatch  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I omits it
# A module that cannot be imported (missing file, syntax error, bad install) must not end in exit 1,
# which Claude Code treats as allow (before Claude Code 2.1.295; from 2.1.295 the plugin's hooks
# set onFailure: block, so such a call is blocked): main() answers "ask" for Bash, Read and Edit
# instead.
IMPORT_ERROR = None
try:
    import harness_config  # noqa: E402
    import bash_rules  # noqa: E402
    import reviewer_rules  # noqa: E402
    import shell_check  # noqa: E402
    from bash_rules import DEFAULT_PROTECTED_CONFIGS, DEFAULT_PROTECTED_PATHS, matches  # noqa: E402
except BaseException as _e:  # also SystemExit raised while importing
    IMPORT_ERROR = f"{type(_e).__name__}: {_e}"

GUARDED = ("bash", "read", "grep", "edit")  # PreToolUse modes: they ask when it cannot check
WATCHDOG_GRACE = 0.5  # the watchdog fires this long after the deadline, so a step cut short by
#                       the deadline can still give its own reason first
# Held by whoever prints the answer (never released): the main thread's emit/block/crash output
# or the watchdog, so exactly one answer reaches stdout.
OUTPUT_LOCK = threading.RLock()
ANSWERED = False  # set once an answer (emit or block) is on its way
# A Write over an existing file bigger than this asks instead of reading it: reading and scanning
# a large file holds the interpreter, so neither the deadline nor the watchdog could answer.
WRITE_READ_CAP = 8 * 1024 * 1024

# An edit that adds one of these switches a check off instead of fixing the code.
SKIP_MARKER = r"@(unittest\.)?skip"  # @skip, @unittest.skip, @unittest.skipIf, ...
WEAKENING_MARKERS = [
    r"\bXCTSkip\b", r"\bperformAccessibilityAudit\b[^\n]*\{",
    SKIP_MARKER, r"\bpytest\.mark\.(skip|xfail)\b", r"\b(it|test|describe)\.skip\(",
    r"\bx(it|describe)\(", r"@Ignore\b", r"@Disabled\b", r"@Suppress(Lint|Warnings)?\b",
    r"\bswiftlint:disable\b", r"\beslint-disable", r"@ts-(ignore|nocheck|expect-error)\b",
    r"#\s*noqa\b", r"#\s*type:\s*ignore\b", r"\bnolint\b", r"--no-verify\b",
]
# CH-46: a unittest skipIf / skipUnless whose whole condition is one platform test, with a plain
# reason string and nothing else up to the end of the line (checked by platform_skip_runs_here,
# which knows whether the end of the text is the end of the file). It does not count as a skip
# when it leaves the test running on this machine; any other form counts.
_LIT = r"(?:\"[A-Za-z0-9_.-]*\"|'[A-Za-z0-9_.-]*')"
PLATFORM_SKIP = re.compile(
    r"@unittest\.(?P<kind>skipIf|skipUnless)\(\s*(?:"
    r"(?P<neg>not\s+)?sys\.platform\.startswith\(\s*(?P<prefix>" + _LIT + r")\s*\)"
    r"|(?P<subject>sys\.platform|os\.name|platform\.system\(\))\s*(?P<op>==|!=)\s*"
    r"(?P<value>" + _LIT + r"))"
    r"\s*,\s*(?:\"[^\"\\\n]*\"|'[^'\\\n]*')\s*\)[ \t]*")


# Set by load_input, load_config and the guards: text shown to the user and the model (exit 0
# stderr reaches neither), and the project root that holds harness.json (for root-relative globs).
CONFIG_WARNING = ""
PROJECT_ROOTS = []
MODE = ""
DATA = {}
CFG = None  # None until the config is loaded
UNUSABLE_CONFIG = []  # errors of harness.json files that could not be used at all (CH-44)
BAD_CWD = None  # what is wrong with the hook input's cwd (CH-45, cwd_problem)
# The string fields of tool_input each guarded mode reads (Grep: hooks.md, PreToolUse input;
# NotebookEdit's notebook_path: permissions.md, CH-56).
INPUT_FIELDS = {"bash": ("command",), "read": ("file_path",), "grep": ("path", "glob"),
                "edit": ("file_path", "notebook_path")}
NOTEBOOK_EDIT = "NotebookEdit"  # the tool_name of a notebook edit (hooks.json matcher, CH-56)


def add_warning(text):
    global CONFIG_WARNING
    CONFIG_WARNING = " ".join(filter(None, [CONFIG_WARNING, text]))


def load_input():
    """(the hook input as a dict, None) or ({}, what is wrong with it) when it cannot be read or
    is not a JSON object. run() asks for Bash, Read and Edit, and only warns for Notification."""
    try:
        data = json.load(sys.stdin)
        if isinstance(data, dict):
            return data, None
        problem = f"hook input is a JSON {type(data).__name__}, not an object"
    except Exception as e:
        problem = f"hook input could not be read ({type(e).__name__})"
    return {}, problem


def json_kind(value):
    """The JSON name of a value's type, for a message."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, str):
        return "a string"
    if isinstance(value, list):
        return "an array"
    return "an object" if isinstance(value, dict) else type(value).__name__


def input_problem(data, mode):
    """Why a guarded mode cannot check this hook input's tool_input, or None (CH-44). Before, a
    falsy tool_input or a null/0/empty command or file_path was checked as an empty call and
    allowed. A missing tool_input counts as not an object; a missing command / file_path does not
    (the field is checked only when present)."""
    if "tool_input" not in data:
        return "hook input has no tool_input"
    tool_input = data["tool_input"]
    if not isinstance(tool_input, dict):
        return f"hook input: tool_input is {json_kind(tool_input)}, not an object"
    for field in INPUT_FIELDS[mode]:
        if field in tool_input and not isinstance(tool_input[field], str):
            return (f"hook input: tool_input.{field} is {json_kind(tool_input[field])}, "
                    "not a string")
    # CH-45: an `edits` that is not a list hid a Write's content from the weakening check.
    if mode == "edit" and "edits" in tool_input and not isinstance(tool_input["edits"], list):
        return f"hook input: tool_input.edits is {json_kind(tool_input['edits'])}, not an array"
    # CH-56: a NotebookEdit names its notebook in notebook_path; without one (missing or empty)
    # the guard cannot tell which file it changes.
    if (mode == "edit" and data.get("tool_name") == NOTEBOOK_EDIT
            and not tool_input.get("notebook_path")):
        return "hook input: a NotebookEdit call has no tool_input.notebook_path"
    return None


def cwd_problem(data):
    """CH-45: a truthy cwd that is not a string, or None. run() still runs the rules with it, so
    a block that comes before the crash it causes (a device reset) stays a block, as on the base;
    the crash, or a call the rules let through, then asks with this text instead of "hook
    crashed". A falsy one (null, 0, false, [], {}) counts as missing, as before."""
    cwd = data.get("cwd")
    if cwd and not isinstance(cwd, str):
        return f"hook input: cwd is {json_kind(cwd)}, not a string"
    return None


def marker_dir():
    """A private folder for once-only markers. Raises when it cannot be trusted (a file or a symlink
    in its place, another owner, no permission): callers then show the warning."""
    uid = os.getuid() if hasattr(os, "getuid") else 0
    path = os.path.join(tempfile.gettempdir(), f"dev-harness-{uid}")
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass  # checked below: it may be a folder, a file or a symlink
    st = os.lstat(path)
    if not stat.S_ISDIR(st.st_mode) or (hasattr(os, "getuid") and st.st_uid != uid):
        raise OSError(f"{path} is not a private folder")
    return path


def marker_path(key):
    return os.path.join(marker_dir(), hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()[:40])


def seen(key):
    """Was this key already delivered? Any trouble reading the marker folder counts as not seen:
    a warning is repeated, never lost."""
    try:
        os.lstat(marker_path(key))
        return True
    except Exception:
        return False


def record(key):
    """Remember that a warning was delivered. Failing to write is harmless (it repeats)."""
    try:
        os.close(os.open(marker_path(key), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except Exception:  # FileExistsError: another call recorded it first
        pass


PENDING = []  # (key, needs_model_context): markers to write once the warning has been printed


def warn_once(key, text, session, model=True):
    """Add a warning unless this session already got it. The marker is only written by emit(),
    after output that carries the warning (with `model`, one the model also sees) was printed, so
    a block or a notification never uses it up. No usable session id: warn every time."""
    usable = isinstance(session, str) and session != ""
    if usable and seen(key):
        return
    add_warning(text)
    if usable:
        PENDING.append((key, model))


def config_key(cwd, errors, session):
    """Identifies one session's view of these config problems: the problems themselves, each loaded
    file's mtime and size, and the session id."""
    parts = [str(session), *errors]
    for path in harness_config.locate(cwd)[0]:
        try:
            st = os.stat(path)
            parts.append(f"{path}:{st.st_mtime_ns}:{st.st_size}")
        except OSError:
            parts.append(f"{path}:unreadable")
    return "config\0" + "\0".join(parts)


def load_config(cwd, session=""):
    """Config with defaults filled in; problems go on stderr every time and into CONFIG_WARNING once
    per session and config state (a marker keyed by the problems, file mtimes and session id).
    UNUSABLE_CONFIG lists the files that could not be used at all: run() asks while one is."""
    global PROJECT_ROOTS, UNUSABLE_CONFIG
    cfg, errors, PROJECT_ROOTS, UNUSABLE_CONFIG = harness_config.load_for_guard(cwd)
    if errors:
        text = "[dev-harness] harness.json problems: " + "; ".join(errors)
        try:
            warn_once(config_key(cwd, errors, session), text, session)
        except Exception:
            add_warning(text)
        try:
            sys.stderr.write(harness_config.format_errors(errors))
        except Exception:  # stderr may be closed or None; the warning still goes to stdout
            pass
    return cfg


def take_output():
    """Claim stdout for this thread's answer; after this the watchdog stays silent (it waits
    forever if the watchdog claimed it first: the watchdog then answers and ends the process)."""
    OUTPUT_LOCK.acquire()  # re-entrant: tests call emit() many times in one process


def emit(decision=None, reason=None, pre_tool_use=True):
    """Print exactly one JSON object on stdout (nothing when there is nothing to say). Once it
    has printed, the answer is final (ANSWERED)."""
    global ANSWERED
    take_output()
    out = {}
    hook = {}
    if decision:
        hook.update(hookEventName="PreToolUse", permissionDecision=decision,
                    permissionDecisionReason=reason)
    if CONFIG_WARNING:
        out["systemMessage"] = CONFIG_WARNING  # shown to the user
        if pre_tool_use:
            hook.update(hookEventName="PreToolUse", additionalContext=CONFIG_WARNING)  # model
    if hook:
        out["hookSpecificOutput"] = hook
    if out:
        print(json.dumps(out))
        sys.stdout.flush()  # out before anything that could stall (the markers below)
    ANSWERED = True
    if out:
        for key, model in PENDING:  # delivered: do not repeat it this session
            if pre_tool_use or not model:
                record(key)
    del PENDING[:]


def block(msg):
    # The config warning is already on stderr (load_config), so it is not repeated here.
    global ANSWERED
    take_output()
    try:
        print(f"[dev-harness] {msg}", file=sys.stderr)
    except Exception:  # stderr closed: exit 2 still blocks
        pass
    ANSWERED = True
    sys.exit(2)


def unusable_config_text():
    return ("harness.json cannot be used, so its project rules are NOT active: "
            + "; ".join(UNUSABLE_CONFIG) + ". Every Bash, Read, Grep and Edit call asks until it "
            "is fixed.")


def ask(reason):
    suffix = f" {CONFIG_WARNING}" if CONFIG_WARNING else ""
    if UNUSABLE_CONFIG and unusable_config_text() not in reason and not all(
            e in CONFIG_WARNING for e in UNUSABLE_CONFIG):
        suffix += " [dev-harness] " + unusable_config_text()  # also once the warning was shown
    if BAD_CWD and BAD_CWD not in reason:  # another rule asks first: still name the bad cwd
        suffix += f" [dev-harness] {BAD_CWD}; this call was not checked in full."
    emit("ask", f"[dev-harness] {reason}{suffix}")
    sys.exit(0)


def guard_bash(data, cfg):
    """The first Bash rule the command hits (bash_rules.check) becomes a block or an ask. For a
    read-only reviewer agent (CH-52, the hook input's agent_type), reviewer_rules.check runs too
    and the stricter answer wins, so it only adds blocks and asks."""
    cmd = (data.get("tool_input") or {}).get("command", "")
    result = bash_rules.check(cmd, cfg, data.get("cwd"), PROJECT_ROOTS)
    if bash_rules.NOTICES:  # e.g. a preset switched on because a folder could not be listed
        add_warning(" ".join(bash_rules.NOTICES))
    agent = data.get("agent_type")
    if agent and not isinstance(agent, str):  # null, "" and the like count as missing
        result = reviewer_rules.stricter(result, (
            "ask", f"hook input: agent_type is {json_kind(agent)}, not a string, so the guard "
                   "cannot tell whether a read-only reviewer agent runs this; approve "
                   f"manually. Command: {cmd[:200]}"))
    elif reviewer_rules.is_read_only_agent(agent) and not (result and result[0] == "block"):
        result = reviewer_rules.stricter(result, reviewer_rules.check(cmd, data, PROJECT_ROOTS))
    if result:
        decision, message = result
        if decision == "block":
            block(message)
        ask(message)


def guard_read_builtin(data):
    """The built-in credential paths, checked before the project config loads (CH-44), so a
    config that is slow, hangs or fails cannot turn this block into an ask. The project root is
    not needed: every built-in pattern is `**/<name>`."""
    path = (data.get("tool_input") or {}).get("file_path", "")
    if matches(path, DEFAULT_PROTECTED_PATHS, data.get("cwd"), ()):
        block(f"Reading protected credential file blocked: {path}")


def guard_read(data, cfg):
    path = (data.get("tool_input") or {}).get("file_path", "")
    protected = DEFAULT_PROTECTED_PATHS + cfg.get("protectedPaths", [])
    if matches(path, protected, data.get("cwd"), PROJECT_ROOTS):
        block(f"Reading protected credential file blocked: {path}")


# --- CH-53: the Grep tool ----------------------------------------------------------------------
# Grep shows file contents. Its `path` (a file or a folder) gets the Read guard's decision, by
# path shape, as Read does: a folder whose own name is a credential pattern blocks too. A folder
# search with no glob passes, though Grep skips gitignored files only inside a git repository
# (`~/.ssh` is searched in full). A glob overrides .gitignore and the hidden-file rule (ripgrep
# --glob), so every glob is checked (grep_glob_hit): one that names a protected pattern
# (`*.pem`, `keys/*` for `keys/**`) or a literal credential name (`.env*`, `id_*`, `prod.*` for
# `config/prod.yaml`) blocks; one that also matches a plain name (`*`, `.*`, `*.json`), or only
# a credential name made up from a wildcard pattern (`*.p*` for `*.pem`), asks.
GLOB_PLAIN_NAMES = ("x", ".x", "x.x", "x.txt")
# Credential names that no protected pattern spells out (`**/.env.*` stands for them).
GLOB_ENV_SAMPLES = (".env.local", ".env.production", ".env.development", ".env.test",
                    ".env.staging", ".env.stage", ".env.prod", ".env.dev", ".env.qa", ".env.ci",
                    ".env.preview")
GLOB_BLOCK_LITERALS = 3  # fewer non-wildcard characters (`*.e*`): ask rather than block
GLOB_CAP = 1024  # longer globs ask
GLOB_ALTERNATIVES_CAP = 256  # {a,b} alternatives after expansion; more ask


def glob_names(glob):
    """The file-name part (after the last `/`) of each alternative of a ripgrep glob, in fnmatch
    syntax: {a,b} expanded, a backslash escape as a literal, [^...] as [!...]. ValueError when
    the guard cannot read it: too long, an unclosed [ or {, a / inside one, a trailing
    backslash, or more than GLOB_ALTERNATIVES_CAP alternatives."""
    if len(glob) > GLOB_CAP:
        raise ValueError(f"longer than {GLOB_CAP} characters")
    alts, stack, i = [""], [], 0  # stack: (alternatives before the {, those finished inside)
    while i < len(glob):
        c, piece = glob[i], None
        if c == "\\":
            if i + 1 == len(glob):
                raise ValueError("it ends with a backslash")
            i += 1
            piece = f"[{glob[i]}]" if glob[i] in "*?[" else glob[i]
        elif c == "[":
            j = i + 1 + (glob[i + 1:i + 2] in ("!", "^"))
            end = glob.find("]", j + 1)  # a ] right after [ or [! is part of the class
            if end < 0 or "/" in glob[i:end]:
                raise ValueError("an unclosed [ or a / inside [...]")
            piece = "[" + ("!" if j > i + 1 else "") + glob[j:end] + "]"
            i = end
        elif c == "/":
            if stack:
                raise ValueError("a / inside {...}")
            alts = [""]  # only the file-name part is compared with credential names
        elif c == "{":
            stack.append((alts, []))
            alts = [""]
        elif c == "," and stack:
            stack[-1][1].extend(alts)
            alts = [""]
        elif c == "}" and stack:
            before, inside = stack.pop()
            inside += alts
            if len(before) * len(inside) > GLOB_ALTERNATIVES_CAP:
                raise ValueError(f"more than {GLOB_ALTERNATIVES_CAP} {{a,b}} alternatives")
            alts = [b + a for b in before for a in inside]
        else:
            piece = c
        if piece is not None:
            alts = [a + piece for a in alts]
        i += 1
    if stack:
        raise ValueError("an unclosed {")
    return set(alts)


def glob_pieces(glob):
    """The globs ripgrep gets for Grep's `glob`, as Claude Code 2.1.326 splits it (JavaScript
    `split(/\\s+/)`, whose \\s also takes U+FEFF; a piece with both { and } kept whole, any other
    split at commas), plus the whole glob, its plain whitespace pieces and its pieces between
    commas outside {...}: more pieces can only add checks."""
    pieces, depth, start = [glob, *glob.split()], 0, 0
    for i, c in enumerate(glob):
        depth += (c == "{") - (c == "}" and depth > 0)
        if c == "," and depth == 0:
            pieces.append(glob[start:i])
            start = i + 1
    pieces.append(glob[start:])
    for piece in re.split(r"[\s" + chr(0xFEFF) + "]+", glob):
        pieces += [piece] if "{" in piece and "}" in piece else piece.split(",")
    return [p for p in dict.fromkeys(pieces) if p.strip()]


def credential_samples(protected):
    """(name, literal) for each credential file name the glob check compares: each protected
    pattern's last part with its folder part dropped (`rg -g prod.yaml` matches at any depth),
    * and ? as `x` (literal: it had none), again with * as nothing (`service-account.json`, so
    `service-account*` asks; never literal), and GLOB_ENV_SAMPLES. A last part that is all
    wildcards (`keys/**`), or that its sample does not match (`[ab].key`), gives none."""
    samples = [(s, True) for s in GLOB_ENV_SAMPLES]
    for pattern in protected:
        last = pattern.rsplit("/", 1)[-1]
        if not last.strip("*?"):
            continue
        for sample in dict.fromkeys((re.sub(r"[*?]+", "x", last),
                                     re.sub(r"\?", "x", re.sub(r"\*+", "", last)))):
            if (fnmatch.fnmatchcase(sample, last)
                    and not sample.endswith(bash_rules.TEMPLATE_SUFFIXES)):
                samples.append((sample, sample == last))
    return samples


def literal_length(name):
    """The non-wildcard characters of an fnmatch pattern (not * or ?), a [...] class counting
    as one."""
    return len(re.sub(r"[*?]", "", re.sub(r"\[!?\]?[^\]]*\]", "c", name)))


def glob_name_decision(name, samples):
    """("block" | "ask", credential name) for one file-name alternative of a Grep glob, or None.
    Block when it matches a literal credential name, no plain name (GLOB_PLAIN_NAMES, or the
    credential name's extension with a plain stem: `*.yaml` for `prod.yaml`) and has at least
    GLOB_BLOCK_LITERALS non-wildcard characters; ask for any other credential name it matches."""
    fold = shell_check.CASE_INSENSITIVE

    def hits(candidate):
        return (fnmatch.fnmatchcase(candidate.lower(), name.lower()) if fold
                else fnmatch.fnmatchcase(candidate, name))
    found = None
    for sample, literal in samples:
        if not hits(sample):
            continue
        plain = GLOB_PLAIN_NAMES + ("x" + os.path.splitext(sample)[1],)
        if (literal and literal_length(name) >= GLOB_BLOCK_LITERALS
                and not any(hits(p) for p in plain)):
            return "block", sample
        found = found or ("ask", sample)
    return found


def grep_glob_decision(glob, path, protected, cwd, roots):
    """("block" | "ask", what it hits) for a Grep glob, or None. A piece, or a file-name
    alternative of one, that hits a protected pattern as a path blocks; then glob_name_decision.
    ValueError when nothing blocks or asks and glob_names could not read a piece."""
    problem, found, samples = None, None, credential_samples(protected)
    for piece in glob_pieces(glob):
        for literal in (piece, os.path.join(path, piece) if path else None):
            if literal and matches(literal, protected, cwd, roots):
                return "block", literal
        try:
            names = glob_names(piece)
        except ValueError as e:
            problem = problem or e
            continue
        for name in names:
            if matches(name, protected, "/", ()):
                return "block", name
            decision = glob_name_decision(name, samples)
            if decision and decision[0] == "block":
                return decision
            found = found or decision
    if found:
        return found
    if problem:
        raise problem
    return None


def check_grep(data, protected, roots, builtin=False):
    """builtin: only blocks (guard_grep asks after the project's own paths had their say)."""
    tool_input = data.get("tool_input") or {}
    path, glob, cwd = tool_input.get("path", ""), tool_input.get("glob", ""), data.get("cwd")
    if matches(path, protected, cwd, roots):
        block(f"Searching a protected credential file with Grep blocked: {path}")
    if not glob:
        return
    try:
        decision = grep_glob_decision(glob, path, protected, cwd, roots)
    except ValueError as e:
        if not builtin:
            ask(f"The Grep glob {glob[:200]!r} could not be checked for credential files ({e}). "
                "Approve it manually, or search with a simpler glob.")
        return
    if decision and decision[0] == "block":
        block(f"Grep glob {glob[:200]!r} would search protected credential files "
              f"({decision[1]}). Report paths only; never print credential contents.")
    if decision and not builtin:
        ask(f"Grep glob {glob[:200]!r} can reach protected credential files (such as "
            f"{decision[1]}), and a glob makes Grep search gitignored and hidden files too. "
            "Approve only if no credential file is in the searched folder.")


def guard_grep_builtin(data):
    """The built-in credential paths first, as guard_read_builtin (CH-44)."""
    check_grep(data, DEFAULT_PROTECTED_PATHS, (), builtin=True)


def guard_grep(data, cfg):
    check_grep(data, DEFAULT_PROTECTED_PATHS + cfg.get("protectedPaths", []), PROJECT_ROOTS)


def file_kind(mode):
    if stat.S_ISFIFO(mode):
        return "a FIFO"
    if stat.S_ISCHR(mode) or stat.S_ISBLK(mode):
        return "a device"
    if stat.S_ISDIR(mode):
        return "a folder"
    if stat.S_ISSOCK(mode):
        return "a socket"
    return "not a regular file"


def check_replaced(st, path):
    """Ask, without reading it, when the file a Write replaces is not a regular file (CH-44: a
    FIFO never ends a read, /dev/zero never ends) or is too large to read and scan in time."""
    if not stat.S_ISREG(st.st_mode):
        ask(f"{path} is not a regular file ({file_kind(st.st_mode)}): the guard does not read it "
            "to look for added test skips or lint suppressions. Approve this Write manually.")
    if st.st_size > WRITE_READ_CAP:  # reading and scanning it would not fit in the deadline
        ask(f"{path} is too large to check ({st.st_size} bytes, over {WRITE_READ_CAP}): the "
            "guard does not read it to look for added test skips or lint suppressions. Approve "
            "this Write manually.")


def replaced_text(absolute, path):
    """The text a Write replaces: "" for a new file, or one that cannot be stat'ed, opened or
    decoded (then every marker in the new content counts as added). Only a regular file under
    WRITE_READ_CAP is read: it is checked before the open (os.stat) and again on the open file
    (os.fstat), opened without blocking, so a FIFO swapped in between cannot hang the read."""
    try:
        st = os.stat(absolute)
    except OSError:
        return ""
    check_replaced(st, path)
    try:
        fd = os.open(absolute, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
                     | getattr(os, "O_NOCTTY", 0))  # a terminal swapped in is not taken over
    except OSError:
        return ""
    try:
        check_replaced(os.fstat(fd), path)
        with os.fdopen(fd) as f:
            fd = None  # the file object owns it now
            return f.read()
    except Exception:
        return ""
    finally:
        if fd is not None:
            os.close(fd)


def joined(pieces):
    """The pieces joined with newlines, and the offsets of those joining newlines (CH-46: they
    are not line ends in the file, so platform_skip_runs_here does not count them as one)."""
    text, joins = "", set()
    for i, piece in enumerate(pieces):
        if i:
            joins.add(len(text))
            text += "\n"
        text += piece
    return text, frozenset(joins)


def edit_texts(tool_input, absolute, path):
    """(before, after, whole, joins) for each form of the change the hook input shows (CH-45:
    `edits` no longer hides `content`). whole: after is the whole new file (a Write), so its
    end ends a line; joins: offsets in after of newlines that only join MultiEdit pieces."""
    pairs = []
    if "edits" in tool_input:  # MultiEdit; input_problem asks when it is not a list
        edits = tool_input["edits"]
        after, joins = joined([e.get("new_string", "") for e in edits])
        pairs.append(("\n".join(e.get("old_string", "") for e in edits), after, False, joins))
    if "content" in tool_input:  # Write replaces the whole file
        pairs.append((replaced_text(absolute, path), tool_input.get("content", ""), True,
                      frozenset()))
    if not pairs or "old_string" in tool_input or "new_string" in tool_input:
        pairs.append((tool_input.get("old_string", ""), tool_input.get("new_string", ""), False,
                      frozenset()))
    return pairs


def platform_skip_runs_here(text, pos, ends_line, joins=frozenset()):
    """CH-46: is the skip marker at pos the start of a PLATFORM_SKIP decorator that leaves the
    test running on this machine (skipIf with a false condition, skipUnless with a true one)?
    The decorator must be followed by a newline in text that is not one of joins (the newlines
    that join MultiEdit pieces), or by the end of text when ends_line says the text ends the
    file (a Write's content). An Edit's new_string ends where the file may go on, on the same
    line (`PLACEHOLDER and unittest.skip("y")`), so it needs its own newline. The condition is
    worked out here, from sys.platform, os.name or platform.system(); nothing in the text is
    run. Any other form, or any error: False (it counts as a skip)."""
    try:
        m = PLATFORM_SKIP.match(text, pos)
        if not m or m.end() in joins:
            return False
        rest = text[m.end():m.end() + 2]
        if not (rest.startswith("\n") or rest == "\r\n" or (ends_line and rest == "")):
            return False
        if m.group("prefix") is not None:
            holds = sys.platform.startswith(m.group("prefix")[1:-1])
            if m.group("neg"):
                holds = not holds
        else:
            subject = m.group("subject")
            if subject == "sys.platform":
                actual = sys.platform
            elif subject == "os.name":
                actual = os.name
            else:
                import platform
                actual = platform.system()
            holds = (actual == m.group("value")[1:-1]) == (m.group("op") == "==")
        return holds if m.group("kind") == "skipUnless" else not holds
    except Exception:
        return False


def count_marker(marker, text, platform_aware=False, ends_line=False, joins=frozenset()):
    """How often a weakening marker occurs in text. With platform_aware (only the built-in
    SKIP_MARKER), a platform skip that leaves the test running here (platform_skip_runs_here,
    with ends_line and joins) is not a hit; every other marker, including a project's own,
    counts as written."""
    if not platform_aware:
        return len(re.findall(marker, text))
    return sum(1 for m in re.finditer(marker, text)
               if not platform_skip_runs_here(text, m.start(), ends_line, joins))


def added_weakening(before, after, extra=(), whole=False, joins=frozenset()):
    """The markers that occur more often in after than in before. whole: after is the whole
    new file (a Write's content), so its end is the end of a line; otherwise (an Edit's
    new_string, a MultiEdit piece) it is not, and neither is a newline in joins (one that only
    joins MultiEdit pieces). before is read as if every end of a piece ended a line, which can
    only lower its count, so it never hides a skip added in after."""
    added = []
    markers = [(m, m == SKIP_MARKER) for m in WEAKENING_MARKERS] + [(m, False) for m in extra]
    for m, platform_aware in markers:
        try:
            if (count_marker(m, after, platform_aware, ends_line=whole, joins=joins)
                    > count_marker(m, before, platform_aware, ends_line=True)):
                added.append(m)
        except re.error:  # a bad project pattern must not disable the other checks
            continue
    return added


def check_notebook(data, protected, roots):
    """CH-56: a NotebookEdit of a credential path blocks, as a Read of it does (the tool reads
    the notebook it changes). Only notebook_path: an Edit or Write file_path decides as before."""
    tool_input = data.get("tool_input") or {}
    path = tool_input.get("notebook_path", "")
    if matches(path, protected, data.get("cwd"), roots):
        block(f"Editing a protected credential file with NotebookEdit blocked: {path}")


def guard_edit_builtin(data):
    """The built-in credential paths for a NotebookEdit, before the project config loads, as
    guard_read_builtin (CH-44)."""
    check_notebook(data, DEFAULT_PROTECTED_PATHS, ())


def edit_paths(tool_input):
    """The paths an edit tool changes: file_path (Edit, Write, MultiEdit) and notebook_path
    (NotebookEdit, CH-56), each when present; [""] when neither is."""
    paths = [tool_input[f] for f in ("file_path", "notebook_path") if f in tool_input]
    return paths or [""]


def guard_edit(data, cfg):
    tool_input = data.get("tool_input") or {}
    check_notebook(data, DEFAULT_PROTECTED_PATHS + cfg.get("protectedPaths", []), PROJECT_ROOTS)
    configs = DEFAULT_PROTECTED_CONFIGS + cfg.get("protectedConfigs", [])
    for path in edit_paths(tool_input):  # CH-56: a notebook_path gets the same asks
        if matches(path, [bash_rules.HOOKS_FOLDER_GLOB], data.get("cwd"), PROJECT_ROOTS):
            ask(bash_rules.HOOKS_FOLDER_MESSAGE.format(path=path))  # CH-22: path shape, no git
        if matches(path, configs, data.get("cwd"), PROJECT_ROOTS):
            ask(f"{path} is a protected config (lint/test thresholds, validators, or "
                "guardrails). Fix the code instead of weakening the check, unless the owner "
                "approves this edit.")
    path = tool_input.get("file_path", "")
    if cfg.get("checkWeakening", True) is False:
        return
    absolute = os.path.join(data.get("cwd") or os.getcwd(), os.path.expanduser(path))
    added = []
    for before, after, whole, joins in edit_texts(tool_input, absolute, path):
        added += [m for m in added_weakening(before, after, cfg.get("weakeningMarkers", []),
                                             whole, joins)
                  if m not in added]
    if added:
        ask(f"This edit to {path} adds a test skip, audit exclusion, or lint suppression "
            f"({', '.join(added[:3])}). Fix the code instead, or get the owner's OK and give a "
            "reason next to it.")


def notify(data, cfg):
    if cfg.get("notify", True) is False or sys.platform != "darwin":
        return
    message = data.get("message") or "Claude Code needs your attention"
    title = os.path.basename(data.get("cwd") or "") or "Claude Code"
    script = f'display notification {json.dumps(message[:180])} with title {json.dumps(title)}'
    try:
        done = subprocess.run(["osascript", "-e", script], timeout=5, capture_output=True)
        problem = f"osascript exited with {done.returncode}" if done.returncode else None
    except Exception as e:
        problem = f"{type(e).__name__}: {e}"
    if problem:  # once per session, not per message
        warn_once(f"notify\0{data.get('session_id', '')}",
                  f"[dev-harness] desktop notifications are not working ({problem}); set "
                  '"notify": false in harness.json to silence this.', data.get("session_id"),
                  model=False)


def say(message):
    try:
        take_output()
        print(json.dumps({"systemMessage": message}))
        sys.stdout.flush()
    except Exception:
        try:
            sys.stderr.write(message + "\n")
        except Exception:
            pass


def guard_unavailable():
    """The guard modules did not import: ask for every guarded tool, never allow silently."""
    message = f"dev-harness guard could not load: {IMPORT_ERROR}"
    try:
        sys.stderr.write(f"{message}\n")
    except Exception:
        pass
    if (sys.argv[1] if len(sys.argv) > 1 else "") in GUARDED:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "ask",
            "permissionDecisionReason": f"{message}; this call was not checked. "
                                        "Approve manually or fix the plugin install."}}))
    else:
        say(message)
    sys.exit(0)


def mode_arg():
    return MODE or (sys.argv[1] if len(sys.argv) > 1 else "")


def ask_json(reason, system_message):
    return json.dumps({"systemMessage": system_message, "hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "ask",
        "permissionDecisionReason": reason}})


# Printed when the crash handler itself fails: built without json.dumps, so it cannot fail too.
LAST_RESORT_ASK = (
    '{"systemMessage": "[dev-harness] hook crashed and its crash handler failed; this call was '
    'not checked", "hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": '
    '"ask", "permissionDecisionReason": "[dev-harness] hook crashed and its crash handler failed; '
    'this call was not checked. Approve it manually."}}')
LAST_RESORT_SAY = ('{"systemMessage": "[dev-harness] hook crashed and its crash handler failed; '
                   'this call was not checked"}')


def crashed(what):
    """The guard failed before it answered: ask for Bash, Read and Edit (Claude Code would let a
    crashed hook's call through before Claude Code 2.1.295; from 2.1.295 the plugin's hooks set
    onFailure: block, so such a call is blocked), a warning only for Notification. An answer
    already printed stands (a second JSON object would spoil the first)."""
    if ANSWERED:
        return
    guarded = mode_arg() in GUARDED
    try:
        message = f"[dev-harness] hook crashed: {what}; this call was not checked"
        if CONFIG_WARNING:
            message += " " + CONFIG_WARNING
        if guarded:
            text = ask_json(message + ". Approve it manually, or report the crash.", message)
            take_output()
            print(text)
            sys.stdout.flush()
        else:
            say(message)
    except BaseException:  # the crash handler itself failed: still answer, still exit 0
        try:
            take_output()
            print(LAST_RESORT_ASK if guarded else LAST_RESORT_SAY)
            sys.stdout.flush()
        except BaseException:
            pass


WATCHDOG = None


def start_watchdog(start):
    """Answer "ask" and end the process once the deadline (plus WATCHDOG_GRACE) has passed and
    no answer is on its way: for whatever hangs without a timeout of its own."""
    global WATCHDOG
    seconds = bash_rules.GUARD_SECONDS
    reason = (f"[dev-harness] the guard did not finish within {seconds:g} s (something it reads "
              "or runs hangs or is slow: git, a network folder, a FIFO in place of a file); this "
              "call was not checked. Approve it manually.")
    text = (ask_json(reason, reason) + "\n").encode("utf-8")

    def fire():
        if not OUTPUT_LOCK.acquire(blocking=False):
            return  # the main thread is printing its answer
        try:
            view = memoryview(text)
            while view:
                view = view[os.write(1, view):]
        finally:
            os._exit(0)

    WATCHDOG = threading.Timer(max(0.0, start + seconds + WATCHDOG_GRACE - time.monotonic()), fire)
    WATCHDOG.daemon = True
    WATCHDOG.start()


def stop_watchdog():
    """For callers in the same process (tests): no watchdog or deadline outlives main()."""
    global WATCHDOG
    if WATCHDOG is not None:
        WATCHDOG.cancel()
        WATCHDOG = None
    if not IMPORT_ERROR:
        bash_rules.DEADLINE = None


def set_case_folding(cwd):
    """Fold letter case when the project folder's file system ignores it (one probe per call,
    CH-44) or, as before, on macOS. Never weaker than the base rule (sys.platform == "darwin"):
    the probe only adds folding, on a case-insensitive file system elsewhere. A case-sensitive
    volume on macOS still folds, since a path may lie on another, case-insensitive volume. On
    macOS the probe is skipped (CH-45): its answer would not change anything, and a slow folder
    cannot delay the Read block of a built-in credential path."""
    shell_check.CASE_INSENSITIVE = (  # the probe: the folder matches() resolves against
        sys.platform == "darwin" or bash_rules.folds_case(cwd or os.getcwd()) is True)


def main(start=None):
    """start: when the deadline counts from (START, when this file was loaded)."""
    if IMPORT_ERROR:
        guard_unavailable()
    folding = shell_check.CASE_INSENSITIVE  # restored on the way out (in-process callers)
    try:
        run(START if start is None else start)
    except SystemExit as e:
        if e.code == 2:  # a block stays a block, answered or not
            raise
        if not (ANSWERED and e.code in (None, 0)):  # an exit nobody answered: a crash
            crashed(f"exit {e.code!r} before an answer")
    except BaseException as e:
        crashed(f"{type(e).__name__}: {e}")
    finally:
        stop_watchdog()
        shell_check.CASE_INSENSITIVE = folding
    sys.exit(0)


def run(start):
    global MODE, DATA, CFG, UNUSABLE_CONFIG, BAD_CWD
    MODE = sys.argv[1] if len(sys.argv) > 1 else ""
    mode = MODE
    UNUSABLE_CONFIG = []
    BAD_CWD = None
    if mode in GUARDED:
        bash_rules.DEADLINE = start + bash_rules.GUARD_SECONDS
        start_watchdog(start)
    DATA, problem = load_input()
    data = DATA
    if problem:
        if mode in GUARDED:
            ask(f"{problem}; this call was not checked. Approve it manually.")
        add_warning(f"[dev-harness] {problem}; this call was not checked.")
    bad_cwd = None
    if mode in GUARDED:
        problem = input_problem(data, mode)
        if problem:
            ask(f"{problem}; this call was not checked. Approve it manually.")
        BAD_CWD = bad_cwd = cwd_problem(data)
    try:
        if mode in GUARDED:
            set_case_folding(data.get("cwd"))
        if mode in ("read", "grep", "edit"):  # before the config: it cannot turn a block to ask
            # every built-in pattern is `**/<name>`, so a bad cwd cannot change its answer
            {"read": guard_read_builtin, "grep": guard_grep_builtin,
             "edit": guard_edit_builtin}[mode](dict(data, cwd=None) if bad_cwd else data)
        CFG = cfg = load_config(data.get("cwd"), data.get("session_id", ""))
        {"bash": guard_bash, "read": guard_read, "grep": guard_grep, "edit": guard_edit,
         "notify": notify}.get(mode, lambda d, c: None)(data, cfg)
    except Exception:
        if not bad_cwd:
            raise
        ask(f"{bad_cwd}; this call was not checked. Approve it manually.")
    if bad_cwd:  # after the rules, so a block stays a block (CH-45)
        ask(f"{bad_cwd}; this call was not checked. Approve it manually.")
    if mode in GUARDED and bash_rules.out_of_time():  # a check cut short may have let it pass
        ask(f"The guard ran out of time: its checks did not finish within "
            f"{bash_rules.GUARD_SECONDS:g} s (a slow git, disk or network folder, or a very "
            "large command), so this call was not checked in full. Approve it manually.")
    if mode in GUARDED and UNUSABLE_CONFIG:  # after the rules, so a block stays a block
        ask(unusable_config_text())
    if mode in GUARDED + ("notify",):  # allowed: only a config warning to show
        emit(pre_tool_use=mode != "notify")


if __name__ == "__main__":
    main()
