"""`phiward setup`: first-time setup. It asks the operator questions and writes the user
config. The text users see is HELP below.

A prompt is safe here, unlike at run time, because nothing it answers is an approval of what
the agent asks for: the operator starts it in their own terminal, it writes only the user config
(which the agent cannot write once the guards are wired), and the result is a file the operator
reads before it is written and that `doctor` checks afterwards.
"""

import difflib
import os
import re
import shlex
import stat
import sys
import tempfile
import threading
import time
from typing import Tuple, Any, Callable, Dict, List, Optional, TextIO

from phiward import _toml, config, hidden, pathid, safeio

USAGE = ("usage: phiward setup [--from TEAM.toml]\n"
         "       phiward setup --first-run --root PATH [--root PATH]... [--remote HOST:/PATH]...\n"
         "       phiward setup --pictures ask|warn|block\n"
         "       phiward setup --bubblewrap-bundle FILE | --bubblewrap-from FILE\n")
HELP = USAGE + """
Options:
  --from FILE       start from a team template: a config file with shared settings (the
                    program list, packs, HPC hosts). Its settings fill in what your config does
                    not have; you see the whole file before anything is written
  --first-run       write the first user config without questions (see below)
  --root PATH       with --first-run: a protected root (a folder with protected data)
  --remote HOST:/PATH  with --first-run: a copy remote (a host and an absolute path prefix)
  --pictures ask|warn|block  what phiward does with a picture or a PDF, which it cannot check for
                    names and IDs: it asks you before Claude opens one (the default), only warns,
                    or lets none be opened or sent. It shows the change and writes it after a yes
  --bubblewrap-bundle FILE  on x86_64 Linux with internet: make ~/claude-env's bubblewrap and
                    socat into the file FILE (a bundle), for a node with no internet; it
                    prints the bundle's code
  --bubblewrap-from FILE  on the node with no internet: make ~/claude-env from the bundle FILE,
                    after you type its code
  -h, --help        show this help

`phiward setup` asks you questions and writes the user config. Run it in your own terminal,
never through an agent tool. It refuses to run without a terminal on stdin and stdout, and
the hook refuses it as an agent command.

It goes in 5 steps (Machine, on Linux; Config; Wiring; Broker; Summary), and each says what it
changes before it does. The Wiring step shows in a few lines what it changes in your user
settings (`?` shows the whole diff) and writes only after you type y: Enter is No. The summary
marks each step done, skipped or failed, with its next step, and ends with
`Next: exec $SHELL -l`. Colour and symbols only on a terminal with a UTF-8
locale; with NO_COLOR set, TERM=dumb or no terminal, plain text. Ctrl-C stops it, and it lists
what it wrote so far; so does an answer that ends it early.

On Linux it first says what works on this machine: Mode A, socat, the gateway, Mode B (launch)
and your launchers. When Claude Code's sandbox cannot work here (a bubblewrap that cannot hide a
socket, or none), it offers to make ~/claude-env with newer ones from conda-forge, without admin
rights (docs/setup.md); it downloads the pinned micromamba itself when it is missing (checked by
its sha256). When only socat is missing, it offers ~/claude-env with socat alone.
When a group may write your own bubblewrap folder, it offers one screen: ~/claude-env (the
default), `chmod -R go-w` on the folder, or accepting that group ([shell] group_writable_ok).
It puts ~/claude-env/sandbox-bin first on PATH in the start file of your login shell ($SHELL),
or says which file and why not; add the lines to another shell's start file yourself. A line
already there counts once setup can read it in a file nobody else can change.
After each fix it checks again, so a second problem is offered in the same run; after an
acceptance it checks only once the config is written, since that check runs the bubblewrap. When
~/claude-env is declined or cannot be made and the bubblewrap cannot hide a socket, it offers
[shell] old_bubblewrap, the last resort (the Docker and Kerberos sockets leave the sandbox's
lists on every Linux node of this home); on a node whose bubblewrap hides a socket, it offers to
remove that key. Such keys are written with your config, before the wiring. While Mode A is
still "no" (and old_bubblewrap is off), setup does not wire Claude Code (every shell command
would stop) and says which choices remain.
When ~/claude-env cannot be made because there is no internet here, it names the offline way:
`phiward setup --bubblewrap-bundle FILE` on a machine with internet (x86_64 Linux) makes a
bundle and prints its code; copy the file to your home folder on this node, then
`phiward setup --bubblewrap-from FILE` asks for the code, checks the file, and makes ~/claude-env
from it as the online way does. A bundle in a place a session can write (a project, a temp
folder) is refused (docs/hpc.md).
When the gateway cannot work here, it skips the gateway's questions and says so; your config
keeps what it has. It still asks how you use phiward and your protected folders.

When a user config with a program list exists (Linux) and a fix ran in this run, or Claude
Code's user wiring is out of date for the config, setup then asks once: keep your config as it
is, and only fix this machine? Yes asks no config question and writes no config (the Wiring
step then asks as usual); no asks every question. Otherwise (and when a check fails) it asks every question.

It then asks how you will use phiward: real patient data (a results folder inside your first
protected folder, the @genomics programs it finds on this PATH plus your own scripts folder,
no network; it names the ones it leaves out, and keeps an existing program list), made-up
data (open defaults; an existing program list stays as it is), or every setting (the
protected roots, patterns, write places, programs, network and copy remotes, one by one; an
empty program list gets the @genomics programs it finds, never any program). For real data and every setting, it also asks whether
the shell commands of Claude Code sessions may reach only hosts you list ([network]). Every
profile asks which rules mask subject and sample identifiers ([sanitize]): none ("none" is never
the default), the msk example pack, or your own patterns; with nothing to keep, Enter leaves it
for later (nothing recorded; doctor warns). Then, if you like, the HPC questions. Each answer is
checked as the config loader checks it; a refused answer is asked again. Then it shows the whole file and the difference from the old
one. It writes the file only after a yes (mode 0600; the old file is kept as `.bak`); after a
no, it names the next step. Other
sections of an existing file are kept. Its comments are not kept (the backup has them).

`phiward setup --first-run` writes the first config without questions. An agent may run it
to set phiward up with you:
- It works only when no user config exists yet. To change a config later, run
  `phiward setup` in your own terminal.
- It writes protected roots and copy remotes only. It never writes write places or network
  grants: those stay yours.
- Give at least one --root. Each root must be an absolute path (or start with ~/), exist,
  have no wildcard, and not be your home or a folder above it.
- Without a terminal, it refuses when PHIWARD_CONFIG, PHIWARD_SPOOL, XDG_CONFIG_HOME or
  XDG_CACHE_HOME is set. The first config must go to the default place.
"""
_REMOTE = re.compile(r"[A-Za-z0-9_.@-]+:/[^\s]*")


# ---- writing TOML (the config uses strings, lists of strings, whole numbers and true/false) ----

def _quote(v: str) -> str:
    """A TOML basic string: backslash and quote escaped, and every control character written as
    \\uXXXX, so a value can neither break the file nor move the cursor on the screen."""
    out = []
    for ch in v:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append("\\u%04x" % ord(ch))
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        return _quote(v)
    if isinstance(v, list):
        if not v:
            return "[]"
        return "[\n" + "".join(f"  {_value(x)},\n" for x in v) + "]"
    raise ValueError(f"cannot write a {type(v).__name__}")


def dump(data: Dict[str, Dict[str, Any]]) -> str:
    out = ["# phiward user config, written by `phiward setup`.",
           "# The agent cannot write this file. See docs/configuration.md for every key.", ""]
    for section in config.SCHEMA:
        body = data.get(section)
        if not body:
            continue
        out.append(f"[{section}]")
        for key, v in body.items():
            out.append(f"{key} = {_value(v)}")
        out.append("")
    return "\n".join(out)


# ---- checking one answer --------------------------------------------------------------------

def _expand(answer: str, home: str) -> str:
    """A path answer as every later load reads it (`~`, `$HOME`, `${HOME}`): one expander."""
    v = config._expand_root(answer, home)
    return os.path.normpath(v) if v.startswith("/") else v


def _command_path(answer: str, home: str) -> str:
    """A [broker] commands path as the loader reads it: `~/` only, never `$HOME`."""
    return os.path.join(home, answer[2:]) if answer.startswith("~/") else answer


def check_root(answer: str, home: str) -> str:
    """Why `answer` cannot be a protected root, or ""."""
    p = _expand(answer, home)
    if not p.startswith("/"):
        return "it must be absolute (or start with ~/)"
    if any(c in p for c in "*?["):
        return "it has a wildcard; give it as a pattern instead"
    if p == "/" or ".." in answer.split("/"):
        return "it must be below / and have no '..'"
    if not os.path.lexists(p):
        return "it does not exist (create it first: on Linux the agent shell refuses to run " \
               "while a root is missing)"
    real_home = os.path.realpath(home)
    if config.inside(real_home, os.path.realpath(p)):
        return "it is the home folder or above it (the agent could not work at all)"
    for g in config.guard_files():
        if config.inside(os.path.realpath(g), os.path.realpath(p)):
            return "it holds a phiward file or folder"
    return ""


def check_pattern(answer: str, home: str) -> str:
    p = _expand(answer, home)
    if not p.startswith("/"):
        return "it must be absolute (or start with ~/)"
    if not any(c in p for c in "*?["):
        return "it has no wildcard; give it as a root instead"
    if ".." in answer.split("/") or "$" in p:
        return "it may not hold '..' or a variable"
    from phiward import pathmatch
    return pathmatch.problem(p) or ""


def _root_covers(roots: List[str], host: str, folder: str) -> bool:
    """Whether a [remote] roots entry (bare, or tied to `host`) is `folder` or above it."""
    for entry in roots:
        h, r = config.split_remote_root(entry)
        r = os.path.normpath(r)
        if h in ("", host) and (folder == r or folder.startswith(r.rstrip("/") + "/")):
            return True
    return False


def _aliases(data: Dict[str, Dict[str, Any]]) -> List[str]:
    """The ssh aliases a config reaches: [remote] hosts and the hosts of [copy] remotes."""
    return sorted(set(data.get("remote", {}).get("hosts", [])) | {
        r.split(":", 1)[0] for r in data.get("copy", {}).get("remotes", []) if ":" in r})


def _offer_tie(ask: "Ask", data: Dict[str, Dict[str, Any]], reached: List[str],
               alias: str) -> None:
    """Before roots are added for `alias`, a second alias: [remote] roots that name no alias
    apply to every alias, so those of a config that reached one alias are offered to be tied
    to it (asked once a run; a no keeps them as they are)."""
    rm = data.get("remote", {})
    bare = [r for r in rm.get("roots", []) if not config.split_remote_root(r)[0]]
    if not bare or len(reached) != 1 or alias in reached:
        return
    reached.append(alias)  # asked once: the config now reaches two aliases
    ask.say(f"  These [remote] roots name no alias, so they would apply to {alias} too: "
            f"{', '.join(bare)}")
    if ask.yes(f"  Tie them to {reached[0]}, the cluster they were for?", True):
        rm["roots"] = [f"{reached[0]}:{r}" if r in bare else r for r in rm["roots"]]


def check_remote(answer: str) -> str:
    if not _REMOTE.fullmatch(answer) or ".." in answer.split(":", 1)[1].split("/"):
        return "it must look like host:/absolute/prefix, with no '..'"
    from phiward.copying import remote_prefix_problem
    return remote_prefix_problem(answer.split(":", 1)[1])


# ---- the dialogue ---------------------------------------------------------------------------

WIDTH = 80
PARTS = ("Machine", "Config", "Wiring", "Broker", "Summary")
# the marks of the summary and the steps, styled (colour and symbols) and plain (ASCII words)
_MARKS = {"styled": {"ok": "\x1b[32m\u2713\x1b[0m", "skip": "\u2013",
                     "fail": "\x1b[31m\u2717\x1b[0m", "dot": "\u00b7", "more": "\u2026",
                     "go": "\u203a"},
          "plain": {"ok": "ok", "skip": "-", "fail": "FAIL", "dot": "-", "more": "...", "go": ""}}


def _shown(text: str) -> str:
    """`text` as the terminal shows it: without its colour codes."""
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def style_for(stream: Any, env: Dict[str, str]) -> str:
    """"styled" (colour and symbols) only on a terminal, with NO_COLOR empty or unset, a TERM
    that is not dumb, and a locale that names UTF-8 (the first of LC_ALL, LC_CTYPE, LANG that is
    set); else "plain" (ASCII words). The locale, not the stream's encoding: Python turns the C
    locale into UTF-8 (PEP 538), so the encoding would say yes on a terminal that cannot show
    the symbols."""
    try:
        tty = bool(stream.isatty())
    except (AttributeError, ValueError):
        tty = False
    if not tty or env.get("NO_COLOR") or env.get("TERM", "") == "dumb":
        return "plain"
    loc = next((env[k] for k in ("LC_ALL", "LC_CTYPE", "LANG") if env.get(k)), "")
    return "styled" if re.search(r"utf-?8", loc, re.I) else "plain"


