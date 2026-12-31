"""Helpers shared by the test files (made-up trees only; see conftest.py for the fixtures)."""

import json
import os
import re
import subprocess
import time
from pathlib import Path

import pytest

from phiward import config, confine
from phiward.core import SHELL, Action
from phiward.guards import protected_paths


# Whether the gateway's confinement works here (None) or why not: one sandboxed `true`, at
# import (not inside a test, whose PATH is made up). With PHIWARD_REQUIRE_CONFINE=1 (CI) a
# missing backend fails the run instead of skipping the tests that need it. HOME is a made-up
# folder for the call: on macOS the profile is written to ~/.phiward/profiles, never the
# operator's own.


def _self_test():
    import shutil
    import tempfile
    home = tempfile.mkdtemp(prefix="phiward-selftest-home-")
    before = os.environ.get("HOME")
    os.environ["HOME"] = os.path.realpath(home)
    try:
        return confine.self_test()
    finally:
        if before is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = before
        shutil.rmtree(home, ignore_errors=True)


CONFINE_WHY = _self_test()

# `phiward setup` in a child process (the pty drivers): with no socat row, as on macOS. CI and
# the Linux container have bubblewrap but no socat, so the socat offer (PR 6d) would add a
# question there; it is tested in-process (test_v2_setup_socat). setup_cmd imports `machine`
# inside its function, so the change is seen at call time.
# The child is a new interpreter, so conftest's patches do not reach it. It gets no download
# here. As every child of a test, it sees the made-up HOME as the account's home folder
# (conftest's `_children_never_see_the_real_home`) and a PATH with no `claude` on it
# (conftest's `_without_real_claude`): it runs no real `claude` and changes no real folder.
SETUP_LAUNCH = ("import os, sys; sys.path[:] = [p for p in sys.path if p not in ('', '.')]; "
                "import phiward.machine as m; m.socat = lambda *a, **k: None; "
                "import phiward.claude_env as ce; "
                "ce._urlopen = lambda *a, **k: (_ for _ in ()).throw(OSError('FAKE: no network')); "
                "from phiward.cli import main; sys.exit(main())")
# setup's fix-only question (PR 6e), asked on Linux when a user config exists: the pty drivers
# answer "n" to it (they drive the whole dialogue); it is tested in-process
# (test_v2_setup_fix_only)
FIX_ONLY_Q = b"only fix this machine?"


def stub_wiring(monkeypatch, seen=None, ok=True):
    """setup's Wiring step without the real install: a made-up screen (one line) and a write
    that says `ok`. `seen` gets, for each write (a yes), the sandbox-bin its screen was read
    with. The question is real: a test answers it ("y" writes; Enter is No)."""
    from phiward import install, setup_cmd
    last = [""]

    def preview(sandbox_bin=""):
        last[0] = sandbox_bin
        return install.Preview("/FAKE-home/.claude/settings.json", {}, "", ["+ 3 hooks (FAKE)"],
                               [], ["--- FAKE (now)\n", "+++ FAKE (new)\n"], [])

    def wire(pv):
        if seen is not None:
            seen.append(last[0])
        return ok
    monkeypatch.setattr(setup_cmd, "preview_wiring", preview)
    monkeypatch.setattr(setup_cmd, "wire", wire)


def answer(seen: bytes, left: list, fix_only_asked: int) -> "tuple":
    """The pty drivers' next answer for what setup printed so far: "n" to a new fix-only
    question, else the next of `left` at a prompt. (answer or None, fix-only questions seen)."""
    if not seen.rstrip().endswith((b"]", b">")):
        return None, fix_only_asked
    if seen.count(FIX_ONLY_Q) > fix_only_asked:
        return "n", fix_only_asked + 1
    return (left.pop(0) if left else None), fix_only_asked


if CONFINE_WHY and os.environ.get("PHIWARD_REQUIRE_CONFINE") == "1":
    raise RuntimeError(f"confinement is required here but does not work: {CONFINE_WHY}")
needs_confine = pytest.mark.skipif(CONFINE_WHY is not None,
                                   reason=f"no confinement: {CONFINE_WHY}")


class Tty:
    """A stdin that is a terminal: the operator's own (printing paths needs one)."""

    def isatty(self):
        return True


def gone(out, words):
    """No word of `words` is left in `out` (as a whole word)."""
    for word in words.split():
        assert not re.search(rf"(?<![A-Za-z0-9]){re.escape(word)}(?![A-Za-z0-9])", out), (word, out)


