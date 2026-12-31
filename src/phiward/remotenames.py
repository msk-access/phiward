"""The names of the entries under `[remote] roots` on a host, so that a remote run's output is
masked for a name printed without its path (`ls /data/protected`, a job's name in `squeue`).

The broker lists them itself, over the connection a remote run uses: `find`, names only, never
through a link inside a root, the upper folders first. It stops after SECONDS, or at `[sanitize]
inventory_limit` names; a run then says that some may be missing. The names stay in the broker's
memory: they are in no file, and the log holds only their number. The first run on a host waits
for them; a later one starts a new listing beside it when the last is older than AGAIN."""

import os
import select
import subprocess
import tempfile
import threading
import time
from typing import Callable, Dict, FrozenSet, NamedTuple, Optional, Set, Tuple

from phiward import config

SECONDS = 45.0  # the longest a listing runs on the host (a login node: under a minute)
AGAIN = 600.0  # seconds until a new listing, or 20 times what the last one took
# the upper four levels, then all: a listing cut short has the names a user meets first. A
# snapshot folder of the file system holds the whole tree again. No `!` and no `\` (run._UNQUOTABLE)
SCRIPT = ('echo phiward-names; for d in 4 9999; do find -H "$@" -mindepth 1 -maxdepth "$d" '
          '"(" -name .snapshot -o -name .snapshots ")" -prune -o -print; done 2>/dev/null; '
          'echo phiward-end')

Key = Tuple[str, Tuple[str, ...], int]


class Names(NamedTuple):
    names: FrozenSet[str]
    cut: bool  # some may be missing
    due: float  # when to list again (time.monotonic)


_KNOWN: Dict[Key, Names] = {}
_LOCKS: Dict[Key, threading.Lock] = {}  # one listing at a time for each host


def of(cfg: "config.Config", host: str, env: Dict[str, str],
       cancelled: Callable[[], bool]) -> Optional[Names]:
    """The names under the roots of `host`; None when they could not be listed at all."""
    roots = tuple(r for h, r in cfg.remote_root_hosts if h in ("", host))
    key = (host, roots, cfg.inventory_limit)
    lock = _LOCKS.setdefault(key, threading.Lock())
    got = _KNOWN.get(key)
    if got is None:
        with lock:  # a second run at the same time waits for the first one's listing
            got = _KNOWN.get(key) or _listed(cfg, key, env, cancelled)
    elif time.monotonic() > got.due and lock.acquire(blocking=False):
        def again() -> None:
            try:
                _listed(cfg, key, env, lambda: False)
            finally:
                lock.release()
        threading.Thread(target=again, daemon=True).start()
    return got


def _listed(cfg: "config.Config", key: Key, env: Dict[str, str],
            cancelled: Callable[[], bool]) -> Optional[Names]:
    """List the names now and keep them; None (and what was known stays) when the host could not
    be reached or the listing was cancelled."""
    from phiward import confine, remote, run, safeio
    from phiward.sanitize import fmt_n
    host, roots, limit = key
    try:
        rt, _why = remote.route(cfg, host, watch=True)
    except confine.ConfineError:
        return None
    if rt is None or any(run._UNQUOTABLE.search(r) for r in roots):
        return None
    began = time.monotonic()
    names: Set[str] = set()
    argv = []
    scratch = ""
    try:
        scratch = tempfile.mkdtemp(prefix="run-", dir=run.scratch_root())
        argv, fds = confine.gateway_command(
            run._remote_argv(rt, host, ["sh", "-c", SCRIPT, "sh", *roots]),
            [os.path.realpath(scratch)], [], rt.net, deny_read=rt.deny_read, socket=rt.socket,
            allow_read=rt.allow_read)
        proc = run.start(argv, [scratch], fds, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, env=dict(env, TMPDIR=scratch), cwd="/")
        try:
            begun, ended = _read(proc, names, limit, began + SECONDS, cancelled)
        finally:
            run.end(proc)  # its ssh goes, and with it the walk on the host (run.REMOTE_WATCH)
            run._reap(proc)
    except (OSError, confine.ConfineError):
        return None
    finally:
        confine.release_profile(argv)
        if scratch:
            safeio.remove_tree(scratch)
    if not begun or cancelled():
        return None
    now = time.monotonic()
    old = _KNOWN.get(key)
    if not ended and old and len(old.names) <= limit:
        names |= old.names  # a connection that broke does not make phiward forget
    got = Names(frozenset(names), not ended, now + max(AGAIN, 20 * (now - began)))
    _KNOWN[key] = got
    run._log(f"remote names: {fmt_n(len(names))} listed" + (", cut short" if got.cut else ""))
    return got


def _read(proc: "subprocess.Popen[bytes]", names: Set[str], limit: int, until: float,
          cancelled: Callable[[], bool]) -> Tuple[bool, bool]:
    """Add the last part of each path `SCRIPT` prints to `names`. (it began, it came to its end):
    what a login file prints before the first line is no name."""
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    begun, rest, last = False, b"", b""
    while time.monotonic() < until and not cancelled():
        if not select.select([fd], [], [], 0.2)[0]:
            continue
        more = os.read(fd, 1 << 16)
        if not more:
            return begun, last == b"phiward-end"
        lines = (rest + more).split(b"\n")
        rest = lines.pop()
        for line in lines:
            if not begun:
                begun = line.endswith(b"phiward-names")
                continue
            last = line
            if line.strip() and line != b"phiward-end":
                names.add(os.fsdecode(line.rsplit(b"/", 1)[-1]))
        if len(names) > limit:
            break
    return begun, False
