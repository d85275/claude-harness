"""Bash rules of the dev-harness guard: credential reads, push policy, protected-config writes,
always-ask commands and machine-wide device resets.

check() returns the decision for one command, or None to allow; guard.py prints it and exits.
The shell text is read by shell_scan.py, and the push and config-write pass is ShellCheck in
shell_check.py. The structural rule: the publish and redirect regexes read the full text, and
scanner knowledge only removes a hit inside a proven data heredoc body (see ShellCheck.run).
The credential, device-reset and always-ask rules drop such a hit the same way, from the same
spans (DataText). One narrow exception for the publish rule only (CH-37, search_text_only): a
command that is a single read-only search, whose every publish hit lies inside its inert
pattern argument, is not a publish. Two for the credential rule (CH-46, credential_words): the
inert pattern of such a search, and the destination of `cp <template> <dst>`, are not reads.
One for the gcloud always-ask pattern (CH-46, gcloud_filter_only): in a command that is one
inert gcloud command, a verb glued to `--filter=` is filter text.
"""
import fnmatch
import os
import posixpath
import re
import shlex
import subprocess
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:  # python3 -I omits it
    sys.path.insert(0, _HERE)
import harness_config  # noqa: E402
import shell_check  # noqa: E402
from shell_check import (DATA_TEXT_UNSAFE, DEFAULT_PROTECTED_CONFIGS,  # noqa: E402, F401
                         GIT_OPTIONS_WITH_VALUE, PUBLISH_COMMANDS, SHADOWED_OWNER, _OPTS,
                         ShellCheck, data_text_unsafe, outside_and_openings)
import shell_scan  # noqa: E402
from shell_scan import CheckTooLarge  # noqa: E402

DEFAULT_PROTECTED_PATHS = [
    "**/*.p8", "**/*.p12", "**/*.pem", "**/*.key", "**/*.jks", "**/*.keystore",
    "**/*service-account*.json", "**/.env", "**/.env.*",
    # SSH private keys (the .pub files do not match)
    "**/id_rsa", "**/id_dsa", "**/id_ecdsa", "**/id_ecdsa_sk", "**/id_ed25519", "**/id_ed25519_sk",
]
SHELL_PUNCTUATION = "(){};`"
PUSH_POLICIES = ("ask", "deny", "allow")
# Deploys and destructive cloud commands: always ask, whatever pushPolicy says (with askCommands).
ALWAYS_ASK_COMMANDS = [
    r"\bfirebase\s+(deploy|firestore:delete|functions:delete|functions:config:set|hosting:disable|use)\b",
    # gcloud and the verb on one line; the lookahead pins the first gcloud (linear time).
    r"(?m)^(?=([^\n]*?\bgcloud\b))\1[^\n]*\b(deploy|delete|set-iam-policy|update)\b",
    r"\bterraform\s+(apply|destroy)\b",
    r"\bkubectl\s+(apply|delete)\b",
]
# CH-46: the gcloud pattern above with one change: a verb glued right after `--filter=` is the
# filter's text (`gcloud compute instances list --filter=update`). Used in its place only when
# the whole command is one inert simple command whose first word is gcloud (gcloud_filter_only),
# so no other command on the line can take that text as its verb at run time
# (`... | cut -d= -f2 | xargs gcloud compute instances`).
GCLOUD_FILTER_PATTERN = (r"(?m)^(?=([^\n]*?\bgcloud\b))\1[^\n]*\b(?<!--filter=)"
                         r"(deploy|delete|set-iam-policy|update)\b")
# CH-56: egrep, fgrep, zgrep and ugrep read files as grep does. In Claude's shell `grep` runs an
# embedded ugrep (Claude Code tools-reference, Glob tool behavior), so `ugrep` can be typed too.
READ_VERBS = {
    "cat", "head", "tail", "less", "more", "bat", "cp", "mv", "scp", "rsync", "base64",
    "xxd", "od", "hexdump", "strings", "openssl", "keytool", "jq", "sed", "awk", "grep",
    "egrep", "fgrep", "zgrep", "ugrep",
    "rg", "python", "python3", "node", "ruby", "perl", "curl", "pbcopy", "tee", "zip", "tar",
}
# preset -> (reset patterns, pgrep pattern of the build that makes a reset unsafe)
MACHINE_WIDE_RESETS = {
    "apple-simulators": ([
        r"simctl\s+shutdown\s+all\b",
        r"simctl\s+(--set\s+\S+\s+)?(delete|erase)\s+all\b",
        r"\bkillall\s+(Simulator|xcodebuild)\b",
    ], "xcodebuild"),
    "android-emulators": ([
        r"adb\s+emu\s+kill\b",
        r"\bkillall\s+qemu-system\S*",
    ], "gradlew"),
}
# Files that switch a preset on by themselves: (suffixes, exact names).
PRESET_MARKERS = {
    "apple-simulators": ((".xcodeproj", ".xcworkspace"), ()),
    "android-emulators": ((), ("gradlew",)),
}
SKIP_DIRS = ("node_modules",)  # plus every dot folder: never listed one level down
CREDENTIAL_SECONDS = 4  # time for the credential pass, inside the overall deadline below
NOTICES = []  # warnings from the last check(); guard.py shows them as systemMessage
# CH-40: one overall deadline for a whole guard run, shared by every pass: the credential pass,
# both ShellChecks (their work budget), and every git and pgrep call. Claude Code allows a call
# whose hook times out (hooks.json: 10 s), so it stays well under that. guard.py sets DEADLINE (a
# time.monotonic() value) for Bash, Read and Edit and asks once it has passed; None (a direct
# call, as in most tests) leaves each step with only its own limit.
GUARD_SECONDS = 7
DEADLINE = None


def seconds_left(limit):
    """A step's own time limit, cut to what is left before DEADLINE (0 or less: none left)."""
    if DEADLINE is None:
        return limit
    return min(limit, DEADLINE - time.monotonic())


def out_of_time():
    """Has the overall deadline passed? A step cut short by it cannot vouch for the call."""
    return DEADLINE is not None and time.monotonic() >= DEADLINE


def step_timeout(deadline, floor=0.0):
    """Seconds a subprocess may run before its step's deadline (at least floor), never past
    DEADLINE. Raises subprocess.TimeoutExpired when no time is left."""
    left = max(deadline - time.monotonic(), floor)
    if DEADLINE is not None:
        left = min(left, DEADLINE - time.monotonic())
    if left <= 0:
        raise subprocess.TimeoutExpired("git", 0)
    return left


def within_deadline(shell):
    """A ShellCheck's work budget ends no later than DEADLINE."""
    if DEADLINE is not None:
        shell.deadline = min(shell.deadline, DEADLINE)
    return shell


def time_ask(cmd):
    return ("ask", f"The guard ran out of time: its checks did not finish within {GUARD_SECONDS} s "
            "(a slow git, disk or network folder, or a very large command), so this command was "
            f"not checked in full. Approve it manually. Command: {cmd[:200]}")


