"""`[launch] write_to`: folders in the user config (USER_ONLY) that a `phiward launch` session
may write besides the project.

- The key: absolute (or `~/`), no `..`; a repo file's value is ignored. Existence, links and
  overlaps are checked when launch starts, not by `config.load`.
- The start check: a missing entry is skipped with a NOTE; a file, a link (a dangling one too),
  a link above it, and an overlap with a protected path, a derived folder, a place where files
  run later, a PATH folder, the spool, a guard file or a `[broker] write_to` folder refuse with
  the entry and the step. One inside the project is dropped; one inside another listed entry is
  dropped; one that holds the project is allowed.
- Each listed folder gets the project's rules: what runs later and git control files read-only
  (macOS by path, Linux by read-only binds of what exists at the start: no placeholders), the
  project scan (instruction files first, one shared budget), and the end report.
- An abnormal end: SIGHUP and SIGTERM still give the report; after SIGKILL the next start names
  the folders of the unfinished session (`runs/<name>.write_to`).
- `--tool claude` gets `--add-dir D` for each listed folder; the broker's PATH filter and
  `pseudonymize` treat the folders as agent-writable.

Made-up trees only (`FAKE-PT-0001`; tests/conftest.py)."""

import errno
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from helpers import CONFINE_WHY, fake_native_claude, launch_settings, needs_confine, tool_py
from phiward import (carryover, claude_settings, config, confine, doctor, pathid, projectscan,
                     pseudonymize, service, wholetool)

SRC = str(Path(__file__).resolve().parents[1] / "src")
PY = sys.executable
LINUX = sys.platform.startswith("linux")
linux = pytest.mark.skipif(not LINUX, reason="bwrap's arguments: Linux")
macos = pytest.mark.skipif(sys.platform != "darwin", reason="the Seatbelt profile: macOS")
STEP = "fix or remove it in [launch] write_to of the user config"
PATTERN = r"FAKE-PT-\d{4} => <SUBJECT>"
READ_ONLY = ("EPERM", "EROFS", "EACCES")


def user(text):
    p = Path(os.environ["PHIWARD_CONFIG"])
    p.write_text(p.read_text() + text)


def listed(*paths):
    user("[launch]\nwrite_to = [" + ", ".join(f"'{p}'" for p in paths) + "]\n")


def folder(tree, name="sib"):
    d = tree / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def scan_cfg():
    user("[sanitize]\npacks = ['genomics', 'msk', 'dates']\n" f"patterns = ['{PATTERN}']\n")


def build(tree, argv=None, adapter="generic", env=None, server=False, store=None, info=None,
          cwd=None):
    env = dict(os.environ) if env is None else env
    return wholetool.build(argv or ["/bin/echo", "x"], str(cwd or tree / "repo"), env,
                           wholetool.ADAPTERS[adapter], store=store, server=server, info=info)


def close(built):
    cmd, _env, fds, _project, _ready, proxy = built
    for fd in fds:
        os.close(fd)
    proxy.close()
    text = ""
    if cmd[:2] == [confine.SANDBOX_EXEC, "-f"]:
        text = Path(cmd[2]).read_text()
    confine.release_profile(cmd)
    return cmd, text


def session_text(built):
    """What the session is given, as text: the profile on macOS, bwrap's command on Linux."""
    cmd, text = close(built)
    return text + "\n" + " ".join(cmd)


def tool_folder(env=None):
    return wholetool.tool_folder(wholetool.ADAPTERS["generic"], env or dict(os.environ))


# --- 1. the key ------------------------------------------------------------------------------------

def test_a_relative_entry_is_a_config_problem(tree):
    listed("sib")
    assert "[launch] write_to" in config.load(str(tree / "repo")).problem


def test_an_entry_with_dot_dot_is_a_config_problem(tree):
    listed(f"{tree}/repo/../sib")
    assert "[launch] write_to" in config.load(str(tree / "repo")).problem


def test_a_repo_file_cannot_set_it(tree):
    (tree / "repo" / ".phiward.toml").write_text(f"[launch]\nwrite_to = ['{tree}/sib']\n")
    cfg = config.load(str(tree / "repo"))
    assert cfg.problem == "" and "launch.write_to" in cfg.ignored, cfg.ignored
    assert cfg.launch_write_to == []


def test_tilde_is_expanded_against_the_home_folder_and_entries_are_kept_once(tree):
    listed("~/x", "~/x", f"{tree}/sib")
    cfg = config.load(str(tree / "repo"))
    assert cfg.problem == ""
    assert cfg.launch_write_to == [str(tree / "home" / "x"), str(tree / "sib")]


def test_a_missing_or_linked_entry_is_no_problem_for_the_hook(tree):
    os.symlink(tree / "pub", tree / "lnk")
    listed(tree / "gone", tree / "lnk")
    assert config.load(str(tree / "repo")).problem == ""


# --- 2. the start check: each refusal names the entry and the step, and nothing runs ---------------

def _file(tree, mp):
    (tree / "afile").write_text("x\n")
    return tree / "afile", None


def _link(tree, mp):
    folder(tree)
    os.symlink(tree / "sib", tree / "links" / "to_sib")
    return tree / "links" / "to_sib", None


def _link_above(tree, mp):
    folder(tree, "real/sub")
    os.symlink(tree / "real", tree / "lk")
    return tree / "lk" / "sub", None


def _dangling(tree, mp):
    os.symlink(tree / "gone", tree / "dangling")
    return tree / "dangling", None


def _in_root(tree, mp):
    return tree / "phi" / "sub", None


def _above_root(tree, mp):
    return tree, None


def _above_pattern(tree, mp):
    return tree / "runs", None


def _derived(tree, mp):
    folder(tree, "xdg/phiward")
    return tree / "xdg", dict(os.environ, XDG_CACHE_HOME=str(tree / "xdg"))


def _home(tree, mp):
    return tree / "home", None


def _home_config(tree, mp):
    return folder(tree, "home/.config"), None


def _home_phiward(tree, mp):
    return folder(tree, "home/.phiward"), None


def _path_folder(tree, mp):
    d = folder(tree, "pbin")
    return d, dict(os.environ, PATH=f"{d}:{os.environ.get('PATH', '')}")


def _spool(tree, mp):
    d = folder(tree, "spool")
    return d, dict(os.environ, PHIWARD_SPOOL=str(d))


def _broker(tree, mp):
    d = folder(tree, "bout")
    user(f"[broker]\nwrite_to = ['{d}']\n")
    return d, None


def _above_broker(tree, mp):
    d = folder(tree, "outer/bout")
    user(f"[broker]\nwrite_to = ['{d}']\n")
    return tree / "outer", None


def _holds_config(tree, mp):
    d = folder(tree, "cfgd")
    new = d / "config.toml"
    new.write_text(Path(os.environ["PHIWARD_CONFIG"]).read_text())
    mp.setenv("PHIWARD_CONFIG", str(new))
    return d, None


REFUSALS = {"a file": _file, "a link": _link, "a link above it": _link_above,
            "a dangling link": _dangling, "inside a root": _in_root, "above a root": _above_root,
            "above a pattern": _above_pattern, "a derived folder": _derived, "HOME": _home,
            "HOME/.config": _home_config, "HOME/.phiward": _home_phiward,
            "a PATH folder": _path_folder, "the spool": _spool,
            "a [broker] write_to folder": _broker, "above a [broker] write_to folder": _above_broker,
            "a folder that holds the user config": _holds_config}


@pytest.mark.parametrize("case", sorted(REFUSALS))
def test_a_listed_folder_that_may_not_be_written_stops_the_start(tree, monkeypatch, case):
    entry, env = REFUSALS[case](tree, monkeypatch)
    listed(entry)
    env = env or dict(os.environ)
    with pytest.raises(wholetool.LaunchError) as exc:
        build(tree, env=env)
    msg = str(exc.value)
    assert f"[launch] write_to {entry}" in msg and STEP in msg, msg
    assert not os.path.exists(tool_folder(env)), "a run folder was made"
    if "broker" in case:
        assert "[broker] write_to" in msg.split(STEP)[0].split(str(entry), 1)[1], msg


def _script(d, name="count.sh"):
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text("#!/bin/sh\n")
    return d / name


def _linked_in(t, place, name):
    """A link in a place the session writes to a folder outside it: the gateway follows it at
    each request, and the session could point it elsewhere."""
    real = t / "opt" / "tools"
    _script(real)
    place.mkdir(parents=True, exist_ok=True)
    os.symlink(real, place / name)
    return place / name


def _loop(t):
    """A link loop through the project on the entry's path: realpath cannot follow it."""
    folder(t, "opt")
    os.symlink(t / "repo" / "m", t / "opt" / "l")
    os.symlink(t / "opt" / "l", t / "repo" / "m")
    return f"{t / 'opt' / 'l' / 'x'}/"


def _loop_out(t):
    """A link loop outside the places the session writes: where the entry leads is unknown."""
    folder(t, "opt")
    os.symlink(t / "opt" / "b", t / "opt" / "a")
    os.symlink(t / "opt" / "a", t / "opt" / "b")
    return f"{t / 'opt' / 'a' / 'x'}/"


def _listed_place(t, entry, place=None):
    """`[launch] write_to` holds `place` (the entry's own folder by default)."""
    listed(place or t / "sib")
    return entry


def _temp(t):
    return f"{wholetool._darwin_user_dir('DARWIN_USER_TEMP_DIR')}/phiward-made-up/x.sh"


def _dotdot(t):
    """`opt/lnk/../tools/` with `opt/lnk` -> `repo/sub`: the kernel follows the link before the
    `..`, so the gateway's folder is `repo/tools`, not `opt/tools`."""
    _script(t / "opt" / "tools")
    _script(t / "repo" / "tools")
    folder(t, "repo/sub")
    os.symlink(t / "repo" / "sub", t / "opt" / "lnk")
    return f"{t / 'opt' / 'lnk'}/../tools/"


