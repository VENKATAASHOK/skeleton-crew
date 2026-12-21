"""Best-effort shell command analysis for the guard. Python 3.9+, standard library only.

This is not a shell. It splits a command line into simple commands, removes
quoting, follows `bash -c`, `eval`, command substitution, here-strings and shell
heredocs, strips wrappers such as `env`, `sudo` and `timeout`, and tracks `cd`,
so that the rules look at what would actually run rather than at raw text.

What it cannot see passes through: variables that hold a command name, code
generated at run time, scripts in other languages, aliases and functions. The
guard is one layer; permission deny rules and the sandbox are the others.
"""
from __future__ import annotations

import os
import re
import shlex
from typing import Dict, List, Optional, Tuple

MAX_DEPTH = 6

SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "ash", "fish"}
KEYWORDS = {"{", "}", "!", "if", "then", "else", "elif", "fi", "while", "until", "do", "done", "time", "coproc"}
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")
REDIRECT = re.compile(r"&>>|&>|>>|>\||>&|<<<|<<-|<<|<&|<>|>|<")
DUP_TARGET = re.compile(r"[ \t]*(\d+|-)(?=[\s;&|()<>]|$)")
WRITE_REDIRECTS = {">", ">>", ">|", "&>", "&>>", "<>"}

# Wrapper command -> options that take a separate value. The wrapped command follows.
WRAPPERS: Dict[str, set] = {
    "env": {"-u", "--unset", "-C", "--chdir"},
    "sudo": {"-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U", "--user", "--group"},
    "doas": {"-u", "-C"},
    "command": set(),
    "builtin": set(),
    "exec": {"-a"},
    "nohup": set(),
    "setsid": set(),
    "nice": {"-n", "--adjustment"},
    "ionice": {"-c", "-n", "-p"},
    "stdbuf": {"-i", "-o", "-e"},
    "timeout": {"-s", "--signal", "-k", "--kill-after"},
    "xargs": {"-I", "-n", "-P", "-L", "-d", "-s", "-E", "-a", "--max-args", "--max-procs", "--delimiter"},
    "caffeinate": {"-t", "-w"},
    "watch": {"-n", "--interval"},
    "arch": set(),
}


class Cmd:
    """One simple command: its words with quoting removed, its redirects and where it runs."""
    __slots__ = ("argv", "redirects", "cwd", "heredoc")

    def __init__(self, argv: List[str], redirects: Optional[List[Tuple[str, str]]] = None, cwd: str = "") -> None:
        self.argv = argv
        self.redirects = redirects or []
        self.cwd = cwd
        self.heredoc: Optional[str] = None

    @property
    def name(self) -> str:
        return os.path.basename(self.argv[0]) if self.argv else ""

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Cmd({self.argv!r}, {self.redirects!r}, cwd={self.cwd!r})"


def _balanced(s: str, i: int, open_ch: str, close_ch: str) -> Tuple[str, int]:
    """s[i] is the first character after an opener. Return (inner text, index after the closer)."""
    depth = 1
    j = i
    quote = ""
    n = len(s)
    while j < n:
        c = s[j]
        if quote:
            if c == "\\" and quote == '"':
                j += 2
                continue
            if c == quote:
                quote = ""
        elif c in "'\"":
            quote = c
        elif c == "\\":
            j += 2
            continue
        elif c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return s[i:j], j + 1
        j += 1
    return s[i:], n