class DataText:
    """The command as the credential, device-reset and always-ask rules read it (CH-10, CH-33):
    a hit that lies entirely inside the body of a proven data heredoc (CH-03's spans from
    shell_scan.scan_shell, the same ones ShellCheck uses) is not a hit. When no body is proven
    data, the command cannot be scanned (NUL byte, over the size cap, any error), or a
    DATA_TEXT_UNSAFE check holds, nothing is exempt: search() reads the command as written and
    with backslash-newlines joined, and a hit in either counts."""

    def __init__(self, cmd):
        self.cmd, self.full, self.spans, self.outside = cmd, cmd, [], cmd
        if "\x00" in cmd or len(cmd) > shell_scan.LONGEST_COMMAND:
            return
        try:
            full, _, _, spans, _ = shell_scan.scan_shell(cmd)
        except Exception:
            return
        self.full = full  # backslash-newlines joined, as bash reads them
        if not spans:
            return
        outside, openings = outside_and_openings(full, spans)
        if data_text_unsafe(cmd, outside, openings):
            return
        self.spans, self.outside = spans, outside

    def inside(self, start, end):
        return any(a <= start and end <= b for a, b in self.spans)

    def search(self, pattern):
        """Does the pattern hit the command outside every data heredoc body? It reads the text
        with the bodies cut out, then the joined full text, where only a match lying entirely
        inside one body is dropped (a match that only starts or ends in a body counts)."""
        if re.search(pattern, self.outside):
            return True
        return any(not self.inside(m.start(), m.end()) for m in re.finditer(pattern, self.full))


def unglue(token):
    """The token without shell punctuation glued to it: what follows the last `$(`, minus leading
    and trailing ( ) { } ; and backticks (`.env)` -> `.env`, `x=$(cat` -> `cat`)."""
    return token.rsplit("$(", 1)[-1].strip(SHELL_PUNCTUATION)


def matches(path, globs, cwd, roots=()):
    """Does a path hit one of the globs (also used by the Read and Edit guards)? On a file system
    that ignores letter case (shell_check.CASE_INSENSITIVE, as the config-write matcher uses; on
    macOS, or when guard.py's folds_case probe says so) a path also hits in any letter case (CH-40: `.ENV` is `.env`
    there). The .example/.sample/
    .template exemption stays case-sensitive, so folding never lets more through."""
    if not path or os.path.basename(path).endswith((".example", ".sample", ".template")):
        return False
    path = os.path.expanduser(path)
    absolute = os.path.abspath(os.path.join(cwd or os.getcwd(), path))
    rel = os.path.relpath(absolute, cwd) if cwd else absolute
    candidates = {path, absolute, rel, os.path.basename(path)}
    for root in roots or ():
        candidates.add(os.path.relpath(absolute, root))
    fold = shell_check.CASE_INSENSITIVE
    for g in globs:
        variants = {g, g.replace("**/", "")}
        for c in candidates:
            for v in variants:
                if fnmatch.fnmatch(c, v) or fnmatch.fnmatch(c, "*/" + v):
                    return True
                if fold and (fnmatch.fnmatch(c.lower(), v.lower())
                             or fnmatch.fnmatch(c.lower(), "*/" + v.lower())):
                    return True
    return False


PROBE_ENTRIES = 200  # folder entries folds_case looks at for a name with a letter in it


def _swapped(name):
    """The name with every ASCII letter in the other case (other characters kept)."""
    return "".join(c.swapcase() if c.isascii() and c.isalpha() else c for c in name)


def folds_case(folder):
    """Does the file system of folder ignore letter case (CH-44)? True or False when a probe can
    tell, None when it cannot. The probe writes nothing: it takes an entry of folder whose name
    has an ASCII letter (else folder's own name, looked up in its parent), swaps the case of its
    letters, and asks whether the swapped name is the same file (same device and inode). guard.py
    probes once per call and folds when this says True or on macOS (never weaker than before)."""
    try:
        folder = os.path.abspath(folder)
        name = None
        with os.scandir(folder) as it:
            for i, entry in enumerate(it):
                if i >= PROBE_ENTRIES:
                    break
                if _swapped(entry.name) != entry.name:
                    name = entry.name
                    break
        if name is None:  # nothing in it to swap: look up the folder's own name in its parent
            folder, name = os.path.split(folder)
            if not name or _swapped(name) == name:
                return None
        original = os.lstat(os.path.join(folder, name))
        try:
            other = os.lstat(os.path.join(folder, _swapped(name)))
        except FileNotFoundError:
            os.lstat(os.path.join(folder, name))  # still there: the swapped name is not it
            return False
        return (other.st_dev, other.st_ino) == (original.st_dev, original.st_ino)
    except Exception:
        return None


def preset_active(name, cfg, roots, cwd=None):
    """Is a device preset on? Explicit "on" beats "off"; else auto-on when a root or one of its
    direct subfolders holds the preset's marker file. A listing that fails counts as on (and adds
    a notice). A cheap listing only: no deep walk."""
    if name in cfg.get("presets", []):
        return True
    if name in cfg.get("disabledPresets", []):
        return False
    suffixes, names = PRESET_MARKERS[name]

    def hit(entries):
        return any(e.endswith(suffixes) if suffixes else e in names for e in entries)

    def fail(path, err):
        NOTICES.append(f"[dev-harness] could not list {path} ({type(err).__name__}) to look for "
                       f"a mobile project; treating the {name} preset as ON")
        return True

    folders = list(dict.fromkeys(list(roots or ()) + harness_config.detection_roots(cwd)))
    if not folders:
        NOTICES.append("[dev-harness] could not find the project folder to look for a mobile "
                       f"project; treating the {name} preset as ON")
        return True
    for root in folders:
        try:
            with os.scandir(root) as it:
                entries = list(it)
        except OSError as e:
            return fail(root, e)
        if hit(e.name for e in entries):
            return True
        for e in entries:
            if e.name.startswith(".") or e.name in SKIP_DIRS or e.name.endswith(
                    (".xcodeproj", ".xcworkspace")):
                continue
            try:
                if not e.is_dir():
                    continue
                with os.scandir(e.path) as it:
                    if hit(x.name for x in it):
                        return True
            except OSError as err:
                return fail(e.path, err)
    return False


def other_build_running(pattern="xcodebuild"):
    """True or False; None when pgrep is missing, times out or fails (cannot tell)."""
    # Idle Gradle daemons live for hours, so only active builds/tests count.
    try:
        done = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True,
                              timeout=step_timeout(time.monotonic() + 5))
    except Exception:
        return None
    if done.returncode not in (0, 1):  # 1 = no match; anything else is an error
        return None
    return bool(done.stdout.strip())


