"""The files Claude Code sends to the model as instructions, checked for identifiers.

Claude Code reads them itself, at the start of a session and again after `/clear` or a compaction,
and no hook can change or stop that: `CLAUDE.md`, `CLAUDE.local.md` and `.claude/rules` of the
project and of the folders above it, the operator's own, what they import with `@path`, and the
memory folder's `MEMORY.md`. The `CLAUDE.md` files deeper in the project and the project's skills,
commands and agents follow when they are used.

So with an identifier in one, no request may be made. In Mode A the session-start hook checks them
and keeps the answer for the session in `~/.phiward/held`, and the prompt check holds each prompt.
The answer stays until Claude Code reads the files again: mending a file does not take back what
it holds already, and a file that changes later was read clean. `phiward launch` refuses to start.

The rules are `sanitize.text_sanitizer`'s. E-mail addresses are not among them: ordinary
instructions hold them (38 of 488 public READMEs; any other of the clinical rules in 3)."""

import hashlib
import json
import os
import re
import time
from typing import Any, Dict, Iterable, Iterator, NamedTuple, Optional, Sequence, Set, Tuple

from phiward import claude_settings, config, pathid, safeio, sanitize

BUDGET = 1.5  # seconds for the walk below the project
LIMIT = 1 << 20  # bytes of one file; Claude Code itself reads far less
IMPORTS = 5  # how deep Claude Code follows `@path`
KEEP_DAYS = 30
NAMES = ("CLAUDE.md", "CLAUDE.local.md")
USED = ("rules", "skills", "commands", "agents")  # folders of `.claude` whose text is sent
_IMPORT = re.compile(r"(?<![\w`@])@((?:~/|\.{0,2}/)?[\w.\-][^\s`,;:)\]]*)")
_TOO_LARGE = "too large to check"


class Finding(NamedTuple):
    path: str
    line: int  # 0: the file as a whole
    kinds: Tuple[str, ...]


def _texts(folder: str, until: Optional[float] = None) -> Iterator[str]:
    """Every Markdown file below `folder`."""
    for d, _dirs, files in os.walk(folder):
        if until is not None and time.monotonic() > until:
            return
        yield from (os.path.join(d, f) for f in sorted(files) if f.endswith(".md"))


def _nested(project: str, until: float) -> Iterator[str]:
    """The instruction files below the project folder, until the time `until`."""
    from phiward import wholetool
    for d, dirs, files in os.walk(project):
        if time.monotonic() > until:
            return
        dirs[:] = [x for x in dirs if not claude_settings._skipped(
            os.path.join(d, x), wholetool.SKIP_TREES)]
        yield from (os.path.join(d, f) for f in files if f in NAMES)
        if os.path.basename(d) == ".claude":
            for used in USED:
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
    tops = [os.path.realpath(project)]
    for dot_git in config.enclosing_git_dirs(project):
        tops += [os.path.dirname(g) for g in config.git_dirs(dot_git)
                 if os.path.basename(g) == ".git"]
    for top in dict.fromkeys(tops):
        slug = re.sub(r"[^A-Za-z0-9]", "-", top)
        yield os.path.join(conf, "projects", slug, "memory", "MEMORY.md")


def files(project: str, conf: str, memory: Iterable[str] = ()) -> Iterator[str]:
    """The instruction files of a session in `project` with the Claude Code config folder `conf`
    and the `memory` files; some may not exist."""
    project = os.path.realpath(project)
    folder = project
    while folder != os.path.dirname(folder):  # Claude Code leaves `/` itself out
        yield from (os.path.join(folder, n) for n in NAMES)
        yield os.path.join(folder, ".claude", "CLAUDE.md")
        yield from _texts(os.path.join(folder, ".claude", "rules"))
        folder = os.path.dirname(folder)
    yield os.path.join(conf, "CLAUDE.md")
    yield from _texts(os.path.join(conf, "rules"))
    yield from memory
    if not pathid.inside(pathid.home(), project):  # a session in the home folder: no walk of it
        yield from _nested(project, time.monotonic() + BUDGET)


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
    """The first identifier in an instruction file of this session, or None. `[sanitize]
    scan_allow` spares a file. Raises SanitizerError when the rules cannot be used."""
    from phiward.promptscan import _kinds
    san = sanitize.text_sanitizer(cfg)
    allow = [os.path.realpath(a) for a in cfg.sanitize_scan_allow]
    seen: Set[str] = set()
    for named in files(project, conf, memory):
        todo = [(named, 0)]
        while todo:
            path, depth = todo.pop()
            real = os.path.realpath(path)
            if real in seen or any(pathid.inside(real, a) for a in allow):
                continue
            seen.add(real)
            try:
                text = _read(real)
            except safeio.UnsafeFile:
                return Finding(path, 0, (_TOO_LARGE,))
            if text is None:
                continue
            table = sanitize.TextTable(san)
            for n, line in enumerate(text.splitlines(), 1):
                plain, out = sanitize.normalize(line), table.line(line)
                kinds = tuple(_kinds(out, plain)) if out != plain else ()
                if kinds:
                    return Finding(path, n, kinds)
                if depth < IMPORTS:
                    todo += [(os.path.join(os.path.dirname(path), os.path.expanduser(
                        m.group(1).rstrip("."))), depth + 1) for m in _IMPORT.finditer(line)]
    return None


