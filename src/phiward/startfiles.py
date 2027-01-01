"""The files Claude Code sends to the model as instructions, checked for identifiers.

Claude Code reads them itself, at the start of a session and again after `/clear`, a compaction or
a move to another folder (`/cd`), and no hook can change or stop that: `CLAUDE.md` (`AGENTS.md`
where there is none), `CLAUDE.local.md` and `.claude/rules` of the project and of the folders above
it, the operator's own, what they import with `@path`, a chosen output style, and the memory
folder's `MEMORY.md`. The files of these names deeper in the project, and the skills, commands and
agents of the project and up to the top of its repository, follow when they are used. Measured with
Claude Code 2.1.327: links to files and folders are followed too; an `@path` in bold, in a table
cell or with `#part` is followed, one in code, in quotes or in a comment is not; of the skills only
`skills/NAME/SKILL.md` is read.

So with an identifier in one, no request may be made: `phiward launch` refuses to start, and the
prompt check holds each prompt of a session. The session-start hook makes the answer and keeps it in
`~/.phiward/held` until Claude Code reads the files again: mending a file does not take back what it
holds already, and a file that changes later was read clean. Under `launch` no start hook runs: the
first prompt of a session ID (`/clear` gives a new one) makes the answer, and it is kept in the
session's own config folder.

A file in a protected folder (an import, a link) holds the prompts too, whatever it holds: it is
not opened.

The rules are `sanitize.text_sanitizer`'s. E-mail addresses are not among them: ordinary
instructions hold them (38 of 488 public READMEs; any other of the clinical rules in 3)."""

import hashlib
import json
import os
import re
import time
from typing import Any, Dict, Iterable, Iterator, NamedTuple, Optional, Sequence, Set, Tuple

from phiward import claude_settings, config, hidden, pathid, paths, safeio, sanitize

BUDGET = 1.5  # seconds for the walk below the project
OWN = 2.0  # seconds for the skills, commands and agents of the project and the folders above it
LIMIT = 1 << 20  # bytes of one file; Claude Code itself reads far less
IMPORTS = 5  # how deep Claude Code follows `@path`
KEEP_DAYS = 30
NAMES = ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md")
# folders of `.claude` whose text is sent when it is used
USED = ("output-styles", "skills", "commands", "agents", "agent-memory")
# also in bold or italics; `#part` names a part of the file
_IMPORT = re.compile(r"(?<![^\W_])(?<![`@])@((?:~/|\.{0,2}/)?[\w.\-](?:\\ |[^\s`,;:)\]#])*)")
_TOO_LARGE = "too large to check"
_PROTECTED = "protected"


class Finding(NamedTuple):
    path: str
    line: int  # 0: the file as a whole
    kinds: Tuple[str, ...]


def _texts(folder: str, until: Optional[float] = None) -> Iterator[str]:
    """Every Markdown file below `folder`, through links too, each folder once. Of a skill only
    its SKILL.md: the files beside it are read by a tool, when they are needed."""
    if os.path.basename(folder) == "skills":
        if os.path.isdir(folder):
            yield from (os.path.join(folder, s, "SKILL.md") for s in sorted(os.listdir(folder)))
        return
    seen: Set[str] = set()
    for d, dirs, files in os.walk(folder, followlinks=True):
        if until is not None and time.monotonic() > until:
            return
        real = os.path.realpath(d)
        if real in seen:
            dirs[:] = []
            continue
        seen.add(real)
        yield from (os.path.join(d, f) for f in sorted(files) if f.endswith(".md"))


def _nested(project: str, until: float, protected: paths.ProtectedSet) -> Iterator[str]:
    """The instruction files below the project folder, not in a `protected` one (no tool reads
    there, so they are not sent), until the time `until`."""
    from phiward import wholetool
    for d, dirs, files in os.walk(project):
        if time.monotonic() > until:
            return
        # by the text of the path, which is quick: `project` is resolved and the walk follows no link
        dirs[:] = [x for x in dirs if not claude_settings._skipped(
            os.path.join(d, x), wholetool.SKIP_TREES) and
            protected._relation_one(paths._fold(os.path.join(d, x))) != paths.INSIDE]
        yield from (os.path.join(d, f) for f in files if f in NAMES)
        if os.path.basename(d) == ".claude":
            for used in ("rules",) + USED:
                yield from _texts(os.path.join(d, used), until)


def _memory(project: str, conf: str, transcript: str) -> Iterator[str]:
    """Where the memory index of a session may be: the folder a setting names, beside the
    session's transcripts, or in the folder of the repository's main work tree (its worktrees
    share one)."""
    named = claude_settings._first(claude_settings.levels(project, pathid.home()),
                                   "autoMemoryDirectory")
    if isinstance(named, str):
        yield os.path.join(os.path.expanduser(named), "MEMORY.md")
    if transcript:
        yield os.path.join(os.path.dirname(transcript), "memory", "MEMORY.md")
    tops = hidden.main_work_trees(project)
    for dot_git in config.enclosing_git_dirs(project):  # and that of each repository around it, to be sure
        tops += [os.path.dirname(g) for g in config.git_dirs(dot_git) if os.path.basename(g) == ".git"]
    for top in dict.fromkeys(tops):
        yield os.path.join(hidden.own_folder(top, conf), "memory", "MEMORY.md")