def lex(s: str, depth: int = 0) -> List[Cmd]:
    """Split a command line into simple commands. Commands inside $(...), backticks and
    process substitution are returned too, ahead of the command that contains them."""
    out: List[Cmd] = []
    words: List[str] = []
    redirects: List[Tuple[str, str]] = []
    cur: Optional[List[str]] = None
    pending: Optional[str] = None
    heredocs: List[Tuple[str, bool, int]] = []
    n = len(s)
    i = 0

    def sub(inner: str) -> None:
        if depth < MAX_DEPTH:
            out.extend(lex(inner, depth + 1))

    def end_word() -> None:
        nonlocal cur, pending
        if cur is None:
            return
        word = "".join(cur)
        cur = None
        if pending is None:
            words.append(word)
            return
        op, pending = pending, None
        if op in ("<<", "<<-"):
            heredocs.append((word, op == "<<-", len(out)))
        else:
            redirects.append((op, word))

    def end_cmd() -> None:
        nonlocal words, redirects, pending
        end_word()
        pending = None
        if words or redirects:
            out.append(Cmd(words, redirects))
        words = []
        redirects = []

    def take_heredocs(pos: int) -> int:
        for delim, strip_tabs, start in heredocs:
            lines: List[str] = []
            while pos < n:
                j = s.find("\n", pos)
                if j < 0:
                    j = n
                line = s[pos:j]
                pos = min(j + 1, n)
                if (line.lstrip("\t") if strip_tabs else line) == delim:
                    break
                lines.append(line)
            body = "\n".join(lines)
            for cmd in out[start:]:
                if cmd.heredoc is None:
                    cmd.heredoc = body
        heredocs.clear()
        return pos

    while i < n:
        c = s[i]
        if c == "\\":
            if s[i + 1:i + 2] == "\n":
                i += 2
                continue
            if cur is None:
                cur = []
            if i + 1 < n:
                cur.append(s[i + 1])
            i += 2
            continue
        if c == "'":
            j = s.find("'", i + 1)
            if j < 0:
                j = n
            if cur is None:
                cur = []
            cur.append(s[i + 1:j])
            i = j + 1
            continue
        if c == '"':
            if cur is None:
                cur = []
            i += 1
            while i < n and s[i] != '"':
                ch = s[i]
                if ch == "\\" and s[i + 1:i + 2] and s[i + 1] in '"\\$`\n':
                    if s[i + 1] != "\n":
                        cur.append(s[i + 1])
                    i += 2
                elif ch == "$" and s[i + 1:i + 2] == "(":
                    inner, i = _balanced(s, i + 2, "(", ")")
                    sub(inner)
                    cur.append("$(...)")
                elif ch == "`":
                    j = s.find("`", i + 1)
                    if j < 0:
                        j = n
                    sub(s[i + 1:j])
                    cur.append("$(...)")
                    i = j + 1
                else:
                    cur.append(ch)
                    i += 1
            i += 1
            continue
        if c == "$" and s[i + 1:i + 2] == "(":
            inner, i = _balanced(s, i + 2, "(", ")")
            sub(inner)
            if cur is None:
                cur = []
            cur.append("$(...)")
            continue
        if c == "`":
            j = s.find("`", i + 1)
            if j < 0:
                j = n
            sub(s[i + 1:j])
            if cur is None:
                cur = []
            cur.append("$(...)")
            i = j + 1
            continue
        if c in " \t":
            end_word()
            i += 1
            continue
        if c == "#" and cur is None:
            j = s.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "\n":
            end_cmd()
            i += 1
            if heredocs:
                i = take_heredocs(i)
            continue
        if c in "<>" or (c == "&" and s[i + 1:i + 2] == ">"):
            if c in "<>" and s[i + 1:i + 2] == "(":  # process substitution
                inner, i = _balanced(s, i + 2, "(", ")")
                sub(inner)
                if cur is None:
                    cur = []
                cur.append("$(...)")
                continue
            if cur is not None and "".join(cur).isdigit():
                cur = None  # file descriptor number in front of the operator
            else:
                end_word()
            m = REDIRECT.match(s, i)
            op = m.group(0) if m else c
            i += len(op)
            if op in (">&", "<&"):
                dup = DUP_TARGET.match(s, i)
                if dup:
                    i = dup.end()
                    continue
            pending = op
            continue
        if c in ";&|()":
            end_cmd()
            i += 1
            if i < n and s[i] in "&|;":
                i += 1
            continue
        if cur is None:
            cur = []
        cur.append(c)
        i += 1
    end_cmd()
    return out


def _strip_prefix(argv: List[str]) -> List[str]:
    """Remove keywords, VAR=value assignments and wrapper commands in front of the real command."""
    argv = list(argv)
    for _ in range(12):
        if not argv:
            return argv
        head = argv[0]
        if head in KEYWORDS or ASSIGNMENT.match(head):
            argv = argv[1:]
            continue
        name = os.path.basename(head)
        if name not in WRAPPERS:
            return argv
        value_opts = WRAPPERS[name]
        i = 1
        while i < len(argv):
            a = argv[i]
            if name == "env" and a in ("-S", "--split-string") and i + 1 < len(argv):
                try:
                    return _strip_prefix(shlex.split(argv[i + 1]) + argv[i + 2:])
                except ValueError:
                    return _strip_prefix(argv[i + 1].split() + argv[i + 2:])
            if a == "--":
                i += 1
                break
            if a in value_opts:
                i += 2
            elif a.startswith("-") and len(a) > 1:
                i += 1
            elif name == "env" and ASSIGNMENT.match(a):
                i += 1
            else:
                break
        if name == "timeout" and i < len(argv):
            i += 1  # the duration
        argv = argv[i:]
    return argv