class Ask:
    def __init__(self, fin: TextIO, fout: TextIO, style: str = "plain"):
        self.fin, self.fout = fin, fout
        self.style = style if style in _MARKS else "plain"

    def mark(self, kind: str) -> str:
        return _MARKS[self.style][kind]

    def wrap(self, msg: str, hang: int = 0) -> List[str]:
        """`msg` wrapped to 80 columns, line by line: a wrapped line keeps its indent (a numbered
        item hangs under its text; `hang` sets the column); a word longer than a line (a path)
        is never broken, nor a command in backticks."""
        out: List[str] = []
        for ln in msg.split("\n"):
            if len(_shown(ln)) <= WIDTH:
                out.append(ln)
                continue
            m = re.match(r"\s*(\d+\. |- )?", ln)
            # a command in backticks stays on one line, to be copied whole
            kept = re.sub(r"`[^`]*`", lambda c: c.group(0).replace(" ", "\0"), ln)
            indent = " " * (hang or m.end())
            cur, gap = "", ""
            for tok in re.findall(r" +|[^ ]+", kept):
                if tok.startswith(" "):
                    gap = tok  # the spaces before the next word (an aligned row keeps them)
                    continue
                if cur.strip() and len(_shown(cur + gap + tok)) > WIDTH:
                    out.append(cur.replace("\0", " "))
                    cur, gap = indent, ""
                cur, gap = cur + gap + tok, ""
            out.append(cur.replace("\0", " "))
        return out

    def say(self, msg: str = "") -> None:
        """Prose: wrapped to 80 columns."""
        self.fout.write("\n".join(self.wrap(msg)) + "\n")
        self.fout.flush()

    def code(self, msg: str) -> None:
        """Lines to copy or read as they are (commands, the config file, a diff): never wrapped."""
        self.fout.write(msg + "\n")
        self.fout.flush()

    def header(self, part: str) -> None:
        """The title of one of setup's fixed parts: `Step N of 5 · NAME`."""
        text = f"Step {PARTS.index(part) + 1} of {len(PARTS)} {self.mark('dot')} {part}"
        self.say("")
        self.code(f"\x1b[1m{text}\x1b[0m" if self.style == "styled" else text)

    def timed(self, what: str, run: Callable[[], Any]) -> Tuple[Any, float]:
        """`run()` with a line that says what runs; styled, a thread counts the time on that line
        while it runs (it is stopped, and the line cleared, on every way out). (its result, the
        seconds it took)."""
        start = time.monotonic()
        stop = threading.Event()
        tick: Optional[threading.Thread] = None
        if self.style == "styled":
            def count() -> None:
                while not stop.wait(1):
                    n = int(time.monotonic() - start)
                    self.fout.write(f"\r{self.mark('go')} {what} {self.mark('more')} "
                                    f"{n // 60}:{n % 60:02d}")
                    self.fout.flush()
            self.fout.write(f"{self.mark('go')} {what} {self.mark('more')}")
            self.fout.flush()
            tick = threading.Thread(target=count, daemon=True)
            tick.start()
        else:
            self.say(f"{what} ...")
        try:
            return run(), time.monotonic() - start
        finally:
            stop.set()
            if tick is not None:
                tick.join()
                self.fout.write("\r\x1b[K")
                self.fout.flush()

    def line(self, prompt: str) -> str:
        lines = self.wrap(prompt.rstrip(" "))
        self.fout.write("\n".join(lines) + (" " if prompt.endswith(" ") else ""))
        self.fout.flush()
        got = self.fin.readline()
        if not got:
            raise EOFError
        return got.strip()

    def items(self, lines: List[str], hang: int = 0) -> None:
        """A list (choices, entries): each item wrapped, hanging under its text."""
        self.fout.write("".join(ln + "\n" for x in lines for ln in self.wrap(x, hang)))
        self.fout.flush()

    def yes(self, question: str, default: bool = False) -> bool:
        hint = "[Y/n]" if default else "[y/N]"
        while True:
            a = self.line(f"{question} {hint} ").lower()
            if not a:
                return default
            if a in ("y", "yes", "n", "no"):
                return a.startswith("y")
            self.say("  Type y or n.")

    def many(self, title: str, help_: str, have: List[str],
             check: Callable[[str], str]) -> List[str]:
        """A list, one answer per line; an empty line ends it. Each answer is checked."""
        self.say("")
        self.code(title)
        self.say(help_)
        out = list(have)
        if out:
            self.code(f"  Now: {len(out)} entr{'y' if len(out) == 1 else 'ies'}:")
            self.code("".join(f"    {v}\n" for v in out).rstrip("\n"))
            if self.yes("  Remove all of these and start again? (No keeps them)"):
                out = []
        while True:
            a = self.line("  Add one (an empty line, or `none`, ends the list) > ")
            if not a or a.strip().lower() in ("n", "no", "none", "skip", "done"):
                return out
            why = check(a)
            if why:
                self.say(f"  Refused: {why}. Try again.")
                continue
            if a in out:
                self.say("  Already in the list.")
                continue
            out.append(a)


_SYSTEM_BIN = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")


def home_of(env: Dict[str, str]) -> str:
    return pathid.home(env)


def approval(lines: List[str], home: str, before: bool) -> "Tuple[List[str], bool, int, int]":
    """How setup shows the programs to approve: (the lines, each program in the home folder that
    shadows a system program of the same name marked; the question's default; how many are
    found; how many are not installed). The default is Yes only on a first approval with nothing
    changed and nothing shadowing a system program: a changed or shadowing program is what the
    question is there to catch."""
    shown: List[str] = []
    shadows = False
    found = missing = 0
    h = os.path.realpath(home).rstrip("/") + "/"
    for x in lines:
        path = x.split("  ", 1)[0]
        if x.endswith("(not installed)"):
            missing += 1
            continue
        found += 1
        name = os.path.basename(path)
        hit = next((os.path.join(b, name) for b in _SYSTEM_BIN
                    if os.path.realpath(path).startswith(h) and os.path.isfile(os.path.join(b, name))),
                   "")
        if hit:
            shadows = True
            x += f"  (shadows {hit})"
        shown.append(x)
    changed = any(x.endswith("(changed)") for x in lines)
    return shown, not before and not changed and not shadows, found, missing


def _make_results(folder: str, check: Callable[[str], str]) -> str:
    """Make the results folder that was missing when the answer was checked; why it is
    refused, or "". Setup must make it itself (one that is there now was made by another
    program), it must be a folder of the operator's, and the answer's check must still pass
    (a link put on the way since then fails it)."""
    try:
        os.mkdir(folder, 0o700)
    except FileExistsError:
        return "something made it after your answer"
    except OSError as exc:
        return f"it cannot be made ({type(exc).__name__})"
    real = os.path.realpath(folder)
    _WRITES.append(f"made a folder at {real}")
    if real != folder:
        return f"a link is on its path (it was made at {real})"
    try:
        st = os.lstat(folder)
    except OSError as exc:
        return f"it cannot be read ({type(exc).__name__})"
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        return "what is there now is not a folder of yours"
    return check(folder)


def _same_account(got: Optional[Tuple[str, str]], login: str, user: str) -> bool:
    """Whether ssh's (HostName, User) is the answered one (ssh folds the case of HostName)."""
    return bool(got) and got[0].lower() == login.lower() and got[1] == user


def _check_ssh(ask: "Ask", file: str, alias: str, login: str, user: str, own: bool) -> None:
    """Whether phiward's ssh config sends `alias` to the HostName and User the operator
    answered, as ssh reads it (`ssh -G`). If not, say where it goes; fix phiward's own file
    after a yes (an entry first in the file wins in ssh), else give the lines to put first.
    The fix goes in place only once ssh reads the answers from it, and only over the file as
    it was read here (`safeio.replace_checked`)."""
    from phiward import remote
    try:  # the file the repair would replace, read before ssh reads it
        seen: Optional[bytes] = safeio.snapshot(file) if own else None
        why_not = ""
    except OSError as exc:
        seen, why_not = None, f"it is not a plain file of yours ({exc})"
    got = remote.ssh_identity(file, alias, confined=False)
    if _same_account(got, login, user):
        return
    # `Host *` after the answers: options above any Host line still apply to every other host
    fix = f"Host {alias}\n  HostName {login}\n  User {user}\nHost *\n"
    if got is None:
        cmd = shlex.join([remote._ssh() or "ssh", "-G", "-F", file, "--", alias])
        ask.say(f"Could not check phiward's ssh config {file} with `ssh -G` (run `{cmd}` to see "
                "why). Copies and remote runs go where it says; put these lines first in it:")
        ask.code("\n".join("    " + x for x in fix.splitlines()))
        return
    ask.say(f"phiward's ssh config {file} sends {alias} to {got[1]}@{got[0]}, not to "
            f"{user}@{login} as you answered: copies and remote runs would go there.")
    if own and seen is None:
        ask.say(f"Not changed: {why_not or 'it is not there'}.")
    elif own and ask.yes(f"Put your answers first in {file}?", True):
        def check(new: str) -> str:
            got = remote.ssh_identity(new, alias, confined=False)
            return "" if _same_account(got, login, user) else \
                "ssh does not read your answers from the changed file"
        try:
            _doing(f"change {file}", lambda: safeio.replace_checked(
                file, seen, fix.encode("utf-8") + b"\n" + seen, check=check, backup=True))
        except safeio.Changed:
            ask.say(f"Not changed: {file} changed since setup read it.")
        except safeio.CheckFailed as exc:
            ask.say(f"Not changed: {exc}.")
        except Exception as exc:  # noqa: BLE001 - said, with the lines to put there
            ask.say(f"Not changed ({type(exc).__name__}).")
        else:
            _WRITES.append(f"changed phiward's ssh config {file} (the old file is in .bak)")
            _done(ask, f"Changed phiward's ssh config: {file} (the old file is in .bak)")
            ask.say(_CLOSE_OLD.format(alias=alias))
            return
    ask.say(f"Fix: put these lines first in {file}:")
    ask.code("\n".join("    " + x for x in fix.splitlines()))
    ask.say(_CLOSE_OLD.format(alias=alias))


# a shared connection keeps the account it logged in with, whatever the ssh config says now
_CLOSE_OLD = ("A shared connection to {alias} that is still open keeps the account it logged in "
              "with. If its ControlPath has %C, %h or %r, the socket was named for that account "
              "(`ls ~/.ssh` shows it): close it by that socket, `ssh -S OLD-SOCKET -O exit "
              "{alias}`, then log in again (docs/hpc.md).")


def _read_existing(path: str) -> Dict[str, Dict[str, Any]]:
    if not os.path.isfile(path):
        return {}
    raw, _ = _toml.load_file(path)
    return {s: dict(b) for s, b in raw.items() if isinstance(b, dict)}


