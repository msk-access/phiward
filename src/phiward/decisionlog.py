"""The decision log: one JSON line for each refusal of the hook, the prompt scan, the broker and
the launch proxy, in `decisions.jsonl` in the broker's log folder (`service.log_folder()`), which
is on the hidden list: no session reads or writes it.

An entry holds the time, the layer, the decision and the rule, and for a gateway request its
exit status; never a path, a name, a host or a word of a prompt or command. Each layer has a
closed set of rules, so the writer cannot carry free text: anything else is written as
`other`. At LIMIT the file moves to `decisions.jsonl.1` (one older file).

When the log cannot be written, nothing is written anywhere else and the decision stays as it
was: `record` never raises, and a caller calls it only after its reply is written. Inside a
`phiward launch` session (`PHIWARD_HOOK_ROOTS` set) it writes nothing: the session's processes
may not write the log folder. `doctor_lines` names a log that cannot be written.
"""

import datetime
import json
import os
import stat
from typing import List, Optional

NAME = "decisions.jsonl"
LIMIT = 10 * 1024 * 1024

DECISIONS = {
    "hook": {"deny", "ask"},
    "prompt_scan": {"block"},
    "broker": {"refuse", "ran", "failed"},
    "launch_proxy": {"refuse"},
}
RULES = {
    # the guards' names (adapters.GUARDS), a file with an identifier and a picture or a PDF
    # (filecheck), and the hook's own refusal when it cannot decide
    "hook": {"protected-paths", "identifier", "picture", "error"},
    "prompt_scan": {"protected", "withheld", "identifier", "picture", "unchecked"},
    "broker": {"output_exists", "gateway_unavailable", "busy", "bad_request",
               "unapproved_programs", "masking_check", "config_changed", "code_changed",
               "cancelled", "error",
               "run", "copy"},
    "launch_proxy": {"not_listed", "no_resolve", "own_address", "local", "not_public",
                     "private", "translated", "not_an_address", "no_own_addresses"},
}
_FLAGS = (os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
          | getattr(os, "O_CLOEXEC", 0))


def folder() -> str:
    from phiward import service
    return service.log_folder()


def _rule(layer: str, rule: str) -> str:
    """`rule` when every `+`-joined part is in the layer's set, else `other`."""
    parts = rule.split("+") if isinstance(rule, str) else []
    return rule if parts and all(p in RULES[layer] for p in parts) else "other"


def _open_folder(make: bool) -> int:
    """The log folder as a descriptor: a folder of this account that nobody else can write, and
    not itself a link (a linked folder above it, such as ~/.local/state, is followed). Raises
    OSError."""
    path = folder()
    if make:
        os.makedirs(path, mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
    try:
        st = os.fstat(fd)
        if st.st_uid != os.getuid() or st.st_mode & 0o022:
            raise PermissionError("the folder is another account's, or others can write it")
    except BaseException:
        os.close(fd)
        raise
    return fd


def _open_file(dfd: int, flags: int = _FLAGS) -> int:
    fd = os.open(NAME, flags, 0o600, dir_fd=dfd)
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        os.close(fd)
        raise PermissionError("it is not a plain file with one name")
    if st.st_uid != os.getuid() or st.st_mode & 0o022:
        os.close(fd)
        raise PermissionError("it is not yours alone to write")
    return fd


def _line(layer: str, decision: str, rule: str, code: Optional[int]) -> bytes:
    entry = {"time": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
             "layer": layer, "decision": decision, "rule": rule}
    if code is not None:
        entry["exit"] = code
    return (json.dumps(entry) + "\n").encode()


def _rotate(dfd: int, fd: int, layer: str) -> Optional[int]:
    """Move the full log `fd` to the older file and open a new one that starts with a
    `rotated` entry: its descriptor (the caller closes `fd`), or None to go on with `fd` (another
    process holds the lock and rotates, or has moved the file already)."""
    import fcntl
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    now = os.stat(NAME, dir_fd=dfd, follow_symlinks=False)
    mine = os.fstat(fd)
    if (now.st_dev, now.st_ino) != (mine.st_dev, mine.st_ino):
        return None
    os.rename(NAME, NAME + ".1", src_dir_fd=dfd, dst_dir_fd=dfd)
    new = _open_file(dfd)
    try:
        os.write(new, _line(layer, "rotated", "size_limit", None))
    except BaseException:
        os.close(new)
        raise
    return new


def record(layer: str, decision: str, rule: str, exit: Optional[int] = None) -> None:
    """Add one entry. Never raises; writes nothing on any doubt."""
    try:
        if os.environ.get("PHIWARD_HOOK_ROOTS") is not None:
            return
        if decision not in DECISIONS.get(layer, ()):
            return
        if exit is not None and (not isinstance(exit, int) or isinstance(exit, bool)):
            return
        line = _line(layer, decision, _rule(layer, rule), exit)
        dfd = _open_folder(make=True)
        try:
            fd = _open_file(dfd)
            try:
                if os.fstat(fd).st_size >= LIMIT:
                    new = _rotate(dfd, fd, layer)
                    if new is not None:
                        os.close(fd)
                        fd = new
                end = os.fstat(fd).st_size
                if end and os.pread(fd, 1, end - 1) != b"\n":
                    line = b"\n" + line  # a line cut short before: it stays apart from this one
                os.write(fd, line)
            finally:
                os.close(fd)
        finally:
            os.close(dfd)
    except BaseException:  # noqa: BLE001 - a log that cannot be written changes no decision
        return


def doctor_lines() -> List[str]:
    """[] when the decision log can be written (or its folder is not made yet), else one
    WARNING with the step. Creates nothing."""
    path = folder()
    home = os.path.expanduser("~")
    where = "~" + path[len(home):] if path.startswith(home + "/") else path
    older = False
    try:
        if not os.path.lexists(path):
            return []
        dfd = _open_folder(make=False)
        try:
            if os.path.lexists(os.path.join(path, NAME)):
                os.close(_open_file(dfd, _FLAGS & ~os.O_CREAT))
            # also with the file there: its move at the size limit needs the folder, and a
            # place for the older file
            if not os.access(path, os.W_OK):
                raise PermissionError("the folder cannot be written")
            # the move replaces a file, a link or anything else in place, but not a folder
            older = os.path.lexists(os.path.join(path, NAME + ".1")) and stat.S_ISDIR(
                os.stat(NAME + ".1", dir_fd=dfd, follow_symlinks=False).st_mode)
        finally:
            os.close(dfd)
    except OSError as exc:
        why = exc.strerror or str(exc) or type(exc).__name__
        return [f"WARNING: the decision log ({where}/{NAME}) cannot be written ({why}): "
                "refusals are not recorded. Make the folder a plain folder of yours (not a link) "
                f"that only you can write (`chmod 700 {where}`), and {NAME} a plain file of yours "
                f"(`chmod 600 {where}/{NAME}`). Inside an agent's sandbox the folder cannot be "
                "read: run doctor in your own terminal"]
    if older:
        day = datetime.date.today().strftime("%Y%m%d")
        return [f"WARNING: the decision log ({where}/{NAME}) cannot move to {where}/{NAME}.1 "
                f"when it reaches {LIMIT // (1024 * 1024)} MiB: that is a folder, so from "
                "then on refusals are not recorded. Look at it, then move it away: "
                f"`mv {where}/{NAME}.1 {where}/{NAME}.1.old-{day}`"]
    return []