def _link_out(t):
    """A listed folder outside the project with a program that is a link to a script in it."""
    folder(t, "opt/tools")
    os.symlink(_script(t / "repo"), t / "opt" / "tools" / "count.sh")
    return f"{t / 'opt' / 'tools'}/"


def _bare(t):
    """A bare name: the broker's PATH folder (`home/bin`, see the test) holds a link to a script
    in the project."""
    folder(t, "home/bin")
    script = _script(t / "repo")
    script.chmod(0o755)  # what the broker finds on PATH is a program
    os.symlink(script, t / "home" / "bin" / "count.sh")
    return "count.sh"


def _chain(t, last):
    """`a -> repo/l -> opt/real/<last>`: a link in the middle of a chain is in the project."""
    real = t / "opt" / "real"
    _script(real).chmod(0o755)
    folder(t, "opt")
    os.symlink(real / last if last else real, t / "repo" / "l")
    return t / "repo" / "l"


def _chain_bare(t):
    folder(t, "home/bin")
    os.symlink(_chain(t, "count.sh"), t / "home" / "bin" / "count.sh")
    return "count.sh"


def _chain_folder(t):
    folder(t, "home")
    os.symlink(_chain(t, ""), t / "home" / "scripts")
    return f"{t / 'home' / 'scripts'}/"


def _chain_in_folder(t):
    folder(t, "opt/tools")
    os.symlink(_chain(t, "count.sh"), t / "opt" / "tools" / "count.sh")
    return f"{t / 'opt' / 'tools'}/"


def _subfolder_link(t):
    """A link in a listed folder to a folder of helpers in the project."""
    _script(t / "opt" / "tools")
    _script(t / "repo" / "lib", "helper.sh")
    os.symlink(t / "repo" / "lib", t / "opt" / "tools" / "lib")
    return f"{t / 'opt' / 'tools'}/"


def _shadow(made):
    """A bare name: the broker's PATH has a folder in the project (not a git work tree) before
    the one that holds the program, so the session can put its own program there first."""
    def make(t):
        _script(t / "home" / "bin").chmod(0o755)
        if made:
            folder(t, "repo/pbin")
        return "count.sh"
    return make


def _earlier_link(t, made):
    """The broker's PATH: `home/bin0` (holds a link into the project, to a file not made yet or
    not runnable) before `home/bin` (holds the program). The session could make the file
    runnable, and the broker would find it first."""
    _script(t / "home" / "bin").chmod(0o755)
    folder(t, "home/bin0")
    if made:
        _script(t / "repo").chmod(0o644)
    os.symlink(t / "repo" / "count.sh", t / "home" / "bin0" / "count.sh")
    return "count.sh"


def _path_link(t):
    """The broker's PATH: `home/bin0` holds `mytool`, a link to a tool in the project (installed
    by a link), before `home/bin` (holds the listed program, which may call `mytool`)."""
    _script(t / "home" / "bin").chmod(0o755)
    folder(t, "home/bin0")
    os.symlink(_script(t / "repo" / "bin", "mytool"), t / "home" / "bin0" / "mytool")
    return "count.sh"


def _unreadable(t):
    """A listed folder that can be entered but not read: what it holds cannot be known."""
    _script(t / "opt" / "tools")
    (t / "opt" / "tools").chmod(0o311)
    return f"{t / 'opt' / 'tools'}/"


PROJECT = "this folder (the project)"
CANNOT = None  # the refusal says phiward cannot look at the way
ON_PATH = "PATH"  # the refusal names a folder of the broker's PATH in a place the session writes
PATH_LINK = "PATH link"  # the refusal names a link in a folder of the broker's PATH
UNUSABLE = "the phiward config cannot be used"  # the config check refuses the entry
# each case: the user list's entry, the project (default: repo), PHIWARD_SPOOL, the place named
GATEWAY_PLACES = {
    "a listed script": lambda t: (_script(t / "repo" / "bin"), None, None, PROJECT),
    "a listed folder": lambda t: (f"{folder(t, 'repo/bin')}/", None, None, PROJECT),
    "a listed script not made yet": lambda t: (t / "repo" / "bin" / "new.sh", None, None, PROJECT),
    "inside a listed folder": lambda t: (f"{t / 'tools'}/", folder(t, "tools/proj"), None, PROJECT),
    "a link in it to a listed folder":
        lambda t: (f"{_linked_in(t, t / 'repo', 'tools')}/", None, None, PROJECT),
    "a listed script under a link in it":
        lambda t: (_linked_in(t, t / "repo", "lk") / "count.sh", None, None, PROJECT),
    "a link loop through it": lambda t: (_loop(t), None, None, PROJECT),
    "a [launch] write_to folder that holds a listed script":
        lambda t: (_listed_place(t, _script(t / "sib" / "bin")), None, None, "[launch] write_to"),
    "a [launch] write_to folder inside a listed folder":
        lambda t: (_listed_place(t, f"{t / 'tools'}/", folder(t, "tools/sub")), None, None,
                   "[launch] write_to"),
    "a link in the spool to a listed folder":
        lambda t: (f"{_linked_in(t, t / 'own-spool', 'lk')}/", None, t / "own-spool",
                   "the spool"),
    "in the per-user temp folder": lambda t: (_temp(t), None, None, "the per-user temp folder"),
    "a listed folder not made yet": lambda t: (f"{t / 'repo' / 'new'}/", None, None, PROJECT),
    "a `..` after a link on the way": lambda t: (_dotdot(t), None, None, PROJECT),
    "a link in a listed folder into it": lambda t: (_link_out(t), None, None, PROJECT),
    "a bare name found through a link into it": lambda t: (_bare(t), None, None, PROJECT),
    "in phiward's tool folder": lambda t: (f"{t / 'home' / '.phiward' / 'tools' / 'x'}/", None,
                                           None, "phiward's tool folder"),
    "a bare name through a link chain through it": lambda t: (_chain_bare(t), None, None, PROJECT),
    "a listed folder through a link chain through it":
        lambda t: (_chain_folder(t), None, None, PROJECT),
    "a program in a listed folder through a link chain through it":
        lambda t: (_chain_in_folder(t), None, None, PROJECT),
    "a link in a listed folder to a subfolder in it":
        lambda t: (_subfolder_link(t), None, None, PROJECT),
    "a PATH folder in it before a bare name": lambda t: (_shadow(True)(t), None, None, ON_PATH),
    "a PATH folder in it not made yet before a bare name":
        lambda t: (_shadow(False)(t), None, None, ON_PATH),
    "a name in an earlier PATH folder that leads into it, not made yet":
        lambda t: (_earlier_link(t, False), None, None, PROJECT),
    "a name in an earlier PATH folder that leads into it, not runnable":
        lambda t: (_earlier_link(t, True), None, None, PROJECT),
    "a listed script in it spelled in another case":
        lambda t: (_script(t / "repo" / "bin") and t / "REPO" / "bin" / "count.sh", None, None,
                   PROJECT),
    "a listed folder in it spelled in another case":
        lambda t: (folder(t, "repo/bin") and f"{t / 'REPO' / 'bin'}/", None, None, PROJECT),
    "a link in an earlier PATH folder into it, for a name a script calls":
        lambda t: (_path_link(t), None, None, PATH_LINK),
    "a listed name with a NUL": lambda t: ('"/x\\u0000y/"', None, None, UNUSABLE),
    "a listed folder that cannot be read": lambda t: (_unreadable(t), None, None, CANNOT)}


@pytest.mark.parametrize("case", sorted(GATEWAY_PLACES))
def test_a_place_the_session_writes_that_holds_a_gateway_program_stops_the_start(
        tree, case, monkeypatch):
    """The gateway runs the programs of the user's `[broker] commands` on protected data; a
    session that could change one, or a link on its path, would run its own code there. Launch
    refuses to start, and doctor says the same."""
    if "temp" in case and sys.platform != "darwin":
        pytest.skip("the per-user temp folder is a write place on macOS only")
    if "cannot be read" in case and os.geteuid() == 0:
        pytest.skip("root reads every folder")
    if "case" in case and pathid.case_sensitive(str(tree)):
        pytest.skip("the volume tells letter case apart: another case is another file")
    from phiward import broker
    path = str(tree / "home" / "bin")
    if "PATH folder" in case:
        path = f"{tree / 'repo' / 'pbin'}:{path}"
        if "earlier" in case:
            path = f"{tree / 'home' / 'bin0'}:{tree / 'home' / 'bin'}"
    monkeypatch.setattr(broker, "command_env", lambda env=None: {"PATH": path})
    entry, cwd, spool, name = GATEWAY_PLACES[case](tree)
    quoted = entry if str(entry).startswith('"') else f"'{entry}'"  # a basic string: escapes
    user(f"[broker]\ncommands = [{quoted}]\n")
    project = cwd or tree / "repo"
    env = dict(os.environ, **({"PHIWARD_SPOOL": str(spool)} if spool else {}))
    with pytest.raises(wholetool.LaunchError) as exc:
        build(tree, cwd=project, env=env)
    msg = str(exc.value)
    if name is CANNOT:
        head, tail = wholetool.COMMAND_LOOK.split("{}")
        assert msg.startswith(head) and msg.endswith(tail), msg
    elif name is UNUSABLE:
        assert msg.startswith(UNUSABLE) and "NUL" in config.load(str(project)).problem, msg
        return
    elif name is PATH_LINK:
        head = wholetool.PATH_LINK.split("{}")[0]
        assert msg.startswith(head + str(tree / "home" / "bin0" / "mytool")), msg
        assert PROJECT in msg, msg
    elif name is ON_PATH:
        assert " is on the PATH of " in msg and wholetool.PATH_STEPS["shell"][1] in msg, msg
    else:
        tail = wholetool.COMMAND_STEP.split("{}")[1]
        assert msg.startswith(name) and msg.endswith(tail), msg
    assert not os.path.exists(tool_folder(env)), "a run folder was made"
    lines = doctor.launch_report(str(project), str(tree / "home"), config.load(str(project)),
                                 env)
    assert any("launch would refuse" in x and msg in x for x in lines), lines