def _write(path: str, text: str, seen: Optional[bytes]) -> None:
    """Write the config `text` over `seen`, the file as setup read it and showed its changes
    (None: there was none); the file before is kept as `.bak`. safeio.Changed when another
    program wrote it since."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    safeio.replace_checked(path, seen, text, backup=True)


CHANGED = ("Not written: {path} changed since setup read it (another program or another setup "
           "run wrote it). Run `(cd ~ && phiward setup)` again to see its changes.")


# what a team template may set: shared, non-grant settings. Never a write place, the network,
# a copy remote, an ssh config, names files, pack files by path, environment to pass on.
# [remote] roots also bound where a push may land, but only within the user's own copy remotes
TEAM_KEYS = {("broker", "commands"), ("sanitize", "packs"), ("remote", "hosts"),
             ("remote", "commands"), ("remote", "roots"), ("protected_paths", "patterns"),
             ("protected_paths", "snapshot_names"), ("copy", "push_limit_gib"),
             ("sanitize", "inventory_limit"), ("broker", "max_output_lines")}


def _in_project(path: str) -> bool:
    """Whether a file sits where an agent may have written it: in the current folder, or in a
    folder with `.git`, `.claude` or `.phiward.toml` above it."""
    here = os.path.realpath(os.getcwd())
    if path == here or path.startswith(here.rstrip("/") + "/"):
        return True
    # a folder the agent's sandbox may write in every project (its allowWrite, the spool)
    from phiward import claude_settings, pathid
    for w in claude_settings.agent_writable_anywhere(pathid.home()):
        r = os.path.realpath(w)
        if path == r or path.startswith(r.rstrip("/") + "/"):
            return True
    d = os.path.dirname(path)
    while d and d != "/":
        if any(os.path.lexists(os.path.join(d, n)) for n in (".git", ".claude", ".phiward.toml")):
            return True
        d = os.path.dirname(d)
    return False


def _team_problem(raw: Dict[str, Any]) -> str:
    """Why a team template cannot be used, or "": every value of the type the config expects,
    no control characters, limits only lower than the defaults, no paths in the program list."""
    limits = {("broker", "max_output_lines"): config.Config().max_output_lines,
              ("copy", "push_limit_gib"): config.Config().push_limit_gib,
              ("sanitize", "inventory_limit"): config.Config().inventory_limit}
    for sec, keys in raw.items():
        for k, v in keys.items():
            want = config.SCHEMA[sec][k]
            ok = {"list": isinstance(v, list) and all(isinstance(x, str) for x in v),
                  "bool": isinstance(v, bool), "str": isinstance(v, str),
                  "int": isinstance(v, int) and not isinstance(v, bool)}.get(want, False)
            if not ok:
                return f"{sec}.{k} must be a {want}" + (" of strings" if want == "list" else "")
            for x in (v if isinstance(v, list) else [v]):
                if isinstance(x, str) and any(not c.isprintable() for c in x):
                    # a control character, or one that turns text around (U+202E)
                    return (f"{sec}.{k} holds a control character or another character "
                            "that is not printable")
            if (sec, k) in limits and v > limits[(sec, k)]:
                return f"{sec}.{k} may only be lower than the default ({limits[(sec, k)]})"
            if (sec, k) == ("broker", "commands") and any("/" in x for x in v):
                return ("broker.commands names a place (a path); your own scripts are yours to "
                        "add")
    return ""


PROFILES = ("Real patient data (recommended): a results folder, a list of programs, no network",
            "Made-up data, to try phiward: any program may run, no network",
            "Choose every setting yourself")


def _merge_team(data: Dict[str, Dict[str, Any]], team: Dict[str, Dict[str, Any]]) -> int:
    """A team template's settings, added where the operator's own config has none (lists are
    joined). Returns how many keys it set."""
    n = 0
    for sec, keys in team.items():
        if not isinstance(keys, dict):
            continue
        mine = data.setdefault(sec, {})
        for k, v in keys.items():
            if k not in mine:
                mine[k] = v
                n += 1
            elif isinstance(v, list) and isinstance(mine[k], list):
                extra = [x for x in v if x not in mine[k]]
                if extra:
                    mine[k] = list(mine[k]) + extra
                    n += 1
    return n


def _ask_subjects(ask: Ask, san: Dict[str, Any], profile: int) -> None:
    """Which rules mask subject and sample identifiers ([sanitize]): a record that there are none,
    the msk example pack, or the operator's own patterns. "None" is never the default: it is
    typed each time. With nothing to keep, Enter leaves it for later: nothing is recorded (a
    none record goes), and doctor warns as before setup. Setup keeps genomics in any pack list
    it writes."""
    packs = list(san.get("packs", []))
    if "msk" in packs:
        current = "2"
    elif san.get("patterns") or san.get("names_from") or any("/" in p for p in packs):
        current = "3"
    else:
        current = ""
    ask.say("")
    ask.code(("8. " if profile == 3 else "") + "Subject and sample identifiers ([sanitize])")
    ask.say("  The gateway masks names under your protected roots; the genomics pack also masks "
            "sequence file names, read names and loci. A subject or sample ID inside a file, or "
            "outside the roots, is masked only by a rule for its form.")
    ask.items(['  1. My data holds no such IDs beyond the names under the roots (setup records '
               'it: subjects = "none")',
               "  2. Add the msk pack: one institution's forms (P-0000000-T01-IM6, C-ABC123, "
               "s_C_..., AB123456-T, Donor...). An example; copy it for another institution",
               "  3. Give my own rules now ([sanitize] patterns)"])
    while True:
        a = ask.line("  Choose 1, 2 or 3" + (f" [{current}]" if current else " (Enter: later)")
                     + " > ") or current
        if a in ("1", "2", "3", ""):
            break
        ask.say("  Type 1, 2 or 3.")
    if not a:
        ask.say("  Not set: once you have protected roots, phiward doctor warns until you choose. "
                "Run `phiward setup` again, or see docs/configuration.md ([sanitize]).")
    if a == "1":
        san["subjects"] = "none"
    else:
        san.pop("subjects", None)
    if a == "2" and "msk" not in packs:
        packs.append("msk")
    if a == "3":
        from phiward.sanitize import SanitizerError, parse_rule

        def check(rule: str) -> str:
            try:
                parse_rule(rule, "the rule")
            except SanitizerError as exc:
                return str(exc)
            return ""
        san["patterns"] = ask.many(
            "  Your identifier rules ([sanitize] patterns)",
            "  One per line: REGEX => <PLACEHOLDER>, for example \\bPT-\\d{6}\\b => <SAMPLEID>. "
            "An index file of names ([sanitize] names_from) is added by hand: "
            "docs/configuration.md.",
            list(san.get("patterns", [])), check)
        if not san["patterns"] and not san.get("names_from"):
            ask.say("  No rule given: phiward doctor warns until you add one.")
    if packs and "genomics" not in packs:
        packs.insert(0, "genomics")  # a list without it would turn the default pack off
    if packs:
        san["packs"] = packs


# ~/claude-env/sandbox-bin, once this run of setup has it ready and on PATH in the start file
_FIXED: List[str] = []
_MADE: List[bool] = []  # this run of setup made ~/claude-env
_READY: List[bool] = []  # ~/claude-env is ready (made now or before, or found with its PATH line)
_FAILED: List[bool] = []  # making ~/claude-env failed in this run (offline, for one)
# [shell] keys this run's answers set (a value) or remove (None), written with the config
_PENDING: Dict[str, Any] = {}
# what this run of setup wrote so far, for the stop message (Ctrl-C, the end of input)
_WRITES: List[str] = []


def _doing(what: str, run: Callable[[], Any]) -> Any:
    """`run()`, a step that writes; a stop (Ctrl-C) during it goes into the stop list, as it may
    have written in part."""
    try:
        return run()
    except KeyboardInterrupt:
        _WRITES.append(f"began to {what}, and was stopped during it (it may be done in part)")
        raise


def _nothing_more(ask: Ask) -> None:
    """An early end of setup: what this run wrote before it (`_WRITES`), or that it wrote
    nothing."""
    if not _WRITES:
        ask.say("Nothing was written.")
        return
    ask.say("Nothing more was written. Before this, setup:")
    ask.items([f"  - {w}" for w in _WRITES], hang=4)


def _done(ask: Ask, text: str) -> None:
    """One thing setup did, with its mark."""
    ask.items([f"{ask.mark('ok')} {text}"], hang=len(_shown(ask.mark("ok"))) + 1)


def _tell(ask: Ask, kind: str, text: str) -> None:
    """A result (claude_env's): its first line with a mark (ok, fail), its prose lines wrapped,
    its indented lines (commands) as they are."""
    first = True
    for ln in text.split("\n"):
        if ln.startswith("  "):
            ask.code(ln)
        else:
            ask.say(f"{ask.mark(kind)} {ln}" if first and kind else ln)
        first = False


def _offer_fix(ask: Ask, row: Any, env: Dict[str, str]) -> Optional[bool]:
    """When Mode A is no because the bubblewrap here cannot hide a socket or there is none,
    offer to make ~/claude-env (claude_env), then the PATH line. None: nothing to offer; True:
    the env is ready."""
    from phiward import machine
    if _FAILED or not _env_here() or row is None or row.step == machine.NO_STEP_ARM or not (
            row.answer == "no" and (machine.is_no_step(row.step) or
                                    row.step == machine.NEEDS_STEP)):
        return None  # (making the env failed in this run already: not offered again)
    ask.say("")
    ask.say("setup can fix this: it makes ~/claude-env with a bubblewrap that can hide a socket, "
            "and socat, from conda-forge, no admin rights needed (up to 15 MB, a minute or two). "
            "Each file is checked against the sha256 phiward pins.")
    return ask.yes("Fix it now?", True) and _make_env(ask, env)


def _env_here() -> bool:
    """Whether setup can make ~/claude-env on this machine (x86_64 only: `claude_env.make`)."""
    return hidden.arch() == "x86_64"


def _system_runs(row: Any) -> bool:
    """Whether Mode A is no because Claude Code runs the system's bubblewrap, on a machine where
    setup can make ~/claude-env: its bubblewrap would not run, its socat would."""
    from phiward import machine
    return row is not None and row.step == machine.NO_STEP_ARM and _env_here()


def _offer_socat(ask: Ask, mode_a: Any, socat: Any, env: Dict[str, str]) -> Optional[bool]:
    """When Mode A is yes and there is no socat on its PATH, offer `~/claude-env` with socat
    only; also when Mode A is no and that env is no fix for it (`_system_runs`). Another no:
    `_offer_fix`'s env holds socat already. unknown: nothing to offer."""
    if mode_a is None or socat is None or socat.answer != "no" or not (
            mode_a.answer == "yes" or _system_runs(mode_a)):
        return None
    ask.say("")
    ask.say("setup can fix this: it makes ~/claude-env with socat from conda-forge, no admin "
            "rights needed (up to 15 MB, a minute or two; each file checked by its pinned "
            "sha256). Your bubblewrap stays the one Claude Code runs.")
    return ask.yes("Add socat now?", True) and _make_env(ask, env, only_socat=True)


def _make_env(ask: Ask, env: Dict[str, str], only_socat: bool = False) -> bool:
    """Make ~/claude-env (claude_env.make), then offer the PATH line. True when something
    changed: the env made now, or its PATH line added."""
    from phiward import claude_env
    home = claude_env.account_home()
    got: List[bool] = []

    def build() -> Any:
        """make; when the pinned micromamba is missing, download it (the same yes) and make."""
        r = claude_env.make(home, only_socat=only_socat)
        if r.fetch:
            stop = claude_env.fetch(home)
            if stop is not None:
                return stop
            got.append(True)
            _WRITES.append(f"downloaded micromamba to {claude_env.tool_path(home)}")
            r = claude_env.make(home, only_socat=only_socat)
        return r
    r, _secs = _doing("make ~/claude-env", lambda: ask.timed("Making ~/claude-env", build))
    if got:
        ask.say(f"{ask.mark('ok')} Downloaded micromamba {claude_env.MICROMAMBA_VERSION} (its "
                "sha256 checked).")
    _tell(ask, "ok" if r.ok else "fail", r.text)
    made = r.text.startswith("Made")  # placed, also when a step after it failed
    if made:
        _WRITES.append("made ~/claude-env")
    if not r.ok:
        _FAILED.append(True)
        return False
    _READY.append(True)
    if made:
        _MADE.append(True)
    shell = env.get("SHELL", "")
    if ask.yes("Put ~/claude-env/sandbox-bin first on PATH in your start file?", True):
        done, text = _doing("add the PATH line",
                            lambda: claude_env.add_path_line(home, shell, env))
        _tell(ask, "", text)
        if done and text.startswith("Added"):
            _WRITES.append("added the PATH line to "
                           + (claude_env.start_file(home, shell, env) or "your start file"))
        if done:  # the wiring then judges the PATH the next shell has
            _FIXED.append(claude_env.sandbox_bin(home))
            return True
    else:
        ask.say("Before you start Claude Code, put ~/claude-env/sandbox-bin first on PATH, for "
                "example with:")
        ask.code("  " + claude_env.path_line(shell))
    return made  # an env that was there already, with no new PATH line: nothing changed


def _offer_group(ask: Ask, row: Any, env: Dict[str, str]) -> Optional[bool]:
    """When Mode A is unknown only because a group may write the operator's own bubblewrap
    folder, one screen: make ~/claude-env (the default), `chmod -R go-w`, or accept the groups
    the refusal names (`row.groups`; `[shell] group_writable_ok`, written with the config, and
    counted only once it is written: `_finish`). When the env cannot be made, the screen comes
    again without it. True when a fix ran (the env, no group may write the folder after the chmod, or
    the groups accepted)."""
    from phiward import claude_env
    m = re.search(r"`chmod -R go-w (/[^`]+)`", (row.step or "") if row else "")
    if row is None or row.answer != "unknown" or not m:
        return None
    prefix = m.group(1)
    try:
        st = os.stat(prefix)
    except OSError:
        return None
    if st.st_uid != os.getuid():
        return None
    groups = tuple(getattr(row, "groups", ()) or ())
    choices = (["1"] if _env_here() else []) + ["2"] + (["3"] if groups else [])
    while True:
        a = _group_screen(ask, prefix, groups, choices)
        if a == "n":
            return False
        if a != "1":
            break
        if _make_env(ask, env):
            return True
        if not _FAILED:
            return False
        choices.remove("1")  # it cannot be made here now: the other ways
    if a == "3":
        entries = [f"{g}:{os.path.realpath(prefix)}" for g in groups]
        _PENDING.setdefault("group_writable_ok", [])
        _PENDING["group_writable_ok"] += [e for e in entries
                                          if e not in _PENDING["group_writable_ok"]]
        ask.say(f"Noted: [shell] group_writable_ok gets {', '.join(entries)}; it is written "
                "with your config. setup runs that bubblewrap only after the write.")
        return True
    left = _doing(f"remove group write in {prefix}",
                  lambda: claude_env.remove_group_write(prefix))
    if left:
        _WRITES.append(f"removed group write in {prefix} in part ({len(left)} place(s) left)")
        ask.say(f"setup could not change {len(left)} place(s) in {prefix}, for example "
                f"{left[0]} (another account's, a link, or one it cannot read). Making the env "
                "again with setup is the clean way.")
        return False
    _WRITES.append(f"removed group write in {prefix}")
    ask.say(f"Done: no group may write {prefix} now.")
    return True


def _group_screen(ask: Ask, prefix: str, groups: Tuple[str, ...], choices: List[str]) -> str:
    """The group-write screen with the ways in `choices`; the answer ("n" for none)."""
    ask.say("")
    ask.say(f"A group may write {prefix}, which holds the bubblewrap that confines your shell. "
            "Choose:")
    ask.items((["  1. make ~/claude-env with a bubblewrap only you can write, from conda-forge "
                "(a minute or two; the clean way)"] if "1" in choices else []) +
              [f"  2. run `chmod -R go-w {prefix}` now (`chmod` cannot undo a change a group "
               "member already made)"] +
              ([f"  3. accept it: a member of group {' or '.join(groups)} could change that "
                "bubblewrap ([shell] group_writable_ok in your user config)"]
               if "3" in choices else []))
    names = ", ".join(choices[:-1]) + " or " + choices[-1]
    default = "1" if "1" in choices else "n"  # never a change the operator did not choose
    while True:
        a = (ask.line(f"Choose {names}, or n for none [{default}] > ") or default).lower()
        if a in choices or a == "n":
            return a
        ask.say(f"  Type {names} or n.")


def _offer_old(ask: Ask, row: Any) -> None:
    """After ~/claude-env was declined, could not be made or is no fix (`_system_runs`), and the
    bubblewrap here cannot hide a socket (never when there is none): `[shell] old_bubblewrap`,
    the last resort, where it counts (`hidden.sockets_blocked`)."""
    from phiward import hidden, machine
    if row is None or row.answer != "no" or not machine.is_no_step(row.step) or \
            not hidden.sockets_blocked():
        return
    ask.say("")
    if _FAILED and _env_here() and not _system_runs(row):  # elsewhere setup makes no env at all
        ask.say("First choice: run `phiward setup` on a node with internet that shares this "
                "home; ~/claude-env made there works here too.")
        ask.say("")
    ask.say("The last resort is [shell] old_bubblewrap: on every Linux node of this home, only "
            "Claude Code's filter for new Unix sockets then keeps shell commands from the Docker "
            "and Kerberos sockets, until the admins update bubblewrap.")
    if ask.yes("Set [shell] old_bubblewrap = true?", False):
        _PENDING["old_bubblewrap"] = True


def _offer_drop_old(ask: Ask, row: Any) -> None:
    """Where `[shell] old_bubblewrap` counts and this node's bubblewrap hides a socket: offer to
    remove the key (another node of this home may still need it)."""
    ask.say("")
    ask.say("This node's bubblewrap hides a socket, and [shell] old_bubblewrap is on. Remove it "
            "once every node you use with this home says yes here.")
    if ask.yes("Remove [shell] old_bubblewrap?", False):
        _PENDING["old_bubblewrap"] = None


def _apply_pending(data: Dict[str, Dict[str, Any]]) -> None:
    """Put this run's `[shell]` answers into the config data."""
    sh = data.setdefault("shell", {})
    if "old_bubblewrap" in _PENDING:
        if _PENDING["old_bubblewrap"] is None:
            sh.pop("old_bubblewrap", None)
        else:
            sh["old_bubblewrap"] = True
    have = list(sh.get("group_writable_ok", []))
    new = [e for e in _PENDING.get("group_writable_ok", []) if e not in have]
    if new:
        sh["group_writable_ok"] = have + new
    if not sh:
        del data["shell"]


def _old_counts(data: Dict[str, Dict[str, Any]]) -> bool:
    """Whether `[shell] old_bubblewrap` counts with this run's answers (`hidden.old_bubblewrap`)."""
    from phiward import hidden
    on = _PENDING.get("old_bubblewrap", bool((data.get("shell") or {}).get("old_bubblewrap")))
    return bool(on) and hidden.sockets_blocked()


def _blocked(row: Any, old: bool) -> bool:
    """Mode A is no: wired, every shell command would stop. Not when `old` (old_bubblewrap
    counts) and the bubblewrap here only cannot hide a socket."""
    from phiward import machine
    return row is not None and row.answer == "no" and not (old and machine.is_no_step(row.step))


def _check_again(home: str, first: str = "") -> Tuple[Any, Any]:
    """Mode A and socat with the folder `first` first on PATH (none: the PATH as it is), as
    `preview_wiring()` gives it to install; the PATH is put back after."""
    from phiward import machine
    old = os.environ.get("PATH")
    if first:
        os.environ["PATH"] = first + os.pathsep + (old or "")
    try:
        row = machine.mode_a("", home)
        return row, machine.socat("", home, row.answer if row else None)
    finally:
        if old is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = old


def _found_path_line(env: Dict[str, str]) -> str:
    """The start file, when setup's ~/claude-env is there (its record matches) and that file
    holds the PATH line (read only, in a file nobody else can change): a new shell has
    ~/claude-env/sandbox-bin first, so it counts as fixed (`_FIXED`). Else "". Not where setup
    cannot make the env."""
    from phiward import claude_env
    if not _env_here():
        return ""
    home = claude_env.account_home()
    f = claude_env.path_line_file(home, env.get("SHELL", ""), env)
    if not f:
        return ""
    _FIXED.append(claude_env.sandbox_bin(home))
    _READY.append(True)
    return f


def _offer_one(ask: Ask, row: Any, so: Any, env: Dict[str, str], offered: List[str]) -> bool:
    """The first offer that fits and was not made yet in this run. True when its fix ran."""
    for kind in ("env", "group", "socat"):
        if kind in offered:
            continue
        fixed = (_offer_fix(ask, row, env) if kind == "env" else
                 _offer_group(ask, row, env) if kind == "group" else
                 _offer_socat(ask, row, so, env))
        if fixed is not None:
            offered.append(kind)
            return fixed
    return False


def _show_rows(ask: Ask, lines: List[str]) -> None:
    """machine.render's rows: a row's name and answer as they are, its text wrapped. A step that
    sends the operator to `phiward setup` is left out: this is it."""
    for ln in lines:
        if ln.lstrip().startswith("Next: the operator runs `phiward setup`"):
            continue
        if ln.startswith("  ") and not ln.startswith("      "):
            ask.code(ln)
        else:
            ask.say(ln)


def _machine(ask: Ask, home: str, env: Dict[str, str],
             data: Optional[Dict[str, Dict[str, Any]]] = None) -> Tuple[Any, Any, Any, bool]:
    """setup's first screen (Linux) and its offers. After each fix that ran, Mode A and socat
    are checked again, so a second problem is offered in the same run. Each offer is made at
    most once; a no or a failure ends the offers. Then, from the config `data`: after a declined
    or failed ~/claude-env, `[shell] old_bubblewrap`; where it counts and the probe says yes,
    its removal. After an accepted group no check runs here: `_finish` checks after the write.
    Returns the last Mode A row, the gateway's and the launchers', and whether a fix ran."""
    from phiward import claude_env, install, machine
    folder = install.claude_folder_lines()  # before anything reads `claude --version`
    _WRITES.extend(ln for ln in folder if ln.startswith("made "))  # a chmod: the stop's list
    found = _found_path_line(env)
    row, so = _check_again(home, _FIXED[0] if found else "")
    gw, la = machine.gateway(), machine.launchers()
    ask.header("Machine")
    if found:
        ask.say(f"Your start file {found} puts ~/claude-env/sandbox-bin first on PATH, so setup "
                "checks with the PATH a new shell has.")
    _show_rows(ask, machine.render([row, so, gw, machine.mode_b(gw, la), la]))
    for ln in folder:
        ask.say(ln)
    offered: List[str] = []
    fixed = False
    for _round in range(3):
        if not _offer_one(ask, row, so, env, offered):
            break
        fixed = True
        if _PENDING.get("group_writable_ok"):  # a check runs that bubblewrap: after the write
            break
        if _READY and not _FIXED:  # the env, tested with the PATH a new shell will need
            row, so = _check_again(home, claude_env.sandbox_bin(claude_env.account_home()))
            ask.say("")
            ask.say("Checked again after the fix, with ~/claude-env/sandbox-bin first on PATH:")
            _show_rows(ask, machine.render([row, so])[1:])
            ask.say("The PATH line is still to be added to your start file (see above). Without "
                    "it a new shell does not get ~/claude-env first, so setup judges the PATH as "
                    "it is now.")
        else:
            row, so = _check_again(home, _FIXED[0] if _FIXED else "")
            ask.say("")
            ask.say("Checked again after the fix:")
            _show_rows(ask, machine.render([row, so])[1:])
    if _READY and not _FIXED:  # what the wiring judges: the PATH a new shell has
        row = machine.mode_a("", home)
    data = data or {}
    if (_system_runs(row) or ("env" in offered or _FAILED or not _env_here()) and not _READY) \
            and not _old_counts(data):
        _offer_old(ask, row)
    elif row is not None and row.answer == "yes" and not row.step and _old_counts(data):
        _offer_drop_old(ask, row)
    return row, gw, la, fixed


def pack_programs(name: str) -> Tuple[List[str], List[str]]:
    """The programs of the built-in list `name` that the broker would find, and those it would
    not, in the list's order, on `broker.broker_path()`: the PATH of the broker that will
    answer, as `phiward pin`, doctor and launch take it."""
    from phiward import broker
    names = config.COMMAND_PRESETS[name]
    table = broker.resolve(names, broker.broker_path()[0])  # the broker's own finder
    found: List[str] = []
    missing: List[str] = []
    for n in names:
        (found if table.found.get(n) else missing).append(n)
    return found, missing


def _genomics(ask: Ask) -> List[str]:
    """The program list setup writes for real data: `@genomics` when the broker's PATH has every
    one of its programs, else the ones it has, with one line on the rest. Never an empty list
    (that means any program): with none found, or a lookup that fails, `@genomics` stays."""
    try:
        found, missing = pack_programs("genomics")
    except Exception as exc:  # noqa: BLE001 - the closed list stays; setup goes on
        ask.say(f"  Could not look up the @genomics programs ({type(exc).__name__}); the list "
                "stays @genomics. `phiward doctor` checks it.")
        return ["@genomics"]
    if not missing:
        return ["@genomics"]
    if not found:
        ask.say("")
        ask.say("  None of @genomics is on the PATH the broker searches; the list stays @genomics, "
                "closed. Install them or activate their environment where the broker starts, "
                "then run `phiward doctor`.")
        return ["@genomics"]
    ask.say("")
    ask.say(f"  Left out of @genomics, not on the PATH the broker searches, so the broker will "
            f"not run them: {', '.join(missing)}. To add one: install it where the broker finds "
            "it, add its name to [broker] commands, then run `phiward pin`.")
    return found


def preview_wiring(sandbox_bin: str = "") -> Any:
    """What `phiward install claude --user --write` would change (`install.preview`), with
    nothing written; the refusal's code when install refuses (it says why). After the fix, with
    sandbox-bin first on PATH, as the next shell has it (the PATH line): install then judges the
    bwrap and socat Claude Code will run."""
    from phiward import install
    if sandbox_bin and sandbox_bin not in os.environ.get("PATH", "").split(os.pathsep):
        os.environ["PATH"] = sandbox_bin + os.pathsep + os.environ.get("PATH", "")
    p = install.prepare(["claude", "--user", "--write"])
    return install.preview(p) if isinstance(p, install.Prepared) else p


def wire(pv: Any) -> Optional[bool]:
    """The write of the wiring the operator was shown (`pv`), after their yes: True when it is
    written, None when the file changed after the screen (nothing written), False when it
    failed."""
    from phiward import install
    # a file that already has the wiring is not written again (no new backup)
    code = 0
    if pv.unchanged:  # the file these settings name may be gone, or name a Python that moved
        install._write_files(pv.target, install._read(pv.target)[2])
    else:
        code = install._write_shown(pv.target, pv.want, pv.before_text)
    if code == install.CHANGED:
        return None
    # another profile's file that cannot be written does not stop this one's wiring: it is
    # named (write_others), and install writes it later
    if code == 0:
        install.write_others(pv)
    return code == 0 and install.after_write(False) == 0


def _wiring_screen(ask: Ask, pv: Any, home: str) -> None:
    """The Wiring step's screen: the file, a line for each kind of change (or the full diff when
    a change is one no line names), the operator's own values it overwrites, the other writes."""
    target = pv.target
    if target.startswith(home.rstrip("/") + "/"):
        target = "~" + target[len(home.rstrip("/")):]
    ask.code(f"  {target}")
    if pv.unchanged:
        ask.say("  It already has the phiward wiring: no change to it.")
    elif pv.lines is None:
        ask.say("  Not every change here has a line of its own, so the whole change:")
        ask.code("".join(pv.diff).rstrip("\n"))
    else:
        ask.items([f"  {ln}" for ln in pv.lines], hang=4)
    ask.items([f"  ! {w}" for w in pv.warn], hang=4)
    if pv.others:
        ask.say("  The same wiring goes into the settings of your other Claude Code profiles:")
        ask.items([f"  {o}" for o in pv.others], hang=4)
    ask.say("  It also writes the file for `claude --settings`, phiward's state folders, and a small "
            "plugin that masks the errors of MCP servers (skills/phiward-errors).")


def _ask_wiring(ask: Ask, pv: Any) -> bool:
    """The Wiring question: No unless the operator types y; `?` shows the full diff and the
    notes, then asks again."""
    while True:
        a = ask.line("Write these changes? (? shows the full diff) [y/N] ").lower() or "n"
        if a == "?":
            ask.code("".join(pv.diff).rstrip("\n"))
            ask.items([f"Note: {n}" for n in pv.notes], hang=6)
            continue
        if a in ("y", "yes", "n", "no"):
            return a.startswith("y")
        ask.say("  Type y, n or ?.")


def _wiring(ask: Ask, home: str) -> Tuple[bool, bool]:
    """The screen, the question, the write: (asked or tried, wired). The screen comes again when
    the file changed after it was shown."""
    while True:
        pv = preview_wiring(_FIXED[0] if _FIXED else "")
        if isinstance(pv, int):  # install refused (it said why)
            return True, False
        # an unchanged file is asked about too: the other writes come with the same yes
        _wiring_screen(ask, pv, home)
        if not _ask_wiring(ask, pv):
            return False, False
        # the yes above is the one answer; wired only when install wrote it
        got = _doing("wire Claude Code", lambda pv=pv: wire(pv))
        if got is None:
            ask.say("The file changed after it was shown, so nothing was written. Here it is "
                    "again:")
            continue
        return True, bool(got)


def dialogue(ask: Ask, path: str, home: str, env: Dict[str, str],
             team: Optional[Dict[str, Dict[str, Any]]] = None, team_name: str = "") -> int:
    from phiward import claude_settings
    claude_settings.PENDING_GROUP_OK.clear()
    try:
        return _dialogue(ask, path, home, env, team, team_name)
    finally:  # this run's acceptances count only within it (they are in the config if written)
        claude_settings.PENDING_GROUP_OK.clear()


def _dialogue(ask: Ask, path: str, home: str, env: Dict[str, str],
              team: Optional[Dict[str, Dict[str, Any]]], team_name: str) -> int:
    try:
        data = _read_existing(path)
    except (OSError, UnicodeDecodeError, _toml.TomlError) as exc:
        ask.say(f"setup: the config at {path} cannot be read ({type(exc).__name__}); fix or move "
                "it first.")
        return 3
    dropped = False
    for sec, key in sorted(config.REMOVED):  # iteration-4 keys: dropped, said so
        if key in data.get(sec, {}):
            del data[sec][key]
            dropped = True
            ask.say(f"Note: '{sec}.{key}' is no longer used (nothing asks at run time); it is "
                    "dropped from the new file.")
    pp, br, cp = (data.setdefault(s, {}) for s in ("protected_paths", "broker", "copy"))
    reached = _aliases(data)  # the aliases the config reached before this run

    ask.say("phiward setup, in 5 steps. Each step says what it changes before it does. What you "
            "type here does not reach the agent; Ctrl-C stops, and setup lists what it wrote.")
    ask.code(f"User config: {path}")
    _FIXED.clear()
    _MADE.clear()
    _READY.clear()
    _FAILED.clear()
    _PENDING.clear()
    del _WRITES[:]
    no_gateway = own_modes = False
    row = None
    if sys.platform.startswith("linux"):
        from phiward import machine, selfcheck
        row, gw, la, fixed = _machine(ask, home, env, data)
        ask.header("Config")
        own_modes = la.answer == "no" and la.step == selfcheck.INSTALL_FIXES
        if not team and not dropped and os.path.isfile(path):
            kept = _keep_config(ask, path, env, home, fixed or bool(_PENDING),
                                _blocked(row, _old_counts(data)))
            if kept and _PENDING:
                kept = _write_pending(ask, path, env, data)
            if kept:
                return _finish(ask, path, home, env, row, own_modes, [], kept)
        _apply_pending(data)  # shown in the config's diff below, written before the wiring
        if own_modes:
            ask.say("")
            ask.say("Your launchers: the wiring in step 3 fixes this when "
                    "it succeeds: it makes phiward's own files writable by you alone.")
        # a gateway that cannot run on this machine (doctor's rule): its questions are
        # skipped; another "no" may be fixed here, and "unknown" never skips
        no_gateway = machine.gateway_cannot_run(gw)
        if no_gateway:
            ask.say("")
            ask.say("Skipped the gateway's questions (write places, programs and their approval, "
                    "its network, copy remotes, HPC): the gateway cannot run here. Your config "
                    "keeps what it has.")
            ask.say("Still asked: how you use phiward and your protected folders (the guards "
                    "use them here too). The program list is kept, or set to @genomics, with no "
                    "question.")
    else:
        ask.header("Machine")  # its rows are Linux's: the step still shows, so the count holds
        ask.say("Nothing to check on this system.")
        ask.header("Config")
    if team:
        ask.say("")
        ask.say(f"Team template {team_name} sets:")
        for sec, keys in team.items():
            for k, v in keys.items():
                ask.say(f"  [{sec}] {k} = {_value(v)}")
                if (sec, k) in (("broker", "commands"), ("remote", "commands")):
                    launch = sorted({os.path.basename(str(x)) for x in v
                                     if config.runs_other_code(str(x))})
                    if launch:
                        where_ = "on your data" if sec == "broker" else "on the cluster"
                        ask.say(f"    WARNING: {', '.join(launch)} can run other code: with "
                                f"it, code the agent writes can run {where_}")
                if isinstance(v, list) and (data.get(sec) or {}).get(k):
                    ask.say("    (added to your own list)")
        if not ask.yes("Use these team settings?", False):
            _nothing_more(ask)
            ask.say("Next: `(cd ~ && phiward setup)` without `--from` sets up without the team "
                    "settings; with `--from` again, it uses them.")
            return 1
        n = _merge_team(data, team)
        pp, br, cp = (data.setdefault(s, {}) for s in ("protected_paths", "broker", "copy"))
        ask.say(f"{n} team setting(s) used: added where you had none, lists joined with yours.")
    ask.say("")
    ask.say("How will you use phiward?")
    ask.items([f"  {i}. {t}" for i, t in enumerate(PROFILES, 1)])
    while True:
        a = ask.line("Choose 1, 2 or 3 [1] > ") or "1"
        if a in ("1", "2", "3"):
            profile = int(a)
            break
        ask.say("  Type 1, 2 or 3.")
    created: List[str] = []
    ssh_file: Optional[Tuple[str, str]] = None
    hpc_lines: List[str] = []
    hpc_check: Optional[Tuple[str, str, str]] = None  # (alias, login, user) to compare

    pp["roots"] = ask.many(
        "1. Protected roots",
        "  Folders that hold protected data. The agent cannot read them; only gateway commands "
        "(phiward run|copy) can, and their output is masked. Use absolute paths or ~/.",
        list(pp.get("roots", [])), lambda a: check_root(a, home))
    if profile == 3:
        pp["patterns"] = ask.many(
            "2. Protected patterns (optional; prefer roots)",
            "  Glob patterns such as /data/runs/*/panel. On macOS, Claude Code's sandbox denies "
            "them too (2.1.236 or newer); on Linux it cannot deny writes to them, so the hook "
            "refuses shell commands there (use roots, or `phiward run`).",
            list(pp.get("patterns", [])), lambda a: check_pattern(a, home))
    else:
        pp.setdefault("patterns", [])
    probe = config.Config(roots=[_expand(r, home) for r in pp["roots"]],
                          patterns=[_expand(p, home) for p in pp["patterns"]],
                          derived_roots=[config.cache_dir(env)])

    def check_write(a: str, missing: bool = False) -> str:
        """Why `a` cannot be a write place, or "". `missing`: it was not there when the
        answer was read (decided once, by the caller), so its folder is checked instead."""
        p = _expand(a, home)
        if not p.startswith("/"):
            return "it must be absolute (or start with ~/)"
        if missing:
            parent = os.path.realpath(os.path.dirname(p))
            if not os.path.isdir(parent):
                return "its folder does not exist"
            full = os.path.join(parent, os.path.basename(p))
        else:
            full = os.path.realpath(p)
            if not os.path.isdir(full):
                return "it is not an existing folder (create it first)"
        if full != p:
            return f"a link is on its path; give the real folder instead: {full}"
        if os.path.isdir(os.path.join(full, ".claude")):
            return "it holds a .claude folder (choose a results folder, not a project folder)"
        return config.grant_problem(full, probe, env)

    if no_gateway:
        pass  # no write place: a skip never adds a grant
    elif profile == 3:
        br["write_to"] = ask.many(
            "3. Write places for gateway commands ([broker] write_to)",
            "  The only folders gateway commands write (one is the default). What lands there is "
            "not masked, so the agent cannot read them either. Simplest: a results folder in a "
            "protected folder, for example ~/data/patients/results.",
            list(br.get("write_to", [])), check_write)
    elif not br.get("write_to") and pp["roots"]:
        # a results folder inside the first protected folder: the default write place
        first = os.path.realpath(_expand(pp["roots"][0], home))  # the real folder, not a link
        suggest = os.path.join(first.rstrip("/"), "phiward-results")
        ask.say("")
        ask.say("Results folder: the only place gateway commands write (protected folders are "
                "read only for them). It stays protected: the agent reads results through the "
                "gateway (`phiward run -- head`). Enter accepts it, `none` skips it.")
        while True:
            a = ask.line(f"  Results folder [{suggest}] > ") or suggest
            if a.lower() in ("none", "n", "no", "skip"):
                break
            missing = not os.path.lexists(_expand(a, home))  # decided once: made below if so
            why = check_write(a, missing=missing)
            if why:
                ask.say(f"  Refused: {why}. Try again.")
                continue
            br["write_to"] = [a]
            if missing:
                created.append(_expand(a, home))
            break

    def check_command(a: str) -> str:
        if a.startswith("@"):
            return "" if a[1:] in config.COMMAND_PRESETS else (
                f"there is no list {a}; the lists are "
                + ", ".join("@" + k for k in config.COMMAND_PRESETS))
        if "/" in a:
            q = _command_path(a, home)
            if not q.startswith("/") or not os.path.exists(q):
                return "a path must be absolute (or start with ~/) and exist"
            return ""
        return "" if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]*", a) else "it must be a program name"

    if profile != 2 and no_gateway:
        # the question is skipped, never the list: another node of this home may run the gateway
        br["commands"] = list(br.get("commands", [])) or _genomics(ask)  # a closed list
    elif profile == 1:
        ask.say("")
        ask.say("Programs. Gateway commands run only listed programs, so code the agent writes "
                "cannot run on your data. @genomics is samtools, bedtools, tabix, mosdepth, "
                "seqkit, wc and other tools that run no other code; setup lists those it finds.")
        cmds = list(br.get("commands", [])) or _genomics(ask)
        ask.code(f"  Now: {', '.join(cmds)}")
        ask.say("Add a folder of your own scripts, kept outside the projects the agent works in; "
                "phiward protects it from agent writes. They run by full path, for example "
                "`phiward run -- ~/pipelines/bin/count_reads.sh`. Enter skips.")
        while True:
            a = ask.line("  Your scripts folder (Enter for none) > ")
            if not a or a.lower() in ("none", "n", "no", "skip"):
                break
            q = _command_path(a, home)
            if not q.startswith("/"):
                ask.say("  Refused: it must be absolute (or start with ~/). Try again.")
                continue
            if not os.path.isdir(q):
                ask.say("  Refused: it is not an existing folder. Try again.")
                continue
            entry = a.rstrip("/") + "/"
            if entry not in cmds:
                cmds.append(entry)
            break
        br["commands"] = cmds
    elif profile == 3 and not no_gateway:
        br["commands"] = ask.many(
            "4. Programs gateway commands may run ([broker] commands)",
            "  Empty: the @genomics programs setup finds (never any program). Or list @genomics, "
            "@counts, program names, your scripts by path, or a folder of them ending in /. "
            "Not an interpreter or a shell: they run any code.",
            list(br.get("commands", [])), check_command) or _genomics(ask)  # a closed list

    if profile == 3 and not no_gateway:
        ask.say("")
        ask.code("5. Network for gateway commands ([broker] net)")
        ask.say("  With yes, `phiward run --net` gets the network. Code that reads protected "
                "data could then send it anywhere. Against an agent you do not trust, say no.")
        br["net"] = ask.yes("  Allow --net?", bool(br.get("net", False)))
        old_remotes = list(cp.get("remotes", []))
        cp["remotes"] = ask.many(
            "6. Copy remotes ([copy] remotes)",
            "  host:/absolute/work/folder places that `phiward copy` may copy to or from. The "
            "HPC questions below can fill this in. Leave empty if you do not use one.",
            list(cp.get("remotes", [])), check_remote)
        new_remotes = [r for r in cp["remotes"] if r not in old_remotes]
        if new_remotes:
            # a push lands only under [remote] roots: each remote's folder is one
            for r in new_remotes:
                _offer_tie(ask, data, reached, r.split(":", 1)[0])
            rm6 = data.setdefault("remote", {})
            rroots = list(rm6.get("roots", []))
            for r in new_remotes:  # a remote kept from before keeps the roots the operator chose
                host, folder = r.split(":", 1)
                if not _root_covers(rroots, host, folder):
                    rroots.append(r)  # ALIAS:/path: that alias only
            rm6["roots"] = rroots
            ask.say("  Each new remote folder is also a [remote] root: a push goes only there, and "
                    "what lands there is masked in remote output.")
    else:
        br.setdefault("net", False)

    if profile != 2:
        nw = data.setdefault("network", {})
        ask.say("")
        ask.code(("7. " if profile == 3 else "") + "Network for shell commands in Claude Code "
                 "sessions ([network])")
        ask.say("  Yes: shell commands reach only the hosts you list (not Claude Code itself, "
                "WebFetch or MCP servers). git push or pip install need their hosts, such as "
                "github.com. Each host is a way out for what the agent reads: list few.")
        if ask.yes("  Limit the network of shell commands?",
                   bool(nw.get("limit", profile == 1))):
            nw["limit"] = True

            def check_domain(a: str) -> str:
                return config.domain_problem(a)

            nw["allowed_domains"] = ask.many(
                "  Hosts shell commands may reach",
                "  One per line, for example github.com. None: no host at all.",
                list(nw.get("allowed_domains", [])), check_domain)
        else:
            if nw.get("limit"):
                ask.say("  Note: Claude Code keeps sandbox.network.strictAllowlist in "
                        "~/.claude/settings.json until you remove it there yourself.")
            data.pop("network", None)

    _ask_subjects(ask, data.setdefault("sanitize", {}), profile)

    if profile != 2 and not no_gateway:
        ask.say("")
    if profile != 2 and not no_gateway and \
            ask.yes("Do you work with an HPC cluster (copies, jobs)?", False):
        ask.say("  phiward reaches it only through your own shared SSH connection (you log in; "
                "no request can read your key or ticket).")
        from phiward import remote
        if remote._ssh() is None:
            # the defaults below and the checks after the answers come from ssh itself
            ask.say("  No system ssh here (/usr/bin, /bin, /usr/sbin, /sbin): setup cannot "
                    "check the short name, and phiward cannot reach the cluster. Install "
                    "the OpenSSH client, then run setup again.")
        rm0 = data.get("remote", {}) or {}
        old_alias = (rm0.get("hosts") or ["hpc"])[0]
        old_ssh = _expand(cp["ssh_config"], home) if cp.get("ssh_config") else ""
        known: Dict[str, str] = {}
        # the defaults are what ssh itself reads for the alias (Host *, Include, Match too);
        # a HostName that is the alias itself is ssh's fallback, not a setting
        was = remote.ssh_identity(old_ssh, old_alias, confined=False) \
            if os.path.isfile(old_ssh) else None
        if was:
            known = {"user": was[1]}
            if was[0] != old_alias.lower():
                known["hostname"] = was[0]
        old_work = next((r.split(":", 1)[1] for r in cp.get("remotes", [])
                         if r.startswith(old_alias + ":")), "")
        while True:
            alias = ask.line(f"  Short name for the cluster, as you use it with ssh [{old_alias}] > ") \
                or old_alias
            if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", alias):
                break
            ask.say("  Refused: letters, digits, . _ - only. Try again.")
        ask.say("  HostName and User must be the same as in your own ~/.ssh/config entry for "
                f"{alias}, or phiward cannot find your shared connection.")
        while True:
            dflt = known.get("hostname", "") if alias == old_alias else ""
            login = ask.line("  Its login host, exactly as HostName in that entry"
                             + (f" [{dflt}]" if dflt else "") + " > ") or dflt
            if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", login or ""):
                break
            ask.say("  Refused: give the host name (letters, digits, . _ -). Try again.")
        udflt = (known.get("user") if alias == old_alias else "") or os.environ.get("USER", "")
        while True:
            user = ask.line(f"  Your user name there, as User in that entry [{udflt}] > ") \
                or udflt
            if re.fullmatch(r"[A-Za-z0-9._][A-Za-z0-9._@-]*", user or ""):
                break
            ask.say("  Refused: give the user name (letters, digits, . _ @ -). Try again.")
        while True:
            wdflt = old_work if alias == old_alias else ""
            work = ask.line("  Your work folder there (absolute)"
                            + (f" [{wdflt}]" if wdflt else "") + " > ") or wdflt
            why = check_remote(f"{alias}:{work}") if work else "it is needed"
            if not why:
                break
            ask.say(f"  Refused: {why}. Try again.")
        now = remote.ssh_identity(old_ssh, alias, confined=False) if old_ssh else None
        olds = [r for r in cp.get("remotes", []) if r.startswith(alias + ":")
                and r != f"{alias}:{work}"]
        keep = True
        if olds and not old_ssh:
            # no ssh config of phiward's yet (`setup --first-run --remote`): they were set for
            # the short name, not for an account; said and asked, kept by default
            ask.say(f"  Copy remotes set for the short name {alias} only (phiward had no ssh "
                    f"config): {', '.join(olds)}")
            keep = ask.yes(f"  Keep them for {user}@{login} too?", True)
        elif olds and not _same_account(now, login, user):
            # the answers send the alias to another account, or ssh cannot say which account
            # it went to (never taken as the answered one): what was set for it is asked
            # about; its [remote] roots stay (a root dropped would stop masking there)
            if now is None:
                cause = ("there is no system ssh" if remote._ssh() is None
                         else f"`ssh -G -F {old_ssh} {alias}` failed or took over 10 s; run it "
                         "to see why")
                ask.say(f"  Setup cannot tell which account {alias} went to ({cause}). Copy "
                        f"remotes set for {alias}: {', '.join(olds)}")
            else:
                ask.say(f"  {alias} goes to {now[1]}@{now[0]} now; your answers send it to "
                        f"{user}@{login}. Copy remotes set for {now[1]}@{now[0]}: "
                        f"{', '.join(olds)}")
            keep = ask.yes(f"  Keep them for {user}@{login}?", False)
        if not keep:
            cp["remotes"] = [r for r in cp.get("remotes", []) if r not in olds]
        remotes = list(cp.get("remotes", []))
        if f"{alias}:{work}" not in remotes:
            remotes.append(f"{alias}:{work}")
        cp["remotes"] = remotes
        rm = data.setdefault("remote", {})
        rm["hosts"] = sorted(set(rm.get("hosts", [])) | {alias})
        rm.setdefault("commands", ["squeue", "sacct", "sinfo"])
        masked = ask.line(f"  Protected folders on the cluster, masked in remote output [{work}] > ")
        _offer_tie(ask, data, reached, alias)
        rroots = list(rm.get("roots", []))
        for r in ([masked] if masked else [work]):
            if r.startswith("/") and not _root_covers(rroots, alias, r):
                rroots.append(f"{alias}:{r}")  # that alias only
        rm["roots"] = rroots
        hpc_check = (alias, login, user)
        if cp.get("ssh_config"):  # checked below with ssh itself (Host *, Include, Match)
            ask.say(f"  Kept your ssh config for phiward: {cp['ssh_config']}; setup checks below "
                    f"where it sends {alias}. It needs the ControlPath below for {alias}.")
        else:
            ssh_path = os.path.join(os.path.dirname(path), "ssh_config")
            cp["ssh_config"] = ssh_path.replace(home, "~", 1) if ssh_path.startswith(home + "/") \
                else ssh_path
            ssh_file = (ssh_path, f"Host {alias}\n  HostName {login}\n  User {user}\n"
                                  f"  ControlPath ~/.ssh/cm-%C\n  ControlMaster no\n")
        hpc_lines = [f"Host {alias}", f"  HostName {login}", f"  User {user}",
                     "  ControlMaster auto", "  ControlPath ~/.ssh/cm-%C", "  ControlPersist 8h"]
        ask.say("")
        ask.say(f"  In ~/.ssh/config (phiward does not edit it): if you have a `Host {alias}` "
                "entry, add only the three Control lines to it; otherwise add the whole block:")
        ask.code("\n".join("    " + line for line in hpc_lines))

    for sec in ("protected_paths", "broker", "copy", "sanitize"):
        for key in [k for k, v in data.setdefault(sec, {}).items() if v in ([], False)]:
            if (sec, key) != ("broker", "commands"):  # [] runs no program; no key runs any
                del data[sec][key]
    if data.get("network", {}).get("allowed_domains") == []:
        del data["network"]["allowed_domains"]  # limit = true with no host: none at all
    text = dump(data)
    try:  # what the diff is made from is what the write replaces (safeio.replace_checked)
        seen = safeio.snapshot(path)
    except OSError as exc:
        ask.say(f"Refused: {path} is not a plain file of yours ({exc}). Put the file itself "
                "there (not a link), then run `(cd ~ && phiward setup)` again.")
        _nothing_more(ask)
        return 3
    old = seen.decode("utf-8", "replace") if seen is not None else ""
    cfg = _trial_load(text, env)
    ask.say("")
    ask.say("The new user config:")
    ask.code("-" * 60 + "\n" + text.rstrip() + "\n" + "-" * 60)
    if old:
        diff = list(difflib.unified_diff(old.splitlines(), text.splitlines(), "now", "new",
                                         lineterm=""))
        ask.say("Changes:" if diff else "No changes.")
        if diff:
            ask.code("\n".join("  " + line for line in diff))
    if _PENDING.get("old_bubblewrap"):
        ask.say(OLD_NOTE)
    if cfg.problem:
        ask.say(f"This file cannot be used: {cfg.problem}")
        _nothing_more(ask)
        ask.say("Run setup again.")
        return 3
    if not cfg.roots and not cfg.patterns:
        ask.say("Note: no protected paths. The guards will do nothing until you add some.")
    if not ask.yes(f"Write it to {path}?"):
        _nothing_more(ask)
        ask.say("Next: once you know the folder that holds protected data, run `(cd ~ && phiward "
                "setup)` again and give it." if not cfg.roots and not cfg.patterns else
                "Next: run `(cd ~ && phiward setup)` again to write it.")
        return 1
    for folder in created:  # the results folder, made only after the yes, then checked again
        why = _make_results(folder, check_write)
        if why:
            ask.say(f"Refused: the results folder {folder}: {why}.")
            ask.say(f"The config was not written. Check {os.path.dirname(folder)}, then run "
                    "`(cd ~ && phiward setup)` again.")
            _nothing_more(ask)
            return 3
        _WRITES[-1] = f"made the results folder {folder}"
        _done(ask, f"Made the results folder: {folder}")
    if any(config.split_remote_root(r)[0] and f'"{r}"' not in old
           for r in data.get("remote", {}).get("roots", [])):
        ask.say("Note: a [remote] roots entry written as ALIAS:/path applies to that alias only. "
                "An older phiward refuses that form: update phiward on every machine that reads "
                "this home.")
    try:
        _doing(f"write {path}", lambda: _write(path, text, seen))
    except (safeio.Changed, safeio.NoHardLinks) as exc:
        ask.say(CHANGED.format(path=path) if isinstance(exc, safeio.Changed) else
                f"{exc} Then run `(cd ~ && phiward setup)` again.")
        _nothing_more(ask)
        return 3
    _WRITES.append(f"wrote {path}" + (" (the old file is in .bak)" if old else ""))
    _done(ask, f"Written: {path} (mode 0600" + (", the old file is in .bak)" if old else ")"))
    if ssh_file:
        try:  # only where there was none (a file there is kept: checked below)
            _doing(f"write {ssh_file[0]}",
                   lambda: safeio.replace_checked(ssh_file[0], None, ssh_file[1]))
        except safeio.Changed:
            ask.say(f"Kept phiward's ssh config as it is: {ssh_file[0]}")
        except safeio.NoHardLinks:
            # an empty file would give ssh no ControlPath: the whole block, to write by hand
            ask.say(f"Not written: phiward's ssh config. Its file system has no hard links, "
                    "which phiward needs to make a file that is not there yet. Write these "
                    f"lines to {ssh_file[0]} yourself, then run `(cd ~ && phiward setup)` again:")
            ask.code("\n".join("    " + x for x in ssh_file[1].splitlines()))
        except OSError as exc:
            ask.say(f"Not written: phiward's ssh config {ssh_file[0]} ({type(exc).__name__}).")
        else:
            _WRITES.append(f"wrote phiward's ssh config {ssh_file[0]}")
            _done(ask, f"Written phiward's ssh config: {ssh_file[0]}")
    if hpc_check:
        mine = os.path.join(os.path.dirname(path), "ssh_config")
        f = _expand(cp["ssh_config"], home)
        # only phiward's own file is ever changed, and by its own name (never through a link)
        _check_ssh(ask, mine if os.path.realpath(f) == os.path.realpath(mine) else f,
                   *hpc_check, own=os.path.realpath(f) == os.path.realpath(mine))
    from phiward import pin
    pinned_cfg = config.load(os.getcwd(), env=dict(env, PHIWARD_CONFIG=path))
    if pinned_cfg.problem:
        ask.say(f"Not pinned: the new config cannot be used: {pinned_cfg.problem}")
    else:
        approve = True
        records = pin.program_record(pinned_cfg)  # one scan: what is shown is what is approved
        pe0 = dict(env, PHIWARD_CONFIG=path)
        try:  # the pins file as it is when its list is shown: the write replaces only that
            mine = pin.node_file(pe0)  # none: the write says why it cannot pin
            pins_seen: Any = safeio.snapshot(mine) if mine else pin.READ_NOW
        except OSError:
            pins_seen = pin.READ_NOW  # read again at the write, which then says why not
        if pinned_cfg.command_lists:
            pe = dict(env, PHIWARD_CONFIG=path)
            lines = pin.describe(pinned_cfg, pe, records)
            fresh = [x for x in lines if x.endswith(("(new)", "(changed)"))]
            if fresh and no_gateway:
                approve = False  # the gateway's question: skipped, nothing new approved
            elif fresh:
                # None: this node's approvals cannot be read (or it has no name): never a
                # first approval, and a "no" keeps none, as the write's refusal then says
                known = pin.this_node_approvals(pe)
                before = known is None or bool(known)
                shown, default, found, missing = approval(lines, home_of(env), before)
                ask.say("")
                ask.say(f"Programs of [broker] commands, as they are now ({found} found, "
                        f"{missing} not installed here); the broker runs only what you approve:")
                ask.code("\n".join(f"  {x}" for x in shown))
                if missing:
                    ask.say("  (A program not installed here is added when you run `phiward pin` "
                            "from a terminal where it is found.)")
                approve = ask.yes(f"Approve these {found} program(s) as they are now?", default)
                if not approve and known is not None:
                    ask.say("Kept your earlier approvals. While a listed program is not approved, "
                            "the broker refuses every gateway command: run `phiward pin`." if before
                            else
                            "Nothing is approved yet: gateway commands refuse every program "
                            "until you run `phiward pin`.")
        try:
            _doing("record the pins", lambda: pin.write_pins(
                pinned_cfg, env=pe0, approve=approve, programs=records, seen=pins_seen))
        except OSError as exc:
            why = ("it changed since setup read it" if isinstance(exc, safeio.Changed)
                   else str(exc) if isinstance(exc, (safeio.NoHardLinks, safeio.CheckFailed))
                   else type(exc).__name__)
            ask.say(f"Not pinned ({why})" if isinstance(exc, safeio.CheckFailed)
                    else f"Not pinned ({why}); run `phiward pin` later")
        else:
            _WRITES.append("recorded the pins (as `phiward pin` does)")
            n = len(pin.pinnable(pinned_cfg))
            if n:
                ask.say(f"Recorded {n} folder(s) that phiward protects with your roots (git "
                        "folders, snapshots, other mounts), so a file planted later cannot hide "
                        "them.")

    return _finish(ask, path, home, env, row, own_modes, hpc_lines, None)


