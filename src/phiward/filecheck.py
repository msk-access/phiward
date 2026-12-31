"""Whether a file that one of Claude Code's own tools is about to open holds an identifier.

What Read gives back could be masked by a hook, but Claude Code keeps the file: it can send it, or its
changed lines, again later as it is (after `/compact`, after a change), and no hook runs then. So the
PreToolUse hook does not let such a file be opened. The shell shows it masked.

A plain command in the shell can make Claude Code keep its file too: a `grep` of one file, a `head`, `tail`
or `sed -n` when the lines it prints are the file's own (nothing in them was masked), and a `cat` whose
output is too long for that comparison. A pipe or a redirect in the command prevents it. No hook sees a `!`
command that a person types, nor the shell lines of a custom command: there the shell wrapper refuses (`typed`).

The rules are those of the shell's output (`sanitize.text_sanitizer`). `[sanitize] scan_allow` names files
that the operator knows to be clean. When a file cannot be checked in time, it is not opened.

A picture or a PDF has no text to read here, so no rule checks it: before Read opens one, the person is asked;
`[sanitize] pictures` makes that a warning or a refusal (`picture`).

Not covered: a file that gets an identifier after Claude Code opened it, and a picture inside a notebook."""

import os
import re
import shlex
from collections import Counter
from typing import Any, Dict, Iterator, List, Optional, Tuple

from phiward import replymask

TOOLS = {"Read", "NotebookRead", "Edit", "MultiEdit", "Write", "NotebookEdit"}
PICTURES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf")  # Read shows these as pictures
LIMIT = 16 << 20  # bytes; the time ends before it
KEPT = 10 << 20  # bytes; Claude Code keeps no larger file after a shell command
COMPARED = 20_000  # characters; it compares an output of up to 30,000 with the file (`cat -n`, marks: longer)
_GREP = {"grep", "egrep", "fgrep", "rg"}
_CAT = {"cat", "nl", "bat", "batcat"}
_BESIDE = {"echo", "printf", "true", ":"}  # next to another command, Claude Code looks at none of them
_QUOTED = re.compile(r"(?<![^\s;&|])#[^\n]*|\\.|'[^']*'|\"(?:\\.|[^\"\\])*\"", re.DOTALL)  # or a comment
_FIGURE = re.compile(r'\s*(?:"[\w./+-]+":\s*)?"?[A-Za-z0-9+/]+={0,2}(?:\\n)?"?,?\s*')  # base64, in a notebook
_LINE_END = re.compile(r"\r\n|\r|\n")
_MARK = re.compile(r"<[A-Z][A-Z0-9_]*>")
# COMMAND in the line that the shell wrapper gets: `... && eval 'COMMAND' < /dev/null && pwd -P >| FILE`, a quote in it as
# `'"'"'`. Read from the end: the lines of a session's env file stand before it
_QUOTE = r"""'([^']*)'|"((?:\\.|[^"\\])*)\""""
_TYPED = re.compile(rf"(?:^|\s)eval ((?:{_QUOTE})+)(?: < /dev/null)?(?: && pwd -P >\| .+)?\Z", re.DOTALL)

FOUND = "phiward: line {line} of this file holds what looks like an identifier ({kinds}). "
UNCHECKED = "phiward: this file could not be checked for identifiers ({why}). "
NOT_OPENED = ("Claude Code's own file tools would send it as it is, so they do not open it. {step} If the "
              "values are made up, the operator can add the file or its folder to `[sanitize] scan_allow` "
              "in phiward's user config.")
SHELL = ("Read it in the shell, where it is masked (`cat -n FILE | cat`, `sed -n '1,80p' FILE | cat`), and "
         "change it there (`sed` by line number, a short script); never write a mark such as `<MRNID>` into it.")
LESS = ("Claude Code saved this output, and the shell of this session does not open such files: ask the tool for less "
        "(a filter, fewer rows), so that its answer is shown, masked, and not saved.")
NO_SHELL = ("What shell commands print is not masked in this session either: ask the operator to run "
            "`phiward install claude` in their own terminal, then to start Claude Code again.")
PIPE = ("Claude Code keeps the file that a plain command such as this one reads, and can send it later as it "
        "is. Run it with `| cat` at its end.")

UNSEEN = "phiward cannot look inside a picture or a PDF for names and IDs. "
CHOOSE = {"warn": "`phiward setup --pictures warn` (a warning, no question)", "block": "`phiward setup --pictures block` (never sent)"}
NEXT = "For next time you can choose, in your own terminal: "
PDF = "The text of a PDF can be read in the shell, where it is masked: `pdftotext FILE -`. "


