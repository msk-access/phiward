"""`phiward broker`: the only process that starts gateway commands.

The broker runs in the operator's terminal, outside every sandbox. `phiward run ...` and
`phiward copy ...` are clients only: they run inside the agent's sandbox, leave a request
in the spool folder, and print the output that the broker writes back. No shell outside the
sandbox ever reads a gateway command; the broker gets argv.

The spool (`$PHIWARD_SPOOL`, else `~/.phiward-spool`) is writable by the agent, so the
broker treats everything in it as untrusted data:
- it opens the folder once (no symlink, owned by the user, mode 0700) and works through that
  descriptor; if the path stops naming that folder, it stops;
- it reads a request only as a regular file with one link, owned by the user, opened without
  following a link and without blocking, and of bounded size;
- it creates each file it writes with O_CREAT|O_EXCL|O_NOFOLLOW, mode 0600, so a planted link
  or file makes it skip the request, never write through it;
- it runs argv with no shell, in the gateway profile, in a new session with no terminal. The
  command's environment is not the request's: the broker builds it from a short allow list of
  its own variables (PATH, HOME, USER, LOGNAME, LANG, LC_*, TZ, TERM), so variables such as
  `BASH_ENV`, `RSYNC_RSH` or `LD_PRELOAD` cannot change what an approved command runs.

The broker also writes a status file, `~/.phiward/status/broker-<host>-<spool key>.json`
(outside the spool; the agent may not write it): its phiward version, and the user config,
cache folder, roots and patterns that it uses. One file per spool and host: two brokers with
their own spools (one home folder, one cache) never write or remove each other's. It writes it
again when they change, and removes it when it stops, only the file it wrote. `doctor` reports
a difference from the agent's own view (the spool and the version too). A reader uses it only
while the heartbeat is fresh, and only a status that names its spool.

Each broker owns a scratch folder in the cache, `b-<host>-<random>`, by a lock it holds for its
whole life; every request's scratch goes in it. At its start a broker removes only the folders of
this host's brokers whose lock is free (killed brokers'); at its stop, its own. Another host's,
and an older phiward's at the top of the cache, are left: doctor names them.

Files: the client writes `req-<id>.json` (through a temporary name and a rename); the broker
claims it by renaming it to `job-<id>.json`, writes the sanitized output to `out-<id>.log`, then
`done-<id>.json` ({"v": 1, "exit": N}; a broker of 0.2.0b3 or older writes no `v`, and the client
then names the restart when the command failed). A client that leaves without a done file (Ctrl-C, or no sign of
life from the broker) writes `cancel-<id>`: a request cancelled while it waits never starts, and
a running one is stopped. A client killed by another signal writes none. Every spool file is
published whole: written in full under a temporary name, then renamed. A done file that cannot be
written yet (a full disk) is kept whole in the broker's memory and tried again every second until
it is, or until its client has left (its cancel marker, or the output file it removes as it
leaves); then that output file and marker go too. At most LATE_MAX wait. The broker touches
`broker.alive` every second; a client that finds it gone, or older than STALE for STALE more
seconds of its own clock (a laptop that slept is not a broker that stopped), says so and exits
3. A broker that starts answers each request an earlier one left unfinished (it was killed) with
{"exit": 3, "lost": true}, so a client does not wait for it forever. A request's trace is its output file: the hourly cleanup of old spool
files keeps it and its cancel marker until its done file is known to be there, however long it
is quiet, and never keeps a job file (the client's words). A broker killed while a done file
waits leaves that request to the next one, which answers it as lost. At most `QUEUE_PER_JOB`
requests per worker wait; past that a request is refused ("busy").

Nothing asks the operator at run time: any prompt on the operator's
screen or terminal is in reach of the agent's code. Grants come from the user config
(`[broker] write_to`, `[broker] net`, `[copy] remotes`), which the operator writes ahead of time,
for example with `phiward setup`.

usage:
  phiward broker [--max-jobs N]
  phiward broker --service [--write]
"""

import errno
import json
import os
import queue
import re
import secrets
import signal
import stat
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Set, TextIO, Tuple

from phiward import config, decisionlog, pathid, safeio

USAGE = ("usage: phiward broker [--max-jobs N]\n"
         "       phiward broker --service [--write]\n")
HELP = USAGE + """
Options:
  --max-jobs N   run at most N gateway commands at the same time (default 4)
  --service      print the login service for the broker, and the command that loads it
  --write        with --service: write the service file, then print the commands that load
                 it and remove it
  -h, --help     show this help

The broker runs the gateway commands (`phiward run`, `phiward copy`) outside the agent's
sandbox, with the grants of your user config. The `phiward run` and `phiward copy` that the
agent types are only clients: they leave a request in the spool and print the masked output
that the broker writes back. Without a running broker they fail.

Start the broker yourself, outside every agent tool. Either keep it running in a terminal of
its own (`phiward broker`), or install it once as a login service.

The login service:
- On macOS it is a LaunchAgent (~/Library/LaunchAgents/org.phiward.broker.plist). On Linux it
  is a systemd user unit (~/.config/systemd/user/phiward-broker.service).
- It starts at login, and starts again if it stops. Its log is in ~/Library/Logs/phiward (macOS)
  or ~/.local/state/phiward (Linux), which no agent session can read. `phiward doctor` shows
  whether the broker runs.
- `--service` without `--write` prints the file and the command that loads it. It writes
  nothing.
- `--service --write` writes the file. In your own terminal it then loads the service, or
  restarts it when it runs already (launchctl or systemctl --user); without a terminal it only
  prints those commands. It exits with 1 when it wrote the file but could not load it.
- The service gets the PATH of the terminal you install it from (only folders that no one
  else can write). Install it from a terminal where your tools are found, and again after
  your PATH changes.
- Without a terminal, it refuses when PHIWARD_CONFIG, PHIWARD_SPOOL, XDG_CONFIG_HOME or
  XDG_CACHE_HOME is set.

Nothing asks you at run time. The grants come from the user config (`[broker] write_to`,
`[broker] net`, `[copy] remotes`), which you write ahead of time, for example with
`phiward setup`.
"""
HEARTBEAT = 1.0  # seconds between touches of broker.alive
STALE = 10.0  # a heartbeat older than this means no broker
MAX_REQUEST = 256 * 1024  # bytes
MAX_ARGS = 4096
QUEUE_PER_JOB = 8  # waiting requests per worker; past this, "busy"
NOTES_MAX = 1000  # decision log entries that wait for a slow log; past this, dropped
STATUS_SECONDS = 2.0  # how often the broker checks whether its status changed
GC_SECONDS = 3600  # leftover files older than this are removed
LATE_MAX = 1000  # done files that wait for space; past this, a new one is not kept
# errors that can clear while a client waits (a full disk, a quota, a folder made read-only for a
# while): a done file is tried again; any other error is said once
RETRY_ERRORS = {errno.ENOSPC, errno.EDQUOT, errno.EACCES, errno.EROFS}
_ID = r"[0-9a-f]{16,64}"
_REQ = re.compile(rf"req-({_ID})\.json")
_JOB = re.compile(rf"job-({_ID})\.json")
_OUT = re.compile(rf"out-({_ID})\.log")
_LEFTOVER = re.compile(rf"(?:job|out|done|cancel|\.tmp)-{_ID}(?:\.json|\.log)?")
_ENV_KEEP = re.compile(r"(?:PATH|HOME|USER|LOGNAME|LANG|LC_[A-Z]+|TZ|TERM)")

class SpoolError(Exception):
    pass


def _publish(dfd: int, name: str, data: bytes) -> None:
    """`name` in the folder `dfd`, whole or not at all: every byte written under a new temporary
    name (never a link, never an existing file), then renamed into place. On any failure the
    temporary file is removed and the error raised (a full disk: each try would leave one more).
    """
    tmp = f".tmp-{secrets.token_hex(16)}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
    try:
        try:
            view = memoryview(data)
            while view:
                n = os.write(fd, view)
                if n <= 0:
                    raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
                view = view[n:]
        finally:
            os.close(fd)
        os.rename(tmp, name, src_dir_fd=dfd, dst_dir_fd=dfd)
    except BaseException:
        try:
            os.unlink(tmp, dir_fd=dfd)
        except OSError:
            pass
        raise


