"""`~/claude-env`: a bubblewrap and a socat for Claude Code's sandbox, made without admin rights.

Only `phiward setup` uses this module (a test checks it), and only after the operator's yes in
their own terminal. On a Linux node whose bubblewrap cannot hide a socket (or that has no
bubblewrap), it makes `~/claude-env` from conda-forge:

1. it runs a micromamba whose sha256 phiward pins, from a copy in a fresh folder under
   `~/.phiward/claude-env-new/`, with a fresh package cache there and a clean environment
   (a planted cache or rc file is never read);
2. the packages come from an explicit file of pinned URLs with their md5 (micromamba checks
   it). micromamba first only downloads them; phiward checks each archive's pinned sha256, and
   only then does micromamba make the env from that cache, offline, with no link scripts;
3. it copies bwrap and socat into `sandbox-bin/` (only these two go on PATH), removes group
   and other write, takes a manifest of every file, judges and probes the new bubblewrap,
   writes the manifest as its record (a file named by the manifest's sha256, so each env has
   its own), and moves the env into place with one rename. That rename is the one step that
   decides: it takes the name only when nothing, or an empty folder, is there.

It never writes over or deletes anything with content that it did not make: an env with no
record, or one whose record does not match, is refused with the step that moves it aside
(when the record's mode keeps setup from reading it: its `chmod`). An
interrupt or a kill at any point leaves nothing the next setup cannot handle by itself.
"""

import contextlib
import errno
import hashlib
import os
import pwd
import re
import shutil
import socket
import stat
import subprocess
import tarfile
import tempfile
import time
import urllib.request
from typing import Dict, List, NamedTuple, Optional, Tuple

from phiward import claude_settings, config, machine, pathid, safeio, selfcheck

