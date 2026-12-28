"""The offline route to `~/claude-env`: a bundle made where there is internet, carried to a node
with none, and installed there. Only `phiward setup` uses this module (docs/hpc.md).

`phiward setup --bubblewrap-bundle FILE` (x86_64 Linux with internet, where the pinned
micromamba runs): `claude_env.build` makes the env as the online route does, for linux-64, in a
fresh folder under `~/.phiward/claude-env-new`; this module packs it into one gzip tar file, with
links dereferenced (regular files and folders only, modes masked to 0755, no owner names). It
refuses a file that exists or a place a session can write, and prints the code: the first 24 hex
digits of the file's sha256 (96 bits: no other file with the same code can be made), in groups
of four.

`phiward setup --bubblewrap-from FILE` on the node: the same checks as the online route
(`claude_env.preflight`); a bundle in a place a session or another account can write, a link,
or a file with a second name is refused. It reads the whole file once, asks for the code and
compares it with those bytes: what it unpacks is what it checked, whatever happens to the file
after. Every member is checked before anything is written, read one by one within limits on
their number and size: only regular files and folders, all under `claude-env/`, no `..`, no
absolute name, no control character, no name twice, nothing under a file, no setuid or setgid
bit, and in `sandbox-bin/` (which goes first on PATH) only `bwrap` and `socat`; one bad member
refuses the whole bundle. It unpacks into a fresh 0700 folder
beside `~/claude-env`, writing each entry by descriptor without following links, then
`claude_env.place` judges, probes, writes its record and moves it into place. It never
writes over a `~/claude-env` with something in it.
"""

import hashlib
import io
import os
import stat
import sys
import tarfile
import tempfile
import time
import zlib
from typing import Callable, List, Optional, Set, TextIO, Tuple

from phiward import claude_env, claude_settings, hidden, selfcheck, safeio
from phiward.claude_env import Result

TOP = "claude-env"
CODE_LEN = 24
MAX_FILE = 256 << 20  # the bundle file (16.5 MB measured)
MAX_DATA = 512 << 20  # all it holds together, unpacked, headers included
MAX_MEMBERS = 100000
PLATFORM = ("--platform", "linux-64")
PLATFORM_ENV = {"CONDA_OVERRIDE_GLIBC": "2.17"}
PLACE_STEP = ("copy it to a folder only you can write, such as your home folder, then run "
              "setup again")
NF = os.O_NOFOLLOW | os.O_CLOEXEC


def code_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:CODE_LEN]


def shown(code: str) -> str:
    """The code in groups of four, easier to copy by hand."""
    return " ".join(code[i:i + 4] for i in range(0, len(code), 4))


class _Capped(io.RawIOBase):
    """The unpacked stream, refused (ValueError) once it passes MAX_DATA: a small file that
    unpacks to a huge one, or a huge header, stops there."""

    def __init__(self, data: bytes):
        import gzip
        self._src = gzip.GzipFile(fileobj=io.BytesIO(data), mode="rb")
        self._left = MAX_DATA

    def readable(self) -> bool:
        return True

    def readinto(self, b) -> int:
        got = self._src.read(min(len(b), self._left + 1))
        if len(got) > self._left:
            raise ValueError(f"it unpacks to more than {MAX_DATA >> 20} MB")
        self._left -= len(got)
        b[:len(got)] = got
        return len(got)


