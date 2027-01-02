"""What a shell command of a Claude Code session prints, masked before Claude Code gets it.

A file in the project is outside the protected roots, and a cluster job's log or a notebook there
can hold an identifier: `cat run.log` would send it. No hook can change the output of a failed
command, so the command itself is wrapped. Claude Code starts each shell command through the
file that `env.CLAUDE_CODE_SHELL_PREFIX` names, with the whole command line as its one argument:
the Bash and Monitor tools, a `!` command that you type, the shell lines of a custom command, but
also hooks, the status line and MCP servers. `install` writes that file (`write_launcher`): a hook or a
server only runs, and everything else goes through `main`, which runs the command in bash and
masks each line (`sanitize.text_sanitizer`).

A plain command that makes Claude Code keep a file with an identifier does not run (`filecheck.typed`): it
would send the file later as it is.

It guards against accidents, it is no boundary: a command that wants to can encode what it prints.
The sandbox and the hook keep it away from protected data. When the masks cannot be built, the
command does not run."""

import copy
import errno
import os
import re
import select
import shlex
import signal
import sys
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from phiward import inventory, tablefiles

PREFIX = "CLAUDE_CODE_SHELL_PREFIX"
MAX_LINE = 1 << 20  # bytes; a longer line is withheld, not held in memory
LONG = f"[phiward: a line over {MAX_LINE >> 20} MiB is not shown]\n".encode()

# Claude Code gives hooks and MCP servers CLAUDE_PROJECT_DIR. A project's `env` can give it to a
# tool's command too, but that one ends in the line that saves its folder
LAUNCHER = """#!/bin/sh
# Written by `phiward install claude`: Claude Code starts each shell command through this file
# (env.CLAUDE_CODE_SHELL_PREFIX). What a command of the session prints is masked; a hook or an MCP
# server only runs. See docs/configuration.md.
if [ -n "${{CLAUDE_PROJECT_DIR:-}}" ]; then
  case $1 in
    *"pwd -P >|"* | */shell-snapshots/*) ;;
    *) exec "${{CLAUDE_CODE_SHELL:-/bin/bash}}" -c "$1" ;;
  esac
fi
{config}exec {python} -I -m phiward shell-mask --locale "${{LC_CTYPE-}}" -- "$1"
"""
# a sandbox that hides the user config leaves a folder with no config: no names, other rules
HAS_CONFIG = """if [ ! -f {0} ] || [ ! -r {0} ]; then
  echo "phiward: this command did not run: the config it is checked with cannot be read here. The operator runs 'phiward doctor' in a terminal." >&2
  exit 3
fi
"""


def launcher_text(python: str) -> str:
    from phiward import config
    user = config.user_config_path()
    return LAUNCHER.format(python=shlex.quote(python), config=HAS_CONFIG.format(
        shlex.quote(user)) if os.path.isfile(user) else "")


def launcher_works() -> bool:
    """Whether the file is there as `write_launcher` writes it, with a Python that is there."""
    from phiward import safeio
    path = launcher_path()
    try:
        text = safeio.read_text(path)
        python = shlex.split(text.splitlines()[-1])[1]
        return text == launcher_text(python) and os.access(path, os.X_OK) and \
            os.access(python, os.X_OK)
    except (OSError, ValueError, IndexError):
        return False


def launcher_path(env: Optional[Dict[str, str]] = None) -> str:
    from phiward import pathid
    return os.path.join(pathid.home(env), ".phiward", "bin", "mask-output")


def reads(packs: Sequence[str] = ()) -> List[str]:
    """What the launcher and `main` read in the home folder (`packs`: the config's). Claude Code
    can hide that folder from shell commands (`install --block-outside-reads`); these stay
    readable."""
    from phiward import config, pathid
    home, user = os.path.realpath(pathid.home()), config.user_config_path()
    mine = os.path.dirname(os.path.dirname(launcher_path()))
    out = [os.path.join(mine, "bin"), os.path.join(mine, "names"),
           user if os.environ.get("PHIWARD_CONFIG") else os.path.dirname(user), os.path.realpath(user),
           os.path.dirname(os.path.abspath(__file__)), sys.prefix, os.path.realpath(sys.base_prefix),
           *(p for p in packs if os.path.isabs(p))]
    # each link on the way to the interpreter: the sandbox shows a link only with its folder
    at, seen = sys.executable, 0
    while at not in ("", "/") and seen < 40:
        seen += 1
        if not os.path.islink(at):
            up = os.path.dirname(at)
            while up != "/" and not os.path.islink(up):
                up = os.path.dirname(up)
            if up in ("", "/"):
                break
            at, rest = up, os.path.relpath(at, up)
        else:
            rest = ""
        out.append(os.path.dirname(at))
        at = os.path.normpath(os.path.join(os.path.dirname(at), os.readlink(at), rest))
    return [p for p in dict.fromkeys(out) if not (home + "/").startswith(os.path.realpath(p) + "/")]


