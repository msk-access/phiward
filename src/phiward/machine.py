"""What this machine can do: the rows setup's first screen, doctor and the session note show.

Mode A's row comes from the judgement of the bwrap Claude Code's sandbox runs (PR 3) and, for a
judged bwrap only, from one probe: can it hide a socket, as the sandbox's lists need? The probe
makes a socket of its own in a private folder (`own_socket_probe`), then runs that bwrap by its
real path with a minimal environment and one deadline; it binds over the socket inside bwrap's
own mount namespace. No other bwrap is run (no `--version`). socat's row: is there a socat on
the PATH Mode A's row reads. The gateway's row is `confine.self_test()`. Mode B's row is what
`phiward launch` refuses on this machine, whatever the project; the launchers row is launch's
self-check of phiward's own files. The answers pick a message, setup skips the gateway's
questions only where the gateway cannot run on this machine (`gateway_cannot_run`, doctor's
rule; another "no" and "unknown" never skip; a skipped question is never looser than its Enter), and `install claude --write` refuses only where the probe says no (the bubblewrap
cannot hide a socket: `is_no_step`); for a "no" because there is no bwrap, it writes, with a note.
No guard, hook decision, wiring or launch reads them: only doctor, setup, install's check and
the session note import this module (a test checks it). No sandbox list reads the answer.
"""

import os
import platform
import socket
import stat
import subprocess
import sys
import tempfile
import time
from collections import namedtuple
from typing import List, Optional, Tuple

from phiward import config

# groups: the groups setup may accept for a bubblewrap a group may write (claude_settings.Reason)
Row = namedtuple("Row", "part answer text step groups", defaults=((),))

MODE_A = "Mode A, the shell sandbox"
SOCAT = "socat"
GATEWAY = "The gateway (run, copy)"
MODE_B = "Mode B (launch)"
LAUNCHERS = "Your launchers"
ENV = {"PATH": "/usr/bin:/bin"}
DEADLINE = 2.0
REMOTE = "run the agent on your laptop and use `phiward run --remote` to reach this machine"
# the step of a bubblewrap that cannot hide a socket, by arch: setup makes ~/claude-env on x86_64
# only, and [shell] old_bubblewrap counts on x86_64 and aarch64 only (hidden.sockets_blocked)
NO_STEP = ("the operator runs `phiward setup` in their own terminal: it offers to make "
           "~/claude-env with a bubblewrap from conda-forge that can hide a socket, "
           "without admin rights. Or run the agent on your laptop and use `phiward run --remote`")
# also the step where Claude Code runs the system's bubblewrap (`_system_step`): the one in
# ~/claude-env would not run
NO_STEP_ARM = ("the operator runs `phiward setup` in their own terminal: it offers [shell] "
               "old_bubblewrap, the last resort. Or run the agent on your laptop and use "
               "`phiward run --remote`, or ask the admins to run `dnf update bubblewrap`")
NO_STEP_OTHER = ("run the agent on your laptop and use `phiward run --remote`, or ask the admins "
                 "to run `dnf update bubblewrap`")


def no_step() -> str:
    """The step of a bubblewrap that cannot hide a socket, on this machine's arch."""
    from phiward import hidden
    a = hidden.arch()
    return NO_STEP if a == "x86_64" else NO_STEP_ARM if a == "aarch64" else NO_STEP_OTHER


def is_no_step(step: str) -> bool:
    """Whether `step` is the step of a bubblewrap that cannot hide a socket (any arch's)."""
    return step in (NO_STEP, NO_STEP_ARM, NO_STEP_OTHER)
NETNS_STEP = ("ask the admins to allow user network namespaces, or use `phiward run --remote` "
              "from your laptop")
NO_BWRAP = "Claude Code's sandbox needs bubblewrap, and there is none on its PATH"
NEEDS_STEP = ("the operator runs `phiward setup` in their own terminal: it offers to make "
              "~/claude-env with bubblewrap and socat from conda-forge, without admin rights. Or "
              "they install bubblewrap with the system's package manager")
NO_SOCAT = ("Claude Code's sandbox needs socat, and there is none on its PATH: with "
            "sandbox.failIfUnavailable (which install sets) Claude Code stops at its start")
