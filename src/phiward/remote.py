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

import grp
import os
import pwd
import re
import shlex
import stat
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass
from typing import Any, BinaryIO, Callable, Dict, List, Optional, Sequence, Tuple

from phiward import config, confine, pathid, safeio

SSH_OPTIONS = ["-o", "BatchMode=yes", "-o", "ProxyCommand=none", "-o", "ProxyJump=none",
               "-o", "PermitLocalCommand=no", "-o", "ClearAllForwardings=yes",
               "-o", "ForwardAgent=no", "-o", "ForwardX11=no", "-o", "ForwardX11Trusted=no",
               "-o", "RequestTTY=no", "-T"]

START_IT = "start your shared connection first: kinit, then ssh -fN {host} (docs/hpc.md)"


def _ssh() -> Optional[str]:
    from phiward.copying import system_program
    return system_program("ssh")


def _ssh_file(cfg: config.Config) -> str:
    return cfg.ssh_config or "/dev/null"


def _name_files(folder: str) -> List[Tuple[str, str]]:
    """The operator's passwd and group entries, and an nsswitch that reads only them, written in
    `folder`, as (file, where it is bound) for a gateway with no unix socket (Linux): ssh needs
    the user's name, and asking sssd or nscd would need a socket. Each is bound where the
    system's file is (what a link there points to: authselect, NixOS); a group with no name
    (LDAP) leaves the group file as it is."""
    pw = pwd.getpwuid(os.getuid())
    files = {"passwd": f"{pw.pw_name}:x:{pw.pw_uid}:{pw.pw_gid}::{pw.pw_dir}:/bin/sh\n",
             "nsswitch.conf": "passwd: files\ngroup: files\nhosts: files\n"}
    try:
        files["group"] = f"{grp.getgrgid(pw.pw_gid).gr_name}:x:{pw.pw_gid}:\n"
    except KeyError:
        pass
    out = []
    for name, text in files.items():
        dest = os.path.realpath(os.path.join("/etc", name))
        if os.path.isfile(dest):  # bwrap binds over a file that is there
            src = os.path.join(folder, name)
            with open(src, "w", encoding="utf-8") as fh:
                fh.write(text)
            out.append((src, dest))
    return out


def _one_each(text: str, keys: Sequence[str]) -> Optional[Dict[str, str]]:
    """The value of each of `keys` in `ssh -G` output, which prints each once; None when one
    is there twice (a line that did not come from ssh)."""
    got: Dict[str, str] = {}
    for line in text.splitlines():
        k, _, v = line.partition(" ")
        if k in keys:
            if k in got:
                return None
            got[k] = v.strip()
    return got