def write_launcher(python: str = "") -> str:
    """Write the launcher file (only when it differs) and return its path."""
    from phiward import safeio
    path, text = launcher_path(), launcher_text(python or sys.executable)
    try:
        if safeio.read_text(path) == text and os.access(path, os.X_OK):
            return path
    except FileNotFoundError:
        pass
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    new = f"{path}.{os.getpid()}"
    safeio.write_new(new, text, mode=0o755)
    os.replace(new, path)
    return path


# after a line's end, and after a carriage return alone (a progress line, drawn again)
_LINE_ENDS = re.compile(rb"(?<=\n)|(?<=\r)(?=[^\n])")


# what a word without its end may go on with, to become an identifier: more digits, the rest of a date (after its
# label), and of a phone number or an SSN that has begun (the start of it, the rest)
_ENDS = (*("123456789"[:n] for n in range(1, 10)),
         *(v[i:] for v in ("1950-01-02", "01/02/1950", "2 Jan 1950") for i in range(1, len(v))))
_BEGUN = [(re.compile(r"(?<![\w.+\-/])" + re.sub(r"\d", r"\\d", re.escape(v[:i])) + "$"), v[i:])
          for v in ("212-555-0143", "(212) 555-0143", "+1 212 555 0143", "123-45-6789") for i in range(5, len(v))]
_LAST_WORD = re.compile(r"(?<![\w@.+\-/])[\w@.+\-/]{1,64}$")
WAITS = b'[phiward: the rest of this line is shown when the line ends; "; echo" after the command ends it]'


class _Out:
    """One output of the command: what it writes to the pipe `r` is masked by line and goes to
    the file descriptor `fd`."""

    def __init__(self, r: int, fd: int, san: "object", files: "Optional[tablefiles.Files]" = None):
        from phiward import sanitize
        self.r, self.fd, self.buf, self.long, self.files = r, fd, b"", False, files
        self.had = b""  # shown of the line in `buf` already (`end`)
        self.lines = sanitize.Lines(sanitize.TextTable(san, files=files))  # type: ignore[arg-type]

    def read(self) -> bool:
        """Take what is there; False at the end of the output."""
        data = os.read(self.r, 1 << 16)
        if self.files:
            self.files.again()  # a file that these lines come from was there before them
        lines = _LINE_ENDS.split(self.buf + data)
        self.buf = lines.pop()
        out = b"".join(map(self.shown, lines))
        if len(self.buf) > MAX_LINE:
            self.buf, self.long = b"", True  # the rest of this line goes too
        self.write(out)
        if not data:
            self.end()
        return bool(data)

    def end(self, goes_on: bool = False) -> None:
        """Pass on what is there of a line without its end, and the lines that wait. `goes_on`: a program in the
        background may still write the rest of that line. So it is kept, and judged whole when its end comes."""
        line, long = self.buf, self.long
        start = line
        if goes_on:
            try:
                start = self._sure(line)
            except Exception:  # noqa: BLE001 - fail closed on anything
                start = b""
        out = (self.shown(start) if start or long else b"") + self.rest() + (WAITS if start != line else b"")
        self.write(out)
        self.buf = b""
        if goes_on:
            self.buf, self.long, self.had = line, long, _LINE_ENDS.split(out)[-1]

    def _sure(self, line: bytes) -> bytes:
        """`line`, which has no end yet, without its last word when that may become an identifier; nothing of half a
        table's row."""
        text, table = line.decode("utf-8", "surrogateescape"), copy.copy(self.lines.text)
        now = table.line(text)
        table.places = self.lines.text.places  # not of a header that this line may be itself
        if table.half_row(text):
            return b""
        m = _LAST_WORD.search(text[-200:])
        word = m.group() if m else ""
        if not word or not now.endswith(word):  # masked already
            return line
        before = line[:len(line) - len(word.encode("utf-8", "surrogateescape"))]
        if len(text) > 20_000:  # to read it with each ending takes seconds
            return before
        for more in (*_ENDS, *(rest for start, rest in _BEGUN if start.search(text))):
            # a short number (`200`) counts only when its label makes it one: a rule of the user's may take any digits
            if not copy.copy(self.lines.text).line(text + more).startswith(now) and (
                    len(word) > 3 or table.san.clean(word + more) == word + more):
                return before
        return line

    def write(self, out: bytes) -> None:
        if out and self.had:
            out = out[len(self.had):] if out.startswith(self.had) else b"\n" + out
            self.had = b""
        while out:
            out = out[os.write(self.fd, out):]

    def shown(self, line: bytes) -> bytes:
        if self.long or len(line) > MAX_LINE:
            self.long = False
            return self.rest() + LONG
        text = line.decode("utf-8", "surrogateescape")
        body = text.rstrip("\r\n")
        if not body and text == "\r":
            return self.rest() + line
        return self.written(self.lines.feed(body, (line, text[len(body):])))

    def rest(self) -> bytes:
        return self.written(self.lines.rest())

    @staticmethod
    def written(ready: List[Tuple[Tuple[bytes, str], str, str]]) -> bytes:
        """The lines as they are passed on: one with nothing masked as it was written."""
        return b"".join(line if out in (body, inventory.unfolded(body)) else
                        (out + end).encode("utf-8", "surrogateescape") for (line, end), body, out in ready)


