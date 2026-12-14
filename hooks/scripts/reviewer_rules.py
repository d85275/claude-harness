"""CH-52: the reviewer agents are read-only by the guard, not only by their instructions.

Claude Code runs plugin hooks inside subagents too; the hook input's `agent_type` names the agent
(`dev-harness:reviewer` for a plugin agent). For a Bash call from one of READ_ONLY_AGENTS, guard.py
runs check() after bash_rules.check() and keeps the stricter answer, so this only adds blocks and
asks. check() blocks git commands that change a repository and shell writes outside write_roots(),
and asks when it cannot tell, inside one shell_scan.Budget capped at the guard's deadline. Known
gaps (docs/guards.md): programs that write files themselves (test runners, interpreter code,
scripts), the repository's git config running a program during a read, links made earlier in the
same command.
"""
import os
import re

import bash_rules
import harness_config
import shell_scan
from shell_check import (BRACE_GROUP, GH_OPTIONS_WITH_VALUE, GIT_OPTIONS_WITH_VALUE, INTERPRETER,
                         SHELLS, outside_single_quotes)
from shell_check import GIT_READS as GLOB_RULE_GIT_READS

READ_ONLY_AGENTS = ("dev-harness:reviewer", "dev-harness:high-risk-reviewer",
                    "dev-harness:silent-failure-hunter", "dev-harness:plan-reviewer")
# git: the ticket's lists. Reads: the git reads of the glob rule (shell_check), cherry, and the
# other plain reads reviewers use.
GIT_WRITES = set("commit reset checkout restore switch rebase cherry-pick revert merge am apply "
                 "push fetch pull update-ref notes clean rm mv add".split())
GIT_READS = GLOB_RULE_GIT_READS | {"cherry", "range-diff", "for-each-ref", "show-ref", "name-rev"}
GIT_FLAGS = set("--no-pager -p --paginate -P --bare --no-replace-objects --no-optional-locks "
                "--literal-pathspecs --glob-pathspecs --noglob-pathspecs --icase-pathspecs "
                "--version --help -h -v --exec-path".split())
# branch / tag listings: (flags, options whose value is always the next word unless glued,
# options whose value is the next word unless it starts with -, options after which a name is a
# pattern). Anything else, or a name with none of the last, blocks.
LISTINGS = {
    "branch": (set("--list -l -a --all -r --remotes -v -vv --verbose --show-current".split()),
               {"--sort", "--format"}, {"--contains", "--merged", "--no-merged"},
               {"--list", "-l", "--contains", "--merged", "--no-merged"}),
    "tag": ({"--list", "-l", "-n"}, {"--sort"}, {"--contains"}, {"--list", "-l", "-n", "--contains"})}
CONFIG_VALUES = ("--file", "--blob", "--type", "--default", "--comment", "--value", "--url")
CONFIG_WRITES = ("--unset", "--unset-all", "--add", "--replace-all", "--rename-section",
                 "--remove-section", "--edit")  # and -e, and any shortened form
CONFIG_SUBCOMMAND_WRITES = {"set", "unset", "rename-section", "remove-section", "edit"}
# Writers whose paths are placed. all: every operand; dest: -t, else the last operand; move:
# every operand and -t; mode / owner: the operands after the mode or owner; link: like dest,
# and asks when inside (a link can send a later write elsewhere).
WRITERS = {**dict.fromkeys("rm rmdir unlink shred touch mkdir mkfifo truncate tee".split(), "all"),
           "chmod": "mode", "chown": "owner", "chgrp": "owner", "cp": "dest", "ditto": "dest",
           "install": "dest", "mv": "move", "ln": "link"}
VALUE_LETTERS = {"touch": "Adrt", "mkdir": "m", "mkfifo": "m", "truncate": "sr", "shred": "ns",
                 "cp": "tS", "mv": "tS", "ln": "tS", "install": "BfgmoMNSTtDhl"}
# A flag on one platform, a value on the other (GNU cp -S SUFFIX, macOS cp -S; GNU install -D,
# -T flags, BSD install -D DIR, -T TAGS): the operands are placed under both readings.
AMBIGUOUS = {"cp": "S", "mv": "S", "ln": "S", "install": "STD"}
LONG_VALUES = ("--target-directory", "--suffix", "--mode", "--date", "--reference", "--size",
               "--iterations", "--group", "--owner")
# Other writers: ask with one of these options (a letter: in a cluster of short options), or
# with a second operand (SECOND_OPERAND); ASK_WRITERS always ask.
OUTPUT_OPTIONS = {
    "sort": ("o", "T", "--output", "--temporary-directory", "--compress-program"),
    "base64": ("o", "--output"), "iconv": ("o", "--output"),
    "curl": ("o", "O", "D", "c", "J", "K", "--output", "--remote-name", "--remote-header-name",
             "--dump-header", "--cookie-jar", "--trace", "--trace-ascii", "--stderr", "--config",
             "--etag-save", "--hsts", "--alt-svc", "--libcurl", "--create-dirs")}