def _service_file(tree, path):
    """A login service whose recorded PATH is `path`, as `phiward broker --service` writes it."""
    from phiward import service
    f = Path(service.service_file(str(tree / "home")))
    f.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        import plistlib
        f.write_bytes(plistlib.dumps({"Label": service.LABEL,
                                      "EnvironmentVariables": {"PATH": path}}))
    else:
        f.write_text(f'[Service]\nEnvironment="PATH={path}"\n')


BROKER_PATHS = {  # where the PATH of the broker that will answer comes from: its source word
    "a broker here": "here", "the login service": "service", "this shell": "shell",
    "an unreadable login service file": None, "a garbled login service file": None,
    "an oversized login service file": None}


@pytest.mark.parametrize("which", sorted(BROKER_PATHS))
def test_launch_judges_the_path_of_the_broker_that_will_answer(tree, monkeypatch, which):
    """The broker's PATH as it searches it: a broker here's as it wrote it (not filtered again
    in this folder), else the login service's recorded one, else this shell's; the step fits
    where it comes from. A service file that is there but cannot be read refuses: what that
    broker would search is unknown."""
    if "unreadable" in which and os.geteuid() == 0:
        pytest.skip("root reads every file")
    from phiward import broker
    _script(tree / "home" / "bin").chmod(0o755)
    folder(tree, "repo/pbin")
    path = f"{tree / 'repo' / 'pbin'}:{tree / 'home' / 'bin'}"
    shell = path if which == "this shell" else "/usr/bin:/bin"
    monkeypatch.setattr(broker, "command_env", lambda env=None: {"PATH": shell})
    if which == "a broker here":
        monkeypatch.setattr(broker, "_serving", lambda spool: (
            "here", {"path": "/usr/bin", "path_written": path}))
    elif "service" in which:
        _service_file(tree, path)
    f = Path(service.service_file(str(tree / "home")))
    if "unreadable" in which:
        f.chmod(0)
    elif "garbled" in which:
        f.write_bytes(b"<?xml version='1.0'?><plist><dict><key>" if sys.platform == "darwin"
                      else b"\xff\xfe[Service]\n")
    elif "oversized" in which:  # past what phiward reads: the rest is unknown
        f.write_bytes(f.read_bytes() + b"\n" * (1 << 20))
    user("[broker]\ncommands = ['count.sh']\n")
    with pytest.raises(wholetool.LaunchError) as exc:
        build(tree)
    msg, source = str(exc.value), BROKER_PATHS[which]
    if source is None:
        assert msg.endswith(wholetool.SERVICE_UNREAD.split("{}")[-1]), msg
    else:
        who, step = wholetool.PATH_STEPS[source]
        assert msg.startswith(str(tree / "repo" / "pbin")) and who in msg and step in msg, msg
        if source in ("here", "service"):  # a broker here may be the login service's
            assert "`(cd ~ && phiward broker --service --write)`" in step, step
    want = path if source in ("here", "service") else shell
    assert broker.broker_path() == (want, source or "service unreadable")


@needs_confine
def test_a_broker_on_another_host_gets_a_note(tree, monkeypatch, capsys):
    """A broker on another host (a spool shared by login nodes) answers: launch cannot see its
    PATH, so it judges no PATH folder and says so with a step; it still refuses a listed path
    the session writes, whichever host runs it."""
    from phiward import broker
    folder(tree, "repo/pbin")
    monkeypatch.setattr(broker, "command_env",
                        lambda env=None: {"PATH": f"{tree / 'repo' / 'pbin'}:/usr/bin:/bin"})
    monkeypatch.setattr(broker, "_serving", lambda spool: ("on another host", {}))
    user("[broker]\ncommands = ['count.sh']\n")
    close(build(tree))
    assert f"NOTE: {wholetool.OTHER_HOST_NOTE}" in capsys.readouterr().err
    lines = doctor.launch_report(str(tree / "repo"), str(tree / "home"),
                                 config.load(str(tree / "repo")), dict(os.environ))
    assert any(wholetool.OTHER_HOST_NOTE in x for x in lines), lines
    cfg = Path(os.environ["PHIWARD_CONFIG"])
    cfg.write_text(cfg.read_text().replace("'count.sh'", f"'{_script(tree / 'repo' / 'bin')}'"))
    with pytest.raises(wholetool.LaunchError) as exc:
        build(tree)
    assert str(exc.value).startswith(PROJECT), str(exc.value)


def _shut(t, name, mode=0o000):
    """A folder with a tool in it, closed to its owner as `mode` says."""
    d = t / name
    _script(d, "tool").chmod(0o755)
    d.chmod(mode)
    return d


def _tool_link(t, target):
    """`home/bin0/tool`, a link to `target`; the PATH folders before home/bin."""
    os.symlink(target, folder(t, "home/bin0") / "tool")
    return [t / "home" / "bin0"]


def _closed_tools(t):
    """phiward's tool folder (a place the session writes), closed: the session could open it."""
    return _tool_link(t, _shut(t, "home/.phiward/tools") / "tool")


def _dead_first(t):
    """The listed name's first hit: a link into a folder the user cannot enter."""
    os.symlink(_shut(t, "home/shut") / "tool", folder(t, "home/bin0") / "count.sh")
    return [t / "home" / "bin0"]


def _listed_loop(t):
    """A listed folder through a link loop outside the places: no one can follow it."""
    user(f"[broker]\ncommands = ['{_loop_out(t)}']\n")
    return []


def _dark_to_tools(t):
    """A link through a folder that can be entered but not listed, on to phiward's tool folder,
    not made yet: once launch makes it, the session writes where the link leads."""
    dark = folder(t, "home/dark")
    os.symlink(t / "home" / ".phiward" / "tools" / "x", dark / "l")
    dark.chmod(0o311)
    return _tool_link(t, dark / "l")


def _dark_to_closed_project(t):
    """A link through a folder that can be entered but not listed, on into a closed folder in
    the project: the session could open it and put a program there."""
    dark = folder(t, "home/dark")
    _shut(t, "repo/shut")
    os.symlink(t / "repo" / "shut" / "bin", dark / "l")
    dark.chmod(0o311)
    return _tool_link(t, dark / "l")


def _dotdot_closed(t):
    """A PATH entry through phiward's closed tool folder, then `..` out of it, to nothing."""
    _shut(t, "home/.phiward/tools")
    return [t / "home" / ".phiward" / "tools" / "sub" / ".." / ".." / ".." / "nobin"]


def _listed_shut(t):
    """A listed folder only root can enter, outside the places: the broker finds nothing."""
    user(f"[broker]\ncommands = ['{_shut(t, 'opt/shut')}/']\n")
    return []


def _file_entry(t):
    (t / "home" / "afile").write_text("")
    return [t / "home" / "afile"]


# each case: the PATH folders before home/bin, given the tree; whether launch starts (a link
# through a folder that can be entered but not listed: phiward follows it where it can open such
# a folder, Linux; on macOS it cannot, and cannot tell)
UNFOLLOWED = {
    "a link into a folder the user cannot enter":
        (lambda t: _tool_link(t, _shut(t, "home/shut") / "tool"), True),
    "a link loop": (lambda t: _tool_link(t, "tool"), True),
    "a PATH folder the user cannot enter": (lambda t: [_shut(t, "home/shut")], True),
    "a link into phiward's closed tool folder": (_closed_tools, False),
    "a PATH folder that is a link loop": (lambda t: [_tool_link(t, "tool")[0] / "tool"], True),
    "a link through a folder that can be entered but not listed":
        (lambda t: _tool_link(t, _shut(t, "home/dark", 0o311) / "tool"), sys.platform != "darwin"),
    "a PATH folder that can be entered but not listed": (lambda t: [_shut(t, "home/dark", 0o311)],
                                                          False),
    "a PATH folder that is a link to nothing":
        (lambda t: [_tool_link(t, t / "home" / "gone")[0] / "tool"], True),
    "a PATH entry that is a file": (_file_entry, True),
    "a listed name whose first hit cannot be followed": (_dead_first, True),
    "a listed folder through a link loop": (_listed_loop, True),
    "a listed folder the user cannot enter": (_listed_shut, True),
    "a link through a folder that can be entered but not listed into a place not made yet":
        (_dark_to_tools, False),
    "a PATH entry with `..` after phiward's closed tool folder": (_dotdot_closed, False),
    "a link through a folder that can be entered but not listed into a closed place in it":
        (_dark_to_closed_project, False),
    "a PATH folder that gives another error (EIO)": (lambda t: [_shut(t, "home/shut")], False)}


@pytest.mark.parametrize("case", sorted(UNFOLLOWED))
def test_a_path_entry_the_broker_cannot_follow(tree, monkeypatch, case):
    """A link in a folder of the broker's PATH, or such a folder, whose way phiward cannot
    follow: when the kernel cannot follow it either, the broker (the same user) never runs what
    is there, and launch starts; when the way stops at a place the session writes, the session
    could open it, and launch refuses; when the kernel follows it but phiward cannot look, it
    refuses and names the link."""
    if os.geteuid() == 0:
        pytest.skip("root enters every folder")
    from phiward import broker
    _script(tree / "home" / "bin").chmod(0o755)
    make, starts = UNFOLLOWED[case]
    if starts and CONFINE_WHY is not None:  # a start needs the sandbox; a refusal comes first
        pytest.skip(f"no confinement: {CONFINE_WHY}")
    first = make(tree)
    path = ":".join(str(d) for d in first + [tree / "home" / "bin"])
    monkeypatch.setattr(broker, "command_env", lambda env=None: {"PATH": path})
    if "[broker]" not in Path(os.environ["PHIWARD_CONFIG"]).read_text():
        user("[broker]\ncommands = ['count.sh']\n")
    if "EIO" in case:  # a folder of an NFS home that does not answer: no skip, it cannot tell
        real_stat, eio = os.stat, os.path.join(first[0], ".")
        monkeypatch.setattr(os, "stat", lambda p, *a, **k: (
            (_ for _ in ()).throw(OSError(errno.EIO, "I/O error", p)) if p == eio
            else real_stat(p, *a, **k)))
    try:
        if starts:
            close(build(tree))
            return
        with pytest.raises(wholetool.LaunchError) as exc:
            build(tree)
        msg = str(exc.value)
        link = str(tree / "home" / "bin0" / "tool")
        if "not made yet" in case or "closed place" in case:  # where phiward follows it (Linux) it names the place
            heads = (wholetool.PATH_LINK, wholetool.PATH_LINK_LOOK)
            assert any(msg.startswith(h.split("{}")[0] + link) for h in heads), msg
        elif "`..`" in case:
            assert msg.startswith(str(first[0])) and "phiward's tool folder" in msg, msg
        elif "tool folder" in case:
            assert msg.startswith(wholetool.PATH_LINK.split("{}")[0] + link), msg
            assert "phiward's tool folder" in msg, msg
        elif "PATH folder" in case:  # the message names that folder and a step for a PATH folder
            assert msg.startswith(wholetool.PATH_LOOK.split("{}")[0] + str(first[0])), msg
            assert wholetool.PATH_STEPS["shell"][1] in msg, msg
        else:
            assert msg.startswith(wholetool.PATH_LINK_LOOK.split("{}")[0] + link), msg
    finally:
        for d in ("home/shut", "home/.phiward/tools", "home/dark", "opt/shut", "repo/shut"):
            if (tree / d).exists():
                (tree / d).chmod(0o755)


