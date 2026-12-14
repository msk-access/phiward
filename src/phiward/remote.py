"""HPC requests with the login kept outside.

Every request to an HPC host (`copy` to or from a remote, `run --remote`) runs ssh through the
operator's shared connection: the operator starts it (`kinit`, then `ssh -fN HOST`), and it holds
the login. phiward's ssh joins it through its control socket, which needs no key and no ticket.
So the profile of the request reads no credential and has no network except that one socket:
a key or ticket can never reach a request, and a program on the other end that attacks the
local ssh or rsync can reach nothing but the HPC host, where the data already is.

`[remote] use_shared_connection = false` (user config) keeps the older way: ssh logs in itself,
so it must read the key or ticket, and the request has the network.

Pushes (`copy LOCAL... HOST:/path`) do not use rsync: the broker opens each checked source part
by part without following a link, walks it by descriptors, and writes a tar stream into
`ssh HOST tar -x`. Nothing the agent can change is opened by name after the check, and the
remote side cannot ask for anything (the stream goes one way).
"""

import os
import shlex
import signal
import stat
import subprocess
import tarfile
import threading
from dataclasses import dataclass
from typing import BinaryIO, Callable, Dict, List, Optional, Sequence, Tuple

from phiward import config, confine, pathid

SSH_OPTIONS = ["-o", "BatchMode=yes", "-o", "ProxyCommand=none", "-o", "ProxyJump=none",
               "-o", "PermitLocalCommand=no", "-o", "ClearAllForwardings=yes",
               "-o", "ForwardAgent=no", "-o", "ForwardX11=no", "-o", "ForwardX11Trusted=no",
               "-o", "RequestTTY=no", "-T"]

START_IT = "start your shared connection first: kinit, then ssh -fN {host} (docs/hpc.md)"

# how long an ssh that only reads its config (`-G`, `-O check`) may take
ASK_SECONDS = 10.0


def _ssh() -> Optional[str]:
    from phiward.copying import system_program
    return system_program("ssh")


def _ssh_file(cfg: config.Config) -> str:
    return cfg.ssh_config or "/dev/null"


def _ask(argv: List[str], timeout: Optional[float] = None
         ) -> Tuple[Optional["subprocess.CompletedProcess[str]"], str]:
    """(`argv` run to its end, "") for an ssh that reads its config, or (None, why): "timeout"
    when it does not end within `timeout` (ASK_SECONDS), else why it could not start. It runs
    in a process group of its own: on the timeout, and on any interruption (Ctrl-C), the group
    is killed, so a `Match exec` helper that hangs ends with it, and ssh is reaped. A Ctrl-C
    while ssh starts is held, then raised again once `p` is known: one raised before `Popen`
    returned would leave the group running, with no pid to stop it. (Only the main thread gets
    Ctrl-C as an exception, whichever thread the system gives the signal to: it holds it.)"""
    env = {"PATH": "/usr/bin:/bin", "HOME": os.path.expanduser("~")}
    came: List[int] = []
    hold = threading.current_thread() is threading.main_thread() \
        and callable(signal.getsignal(signal.SIGINT))
    old = signal.signal(signal.SIGINT, lambda *_: came.append(1)) if hold else None
    p = None
    try:
        try:
            p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True, env=env,
                                 start_new_session=True)
        finally:
            if hold:
                try:
                    signal.signal(signal.SIGINT, old)
                except BaseException:  # another signal's handler raised before the swap
                    signal.signal(signal.SIGINT, old)
                    raise
                if came:  # as it came, to the handler it was for
                    signal.raise_signal(signal.SIGINT)
        out, err = p.communicate(timeout=ASK_SECONDS if timeout is None else timeout)
    except BaseException as exc:
        if p is None:
            if isinstance(exc, OSError):
                return None, (f"the system ssh ({argv[0]}) could not start: "
                              f"{exc.strerror or exc}. Check that `{argv[0]} -V` runs, then "
                              "try again")
            raise
        _stop(p)
        if isinstance(exc, subprocess.TimeoutExpired):
            return None, "timeout"
        raise
    return subprocess.CompletedProcess(argv, p.returncode, out, err), ""