OLD_NOTE = ("Note: [shell] old_bubblewrap lives in your user config, which every node of this "
            "home reads: it takes the Docker and Kerberos sockets out of the sandbox's lists on "
            "every Linux node of this home.")


def _trial_load(text: str, env: Dict[str, str]) -> config.Config:
    """The config `text` as every later load reads it: a file that would not load is not
    written. The trial file is in a new private folder, never next to the config."""
    trial = tempfile.mkdtemp(prefix="phiward-setup-")
    tmp = os.path.join(trial, "config.toml")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        return config.load("/", env=dict(env, PHIWARD_CONFIG=tmp))
    finally:
        safeio.remove_tree(trial)


def _write_pending(ask: Ask, path: str, env: Dict[str, str],
                   data: Dict[str, Dict[str, Any]]) -> Optional[config.Config]:
    """The fix-only path with `[shell]` answers: the config as it is plus those keys, its diff,
    and a write after a yes (before the wiring). The loaded config, or None (nothing written:
    the answers are dropped)."""
    data = {sec: dict(keys) for sec, keys in data.items()}  # unchanged when nothing is written
    _apply_pending(data)
    text = dump(data)
    try:  # what the diff is made from is what the write replaces (safeio.replace_checked)
        seen = safeio.snapshot(path)
    except OSError as exc:
        ask.say(f"Refused: {path} is not a plain file of yours ({exc}). Put the file itself "
                "there (not a link), then run `(cd ~ && phiward setup)` again.")
        _PENDING.clear()
        return None
    old = seen.decode("utf-8", "replace") if seen is not None else ""
    cfg = _trial_load(text, env)
    ask.say("")
    ask.say("Changes to your user config:")
    ask.code("\n".join("  " + line for line in difflib.unified_diff(
        old.splitlines(), text.splitlines(), "now", "new", lineterm="")))
    if _PENDING.get("old_bubblewrap"):
        ask.say(OLD_NOTE)
    if cfg.problem:
        ask.say(f"This file cannot be used: {cfg.problem}")
    elif ask.yes(f"Write it to {path}? (Comments are kept in the .bak file.)", True):
        try:
            _write(path, text, seen)
        except safeio.Changed:
            ask.say(CHANGED.format(path=path))
        except safeio.NoHardLinks as exc:
            ask.say(f"{exc} Then run `(cd ~ && phiward setup)` again.")
        else:
            _WRITES.append(f"wrote {path} (the old file is in .bak)")
            _done(ask, f"Written: {path} (mode 0600, the old file is in .bak)")
            return cfg
    ask.say("The config was not written.")
    _PENDING.clear()
    return None