def _kept(command: str) -> List[Tuple[str, Optional[slice]]]:
    """The words of a shell command that may name a file which Claude Code keeps, each with the lines of the
    file that the command prints; None for `cat`, no line for `grep` (it is kept whatever it prints)."""
    text = _QUOTED.sub(lambda m: "" if m[0][0] == "#" else m[0], command)
    bare = _QUOTED.sub(lambda m: "_" * len(m[0]), text)
    if re.search(r"[|<>]", bare):
        return []
    parts, start = [], 0
    for m in re.finditer(r"[;&\n]+|\Z", bare):
        try:
            words = shlex.split(text[start:m.start()])
        except ValueError:
            return []  # bash does not run it either
        start = m.end()
        while words and re.match(r"\w+=", words[0]):
            del words[0]
        if words:
            parts.append(words)
    out: List[Tuple[str, Optional[slice]]] = []
    for name, *words in parts:
        count = re.findall(r"(?<!\S)-(?:n ?|-lines[= ])?(\d+)", " ".join(words)) or ["10"]
        lines = next(filter(None, (re.fullmatch(r"(\d+)(?:,(\d+))?p", w) for w in words)), None)
        if name in _GREP and len(parts) == 1:
            printed: Optional[slice] = slice(0)
        elif name in ("head", "tail"):
            printed = slice(int(count[-1])) if name == "head" else slice(-int(count[-1]), None)
        elif name == "sed" and lines:
            printed = slice(max(int(lines[1]) - 1, 0), int(lines[2] or lines[1]))
        elif name in _CAT:
            printed = None
        elif name in _BESIDE:
            continue
        else:
            return []
        out += [(w, printed) for w in words]
    return out


def _found(lines: List[str], mask: Any, path: str) -> str:
    """The first of `lines`, all from the file `path`, that `mask` changes, as the reason; or ""."""
    from phiward import inventory, sanitize, shellmask, tablefiles
    table = sanitize.Lines(sanitize.TextTable(mask, files=tablefiles.Files([path], "/")))

    def shown() -> Iterator[Tuple[int, str, str]]:
        for n, line in enumerate(lines, 1):
            if len(line) <= shellmask.MAX_LINE:
                yield from table.feed(line, n)
            elif not _FIGURE.fullmatch(line):
                yield n, line, sanitize.WITHHELD
        yield from table.rest()
    for n, line, out in shown():
        if len(line) > shellmask.MAX_LINE:
            return UNCHECKED.format(why=f"line {n} is longer than 1 MiB")
        if out not in (line, inventory.unfolded(line)):
            had = Counter(_MARK.findall(line))
            kinds = [k for k, many in Counter(_MARK.findall(out)).items() if many > had[k]]
            return FOUND.format(line=n, kinds=", ".join(kinds) or "a line that the masks withhold")
    return ""


def _allowed(path: str, cfg: Any) -> bool:
    """Whether the operator named the file, or a folder above it, in `[sanitize] scan_allow`."""
    return any((path + "/").startswith(os.path.realpath(a) + "/") for a in cfg.sanitize_scan_allow)


def _shown(name: str, path: str) -> bool:
    """Whether Read may show this file as a picture or a PDF. It goes by the name it is given (a link's own), and by the
    first bytes when that has no extension. For a name that is not there it tries another spelling (the narrow space
    before AM and PM in a macOS screenshot's name), so such a name counts too."""
    if name.lower().endswith(PICTURES) or path.lower().endswith(PICTURES):
        return True
    if os.path.splitext(name)[1] or not os.path.isfile(path):
        return False
    with open(path, "rb") as fh:
        return bool(re.match(rb"\x89PNG|\xff\xd8\xff|GIF8|RIFF....WEBP|%PDF-", fh.read(16), re.DOTALL))


def picture(payload: Dict[str, Any]) -> Tuple[str, str]:
    """What to do with a Read of a picture or a PDF, and what to say: ("ask" | "warn" | "block", text), or
    ("", "") for any other call. A config that cannot be used asks. Claude Code shows the question in every
    permission mode, and refuses the call where nobody can answer (measured with 2.1.327)."""
    from phiward import config, shellmask
    inp, cwd = payload.get("tool_input"), payload.get("cwd") or os.getcwd()
    name = inp.get("file_path") if payload.get("tool_name") == "Read" and isinstance(inp, dict) else None
    if not name or not isinstance(name, str):
        return "", ""
    path, what = name, "ask"
    try:
        path = os.path.realpath(os.path.join(cwd, os.path.expanduser(name)))
        if not _shown(name, path):
            return "", ""
        cfg = config.load(cwd)
        if _allowed(path, cfg):
            return "", ""
        what = "ask" if cfg.problem else cfg.sanitize_pictures
    except Exception:  # noqa: BLE001, S110 - then the question is put
        pass
    masked = os.environ.get(shellmask.PREFIX) == shellmask.launcher_path()
    text = PDF if masked and path.lower().endswith(".pdf") else ""
    if what == "block":
        return what, (UNSEEN + "The operator chose that none is opened ([sanitize] pictures). " + text +
                      "The operator can allow a file or a folder with `[sanitize] scan_allow` in phiward's user config.")
    if what == "warn":
        return what, f"{UNSEEN}The one that Claude opened now is sent as it is. To stop them next time, in your own terminal: {CHOOSE['block']}."
    return what, f"{UNSEEN}If you allow this one, it is sent as it is. {text}{NEXT}{CHOOSE['warn']} or {CHOOSE['block']}."


