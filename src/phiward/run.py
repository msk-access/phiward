"""`phiward run [GRANTS] -- CMD [ARG]...`: the one way to read protected data.

The command the agent types is a client only (broker.py): it sends argv to the broker and
prints what comes back. The broker calls `execute`, which runs CMD in the GATEWAY profile (see
confine.py): it may read the protected roots; it may write only in a private scratch folder
(its TMPDIR) and in the folders granted with `--write-to` (protected roots are read only); it
has no network unless `--net` is given. Its stdin is empty. Everything it
prints, stdout and stderr, goes through the sanitizer, which also masks the name of every entry
under the roots.

Grants (`--write-to DIR`, `--net`) widen what CMD can do. Nothing asks anyone at run time:
the operator writes the grants into the user config ahead of time.
A `--write-to DIR` is resolved once (links followed) and must be one of the `[broker] write_to`
folders or inside one; `--net` needs `[broker] net = true`. The resolved folder is what the
profile gets, and the gateway refuses to start if it is no longer a real folder. The program is
resolved once too: on the operator's PATH, or as a path in the request's folder.

`--remote HOST` runs CMD on an HPC host instead, through the operator's own ssh
setup (`[copy] ssh_config`, the operator's Kerberos ticket and connection): the agent never holds
them. Only hosts in `[remote] hosts` and programs in `[remote] commands` of the user config are
allowed; the program is one bare name, and every word reaches the remote shell quoted. Nothing
confines CMD on the remote side: the list of commands is what limits its effects there. Its
output is masked like local output, plus the paths under `[remote] roots`.
"""

import errno
import os
import re
import select
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import (TYPE_CHECKING, BinaryIO, Callable, Dict, Iterator, List, Optional, Sequence,
                    TextIO, Tuple, Union)

from phiward import config, confine, paths, safeio, tablefiles
from phiward.sanitize import (IDCOL, NO_HEADER_NOTE, WITHHELD, _PLACEHOLDER, Columns, Lines,
                              Sanitizer, SanitizerError, TextTable, fmt_n, has_names,
                              placeholder_note)

if TYPE_CHECKING:
    from phiward import broker

MAX_LINE = 64 * 1024  # bytes; a longer output line is withheld, not held in memory
USAGE = ("usage: phiward run [--write-to DIR]... [--net] [--names-from FILE]... [--table] "
         "-- CMD [ARG]...\n"
         "       phiward run --remote HOST [--names-from FILE]... [--table] -- CMD [ARG]...\n")
HELP = USAGE + """
Options:
  --write-to DIR     let CMD write in DIR. DIR must be one of the `[broker] write_to` folders
                     of the user config, or inside one.
  --net              let CMD use the network (needs `[broker] net = true`)
  --names-from FILE  also mask the names listed in FILE
  --table            read CSV/TSV output by column: cells under an identifier header are
                     masked whole, numbers in other columns are kept; other lines are masked
                     as text. One table per output: the header is the first non-empty line,
                     and it must name an identifier column (else the whole output is text, so
                     a table without one keeps no numbers). The first line that is not a row
                     of it (an empty line, another field count, a quote, no number cell,
                     another header) ends column mode for the rest. A first line that only
                     looks like a header (prose with commas, data printed without its header
                     as by `tail -n +2`) is read as one when it holds an identifier word.
                     Needs `[sanitize] table = true` in the user config.
  --remote HOST      run CMD on an HPC host, through your own ssh setup. HOST must be in
                     `[remote] hosts`, and CMD in `[remote] commands`.
  --                 ends the options; CMD and its arguments follow (required)
  -h, --help         show this help

Run CMD with read access to the protected data, and print its output masked: protected
paths, entry names and identifiers become placeholders. This is the one way to work with
protected data.

The command is only a client. The broker runs CMD outside the agent's sandbox, so a broker
must be running (`phiward broker`). CMD has no shell and an empty stdin. It may write only in a
private temporary folder and in the folders granted with --write-to (protected roots are read
only; a granted folder may sit inside one). It has no network unless --net is granted. Nothing asks anyone at run time: the grants come from the
user config. With `[broker] commands` set, CMD starts in that private folder, not in yours:
give paths in full. Nothing confines CMD on a remote host; the list of programs limits it
there.

Print counts and summaries, not records: masking hides names and identifiers, not other
content. The last lines count the placeholders in the lines shown, and say when no identifier
placeholder was shown in 20 lines or more.
"""


@dataclass
class RunArgs:
    cmd: List[str] = field(default_factory=list)
    write_to: List[str] = field(default_factory=list)
    net: bool = False
    names_from: List[str] = field(default_factory=list)
    table: bool = False
    remote: str = ""

    @property
    def has_grants(self) -> bool:
        return bool(self.write_to or self.net)


def parse(argv: Sequence[str]) -> Optional[RunArgs]:
    """The parsed arguments, or None when they are not exactly the documented form."""
    a = RunArgs()
    i = 0
    while i < len(argv):
        w = argv[i]
        if w == "--":
            a.cmd = list(argv[i + 1:])
            return a if a.cmd else None
        if w == "--net":
            a.net = True
        elif w == "--table":
            a.table = True
        elif w == "--remote" and i + 1 < len(argv) and not a.remote:
            a.remote = argv[i + 1]
            i += 1
        elif w in ("--write-to", "--names-from") and i + 1 < len(argv):
            (a.write_to if w == "--write-to" else a.names_from).append(argv[i + 1])
            i += 1
        else:
            return None
        i += 1
    return None  # no "--": refused, so the hook and the gateway read the same grants


def _never() -> bool:
    return False


# the broker sets `log.fn` for the request its worker thread runs: what the agent must not see
# (a command's real exit status) goes there, to the operator's broker log
log = threading.local()


def _log(msg: str) -> None:
    fn = getattr(log, "fn", None)
    if fn is not None:
        try:
            fn(msg)
        except Exception:  # noqa: BLE001 - a log line never fails a request
            pass


# the processes the broker started that may still run: process group -> (the process, the
# folders that go with it: scratch, which may hold copies of protected data). `start`
# registers each under the lock once it started, and ends it there if the registry closed
# meanwhile; `end_all` closes the registry under it: nothing started runs on after that. The
# stop waits START_GRACE seconds at most for starts under way (`_STARTING`): the broker may
# exit before such a start could end its process (one still starting after that is not
# followed; on Linux the gateway ends with the broker)
_RUNNING: Dict[int, Tuple["subprocess.Popen", Tuple[str, ...]]] = {}
_RUNNING_LOCK = threading.Lock()
_STARTED = threading.Condition(_RUNNING_LOCK)
_STARTING = 0
START_GRACE = 5.0
_CLOSED = False
SCRATCH_PREFIXES = ("run-", "pull-")
# after its command ends, a request reads what is already in the pipe for at most this long: a
# process the command left behind may hold the pipe open, but the request ends with its command
DRAIN_SECONDS = 1.0


class Stopping(OSError):
    """The broker is stopping: nothing starts."""