def check(cmd, cfg, cwd, roots):
    """("block" | "ask", message) for the first rule a Bash command hits, or None. The rules run
    in this order: device resets, credential reads, the shell check (push policy, then protected
    configs), always-ask commands. A shell check that cannot decide asks."""
    del NOTICES[:]
    if not cmd:
        return None
    text = DataText(cmd)
    for preset, (patterns, busy) in MACHINE_WIDE_RESETS.items():
        if not any(text.search(p) for p in patterns):
            continue
        if not preset_active(preset, cfg, roots, cwd):
            continue
        running = other_build_running(busy)
        if running is None:
            return ("ask", "Machine-wide simulator/emulator reset: could not tell whether another "
                    "build or test is running (pgrep is missing, timed out or failed); approve "
                    f"manually. (Rule: preset {preset}.) Command: {cmd[:200]}"
                    + "".join(" " + n for n in NOTICES))
        if running:
            return ("block", "Machine-wide simulator/emulator reset blocked while another build or "
                    "test is running (it would kill another agent's devices). Shut down or delete "
                    "only the devices you created, by UDID/name. "
                    f"(Rule: preset {preset}; switch it off with disabledPresets in harness.json.)"
                    + "".join(" " + n for n in NOTICES))
    # The credential pass. Under the size cap it reads shell words (shlex); past it, plain whitespace
    # words (shlex is quadratic in one long word). Either way a hit blocks as always, and a
    # deadline (well under the 10 s hook timeout, which would allow) turns "ran out of time" into ask.
    # Paths are read outside data heredoc bodies only (CH-10); the read verb may be anywhere.
    deadline = time.monotonic() + seconds_left(CREDENTIAL_SECONDS)
    too_large = len(cmd) > shell_scan.LONGEST_COMMAND
    # CH-46: a search pattern (`grep '.env' README.md`) or the file `cp <x>.example` writes is not
    # read; credential_words leaves out exactly those words, and None means every word counts.
    kept = None if too_large else credential_words(cmd)
    try:
        if kept is not None:
            tokens = kept
        else:
            tokens = text.outside.split() if too_large else shlex.split(text.outside, posix=True)
    except ValueError:
        tokens = text.outside.split()
    # Each token is also read without glued shell punctuation (CH-11); the original stays too.
    tokens = list(dict.fromkeys(tokens + [unglue(t) for t in tokens]))
    words = {os.path.basename(t) for t in tokens}
    if text.spans:
        words |= {os.path.basename(t) for t in cmd.split()}
        words |= {os.path.basename(unglue(t)) for t in cmd.split()}
    protected = DEFAULT_PROTECTED_PATHS + cfg.get("protectedPaths", [])
    if words & READ_VERBS:
        for t in tokens:
            if t.startswith("-"):
                continue
            if time.monotonic() > deadline:
                too_large = True
                break
            if matches(t, protected, cwd, roots):
                return ("block", f"Command would read or copy a protected credential path ({t}). "
                        "Report paths only; never print or copy credential contents.")
    if too_large and out_of_time():
        return time_ask(cmd)
    if too_large:
        return ("ask", f"Command too large to check ({len(cmd)} characters); approve manually. The "
                "credential, push policy and protected-config checks did not finish within their "
                f"limits (size {shell_scan.LONGEST_COMMAND} characters, {CREDENTIAL_SECONDS} s). "
                f"Command: {cmd[:200]}")
    try:
        configs = cfg.get("protectedConfigs")
        shell = within_deadline(ShellCheck(dict(cfg, protectedConfigs=[
            *(configs if isinstance(configs, list) else []), HOOKS_FOLDER_GLOB]), cwd, roots))
        shell.run(cmd)
        expand_globs(shell)
        git_state = git_state_hits(shell)
        commit_dirs = commit_folders(shell)
    except CheckTooLarge:
        if out_of_time():
            return time_ask(cmd)
        return ("ask", "Command too large to check; approve manually. The push policy and "
                "protected-config checks did not finish within their work budget. "
                f"Command: {cmd[:200]}")
    except Exception as e:  # fail closed: a check that cannot decide asks
        return ("ask", f"Command could not be checked ({type(e).__name__}); approve manually. "
                f"Command: {cmd[:200]}")
    if shell.publish and not search_text_only(cmd, cfg, cwd, roots):
        policy = push_policy(cfg)
        if policy == "deny":
            return ("block", 'pushPolicy is "deny": git push and GitHub publishing (gh pr '
                    "create/merge, gh repo create/delete, gh release create, gh gist create) are "
                    "blocked. The owner pushes by hand; report what is ready instead. "
                    f"Command: {cmd[:200]}")
        if policy != "allow":
            return ("ask", f"Publishing command (pushPolicy \"{policy}\") needs the owner's "
                    f"explicit OK: {cmd[:200]}")
        if push_policy_files_changed(cwd):
            return ("ask", 'pushPolicy is "allow", but the push policy file changed in the '
                    "working tree (a harness.json is modified, untracked, deleted or ignored, or "
                    f"git could not tell). Approve this publish manually. Command: {cmd[:200]}")
    if shell.config_hit and "dev-harness/hooks" in shell.config_hit.replace("\\", "/").lower():
        return ("ask", HOOKS_FOLDER_MESSAGE.format(path=shell.config_hit)
                + f" Command: {cmd[:200]}")
    if shell.config_hit:
        return ("ask", "Command looks like it writes, moves, deletes or changes the mode of a "
                f"protected config: {shell.config_why or shell.config_hit}. Protected configs "
                "are lint/test thresholds, validators, or guardrails such as harness.json; fix "
                "the code instead of weakening the check, unless the owner approves. "
                f"Command: {cmd[:200]}")
    if git_state:
        ask = git_state_ask(git_state, cwd, cmd)
        if ask:
            return ask
    if commit_dirs:
        ask = commit_ask(commit_dirs, cfg, cmd, roots)
        if ask:
            return ask
    # Reached under "allow" too: a deploy or askCommand chained onto a push still asks. Text
    # inside a proven data heredoc body (a checklist that names a deploy) is not a hit (CH-33).
    always = list(ALWAYS_ASK_COMMANDS)
    if gcloud_filter_only(cmd):  # CH-46
        always[always.index(ALWAYS_ASK_COMMANDS[1])] = GCLOUD_FILTER_PATTERN
    for pattern in always + [re.escape(c) for c in cfg.get("askCommands", [])]:
        if text.search(pattern):
            return ("ask", "Outward-facing or destructive command needs the owner's explicit OK: "
                    f"{cmd[:200]}")
    if out_of_time():  # a step cut short by the deadline (a git call, a search) may have passed it
        return time_ask(cmd)
    return None


# --- globs written by rm, cp, mv, chmod ...: look in the folder (CH-31) ------------------------
GLOB_CAP = 200        # paths looked at for one glob (matches plus everything under them)
LISTING_CAP = 5000    # entries in one listed folder


def expand_globs(shell):
    """For each glob ShellCheck left to expand (shell.globs: it could match a protected config
    by name, and nothing else in the command changes files), list the folders and record a hit
    on shell unless the expansion is certain and reaches no protected config. Costs work-budget
    steps; raises CheckTooLarge like the rest of the shell check."""
    if shell.globs and shell.plain_cd and (os.environ.get("CDPATH") or any(
            "CDPATH" in full for full, _ in shell.texts)):
        for word, _, _, verb, part, pattern, _ in shell.globs:
            shell.hit_found(word, pattern, part, verb, reason=(
                f"not expanded: CDPATH is set, so `{shell.plain_cd}` may go elsewhere; "
                "write cd ./name"))
        return
    for word, bases, tree, verb, part, pattern, index in shell.globs:
        if shell.config_hit:
            return
        for base in bases:
            reason = folder_changed(shell, word, base, index)
            if reason:
                shell.hit_found(word, pattern, part, verb, reason="not expanded: " + reason)
                return
            path, matched, reason = glob_reaches(shell, word, base, tree)
            if path:
                shell.hit_found(word, matched, part, verb, path=shown_path(path, base))
            elif matched or reason:
                shell.hit_found(word, matched or pattern, part, verb,
                                reason=("" if matched else "not expanded: ") + reason)
            else:
                continue
            return