def protect(tree, patterns, root="phi", best_effort=True):
    """The user config with the root `tree/<root>` and `patterns`, loaded for the repo.
    `best_effort`: `[shell] best_effort`, on by default here, since most shell tests check the
    text check that it keeps (without it, every unconfined shell call is refused)."""
    Path(os.environ["PHIWARD_CONFIG"]).write_text(
        f'[protected_paths]\nroots = [{json.dumps(f"{tree}/{root}")}]\n'
        f'patterns = {json.dumps(patterns)}\n'
        + ("[shell]\nbest_effort = true\n" if best_effort else ""))
    return config.load(str(tree / "repo"))


def check_shell(tree, cfg, cmd):
    """The hook's decision for a shell command run in the repo."""
    return protected_paths.check(Action(SHELL, str(tree / "repo"), command=cmd), cfg)


def user_settings(tree, data):
    """Claude Code's user settings in the tree's home folder."""
    d = tree / "home" / ".claude"
    d.mkdir(parents=True, exist_ok=True)
    (d / "settings.json").write_text(json.dumps(data))


def git_repo(top: Path):
    """A git repository with one commit."""
    top.mkdir(parents=True, exist_ok=True)

    def git(*a):
        subprocess.run(["git", *a], cwd=top, check=True, capture_output=True)
    git("init", "-q")
    # no background maintenance after the commit: it works in .git while a test removes it
    git("config", "maintenance.auto", "false")
    git("config", "gc.auto", "0")
    (top / "f").write_text("x\n")
    git("add", "f")
    git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "i")


def launcher_by_path(monkeypatch, module, exe):
    """Give the made-up MCP entries of a test module (its UPPER-case constants) the launcher by
    its full path, `phiward` by name never counts as wrapped (test_v2_launcher_identity), and an
    entry id of their own (test_v2_entry_id)."""
    def fix(x):
        if isinstance(x, dict):
            y = {k: fix(v) for k, v in x.items()}
            if y.get("command") == "phiward":
                y["command"] = str(exe)
                args = y.get("args")
                if isinstance(args, list) and args[:1] == ["launch"] and "--entry" not in args:
                    # its own id, as `wrap` gives it (test_v2_entry_id); a copy of the entry
                    # keeps the same one
                    import hashlib
                    eid = hashlib.sha256(repr(args).encode()).hexdigest()[:16]
                    y["args"] = ["launch", "--entry", eid] + args[1:]
            return y
        if isinstance(x, list):
            return [fix(v) for v in x]
        if isinstance(x, tuple):
            return tuple(fix(v) for v in x)
        return x
    for k, v in list(vars(module).items()):
        if k.isupper() and isinstance(v, (dict, list, tuple)):
            monkeypatch.setattr(module, k, fix(v))
    monkeypatch.setattr(module, "PHIWARD", str(exe), raising=False)  # for entries made in a test


def installed_site(tree, scripts=("phiward",), package=True):
    """A made-up installed phiward: site-packages/phiward, its record (with package files, unless
    `package` is false: an editable install), and its bin/ scripts. (record, package, launcher)"""
    site = tree / "inst" / "lib" / "python3" / "site-packages"
    (site / "phiward").mkdir(parents=True)
    (site / "phiward" / "__init__.py").write_text("")
    info = site / "phiward-0.2.0b1.dist-info"
    info.mkdir()
    rows = ["phiward/__init__.py,sha256=x,0"] if package else ["__editable__.phiward.pth,,"]
    bin_ = tree / "inst" / "bin"
    bin_.mkdir(parents=True)
    for n in scripts:
        (bin_ / n).write_text("#!/bin/sh\n")
        (bin_ / n).chmod(0o755)
        rows.append(f"../../../bin/{n},sha256=y,0")
    rows.append("phiward-0.2.0b1.dist-info/RECORD,,")
    (info / "RECORD").write_text("\n".join(rows) + "\n")
    return str(info / "RECORD"), str(site / "phiward"), str(bin_ / "phiward")


def confinement(project, home, roots, patterns, guard=(), env=None, hidden=(), user_data=None):
    """(confined, why not and its step) in one string, for tests that read it so (round 6:
    phiward itself uses `claude_settings.confinement_reason`)."""
    from phiward import claude_settings
    r = claude_settings.confinement_reason(project, home, roots, patterns, guard, env, hidden,
                                           user_data)
    return (True, "") if r is None else (False, f"{r.text}; to fix it: {r.step}")


def write_denied(body, place):
    """Whether a denyWrite entry of the wiring `body` is `place` or a folder above it (install
    writes no entry inside another one), with `~/` read as the test's HOME."""
    home = os.environ["HOME"]
    deny = [os.path.join(home, x[2:]) if x.startswith("~/") else x
            for x in body["sandbox"]["filesystem"]["denyWrite"]]
    return any(place == d or place.startswith(d.rstrip("/") + "/") for d in deny)