def _shell_code(argv: List[str]) -> Tuple[Optional[str], Optional[List[str]]]:
    """For `bash -c CODE` return (CODE, None). For `bash script args` return (None, [script, args...])."""
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "--":
            i += 1
            break
        if a in ("-o", "+o", "--rcfile", "--init-file"):
            i += 2
            continue
        if a.startswith("--"):
            i += 1
            continue
        if a.startswith("-") and len(a) > 1:
            if "c" in a[1:]:
                return (argv[i + 1] if i + 1 < len(argv) else None), None
            i += 1
            continue
        if a.startswith("+"):
            i += 1
            continue
        break
    if i < len(argv):
        return None, argv[i:]
    return None, None


def expand(cmds: List[Cmd], cwd: str, depth: int = 0) -> Tuple[List[Cmd], str]:
    """Normalise commands: strip wrappers, follow nested shells, track the working directory."""
    result: List[Cmd] = []
    for cmd in cmds:
        cmd.argv = _strip_prefix(cmd.argv)
        cmd.cwd = cwd
        if not cmd.argv:
            if cmd.redirects:
                result.append(cmd)
            continue
        name = cmd.name
        if name in ("cd", "pushd"):
            target = next((a for a in cmd.argv[1:] if not a.startswith("-") or a == "-"), None)
            if target and target != "-" and "$" not in target:
                cwd = os.path.normpath(os.path.join(cwd, os.path.expanduser(target)))
        result.append(cmd)
        if depth >= MAX_DEPTH:
            continue
        inner: Optional[str] = None
        if name in SHELLS:
            code, script = _shell_code(cmd.argv)
            if code is not None:
                inner = code
            elif script:
                result.append(Cmd(script, [], cwd))  # `bash scripts/deploy.sh` runs that script
            else:
                inner = cmd.heredoc or next((t for op, t in cmd.redirects if op == "<<<"), None)
        elif name == "eval":
            inner = " ".join(cmd.argv[1:])
        elif name in ("source", ".") and len(cmd.argv) > 1:
            result.append(Cmd(cmd.argv[1:], [], cwd))
        if inner:
            nested, _ = expand(lex(inner), cwd, depth + 1)
            result.extend(nested)
    return result, cwd


def commands(command: str, cwd: str = "") -> List[Cmd]:
    """Every simple command a command line would run, as far as static analysis can tell."""
    return expand(lex(command), cwd)[0]


# ------------------------------------------------------------------ arguments

def parse_args(args: List[str], value_long: Tuple[str, ...] = (), value_short: str = "") -> Tuple[List[str], str, List[str]]:
    """Split arguments into (long options without their value, short option letters, positionals).

    value_long lists long options whose value is the next argument; value_short lists
    short letters that take a value, attached or as the next argument."""
    longs: List[str] = []
    shorts: List[str] = []
    positionals: List[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            positionals.extend(args[i + 1:])
            break
        if a.startswith("--"):
            name = a.split("=", 1)[0]
            longs.append(name)
            if "=" not in a and name in value_long:
                i += 1
        elif a.startswith("-") and len(a) > 1:
            cluster = a[1:]
            for k, ch in enumerate(cluster):
                shorts.append(ch)
                if ch in value_short:
                    if k == len(cluster) - 1:
                        i += 1  # value is the next argument
                    break
        else:
            positionals.append(a)
        i += 1
    return longs, "".join(shorts), positionals


GIT_VALUE_OPTS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}


def git_parts(cmd: Cmd) -> Optional[Tuple[str, List[str], str]]:
    """For a git command return (subcommand, its arguments, directory it runs in)."""
    argv = cmd.argv
    if not argv or cmd.name not in ("git", "git.exe"):
        return None
    repo = cmd.cwd
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "-C" and i + 1 < len(argv):
            repo = os.path.normpath(os.path.join(repo, os.path.expanduser(argv[i + 1])))
            i += 2
        elif a in GIT_VALUE_OPTS and i + 1 < len(argv):
            i += 2
        elif a.startswith("-"):
            i += 1
        else:
            break
    if i >= len(argv):
        return None
    return argv[i], argv[i + 1:], repo


# -------------------------------------------------------------- write targets

INTERPRETER = re.compile(r"^(python[\d.]*|node|nodejs|deno|bun|ruby|perl|php)$")
SED_SCRIPT = re.compile(r"^\d*,?\d*[sy]([/|#,@:!]).*\1.*\1[a-zA-Z0-9]*$|\n")
STRING_LITERAL = re.compile(r"""['"]([^'"\n]{1,240})['"]""")


