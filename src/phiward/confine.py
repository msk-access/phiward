"""Kernel confinement: the boundary that the command text cannot give.

The gateway's profile, built for two backends (macOS Seatbelt via `sandbox-exec`, Linux
bubblewrap); `launch` (Mode B) builds its own from the same parts. The agent's shell is confined
by Claude Code's sandbox, not here.
- GATEWAY: the protected roots can be read; writes go only to the user's protected roots, a
  scratch folder and the folders the operator granted; no network unless granted; no channel to
  other processes (macOS: no mach-lookup, IPC, notifications or signals out; Linux: new IPC, PID
  and network namespaces, a seccomp filter, Landlock). Only the broker starts it.

On Linux the gateway needs Landlock ABI 2 or later as its second write layer; without it the
gateway refuses to run. No backend (Windows, or bubblewrap missing or blocked) raises
ConfineError. Callers fail closed.
"""

import errno
import os
import platform
import re
import secrets
import shutil
import stat
import struct
import subprocess
import sys
import time
from typing import Dict, List, Optional, Sequence, Tuple

from phiward import pathid, pathmatch

SANDBOX_EXEC = "/usr/bin/sandbox-exec"


class ConfineError(Exception):
    pass


# phiward's own bubblewrap: the system's only. A PATH entry (a conda env, a project's
# .venv/bin) must not choose what confines the gateway (plan 3.1; Claude Code's own bwrap is
# the first on its PATH, which phiward judges instead)
SYSTEM_BIN = "/usr/bin:/bin"


def system_bwrap() -> Optional[str]:
    """The system's bubblewrap, by its full path, or None: never one found on PATH, never a
    bare name."""
    return shutil.which("bwrap", path=SYSTEM_BIN)


def backend() -> Optional[str]:
    if sys.platform == "darwin" and os.path.exists(SANDBOX_EXEC):
        return "seatbelt"
    if sys.platform.startswith("linux") and system_bwrap():
        return "bwrap"
    return None


def _spellings(paths_: Sequence[str]) -> List[str]:
    """Each path as written, with its symlinks resolved, and in canonical spelling (pathid: a
    root written through the /System/Volumes/Data firmlink is denied on its normal path too),
    without duplicates."""
    from phiward import pathid
    out: List[str] = []
    for p in paths_:
        for v in pathid.spellings(p):
            if v not in out:
                out.append(v)
    return out


def _mount_point(path: str) -> str:
    """`path` with the links in its folder resolved, its last part kept as written: where
    bubblewrap can mount over it (it cannot make a mount point through a link)."""
    return os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))


def _ancestors(paths_: Sequence[str]) -> List[str]:
    """Every folder above each path (both spellings), shallowest first, without "/"."""
    out: List[str] = []
    for p in _spellings(paths_):
        d = os.path.dirname(p)
        while d and d != "/":
            if d not in out:
                out.append(d)
            d = os.path.dirname(d)
    return sorted(out, key=lambda x: x.count("/"))


def _pattern_matches(patterns: Sequence[str]) -> List[str]:
    out: List[str] = []
    for p in patterns:
        out.extend(pathmatch.matches(p))  # dot-names too, never through a link
    return out


def gateway_places(writable: Sequence[str], patterns: Sequence[str]) -> List[str]:
    """The folders the gateway may write, never through a link:
    each `writable` folder exactly as given, which must still be a real folder (else
    ConfineError: the caller resolved it, and a link put on its path since then is refused),
    and each match of a pattern that is a real folder (a match that is a link is skipped)."""
    out: List[str] = []
    for w in writable:
        n = os.path.normpath(w)
        if not os.path.isdir(n) or os.path.realpath(n) != n:
            raise ConfineError("a write place is no longer a real folder (a link is on its "
                               "path); nothing runs")
        if n not in out:
            out.append(n)
    for m in _pattern_matches(patterns):
        n = os.path.normpath(m)
        if os.path.isdir(n) and os.path.realpath(n) == n and n not in out:
            out.append(n)
    return out


def _pattern_spellings(patterns: Sequence[str]) -> List[str]:
    """Each pattern as written and with its literal leading part resolved (/tmp ->
    /private/tmp on macOS): Seatbelt matches the resolved path."""
    from phiward.paths import _realpath_prefix
    out: List[str] = []
    for p in patterns:
        for v in (os.path.normpath(p), _realpath_prefix(p)):
            if v not in out:
                out.append(v)
    return out


def _pattern_prefix(pattern: str) -> str:
    """The folder part of a glob pattern before its first wildcard."""
    head = pattern.split("*", 1)[0].split("?", 1)[0].split("[", 1)[0]
    return head if head.endswith("/") else os.path.dirname(head)


# -- Seatbelt -----------------------------------------------------------------------------------

def _sb_str(p: str) -> str:
    return '"' + p.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _sb_regex_for_pattern(pattern: str) -> str:
    """A Seatbelt regex for a glob pattern (the shared meaning: pathmatch), matching the
    pattern and everything below it."""
    return '#"' + pathmatch.regex(pattern).replace('"', '\\"') + '(/.*)?$"'