# the main thread's holds (`_hold_sigint`), the innermost last: what came while each was held,
# a Ctrl-C (1) or the broker's stop while it starts (2, `interrupt`)
_HOLDS: List[List[int]] = []


def _hold_sigint() -> Optional[Tuple[object, List[int]]]:
    """In the main thread: a Ctrl-C (when SIGINT has a Python handler) and the broker's stop
    while it starts (`interrupt`) are from now on recorded, in the list returned with the old
    handler, not raised, until `_put_back`. A default or ignored SIGINT is not phiward's to
    swap. In another thread None: Python runs handlers in the main thread only."""
    if threading.current_thread() is not threading.main_thread():
        return None
    old = signal.getsignal(signal.SIGINT)
    came: List[int] = []
    _HOLDS.append(came)
    try:
        if callable(old):
            signal.signal(signal.SIGINT, lambda *_: came.append(1))
    except BaseException:
        _HOLDS.pop()
        raise
    return old, came


def _put_back(held: Optional[Tuple[object, List[int]]]) -> bool:
    """The handler `_hold_sigint` replaced is back; whether a Ctrl-C came meanwhile. A stop of
    the broker that came meanwhile is raised here (KeyboardInterrupt): the process is known."""
    if held is None:
        return False
    try:
        if callable(held[0]):
            try:
                signal.signal(signal.SIGINT, held[0])  # type: ignore[arg-type]
            except BaseException:  # another signal's handler raised before the swap
                signal.signal(signal.SIGINT, held[0])  # type: ignore[arg-type]
                raise
    finally:
        if _HOLDS and _HOLDS[-1] is held[1]:
            _HOLDS.pop()
    if 2 in held[1]:
        raise KeyboardInterrupt
    return 1 in held[1]


def interrupt() -> None:
    """For the broker's stop handler (the main thread) while the broker starts: its start ends
    there (KeyboardInterrupt), at once, or, while the main thread starts a process, once that
    process is known, so that it ends too (`_put_back`)."""
    if _HOLDS:
        _HOLDS[-1].append(2)
        return
    raise KeyboardInterrupt


def start(argv: Sequence[str], folders: Sequence[str], fds: Sequence[int] = (),
          **popen: object) -> "subprocess.Popen":
    """Start `argv` in a process group of its own and register it, with `folders` (`end_all`
    removes them), under the registry's lock; `fds` are passed to it, and closed here. Refused
    (Stopping) once the broker stops: nothing starts, and a process that started while the
    broker stopped is ended (the lock is not held while it starts: a start that stalls holds
    up the stop START_GRACE seconds at most). A Ctrl-C in the main
    thread while it starts is held, then raised again once the process is known; on any
    exception after the start its group is ended first: no group runs without a pid that
    ends it. The caller calls `end` when it is done with the process."""
    global _STARTING
    proc: Optional[subprocess.Popen] = None
    held = None
    counted = False
    try:
        try:
            held = _hold_sigint()
            with _RUNNING_LOCK:
                if _CLOSED:
                    raise Stopping("the broker is stopping")
                _STARTING += 1  # a stop waits for it (START_GRACE)
                counted = True
            proc = subprocess.Popen(list(argv), start_new_session=True, close_fds=True,
                                    pass_fds=tuple(fds), **popen)  # type: ignore[call-overload]
            with _RUNNING_LOCK:
                if _CLOSED:  # the broker stopped while it started: it ends here
                    raise Stopping("the broker is stopping")
                _RUNNING[proc.pid] = (proc, tuple(folders))
        finally:
            for fd in fds:
                try:
                    os.close(fd)
                except OSError:
                    pass
            came = _put_back(held)
            if came:
                signal.raise_signal(signal.SIGINT)  # as it came, to its own handler
    except BaseException:
        if proc is not None:
            end(proc)
            _reap(proc)
        raise
    finally:
        if counted:  # after a stop's `end` above: the stop waited for that
            with _RUNNING_LOCK:
                _STARTING -= 1
                _STARTED.notify_all()
    return proc


def exited(proc: "subprocess.Popen", timeout: Optional[float]) -> bool:
    """Whether the process `proc` has ended, waiting at most `timeout` seconds for it (None:
    until it does). It is not reaped here: until `end` and a reap, its number, which is also
    its process group's, stays its own, so a kill by that number reaches only its group."""
    if proc.returncode is not None:
        return True
    if hasattr(select, "kqueue"):  # macOS
        kq = select.kqueue()
        try:
            ev = select.kevent(proc.pid, filter=select.KQ_FILTER_PROC,
                               flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                               fflags=select.KQ_NOTE_EXIT)
            got = kq.control([ev], 1, timeout)
        finally:
            kq.close()
        if not got:
            return False
        if got[0].flags & select.KQ_EV_ERROR and got[0].data != errno.ESRCH:
            raise OSError(got[0].data, os.strerror(got[0].data))
        return True  # its exit, or ESRCH: it had ended before the watch began
    until = None if timeout is None else time.monotonic() + timeout
    while os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is None:
        if until is not None and time.monotonic() >= until:
            return False
        time.sleep(0.05 if until is None else max(0.0, min(0.05, until - time.monotonic())))
    return True


def _kill(proc: "subprocess.Popen") -> None:
    """Kill the process group of `proc`: what it started and left behind, too. It stays in
    the registry: its folders are still in use (a cancel)."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass


def end(proc: "subprocess.Popen") -> None:
    """Kill the process group of `proc` and take it out of the registry (its own entry only):
    the caller is done with it, reaps it, and removes its folders itself. A process is reaped
    only after this (`exited` waits without reaping), so its number is still its group's: a
    second `end` before the reap reaches only that group, and none after it sends a signal."""
    with _RUNNING_LOCK:
        if proc.returncode is None:
            _kill(proc)
        if _RUNNING.get(proc.pid, (None,))[0] is proc:
            del _RUNNING[proc.pid]


def _reap(proc: "subprocess.Popen") -> None:
    """Reap `proc` after its group was killed, waiting a second at most for each step: a
    process that left the group may hold its pipes, and one in a hung file system read ignores
    SIGKILL until the read returns (it is then not waited for)."""
    try:
        proc.communicate(timeout=1)
        return
    except (subprocess.TimeoutExpired, OSError, ValueError):
        pass
    for f in (proc.stdin, proc.stdout, proc.stderr):
        if f is not None:
            try:
                f.close()
            except OSError:
                pass
    try:
        proc.wait(timeout=1)
    except subprocess.TimeoutExpired:
        pass


def call(argv: Sequence[str], folders: Sequence[str], timeout: float, fds: Sequence[int] = (),
         **popen: object) -> "Tuple[subprocess.Popen, Tuple[object, object]]":
    """`start`, wait `timeout` seconds at most for it to end, then end its group (`end`): what
    it left in its group ends too. The process and what it gave on its pipes (None for a stream
    that is not a pipe). On the timeout, or when its pipes stay open after that (a process
    that left its group holds them), TimeoutExpired; on any interruption (Ctrl-C, from the
    start on: held in between) it is raised: either way the group was ended and the process
    reaped first."""
    held = _hold_sigint()
    proc: Optional[subprocess.Popen] = None
    try:
        try:
            proc = start(argv, folders, fds, **popen)
        finally:
            if _put_back(held):
                signal.raise_signal(signal.SIGINT)
        streams = [proc.stdout, proc.stderr]
        got: List[object] = [None, None]
        readers = []
        for i, f in enumerate(streams):
            if f is not None:
                t = threading.Thread(target=lambda i=i, f=f: got.__setitem__(i, f.read()),
                                     daemon=True)
                t.start()
                readers.append(t)
        if not exited(proc, timeout):
            raise subprocess.TimeoutExpired(list(argv), timeout)
        end(proc)  # also what it left behind in its group
        for t in readers:
            t.join(5)
            if t.is_alive():
                raise subprocess.TimeoutExpired(list(argv), timeout)
        proc.wait()
    except BaseException:
        if proc is not None:
            end(proc)
            try:  # not `_reap`: a reader thread may still read its pipes
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        raise
    return proc, (got[0], got[1])


def close() -> None:
    """The broker is stopping: nothing starts after this (`start` refuses, and ends one that
    was starting). Takes no lock: the stop signals' handler calls it."""
    global _CLOSED
    _CLOSED = True


