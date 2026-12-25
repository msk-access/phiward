"""What this machine can do (PR 5): the probe and where its answer is said.

The probe answers one question: can the bwrap Claude Code's sandbox runs hide a socket, as the
sandbox's lists need? It runs only a bwrap that passed the judgement (PR 3), with a minimal
environment and one deadline, on a socket phiward makes for it in a private folder (PR 7): it
binds over that socket inside bwrap's own mount namespace. Its answer picks a message (setup's
first screen, doctor's Mode A row, the session note's line) and install's refusal; no guard and
no sandbox list reads it.

Made-up trees, stub runners and a socket in a fresh /tmp folder only. The Linux tests patch
`sys.platform`, so they run on a Mac too; one test runs the real system bwrap where there is
one.
"""

import ast
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from phiward import claude_settings, config, doctor, hidden, machine, session_note, setup_cmd
from phiward.core import DOCTOR_STEP

SRC = Path(__file__).resolve().parents[1] / "src" / "phiward"
REAL_SYSTEM = claude_settings.SYSTEM_PREFIXES
MARKER_STUB = "#!/bin/sh\n: > \"$(dirname \"$0\")/../../FAKE-ran-marker\"\nexit 0\n"
STUB = "#!/bin/sh\nexit 0\n"


def _prog(folder, name="bwrap", body=STUB):
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    p.write_text(body)
    p.chmod(0o755)
    return p


def _done(code, err=""):
    return subprocess.CompletedProcess([], code, "", err)


def runner(*steps, err="bwrap: Can't create file at /x: No such device or address"):
    """A stand-in for subprocess.run: each call takes the next step (an exit code, a callable,
    or an exception to raise), and records what it was given."""
    calls = []

    def run(cmd, **k):
        calls.append((list(cmd), k))
        step = steps[len(calls) - 1]
        if isinstance(step, BaseException):
            raise step
        if callable(step):
            return step(cmd)
        return _done(step, "" if step == 0 else err)
    run.calls = calls
    return run


def never(cmd, **k):
    raise AssertionError(f"ran {cmd}")


@pytest.fixture
def sysctl(tmp_path):
    p = tmp_path / "max_net_namespaces"
    p.write_text("15000\n")
    return str(p)


@pytest.fixture
def sock():
    """A made-up socket in a fresh, short /tmp folder (sun_path is short)."""
    d = tempfile.mkdtemp(prefix="pw5-", dir="/tmp")
    p = os.path.join(d, "s")
    s = socket.socket(socket.AF_UNIX)
    s.bind(p)
    yield p
    s.close()
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def lin(tree, monkeypatch, short_probe):
    """Linux, made-up system folders, a safe made-up prefix `home/claude-env` with bwrap and
    socat first on PATH, and the session's project `repo` (as test_v2_sandbox_bwrap_judgement)."""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(hidden, "_platform", lambda: ("linux", "x86_64"))  # an x86_64 node
    (tree / "tmp").mkdir()
    monkeypatch.setattr(claude_settings, "_temp_roots", lambda: [str(tree / "tmp")])
    monkeypatch.setattr(claude_settings, "SYSTEM_PREFIXES",
                        tuple(str(tree) + s for s in REAL_SYSTEM), raising=False)
    monkeypatch.setattr(claude_settings, "_launch_env", dict)
    env = tree / "home" / "claude-env"
    _prog(env / "bin", "bwrap")
    _prog(env / "bin", "socat")
    (env / "lib").mkdir()
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tree / "repo"))
    monkeypatch.setenv("PATH", str(env / "bin"))
    return env


def _list(tree, *paths, key="denyRead"):
    """The user's Claude Code settings hide `paths`."""
    d = tree / "home" / ".claude"
    d.mkdir(parents=True, exist_ok=True)
    (d / "settings.json").write_text(json.dumps({"sandbox": {"filesystem": {key: list(paths)}}}))


def _mode_a(tree, run, sysctl):
    return machine.mode_a(str(tree / "repo"), str(tree / "home"), run=run, sysctl=sysctl)


# --- the probe --------------------------------------------------------------------------------