def ssh_print(ssh_config: str, host: str, verbose: bool = False, timeout: float = 10,
              confined: bool = True, terminal: bool = False
              ) -> Optional["subprocess.CompletedProcess[str]"]:
    """`ssh -G` for `host` with the file `ssh_config` (`-v`: also the files it reads), run in
    the gateway with no network and no write outside a scratch folder: a `Match exec` of the
    config, or of a file it includes, runs there too. None when ssh or the gateway cannot.
    `confined=False` only for setup, which runs in the operator's terminal as their own ssh.
    `terminal`: in the caller's process group (doctor; setup always), not the broker's."""
    ssh = _ssh()
    if ssh is None:
        return None
    scratch = os.path.realpath(tempfile.mkdtemp(prefix="phiward-ssh-"))
    # not a write place of the gateway: ssh's answer goes to a file here, so a `Match exec` that
    # opens it again (/proc/$PPID/fd/1) is refused and cannot add lines to it. Its messages
    # (-v) go to a pipe a `Match exec` inherits: what it writes there is found (files_read).
    # Bytes that are not UTF-8 are replaced: the answer is then wrong, and refused
    names = os.path.realpath(tempfile.mkdtemp(prefix="phiward-ssh-names-"))
    argv: List[str] = []
    try:
        cmd = [ssh, "-G"] + (["-v"] if verbose else []) + ["-F", ssh_config, "--", host]
        binds = _name_files(names) if confined and confine.backend() == "bwrap" else []
        argv, fds = confine.gateway_command(cmd, [scratch], [], lookups=True, binds=binds) \
            if confined else (cmd, [])
        from phiward import run
        with open(os.path.join(names, "out"), "w+", encoding="utf-8", errors="replace") as out:
            how: Dict[str, Any] = {
                "stdout": out, "stderr": subprocess.PIPE, "text": True, "errors": "replace",
                "env": {"PATH": "/usr/bin:/bin", "TMPDIR": scratch,
                        "HOME": os.path.expanduser("~")},
                "stdin": subprocess.DEVNULL, "cwd": scratch}
            if confined and not terminal:
                # the broker's: in a process group of its own, in its registry: on the timeout,
                # a Ctrl-C or the broker's stop, a `Match exec` helper that hangs ends with ssh
                p, (_out, err) = run.call(argv, [scratch, names], timeout, fds, **how)
                code = p.returncode
            else:
                # setup's and doctor's: in the operator's terminal, its process group and
                # session, as their own ssh: the terminal's Ctrl-C or hangup ends ssh and a
                # `Match exec` helper (on Linux the gateway's own session ends with its parent)
                try:
                    r = subprocess.run(argv, timeout=timeout, close_fds=True,
                                       pass_fds=tuple(fds), **how)
                finally:
                    for fd in fds:
                        os.close(fd)
                code, err = r.returncode, r.stderr
            out.seek(0)
            return subprocess.CompletedProcess(argv, code, out.read(), err)
    except (OSError, KeyError, subprocess.SubprocessError, confine.ConfineError):
        return None  # KeyError: no passwd or group entry for this process
    finally:
        confine.release_profile(argv)
        safeio.remove_tree(scratch)
        safeio.remove_tree(names)


