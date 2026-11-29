"""What this machine can do: the rows setup's first screen, doctor and the session note show.

Mode A's row comes from the judgement of the bwrap Claude Code's sandbox runs (PR 3) and, for a
judged bwrap only, from one probe: does it hide the sockets the sandbox's lists hold? The probe
runs that bwrap by its real path with a minimal environment and one deadline, and writes
nothing: it binds over the listed socket inside bwrap's own mount namespace. The gateway's row
is `confine.self_test()`. The answers only pick a message: no guard, list or wiring reads this
module (a test checks it).
"""

import os
import platform
import shutil
import stat
import subprocess
import sys
import time
from collections import namedtuple
from typing import List, Optional, Tuple

from phiward import config

Row = namedtuple("Row", "part answer text step")

MODE_A = "Mode A, the shell sandbox"
GATEWAY = "The gateway (run, copy)"
ENV = {"PATH": "/usr/bin:/bin"}
DEADLINE = 2.0
REMOTE = "run the agent on your laptop and use `phiward run --remote` to reach this machine"
NO_STEP = ("ask for bubblewrap 0.5 or newer on this node, or run the agent on your laptop and "
           "use `phiward run --remote`")
NETNS_STEP = ("ask the admins to allow user network namespaces, or use `phiward run --remote` "
              "from your laptop")
NEEDS_STEP = ("install bubblewrap with the system's package manager, or without admin rights in "
              "a conda environment (`bubblewrap` and `socat` from conda-forge), and put its bin "
              "folder on the PATH before you start Claude Code")
OLD_BWRAP = ("bubblewrap here is older than 0.5, which cannot hide a socket by path: the Docker "
             "and Kerberos KCM sockets are not in the sandbox's lists, and only Claude Code's "
             "seccomp filter keeps a shell command from them. Check it once: ask the agent to "
             "run `python3 -c 'import socket; socket.socket(socket.AF_UNIX)'` in Bash; it must "
             "fail with \"Operation not permitted\". If it works, do not use Mode A on this node")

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
        return ("unknown", f"bubblewrap cannot start a sandbox here ({problem})", NETNS_STEP)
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
                    + (lines[-1] if lines else f"exit {r.returncode}") + ")", NO_STEP)
    if not _is_socket(sock):
        return "unknown", f"{sock} changed while it was checked", config.DOCTOR_STEP
    return "yes", "", ""


def mode_a(project: str, home: str, run=None, sysctl: str = "") -> Optional[Row]:
    """Mode A's row on Linux (None elsewhere): a judgement refusal or a group-write warning is
    unknown and runs nothing; no bwrap is no; else the control run, and the probe of the first
    listed socket."""
    if not sys.platform.startswith("linux"):
        return None
    from phiward import claude_settings, hidden
    r = claude_settings.sandbox_programs_reason(project, home)
    if r is not None:
        return Row(MODE_A, "unknown", r.text, r.step)
    paths = claude_settings.sandbox_paths(project, home)
    path, src = paths[0] if paths else (os.environ.get("PATH", ""), "")
    r, warnings, prefix, _bindir = claude_settings._sandbox_program("bwrap", path, project,
                                                                    home, src)
    if r is not None:
        return Row(MODE_A, "unknown", r.text, r.step)
    found = shutil.which("bwrap", path=path)
    if not found:
        return Row(MODE_A, "no", "Claude Code's sandbox needs bubblewrap, and there is none on "
                   "its PATH", NEEDS_STEP)
    if warnings:
        return Row(MODE_A, "unknown", warnings[0] + " (until then phiward does not run it)",
                   f"the operator runs `chmod -R go-w {prefix}` in their own terminal")
    socks = listed_sockets(project, home)
    if not socks:
        from phiward import confine
        problem = confine.net_namespace_problem(
            os.path.realpath(found), sysctl=sysctl,
            run=lambda cmd, **k: (run or subprocess.run)(
                cmd, **dict(k, timeout=DEADLINE, env=dict(ENV))))
        if problem:
            return Row(MODE_A, "unknown", f"bubblewrap cannot start a sandbox here ({problem})",
                       NETNS_STEP)
        text = "nothing in the sandbox's lists is a socket here"
        return Row(MODE_A, "yes", OLD_BWRAP if hidden.sockets_left_out() else text, "")
    answer, reason, step = socket_probe(found, socks[0], run=run, sysctl=sysctl)
    return Row(MODE_A, answer, reason or "it hides the sockets the sandbox's lists hold", step)


def gateway() -> Row:
    """The gateway's row: `confine.self_test()`, as doctor's confinement line says it."""
    from phiward import confine
    why = confine.self_test()
    if why is None:
        return Row(GATEWAY, "yes", "", "")
    return Row(GATEWAY, "no", why, REMOTE)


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


def note_line(project: str, home: str, run=None, sysctl: str = "") -> str:
    """The session note's line: only on Linux, only when Claude Code's settings hide a socket
    that exists here, not inside launch, and only when Mode A is not yes."""
    if not sys.platform.startswith("linux") or not listed_sockets(project, home):
        return ""
    from phiward import wholetool
    if wholetool.already_confined(dict(os.environ)):
        return ""
    row = mode_a(project, home, run=run, sysctl=sysctl)
    if row is None or row.answer == "yes":
        return ""
    return ("phiward: Claude Code's sandbox may fail each Bash command here. " + line(row)
            + ".")