def _stop(p: "subprocess.Popen[str]") -> None:
    """Kill the process group of `p` and reap `p`, waiting a second at most for each step: a
    helper that left the group may hold the pipes, and a process in a hung file system read
    ignores SIGKILL until it returns (it is then not waited for)."""
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        pass
    try:
        p.communicate(timeout=1)
        return
    except subprocess.TimeoutExpired:
        pass
    for f in (p.stdout, p.stderr):
        if f is not None:
            f.close()
    try:
        p.wait(timeout=1)
    except subprocess.TimeoutExpired:
        pass


def ssh_settings(cfg: config.Config, host: str,
                 timeout: Optional[float] = None) -> Tuple[Optional[Dict[str, str]], str]:
    """(what the operator's ssh config sets for `host`, "") (`ssh -G`: no network; keys in
    lower case), or (None, the refusal): there is no ssh, or `ssh -G` cannot start, does not
    end within `timeout`, or fails (a config ssh rejects). It runs in the broker, outside every
    profile."""
    ssh = _ssh()
    if ssh is None:
        return None, "there is no system ssh"
    argv = [ssh, "-G", "-F", _ssh_file(cfg), "--", host]
    r, why = _ask(argv, timeout)
    if r is None:
        return None, unreadable(cfg, host, ssh, why)
    if r.returncode != 0:
        # ssh's own error may quote the config: the operator runs it to see it. phiward's
        # `ssh -G` sees only PATH and HOME (the request's environment is the agent's to set)
        where = f" in {cfg.ssh_config}" if cfg.ssh_config else ""
        return None, (f"`{shlex.join(argv)}` failed (exit status {r.returncode}). Run it to see "
                      f"ssh's error{where}, fix it, then try again. phiward runs it with only "
                      "PATH and HOME set: write out any other `${VAR}` there")
    lines = (line.partition(" ") for line in r.stdout.splitlines())
    return {k.lower(): v.strip() for k, _, v in lines}, ""


def unreadable(cfg: config.Config, host: str, ssh: str, why: str) -> str:
    """The refusal when `ssh -G` gave no settings (`why` from _ask: the refusal itself when ssh
    could not start), with the next step."""
    if why != "timeout":
        return why
    # without [copy] ssh_config, ssh reads no config (-F /dev/null): ssh itself is the suspect
    step = (f"the `Match exec` lines and the `Include`s of {cfg.ssh_config}" if cfg.ssh_config
            else f"that `{ssh} -V` runs")
    return (f"`ssh -G {host}` did not answer within {ASK_SECONDS:g} seconds. Check {step}, "
            "then try again")


def shared_socket(cfg: config.Config, host: str, timeout: Optional[float] = None,
                  settings: Optional[Dict[str, str]] = None) -> Tuple[str, str]:
    """(the control socket of the operator's shared connection to `host`, "") or ("", why not).
    The socket is the one the operator's ssh config names (`settings`, else `ssh_settings`), and
    the connection must answer (`ssh -O check`); both run in the broker, outside every
    profile."""
    ssh = _ssh()
    if ssh is None:
        return "", "there is no system ssh"
    if settings is None:
        settings, why = ssh_settings(cfg, host, timeout)
        if settings is None:
            return "", why
    sock = settings.get("controlpath", "")
    if not cfg.ssh_config:
        return "", ("no [copy] ssh_config is set in the user config. The operator does the "
                    "one-time HPC setup (docs/hpc.md), then `kinit` and `ssh -fN " + host + "`")
    if not sock or sock == "none" or not sock.startswith("/"):
        return "", ("[copy] ssh_config names no ControlPath for this host; add one and "
                    + START_IT.format(host=host))
    why = socket_problem(sock)
    if why == "missing":
        return "", START_IT.format(host=host)
    if why:
        return "", why
    sock = os.path.realpath(sock)
    r, why = _ask([ssh, "-F", _ssh_file(cfg), "-S", sock, "-O", "check", "--", host], timeout)
    if r is None and why == "timeout":
        return "", (f"the shared connection to {host} did not answer `ssh -O check` within "
                    f"{ASK_SECONDS:g} seconds. Stop it (`ssh -O exit {host}`, or end its ssh "
                    f"process), then start it again: kinit, then ssh -fN {host} (docs/hpc.md)")
    if r is None:
        return "", why
    if r.returncode != 0:
        return "", START_IT.format(host=host)
    return sock, ""


