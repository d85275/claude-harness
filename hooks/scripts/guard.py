#!/usr/bin/env python3
"""dev-harness safety hooks.

Usage (from hooks.json): guard.py bash|read|edit|notify  < hook-input-json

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
is reported on stderr; built-in rules still apply.

This file is the entry point: hook input, emit/ask/block, the crash handler, the deadline,
dispatch, and the Read, Edit and Notification guards. The Bash rules are in bash_rules.py and the
shell scanner they use in shell_scan.py.

Claude Code lets a PreToolUse call through when its hook crashes, exits with a code other than 0
or 2, prints bad JSON or times out. So for Bash, Read and Edit (CH-40) the guard answers "ask"
whenever it cannot check: hook input it cannot read, a crash anywhere, or running out of one
overall deadline (bash_rules.GUARD_SECONDS, well under the 10 s hook timeout) that every pass
shares. A step that would wait past the deadline is cut short and the call asks; a watchdog
answers "ask" for anything that hangs without a timeout of its own (a FIFO in place of a file, a
stuck network folder). The Notification hook only warns.
"""
import time

START = time.monotonic()  # the overall deadline counts from here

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
# which Claude Code treats as allow: main() answers "ask" for Bash, Read and Edit instead.
IMPORT_ERROR = None
try:
    import harness_config  # noqa: E402
    import bash_rules  # noqa: E402
    from bash_rules import DEFAULT_PROTECTED_CONFIGS, DEFAULT_PROTECTED_PATHS, matches  # noqa: E402
except BaseException as _e:  # also SystemExit raised while importing
    IMPORT_ERROR = f"{type(_e).__name__}: {_e}"

GUARDED = ("bash", "read", "edit")  # PreToolUse modes: when the guard cannot check, they ask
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
WEAKENING_MARKERS = [
    r"\bXCTSkip\b", r"\bperformAccessibilityAudit\b[^\n]*\{",
    r"@(unittest\.)?skip", r"\bpytest\.mark\.(skip|xfail)\b", r"\b(it|test|describe)\.skip\(",
    r"\bx(it|describe)\(", r"@Ignore\b", r"@Disabled\b", r"@Suppress(Lint|Warnings)?\b",
    r"\bswiftlint:disable\b", r"\beslint-disable", r"@ts-(ignore|nocheck|expect-error)\b",
    r"#\s*noqa\b", r"#\s*type:\s*ignore\b", r"\bnolint\b", r"--no-verify\b",
]