def write_file(p, mode=0o644, text="x = 1\n"):
    """A file at `p` (its folders made) with `text` and `mode`."""
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    os.chmod(p, mode)
    return p


def wait_until(cond, seconds=60):
    """Whether `cond()` holds within `seconds`, checked every 0.05 s. The deadline is on the
    monotonic clock, which a change of the wall clock does not move, and `cond` is checked once
    more after it: a wait that a sleep of the machine (a paused VM) outlasted still looks."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return bool(cond())


def ready_line(proc, word="READY", seconds=60):
    """The first line of `proc`'s stdout that starts with `word`, waiting at most `seconds`
    (the test fails at the limit, it does not go on as if the other side were there). It reads
    the pipe's descriptor itself, so a line that came in the same write as an earlier one is
    not left in a buffer `select` cannot see. Call it before anything else reads stdout."""
    import select
    import time
    fd = proc.stdout.fileno()
    end = time.monotonic() + seconds
    data = b""
    while True:
        lines = data.split(b"\n")
        for line in lines[:-1]:
            if line.decode("utf-8", "replace").startswith(word):
                return line.decode("utf-8", "replace") + "\n"
        left = end - time.monotonic()
        r = select.select([fd], [], [], max(0.0, left))[0] if left > 0 else []
        chunk = os.read(fd, 65536) if r else b""
        if not chunk:
            proc.kill()
            raise AssertionError(f"no {word} line within {seconds} s: {data!r}")
        data += chunk


def landlock_abi() -> int:
    """Linux: the kernel's Landlock ABI version (0 without Landlock, and on other systems)."""
    import ctypes
    import sys
    if not sys.platform.startswith("linux"):
        return 0
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    return max(0, libc.syscall(444, None, ctypes.c_size_t(0), ctypes.c_uint32(1)))


# A made-up stand-in for Claude Code's `apply-seccomp` (usage: apply-seccomp CMD [ARG]...):
# it denies socket(AF_UNIX) with EPERM and io_uring with ENOSYS, then runs CMD. With
# works=False it runs CMD with no filter, as a broken or replaced filter would.
_FAKE_FILTER = r'''
import ctypes, os, platform, struct, sys
if WORKS:
    m = platform.machine()
    arch = {"x86_64": 0xC000003E, "aarch64": 0xC00000B7}[m]
    sock = 41 if m == "x86_64" else 198
    ld, jeq, ret = 0x20, 0x15, 0x06
    p = [(ld, 0, 0, 4), (jeq, 1, 0, arch), (ret, 0, 0, 0x80000000), (ld, 0, 0, 0)]
    for n in (425, 426, 427):
        p += [(jeq, 0, 1, n), (ret, 0, 0, 0x50026)]
    p += [(jeq, 0, 3, sock), (ld, 0, 0, 16), (jeq, 0, 1, 1), (ret, 0, 0, 0x50001),
          (ret, 0, 0, 0x7FFF0000)]
    b = b"".join(struct.pack("<HBBI", *i) for i in p)
    buf = ctypes.create_string_buffer(b, len(b))
    class F(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("f", ctypes.c_void_p)]
    fp = F(len(p), ctypes.cast(buf, ctypes.c_void_p))
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(38, 1, 0, 0, 0) != 0 or libc.prctl(22, 2, ctypes.byref(fp), 0, 0) != 0:
        sys.exit("apply-seccomp (made up): the filter could not be set")
os.execvp(sys.argv[1], sys.argv[1:])
'''


# The help of the made-up native build: commander's layout, as Claude Code prints it. As in the
# real binary, some commands are hidden from it (CLAUDE_HIDDEN), and an alias is not shown
CLAUDE_HELP = """Usage: claude [options] [command] [prompt]

Claude Code (made up)

Arguments:
  prompt                      Your prompt

Options:
  -d, --debug [filter]        Debug mode, with an optional filter
  --model <model>             The model for the session
  -p, --print                 Print the answer and exit
  --settings <file-or-json>   Settings to load
  --add-dir <directories...>  More folders
  -h, --help                  Display help for command

Commands:
  doctor                      Check the installation
  logs [options] [id]         Show a background session's log
  mcp                         Configure MCP servers
  ultrareview                 Review in the cloud
  update                      Update Claude Code
  help [command]              display help for command
"""
# its commands: each answers `claude WORD --help` with a Usage line of its own
# (`help` is not one: the real binary reads it as a prompt), and Remote Control's names print a
# help of their own form (USAGE, not Usage:)
CLAUDE_COMMANDS = ("doctor", "logs", "mcp", "ultrareview", "update", "upgrade")
CLAUDE_HIDDEN = ("daemon", "sandbox", "self-hosted-runner")
CLAUDE_REMOTE = ("rc", "remote-control", "remote", "sync", "bridge")


