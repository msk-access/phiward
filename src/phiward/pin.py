"""`phiward pin`: approve the listed programs, and record the derived protected folders, as the
operator sees them now.

Derived roots (the git folders around a root, snapshot folders, other mounts of the same data)
are worked out from paths the agent may be able to write: a `.git` file planted closer to a root
would otherwise make the real git folder stop being protected on the next load. `pin` writes the
derived roots found from the operator's view to this node's pins file, `pinned/<node>.toml` next
to the user config (a guard file: the agent cannot write it). Every later load uses the folders
pinned by every node and the folders it finds, so a planted file can add protection but never
remove a pinned folder. `doctor` warns when the two differ.

It also approves the programs of the user config's `[broker] commands` (a project's list only
narrows what runs, so it is not approved), as the broker finds them (`broker.resolve`): it
lists each one with its path and a mark (new, changed, not installed, a link that never runs,
cannot be read), and after a yes records
the content of each. The broker runs only programs whose content is approved, and refuses every
request while one differs. Approval is per node (`node_name`: on macOS the computer's local
host name, elsewhere the host name): each node writes only its own file, so login nodes that
share a home folder never undo each other's pins, also when they pin at the same moment. Two
pins on one node take turns through a lock on the node's own disk (`/tmp/phiward-<uid>/`); a
pin that cannot get it in 30 s refuses. The `pinned.toml` from before is read, never
written.

It runs only on a terminal (the operator's), shows the list, and writes after a yes. `setup`
pins after it writes the config.
"""

import contextlib
import functools
import os
import re
import sys
from typing import Any, Dict, Iterator, List, Optional, Sequence, TextIO, Tuple

from phiward import config

USAGE = ("Approve the programs of [broker] commands as this node finds them now (the broker\n"
         "runs only approved ones), and pin the folders phiward found that hold copies of\n"
         "protected data; then restart the broker. Run it in your own terminal on each node\n"
         "that runs a broker, after you change a listed program or add a script to your\n"
         "scripts folder. Only your user config's list is approved.\nusage: phiward pin\n\n"
         "Options:\n  -h, --help   show this help\n")


def pins_path(env: Optional[dict] = None) -> str:
    """The pins file from before per-node files: read (its folders, and the approvals of a node
    with no file of its own), never written again."""
    return os.path.join(os.path.dirname(config.user_config_path(env)), "pinned.toml")


def pins_folder(env: Optional[dict] = None) -> str:
    """The nodes' pins files, `<node>.toml` each: a node writes only its own."""
    return os.path.join(os.path.dirname(config.user_config_path(env)), "pinned")


# a node name that is also a safe file name (lower case: a file system may not tell case apart);
# `replace_checked`'s temp files start with a dot, so they never match
_NODE = re.compile(r"[a-z0-9](?:[a-z0-9._-]{0,248}[a-z0-9])?")  # with ".toml": a file name


def node_file(env: Optional[dict] = None) -> str:
    """This node's own pins file; "" when the node has no usable name (nothing is approved)."""
    n = node_name().lower()
    return os.path.join(pins_folder(env), n + ".toml") if _NODE.fullmatch(n) else ""


def _node_files(env: Optional[dict] = None) -> List[str]:
    """Every node's pins file (OSError when the folder is there and cannot be listed: also a
    link to nowhere, which is not "no folder")."""
    folder = pins_folder(env)
    try:
        names = os.listdir(folder)
    except FileNotFoundError:
        if os.path.lexists(folder):
            raise
        return []
    return [os.path.join(folder, n) for n in sorted(names)
            if n.endswith(".toml") and _NODE.fullmatch(n[:-5])]


# what a pins file may hold: phiward writes [pinned] derived and [programs] approved (and wrote
# [approved_on] before 0.2.0); another key (a misspelt table) would pin nothing without a word
KEYS = {"pinned": {"derived"}, "programs": None, "approved_on": None}
LINK = "a link: put the file it leads to in its place"
SHAPE = ("its [pinned] derived is not a list of folders, each starting with /, or it has a key "
         "phiward does not write (a misspelt table)")