# ---- shared ------------------------------------------------------------------------------------

def _why(exc: OSError) -> str:
    return exc.strerror or type(exc).__name__


def _wait_seconds(env: Dict[str, str]) -> float:
    try:
        return max(0.5, float(env.get("PHIWARD_BROKER_WAIT", "10")))
    except ValueError:
        return 10.0


def _alive(spool: str) -> bool:
    try:
        st = os.lstat(os.path.join(spool, "broker.alive"))
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and time.time() - st.st_mtime < STALE


def _gone(spool: str) -> bool:
    """Whether the broker's heartbeat file is gone (a broker that stopped removes it)."""
    return not os.path.lexists(os.path.join(spool, "broker.alive"))


# ---- the client (inside the agent's sandbox) ---------------------------------------------------

NO_BROKER = ("{name} refused: no phiward broker is running. The operator starts one with "
             "`phiward broker` in a terminal outside the agent (or its login service: "
             "`(cd ~ && phiward broker --service --write)`). If the gateway cannot run on "
             "this host, reach this host from a machine that can: "
             "`phiward run --remote HOST -- CMD`.\n")
OTHER_SPOOL = ("{name} refused: the broker runs with the spool {other}, and this shell uses "
               "{spool} (an older phiward used {other}). Ask the operator to restart the broker "
               "(`phiward broker`, or its login service).\n")


CONFIG_RESTART = ("Restart the broker: `(cd ~ && phiward broker --service --write)`, or stop "
                  "and start `phiward broker`")
OLD_BROKER = ("{name}: the broker that answered is from an older phiward: after an upgrade it runs "
              "the old code until it restarts, and commands can fail. The operator does this in a "
              "terminal outside the agent. " + CONFIG_RESTART + ".\n")


def _no_broker(name: str, spool: str) -> str:
    """Why a request was not taken: no broker, or one that runs on another spool (an older
    phiward's, before the spool moved out of ~/.phiward)."""
    other = other_spool(spool)
    if other:
        return OTHER_SPOOL.format(name=name, other=other, spool=spool)
    return NO_BROKER.format(name=name)


def client(name: str, args: List[str], out: TextIO = sys.stdout,
           env: Optional[Dict[str, str]] = None) -> int:
    """Send `phiward <name> <args>` to the broker and print what it writes back."""
    env = dict(os.environ if env is None else env)
    spool = config.spool_dir(env)
    if not _alive(spool):
        out.write(_no_broker(name, spool))
        return 3
    rid = secrets.token_hex(16)
    # no environment: the broker builds the command's environment itself
    body = {"v": 1, "cmd": name, "args": args, "cwd": os.getcwd(), "env": {}}
    try:
        dfd = os.open(spool, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            _publish(dfd, f"req-{rid}.json", json.dumps(body).encode())
        finally:
            os.close(dfd)
    except OSError:
        out.write(f"{name} refused: the request could not be written to the broker's spool "
                  "folder (is it writable from the agent's sandbox?)\n")
        return 3
    req, outp = os.path.join(spool, f"req-{rid}.json"), os.path.join(spool, f"out-{rid}.log")
    done = os.path.join(spool, f"done-{rid}.json")
    answered: List[bool] = []  # holds True once a done file was read
    try:
        return _follow(name, spool, req, outp, done, out, _wait_seconds(env), answered)
    except KeyboardInterrupt:
        out.write(f"{name} stopped: cancelled\n")
        return 130
    finally:
        if not answered:  # left without a result: the request must not start, or run on
            cancel = os.path.join(spool, f"cancel-{rid}")
            if not _touch(cancel):
                out.write(f"{name}: the command may still run: its cancel marker ({cancel}) "
                          "could not be written. Free space on that disk, and ask the operator "
                          "to read the broker's log\n")
        for p in (req, outp, done):
            try:
                os.unlink(p)
            except OSError:
                pass


def _touch(path: str) -> bool:
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600))
    except OSError:
        return False
    return True


class _NotPlain(Exception):
    pass


def _printable(raw: bytes) -> str:
    """A reply line as the client prints it: control characters (terminal escapes) dropped. The
    spool is the agent's, so a forged reply must not steer the operator's terminal."""
    text = raw.decode("utf-8", "replace")
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text)