# Set by load_input, load_config and the guards: text shown to the user and the model (exit 0
# stderr reaches neither), and the project root that holds harness.json (for root-relative globs).
CONFIG_WARNING = ""
PROJECT_ROOTS = []
MODE = ""
DATA = {}
CFG = None  # None until the config is loaded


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
    per session and config state (a marker keyed by the problems, file mtimes and session id)."""
    global PROJECT_ROOTS
    cfg, errors, PROJECT_ROOTS = harness_config.load_all(cwd)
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


def ask(reason):
    suffix = f" {CONFIG_WARNING}" if CONFIG_WARNING else ""
    emit("ask", f"[dev-harness] {reason}{suffix}")
    sys.exit(0)


def guard_bash(data, cfg):
    """The first Bash rule the command hits (bash_rules.check) becomes a block or an ask."""
    cmd = (data.get("tool_input") or {}).get("command", "")
    result = bash_rules.check(cmd, cfg, data.get("cwd"), PROJECT_ROOTS)
    if bash_rules.NOTICES:  # e.g. a preset switched on because a folder could not be listed
        add_warning(" ".join(bash_rules.NOTICES))
    if result:
        decision, message = result
        if decision == "block":
            block(message)
        ask(message)


def guard_read(data, cfg):
    path = (data.get("tool_input") or {}).get("file_path", "")
    protected = DEFAULT_PROTECTED_PATHS + cfg.get("protectedPaths", [])
    if matches(path, protected, data.get("cwd"), PROJECT_ROOTS):
        block(f"Reading protected credential file blocked: {path}")


def edit_texts(tool_input, path):
    """(before, after) text of the change, as far as the hook input shows it."""
    if "edits" in tool_input:  # MultiEdit
        edits = tool_input.get("edits") or []
        return ("\n".join(e.get("old_string", "") for e in edits),
                "\n".join(e.get("new_string", "") for e in edits))
    if "content" in tool_input:  # Write replaces the whole file
        try:
            with open(path) as f:
                before = f.read()
        except Exception:
            before = ""
        return before, tool_input.get("content", "")
    return tool_input.get("old_string", ""), tool_input.get("new_string", "")


def added_weakening(before, after, extra=()):
    added = []
    for m in WEAKENING_MARKERS + list(extra):
        try:
            if len(re.findall(m, after)) > len(re.findall(m, before)):
                added.append(m)
        except re.error:  # a bad project pattern must not disable the other checks
            continue
    return added


def guard_edit(data, cfg):
    tool_input = data.get("tool_input") or {}
    path = tool_input.get("file_path", "")
    if matches(path, [bash_rules.HOOKS_FOLDER_GLOB], data.get("cwd"), PROJECT_ROOTS):
        ask(bash_rules.HOOKS_FOLDER_MESSAGE.format(path=path))  # CH-22: path shape, no git run
    configs = DEFAULT_PROTECTED_CONFIGS + cfg.get("protectedConfigs", [])
    if matches(path, configs, data.get("cwd"), PROJECT_ROOTS):
        ask(f"{path} is a protected config (lint/test thresholds, validators, or guardrails). "
            "Fix the code instead of weakening the check, unless the owner approves this edit.")
    if cfg.get("checkWeakening", True) is False:
        return
    absolute = os.path.join(data.get("cwd") or os.getcwd(), os.path.expanduser(path))
    if "edits" not in tool_input and "content" in tool_input:  # a Write reads the old file
        try:
            size = os.stat(absolute).st_size
        except OSError:
            size = 0  # not there (a new file) or unreadable: edit_texts reads it as empty
        if size > WRITE_READ_CAP:  # reading and scanning it would not fit in the deadline
            ask(f"{path} is too large to check ({size} bytes, over {WRITE_READ_CAP}): the guard "
                "does not read it to look for added test skips or lint suppressions. Approve "
                "this Write manually.")
    added = added_weakening(*edit_texts(tool_input, absolute), cfg.get("weakeningMarkers", []))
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
    if (sys.argv[1] if len(sys.argv) > 1 else "") in ("bash", "read", "edit"):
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
    crashed hook's call through), a warning only for Notification. An answer already printed
    stands (a second JSON object would spoil the first)."""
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


def main(start=None):
    """start: when the deadline counts from (START, when this file was loaded)."""
    if IMPORT_ERROR:
        guard_unavailable()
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
    sys.exit(0)


def run(start):
    global MODE, DATA, CFG
    MODE = sys.argv[1] if len(sys.argv) > 1 else ""
    mode = MODE
    if mode in GUARDED:
        bash_rules.DEADLINE = start + bash_rules.GUARD_SECONDS
        start_watchdog(start)
    DATA, problem = load_input()
    data = DATA
    if problem:
        if mode in GUARDED:
            ask(f"{problem}; this call was not checked. Approve it manually.")
        add_warning(f"[dev-harness] {problem}; this call was not checked.")
    CFG = cfg = load_config(data.get("cwd"), data.get("session_id", ""))
    {"bash": guard_bash, "read": guard_read, "edit": guard_edit, "notify": notify}.get(
        mode, lambda d, c: None)(data, cfg)
    if mode in GUARDED and bash_rules.out_of_time():  # a check cut short may have let it pass
        ask(f"The guard ran out of time: its checks did not finish within "
            f"{bash_rules.GUARD_SECONDS:g} s (a slow git, disk or network folder, or a very "
            "large command), so this call was not checked in full. Approve it manually.")
    if mode in ("bash", "read", "edit", "notify"):  # allowed: only a config warning to show
        emit(pre_tool_use=mode != "notify")


if __name__ == "__main__":
    main()