def inline_code(cmd: Cmd) -> Optional[str]:
    """Code passed to an interpreter on the command line or as a heredoc, e.g. python3 -c '...'."""
    if not INTERPRETER.match(cmd.name):
        return None
    argv = cmd.argv
    for i, a in enumerate(argv[1:], start=1):
        if a in ("-c", "-e", "-E", "--eval", "-r", "-p", "--print") and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith("-") and not a.startswith("--") and len(a) > 2 and a[-1] in "ce" and i + 1 < len(argv):
            return argv[i + 1]  # clusters such as perl -pe / -ne
    return cmd.heredoc


def string_literals(code: str) -> List[str]:
    return STRING_LITERAL.findall(code)


def write_targets(cmd: Cmd) -> Tuple[List[str], bool]:
    """Paths a command would create, change or remove, and whether it deletes or moves them.

    Returns (paths, removes). Paths are as written, relative to cmd.cwd."""
    targets = [t for op, t in cmd.redirects if op in WRITE_REDIRECTS]
    argv = cmd.argv
    name = cmd.name
    removes = False
    if not argv:
        return targets, removes
    args = argv[1:]
    if name in ("rm", "rmdir", "unlink", "shred", "truncate"):
        _, _, pos = parse_args(args, ("--size", "--reference"), "sr" if name == "truncate" else "")
        targets += pos
        removes = True
    elif name in ("touch", "mkdir"):
        _, _, pos = parse_args(args, ("--mode", "--date", "--reference"), "mdrt")
        targets += pos
    elif name in ("chmod", "chown", "chgrp"):
        _, _, pos = parse_args(args, ("--reference",))
        targets += pos[1:]
    elif name == "mv":
        longs, _, pos = parse_args(args, ("--target-directory", "--suffix"), "tS")
        targets += pos
        removes = True
    elif name in ("cp", "ln", "install", "rsync", "scp"):
        longs, shorts, pos = parse_args(args, ("--target-directory", "--suffix", "--mode", "--owner", "--group", "--exclude", "--include"), "tSmoge")
        tdir = _option_value(args, ("-t", "--target-directory"))
        if tdir:
            targets.append(tdir)
        elif len(pos) >= 2:
            targets.append(pos[-1])
        if name == "rsync" and "--delete" in longs:
            removes = True
    elif name == "tee":
        _, _, pos = parse_args(args)
        targets += pos
    elif name == "dd":
        targets += [a[3:] for a in args if a.startswith("of=")]
    elif name in ("sed", "gsed"):
        longs, shorts, pos = parse_args(args, ("--expression", "--file", "--line-length"), "efl")
        if "--in-place" in longs or "i" in shorts:
            has_script_opt = any(a in ("-e", "-f", "--expression", "--file") or a.startswith(("--expression=", "--file=")) for a in args)
            # BSD sed takes the backup suffix as a separate word: sed -i '' 's/a/b/' file
            files = [f for f in pos if f != ""]
            if not has_script_opt:
                files = files[1:]
            targets += [f for f in files if not SED_SCRIPT.match(f)]
    elif name in ("perl", "ruby"):
        _, shorts, pos = parse_args(args, (), "eIMmx")
        if "i" in shorts:
            targets += pos
    elif name in ("git", "git.exe"):
        parts = git_parts(cmd)
        if parts:
            sub, rest, repo = parts
            longs, shorts, pos = parse_args(rest, ("--source",), "s")
            rel = (lambda p: p) if repo == cmd.cwd else (lambda p: os.path.join(repo, p))
            if sub in ("rm", "mv"):
                targets += [rel(p) for p in pos]
                removes = True
            elif sub == "restore":
                targets += [rel(p) for p in pos]
            elif sub == "checkout" and "--" in rest:
                targets += [rel(p) for p in rest[rest.index("--") + 1:]]
            elif sub == "clean" and ("f" in shorts or "--force" in longs):
                targets += [rel(p) for p in pos] or [rel(".")]
                removes = True
    patched = patch_targets(cmd)
    if patched and patched[0]:
        targets += patched[0]
        removes = removes or patched[1]
    return targets, removes


# -------------------------------------------------------------------- patches

PATCH_LIMIT = 2_000_000
PATCH_NO_WRITE = {"--check", "--stat", "--numstat", "--summary", "--dry-run"}