def _keep_config(ask: Ask, path: str, env: Dict[str, str], home: str, fixed: bool,
                 blocked: bool) -> Optional[config.Config]:
    """The fix-only question, when the user config loads with no problem (as install loads it)
    and lists programs (`[broker] commands`), and either a fix ran in this run or Claude Code's
    user wiring is out of date for it (`install.user_wiring_current`). Else, or when a check
    fails, the whole dialogue: a re-run to change the config never meets a default yes that
    keeps it, and a config with no program list is the one "run setup again and choose 1" leads
    to. The loaded config after a yes, else None. `blocked`: Mode A is no, so setup will not
    wire."""
    from phiward import install
    try:
        cfg = config.load("/", env=dict(env, PHIWARD_CONFIG=path))
        if cfg.problem or not cfg.command_lists:
            return None
        # not fixed: with Mode A no, setup does not wire, so the wiring stays out of date and a
        # yes would do nothing; else only an out-of-date wiring asks
        if not fixed and (blocked or install.user_wiring_current(cfg, home)):
            return None
    except Exception:  # noqa: BLE001 - it cannot tell: the whole dialogue
        return None
    ask.say("")
    ask.say("Your user config can stay as it is. No asks every config question again.")
    if not ask.yes("Keep your config as it is; only fix this machine?", True):
        return None
    if not cfg.roots and not cfg.patterns:
        ask.say("Note: no protected paths. The guards will do nothing until you add some.")
    return cfg