def _shape_ok(raw: Any) -> bool:
    """A pins file's keys are ones phiward writes, and its [pinned] derived a list of folders
    (each starting with "/"). The other tables' values are checked where they are read."""
    if not isinstance(raw, dict) or set(raw) - set(KEYS):
        return False
    pinned = raw.get("pinned", {})
    if not isinstance(pinned, dict) or set(pinned) - KEYS["pinned"]:
        return False
    v = pinned.get("derived", [])
    return isinstance(v, list) and all(isinstance(x, str) and x.startswith("/") for x in v)


def _parse(path: str, follow: bool = False) -> Tuple[str, Any]:
    """("none", None) when there is no file; ("bad", why) when it cannot be read or does not
    hold what a pins file holds (`_shape_ok`); else ("ok", the parsed file). One read gives
    both the verdict and its cause."""
    import stat
    from phiward import _toml
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return "none", None
    except OSError as exc:
        return "bad", f"cannot be looked at ({type(exc).__name__})"
    if not follow and stat.S_ISLNK(st.st_mode):
        return "bad", LINK
    try:
        raw = _toml.load_file(path, follow=follow)[0]
    except Exception as exc:  # noqa: BLE001 - a file there that cannot be read
        return "bad", f"cannot be read or parsed ({exc})"
    return ("ok", raw) if _shape_ok(raw) else ("bad", SHAPE)


def _derived(raw: Any) -> List[str]:
    v = raw.get("pinned", {}) if isinstance(raw, dict) else {}
    v = v.get("derived", []) if isinstance(v, dict) else []
    return [x for x in v if isinstance(x, str) and x.startswith("/")] if isinstance(v, list) else []