def folder_changed(shell, word, base, index):
    """Why another simple command in the line (not number index, the glob's own) may put files
    into, or rename files in, the folder the glob lists from base, or a parent of it; or why that
    folder is not known. None when no command can."""
    if not os.path.isdir(base):  # a cd that fails, or goes elsewhere (zsh cdablevars)
        return f"the folder {base} does not exist"
    fixed = []
    for part in [p for p in word.split("/") if p]:
        if any(c in part for c in "*?"):
            break
        fixed.append(part)
    folder = os.path.join("/" if word.startswith("/") else base, *fixed)
    fold = shell.matcher.fold
    forms = {fold(os.path.normpath(folder)), fold(os.path.realpath(folder))}
    for j, effect in enumerate(shell.effects):
        if j == index or not effect or effect[0] != "paths":
            continue
        _, who, paths = effect
        for path in paths:
            shell.tick()
            for p in {fold(os.path.normpath(path)), fold(os.path.realpath(path))}:
                for f in forms:
                    if p == f or p.startswith(f.rstrip("/") + "/") or f.startswith(
                            p.rstrip("/") + "/"):
                        return (f"another part of the command ({who}) may put files into "
                                f"{shown_path(path, base)}")
    return None


def shown_path(path, base):
    rel = os.path.relpath(path, base)
    return path if rel.startswith("..") else rel


def inside_project(shell, folder):
    """Is the real path of folder the working directory, a project root, or inside one?"""
    real = shell.matcher.fold(os.path.realpath(folder))
    for top in [shell.cwd] + list(shell.roots):
        top = shell.matcher.fold(os.path.realpath(top)).rstrip("/") + "/"
        if real + "/" == top or real.startswith(top):
            return True
    return False


def list_folder(shell, folder):
    """Names in folder; none when it does not exist (the shell matches nothing there either).
    Raises OSError when it cannot be read, or ValueError past LISTING_CAP."""
    names = []
    try:
        it = os.scandir(folder)
    except (FileNotFoundError, NotADirectoryError):
        return names
    with it:
        for entry in it:
            names.append(entry.name)
            if len(names) > LISTING_CAP:
                raise ValueError(f"more than {LISTING_CAP} entries")
    shell.tick(1 + len(names))
    return names


def glob_reaches(shell, word, base, tree):
    """Expand a glob from base the way the shell would, as a superset (dot files, `.` and `..`,
    any letter case), and look at every path it reaches, down through matched folders.
    Returns (path, pattern, None) when a path hits a protected config; (None, pattern, reason)
    when a listed folder is itself on the way to one (`.claude/*`); (None, None, reason) when
    the expansion is not certain; (None, None, None) when nothing is reached."""
    paths = ["/" if word.startswith("/") else base]
    for part in [p for p in word.split("/") if p]:
        if not any(c in part for c in "*?"):
            paths = [os.path.join(p, part) for p in paths]
            continue
        rx = re.compile(fnmatch.translate(part), re.IGNORECASE)
        found = []
        for folder in paths:
            shown = shown_path(folder, base)
            if not inside_project(shell, folder):
                return None, None, f"{shown} is outside the working directory and project roots"
            for form in (os.path.normpath(folder), os.path.realpath(folder)):
                pattern = shell.matcher.hit(form)
                if pattern:
                    return None, pattern, f"the folder {shown} can hold {pattern}"
            try:
                names = list_folder(shell, folder)
            except (OSError, ValueError) as e:
                return None, None, f"could not list {shown} ({type(e).__name__})"
            extra = [".", ".."] if part.startswith(".") else []
            found += [os.path.join(folder, n) for n in names + extra if rx.match(n)]
            if len(found) > GLOB_CAP:
                return None, None, f"the glob matches more than {GLOB_CAP} paths"
        paths = found
    todo, looked = [(p, True) for p in paths], 0
    while todo:
        path, top = todo.pop()
        looked += 1
        shell.tick()
        if looked > GLOB_CAP:
            return None, None, f"more than {GLOB_CAP} paths to look at"
        name, shown = os.path.basename(path), shown_path(path, base)
        if any(c in name for c in "*?[]"):
            return None, None, f"the file name {shown} has glob characters"
        if top and "/" not in word and name.startswith("-"):
            return None, None, f"the file name {name} would be read as an option"
        if not inside_project(shell, os.path.dirname(path)):
            return None, None, f"{shown} is outside the working directory and project roots"
        for form in (os.path.normpath(path), os.path.realpath(path)):
            pattern = shell.matcher.hit(form, tree)
            if pattern:
                return path, pattern, None
        if name in (".", ".."):  # a whole folder (`out/.*`): not looked through
            return None, None, f"the glob matches {shown}"
        if os.path.islink(path):
            if os.path.isdir(path):
                return None, None, f"{shown} is a link to a folder"
            continue
        try:
            hard_links = os.lstat(path).st_nlink > 1 and not os.path.isdir(path)
        except FileNotFoundError:  # a literal name after the glob, not there
            continue
        except OSError as e:
            return None, None, f"could not read {shown} ({type(e).__name__})"
        if hard_links:  # chmod, touch or cp through it changes every name of the file
            return None, None, f"{shown} has other hard links"
        if os.path.isdir(path):
            try:
                names = list_folder(shell, path)
            except (OSError, ValueError) as e:
                return None, None, f"could not list {shown} ({type(e).__name__})"
            todo += [(os.path.join(path, n), False) for n in names]
    return None, None, None


def push_policy(cfg):
    """The configured pushPolicy; anything unexpected counts as "ask" (fail closed)."""
    policy = cfg.get("pushPolicy", "ask")
    return policy if policy in PUSH_POLICIES else "ask"


# --- CH-37: a publish named only in a search pattern -------------------------------------------
# `grep -n "git push origin main" notes.md` searches for text; it does not push. The publish rule
# (and only it) skips a command when all of this holds, and decides as before otherwise:
# - the whole command is one simple command of inert words (INERT_PIECE: plain characters, '...',
#   or "..." with no $, backtick, ! or escaping backslash) with spaces or tabs between them, and
#   nothing else: no operator, redirect, newline, variable, glob, ~, braces or NAME= prefix;
# - shell_scan reads it the same way (the same words, no heredoc, nothing dropped), and no
#   DATA_TEXT_UNSAFE check holds for it (no #, ${, alias, hash, exec redirect...);
# - its first word is a searcher, spelled exactly so (`grep`, `egrep`, `fgrep`, `rg`, `git grep`,
#   `git log`), and every other word is an option on that searcher's list, its value, or a
#   positional argument, so the pattern words are placed exactly: the -e/--regexp (git log:
#   --grep) values, else the first positional argument;
# - at least one publish regex hit, every hit lies wholly inside one pattern word, and ShellCheck
#   finds no publish in the command with each pattern word replaced by `x`.
# Any error on the way counts as "not only search text".
INERT_PIECE = re.compile(
    r"[A-Za-z0-9_./:@%+,=-]+"  # plain characters
    r"|'[^']*'"  # single quotes: every character is literal
    # double quotes with no expansion; a backslash only before a character it does not escape
    # (bash and zsh keep `\|` as two characters), never before $ ` " \ ! or a newline
    r"|\"(?:[^\"$`!\\\n\r]|\\[^\"$`!\\\n\r])*\"")
