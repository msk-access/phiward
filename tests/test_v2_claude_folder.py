"""The PATH folder that holds `claude`, inside the home folder: with umask 002 the installer
left it (`~/.local/bin`) and the folders above it group-writable, so the version check refused
it and the wiring silently left out the protected patterns. install (and setup, in its Machine
part) now makes them writable by the operator alone before the version is read, top down and
never through a link. Made-up trees only."""

import json
import os
import stat
import sys
import time

import pytest

from helpers import Tty, fake_native_claude
from phiward import claude_settings, install, selfcheck

REAL_CLAUDE_VERSION = claude_settings.claude_version
REAL_CLAUDE_FOLDER = install._claude_folder


def _mode(p):
    return stat.S_IMODE(os.lstat(p).st_mode)


def _local_bin(home, mode=0o775):
    b = home / ".local" / "bin"
    fake_native_claude(b / "claude")
    os.chmod(home / ".local", mode)
    os.chmod(b, mode)
    return b


@pytest.fixture()
def real_lookup(monkeypatch):
    """The real lookup of `claude` and of its version, on a PATH of made-up folders only."""
    monkeypatch.setattr(install, "_claude_folder", REAL_CLAUDE_FOLDER)
    monkeypatch.setattr(claude_settings, "claude_version", REAL_CLAUDE_VERSION)


def test_a_group_writable_local_bin_with_claude_gets_the_patterns_in_the_wiring(
        tree, home, real_lookup, monkeypatch, capsys):
    b = _local_bin(home)
    monkeypatch.setenv("PATH", f"{b}:/usr/bin:/bin")
    monkeypatch.setattr(sys, "stdin", Tty())
    monkeypatch.chdir(tree / "repo")
    assert claude_settings.claude_version() is None  # the wall: the folder is refused
    assert install.main(["claude", "--user", "--write", "--yes"]) == 0
    out = capsys.readouterr().out
    assert _mode(b) == 0o755 and _mode(home / ".local") == 0o755
    assert _mode(home) == 0o755  # the home folder itself is never changed
    assert "made ~/.local/bin and ~/.local writable by you alone" in out, out
    settings = (home / ".claude" / "settings.json").read_text()
    assert f"{tree}/runs/*/panel" in json.dumps(json.loads(settings)), settings
    assert claude_settings.claude_version() == (2, 1, 330)


def test_a_claude_that_does_not_answer_is_no_version_in_time(home, real_lookup, monkeypatch):
    # a site's wrapper that waits for a child: the child holds the pipe after the wrapper is killed
    b = _local_bin(home, 0o755)
    (b / "claude").write_text("#!/bin/sh\nsleep 20 &\nwait\n")
    monkeypatch.setenv("PATH", f"{b}:/usr/bin:/bin")
    start = time.monotonic()
    assert claude_settings.claude_version(timeout=0.5) is None
    assert time.monotonic() - start < 10


def test_the_home_folder_itself_is_left_alone_and_named(tree, home, real_lookup, monkeypatch):
    b = _local_bin(home)
    os.chmod(home, 0o775)
    monkeypatch.setenv("PATH", f"{b}:/usr/bin:/bin")
    monkeypatch.chdir(tree / "repo")
    lines = install.claude_folder_lines()
    assert _mode(home) == 0o775
    assert _mode(b) == 0o755 and _mode(home / ".local") == 0o755
    assert any("~/.local/bin" in ln and "writable by you alone" in ln for ln in lines), lines
    assert any("still" in ln and "your home folder" in ln and "chmod go-w ~" in ln
               for ln in lines), lines


def test_a_link_on_the_way_is_left_alone_and_named(tree, home, real_lookup, monkeypatch):
    real = home / "tools" / "bin"
    fake_native_claude(real / "claude")
    os.chmod(home / "tools", 0o775)
    os.chmod(real, 0o775)
    (home / ".local").mkdir()
    os.symlink(real, home / ".local" / "bin")
    monkeypatch.setenv("PATH", f"{home / '.local' / 'bin'}:/usr/bin:/bin")
    monkeypatch.chdir(tree / "repo")
    lines = install.claude_folder_lines()
    assert _mode(real) == 0o775 and _mode(home / "tools") == 0o775  # never through the link
    assert any("still" in ln and "~/tools" in ln for ln in lines), lines


def test_another_accounts_folder_is_left_alone_and_what_is_below_it_too(
        tree, home, real_lookup, monkeypatch):
    b = _local_bin(home)
    monkeypatch.setenv("PATH", f"{b}:/usr/bin:/bin")
    monkeypatch.chdir(tree / "repo")
    theirs = os.lstat(home / ".local")
    real_fstat = os.fstat

    def fstat(fd):
        st = real_fstat(fd)
        if (st.st_dev, st.st_ino) == (theirs.st_dev, theirs.st_ino):
            fields = list(st)
            fields[4] = os.getuid() + 12345
            return os.stat_result(fields)
        return st

    monkeypatch.setattr(os, "fstat", fstat)
    lines = install.claude_folder_lines()
    assert _mode(home / ".local") == 0o775 and _mode(b) == 0o775
    assert not any(ln.startswith("made ") for ln in lines), lines
    assert any("still" in ln and "~/.local" in ln for ln in lines), lines