def shared_socket(cfg: config.Config, host: str, timeout: float = 10) -> Tuple[str, str]:
    """(the control socket of the operator's shared connection to `host`, "") or ("", why not).
    The socket is the one the operator's ssh config names (`ssh -G`, no network), and the
    connection must answer (`ssh -O check`, given no config): the first runs in the gateway
    (`ssh_print`)."""
    ssh = _ssh()
    if ssh is None:
        return "", "there is no system ssh"
    env = {"PATH": "/usr/bin:/bin", "HOME": os.path.expanduser("~")}
    r = ssh_print(_ssh_file(cfg), host, timeout=timeout)
    if r is None:
        return "", "ssh could not read its config"
    got = _one_each(r.stdout, ["controlpath"])
    if got is None:
        return "", "ssh could not read its config"
    sock = got.get("controlpath", "")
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
    from phiward import run
    try:
        # no config: the socket is all `-O check` needs, and a config could run commands
        r, _got = run.call([ssh, "-F", os.devnull, "-S", sock, "-O", "check", "--", host], [],
                           timeout, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return "", START_IT.format(host=host)
    if r.returncode != 0:
        return "", START_IT.format(host=host)
    return sock, ""


def ssh_identity(ssh_config: str, host: str, timeout: float = 10,
                 confined: bool = True) -> Optional[Tuple[str, str]]:
    """(HostName, User) that ssh uses for `host` with the file `ssh_config` alone (`ssh -G`:
    Host, Match and Include as ssh reads them, no network, in the gateway), or None when ssh
    cannot say."""
    r = ssh_print(ssh_config, host, timeout=timeout, confined=confined)
    got = _one_each(r.stdout, ["hostname", "user"]) if r is not None and r.returncode == 0 \
        else None
    return (got["hostname"], got["user"]) if got is not None and len(got) == 2 else None


# (HostName, User) of each alias as ssh read them when the broker started (`take_identities`):
# a request to an alias that ssh now sends to another account is refused until a restart
_AT_START: Dict[str, Optional[Tuple[str, str]]] = {}


def aliases(cfg: config.Config) -> List[str]:
    """The ssh aliases the config reaches: [remote] hosts and the hosts of [copy] remotes."""
    return sorted(set(cfg.remote_hosts) | {r.split(":", 1)[0] for r in cfg.remotes if ":" in r})


def take_identities(cfg: Optional[config.Config],
                    stopped: Callable[[], bool] = lambda: False) -> None:
    """At the broker's start: the account ssh reaches for each alias (None: forget them).
    Once `stopped()` (the broker was asked to stop), ssh is asked about no further alias."""
    _AT_START.clear()
    hosts = aliases(cfg) if cfg is not None else []
    for host in hosts:  # each alias is the broker's before ssh is asked: none goes unchecked
        _AT_START[host] = None
    for host in hosts:
        if stopped():
            break
        try:
            _AT_START[host] = ssh_identity(_ssh_file(cfg), host)
        except Exception:  # noqa: BLE001 - stays None: requests to it are refused
            pass


def identity_problem(cfg: config.Config, host: str) -> str:
    """Why a request to `host` is refused because ssh now sends it to another account than at
    the broker's start (the ssh config, or a file it includes, changed), or cannot say which
    account it reaches, now or at the start; or ""."""
    if host not in _AT_START:  # not the broker, or a host the config gained (config_print)
        return ""
    then, now = _AT_START[host], ssh_identity(_ssh_file(cfg), host)
    if then is not None and now == then:
        return ""
    if _ssh() is None:
        return ("there is no system ssh (/usr/bin, /bin, /usr/sbin, /sbin) to say which account "
                f"{host} reaches; the operator installs the OpenSSH client and restarts the broker")
    if then is None or now is None:  # no answer is never taken as the same account
        when = "when the broker started" if then is None else "now"
        return (f"ssh could not say which account it reaches for {host} {when} (`ssh -G` with "
                "[copy] ssh_config failed or took over 10 s); the operator fixes the ssh config "
                "or a file it includes, and restarts the broker")
    return (f"the ssh config now sends {host} to another account than when the broker started; "
            "the operator checks the change and restarts the broker")


def files_read(ssh_config: str, host: str, timeout: float = 10) -> Optional[List[str]]:
    """The files ssh reads for `host` with the file `ssh_config` (its Include files too) and the
    Include patterns that match no file yet, as ssh itself names them (`ssh -G -v`), or None
    when ssh cannot say, or when something else (a `Match exec`) wrote into what it says."""
    r = ssh_print(ssh_config, host, verbose=True, timeout=timeout, terminal=True)  # doctor's
    if r is None or r.returncode != 0 or "Unable to expand" in r.stderr:  # an Include it could not read
        return None
    mark = "debug1: Reading configuration data "  # ssh's own lines start so
    out = []
    for line in r.stderr.splitlines():
        if line.find("debug1: ", 1) >= 0 or "\ufffd" in line:
            return None  # a `Match exec` wrote into what ssh says: it may hide a line
        if line.startswith(mark):
            out.append(line[len(mark):].strip())
        else:
            m = re.match(r"debug1: .* line \d+: include (.+) matched no files$", line)
            if m:  # ssh names the pattern as written: `~/` or relative to ~/.ssh
                out.append(os.path.join(os.path.expanduser("~/.ssh"),
                                        os.path.expanduser(m.group(1))))
    if any("\\" in f for f in out):
        return None  # ssh writes a name that is not ASCII escaped (\303\251): not the one on disk
    return out


def private_file_problem(path: str, bases: Sequence[str]) -> str:
    """Why `path` is not a file only the operator can change, or "": under one of `bases`
    (folders no session may write) as ssh opens it, with no link below the base, and it (or,
    while it does not exist, the folder it would be made in) and every folder up to the base
    theirs and writable by no one else. A base that is a link is taken as the operator's
    choice: the folders above what it points to are not checked."""
    if len(path) == 200 and not os.path.lexists(path):
        return "ssh shortened its name (over 200 characters), so phiward cannot check it"
    p = os.path.abspath(path)
    base = next((b for raw in bases for b in (os.path.abspath(raw), os.path.realpath(raw))
                 if p.startswith(b + "/")), "")
    if not base:
        return "it is not under " + " or ".join(bases)
    d = p
    while d != base:
        try:
            st = os.lstat(d)
        except FileNotFoundError:
            d = os.path.dirname(d)  # not there yet: who could make it
            continue
        except OSError:
            return "it cannot be read"
        if stat.S_ISLNK(st.st_mode):
            return f"{d} is a link, which could be pointed elsewhere"
        if st.st_uid != os.getuid() or st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            return "another account or group can change it or a folder above it"
        d = os.path.dirname(d)
    try:
        st = os.stat(base)
    except OSError:
        return "it cannot be read"
    if st.st_uid != os.getuid() or st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        return f"another account or group can change {base}"
    return ""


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


def ssh_command(cfg: config.Config, sock: str = "") -> Optional[List[str]]:
    """The ssh argv without the host: no proxy or local command, no forwarding, no terminal,
    never a prompt. With `sock`, through that socket, never a new login, and no config (the
    socket is all it needs, and a config could run commands); without, the operator's chosen
    config only."""
    ssh = _ssh()
    if ssh is None:
        return None
    cmd = [ssh, "-F", os.devnull if sock else _ssh_file(cfg)] + SSH_OPTIONS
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
    ssh's stdin open while the run lasts."""
    why = identity_problem(cfg, host)
    if why:
        return None, why
    if not cfg.use_shared_connection:
        ssh = ssh_command(cfg)
        if ssh is None:
            return None, "there is no system ssh"
        if watch:
            # this ssh reads the operator's config, which may set `StdinNull yes`, also only for
            # a command (`Match command`): it would end the run at once (the watchdog reads the
            # end of stdin as the client gone). `StdinNull=no` where this ssh knows the option
            # (OpenSSH 8.7 and later: `ssh -G` with no config names it); an older ssh refuses it
            r = ssh_print(os.devnull, host)
            if r is None:
                return None, ("`ssh -G` could not run in phiward's gateway, or took over 10 s, so "
                              "phiward cannot tell whether this ssh knows StdinNull. Run "
                              "`phiward doctor` and fix what its confinement line says, then "
                              "try again")
            got = _one_each(r.stdout, ["hostname", "stdinnull"]) if r.returncode == 0 else None
            if got is None or "hostname" not in got:  # no answer is never "does not know it"
                cmd = shlex.join([ssh[0], "-G", "-F", os.devnull, "--", host])
                return None, (f"`{cmd}` gave no answer phiward can read (exit status "
                              f"{r.returncode}), so phiward cannot tell whether this ssh knows "
                              "StdinNull. Check that it runs and prints a `hostname` line, then "
                              "try again")
            if "stdinnull" in got:
                ssh += ["-o", "StdinNull=no"]
        # the older way: ssh logs in itself, so it reads the credentials and has the network
        return Route(ssh, "", True, [], []), ""
    sock, why = shared_socket(cfg, host)
    if why:
        return None, why
    from phiward import confine
    # on Linux the socket is bound at a fixed name in a fresh /tmp inside the request
    ssh = ssh_command(cfg, confine.LINUX_SOCKET if confine.backend() == "bwrap" else sock)
    if ssh is None:
        return None, "there is no system ssh"
    from phiward import run
    return Route(ssh, sock, False, run.gateway_hidden(cfg), []), ""  # ssh reads no config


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
# config, which a push without the shared connection reads; some tar takes an empty stream for
# an empty archive), make the folder, then refuse when it is, by its real path, the home folder
# or above it (a push there could plant your login files; a name cannot tell where a cluster
# keeps home folders), then unpack the rest. `read` takes the line alone from a pipe. Only
# characters that sh, csh and fish all leave alone inside single quotes.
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
    check it is not the home folder or above it, unpack the stream into it. The path holds only
    safe characters (copying._SAFE_PATH); quoting keeps it one word in sh, csh and fish."""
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

