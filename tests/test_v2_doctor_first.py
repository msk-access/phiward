"""`doctor` for a new user: before Claude Code is wired, one next step in place of a WARNING per
part (each part's line is behind `--verbose`); a config without a program list warns, and says
how to add one; the detail counts are behind `--verbose`. `setup --first-run` says the next step
too. Made-up trees only."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from helpers import protect

SRC = str(Path(__file__).resolve().parents[1] / "src")
INSTALL = "phiward install claude --user --write"


def _phiward(*args, cwd):
    e = dict(os.environ, PYTHONPATH=SRC)
    return subprocess.run([sys.executable, "-m", "phiward", *args], cwd=str(cwd),
                          capture_output=True, text=True, env=e, timeout=120,
                          stdin=subprocess.DEVNULL)


def test_unwired_doctor_gives_one_next_step(tree):
    protect(tree, [], best_effort=False)
    out = _phiward("doctor", cwd=tree / "repo").stdout
    assert out.count(INSTALL) == 1, out
    line = next(ln for ln in out.splitlines() if INSTALL in ln)
    assert "not wired" in line and "--verbose" in line, line
    assert "sandbox confines the shell" not in out and "hidden list in the sandbox" not in out


def test_verbose_shows_each_part(tree):
    protect(tree, [], best_effort=False)
    out = _phiward("doctor", "--verbose", cwd=tree / "repo").stdout
    assert "sandbox confines the shell" in out and "hidden list in the sandbox" in out, out
    assert "unresolved:" in out and "derived" in out


def test_the_detail_counts_are_behind_verbose(tree):
    protect(tree, [], best_effort=False)
    out = _phiward("doctor", cwd=tree / "repo").stdout
    line = next(ln for ln in out.splitlines() if ln.startswith("protected roots:"))
    assert "unresolved" not in line and "derived" not in line, line


def test_no_program_list_is_a_warning_with_the_way_to_add_one(tree):
    protect(tree, [], best_effort=False)
    out = _phiward("doctor", cwd=tree / "repo").stdout
    line = next(ln for ln in out.splitlines() if "programs gateway commands may run" in ln)
    assert line.startswith("WARNING:") and "phiward setup" in line, line


def test_first_run_says_the_next_step(tree):
    env = {k: v for k, v in os.environ.items()
           if k not in ("PHIWARD_CONFIG", "PHIWARD_SPOOL", "XDG_CONFIG_HOME")}
    env["HOME"] = str(tree / "home")
    r = subprocess.run([sys.executable, "-m", "phiward", "setup", "--first-run", "--root",
                        str(tree / "phi")], cwd=str(tree / "home"), capture_output=True,
                       text=True, env=dict(env, PYTHONPATH=SRC), stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    assert "phiward setup" in r.stdout and "choose 1" in r.stdout, r.stdout


def test_the_usage_names_verbose(tree):
    r = _phiward("doctor", "--help", cwd=tree / "repo")
    assert "--verbose" in r.stdout


def test_a_sandbox_cause_install_cannot_fix_is_shown_without_verbose(tree):
    # the project's own settings turn the sandbox off: they win over the user wiring, so
    # `install claude --user --write` alone would not confine the shell
    protect(tree, [], best_effort=False)
    proj = tree / "repo" / ".claude"
    proj.mkdir()
    (proj / "settings.json").write_text('{"sandbox": {"enabled": false}}')
    out = _phiward("doctor", cwd=tree / "repo").stdout
    assert "sandbox confines the shell: NO" in out and "sandbox.enabled" in out, out


def test_a_cause_install_cannot_fix_names_what_stays_after_install(tree):
    protect(tree, [], best_effort=False)
    proj = tree / "repo" / ".claude"
    proj.mkdir()
    (proj / "settings.json").write_text('{"sandbox": {"enabled": false}}')
    out = _phiward("doctor", cwd=tree / "repo").stdout
    line = next(ln for ln in out.splitlines() if "sandbox confines the shell: NO" in ln)
    # round 5: the step of what stays after install, naming its file
    assert "removes sandbox.enabled from .claude/settings.json" in line, line
    assert "phiward install claude --user --write" not in line, line


def test_the_hidden_list_count_follows_links_as_the_sandbox_does(tree, monkeypatch):
    # on macOS /tmp is a link to /private/tmp, and /var/run/docker.sock one to ~/.docker: install
    # writes the real path to denyRead, and doctor must count it as covered (found by the macOS
    # quickstart check: "hidden list in the sandbox: 0 of 3" right after install)
    import json
    from phiward import config, doctor, hidden
    protect(tree, [], best_effort=False)
    real = tree / "pub" / "krb5cc_fake"
    real.parent.mkdir(exist_ok=True)
    real.write_text("x")
    link = tree / "linkdir"
    os.symlink(tree / "pub", link)
    monkeypatch.setattr(hidden, "paths", lambda *a, **k: [str(link / "krb5cc_fake")])
    s = tree / "home" / ".claude" / "settings.json"
    s.parent.mkdir(parents=True, exist_ok=True)
    s.write_text(json.dumps({"sandbox": {"filesystem": {"denyRead": [str(real)]}}}))
    lines = doctor.mode_report(str(tree / "repo"), str(tree / "home"),
                               config.load(str(tree / "repo")))
    line = next(ln for ln in lines if "hidden list in the sandbox" in ln)
    assert "1 of 1" in line and "WARNING" not in line, line


@pytest.mark.parametrize("where, roots, want", [
    ("home", True, True), ("", True, True), ("repo", True, False), ("home", False, False)])
def test_doctor_in_the_home_folder_says_its_checks_are_for_a_session_started_there(
        tree, capsys, monkeypatch, where, roots, want):
    """In the home folder (or above it), where install and setup leave the operator, doctor
    says, before its checks, that they are for a session started there, and where to run it
    instead. (With no protected paths yet, setup stays its one next step.) In process, so the
    account's home folder is the made-up one (conftest)."""
    from phiward import doctor
    if roots:
        protect(tree, [], best_effort=False)
    else:
        Path(os.environ["PHIWARD_CONFIG"]).write_text("")
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.chdir(tree / where if where else tree)
    doctor.main([])
    out = capsys.readouterr().out
    note = ("NOTE: this is your home folder (or above it). The checks below are for a Claude "
            "Code session started here, which phiward cannot guard well. Start sessions in a "
            "project folder, and run `phiward doctor` there.")
    assert (note in out) is want, out
    if want:
        assert out.index(note) < out.index("sanitizer:"), out