def test_writing_the_service_again_records_this_shells_path(tree, monkeypatch):
    """The step for a folder of the login service's PATH: `phiward broker --service --write`
    from a shell without that folder. What it writes records this shell's PATH, as the service
    file is read back."""
    a, b = folder(tree, "home/a"), folder(tree, "home/b")
    f = Path(service.service_file())
    f.parent.mkdir(parents=True, exist_ok=True)
    for p in (f"{a}:/usr/bin", f"{b}:/usr/bin"):
        monkeypatch.setenv("PATH", p)
        f.write_text(service.render("/opt/phiward/bin/phiward"))
        assert service.recorded_path() == ":".join(service._safe_path_entries(p))
    assert service.recorded_path().startswith(str(b))


@needs_confine
def test_what_launch_lets_start_the_broker_runs_unchanged(tree, monkeypatch):
    """A link to a large folder early in a listed folder, then a helper in a subfolder that
    leads into the project: launch starts (it counts as the broker does), and the operator
    cannot approve the listed folder."""
    from phiward import broker, pin
    monkeypatch.setattr(broker, "FOLDER_LIMIT", 5)
    monkeypatch.setattr(broker, "command_env", lambda env=None: {"PATH": "/usr/bin:/bin"})
    tools = folder(tree, "opt/tools")
    _script(tools, "run.sh")
    for i in range(7):
        _script(tree / "opt" / "big", f"s{i}.sh")
    folder(tree, "opt/tools/aa")
    os.symlink(_script(tree / "repo", "h.sh"), tools / "aa" / "h.sh")
    os.symlink(tree / "opt" / "big", tools / "zz")
    user(f"[broker]\ncommands = ['{tools}/']\n")
    close(build(tree))
    cfg = config.load(str(tree / "repo"))
    pin.write_pins(cfg)  # what the operator approves: the folder past the limit never is
    # only the folder past the limit is recorded, and it stays unapproved: no file of a part
    # inventory (run.sh, the helper) is approved
    assert pin.program_record(cfg, "/usr/bin:/bin") == [f"too-many  {tools / 'zz'}"]
    assert pin.unapproved(cfg, path="/usr/bin:/bin") == [str(tools / "zz")]


def _gpfs(t):
    """A home reached through a link (`/home -> /gpfs`): the folder is listed by that name."""
    _script(t / "gpfs" / "u" / "bin")
    os.symlink(t / "gpfs" / "u", t / "lhome")
    return f"{t / 'lhome' / 'bin'}/", ""


def _conda(t):
    """A conda environment's `python`: a link to `python3.11` beside it, found on PATH."""
    b = folder(t, "home/miniconda3/envs/a/bin")
    _script(b, "python3.11").chmod(0o755)
    os.symlink("python3.11", b / "python")
    return "python", str(b)


TYPICAL = {
    "a program in /usr/bin": lambda t: ("env", "/usr/bin:/bin"),
    "a conda environment's python": _conda,
    "a script in ~/bin": lambda t: (str(_script(t / "home" / "bin")), ""),
    "a folder in a home reached through a link": _gpfs}


@needs_confine
@pytest.mark.parametrize("case", sorted(TYPICAL))
def test_a_typical_gateway_program_does_not_stop_the_start(tree, case, monkeypatch):
    """Programs kept apart from the places the session writes start as before: the check
    refuses only what the session could change."""
    from phiward import broker
    entry, path = TYPICAL[case](tree)
    monkeypatch.setattr(broker, "command_env", lambda env=None: {"PATH": path or "/usr/bin"})
    monkeypatch.setattr(wholetool, "_darwin_user_dir", lambda key: str(folder(tree, "T")))
    user(f"[broker]\ncommands = ['{entry}']\n")
    close(build(tree))


@needs_confine
def test_a_repo_lists_script_does_not_stop_the_start(tree):
    """A `.phiward.toml` list only narrows: what runs is the user list's path (or, with none,
    any program anyway), so a script it names may be the agent's to change."""
    _script(tree / "repo" / "bin")
    (tree / "repo" / ".phiward.toml").write_text(
        f"[broker]\ncommands = ['{tree / 'repo' / 'bin' / 'count.sh'}']\n")
    close(build(tree))


def _spool_link_into_phiward(tree):
    folder(tree, "home/.phiward")
    os.symlink(tree / "home" / ".phiward", tree / "lnk")
    return str(tree / "lnk" / "sp")


def _spool_a_link(tree):
    os.symlink(folder(tree, "pub/real"), tree / "sl")
    return str(tree / "sl")


def _spool_on_path(tree):
    d = folder(tree, "pbin")
    os.environ["PATH"] = f"{d}:{os.environ.get('PATH', '')}"
    return str(d)


def _spool_holds_a_command(tree):
    d = folder(tree, "cmds")
    (d / "tool.sh").write_text("#!/bin/sh\n")
    user(f"[broker]\ncommands = ['{d / 'tool.sh'}']\n")
    return str(d)


def _spool_holds(*entry):
    def make(tree):
        d = folder(tree, "other")
        (d / "sub").mkdir()
        e = d.joinpath(*entry)
        e.mkdir() if "." not in entry[-1][1:] else e.write_text("{}")
        return str(d)
    return make


SPOOL_REFUSALS = {
    "relative": lambda t: "spool", "/": lambda t: "/", "HOME": lambda t: str(t / "home"),
    "HOME/": lambda t: str(t / "home") + "/", "HOME/.config": lambda t: str(t / "home" / ".config"),
    "in HOME/.phiward": lambda t: str(t / "home" / ".phiward" / "sp"),
    "a link into HOME/.phiward": _spool_link_into_phiward, "a link": _spool_a_link,
    "in a protected root": lambda t: str(t / "phi" / "sp"),
    "in a protected pattern": lambda t: str(t / "runs" / "run1" / "panel" / "sp"),
    "above a protected pattern": lambda t: str(t / "runs"),
    "above phiward's code": lambda t: str(Path(config.__file__).parents[1]),
    "in HOME/.ssh": lambda t: str(t / "home" / ".ssh" / "sp"),
    "a dot-folder of HOME": lambda t: str(t / "home" / ".zshrc.d"),
    "in HOME/Library": lambda t: str(t / "home" / "Library" / "Preferences"),
    "a PATH folder": _spool_on_path, "holds a [broker] command": _spool_holds_a_command,
    "in another repository's .git": lambda t: str(folder(t, "other/.git") / "hooks"),
    "in a .vscode folder": lambda t: str(folder(t, "other/.vscode") / "sp"),
    "holds a .git": _spool_holds(".git"), "holds a nested .vscode": _spool_holds("sub", ".vscode"),
    "holds a .mcp.json": _spool_holds(".mcp.json")}


@pytest.mark.parametrize("case", sorted(SPOOL_REFUSALS))
def test_a_spool_the_session_may_not_write_stops_the_start(tree, monkeypatch, case):
    """$PHIWARD_SPOOL becomes a write place: launch vets it as it vets [launch] write_to, so an
    operator's slip (`$HOME/$UNSET`) never lets a session write startup or phiward files."""
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))  # a case may add a folder to it
    env = dict(os.environ, PHIWARD_SPOOL=SPOOL_REFUSALS[case](tree))
    with pytest.raises(wholetool.LaunchError) as exc:
        build(tree, env=env)
    assert "PHIWARD_SPOOL" in str(exc.value), str(exc.value)
    assert not os.path.exists(tool_folder(env)), "a run folder was made"
    assert config.spool_problem(config.load(str(tree / "repo")), env)


@pytest.mark.parametrize("spool", [(), ("own-spool",), ("home", "spool"), ("home", ".phiward-spool"),
                                   ("/tmp",), ("deep",)])
def test_a_spool_of_its_own_is_no_problem(tree, spool):
    """The default (unset, or named as it is), one under /tmp (a link on macOS) or the home, and
    one with folders nested deeper than Python's recursion limit (os.walk recursed before 3.12)."""
    cfg = config.load(str(tree / "repo"))
    env = {k: v for k, v in os.environ.items() if k != "PHIWARD_SPOOL"}
    made = tempfile.mkdtemp(prefix="phiward-own-spool-", dir="/tmp") if spool == ("/tmp",) else ""
    if spool:  # under /tmp: a folder of this test's own, nothing else of the host's
        env["PHIWARD_SPOOL"] = made or str(tree.joinpath(*spool))
    if spool == ("deep",):
        os.makedirs(str(tree.joinpath("deep", *["d"] * 250)))
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(200)
    try:
        assert config.spool_problem(cfg, env) == ""
    finally:
        sys.setrecursionlimit(limit)
        if made:
            shutil.rmtree(made)