def place_problem(path: str, cwd: str, home: str) -> str:
    """Why `path` (the bundle, or where it is written) is in a place a session or another
    account can change, or "": a temp folder, the current folder (unless it is the home
    folder), the folders the agent may write in every project (`allowWrite`, the spool,
    `[launch] write_to`), a folder below the home folder (or outside it) with `.git`, `.claude`
    or `.phiward.toml` (a project), and `selfcheck.safe_path` for the way to it."""
    p = os.path.abspath(path)
    real_home = os.path.realpath(home)
    roots = claude_settings.agent_writable_anywhere(home) + [
        os.path.realpath(t) for t in claude_settings._temp_roots()]
    if os.path.realpath(cwd) != real_home:
        roots += claude_settings.agent_writable(cwd, home)
    try:
        w = claude_settings._agent_can_change(p, roots)
    except OSError as exc:
        return f"phiward cannot look at the way to it ({exc.strerror})"
    if w:
        return f"a session can write {w}"
    d = os.path.dirname(os.path.realpath(p))
    while d and d != "/" and d != real_home:
        if any(os.path.lexists(os.path.join(d, n)) for n in (".git", ".claude", ".phiward.toml")):
            return f"{d} is a project, which a session can write"
        d = os.path.dirname(d)
    why = selfcheck.safe_path(p if os.path.lexists(p) else os.path.dirname(p))
    return f"another account can change it ({why})" if why else ""


# --- making it -----------------------------------------------------------------------------------

def _add(tf: tarfile.TarFile, arc: str, real: str, st: os.stat_result) -> None:
    ti = tarfile.TarInfo(arc)
    ti.mode = stat.S_IMODE(st.st_mode) & 0o755
    ti.uid = ti.gid = 0
    ti.uname = ti.gname = ""
    ti.mtime = 0
    if stat.S_ISDIR(st.st_mode):
        ti.type = tarfile.DIRTYPE
        tf.addfile(ti)
        return
    fd = os.open(real, os.O_RDONLY | NF)
    with os.fdopen(fd, "rb") as fh:
        fst = os.fstat(fh.fileno())
        if not stat.S_ISREG(fst.st_mode):
            raise ValueError(f"{arc} is not a regular file")
        ti.size = fst.st_size
        tf.addfile(ti, fh)


def _pack(tf: tarfile.TarFile, root: str, real_dir: str, arc: str, stack: Set[str]) -> None:
    """Add what the folder `real_dir` holds under `arc`, links dereferenced: a link must lead
    inside `root`, and a link to a folder already on the way is a loop."""
    for name in sorted(os.listdir(real_dir)):
        p = os.path.join(real_dir, name)
        a = arc + "/" + name
        st = os.lstat(p)
        if stat.S_ISLNK(st.st_mode):
            p = os.path.realpath(p)
            if not (p + "/").startswith(root + "/"):
                raise ValueError(f"{a} is a link out of the env")
            st = os.lstat(p)
        if stat.S_ISDIR(st.st_mode):
            if p in stack:
                raise ValueError(f"{a} is a loop of links")
            _add(tf, a, p, st)
            _pack(tf, root, p, a, stack | {p})
        elif stat.S_ISREG(st.st_mode):
            _add(tf, a, p, st)
        else:
            raise ValueError(f"{a} is not a folder or a file")