def end_all() -> None:
    """The broker stops: the registry closes (nothing starts after this), every registered
    process group is killed at once, starts under way are waited for (START_GRACE seconds at
    most: each ends its own process), what they registered is killed too, and the folders
    are removed. A Ctrl-C meanwhile is dropped: the broker
    is stopping already, and the rest of the stop still runs."""
    global _CLOSED
    held = _hold_sigint()
    try:
        with _RUNNING_LOCK:
            _CLOSED = True
            # what runs ends at once; a start under way ends its process itself (the
            # registry is closed), unless the broker exits first: wait for it, a while at most
            for proc, _folders in _RUNNING.values():
                # also once it ended: what it started may run on in its group (its request
                # ends it later, which a stop does not wait for). Never once reaped: its
                # number may be another's (nothing reaps it before `end`)
                if proc.returncode is None:
                    _kill(proc)
            _STARTED.wait_for(lambda: _STARTING == 0, START_GRACE)
            running = list(_RUNNING.values())
            for proc, _folders in running:  # one a start registered meanwhile
                if proc.returncode is None:
                    _kill(proc)
        for _proc, folders in running:
            for folder in folders:
                safeio.remove_tree(folder)
    finally:
        _put_back(held)


# the broker's own scratch folder in the cache, `b-<host>-<16 hex>`, and the descriptor of the
# lock on its OWNER_LOCK, held for the broker's whole life (`own_scratch`): the lock, not a pid
# or a name, says the folder is in use (a container may share a host name, not a pid space)
OWNER_LOCK = "owner.lock"
_SCRATCH: Optional[Tuple[str, int]] = None


def _owned_name(name: str) -> Optional[str]:
    """The host word of a broker's scratch folder name (`b-<host>-<16 hex>`, or `.new-<host>-...`
    while a start makes it), or None."""
    m = re.fullmatch(r"b-(.+)-[0-9a-f]{16}", name) or re.fullmatch(r"\.new-(.+)-[^-]+", name)
    return m.group(1) if m else None


def _lock_state(folder: str) -> Tuple[str, Optional[int]]:
    """Whether the broker that owns scratch `folder` has ended: ("free", the descriptor of its
    lock, now taken), ("held", None) while it runs, or ("unknown", None) when it cannot be told
    (no lock file, not a plain file of this user, a link, or a file system where the lock cannot
    be taken: an NFS client wants it open for writing, Lustre without `flock` refuses it)."""
    import errno
    import fcntl
    try:
        fd = os.open(os.path.join(folder, OWNER_LOCK),
                     os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    except OSError:
        return "unknown", None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            raise OSError("not a lock of this user")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(fd)
        return ("held" if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN) else "unknown"), None
    return "free", fd


def sweep_scratch(cache: str) -> int:
    """At the broker's start: remove the scratch folders of brokers of this host that ended
    without removing theirs (killed, or the machine stopped), also one a killed start left half
    made: those whose lock is free. Never another host's (a lock there may not reach here), a
    running broker's, or one whose owner cannot be told; folders only, never through a link.
    How many were removed."""
    me = config.host_word()
    n = 0
    try:
        entries = list(os.scandir(cache))
    except OSError:
        return 0
    for e in entries:
        if _owned_name(e.name) != me or not e.is_dir(follow_symlinks=False):
            continue
        state, fd = _lock_state(e.path)
        if fd is None:
            if e.name.startswith("b-"):
                try:  # a removal killed between its lock file and the empty folder
                    os.rmdir(e.path)
                except OSError:
                    pass
            continue
        try:
            n += _remove_owned(e.path)
        finally:
            os.close(fd)
    return n


def _remove_owned(folder: str) -> bool:
    """Remove a broker's scratch `folder`, its lock file last: a removal that stops part way
    (killed, or a file that cannot go yet) leaves the lock file, so a later start of this host
    still knows the folder and finishes it. False when something stayed."""
    try:
        names = [n for n in os.listdir(folder) if n != OWNER_LOCK]
    except OSError:
        return False
    done = [safeio.remove_tree(os.path.join(folder, n)) for n in names]  # each one tried
    try:
        if not all(done) or os.listdir(folder) != [OWNER_LOCK]:  # also a file made meanwhile
            return False
        os.unlink(os.path.join(folder, OWNER_LOCK))
        os.rmdir(folder)
    except OSError:
        return False
    return True