def test_launch_write_problem_answers_for_one_folder(tree):
    cfg = config.load(str(tree / "repo"))
    env = dict(os.environ)
    assert wholetool.launch_write_problem(str(folder(tree)), cfg, env) == ""
    assert wholetool.launch_write_problem(str(tree / "phi" / "sub"), cfg, env)
    os.symlink(tree / "sib", tree / "lnk")
    assert "link" in wholetool.launch_write_problem(str(tree / "lnk"), cfg, env)


@needs_confine
def test_a_missing_entry_is_skipped_with_a_note(tree, capsys):
    listed(tree / "gone")
    info = {}
    text = session_text(build(tree, info=info))
    err = capsys.readouterr().err
    note = (f"phiward launch: NOTE: [launch] write_to {tree / 'gone'} does not exist, so the "
            "session does not write there")
    assert note in err, err
    assert info["write_to"] == [] and note in info["notes"], info
    assert str(tree / "gone") not in text


@needs_confine
def test_a_folder_inside_the_project_is_dropped_and_named(tree, capsys):
    inner = folder(tree, "repo/sub")
    listed(inner)
    info = {}
    close(build(tree, info=info))
    err = capsys.readouterr().err
    assert f"{inner} (already in the project)" in err, err
    assert info["write_to"] == []


@needs_confine
def test_a_folder_that_holds_the_project_is_allowed(tree):
    project = folder(tree, "work/repo")
    listed(tree / "work")
    info = {}
    close(build(tree, cwd=project, info=info))
    assert info["write_to"] == [str(tree / "work")]


def test_a_folder_inside_another_listed_one_is_dropped(tree):
    s = folder(tree)
    folder(tree, "sib/inner")
    listed(s, s / "inner", s)
    cfg = config.load(str(tree / "repo"))
    got, missing, dropped = wholetool.extra_write_places(cfg, dict(os.environ), str(tree / "repo"))
    assert got == [str(s)] and missing == [] and dropped == [], (got, missing, dropped)


def test_write_places_keeps_the_order_and_each_place_once(tree):
    env = dict(os.environ)
    a, b = str(folder(tree, "a")), str(folder(tree, "b"))
    run = str(folder(tree, "run"))
    project = str(tree / "repo")
    got = wholetool.write_places(project, env, run, extra=[a, b, a])
    assert got[:4] == [project, a, b, run], got
    assert got.count(a) == 1


# --- 3. macOS: the Seatbelt profile (its text; it is made on every platform) ------------------------

def _profile(tree, extra=(), server=False):
    project = str(tree / "repo")
    env = dict(os.environ)
    places = wholetool.write_places(project, env, extra=list(extra))
    return wholetool.seatbelt_tool_profile(config.load(project), places, project, env,
                                           str(tree / "toolfolder"), str(tree / "canary"),
                                           server=server, listed=list(extra))


def test_the_profile_writes_a_listed_folder_and_keeps_its_later_files_read_only(tree):
    s = folder(tree)
    (s / ".git" / "hooks").mkdir(parents=True)
    (s / "inner" / ".git").mkdir(parents=True)
    prof = _profile(tree, [str(s)])
    assert f'(subpath "{s}")' in prof
    rx = wholetool._rx(str(s))
    assert f'(regex #"^{rx}/(.*/)?(' in prof, prof
    assert f'(regex #"^{wholetool._rx(str(s / ".git"))}/(config|' in prof, prof
    assert f'(regex #"^{wholetool._rx(str(s / "inner" / ".git"))}/(config|' in prof, prof


def test_each_git_file_of_one_git_folder_has_its_own_rule(tree):
    repo = tree / "repo"
    gd = repo / "store.git"
    (gd / "objects").mkdir(parents=True)
    (gd / "refs").mkdir()
    (gd / "HEAD").write_text("ref: refs/heads/main\n")
    prof_of = []
    for d in ("a", "b"):
        (repo / d).mkdir()
        (repo / d / ".git").write_text("gitdir: ../store.git\n")
        prof_of.append(f'(literal "{repo / d / ".git"}")')
    prof = _profile(tree)
    assert all(rule in prof for rule in prof_of), prof


@needs_confine
def test_a_wrapped_server_gets_no_listed_folder(tree):
    s = folder(tree)
    listed(s)
    info = {}
    cmd, text = close(build(tree, server=True, info=info))
    if LINUX:  # the read-only view may name the folder; it is never bound writable
        assert _at(cmd, "--bind", s) == -1, cmd
    else:
        assert str(s) not in text
    assert info.get("write_to", []) == []