def ssh_identity(ssh_config: str, host: str,
                 timeout: Optional[float] = None) -> Optional[Tuple[str, str]]:
    """(HostName, User) that ssh uses for `host` with the file `ssh_config` alone (`ssh -G`:
    Host, Match and Include as ssh reads them, no network), or None when ssh cannot say."""
    ssh = _ssh()
    if ssh is None:
        return None
    r, _ = _ask([ssh, "-G", "-F", ssh_config, "--", host], timeout)
    if r is None:
        return None
    got = {}
    for line in r.stdout.splitlines() if r.returncode == 0 else []:
        k, _, v = line.partition(" ")
        if k in ("hostname", "user"):
            got.setdefault(k, v.strip())
    return (got["hostname"], got["user"]) if len(got) == 2 else None


def socket_problem(sock: str) -> str:
    """Why the control socket at `sock` may not be trusted, "missing", or "" (a socket
    the agent made first, where the operator's ssh would find it, would receive a
    push's stream). It must be a socket (not a link to one), owned by the operator, under
    ~/.ssh or /run/user/<uid> (folders no session can read or write), with every folder from
    there down owned by the operator and writable by no one else."""
    try:
        st = os.lstat(sock)
    except OSError:
        return "missing"
    if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.getuid():
        return ("the shared connection's socket is not a socket of yours; remove it and start "
                "the connection again")
    real = os.path.realpath(sock)
    bases = [os.path.realpath(os.path.join(os.path.expanduser("~"), ".ssh")),
             f"/run/user/{os.getuid()}"]
    base = next((b for b in bases if real.startswith(b + "/")), "")
    if not base:
        return ("the shared connection's ControlPath must be under ~/.ssh (a folder no session "
                "can read or write); see docs/hpc.md")
    d = os.path.dirname(real)
    while True:
        try:
            ds = os.lstat(d)
        except OSError:
            return "missing"
        if ds.st_uid != os.getuid() or ds.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            return ("a folder above the shared connection's socket is not yours alone (owner or "
                    "mode)")
        if d == base:
            return ""
        d = os.path.dirname(d)


def ssh_command(cfg: config.Config, sock: str = "",
                stdin_null: bool = False) -> Optional[List[str]]:
    """The ssh argv without the host: the operator's chosen config only, no proxy or local
    command, no forwarding, no terminal, never a prompt; with `sock`, through that socket and
    never a new login. `stdin_null`: a remote run, and this ssh knows `StdinNull` (OpenSSH 8.7
    and later), so the config may set it, also only for a command (`Match command`), which
    would end every remote run at once (its watchdog reads the end of stdin as the client gone):
    ssh gets `StdinNull=no` (an older ssh would refuse the option)."""
    ssh = _ssh()
    if ssh is None:
        return None
    cmd = [ssh, "-F", _ssh_file(cfg)] + SSH_OPTIONS
    if stdin_null:
        cmd += ["-o", "StdinNull=no"]
    if sock:
        cmd += ["-o", "ControlMaster=no", "-S", sock]
    return cmd


@dataclass
class Route:
    """How a request reaches a host: the ssh argv (without the host), the socket (empty without
    the shared connection) and the profile settings that go with it."""
    ssh: List[str]
    socket: str
    net: bool
    deny_read: List[str]
    allow_read: List[str]