def _claim(cache: str) -> Tuple[str, int]:
    """A new scratch folder of this broker in `cache`, and its lock, held. The lock file gets
    its name only once it is locked, and the folder its `b-` name after that: a sweep (another
    broker of this host starting) finds no lock file, or a held one, never a free one."""
    import fcntl
    import secrets
    word = config.host_word()
    tmp = tempfile.mkdtemp(prefix=f".new-{word}-", dir=cache)
    try:
        fd = os.open(os.path.join(tmp, OWNER_LOCK + ".new"), os.O_RDWR | os.O_CREAT | os.O_EXCL
                     | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.rename(os.path.join(tmp, OWNER_LOCK + ".new"), os.path.join(tmp, OWNER_LOCK))
            folder = os.path.join(cache, f"b-{word}-{secrets.token_hex(8)}")
            os.rename(tmp, folder)  # a `b-` folder is never empty: no other is replaced
        except BaseException:
            os.close(fd)
            raise
    except BaseException:
        safeio.remove_tree(tmp)
        raise
    return folder, fd


def own_scratch(cache: str) -> int:
    """At the broker's start, once, with its spool's lock held: remove what ended brokers of
    this host left (`sweep_scratch`), then make this broker's own scratch folder, where every
    request's scratch goes (`scratch_root`). How many were removed; OSError when the folder
    cannot be made (the broker does not start)."""
    global _SCRATCH
    n = sweep_scratch(cache)
    _SCRATCH = _claim(cache)
    return n


def release_scratch() -> bool:
    """At the broker's stop, after its requests ended (`end_all`): its own scratch folder goes,
    then its lock. False when part of the folder stayed (the next start on this host removes
    it)."""
    global _SCRATCH
    if _SCRATCH is None:
        return True
    (folder, fd), _SCRATCH = _SCRATCH, None
    try:
        return _remove_owned(folder)
    finally:
        os.close(fd)


def scratch_root() -> str:
    """The running broker's own scratch folder. OSError without one: only the broker runs
    commands, and a request never makes a folder elsewhere in the cache."""
    if _SCRATCH is None:
        raise OSError("no scratch folder: only a running broker runs commands")
    return _SCRATCH[0]


def _empty(folder: str) -> bool:
    try:
        return not os.listdir(folder)
    except OSError:
        return False


def left_scratch(cache: str) -> List[Tuple[str, str]]:
    """For doctor: the scratch folders in `cache` that no running broker of this host owns and
    no broker start removes, as (path, where it came from): an older phiward's (at the top of
    the cache), another host's broker's, and one of this host whose owner cannot be told. One
    of this host whose lock is free is removed at the next broker start here: listed too, as
    is. Nothing is removed here."""
    me = config.host_word()
    out: List[Tuple[str, str]] = []
    try:
        entries = sorted(os.scandir(cache), key=lambda e: e.name)
    except OSError:
        return out
    for e in entries:
        if not e.is_dir(follow_symlinks=False):
            continue
        host = _owned_name(e.name)
        if e.name.startswith(SCRATCH_PREFIXES):
            out.append((e.path, "an older phiward's broker"))
        elif host is not None and host != me:
            out.append((e.path, "a broker on another host"))  # its name is in the path
        elif host == me:
            state, fd = _lock_state(e.path)
            if fd is not None:
                os.close(fd)
            if state == "unknown" and e.name.startswith("b-") and _empty(e.path):
                out.append((e.path, "an empty folder of a broker of this host (the next broker "
                                    "start here removes it)"))
            elif state == "unknown" and e.name.startswith(".new-") and not os.path.lexists(
                    os.path.join(e.path, OWNER_LOCK)):
                out.append((e.path, "a broker start of this host that did not finish"))
            elif state == "free":
                out.append((e.path, "a broker of this host that was killed (the next broker "
                                    "start here removes it)"))
            elif state == "unknown":
                out.append((e.path, "a broker of this host whose lock cannot be checked here, "
                                    "so its owner cannot be told"))
    return out


def _shown_lines(raws: "Iterator[Tuple[bytes, Optional[bool]]]", shows: "Union[TextTable, Columns]"
                 ) -> "Iterator[Tuple[Optional[str], str]]":
    """(line, line as shown) for each line of `_raw_lines`; (None, "") for one too long to hold."""
    lines = Lines(shows)
    for raw, too_long in raws:
        if too_long is None:
            ready = lines.rest() if lines.left() == 0 else []
        else:
            ready = lines.rest() if too_long else lines.feed(raw.decode("utf-8", "replace").rstrip("\r\n"))
        yield from ((text, clean) for _t, text, clean in ready)
        if too_long:
            if isinstance(shows, Columns):
                shows.reset()  # its cells are unknown: text until an empty line
            yield None, ""
    yield from ((text, clean) for _t, text, clean in lines.rest())


def _raw_lines(proc: "subprocess.Popen[bytes]", stop: Callable[[], bool],
               files: "Optional[tablefiles.Files]" = None) -> "Iterator[Tuple[bytes, Optional[bool]]]":
    """The command's output as (line, too_long), and (b"", None) when nothing more is there to
    read: read without blocking, ended when the command
    ends (after DRAIN_SECONDS of what is left), at the end of the pipe, or when `stop()` says so
    (a cancel). A line longer than MAX_LINE is given once as (b"", True) and the rest of it
    dropped. `files` are looked at again after each read."""
    import select
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    os.set_blocking(fd, False)
    buf, skipping, ended = b"", False, 0.0
    while True:
        if stop():
            return
        if not ended and exited(proc, 0):
            ended = time.monotonic()
        r, _w, _x = select.select([fd], [], [], 0.05 if ended else 0.2)
        data, eof = b"", False
        if r:
            try:
                data = os.read(fd, 65536)
                eof = data == b""
            except BlockingIOError:
                pass
            if files and data:
                files.again()
        if ended and (not r or time.monotonic() - ended > DRAIN_SECONDS):
            eof = True
        buf += data
        while True:
            i = buf.find(b"\n")
            if i == -1:
                if len(buf) > MAX_LINE:
                    if not skipping:
                        yield b"", True
                    skipping, buf = True, b""
                break
            line, buf = buf[:i + 1], buf[i + 1:]
            if skipping:
                skipping = False  # the end of a line too long to hold
                continue
            if len(line) > MAX_LINE + 1:
                yield b"", True
                continue
            yield line, False
        if eof:
            if buf and not skipping:
                yield buf, False
            return
        if not select.select([fd], [], [], 0)[0]:
            yield b"", None


def run_confined(cmd: Sequence[str], cfg: config.Config, san: Sanitizer, write_to: Sequence[str],
                 net: bool, out: TextIO, table: bool = False, label: str = "run",
                 env: Optional[Dict[str, str]] = None, cwd: Optional[str] = None,
                 cancelled: Callable[[], bool] = _never, deny_read: Sequence[str] = (),
                 socket: str = "", allow_read: Sequence[str] = (),
                 stdin_feed: Optional[Callable[[BinaryIO], None]] = None,
                 quiet: bool = False,
                 in_scratch: bool = False,
                 report_placeholders: bool = False,
                 hold_stdin: bool = False,
                 stdin: Optional[BinaryIO] = None,
                 files: "Optional[tablefiles.Files]" = None) -> int:
    """Run `cmd` in the gateway profile and write its masked output to `out`. `stdin_feed`, when
    given, writes the command's input from the broker (a push's tar stream) in a thread.
    `stdin`, when given, is the command's input itself (a pull's ssh output, read by the
    command with no thread of the broker in between).
    `hold_stdin` gives the command a stdin that stays open, with nothing in it, until the command
    ends (a remote run: its ssh's stdin closing stops the command on the host, REMOTE_WATCH).
    `files`: the headers of the tables the command names (tablefiles)."""
    try:
        scratch = tempfile.mkdtemp(prefix="run-", dir=scratch_root())
    except OSError:  # no broker's scratch folder: nothing starts
        out.write(f"{label} failed: the command could not start\n")
        return 127
    argv: List[str] = []
    try:
        # the gateway writes only its scratch folder and the places granted for this request
        # (`write_to`, or a copy's destination): never a protected root or pattern match as
        # such, where it could plant what your own tools run later, or rewrite a names file
        writable = [os.path.realpath(scratch)] + list(write_to)
        argv, fds = confine.gateway_command(list(cmd), writable, [], net,
                                            deny_read=deny_read, socket=socket,
                                            allow_read=allow_read)
        env = dict(os.environ if env is None else env, TMPDIR=scratch)
        if in_scratch:
            # a listed program starts in a folder the agent cannot write: no `.Rprofile` or
            # `./helper` of the agent's runs with it
            cwd = scratch
        if socket:
            cwd = "/"  # a request through the shared connection needs no working folder
        try:
            # the write end of a held stdin is not inherited (close_fds, and Python's own
            # non-inheritable pipes): no other command keeps it open
            proc = start(argv, [scratch], fds,
                         stdin=stdin if stdin is not None else
                         subprocess.PIPE if stdin_feed or hold_stdin else subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=cwd)
        except OSError:  # also Stopping: the broker stops
            out.write(f"{label} failed: the command could not start\n")
            return 127
        feed_failed: List[str] = []
        if stdin_feed is not None:
            def feed() -> None:
                assert proc.stdin is not None
                try:
                    stdin_feed(proc.stdin)  # type: ignore[misc]
                except Exception as exc:  # noqa: BLE001 - reported as a fixed line, no names
                    feed_failed.append(str(exc) if type(exc).__name__ == "PushError"
                                       else type(exc).__name__)
                finally:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass
            feeder_thread = threading.Thread(target=feed, daemon=True)
            feeder_thread.start()

        assert proc.stdout is not None
        lines = changed = 0
        last, repeats, shown, withheld = None, 0, 0, 0
        # `--table`: the output read by column, with state for this call only
        cols = Columns(san, cfg.sanitize_id_columns, files) if table else None
        # the placeholders in the lines the agent is shown, counted where a line is written
        known = san.placeholders() | ({IDCOL} if cols else set())
        counts: Dict[str, int] = {}
        content = held = 0
        cap = max(1, cfg.max_output_lines)
        try:
            for text, clean in _shown_lines(_raw_lines(proc, cancelled, files), cols or TextTable(san, files=files)):
                if text is None:
                    # a line too long to hold: the rest of it is dropped, a fixed notice shown
                    lines += 1
                    changed += 1
                    if shown >= cap:  # the notice counts as a line too
                        withheld += 1
                        continue
                    out.write("[line withheld by the gateway: longer than "
                              f"{MAX_LINE // 1024} KiB]\n")
                    shown += 1
                    last = None
                    out.flush()
                    continue
                lines += 1
                changed += clean != text
                if quiet:
                    # a pull's tar names each member relative to the pulled folder: no mask
                    # knows those names; only counted
                    continue
                # context, not secrecy: identical lines in a row are shown once
                # with a count, and output past the cap is counted, not shown
                if shown >= cap:  # past the cap only counted: no line, no marker
                    withheld += 1
                    continue
                if clean == last:
                    repeats += 1
                    continue
                if repeats:
                    out.write(f"[{repeats} more identical line(s)]\n")
                    shown += 1
                    repeats = 0
                    if shown >= cap:
                        withheld += 1
                        continue
                last = clean
                out.write(clean + "\n")
                shown += 1
                content += 1
                if clean == WITHHELD:
                    held += 1
                else:
                    for tok in _PLACEHOLDER.findall(clean):
                        if tok in known:
                            counts[tok] = counts.get(tok, 0) + 1
                out.flush()
            # no counts in these notes: a count is a number the command chooses
            if repeats and shown < cap:
                out.write("[the line above repeats]\n")
            elif repeats:
                withheld += repeats
            if withheld:
                out.write(f"[more lines withheld: the output is longer than {cap} lines; write "
                          "results to a file in a granted folder and print a summary]\n")
            # this thread alone asks whether it was cancelled: once this returns, no lookup
            # of the cancel marker is still under way. A command killed once is not asked again
            killed = False
            while not exited(proc, 0.2):
                if not killed and cancelled():
                    _kill(proc)  # its group; the request ends it, and its scratch, below
                    killed = True
        finally:
            end(proc)  # nothing it started outlives it (macOS has no die-with-parent)
            if hold_stdin:
                try:
                    proc.stdin.close()  # type: ignore[union-attr]
                except OSError:
                    pass
            _reap(proc)
        code = proc.returncode if proc.returncode is not None else 1  # not reaped: a failure
        if stdin_feed is not None:
            feeder_thread.join(timeout=30)
            if feed_failed:
                out.write(f"{label}: the stream stopped: {feed_failed[0]}\n")
                code = code or 1
        if quiet and lines:
            out.write(f"{label}: message lines from the program withheld (they can name "
                      "files)\n")
        # the agent sees success or failure only: an exit status (0-255) and counts are numbers
        # a command chooses, so code written to leak could encode data in them. The real
        # status goes to the operator's broker log. Cancelled stays 130 (phiward's own).
        # the placeholder note is counted from the lines written above: the agent could count
        # them itself, so it adds nothing; it tells a run that masked nothing from clean data
        kinds = ", ".join(f"{fmt_n(n)} {p}" for p, n in
                          sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))
        _log(f"{label}: exit {code}, {lines} line(s), {changed} masked; "
             + (f"placeholders shown: {kinds}" if kinds else "no placeholder shown"))
        if cols and lines and not cols.headers:
            out.write(NO_HEADER_NOTE + "\n")
        if report_placeholders:
            text = placeholder_note(counts, held, content, san.identifier_placeholders()
                                    | ({IDCOL} if cols else set()))
            if text:
                out.write(text + "\n")
        seen = 0 if code == 0 else (130 if cancelled() else 1)
        out.write(f"{label} done: exit={seen}" + ("" if seen != 1 else
                  " (the command failed; its exit status is in the operator's broker log)")
                  + "\n")
        return seen
    finally:
        confine.release_profile(argv)
        safeio.remove_tree(scratch)