def _sb_paths(roots: Sequence[str], patterns: Sequence[str]) -> List[str]:
    rules = [f"(subpath {_sb_str(r)})" for r in _spellings(roots)]
    rules += [f"(regex {_sb_regex_for_pattern(p)})" for p in _spellings(patterns)]
    return rules


_DEVICES = ("/dev/null", "/dev/zero", "/dev/dtracehelper", "/dev/stdout", "/dev/stderr")
# DNS, only with the network grant (Codex keeps a list of the same kind)
_NET_SERVICES = ("com.apple.dnssd.service", "com.apple.SystemConfiguration.configd",
                 "com.apple.SystemConfiguration.DNSConfiguration")
# user and group lookups (getpwuid): ssh refuses to start without the operator's user name
# ("No user exists for uid", found in a first run on HPC)
_USER_SERVICES = ("com.apple.system.opendirectoryd.libinfo",
                  "com.apple.system.DirectoryService.libinfo_v1",
                  "com.apple.system.opendirectoryd.membership")


# what Claude Code reads from a folder, besides its settings folder: instructions (CLAUDE.md
# and CLAUDE.local.md at launch and on demand below the working folder, AGENTS.md when there is
# no CLAUDE.md) and project MCP servers. A gateway command may not write them in a write place
CLAUDE_READS = (".claude", "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".mcp.json")
# and what git reads from a folder (a `.git` folder, or a `.git` file that names one): its config
# and hooks run commands when git merely looks at the folder (`git status`, a shell prompt, an
# editor). A gateway command may not write any of them; a copy or a pull delivers none
GATEWAY_READ_ONLY = CLAUDE_READS + (".git",)


def seatbelt_gateway_profile(writable: Sequence[str], patterns: Sequence[str], net: bool,
                             deny_read: Sequence[str] = (), socket: str = "",
                             allow_read: Sequence[str] = (), lookups: bool = False) -> str:
    """`socket`: no network at all except a connection to that one unix socket (the operator's
    shared SSH connection); `net` is then ignored. `lookups`: no network at all, but user and
    group lookups (`ssh -G` asked by the broker)."""
    # the places as resolved; a pattern rule matches the resolved path of each write, so a link
    # under a pattern does not carry a write elsewhere
    allow = [f"(subpath {_sb_str(w)})" for w in gateway_places(writable, [])]
    allow += [f"(regex {_sb_regex_for_pattern(p)})" for p in _pattern_spellings(patterns)]
    allow += [f"(literal {_sb_str(d)})" for d in _DEVICES]
    profile = "(version 1)(allow default)"
    profile += "(deny file-write* (require-not (require-any " + " ".join(allow) + ")))"
    # no write to Claude Code's settings, instructions or MCP servers, or to a `.git`, even
    # inside a write place, at any depth, made before or not: a write place may hold a project,
    # and Claude Code and git read them from a folder (settings can turn the guards off; git
    # runs what its config and hooks name)
    names = "|".join(re.escape(n) for n in GATEWAY_READ_ONLY)
    profile += f'(deny file-write* (regex #"/({names})(/.*)?$"))'
    if deny_read:
        profile += "(deny file-read* file-write* " + " ".join(
            f"(subpath {_sb_str(p)})" for p in _spellings(list(deny_read))) + ")"
    # Kerberos ticket caches in the temp folders, by name: made at any time, never listed
    profile += '(deny file-read* file-write* (regex #"^/private/(var/)?tmp/krb5cc[^/]*"))'
    if allow_read:  # single files the request needs back (the operator's ssh config)
        profile += "(allow file-read* " + " ".join(
            f"(literal {_sb_str(p)})" for p in _spellings(list(allow_read))) + ")"
    # Seatbelt matches the resolved path (/tmp is /private/tmp): every spelling of the socket
    profile += "(deny mach-lookup)(deny ipc-posix*)(deny ipc-sysv*)"
    profile += "(deny darwin-notification-post)(deny distributed-notification-post)"
    profile += "(deny file-mount)(deny job-creation)"
    profile += "(deny signal (require-not (target same-sandbox)))"
    profile += "(deny process-info* (require-not (target same-sandbox)))"
    if socket or lookups:
        profile += "(allow mach-lookup " + " ".join(
            f"(global-name {_sb_str(m)})" for m in _USER_SERVICES) + ")"
    if lookups:
        profile += "(deny network*)"
    elif socket:
        # connecting needs only network-outbound: no file right on the socket, so a request
        # cannot remove or replace the operator's socket
        profile += "(deny network*)"
        profile += "(allow network-outbound " + " ".join(
            f"(remote unix-socket (path-literal {_sb_str(p)}))" for p in _spellings([socket])) + ")"
    elif net:
        profile += "(allow mach-lookup " + " ".join(
            f"(global-name {_sb_str(s)})" for s in _NET_SERVICES) + ")"
        # the network, but no unix socket: an SSH agent's or a shared connection's would log
        # in to HPC as the operator; name lookups go through mDNSResponder
        profile += "(deny network-outbound (remote unix-socket))"
        profile += ('(allow network-outbound (remote unix-socket '
                    '(subpath "/private/var/run/mDNSResponder")))')
    else:
        profile += "(deny network*)"  # also unix socket connects
    return profile


# -- bubblewrap, seccomp and Landlock -----------------------------------------------------------

_BWRAP_BASE = ["--dev", "/dev", "--proc", "/proc", "--unshare-pid", "--die-with-parent"]


def open_place(path: str) -> int:
    """An O_PATH descriptor of the folder `path`, reached part by part without following a
    link. bwrap reads the folder's current name back from it and binds that name; the helper
    confirms inside the view that the mount at that name is this folder."""
    flags = os.O_PATH | os.O_NOFOLLOW | os.O_DIRECTORY | os.O_CLOEXEC  # type: ignore[attr-defined]
    fd = os.open("/", flags)
    try:
        for part in [p for p in path.split("/") if p]:
            nxt = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = nxt
    except OSError:
        os.close(fd)
        raise ConfineError("a write place is no longer a real folder (a link is on its path); "
                           "nothing runs")
    return fd


def _source_stat(path: str) -> os.stat_result:
    """The stat of what is at `path` itself, a link not followed, its folder reached part by
    part without following a link: the identity a read-only bind must show inside the view. A
    link here does not match what bwrap mounts through it, so the helper stops the start."""
    try:
        fd = open_place(os.path.dirname(path) or "/")
    except ConfineError:
        raise ConfineError("a file the request binds is reached through a link; nothing runs")
    try:
        return os.stat(os.path.basename(path), dir_fd=fd, follow_symlinks=False)
    except OSError:
        raise ConfineError("a file the request binds is no longer there; nothing runs")
    finally:
        os.close(fd)


def bwrap_gateway_args(writable: Sequence[str], patterns: Sequence[str], net: bool,
                       fds: Optional[Dict[str, int]] = None,
                       deny_read: Sequence[str] = (), socket: str = "",
                       allow_read: Sequence[str] = (),
                       checks: Optional[List[Tuple[str, str, str, str]]] = None,
                       places: Optional[Sequence[str]] = None,
                       lookups: bool = False,
                       binds: Sequence[Tuple[str, str]] = ()) -> List[str]:
    """`fds` maps each place to a descriptor from open_place; each place is bound from its
    descriptor (/proc/self/fd/N), never by its path. `places`: the places the caller listed
    (and opened), so they are listed once; else gateway_places. `checks`, when given, gets one
    (destination, kind, source, place) for each bind with a host source: kind `w` a place, `r`
    read only; `place` is the place an entry of GATEWAY_READ_ONLY is in. The helper checks each one
    inside before the command runs. `lookups`: no network and no unix socket at all (seccomp);
    user lookups come from the files in `binds` ((source, destination) pairs, read only)."""
    found: List[Tuple[str, str, str, str]] = [] if checks is None else checks
    args = ["--ro-bind", "/", "/"] + _BWRAP_BASE + [
        "--unshare-ipc", "--new-session"]
    if socket:
        # fresh, empty folders where sockets usually live (an SSH agent's, X11's, other shared
        # connections'): masking by name misses a socket that was renamed after it was bound,
        # as OpenSSH's own master does; the places are bound back below
        home = os.environ.get("HOME", "")
        for d in ("/tmp", "/var/tmp") + ((home,) if home.startswith("/") and home != "/" else ()):
            if os.path.isdir(d):
                args += ["--tmpfs", d]
    # no empty /tmp: it would hide a request folder (or a root) under /tmp, and bubblewrap would
    # then run the command in $HOME without a word. The host /tmp stays
    # read-only, like all of /; the command's TMPDIR is its private scratch folder.
    # shallowest first: a bind is recursive, so a folder bound after a place inside it would
    # cover that place
    places = sorted(gateway_places(writable, patterns) if places is None else places,
                    key=lambda p: p.count("/"))
    for w in places:
        src = f"/proc/self/fd/{fds[w]}" if fds and w in fds else w
        args += ["--bind", src, w]
        found.append((w, "w", w, ""))
    # what Claude Code and git read from a folder, directly in a write place, stays read-only;
    # a new one, or one deeper down, can still be made (docs/threat-model.md). A `.git` may be a
    # folder or a file (`gitdir: ...`)
    for w in places:
        for name in GATEWAY_READ_ONLY:
            c = os.path.join(w, name)
            if os.path.islink(c):
                continue
            if (os.path.isdir(c) if name == ".claude" else
                    os.path.isfile(c) or (name == ".git" and os.path.isdir(c))):
                args += ["--ro-bind", c, c]
                found.append((c, "r", c, w))
    # what the command may not read (credentials, traces): masked last, over every bind, each at
    # its real place (bubblewrap cannot make a mount point through a link: /var/run -> /run)
    masked: List[str] = []
    for p in _spellings(list(deny_read)):
        p = _mount_point(p)
        if p in masked:
            continue
        masked.append(p)
        if os.path.isdir(p) and not os.path.islink(p):
            args += ["--tmpfs", p]
        elif os.path.lexists(p) and not os.path.islink(p):
            args += ["--ro-bind", "/dev/null", p]
    hidden = [os.path.realpath(h) for h in deny_read]
    for p in allow_read:
        # the resolved file, unless it is hidden, bound at the name. A name that is itself a
        # link cannot be bound: bwrap fails to mount at a link (the start stops)
        real = os.path.realpath(p)
        if os.path.isfile(real) and not any(real == h or real.startswith(h + "/") for h in hidden):
            args += ["--ro-bind", real, _mount_point(p)]
            found.append((_mount_point(p), "r", real, ""))
    for src, dest in binds:
        args += ["--ro-bind", src, dest]
        found.append((dest, "r", src, ""))
    if socket:
        # every other socket that has a path (an SSH agent's, X11's, another shared
        # connection's) is masked: a read-only bind does not stop a connect;
        # then the one socket, bound back over the masks; and no network besides it
        for s in _path_sockets():
            if s != socket and os.path.lexists(s) and not any(
                    s == d or s.startswith(d + "/") for d in ("/tmp", "/var/tmp")):
                args += ["--ro-bind", "/dev/null", s]
        args += ["--bind", socket, LINUX_SOCKET, "--unshare-net"]
        found.append((LINUX_SOCKET, "r", socket, ""))
    elif lookups or not net:
        args.append("--unshare-net")
    return args


# `phiward launch` gives the session a network namespace of its own (bwrap --unshare-net)
NETNS_SYSCTL = "/proc/sys/user/max_net_namespaces"


def net_namespace_problem(bwrap: str, sysctl: str = "", run=None, probe: bool = True) -> str:
    """Why bubblewrap cannot give a session a network namespace of its own here, or "". The
    sysctl first (0 turns them off), then (with `probe`: doctor) one bwrap with --unshare-net
    that runs nothing. `launch` reads only the sysctl: any other failure is bwrap's own, at the
    start, and nothing runs."""
    path = sysctl or NETNS_SYSCTL
    try:
        with open(path, encoding="ascii") as fh:
            if fh.read().strip() == "0":
                return f"user.max_net_namespaces is 0 ({path}), so there are none"
    except (OSError, ValueError):
        pass
    if not probe:
        return ""
    run = run or subprocess.run
    try:
        r = run([bwrap, "--ro-bind", "/", "/", "--unshare-net", "--", "/bin/true"],
                capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"bwrap --unshare-net cannot run ({exc})"
    if r.returncode != 0:
        lines = (r.stderr or "").strip().splitlines()
        return "bwrap --unshare-net fails: " + (lines[-1] if lines else f"exit {r.returncode}")
    return ""


# where the shared connection's socket appears inside a Linux request: a fixed
# name in a fresh /tmp, so no other socket in /tmp, /var/tmp or the home folder is reachable
LINUX_SOCKET = "/tmp/phiward-cm"

# system name-service sockets stay reachable (user and group lookups: sssd, nscd)
_NSS_SOCKETS = ("/var/lib/sss/pipes", "/var/run/nscd", "/run/nscd", "/run/systemd/userdb")


def _path_sockets() -> List[str]:
    """Unix sockets that have a path (from /proc/net/unix; the path is the rest of the line after
    seven fields, so it may hold spaces), name-service sockets aside."""
    out: List[str] = []
    try:
        with open("/proc/net/unix", encoding="utf-8", errors="replace") as fh:
            next(fh, None)
            for line in fh:
                parts = line.rstrip("\n").split(None, 7)
                if len(parts) == 8 and parts[7].startswith("/"):
                    p = parts[7]
                    if not any(p == n or p.startswith(n + "/") for n in _NSS_SOCKETS) and \
                            p not in out:
                        out.append(p)
    except OSError:
        pass
    return out


# Syscalls the gateway may not make (seccomp). Numbers per architecture.
_AUDIT_ARCH = {"x86_64": 0xC000003E, "aarch64": 0xC00000B7}
_DENY = {  # name: (x86_64, aarch64)
    "ptrace": (101, 117), "process_vm_readv": (310, 270), "process_vm_writev": (311, 271),
    "unshare": (272, 97), "setns": (308, 268), "mount": (165, 40), "umount2": (166, 39),
    "pivot_root": (155, 41), "io_uring_setup": (425, 425), "io_uring_enter": (426, 426),
    "io_uring_register": (427, 427), "open_tree": (428, 428), "move_mount": (429, 429),
    "fsopen": (430, 430), "fsconfig": (431, 431), "fsmount": (432, 432), "fspick": (433, 433),
    "mount_setattr": (442, 442), "bpf": (321, 280), "perf_event_open": (298, 241),
    "userfaultfd": (323, 282), "keyctl": (250, 219), "add_key": (248, 217),
    "request_key": (249, 218),
    # a copy of another process's descriptor (ssh's output, for a `Match exec` it runs)
    "pidfd_getfd": (438, 438),
}
_SOCKET = (41, 198)
_CLONE3 = (435, 435)
_AF_UNIX = 1
_EPERM, _ENOSYS = 1, 38


def _machine() -> str:
    m = platform.machine().lower()
    return {"amd64": "x86_64", "arm64": "aarch64"}.get(m, m)


def seccomp_program(machine: Optional[str] = None, unix: bool = False) -> bytes:
    """A classic BPF program for bwrap's --seccomp: deny the syscalls in _DENY (EPERM), make
    clone3 fail with ENOSYS (the C library then uses clone), and deny socket(AF_UNIX) unless
    `unix` (the shared-connection ssh, which runs with no network and one socket bound in)."""
    machine = machine or _machine()
    if machine not in _AUDIT_ARCH:
        raise ConfineError(f"no seccomp filter for the {machine} architecture")
    col = 0 if machine == "x86_64" else 1
    allow, kill = 0x7FFF0000, 0x80000000
    eperm, enosys = 0x00050000 | _EPERM, 0x00050000 | _ENOSYS
    ld, jeq, jge, ret = 0x20, 0x15, 0x35, 0x06
    prog: List[Tuple[int, int, int, int]] = [(ld, 0, 0, 4), (jeq, 1, 0, _AUDIT_ARCH[machine]),
                                             (ret, 0, 0, kill), (ld, 0, 0, 0)]
    if machine == "x86_64":
        prog += [(jge, 0, 1, 0x40000000), (ret, 0, 0, eperm)]  # the x32 ABI
    for nums in _DENY.values():
        prog += [(jeq, 0, 1, nums[col]), (ret, 0, 0, eperm)]
    prog += [(jeq, 0, 1, _CLONE3[col]), (ret, 0, 0, enosys)]
    if not unix:
        prog += [(jeq, 0, 3, _SOCKET[col]), (ld, 0, 0, 16), (jeq, 0, 1, _AF_UNIX),
                 (ret, 0, 0, eperm)]
    prog += [(ret, 0, 0, allow)]
    return b"".join(struct.pack("<HBBI", *ins) for ins in prog)


def _landlock_code(ret: int, err: int) -> str:
    """Why the gateway cannot run, from landlock_create_ruleset(NULL, 0, VERSION): "none"
    (ENOSYS: no Landlock here, or a seccomp filter hides it), "off" (EOPNOTSUPP: turned off at
    boot, `lsm=`), "old" (ABI 1; the helper needs 2), or "" (ABI 2 or later, or a result it
    cannot read: it claims nothing, and the helper still decides)."""
    if ret == 1:
        return "old"
    if ret < 0 and err == errno.ENOSYS:
        return "none"
    if ret < 0 and err == errno.EOPNOTSUPP:
        return "off"
    return ""


def landlock_problem() -> str:
    """The broker's own Landlock code (`_landlock_code`); "" off Linux, where the gateway is
    Seatbelt (platform.system(), never sys.platform, which tests change), and "" where 444 may
    be another call (the gateway's seccomp filter knows no such architecture, so it refuses)."""
    if platform.system() != "Linux" or _machine() not in _AUDIT_ARCH:
        return ""
    import ctypes
    try:
        libc = ctypes.CDLL(None, use_errno=True)
    except OSError:
        return ""
    libc.syscall.restype = ctypes.c_long
    ret = libc.syscall(444, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
    return _landlock_code(ret, ctypes.get_errno())


# the helper's refusal below Landlock ABI 2 (%s: the kernel's ABI, or "none"), with its step
LANDLOCK_TOO_OLD = ("Landlock ABI 2 or later is needed (the kernel has %s): it needs Linux 5.19 "
                    "or newer with Landlock turned on")

# Runs inside bubblewrap before the command. argv: N ENTRY... K FD... CMD [ARG]...
# ENTRY is HEXPATH:DEV:INO:KIND: the path in the view as hex bytes; KIND `w` a place (checked,
# and Landlock allows writes below it), `r` a read-only bind (checked only), `d` a device (DEV and
# INO `-`; writes allowed, no check). A checked entry must be the recorded object (device and
# inode), and the root of a mount whose mount point is exactly its path: bwrap mounts each source
# by the name it reads back, so this is what confirms that what was checked is what got mounted.
# FD: the broker's descriptors of the places, closed first. Any failure, of any kind: exit 126.
LANDLOCK_HELPER = r"""
import os, sys
class Stop(Exception):
    pass
def fail(msg):
    raise Stop(msg)
try:
    import ctypes, re, stat, struct
    MALFORMED = "the list of binds is malformed"
    NUM = re.compile("[0-9]+")
    args = sys.argv[1:]
    if not args or not NUM.fullmatch(args[0]):
        fail(MALFORMED)
    n = int(args[0])
    if len(args) < n + 2 or not NUM.fullmatch(args[n + 1]):
        fail(MALFORMED)
    k = int(args[n + 1]); close = args[n + 2:n + 2 + k]; cmd = args[n + 2 + k:]
    if len(close) != k or not cmd or not all(NUM.fullmatch(c) for c in close):
        fail(MALFORMED)
    recs, seen = [], set()
    for e in args[1:n + 1]:
        f = e.split(":")
        if len(f) != 4 or f[3] not in ("w", "r", "d") or \
                not re.fullmatch("(?:[0-9a-f]{2})+", f[0]):
            fail(MALFORMED)
        path = bytes.fromhex(f[0])
        if not path.startswith(b"/") or b"\0" in path:
            fail(MALFORMED)
        if f[3] == "d":
            if (f[1], f[2]) != ("-", "-"):
                fail(MALFORMED)
            ident = None
        elif NUM.fullmatch(f[1]) and NUM.fullmatch(f[2]):
            ident = (int(f[1]), int(f[2]))
        else:
            fail(MALFORMED)
        if path in seen:
            fail("a bind is listed twice")
        seen.add(path)
        recs.append((path, ident, f[3]))
    for c in close:  # the broker's descriptors of the places: the command does not get them
        try:
            os.close(int(c))
        except OSError:
            pass
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    abi = libc.syscall(444, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
    if abi < 2:
        fail(LANDLOCK_TOO_OLD % ("none" if abi < 0 else abi))
    fs = 0
    for bit in (1, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13):  # write, remove, make, refer
        fs |= 1 << bit
    if abi >= 3: fs |= 1 << 14  # truncate
    if abi >= 5: fs |= 1 << 15  # ioctl on devices
    attr = struct.pack("<Q", fs)
    if abi >= 4: attr += struct.pack("<Q", 0)
    if abi >= 6: attr += struct.pack("<Q", 3)  # scope: abstract unix sockets, signals
    buf = ctypes.create_string_buffer(attr, len(attr))
    rs = libc.syscall(444, buf, ctypes.c_size_t(len(attr)), ctypes.c_uint32(0))
    if rs < 0: fail("Landlock cannot make a ruleset")
    filebits = (1 << 1) | (fs & ((1 << 14) | (1 << 15)))
    # each mount's ID and its mount point, as bytes (the kernel escapes space, tab, newline and
    # backslash as \NNN)
    with open("/proc/self/mountinfo", "rb") as fh:
        table = fh.read()
    points = {}
    for line in table.split(b"\n"):
        if line:
            fl = line.split(b" ")
            points.setdefault(fl[0], []).append(
                re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m.group(1), 8)]), fl[4]))
    for path, ident, kind in recs:
        where = path.decode("utf-8", "backslashreplace")
        try:
            fd = os.open(path, os.O_PATH | os.O_CLOEXEC | (os.O_NOFOLLOW if kind != "d" else 0))
        except OSError:
            fail(where + " cannot be opened")
        st = os.fstat(fd)
        if ident is not None:
            if (st.st_dev, st.st_ino) != ident:
                fail(where + " is not what was checked before the start")
            with open("/proc/self/fdinfo/%d" % fd, "rb") as fh:
                ids = [l.split(b":", 1)[1].strip() for l in fh.read().split(b"\n")
                       if l.startswith(b"mnt_id:")]
            if len(ids) != 1 or points.get(ids[0]) != [path]:
                fail(where + " is not a mount at its name")
        if kind != "r":
            bits = fs if stat.S_ISDIR(st.st_mode) else filebits
            rule = ctypes.create_string_buffer(struct.pack("<Qi", bits, fd), 12)
            if libc.syscall(445, ctypes.c_int(rs), ctypes.c_int(1), rule, ctypes.c_uint32(0)) < 0:
                fail("Landlock cannot add a rule")
        os.close(fd)
    if libc.prctl(38, 1, 0, 0, 0) != 0: fail("no_new_privs cannot be set")
    if libc.syscall(446, ctypes.c_int(rs), ctypes.c_uint32(0)) < 0: fail("Landlock cannot be enforced")
    os.close(rs)
except BaseException as exc:
    why = str(exc) if isinstance(exc, Stop) else "the helper could not check the request"
    try:
        sys.stderr.write("phiward gateway: " + why + "; nothing runs\n")
        sys.stderr.flush()
    finally:
        os._exit(126)
try:
    os.execvp(cmd[0], cmd)
except OSError:
    sys.stderr.write("phiward gateway: the command could not start\n"); os._exit(127)
""".replace("LANDLOCK_TOO_OLD", repr(LANDLOCK_TOO_OLD))

_GATEWAY_DEVICES = ("/dev/null", "/dev/zero")  # no /dev/tty: the gateway has no terminal


# -- the profile's file (macOS) ----------------------------------------------------------------
# `sandbox-exec -f FILE`, never `-p TEXT`: no generated text in argv. The file is in
# ~/.phiward/profiles, which no session can write (Claude Code's sandbox denies all of
# ~/.phiward; it is not a write place under launch) or read (the hidden list). sandbox-exec
# opens it by path after phiward wrote it, so what keeps it from being swapped is that folder;
# the checks below refuse a folder that is not the operator's own and private.

PROFILE_NAME = re.compile(r"[0-9a-f]{32}\.sb")
PROFILE_MAX_AGE = 86400  # a file older than this is one a stopped broker left


def _profile_name() -> str:
    return secrets.token_hex(16) + ".sb"


def profiles_dir(env: Optional[Dict[str, str]] = None) -> str:
    """Where the gateway and `launch` write their profiles (and the tool profile denies
    reads)."""
    return os.path.join(os.path.realpath(pathid.home(env)), ".phiward", "profiles")


def _open_folder(parent: int, name: str, shown: str, make: bool) -> int:
    """`name` in the folder `parent`, opened with no link followed (made 0700 when missing and
    `make`); refused when it is not a folder of this account."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(name, flags, dir_fd=parent)
    except FileNotFoundError:
        if not make:
            raise
        try:
            os.mkdir(name, 0o700, dir_fd=parent)
        except FileExistsError:
            pass
        except OSError as exc:
            raise ConfineError(f"{shown} cannot be made ({_errname(exc)}); nothing "
                               "runs") from None
        try:
            return _open_folder(parent, name, shown, False)
        except FileNotFoundError:
            raise ConfineError(f"{shown} was removed while it was opened; nothing "
                               "runs") from None
    except OSError as exc:
        # ELOOP or ENOTDIR: a link or a file at the name; else what the system said
        raise ConfineError(f"{shown} cannot be opened ({_errname(exc)}: a link, not a folder, "
                           "or no access); nothing runs") from None
    st = os.fstat(fd)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        os.close(fd)
        raise ConfineError(f"{shown} belongs to another account; nothing runs")
    return fd


def _errname(exc: OSError) -> str:
    import errno
    return errno.errorcode.get(exc.errno or 0, "an error")


def _profiles_fd(make: bool) -> int:
    """~/.phiward/profiles, opened part by part with no link followed. Refused when ~/.phiward
    is a link, another account's or writable by other accounts (its read bits are fine: older
    installs made it 0755; it is left as it is); profiles is set to 0700 by its descriptor."""
    home = os.path.realpath(pathid.home())
    try:
        hfd = os.open(home, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0))
    except OSError:
        raise ConfineError("the home folder cannot be opened; nothing runs") from None
    try:
        base = _open_folder(hfd, ".phiward", "~/.phiward", make)
    finally:
        os.close(hfd)
    try:
        if os.fstat(base).st_mode & 0o022:
            raise ConfineError("other accounts can write ~/.phiward; nothing runs. Run "
                               "`chmod go-w ~/.phiward`")
        fd = _open_folder(base, "profiles", "~/.phiward/profiles", make)
    finally:
        os.close(base)
    try:
        if stat.S_IMODE(os.fstat(fd).st_mode) != 0o700:
            os.fchmod(fd, 0o700)
    except OSError:
        os.close(fd)
        raise ConfineError("~/.phiward/profiles cannot be made private; nothing runs") from None
    return fd


def write_profile(text: str) -> str:
    """Write a profile to a new file in ~/.phiward/profiles and return its path: a fresh name,
    O_EXCL and O_NOFOLLOW (a name planted there is refused, never used), mode 0600, read back
    before it is used. Any error raises ConfineError: nothing runs."""
    data = text.encode("utf-8")
    dfd = _profiles_fd(make=True)
    try:
        name = _profile_name()
        try:
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW |
                         getattr(os, "O_CLOEXEC", 0), 0o600, dir_fd=dfd)
        except OSError:
            raise ConfineError("the profile file cannot be made; nothing runs") from None
        try:
            try:
                os.fchmod(fd, 0o600)
                view = memoryview(data)
                while view:
                    view = view[os.write(fd, view):]
                made = os.fstat(fd)
            finally:
                os.close(fd)
            if _read_back(dfd, name, made) != data:
                raise ConfineError("the profile file changed after it was written; nothing "
                                   "runs")
        except BaseException as exc:
            try:
                os.unlink(name, dir_fd=dfd)
            except OSError:
                pass
            if isinstance(exc, ConfineError) or not isinstance(exc, Exception):
                raise
            raise ConfineError("the profile file cannot be written; nothing runs") from None
        return os.path.join(profiles_dir(), name)
    finally:
        os.close(dfd)


def _read_back(dfd: int, name: str, made: os.stat_result) -> bytes:
    """The file at `name`, when it is still the one written (same file, one link, ours, 0600)."""
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), dir_fd=dfd)
    try:
        st = os.fstat(fd)
        if (st.st_dev, st.st_ino) != (made.st_dev, made.st_ino) or not stat.S_ISREG(st.st_mode) \
                or st.st_nlink != 1 or st.st_uid != os.getuid() or \
                stat.S_IMODE(st.st_mode) != 0o600:
            return b""
        chunks = []
        while True:
            b = os.read(fd, 1 << 16)
            if not b:
                return b"".join(chunks)
            chunks.append(b)
    finally:
        os.close(fd)


def release_profile(argv: Sequence[str]) -> None:
    """Remove the profile file a `gateway_command` argv names, once its process has ended. Only
    a profile's name in ~/.phiward/profiles; an error leaves it for `prune_profiles`."""
    if len(argv) < 3 or argv[0] != SANDBOX_EXEC or argv[1] != "-f":
        return
    folder, name = os.path.split(argv[2])
    if folder != profiles_dir() or not PROFILE_NAME.fullmatch(name):
        return
    try:
        dfd = _profiles_fd(make=False)
    except (OSError, ConfineError):
        return
    try:
        os.unlink(name, dir_fd=dfd)
    except OSError:
        pass
    finally:
        os.close(dfd)


def prune_profiles(max_age: int = PROFILE_MAX_AGE) -> int:
    """At the broker's start: remove profile files older than `max_age` seconds (left by a
    broker that was stopped). Plain files with a profile's name only, by the folder's
    descriptor. How many were removed."""
    try:
        dfd = _profiles_fd(make=False)
    except (OSError, ConfineError):
        return 0
    n = 0
    try:
        cutoff = time.time() - max_age
        for name in os.listdir(dfd):
            if not PROFILE_NAME.fullmatch(name):
                continue
            try:
                st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
                if stat.S_ISREG(st.st_mode) and st.st_mtime < cutoff:
                    os.unlink(name, dir_fd=dfd)
                    n += 1
            except OSError:
                continue
    finally:
        os.close(dfd)
    return n


# -- entry points -------------------------------------------------------------------------------

NO_BACKEND = ("no confinement backend on this system (needs macOS sandbox-exec, or on Linux "
              "the system's bubblewrap, /usr/bin/bwrap or /bin/bwrap; one on PATH is never "
              "used): reach this host from a machine that can run the gateway (a Mac, or Linux "
              "with the system's bubblewrap and Landlock ABI 2, Linux 5.19 or newer) with "
              "`phiward run --remote HOST -- CMD`; see Requirements in docs/setup.md")


def gateway_command(argv: Sequence[str], writable: Sequence[str], patterns: Sequence[str],
                    net: bool = False, deny_read: Sequence[str] = (),
                    socket: str = "", allow_read: Sequence[str] = (),
                    lookups: bool = False,
                    binds: Sequence[Tuple[str, str]] = ()) -> Tuple[List[str], List[int]]:
    """`argv` wrapped so that it writes only to `writable` (and pattern matches), with no
    network unless `net`, and the file descriptors that must stay open for it (Linux: the
    seccomp program). The caller closes the descriptors after the process starts, and calls
    `release_profile` with the argv once the process has ended (macOS: the profile's file).
    `socket` is a resolved path (remote.shared_socket gives one): a link in it stops the
    request. `lookups`: no network, but user and group lookups (`ssh -G` asked by the broker):
    macOS asks the directory service; Linux allows no unix socket and reads the passwd, group
    and nsswitch files in `binds` ((source, destination) pairs, bound read only)."""
    b = backend()
    if b == "seatbelt":
        path = write_profile(seatbelt_gateway_profile(writable, patterns, net, deny_read,
                                                      socket, allow_read, lookups))
        return [SANDBOX_EXEC, "-f", path] + list(argv), []
    bwrap = system_bwrap() if b == "bwrap" else None
    if bwrap:
        prog = seccomp_program(unix=bool(socket))
        r, w = os.pipe()
        os.write(w, prog)  # small: it fits in the pipe buffer
        os.close(w)
        fds: Dict[str, int] = {}
        checks: List[Tuple[str, str, str, str]] = []
        try:
            places = gateway_places(writable, patterns)  # once: what is opened is what is bound
            for p in places:
                fds[p] = open_place(p)
            bw = bwrap_gateway_args(writable, patterns, net, fds, deny_read, socket, allow_read,
                                    checks, places, lookups, binds)
            entries = []
            for dest, kind, src, place in checks:
                # each identity from the name bwrap binds, a link not followed
                if kind == "w":
                    st = os.fstat(fds[src])
                elif place:
                    st = os.stat(os.path.basename(src), dir_fd=fds[place],
                                 follow_symlinks=False)
                else:
                    st = _source_stat(src)
                entries.append(f"{os.fsencode(dest).hex()}:{st.st_dev}:{st.st_ino}:{kind}")
        except BaseException as exc:
            for fd in list(fds.values()) + [r]:
                os.close(fd)
            if isinstance(exc, ConfineError) or not isinstance(exc, Exception):
                raise
            raise ConfineError("the request's binds could not be recorded; nothing runs") \
                from None
        for fd in fds.values():
            os.set_inheritable(fd, True)
        entries += [f"{os.fsencode(d).hex()}:-:-:d" for d in _GATEWAY_DEVICES]
        held = [str(fd) for fd in fds.values()]
        helper = [sys.executable, "-I", "-S", "-c", LANDLOCK_HELPER, str(len(entries))] + \
            entries + [str(len(held))] + held
        return [bwrap, "--seccomp", str(r)] + bw + \
            ["--"] + helper + \
            list(argv), \
            [r] + list(fds.values())
    raise ConfineError(NO_BACKEND)


def _seatbelt_failure(code: int, why: List[str]) -> str:
    """What `sandbox-exec -f FILE true` failing says: inside another sandbox (macOS cannot apply
    a second one), or a profile that does not compile here."""
    last = f": {why[-1]}" if why else ""
    if any("sandbox_apply" in w for w in why):
        return ("this process is inside another sandbox, and macOS cannot apply a second one "
                f"(exit {code}{last}); run phiward from a plain terminal")
    return f"the profile does not compile or cannot be applied here (exit {code}{last})"


# self_test's words when the check itself did not finish (a timeout, an error): no answer
BACKEND_FAILED = "the confinement backend failed"


def self_test() -> Optional[str]:
    """Why the gateway's confinement does not work here, or None. It runs `true` in the
    gateway profile (on macOS by its full path: no program is found on PATH)."""
    try:
        b = backend()
        cmd, fds = gateway_command(["/usr/bin/true" if b == "seatbelt" else "true"], [], [],
                                   False)
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=30, pass_fds=fds)
        finally:
            for fd in fds:
                os.close(fd)
            release_profile(cmd)
        if r.returncode != 0:
            why = r.stderr.decode("utf-8", "replace").strip().splitlines()
            if b == "seatbelt":
                return _seatbelt_failure(r.returncode, why)
            return f"the gateway profile cannot start a process here (exit {r.returncode}" + \
                (f": {why[-1]}" if why else "; on Ubuntu 24.04, unprivileged user namespaces "
                 "may be blocked by AppArmor") + ")"
    except ConfineError as exc:
        return str(exc)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"{BACKEND_FAILED} ({type(exc).__name__})"
    return None