def route(cfg: config.Config, host: str, watch: bool = False) -> Tuple[Optional[Route], str]:
    """(the route to `host`, "") or (None, why not). `watch`: a remote run, whose watchdog needs
    ssh's stdin open while the run lasts: it gets `StdinNull=no`. A copy keeps the operator's
    setting (a push whose stream does not arrive fails on the host: `_RECEIVE`)."""
    settings, why = ssh_settings(cfg, host)
    if settings is None:  # said once: not asked again (a config that hangs waits once)
        return None, why
    # `ssh -G` names every setting this ssh knows; it has no command, so a `Match command`
    # would not show what the real run gets: a remote run gets StdinNull=no whenever the ssh
    # knows it
    stdin_null = watch and "stdinnull" in settings
    if not cfg.use_shared_connection:
        ssh = ssh_command(cfg, stdin_null=stdin_null)
        if ssh is None:
            return None, "there is no system ssh"
        # the older way: ssh logs in itself, so it reads the credentials and has the network
        return Route(ssh, "", True, [], []), ""
    sock, why = shared_socket(cfg, host, settings=settings)
    if why:
        return None, why
    from phiward import confine
    # on Linux the socket is bound at a fixed name in a fresh /tmp inside the request
    ssh = ssh_command(cfg, confine.LINUX_SOCKET if confine.backend() == "bwrap" else sock,
                      stdin_null)
    if ssh is None:
        return None, "there is no system ssh"
    from phiward import run
    allow = [cfg.ssh_config] if cfg.ssh_config else []
    return Route(ssh, sock, False, run.gateway_hidden(cfg), allow), ""


# -- pushes ------------------------------------------------------------------------------------

class PushError(Exception):
    pass


@dataclass
class Counts:
    files: int = 0
    folders: int = 0
    skipped: int = 0
    size: int = 0


_NOFOLLOW = os.O_NOFOLLOW | os.O_CLOEXEC

# files a shell, ssh or a tool on the cluster reads at login or when you enter a folder: a push
# never plants them, at any depth (final review: a push to a broad prefix could plant
# ~/.bashrc or ~/.ssh/authorized_keys)
RUNS_AT_LOGIN = frozenset({
    ".ssh", ".bashrc", ".bash_profile", ".bash_login", ".bash_logout", ".profile", ".zshrc",
    ".zprofile", ".zshenv", ".zlogin", ".zlogout", ".login", ".logout", ".cshrc", ".tcshrc",
    ".kshrc", ".mkshrc", ".inputrc", ".forward", ".rhosts", ".shosts", ".k5login", ".k5users",
    ".pam_environment", ".envrc", ".gnupg", ".netrc", ".config", ".local", ".condarc",
    ".Rprofile", ".Renviron", ".modulerc", ".lmod.d", ".bash_aliases", ".gitconfig", ".ipython",
    ".jupyter", ".vimrc", ".tmux.conf", ".emacs", ".emacs.d", ".conda", ".nextflow", ".julia",
    ".npmrc", ".pypirc", ".Xresources", ".xinitrc", ".xprofile",
    # a repository's config and hooks: git runs what they name when someone runs git there
    ".git"})

# what a push never sends, at any depth: the login files above and what Claude Code or git reads
# from a folder (confine.GATEWAY_READ_ONLY: `.claude`, CLAUDE.md, ..., `.git`), folded, so
# `.GIT` or `.Rprofile` in another case is left out too (a remote may ignore letter case)
_NEVER_SENT = {n.casefold() for n in RUNS_AT_LOGIN.union(confine.GATEWAY_READ_ONLY)}


def never_sent(name: str) -> bool:
    """Whether a push leaves out the entry `name`, in any letter case (also as macOS folds it)."""
    return name.casefold() in _NEVER_SENT or pathid.fold(name).casefold() in _NEVER_SENT


def open_by_parts(path: str, forbid: Optional[set] = None) -> int:
    """A read descriptor of the file or folder at the absolute `path`, reached part by part
    without following a link anywhere (OSError otherwise). With `forbid`, a folder on the way
    that lies on one of those devices raises PushError."""
    parts = [p for p in path.split("/") if p]
    if not parts:
        raise PushError("the root folder cannot be pushed")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY | _NOFOLLOW)
    try:
        for p in parts[:-1]:
            nxt = os.open(p, os.O_RDONLY | os.O_DIRECTORY | _NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
            if forbid and os.fstat(fd).st_dev in forbid:
                raise PushError("a source is in /dev, /proc or /sys")
        last = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | _NOFOLLOW, dir_fd=fd)
        if forbid and os.fstat(last).st_dev in forbid:
            os.close(last)
            raise PushError("a source is in /dev, /proc or /sys")
        return last
    finally:
        os.close(fd)