SECOND_OPERAND = {"uniq", "xxd"}
ASK_WRITERS = set("mktemp zip unzip rsync scp patch split csplit sponge wget xattr setfacl chattr "
                  "chflags mknod pax cpio plutil gzip gunzip bzip2 bunzip2 xz unxz lzma zstd "
                  "compress uncompress vi vim nvim view nano pico emacs ed ex".split())
HANDLED = {"dd", "sed", "tar", "find"}
ALIASES = {"gtar": "tar", "bsdtar": "tar"}  # and g-prefixed coreutils: canonical()
# Wrappers that run the rest of their words, and their short options that take a value.
WRAPPERS = {"time": "of", "env": "uPSC", "exec": "a", "nice": "n", "stdbuf": "ioe",
            "timeout": "sk", "xargs": "aEdILnPsJRS", "command": "", "builtin": "", "nohup": ""}
READERS = set("grep egrep fgrep rg cat head tail less ls wc echo printf test [ : true false pwd "
              "which type file stat du jq diff cmp comm cut tr nl column basename dirname "
              "realpath readlink date sleep seq od hexdump strings shasum md5 md5sum sha256sum "
              "tree for".split())
# A command the guard does not know asks when one of its words is exactly one of these.
SCAN_NAMES = set("rm rmdir unlink mv cp ln touch mkdir tee dd truncate chmod chown chgrp shred sed "
                 "perl ruby git eval source xargs sudo doas tar unzip rsync patch".split()) | SHELLS
SHELL_CONTROL = set("source . alias unalias trap fc hash enable case select coproc function sudo "
                    "doas su".split())
RESERVED = set("! { } then else do if elif while until fi done".split())
DECLARERS = {"export", "declare", "typeset", "readonly", "local"}
TAR_FLAGS = set("cxtruvzjJakmpOhqnSUBow")  # not bsdtar's -s (rewrites member paths), -P, -I ...
TAR_LONG = {"--extract": "x", "--create": "c", "--list": "t", "--file": "f", "--directory": "C",
            "--to-stdout": "O", "--verbose": "v", "--gzip": "z"}

OPERATORS = ("<<<", "&>>", ">>", ">|", ">&", "&>", "<<", "<>", "<&", "&&", "||", "|&", ";;",
             ">", "<", "|", "&", ";", "(", ")", "\n")  # longest first
SEPARATORS = {";", "&", "&&", "||", "|", "|&", "(", ")", "\n"}
OUTPUT_REDIRECTS = {">", ">>", ">|", "&>", "&>>", "<>", ">&"}
EXPANSIONS = (("$(", "a command substitution $(...)"), ("`", "a backtick substitution"),
              ("${", "a ${...} expansion"))  # expanded inside double quotes too
SYNTAX = (("<(", "a process substitution"), (">(", "a process substitution"),
          ("((", "arithmetic (( ))"), ("[[", "a [[ ]] test"))  # only outside quotes
FD_GLUED = re.compile(r"(?:^|[\s;&|()])(\d+)[<>]")
FD_SPACED = re.compile(r"(?:^|[\s;&|()])(\d+)[ \t]+[<>&]")
FD_QUOTED = re.compile(r"[\"'\\](\d+)|(\d+)[\"']")  # "5", '5', \5: an argument, never a descriptor
ASSIGNMENT = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(?:\[[^\]]*\])?\+?=")
RISKY_ENV = re.compile(r"PATH|BASH_ENV|ENV|IFS|CDPATH|SHELLOPTS|BASHOPTS|PROMPT_COMMAND"
                       r"|LD_\w*|DYLD_\w*")  # change which program runs
GIT_ENV = re.compile(r"GIT_\w*|PAGER|EDITOR|VISUAL|LESSOPEN|LESSCLOSE|HOME|XDG_CONFIG_HOME")
VARIABLE = re.compile(r"[$`]")
GLOB = re.compile(r"[*?\[]")
QUIET = re.compile(r"/dev/(?:null|stdout|stderr|tty|fd/\d+)")


class Answer(Exception):
    """A block: final."""


class Unclear(Exception):
    """The command, or one part of it, cannot be read well enough: ask."""


def stricter(first, second):
    """The stricter of two bash_rules-style results (None < ask < block); the first on a tie."""
    rank = {None: 0, "ask": 1, "block": 2}
    return second if rank[second and second[0]] > rank[first and first[0]] else first


def is_read_only_agent(agent):
    return isinstance(agent, str) and agent in READ_ONLY_AGENTS


def _below(path, folder):
    return path.startswith(folder.rstrip("/") + "/")


def var_name(word):
    m = ASSIGNMENT.match(word)
    return m.group(1) if m else word.split("=", 1)[0]


def plain(word):
    """No variable, glob, brace expansion or ~user: the guard can read it as written."""
    return not (VARIABLE.search(word) or GLOB.search(word) or BRACE_GROUP.search(word)
                or (word.startswith("~") and not (word == "~" or word.startswith("~/"))))


def canonical(name):
    """gtar, bsdtar -> tar; a g-prefixed coreutils name (gcp, grm, gsed ...) -> its name."""
    if name in ALIASES:
        return ALIASES[name]
    rest = name[1:]
    known = rest in WRITERS or rest in HANDLED or rest in OUTPUT_OPTIONS or rest in SECOND_OPERAND
    return rest if name.startswith("g") and known else name