def make_bundle(home: str, out: str, cwd: str) -> Result:
    """Make the bundle file `out` (module docstring)."""
    out = os.path.abspath(os.path.expanduser(out))
    if sys.platform != "linux" or hidden.arch() != "x86_64":
        return Result(False, "setup makes the bundle only on x86_64 Linux with internet, where "
                             "the micromamba phiward pins runs (this is "
                             f"{sys.platform} {hidden.arch()}). Next: run it on a research node "
                             "with internet, or in an x86_64 Linux container, then copy the file")
    stop = claude_env.tool_problem(home)
    if stop is not None:
        return stop
    if os.path.lexists(out):
        return Result(False, f"{out} is there already; setup never writes over a file. Next: "
                             "give a new name")
    why = place_problem(out, cwd, home)
    if why:
        return Result(False, f"setup does not write the bundle to {out}: {why}. Next: give a "
                             "file in a folder only you can write, such as your home folder")
    start = time.monotonic()
    parent, stop = claude_env.work_parent(home)
    if stop is not None:
        return stop
    work = tempfile.mkdtemp(dir=parent)
    made = False
    try:
        new, stop = claude_env.build(home, work, extra=PLATFORM, extra_env=PLATFORM_ENV)
        if stop is not None:
            return stop
        try:
            claude_env.manifest(new)  # no link out of the env, no second name
        except ValueError as exc:
            return Result(False, f"the new env cannot be packed ({exc}). Next: "
                                 + claude_env.REMOTE_STEP)
        fd = os.open(out, os.O_RDWR | os.O_CREAT | os.O_EXCL | NF, 0o600)
        made = True
        with os.fdopen(fd, "w+b") as fh:
            with tarfile.open(fileobj=fh, mode="w:gz", format=tarfile.PAX_FORMAT) as tf:
                root = os.path.realpath(new)
                _add(tf, TOP, root, os.lstat(root))
                _pack(tf, root, root, TOP, {root})
            fh.flush()
            fh.seek(0)
            h = hashlib.sha256()
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
            size = fh.tell()
        made = False  # whole: kept
        code = shown(h.hexdigest()[:CODE_LEN])
        return Result(True, f"Made the bundle {out} in {time.monotonic() - start:.0f} s "
                            f"({size / 1e6:.1f} MB). Its code: {code}\n"
                            "Write the code down. Copy the file to your home folder on the node "
                            "with no internet, and there run `phiward setup --bubblewrap-from "
                            f"~/{os.path.basename(out)}`: setup asks for the code.")
    except (OSError, ValueError, tarfile.TarError) as exc:
        return Result(False, f"setup could not make the bundle ({type(exc).__name__}: {exc}). "
                             f"Next: {claude_env.REMOTE_STEP}")
    finally:
        if made:
            try:
                os.unlink(out)
            except OSError:
                pass
        safeio.remove_tree(work)


# --- installing it -------------------------------------------------------------------------------

def read_bundle(path: str, cwd: str, home: str) -> Tuple[bytes, Optional[Result]]:
    """The bundle's bytes, read once; or the refusal, with its one step."""
    p = os.path.abspath(os.path.expanduser(path))
    why = place_problem(p, cwd, home)
    try:
        st = os.lstat(p)
    except OSError as exc:
        return b"", Result(False, f"setup cannot read {p} ({exc.strerror}). Next: copy the "
                                  "bundle to your home folder, then run setup again")
    if not why:
        if stat.S_ISLNK(st.st_mode):
            why = "it is a link"
        elif not stat.S_ISREG(st.st_mode):
            why = "it is not a regular file"
        elif st.st_uid != os.getuid():
            why = "another account owns it"
        elif st.st_nlink != 1:
            why = "it has a second name, which another folder can change"
        elif st.st_size > MAX_FILE:
            why = f"it is larger than {MAX_FILE >> 20} MB"
    if why:
        return b"", Result(False, f"setup does not use the bundle {p}: {why}. Next: "
                                  + PLACE_STEP)
    try:
        fd = os.open(p, os.O_RDONLY | NF)
        with os.fdopen(fd, "rb") as fh:
            fst = os.fstat(fh.fileno())
            if (fst.st_dev, fst.st_ino) != (st.st_dev, st.st_ino):
                return b"", Result(False, f"{p} changed while setup opened it. Next: "
                                          + PLACE_STEP)
            data = fh.read(MAX_FILE + 1)
    except OSError as exc:
        return b"", Result(False, f"setup cannot read {p} ({exc.strerror}). Next: " + PLACE_STEP)
    if len(data) > MAX_FILE:
        return b"", Result(False, f"the bundle {p} is larger than {MAX_FILE >> 20} MB. Next: "
                                  "make it again with `phiward setup --bubblewrap-bundle`")
    return data, None


def _parts(m: tarfile.TarInfo) -> List[str]:
    """The member's name as folders, or ValueError: it must be under `claude-env/`, with no `..`,
    no absolute name and no control character."""
    name = m.name
    if name.startswith("/") or any(ord(c) < 32 or c == "\x7f" for c in name):
        raise ValueError(f"{name!r} is an absolute name or has a control character")
    parts = [x for x in name.split("/") if x not in ("", ".")]
    if not parts or ".." in parts or parts[0] != TOP:
        raise ValueError(f"{name!r} is not inside {TOP}/")
    return parts


