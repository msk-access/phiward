"""The hook under `phiward launch`: a fast, helpful first layer.

Under `launch` the kernel decides about every file the tool touches, so the hook only has to
turn an attempt at a protected path into a helpful refusal (use the gateway) before the tool
wastes a turn on a kernel error. It loads only `json`, `os` and the gateway's command parser
(to allow a whole `phiward run|copy` call): the protected paths come from
`PHIWARD_HOOK_ROOTS`, which `launch` sets in the tool's environment. Allow is
silence; deny is exit 2 with one short line. A payload it cannot read is allowed: the kernel is
the boundary here, and this layer must never stop work by mistake.
"""

import json
import os
import re
import sys

REASON = ("phiward: that path is protected; read it with `phiward run -- CMD` "
          "(see AGENTS.md)")

# --- after a call the kernel refused (PostToolUseFailure): the step for a file that runs later --
# What other tools run later (claude_settings.RUNS_LATER_DIRS, RUNS_LATER_FILES) and git's control
# files (wholetool.GIT_CONTROL): launch keeps them read-only, so a write gets the kernel's bare
# error. This file loads no phiward code, so it holds the same names (a test compares them).
LATER_DIRS = (".claude", ".vscode", ".idea", ".cursor", ".gemini", ".codex")
LATER_FILES = (".mcp.json", ".gitmodules", ".ripgreprc", ".Rprofile", ".Renviron")
GIT_CONTROL = ("config", "commondir", "gitdir", "hooks", "info", "modules", "worktrees",
               "config.worktree", "shallow", "objects/info/alternates")
WRITE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
# the kernel's refusal: EPERM (macOS's sandbox) or EROFS (a read-only bind on Linux), as Node,
# the shell and Python word it
REFUSED = re.compile(r"operation not permitted|read-only file system|\bEPERM\b|\bEROFS\b",
                     re.IGNORECASE)
LATER_STEP = ("phiward: {} is read-only in a launch session (other tools or git run it later); "
              "ask the user to change it in their own terminal, outside launch, or to bring "
              "Claude Code's own files in with `phiward carryover add`")
# the words of an error that can be a path: cut at blanks, quotes, colons and brackets
PATH_WORDS = re.compile(r"[^\s'\"`:,;()\[\]<>]+")


PATH_FIELDS = ("file_path", "path", "notebook_path", "pattern")


def roots_of(text: str):
    """The roots of `PHIWARD_HOOK_ROOTS` (raises ValueError when it is not JSON)."""
    return [r for r in json.loads(text) if isinstance(r, str) and r.startswith("/")]


def keys_of(roots, fold: bool):
    """The roots as `_protected` compares them (the masking check builds them the same way)."""
    return [(r.rstrip("/").casefold() if fold else r.rstrip("/")) for r in roots]


def _protected(s: str, keys, cwd: str, fold: bool) -> bool:
    cand = s.casefold() if fold else s
    if any(k in cand for k in keys):
        return True
    if s.startswith(("/", "~", ".")) and len(s) < 4096 and "\n" not in s:
        p = os.path.realpath(os.path.join(cwd, os.path.expanduser(s)))
        p = p.casefold() if fold else p
        return any(p == k or p.startswith(k + "/") for k in keys)
    return False


def main() -> int:
    try:
        roots = roots_of(os.environ.get("PHIWARD_HOOK_ROOTS", "[]"))
        payload = json.load(sys.stdin)
    except (ValueError, OSError):
        return 0
    if not isinstance(payload, dict):
        return 0
    if payload.get("hook_event_name", "PreToolUse") != "PreToolUse":
        # the words of core.REWIRE_STEP (this file loads no phiward code)
        sys.stderr.write("phiward: this hook is a PreToolUse hook; this event is refused: ask "
                         "the operator to reinstall phiward or to run `(cd ~ && phiward install "
                         "claude --user --write)` in their own terminal\n")
        return 2
    fold = sys.platform == "darwin"
    keys = keys_of(roots, fold)
    tool = payload.get("tool_name") or payload.get("toolName") or ""
    inp = payload.get("tool_input") or payload.get("toolArgs") or {}
    cwd = payload.get("cwd") or os.getcwd()
    if not isinstance(inp, dict):
        return 0
    if tool in ("Bash", "bash"):
        cmd = inp.get("command", "")
        if not isinstance(cmd, str):
            return 0
        if "phiward" in cmd:
            # a whole gateway call names protected paths by design
            from phiward import gateway
            if gateway.parse_call(cmd) is not None:
                return 0
        texts = [cmd]
    else:
        # only where a file tool goes, not what it writes: a script may name the data folder
        #
        texts = [inp[f] for f in PATH_FIELDS if isinstance(inp.get(f), str)]
    for s in texts:
        if _protected(s, keys, cwd, fold):
            sys.stderr.write(REASON + "\n")
            return 2
    return 0