MICROMAMBA_VERSION = "2.10.0-0"
MICROMAMBA_SHA256 = "701f39c06f8e6a670a0e186c8479b9e5c0502a2f0cda6cef65d83bdd2875e8bd"
_CF = "https://conda.anaconda.org/conda-forge/"
# conda-forge's package, not the GitHub release: a release's file can be replaced under the same
# name (2.10.0-0's was, on 2026-12-18), and its sha256 is then no longer the pinned one
MICROMAMBA_URL = f"{_CF}linux-64/micromamba-{MICROMAMBA_VERSION}.tar.bz2"
MICROMAMBA_PKG_SHA256 = "9a97976244929bbae28fb1fae504e74a3e7e6d1932870e3a03321f01b7fbd07b"
MICROMAMBA_MEMBER = "bin/micromamba"  # the one file taken from the package: MICROMAMBA_SHA256
# (url, md5 that micromamba checks, sha256 that phiward checks): bubblewrap 0.13.1, socat
# 1.8.1.3 and what they need, resolved for linux-64 on 2026-11-30
PACKAGES = (
    (_CF + "linux-64/libgomp-16.2.0-he0feb66_7.conda", "d904c7ddd95e026254b4b80808ee9e12",
     "92a0bb350c7be6a4eedcb4e111c60aefd176018e6b1c009a6e025dbe9bbcd758"),
    (_CF + "linux-64/_openmp_mutex-4.5-20_gnu.conda", "a9f577daf3de00bca7c3c76c0ecbd1de",
     "1dd3fffd892081df9726d7eb7e0dea6198962ba775bd88842135a4ddb4deb3c9"),
    (_CF + "linux-64/libgcc-16.2.0-ha9f2e26_7.conda", "735629b400b70eeab21a2ba8f5b1c2ce",
     "e031634c3a928f9594eba868bc46ef5230d6571a364a0c63215b06c4563bfcea"),
    (_CF + "linux-64/libcap-2.78-h084b8d7_1.conda", "5db514adf5f843126ff846d1510f22a4",
     "8cb25174d6b6fac95d31e86cfe41faffc8ee9dacbf2bfd22e6c23377e8f338c1"),
    (_CF + "linux-64/bubblewrap-0.13.1-haf0a511_0.conda", "b854aca287c5e6c6418b9002bf1e1b51",
     "32ceb8953a90ef961d6111a097ef23b5c9fda051c2e03e2735f40ced2fde7357"),
    (_CF + "noarch/ca-certificates-2026.11.20-hbd8a1cb_0.conda",
     "05f63e1cbcb57e737619f989a2b8c8b3",
     "8c104262bf331b14478e36c6cedd63b558d4b7ff96f218742a91878353edeed1"),
    (_CF + "linux-64/ncurses-6.6-hdb14827_1.conda", "ee6c0cd80a60961a1f48aa3e0b91f986",
     "5d46557214ed184381dafe835b7c94a474a1c3b307a08a250b1ea4779b44ffb3"),
    (_CF + "linux-64/openssl-3.6.5-h781a0a9_0.conda", "5a51a2ea653f120240b1a9bf76e0aae9",
     "9c1533f1cf784f0e250919c0c9762d0b0e6bc727a79290ffb7cea1ceca1d038c"),
    (_CF + "linux-64/readline-8.3-hd6e31c0_1.conda", "69c01c781e7c8190bbdaf79e3848c5ca",
     "01b3fe073a66e321970d09e04b388708f8cbdca5cdfbfcb7c9eeb470ad10383d"),
    (_CF + "linux-64/socat-1.8.1.3-h20ad521_0.conda", "0ff78033fe424cf868d82139436935ed",
     "52e77b43ac25699bd3f581f3f0fa8d769b1d297c80b069ae6004333ce4cf6ea5"),
)
# what micromamba may read from the operator's environment: the way out, and the CA list of a
# proxy that opens TLS (safe: phiward checks each archive's sha256 itself)
PASS_VARS = ("http_proxy", "https_proxy", "all_proxy", "no_proxy", "HTTP_PROXY", "HTTPS_PROXY",
             "ALL_PROXY", "NO_PROXY", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE")
CREATE_TIMEOUT = 1800
# the download of micromamba: the socket timeout of each read, the whole download's deadline and
# the most it reads or unpacks (the package is about 7 MB, micromamba in it 19 MB)
FETCH_TIMEOUT = 30
FETCH_DEADLINE = 600
FETCH_CAP = 64 << 20
MARK = "# phiward: claude-env (Claude Code's sandbox finds bwrap and socat here)"
REMOTE_STEP = ("run the agent on your laptop and use `phiward run --remote` to reach this "
               "machine")
BUNDLE_STEP = ("on a machine with internet (x86_64 Linux, such as a research node), run "
               "`phiward setup --bubblewrap-bundle ~/claude-env.tar.gz`; copy the file to your "
               "home folder here, then run `phiward setup --bubblewrap-from "
               "~/claude-env.tar.gz` and type the code it printed (docs/hpc.md)")
MOVE_STEP = ("run `mv ~/claude-env ~/claude-env.old` in your own terminal (setup never writes "
             "over a folder with something in it that it did not make), then `phiward setup` "
             "again")
# the empty, read-only file Claude Code's sandbox puts at an absent ~/claude-env while a command
# runs (the wiring denies the folder; bubblewrap mounts /dev/null there) and can leave behind.
# setup does not remove it: while a sandbox runs, the file holds that sandbox's deny
PLACEHOLDER_STEP = ("close every Claude Code session, then run `rm ~/claude-env` in your own "
                    "terminal (an empty file Claude Code's sandbox left there), then "
                    "`phiward setup` again")


class Result(NamedTuple):
    ok: bool
    text: str
    fetch: bool = False  # the pinned micromamba is missing: `fetch` can get it


def account_home() -> str:
    """The account's home folder from the password database, never `$HOME`: the record must be
    where the next setup and doctor look, whatever the environment says."""
    return pwd.getpwuid(os.getuid()).pw_dir


def env_dir(home: str) -> str:
    return os.path.join(home, "claude-env")


def sandbox_bin(home: str) -> str:
    return os.path.join(env_dir(home), "sandbox-bin")


def tool_path(home: str) -> str:
    return os.path.join(home, ".phiward", "tools", "micromamba")


def new_parent(home: str) -> str:
    return os.path.join(home, ".phiward", "claude-env-new")


def _record_dir(home: str) -> str:
    """`~/.config/phiward`, which the guards keep the agent from writing."""
    return os.path.join(home, ".config", "phiward")


def record_for(home: str, text: str) -> str:
    """The record of the env whose manifest is `text`: named by its sha256, so a record vouches
    only for an env with exactly those files."""
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return os.path.join(_record_dir(home), f"claude-env.{sha}.sha256")


_RECORD_NAME = re.compile(r"claude-env\.(?:[0-9a-f]{64}\.)?sha256")


def records(home: str) -> List[str]:
    """Every record there: one per env setup placed or tried to place
    (`claude-env.<sha256>.sha256`), and 0.2.0b3's single `claude-env.sha256`. Nothing else.
    [] when there is no record folder; OSError when it cannot be listed."""
    d = _record_dir(home)
    try:
        names = os.listdir(d)
    except FileNotFoundError:
        return []
    return sorted(os.path.join(d, n) for n in names if _RECORD_NAME.fullmatch(n))


RECORDS_STEP = ("run `chmod 700 ~/.config/phiward` in your own terminal, then `phiward setup` "
                "again")


def _records_problem(home: str) -> str:
    """Why setup cannot list, read and write its records ("" when it can, or when there is no
    record folder yet)."""
    try:
        records(home)
    except OSError as exc:
        return exc.strerror or str(exc)
    d = _record_dir(home)
    if os.path.isdir(d) and not os.access(d, os.R_OK | os.W_OK | os.X_OK):
        return "its mode does not let you read and change it"
    return ""


def _home_problem(home: str) -> str:
    return selfcheck.safe_path(home) or ""


def _env_home() -> str:
    return pathid.home()


def _same_fs(a: str, b: str) -> bool:
    return os.stat(a).st_dev == os.stat(b).st_dev


def _probe(bwrap: str, sock: str) -> Tuple[str, str, str]:
    return machine.socket_probe(bwrap, sock)


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest(root: str) -> str:
    """Every entry under `root`, sorted: its kind, mode, and sha256 or link target. ValueError
    for what the record cannot vouch for: a file with a second name (another folder can change
    it), a link that is absolute or leads out of `root`, or an entry that is not a folder, a
    file or a link."""
    root = os.path.abspath(root)
    real_root = os.path.realpath(root)
    top = os.lstat(root)
    if not stat.S_ISDIR(top.st_mode):
        raise ValueError("the env is not a folder (a link, or a file)")
    out: List[Tuple[str, str]] = [(".", f"d {stat.S_IMODE(top.st_mode):o} -")]
    todo = [""]
    while todo:
        rel = todo.pop()
        for name in sorted(os.listdir(os.path.join(root, rel))):
            if any(ord(c) < 32 or c == "\x7f" for c in name):
                raise ValueError(f"{os.path.join(rel, name)!r} has a control character")
            r = os.path.join(rel, name)
            p = os.path.join(root, r)
            st = os.lstat(p)
            mode = f"{stat.S_IMODE(st.st_mode):o}"
            if stat.S_ISLNK(st.st_mode):
                target = os.readlink(p)
                dest = os.path.realpath(p)
                if target.startswith("/") or not (dest + "/").startswith(real_root + "/"):
                    raise ValueError(f"{r} is a link out of the env ({target})")
                out.append((r, f"l - {target}"))
            elif stat.S_ISDIR(st.st_mode):
                out.append((r, f"d {mode} -"))
                todo.append(r)
            elif stat.S_ISREG(st.st_mode):
                if st.st_nlink != 1:
                    raise ValueError(f"{r} has a second name")
                out.append((r, f"f {mode} {_sha256(p)}"))
            else:
                raise ValueError(f"{r} is not a folder, a file or a link")
    text = "".join(f"{what} {r}\n" for r, what in sorted(out))
    try:  # the record is UTF-8 text: a name or a link target that is not cannot be in it
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("a name or a link target in the env is not UTF-8") from None
    return text


def state(home: str) -> str:
    """none (no ~/claude-env), ours (its record matches), placeholder (the empty, read-only file
    Claude Code's sandbox leaves: `PLACEHOLDER_STEP`), foreign (no record: not setup's), or
    changed (the record does not match, or it cannot be read)."""
    env = env_dir(home)
    if not os.path.lexists(env):
        return "none"
    try:
        st = os.lstat(env)
    except OSError:
        return "changed"  # it went, or cannot be looked at, between the two looks
    if (stat.S_ISREG(st.st_mode) and st.st_size == 0 and st.st_nlink == 1
            and st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) == 0o444):
        return "placeholder"
    try:
        if not records(home):
            return "foreign"
    except OSError:
        return "changed"  # the records cannot be listed: never "ours"
    if os.path.islink(env):
        return "changed"
    return "ours" if _vouching(home) else "changed"