def _check(m: tarfile.TarInfo, seen: Set[Tuple[str, ...]]) -> List[str]:
    """One member checked (module docstring); ValueError names why it is refused."""
    parts = _parts(m)
    if m.issparse() or not (m.isdir() or m.isfile()):
        raise ValueError(f"{m.name!r} is not a regular file or a folder (a link, a hard link, a "
                         "fifo or a device)")
    if m.mode & (stat.S_ISUID | stat.S_ISGID):
        raise ValueError(f"{m.name!r} has a setuid or setgid bit")
    if len(parts) > 1 and parts[1] == "sandbox-bin" and (
            len(parts) > 3 or (len(parts) == 3 and parts[2] not in ("bwrap", "socat"))
            or (len(parts) == 3 and not m.isfile())):
        raise ValueError(f"{m.name!r}: sandbox-bin, which goes first on PATH, may hold only "
                         "bwrap and socat")
    key = tuple(parts)
    if key in seen:
        raise ValueError(f"{m.name!r} is in it twice")
    seen.add(key)
    return parts


def check_members(data: bytes) -> None:
    """Every member checked before anything is written, read one by one within the limits
    (module docstring); ValueError names the first one refused."""
    seen: Set[Tuple[str, ...]] = set()
    files: Set[Tuple[str, ...]] = set()
    with tarfile.open(fileobj=_Capped(data), mode="r|") as tf:
        for count, m in enumerate(tf, 1):
            if count > MAX_MEMBERS:
                raise ValueError(f"it has more than {MAX_MEMBERS} entries")
            parts = _check(m, seen)
            if m.isfile():
                files.add(tuple(parts))
    for key in seen:
        if any(key[:i] in files for i in range(1, len(key))):
            raise ValueError(f"{'/'.join(key)!r} is under a file")
    if (TOP,) not in seen:
        raise ValueError(f"it has no {TOP}/ folder")
    for need in ("bwrap", "socat"):
        if (TOP, "sandbox-bin", need) not in files:
            raise ValueError(f"it has no {TOP}/sandbox-bin/{need}")


def _folder(dest_fd: int, parts: List[str]) -> int:
    """The descriptor of the folder `parts` under `dest_fd`, made 0700 where missing; never
    through a link (O_NOFOLLOW)."""
    fd = os.dup(dest_fd)
    try:
        for p in parts:
            try:
                os.mkdir(p, 0o700, dir_fd=fd)
            except FileExistsError:
                pass
            nfd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | NF, dir_fd=fd)
            os.close(fd)
            fd = nfd
        return fd
    except BaseException:
        os.close(fd)
        raise


def unpack(data: bytes, dest: str) -> str:
    """Unpack the bundle `data` into the fresh folder `dest`; the env's path. ValueError for a
    bundle that is refused, before anything is written (`check_members`), or that does not
    read the same the second time."""
    try:
        check_members(data)
    except (tarfile.TarError, OSError, EOFError, zlib.error) as exc:
        raise ValueError(f"it is not a whole gzip tar file ({exc})") from None
    dest_fd = os.open(dest, os.O_RDONLY | os.O_DIRECTORY | NF)
    modes: List[Tuple[List[str], int]] = []
    seen: Set[Tuple[str, ...]] = set()
    try:
        with tarfile.open(fileobj=_Capped(data), mode="r|") as tf:
            for m in tf:
                parts = _check(m, seen)  # the same bytes: the same answer, checked again
                mode = stat.S_IMODE(m.mode) & 0o755
                if m.isdir():
                    os.close(_folder(dest_fd, parts))
                    modes.append((parts, mode | 0o700))
                    continue
                fd = _folder(dest_fd, parts[:-1])
                try:
                    out = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | NF, 0o600,
                                  dir_fd=fd)
                    with os.fdopen(out, "wb") as fh:
                        src = tf.extractfile(m)
                        left = m.size
                        while left > 0 and src is not None:
                            b = src.read(min(left, 1 << 20))
                            if not b:
                                raise ValueError(f"{m.name!r} ends early")
                            fh.write(b)
                            left -= len(b)
                        os.fchmod(fh.fileno(), mode | 0o600)
                finally:
                    os.close(fd)
        # folders last, deepest first: a folder's mode never stops a write inside it
        for parts, mode in sorted(modes, key=lambda x: -len(x[0])):
            fd = _folder(dest_fd, parts)
            try:
                os.fchmod(fd, mode)
            finally:
                os.close(fd)
    except (tarfile.TarError, EOFError, zlib.error) as exc:
        raise ValueError(f"it is broken ({exc})") from None
    finally:
        os.close(dest_fd)
    return os.path.join(dest, TOP)