def _open_plain(path: str):
    """The broker's output or result file, opened without following a link, and only a plain
    file of this user with one name. The spool is in the agent's reach: a link planted there
    would make a client that runs outside the sandbox (the MCP server) read any file."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid():
        os.close(fd)
        raise _NotPlain(path)
    return os.fdopen(fd, "rb")


def _follow(name: str, spool: str, req: str, outp: str, done: str, out: TextIO,
            wait: float, answered: List[bool]) -> int:
    try:
        return _follow_plain(name, spool, req, outp, done, out, wait, answered)
    except (_NotPlain, OSError):
        out.write(f"{name} refused: the broker's reply in the spool is not a plain file of "
                  "yours (something put a link or another file there); nothing is shown\n")
        return 3


def _follow_plain(name: str, spool: str, req: str, outp: str, done: str,
                  out: TextIO, wait: float, answered: List[bool]) -> int:
    t0 = time.time()
    pos = 0
    pending = b""
    fh = None
    stale_since: Optional[float] = None  # on this process's clock, which a sleep does not move
    while True:
        finished = os.path.lexists(done)
        if fh is None and os.path.lexists(outp):
            fh = _open_plain(outp)
        if fh is not None:
            fh.seek(pos)
            chunk = fh.read()
            pos += len(chunk)
            pending += chunk
            *lines, pending = pending.split(b"\n")
            for line in lines:
                out.write(_printable(line) + "\n")
            out.flush()
        if finished:
            if pending:
                out.write(_printable(pending) + "\n")
            try:
                with _open_plain(done) as d:
                    body = json.loads(d.read(4096).decode("utf-8"))
                code = body.get("exit")
                if isinstance(code, int):
                    answered.append(True)
                    if body.get("lost") is True:
                        out.write(f"{name} stopped: the broker ended before the command finished, "
                                  "and a new one started; the command may still run\n")
                    # an older broker's own failures: 3 for `run` (another code is the
                    # command's, whose output stays as it is), any for `copy`
                    if "v" not in body and (code == 3 or (code and name == "copy")):
                        out.write(OLD_BROKER.format(name=name))
                    return code
                return 3
            except (ValueError, AttributeError, UnicodeDecodeError):
                return 3
        if os.path.exists(req) and time.time() - t0 > wait:
            try:
                os.unlink(req)  # not claimed: take it back, so it never runs later
            except OSError:
                pass
            else:
                out.write(_no_broker(name, spool))
                return 3
        if _alive(spool):
            stale_since = None
        elif stale_since is None and not _gone(spool):
            stale_since = time.monotonic()  # give a broker that was held up time to beat again
        elif stale_since is None or _gone(spool) or time.monotonic() - stale_since > STALE:
            out.write(f"{name} stopped: the broker stopped before the command finished\n")
            return 3
        time.sleep(0.05)


# ---- the broker (outside every sandbox) --------------------------------------------------------

class Spool:
    """The spool folder, opened once and used only through its descriptor."""

    def __init__(self, path: str):
        self.path = path
        parent = os.path.dirname(path)
        try:
            os.makedirs(parent, mode=0o700, exist_ok=True)
            os.mkdir(path, 0o700)
        except FileExistsError:
            pass
        except OSError as exc:
            raise SpoolError(f"the spool folder cannot be made ({type(exc).__name__})")
        try:
            self.fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError as exc:
            raise SpoolError(f"the spool folder cannot be opened as a plain folder "
                             f"({type(exc).__name__})")
        st = os.fstat(self.fd)
        if st.st_uid != os.getuid() or st.st_mode & 0o077:
            os.close(self.fd)
            raise SpoolError("the spool folder must belong to you and have mode 0700")
        self.ident = (st.st_dev, st.st_ino)

    def still_here(self) -> bool:
        try:
            st = os.lstat(self.path)
        except OSError:
            return False
        return stat.S_ISDIR(st.st_mode) and (st.st_dev, st.st_ino) == self.ident

    def names(self) -> List[str]:
        return os.listdir(self.fd)

    def create(self, name: str) -> int:
        """A new file for writing; never an existing file or a link (raises OSError)."""
        return os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
                       dir_fd=self.fd)

    def write_new(self, name: str, data: bytes) -> None:
        """`name` with `data`, published whole (`_publish`)."""
        _publish(self.fd, name, data)

    def unlink(self, name: str) -> None:
        try:
            os.unlink(name, dir_fd=self.fd)
        except OSError:
            pass

    def exists(self, name: str) -> bool:
        try:
            os.stat(name, dir_fd=self.fd, follow_symlinks=False)
            return True
        except OSError:
            return False

    def found(self, name: str) -> bool:
        """Whether `name` is there. A lookup that fails otherwise (a denied search, an I/O error)
        says nothing about it: it raises OSError."""
        try:
            os.stat(name, dir_fd=self.fd, follow_symlinks=False)
        except FileNotFoundError:
            return False
        return True

    def missing(self, name: str) -> bool:
        """Whether `name` is known to be gone (`found`)."""
        try:
            return not self.found(name)
        except OSError:
            return False

    def read_request(self, name: str) -> Dict[str, Any]:
        """The request in `name`, checked; raises SpoolError."""
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.fd)
        except OSError:
            raise SpoolError("not a plain file")
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid():
                raise SpoolError("not a plain file with one link")
            if st.st_size > MAX_REQUEST:
                raise SpoolError("too large")
            data = os.read(fd, MAX_REQUEST + 1)
        finally:
            os.close(fd)
        if len(data) > MAX_REQUEST:
            raise SpoolError("too large")
        try:
            body = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise SpoolError("not JSON")
        return check_request(body)

    def heartbeat(self) -> None:
        try:
            # O_NONBLOCK: a FIFO planted under this name fails at once (ENXIO) instead of
            # blocking the main loop
            fd = os.open("broker.alive", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                         0o600, dir_fd=self.fd)
        except OSError:
            self.unlink("broker.alive")  # not a plain file: remove it; the next beat makes one
            return
        try:
            if stat.S_ISREG(os.fstat(fd).st_mode):
                os.utime(fd)
        finally:
            os.close(fd)

    def collect_garbage(self, keep: Set[str] = frozenset()) -> None:
        """Remove leftovers older than GC_SECONDS, except the names in `keep`."""
        now = time.time()
        for name in self.names():
            if name in keep or (not _LEFTOVER.fullmatch(name) and not _REQ.fullmatch(name)):
                continue
            try:
                st = os.stat(name, dir_fd=self.fd, follow_symlinks=False)
            except OSError:
                continue
            if now - st.st_mtime > GC_SECONDS:
                self.unlink(name)


def _plain_words(v: Any, limit: int) -> bool:
    return isinstance(v, list) and len(v) <= limit and all(
        isinstance(w, str) and "\0" not in w for w in v)


def check_request(body: Any) -> Dict[str, Any]:
    if not isinstance(body, dict) or body.get("v") != 1:
        raise SpoolError("unknown request version")
    if body.get("cmd") not in ("run", "copy"):
        raise SpoolError("unknown command")
    if not _plain_words(body.get("args"), MAX_ARGS):
        raise SpoolError("bad arguments")
    cwd = body.get("cwd")
    if not isinstance(cwd, str) or not os.path.isabs(cwd) or "\0" in cwd or \
            not os.path.isdir(cwd):
        raise SpoolError("bad working folder")
    env = body.get("env")
    if not isinstance(env, dict) or not all(
            isinstance(k, str) and isinstance(v, str) and "\0" not in k + v and "=" not in k and k
            for k, v in env.items()):
        raise SpoolError("bad environment")
    return body


def command_env(env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """The command's environment: the allow-listed variables of the broker's own environment.
    The request's environment is never used."""
    env = os.environ if env is None else env
    out = {k: v for k, v in env.items() if _ENV_KEEP.fullmatch(k)}
    if "PATH" in out:
        # the same PATH filter as the login service: a relative entry, a folder others can
        # write or one inside a project would let the agent choose the program that runs
        from phiward import service
        out["PATH"] = ":".join(service._safe_path_entries(out["PATH"])) or "/usr/bin:/bin"
    return out


# the most files a listed folder may hold (with its subfolders): a larger one is never approved
FOLDER_LIMIT = 2000


def broker_path() -> Tuple[str, str]:
    """The PATH of the broker that will answer requests, as it searches it, and where it comes
    from: "here" (a broker of this host runs: the PATH it wrote, never filtered again in this
    folder), "service" (none runs: the one the login service records), "shell" (neither: this
    process's command PATH), "other host" (a broker on another host answers: by design nothing
    of that host's status is used, so this process's) or "service unreadable" (the service
    file is there but cannot be read: this process's). `pin`, `doctor`, setup and launch all
    take it here, so they find the programs the broker finds."""
    shell = command_env().get("PATH", "")
    where, st = _serving(config.spool_dir())
    if where == "here":
        p = st.get("path_written")
        return (p if isinstance(p, str) and p else shell), "here"
    if where:
        return shell, "other host"
    from phiward import service
    try:
        p = service.recorded_path()
    except (OSError, ValueError):
        return shell, "service unreadable"
    return (shell, "shell") if p is None else (p, "service")


class Programs:
    """What the user's `[broker] commands` lets the gateway run, found once on `path`
    (`resolve`): `pin` approves `files`, the fingerprint watches them, the broker runs from
    `found` and `folders`, and launch judges `looked`. One finder, so none of them can drift."""

    def __init__(self, path: str):
        self.path = path
        self.found: Dict[str, str] = {}  # a name: the first runnable file of it on `path`, or ""
        self.files: List[str] = []  # each approved file, by the path it is reached at, or a marker
        self.looked: List[str] = []  # every path read on the way that is there (for a name not
        # there yet, its PATH folder decides: launch judges each PATH folder)
        self.names: Dict[str, Optional[Set[str]]] = {}  # a PATH folder's names, read once
        self.folders: Dict[str, str] = {}  # a folder entry: the folder it really is
        self.walked: List[str] = []  # every folder walked, as it really is (links followed)

    def first(self, name: str) -> str:
        """The first runnable `name` on the PATH, as `shutil.which` finds it."""
        if name not in self.found:
            self.found[name] = ""
            for d in self.path.split(":"):
                if not d.startswith("/"):  # the broker's PATH has no other (service.path_entries)
                    continue
                if d not in self.names:  # each folder read once, not each name looked up
                    try:
                        # folded: a volume that ignores case finds the name in any case
                        self.names[d] = {n.casefold() for n in os.listdir(d)}
                    except OSError:  # a folder that cannot be listed: each name is looked up
                        self.names[d] = None
                f = os.path.join(d, name)
                if self.names[d] is not None and name.casefold() not in self.names[d]:
                    continue
                if os.path.lexists(f):
                    self.looked.append(f)
                if _runnable(f):
                    self.found[name] = f
                    break
        return self.found[name]


def _runnable(p: str) -> bool:
    return os.path.isfile(p) and os.access(p, os.X_OK)


def _cannot_enter(d: str) -> bool:
    """Whether you cannot enter the folder `d` either (pathid.UNFOLLOWED): the broker, as you,
    finds nothing in it."""
    try:
        os.stat(os.path.join(d, "."))
    except OSError as e:
        return e.errno in pathid.UNFOLLOWED
    return False