SOCAT_STEP = ("the operator runs `phiward setup` in their own terminal: it offers to make "
              "~/claude-env with socat from conda-forge, without admin rights. Or they install "
              "socat with the system's package manager")
SOCAT_FIX_STEP = "fix Mode A first (above): the ~/claude-env setup makes for it holds socat too"
SOCAT_SELF_STEP = ("the operator installs socat with the system's package manager, or from "
                   "conda-forge in a folder below their home (docs/hpc.md), and puts its folder "
                   "first on PATH before they start Claude Code")
CANNOT_RUN = "bwrap --unshare-net cannot run"  # confine.net_namespace_problem's own words

NOTE_WAIT = 3.0  # the session note's wait for `claude --version`: its hook has 10 s in all

_clock = time.monotonic


def _is_socket(p: str) -> bool:
    try:
        return stat.S_ISSOCK(os.lstat(p).st_mode)
    except OSError:
        return False


def listed_sockets(project: str, home: str) -> List[str]:
    """The entries of the effective `denyRead` and `denyWrite` (Claude Code's settings, as
    doctor reads them) that are sockets on this node, by `lstat`. Nothing is run."""
    from phiward import claude_settings
    levels = claude_settings.levels(project, home)
    out: List[str] = []
    seen = set()
    for key in ("denyRead", "denyWrite"):
        for p in claude_settings._paths(levels, project, home, None, key, deny=True):
            real = os.path.realpath(p)
            if real not in seen and _is_socket(p):
                seen.add(real)
                out.append(p)
    return out


def socket_probe(bwrap: str, sock: str, run=None, deadline: float = DEADLINE,
                 sysctl: str = "") -> Tuple[str, str, str]:
    """(answer, reason, step): does `bwrap` hide `sock` in both forms sandbox-runtime uses?
    yes only when the control run and both forms work and `sock` is still a socket after; no
    only when the control works and a form fails; unknown otherwise. `bwrap` must already be
    judged: this runs it."""
    from phiward import confine
    run = run or subprocess.run
    real = os.path.realpath(bwrap)
    end = _clock() + deadline

    def timed(cmd, **k):
        left = end - _clock()
        if left <= 0:
            raise subprocess.TimeoutExpired(cmd, deadline)
        k["timeout"], k["env"] = left, dict(ENV)
        return run([real] + list(cmd[1:]), **k)

    problem = confine.net_namespace_problem(real, sysctl=sysctl, run=timed)
    if problem:
        return ("unknown", f"bubblewrap cannot start a sandbox here ({problem})",
                config.DOCTOR_STEP if problem.startswith(CANNOT_RUN) else NETNS_STEP)
    if not _is_socket(sock):
        return "unknown", f"{sock} is not a socket now", config.DOCTOR_STEP
    for form in (["--ro-bind", "/dev/null", sock], ["--ro-bind", sock, sock]):
        try:
            r = timed([real, "--ro-bind", "/", "/", *form, "--", "/bin/true"],
                      capture_output=True, text=True)
        except (OSError, subprocess.SubprocessError) as exc:
            return "unknown", f"bwrap did not finish ({type(exc).__name__})", config.DOCTOR_STEP
        if r.returncode != 0:
            lines = (r.stderr or "").strip().splitlines()
            return ("no", "the bubblewrap here cannot hide a socket ("
                    + (lines[-1] if lines else f"exit {r.returncode}") + ")", no_step())
    if not _is_socket(sock):
        return "unknown", f"{sock} changed while it was checked", config.DOCTOR_STEP
    return "yes", "", ""


def _on_tmpfs(path: str) -> bool:
    """Whether the mount that holds `path` (a real path) is a tmpfs, by /proc/self/mountinfo."""
    best, kind = "", ""
    try:
        with open("/proc/self/mountinfo", encoding="utf-8", errors="replace") as fh:
            for ln in fh:
                left, sep, right = ln.partition(" - ")
                f = left.split()
                if not sep or len(f) < 5 or not right.split():
                    continue
                mp = f[4].replace("\\040", " ")
                if (path == mp or path.startswith(mp.rstrip("/") + "/")) and len(mp) >= len(best):
                    best, kind = mp, right.split()[0]
    except OSError:
        return False
    return kind == "tmpfs"