def _not_wired_step(row: Any) -> str:
    """What the operator can do while Mode A is no after the offers."""
    from phiward import machine
    # the env is there and Mode A's step is the fix setup offers: the PATH is what is left (the
    # start file, or env.PATH in Claude Code's settings). Another step (the line is there, Mode A
    # is no for another reason): that step.
    if _system_runs(row):
        return row.step
    own = machine.is_no_step(row.step) or row.step == machine.NEEDS_STEP
    if _READY and (not _FIXED or own):
        return ("put ~/claude-env/sandbox-bin first on the PATH Claude Code runs with (your "
                "shell's start file, and `env.PATH` in Claude Code's settings if they set one), "
                "open a new shell, and run `phiward setup` again")
    return row.step or config.DOCTOR_STEP


def _not_wired(ask: Ask, row: Any, own_modes: bool) -> None:
    """Mode A is no after the offers: wired, every shell command of a session would stop."""
    ask.say(f"Not wired: Mode A cannot work on this machine ({row.text}). Wired, every shell "
            "command of a Claude Code session would stop; a wiring from before stays as it is.")
    ask.say("")
    ask.say(f"Your choices: {_not_wired_step(row)}; or run the agent on another machine and "
            "use `phiward run --remote` to reach this one.")
    if own_modes:
        ask.say("Your launchers stay as they are until Claude Code is wired.")