def _stamp(env: Optional[dict] = None) -> list:
    """What each pins file is now (a pin writes a new file in its place): the nodes' folder's
    names, and for each pins file its inode, change time and size."""
    out = []
    for f in [pins_path(env)] + _node_files(env):
        try:
            st = os.lstat(f)
            out.append((f, st.st_ino, st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((f, None))
    return out


def pins_view(env: Optional[dict] = None) -> Tuple[List[str], List[str]]:
    """`pins_why`, with the files that cannot be read named only."""
    folders, bad = pins_why(env)
    return folders, list(bad)


def pins_why(env: Optional[dict] = None) -> Tuple[List[str], Dict[str, str]]:
    """The pinned folders of every node and of the file from before, and the pins files that
    cannot be read (or the nodes' folder, when it cannot be listed, or when its files kept
    changing while they were read). Each file is read once per pass: a file read twice could
    fail the first time and read the second. A pass during which a file changed (one node
    pinned a folder that another dropped) is read again, up to 3 times."""
    for _ in range(3):
        try:
            before = _stamp(env)
        except OSError:
            before = None
        view = _pins_pass(env)
        try:
            if before is not None and _stamp(env) == before:
                return view
        except OSError:
            pass
        if before is None and pins_folder(env) in view[1]:
            return view  # the folder cannot be listed: reported as such
    return view[0], dict(view[1], **{pins_folder(env): "its files kept changing while they "
                                     "were read: run doctor again"})


def _pins_pass(env: Optional[dict] = None) -> Tuple[List[str], Dict[str, str]]:
    """One read of every pins file: the folders they pin, and each that cannot be read (or the
    nodes' folder) with why."""
    out, bad = set(), {}
    state, raw = _parse(pins_path(env), follow=True)
    if state == "bad":
        bad[pins_path(env)] = raw
    else:
        out.update(_derived(raw))
    try:
        files = _node_files(env)
    except OSError:
        bad[pins_folder(env)] = "cannot be listed: make it a folder of yours that you can read"
        return sorted(out), bad
    for f in files:
        state, raw = _parse(f)
        if state == "bad":
            bad[f] = raw
        else:
            out.update(_derived(raw))
    return sorted(out), bad


def unreadable_pins(env: Optional[dict] = None) -> List[str]:
    """The pins files there that cannot be read (their folders would not be pinned: the config
    is then unusable), or the nodes' folder when it cannot be listed."""
    return pins_view(env)[1]


def stray_pins(env: Optional[dict] = None) -> List[str]:
    """The other names in the nodes' folder (an editor's backup, a file by hand): never read,
    so they block nothing; doctor names them."""
    folder = pins_folder(env)
    try:
        files = _node_files(env)
        names = os.listdir(folder) if os.path.lexists(folder) else []
    except OSError:
        return []
    return [os.path.join(folder, n) for n in sorted(names)
            if not n.startswith(".") and os.path.join(folder, n) not in files]


def pins_state(env: Optional[dict] = None) -> str:
    """"none" (no pins file yet), "unreadable" (one that cannot be read) or "ok"."""
    if unreadable_pins(env):
        return "unreadable"
    try:
        there = os.path.lexists(pins_path(env)) or bool(_node_files(env))
    except OSError:
        return "unreadable"
    return "ok" if there else "none"


def pinnable(cfg: config.Config) -> List[str]:
    """The derived roots worth pinning: all but the cache folder (always derived)."""
    return [d for d in (cfg.found_derived or cfg.derived_roots) if d != cfg.cache_dir]


def project_list_note(cfg: config.Config) -> str:
    """A NOTE when the project's `.phiward.toml` lists programs: what runs comes from the user
    list (a project's list only narrows it), so only the user list is approved; else ""."""
    if not any(lst is not cfg.user_commands for lst in cfg.command_lists):
        return ""
    return ("NOTE: this project's .phiward.toml lists programs for [broker] commands. They are "
            "not approved here: a project's list only narrows what runs. To run one, put it in "
            "[broker] commands of your user config, then run `phiward pin` and restart the "
            "broker.\n")


def legacy_pins(env: Optional[dict] = None) -> List[str]:
    """The folders the pinned.toml from before pins (pin never writes it: drop one by hand)."""
    return _derived(_parse(pins_path(env), follow=True)[1])


def read_pins(env: Optional[dict] = None) -> List[str]:
    """The pinned folders of every node, and of the file from before: a file that cannot be read
    pins nothing (and makes the config unusable: `pins_view`)."""
    return pins_view(env)[0]


def program_record(cfg: config.Config, path: Optional[str] = None,
                   files: Optional[Sequence[str]] = None) -> List[str]:
    """The programs `[broker] commands` allows, as the broker finds them now, each as
    "sha256  path" (content, not just the name): what the operator approves with `pin`. `path`:
    the PATH to find bare names on (the broker passes its own); else `broker.broker_path`.
    `files`: the programs already found (the broker's own scan)."""
    import hashlib
    from phiward import broker
    out: List[str] = []
    if files is None:
        files = broker.listed_programs(cfg, broker.broker_path()[0] if path is None else path)
    for prog in files:
        if prog.startswith(("too-many:", "missing:", "linked:", "unreadable:")):
            out.append(f"{prog.split(':', 1)[0]}  {prog.split(':', 1)[1]}")
            continue
        try:
            with open(prog, "rb") as fh:
                h = hashlib.sha256()
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            out.append(f"{h.hexdigest()}  {prog}")
        except OSError:
            # there but not readable (mode 0111): its content cannot be approved, so it never
            # is (a "missing" line would equal itself whatever the file holds)
            out.append(f"{'unreadable' if os.path.lexists(prog) else 'missing'}  {prog}")
    return sorted(set(out))


@functools.lru_cache(maxsize=None)
def node_name() -> str:
    """This node's name, which names its pins file (`node_file`): on macOS the computer's local
    host name (Sharing; it does not follow the network, as the host name can with Wi-Fi or a
    VPN), and only that (no other name, so `pin` and the broker never use two); elsewhere the
    host name. Lower case. Empty when there is none: nothing is then approved, and `pin` refuses.
    Asked once: a broker keeps its node's name while it runs."""
    import socket
    if sys.platform == "darwin":
        import subprocess
        try:
            r = subprocess.run(["/usr/sbin/scutil", "--get", "LocalHostName"],
                               stdin=subprocess.DEVNULL, capture_output=True, text=True,
                               timeout=10)
        except (OSError, subprocess.SubprocessError, ValueError):
            return ""
        return r.stdout.strip().lower() if r.returncode == 0 else ""
    try:
        return socket.gethostname().lower()
    except OSError:
        return ""


def _texts(v: Any) -> Optional[List[str]]:
    return v if isinstance(v, list) and all(isinstance(x, str) for x in v) else None


def node_approvals(raw: Any) -> Optional[List[str]]:
    """This node's approvals in the file from before per-node files (`pins_path`), or None when
    they cannot be read (nothing is then approved): its list under `[approved_on]` (by node
    name), else the one list (`[programs] approved`). Never another node's list: an unusable
    list of this node's, or no node name, approves nothing."""
    host = node_name().lower()
    if not isinstance(raw, dict) or not host:
        return None
    on = raw.get("approved_on", {})
    if not isinstance(on, dict):
        return None
    mine = [k for k in on if isinstance(k, str) and k.lower() == host]
    if mine:
        return _texts(on[mine[0]]) if len(mine) == 1 else None
    progs = raw.get("programs", {})
    return _texts(progs.get("approved", [])) if isinstance(progs, dict) else None


def this_node_approvals(env: Optional[dict] = None) -> Optional[List[str]]:
    """This node's approvals, or None when they cannot be read (nothing is then approved): its
    own pins file's list; with no file yet, its list in the file from before (read only). So a
    node's file is never removed to recover it (an approval it replaced would come back): one
    that cannot be read is repaired, or else replaced with an empty file, which approves
    nothing."""
    path = node_file(env)
    if not path:
        return None
    state, raw = _parse(path)
    if state == "ok":
        progs = raw.get("programs", {})
        return _texts(progs.get("approved", [])) if isinstance(progs, dict) else None
    if state == "bad":
        return None
    try:
        _node_files(env)
    except OSError:  # the nodes' folder is there and cannot be listed: not "no file yet"
        return None
    state, raw = _parse(pins_path(env), follow=True)
    return [] if state == "none" else node_approvals(raw) if state == "ok" else None


def read_approved(env: Optional[dict] = None) -> List[str]:
    """This node's approvals (`this_node_approvals`); none when they cannot be read."""
    return this_node_approvals(env) or []


def unapproved(cfg: config.Config, env: Optional[dict] = None,
               path: Optional[str] = None, files: Optional[Sequence[str]] = None) -> List[str]:
    """The listed programs that differ from what the operator approved (empty without a list).
    A program too large to check, or one that cannot be read, is never approved."""
    if not cfg.command_lists:
        return []
    have = set(read_approved(env))
    return [r.split("  ", 1)[1] for r in program_record(cfg, path, files)
            if r not in have or r.startswith(("too-many  ", "unreadable  ", "linked  "))]


def describe(cfg: config.Config, env: Optional[dict] = None,
             records: Optional[Sequence[str]] = None) -> List[str]:
    """The listed programs as `pin` and `doctor` show them: each marked (new), (changed),
    (not installed) or (folder too large to check). `records`: a scan already made
    (`program_record`), so what is shown is what is then approved."""
    have = read_approved(env)
    by_path = {r.split("  ", 1)[1]: r for r in have}
    out = []
    for r in (program_record(cfg) if records is None else records):
        kind, path = r.split("  ", 1)
        if kind == "too-many":
            mark = "  (folder too large to check: list fewer files)"
        elif kind == "missing":
            mark = "  (not installed)"
        elif kind == "linked":
            mark = "  (a link: never runs; list it by its name, or list its folder)"
        elif kind == "unreadable":
            mark = "  (cannot be read: never approved)"
        elif r in have:
            mark = ""
        elif path in by_path:
            mark = "  (changed)"
        else:
            mark = "  (new)"
        out.append(_shown_path(path) + mark)
    return out


def _shown_path(path: str) -> str:
    """A path as `pin`, `setup` and `doctor` print it: control characters written as `\\xNN`, so
    a file name cannot steer the terminal or look like another path."""
    import re
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", lambda m: "\\x%02x" % ord(m.group()), path)


def node_view(env: Optional[dict] = None) -> bytes:
    """What the pins decide on this node, for the broker's config fingerprint: the pinned
    folders (of every node), this node's approvals and which pins files cannot be read. Another
    node's pin changes it only when it changes the pinned folders."""
    import json
    pinned, bad = pins_view(env)
    return json.dumps([pinned, this_node_approvals(env), bad]).encode()


def pins_readable(env: Optional[dict] = None) -> bool:
    return not unreadable_pins(env)


# why a node cannot pin, and approves nothing (`node_file` is "")
NAMELESS = ("this node has no name to keep its pins under (its host name is empty or not a "
            "plain name; on a Mac, set one in System Settings > General > Sharing > Local "
            "hostname)")

# write_pins' `seen` when no list was shown first: the pins file is read at the write
READ_NOW = object()


def _read_for_write(path: str) -> Any:
    """This node's pins file, parsed for a rewrite: {} when there is none. One that is there and
    cannot be read refuses (safeio.CheckFailed): a rewrite would drop this node's approvals and
    pinned folders."""
    from phiward import safeio
    state, raw = _parse(path)  # the same verdict as a load's, never a second reader
    if state == "none":
        return {}
    if raw == LINK:  # an editor would show the good file it leads to: never "repair it"
        raise safeio.CheckFailed(f"{path} is {LINK} (a file of yours, not a link), then run "
                                 "`phiward pin` again")
    if state == "bad":  # refused, never taken for an empty file
        raise safeio.CheckFailed(
            f"{path} cannot be read ({raw}). Repair it (an editor shows what it holds), then "
            "run `phiward pin` again. Only if it cannot be repaired, replace it with an empty "
            "file, add the folders you know it pinned to a `[pinned] derived` list there by "
            "hand (`phiward pin` adds back only the folders it finds), and run `phiward pin` "
            "again at once: until then this node approves nothing")
    return raw


def _readable(path: str) -> str:
    """replace_checked's check of a new pins file: its readers read it (the same parse and size
    limit), or why not."""
    from phiward import _toml
    try:
        _toml.load_file(path, follow=False)
    except Exception as exc:  # noqa: BLE001
        return (f"the new pins file would not be readable ({exc}): list fewer folders or "
                "programs, then run `phiward pin` again")
    return ""


LOCK_WAIT = 30.0  # seconds a pin waits for another pin of this node to finish
# the node's own disk, the same for every shell (never $TMPDIR or $XDG_RUNTIME_DIR, which two
# shells of one user may set apart): a home folder on NFS or Lustre may not lock at all
LOCK_ROOT = "/tmp"


def _lock_folder() -> Tuple[str, int]:
    """This user's private folder for pin locks, `LOCK_ROOT/phiward-<uid>`, made if missing,
    and an open handle on it (no link, the user's own, no access for others)."""
    from phiward import safeio
    folder = os.path.join(LOCK_ROOT, f"phiward-{os.getuid()}")
    try:
        os.mkdir(folder, 0o700)
    except FileExistsError:
        pass
    except OSError as exc:
        raise safeio.CheckFailed(f"the folder {folder} for this node's pin lock cannot be "
                                 f"made ({exc})") from exc
    import stat
    other = "belongs to another user: ask the node's administrator to remove it"
    try:
        dfd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        try:
            st = os.lstat(folder)
        except OSError:
            st = None
        why = ("is not a folder: remove it" if st is None or not stat.S_ISDIR(st.st_mode)
               else other if st.st_uid != os.getuid()
               else f"cannot be opened ({exc.strerror}): remove it")
        raise safeio.CheckFailed(f"{folder} (this node's pin lock) {why}, then run "
                                 "`phiward pin` again") from exc
    try:
        st = os.fstat(dfd)
        why = (other if st.st_uid != os.getuid() else
               "is open to other users: remove it" if st.st_mode & 0o077 else "")
        if why:
            raise safeio.CheckFailed(f"{folder} (this node's pin lock) {why}, then run "
                                     "`phiward pin` again")
    except BaseException:
        os.close(dfd)
        raise
    return folder, dfd


def _wait_lock(fd: int, lock: str) -> None:
    """Take the lock on `fd`, waiting at most LOCK_WAIT seconds for another pin."""
    import errno
    import fcntl
    import time
    from phiward import safeio
    end = time.monotonic() + LOCK_WAIT
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError as exc:
            if exc.errno not in (errno.EWOULDBLOCK, errno.EAGAIN):
                raise safeio.CheckFailed(f"the lock {lock} cannot be taken ({exc}), and a "
                                         "pin does not write without a lock") from exc
            if time.monotonic() >= end:
                raise safeio.CheckFailed(
                    f"another `phiward pin` or setup on this node still holds the lock "
                    f"{lock} after {LOCK_WAIT:g} s: let it finish, then run `phiward pin` "
                    "again") from exc
            time.sleep(0.1)


@contextlib.contextmanager
def _locked(path: str) -> Iterator[None]:
    """Hold the lock of this node's pins file while a pin reads and replaces it, so two pins
    on one node (from two repos, or setup) never drop what the other wrote. The lock is on the
    node's own disk (`_lock_folder`), one per pins file. Fail closed: a lock that cannot be
    had, or is still held after LOCK_WAIT seconds, refuses the pin (safeio.CheckFailed)
    rather than write unlocked."""
    import hashlib
    import stat
    from phiward import safeio
    # the bytes on disk (os.fsencode undoes the decoding the locale did), so writers under any
    # locale take the same lock for the same file, also when a byte is not UTF-8
    key = hashlib.sha256(os.fsencode(os.path.realpath(path)))
    name = f"pins-{key.hexdigest()[:16]}.lock"
    folder, dfd = _lock_folder()
    lock = os.path.join(folder, name)
    fd = -1
    try:
        try:
            fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600,
                         dir_fd=dfd)
        except OSError as exc:
            raise safeio.CheckFailed(f"the lock file {lock} cannot be opened ({exc})") from exc
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            raise safeio.CheckFailed(f"the lock file {lock} is not a plain file of yours: "
                                     "remove it, then run `phiward pin` again")
        _wait_lock(fd, lock)
        yield
    finally:
        try:
            if fd >= 0:
                os.close(fd)  # releases the lock
        finally:
            os.close(dfd)


def write_pins(cfg: config.Config, env: Optional[dict] = None, add: Sequence[str] = (),
               drop: Sequence[str] = (), approve: bool = True,
               programs: Optional[Sequence[str]] = None, seen: Any = READ_NOW) -> int:
    """Write this node's own pins file (`node_file`; no other node writes it, so pins on two
    nodes never undo each other): the folders found now and pinned here before, plus `add`,
    minus `drop`, and this node's approvals. `programs`: the scan the operator was shown,
    approved as it is (no new scan); without it, a scan now; `approve=False`: the approvals
    made before (with no file yet, those of the file from before). `seen`: the file as it was
    when its list was shown (`safeio.snapshot`; READ_NOW: read it here); a file that changed
    since (another `pin` or setup wrote it) is not replaced (safeio.Changed). A node with no
    name, a pins file of its own that cannot be read, approvals to keep that cannot be read
    (`approve=False`), or a new one its readers would not read
    (past their size limit) is not written (safeio.CheckFailed); nor is one whose lock this pin
    cannot get (`_locked`: another pin on this node is writing it, or no lock can be had)."""
    import stat
    from phiward import safeio
    path = node_file(env)
    if not path:
        raise safeio.CheckFailed(NAMELESS)
    folder = pins_folder(env)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    st = os.lstat(folder)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        raise safeio.CheckFailed(f"{folder} is not a folder of yours: make it a plain folder "
                                 "of yours (a link there: put the folder it leads to in its "
                                 "place), then run `phiward pin` again")
    with _locked(path):
        _write_locked(cfg, env, path, add, drop, approve, programs, seen)
    return 0


def _write_locked(cfg: config.Config, env: Optional[dict], path: str, add: Sequence[str],
                  drop: Sequence[str], approve: bool, programs: Optional[Sequence[str]],
                  seen: Any) -> None:
    """write_pins, under the lock of this node's pins file."""
    from phiward import safeio
    from phiward.setup_cmd import _value
    raw = _read_for_write(path)
    items = sorted((set(pinnable(cfg)) | set(_derived(raw)) | set(add)) - set(drop))
    if approve:
        approved = program_record(cfg) if programs is None else list(programs)
    else:  # kept as they are: ones that cannot be read are never written as none
        approved = this_node_approvals(env)
        if approved is None:
            raise safeio.CheckFailed(
                "the approvals this node made before cannot be read (in "
                f"{path if os.path.lexists(path) else pins_path(env)}), and writing none "
                "would drop them: run `phiward pin`, which approves the programs again")
    text = (f"# Pinned on node {node_name().lower()} by `phiward pin` (the agent cannot write "
            "this file);\n# each node writes only its own file in this folder.\n\n"
            "# Derived protected folders: every load, on every node, protects these as well as "
            "what it finds.\n"
            f"[pinned]\nderived = {_value(items)}\n\n"
            "# The programs [broker] commands allows on this node: the broker runs no listed "
            "program\n# whose content differs.\n"
            f"[programs]\napproved = {_value(sorted(set(approved)))}\n")
    safeio.replace_checked(path, safeio.snapshot(path) if seen is READ_NOW else seen, text,
                           check=_readable)


def main(argv: List[str], fin: Optional[TextIO] = None, fout: Optional[TextIO] = None) -> int:
    fin = sys.stdin if fin is None else fin
    fout = sys.stdout if fout is None else fout
    if argv[:1] in (["-h"], ["--help"]):
        fout.write(USAGE + "\n" + (__doc__ or ""))
        return 0
    if argv:
        sys.stderr.write(USAGE)
        return 2
    try:
        tty = fin.isatty() and fout.isatty()
    except (AttributeError, ValueError):
        tty = False
    if not tty:
        sys.stderr.write("phiward pin asks for a yes: run it in your own terminal, not "
                         "through an agent tool. Nothing was written.\n")
        return 2
    cfg = config.load(os.getcwd())
    if cfg.problem:
        fout.write(f"pin refused: the config cannot be used: {cfg.problem}\n")
        return 3
    from phiward import safeio
    path = node_file()
    if not path:
        fout.write(f"pin refused: {NAMELESS}. Nothing was written.\n")
        return 3
    node = node_name().lower()
    try:  # what is shown is what the write replaces
        seen = safeio.snapshot(path)
    except OSError as exc:
        fout.write(f"pin refused: {path} is not a plain file of yours ({exc}); replace it "
                   "with an empty file of yours, then run `phiward pin` again\n")
        return 3
    try:  # a file there that cannot be read: never shown, nor rewritten, as an empty one
        mine = set(_derived(_read_for_write(path)))
    except safeio.CheckFailed as exc:
        fout.write(f"pin refused: {exc}. Nothing was written.\n")
        return 3
    found = set(pinnable(cfg))
    items = sorted(found | mine)
    fout.write(f"Derived protected folders to pin on {node} ({len(items)}):\n")
    for k, d in enumerate(items, 1):
        mark = "" if d in found else "   (pinned before, not found now)"
        fout.write(f"  {k}. {d}{mark}\n")
    elsewhere = sorted(set(read_pins()) - set(items))
    if elsewhere:  # never dropped from here: another node's file, or the file from before
        fout.write(f"Also pinned by other nodes, or in {pins_path()} ({len(elsewhere)}; kept: "
                   "drop them with `phiward pin` on the node that pinned them, or edit that "
                   "file by hand):\n")
        for d in elsewhere:
            fout.write(f"     {d}\n")
    fout.write("Numbers to drop (for example 2 5), or an empty line to keep all: ")
    fout.flush()
    drop: List[str] = []
    for w in fin.readline().split():
        if w.isdigit() and 1 <= int(w) <= len(items):
            drop.append(items[int(w) - 1])
    fout.write(project_list_note(cfg))
    progs = program_record(cfg)  # one scan: what is shown is what is approved
    if progs:
        lines = describe(cfg, records=progs)
        missing = sum(1 for x in lines if x.endswith("(not installed)"))
        fout.write(f"Programs of [broker] commands to approve on {node} as they are now "
                   f"({len(lines) - missing} found, {missing} not installed here):\n")
        for line in lines:
            if not line.endswith("(not installed)"):
                fout.write(f"  {line}\n")
    fout.write(f"Write {len(items) - len(drop)} pin(s)" + (" and the programs" if progs else "")
               + f" to {path}? [y/N] ")
    fout.flush()
    if fin.readline().strip().lower() not in ("y", "yes"):
        fout.write("Nothing was written.\n")
        return 1
    try:
        write_pins(cfg, drop=drop, programs=progs, seen=seen)
    except safeio.NoHardLinks as exc:
        fout.write(f"pin refused: {exc} Then run `phiward pin` again.\n")
        return 3
    except safeio.CheckFailed as exc:
        fout.write(f"pin refused: {exc}. Nothing was written.\n")
        return 3
    except safeio.Changed:
        fout.write(f"pin refused: {path} changed since it was shown (another `phiward pin` "
                   "or setup wrote it). Nothing was written; run `phiward pin` again.\n")
        return 3
    from phiward import broker
    fout.write(f"Pinned on {node}. Restart the broker so it uses them: "
               f"{broker.restart_hint()}.\n")
    return 0