def _files(d):
    return {str(f): (f.read_bytes(), f.stat().st_mtime_ns) for f in sorted(d.rglob("*"))
            if f.is_file()}


GOT_LINE = ("NOTE: your start file {f} puts ~/claude-env/sandbox-bin first on PATH, but this "
            "shell does not have it yet; the checks below read this shell's PATH. ")
LOGIN_STEP = "Open a new shell (`exec $SHELL -l`) and run `phiward doctor` again."
BASHRC_STEP = "Open a shell that reads it (`exec bash -i`) and run `phiward doctor` again."


@pytest.mark.parametrize("shell, profile, state, on_path, step", [
    ("bash", "[ -f ~/.bashrc ] && . ~/.bashrc", "ours", False, BASHRC_STEP),
    ("bash", "# FAKE: reads nothing else", "ours", False, BASHRC_STEP + " {login}"),
    ("bash", None, "ours", False, BASHRC_STEP),  # no login file: login_note cannot tell
    ("bash", None, "ours", True, None),
    ("bash", None, "foreign", False, None),
    ("zsh", None, "ours", False, LOGIN_STEP),
])
def test_doctor_says_a_new_shell_gets_the_sandbox_bin_setup_put_on_path(
        tree, home, capsys, monkeypatch, shell, profile, state, on_path, step):
    """setup judges Mode A and socat with the PATH a new shell has (its start file puts
    ~/claude-env/sandbox-bin first); doctor reads this shell's. When this shell lacks that
    folder, doctor names a shell that reads the start file: a login shell reads .zshrc, but
    reads .bashrc only through bash's login file, so for .bashrc it is `bash -i`, and setup's
    own note names a login file that does not read .bashrc. doctor changes no file."""
    from phiward import claude_env, doctor
    protect(tree, [], best_effort=False)
    monkeypatch.setattr(claude_env, "account_home", lambda: str(home))
    monkeypatch.setattr(claude_env, "state", lambda h: state)
    monkeypatch.setenv("SHELL", f"/bin/{shell}")
    monkeypatch.delenv("ZDOTDIR", raising=False)
    rc = home / (".bashrc" if shell == "bash" else ".zshrc")
    rc.write_text(f"# FAKE\n{claude_env.MARK}\n{claude_env.path_line(f'/bin/{shell}')}\n")
    rc.chmod(0o644)
    if profile is not None:
        (home / ".bash_profile").write_text(profile + "\n")
    sbin = claude_env.sandbox_bin(str(home))
    monkeypatch.setenv("PATH", (sbin + os.pathsep if on_path else "") + os.environ["PATH"])
    monkeypatch.chdir(tree / "repo")
    before = _files(home)
    doctor.main([])
    out = capsys.readouterr().out
    assert _files(home) == before
    if step is None:
        assert "puts ~/claude-env/sandbox-bin first on PATH" not in out, out
        return
    login = (f"Note: {home / '.bash_profile'} does not read ~/.bashrc, so a login shell (ssh) "
             f"does not get this PATH. Add the two lines from {rc} there too, or have it read "
             "~/.bashrc.")
    assert GOT_LINE.format(f=rc) + step.format(login=login) in out, out
    assert ("does not read ~/.bashrc" in out) is ("{login}" in step), out