def resolve_grant(d: str, cwd: str, cfg: config.Config) -> Optional[str]:
    """The folder a `--write-to` grant names, resolved once, or None when the user config does
    not grant it (it must be a `[broker] write_to` folder or inside one)."""
    from phiward import pathid
    full = os.path.realpath(os.path.join(cwd, os.path.expanduser(d)))
    if not os.path.isdir(full):
        return None
    full = pathid.canon(full)  # an allow decision: matched exactly, in canonical spelling
    if not any(config.inside(full, w) for w in cfg.write_to):
        return None
    if config.grant_problem(full, cfg):  # inside a write_to folder, but e.g. a root moved in
        return None
    return full


def resolve_program(word: str, cwd: str, env: Dict[str, str]) -> Optional[str]:
    """The program a command's first word names: a path in the request's folder, or a name on
    the operator's PATH (never the agent's)."""
    if "/" in word:
        p = os.path.realpath(os.path.join(cwd, word))
        return p if os.path.isfile(p) and os.access(p, os.X_OK) else None
    found = shutil.which(word, path=env.get("PATH", os.defpath))
    return os.path.realpath(found) if found else None


NOT_LISTED = ("run refused: this program is not in [broker] commands of the config (the "
              "operator lists the programs gateway commands may run: `(cd ~ && phiward setup)`, "
              "or edit the user config, then restart the broker). A program listed by its name "
              "is called by that name alone, not by a path\n")