def _walk(top: str, t: Programs) -> None:
    """Every file in the listed folder `top` and below it (a script's helpers live there),
    links to folders followed once each: up to FOLDER_LIMIT, else one `too-many` marker that
    names the folder or link the count passed the limit in. A folder that cannot be read is
    `unreadable`. Its own runnable files are found by name too (`Programs.first`)."""
    start, count, seen, todo = len(t.files), 0, {top}, [(top, top)]
    while todo:
        d, via = todo.pop()
        try:
            items = sorted(os.scandir(d), key=lambda x: x.name)
        except OSError:
            if not _cannot_enter(d):  # one you can enter but not list: what it holds is unknown
                t.files.append(f"unreadable:{d}")
            continue
        for x in items:
            link = x.is_symlink()
            if link:
                t.looked.append(x.path)
            try:
                folder = x.is_dir()
            except OSError:  # a link loop: a file that cannot be read, never approved
                folder = False
            if folder:
                real = os.path.realpath(x.path)
                if real not in seen:
                    seen.add(real)
                    t.walked.append(real)
                    todo.append((x.path, x.path if link else via))
                continue
            count += 1
            if count > FOLDER_LIMIT:
                del t.files[start:]
                t.files.append(f"too-many:{via}")
                return
            t.files.append(x.path)
            if d == top and _runnable(x.path):
                t.first(x.name)


def resolve(entries: Optional[Sequence[str]], path: str) -> Programs:
    """The programs a list of `[broker] commands` (presets expanded) lets run, found on `path`:
    a bare name, the first runnable file of it on `path`; a path entry, the path itself when no
    link is on it (else `linked`: it never runs); a folder entry, every file below it. A missing
    program is `missing` (only it is refused at run time); one that cannot be looked at (a NUL,
    a link loop) is `unreadable`."""
    t = Programs(path)
    for entry in entries or []:
        names = config.COMMAND_PRESETS.get(entry[1:], ()) if entry.startswith("@") else (entry,)
        for e in names:
            try:
                if "/" not in e:
                    found = t.first(e)
                    t.files.append(os.path.realpath(found) if found else f"missing:{e}")
                    continue
                full = os.path.expanduser(e)
                if not full.startswith("/"):
                    continue  # names nothing (the config check refuses it)
                t.looked.append(full)
                real = os.path.realpath(full)
                if os.path.isdir(real):
                    t.folders[e] = real
                    t.walked.append(real)
                    _walk(real, t)
                elif real != os.path.normpath(full):
                    t.files.append(f"linked:{e}")  # a path entry with a link on it (run.py)
                else:
                    t.files.append(real)
                    if _runnable(real):  # it runs by its name too, where that name finds it
                        t.first(os.path.basename(real))
            except (OSError, ValueError):
                t.files.append(f"unreadable:{e}")
    return t


def listed_programs(cfg: "config.Config", path: str) -> List[str]:
    """The files the user's `[broker] commands` allows, as the broker would find them on `path`
    (`resolve`): what `pin` approves and the fingerprint watches."""
    return resolve(cfg.user_commands, path).files


def config_print(path: Optional[str] = None, found: Optional[List[str]] = None) -> str:
    """A fingerprint of what decides what the gateway may do and what it masks: the user config,
    the pins (what they decide on this node: `pin.node_view`), and the names and pack files the
    config names. Content and resolved place only (an editor's same-content save, or `phiward
    setup` writing the same text, changes nothing).
    The broker takes it at start and refuses requests when it changes, so a change that the
    agent manages to make has no effect until the operator restarts the broker. `path` is the
    PATH on which listed programs are found (doctor passes the running broker's); by default
    this process's command PATH; `found`: the programs already found there (the broker passes
    its own, so it fingerprints what it runs). Only the hash leaves this function, never a path
    or a value."""
    import hashlib
    from phiward import pin
    h = hashlib.sha256()
    files = [config.user_config_path()]
    cfg = None
    try:
        cfg = config.load("/")
        files += list(cfg.names_from) + [p for p in cfg.packs if "/" in p]
        # the ssh config decides which account a request reaches (an Include of it is checked
        # per request: remote.identity_problem)
        files += [cfg.ssh_config] if cfg.ssh_config else []
    except Exception:  # noqa: BLE001 - a config that cannot be loaded is fingerprinted as text
        pass
    for f in files:
        real = os.path.realpath(os.path.expanduser(f))
        h.update(real.encode("utf-8", "surrogateescape") + b"\0")
        try:
            with open(real, "rb") as fh:
                h.update(hashlib.sha256(fh.read(1 << 24)).digest())
        except OSError as exc:
            h.update(f"missing:{exc.errno}".encode())
    # the pins: what they decide on this node, so a pin on another node of a shared home does
    # not stop this broker unless it changes the pinned folders
    h.update(b"pins:" + hashlib.sha256(pin.node_view()).digest())
    # the programs `[broker] commands` allows, as found on the command PATH, by identity: a
    # program replaced or rewritten (its inode or change time, which no one can set back), or a
    # new one of a listed name earlier on PATH, stops the broker until the operator restarts it
    try:
        if path is None:
            path = command_env().get("PATH", "")
        progs = found if found is not None else listed_programs(cfg, path) if cfg else []
    except Exception:  # noqa: BLE001
        progs = ["unreadable"]
    for prog in progs:
        h.update(prog.encode("utf-8", "surrogateescape") + b"\0")
        try:
            st = os.stat(prog)
            h.update(f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_ctime_ns}".encode())
        except OSError as exc:
            h.update(f"missing:{exc.errno}".encode())
    return h.hexdigest()


def code_print() -> str:
    """A fingerprint of phiward's own code as it is on disk: the name and content of each `.py`
    file of the package; "" when one cannot be read or none is there. The broker takes it at its
    start: it imports some files only when a request needs them, so after an upgrade it would run
    a mix of old and new code. Content only: the same release installed again changes nothing."""
    import hashlib
    h = hashlib.sha256()
    top = os.path.dirname(os.path.abspath(__file__))
    errors: List[OSError] = []
    count = 0
    for folder, dirs, names in os.walk(top, onerror=errors.append):
        dirs.sort()
        for n in sorted(names):
            if not n.endswith(".py"):
                continue
            p = os.path.join(folder, n)
            try:
                with open(p, "rb") as fh:
                    data = fh.read()
            except OSError:
                return ""
            h.update(os.path.relpath(p, top).encode("utf-8", "surrogateescape") + b"\0")
            h.update(hashlib.sha256(data).digest())
            count += 1
    return h.hexdigest() if count and not errors else ""


def restart_hint() -> str:
    if sys.platform == "darwin":
        return ("`launchctl kickstart -k gui/$(id -u)/org.phiward.broker` for the login service, "
                "or stop `phiward broker` and start it again")
    return ("`systemctl --user restart phiward-broker.service` for the login service, or stop "
            "`phiward broker` and start it again")


# the broker's refusal at claim when the gateway cannot run here (confine.landlock_problem):
# fixed words only, written before the request is read
GATEWAY_REASONS = {
    "none": "Landlock is not available to the broker",
    "off": "Landlock is turned off at boot (the kernel's `lsm=` setting leaves it out)",
    "old": "the kernel has Landlock ABI 1, and the gateway needs ABI 2",
}
GATEWAY_REFUSED = ("refused: the gateway cannot run on this host: %s. Reach this host from a "
                   "machine that can run the gateway (a Mac, or Linux with the system's "
                   "bubblewrap and Landlock ABI 2, Linux 5.19 or newer): "
                   "`phiward run --remote HOST -- CMD`, or `phiward copy` there.")