def _vouching(home: str) -> str:
    """The record that matches ~/claude-env as it is now (its own, or 0.2.0b3's); "" when none
    does or a check cannot decide."""
    return _look(home)[0]


def _look(home: str) -> Tuple[str, str]:
    """(the record that matches ~/claude-env now, or ""; the `chmod 600` step when no record
    matches because one (its own, or 0.2.0b3's) is there but its mode keeps setup from reading
    it: "cannot read" is not "no record"). A record no chmod fixes (a link, a folder, other
    text) vouches for nothing, as no record does. One that cannot be read vouches for
    nothing; the next is still looked at."""
    try:
        now = manifest(env_dir(home))
    except (OSError, ValueError):
        return "", ""
    step = ""
    for rec in (record_for(home, now), os.path.join(_record_dir(home), "claude-env.sha256")):
        try:
            if os.path.lexists(rec) and safeio.read_text(rec) == now:
                return rec, ""
        except (OSError, ValueError):  # UnicodeDecodeError and safeio's refusals too
            if _mode_is_the_cause(rec):
                step = step or _unreadable_step(rec)
    return "", step


def _mode_is_the_cause(rec: str) -> bool:
    """A file of this account's whose mode keeps setup from reading it: `chmod 600` fixes it."""
    try:
        st = os.lstat(rec)
        return (stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid()
                and not os.access(rec, os.R_OK))
    except OSError:
        return False


def _unreadable_step(rec: str) -> str:
    """The step for a record setup cannot use: `chmod 600` when its mode is the cause; else
    move it aside (a folder of that name, where place() cannot write its record), which is
    safe: a record vouches only for an env with exactly those files."""
    name = "~/.config/phiward/" + os.path.basename(rec)
    fix = f"chmod 600 {name}" if _mode_is_the_cause(rec) else f"mv {name} {name}.old"
    return f"run `{fix}` in your own terminal, then `phiward setup` again"


STALE_WORK = 4 * CREATE_TIMEOUT  # s: a work folder touched longer ago holds no run in flight
_WORK_ENVS = ("env", "claude-env")  # make's build (`build`), the bundle's unpack (bundle.TOP)


class _Unsafe(Exception):
    pass


def _work_parent_problem(parent: str) -> str:
    """Why setup does not use `parent` (or the folder above it): a link, or another account
    can change it; "" when it may."""
    for d in (os.path.dirname(parent), parent):
        if os.path.islink(d):
            return f"{d} is a link"
    return selfcheck.safe_path(parent)


def _work_parent_refusal(parent: str, why: str) -> Result:
    return Result(False, f"setup does not use {parent}: {why}. Next: run `chmod go-w "
                         "~/.phiward ~/.phiward/claude-env-new` in your own terminal (or move a "
                         "link aside), then `phiward setup` again")


def _in_flight(home: str) -> List[str]:
    """The records of the envs in setup's work folders touched less than STALE_WORK ago:
    another run writes its record there, just before the rename that moves its env to
    ~/claude-env (`place()` touches its folder first). An env that cannot be read is skipped (a
    build in progress, a folder that went): no record setup wrote vouches for it."""
    parent = new_parent(home)
    if not os.path.lexists(parent):
        return []
    why = _work_parent_problem(parent)
    if why:  # another account may fill it: it is never read, and nothing is removed
        raise _Unsafe(why)
    try:
        names = os.listdir(parent)
    except OSError:
        return []
    out = []
    for name in names:
        work = os.path.join(parent, name)
        try:
            st = os.lstat(work)
        except OSError:
            continue
        if not stat.S_ISDIR(st.st_mode) or time.time() - st.st_mtime > STALE_WORK:
            continue
        for env in _WORK_ENVS:
            with contextlib.suppress(OSError, ValueError):
                out.append(record_for(home, manifest(os.path.join(work, env))))
    return out


def _drop_others(home: str, placed: str = "", names: Tuple[str, ...] = ()) -> Optional[Result]:
    """Keep only the record of the env at ~/claude-env: an env setup made before, put back
    later, is not ours. Run wherever setup finds or places its own env (`placed`: the record
    `place()` wrote). In this order, so that no record of an env another run may still move in
    is removed: list the records; take the records of the envs in fresh work folders (a run
    writes its record there, then moves its env to ~/claude-env with one rename); then look at
    ~/claude-env. That look decides: when no record vouches for it, or (after `place()`) it is
    not `placed`, nothing is removed and the step fits what is there. Else the other records
    go, and a last look must find the same record (an env put back during the removals is
    refused). Refused also when a record cannot be removed (the `chmod` only when the folder's
    mode is the cause). `names`: the programs this run needs in the env it keeps."""
    try:
        listed = records(home)
    except OSError as exc:
        return Result(False, f"setup cannot list its records in ~/.config/phiward "
                             f"({exc.strerror}). Next: {RECORDS_STEP}")
    try:
        pinned = _in_flight(home)
    except _Unsafe as exc:
        return _work_parent_refusal(new_parent(home), str(exc))
    keep, unreadable = _look_placed(home, placed)
    if keep and placed in ("", keep):
        for old in listed:
            if old == keep or old in pinned:
                continue
            try:
                os.unlink(old)
            except FileNotFoundError:
                pass
            except OSError as exc:
                name = "~/.config/phiward/" + os.path.basename(old)
                if (exc.errno == errno.EACCES
                        and not os.access(os.path.dirname(old), os.W_OK | os.X_OK)):
                    step = f"run `chmod 700 ~/.config/phiward && rm {name}`"
                else:  # chmod does not help: an immutable flag (EPERM), a read-only volume
                    step = (f"run `rm {name}` (if it fails too, the file has an immutable "
                            "flag or is on a read-only volume: clear that first)")
                return Result(False, f"setup could not remove {name}, the record of an env "
                                     f"it made before ({exc.strerror}). Next: {step} in your "
                                     "own terminal, then `phiward setup` again")
        again, unreadable = _look_placed(home, placed)
        if again == keep:
            return None
        keep = again
    return _not_kept(home, keep, unreadable, names)