GREP_GRAMMAR = {
    "flags": "cEFGHhiIlLnoqrRsvwx", "numbers": "ABCm", "values": "", "pattern_short": "e",
    "pattern_long": {"--regexp"}, "clusters": True, "digits": False, "positional_pattern": True,
    "long_flags": {"--line-number", "--ignore-case", "--recursive", "--dereference-recursive",
                   "--count", "--files-with-matches", "--files-without-match", "--fixed-strings",
                   "--extended-regexp", "--basic-regexp", "--word-regexp", "--line-regexp",
                   "--invert-match", "--with-filename", "--no-filename", "--only-matching",
                   "--quiet", "--silent", "--no-messages"},
    "long_glued": {"--include", "--exclude", "--exclude-dir", "--color", "--colour",
                   "--max-count", "--context", "--after-context", "--before-context"},
}
RG_GRAMMAR = {  # no --pre, --pre-glob, -z/--search-zip, -f, -r or other value options
    "flags": "cFHIilLnNoqsSuvwxa", "numbers": "ABCm", "values": "gtT", "pattern_short": "e",
    "pattern_long": {"--regexp"}, "clusters": True, "digits": False, "positional_pattern": True,
    "long_flags": {"--line-number", "--no-line-number", "--ignore-case", "--smart-case",
                   "--case-sensitive", "--word-regexp", "--line-regexp", "--fixed-strings",
                   "--files-with-matches", "--files-without-match", "--count", "--invert-match",
                   "--only-matching", "--with-filename", "--no-filename", "--no-heading",
                   "--heading", "--hidden", "--no-ignore", "--follow", "--text", "--quiet",
                   "--vimgrep"},
    "long_glued": {"--glob", "--iglob", "--type", "--type-not", "--color", "--max-count",
                   "--context", "--after-context", "--before-context", "--max-depth"},
}
GIT_GREP_GRAMMAR = {  # no -O/--open-files-in-pager, -f, --and/--or/--not
    "flags": "acEFGhHiIlLnoPvwz", "numbers": "ABCm", "values": "", "pattern_short": "e",
    "pattern_long": set(), "clusters": True, "digits": False, "positional_pattern": True,
    "long_flags": {"--cached", "--untracked", "--no-index", "--line-number", "--ignore-case",
                   "--count", "--files-with-matches", "--name-only", "--files-without-match",
                   "--word-regexp", "--extended-regexp", "--fixed-strings", "--basic-regexp",
                   "--perl-regexp", "--invert-match", "--full-name", "--heading", "--break",
                   "--null", "--only-matching", "--column", "--text"},
    "long_glued": {"--max-count", "--context", "--after-context", "--before-context", "--color"},
}
GIT_LOG_GRAMMAR = {  # only --grep values are patterns; one option per word
    "flags": "iEFPp", "numbers": "n", "values": "", "pattern_short": "",
    "pattern_long": {"--grep"}, "clusters": False, "digits": True, "positional_pattern": False,
    "long_flags": {"--oneline", "--all", "--regexp-ignore-case", "--extended-regexp",
                   "--fixed-strings", "--perl-regexp", "--all-match", "--invert-grep",
                   "--no-merges", "--merges", "--reverse", "--stat", "--name-only",
                   "--name-status", "--patch", "--first-parent", "--decorate", "--no-decorate",
                   "--graph", "--abbrev-commit", "--no-color"},
    "long_glued": {"--max-count", "--format", "--pretty", "--since", "--until", "--date"},
}
SEARCHERS = {"grep": GREP_GRAMMAR, "egrep": GREP_GRAMMAR, "fgrep": GREP_GRAMMAR, "rg": RG_GRAMMAR}
GIT_SEARCHERS = {"grep": GIT_GREP_GRAMMAR, "log": GIT_LOG_GRAMMAR}
NUMBER = re.compile(r"[0-9]+")


def inert_words(cmd):
    """[(value, start, end)] for a command made only of inert words (INERT_PIECE pieces joined
    into words, spaces or tabs between words), or None."""
    words, i, n = [], 0, len(cmd)
    while i < n:
        if cmd[i] in " \t":
            i += 1
            continue
        start, value = i, []
        while i < n and cmd[i] not in " \t":
            m = INERT_PIECE.match(cmd, i)
            if not m:
                return None
            piece = m.group()
            value.append(piece[1:-1] if piece[0] in "'\"" else piece)
            i = m.end()
        if cmd[start] == "=":  # zsh expands a word starting with =name to a path
            return None
        words.append(("".join(value), start, i))
    return words or None


def search_patterns(args, grammar):
    """Indices in args (the words after the searcher) of the pattern words, or None when a word
    is not on the grammar's lists, an option lacks its value, or there is no pattern."""
    parsed = parse_search(args, grammar)
    return parsed[0] if parsed else None


def parse_search(args, grammar):
    """(pattern indices, positional indices) in args, the words after the searcher; or None as
    in search_patterns. The positional pattern, when there is one, is in both lists."""
    g = grammar
    patterns, positional, i, only_positional = [], [], 0, False
    while i < len(args):
        w = args[i]
        if only_positional or w == "-" or not w.startswith("-"):
            positional.append(i)
        elif w == "--":
            only_positional = True
        elif w.startswith("--"):
            name, eq, _ = w.partition("=")
            if name in g["pattern_long"]:
                if not eq:
                    i += 1
                    if i >= len(args):
                        return None
                patterns.append(i)
            elif not ((eq and name in g["long_glued"]) or (not eq and name in g["long_flags"])):
                return None
        elif g["digits"] and re.fullmatch(r"-[0-9]+", w):
            pass
        else:
            letters = w[1:]
            if not g["clusters"] and len(letters) > 1 and letters[0] in g["flags"]:
                return None
            for k, c in enumerate(letters):
                if c in g["flags"] and (g["clusters"] or len(letters) == 1):
                    continue
                if c not in g["numbers"] + g["values"] + g["pattern_short"]:
                    return None
                value = letters[k + 1:]
                if not value:  # the value is the next word
                    i += 1
                    if i >= len(args):
                        return None
                    value = args[i]
                if c in g["numbers"] and not NUMBER.fullmatch(value):
                    return None
                if c in g["pattern_short"]:
                    patterns.append(i)
                break
        i += 1
    if not patterns and g["positional_pattern"] and positional:
        patterns.append(positional[0])
    return (patterns, positional) if patterns else None


def search_text_only(cmd, cfg, cwd, roots):
    """Is every publish hit in cmd text inside the inert pattern of a read-only search (see the
    CH-37 notes above)? False whenever it cannot tell, so the publish rule decides as before."""
    try:
        return _search_text_only(cmd, cfg, cwd, roots)
    except Exception:
        return False


def inert_command(cmd):
    """The words of cmd ([(value, start, end)]) when it is one simple command of inert words that
    shell_scan reads the same way (no heredoc, nothing joined or dropped) and no DATA_TEXT_UNSAFE
    check holds; else None. The shared first step of CH-37 and CH-46."""
    if "\x00" in cmd or len(cmd) > shell_scan.LONGEST_COMMAND or data_text_unsafe(cmd, cmd, []):
        return None
    words = inert_words(cmd)
    if not words or shell_scan.shell_words(cmd) != [w for w, _, _ in words]:
        return None
    full, main, heredocs, spans, _ = shell_scan.scan_shell(cmd)
    if full != cmd or main != cmd or heredocs or spans:
        return None
    return words