def test_the_probe_says_yes_only_when_the_control_and_both_forms_work(tree, sock, sysctl):
    bw = _prog(tree / "bin", "bwrap")
    run = runner(0, 0, 0)
    answer, reason, step = machine.socket_probe(str(bw), sock, run=run, sysctl=sysctl)
    assert answer == "yes", (reason, step)
    assert len(run.calls) == 3
    control, deny_read, deny_write = (c for c, _ in run.calls)
    assert "--unshare-net" in control
    assert ["--ro-bind", "/dev/null", sock] == deny_read[4:7]
    assert ["--ro-bind", sock, sock] == deny_write[4:7]
    for cmd, k in run.calls:
        # by its real path, with a minimal environment: no LD_* from the session reaches it
        assert cmd[0] == os.path.realpath(str(bw))
        assert k["env"] == machine.ENV


def test_a_failed_control_run_is_unknown_with_the_admins_step(tree, sock, sysctl):
    bw = _prog(tree / "bin", "bwrap")
    run = runner(1, err="bwrap: No permissions to creating new namespace")
    answer, reason, step = machine.socket_probe(str(bw), sock, run=run, sysctl=sysctl)
    assert answer == "unknown"
    assert "namespace" in reason
    assert step == machine.NETNS_STEP and "run --remote" in step
    assert len(run.calls) == 1  # nothing more is tried


def test_a_form_that_fails_after_a_good_control_is_no_with_a_step_true_today(tree, sock, sysctl,
                                                                            monkeypatch):
    monkeypatch.setattr(hidden, "_platform", lambda: ("linux", "x86_64"))
    bw = _prog(tree / "bin", "bwrap")
    answer, reason, step = machine.socket_probe(str(bw), sock, run=runner(0, 1), sysctl=sysctl)
    assert answer == "no"
    assert "No such device or address" in reason
    assert step == machine.NO_STEP


@pytest.mark.parametrize("trouble", [subprocess.TimeoutExpired("bwrap", 1), OSError("FAKE")],
                         ids=["timeout", "oserror"])
def test_a_run_that_cannot_finish_is_unknown_never_no(tree, sock, sysctl, trouble):
    bw = _prog(tree / "bin", "bwrap")
    answer, reason, step = machine.socket_probe(str(bw), sock, run=runner(0, trouble),
                                                sysctl=sysctl)
    assert answer == "unknown"
    assert step == DOCTOR_STEP


def test_a_socket_that_is_gone_after_the_run_is_unknown(tree, sock, sysctl):
    bw = _prog(tree / "bin", "bwrap")

    def gone(cmd):
        os.unlink(sock)
        return _done(0)
    answer, _reason, step = machine.socket_probe(str(bw), sock, run=runner(0, 0, gone),
                                                 sysctl=sysctl)
    assert answer == "unknown" and step == DOCTOR_STEP


def test_the_runs_share_one_deadline(tree, sock, sysctl, monkeypatch):
    bw = _prog(tree / "bin", "bwrap")
    clock = iter([0.0, 0.5, 1.2, 2.5, 2.6, 2.7])
    monkeypatch.setattr(machine, "_clock", lambda: next(clock))
    run = runner(0, 0, 0)
    answer, _reason, step = machine.socket_probe(str(bw), sock, run=run, deadline=2.0,
                                                 sysctl=sysctl)
    assert [round(k["timeout"], 1) for _, k in run.calls] == [1.5, 0.8]
    assert answer == "unknown" and step == DOCTOR_STEP  # the third run had no time left


# --- Mode A: only a judged bwrap is ever run ----------------------------------------------------

def test_a_bwrap_the_agent_could_plant_is_never_run(tree, lin, sysctl, monkeypatch):
    # first on PATH: a project's .venv/bin, which the agent can write (PR 3 refuses it)
    venv = tree / "repo" / ".venv" / "bin"
    _prog(venv, "bwrap", MARKER_STUB)
    monkeypatch.setenv("PATH", f"{venv}:{lin / 'bin'}")
    row = _mode_a(tree, None, sysctl)  # the real runner: a run would leave the marker
    assert row.answer == "unknown"
    refusal = claude_settings.sandbox_programs_reason(str(tree / "repo"), str(tree / "home"))
    assert refusal is not None and row.step == refusal.step
    assert not (tree / "repo" / "FAKE-ran-marker").exists()


def test_a_bwrap_whose_prefix_a_group_may_write_is_not_run(tree, lin, sysctl):
    lin.chmod(0o775)
    row = _mode_a(tree, never, sysctl)
    assert row.answer == "unknown"
    assert "chmod -R go-w" in row.step