class Broker:
    def __init__(self, spool: Spool, log: TextIO, max_jobs: int = 4):
        self.spool, self.log = spool, log
        self.code_print = code_print()  # first: what this process runs, as near as it can be
        # the PATH it searches, taken once: every command gets it, and the listed programs are
        # found on it once (`resolve`); a program or folder added later needs a restart
        self.path = command_env().get("PATH", "")
        try:
            self.programs = resolve(config.load("/").user_commands, self.path)
        except Exception:  # noqa: BLE001 - a config that cannot load refuses every request
            self.programs = Programs(self.path)
        # one scan for what it runs, fingerprints and checks against the approvals
        self.config_print = config_print(self.path, self.programs.files)
        try:  # the account of each ssh alias, as at this start (remote.identity_problem)
            from phiward import remote
            remote.take_identities(config.load("/"))
        except Exception:  # noqa: BLE001 - a config that cannot load refuses every request
            pass
        # listed programs must match what the operator approved (`phiward pin`): a program
        # replaced while the broker was stopped is not accepted by a restart
        try:
            from phiward import pin
            # on this broker's own PATH (another broker's status file names its own)
            self.unapproved = pin.unapproved(config.load("/"), path=self.path,
                                             files=self.programs.files)
        except Exception:  # noqa: BLE001 - when in doubt, nothing runs
            self.unapproved = ["unreadable"]
        # the user's rules mask their examples, and the roots a made-up path (phicheck): checked
        # once; a fixed config is a changed config, so the restart checks again
        from phiward import phicheck
        self.masking = phicheck.check(config.load("/"), "/")
        # whether the gateway can run here: the broker's own syscall, held in its memory
        from phiward import confine
        self.gateway = confine.landlock_problem()
        # claimed jobs wait here for one of `max_jobs` workers; the main loop never blocks, so
        # the heartbeat goes on while every worker is busy
        self.jobs: queue.Queue[Any] = queue.Queue()
        self.max_jobs = max_jobs
        # set by the stop signals' handler, read by the main loop: a plain flag, as a handler
        # that takes a lock (threading.Event.set) waits forever when the signal comes while the
        # main thread holds that lock
        self.stopping = False
        # the decision log's entries: a thread of their own writes them, so a slow log holds
        # back no answer, no done file and not the main loop (a full queue drops the entry)
        self.notes: queue.Queue[Any] = queue.Queue(maxsize=NOTES_MAX)
        threading.Thread(target=self.write_notes, daemon=True).start()
        # each reply that could not be written yet (a full disk): id -> the whole reply and
        # whether its output file was made, which the main loop tries again, so no worker waits
        # on the disk
        self.owed: Dict[str, Tuple[Dict[str, Any], bool]] = {}
        self.owed_lock = threading.Lock()

    def note(self, decision: str, rule: str, exit: Optional[int] = None) -> None:
        try:
            self.notes.put_nowait((decision, rule, exit))
        except queue.Full:
            pass

    def drain(self, seconds: float = 2.0) -> None:
        """At the stop: write the entries that wait, for at most `seconds` (a stalled log does
        not hold the stop back)."""
        t = threading.Thread(target=self.notes.join, daemon=True)
        t.start()
        t.join(seconds)

    def write_notes(self) -> None:
        while True:
            decision, rule, exit = self.notes.get()
            try:
                decisionlog.record("broker", decision, rule, exit=exit)
            finally:
                self.notes.task_done()

    def say(self, msg: str) -> None:
        """A line in the broker's log. A log that cannot be written (a full disk, a closed
        pipe) loses the line; it never stops the broker or a request."""
        try:
            self.log.write(f"[broker {time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
            self.log.flush()
        except (OSError, ValueError):  # ValueError: the stream is closed
            pass

    def serve(self) -> int:
        last_gc = last_beat = last_status = 0.0
        from phiward import confine
        if confine.prune_profiles():
            self.say("removed profile files an earlier broker left")
        # stopped in its start: it serves nothing, so it publishes no status (it would replace
        # the status of a broker with the same status file name, then remove it at its stop)
        if self.stopping:
            return 0
        status = write_status(None, self.config_print, self.path)
        for _ in range(self.max_jobs):
            threading.Thread(target=self.worker, daemon=True).start()
        self.say(self.ready_line())
        while not self.stopping:
            if not self.spool.still_here():
                self.say("the spool folder was moved or replaced; stopping")
                return 3
            if time.time() - last_beat >= HEARTBEAT:
                self.spool.heartbeat()
                self.retry_late()
                last_beat = time.time()
            if time.time() - last_status >= STATUS_SECONDS:
                status = write_status(status, self.config_print, self.path)
                last_status = time.time()
            if time.time() - last_gc > 60:
                self.cleanup()
                last_gc = time.time()
            for name in self.spool.names():
                m = _REQ.fullmatch(name)
                if m:
                    self.claim(m.group(1), name)
            time.sleep(0.05)
        return 0

    def cleanup(self) -> None:
        """The hourly cleanup of old spool files. A request's output file is its trace: it and
        the cancel marker stay, however old, until the done file is known to be there (a lookup
        that fails keeps them), so a queued request can still be cancelled and a next broker
        still answers it (`answer_lost`). A job file is never kept: it holds the client's
        words."""
        keep: Set[str] = set()
        for name in self.spool.names():
            m = _OUT.fullmatch(name)
            if not m:
                continue
            try:
                answered = self.spool.found(f"done-{m.group(1)}.json")
            except OSError:
                answered = False
            if not answered:
                keep |= {name, f"cancel-{m.group(1)}"}
        self.spool.collect_garbage(keep)

    def answer_lost(self) -> None:
        """At the start: a request with a job file (queued) or an output file (running) and no
        done file was claimed by a broker that ended without finishing it (killed). Nothing here
        will finish it, so its client, which waits while this broker beats, gets a done file
        that says so. A done file that cannot be looked up may hold the answer: left as it is."""
        seen: Set[str] = set()
        for name in self.spool.names():
            m = _JOB.fullmatch(name) or _OUT.fullmatch(name)
            if not m or m.group(1) in seen:
                continue
            rid = m.group(1)
            seen.add(rid)  # a queued one has both files
            unknown: Optional[OSError] = None
            try:
                if self.spool.found(f"done-{rid}.json"):
                    continue
            except OSError as exc:
                unknown = exc
            try:  # the trace the hourly cleanup keeps (a claimed one had only its job file)
                os.close(self.spool.create(f"out-{rid}.log"))
            except OSError:
                pass
            if unknown is not None:
                self.say(f"request {rid[:8]}: an earlier broker may have ended before it "
                         f"finished, but its done file cannot be looked up ({_why(unknown)}): it "
                         "is left as it is, and its client waits until it is stopped (Ctrl-C). "
                         f"Check the spool folder ({self.spool.path}) and its disk, then "
                         f"restart the broker: {restart_hint()}")
                continue
            self.say(f"request {rid[:8]}: an earlier broker ended before it finished; its "
                     "client is told (its command may still run)")
            self.finish(rid, {"exit": 3, "lost": True}, self.spool.exists(f"out-{rid}.log"))

    def ready_line(self) -> str:
        """The start line: why requests are refused, in the order they are checked (the gateway
        at claim, then the programs and the masking check in `execute`)."""
        if self.gateway:
            return (f"ready, but the gateway cannot run on this host "
                    f"({GATEWAY_REASONS[self.gateway]}): every `run` and `copy` is refused; "
                    "reach this host from a machine that can: `phiward run --remote HOST -- CMD`")
        if self.unapproved:
            return (f"ready, but {len(self.unapproved)} listed program(s) are not approved: "
                    "every request is refused until `phiward pin` and a restart")
        if self.masking.failed:
            return ("ready, but the masking check failed: every request is refused until the "
                    "config is fixed (`phiward doctor`) and the broker restarted")
        return "ready; requests are read from the spool folder"

    def claim(self, rid: str, name: str) -> None:
        """Take a request and queue it. Nothing here reads the request's content or touches its
        folder, so the main loop (and the heartbeat) never waits on it; every
        refusal from here on ends with a done file, so the client never waits forever."""
        job = f"job-{rid}.json"
        if self.spool.exists(job):
            self.spool.unlink(name)
            return
        try:
            os.rename(name, job, src_dir_fd=self.spool.fd, dst_dir_fd=self.spool.fd)
        except OSError:
            return
        try:
            outfd = self.spool.create(f"out-{rid}.log")
        except OSError:
            self.say(f"request {rid[:8]} refused: its output file already exists")
            self.finish(rid, {"exit": 3}, self.spool.exists(f"out-{rid}.log"))
            self.note("refuse", "output_exists")
            return
        if self.gateway:
            self.say(f"request {rid[:8]} refused: the gateway cannot run on this host")
            try:
                with os.fdopen(outfd, "w", encoding="utf-8") as out:
                    out.write(GATEWAY_REFUSED % GATEWAY_REASONS[self.gateway] + "\n")
            except OSError:
                self.say(f"request {rid[:8]}: the refusal could not be written")
            finally:
                self.finish(rid, {"exit": 3})
                self.note("refuse", "gateway_unavailable")
            return
        if self.jobs.qsize() >= self.max_jobs * QUEUE_PER_JOB:
            self.say(f"request {rid[:8]} refused: busy")
            try:
                with os.fdopen(outfd, "w", encoding="utf-8") as out:
                    out.write("refused: the broker is busy (too many requests wait); try again "
                              "later\n")
            except OSError:  # a full disk: the done file still says it
                self.say(f"request {rid[:8]}: the refusal could not be written")
            finally:
                self.finish(rid, {"exit": 3})
                self.note("refuse", "busy")
            return
        self.jobs.put((rid, outfd))

    def worker(self) -> None:
        while True:
            self.run_job(*self.jobs.get())

    def write_done(self, rid: str, reply: Dict[str, Any]) -> Optional[OSError]:
        try:
            self.spool.write_new(f"done-{rid}.json", json.dumps(dict(reply, v=1)).encode())
        except OSError as exc:
            return exc
        return None

    def finish(self, rid: str, reply: Dict[str, Any], had_out: bool = True) -> None:
        """The done file with `reply` ({"exit": N}, or {"exit": 3, "lost": true}). One that
        cannot be written yet (a full disk) stays in `owed`, whole: the main loop tries it again
        while the client waits, so the client gets it as it was. `had_out`: the request's output
        file was made (by this broker, or by one before it): its going means its client left."""
        exc = self.write_done(rid, reply)
        self.spool.unlink(f"job-{rid}.json")  # the client's words never stay
        if exc is None:
            return
        kept = full = False
        if exc.errno in RETRY_ERRORS:
            if not had_out:  # the trace a next broker answers, should this one be killed: an
                try:         # empty output file, in the room the job file left
                    os.close(self.spool.create(f"out-{rid}.log"))
                    had_out = True
                except OSError:
                    pass
            with self.owed_lock:
                full = len(self.owed) >= LATE_MAX
                kept = not full
                if kept:  # an output file that goes later means its client left
                    self.owed[rid] = (reply, had_out)
        where, why = os.path.join(self.spool.path, f"done-{rid}.json"), _why(exc)
        if kept:
            self.say(f"request {rid[:8]}: its exit status ({reply['exit']}) cannot be written to "
                     f"{where} ({why}; is the disk full?). Its client waits; the broker tries "
                     "again every second. Free space on that disk")
        elif full:
            self.say(f"request {rid[:8]}: its exit status ({reply['exit']}) cannot be written to "
                     f"{where} ({why}), and {LATE_MAX} others wait: not kept; its client waits "
                     "until it is stopped (Ctrl-C). Free space on that disk")
        else:  # something is in the way: the client refuses what is there and leaves
            self.say(f"request {rid[:8]}: its exit status ({reply['exit']}) cannot be written to "
                     f"{where} ({why}). Remove what is at that path")

    def retry_late(self) -> None:
        """Each done file not written yet, tried once more, however long it takes: dropped when
        written, when its client has left (its cancel marker, or the output file it removes as
        it leaves, when there was one, found missing: a client that left on a full disk could not
        write the marker), or on an error that does not clear. A lookup that fails otherwise
        keeps the reply. A reply dropped because its client left goes with what the client
        left behind (its output file, which it may not have removed, and its marker): no done
        file comes for them, so the hourly cleanup would keep them. They are removed once: a
        removal that fails (a spool briefly not writable) leaves that file, as the entry goes
        (its id may come again, from another request, whose files are not this one's)."""
        with self.owed_lock:
            items = list(self.owed.items())
        for rid, (reply, had_out) in items:
            if self.spool.exists(f"cancel-{rid}") or \
                    (had_out and self.spool.missing(f"out-{rid}.log")):
                self.spool.unlink(f"out-{rid}.log")  # its client left
                self.spool.unlink(f"cancel-{rid}")
            else:
                exc = self.write_done(rid, reply)
                if exc is None:
                    self.say(f"request {rid[:8]}: its exit status is written now")
                elif exc.errno in RETRY_ERRORS:
                    continue
                else:
                    self.say(f"request {rid[:8]}: its exit status cannot be written to "
                             f"{os.path.join(self.spool.path, f'done-{rid}.json')} ({_why(exc)}). "
                             "Remove what is at that path")
            with self.owed_lock:
                self.owed.pop(rid, None)

    def run_job(self, rid: str, outfd: int) -> None:
        code = 3
        rule = "error"  # the decision log's rule, unless one below names another
        try:
            with os.fdopen(outfd, "w", encoding="utf-8", errors="replace") as out:
                try:
                    body = self.spool.read_request(f"job-{rid}.json")
                    # the request holds the client's words (globs expanded by a shell that is
                    # not sandboxed): not left in the spool, which the agent can read
                    self.spool.unlink(f"job-{rid}.json")
                except SpoolError as exc:
                    self.say(f"request {rid[:8]} refused: {exc}")
                    out.write(f"refused: the broker cannot use this request ({exc})\n")
                    rule = "bad_request"
                    return
                try:
                    gone = self.spool.found(f"cancel-{rid}")
                except OSError as exc:  # it may be cancelled: never taken for "not cancelled"
                    self.unsure(rid, exc, out, f"{body['cmd']} refused")
                    return
                if gone:  # cancelled while it waited
                    out.write(f"{body['cmd']} stopped: cancelled before it started\n")
                    code, rule = 130, "cancelled"
                else:
                    code, rule = self.execute(rid, body, out), ""
        except Exception as exc:  # noqa: BLE001 - one bad job never stops the broker
            self.say(f"request {rid[:8]} failed ({type(exc).__name__})")
        finally:
            self.finish(rid, {"exit": code})
            if rule:  # `execute` records its own
                self.note("failed" if rule == "error" else "refuse", rule)

    def unsure(self, rid: str, exc: OSError, out: TextIO, what: str) -> None:
        """A request's cancel marker cannot be looked up (an error other than not found)."""
        self.say(f"request {rid[:8]}: {what}: its cancel marker cannot be looked up "
                 f"({_why(exc)}). Check the spool folder ({self.spool.path}) and its disk")
        out.write(f"{what}: the broker cannot tell whether this request was cancelled (its "
                  f"cancel marker cannot be looked up ({_why(exc)})). The operator checks the "
                  f"spool folder and its disk, and restarts the broker: {restart_hint()}.\n")

    def execute(self, rid: str, body: Dict[str, Any], out: TextIO) -> int:
        unknown: List[OSError] = []

        def cancelled() -> bool:
            # once it may be cancelled, it stays so: the output reader and the watch that stops
            # the command each ask, and a later lookup that works must not undo the stop
            if unknown:
                return True
            try:
                return self.spool.found(f"cancel-{rid}")
            except OSError as exc:  # it may be cancelled: the command is stopped
                unknown[:] = unknown or [exc]
                return True
        # before anything this process has not imported yet; unknown is never "the same"
        if not self.code_print or code_print() != self.code_print:
            self.say(f"request {rid[:8]} refused: phiward's installed code changed since the "
                     "broker started, or cannot be read")
            out.write("refused: phiward's own code changed since the broker started (an upgrade "
                      "does this), or cannot be read. The operator does this in a terminal "
                      f"outside the agent. {CONFIG_RESTART}. If phiward was removed, install it "
                      "again first.\n")
            self.note("refuse", "code_changed")
            return 3
        if self.unapproved:
            self.say(f"request {rid[:8]} refused: {len(self.unapproved)} listed program(s) "
                     "not approved")
            out.write(f"refused: {len(self.unapproved)} program(s) of [broker] commands differ "
                      "from what the operator approved, or were never approved. The operator "
                      "runs `phiward doctor`, which names them, checks them, runs `phiward pin` "
                      f"in their own terminal, and restarts the broker: {restart_hint()}.\n")
            self.note("refuse", "unapproved_programs")
            return 3
        if self.masking.failed:
            self.say(f"request {rid[:8]} refused: the masking check failed")
            out.write("refused: the masking check failed when the broker started: a rule of the "
                      "phiward config does not mask its example, or a made-up path below a root "
                      "came out unmasked or is not refused by the hook, or the network limit's "
                      "self-test failed. The operator runs "
                      "`phiward doctor`, fixes the config "
                      f"and restarts the broker: {restart_hint()}.\n")
            self.note("refuse", "masking_check")
            return 3
        if config_print(self.path) != self.config_print:
            self.say(f"request {rid[:8]} refused: the config changed since the broker started")
            out.write("refused: the phiward config, or a program of [broker] commands (one "
                      "changed, or one added to a listed folder or earlier on the broker's "
                      "PATH), changed since the broker started. The operator reads the change, "
                      f"runs `phiward pin` and restarts the broker: {restart_hint()}.\n")
            self.note("refuse", "config_changed")
            return 3
        env = command_env()
        env.pop("PATH", None)
        if self.path:  # the PATH it took at its start (a folder made later is never searched)
            env["PATH"] = self.path
        self.say(f"request {rid[:8]}: {body['cmd']} ({len(body['args'])} words)")
        from phiward import run
        run.log.fn = lambda msg: self.say(f"request {rid[:8]}: {msg}")
        try:
            if body["cmd"] == "run":
                code = run.execute(body["args"], body["cwd"], env, out, cancelled,
                                   programs=self.programs)
            else:
                from phiward import copying
                code = copying.execute(body["args"], body["cwd"], env, out, cancelled)
        finally:
            run.log.fn = None
        if unknown:  # stopped, or it ended first: its result is not trusted
            self.unsure(rid, unknown[0], out, f"{body['cmd']} ended")
            code = 3
        self.say(f"request {rid[:8]}: reported exit {code}")
        self.note("ran", body["cmd"], exit=code)
        return code


def _rotate_log() -> str:
    """The login service appends to its log file: over 50 MiB (and not a link) it moves to
    broker.log.1, replacing the older one, so it never fills the disk, and this broker's stderr
    goes on in a new broker.log. Only a broker whose stderr is that file moves it: another one
    (its own spool, the same home) would move the log of the broker that writes it. The line to
    say when the log moved, or "".
    """
    from phiward import service
    logf = os.path.join(service.log_folder(), "broker.log")
    try:
        st = os.lstat(logf)
        if not stat.S_ISREG(st.st_mode) or st.st_size <= 50 * 1024 * 1024:
            return ""
        err = os.fstat(2)
        if (err.st_dev, err.st_ino) != (st.st_dev, st.st_ino):
            return ""  # not this broker's log
        os.replace(logf, logf + ".1")
    except OSError:
        return ""
    said = "the log reached 50 MiB; its earlier lines are in broker.log.1"
    try:
        sys.stderr.flush()
        fd = os.open(logf, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW
                     | getattr(os, "O_CLOEXEC", 0), 0o600)
        os.dup2(fd, 2)
        os.close(fd)
    except OSError:
        said = ("the log reached 50 MiB and moved to broker.log.1; a new broker.log cannot "
                "be opened, so this broker goes on writing to broker.log.1")
    return said


def _status(fingerprint: Optional[str] = None, path: Optional[str] = None) -> Dict[str, Any]:
    cfg = config.load("/")
    import socket as _socket
    from phiward import procinfo
    from phiward import __version__
    me = procinfo.info(os.getpid())
    return {"v": 1, "version": __version__, "pid": os.getpid(), "start": me[1] if me else None,
            "host": _socket.gethostname(), "config": config.user_config_path(), "cache": config.cache_dir(),
            "spool": config.spool_dir(),
            "roots": cfg.user_roots, "patterns": cfg.user_patterns,
            "path": command_env().get("PATH", "") if path is None else path,
            # the config fingerprint the broker took at start (config_print): a hash only
            "config_print": fingerprint, "owner": _OWNER}


# this broker's mark in the status file it writes (a random word, the same for its life), and
# whether it wrote one: it removes only a status file that carries its mark (an inode number
# may be reused by another broker's file)
_OWNER = secrets.token_hex(16)
_WROTE = False


def write_status(last: Optional[Dict[str, Any]] = None, fingerprint: Optional[str] = None,
                 path: Optional[str] = None) -> Dict[str, Any]:
    """Write this broker's status file (its spool's and host's: `config.status_path`) when the
    status differs from `last`, or the file is not the one it wrote (another broker of the same
    name wrote or removed it: two containers with one host name and one home folder); return
    what the file holds now (`last` when the write failed, so the next one tries again)."""
    global _WROTE
    status = _status(fingerprint, path)
    path = config.status_path()
    if status == last and _owner_of(path) == _OWNER:
        return status
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        safeio.write_new(path, json.dumps(status))
        _WROTE = True
    except OSError:
        return last  # not written: the next status write tries again
    return status


def remove_status() -> None:
    """Remove the status file this broker wrote, and only a file that carries its mark: a file
    another broker wrote stays. One that another broker writes between the look and the
    removal goes, and that broker writes it again at its next status write (`write_status`)."""
    global _WROTE
    if not _WROTE:
        return
    _WROTE = False
    path = config.status_path()
    try:
        if _owner_of(path) == _OWNER:
            os.unlink(path)
    except OSError:
        pass


def _owner_of(path: str) -> Optional[str]:
    """The mark of the broker that wrote the status file at `path` (never through a link)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        data = json.loads(os.read(fd, MAX_REQUEST).decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    finally:
        os.close(fd)
    owner = data.get("owner") if isinstance(data, dict) else None
    return owner if isinstance(owner, str) else None


def _serving(spool: str) -> Tuple[str, Dict[str, Any]]:
    """Where the broker that serves `spool` runs ("here", "on another host" or "") and what it
    wrote about itself. The heartbeat alone is in the spool, which the agent writes, so it is not
    enough: for "here", this host's status file (or an older broker's single file) must name
    `spool` and a live process of this machine with the start time it wrote. A fresh heartbeat
    with no such broker is a broker on another host (a spool shared by the hosts of a cluster)
    only when another host's status file for the spool is there: by its name, never what is in
    it, as another host's broker may serve another spool at the same path (a node's own /tmp)."""
    if not _alive(spool):
        return "", {}
    import socket as _socket
    from phiward import procinfo
    me = _socket.gethostname()
    env = dict(os.environ, PHIWARD_SPOOL=spool)
    for path in (config.status_path(env), config.legacy_status_path(env)):
        st = _read_status_file(path)
        pid, spooled = st.get("pid"), st.get("spool")
        if not isinstance(spooled, str) or os.path.abspath(spooled) != os.path.abspath(spool) \
                or st.get("host") != me or not isinstance(pid, int) or isinstance(pid, bool):
            continue
        got = procinfo.info(pid)
        if got is not None and got[1] == st.get("start"):
            return "here", st
    tail = f"-{config.spool_key(env)}.json"
    # this host's own files, also another container's (its word, `+` and a PID namespace: a
    # host word never has `+`), are not another host's
    here = re.compile(re.escape(config.host_word()) + r"(\+\d+)?")
    try:
        names = os.listdir(config.status_dir(env))
    except OSError:
        names = []
    if any(n.startswith("broker-") and n.endswith(tail) and
           not here.fullmatch(n[len("broker-"):-len(tail)]) for n in names):
        return "on another host", {}
    return "", {}


def running(spool: Optional[str] = None) -> str:
    """Whether a broker serves `spool`, for doctor and pin (not the client, whose sandbox may not
    see the broker's process): "here" when this host's status file names a live process of
    this machine with the start time it wrote, "on another host" when the heartbeat and another
    host's status file for the spool say so, "" otherwise (`_serving`)."""
    return _serving(spool or config.spool_dir())[0]


def read_status(spool: Optional[str] = None) -> Dict[str, Any]:
    """What the broker that serves `spool` wrote about itself, or {} when none does
    (`running`). A reader may only use it to add protection."""
    return _serving(spool or config.spool_dir())[1]


def version_problem(status: Dict[str, Any]) -> str:
    """For doctor and `--headless`, only while a broker runs (`running`): why it may run older
    code than this phiward, or "". A broker older than this change writes no version; a status
    that cannot be read (`{}`) counts as one with no version."""
    from phiward import __version__
    if status.get("version") == __version__:
        return ""
    theirs = status.get("version") or ("not given (an older broker, a broker on another host, "
                                       "or its status cannot be read)")
    return (f"the running broker's phiward version is {theirs}, this one's is {__version__}: "
            "after an upgrade the broker runs the old code until it restarts. Restart it: "
            "`(cd ~ && phiward broker --service --write)`, or stop and start `phiward broker`")


def config_state(status: Dict[str, Any], where: str) -> str:
    """For doctor, `--headless` and `--json`, only while a broker runs (`running` gives
    `where`): "current" when the running broker's config fingerprint is the current config's,
    "changed" when it is not (the broker refuses every request until it restarts), "unknown"
    when doctor cannot tell: a status file without the fingerprint (an older broker), a broker
    on another host, whose programs doctor cannot see, or a fingerprint doctor cannot compute.
    The programs are found on the PATH the broker wrote (`path_written`), as it found them."""
    theirs = status.get("config_print")
    path = status.get("path_written")
    if where != "here" or not isinstance(theirs, str) or not isinstance(path, str):
        return "unknown"
    try:
        return "current" if config_print(path) == theirs else "changed"
    except Exception:  # noqa: BLE001 - what doctor cannot compute it cannot tell
        return "unknown"


CONFIG_PROBLEM = {
    "changed": "the phiward config changed since the running broker started (the config, the "
               "pins, a names or pack file, or a listed program): it refuses every request "
               "until it restarts. " + CONFIG_RESTART,
    "unknown": "doctor cannot tell whether the running broker uses the current config (an "
               "older broker writes no config fingerprint, and a broker on another host finds "
               "its programs there). "
               + CONFIG_RESTART + " to be sure",
}


def other_spool(spool: str) -> Optional[str]:
    """The spool of a broker before 0.2.0 that runs with another spool than `spool` (its single
    status file names it), or None. Only to say where the broker is (`doctor`, a refused
    request, after the spool moved out of ~/.phiward): nothing else is taken from the file.
    Brokers since then write a status per spool, and several may serve their own spools."""
    other = _read_status_file(config.legacy_status_path()).get("spool")
    if other and os.path.abspath(other) != os.path.abspath(spool) and _alive(other):
        return other
    return None


def other_spools(spool: str) -> List[str]:
    """For doctor, when no broker serves `spool`: the spools that running brokers serve instead
    (an older broker's, and this host's brokers' by their status files), so the operator can
    check PHIWARD_SPOOL on both sides."""
    out = [s for s in (other_spool(spool),) if s]
    folder = config.status_dir()
    mine = f"broker-{config.status_word()}-"
    try:
        names = sorted(n for n in os.listdir(folder)
                       if n.startswith(mine) and n.endswith(".json"))
    except OSError:
        names = []
    for n in names:
        other = _read_status_file(os.path.join(folder, n)).get("spool")
        if other and os.path.abspath(other) != os.path.abspath(spool) and other not in out \
                and running(other):
            out.append(other)
    return out


def _read_status_file(path: str) -> Dict[str, Any]:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return {}
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return {}
        private = st.st_uid == os.getuid() and not st.st_mode & 0o077
        data = json.loads(os.read(fd, MAX_REQUEST).decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return {}
    finally:
        os.close(fd)
    if not isinstance(data, dict):
        return {}
    out: Dict[str, Any] = {}
    for key in ("config", "cache", "spool"):
        if isinstance(data.get(key), str) and os.path.isabs(data[key]):
            out[key] = data[key]
    if isinstance(data.get("path"), str) and private:
        # the PATH the broker searches (broker_path), only from the broker's own private file;
        # the broker filtered it at its own start (command_env), so it is never filtered again
        # in the reader's folder: pin, doctor and launch find what the broker finds
        out["path_written"] = data["path"]
    for key in ("roots", "patterns"):
        v = data.get(key)
        out[key] = [x for x in v if isinstance(x, str) and os.path.isabs(x)] if isinstance(v, list) else []
    if private:  # who wrote it (`running`): only from the broker's own private file
        for key, kind in (("pid", int), ("start", int), ("host", str), ("version", str)):
            v = data.get(key)
            if isinstance(v, kind) and not isinstance(v, bool):
                out[key] = v
        v = data.get("config_print")
        if isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v):
            out["config_print"] = v
    return out


def main(argv: List[str]) -> int:
    max_jobs = 4
    if argv[:1] in (["-h"], ["--help"]):
        sys.stdout.write(HELP)
        return 0
    if argv[:1] == ["--service"]:
        from phiward import service
        return service.main(argv[1:])
    if argv[:1] == ["--max-jobs"] and len(argv) == 2 and argv[1].isdigit() and int(argv[1]) > 0:
        max_jobs = int(argv[1])
    elif argv:
        sys.stderr.write(USAGE)
        return 2
    problem = config.load("/").problem
    if problem:
        sys.stderr.write(f"phiward broker: the user config cannot be used: {problem}\n")
        return 3
    # the scratch folders' place, made now: while a command runs, Claude Code's sandbox (Linux)
    # puts an empty read-only file at a denied path that does not exist (the cache folder is
    # denied), so a first `phiward run` from a session would find a file there. One left behind
    # is refused, never removed
    cache = config.cache_dir()
    try:
        os.makedirs(cache, mode=0o700, exist_ok=True)
    except OSError:
        spot = cache
        while not os.path.lexists(spot) and os.path.dirname(spot) != spot:
            spot = os.path.dirname(spot)
        if os.path.lexists(spot) and not os.path.isdir(spot):
            sys.stderr.write(f"phiward broker: {spot} is a file, not a folder, where the cache "
                             "folder goes; an empty one is likely the placeholder Claude Code's "
                             "sandbox left there. Read it, remove it, then start the broker "
                             "again\n")
        else:
            sys.stderr.write(f"phiward broker: the cache folder ({cache}) cannot be made\n")
        return 3
    try:
        spool = Spool(config.spool_dir())
    except SpoolError as exc:
        sys.stderr.write(f"phiward broker: {exc}\n")
        return 3
    import fcntl
    try:
        lock = os.open("broker.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                       0o600, dir_fd=spool.fd)
        if not stat.S_ISREG(os.fstat(lock).st_mode):
            raise OSError(errno.EINVAL, "not a plain file")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        busy = exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN)
        sys.stderr.write("phiward broker: " + ("another broker is running\n" if busy else
                         "the lock file cannot be used\n"))
        return 3
    moved = _rotate_log()
    # the stop signals are the broker's before it starts: its start asks ssh (`ssh -G` for
    # each alias) and checks the config, and a stop meanwhile ends that start (the first stop
    # raises KeyboardInterrupt, as a Ctrl-C does); what it started ends with end_all below
    from phiward import run as run_mod
    stop: List[int] = []
    broker: Optional[Broker] = None
    starting = [True]  # until the finally below

    def on_stop(*_: object) -> None:  # takes no lock (test_broker_stop)
        stop.append(1)
        run_mod.close()  # nothing starts after the stop, also not a query about to start
        if broker is not None:
            broker.stopping = True
        elif starting[0] and len(stop) == 1:
            run_mod.interrupt()
    try:
        try:
            for sig in (signal.SIGTERM, signal.SIGHUP):
                signal.signal(sig, on_stop)
            # this broker's own scratch folder, and the ones this host's killed brokers left go:
            # it holds the spool's lock, and each scratch folder's own lock says whose it is
            try:
                swept = run_mod.own_scratch(cache)
            except OSError as exc:
                sys.stderr.write(f"phiward broker: its scratch folder in {cache} cannot be made "
                                 f"({_why(exc)})\n")
                return 3
            broker = Broker(spool, sys.stderr, max_jobs)
            if stop:  # a stop the start did not raise
                broker.stopping = True
            if moved:
                broker.say(moved)
            if swept:
                broker.say("removed scratch folders that earlier brokers of this host left")
            broker.answer_lost()  # with the lock held: no other broker finishes these
            return broker.serve()
        finally:  # before the body is left: a stop from here on only records
            starting[0] = False
    except KeyboardInterrupt:
        return 0
    finally:
        starting[0] = False
        run_mod.end_all()  # running requests end with the broker, their scratch removed
        if broker is not None:
            broker.drain()
        if not run_mod.release_scratch() and broker is not None:
            broker.say("part of this broker's scratch folder could not be removed; the next "
                       "broker start on this host removes it")
        spool.unlink("broker.alive")
        remove_status()