def _search_text_only(cmd, cfg, cwd, roots):
    words = inert_command(cmd)
    if not words:
        return False
    raw = [cmd[a:b] for _, a, b in words]  # command names must be plain, unquoted words
    if raw[0] in SEARCHERS:
        grammar, first = SEARCHERS[raw[0]], 1
    elif raw[0] == "git" and len(raw) > 1 and raw[1] in GIT_SEARCHERS:
        grammar, first = GIT_SEARCHERS[raw[1]], 2
    else:
        return False
    found = search_patterns([w for w, _, _ in words[first:]], grammar)
    if not found:
        return False
    places = sorted({words[first + k][1:] for k in found})
    hits = [m.span() for p in PUBLISH_COMMANDS for m in re.finditer(p, cmd, re.IGNORECASE)]
    if not hits or not all(any(a <= s and e <= b for a, b in places) for s, e in hits):
        return False
    rest = cmd
    for a, b in reversed(places):
        rest = rest[:a] + "x" + rest[b:]
    check = within_deadline(ShellCheck(dict(cfg, protectedConfigs=[]), cwd, roots))
    check.run(rest)
    return not check.publish


# --- CH-46: a credential path named by a word the command does not read ------------------------
TEMPLATE_SUFFIXES = (".example", ".sample", ".template")  # matches() never protects these
# Searchers whose pattern words are left out: each is a read verb (READ_VERBS). CH-56 made egrep
# and fgrep read verbs; they are grep -E and grep -F and parse their arguments as grep does, so
# they get grep's list. zgrep and ugrep are read verbs but are not narrowed: their options differ
# (zgrep is a gzip script on Linux, ugrep has its own long list), so every word counts.
CREDENTIAL_SEARCHERS = {"grep": GREP_GRAMMAR, "egrep": GREP_GRAMMAR, "fgrep": GREP_GRAMMAR,
                        "rg": RG_GRAMMAR}


def gcloud_filter_only(cmd):
    """CH-46: is cmd one inert simple command (inert_command) whose first word is `gcloud`,
    written so? Only then may GCLOUD_FILTER_PATTERN stand in for the gcloud pattern. Any error:
    False."""
    try:
        words = inert_command(cmd)
        return bool(words) and cmd[words[0][1]:words[0][2]] == "gcloud"
    except Exception:
        return False


def credential_words(cmd):
    """The words of cmd the credential rule reads, when cmd has one of two exact shapes in which
    a word that names a credential path is not read; None otherwise (every word counts, as
    before). Both shapes need an inert command (inert_command: one simple command, no operator,
    expansion, glob, redirect or heredoc):
    - a search: `grep`, `egrep`, `fgrep` or `rg` (CREDENTIAL_SEARCHERS) as the plain first word,
      every other
      word on that searcher's CH-37 list. The pattern words (the -e/--regexp values, else the first
      positional) are left out; every pattern word must come before the first file operand, so
      a grep that does not reorder its arguments (POSIXLY_CORRECT) cannot read one as a file.
      File operands and option values stay in (`grep '.env' .env`, `rg -g .env x` still block),
      and `-f` or any option not on the list leaves nothing out;
    - `cp <src> <dst>`, exactly these three words, <src> a template (its name ends `.example`,
      `.sample` or `.template`, which matches() never treats as a credential) and neither word
      starting with `-`: <dst> is written, not read, and is left out.
    Any error: None."""
    try:
        return _credential_words(cmd)
    except Exception:
        return None


def _credential_words(cmd):
    words = inert_command(cmd)
    if not words:
        return None
    values = [w for w, _, _ in words]
    first = cmd[words[0][1]:words[0][2]]  # the command name as written: plain, unquoted
    if first == "cp" and len(values) == 3:
        src, dst = values[1], values[2]
        if (src.startswith("-") or dst.startswith("-")
                or not os.path.basename(src).endswith(TEMPLATE_SUFFIXES)):
            return None
        return values[:2]
    if first not in CREDENTIAL_SEARCHERS:
        return None
    parsed = parse_search(values[1:], CREDENTIAL_SEARCHERS[first])
    if not parsed:
        return None
    patterns, positional = parsed
    files = [k for k in positional if k not in patterns]
    if files and max(patterns) > min(files):
        return None
    left_out = {k + 1 for k in patterns}  # indices in values (the searcher is word 0)
    return [v for k, v in enumerate(values) if k not in left_out]


def push_policy_files_changed(cwd):
    """True unless git confirms that no harness.json in the repository (and none of the loaded
    ones) differs from HEAD: modified, staged, deleted, untracked or ignored all count, and so
    does an index entry marked assume-unchanged or skip-worktree (which hides a change from
    status). A git error counts as changed, so "allow" only skips the prompt with committed
    config files."""
    deadline = time.monotonic() + 3
    try:
        paths, _ = harness_config.locate(cwd)
        git = ["git", "--no-optional-locks", "-C", os.path.realpath(cwd or os.getcwd())]
        specs = ["--", ":(top,glob)**/.claude/harness.json", *(os.path.realpath(p) for p in paths)]
        status = subprocess.run(git + ["status", "--porcelain", "--ignored",
                                       "--untracked-files=all"] + specs,
                                capture_output=True, text=True, timeout=step_timeout(deadline))
        if status.returncode != 0 or status.stdout.strip():
            return True
        listed = subprocess.run(git + ["ls-files", "-v"] + specs, capture_output=True, text=True,
                                timeout=step_timeout(deadline, 0.1))
    except Exception:
        return True
    if listed.returncode != 0:
        return True
    return any(line[:1].islower() or line.startswith("S ") for line in listed.stdout.splitlines())


# --- git state: `git stash` with several worktrees, and `core.hooksPath` ---------------------
# Regexes read the full text (the structural rule); a hit inside a data heredoc body is dropped.
STASH_REGEX = re.compile(r"\bgit\b" + _OPTS + r"\s+stash\b(?!\s+(?:list|show)\b)", re.IGNORECASE)
GIT_CONFIG_REGEX = re.compile(r"\bgit\b" + _OPTS + r"\s+config\b([^\n;&|]{0,500})", re.IGNORECASE)
GIT_HOOKS_OPTION_REGEX = re.compile(
    r"\bgit\b[^\n;&|]{0,300}?\s(?:-c\s*|--config-env[=\s])['\"]?core\.hookspath\b", re.IGNORECASE)
CONFIG_VALUE_OPTIONS = {"-f", "--file", "--blob", "--type", "-t", "--default"}
CONFIG_READ_OPTIONS = {"--get", "--get-all", "--get-regexp", "--get-urlmatch", "-l", "--list"}
CONFIG_CHANGE_OPTIONS = {"--unset", "--unset-all", "--replace-all", "--add"}
WORKTREE_SECONDS = 2
# CH-22: the board's git hooks. install-hooks / uninstall-hooks change core.hooksPath in their own
# git call, which the rules above cannot see; --check only reads. HOOKS_FOLDER_GLOB is the folder
# they write (<git-common-dir>/dev-harness/hooks), matched by path shape so no git runs.
GLUED = "'\"`(){};"  # quotes and shell punctuation glued to a word: `x`, $(x), {x}, "x"
BOARD_COMMAND = "dev-harness-board"
BOARD_HOOK_VERBS = {"install-hooks", "uninstall-hooks"}
BOARD_HOOKS_REGEX = re.compile(r"\bdev-harness-board\b([^\n;&|]{0,500})", re.IGNORECASE)
HOOKS_FOLDER_GLOB = "**/dev-harness/hooks/**"
HOOKS_FOLDER_MESSAGE = ("{path} is in the board's git hooks folder (<git dir>/dev-harness/hooks): "
                        "git runs these scripts on every commit, checkout and push, so changing "
                        "them needs the owner's OK.")