WIRE_STEP = "(cd ~ && phiward install claude --user --write)"
BROKER_STEP = ("`(cd ~ && phiward broker --service --write)`, or `phiward broker` in a terminal of "
               "its own; restart it after every config change")
NO_MANAGER_STEP = ("`phiward broker` in a terminal of its own; restart it after every config "
                   "change")


def _finish(ask: Ask, path: str, home: str, env: Dict[str, str], row: Any, own_modes: bool,
            hpc_lines: List[str], kept: Optional[config.Config]) -> int:
    """The end of setup, after the config was written (or kept): the wiring, the broker, the
    summary. `kept`: the fix-only path (the config is as it was: no broker question).
    The wiring is shown first and written only after a yes (Enter is No). A group accepted in this run is in the written config
    now: only here does it count, and Mode A is checked with it (that runs the bubblewrap)."""
    if _PENDING.get("group_writable_ok"):
        from phiward import claude_settings, machine
        claude_settings.PENDING_GROUP_OK[:] = _PENDING["group_writable_ok"]
        row, so = _check_again(home, _FIXED[0] if _FIXED else "")
        ask.say("")
        ask.say("Checked now that your config holds the acceptance:")
        _show_rows(ask, machine.render([row, so])[1:])
    ask.header("Wiring")
    # Linux only (macOS has no row); with old_bubblewrap as the config now on disk has it
    try:
        old = hidden.old_bubblewrap(config.load("/", env=dict(env, PHIWARD_CONFIG=path)))
    except Exception:  # noqa: BLE001 - it cannot tell: as if it is not on
        old = False
    blocked = _blocked(row, old)
    tried = wired = False
    if blocked:
        _not_wired(ask, row, own_modes)
    else:
        if own_modes:
            ask.say("The wiring also makes phiward's own files writable by you alone. `chmod` "
                    "cannot undo a change a group member already made; reinstalling phiward is "
                    "the clean way.")
        if path != config.user_config_path(dict(env, PHIWARD_CONFIG="")):
            os.environ["PHIWARD_CONFIG"] = path  # only a non-default place
        from phiward import install
        install.UNDER_SETUP[:] = [True]  # setup said the no-paths note; one short chmod line
        try:
            tried, wired = _wiring(ask, home)  # tried: a yes; one that does not finish failed
        finally:
            del install.UNDER_SETUP[:]
        if wired:
            _WRITES.append("wired Claude Code (your user settings)")
    if own_modes and wired:  # the wiring's fix of phiward's own files: checked again
        from phiward import machine
        la = machine.launchers()
        if la.answer != "yes":
            ask.say(f"Your launchers still fail: {la.text}. Next: {la.step}")
    # the Broker step: (its mark, its summary text)
    broker = ("skip", f"not started. Next: {BROKER_STEP}")
    ask.header("Broker")
    from phiward import service
    if kept is not None:  # the fix-only path: the config is as it was, nothing to restart for it
        broker = ("skip", f"left as it is. After an upgrade: {BROKER_STEP}")
        ask.say(f"{ask.mark('skip')} Your config did not change, so setup leaves the broker as "
                "it is (after an upgrade, restart it).")
    elif service.no_manager_text():
        # no service manager for this login (an HPC login node): nothing to ask
        broker = ("skip", f"not started. Next: {NO_MANAGER_STEP}")
        ask.say(f"{ask.mark('skip')} No service manager for your login here, so the broker "
                "cannot start by itself. Run `phiward broker` in a terminal of its own.")
    elif ask.yes("Start the broker at every login now, or restart it so it uses this config? "
                 "(This runs " + ("launchctl" if sys.platform == "darwin" else
                                  "systemctl --user") + " now.)", True):
        # 0: written and running; 1: written, not loaded; 2: nothing written
        rc = _doing("write the broker's login service", lambda: service.main(["--write"]))
        if rc in (0, 1):
            _WRITES.append("wrote the broker's login service" + ("" if rc == 0 else
                                                                 " (it did not start)"))
        broker = (("ok", "starts at every login") if rc == 0 else
                  ("fail", f"the service did not start. Next: {BROKER_STEP}"))
    _summary(ask, row, kept, blocked, wired, tried, broker, hpc_lines)
    return 0