def install_bundle(home: str, path: str, cwd: str, ask_code: Callable[[], str]) -> Result:
    """Install the bundle `path` as ~/claude-env (module docstring). `ask_code` asks the operator
    for the code the other machine printed."""
    start = time.monotonic()
    stop = claude_env.preflight(home, ("bwrap", "socat"))
    if stop is not None:
        return stop if not stop.ok else Result(True, stop.text + " Nothing was unpacked.")
    data, stop = read_bundle(path, cwd, home)
    if stop is not None:
        return stop
    typed = "".join(ask_code().split()).lower()  # spaces between the groups are fine
    if len(typed) != CODE_LEN or typed != code_of(data):
        return Result(False, "the code you typed is not the code of this file (it was mistyped, "
                             "or the file is not the one made there); nothing was unpacked. "
                             "Next: copy the file again, or make a new bundle, then run setup "
                             "again")
    parent, stop = claude_env.work_parent(home)
    if stop is not None:
        return stop
    work = tempfile.mkdtemp(dir=parent)
    try:
        try:
            new = unpack(data, work)
        except ValueError as exc:
            return Result(False, f"setup does not use this bundle: {exc}; nothing was placed. "
                                 "Next: make a new bundle with `phiward setup "
                                 "--bubblewrap-bundle` and copy it again")
        return claude_env.place(home, work, new, ("bwrap", "socat"), start,
                                "bubblewrap and socat from the bundle")
    except OSError as exc:
        return Result(False, f"setup could not install the bundle ({type(exc).__name__}: "
                             f"{exc}). Next: {claude_env.REMOTE_STEP}")
    finally:
        safeio.remove_tree(work)


# --- `phiward setup --bubblewrap-bundle / --bubblewrap-from` --------------------------------------

def main(argv: List[str], fin: TextIO, fout: TextIO) -> int:
    from phiward.setup_cmd import USAGE, Ask, _tell
    if len(argv) != 2 or argv[0] not in ("--bubblewrap-bundle", "--bubblewrap-from"):
        sys.stderr.write(USAGE)
        return 2
    try:
        tty = fin.isatty() and fout.isatty()
    except (AttributeError, ValueError):
        tty = False
    if not tty:
        sys.stderr.write("phiward setup runs only in your own terminal, not through an agent "
                         "tool. Nothing was written.\n")
        return 2
    ask = Ask(fin, fout)
    home = claude_env.account_home()
    cwd = os.getcwd()
    if argv[0] == "--bubblewrap-bundle":
        r = make_bundle(home, argv[1], cwd)
        _tell(ask, "", r.text)
        return 0 if r.ok else 1
    r = install_bundle(home, argv[1], cwd, lambda: ask.line(
        "Type the code that `phiward setup --bubblewrap-bundle` printed: "))
    _tell(ask, "", r.text)
    if not r.ok:
        return 1
    shell = os.environ.get("SHELL", "")
    if ask.yes("Put ~/claude-env/sandbox-bin first on PATH in your shell's start file?", True):
        _done, text = claude_env.add_path_line(home, shell)
        _tell(ask, "", text)
    else:
        ask.say("Before you start Claude Code, put ~/claude-env/sandbox-bin first on PATH, for "
                "example with:")
        ask.code("  " + claude_env.path_line(shell))
    ask.say("Then run `phiward setup` again to wire Claude Code.")
    return 0