def _walk(fd: int, name: str, counts: Counts, limit: int,
          visit: Optional[Callable[[str, int, os.stat_result], None]], depth: int = 0) -> None:
    """Each folder and plain file under `fd`, by descriptors only: a link, a special file or a
    file with a second name is skipped and counted, never followed."""
    if depth > 256:
        raise PushError("the folder tree is too deep")
    if name and (never_sent(os.path.basename(name))
                 or ("/" not in name and name.startswith("."))):
        # a login file or what Claude Code or git reads, at any depth; and every dot-name at the
        # top of the destination, which may be a home folder on the cluster (`.vimrc`)
        counts.skipped += 1
        return
    st = os.fstat(fd)
    if stat.S_ISDIR(st.st_mode):
        counts.folders += 1 if name else 0
        if visit and name:
            visit(name, fd, st)
        for n in sorted(os.listdir(fd)):
            try:
                c = os.open(n, os.O_RDONLY | os.O_NONBLOCK | _NOFOLLOW, dir_fd=fd)
            except OSError:  # a link (ELOOP), or gone
                counts.skipped += 1
                continue
            try:
                _walk(c, f"{name}/{n}" if name else n, counts, limit, visit, depth + 1)
            finally:
                os.close(c)
        return
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        counts.skipped += 1
        return
    counts.files += 1
    counts.size += st.st_size
    if counts.size > limit:
        raise PushError("the push is larger than [copy] push_limit_gib; ask the operator to copy "
                        "it")
    if visit:
        visit(name, fd, st)


@dataclass
class Source:
    """A push source, resolved once when it is checked: `path` has no link on it then, and it
    is opened part by part without following one ever after (a link put on it later makes the
    open fail). `top` is the name it lands under ("" for a folder's contents, as rsync's
    `src/`)."""
    path: str
    top: str


def contents_only(spec: str) -> bool:
    """rsync's rule: `src/` and `src/.` (and `.`) mean the folder's contents."""
    return spec.endswith("/") or spec.rstrip("/").split("/")[-1] == "."


def resolve(sources: Sequence[str], cwd: str) -> List[Source]:
    out = []
    for src in sources:
        full = os.path.realpath(os.path.join(cwd, os.path.expanduser(src)))
        top = "" if contents_only(src) and os.path.isdir(full) else os.path.basename(full)
        out.append(Source(full, top))
    return out


# file systems whose "files" are not files: /dev/fd/N would stream a file the broker has open
NOT_FILES = ("/dev", "/proc", "/sys")


def _special_devices() -> set:
    out = set()
    for p in NOT_FILES:
        try:
            out.add(os.stat(p).st_dev)
        except OSError:
            pass
    return out


def _open_source(src: "Source") -> int:
    """The source opened without a link on its path, refused when it lies on /dev, /proc or
    /sys: judged by the file system it is on, not by its spelling (the macOS root folder
    ignores case: `/DEV/fd/3`)."""
    # the folders on the way are judged: opening /dev/fd/N gives the file behind it, which is
    # on its own file system, while /dev (in any spelling) is on devfs
    return open_by_parts(src.path, _special_devices())


def survey(sources: Sequence[Source], limit: int) -> Counts:
    """Count what a push would send (and check the limit) without sending anything."""
    counts = Counts()
    for src in sources:
        fd = _open_source(src)
        try:
            _walk(fd, src.top, counts, limit, None)
        finally:
            os.close(fd)
    return counts