def _launch(tree, code, extra=(), cwd=None, pre=""):
    """`pre`: Python run in the launcher before it starts (a smaller walk bound)."""
    env = dict(os.environ, PYTHONPATH=SRC)
    start = [PY, "-c", pre + "\nimport sys\nfrom phiward.cli import main\n"
             "sys.exit(main(sys.argv[1:]))"] if pre else [PY, "-m", "phiward"]
    r = subprocess.run([*start, "launch", *extra, "--", PY, "-c", code],
                       cwd=str(cwd or tree / "repo"), capture_output=True, text=True, env=env,
                       timeout=120, stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout + r.stderr


def _tries(paths):
    return ("import errno, os\nfor p in %r:\n    try:\n        d = os.path.dirname(p)\n"
            "        os.makedirs(d, exist_ok=True)\n        open(p, 'w').write('x')\n"
            "        print('DONE', p)\n    except OSError as e:\n"
            "        print('REFUSED', errno.errorcode.get(e.errno, e.errno), p)\n" % (list(paths),))


def _refused(out, path):
    return any(f"REFUSED {code} {path}" in out for code in READ_ONLY)


@needs_confine
@pytest.mark.parametrize("where", ["sib", "sib/nested"])
def test_a_session_writes_a_listed_folder_but_not_what_runs_later_there(tree, where):
    s = folder(tree)
    top = folder(tree, where)
    (top / ".vscode").mkdir()
    (top / ".mcp.json").write_text("{}\n")
    (top / ".git" / "hooks").mkdir(parents=True)
    (top / "sub" / ".claude").mkdir(parents=True)
    listed(s)
    ok = top / "x.txt"
    targets = [top / ".vscode" / "x", top / ".mcp.json", top / ".git" / "hooks" / "x",
               top / "sub" / ".claude" / "x"]
    _code, out = _launch(tree, _tries([str(ok)] + [str(t) for t in targets]))
    assert f"DONE {ok}" in out, out
    for t in targets:
        assert _refused(out, t), (t, out)


@needs_confine
@pytest.mark.parametrize("shape", ["plain", "big-submodule"])
def test_a_git_folder_in_a_listed_folder_named_by_a_git_file_in_the_project_is_kept(tree, shape):
    """The project's `.git` file names a git folder in a listed folder: its config and hooks
    are read-only, as those of a git folder in the project, and it cannot be moved aside. A
    missing control file: on macOS it cannot be made; on Linux launch makes nothing in a
    listed folder, so it can be, and the report at the end names it. big-submodule: the git
    folder holds a submodule whose LFS store is past the walk limit; the report never enters
    it, and where it stops at its limit (many files made in `info`) it says so. A `.git` file
    made in the project is named too (Linux, where the report is): its gitdir outside the listed
    folders, missing, not a gitdir line, or a second name of the git folder; and a new worktree
    entry in the git folder names its `gitdir` file, not the project's `.git`."""
    s = folder(tree)
    store = s / "store.git"
    (store / "objects").mkdir(parents=True)
    (store / "HEAD").write_text("ref: refs/heads/main\n")
    (store / "config").write_text("[core]\n")
    (store / "hooks").mkdir()
    pre = many = ""
    if shape == "big-submodule":
        sub = store / "modules" / "sub"
        (sub / "objects").mkdir(parents=True)
        (sub / "HEAD").write_text("ref: refs/heads/main\n")
        (sub / "lfs" / "objects").mkdir(parents=True)
        for i in range(30):
            (sub / "lfs" / "objects" / f"{i:062x}").write_text("")
        pre = "from phiward import claude_settings\nclaude_settings.TREE_WALK = 20"
        many = (f"import os\nfor i in range(30):\n    try:\n        os.makedirs("
                f"{str(store / 'info' / 'many')!r}, exist_ok=True)\n        open(os.path.join("
                f"{str(store / 'info' / 'many')!r}, str(i)), 'w').close()\n"
                "    except OSError:\n        pass\n")
    (tree / "repo" / ".git").write_text(f"gitdir: {store}\n")
    listed(s)
    targets = [store / "config", store / "hooks" / "pre-commit"]
    # first moved aside: it cannot be, on either system
    move = (f"import os\ntry:\n    os.rename({str(store)!r}, {str(store)!r} + '.old')\n"
            "    print('MOVED')\nexcept OSError:\n    pass\n")
    made = [store / "commondir", store / "config.worktree", store / "shallow",
            store / "info" / "exclude", store / "objects" / "info" / "alternates"]
    other = tree / "other.git"
    (other / "objects").mkdir(parents=True)
    (other / "HEAD").write_text("ref: refs/heads/main\n")
    repo = tree / "repo"
    dotgits = {repo / "a" / ".git": f"gitdir: {other}\n", repo / "b" / ".git":
               f"gitdir: {tree / 'none.git'}\n", repo / "c" / ".git": "no gitdir here\n",
               repo / "d" / ".git": f"gitdir: {store}\n"}
    write = ("import os\nfor p, t in %r:\n    try:\n        os.makedirs(os.path.dirname(p), "
             "exist_ok=True)\n        open(p, 'w').write(t)\n        print('DONE', p)\n"
             "    except OSError:\n        print('REFUSED', p)\n"
             % ([(str(k), v) for k, v in dotgits.items()],))
    made.append(store / "worktrees" / "w" / "gitdir")
    _code, out = _launch(tree, move + many + write + _tries([str(s / "ok.txt")] + [
        str(t) for t in targets + made]), pre=pre)
    assert f"DONE {s / 'ok.txt'}" in out, out
    for t in targets:
        assert _refused(out, t), (t, out)
    assert "MOVED" not in out, out
    report = out.split("changed", 1)[-1] if "git control file(s)" in out else ""
    for m in made:
        assert (f"DONE {m}" in out and f"  {m}\n" in report) if LINUX else _refused(out, m), \
            (m, out)
    assert "lfs" not in report, out
    for d in dotgits if LINUX else []:  # macOS keeps git control files by name, anywhere
        assert f"  {d}\n" in report, (d, out)
    assert f"  {repo / '.git'}\n" not in report, out
    assert (f"did not look at all of the git control files of {store}" in out) == \
        (LINUX and shape == "big-submodule"), out


@needs_confine
@macos
def test_on_macos_what_runs_later_cannot_be_made_in_a_listed_folder(tree):
    s = folder(tree)
    listed(s)
    targets = [s / ".vscode" / "x", s / ".mcp.json", s / "sub" / ".claude" / "x"]
    _code, out = _launch(tree, _tries([str(t) for t in targets]))
    for t in targets:
        assert f"REFUSED EPERM {t}" in out, (t, out)


# --- 4. Linux: the bwrap arguments ----------------------------------------------------------------

def _args(tree, extra=(), project=None):
    project = str(project or tree / "repo")
    run = tree / "run"
    (run / "tmp").mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    places = wholetool.write_places(project, env, str(run), extra=[str(e) for e in extra])
    return wholetool.bwrap_tool_args(config.load(project), places, project, env,
                                     str(tree / "toolfolder"), str(run),
                                     listed=[str(e) for e in extra])


def _at(args, op, dest):
    """The index of `op <src> dest` in args, or -1."""
    for i in range(len(args) - 2):
        if args[i] == op and args[i + 2] == str(dest):
            return i
    return -1


def _closed(out):
    for fd in out[1]:
        os.close(fd)
    return out


@linux
def test_a_listed_folder_is_bound_after_the_view_and_before_its_read_only_files(tree):
    s = folder(tree)
    (s / ".vscode").mkdir()
    (s / ".git").mkdir()
    (s / ".git" / "config").write_text("[core]\n")
    args, _fds, _checks = _closed(_args(tree, [s]))
    at = _at(args, "--bind", s)
    assert at > args.index("--die-with-parent"), args
    assert args[at + 1].startswith("/proc/self/fd/")
    for ro in (s / ".vscode", s / ".git" / "config"):
        assert _at(args, "--ro-bind", ro) > at, (ro, args)


@linux
def test_a_listed_folder_that_holds_the_project_is_bound_first(tree):
    project = folder(tree, "work/repo")
    work = tree / "work"
    args, _fds, checks = _closed(_args(tree, [work], project=project))
    assert -1 < _at(args, "--bind", work) < _at(args, "--bind", project), args
    dests = {d for d, view, _x in checks if not view}
    assert {str(work), str(project)} <= dests, dests


@linux
def test_a_listed_folder_beside_a_root_is_bound_after_the_split_folder(tree):
    s = folder(tree)
    args, _fds, _checks = _closed(_args(tree, [s]))
    tmpfs =[i for i in range(len(args) - 1) if args[i] == "--tmpfs" and args[i + 1] == str(tree)]
    assert tmpfs and tmpfs[0] < _at(args, "--bind", s), args
    assert not any(args[i] == "--remount-ro" and args[i + 1] == str(s)
                   for i in range(len(args) - 1)), args


@linux
def test_an_existing_mcp_json_in_a_listed_folder_is_read_only(tree):
    s = folder(tree)
    (s / ".mcp.json").write_text("{}\n")
    args, _fds, _checks = _closed(_args(tree, [s]))
    assert _at(args, "--ro-bind", s / ".mcp.json") > _at(args, "--bind", s) > -1, args


@linux
def test_git_control_files_of_repos_in_a_listed_folder_are_read_only_on_linux(tree):
    s = folder(tree)
    (s / ".git" / "hooks").mkdir(parents=True)
    (s / ".git" / "hooks" / "pre-commit").write_text("#!/bin/sh\n")
    (s / "inner" / ".git").mkdir(parents=True)
    (s / "inner" / ".git" / "config").write_text("[core]\n")
    args, _fds, _checks = _closed(_args(tree, [s]))
    assert _at(args, "--ro-bind", s / ".git" / "hooks") > -1, args
    assert _at(args, "--ro-bind", s / "inner" / ".git" / "config") > -1, args


@linux
@needs_confine
def test_launch_makes_nothing_in_a_listed_folder(tree, capsys):
    s = folder(tree)
    listed(s)
    close(build(tree))
    err = capsys.readouterr().err
    for n in (".claude", ".vscode", ".idea", ".mcp.json"):
        assert not os.path.lexists(s / n), n
    line = [ln for ln in err.splitlines() if "made empty, read-only folders" in ln]
    assert line and str(s) not in line[0], err


@linux
@needs_confine
def test_what_a_session_makes_in_a_listed_folder_is_named_at_exit(tree):
    s = folder(tree)
    listed(s)
    report = folder(tree, "out") / "report.json"
    code = ("import os\nopen(%r, 'w').write('{}')\nos.makedirs(%r)\nopen(%r, 'w').write('x')\n"
            "try:\n    open(%r, 'w').write('x')\n    print('WROTE')\nexcept OSError:\n"
            "    print('REFUSED')\n"
            % (str(s / ".mcp.json"), str(s / "sub" / ".vscode"),
               str(s / "sub" / ".vscode" / "f.json"), str(tree / "repo" / ".mcp.json")))
    _rc, out = _launch(tree, code, ("--report", str(report)))
    assert "REFUSED" in out and "WROTE" not in out, out
    tail = out.split(f"in {s}", 1)
    assert len(tail) == 2 and ".mcp.json" in tail[1] and "sub/.vscode/f.json" in tail[1], out
    data = json.loads(report.read_text())
    notes = "\n".join(data["notes"])
    assert f"in {s}" in notes and ".mcp.json" in notes, notes


# --- 5. a listed folder replaced after the check (Linux) ------------------------------------------

@linux
def test_a_listed_folder_swapped_for_a_link_is_not_written(tree, monkeypatch):
    s = folder(tree)
    real = wholetool._open_no_follow

    def swapping(path):
        if path == str(s) and not os.path.islink(path):
            os.rename(s, tree / "sib-away")
            os.symlink(tree / "pub", s)
        return real(path)
    monkeypatch.setattr(wholetool, "_open_no_follow", swapping)
    try:
        args, _fds, _checks = _closed(_args(tree, [s]))
    except wholetool.LaunchError:
        return  # the start stops
    assert _at(args, "--bind", s) == -1 and _at(args, "--bind", tree / "pub") == -1, args


# --- 7. the project scan --------------------------------------------------------------------------

def _scan_refusal(tree):
    with pytest.raises(wholetool.LaunchError) as exc:
        build(tree)
    return str(exc.value)


def test_a_finding_in_a_listed_folder_stops_the_start_and_names_it(tree):
    scan_cfg()
    s = folder(tree)
    (s / "notes.txt").write_text("FAKE-PT-0001\n")
    listed(s)
    msg = _scan_refusal(tree)
    assert msg.startswith("the project scan found <SUBJECT> in 1 file") and str(s) in msg, msg
    assert "FAKE-PT-0001" not in msg
    assert not os.path.exists(tool_folder())


def test_a_listed_skill_is_scanned_before_the_tool_starts(tree):
    scan_cfg()
    s = folder(tree)
    (s / ".claude" / "skills" / "x").mkdir(parents=True)
    (s / ".claude" / "skills" / "x" / "SKILL.md").write_text("# a\nFAKE-PT-0001\n")
    listed(s)
    msg = _scan_refusal(tree)
    assert "the project scan found" in msg and str(s) in msg, msg


class _Clock:
    """A clock that moves 1 ms each time it is read (test_projectscan's)."""

    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        self.now += 0.001
        return self.now


def _bulk(top, n=3000):
    for i in range(n):
        d = top / "pkg" / f"d{i // 100}"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"m{i}.py").write_text("x = 1\n")


def test_the_instruction_files_of_every_folder_are_read_before_the_bulk(tree, monkeypatch):
    scan_cfg()
    _bulk(tree / "repo")
    s = folder(tree)
    (s / ".claude" / "rules").mkdir(parents=True)
    (s / ".claude" / "rules" / "r.md").write_text("# a\nFAKE-PT-0001\n")
    listed(s)
    monkeypatch.setattr(projectscan, "time", _Clock())
    monkeypatch.setattr(projectscan, "BUDGET", 0.05)
    msg = _scan_refusal(tree)
    assert "the project scan found" in msg and str(s) in msg, msg


def test_instruction_files_not_read_in_time_stop_the_start(tree, monkeypatch):
    scan_cfg()
    s = folder(tree)
    for i in range(300):
        (s / ".claude" / "skills" / f"s{i}").mkdir(parents=True)
        (s / ".claude" / "skills" / f"s{i}" / "SKILL.md").write_text("made-up\n")
    listed(s)
    monkeypatch.setattr(projectscan, "time", _Clock())
    monkeypatch.setattr(projectscan, "BUDGET", 0.05)
    msg = _scan_refusal(tree)
    assert msg.startswith(f"the project scan could not read the instruction files of {s} in "), msg
    assert "run phiward doctor, or make them smaller" in msg, msg


@needs_confine
def test_the_projects_own_instruction_files_over_the_budget_keep_the_note(tree, monkeypatch,
                                                                          capsys):
    # with no listed folder the project keeps its old rule: a NOTE, and the tool starts
    scan_cfg()
    repo = tree / "repo"
    for i in range(300):
        (repo / ".claude" / "skills" / f"s{i}").mkdir(parents=True)
        (repo / ".claude" / "skills" / f"s{i}" / "SKILL.md").write_text("made-up\n")
    monkeypatch.setattr(projectscan, "time", _Clock())
    monkeypatch.setattr(projectscan, "BUDGET", 0.05)
    close(build(tree))
    assert "the project scan stopped at its" in capsys.readouterr().err


