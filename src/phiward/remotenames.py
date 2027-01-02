"""The names of the entries under `[remote] roots` on a host, so that a remote run's output is
masked for a name printed without its path (`ls /data/protected`, a job's name in `squeue`).

The broker lists them itself, over the connection a remote run uses: `find`, names only, never
through a link inside a root, the upper folders first. It stops after SECONDS, or at `[sanitize]
inventory_limit` names; a run then says that some may be missing. The names stay in the broker's
memory: they are in no file, and the log holds only their number. The first run on a host waits
for them; a later one starts a new listing beside it when the last is older than AGAIN.

Over the same connection the broker reads the first lines of the table files that a remote command
names (`heads`), for the rows that it prints without their header line (tablefiles)."""

import os
import re
import select
import subprocess
import tempfile
import threading
import time
from typing import Callable, Dict, FrozenSet, List, NamedTuple, Optional, Sequence, Set, Tuple

from phiward import config, tablefiles

SECONDS = 45.0  # the longest a listing runs on the host (a login node: under a minute)
AGAIN = 600.0  # seconds until a new listing, or 20 times what the last one took
# the upper four levels, then all: a listing cut short has the names a user meets first. A
# snapshot folder of the file system holds the whole tree again. It ends with `phiward-end` only when
# each root is there and can be read. No `!` and no `\` (run._UNQUOTABLE)
SCRIPT = ('echo phiward-names; for d in 4 9999; do find -H "$@" -mindepth 1 -maxdepth "$d" '
          '"(" -name .snapshot -o -name .snapshots ")" -prune -o -print; done 2>/dev/null; '
          'for d in "$@"; do test -r "$d/." || exit; done; echo phiward-end')
FILES = 500  # files whose first lines are read on the host
# the first lines of the files among its words, and for a grep of the table files below its folders; after them, those of
# the files with no ending in their name (git has many). It ends with `phiward-end` only when there are no more
HEADS = ('echo phiward-names; (for f in "$@"; do if [ -f "$f" ]; then printf "%s" "$f"; echo; elif [ -d "$f" ]; then '
         'find -H "$f" -type f "(" -iname "*.csv*" -o -iname "*.tsv*" -o -iname "*.tab*" -o -iname "*.txt*" -o '
         '-iname "*.maf*" ")"; fi; done; for f in "$@"; do if [ -d "$f" ]; then '
         'find -H "$f" -mindepth 1 -type d -name ".*" -prune -o -type f -not -name "*.*" -print; '
         f'fi; done) 2>/dev/null | (n=0; while IFS= read -r f; do n=$((n+1)); test $n -gt {FILES} && exit; echo phiward-file; '
         'case "$f" in *.gz) gzip -dc "$f";; *) cat "$f";; esac 2>/dev/null | '
         f'head -c {tablefiles.SIZE} | head -n {tablefiles.LINES}; echo; done; echo phiward-end)')
HEADS_SECONDS = 10.0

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
        while not lock.acquire(timeout=0.2):  # a second run at the same time waits for the first one's listing
            if cancelled():
                return None
        try:
            got = _KNOWN.get(key) or _listed(cfg, key, env, cancelled)
        finally:
            lock.release()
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
    from phiward import run, sanitize
    host, roots, limit = key
    began = time.monotonic()
    names: Set[str] = set()

    def take(line: bytes) -> bool:
        if line.strip():
            names.add(os.fsdecode(line.rsplit(b"/", 1)[-1]))
        return len(names) <= limit
    ended = _ask(cfg, host, SCRIPT, roots, env, began + SECONDS, cancelled, take)
    if ended is None or cancelled():
        return None
    now = time.monotonic()
    old = _KNOWN.get(key)
    if not ended and old and len(old.names) <= limit:
        names |= old.names  # a connection that broke does not make phiward forget
    got = Names(frozenset(names), not ended, now + max(AGAIN, 20 * (now - began)))
    if old and old.names != got.names:
        try:  # the masks of many names take seconds to make: here, and not in the next run
            sanitize.Sanitizer.from_config(cfg, entries=True, remote_names=got.names)
        except sanitize.SanitizerError:
            pass  # the next run says so
    _KNOWN[key] = got
    run._log(f"remote names: {sanitize.fmt_n(len(names))} listed" + (", cut short" if got.cut else ""))
    return got


def heads(cfg: "config.Config", host: str, cmd: Sequence[str], env: Dict[str, str],
          cancelled: Callable[[], bool]) -> Tuple[List[List[str]], bool]:
    """The first lines of each file that `cmd` names on `host`, and with a grep in it, of the table
    files below the folders it names; and whether that is all of them."""
    args = list(cmd[1:])
    if args and "grep" in os.path.basename(cmd[0]) and not any(re.match(r"-[a-zA-Z]*[ef]|--(?:regexp|file)\b", a) for a in args):
        args.remove(next((a for a in args if a[:1] != "-"), args[0]))  # what it looks for is no file
    words = [w for arg in args for w in dict.fromkeys((arg, *tablefiles.words(arg))) if w[:1] != "-"]
    if not words or cmd[0] in ("squeue", "sacct"):  # those read no file
        return [], True
    found: List[List[str]] = []

    def take(line: bytes) -> bool:
        if line == b"phiward-file":
            found.append([])
        elif found:
            found[-1].append(line.decode("utf-8-sig", "replace").rstrip("\r"))
        return True
    script = HEADS if any("grep" in w for w in cmd) else HEADS.replace('[ -d "$f" ]', "false")
    whole = _ask(cfg, host, script, words, env, time.monotonic() + HEADS_SECONDS, cancelled, take)
    return found, bool(whole)


def _ask(cfg: "config.Config", host: str, script: str, words: Sequence[str], env: Dict[str, str], until: float,
         cancelled: Callable[[], bool], take: Callable[[bytes], bool]) -> Optional[bool]:
    """Run `script` with `words` on `host` and give each line to `take`, until it says False.
    Whether it came to its end; None when it did not begin."""
    from phiward import confine, remote, run, safeio
    try:
        rt, _why = remote.route(cfg, host, watch=True)
    except confine.ConfineError:
        return None
    if rt is None or any(run._UNQUOTABLE.search(w) for w in words):
        return None
    argv: List[str] = []
    scratch = ""
    try:
        scratch = tempfile.mkdtemp(prefix="run-", dir=run.scratch_root())
        argv, fds = confine.gateway_command(
            run._remote_argv(rt, host, ["sh", "-c", script, "sh", *words]),
            [os.path.realpath(scratch)], [], rt.net, deny_read=rt.deny_read, socket=rt.socket,
            allow_read=rt.allow_read)
        proc = run.start(argv, [scratch], fds, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, env=dict(env, TMPDIR=scratch), cwd="/")
        try:
            begun, ended = _read(proc, until, cancelled, take)
        finally:
            run.end(proc)  # its ssh goes, and with it the walk on the host (run.REMOTE_WATCH)
            run._reap(proc)
    except (OSError, confine.ConfineError):
        return None
    finally:
        confine.release_profile(argv)
        if scratch:
            safeio.remove_tree(scratch)
    return ended if begun else None


def _read(proc: "subprocess.Popen[bytes]", until: float, cancelled: Callable[[], bool],
          take: Callable[[bytes], bool]) -> Tuple[bool, bool]:
    """Give each line a script prints to `take`. (it began, it came to its end): what a login file
    prints before the first line is none of them."""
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
            if line != b"phiward-end" and not take(line):
                return begun, False
    return begun, False