def where(cfg: config.Config, f: Finding) -> str:
    """The finding in words: the file (an identifier in its own name masked), the line, the kind."""
    home = pathid.home().rstrip("/") + "/"
    path = os.path.normpath(f.path)
    path = "~/" + path[len(home):] if path.startswith(home) else path
    return (sanitize.text_sanitizer(cfg).clean(path) + (f", line {f.line}" if f.line else "")
            + f" ({', '.join(f.kinds)})")


STEP = ("Take it out of the file, or list the file in [sanitize] scan_allow when its data is made up"
        " (docs/configuration.md)")


# ---- Mode A: the answer kept for a session --------------------------------------------------------

def _folder() -> str:
    return os.path.join(pathid.home(), ".phiward", "held")


def _record(session: str) -> str:
    return os.path.join(_folder(), hashlib.sha256(session.encode("utf-8", "replace")).hexdigest()[:32])


def _reason(cfg: config.Config, payload: Dict[str, Any]) -> str:
    transcript = payload.get("transcript_path")
    project = os.environ.get("CLAUDE_PROJECT_DIR") or payload["cwd"]  # as the hook judges
    conf = pathid.claude_config_dir() or os.path.join(pathid.home(), ".claude")
    f = check(cfg, project, conf,
              _memory(project, conf, transcript if isinstance(transcript, str) else ""))
    return "" if f is None else (
        "Claude Code sends this file with each request, and it holds an identifier: "
        f"{where(cfg, f)}. {STEP}. Then type /clear or start a new session: until then no "
        "prompt is sent.")


def at_start(cfg: config.Config, payload: Dict[str, Any]) -> str:
    """The session-start hook: check the files, keep the answer for the prompts that follow, and
    return why they are held ("" when they are not)."""
    why = _reason(cfg, payload)
    session = payload.get("session_id")
    if isinstance(session, str) and session:
        os.makedirs(_folder(), mode=0o700, exist_ok=True)
        path = _record(session)
        safeio.replace_checked(path, safeio.snapshot(path), json.dumps({"why": why}))
        old = time.time() - KEEP_DAYS * 86400
        for e in list(os.scandir(_folder())):
            if e.stat(follow_symlinks=False).st_mtime < old:
                os.unlink(e.path)
    return why


def held(cfg: config.Config, payload: Dict[str, Any]) -> str:
    """The prompt hook: why this session's prompts are held, or "". Without an answer from the
    session's start the files are checked now. Under `launch` they were, before the start."""
    from phiward import wholetool
    if cfg.problem or not cfg.has_protected_paths or wholetool.already_confined(dict(os.environ)):
        return ""
    session = payload.get("session_id")
    if isinstance(session, str) and session:
        try:
            return str(json.loads(safeio.read_text(_record(session)))["why"])
        except FileNotFoundError:
            pass
    return at_start(cfg, payload)


def refuse_launch(cfg: config.Config, tops: Sequence[str], conf: str, memory: bool) -> str:
    """Why `launch` may not start with these project folders and this trusted copy of Claude
    Code's config folder (its memory only when the session gets it), or ""."""
    index = [os.path.join(conf, "auto-memory", "MEMORY.md")] if memory else []
    for top in tops:
        f = check(cfg, top, conf, index)
        if f is not None:
            return ("Claude Code would send this file with each request, and it holds an "
                    f"identifier: {where(cfg, f)}. {STEP}")
    return ""