def board_hooks_change(args):
    """Do the words after dev-harness-board name install-hooks or uninstall-hooks without
    --check? Only an exact `--check` makes them a read."""
    args = [w.strip(GLUED) for w in args]
    return any(w in BOARD_HOOK_VERBS for w in args) and "--check" not in args


def hooks_path_write(args):
    """Do the words after `git config` set or unset core.hooksPath? A read (`--get`, `--list`,
    the key alone) is not a write. Git keys ignore case."""
    positional, flags, i = [], set(), 0
    while i < len(args):
        w = args[i]
        if w.startswith("-") and w != "-":
            flags.add(w)
            i += 2 if w in CONFIG_VALUE_OPTIONS else 1
        else:
            positional.append(w)
            i += 1
    keys = [k for k, w in enumerate(positional) if w.lower() == "core.hookspath"]
    if not keys or flags & CONFIG_READ_OPTIONS:
        return False
    if flags & CONFIG_CHANGE_OPTIONS or "unset" in (w.lower() for w in positional[:keys[0]]):
        return True
    return len(positional) > keys[0] + 1  # key and value; the key alone reads


def git_calls(seg):
    """(global options as (option, value), words from the subcommand on) for each `git` in a
    simple command."""
    for i, w in enumerate(seg):
        if os.path.basename(w).lower() != "git":
            continue
        opts, j = [], i + 1
        while j < len(seg) and seg[j].startswith("-"):
            if seg[j] in GIT_OPTIONS_WITH_VALUE:
                opts.append((seg[j], seg[j + 1] if j + 1 < len(seg) else ""))
                j += 2
            else:
                opts.append((seg[j], ""))
                j += 1
        yield opts, seg[j:]


def hooks_option(opts):
    for opt, value in opts:
        if opt == "-c" or opt == "--config-env":
            key = value
        elif opt.startswith("--config-env="):
            key = opt.split("=", 1)[1]
        else:
            continue
        if key.split("=", 1)[0].lower() == "core.hookspath":
            return True
    return False


def git_state_hits(shell):
    """What a checked command does to shared git state, from the words and text ShellCheck
    already read: {"stash_dirs": folders to count worktrees in or None, "hooks_path": bool}, or
    None. Costs work-budget steps; raises CheckTooLarge like the rest of the shell check."""
    stash_dirs, stash, hooks, board = [], False, False, False
    for seg, extra in shell.segments:
        shell.tick()
        for i, w in enumerate(seg):
            if (os.path.basename(unglue(w).strip(GLUED)).lower() == BOARD_COMMAND
                    and board_hooks_change(seg[i + 1:])):
                board = True
        for opts, rest in git_calls(seg):
            sub = rest[0].lower() if rest else ""
            if hooks_option(opts):
                hooks = True
            if sub == "config" and hooks_path_write(rest[1:]):
                hooks = True
            if sub == "stash" and (len(rest) < 2 or rest[1].lower() not in ("list", "show")):
                stash = True
                stash_dirs += extra or [shell.cwd]
    unsafe = shell.texts_unsafe()
    for full, spans in shell.texts:
        if unsafe:
            spans = []  # scanner and bash may disagree about the bodies: no hit is text

        def counts(m):
            return not any(a <= m.start() and m.end() <= b for a, b in spans)
        for m in STASH_REGEX.finditer(full):
            shell.tick()
            if counts(m) and not stash:
                stash = True
        for m in GIT_HOOKS_OPTION_REGEX.finditer(full):
            shell.tick()
            hooks = hooks or counts(m)
        for m in GIT_CONFIG_REGEX.finditer(full):
            shell.tick()
            words = [w.strip(GLUED) for w in m.group(1).split()]
            hooks = hooks or (counts(m) and hooks_path_write(words))
        for m in BOARD_HOOKS_REGEX.finditer(full):
            shell.tick()
            board = board or (counts(m) and board_hooks_change(m.group(1).split()))
    if not stash and not hooks and not board:
        return None
    return {"stash": stash, "stash_dirs": stash_dirs, "hooks_path": hooks, "board_hooks": board}


def worktree_count(folder):
    """Number of worktrees of the repository at folder, or None when git cannot say."""
    try:
        out = subprocess.run(["git", "--no-optional-locks", "-C", folder, "worktree", "list",
                              "--porcelain"], capture_output=True, text=True,
                             timeout=step_timeout(time.monotonic() + WORKTREE_SECONDS))
    except Exception:
        return None
    if out.returncode != 0:
        return None
    blocks = out.stdout.strip().split("\n\n")
    return sum(1 for b in blocks if b.startswith("worktree ") and "\nbare" not in "\n" + b)


def git_state_ask(hits, cwd, cmd):
    if hits["board_hooks"]:
        return ("ask", "dev-harness-board install-hooks / uninstall-hooks set or unset "
                "core.hooksPath for this repository, so git then runs (or stops running) "
                f"scripts on every commit, checkout and push. Needs the owner's OK. Command: {cmd[:200]}")
    if hits["hooks_path"]:
        return ("ask", "Command sets or unsets core.hooksPath, which replaces .git/hooks and "
                "silently disables hooks such as Git LFS's pre-push. Needs the owner's OK. "
                f"Command: {cmd[:200]}")
    if hits["stash"]:
        base = os.path.abspath(cwd or os.getcwd())
        folders = list(dict.fromkeys(
            os.path.abspath(f) for f in hits["stash_dirs"])) or [base]
        if len(folders) > 4:
            folders = folders[:4] + [None]
        for folder in folders:
            count = worktree_count(folder) if folder else None
            if count is None:
                return ("ask", "git stash: could not count worktrees (the stash is shared by "
                        f"every worktree of a repo); approve manually. Command: {cmd[:200]}")
            if count > 1:
                return ("ask", f"git stash in a repo with {count} worktrees: the stash is shared "
                        "by all of them, so another agent could pop or drop it. Needs the "
                        f"owner's OK. Command: {cmd[:200]}")
    return None


# --- git commit: ask when it would add generated or ignored-looking files (CH-05) --------------
GENERATED_DIRS = {"node_modules", "build", "dist", ".gradle", "DerivedData", "__pycache__",
                  ".worktrees"}
GENERATED_SUFFIXES = (".pyc", ".class", ".o")
COMMIT_GIT_SECONDS = 3
COMMIT_FOLDER_LIMIT = 4
LISTED_PATHS = 10
NOT_CHECKED = "[dev-harness] could not check staged files"


def _notice(text):
    msg = f"{NOT_CHECKED}: {text}"
    if msg not in NOTICES:
        NOTICES.append(msg)