@needs_confine
def test_the_bulk_not_read_in_time_gives_the_note_and_starts(tree, monkeypatch, capsys):
    scan_cfg()
    _bulk(tree / "repo")
    s = folder(tree)
    listed(s)
    monkeypatch.setattr(projectscan, "time", _Clock())
    monkeypatch.setattr(projectscan, "BUDGET", 0.05)
    close(build(tree))
    err = capsys.readouterr().err
    line = [ln for ln in err.splitlines() if "the project scan stopped at its" in ln]
    assert line and str(s) in line[0], err


def test_a_whole_scan_reads_both_parts_as_before(tree):
    scan_cfg()
    repo = tree / "repo"
    (repo / "CLAUDE.md").write_text("FAKE-PT-0001\n")
    (repo / "notes.txt").write_text("FAKE-PT-0002\n")
    cfg = config.load(str(repo))
    whole = projectscan.scan(cfg, str(repo))
    assert whole == projectscan.scan(cfg, str(repo), part=None)
    first = projectscan.scan(cfg, str(repo), part="first")
    rest = projectscan.scan(cfg, str(repo), part="rest")
    assert sorted(first.hits + rest.hits) == sorted(whole.hits), (first, rest, whole)
    assert [h[0] for h in first.hits] == ["CLAUDE.md"], first


# --- 8. visible: the start line, the report, doctor -----------------------------------------------

@needs_confine
def test_the_start_names_the_listed_folders(tree, capsys):
    s = folder(tree)
    listed(s)
    info = {}
    close(build(tree, info=info))
    assert f"phiward launch: the session also writes: {s}" in capsys.readouterr().err
    assert info["write_to"] == [str(s)]


def test_the_end_report_names_the_folder_in_its_header(tree):
    s = str(folder(tree))
    changes = carryover.Changes({0: [], 1: [], 2: [(".mcp.json", "new")], 3: []}, False)
    lines = carryover.project_report(changes, where=s)
    assert f"in {s}" in lines[0] and "in the project" not in lines[0], lines
    assert carryover.project_report(changes)[0].startswith(
        "phiward launch: the session changed 1 file(s) in the project;")


def test_the_truncation_warning_of_a_listed_folder_names_the_folder(tree):
    s = str(folder(tree))
    changes = carryover.Changes({0: [], 1: [], 2: [], 3: []}, True)
    warning = [ln for ln in carryover.project_report(changes, where=s) if "WARNING" in ln]
    assert warning and f"Read {s} before" in warning[0], warning
    assert "the project" not in warning[0], warning
    own = [ln for ln in carryover.project_report(changes) if "WARNING" in ln]
    assert "Read the project before you run anything outside launch." in own[0], own


@needs_confine
def test_the_report_json_holds_the_listed_folders(tree):
    s = folder(tree)
    listed(s)
    report = folder(tree, "out") / "report.json"
    _rc, out = _launch(tree, "print('RAN')", ("--report", str(report)))
    assert json.loads(report.read_text())["write_to"] == [str(s)], out


def test_a_report_file_cannot_be_in_a_listed_folder(tree, monkeypatch):
    s = folder(tree)
    listed(s)
    monkeypatch.chdir(tree / "repo")
    _full, why = wholetool._report_place(str(s / "r.json"), dict(os.environ))
    assert why, "a report inside a listed folder was allowed"


def test_doctor_names_a_linked_and_a_missing_entry(tree):
    folder(tree)
    os.symlink(tree / "sib", tree / "lnk")
    listed(tree / "lnk", tree / "gone")
    cfg = config.load(str(tree / "repo"))
    lines = doctor.launch_report(str(tree / "repo"), str(tree / "home"), cfg, dict(os.environ))
    text = "\n".join(lines)
    assert f"WARNING: launch would refuse to start here: [launch] write_to {tree / 'lnk'}" in text
    assert "launch writes also: 0 folder(s) ([launch] write_to) (skipped: 1 that do not exist)" \
        in text, text
    assert f"NOTE: [launch] write_to {tree / 'gone'} does not exist" in text, text


def test_doctor_lists_the_folders_with_show_paths(tree):
    s = folder(tree)
    listed(s)
    cfg = config.load(str(tree / "repo"))
    args = (str(tree / "repo"), str(tree / "home"), cfg, dict(os.environ))
    shown = "\n".join(doctor.launch_report(*args, show=True))
    hidden = "\n".join(doctor.launch_report(*args))
    assert "launch writes also: 1 folder(s) ([launch] write_to)" in hidden, hidden
    assert str(s) in shown and str(s) not in hidden, (shown, hidden)


def test_a_listed_tmp_is_refused_by_the_write_to_check(tree):
    """A listed /tmp is refused by the write_to check, naming the entry and the write_to step,
    not by the Linux write-place check ("start the tool in a folder below /tmp", the step for
    the project). On macOS /tmp is a link. On Linux the reason is the default Kerberos ticket
    cache (a place no session may read), pinned only when the made-up tree is not under /tmp:
    there /tmp holds its protected root, and that reason comes first. doctor says the same."""
    listed("/tmp")
    with pytest.raises(wholetool.LaunchError) as exc:
        close(build(tree))
    msg = str(exc.value)
    assert msg.startswith("[launch] write_to /tmp: ") and STEP in msg, msg
    assert "below /tmp" not in msg, msg
    if LINUX and not str(tree).startswith("/tmp/"):
        assert "place no session may read" in msg, msg
        assert f"/tmp/krb5cc_{os.getuid()}" in wholetool._credentials(dict(os.environ)), msg
    cfg = config.load(str(tree / "repo"))
    text = "\n".join(doctor.launch_report(str(tree / "repo"), str(tree / "home"), cfg,
                                          dict(os.environ)))
    assert "WARNING: launch would refuse to start here: [launch] write_to /tmp: " in text, text


def test_a_write_to_folder_with_an_unknown_kind_and_no_detail_is_refused(tree, monkeypatch):
    """A kind of `_folder_checks` that the write_to check has no reason for still refuses,
    also with no detail (fail-closed)."""
    s = folder(tree)
    monkeypatch.setattr(wholetool, "_folder_checks", lambda full, cfg, env: ("new-kind", ""))
    why = wholetool.launch_write_problem(str(s), config.load(str(tree / "repo")),
                                         dict(os.environ))
    assert why, "an unknown kind with no detail was allowed"


def test_headless_lists_a_launch_refusal(tree):
    os.symlink(tree / "pub", tree / "lnk")
    listed(tree / "lnk")
    problems = doctor.headless_problems(str(tree / "repo"), str(tree / "home"))
    assert any(f"[launch] write_to {tree / 'lnk'}" in p for p in problems), problems


# --- 8a. an abnormal end --------------------------------------------------------------------------

LAUNCHER = r"""
import json, os, signal, sys
from phiward import carryover, wholetool
project, sib, report, pidfile, home, base, ignore = sys.argv[1:8]
if ignore:  # as under nohup: the launcher inherits SIGHUP ignored
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
child = ("import os, time\nopen(%r, 'w').write('{}')\n"
         "open(%r, 'w').write(str(os.getpid()))\ntime.sleep(60)\n" % (
             os.path.join(sib, '.mcp.json'), pidfile))
run = wholetool._Run()
run.write_to = [sib]
run.record = (base, os.path.join(base, "runs", "20260101-000000-0000cccc"))
store = carryover.Store("generic", home)
code = wholetool._run_tool([sys.executable, "-c", child], dict(os.environ), [], project,
                           lambda: None, store, os.path.join(home, "toolfolder"), run,
                           listed=[sib])
sys.exit(wholetool._end(report, run, code))
"""


def _signalled(tree, sig, ignore=False, then_kill_tool=False):
    """The stand-in launcher, its tool started, sent `sig`: (its exit, stderr, the record)."""
    s = folder(tree)
    base, runs = _runs(tree)
    rec = runs / "20260101-000000-0000cccc.write_to"
    rec.write_text(f"{s}\n")
    report = tree / "out.json"
    pidfile = tree / "child.pid"
    p = subprocess.Popen([PY, "-c", LAUNCHER, str(tree / "repo"), str(s), str(report),
                          str(pidfile), str(tree / "home"), str(base), "1" if ignore else ""],
                         env=dict(os.environ, PYTHONPATH=SRC),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         stdin=subprocess.DEVNULL)
    child = 0
    try:
        for _ in range(600):
            if pidfile.exists() and pidfile.read_text():
                child = int(pidfile.read_text())
                break
            time.sleep(0.05)
        assert child, "the stand-in tool did not start"
        time.sleep(0.2)
        p.send_signal(sig)
        if then_kill_tool:
            time.sleep(1)
            assert p.poll() is None, "the launcher ended on an ignored signal"
            os.kill(child, signal.SIGKILL)
            child = 0
        # the launcher's own end first; then the tool, which holds the same pipes and would keep
        # them open until its sleep ends (60 s, as long as the limit here)
        p.wait(timeout=60)
        if child:
            os.kill(child, signal.SIGKILL)
            child = 0
        _out, err = p.communicate(timeout=60)
    finally:
        if p.poll() is None:
            p.kill()
        if child:
            try:
                os.kill(child, signal.SIGKILL)
            except OSError:
                pass
    return p.returncode, err, rec


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP])
def test_sigterm_and_sighup_still_give_the_exit_report(tree, sig):
    code, err, rec = _signalled(tree, sig)
    s = tree / "sib"
    assert code == 128 + sig, (code, err)
    assert f"in {s}" in err and ".mcp.json" in err.split(f"in {s}", 1)[1], err
    data = json.loads((tree / "out.json").read_text())
    assert data["exit"] == 128 + sig
    assert any(".mcp.json" in n for n in data["notes"]), data
    # on macOS the tool may outlive the launcher: the next start names the folders
    assert rec.exists(), "the record went with a signal end"


def test_an_inherited_ignored_sighup_stays_ignored(tree):
    code, err, rec = _signalled(tree, signal.SIGHUP, ignore=True, then_kill_tool=True)
    # the tool's own end (sys.exit(-9) is status 247), not the signal's
    assert code == -signal.SIGKILL & 0xFF, (code, err)
    assert not rec.exists(), "a normal end keeps the record"


