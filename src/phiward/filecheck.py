"""Whether a file that one of Claude Code's own tools is about to open holds an identifier.

What Read gives back could be masked by a hook, but Claude Code keeps the file: it can send it, or its
changed lines, again later as it is (after `/compact`, after a change), and no hook runs then. So the
PreToolUse hook does not let such a file be opened. The shell shows it masked, and Claude Code does not
keep what `cat` prints. A plain `grep` of one file makes Claude Code keep that file too.

The rules are those of the shell's output (`sanitize.text_sanitizer`). `[sanitize] scan_allow` names files
that the operator knows to be clean. When a file cannot be checked in time, it is not opened.

Not covered: an image or a PDF, which has no text to read here, and a file that gets an identifier after
Claude Code opened it."""

import os
import re
import shlex
from collections import Counter
from typing import Any, Dict, Iterator, List, Tuple

from phiward import replymask

TOOLS = {"Read", "NotebookRead", "Edit", "MultiEdit", "Write", "NotebookEdit"}
PICTURES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf")  # Read shows these as pictures
LIMIT = 16 << 20  # bytes; the time ends before it
_GREP = {"grep", "egrep", "fgrep", "rg"}
_QUOTED = re.compile(r"\\.|'[^']*'|\"(?:\\.|[^\"\\])*\"", re.DOTALL)
_LINE_END = re.compile(r"\r\n|\r|\n")
_MARK = re.compile(r"<[A-Z][A-Z0-9_]*>")

FOUND = "phiward: line {line} of this file holds what looks like an identifier ({kinds}). "
UNCHECKED = "phiward: this file could not be checked for identifiers ({why}). "
NOT_OPENED = ("Claude Code's own file tools would send it as it is, so they do not open it. {step} If the "
              "values are made up, the operator can add the file or its folder to `[sanitize] scan_allow` "
              "in phiward's user config.")
SHELL = ("Read it in the shell, where it is masked (`cat -n FILE`, `sed -n '1,80p' FILE`), and change it there "
         "(`sed` by line number, a short script); never write a mark such as `<MRNID>` into it.")
NO_SHELL = ("What shell commands print is not masked in this session either: ask the operator to run "
            "`phiward install claude` in their own terminal, then to start Claude Code again.")
GREP = ("Claude Code keeps a file that a plain `grep` names, and can send it later as it is. Run it with "
        "`| cat` at its end.")


def _grepped(command: str) -> List[str]:
    """The words of a plain `grep` command that may name its file; none for any other command."""
    if re.search(r"[|;&<>\n]", _QUOTED.sub("_", command)):
        return []
    try:
        words = shlex.split(command)
    except ValueError:
        return []  # bash does not run it either
    while words and re.match(r"\w+=", words[0]):
        del words[0]
    return words[1:] if words and words[0] in _GREP else []


def _why_not(path: str, cwd: str) -> str:
    """What is in the file `path` that no tool may send, or "" (also for what is no file)."""
    from phiward import config, inventory, safeio, sanitize, shellmask
    path = os.path.realpath(os.path.join(cwd, os.path.expanduser(path)))
    if path.lower().endswith(PICTURES) or not os.path.isfile(path):
        return ""
    cfg = config.load(cwd)
    if any((path + "/").startswith(os.path.realpath(a) + "/") for a in cfg.sanitize_scan_allow):
        return ""
    try:
        data = safeio._read_bytes(path, LIMIT, follow=True)
    except PermissionError:
        return ""  # the tool cannot read it either
    except safeio.UnsafeFile as exc:
        return UNCHECKED.format(why=exc)
    text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "replace")
    lines = sanitize.Lines(sanitize.TextTable(sanitize.text_sanitizer(cfg)))

    def shown() -> Iterator[Tuple[int, str, str]]:
        for n, line in enumerate(_LINE_END.split(text), 1):
            yield from lines.feed(line, n) if len(line) <= shellmask.MAX_LINE else [(n, line, sanitize.WITHHELD)]
        yield from lines.rest()
    for n, line, out in shown():
        if out not in (line, inventory.unfolded(line)):
            had = Counter(_MARK.findall(line))
            kinds = [k for k, many in Counter(_MARK.findall(out)).items() if many > had[k]]
            return FOUND.format(line=n, kinds=", ".join(kinds) or "a line that the masks withhold")
    return ""


def refusal(payload: Dict[str, Any]) -> str:
    """Why the call of this PreToolUse payload may not go on, or ""."""
    from phiward import shellmask
    tool, inp = payload.get("tool_name"), payload.get("tool_input")
    if not isinstance(inp, dict):
        return ""
    grep = tool == "Bash"
    named = _grepped(str(inp.get("command", ""))) if grep else \
        [inp.get(k) for k in ("file_path", "notebook_path")] if tool in TOOLS else []
    cwd = payload.get("cwd") or os.getcwd()

    def check() -> str:
        return next(filter(None, (_why_not(p, cwd) for p in named if p and isinstance(p, str))), "")
    why = replymask.in_time(check, lambda why: UNCHECKED.format(why=why)) if named else ""
    if not why:
        return ""
    masked = os.environ.get(shellmask.PREFIX) == shellmask.launcher_path()
    return why + (NOT_OPENED.format(step=SHELL) if masked and not grep else GREP if masked else
                  NOT_OPENED.format(step=NO_SHELL))