def _private(st: os.stat_result) -> bool:
    return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077


SHM = "/dev/shm"


def _shared_tmpfs(st: os.stat_result) -> bool:
    """A folder root or the user owns, that no other account may write, or only with the sticky
    bit (no one may rename or remove another's folder there, as in /dev/shm)."""
    return (stat.S_ISDIR(st.st_mode) and st.st_uid in (0, os.getuid())
            and (not st.st_mode & 0o022 or bool(st.st_mode & stat.S_ISVTX)))


def _probe_parent(home: str) -> str:
    """Where the probe's own folder goes, each a tmpfs (as /run, which holds the KCM socket):
    $XDG_RUNTIME_DIR when it is the user's own and 0700; else `SHM` when only the sticky bit
    lets others write it (the probe's own mkdtemp folder there is 0700); else `~/.phiward`
    (made 0700 when missing). `~/.phiward` is often on NFS: whether a bubblewrap hides a socket
    there as it does on a tmpfs is not measured. OSError when `~/.phiward` is not a folder of
    the user's own that no one else may write, or when another account can change the home
    folder or a folder above it (`selfcheck.safe_path`)."""
    xdg = os.environ.get("XDG_RUNTIME_DIR", "")
    if xdg.startswith("/"):
        try:
            if _private(os.lstat(xdg)) and _on_tmpfs(os.path.realpath(xdg)):
                return xdg
        except OSError:
            pass
    try:
        if _shared_tmpfs(os.lstat(SHM)) and _on_tmpfs(os.path.realpath(SHM)):
            return SHM
    except OSError:
        pass
    from phiward import selfcheck
    why = selfcheck.safe_path(home)  # else another account could put its folder there
    if why:
        raise OSError(1, why, home)
    d = os.path.join(home, ".phiward")
    if not os.path.lexists(d):
        os.mkdir(d, 0o700)
    st = os.lstat(d)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o022:
        raise OSError(1, "not a folder only you may write", d)
    return d