def test_with_no_socket_in_the_lists_the_probe_uses_its_own(tree, lin, sysctl):
    run = runner(0, 0, 0)
    row = _mode_a(tree, run, sysctl)
    assert row.answer == "yes"
    assert len(run.calls) == 3 and "--unshare-net" in run.calls[0][0]


def test_no_bwrap_is_run_for_its_version(tree, lin, sysctl):
    run = runner(0, 0, 0)
    assert _mode_a(tree, run, sysctl).answer == "yes"
    assert not any("--version" in cmd for cmd, _k in run.calls), run.calls


def test_a_control_run_that_cannot_finish_is_unknown_with_the_doctor_step(tree, sock, sysctl):
    bw = _prog(tree / "bin", "bwrap")
    answer, _reason, step = machine.socket_probe(str(bw), sock, run=runner(OSError("FAKE")),
                                                 sysctl=sysctl)
    assert answer == "unknown" and step == DOCTOR_STEP  # not the admins' namespaces step


def test_what_cannot_be_looked_at_is_unknown_not_a_crash(tree, lin, sysctl, monkeypatch):
    def bad(*a, **k):
        raise ValueError("embedded null byte")
    monkeypatch.setattr(claude_settings, "sandbox_programs_reason", bad)
    row = _mode_a(tree, never, sysctl)
    assert row.answer == "unknown" and row.step == DOCTOR_STEP


def test_no_bwrap_on_the_path_is_no_with_the_install_step(tree, lin, sysctl, monkeypatch):
    empty = tree / "home" / "nothing-here"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    row = _mode_a(tree, never, sysctl)
    assert row.answer == "no"
    assert "conda" in row.step  # sandbox_needs' own words: no admin needed
    assert row.step.startswith("the operator")  # the note never tells the agent to install
    _list(tree, "/FAKE/x")
    assert machine.note_line(str(tree / "repo"), str(tree / "home"), run=never) == ""


def test_the_probe_uses_its_own_socket_not_a_listed_one(tree, lin, sysctl, sock):
    _list(tree, sock, "/FAKE/not-a-socket")
    run = runner(0, 1)
    row = _mode_a(tree, run, sysctl)
    assert row.answer == "no" and row.step == machine.NO_STEP
    assert sock not in run.calls[1][0]


# --- which bubblewrap runs: Claude Code 2.1.346 and newer start the system's, whatever PATH says
# (measured on RHEL 8 with 2.1.345, 2.1.346, 2.1.352 and 2.1.358, December 2026)

@pytest.fixture
def system(tree, lin, monkeypatch):
    """A system bubblewrap that is not the first on PATH."""
    p = _prog(tree / "usr" / "bin", "bwrap")
    monkeypatch.setattr(machine, "system_bwrap", lambda: str(p))
    return str(p)


def _version(monkeypatch, v):
    monkeypatch.setattr(claude_settings, "claude_version", lambda **k: v)


@pytest.mark.parametrize("version, runs_system", [
    ((2, 1, 345), False), ((2, 1, 346), True), ((2, 1, 358), True)])
def test_the_probe_runs_the_bubblewrap_that_claude_code_runs(tree, lin, system, sysctl,
                                                             monkeypatch, version, runs_system):
    _version(monkeypatch, version)
    run = runner(0, 1)
    row = _mode_a(tree, run, sysctl)
    want = system if runs_system else str(lin / "bin" / "bwrap")
    assert {c[0][0] for c in run.calls} == {os.path.realpath(want)}
    assert row.answer == "no"
    assert (system in row.text) == runs_system, row
    # ~/claude-env would not run there: the step names the ways that work
    assert ("make ~/claude-env" in row.step) != runs_system, row
    assert ("dnf update bubblewrap" in row.step) == runs_system, row
    assert machine.is_no_step(row.step)


def test_a_claude_env_that_works_today_stays_yes_and_says_what_an_update_changes(
        tree, lin, system, sysctl, monkeypatch):
    _version(monkeypatch, (2, 1, 345))
    row = _mode_a(tree, runner(0, 0, 0), sysctl)
    assert row.answer == "yes" and "2.1.346" in row.step and system in row.step, row


@pytest.mark.parametrize("path_hides, system_hides, answer", [
    (True, False, "unknown"), (False, True, "unknown"), (False, False, "no"), (True, True, "yes")])