def _pump(outs: List[_Out], until: int = -1) -> None:
    """Pass the outputs on until each one ends, or until `until` (a file descriptor) can be read:
    then only what is there already."""
    while outs:
        waits = [left for left in (o.lines.left() for o in outs) if left is not None]
        ready = select.select([o.r for o in outs] + ([until] if until >= 0 else []), [], [],
                              min(waits) if waits else None)[0]
        for o in outs:
            if o.r not in ready and o.lines.left() == 0:
                o.write(o.rest())
        if until in ready:
            for _ in range(4):  # a pipe holds 64 KiB: more is from a program in the background
                ready = select.select([o.r for o in outs], [], [], 0)[0] if outs else []
                outs[:] = [o for o in outs if o.r not in ready or o.read()]
            return
        outs[:] = [o for o in outs if o.r not in ready or o.read()]


def _while_read(outs: List[_Out], step: Callable[[], object]) -> None:
    """`step()`. When nobody reads the output any more, close it: the command gets that error."""
    try:
        step()
    except OSError as exc:
        if exc.errno != errno.EPIPE:
            raise
        for o in outs:
            os.close(o.r)
        del outs[:]


def _run(command: str, san: "object", files: "tablefiles.Files") -> int:
    shell = os.environ.get("CLAUDE_CODE_SHELL") or "/bin/bash"
    one = os.fstat(1)[:3] == os.fstat(2)[:3]  # both go to one place: one pipe keeps their order
    pipes = [os.pipe() for _ in ([1] if one else [1, 2])]
    ended, wake = os.pipe()
    os.set_blocking(wake, False)  # before the fork: the command may end at once
    signal.set_wakeup_fd(wake)
    signal.signal(signal.SIGCHLD, lambda *_a: None)
    pid = os.fork()
    if pid == 0:
        try:
            os.dup2(pipes[0][1], 1)
            os.dup2(pipes[-1][1], 2)
            for s in (signal.SIGPIPE, signal.SIGXFSZ):
                signal.signal(s, signal.SIG_DFL)  # Python ignores them; the command must not
            os.execv(shell, [shell, "-c", command])
        finally:
            os._exit(127)
    for _r, w in pipes:
        os.close(w)
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, lambda n, _f: os.kill(pid, n))
    outs = [_Out(r, fd, san, files) for (r, _w), fd in zip(pipes, (1, 2))]
    status = None
    while status is None:
        _while_read(outs, lambda: _pump(outs, ended))
        got, st = os.waitpid(pid, os.WNOHANG if outs else 0)
        if got:
            status = st
        elif outs:
            os.read(ended, 64)  # another signal woke it
    _while_read(outs, lambda: [o.end(goes_on=True) for o in outs])  # the last line may have no end
    if outs and os.fork() == 0:
        # a program left in the background still holds the output: go on masking for it
        os.setsid()
        _while_read(outs, lambda: _pump(outs))
        os._exit(0)
    if os.WIFSIGNALED(status):  # end as the command did
        import resource
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        n = os.WTERMSIG(status)
        if n != signal.SIGKILL:
            signal.signal(n, signal.SIG_DFL)
        os.kill(os.getpid(), n)
        return 128 + n
    return os.WEXITSTATUS(status)


HELP = """usage: phiward shell-mask --locale LC_CTYPE -- COMMAND   (run by the file that `phiward install claude` writes)

Options:
  --locale LC_CTYPE  that variable as the command must see it, empty when it is not set (Python
                     may change it)
  -h, --help         show this help

Runs one shell command of a Claude Code session in bash and masks the identifiers in what it
prints. Claude Code starts it (env.CLAUDE_CODE_SHELL_PREFIX); you do not run it yourself. The exit
status is the command's own; 3 when the command did not run: the masks cannot be built, or it would make
Claude Code keep a file that holds an identifier (a plain `grep`: run it with `| cat` at its end).
"""


def main(argv: List[str]) -> int:
    if argv in (["-h"], ["--help"]):
        sys.stdout.write(HELP)
        return 0
    if len(argv) != 4 or argv[0] != "--locale" or argv[2] != "--":
        print("usage: phiward shell-mask --locale LC_CTYPE -- COMMAND", file=sys.stderr)
        return 2
    if argv[1]:  # Python itself changes it, in the C locale
        os.environ["LC_CTYPE"] = argv[1]
    else:
        os.environ.pop("LC_CTYPE", None)
    try:
        from phiward import config, filecheck, sanitize
        cfg = config.load(os.getcwd())
        san = sanitize.text_sanitizer(cfg)
        files = tablefiles.Files(tablefiles.words(argv[3]), os.getcwd(), values=True)  # before the command changes them
        why = filecheck.typed(argv[3], (cfg, san))
    except Exception as exc:  # noqa: BLE001 - fail closed on anything
        print("phiward: this command did not run: what it prints could not be checked for "
              f"identifiers ({type(exc).__name__}). The operator runs `phiward doctor` in a "
              "terminal.", file=sys.stderr)
        return 3
    if why:
        print(why, file=sys.stderr)
        return 3
    return _run(argv[3], san, files)