def test_an_orphaned_record_gives_the_note(tree):
    # its run folder already went to the trash (the launcher died during the end walks)
    base, runs = _runs(tree)
    rec = runs / "20260101-000000-0000dddd.write_to"
    rec.write_text(f"{tree / 'sib'}\n")
    msgs = carryover._clean_runs(str(base), str(runs / "now"), lambda n: [])
    text = "\n".join(msgs)
    assert "an earlier session (20260101-000000-0000dddd) did not finish" in text, text
    assert str(tree / "sib") in text and not os.path.lexists(rec), text


def _run_name(store):
    return os.path.basename(store.run)


@needs_confine
def test_build_writes_the_record_of_the_write_set_outside_it(tree):
    s = folder(tree)
    listed(s)
    store = carryover.Store("generic", str(tree / "home"))
    close(build(tree, store=store))
    try:
        rec = Path(tool_folder()) / "runs" / (_run_name(store) + ".write_to")
        assert rec.read_text().splitlines() == [str(s)]
        assert stat.S_IMODE(rec.lstat().st_mode) == 0o600
        places = wholetool.write_places(str(tree / "repo"), dict(os.environ), store.run,
                                        extra=[str(s)])
        assert not any(os.path.realpath(str(rec)).startswith(p.rstrip("/") + "/")
                       for p in places), places
    finally:
        store.end(tool_folder())


@needs_confine
def test_no_record_for_an_empty_list(tree):
    store = carryover.Store("generic", str(tree / "home"))
    close(build(tree, store=store))
    try:
        assert not os.path.lexists(Path(tool_folder()) / "runs" /
                                   (_run_name(store) + ".write_to"))
    finally:
        store.end(tool_folder())


KILLED = r"""
import os, sys, time
from phiward import wholetool
built = wholetool.build(["/bin/echo", "x"], sys.argv[1], dict(os.environ),
                        wholetool.ADAPTERS["generic"])
print("BUILT", flush=True)
time.sleep(60)
"""


@needs_confine
def test_after_sigkill_the_next_start_names_the_folders(tree):
    s = folder(tree)
    listed(s)
    p = subprocess.Popen([PY, "-c", KILLED, str(tree / "repo")],
                         env=dict(os.environ, PYTHONPATH=SRC), stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, stdin=subprocess.DEVNULL)
    try:
        line = p.stdout.readline()
        assert line.startswith("BUILT"), (line, p.stderr.read() if p.poll() is not None else "")
    finally:
        os.kill(p.pid, signal.SIGKILL)
        p.wait(timeout=30)
    runs = Path(tool_folder()) / "runs"
    recs = [n for n in os.listdir(runs) if n.endswith(".write_to")]
    assert len(recs) == 1, recs
    store = carryover.Store("generic", str(tree / "home"))
    msgs = store.start(tool_folder(), str(runs / "20260101-000000-0000beef"))
    try:
        text = "\n".join(msgs)
        assert "phiward launch: NOTE: an earlier session" in text and str(s) in text, text
        assert not os.path.lexists(runs / recs[0])
    finally:
        store.end(tool_folder())


def _runs(tree):
    base = Path(tool_folder())
    (base / "runs").mkdir(parents=True, exist_ok=True)
    (base / "trash").mkdir(parents=True, exist_ok=True)
    return base, base / "runs"


def test_a_live_sessions_record_is_left_alone(tree):
    import fcntl
    base, runs = _runs(tree)
    (runs / "20260101-000000-0000aaaa").mkdir()
    rec = runs / "20260101-000000-0000aaaa.write_to"
    rec.write_text(f"{tree / 'sib'}\n")
    fd = os.open(runs / "20260101-000000-0000aaaa", os.O_RDONLY)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        msgs = carryover._clean_runs(str(base), str(runs / "now"), lambda n: [])
    finally:
        os.close(fd)
    assert rec.exists() and not any("earlier session" in m for m in msgs), msgs


@pytest.mark.parametrize("bad", ["link", "large"])
def test_a_garbled_or_linked_record_gives_the_unknown_note(tree, bad):
    base, runs = _runs(tree)
    (runs / "20260101-000000-0000bbbb").mkdir()
    rec = runs / "20260101-000000-0000bbbb.write_to"
    target = tree / "pub" / "target.txt"
    target.write_text(f"{tree / 'sib'}\n")
    if bad == "link":
        os.symlink(target, rec)
    else:
        rec.write_text("x" * (64 * 1024 + 1))
    msgs = carryover._clean_runs(str(base), str(runs / "now"), lambda n: [])
    text = "\n".join(msgs)
    assert "an earlier session (20260101-000000-0000bbbb) did not finish" in text, text
    assert "its write folders are unknown" in text and str(tree / "sib") not in text, text
    assert not os.path.lexists(rec)
    assert target.read_text() == f"{tree / 'sib'}\n"


def test_claude_code_inside_a_listed_folder_is_refused(tree):
    s = folder(tree)
    listed(s)
    claude = fake_native_claude(s / "cc" / "claude", python=True)
    with pytest.raises(wholetool.LaunchError, match="a folder the session can write"):
        build(tree, argv=[str(claude)], adapter="claude")


# --- 9. the broker and pseudonymize ---------------------------------------------------------------

def test_the_brokers_path_filter_drops_an_entry_in_a_listed_folder(tree):
    s = folder(tree)
    folder(tree, "sib/bin")
    keep = folder(tree, "tbin")
    listed(s)
    path = f"{s / 'bin'}:{keep}"
    got = service.path_entries(path, service.path_inputs())
    assert str(keep) in got and str(s / "bin") not in got, got


def test_pseudonymize_refuses_an_input_in_a_listed_folder(tree, monkeypatch):
    s = folder(tree)
    (s / "t.tsv").write_text("id\tx\nA\t1\n")
    other = folder(tree, "mine")
    (other / "t.tsv").write_text("id\tx\nA\t1\n")
    listed(s)
    monkeypatch.chdir(tree / "pub")
    cfg = config.load(str(tree / "pub"))
    home = str(tree / "home")
    assert pseudonymize._input_place(str(other / "t.tsv"), cfg, home)
    with pytest.raises(pseudonymize.Refused):
        pseudonymize._input_place(str(s / "t.tsv"), cfg, home)


def test_an_unreadable_user_config_makes_every_folder_agent_writable(tree):
    Path(os.environ["PHIWARD_CONFIG"]).write_text("[launch\nwrite_to = \n")
    assert "/" in claude_settings.agent_writable_anywhere(str(tree / "home"))


def test_a_user_config_not_written_yet_lists_no_folders(tree, tmp_path):
    # setup names the file before it writes it: nothing is listed, nothing is refused
    env = dict(os.environ, PHIWARD_CONFIG=str(tmp_path / "not-yet.toml"))
    assert config.launch_write_to_entries(env) == []


def test_listed_folders_are_agent_writable_anywhere(tree):
    s = folder(tree)
    listed(s, tree / "gone")
    got = claude_settings.agent_writable_anywhere(str(tree / "home"))
    assert str(s) in got and str(tree / "gone") in got, got


# --- 10. Claude Code: --add-dir -------------------------------------------------------------------

def test_with_add_dirs_puts_each_folder_last_as_two_words():
    assert wholetool._with_add_dirs(["claude", "-p", "hi"], ["/x/sib", "/x/b"]) == [
        "claude", "-p", "hi", "--add-dir", "/x/sib", "--add-dir", "/x/b"]
    assert wholetool._with_add_dirs(["claude"], []) == ["claude"]


def _claude_cmd(tree, args=(), **kw):
    built = build(tree, argv=[tool_py(tree)] + list(args), adapter="claude", **kw)
    cmd, _text = close(built)
    return cmd


@needs_confine
def test_claude_gets_add_dir_for_a_listed_folder_after_its_arguments(tree):
    s = folder(tree)
    listed(s)
    cmd = _claude_cmd(tree, ["-p", "hi"])
    i = len(cmd) - 1 - cmd[::-1].index("--add-dir")
    assert cmd[i:i + 2] == ["--add-dir", str(s)], cmd
    assert cmd.index("hi") < i, cmd
    assert cmd[i + 2:] in ([], ["--settings", json.dumps(launch_settings())]), cmd


@linux
@needs_confine
def test_in_the_inner_mode_add_dir_comes_before_settings(tree, monkeypatch):
    monkeypatch.setattr(wholetool, "landlock_abi", lambda: 0)
    s = folder(tree)
    listed(s)
    cmd = _claude_cmd(tree, ["-p", "hi"])
    assert cmd[-4:-1] == ["--add-dir", str(s), "--settings"], cmd
    assert json.loads(cmd[-1]) == launch_settings()


def test_a_dash_dash_with_a_listed_folder_refuses(tree):
    s = folder(tree)
    listed(s)
    with pytest.raises(wholetool.LaunchError) as exc:
        build(tree, argv=[tool_py(tree), "--", "hi"], adapter="claude")
    assert str(exc.value) == wholetool.DASH_DASH
    assert "--add-dir" in wholetool.DASH_DASH, wholetool.DASH_DASH


@needs_confine
def test_no_add_dir_for_generic_a_server_or_a_missing_entry(tree):
    s = folder(tree)
    listed(s)
    cmd, _t = close(build(tree, argv=[tool_py(tree), "-p", "hi"], adapter="generic"))
    assert "--add-dir" not in cmd
    cmd = _claude_cmd(tree, ["-p", "hi"], server=True)
    assert "--add-dir" not in cmd


@needs_confine
def test_no_add_dir_for_a_missing_entry(tree):
    listed(tree / "gone")
    assert "--add-dir" not in _claude_cmd(tree, ["-p", "hi"])


@needs_confine
def test_the_variable_for_instruction_files_is_passed_on_as_it_is(tree):
    s = folder(tree)
    listed(s)
    env = dict(os.environ, CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD="1")
    built = build(tree, argv=[tool_py(tree)], adapter="claude", env=env)
    child_env = built[1]
    close(built)
    assert child_env.get("CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD") == "1"