def _look_placed(home: str, placed: str) -> Tuple[str, str]:
    """`_look`; after `place()` (`placed`: its record), when that record is gone (another run's
    cleanup listed it before this run began) and ~/claude-env holds exactly the files it names,
    the record is written again: it vouches only for those files."""
    keep, unreadable = _look(home)
    if keep or not placed or os.path.lexists(placed):
        return keep, unreadable
    try:  # the env went or cannot be read: no record is written; the step fits what is there
        now = manifest(env_dir(home))
    except (OSError, ValueError):
        return keep, unreadable
    if record_for(home, now) != placed:
        return keep, unreadable
    try:
        safeio.write_new(placed, now)
    except OSError as exc:  # it names the cause; the env stays without a record, so the next
        fix = ("run `chmod 700 ~/.config/phiward`" if _records_problem(home)  # setup needs
               else "fix what the error names")                               # the `mv` too
        return "", f"{fix} ({exc.strerror}; ~/claude-env has no record now), then {MOVE_STEP}"
    return _look(home)


def _write_step(home: str, rec: str) -> str:
    """The step when setup cannot write its record `rec` before its move."""
    if _records_problem(home):
        return RECORDS_STEP
    if os.path.lexists(rec) and not os.path.isfile(rec):  # a folder of that name
        return _unreadable_step(rec)
    # a full disk, a quota, a read-only volume: the error says which
    return "fix what the error names, then run `phiward setup` again"


def _lacks(home: str, names: Tuple[str, ...]) -> Optional[Result]:
    """The refusal when the env setup made at ~/claude-env lacks a program this run needs."""
    if all(os.path.lexists(os.path.join(sandbox_bin(home), name)) for name in names):
        return None
    return Result(False, "~/claude-env was made for socat only, and now bubblewrap is needed "
                         f"too. Next: {MOVE_STEP}")


def _not_kept(home: str, now: str, unreadable: str, names: Tuple[str, ...] = ()) -> Result:
    """The refusal when the env at ~/claude-env is not setup's to keep: `now` is the record that
    vouches for it, `unreadable` the step for a record that cannot be read. One that lacks a
    program in `names` gets the step that moves it aside: a rerun cannot use it."""
    if now:  # a later setup run's env, or one setup made before, put back: it cannot tell
        return _lacks(home, names) or Result(
            False, "~/claude-env holds another env setup made (a later setup run's, or one it "
                   "made before, put back); it is kept. Next: run `phiward setup` again")
    if unreadable:
        return Result(False, "setup cannot use the record of ~/claude-env in "
                             f"~/.config/phiward. Next: {unreadable}")
    return Result(False, "setup cannot find the record of ~/claude-env in ~/.config/phiward "
                         f"now. Next: {_step_for(home)}")


def _step_for(home: str) -> str:
    """The step when no record vouches for what is at ~/claude-env."""
    if _records_problem(home):
        return RECORDS_STEP
    now = state(home)
    # "ours": an env setup made appeared after the last look; the rerun keeps it. The move
    # takes an empty folder
    if now in ("none", "ours") or _empty_folder(env_dir(home)):
        return "run `phiward setup` again"
    return PLACEHOLDER_STEP if now == "placeholder" else MOVE_STEP


def _empty_folder(path: str) -> bool:
    """A real folder of this account with nothing in it: no content to lose."""
    try:
        st = os.lstat(path)
        return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not os.listdir(path)
    except OSError:
        return False


def fetch_step(home: str) -> str:
    return ("run these in your own terminal, then `phiward setup` again (setup checks that it "
            f"is micromamba {MICROMAMBA_VERSION}, sha256 {MICROMAMBA_SHA256}; tar needs the "
            "`bzip2` program):\n"
            "  (umask 077 && mkdir -p ~/.phiward/tools)\n"
            f"  curl -fsSL {MICROMAMBA_URL} | tar -xjf - -C ~/.phiward/tools "
            f"--strip-components=1 {MICROMAMBA_MEMBER}\n"
            "  chmod 700 ~/.phiward/tools/micromamba")


def _pinned_tool(path: str) -> bool:
    try:
        st = os.lstat(path)
        return (stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid()
                and _sha256(path) == MICROMAMBA_SHA256)
    except OSError:
        return False


def remove_group_write(root: str) -> List[str]:
    """`chmod -R go-w root`, never through a link. What it could not change or look at (a file
    another account owns, a folder it cannot read): [] when all is done. A `root` that is a
    link is not followed: it is what is left."""
    if os.path.islink(root):
        return [root]
    left: List[str] = []
    for d, _dirs, files in os.walk(root, onerror=lambda e: left.append(str(e.filename))):
        for p in [d] + [os.path.join(d, f) for f in files]:
            try:
                st = os.lstat(p)
                if not stat.S_ISLNK(st.st_mode) and st.st_mode & 0o022:
                    os.chmod(p, stat.S_IMODE(st.st_mode) & ~0o022)
            except OSError:
                left.append(p)
    return left


def _clean_env(home: str, work: str) -> dict:
    env = {"PATH": "/usr/bin:/bin", "HOME": os.path.join(work, "home"),
           "MAMBA_ROOT_PREFIX": os.path.join(work, "root"),
           "CONDA_PKGS_DIRS": os.path.join(work, "pkgs")}
    env.update({k: os.environ[k] for k in PASS_VARS if os.environ.get(k)})
    return env