def _entry_run_path(entry: str, word: str, program: str, cwd: str,
                    found: "broker.Programs") -> str:
    """The path to run when `entry` (one name of a list, presets expanded) lists the program
    the request names, or "": a bare name runs what was found on the broker's PATH, called by
    that name alone; a path entry runs as itself (any other name of its file is that file, and a
    multi-call program acts as the entry's name); a folder entry runs the word's name in that
    folder, when the word's real folder is that folder. Names are looked up only in `found`
    (`broker.resolve`, at the broker's start): never on a PATH again."""
    if "/" not in entry:
        if "/" in word or word != entry:
            return ""
        hit = found.found.get(entry, "")
        return os.path.abspath(hit) if hit else ""
    e = os.path.expanduser(entry)
    if not e.startswith("/"):
        return ""  # a relative entry names nothing (the config check refuses it)
    real = found.folders.get(entry) or os.path.realpath(e)
    if entry.endswith("/") or entry in found.folders:
        given = os.path.join(cwd, word) if "/" in word else found.found.get(word, "")
        if not given or os.path.realpath(os.path.dirname(given)) != real:
            return ""
        run = os.path.join(real, os.path.basename(given))
        return run if os.path.realpath(run) == program else ""
    # a path entry is a real file: no link and no `..` anywhere on it, so what was checked and
    # approved is what starts (a link could be changed between the check and the start); a
    # link is listed by its name, or through its folder
    if real != os.path.normpath(e) or real != program:
        return ""
    return real


def listed_run_path(word: str, program: str, cfg: config.Config, cwd: str,
                    path_env: str, programs: Optional["broker.Programs"] = None) -> str:
    """The path to run under `[broker] commands`, or "" when the program is not listed. With no
    list, the program itself. A program must be in every list that is set (a repo list narrows);
    the path that runs comes from the user config's list when it sets one, never from a repo's.
    `programs`: the user list as the broker found it at its start; else found now."""
    if not cfg.command_lists:
        return program
    from phiward import broker
    chosen = ""
    for lst in cfg.command_lists:
        mine = lst is cfg.user_commands
        found = programs if mine and programs is not None else broker.resolve(lst, path_env)
        hit = ""
        for entry in lst:
            names = config.COMMAND_PRESETS.get(entry[1:], ()) if entry.startswith("@") else (entry,)
            for e in names:
                hit = _entry_run_path(e, word, program, cwd, found)
                if hit:
                    break
            if hit:
                break
        if not hit:
            return ""
        if mine:
            chosen = hit
    # with no user list any program may run anyway: the program itself, never a repo list's path
    return chosen or program


def execute(argv: Sequence[str], cwd: str, env: Dict[str, str], out: TextIO,
            cancelled: Callable[[], bool] = _never,
            programs: Optional["broker.Programs"] = None) -> int:
    """Run a request (in the broker). `env` is the command's environment; the config in force
    is the broker's own user config plus the repo config of `cwd` (tighten only)."""
    if list(argv[:1]) in (["-h"], ["--help"]):
        out.write(USAGE)
        return 0
    a = parse(argv)
    if a is None:
        if "--" not in argv:
            out.write("run refused: put `--` before the command, for example "
                      "`phiward run -- wc -l FILE`\n")
        out.write(USAGE)
        return 2
    cfg = config.load(cwd)
    if cfg.problem:
        out.write(f"run refused: the phiward config cannot be used ({config.DOCTOR_STEP})\n")
        return 3
    if a.remote:  # needs only [remote]
        return _execute_remote(a, cwd, env, out, cfg, cancelled)
    if not cfg.has_protected_paths:
        out.write("run refused: no protected paths are configured: the operator has not set "
                  "phiward up yet (`(cd ~ && phiward setup)`, in their own terminal)\n")
        return 2
    if a.net and not cfg.net:
        out.write("run refused: --net is not granted. The operator sets [broker] net = true in "
                  "the user config (`(cd ~ && phiward setup)`, choice 3 \"every setting\", question 5) and restarts "
                  "the broker.\n")
        return 2
    write_to = []
    if (not a.write_to and len(cfg.write_to) == 1 and not cfg.write_to_missing
            and any(config._deny_inside(cfg.write_to[0], r) for r in cfg.user_roots)):
        # one write place, inside a protected root: the default, so the agent needs no
        # --write-to for it (what lands there stays protected)
        write_to.append(cfg.write_to[0])
    for d in a.write_to:
        full = resolve_grant(d, cwd, cfg)
        if full is None:
            out.write("run refused: --write-to names a folder that is not granted. It must be an "
                      "existing folder in, or inside, [broker] write_to of the user config; the "
                      "operator adds one with `(cd ~ && phiward setup)` (its results folder, or in choice 3 "
                      "\"every setting\", question 3) and restarts the broker.\n")
            return 2
        write_to.append(full)
    path_env = env.get("PATH", os.defpath)
    if cfg.user_commands and programs is None:
        from phiward import broker
        programs = broker.resolve(cfg.user_commands, path_env)
    # a listed name is the file found at the broker's start, never one found on PATH again
    hit = programs.found.get(a.cmd[0], "") if cfg.user_commands and programs else ""
    program = os.path.realpath(hit) if hit else resolve_program(a.cmd[0], cwd, env)
    if program is None and cfg.command_lists and "/" in a.cmd[0]:
        # the same answer as for an unlisted program: a path the agent names must not tell
        # whether a file exists there (in a protected folder too)
        out.write(NOT_LISTED)
        return 2
    if program is None:
        out.write("run refused: the program is not on the broker's PATH (or not an executable "
                  "file). The broker keeps the PATH of the terminal that started it: the "
                  "operator starts it again (or runs `(cd ~ && phiward broker --service --write)` again) "
                  "from a terminal where the program works, for example after `conda "
                  "activate`; or give the program's full path. A folder "
                  "the agent's sandbox may write (a temp folder, or one in allowWrite) is never "
                  "searched: the operator installs the program elsewhere.\n")
        return 127
    if cfg.command_lists:
        # what runs is the listed entry itself (a bare name: what was found on the broker's
        # PATH at its start; a path entry: that path; a folder entry: the name in that folder),
        # taken from the user config's list: never a link of the agent's, never a repo list's
        run_as = listed_run_path(a.cmd[0], program, cfg, cwd, path_env, programs)
        if not run_as:
            out.write(NOT_LISTED)
            return 2
    else:
        run_as = program if "/" in a.cmd[0] else os.path.abspath(
            shutil.which(a.cmd[0], path=path_env) or program)
    cmd = [run_as] + a.cmd[1:]
    why, lines = _sanitizer_options(a, cwd, cfg)
    if why:
        out.write(f"run refused: {why}\n")
        return 2
    try:
        san = Sanitizer.from_config(cfg, entries=True, names_lines=lines)
    except SanitizerError:
        out.write(f"run refused: the sanitizer cannot start ({config.DOCTOR_STEP})\n")
        return 3
    watch = _Watch(out)
    try:
        listed = bool(cfg.command_lists)
        code = run_confined(cmd, cfg, san, write_to, a.net, watch, a.table, env=env, cwd=cwd,
                            cancelled=cancelled, deny_read=gateway_hidden(cfg),
                            in_scratch=listed, report_placeholders=True, files=tablefiles.Files(
                                [w for arg in cmd for w in (arg, *tablefiles.words(arg))], cwd, env,
                                gateway_hidden(cfg), values=True))
        if listed and any(w and not w.startswith(("/", "-")) for w in a.cmd[1:]):
            # said whatever exists there (no file name is looked up for the agent)
            out.write("run: with [broker] commands set, a command starts in a private folder "
                      "that is removed afterwards, not in yours: give paths in full, and write "
                      "results with --write-to.\n")
        if code != 0 and watch.write_refused:
            out.write("run: the command was refused a path. Gateway commands cannot read the "
                      "hidden list (credentials), and write only in a granted folder, named with "
                      "--write-to DIR (protected roots are read only). The operator adds a "
                      "folder with `(cd ~ && phiward setup)` (its results folder, or in choice 3 \"every "
                      "setting\", question 3) and restarts the broker; `phiward doctor` counts "
                      "the granted folders.\n")
        if code != 0 and watch.no_network and not a.net:
            out.write("run: the command had no network (by design). `--net` needs "
                      "[broker] net = true in the user config.\n")
        return code
    except confine.ConfineError as exc:
        out.write(f"run refused: {exc}\n")
        return 3
    except Exception as exc:  # noqa: BLE001 - never print a traceback (it can name paths)
        out.write(f"run failed ({type(exc).__name__})\n")
        return 3