def _summary(ask: Ask, row: Any, kept: Optional[config.Config], blocked: bool, wired: bool,
             tried: bool, broker: Tuple[str, str], hpc_lines: List[str]) -> None:
    """The last part: each part done (ok), skipped (-) or failed (FAIL), with its Next; the
    other steps; and last, the new shell."""
    ask.header("Summary")
    rows: List[Tuple[str, str, str]] = []
    if row is None:
        rows.append(("skip", "Machine", "nothing to check on this system"))
    else:
        made = "; made ~/claude-env" if _MADE else ""
        if row.answer == "yes":
            rows.append(("ok", "Machine", "Mode A works" + made))
        elif blocked:
            rows.append(("fail", "Machine", f"Mode A cannot work here ({row.text})" + made))
        else:
            rows.append(("skip", "Machine", f"Mode A is {row.answer} ({row.text})" + made))
    rows.append(("skip", "Config", "kept as it was") if kept is not None else
                ("ok", "Config", "written"))
    if wired:
        rows.append(("ok", "Wiring", "Claude Code is wired for every session"))
    elif blocked:
        rows.append(("fail", "Wiring", f"not wired. Next: {_not_wired_step(row)}; or run the "
                                       "agent elsewhere with `phiward run --remote`"))
    elif tried:
        rows.append(("fail", "Wiring", f"the wiring did not finish. Next: `{WIRE_STEP}`"))
    else:
        rows.append(("skip", "Wiring", f"not wired. Next: `{WIRE_STEP}`"))
    rows.append((broker[0], "Broker", broker[1]))
    shown = {k: _shown(ask.mark(k)) for k in ("ok", "skip", "fail")}
    width = max(len(v) for v in shown.values())
    ask.items([f"  {ask.mark(k)}{' ' * (width - len(shown[k]) + 2)}{part:<8} {text}"
               for k, part, text in rows], hang=width + 13)
    also: List[str] = []
    if hpc_lines:
        also.append(f"HPC: add the lines above to ~/.ssh/config; before each session that uses "
                    f"it, run `kinit`, then `ssh -fN {hpc_lines[0].split()[1]}`")
    from phiward import mcp_config
    bare = sorted(s.name for s in mcp_config.servers(os.getcwd(), pathid.home()).values()
                  if not s.wrapped)
    if bare:
        also.append(f"Your MCP server(s) {', '.join(bare)} run with your full rights, outside "
                    "Claude Code's sandbox. Wrap them in phiward's kernel profile: "
                    "`phiward mcp wrap --all`")
    if also:
        ask.say("")
        ask.items([f"  Also: {x}" for x in also])
    ask.say("")
    ask.say("Then, in a project folder: `phiward doctor`, and a new Claude Code session; in each "
            "project with protected work: `phiward init` (docs/quickstart.md).")
    # a shell that reads the start file setup's PATH line goes into (the account's home folder's);
    # a new shell reads HOME's, so with another HOME the step is a shell with the account's
    from phiward import claude_env
    shell, account = os.environ.get("SHELL", ""), claude_env.account_home()
    if pathid.canon(pathid.home()) != pathid.canon(account):
        ask.code(f"Next: open a shell whose HOME is {account}")
        return
    cmd, note = claude_env.new_shell(claude_env.start_file(account, shell), shell)
    if note:
        ask.say(note)
    ask.code(f"Next: {cmd or 'open a new terminal'}")


def first_run(argv: List[str], fout: TextIO) -> int:
    """`setup --first-run`: the first config, without questions, for an agent that sets phiward
    up with the operator. Only when no user config exists yet; after it the agent may not change
    it. It writes protected roots and copy remotes only: no write places, no network (those are
    grants, and stay the operator's). A root where your tools load code later stays read only
    for the gateway, and a copy remote must name a work folder. The agent chooses what is
    written here, so the docs recommend that the operator runs `phiward setup` instead."""
    env = dict(os.environ)
    home = pathid.home(env)
    from phiward import install
    why = install.agent_override_problem()
    if why:
        # the first config goes to the default place: one at a path the agent names would not
        # be the config the operator's tools read
        sys.stderr.write(f"setup --first-run: {why}. Nothing was written.\n")
        return 2
    path = config.user_config_path(env)
    if os.path.lexists(path) or (not env.get("PHIWARD_CONFIG") and
                                 os.path.lexists(config.legacy_user_config_path(env))):
        sys.stderr.write("setup --first-run: a user config exists already; change it in your own "
                         "terminal with `(cd ~ && phiward setup)`. Nothing was written.\n")
        return 2
    roots: List[str] = []
    remotes: List[str] = []
    it = iter(argv)
    for w in it:
        if w in ("--root", "--remote"):
            v = next(it, "")
            why = check_root(v, home) if w == "--root" else check_remote(v)
            if not v or why:
                sys.stderr.write(f"setup --first-run: {w} {v!r}: {why or 'a value is needed'}. "
                                 "Nothing was written.\n")
                return 2
            (roots if w == "--root" else remotes).append(v)
        else:
            sys.stderr.write(USAGE)
            return 2
    if not roots:
        sys.stderr.write("setup --first-run: give at least one --root (a folder with protected "
                         "data). Nothing was written.\n")
        return 2
    data: Dict[str, Dict[str, Any]] = {"protected_paths": {"roots": roots}}
    if remotes:
        data["copy"] = {"remotes": remotes}
        # a push lands only under [remote] roots: each remote's folder is one (it adds masking of
        # remote output; it grants nothing a copy remote does not)
        data["remote"] = {"roots": sorted(set(remotes))}  # ALIAS:/path: that alias only
    try:
        _write(path, dump(data), None)
    except safeio.NoHardLinks as exc:
        sys.stderr.write(f"setup --first-run: {exc} Then run `(cd ~ && phiward setup)` in "
                         "your own terminal (--first-run makes only a config that is not "
                         "there).\n")
        return 2
    except safeio.Changed:
        sys.stderr.write("setup --first-run: a user config was made meanwhile; change it in "
                         "your own terminal with `(cd ~ && phiward setup)`. Nothing was "
                         "written.\n")
        return 2
    fout.write(f"setup --first-run: wrote {path} with {len(roots)} protected root(s) and "
               f"{len(remotes)} copy remote(s); no write places, no network. From now on only "
               "you change it, with `(cd ~ && phiward setup)` in your own terminal.\n"
               "Next, before real patient data: run `(cd ~ && phiward setup)` in your own terminal and "
               "choose 1, which adds the list of programs gateway commands may run.\n")
    return 0


def main(argv: List[str], fin: Optional[TextIO] = None, fout: Optional[TextIO] = None) -> int:
    fin = sys.stdin if fin is None else fin
    fout = sys.stdout if fout is None else fout
    if argv[:1] in (["-h"], ["--help"]):
        fout.write(HELP)
        return 0
    if argv[:1] == ["--first-run"]:
        return first_run(argv[1:], fout)
    if argv[:1] in (["--bubblewrap-bundle"], ["--bubblewrap-from"]):
        from phiward import bundle
        return bundle.main(argv, fin, fout)
    team: Optional[Dict[str, Dict[str, Any]]] = None
    team_name = ""
    pictures = argv[1] if len(argv) == 2 and argv[0] == "--pictures" and argv[1] in config.PICTURES else ""
    if pictures:
        pass
    elif argv[:1] == ["--from"] and len(argv) == 2:
        team_name = argv[1]
        try:
            raw, _ = _toml.load_file(os.path.expanduser(argv[1]))
        except (OSError, UnicodeDecodeError, _toml.TomlError) as exc:
            sys.stderr.write(f"phiward setup: the team template cannot be read "
                             f"({type(exc).__name__}). Nothing was written.\n")
            return 2
        unknown = [f"{sec}.{k}" for sec, keys in raw.items() if isinstance(keys, dict)
                   for k in keys if sec not in config.SCHEMA or k not in config.SCHEMA[sec]]
        if unknown or any(not isinstance(v, dict) for v in raw.values()):
            sys.stderr.write("phiward setup: the team template has keys phiward does not know ("
                             + ", ".join(unknown[:5]) + "). Nothing was written.\n")
            return 2
        mine = [f"{sec}.{k}" for sec, keys in raw.items() for k in keys
                if (sec, k) not in TEAM_KEYS]
        paths = [str(v) for v in raw.get("sanitize", {}).get("packs", []) if "/" in str(v)]
        if mine or paths:
            sys.stderr.write("phiward setup: a team template may set only shared settings ("
                             + ", ".join(f"{a}.{b}" for a, b in sorted(TEAM_KEYS))
                             + ", packs by built-in name). It sets "
                             + ", ".join((mine + paths)[:5]) + ", which is yours to choose: "
                             "grants, files and places are never taken from a template. "
                             "Nothing was written.\n")
            return 2
        why = _team_problem(raw)
        if why:
            sys.stderr.write(f"phiward setup: the team template cannot be used: {why}. Nothing "
                             "was written.\n")
            return 2
        where = os.path.realpath(os.path.expanduser(argv[1]))
        if _in_project(where):
            sys.stderr.write("phiward setup: the team template is inside a project (a git work "
                             "tree), where an agent can change it. Read it, copy it to a folder "
                             "of your own, and give that copy. Nothing was written.\n")
            return 2
        team = raw
    elif argv:
        sys.stderr.write(USAGE)
        return 2
    try:
        tty = fin.isatty() and fout.isatty()
    except (AttributeError, ValueError):
        tty = False
    if not tty:
        sys.stderr.write("phiward setup asks questions: run it in your own terminal, not "
                         "through an agent tool. Nothing was written.\n")
        return 2
    env = dict(os.environ)
    home = pathid.home(env)
    del _WRITES[:]  # this run's writes only, whatever ran before in this process
    try:
        if pictures:
            return _set_pictures(Ask(fin, fout, style_for(fout, env)), config.user_config_path(env), env, pictures)
        return dialogue(Ask(fin, fout, style_for(fout, env)), config.user_config_path(env),
                        home, env, team, team_name)
    except (EOFError, KeyboardInterrupt):
        fout.write(stopped())
        return 1


def _set_pictures(ask: Ask, path: str, env: Dict[str, str], what: str) -> int:
    """`setup --pictures`: that one key of the user config, after its diff and a yes."""
    try:
        data = _read_existing(path)
    except (OSError, UnicodeDecodeError, _toml.TomlError) as exc:
        ask.say(f"Your user config cannot be read ({type(exc).__name__}). Nothing was written.")
        return 2
    if not data:
        ask.say("There is no user config yet: run `(cd ~ && phiward setup)` first. Nothing was written.")
        return 2
    if data.get("sanitize", {}).get("pictures", "ask") == what:
        ask.say(f'It is "{what}" already. Nothing was written.')
        return 0
    data.setdefault("sanitize", {})["pictures"] = what
    if not _write_pending(ask, path, env, data):
        return 1
    ask.say("New Claude Code sessions use it. If a broker runs, restart it: until then it refuses "
            "`phiward run`. The command: `(cd ~ && phiward broker --service --write)`.")
    return 0


def stopped() -> str:
    """The stop message (Ctrl-C, the end of input): every write this run made, or none."""
    if not _WRITES:
        return "\nsetup stopped; nothing was written.\n"
    return ("\nsetup stopped. Before the stop it:\n" + "".join(f"  - {w}\n" for w in _WRITES)
            + "Nothing else was written. Run `phiward setup` again to go on.\n")