def write_roots(data, cwd, project_roots=()):
    """[(forms, strict, shown)]: TMPDIR from the hook's own environment and the hook input's
    scratchpad_dir; only when no scratchpad_dir is usable, /tmp/claude-<uid> (strict: below it,
    not the folder itself). Left out: a path that is not absolute, is /, is HOME or holds it, or
    is the working directory or a project root, inside one or holding one."""
    guarded = set()
    for g in [cwd, *(project_roots or ()), *harness_config.detection_roots(cwd)]:
        if isinstance(g, str) and g:
            guarded |= {os.path.normpath(os.path.abspath(g)), os.path.realpath(g)}
    home = os.path.expanduser("~")
    homes = {os.path.normpath(home), os.path.realpath(home)} if os.path.isabs(home) else set()

    def usable(path):
        if not isinstance(path, str) or not os.path.isabs(path) or "\x00" in path:
            return None
        forms = {os.path.normpath(path), os.path.realpath(path)}
        if "/" in forms or any(f == g or _below(f, g) or _below(g, f) for f in forms
                               for g in guarded) or any(h == f or _below(h, f) for f in forms
                                                        for h in homes):
            return None
        return forms

    roots = [(usable(p), False, os.path.normpath(p))
             for p in (os.environ.get("TMPDIR"), data.get("scratchpad_dir")) if usable(p)]
    claude = f"/tmp/claude-{os.getuid() if hasattr(os, 'getuid') else 0}"
    if not usable(data.get("scratchpad_dir")) and usable(claude):
        roots.append((usable(claude), True, claude))
    return roots


def read_quotes(text):
    """(runs of operator characters outside quotes and escapes, or None when a quote is not
    closed; text with quoted and escaped characters blanked). shell_words returns a quoted ";"
    or an escaped \\; as a real operator, which could split `cp a ";" /repo/x` in two; the
    caller asks when the runs differ from shell_words' operators."""
    runs, cur, bare, i, quote = [], "", [], 0, None
    while i < len(text):
        c = text[i]
        if quote or c in "'\"\\" or c not in shell_scan.OPERATOR_CHARS:
            if cur:
                runs.append(cur)
                cur = ""
        if quote:
            if quote == '"' and c == "\\":
                i += 1
            quote = None if c == quote else quote
            c = " "
        elif c in "'\"":
            quote, c = c, " "
        elif c == "\\":
            i, c = i + 1, " "
        elif c in shell_scan.OPERATOR_CHARS:
            cur += c
        bare.append(c)
        i += 1
    return (None if quote else runs + [cur] if cur else runs), "".join(bare)


def split_commands(words, main):
    """[(words, output redirect files)] per simple command. Unlike shell_scan.segments, a
    redirect's word leaves the command's words (else in `cp a b > /dev/null` the destination
    would read as /dev/null) and a file descriptor (`2>`) is dropped: a digit word before a
    redirect counts as one only when the command writes it glued and never spaced (`rm 2 >x`
    removes a file named 2), and never quoted or escaped anywhere (`cp a "5">x` copies to 5).
    Linear. Unclear on an operator bash would not read so."""
    glued = {m.group(1) for m in FD_GLUED.finditer(main)}
    spaced = {m.group(1) for m in FD_SPACED.finditer(main)}
    spaced |= {m.group(1) or m.group(2) for m in FD_QUOTED.finditer(main)}
    segs, cur, targets, i = [], [], [], 0
    while i < len(words):
        w, i = words[i], i + 1
        if not shell_scan.is_operator(w):
            cur.append(w)
            continue
        ops, k = [], 0
        while k < len(w):
            op = next((o for o in OPERATORS if w.startswith(o, k)), None)
            if op is None or op == ";;":
                raise Unclear(f"the shell operator `{w.strip()}`")
            ops.append(op)
            k += len(op)
        for n, op in enumerate(ops):
            if op in SEPARATORS:
                segs.append((cur, targets))
                cur, targets = [], []
                continue
            if n == 0 and cur and cur[-1] in glued and cur[-1] not in spaced:
                cur.pop()
            if n != len(ops) - 1 or i >= len(words) or shell_scan.is_operator(words[i]):
                raise Unclear(f"a `{op}` redirect without a file after it")
            target, i = words[i], i + 1
            if op in OUTPUT_REDIRECTS and not (op == ">&" and (target.isdigit() or target == "-")):
                targets.append(target)
    return segs + [(cur, targets)]