class _Watch:
    """Passes output on unchanged, and notes the words of a refused write or a missing network,
    so `run` can say what to do next."""
    _WRITE = ("Operation not permitted", "Read-only file system", "Permission denied")
    _NET = ("Could not resolve host", "Network is unreachable", "Name or service not known",
            "nodename nor servname", "Temporary failure in name resolution")

    def __init__(self, out):
        self.out, self.write_refused, self.no_network = out, False, False

    def write(self, text: str) -> int:
        if any(w in text for w in self._WRITE):
            self.write_refused = True
        if any(w in text for w in self._NET):
            self.no_network = True
        return self.out.write(text)

    def __getattr__(self, name):
        return getattr(self.out, name)


_HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
# a csh or tcsh login shell expands `!` even inside single quotes, and a newline ends a quoted
# word there: no quoting makes these plain text on every login shell
# `!` (csh and tcsh expand it inside quotes), `\\` (fish reads it as an escape inside single
# quotes) and control characters cannot be quoted for every login shell: refused
_UNQUOTABLE = re.compile(r"[!\\\x00-\x1f\x7f]")


TABLE_OFF = ("--table is off: it lets numbers through (`phiward run --table` in columns not "
             "named as identifiers; a record number could pass); the operator turns it on with "
             "[sanitize] table = true in the user config")


NAMES_OUTSIDE = ("a --names-from file must be a plain file inside a protected path of the user "
                 "config, reached without a link (the broker reads it outside the sandbox)")


def _read_by_parts(path: str) -> str:
    """The text of the regular file at the resolved `path`, opened part by part without
    following a link, and with one name only (a hard link could carry another file in)."""
    flags = os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY | flags)
    try:
        parts = [p for p in path.split("/") if p]
        for p in parts[:-1]:
            nxt = os.open(p, os.O_RDONLY | os.O_DIRECTORY | flags, dir_fd=fd)
            os.close(fd)
            fd = nxt
        f = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | flags, dir_fd=fd)
    finally:
        os.close(fd)
    try:
        st = os.fstat(f)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > (64 << 20):
            raise OSError("not a plain file")
        chunks, total = [], 0
        while True:
            b = os.read(f, 1 << 20)
            if not b:
                break
            total += len(b)
            if total > (64 << 20):  # it grew while it was read
                raise OSError("too large")
            chunks.append(b)
    finally:
        os.close(f)
    return b"".join(chunks).decode("utf-8")


def _sanitizer_options(a: "RunArgs", cwd: str, cfg: config.Config) -> Tuple[str, List[str]]:
    """(why the agent's --table or --names-from cannot be used or "", the names files' lines)
    (what is checked is what is read)."""
    if a.table and not cfg.sanitize_table:
        return TABLE_OFF, []
    pset = paths.ProtectedSet(cfg.user_roots, cfg.user_patterns)
    lines: List[str] = []
    for n in a.names_from:
        full = os.path.realpath(os.path.join(cwd, os.path.expanduser(n)))
        # the broker reads it outside every profile: a file elsewhere (a key, a token) would
        # turn masking into a test of its contents
        if pset.relation(full) != paths.INSIDE:
            return NAMES_OUTSIDE, []
        try:
            text = _read_by_parts(full)
        except (OSError, UnicodeDecodeError):
            return NAMES_OUTSIDE, []
        if not has_names(text.splitlines()):
            return "a --names-from file yields no name to mask", []
        lines += text.splitlines()
    return "", lines


KRB5_MAX = 2000


def gateway_hidden(cfg: config.Config) -> List[str]:
    """What a local gateway command may not read: the credentials and traces `launch` hides,
    from the broker's own environment (never the request's), the write_to folders aside (a
    grant writes there). Without this, `run -- cat ~/.ssh/id_x` printed the key."""
    from phiward import hidden, pathid
    import glob
    try:
        out = hidden.paths(dict(os.environ), cfg)
    except (hidden.RecordError, pathid.RelativeConfigDir) as exc:  # which folders to hide is
        raise confine.ConfineError(str(exc)) from None  # unknown: refuse, with the step
    if sys.platform == "darwin":
        return out  # the profile hides every ticket cache by its name (confine)
    # Linux: every cache of the operator's there now, with no cap; past a bound the request is
    # refused (a cache pushed past a cap would be readable). Only the operator's: other users'
    # are theirs and mode 0600, and a shared login node holds thousands (hidden.own_ticket_globs)
    found: List[str] = []
    for pat in hidden.own_ticket_globs(("/tmp", "/var/tmp", "/dev/shm")):
        found += [p for p in glob.glob(pat) if p not in out and p not in found]
        if len(found) > KRB5_MAX:
            raise confine.ConfineError(
                f"the temp folders hold more than {KRB5_MAX} Kerberos caches of yours, too many "
                "to hide one by one; remove the extra ones")
    return out + found


def add_remote_roots(san: Sanitizer, cfg: config.Config) -> None:
    """The remote protected paths, masked before every other step (longest first, so a root
    inside another one does not leave a tail); for `run --remote` and for copies to and from a
    remote."""
    from phiward.sanitize import normalize
    if san.first_rules:
        return
    for root in sorted(cfg.remote_roots, key=len, reverse=True):
        san.first_rules.append((remote_root_regex(normalize(root)), "<PROTECTED>"))