def _last_line(text: str) -> str:
    lines = [x.strip() for x in (text or "").splitlines() if x.strip()]
    errors = [x for x in lines if x.lower().startswith(("error", "critical"))]
    return (errors or lines or ["no output"])[-1]


def preflight(home: str, names: Tuple[str, ...] = ()) -> Optional[Result]:
    """Why setup may not make ~/claude-env here, with the step; None when it may (on x86_64,
    HOME is the account's, a safe home folder, and no ~/claude-env yet: one setup made with
    the programs in `names` is ok, with its text)."""
    from phiward import hidden
    if hidden.arch() != "x86_64":
        return Result(False, f"setup makes ~/claude-env only on x86_64 Linux (this is "
                             f"{hidden.arch()}). Next: {REMOTE_STEP}")
    if os.path.realpath(_env_home()) != os.path.realpath(home):
        return Result(False, f"HOME ({_env_home()}) is not your account's home folder ({home}), "
                             "where setup makes ~/claude-env and the guards look. Next: run "
                             "`phiward setup` from a shell whose HOME is your own")
    why = _home_problem(home)
    if why:
        step = ("run `chmod g-w ~` in your own terminal, then `phiward setup` again"
                if why == selfcheck.HOME_PROBLEM else config.DOCTOR_STEP)
        return Result(False, f"setup does not make ~/claude-env here: {why}. Next: {step}")
    why = _records_problem(home)
    if why:
        return Result(False, f"setup cannot read its records in ~/.config/phiward ({why}). "
                             f"Next: {RECORDS_STEP}")
    now = state(home)
    if now == "ours":
        return (_drop_others(home, names=names) or _lacks(home, names)
                or Result(True, "~/claude-env is there already (setup made it)."))
    if now == "placeholder":
        return Result(False, f"~/claude-env is an empty file. Next: {PLACEHOLDER_STEP}")
    if now != "none" and not _empty_folder(env_dir(home)):  # an empty one: the move takes it
        unreadable = _look(home)[1]
        if unreadable:
            return Result(False, "setup cannot use the record of ~/claude-env in "
                                 f"~/.config/phiward. Next: {unreadable}")
        what = "has no record" if now == "foreign" else "changed since setup made it"
        return Result(False, f"~/claude-env is there and {what}. Next: {MOVE_STEP}")
    return None


def work_parent(home: str) -> Tuple[str, Optional[Result]]:
    """`~/.phiward/claude-env-new`, made 0700 where missing, for the fresh work folders; with the
    refusal when another account can change it or it is not on the home folder's file system
    (the env is moved into place with one rename)."""
    parent = new_parent(home)
    for d in (os.path.dirname(parent), parent):  # 700 whatever the umask (`mkdir -p` is not)
        if os.path.islink(d):  # never through a link (safe_path follows one): nothing made
            break
        if not os.path.lexists(d):
            os.mkdir(d, 0o700)
            os.chmod(d, 0o700)
    why = _work_parent_problem(parent)
    if why:
        return parent, _work_parent_refusal(parent, why)
    if not _same_fs(parent, home):
        return parent, Result(False, f"{parent} and {home} are on different file systems, so "
                                     "setup cannot move the env into place in one step. Next: "
                                     + REMOTE_STEP)
    return parent, None


def tool_problem(home: str) -> Optional[Result]:
    """The refusal when the pinned micromamba is not in `~/.phiward/tools`, with the steps that
    fetch it and the bundle's way for a node with no internet; None when it is there."""
    tool = tool_path(home)
    if _pinned_tool(tool):
        return None
    what = "is not there" if not os.path.lexists(tool) else "is not the pinned one"
    return Result(False, f"the micromamba setup runs ({tool}) {what}. Next: " + fetch_step(home)
                  + "\nNo internet on this node: " + BUNDLE_STEP, fetch=True)


def _urlopen(url: str, timeout: float):
    return urllib.request.urlopen(url, timeout=timeout)  # noqa: S310 - a fixed https URL


def _take_member(pkg: str, out: str) -> str:
    """Copy the regular file MICROMAMBA_MEMBER of the package `pkg` to `out`, a new file; nothing
    else in the package is written. "" when done, else why not."""
    with tarfile.open(pkg, "r:bz2") as tf:
        m = next((m for m in tf if m.name == MICROMAMBA_MEMBER), None)
        src = tf.extractfile(m) if m is not None and m.isreg() else None
        if m is None or src is None:
            return f"the package holds no file {MICROMAMBA_MEMBER}"
        if m.size > FETCH_CAP:
            return f"{MICROMAMBA_MEMBER} in the package is larger than {FETCH_CAP >> 20} MB"
        fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with src, os.fdopen(fd, "wb") as dst:
            shutil.copyfileobj(src, dst)
    return ""