def parse_options(args, values=""):
    """(operands, [(option, value)]) as getopt reads args: options anywhere (GNU order); a word
    like an option after the first operand is also an operand (BSD stops there; fail closed).
    values: short options with a value; LONG_VALUES (also shortened) take one too."""
    operands, options, i, only = [], [], 0, False
    while i < len(args):
        w, i = args[i], i + 1
        if only or w == "-" or not w.startswith("-"):
            operands.append(w)
            continue
        only = w == "--"
        if only:
            continue
        if operands:
            operands.append(w)
        name, eq, value = w.partition("=")
        if w.startswith("--"):
            full = next((n for n in LONG_VALUES if n.startswith(name) and len(name) > 3), None)
            if full and not eq:
                value, i = (args[i], i + 1) if i < len(args) else ("", i)
            options.append((full or name, value if full else None))
            continue
        for k, c in enumerate(w[1:]):
            if c in values:
                value = w[k + 2:]
                if not value:
                    value, i = (args[i], i + 1) if i < len(args) else ("", i)
                options.append(("-" + c, value))
                break
            options.append(("-" + c, None))
    return operands, options


def has_option(args, spec):
    """The first word that is one of spec's options: a letter in a cluster of short options, or a
    long option (also shortened)."""
    for a in args:
        if a == "--":
            return None
        name = a.split("=", 1)[0]
        if (a.startswith("--") and len(name) > 3 and any(o.startswith(name) for o in spec)) or (
                a.startswith("-") and not a.startswith("--") and any(c in spec for c in a[1:])):
            return a
    return None