def _toplevel(start: str) -> str:
    """The working tree root above a directory, or the directory itself when there is none."""
    d = start
    for _ in range(64):
        if os.path.exists(os.path.join(d, ".git")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return start


def _strip_components(path: str, strip: Optional[int]) -> str:
    if strip is None:
        return os.path.basename(path)  # patch(1) without -p uses the file name alone
    parts = path.split("/")
    return "/".join(parts[strip:]) if len(parts) > strip else parts[-1]


def patch_paths(text: str, strip: Optional[int] = 1) -> Tuple[List[str], bool]:
    """Paths a unified or git diff changes, and whether it deletes or renames any."""
    paths: List[str] = []
    removes = False
    for line in text.splitlines():
        if line.startswith(("--- ", "+++ ")):
            name = line[4:].split("\t")[0].strip()
            if name == "/dev/null":
                removes = removes or line.startswith("+++ ")
                continue
            name = _strip_components(name, strip)
        elif line.startswith(("rename from ", "rename to ", "copy to ")):
            removes = removes or line.startswith("rename from ")
            name = line.split(" ", 2)[2].strip()
        elif line.startswith("deleted file mode"):
            removes = True
            continue
        else:
            continue
        if name and name not in paths:
            paths.append(name)
    return paths, removes


def patch_targets(cmd: Cmd) -> Optional[Tuple[Optional[List[str]], bool]]:
    """For a command that applies a patch (git apply, git am, patch): the files it would change.

    None when the command applies no patch. (None, False) when it does but the patch cannot be
    read here, for example because it arrives on a pipe. Otherwise (paths, removes)."""
    name = cmd.name
    sources: List[str] = []
    strip: Optional[int] = 1
    base = cmd.cwd
    if name in ("git", "git.exe"):
        parts = git_parts(cmd)
        if not parts or parts[0] not in ("apply", "am"):
            return None
        sub, rest, repo = parts
        longs, _, pos = parse_args(rest, ("--directory", "--exclude", "--include", "--whitespace", "--build-fake-ancestor", "--patch-format"))
        if (set(longs) & PATCH_NO_WRITE and "--apply" not in longs) or set(longs) & {"--abort", "--continue", "--skip", "--quit", "--show-current-patch"}:
            return [], False
        for a in rest:
            if re.match(r"^-p\d+$", a):
                strip = int(a[2:])
        base = _toplevel(repo)
        sub_dir = _option_value(rest, ("--directory",))
        if sub_dir:
            base = os.path.join(base, sub_dir)
        sources = [os.path.join(repo, p) for p in pos]
    elif name in ("patch", "gpatch"):
        longs, _, pos = parse_args(cmd.argv[1:], ("--strip", "--input", "--directory", "--output", "--reject-file", "--fuzz"), "pidorFDBYzgV")
        if "--dry-run" in longs:
            return [], False
        strip = None
        value = _option_value(cmd.argv[1:], ("-p", "--strip"))
        for a in cmd.argv[1:]:
            if re.match(r"^-p\d+$", a):
                value = a[2:]
        if value is not None and value.isdigit():
            strip = int(value)
        sub_dir = _option_value(cmd.argv[1:], ("-d", "--directory"))
        if sub_dir:
            base = os.path.join(base, sub_dir)
        source = _option_value(cmd.argv[1:], ("-i", "--input")) or (pos[1] if len(pos) > 1 else None)
        if pos:  # patch ORIGFILE [PATCHFILE] names the file to change outright
            return [os.path.join(base, pos[0])], False
        if source:
            sources = [os.path.join(cmd.cwd, source)]
    else:
        return None
    texts: List[str] = []
    if not sources:
        here = cmd.heredoc or next((t for op, t in cmd.redirects if op == "<<<"), None)
        if here is not None:
            texts.append(here)
        else:
            sources = [os.path.join(cmd.cwd, t) for op, t in cmd.redirects if op == "<"]
    for src in sources:
        try:
            if os.path.getsize(src) > PATCH_LIMIT:
                return None, False
            with open(src, "r", encoding="utf-8", errors="replace") as fh:
                texts.append(fh.read())
        except OSError:
            return None, False
    if not texts:
        return None, False
    paths: List[str] = []
    removes = False
    for text in texts:
        found, rm = patch_paths(text, strip)
        removes = removes or rm
        paths += [os.path.join(base, p) for p in found if os.path.join(base, p) not in paths]
    return paths, removes


def _option_value(args: List[str], names: Tuple[str, ...]) -> Optional[str]:
    for i, a in enumerate(args):
        if a in names and i + 1 < len(args):
            return args[i + 1]
        for nme in names:
            if nme.startswith("--") and a.startswith(nme + "="):
                return a.split("=", 1)[1]
    return None