def files(project: str, conf: str, memory: Iterable[str], protected: paths.ProtectedSet) -> Iterator[str]:
    """The instruction files of a session in `project` with the Claude Code config folder `conf`
    and the `memory` files; some may not exist."""
    project = os.path.realpath(project)
    # skills and the like count up to the top of the repository, the rest up to `/`
    top = next((os.path.dirname(g) for g in config.enclosing_git_dirs(project)), project)
    folder, own = project, []
    while folder != os.path.dirname(folder):  # Claude Code leaves `/` itself out
        dot = os.path.join(folder, ".claude")
        yield from (os.path.join(d, n) for d in (folder, dot) for n in NAMES)
        yield from _texts(os.path.join(dot, "rules"))
        if pathid.inside(folder, top):
            own += [os.path.join(dot, used) for used in USED]
        folder = os.path.dirname(folder)
    yield from (os.path.join(conf, n) for n in NAMES)
    yield from _texts(os.path.join(conf, "rules"))
    yield from _texts(os.path.join(conf, "output-styles"))
    yield from memory
    until = time.monotonic() + OWN
    for place in own:
        yield from _texts(place, until)
    if not pathid.inside(pathid.home(), project):  # a session in the home folder: no walk of it
        yield from _nested(project, time.monotonic() + BUDGET, protected)


def _read(path: str) -> Optional[str]:
    """The text of a file, or None when Claude Code cannot read it either."""
    try:
        return safeio._read_bytes(path, LIMIT).decode("utf-8", "replace")
    except safeio.UnsafeFile as exc:
        if "large" in str(exc):
            raise
        return None
    except OSError:
        return None


def check(cfg: config.Config, project: str, conf: str,
          memory: Iterable[str] = ()) -> Optional[Finding]:
    """The first instruction file of this session that holds an identifier or lies in a protected
    folder (for an import: the file and the line that name it), or None. `[sanitize] scan_allow`
    spares a file, not what it imports. Raises SanitizerError when the rules cannot be used."""
    from phiward.promptscan import _kinds
    san = sanitize.text_sanitizer(cfg)
    allow = [os.path.realpath(a) for a in cfg.sanitize_scan_allow]
    protected = paths.ProtectedSet(cfg.all_roots, cfg.patterns)
    # in a launched session the kernel decides about a path that the walk cannot resolve: Claude Code
    # opens no such file there either, and the session's own folder is one on macOS
    protected.fail_closed = not _own()
    seen: Set[str] = set()
    for named in files(project, conf, memory, protected):
        todo = [(named, 0, named, 0)]
        while todo:
            path, depth, by, at = todo.pop()
            real = os.path.realpath(path)
            if real in seen:
                continue
            seen.add(real)
            spared = any(pathid.inside(real, a) for a in allow)
            if not spared and os.path.isfile(real) and protected.relation(real) == paths.INSIDE:
                while not at and protected.relation(os.path.realpath(os.path.dirname(by))) == paths.INSIDE:
                    by = os.path.dirname(by)  # the link to a folder, not what lies in it
                return Finding(by, at, (_PROTECTED,))
            try:
                text = _read(real)
            except safeio.UnsafeFile:
                if spared:
                    continue
                return Finding(path, 0, (_TOO_LARGE,))
            if text is None:
                continue
            shown = sanitize.Lines(sanitize.TextTable(san)).read(text.splitlines())
            for n, (line, out) in enumerate(shown, 1):
                plain = sanitize.normalize(line)
                kinds = tuple(_kinds(out, plain)) if out != plain else ()
                if kinds and not spared:
                    return Finding(path, n, kinds)
                if depth < IMPORTS:
                    todo += [(os.path.join(os.path.dirname(path), os.path.expanduser(
                        m.group(1).replace("\\ ", " ").rstrip(".*_~"))), depth + 1, path, n)
                        for m in _IMPORT.finditer(line)]
    return None


def where(cfg: config.Config, f: Finding) -> str:
    """The finding in words: the file (an identifier in its own name masked), the line, the kind."""
    home = pathid.home().rstrip("/") + "/"
    path = os.path.normpath(f.path)
    path = "~/" + path[len(home):] if path.startswith(home) else path
    return (sanitize.text_sanitizer(cfg).clean(path) + (f", line {f.line}" if f.line else "")
            + f" ({', '.join(f.kinds)})")