def test_a_middle_folder_swapped_for_a_link_after_the_check_changes_nothing(
        tree, home, monkeypatch):
    # a group member renames ~/.local and puts a link to another folder of yours in its place,
    # between the lookup and the change: the change must not follow it
    b = _local_bin(home)
    other = home / "other" / "bin"
    other.mkdir(parents=True)
    os.chmod(home / "other", 0o775)
    os.chmod(other, 0o775)

    def found():
        os.rename(home / ".local", home / "moved")
        os.symlink(home / "other", home / ".local")
        return str(b)

    monkeypatch.setattr(install, "_claude_folder", found)
    install.claude_folder_lines()
    assert _mode(other) == 0o775 and _mode(home / "other") == 0o775
    assert _mode(home / "moved") == 0o775 and _mode(home / "moved" / "bin") == 0o775


def test_a_claude_in_the_project_is_never_used_to_aim_the_change(
        tree, home, real_lookup, monkeypatch):
    proj = home / "proj"
    b = proj / "bin"
    fake_native_claude(b / "claude")
    os.chmod(proj, 0o775)
    os.chmod(b, 0o775)
    monkeypatch.setenv("PATH", f"{b}:/usr/bin:/bin")
    monkeypatch.chdir(proj)  # the agent writes its project
    assert install.claude_folder_lines() == []
    assert _mode(b) == 0o775 and _mode(proj) == 0o775


def test_setup_says_it_in_the_machine_part(tree, home, real_lookup, monkeypatch):
    from phiward import machine, setup_cmd
    b = _local_bin(home)
    monkeypatch.setenv("PATH", f"{b}:/usr/bin:/bin")
    monkeypatch.chdir(tree / "repo")
    said = []

    class Ask:
        def say(self, text):
            said.append(text)

        def header(self, name):  # setup's fixed step header
            pass

    row = machine.Row("Mode A", "yes", "", "")
    monkeypatch.setattr(machine, "mode_a", lambda *a, **k: row)
    monkeypatch.setattr(machine, "socat", lambda *a, **k: row)
    monkeypatch.setattr(machine, "gateway", lambda *a, **k: row)
    monkeypatch.setattr(machine, "launchers", lambda *a, **k: row)
    monkeypatch.setattr(machine, "mode_b", lambda *a, **k: row)
    monkeypatch.setattr(machine, "render", lambda rows: [])
    monkeypatch.setattr(setup_cmd, "_offer_one", lambda *a, **k: False)
    monkeypatch.setattr(setup_cmd, "_old_counts", lambda data: False)
    monkeypatch.setattr(setup_cmd, "_env_here", lambda: True)
    setup_cmd._machine(Ask(), str(home), {}, {})
    assert sum("writable by you alone" in s for s in said) == 1, said
    assert _mode(b) == 0o755


def test_a_dotdot_in_the_path_entry_changes_nothing(tree, home, real_lookup, monkeypatch):
    # `~/a/lnk/..` is where the link leads, not `~/a`: spelled with `..`, the folders it names
    # are not the ones the kernel finds, so nothing is changed (a review's repro)
    (home / "x" / "y").mkdir(parents=True)
    fake_native_claude(home / "x" / "bin" / "claude")
    (home / "a" / "bin").mkdir(parents=True)
    os.symlink(home / "x" / "y", home / "a" / "lnk")
    for d in (home / "a", home / "a" / "bin", home / "x", home / "x" / "bin"):
        os.chmod(d, 0o775)
    monkeypatch.setenv("PATH", f"{home}/a/lnk/../bin:/usr/bin:/bin")
    monkeypatch.chdir(tree / "repo")
    install.claude_folder_lines()
    for d in (home / "a", home / "a" / "bin", home / "x", home / "x" / "bin"):
        assert _mode(d) == 0o775, d


def test_a_refused_step_on_the_way_changes_nothing_above_it(tree, home, real_lookup,
                                                           monkeypatch):
    # the entry is a file, not a folder: no folder above it is changed either
    (home / ".local").mkdir()
    os.chmod(home / ".local", 0o775)
    (home / ".local" / "bin").write_text("not a folder\n")
    assert selfcheck.clear_down(str(home / ".local" / "bin")) == []
    assert _mode(home / ".local") == 0o775


def test_the_suite_gives_child_processes_no_real_claude_folder():
    # a child install or setup of a test inherits PATH: no folder of the real home with a
    # `claude` is on it (conftest), so the suite never changes the operator's own folders
    import pwd
    real = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir).rstrip("/") + "/"
    for e in os.environ.get("PATH", "").split(":"):
        assert not (os.path.realpath(e or ".").startswith(real)
                    and os.path.lexists(os.path.join(e, "claude"))), e