def remote_root_regex(root: str) -> "re.Pattern[str]":
    """A remote protected path in any spelling the remote shell treats as the same (`//`,
    `/./`), with the rest of the path up to a tab or the end of the line: a file name may hold
    spaces."""
    sep = r"/(?:/|\./)*"
    parts = [re.escape(p) for p in config.remote_root_parts(root)]
    if not parts:  # the config refuses such a root (`config.remote_root_parts`)
        return re.compile(r"(?!)")
    return re.compile(sep + sep.join(parts) + r"(?:/[^\t\n]*|(?=[\s'\":;,)]|$))")


# Started before every remote run: sshd sends a command run without a terminal no signal when the
# ssh client goes (a cancel, a broker that stops; a lost network once sshd notices it), so a quiet
# command would run on; only the session's stdin closes. This `sh` leaves a watchdog in the
# background that holds that stdin and, when it reads the end, ends the session's process group
# (sshd starts each command in a session of its own): SIGTERM, then SIGKILL a second later for a
# program that ignores it. It lets go of that stdin first: sshd on Linux may give one socket for
# stdin and stdout, and a watchdog that held it would keep the session open for that second after a
# normal end. The command itself runs in the login shell as before (its functions and aliases,
# `module` say), with an empty stdin. The broker holds ssh's stdin open while the run lasts
# (`run_confined(hold_stdin=True)`). No `!`, `\` or newline: one word in sh, csh and fish.
REMOTE_WATCH = ("exec 3<&0; { trap '' TERM; cat >/dev/null; exec <&- 3<&-; kill 0; sleep 1; "
                "kill -9 0; } <&3 >/dev/null 2>&1 &")


def _remote_argv(rt, host: str, cmd: Sequence[str]) -> List[str]:
    """The ssh argv for a remote run on the route `rt` (remote.route: the operator's ssh config
    only, no proxy or local command, no forwarding, no terminal, never a prompt): REMOTE_WATCH
    started, then the words, each quoted for the remote shell, with an empty stdin."""
    return rt.ssh + [host, "--", f"sh -c {shlex.quote(REMOTE_WATCH)}; "
                     + " ".join(shlex.quote(w) for w in cmd) + " </dev/null"]


NAMES_UNKNOWN = ("run refused: phiward could not list the names under [remote] roots on {host}, so "
                 "a name printed without its path would not be masked. Check that `ssh {host} true` "
                 "works, then try again")
NAMES_CUT = ("phiward: not all names under [remote] roots on {host} are listed (a root is not there or "
             "cannot be read, there are too many, or it took too long), so a name may be shown when it is "
             "printed without its path")
HEADS_UNKNOWN = ("phiward: the header lines of the files that this command names on {host} could not all be read, so a "
                 "name, an MRN or a date may be shown in a table row that is printed without its header line")


def _execute_remote(a: RunArgs, cwd: str, env: Dict[str, str], out: TextIO, cfg: config.Config,
                    cancelled: Callable[[], bool]) -> int:
    if a.has_grants:
        out.write("run refused: --remote takes no --write-to or --net\n")
        return 2
    if not _HOST.fullmatch(a.remote) or a.remote not in cfg.remote_hosts:
        out.write("run refused: the host is not in [remote] hosts of the user config\n")
        return 2
    prog = a.cmd[0]
    if "/" in prog or prog not in cfg.remote_commands:
        out.write("run refused: the program is not in [remote] commands of the user config (the "
                  "remote side is not confined: the operator lists what may run there)\n")
        return 2
    if not config.remote_root_for(cfg, a.remote):
        out.write(f"run refused: [remote] roots of the user config names no folder for "
                  f"{a.remote}, so no remote path would be masked in the output. Add the "
                  f"protected folders on the host to [remote] roots of your user config, as "
                  f"\"{a.remote}:/path\"\n")
        return 2
    if any(".." in w.replace("\\", "/").split("/") for w in a.cmd):
        out.write("run refused: a word holds a `..` part; a remote path given that way is not "
                  "masked. Give remote paths without `..`\n")
        return 2
    if any(_UNQUOTABLE.search(w) for w in a.cmd):
        out.write("run refused: a word holds a character the remote shell may expand even when "
                  "quoted (`!`, `\\`, a newline or another control character)\n")
        return 2
    why, lines = _sanitizer_options(a, cwd, cfg)
    if why:
        out.write(f"run refused: {why}\n")
        return 2
    from phiward import remote as rmt
    try:
        rt, why = rmt.route(cfg, a.remote, watch=True)
    except confine.ConfineError as exc:  # the hidden list cannot be built (hidden.RecordError)
        out.write(f"run refused: {exc}\n")
        return 3
    if rt is None:
        out.write(f"run refused: {why}\n")
        return 2
    ssh = _remote_argv(rt, a.remote, a.cmd)
    from phiward import remotenames
    names = remotenames.of(cfg, a.remote, env, cancelled)
    if names is None:
        out.write(NAMES_UNKNOWN.format(host=a.remote) + "\n")
        return 130 if cancelled() else 2
    if names.cut:
        out.write(NAMES_CUT.format(host=a.remote) + "\n")
    try:
        san = Sanitizer.from_config(cfg, entries=True, names_lines=lines,
                                    remote_names=names.names)
    except SanitizerError:
        out.write(f"run refused: the sanitizer cannot start ({config.DOCTOR_STEP})\n")
        return 3
    if a.cmd[0] in ("squeue", "sacct"):
        san.cut_entries(names.names)
    heads, whole = remotenames.heads(cfg, a.remote, a.cmd, env, cancelled)
    if cancelled():
        return 130
    if not whole:
        out.write(HEADS_UNKNOWN.format(host=a.remote) + "\n")
    # the remote protected paths, masked first (longest first, so a root inside another one
    # does not leave a tail)
    add_remote_roots(san, cfg)
    try:
        # through the shared connection: no credential, no network but its socket
        return run_confined(ssh, cfg, san, [], rt.net, out, a.table, label="remote run",
                            env=env, cwd=cwd, cancelled=cancelled, deny_read=rt.deny_read,
                            socket=rt.socket, allow_read=rt.allow_read,
                            report_placeholders=True, hold_stdin=True, files=tablefiles.Read(
                                heads, [w for arg in a.cmd for w in tablefiles.words(arg)]))
    except confine.ConfineError as exc:
        out.write(f"run refused: {exc}\n")
        return 3
    except Exception as exc:  # noqa: BLE001 - never print a traceback
        out.write(f"run failed ({type(exc).__name__})\n")
        return 3


def main(argv: List[str], out: Optional[TextIO] = None) -> int:
    """The client: the request goes to the broker, which runs it outside the agent's sandbox."""
    out = sys.stdout if out is None else out  # the stdout of the call, not of the import
    if argv[:1] in (["-h"], ["--help"]):
        out.write(HELP)
        return 0
    if parse(argv) is None:
        if "--" not in argv:
            out.write("run refused: put `--` before the command, for example "
                      "`phiward run -- wc -l FILE`\n")
        out.write(USAGE)
        return 2
    from phiward import broker
    return broker.client("run", list(argv), out)