def test_with_no_version_only_two_equal_answers_count(tree, lin, system, sysctl, monkeypatch,
                                                      path_hides, system_hides, answer):
    # a `claude` in a folder others may write is not asked its version: a ~/claude-env that may
    # work is not called unable (install would refuse), nor is it called fine
    _version(monkeypatch, None)
    ok = {os.path.realpath(lin / "bin" / "bwrap"): path_hides,
          os.path.realpath(system): system_hides}

    def run(cmd, **k):
        return _done(0 if "/dev/null" not in cmd or ok[cmd[0]] else 1, "FAKE-err")
    row = _mode_a(tree, run, sysctl)
    assert row.answer == answer, row
    if answer == "unknown":
        assert "claude --version" in row.step, row
    if answer == "no":
        assert row.step == machine.NO_STEP_ARM, row


def test_a_no_of_the_only_bubblewrap_never_offers_the_env_to_a_new_claude(tree, lin, sysctl,
                                                                          monkeypatch):
    # the usual new user: the system's old bubblewrap is also the first on PATH
    monkeypatch.setattr(machine, "system_bwrap", lambda: str(lin / "bin" / "bwrap"))
    for version, step in (((2, 1, 345), machine.NO_STEP), ((2, 1, 346), machine.NO_STEP_ARM),
                          (None, machine.NO_STEP_ARM)):
        _version(monkeypatch, version)
        assert _mode_a(tree, runner(0, 1), sysctl).step == step, version


def test_the_systems_bubblewrap_first_on_path_asks_no_version_for_a_yes(tree, lin, sysctl,
                                                                         monkeypatch):
    monkeypatch.setattr(machine, "system_bwrap", lambda: str(lin / "bin" / "bwrap"))

    def ask(**k):
        raise AssertionError("asked the version")
    monkeypatch.setattr(claude_settings, "claude_version", ask)
    assert _mode_a(tree, runner(0, 0, 0), sysctl).answer == "yes"


def test_a_bubblewrap_the_managed_settings_name_is_unknown(tree, lin, sysctl, monkeypatch):
    real = claude_settings.levels
    monkeypatch.setattr(claude_settings, "levels", lambda *a, **k: [
        ("managed", "/FAKE/managed.json", {"sandbox": {"bwrapPath": "/FAKE/bwrap"}})]
        + list(real(*a, **k)))
    row = _mode_a(tree, never, sysctl)
    assert row.answer == "unknown" and "sandbox.bwrapPath" in row.text, row


@pytest.mark.parametrize("arch, step", [("x86_64", "SOCAT_STEP"), ("aarch64", "SOCAT_SELF_STEP")])
def test_a_missing_socat_has_its_own_step_where_the_systems_bubblewrap_runs(
        tree, lin, system, monkeypatch, arch, step):
    monkeypatch.setattr(hidden, "_platform", lambda: ("linux", arch))  # setup's env: x86_64 only
    (lin / "bin" / "socat").unlink()
    row = machine.socat(str(tree / "repo"), str(tree / "home"), "no")
    assert row.answer == "no" and row.step == getattr(machine, step), row


def test_listed_sockets_are_the_settings_entries_that_are_sockets_here(tree, lin, sock):
    plain = tree / "home" / "FAKE-file"
    plain.write_text("x")
    _list(tree, sock, str(plain), "/FAKE/missing", key="denyWrite")
    got = machine.listed_sockets(str(tree / "repo"), str(tree / "home"))
    assert [os.path.realpath(p) for p in got] == [os.path.realpath(sock)]


# --- the answer only picks a message ----------------------------------------------------------