def _later_name(parts) -> str:
    """The first entry of `parts` (a path below a top, split at `/`) that runs later: a folder of
    LATER_DIRS, a last name of LATER_FILES or a git control file (`.git/hooks`), as written; or
    "". Names compare case-folded, as launch's lists do."""
    folded = [p.casefold() for p in parts]
    for i, p in enumerate(folded):
        if p in {n.casefold() for n in LATER_DIRS} or (
                i == len(parts) - 1 and p in {n.casefold() for n in LATER_FILES}):
            return parts[i]
        if p == ".git":
            rest = "/".join(folded[i + 1:])
            for c in GIT_CONTROL:
                if rest == c or rest.startswith(c + "/"):
                    return "/".join(parts[i:i + 1 + c.count("/") + 1])
    return ""


def _below_a_top(s: str, cwd: str, tops: list) -> str:
    """What the path `s` (resolved against `cwd`) names that runs later, below one of launch's
    tops; or "". A name above a top (the project of a worktree under `.claude`) does not count."""
    if "\x00" in s:
        return ""
    target = os.path.normpath(os.path.join(cwd, os.path.expanduser(s)))
    fold = sys.platform == "darwin"
    for top in tops:
        if not (isinstance(top, str) and top.startswith("/")):
            continue
        prefix = top.rstrip("/") + "/"
        if (target.casefold().startswith(prefix.casefold()) if fold
                else target.startswith(prefix)):
            return _later_name(target[len(prefix):].split("/"))
    return ""


def _named(tool: str, inp: dict, error: str, cwd: str) -> str:
    """What a failed call wrote to that runs later, below one of launch's tops
    (PHIWARD_HOOK_TOPS), or "": for a file tool its target; for Bash the first path in the error
    (the shell, cp or Python names the file it could not write on the line of the refusal),
    never one the command names."""
    tops = json.loads(os.environ.get("PHIWARD_HOOK_TOPS", "[]"))
    if not isinstance(tops, list):
        return ""
    if tool in ("Bash", "bash"):
        # only the lines that hold the refusal: the error is the exit code, then the output
        paths = [w for line in error.splitlines() if REFUSED.search(line)
                 for w in PATH_WORDS.findall(line)]
    else:
        paths = [next((inp[f] for f in ("file_path", "notebook_path")
                       if isinstance(inp.get(f), str)), "")]
    return next((n for n in (_below_a_top(s, cwd, tops) for s in paths if s) if n), "")


def failed() -> int:
    """PostToolUseFailure, after the kernel refused a call: for a write to a file that runs later
    (read-only under launch), the step, as context beside the error. It adds context only and
    never refuses: the call has failed already. Anything it cannot read, and any other failure,
    gets nothing."""
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict) or \
                payload.get("hook_event_name") != "PostToolUseFailure" or \
                payload.get("is_interrupt") is True:
            return 0
        tool = payload.get("tool_name") or ""
        inp = payload.get("tool_input")
        error = payload.get("error")
        if tool not in WRITE_TOOLS + ("Bash", "bash") or not isinstance(inp, dict) or \
                not isinstance(error, str) or not REFUSED.search(error):
            return 0
        name = _named(tool, inp, error, payload.get("cwd") or os.getcwd())
        if not name:
            return 0
        sys.stdout.write(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PostToolUseFailure",
            "additionalContext": LATER_STEP.format(name)}}) + "\n")
    except Exception:  # noqa: BLE001, S110 - context only: never stop or change what happened
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