def launch_settings():
    """What `phiward launch --tool claude` passes by --settings below Landlock ABI 9: the file
    `install` writes for `claude --settings`, and the spool writable in Claude Code's sandbox
    (without it, each gateway command of the session failed there)."""
    import copy

    from phiward import install
    want = copy.deepcopy(install.LAUNCH_SETTINGS)
    want["sandbox"]["filesystem"] = {"allowWrite": [os.path.realpath(config.spool_dir())]}
    return want


def fake_native_claude(path, works=True, runs=True, python=False, help=CLAUDE_HELP, bad=None):
    """A made-up stand-in for Claude Code's native build at `path`: started with
    ARGV0=apply-seccomp it is the filter (it denies socket(AF_UNIX), unless not `works`, and runs
    CMD; with runs=False it exits 0 without running CMD), as the real binary carries
    apply-seccomp; otherwise it prints ARGV and its arguments as JSON, or with `python` runs as
    Python with its arguments (python -c CODE ignores the --settings launch adds last). Asked
    `--help` it prints `help`; `WORD --help` prints a Usage of its own for a command (listed or
    hidden), else `help` (a prompt). `bad` maps a WORD to "hang" or "fail" for WORD --help."""
    import sys
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"#!{sys.executable} -IS\nimport json, os, sys\n"
                 f"a = sys.argv[1:]\nbad = {dict(bad or {})!r}\n"
                 "if a == ['--version']:\n    print('2.1.330 (Claude Code)')\n    sys.exit(0)\n"
                 "if a[-1:] == ['--help'] and len(a) <= 2:\n"
                 "    w = a[0] if len(a) == 2 else ''\n"
                 "    if bad.get(w) == 'hang':\n        import time; time.sleep(600)\n"
                 "    if bad.get(w) == 'fail':\n        sys.exit(1)\n"
                 f"    if w in {CLAUDE_COMMANDS + CLAUDE_HIDDEN!r}:\n"
                 "        print('Usage: claude %s [options]\\n\\nA command' % w)\n"
                 f"    elif w in {CLAUDE_REMOTE!r}:\n"
                 "        print('USAGE\\n  claude remote-control [flags]')\n"
                 f"    else:\n        print({help!r}, end='')\n"
                 "    sys.exit(0)\n"
                 "if os.environ.get('ARGV0') == 'apply-seccomp':\n"
                 f"    if not {bool(runs)}:\n        sys.exit(0)\n"
                 f"    WORKS = {bool(works)}\n" +
                 "".join("    " + ln + "\n" for ln in _FAKE_FILTER.strip().splitlines()) +
                 ("os.execv(sys.executable, [sys.executable] + sys.argv[1:])\n" if python else
                  "print('ARGV', json.dumps(sys.argv[1:]))\n"))
    os.chmod(p, 0o755)
    # a script, so launch reads its version from its package's package.json and never starts it
    (p.parent / "package.json").write_text(
        '{"name": "@anthropic-ai/claude-code", "version": "2.1.330"}\n')
    return p


def tool_py(tree, tool="claude") -> str:
    """The Python a test runs under `launch --tool TOOL`: for claude, the made-up native build
    that runs as Python, which the tree fixture plants (below Landlock ABI 9 launch judges the
    seccomp filter of the program that runs, and Python itself is not Claude Code); else Python
    itself."""
    import sys
    return str(Path(tree) / "claude-py" / "claude") if tool == "claude" else sys.executable


def records_fd() -> int:
    """A records file for launch's helper run on its own (outside bwrap): an unlinked file whose
    one record, `/`, matches. The helper always checks its records; the caller closes the fd."""
    import tempfile
    st = os.lstat("/")
    with tempfile.TemporaryFile() as fh:
        fh.write(json.dumps([[b"/".hex(), st.st_dev, st.st_ino, False]]).encode("ascii"))
        fh.flush()
        return os.dup(fh.fileno())


def pack_bin(home: Path) -> str:
    """A folder of made-up programs, one for each name of the @genomics list, under the test's
    home folder: setup writes `@genomics` only when the broker's PATH has every one of them."""
    import os
    from phiward import config
    b = home / "FAKE-tools" / "bin"
    b.mkdir(parents=True, exist_ok=True)
    for n in config.COMMAND_PRESETS["genomics"]:
        (b / n).write_text("#!/bin/sh\nexit 0\n")
        (b / n).chmod(0o755)
    for d in (b, b.parent, home):
        os.chmod(d, 0o755)
    return str(b)