def _imports(f):
    out = set()
    for node in ast.walk(ast.parse(f.read_text())):
        if isinstance(node, ast.Import):
            out |= {a.name.split(".")[-1] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            out |= {a.name for a in node.names} | {(node.module or "").split(".")[-1]}
    return out


def test_no_decision_reads_the_probe(tree):
    """Only doctor, setup, install's check and the session note import `machine` (each inside
    a function), and setup's claude_env, which only setup imports (test_v2_setup_offers checks
    it); the hook's decisions never load it: its answer can change a message, skip one of
    setup's questions (PR 6c, never looser than Enter), or stop install's write (PR 7), never a
    decision or a sandbox list (test_v2_remove_old_bwrap checks the wiring)."""
    mods = {f.stem: _imports(f) for f in SRC.rglob("*.py") if "__pycache__" not in f.parts}
    assert {m for m, i in mods.items() if "machine" in i} == {"doctor", "setup_cmd", "install",
                                                              "session_note", "claude_env"}
    out = tree / "loaded.txt"
    code = ("import atexit, runpy, sys\n"
            f"atexit.register(lambda: open({str(out)!r}, 'w').write("
            "str('phiward.machine' in sys.modules)))\n"
            "sys.argv = ['phiward', 'hook', 'claude']\n"
            "runpy.run_module('phiward', run_name='__main__', alter_sys=True)\n")
    for tool, inp in (("Bash", {"command": "ls -la src"}),
                      ("Read", {"file_path": str(tree / "repo" / "a.py")})):
        payload = json.dumps({"hook_event_name": "PreToolUse", "cwd": str(tree / "repo"),
                              "permission_mode": "default", "tool_name": tool,
                              "tool_input": inp})
        subprocess.run([sys.executable, "-c", code], cwd=str(tree / "repo"), input=payload,
                       text=True, capture_output=True, timeout=120,
                       env=dict(os.environ, PYTHONPATH=str(SRC.parent)))
        assert out.read_text() == "False", tool


# --- where the answer is said ------------------------------------------------------------------

def test_the_note_says_nothing_and_runs_nothing_without_a_listed_socket(tree, lin, sysctl):
    assert machine.note_line(str(tree / "repo"), str(tree / "home"), run=never,
                             sysctl=sysctl) == ""


def test_the_note_says_nothing_inside_launch(tree, lin, sysctl, sock, monkeypatch):
    from phiward import wholetool
    _list(tree, sock)
    monkeypatch.setattr(wholetool, "already_confined", lambda env: True)
    assert machine.note_line(str(tree / "repo"), str(tree / "home"), run=never,
                             sysctl=sysctl) == ""


def test_the_note_names_the_step_when_bash_would_fail(tree, lin, sysctl, sock, monkeypatch):
    from phiward import wholetool
    _list(tree, sock)
    monkeypatch.setattr(wholetool, "already_confined", lambda env: False)
    line = machine.note_line(str(tree / "repo"), str(tree / "home"), run=runner(0, 1),
                             sysctl=sysctl)
    assert machine.NO_STEP in line
    line = machine.note_line(str(tree / "repo"), str(tree / "home"),
                             run=runner(0, OSError("FAKE")), sysctl=sysctl)
    assert DOCTOR_STEP in line


def _note_out(tree, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cwd": str(tree / "repo")})))
    assert session_note.main([]) == 0
    out = capsys.readouterr().out
    return json.loads(out) if out else None


def test_the_notes_line_comes_before_its_early_return(tree, monkeypatch, capsys):
    # no protected paths yet: today the note prints nothing; the line still reaches both
    monkeypatch.setattr(machine, "note_line", lambda project, home, **k: "FAKE-LINE")
    monkeypatch.setattr(config, "load", lambda project: config.Config())
    out = _note_out(tree, monkeypatch, capsys)
    assert out["systemMessage"] == "FAKE-LINE"
    assert "FAKE-LINE" in out["hookSpecificOutput"]["additionalContext"]
    monkeypatch.setattr(machine, "note_line", lambda project, home, **k: "")
    assert _note_out(tree, monkeypatch, capsys) is None


def test_the_notes_line_joins_the_no_phi_message(tree, monkeypatch, capsys):
    monkeypatch.setattr(machine, "note_line", lambda project, home, **k: "FAKE-LINE")
    monkeypatch.setattr(claude_settings, "named_project_holds", lambda project: True)
    monkeypatch.setattr(claude_settings, "no_phi_relaxed", lambda *a, **k: ("FAKE-ENTRY", None))
    monkeypatch.setattr(session_note, "_scan_found", lambda cfg, project: 0)
    out = _note_out(tree, monkeypatch, capsys)
    assert "FAKE-LINE" in out["systemMessage"]
    assert session_note.NO_PHI_RELAXED in out["systemMessage"]


@pytest.mark.parametrize("answer", ["yes", "no", "unknown"])
def test_doctor_says_mode_a_once_and_the_old_bubblewrap_line(tree, lin, monkeypatch, answer):
    monkeypatch.setattr(hidden, "_platform", lambda: ("linux", "x86_64"))
    p = tree / "home" / "phiward.toml"
    p.write_text(p.read_text().replace("[shell]\n", "[shell]\nold_bubblewrap = true\n", 1))
    monkeypatch.setattr(machine, "mode_a", lambda project, home, **k: machine.Row(
        "Mode A, the shell sandbox", answer, "FAKE-TEXT", "FAKE-STEP"))
    project = str(tree / "repo")
    lines = doctor.mode_report(project, str(tree / "home"), config.load(project))
    rows = [ln for ln in lines if "Mode A, the shell sandbox" in ln]
    assert len(rows) == 1 and "FAKE-TEXT" in rows[0]
    assert sum("WARNING" in ln and "old_bubblewrap" in ln for ln in lines) == 1


def test_doctor_leaves_a_missing_bwrap_to_its_sandbox_check(tree, lin, monkeypatch):
    monkeypatch.setattr(machine, "mode_a", lambda project, home, **k: machine.Row(
        "Mode A, the shell sandbox", "no", machine.NO_BWRAP, machine.NEEDS_STEP))
    project = str(tree / "repo")
    lines = doctor.mode_report(project, str(tree / "home"), config.load(project))
    assert not any("Mode A, the shell sandbox" in ln for ln in lines)


def test_setup_shows_what_works_here_before_any_question(tree, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    asked = []

    def mode_a(project, home, **k):
        asked.append(project)
        return machine.Row("Mode A, the shell sandbox", "no", "FAKE-NO", machine.NO_STEP)
    monkeypatch.setattr(machine, "mode_a", mode_a)
    monkeypatch.setattr(machine, "socat", lambda p, h, a: None)  # PR 6d: not this test's row
    monkeypatch.setattr(machine, "gateway", lambda **k: machine.Row(
        "The gateway (run, copy)", "yes", "", ""))
    out = io.StringIO()
    ask = setup_cmd.Ask(io.StringIO(""), out)  # no answers: the first question ends it
    with pytest.raises(EOFError):
        setup_cmd.dialogue(ask, str(tree / "home" / "FAKE-config.toml"), str(tree / "home"),
                           {})
    text = out.getvalue()
    first_question = min(text.index(h) for h in ("[y/N]", "[Y/n]", "How will you use phiward?")
                         if h in text)  # with Mode A no, the fix offer comes first (PR 6a)
    screen = text.index("What works on this machine")
    assert screen < first_question
    assert "FAKE-NO" in text[screen:first_question]
    # a step that sends the operator to `phiward setup` is left out: setup is running
    assert "Next: the operator runs `phiward setup`" not in text[screen:first_question]
    # setup has no project: the folder it runs in (often the home folder) is not the agent's
    assert asked == [""]


# --- the real bubblewrap ------------------------------------------------------------------------

@pytest.mark.skipif(not (sys.platform.startswith("linux") and os.path.exists("/usr/bin/bwrap")),
                    reason="the system bubblewrap: Linux only")
def test_the_real_bubblewrap_is_not_called_unable(sock):
    answer, reason, step = machine.socket_probe("/usr/bin/bwrap", sock)
    # unknown is a right answer where AppArmor or a sysctl stops the control run
    assert answer in ("yes", "unknown"), (reason, step)
    assert os.path.exists(sock)


def test_the_note_judges_the_project_the_hook_judges(tree, lin, sock, monkeypatch, capsys):
    """After a `cd` into a subfolder, a SessionStart (resume, clear, compact) has `cwd` there; the
    hook judges CLAUDE_PROJECT_DIR, so the note does too: the project's .venv/bin stays the
    agent's, and its bwrap is never run (review of 776d9b2, item 1)."""
    from phiward import wholetool
    venv = tree / "repo" / ".venv" / "bin"
    _prog(venv, "bwrap", MARKER_STUB)
    (tree / "repo" / "sub").mkdir()
    monkeypatch.setenv("PATH", f"{venv}:{lin / 'bin'}")
    monkeypatch.setenv("HOME", str(tree / "home"))
    _list(tree, sock)
    monkeypatch.setattr(wholetool, "already_confined", lambda env: False)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cwd": str(tree / "repo" / "sub")})))
    assert session_note.main([]) == 0
    capsys.readouterr()
    assert not (tree / "repo" / "FAKE-ran-marker").exists()