class Checker(shell_scan.Budget):
    """One Bash command for a read-only agent, inside a work budget (CheckTooLarge). A block
    raises Answer; Unclear from text() asks for the whole command; a doubt about one part goes to
    first_ask while the rest is still read for a block."""

    def __init__(self, cwd, roots):
        super().__init__()
        bash_rules.within_deadline(self)
        self.cwd, self.roots = cwd, roots
        self.after_cd = False  # relative paths after a cd ask
        self.first_ask = None
        self.lenient = False  # reading a command that asks anyway: only git writes count

    def ask(self, reason):
        if self.first_ask is None and not self.lenient:
            self.first_ask = reason

    def git_block(self, what, why="changes a repository"):
        raise Answer(f"`git {what}` {why}. Reviewer agents are read-only: report what should "
                     "change instead of changing it.")

    def place(self, word, verb, base=None):
        """Block a write outside the write roots; ask when the path cannot be placed. base: the
        folder a relative path counts from (git -C), else the working directory."""
        if self.lenient:
            return
        self.tick()
        path, why = os.path.expanduser(word), None
        if not word or not plain(word.replace("*", "").replace("?", "")):
            why = "a variable, brace expansion, ~user or empty path"
        elif QUIET.fullmatch(path):
            return
        elif GLOB.search(path):
            parts = path.split("/")
            k = next(n for n, p in enumerate(parts) if GLOB.search(p))
            why = "a .. after a glob" if ".." in parts[k:] else None
            path = os.path.join("/".join(parts[:k]) or ("/" if path.startswith("/") else "."),
                                "glob-match")  # every match lies in that folder
        if why is None and not os.path.isabs(path):
            why = "a relative path after cd" if self.after_cd and base is None else None
            path = os.path.join(base or self.cwd, path)
        if why:
            return self.ask(f"{verb} writes {word}, and the guard cannot tell whether that is "
                            f"inside the scratchpad or TMPDIR ({why}; use an absolute path)")
        for f in (os.path.normpath(path), os.path.realpath(path)):
            if not any(_below(f, rf) or (not strict and f == rf)
                       for forms, strict, _ in self.roots for rf in forms):
                shown = ", ".join(s + ("/<...>" if st else "") for _, st, s in self.roots)
                raise Answer(f"{verb} writes {word}, which is outside the scratchpad and TMPDIR "
                             f"(allowed: {shown or 'none usable'}). Reviewer agents are "
                             "read-only: write probe output only there, and report what should "
                             "change instead of changing it.")

    def text(self, cmd, depth):
        if depth > 3:
            raise Unclear("shell text nested more than 3 deep")
        if "\x00" in cmd or len(cmd) > shell_scan.LONGEST_COMMAND:
            raise Unclear("a NUL byte or a command too large to read")
        self.tick(1 + len(cmd) // 200)
        _, main, docs, _, longest = shell_scan.scan_shell(cmd)
        if max([longest] + [len(w) for w in main.split()]) > shell_scan.LONGEST_WORD:
            raise Unclear("a word too long to read")
        runs, bare = read_quotes(main)
        single = outside_single_quotes(main)
        words = shell_scan.shell_words(main)
        self.tick(len(words))
        problem = ("a carriage return" if "\r" in cmd else
                   "a heredoc whose body runs as commands or code"
                   if any(not data for _, _, data in docs) else
                   next((what for mark, what in EXPANSIONS if mark in single), None)
                   or next((what for mark, what in SYNTAX if mark in bare), None)
                   or ("a quote that is not closed" if runs is None else None)
                   or ("a quoted or escaped shell operator such as \";\", \">\" or \\;"
                       if [w for w in words if shell_scan.is_operator(w)] != runs else None))
        if problem:  # still read once for git writes: `git commit -m "$(...)"` blocks
            before, self.lenient = self.lenient, True
            try:
                for seg, _ in split_commands(words, main):
                    try:
                        self.command(seg, [], depth)
                    except Unclear:
                        pass
            except Unclear:
                pass
            finally:
                self.lenient = before
            raise Unclear(problem)
        for seg, targets in split_commands(words, main):
            try:
                self.command(seg, targets, depth)
            except Unclear as e:
                self.ask(f"the guard cannot read part of this command ({e})")

    def command(self, seg, targets, depth, extra=False):
        """One simple command: its words, output redirect files, and whether more arguments come
        from stdin (xargs, find -exec)."""
        self.tick()
        for t in targets:
            self.place(t, f"The redirect `> {t}`")
        words, assigns, from_stdin = self.unwrap(list(seg))
        names = [var_name(a) for a in assigns]
        if any(RISKY_ENV.fullmatch(n) or (not words and GIT_ENV.fullmatch(n)) for n in names):
            self.ask(f"setting {', '.join(names)} changes which program runs or what it reads")
        if not words:
            return
        extra, head, args = extra or from_stdin, words[0], words[1:]
        if not plain(head):
            return self.ask(f"the command name `{head}` comes from a variable or expansion")
        name = canonical(os.path.basename(head).lower())
        if name == "git":
            return self.git(args, names, extra)
        if name.startswith("git-"):
            if name[4:] in GIT_WRITES:
                self.git_block(name[4:])
            return self.ask(f"`{head}` runs a git command the guard does not read")
        if name in SHELLS or name == "eval":
            try:
                return self.shell(head, args, depth)
            finally:
                if name == "eval":
                    self.ask("`eval` runs text the guard cannot read reliably")
        if self.lenient:
            return
        if name in ("cd", "pushd", "popd"):
            self.after_cd = True
        elif name in SHELL_CONTROL:
            self.ask(f"`{head}` runs or defines commands the guard cannot read")
        elif name in DECLARERS:
            if any(RISKY_ENV.fullmatch(var_name(a)) or GIT_ENV.fullmatch(var_name(a))
                   for a in args):
                self.ask(f"`{head}` changes which program later commands run or what they read")
        elif INTERPRETER.fullmatch(name):  # the code itself is not read (a known gap)
            if (name.startswith(("perl", "ruby")) and any(re.fullmatch(r"-[a-zA-Z]*i.*", a)
                                                          for a in args)) or (
                    "awk" in name and any("inplace" in a for a in args)):
                self.ask(f"`{head}` edits files in place")
        elif name in READERS:
            pass
        elif any(BRACE_GROUP.search(a) for a in args):
            self.ask(f"a brace expansion in the arguments of `{head}`")
        elif name == "gh":
            i = 0
            while i < len(args) and args[i].startswith("-"):
                i += 2 if args[i] in GH_OPTIONS_WITH_VALUE else 1
            if tuple(args[i:i + 2]) in (("pr", "checkout"), ("repo", "sync")):
                self.ask(f"`{head} {' '.join(args[i:i + 2])}` changes a local repository")
        elif extra and (name in WRITERS or name in HANDLED or name in OUTPUT_OPTIONS
                        or name in SECOND_OPERAND or name in ASK_WRITERS):
            self.ask(f"`{head}` gets more arguments from stdin (xargs, find -exec)")
        elif name in ASK_WRITERS or (name in SECOND_OPERAND and len(parse_options(args)[0]) > 1):
            self.ask(f"`{head}` writes files the guard does not place")
        elif name in OUTPUT_OPTIONS:
            found = has_option(args, OUTPUT_OPTIONS[name])
            if found:
                self.ask(f"`{head} {found}` writes a file the guard does not place")
        elif name in HANDLED:
            getattr(self, "w_" + name)(head, args)
        elif name in WRITERS:
            self.writer(head, name, args)
        elif name not in SECOND_OPERAND:
            found = next((a for a in args if a in SCAN_NAMES or a.startswith("git-")), None)
            if found:
                self.ask(f"`{head}` is not on the guard's lists and names `{found}`")

    def unwrap(self, words):
        """(the words that run, NAME=value words before them, arguments from stdin?) past
        reserved words and wrappers (WRAPPERS). One pass with an index, a budget tick a word."""
        assigns, from_stdin, j = [], False, 0
        while j < len(words):
            self.tick()
            w = words[j]
            if ASSIGNMENT.match(w) or w in RESERVED:
                if ASSIGNMENT.match(w):
                    assigns.append(w)
                j += 1
                continue
            name = os.path.basename(w).lower() if plain(w) else ""
            if name not in WRAPPERS:
                break
            j += 1
            if name == "command" and words[j:j + 1] in (["-v"], ["-V"]):
                return [], assigns, False  # only says what a name is
            if name in ("env", "nice") and j < len(words) and re.fullmatch(r"-\d*", words[j]):
                j += 1  # `env -`, `nice -5`
            ops = []
            while j < len(words) and words[j].startswith("-") and words[j] != "-":
                self.tick()
                o, j = words[j], j + 1
                if o == "--":
                    break
                for k, c in enumerate("" if o.startswith("--") else o[1:]):
                    if c in WRAPPERS[name]:
                        if not o[k + 2:] and not (name == "xargs" and c in "eil"):
                            j += 1  # the value is the next word
                        break
                ops.append(o)
            for letters, longs, why in (("o", ("--o",), "time"), ("SCP", ("--s", "--c"), "env")):
                if name == why and any(o.startswith(longs) if o.startswith("--") else any(
                        c in o[1:] for c in letters) for o in ops):
                    raise Unclear(f"`{w}` with -{'/-'.join(letters)} writes a file or runs "
                                  "other text")
            j += name == "timeout"  # the duration
            from_stdin = from_stdin or name == "xargs"
        return words[j:], assigns, from_stdin

    def shell(self, head, args, depth):
        """`sh -c 'text'` and `eval text`: the text is read as commands. A shell running a script
        or stdin cannot be read: Unclear."""
        if head == "eval" or os.path.basename(head).lower() == "eval":
            return self.text(" ".join(args), depth + 1)
        i, has_c = 0, False
        while i < len(args) and re.fullmatch(r"[-+][a-zA-Z]+|--(login|norc|noprofile|posix)",
                                             args[i]):
            w, short = args[i], args[i][1] != "-"
            has_c = has_c or (w[0] == "-" and short and "c" in w[1:])
            values = sum(c in "oO" for c in w[1:]) if short else 0  # -o OPT, +O SHOPT
            if values > 1:
                raise Unclear(f"`{head} {w}`: more than one -o/-O in one word")
            i += 1 + values  # the option's value is not the text
        if i > len(args):
            raise Unclear(f"`{head} {args[-1]}` without its value")
        if i < len(args) and args[i] in ("--", "-"):  # `bash -c -- TEXT` runs TEXT too
            i += 1
        if not has_c or i >= len(args):
            raise Unclear(f"`{head}` runs a script or stdin the guard cannot read")
        self.text(args[i], depth + 1)

    def git(self, args, names, extra):
        config = [n for n in names if GIT_ENV.fullmatch(n)]
        base, relative, i = None, False, 0
        while i < len(args) and args[i].startswith("-"):
            w = args[i]
            name, eq, value = w.partition("=")
            if w in GIT_OPTIONS_WITH_VALUE or (eq and name.startswith("--")
                                                and name in GIT_OPTIONS_WITH_VALUE):
                if not eq:
                    if i + 1 >= len(args):
                        return self.ask(f"`git {w}` without its value")
                    value, i = args[i + 1], i + 1
                if name == "-C":
                    if not plain(value):
                        return self.ask(f"`git -C {value}`: a folder the guard cannot know")
                    relative = relative or not os.path.isabs(os.path.expanduser(value))
                    base = os.path.join(base or self.cwd, os.path.expanduser(value))
                elif name in ("-c", "--config-env"):
                    config.append(name)
            elif name == "--exec-path" and eq:
                config.append("--exec-path=")
            elif w not in GIT_FLAGS:
                return self.ask(f"the git option `{w}` is not on the guard's list")
            i += 1
        if i >= len(args):
            return self.ask("`git` gets its subcommand from stdin") if extra else None
        sub, rest = args[i], args[i + 1:]
        if not plain(sub):
            return self.ask(f"the git subcommand `{sub}` comes from a variable or expansion")
        low = sub.lower()
        if low in GIT_WRITES:
            self.git_block(low)
        why = self.git_verdict(low, rest, None if relative and self.after_cd else base)
        if why is None and sub != low:
            why = f"`git {sub}` is not spelled as git's own `{low}` (it may be an alias)"
        if why is None and config:
            why = (f"`git {sub}` with {', '.join(dict.fromkeys(config))}: config or environment "
                   "given to git can make a read run other programs")
        if why is None and extra:
            why = f"`git {sub}` gets more arguments from stdin (xargs, find -exec)"
        if why:
            self.ask(why)

    def git_verdict(self, sub, rest, base):
        """None when the subcommand only reads; why it asks; a write raises Answer."""
        what = f"{sub} {' '.join(rest)[:60]}".strip()
        if any(BRACE_GROUP.search(a) for a in rest):
            return f"a brace expansion in the arguments of `git {sub}`"
        if sub == "stash" and rest[:1] not in (["list"], ["show"]):
            self.git_block(what)
        if sub == "worktree" and rest[:1] != ["list"]:
            self.git_block(what)
        if sub in LISTINGS:
            flags, required, optional, imply = LISTINGS[sub]
            listing = named = False
            k = 0
            while k < len(rest):
                w, k = rest[k], k + 1
                if w == "--":
                    named = named or k < len(rest)
                    break
                name = "-n" if sub == "tag" and re.fullmatch(r"-n\d*", w) else w.split("=", 1)[0]
                if name in required or name in optional:
                    if "=" not in w and k < len(rest) and (name in required
                                                           or not rest[k].startswith("-")):
                        k += 1  # its value
                elif w.startswith("-") and w != "-" and name not in flags:
                    self.git_block(what, f"is not a {sub} listing, so it may create, delete or "
                                   f"change a {sub}")
                named = named or not w.startswith("-") or w == "-"
                listing = listing or name in imply
            if named and not listing:
                self.git_block(what, f"names a {sub} without a list option, so it creates one")
        if sub == "config":
            self.git_config(rest, what)
        if sub in ("stash", "worktree", "tag", "config", "branch"):
            return None
        if sub != "archive" and sub not in GIT_READS:
            return f"`git {sub}` is on neither of the guard's lists"
        for k, w in enumerate(rest):
            name, eq, value = w.partition("=")
            long_name = name.startswith("--") and len(name) > 2
            if w == "--":
                break
            if (long_name and "--output".startswith(name)) or (sub == "archive"
                                                                 and w.startswith("-o")):
                value = (w[2:] if w.startswith("-o") else value if eq else "") or (
                    rest[k + 1] if k + 1 < len(rest) else "")
                self.place(value, f"`git {sub} --output`", base)
            elif sub == "archive" and ((long_name and ("--remote".startswith(name)
                                                       or "--exec".startswith(name)))
                                       or (not long_name and w.startswith("-") and "o" in w)):
                return f"`git archive {w}` is not on the guard's list"
            elif sub == "grep" and ((long_name and "--open-files-in-pager".startswith(name))
                                    or (not long_name and w.startswith("-") and "O" in w)):
                return "`git grep -O` runs a pager program on the files it finds"
        return None

    def git_config(self, rest, what):
        """A read only when the first positional is the `get` or `list` subcommand, or an option
        before `--` is exactly --list, -l or --get...; then no value past the key unless --get...
        Any write option, also shortened (`--repl` is --replace-all), blocks."""
        opts, positional, k = [], [], 0
        while k < len(rest):
            w, k = rest[k], k + 1
            if w == "--":
                positional += rest[k:]
                break
            if not w.startswith("-") or w == "-":
                positional.append(w)
                continue
            name = w.split("=", 1)[0]
            opts.append(name)
            if "=" not in w and (w == "-f" or (len(name) > 3 and any(
                    v.startswith(name) for v in CONFIG_VALUES))):
                k += 1  # its value
        get = any(o.startswith("--get") for o in opts)
        subcommand = positional[:1] in (["get"], ["list"])
        if (any(o.startswith("--") and len(o) > 2 and any(c.startswith(o) for c in CONFIG_WRITES)
                for o in opts)
                or any(not o.startswith("--") and "e" in o[1:] for o in opts)
                or positional[:1] and positional[0] in CONFIG_SUBCOMMAND_WRITES
                or not (subcommand or get or "--list" in opts or "-l" in opts)
                or (len(positional) > 1 + subcommand and not get)):
            self.git_block(what, "is not a config read (`get`, `list`, --get..., --list, -l, "
                           "with no value past the key), so it may change the config")

    def writer(self, head, name, args):
        """Place what a writer writes. A letter that is a flag on one platform and takes a value
        on the other (AMBIGUOUS) is read both ways."""
        values, amb = VALUE_LETTERS.get(name, ""), AMBIGUOUS.get(name, "")
        readings = [values]
        if any(c in a[1:] for a in args if a.startswith("-") and not a.startswith("--")
               for c in amb):
            readings.append("".join(c for c in values if c not in amb))
        written, link = [], False
        for reading in readings:
            paths, how = self.written(head, name, args, reading)
            written += paths
            link = link or how == "link"
        for path in dict.fromkeys(written):
            self.place(path, f"`{head}`")
        if link and written:
            self.ask(f"`{head}` makes a link, which can send a later write somewhere else")

    def written(self, head, name, args, values):
        """(the paths a writer writes when `values` are its short options with a value, how)."""
        how = WRITERS[name]
        operands, options = parse_options(args, values)
        names = {o for o, _ in options}
        dirs = [v for o, v in options if o in ("-t", "--target-directory")]
        if name == "cp" and names & {"-l", "-s", "--link", "--symbolic-link"}:
            how = "link"  # a hard or symbolic link, like ln
        if how in ("mode", "owner") and not (any(o.startswith("--ref") for o in names) or (
                how == "mode" and names & {"-r", "-w", "-x", "-X", "-s", "-t"})):
            if operands and not plain(operands[0]):
                self.ask(f"`{head}`: the {how} `{operands[0]}` comes from an expansion")
                return [], how
            operands = operands[1:]
        if how in ("all", "mode", "owner") or (name == "install" and "-d" in names):
            return operands, how
        if how == "move":
            return operands + dirs, how
        if dirs or len(operands) > 1:
            return dirs or operands[-1:], how
        if how == "link" and operands:  # `ln -s x`: a link named like x, here
            return [os.path.basename(operands[0].rstrip("/")) or operands[0]], how
        return [], how

    def w_dd(self, head, args):
        for a in args:
            if a.startswith("of="):
                self.place(a[3:], f"`{head} of=`")

    def w_sed(self, head, args):
        """sed -i writes its file operands; -f, a separate -i before a non-option word (BSD and
        GNU read it differently) and a `w` command ask."""
        if any(a.startswith("--f") or re.fullmatch(r"-[a-zA-Z]*f.*", a) for a in args):
            return self.ask(f"`{head} -f`: a sed script from a file may write")
        inplace = scripted = False
        scripts, files, i = [], [], 0
        while i < len(args):
            w, i = args[i], i + 1
            if w.startswith("--in"):
                inplace = True
            elif w.startswith("--e"):
                scripted = True
                value, i = (w.partition("=")[2], i) if "=" in w else (
                    (args[i], i + 1) if i < len(args) else ("", i))
                scripts.append(value)
            elif not w.startswith("-") or w == "-":
                files.append(w)
            elif not w.startswith("--"):
                for k, c in enumerate(w[1:]):
                    if c in "iI":
                        inplace = True
                        if not w[k + 2:] and i < len(args) and not args[i].startswith("-"):
                            return self.ask(f"`{head} {w} {args[i]}`: BSD sed reads the next "
                                            "word as a backup suffix, GNU sed as the script")
                        break
                    if c in "el":  # -e SCRIPT, -l N: glued or the next word
                        value, i = (w[k + 2:], i) if w[k + 2:] else (
                            (args[i], i + 1) if i < len(args) else ("", i))
                        if c == "e":
                            scripted = True
                            scripts.append(value)
                        break
        if not scripted and files:
            scripts.append(files.pop(0))
        if any(re.search(r"(?:^|[;{}\n0-9$/!])\s*[wW](?:\s|$)", s) for s in scripts):
            self.ask(f"`{head}`: the script has a `w` command, which writes a file")
        for path in files if inplace else []:
            self.place(path, f"`{head} -i`")

    def w_tar(self, head, args):
        """-x writes into -C (each relative to the one before) or the working directory, unless
        -O; -c, -r, -u write the -f archive; -t lists. Other options ask."""
        letters, i = [], 0
        words = ["-" + args[0]] + args[1:] if args and not args[0].startswith("-") else args
        while i < len(words):
            w, i = words[i], i + 1
            name, eq, value = w.partition("=")
            if w.startswith("--") and w != "--":
                if name not in TAR_LONG:
                    return self.ask(f"`{head} {w}` is not on the guard's list for tar")
                if not eq and TAR_LONG[name] in "fC":
                    value, i = (words[i], i + 1) if i < len(words) else ("", i)
                letters.append((TAR_LONG[name], value))
            elif w.startswith("-") and len(w) > 1 and w != "--":
                for k, c in enumerate(w[1:]):
                    if c in "fC":
                        value = w[k + 2:] or (words[i] if i < len(words) else "")
                        i += not w[k + 2:]
                        letters.append((c, value))
                        break
                    if c not in TAR_FLAGS:
                        return self.ask(f"`{head} -{c}` is not on the guard's list for tar")
                    letters.append((c, None))
        modes = {c for c, _ in letters if c in "cxtru"}
        if len(modes) != 1:
            return self.ask(f"`{head}`: not exactly one of -c, -x, -t, -r, -u")
        mode, folder = modes.pop(), None
        if mode == "x" and "O" not in {c for c, _ in letters}:
            for d in [os.path.expanduser(v) for c, v in letters if c == "C"] or ["."]:
                folder = d if folder is None or os.path.isabs(d) else os.path.join(folder, d)
                self.place(os.path.join(folder, "member"), f"`{head} -x` (into {folder})")
        elif mode in "cru":
            archives = [v for c, v in letters if c == "f"]
            if not archives:
                return self.ask(f"`{head} -{mode}` without -f writes to a tape device or $TAPE")
            for a in archives:
                if a != "-":
                    self.place(a, f"`{head} -{mode}f`")

    def w_find(self, head, args):
        for k, a in enumerate(args):
            if a in ("-delete", "-fprint", "-fprint0", "-fprintf", "-fls"):
                return self.ask(f"`{head} {a}` deletes or writes files")
            if a in ("-exec", "-execdir", "-ok", "-okdir"):
                inner = []
                for b in args[k + 1:]:
                    if b in (";", "+"):
                        break
                    inner.append(b)
                if inner:
                    self.command(inner, [], 0, extra=True)


def check(cmd, data, project_roots=()):
    """("block" | "ask", message) for a Bash command from a read-only agent, or None. data: the
    hook input (agent_type, cwd, scratchpad_dir)."""
    agent = data.get("agent_type")
    cwd = data.get("cwd")
    cwd = os.path.abspath(cwd if isinstance(cwd, str) and cwd else os.getcwd())
    rule = f"(Rule: reviewer agents are read-only; agent {agent}.) Command: {cmd[:200]}"
    try:
        checker = Checker(cwd, write_roots(data, cwd, project_roots))
        checker.text(cmd, 0)
    except Answer as a:
        return "block", f"{a} {rule}"
    except Unclear as u:
        return ("ask", "The guard cannot read this command well enough to tell whether it "
                f"changes files or a repository ({u}); approve it manually, or run a plainer "
                f"command. {rule}")
    except shell_scan.CheckTooLarge:
        return ("ask", "Command too large to check for a read-only reviewer agent within the "
                f"guard's work budget; approve manually. {rule}")
    except Exception as e:  # fail closed
        return ("ask", f"The read-only check could not finish ({type(e).__name__}); approve "
                f"manually. {rule}")
    if checker.first_ask:
        return ("ask", f"{checker.first_ask}; approve it manually only if it changes nothing "
                f"outside the scratchpad. {rule}")
    return None