def fetch(home: str, opener=None) -> Optional[Result]:
    """Download the pinned micromamba to `~/.phiward/tools/micromamba` (setup, after the
    operator's yes to the fix): None when it is there now, else the refusal with the manual
    steps. The conda-forge package is a new file in a fresh work folder (O_EXCL|O_NOFOLLOW),
    read with a socket timeout, a deadline and a size cap. Only when it has its pinned sha256 is
    the one file taken from it; only when that has its own pinned sha256 is it made runnable and
    moved into place by a rename. A link, or a file that is not the operator's, at the target or
    as the tools folder is refused. The hashes are the control: a redirect is normal."""
    def no(why: str) -> Result:
        return Result(False, f"setup could not download micromamba ({why}); nothing was run. "
                             "Next: " + fetch_step(home) + "\nNo internet on this node: "
                             + BUNDLE_STEP)
    try:
        import bz2  # noqa: F401 - tarfile needs it for the package; some Python builds lack it
    except ImportError:
        return no("this Python has no bz2 module, which unpacks it")
    target = tool_path(home)
    tools = os.path.dirname(target)
    try:
        parent, stop = work_parent(home)
        if stop is not None:
            return stop
        if not os.path.lexists(tools):
            os.mkdir(tools, 0o700)
            os.chmod(tools, 0o700)
    except OSError as exc:
        return no(f"{type(exc).__name__}: {exc}")
    why = selfcheck.safe_path(tools)
    if why or os.path.islink(tools):
        return no(f"{tools}: {why or 'it is a link'}")

    def foreign() -> str:
        """Why the target may not be replaced: a link, or not a file of the operator's."""
        try:
            st = os.lstat(target)
        except FileNotFoundError:
            return ""
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1:
            return (f"{target} is a link or not a file of yours; move it aside in your own "
                    "terminal")
        return ""
    if foreign():
        return no(foreign())
    work = ""
    try:
        work = tempfile.mkdtemp(dir=parent)
        pkg = os.path.join(work, "micromamba.tar.bz2")
        fd = os.open(pkg, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        h = hashlib.sha256()
        size = 0
        end = time.monotonic() + FETCH_DEADLINE
        with os.fdopen(fd, "wb") as out:
            try:
                with (opener or _urlopen)(MICROMAMBA_URL, timeout=FETCH_TIMEOUT) as resp:
                    # read1: what one receive gives, so the deadline also holds against a server
                    # that sends a byte at a time (read waits until the whole chunk is there)
                    read = getattr(resp, "read1", resp.read)
                    while True:
                        if time.monotonic() > end:
                            return no(f"it took longer than {FETCH_DEADLINE} s")
                        chunk = read(1 << 16)
                        if not chunk:
                            break
                        if time.monotonic() > end:
                            return no(f"it took longer than {FETCH_DEADLINE} s")
                        size += len(chunk)
                        if size > FETCH_CAP:
                            return no(f"the file is larger than {FETCH_CAP >> 20} MB")
                        h.update(chunk)
                        out.write(chunk)
            except socket.timeout:
                return no(f"no answer within the {FETCH_TIMEOUT} s timeout")
            except Exception as exc:  # noqa: BLE001 - the network, TLS, HTTP: all refuse
                return no(f"{type(exc).__name__}: {exc}")
        if h.hexdigest() != MICROMAMBA_PKG_SHA256 or _sha256(pkg) != MICROMAMBA_PKG_SHA256:
            return no(f"the package is not micromamba {MICROMAMBA_VERSION} that phiward pins "
                      "(its sha256 differs)")
        part = os.path.join(work, "micromamba")
        why = _take_member(pkg, part)
        if why:
            return no(why)
        if _sha256(part) != MICROMAMBA_SHA256:
            return no(f"the file is not micromamba {MICROMAMBA_VERSION} that phiward pins "
                      "(its sha256 differs)")
        os.chmod(part, 0o700)
        if foreign():  # it appeared while the download ran
            return no(foreign())
        os.rename(part, target)
    except (OSError, EOFError, tarfile.TarError) as exc:
        return no(f"{type(exc).__name__}: {exc}")
    finally:
        if work:
            safeio.remove_tree(work)
    return None if _pinned_tool(target) else no("it changed while setup moved it into place")


def build(home: str, work: str, only_socat: bool = False, extra: Tuple[str, ...] = (),
          extra_env: Optional[Dict[str, str]] = None) -> Tuple[str, Optional[Result]]:
    """Make the env in `work/env` with the pinned micromamba (module docstring, steps 1 to 3 up
    to the manifest): (its path, None), or ("", the refusal). `extra` arguments and `extra_env`
    go to each micromamba run (the bundle's `--platform linux-64`)."""
    stop = tool_problem(home)
    if stop is not None:
        return "", stop
    tool = tool_path(home)
    mm = os.path.join(work, "micromamba")
    shutil.copyfile(tool, mm)
    os.chmod(mm, 0o700)
    if _sha256(mm) != MICROMAMBA_SHA256:
        return "", Result(False, f"{tool} changed while setup copied it. Next: "
                                 + fetch_step(home))
    explicit = os.path.join(work, "explicit.txt")
    with open(explicit, "w", encoding="utf-8") as fh:
        fh.write("@EXPLICIT\n" + "".join(f"{u}#{md5}\n" for u, md5, _s in PACKAGES))
    new = os.path.join(work, "env")
    os.mkdir(os.path.join(work, "home"), 0o700)
    base = [mm, "create", "--no-rc", "--always-copy", "--yes", "--skip-run-link-scripts",
            "--prefix", new, "--file", explicit] + list(extra)
    env = dict(_clean_env(home, work), **(extra_env or {}))
    r = subprocess.run(base + ["--download-only"], env=env,
                       capture_output=True, text=True, timeout=CREATE_TIMEOUT)
    if r.returncode != 0:
        return "", Result(False, "micromamba could not download the packages ("
                          + _last_line((r.stdout or "") + "\n" + (r.stderr or ""))
                          + "). Next: check the network or the proxy, or " + REMOTE_STEP
                          + ". No internet on this node: " + BUNDLE_STEP)
    for url, _md5, sha in PACKAGES:
        got = os.path.join(work, "pkgs", "https", url.split("://", 1)[1])
        try:
            ok = _sha256(got) == sha
        except OSError:
            ok = False
        if not ok:
            return "", Result(False, f"the archive {os.path.basename(url)} is not the one "
                                     f"phiward pins; nothing was made. Next: {REMOTE_STEP}")
    r = subprocess.run(base + ["--offline"], env=env,
                       capture_output=True, text=True, timeout=CREATE_TIMEOUT)
    if r.returncode != 0 or not os.path.isdir(new):
        return "", Result(False, "micromamba could not make the env from the checked packages ("
                          + _last_line((r.stdout or "") + "\n" + (r.stderr or ""))
                          + "). Next: " + REMOTE_STEP)
    names = ("socat",) if only_socat else ("bwrap", "socat")
    sb = os.path.join(new, "sandbox-bin")
    os.mkdir(sb)
    for name in names:
        shutil.copyfile(os.path.join(new, "bin", name), os.path.join(sb, name))
        os.chmod(os.path.join(sb, name), 0o755)
    remove_group_write(new)
    return new, None


def place(home: str, work: str, new: str, names: Tuple[str, ...], start: float,
          made: str) -> Result:
    """Take the manifest of the env in `new`, judge `names` in its sandbox-bin, probe its bwrap
    (when it has one), write the manifest as its record and move the env to ~/claude-env with
    one rename (module docstring). `made` says what it holds, for the operator."""
    sb = os.path.join(new, "sandbox-bin")
    try:
        first = manifest(new)
    except ValueError as exc:
        return Result(False, f"the new env cannot be recorded ({exc}). Next: {REMOTE_STEP}")
    for name in names:
        bad = claude_settings.sandbox_program_problem(name, sb, "", home)
        if bad is not None:
            return Result(False, f"the new {name} is refused: {bad.text}. Next: {bad.step}")
    sock_dir = ""
    try:
        if "bwrap" in names:
            sock_dir = work if len(work) < 80 else tempfile.mkdtemp(prefix="phiward-")
            sock = os.path.join(sock_dir, "FAKE.sock")
            s = socket.socket(socket.AF_UNIX)
            try:
                s.bind(sock)
                answer, reason, _step = _probe(os.path.join(sb, "bwrap"), sock)
            finally:
                s.close()
            if answer != "yes":
                return Result(False, "the new bubblewrap did not pass the check ("
                              + (reason or answer) + "); nothing was made. Next: " + REMOTE_STEP)
    finally:
        if sock_dir and sock_dir != work:
            safeio.remove_tree(sock_dir)
    target = env_dir(home)
    rec = record_for(home, first)
    os.makedirs(os.path.dirname(rec), mode=0o700, exist_ok=True)
    # the record first: it vouches only for an env with exactly these files, so one left by an
    # interrupt or a kill is harmless. Then one rename: a folder moved over nothing or an empty
    # folder takes the name; over a folder with something in it, a file or a link it fails, and
    # what is there stays. Nothing is ever undone. The work folder is touched first: while it
    # is fresh, another run keeps the record of the env in it (`_in_flight`)
    os.utime(work)
    if _reads(rec) != first:  # missing, or one of that name it cannot use: its name says these
        try:                  # files, so it is written anew (a link is replaced, not followed)
            safeio.write_new(rec, first)
        except OSError as exc:
            return Result(False, f"setup cannot write its record ~/.config/phiward/"
                                 f"{os.path.basename(rec)} ({exc.strerror}); nothing was "
                                 f"placed. Next: {_write_step(home, rec)}")
    try:
        os.rename(new, target)
    except OSError as exc:  # the move happened and reported an error (an NFS retry) only when
        if os.path.lexists(new) or not _holds(target, first):  # its env is there, not here
            return _after_error(home, names, exc)
    # one look decides what is there now (`_drop_others`); the move happened, so "Made" first
    done = (f"Made ~/claude-env in {time.monotonic() - start:.0f} s: {made} in "
            "~/claude-env/sandbox-bin.")
    stop = _drop_others(home, rec, names)
    # "Made" first even when not ok: setup counts the env it placed among its writes
    return Result(False, f"{done} But {stop.text}") if stop else Result(True, done)


def _holds(path: str, text: str) -> bool:
    try:
        return manifest(path) == text
    except (OSError, ValueError):
        return False


def _reads(path: str) -> str:
    try:
        return safeio.read_text(path)
    except (OSError, ValueError, UnicodeDecodeError):
        return ""


def _after_error(home: str, names: Tuple[str, ...], exc: OSError) -> Result:
    """The move failed: what is at ~/claude-env decides. Nothing there: the error, and run
    setup again. Setup's env with all `names` (another setup's, or this one's when the move
    happened but reported an error): kept, ok. An empty folder: `rmdir`. Else the step."""
    now = state(home)
    if now == "none":
        return Result(False, f"setup could not move the new env to ~/claude-env "
                             f"({type(exc).__name__}: {exc}). Next: run `phiward setup` again")
    if now == "ours":
        return (_lacks(home, names) or _drop_others(home, names=names)
                or Result(True, "~/claude-env is in place (another setup may have made it); "
                                "it is kept."))
    if _empty_folder(env_dir(home)):
        return Result(False, f"setup cannot move its env over the empty folder ~/claude-env "
                             f"({exc.strerror}; a running Claude Code sandbox may hold it). "
                             "Next: close every Claude Code session, then run `rmdir "
                             "~/claude-env` in your own terminal, then `phiward setup` again")
    step = PLACEHOLDER_STEP if now == "placeholder" else MOVE_STEP
    return Result(False, f"~/claude-env appeared while setup made it ({exc.strerror}). "
                         f"Next: {step}")


def make(home: str, only_socat: bool = False) -> Result:
    """Make `~/claude-env` (module docstring). (ok, what to tell the operator, with the step
    when not ok). Its work folder is removed on every way out, an interrupt included."""
    start = time.monotonic()
    names = ("socat",) if only_socat else ("bwrap", "socat")
    stop = preflight(home, names)
    if stop is not None:
        return stop
    stop = tool_problem(home)
    if stop is None:
        parent, stop = work_parent(home)
    if stop is not None:
        return stop
    work = tempfile.mkdtemp(dir=parent)
    try:
        new, stop = build(home, work, only_socat)
        if stop is not None:
            return stop
        what = "socat" if only_socat else "bubblewrap 0.13.1 and socat 1.8.1.3"
        return place(home, work, new, names, start, what)
    except (OSError, subprocess.SubprocessError) as exc:
        return Result(False, f"setup could not make ~/claude-env ({type(exc).__name__}: {exc}). "
                             f"Next: {REMOTE_STEP}")
    finally:
        safeio.remove_tree(work)


# --- the PATH line -------------------------------------------------------------------------------

def _shell(shell: str) -> str:
    name = os.path.basename(shell or "")
    return "csh" if name in ("tcsh", "csh") else ("zsh" if name == "zsh" else "sh")


def path_line(shell: str) -> str:
    if _shell(shell) == "csh":
        return ('if ( ":${PATH}:" !~ *":${HOME}/claude-env/sandbox-bin:"* ) '
                'setenv PATH "${HOME}/claude-env/sandbox-bin:${PATH}"')
    return ('case ":$PATH:" in *":$HOME/claude-env/sandbox-bin:"*) ;; '
            '*) PATH="$HOME/claude-env/sandbox-bin:$PATH"; export PATH;; esac')


def start_file(home: str, shell: str, env=None) -> str:
    """The start file the PATH line goes into, or "" when there is none (setup never makes
    one): bash's .bashrc, else its login files; zsh's .zshrc (under $ZDOTDIR when set); tcsh's
    .tcshrc, else .cshrc; another sh's .profile."""
    env = os.environ if env is None else env
    kind, name = _shell(shell), os.path.basename(shell or "")
    if kind == "csh":
        names = [os.path.join(home, n) for n in (".tcshrc", ".cshrc")]
    elif kind == "zsh":
        zdot = env.get("ZDOTDIR", "")
        names = [os.path.join(zdot if zdot.startswith("/") else home, ".zshrc")]
    elif name in ("bash", ""):
        names = [os.path.join(home, n) for n in (".bashrc", ".bash_profile", ".bash_login",
                                                  ".profile")]
    else:
        names = [os.path.join(home, ".profile")]
    for p in names:
        if os.path.lexists(p):
            return p
    return ""


def _trusted(f: str, st: os.stat_result) -> str:
    """Why the start file `f` (its lstat `st`) may be changed by someone else, or "": it is a
    regular file (not a link), the operator's, writable by nobody else, in a folder no other
    account can change."""
    if stat.S_ISLNK(st.st_mode):
        return "it is a link"
    if not stat.S_ISREG(st.st_mode):
        return "it is not a regular file"
    if st.st_uid != os.getuid():
        return "it is not yours"
    if st.st_mode & 0o022:
        return "others in its group (or anyone) can change it"
    why = selfcheck.safe_path(os.path.dirname(f))
    return f"its folder can be changed by another account ({why})" if why else ""


def has_path_line(f: str, shell: str) -> bool:
    """Whether the start file `f` holds the PATH line setup writes, as a line of its own, read
    only. It counts only in a file nobody else can change (`_trusted`); a second name (a hard
    link) does not matter for a read. Fail-closed: a file that cannot be read does not count."""
    try:
        if _trusted(f, os.lstat(f)):
            return False
        return path_line(shell) in (ln.strip() for ln in safeio.read_text(f).splitlines())
    except (OSError, UnicodeDecodeError):
        return False


def path_line_file(home: str, shell: str, env=None) -> str:
    """The start file of `shell` when setup's ~/claude-env is there (its record matches) and
    that file holds the PATH line (`has_path_line`): a new shell has ~/claude-env/sandbox-bin.
    Else "". Read only; a file that cannot be read does not count."""
    f = start_file(home, shell, env)
    if not f or not has_path_line(f, shell) or state(home) != "ours":
        return ""
    return f


def _chosen(f: str, shell: str) -> str:
    """Which start file setup chose, and why; another shell needs the lines too."""
    name = os.path.basename(shell or "") or "sh"
    return (f"\nsetup chose {f} because your login shell ($SHELL) is {name}. If you work in "
            "another shell (one this file starts, for example), add the two lines to that "
            "shell's start file too.")


def add_path_line(home: str, shell: str, env=None) -> Tuple[bool, str]:
    """(in the start file now, what to tell the operator). A line already there is recognised
    read only (`has_path_line`). Else the line is written, or printed with the reason it was
    not: there is no start file (setup makes none), or it is a link, has a second name (a write
    would change the other file too), or someone else can change it (`_trusted`)."""
    line = path_line(shell)
    show = ("Add these two lines to your shell's start file, then open a new shell:\n"
            f"  {MARK}\n  {line}")
    f = start_file(home, shell, env)
    if not f:
        name = os.path.basename(shell or "") or "your shell"
        return False, f"Not written: there is no start file for {name} in {home}.\n" + show
    if has_path_line(f, shell):
        return True, (f"{f} has the PATH line already (read, not changed). Open a new shell."
                      + login_note(f) + _chosen(f, shell))
    try:
        st = os.lstat(f)
        why = _trusted(f, st)
        if not why and st.st_nlink != 1:
            why = (f"it is a hard link ({st.st_nlink} names), so a write would change the other "
                   "file too")
        if not why and MARK in safeio.read_text(f):
            why = "it has phiward's mark line but not the PATH line under it; fix or remove it"
        if why:
            return False, f"Not written to {f}: {why}.\n" + show
        safeio.append_line(f, f"\n{MARK}\n{line}\n")
    except (OSError, UnicodeDecodeError) as exc:
        return False, f"Not written to {f}: it cannot be read or written ({type(exc).__name__}).\n" + show
    return True, (f"Added the PATH line to {f}. Open a new shell." + login_note(f)
                  + _chosen(f, shell))


def login_note(f: str) -> str:
    """When the line is in `.bashrc` and bash's login file (the first of .bash_profile,
    .bash_login, .profile that is a readable file, as bash picks it) does not name `.bashrc`:
    a login shell does not get the line. Nothing when that file cannot be read here."""
    if os.path.basename(f) != ".bashrc":
        return ""
    home = os.path.dirname(f)
    for n in (".bash_profile", ".bash_login", ".profile"):
        p = os.path.join(home, n)
        if os.path.isfile(p) and os.access(p, os.R_OK):
            try:
                if ".bashrc" in safeio.read_text(p, follow=True):
                    return ""
            except (OSError, UnicodeDecodeError):
                return ""
            return (f"\nNote: {p} does not read ~/.bashrc, so a login shell (ssh) does not get "
                    f"this PATH. Add the two lines from {f} there too, or have it read "
                    "~/.bashrc.")
    return ""


def new_shell(f: str, shell: str) -> Tuple[str, str]:
    """(the command that opens a shell which reads the start file `f`, login_note's text): for
    .bashrc `exec bash -i`, since a bash login shell reads it only through bash's login file;
    else `exec $SHELL -l`. With no SHELL, "" (that line would run `exec -l`): open a new
    terminal."""
    if os.path.basename(f) == ".bashrc":
        return "exec bash -i", login_note(f).strip()
    return ("exec $SHELL -l" if shell else ""), ""