def commit_folders(shell):
    """Folders (`git -C` targets, else the working directory) of each `git commit` in the command,
    from the segments ShellCheck already read. A commit whose folder cannot be known (after a
    `cd`, or with --git-dir / --work-tree / GIT_DIR= / GIT_WORK_TREE=) is not checked and adds a
    notice instead."""
    folders, seen_cd = [], False
    for seg, extra in shell.segments:
        shell.tick()
        if seg and os.path.basename(seg[0]).lower() in ("cd", "pushd"):
            seen_cd = True
        for opts, rest in git_calls(seg):
            if not (rest and rest[0].lower() == "commit"):
                continue
            if any(o in ("--git-dir", "--work-tree") or o.startswith(("--git-dir=", "--work-tree="))
                   for o, _ in opts) or any(
                    w.split("=", 1)[0] in ("GIT_DIR", "GIT_WORK_TREE") for w in seg):
                _notice("commit with --git-dir, --work-tree or GIT_DIR: staged files not checked")
            elif seen_cd and not extra:
                _notice("commit after cd: staged files not checked")
            else:
                folders += extra or [shell.cwd]
    return list(dict.fromkeys(os.path.abspath(f) for f in folders))


def _git_bytes(folder, args, deadline, data=None):
    return subprocess.run(["git", "--no-optional-locks", "-C", folder, *args], input=data,
                          capture_output=True, timeout=step_timeout(deadline))


def _git_error(result):
    lines = result.stderr.decode("utf-8", "replace").strip().splitlines()
    return lines[0] if lines else f"git exited with {result.returncode}"


def generated_looking(path, boards):
    parts = path.split("/")
    return (path in boards or any(p in GENERATED_DIRS for p in parts[:-1])
            or parts[-1] in GENERATED_DIRS  # a submodule or file named like one
            or path.endswith(GENERATED_SUFFIXES))


def board_paths(board_path, root, project_roots):
    """The configured board output as repo-relative paths (a set): an absolute value as is, a
    relative one against each project root (the folder holding harness.json), else the repo."""
    if os.path.isabs(board_path):
        candidates = [os.path.realpath(board_path)]
    else:
        bases = [os.path.realpath(b) for b in project_roots or ()] or [root]
        candidates = [os.path.realpath(os.path.join(b, board_path)) for b in bases]
    found = set()
    for c in candidates:
        rel = os.path.relpath(c, root)
        if not rel.startswith(".."):
            found.add(rel.replace(os.sep, "/"))
    if not found and not os.path.isabs(board_path):  # a project root outside this repo
        found.add(posixpath.normpath(board_path.replace(os.sep, "/")))
    return found


def staged_generated(folder, board_path, project_roots, deadline, found):
    """Add to found the paths the commit in folder would add that look generated or are ignored.
    Hits from the path rules are kept in found even if a later git call raises."""
    top = _git_bytes(folder, ["rev-parse", "--show-toplevel"], deadline)
    if top.returncode != 0:
        raise RuntimeError(_git_error(top))
    root = os.path.realpath(top.stdout.decode("utf-8", "surrogateescape").strip())
    # --no-renames: a rename or copy into dist/ is an add (diff.renames could hide it).
    diff = _git_bytes(root, ["diff", "--cached", "--no-renames", "--name-only",
                             "--diff-filter=A", "-z"], deadline)
    if diff.returncode != 0:
        raise RuntimeError(_git_error(diff))
    added = [p for p in diff.stdout.split(b"\0") if p]
    boards = board_paths(board_path, root, project_roots) if board_path else set()
    names = [p.decode("utf-8", "surrogateescape") for p in added]
    rest = []
    for raw, n in zip(added, names):
        if generated_looking(n, boards):
            if n not in found:
                found.append(n)
        else:
            rest.append(raw)
    if rest:
        ignored = _git_bytes(root, ["check-ignore", "--no-index", "--stdin", "-z"], deadline,
                             b"\0".join(rest) + b"\0")
        if ignored.returncode not in (0, 1):
            raise RuntimeError(_git_error(ignored))
        flagged = {p.decode("utf-8", "surrogateescape") for p in ignored.stdout.split(b"\0") if p}
        found += [n for n in names if n in flagged and n not in found]


def no_repository(folder):
    """True only when git cannot find a repository for folder, so `git commit` there fails
    without adding anything: no GIT_DIR or GIT_WORK_TREE in the environment, and no `.git` and no
    `HEAD` (a bare repository or a git dir) in the folder or any parent. A folder that does not
    exist is doubt (a chain of `-C` values may resolve elsewhere). Any doubt: False."""
    if os.environ.get("GIT_DIR") or os.environ.get("GIT_WORK_TREE"):
        return False
    try:
        if not os.path.isdir(folder):
            return False
        d = os.path.realpath(folder)
        while True:
            if os.path.lexists(os.path.join(d, ".git")) or os.path.lexists(os.path.join(d, "HEAD")):
                return False
            parent = os.path.dirname(d)
            if parent == d:
                return True
            d = parent
    except Exception:
        return False


def commit_ask(folders, cfg, cmd, roots=()):
    """("ask", message) when a `git commit` would add generated or ignored-looking files, or when
    git cannot say (CH-40: a git error or timeout asks "could not check staged files"; before, it
    only added a notice). Hits found before a failure are listed, the failure is a notice then.
    Notices only, as before: a git error in a folder with no repository at all (no_repository:
    the commit fails there too), the forms that cannot be checked at all (a commit after `cd`,
    --git-dir, --work-tree, GIT_DIR; see commit_folders) and an empty boardPath. Commits in more
    than COMMIT_FOLDER_LIMIT folders ask without running git (CH-44; before, a notice)."""
    tickets = cfg.get("tickets")
    board = tickets.get("boardPath") if isinstance(tickets, dict) else None
    if not isinstance(board, str):
        board = harness_config.DEFAULTS["tickets"]["boardPath"]
    board = board.strip()
    if board in ("", "."):
        _notice("tickets.boardPath is empty or \".\", so the board output is not checked")
        board = ""
    if len(folders) > COMMIT_FOLDER_LIMIT:  # CH-44: was a notice for the folders not checked
        return ("ask", f"git commit in {len(folders)} folders: the guard checks staged files in "
                f"no more than {COMMIT_FOLDER_LIMIT}, so this command was not checked in full "
                f"(more than {COMMIT_FOLDER_LIMIT} folders); approve manually. "
                f"Command: {cmd[:200]}")
    deadline = time.monotonic() + COMMIT_GIT_SECONDS
    found = []
    failures = []
    for folder in folders:
        try:
            staged_generated(folder, board, roots, deadline, found)
        except subprocess.TimeoutExpired:
            failures.append(f"git took longer than {COMMIT_GIT_SECONDS} s")
        except Exception as e:
            if no_repository(folder):  # the commit fails there too: nothing it could add
                _notice(f"{str(e) or type(e).__name__} (not in a git repository)")
            else:
                failures.append(str(e) or type(e).__name__)
    failures = list(dict.fromkeys(failures))
    if not found and failures:
        if out_of_time():  # cut short by the overall deadline, not by git itself
            return time_ask(cmd)
        return ("ask", f"git commit: could not check staged files ({'; '.join(failures)}); "
                f"approve manually. Command: {cmd[:200]}")
    for failure in failures:
        _notice(failure)
    if not found:
        return None
    shown = ", ".join(found[:LISTED_PATHS])
    more = f" (and {len(found) - LISTED_PATHS} more)" if len(found) > LISTED_PATHS else ""
    return ("ask", f"git commit would add {len(found)} generated or ignored-looking file(s): "
            f"{shown}{more}. Build output, caches and force-added ignored files usually do not "
            f"belong in a commit; unstage them or get the owner's OK. Command: {cmd[:200]}")