def _why_not(path: str, cwd: str, printed: Optional[slice], limit: int, made: Optional[Tuple[Any, Any]] = None) -> str:
    """What is in the file `path` that no tool may send, or "" (also for what is no file). `printed`: the lines
    that a shell command prints of it, None for `cat`. `made`: the config and its masks, when the caller has them."""
    from phiward import config, safeio, sanitize
    path = os.path.realpath(os.path.join(cwd, os.path.expanduser(path)))
    if path.lower().endswith(PICTURES) or not os.path.isfile(path):
        return ""
    if limit == KEPT < os.path.getsize(path):
        return ""
    cfg = made[0] if made else config.load(cwd)
    if _allowed(path, cfg):
        return ""
    try:
        data = safeio._read_bytes(path, LIMIT, follow=True)
    except PermissionError:
        return ""  # the tool cannot read it either
    except safeio.UnsafeFile as exc:
        return UNCHECKED.format(why=exc)
    text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "replace")
    lines = _LINE_END.split(text)
    if not lines[-1]:
        del lines[-1]
    mask = made[1] if made else sanitize.text_sanitizer(cfg)
    if len(text) + 8 * len(lines) < COMPARED if printed is None else _found(lines[printed], mask, path):
        return ""  # what the command prints is not the file's own text: Claude Code sees that
    return _found(lines, mask, path)


def refusal(payload: Dict[str, Any]) -> str:
    """Why the call of this PreToolUse payload may not go on, or ""."""
    from phiward import shellmask
    tool, inp = payload.get("tool_name"), payload.get("tool_input")
    if not isinstance(inp, dict):
        return ""
    shell = tool == "Bash"
    named = _kept(str(inp.get("command", ""))) if shell else \
        [(inp.get(k), slice(0)) for k in ("file_path", "notebook_path")] if tool in TOOLS else []
    cwd = payload.get("cwd") or os.getcwd()

    def check() -> str:
        return next(filter(None, (_why_not(p, cwd, printed, KEPT if shell else LIMIT)
                                  for p, printed in named if p and isinstance(p, str))), "")
    why = replymask.in_time(check, lambda why: UNCHECKED.format(why=why)) if named else ""
    if not why:
        return ""
    masked = os.environ.get(shellmask.PREFIX) == shellmask.launcher_path()
    return why + (NOT_OPENED.format(step=LESS if _kept_away(named, cwd) else SHELL) if masked and not shell else
                  PIPE if masked else NOT_OPENED.format(step=NO_SHELL))


def _kept_away(named: List[Tuple[Any, slice]], cwd: str) -> bool:
    """Whether a file is one that Claude Code saved and its sandbox hides from the shell (`hidden.STORES`)."""
    from phiward import hidden, pathid
    if os.environ.get("PHIWARD_LAUNCH_DEPTH"):
        return False  # there the shell opens the session's own config folder
    files = [os.path.realpath(os.path.join(cwd, os.path.expanduser(p))) for p, _ in named if p and isinstance(p, str)]
    return any(pathid.inside(f, os.path.realpath(s)) for f in files for s in hidden.stores())


def typed(line: str, made: Tuple[Any, Any]) -> str:
    """Why the shell wrapper may not run `line` (`_TYPED`), or "". `made`: the config and its masks."""
    said = _TYPED.search(line)
    command = "".join(m[1] or re.sub(r'\\([$`"\\])', r"\1", m[2] or "")
                      for m in re.finditer(_QUOTE, said[1], re.DOTALL)) if said else ""
    named, cwd = _kept(command), os.getcwd()
    why = replymask.in_time(lambda: next(filter(None, (_why_not(p, cwd, printed, KEPT, made) for p, printed in named)), ""),
                            lambda why: UNCHECKED.format(why=why)) if named else ""
    return why and why + PIPE