def _bind(s: socket.socket, folder: str) -> str:
    """Bind `s` at `folder`/s; a path too long for a socket address is bound through the
    folder's descriptor (/proc/self/fd). The path bwrap is given."""
    path = os.path.join(folder, "s")
    if len(os.fsencode(path)) < 100:
        s.bind(path)
        return path
    fd = os.open(folder, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        s.bind(f"/proc/self/fd/{fd}/s")
    finally:
        os.close(fd)
    return path


def own_socket_probe(bwrap: str, home: str, run=None, sysctl: str = "") -> Tuple[str, str, str]:
    """`socket_probe` on a socket phiward makes for it, in a fresh 0700 folder (`_probe_parent`),
    removed after: the answer does not depend on the sockets this node has. A socket that cannot
    be made is unknown."""
    from phiward import safeio
    try:
        folder = tempfile.mkdtemp(prefix="probe-", dir=_probe_parent(home))
    except OSError as exc:
        return ("unknown", f"phiward could not make a folder for its own socket "
                f"({type(exc).__name__})", config.DOCTOR_STEP)
    s = None
    try:
        try:
            s = socket.socket(socket.AF_UNIX)
            sock = _bind(s, folder)
        except OSError as exc:
            return ("unknown", f"phiward could not make its own socket ({type(exc).__name__})",
                    config.DOCTOR_STEP)
        return socket_probe(bwrap, sock, run=run, sysctl=sysctl)
    finally:
        if s is not None:
            s.close()
        safeio.remove_tree(folder)


def _first(name: str, path: str) -> str:
    """The `name` on `path` as `_sandbox_program` finds it (an executable file, in order)."""
    for d in path.split(":"):
        f = os.path.join(d, name)
        if os.path.isfile(f) and os.access(f, os.X_OK):
            return f
    return ""


def system_bwrap() -> Optional[str]:
    from phiward import confine
    return confine.system_bwrap()


def _runs_system(wait: float) -> Optional[bool]:
    """Whether the installed Claude Code runs the system's bwrap when there is one
    (VERSION_SYSTEM_BWRAP), None when it gives no version."""
    from phiward import claude_settings
    v = claude_settings.claude_version(timeout=wait)
    return None if v is None else v >= claude_settings.VERSION_SYSTEM_BWRAP


def mode_a(project: str, home: str, run=None, sysctl: str = "", wait: float = 20.0
           ) -> Optional[Row]:
    """Mode A's row on Linux (None elsewhere): a judgement refusal (group write among them) is
    unknown and runs nothing; no bwrap is no; else the control run, and the probe on a socket of
    its own (`own_socket_probe`). `project` is the one the hook judges ("" for none: setup).
    Anything it cannot look at is unknown."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        return _mode_a(project, home, run, sysctl, wait)
    except Exception as exc:  # noqa: BLE001 - a message: setup and doctor must not stop here
        return Row(MODE_A, "unknown", f"phiward could not check it ({type(exc).__name__})",
                   config.DOCTOR_STEP)


def _managed_program(key: str, project: str, home: str) -> Optional[Tuple[str, str]]:
    """(why, step) when the managed settings name a program for the sandbox (`sandbox.<key>`),
    which phiward does not check, or one of them cannot be read; else None."""
    from phiward import claude_settings
    for lvl, p, data in claude_settings.levels(project, home):
        if lvl != "managed":
            continue
        if data is None and os.path.lexists(p):  # it may name one: no answer
            return (f"phiward cannot read the managed settings {p}",
                    f"ask the admins whether they set sandbox.{key}")
        named = claude_settings._at(data, ("sandbox", key))
        if named is not None:
            return (f"the managed settings set sandbox.{key} ({named}), which phiward does not "
                    "check", f"ask the admins whether that {key[:-4]} is there and runs")
    return None


def _mode_a(project: str, home: str, run, sysctl: str, wait: float) -> Row:
    from phiward import claude_settings
    r = claude_settings.sandbox_programs_reason(project, home)
    if r is not None:
        return Row(MODE_A, "unknown", r.text, r.step, r.groups)
    paths = claude_settings.sandbox_paths(project, home)
    path, src = paths[0] if paths else (os.environ.get("PATH", ""), "")
    r, _warnings, _prefix, _bindir = claude_settings._sandbox_program("bwrap", path, project,
                                                                      home, src)
    if r is not None:
        return Row(MODE_A, "unknown", r.text, r.step, r.groups)
    managed = _managed_program("bwrapPath", project, home)
    if managed is not None:
        return Row(MODE_A, "unknown", *managed)
    first, own = _first("bwrap", path), system_bwrap() or ""
    if not first and not own:
        return Row(MODE_A, "no", NO_BWRAP, NEEDS_STEP)

    def probe(bwrap: str) -> Tuple[str, str, str]:
        return own_socket_probe(bwrap, home, run=run, sysctl=sysctl)
    good = "it hides a socket, as the sandbox's lists need"
    if not own or (first and os.path.realpath(own) == os.path.realpath(first)):
        answer, reason, step = probe(first)
        if own and answer == "no":  # ~/claude-env helps only a Claude Code that would run it
            step = step if _runs_system(wait) is False else _system_step()
        return Row(MODE_A, answer, reason or good, step)
    # two bubblewraps: which one runs is a matter of Claude Code's version
    since = claude_settings.version_text(claude_settings.VERSION_SYSTEM_BWRAP)
    runs = _runs_system(wait)
    if runs is False and first:
        answer, reason, step = probe(first)
        if answer == "yes":
            step = (f"after an update to Claude Code {since} or newer, run `phiward doctor`: it "
                    f"then runs the system's bubblewrap ({own}), not this one")
        return Row(MODE_A, answer, reason or good, step)
    answer, reason, step = probe(own)
    if runs is None and first and probe(first)[0] != answer:
        return Row(MODE_A, "unknown", f"{first} and {own} do not both hide a socket, and phiward "
                   f"cannot read Claude Code's version (from {since} on it runs {own})",
                   "run `claude --version`; `phiward doctor` says why phiward cannot, or asks "
                   "again")
    if answer == "no":
        reason += f"; Claude Code {since} and newer runs the system's ({own}), whatever is on PATH"
        step = _system_step()
    return Row(MODE_A, answer, reason or good, step)


def _system_step() -> str:
    """The step where the system's bubblewrap runs and cannot hide a socket: never the one that
    makes ~/claude-env, which Claude Code would not run."""
    from phiward import hidden
    return NO_STEP_ARM if hidden.arch() == "x86_64" else no_step()


def socat(project: str, home: str, mode_a_answer: Optional[str]) -> Optional[Row]:
    """socat's row on Linux (None elsewhere): is there a socat on the PATH Mode A's row reads
    (absolute entries only: Claude Code does not look in setup's own folder)? Presence only:
    whether it is safe to run is the hook's judgement, which Mode A's row reports. The step of a
    "no" follows Mode A's answer, as setup's offers do. When the managed settings name a socat
    (`sandbox.socatPath`), or one of them cannot be read, the answer is unknown: phiward does
    not check that file."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        return _socat(project, home, mode_a_answer)
    except Exception as exc:  # noqa: BLE001 - a message: setup must not stop here
        return Row(SOCAT, "unknown", f"phiward could not check it ({type(exc).__name__})",
                   config.DOCTOR_STEP)


def _socat(project: str, home: str, mode_a_answer: Optional[str]) -> Row:
    from phiward import claude_settings, hidden
    managed = _managed_program("socatPath", project, home)
    if managed is not None:
        return Row(SOCAT, "unknown", *managed)
    paths = claude_settings.sandbox_paths(project, home)
    path, _src = paths[0] if paths else (os.environ.get("PATH", ""), "")
    dirs = [d for d in path.split(":") if d.startswith("/")]
    found = _first("socat", ":".join(dirs)) if dirs else ""  # "" would be the current folder
    if found:
        return Row(SOCAT, "yes", f"Claude Code's sandbox runs {found}", "")
    # with a system bubblewrap, setup may make no env for Mode A: socat has a step of its own
    # (setup's socat env is for x86_64 only)
    if mode_a_answer == "no" and system_bwrap():
        mode_a_answer = "yes" if hidden.arch() == "x86_64" else ""
    step = {"yes": SOCAT_STEP, "no": SOCAT_FIX_STEP}.get(mode_a_answer or "", SOCAT_SELF_STEP)
    return Row(SOCAT, "no", NO_SOCAT, step)


def gateway() -> Row:
    """The gateway's row: `confine.self_test()`, as doctor's confinement line says it."""
    from phiward import confine
    try:
        why = confine.self_test()
    except Exception as exc:  # noqa: BLE001 - a message: setup must not stop here
        return Row(GATEWAY, "unknown", f"phiward could not check it ({type(exc).__name__})",
                   config.DOCTOR_STEP)
    if why is None:
        return Row(GATEWAY, "yes", "", "")
    if why.startswith(confine.BACKEND_FAILED):  # the test did not finish: no answer
        return Row(GATEWAY, "unknown", why, config.DOCTOR_STEP)
    return Row(GATEWAY, "no", why, REMOTE)


def gateway_cannot_run(row: Row) -> bool:
    """Whether the gateway's row is a definite "no" for this machine: no confinement backend, or
    a kernel with no Landlock (the gateway's helper says so at its start). Only these two: any
    other "no" may be about this process or a folder (inside another sandbox, a mode to fix).
    It picks a message only; the broker refuses unapproved programs either way."""
    from phiward import confine
    landlock = confine.LANDLOCK_TOO_OLD.split("%s")[0]
    return row.part == GATEWAY and row.answer == "no" and (
        row.text == confine.NO_BACKEND or landlock in row.text)


def launchers() -> Row:
    """phiward's own files as `launch` and every wrapped MCP server check them at their start
    (`selfcheck.check_isolated`, in a separate interpreter), with the same refusal and step."""
    from phiward import selfcheck
    try:
        installed, problems = selfcheck.check_isolated()
        if not installed:
            return Row(LAUNCHERS, "unknown" if os.environ.get("PHIWARD_DEV") == "1" else "no",
                       "this phiward has no install record to check itself against (a source "
                       "checkout or an editable install)", "install it with uv tool or pipx")
        if not problems:
            return Row(LAUNCHERS, "yes", "phiward's own files pass its self-check", "")
        step = selfcheck.fix_text(problems, selfcheck._running_package())
        answer = "unknown" if selfcheck._kind(problems[0]) == selfcheck.K_NO_ANSWER else "no"
        return Row(LAUNCHERS, answer, selfcheck.refusal(problems), step)
    except Exception as exc:  # noqa: BLE001 - a message: setup must not stop here
        return Row(LAUNCHERS, "unknown", f"phiward could not check it ({type(exc).__name__})",
                   config.DOCTOR_STEP)


def mode_b(gateway_row: Row, launchers_row: Row) -> Optional[Row]:
    """Mode B's row on Linux (None elsewhere): the start checks of `phiward launch` that do not
    depend on the project (`wholetool.build`), in its order: phiward's own files
    (`launchers_row`), a system bwrap, network namespaces (the sysctl, as launch reads it), the
    architecture's seccomp filter. launch runs no bwrap before its start, so whether that bwrap starts is
    taken from the gateway's test of the same bwrap (`gateway_row`): not yes is unknown."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        return _mode_b(gateway_row, launchers_row)
    except Exception as exc:  # noqa: BLE001 - a message: setup must not stop here
        return Row(MODE_B, "unknown", f"phiward could not check it ({type(exc).__name__})",
                   config.DOCTOR_STEP)


def _mode_b(gateway_row: Row, launchers_row: Row) -> Row:
    from phiward import confine, wholetool
    if launchers_row.answer != "yes":
        return Row(MODE_B, launchers_row.answer, "launch checks phiward's own files first",
                   f"see {LAUNCHERS} below")
    bwrap = confine.system_bwrap()
    if not bwrap:
        return Row(MODE_B, "no", confine.NO_BACKEND, REMOTE)
    why = confine.net_namespace_problem(bwrap, probe=False)
    if why:
        return Row(MODE_B, "no", f"a session needs a network of its own, and {why}", NETNS_STEP)
    arch = confine._machine()
    if arch not in confine._AUDIT_ARCH:
        return Row(MODE_B, "no", f"launch has no seccomp filter for the {arch} architecture",
                   REMOTE)
    if gateway_row.answer != "yes":
        return Row(MODE_B, "unknown", "the gateway's test of the same bubblewrap did not pass, "
                   "so launch may fail at its start", gateway_row.step or config.DOCTOR_STEP)
    abi = wholetool.landlock_abi()
    if abi < wholetool.UNIX_ABI:
        return Row(MODE_B, "yes", f"in the inner mode (Landlock ABI {abi}, below "
                   f"{wholetool.UNIX_ABI}): for Claude Code, launch relies on Claude Code's own "
                   "sandbox to block unix sockets and refuses at its start when it does not; "
                   "other tools get no unix sockets", "")
    return Row(MODE_B, "yes", f"Landlock ABI {abi}", "")


def line(row: Row) -> str:
    out = f"{row.part}: {row.answer}"
    if row.text:
        out += f": {row.text}"
    if row.step:
        out += f". Next: {row.step}"
    return out


def render(rows: List[Optional[Row]]) -> List[str]:
    """setup's first screen."""
    out = [f"What works on this machine ({platform.system()} {platform.release()}, checked now)"]
    for row in rows:
        if row is None:
            continue
        out.append(f"  {row.part} {'.' * max(2, 30 - len(row.part))} {row.answer}")
        if row.text:
            out.append(f"      {row.text}")
        if row.step:
            out.append(f"      Next: {row.step}")
    return out


def session_project(cwd: str) -> str:
    """The project the hook judges (adapters.decide): CLAUDE_PROJECT_DIR, else the call's cwd."""
    return os.environ.get("CLAUDE_PROJECT_DIR") or cwd


def note_line(project: str, home: str, run=None, sysctl: str = "") -> str:
    """The session note's line: only on Linux, only when Claude Code's settings hide a socket
    that exists here, not inside launch, and only when Mode A is not yes. `project` must be the
    one the hook judges (`session_project`)."""
    if not sys.platform.startswith("linux") or not listed_sockets(project, home):
        return ""
    from phiward import wholetool
    if wholetool.already_confined(dict(os.environ)):
        return ""
    row = mode_a(project, home, run=run, sysctl=sysctl, wait=NOTE_WAIT)
    # no bwrap at all: doctor's sandbox check says it to the operator, not the agent
    if row is None or row.answer == "yes" or row.text == NO_BWRAP:
        return ""
    return "phiward, on this machine: " + line(row) + "."