def _why(cfg: config.Config, f: Finding) -> str:
    """Why no request may go out, and the step for it."""
    if _TOO_LARGE in f.kinds:
        return (f"it is over 1 MiB: {where(cfg, f)}. Make it smaller, or list it in [sanitize] "
                "scan_allow when you know what it holds (docs/configuration.md)")
    if _PROTECTED in f.kinds:
        return (f"it lies in a protected folder, or brings in a file of one: {where(cfg, f)}. Take the "
                "`@path` or the link out, or list the file it leads to in [sanitize] scan_allow when it "
                "holds no patient data (docs/configuration.md)")
    return (f"it holds an identifier: {where(cfg, f)}. Take it out of the file, or list the file "
            "in [sanitize] scan_allow when its data is made up (docs/configuration.md)")


# ---- the answer kept for a session ----------------------------------------------------------------

def _own() -> str:
    """Under `launch`, the session's own config folder: it takes files, which ~/.phiward does not
    there. Else ""."""
    return (os.environ.get("PHIWARD_LAUNCH_DEPTH") and pathid.claude_config_dir()) or ""


def _folder() -> str:
    own = _own()
    return os.path.join(own, "phiward-held") if own else os.path.join(pathid.home(), ".phiward", "held")


def _record(session: str) -> str:
    return os.path.join(_folder(), hashlib.sha256(session.encode("utf-8", "replace")).hexdigest()[:32])


def _reason(cfg: config.Config, payload: Dict[str, Any], tops: Sequence[str]) -> str:
    """Why a session in the folders `tops` is held, or ""."""
    transcript = payload.get("transcript_path")
    conf = pathid.claude_config_dir() or os.path.join(pathid.home(), ".claude")
    for top in tops:
        f = check(cfg, top, conf,
                  _memory(top, conf, transcript if isinstance(transcript, str) else ""))
        if f is not None:
            return (f"Claude Code sends this file with each request, and {_why(cfg, f)}. Then type "
                    "/clear or start a new session: until then no prompt is sent.")
    return ""


def _places(payload: Dict[str, Any]) -> Tuple[str, str]:
    """(the project's folder, the folder the session is in). `/cd` moves only the second, and
    Claude Code then sends that folder's files too."""
    cwd = os.path.realpath(payload["cwd"])
    return os.path.realpath(os.environ.get("CLAUDE_PROJECT_DIR") or cwd), cwd


def _store(session: str, why: str, tops: Sequence[str]) -> None:
    safeio.write_new(_record(session), json.dumps({"why": why, "tops": list(tops)}))


def at_start(cfg: config.Config, payload: Dict[str, Any]) -> str:
    """The session-start hook: check the files, keep the answer for the prompts that follow (with
    a session ID), and return why they are held ("" when they are not)."""
    session = payload.get("session_id")
    keep = isinstance(session, str) and bool(session)
    if keep:
        os.makedirs(_folder(), mode=0o700, exist_ok=True)
        if os.path.lexists(_record(session)):
            os.unlink(_record(session))  # when this check fails, the prompt check makes its own
    project, cwd = _places(payload)
    tops = [project] + ([] if pathid.inside(cwd, project) else [cwd])
    why = _reason(cfg, payload, tops)
    if keep:
        _store(session, why, tops)
        old = time.time() - KEEP_DAYS * 86400
        for e in list(os.scandir(_folder())):
            if e.stat(follow_symlinks=False).st_mtime < old:
                os.unlink(e.path)
    return why


def held(cfg: config.Config, payload: Dict[str, Any]) -> str:
    """The prompt hook: why this session's prompts are held, or "". Without an answer from the
    session's start the files are checked now, and so are those of a folder the session moved to."""
    if cfg.problem or not cfg.has_protected_paths:
        return ""
    session = payload.get("session_id")
    if not (isinstance(session, str) and session):
        return at_start(cfg, payload)
    try:
        kept = json.loads(safeio.read_text(_record(session)))
    except FileNotFoundError:
        return at_start(cfg, payload)
    project, cwd = _places(payload)
    # a launched session can write its own record: that may hold the prompts, not spare a folder
    why, tops = str(kept["why"]), [project] if _own() else list(kept["tops"])
    if not why and not any(pathid.inside(cwd, t) for t in tops):
        why = _reason(cfg, payload, [cwd])
        _store(session, why, tops + [cwd])
    return why


def refuse_launch(cfg: config.Config, tops: Sequence[str], conf: str, memory: bool) -> str:
    """Why `launch` may not start with these project folders and this trusted copy of Claude
    Code's config folder (its memory only when the session gets it), or ""."""
    index = [os.path.join(conf, "auto-memory", "MEMORY.md")] if memory else []
    for top in tops:
        f = check(cfg, top, conf, index)
        if f is not None:
            return f"Claude Code would send this file with each request, and {_why(cfg, f)}"
    return ""