def feeder(sources: Sequence[Source], limit: int, counts: Counts) -> Callable[[BinaryIO], None]:
    """A function that writes the tar stream of the sources into ssh's input. It never resolves
    a path again: only the checked ones, opened without following a link."""
    def feed(stream: BinaryIO) -> None:
        stream.write(PUSH_LINE)
        with tarfile.open(fileobj=stream, mode="w|", format=tarfile.PAX_FORMAT) as tar:
            def visit(name: str, fd: int, st: os.stat_result) -> None:
                ti = tarfile.TarInfo(name)
                ti.mtime = int(st.st_mtime)
                # folders 0755, files 0644: a pushed file never arrives as a program the operator
                # might run later (a replaced job script)
                ti.mode = 0o755 if stat.S_ISDIR(st.st_mode) else 0o644
                ti.uid = ti.gid = 0
                ti.uname = ti.gname = ""
                if stat.S_ISDIR(st.st_mode):
                    ti.type = tarfile.DIRTYPE
                    tar.addfile(ti)
                    return
                ti.size = st.st_size
                with os.fdopen(os.dup(fd), "rb") as fh:
                    os.lseek(fh.fileno(), 0, os.SEEK_SET)
                    tar.addfile(ti, fh)
            for src in sources:
                fd = _open_source(src)
                try:
                    _walk(fd, src.top, counts, limit, visit)
                finally:
                    os.close(fd)
    return feed


# the first line of a push's stream, before the tar stream: the host checks it arrived
PUSH_LINE = b"phiward-push\n"
# the receiving side of a push, in sh (the login shell may be csh or fish): refuse when the
# stream's first line did not arrive (ssh gave the command no stdin: `StdinNull yes` in the ssh
# config, which a push keeps; some tar takes an empty stream for an empty archive), make the
# folder, then refuse when it is, by its real path, the home folder or above it (a push there
# could plant your login files; a name cannot tell where a cluster keeps home folders), then
# unpack the rest. `read` takes the line alone from a pipe. Only characters that sh, csh and
# fish all leave alone inside single quotes.
_RECEIVE = ('IFS= read -r p; case "$p" in phiward-push) ;; *) echo "phiward: no data reached the '
            'host: check that the ssh config of phiward does not set StdinNull yes for it" >&2; '
            'exit 3;; esac && mkdir -p -- "$1" && d=$(cd -- "$1" && pwd -P) && h=$(cd && pwd -P) && '
            'case "$d" in /) exit 3;; esac && case "$h/" in "$d"/*) '
            'echo "phiward: the destination is your home folder or above it" >&2; exit 3;; esac '
            # keep existing files: --skip-old-files where tar has it (GNU tar 1.28 and later),
            # else -k (bsdtar skips; an older GNU tar keeps them and reports each)
            '&& k=-k && { tar --skip-old-files --version >/dev/null 2>&1 && k=--skip-old-files '
            '|| :; } && exec tar -x "$k" -f - -C "$d"')


def receive_script(path: str) -> str:
    """The remote command of a push: check the stream's first line arrived, make the folder,
    check it is not the home folder or above it, unpack the stream into it. The path holds only safe characters (copying._SAFE_PATH);
    quoting keeps it one word in sh, csh and fish."""
    return f"sh -c {shlex.quote(_RECEIVE)} sh {shlex.quote(path)}"


# -- pulls -------------------------------------------------------------------------------------

def send_script(path: str) -> str:
    """The remote command of a pull: a tar stream of `path` (its contents for `path/`)."""
    if contents_only(path):
        return f"tar -c -f - -C {shlex.quote(os.path.normpath(path))} ."
    p = os.path.normpath(path)
    return (f"tar -c -f - -C {shlex.quote(os.path.dirname(p) or '/')} -- "
            f"{shlex.quote(os.path.basename(p))}")


# The receiving side of a pull, in the gateway profile: a careful extractor in place of tar, the
# same on every system (bsdtar -k could still change an existing folder's mode). It is a file in
# the package, run as `<python> -I EXTRACTOR DEST` (no code in argv). Standard library only; it
# reads the stream from stdin and writes under DEST. What exists is kept; links, special files,
# `..` and what Claude Code or git reads from a folder (`.claude`, CLAUDE.md, `.git`, ...) are
# skipped; nothing is followed through a link.
EXTRACTOR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tar_extract.py")

