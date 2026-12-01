"""The sockets stay in Claude Code's sandbox lists on every node; the machine decides messages
and install's check only (PR 7).

Before, on a node whose bubblewrap printed a version below 0.5, the Docker and Kerberos KCM
sockets left the sandbox's lists, and rested on Claude Code's seccomp filter alone, a filter that
can fail open. Now:
- every list holds every IPC socket; only `[shell] old_bubblewrap` (the user config, Linux x86_64
  and aarch64 only) takes them out. No `bwrap --version` is run anywhere;
- the probe asks the judged bubblewrap to hide a socket phiward makes itself, in a private folder;
- `install claude --write` refuses on Linux when the probe says no and old_bubblewrap is not on,
  with setup's step;
- a group may not write the bubblewrap the sandbox runs, unless `[shell] group_writable_ok` lists
  that folder and group (the user config); setup offers the env, the chmod, or that entry;
- the session note says, from the settings alone, that settings without the sockets need
  `phiward setup`.

Made-up trees, stub programs and made-up sockets only. The Linux tests patch `sys.platform` and
`hidden._platform`, so they run on a Mac too.
"""

import grp
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile

import pytest

from phiward import (claude_settings, config, doctor, hidden, install, machine, service,
                     session_note, setup_cmd)
from phiward.adapters import decide
from phiward.core import SHELL, Action
from helpers import Tty

REAL_SYSTEM = claude_settings.SYSTEM_PREFIXES
# a bwrap that answers `--version` as RHEL 8's does, and leaves a marker when asked it
OLD_BWRAP = ("#!/bin/sh\n"
             "case \"$1\" in --version) : > \"$(dirname \"$0\")/../FAKE-version-asked\"; "
             "echo 'bubblewrap 0.4.0'; exit 0;; esac\n"
             "case \"$*\" in *--unshare-net*) exit 0;; esac\n"
             "echo \"bwrap: Can't create file at /FAKE: No such device or address\" >&2\n"
             "exit 1\n")
GOOD_BWRAP = "#!/bin/sh\nexit 0\n"


def _prog(folder, name, body):
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    p.write_text(body)
    p.chmod(0o755)
    return p


@pytest.fixture
def fake_socket(monkeypatch):
    """A made-up socket (a real one, in a fresh short /tmp folder) as the IPC socket list."""
    d = os.path.realpath(tempfile.mkdtemp(prefix="pw7-", dir="/tmp"))  # macOS: /private/tmp
    p = os.path.join(d, "FAKE-kcm-socket")
    s = socket.socket(socket.AF_UNIX)
    s.bind(p)
    # the only socket of the list: this machine's own (a Docker socket on a laptop) stay out
    monkeypatch.setattr(hidden, "IPC_PATHS", tuple(x for x in hidden.IPC_PATHS
                                                   if x not in hidden.IPC_SOCKETS) + (p,))
    monkeypatch.setattr(hidden, "IPC_SOCKETS", (p,))
    yield p
    s.close()
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def node(tree, monkeypatch, fake_socket):
    """Linux x86_64 by `hidden._platform` (the sandbox's socket filter is there), and an old
    bubblewrap first on a PATH that the broker's filter accepts (so a `--version` lookup would
    find it: else a test would pass for the wrong reason)."""
    monkeypatch.setattr(hidden, "_platform", lambda: ("linux", "x86_64"))
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    env = tree / "home" / "claude-env"
    _prog(env / "bin", "bwrap", OLD_BWRAP)
    _prog(env / "bin", "socat", GOOD_BWRAP)
    (env / "lib").mkdir()
    monkeypatch.setenv("PATH", f"{env / 'bin'}:/usr/bin:/bin")
    monkeypatch.chdir(tree / "home")
    assert str(env / "bin") in service._safe_path_entries(os.environ["PATH"])
    return env


@pytest.fixture
def lin(tree, node, monkeypatch):
    """`node`, with `sys.platform` Linux and made-up system and temp folders, as
    test_v2_machine_probe's `lin`: the judgement of the bwrap passes."""
    monkeypatch.setattr(sys, "platform", "linux")
    (tree / "tmp").mkdir()
    monkeypatch.setattr(claude_settings, "_temp_roots", lambda: [str(tree / "tmp")])
    monkeypatch.setattr(claude_settings, "SYSTEM_PREFIXES",
                        tuple(str(tree) + s for s in REAL_SYSTEM), raising=False)
    monkeypatch.setattr(claude_settings, "_launch_env", dict)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tree / "repo"))
    return node


def _user_config(tree, text):
    """Add `text` to the tree's user config; a `[shell]` key goes into its `[shell]` table."""
    p = tree / "home" / "phiward.toml"
    old = p.read_text()
    if text.startswith("[shell]\n"):
        p.write_text(old.replace("[shell]\n", text, 1))
    else:
        p.write_text(old + text)


def _entries(w):
    fs = w["sandbox"]["filesystem"]
    return fs["denyRead"] + fs["denyWrite"]


def _settings(tree):
    return tree / "home" / ".claude" / "settings.json"


# --- 1. the lists hold every IPC socket -------------------------------------------------------

def test_every_list_holds_the_sockets_on_a_node_with_an_old_bubblewrap(tree, node, fake_socket):
    cfg = config.load(str(tree / "repo"))
    w = install.wiring(cfg)
    entries = _entries(w)
    assert fake_socket in entries, entries
    assert fake_socket in w["sandbox"]["filesystem"]["denyRead"]
    assert fake_socket in w["sandbox"]["filesystem"]["denyWrite"]
    rules = w["permissions"]["deny"]
    assert f"Read(/{fake_socket})" in rules and f"Edit(/{fake_socket})" in rules, rules
    local = json.dumps(install.local_wiring(cfg, str(tree / "repo")))
    assert fake_socket in local


def test_the_hook_expects_the_sockets_in_the_lists(tree, node, fake_socket, monkeypatch):
    seen = {}

    def reason(*a, **k):
        seen["hidden"] = list(k.get("hidden") or [])
        return None
    monkeypatch.setattr(claude_settings, "named_project_holds", lambda cwd: True)
    monkeypatch.setattr(claude_settings, "shell_reason", reason)
    decide(Action(SHELL, str(tree / "repo"), command="ls", tool="Bash"), claude_sandbox=True)
    assert fake_socket in seen["hidden"], seen


# --- 2. no `bwrap --version` --------------------------------------------------------------------

def test_no_bwrap_is_asked_its_version(tree, node, monkeypatch):
    marker = node / "FAKE-version-asked"
    cfg = config.load(str(tree / "repo"))
    install.wiring(cfg)
    install.local_wiring(cfg, str(tree / "repo"))
    monkeypatch.setattr(machine, "mode_a", lambda project, home, **k: None)
    doctor.mode_report(str(tree / "repo"), str(tree / "home"), cfg)
    doctor.sandbox_needs("linux")
    claude_settings.no_phi_relaxed(cfg, str(tree / "repo"), str(tree / "home"))
    assert not marker.exists()


# --- 3. [shell] old_bubblewrap ----------------------------------------------------------------

def test_old_bubblewrap_in_a_repo_config_is_ignored_and_listed(tree):
    (tree / "repo" / ".phiward.toml").write_text("[shell]\nold_bubblewrap = true\n")
    cfg = config.load(str(tree / "repo"))
    assert not cfg.problem, cfg.problem
    assert "shell.old_bubblewrap" in cfg.ignored
    assert not hidden.old_bubblewrap(cfg)


def test_old_bubblewrap_is_ignored_where_the_sandbox_has_no_socket_filter(tree, node, fake_socket,
                                                                          monkeypatch):
    _user_config(tree, "[shell]\nold_bubblewrap = true\n")
    cfg = config.load(str(tree / "repo"))
    assert not cfg.problem and cfg.shell_old_bubblewrap
    for plat in (("darwin", "arm64"), ("linux", "ppc64le")):
        monkeypatch.setattr(hidden, "_platform", lambda plat=plat: plat)
        assert not hidden.old_bubblewrap(cfg)
        assert fake_socket in _entries(install.wiring(cfg))


def test_old_bubblewrap_on_linux_takes_the_sockets_out_and_is_said(tree, lin, fake_socket,
                                                                    monkeypatch, capsys):
    _user_config(tree, "[shell]\nold_bubblewrap = true\n")
    cfg = config.load(str(tree / "repo"))
    assert hidden.old_bubblewrap(cfg)
    w = install.wiring(cfg)
    text = json.dumps(w)
    assert fake_socket not in text, text
    assert fake_socket not in json.dumps(install.local_wiring(cfg, str(tree / "repo")))
    # the folders of the IPC list stay
    assert any(e.endswith("/run/munge") for e in _entries(w))
    # the hook still refuses a file tool on the socket
    from phiward.core import DENY, FILE_READ
    d = decide(Action(FILE_READ, str(tree / "repo"), paths=[fake_socket], tool="Read"))
    assert d.verdict == DENY
    # said at every session start, and by doctor
    monkeypatch.setattr(machine, "note_line", lambda project, home, **k: "")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cwd": str(tree / "repo")})))
    assert session_note.main([]) == 0
    out = json.loads(capsys.readouterr().out)
    assert "old_bubblewrap" in out["systemMessage"]
    monkeypatch.setattr(machine, "mode_a", lambda project, home, **k: machine.Row(
        machine.MODE_A, "no", "FAKE-cannot hide", machine.NO_STEP))
    lines = doctor.mode_report(str(tree / "repo"), str(tree / "home"), cfg)
    assert any("old_bubblewrap" in ln for ln in lines), lines


def test_doctor_names_old_bubblewrap_ignored_off_linux(tree, node, monkeypatch):
    _user_config(tree, "[shell]\nold_bubblewrap = true\n")
    monkeypatch.setattr(hidden, "_platform", lambda: ("darwin", "arm64"))
    monkeypatch.setattr(machine, "mode_a", lambda project, home, **k: None)
    cfg = config.load(str(tree / "repo"))
    lines = doctor.mode_report(str(tree / "repo"), str(tree / "home"), cfg)
    assert any("old_bubblewrap" in ln and "ignored" in ln for ln in lines), lines


def test_doctor_says_when_old_bubblewrap_is_no_longer_needed_here(tree, node, monkeypatch):
    _user_config(tree, "[shell]\nold_bubblewrap = true\n")
    cfg = config.load(str(tree / "repo"))

    def lines_for(answer):
        monkeypatch.setattr(machine, "mode_a", lambda project, home, **k: machine.Row(
            machine.MODE_A, answer, "FAKE", machine.NO_STEP if answer == "no" else ""))
        return [ln for ln in doctor.mode_report(str(tree / "repo"), str(tree / "home"), cfg)
                if "old_bubblewrap" in ln]
    assert len(lines_for("yes")) == len(lines_for("no")) + 1


# --- 4. install checks the machine -----------------------------------------------------------

def _install(tree, monkeypatch, *extra):
    monkeypatch.setattr(sys, "stdin", Tty())
    monkeypatch.chdir(tree / "home")
    return install.main(["claude", "--user", "--write", "--yes", *extra])


def _row(monkeypatch, answer, step):
    seen = []

    def mode_a(project, home, **k):
        seen.append(project)
        return machine.Row(machine.MODE_A, answer, "FAKE-why", step)
    monkeypatch.setattr(machine, "mode_a", mode_a)
    return seen


def test_install_refuses_where_bubblewrap_cannot_hide_a_socket(tree, lin, monkeypatch, capsys):
    seen = _row(monkeypatch, "no", machine.NO_STEP)
    assert _install(tree, monkeypatch) == 2
    assert seen
    assert "phiward setup" in capsys.readouterr().err
    assert not _settings(tree).exists()


def test_install_names_a_new_shell_when_the_env_is_made_but_not_on_path(tree, lin, monkeypatch,
                                                                         capsys):
    _row(monkeypatch, "no", machine.NO_STEP)
    _prog(tree / "home" / "claude-env" / "sandbox-bin", "bwrap", GOOD_BWRAP)
    assert _install(tree, monkeypatch) == 2
    assert "exec $SHELL -l" in capsys.readouterr().err
    assert not _settings(tree).exists()


def test_install_writes_with_old_bubblewrap_on(tree, lin, monkeypatch):
    _user_config(tree, "[shell]\nold_bubblewrap = true\n")
    _row(monkeypatch, "no", machine.NO_STEP)
    assert _install(tree, monkeypatch) == 0
    assert _settings(tree).exists()


def test_install_writes_on_unknown_and_prints_the_rows_own_step(tree, lin, monkeypatch, capsys):
    _row(monkeypatch, "unknown", "FAKE-STEP-of-the-row")
    assert _install(tree, monkeypatch) == 0
    assert _settings(tree).exists()
    assert "FAKE-STEP-of-the-row" in capsys.readouterr().err


def test_install_writes_on_yes(tree, lin, monkeypatch):
    _row(monkeypatch, "yes", "")
    assert _install(tree, monkeypatch) == 0
    assert _settings(tree).exists()


def test_install_runs_no_probe_on_macos(tree, node, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(machine, "mode_a", lambda *a, **k: pytest.fail("probed on macOS"))
    assert _install(tree, monkeypatch) == 0


def test_install_refuses_on_a_login_node_with_no_listed_socket(tree, lin, monkeypatch, capsys):
    # no settings list a socket yet, and the bubblewrap cannot hide one: no
    assert not machine.listed_sockets("", str(tree / "home"))
    assert _install(tree, monkeypatch) == 2
    assert "phiward setup" in capsys.readouterr().err
    assert not _settings(tree).exists()


# --- 5. the probe uses a socket of its own -------------------------------------------------------

def _done(code):
    return subprocess.CompletedProcess([], code, "", "" if code == 0 else
                                       "bwrap: Can't create file at /x: No such device or address")


def test_the_probe_says_no_with_no_listed_socket(tree, lin, monkeypatch):
    calls = []

    def run(cmd, **k):
        calls.append(list(cmd))
        return _done(0 if len(calls) == 1 else 1)
    row = machine.mode_a(str(tree / "repo"), str(tree / "home"), run=run)
    assert row.answer == "no" and row.step == machine.NO_STEP, row
    # its own socket, in a private folder of its own under ~/.phiward, gone after
    sock = calls[1][calls[1].index("/dev/null") + 1]
    assert sock.startswith(str(tree / "home" / ".phiward") + "/"), sock
    assert not os.path.lexists(os.path.dirname(sock))


def test_the_probe_says_yes_when_bubblewrap_hides_its_socket(tree, lin):
    row = machine.mode_a(str(tree / "repo"), str(tree / "home"), run=lambda cmd, **k: _done(0))
    assert row.answer == "yes", row


def test_a_socket_that_cannot_be_made_is_unknown(tree, lin, monkeypatch):
    def bind(s, folder):
        raise OSError(98, "FAKE")
    monkeypatch.setattr(machine, "_bind", bind, raising=False)
    row = machine.mode_a(str(tree / "repo"), str(tree / "home"), run=lambda cmd, **k: _done(0))
    assert row.answer == "unknown", row


def test_a_probe_path_that_is_not_a_socket_is_unknown(tree, lin, monkeypatch):
    def bind(s, folder):
        p = os.path.join(folder, "s")
        with open(p, "w") as fh:
            fh.write("FAKE")
        return p
    monkeypatch.setattr(machine, "_bind", bind, raising=False)
    row = machine.mode_a(str(tree / "repo"), str(tree / "home"), run=lambda cmd, **k: _done(0))
    assert row.answer == "unknown", row


# --- 6. group write -------------------------------------------------------------------------------

def _judged(tree, node):
    return claude_settings.sandbox_program_problem("bwrap", str(node / "bin"), str(tree / "repo"),
                                                   str(tree / "home"))


def _group(path):
    gid = os.stat(path).st_gid
    try:
        return grp.getgrgid(gid).gr_name
    except KeyError:
        return str(gid)


def test_a_group_writable_bubblewrap_of_ones_own_is_refused_with_setups_step(tree, lin):
    (lin / "bin").chmod(0o775)
    r = _judged(tree, lin)
    assert r is not None and "phiward setup" in r.step, r


def test_a_listed_folder_and_group_is_a_warning(tree, lin):
    (lin / "bin").chmod(0o775)
    g = _group(lin / "bin")
    _user_config(tree, f'[shell]\ngroup_writable_ok = ["{g}:{os.path.realpath(lin)}"]\n')
    assert not config.load(str(tree / "repo")).problem
    assert _judged(tree, lin) is None
    lines = doctor.sandbox_program_lines(str(tree / "repo"), str(tree / "home"), str(lin / "bin"))
    assert any("WARNING" in ln and g in ln for ln in lines), lines


@pytest.mark.parametrize("which", ["folder", "group"])
def test_another_folder_or_group_stays_refused(tree, lin, which):
    (lin / "bin").chmod(0o775)
    g = _group(lin / "bin")
    entry = (f"{g}:{tree / 'FAKE-other'}" if which == "folder" else
             f"FAKE-other-group:{os.path.realpath(lin)}")
    _user_config(tree, f'[shell]\ngroup_writable_ok = ["{entry}"]\n')
    assert _judged(tree, lin) is not None


def test_a_repo_config_cannot_accept_group_write(tree, lin):
    (lin / "bin").chmod(0o775)
    g = _group(lin / "bin")
    (tree / "repo" / ".phiward.toml").write_text(
        f'[shell]\ngroup_writable_ok = ["{g}:{os.path.realpath(lin)}"]\n')
    assert "shell.group_writable_ok" in config.load(str(tree / "repo")).ignored
    assert _judged(tree, lin) is not None


def test_another_accounts_folder_stays_refused_even_when_listed(tree, lin, monkeypatch):
    (lin / "bin").chmod(0o775)
    g = _group(lin / "bin")
    _user_config(tree, f'[shell]\ngroup_writable_ok = ["{g}:{os.path.realpath(lin)}"]\n')
    me = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: me + 4242)
    assert _judged(tree, lin) is not None


# --- setup: the group-write screen, old_bubblewrap --------------------------------------------

def _keepable(tree):
    """A user config that setup's fix-only question keeps (it lists programs)."""
    _user_config(tree, '[broker]\ncommands = ["@counts"]\n')


def _dialogue(tree, answers, monkeypatch):
    wired = []
    monkeypatch.setattr(setup_cmd, "wire", lambda sandbox_bin="": wired.append(True) or True)
    monkeypatch.setattr(machine, "gateway", lambda: machine.Row(machine.GATEWAY, "yes", "", ""))
    monkeypatch.setattr(machine, "launchers", lambda: machine.Row(machine.LAUNCHERS, "yes", "",
                                                                  ""))
    monkeypatch.setattr(machine, "socat", lambda p, h, a: machine.Row(machine.SOCAT, "yes", "",
                                                                      ""))
    out = io.StringIO()
    ask = setup_cmd.Ask(io.StringIO("\n".join(answers) + "\n"), out)
    try:
        setup_cmd.dialogue(ask, os.environ["PHIWARD_CONFIG"], str(tree / "home"),
                           dict(os.environ))
    except EOFError:
        pass
    return out.getvalue(), wired


def test_setup_offers_one_screen_for_group_write_and_writes_the_acceptance(tree, lin,
                                                                           monkeypatch):
    _keepable(tree)
    (lin / "bin").chmod(0o775)
    g = _group(lin / "bin")
    # the row the hook's judgement gives: refused, with setup's step
    r = _judged(tree, lin)
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: machine.Row(
        machine.MODE_A, "unknown", r.text, r.step))
    text, wired = _dialogue(tree, ["3", "y", "y"], monkeypatch)
    cfg = config.load(str(tree / "repo"))
    assert not cfg.problem, cfg.problem
    assert f"{g}:{os.path.realpath(lin)}" in cfg.shell_group_writable_ok, text
    assert wired, text


def test_setup_offers_old_bubblewrap_after_the_env_is_declined(tree, lin, monkeypatch):
    _keepable(tree)
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: machine.Row(
        machine.MODE_A, "no", "FAKE-cannot hide", machine.NO_STEP))
    text, wired = _dialogue(tree, ["n", "y", "y", "y"], monkeypatch)
    cfg = config.load(str(tree / "repo"))
    assert cfg.shell_old_bubblewrap, text
    assert wired, text  # written before the wiring, which then counts it


def test_setup_never_offers_old_bubblewrap_without_a_bubblewrap(tree, lin, monkeypatch):
    _keepable(tree)
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: machine.Row(
        machine.MODE_A, "no", machine.NO_BWRAP, machine.NEEDS_STEP))
    text, wired = _dialogue(tree, ["n", "y", "y"], monkeypatch)
    assert "old_bubblewrap" not in text, text
    assert not config.load(str(tree / "repo")).shell_old_bubblewrap
    assert not wired


def test_setup_offers_to_remove_old_bubblewrap_where_the_probe_says_yes(tree, lin, monkeypatch):
    _keepable(tree)
    _user_config(tree, "[shell]\nold_bubblewrap = true\n")
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: machine.Row(
        machine.MODE_A, "yes", "", ""))
    text, _wired = _dialogue(tree, ["y", "y", "y"], monkeypatch)
    assert not config.load(str(tree / "repo")).shell_old_bubblewrap, text


# --- 7. the session note, from the settings alone ---------------------------------------------

def _note(tree, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cwd": str(tree / "repo")})))
    assert session_note.main([]) == 0
    out = capsys.readouterr().out
    return json.loads(out) if out else {}


def test_the_note_says_run_setup_for_settings_without_the_sockets(tree, lin, fake_socket,
                                                                  monkeypatch, capsys):
    from phiward import wholetool
    monkeypatch.setattr(wholetool, "already_confined", lambda env: False)
    monkeypatch.setenv("HOME", str(tree / "home"))
    # settings as an earlier install wrote them on such a node: the sockets left out
    cfg = config.load(str(tree / "repo"))
    w = install.wiring(cfg)
    for key in ("denyRead", "denyWrite"):
        w["sandbox"]["filesystem"][key] = [e for e in w["sandbox"]["filesystem"][key]
                                           if e != fake_socket]
    w["permissions"]["deny"] = [r for r in w["permissions"]["deny"] if fake_socket not in r]
    _settings(tree).parent.mkdir(parents=True, exist_ok=True)
    _settings(tree).write_text(json.dumps(w))
    out = _note(tree, monkeypatch, capsys)
    assert "phiward setup" in out.get("systemMessage", ""), out
    assert not (lin / "FAKE-version-asked").exists()
    # off Linux, or with old_bubblewrap on: no such line
    _user_config(tree, "[shell]\nold_bubblewrap = true\n")
    out = _note(tree, monkeypatch, capsys)
    assert "phiward setup" not in out.get("systemMessage", ""), out


def test_setup_inside_claude_code_is_refused():
    # `! phiward setup` in Claude Code has no terminal: the step says to quit first
    assert setup_cmd.main([], io.StringIO(""), io.StringIO()) == 2


# --- 8. the probe changes no decision --------------------------------------------------------------

def test_the_probe_answer_changes_no_wiring_and_no_decision(tree, lin, monkeypatch):
    from phiward.core import Decision
    from phiward import adapters
    seen = []

    def dispatch(action, cfg, guards):
        seen.append((action.confined, action.unconfined_why, action.text_checked))
        return Decision("allow")
    monkeypatch.setattr(adapters, "dispatch", dispatch)
    got = []
    for answer in ("yes", "no", "unknown"):
        monkeypatch.setattr(machine, "mode_a", lambda p, h, answer=answer, **k: machine.Row(
            machine.MODE_A, answer, "FAKE", machine.NO_STEP if answer == "no" else ""))
        monkeypatch.setattr(machine, "socket_probe", lambda *a, answer=answer, **k: (
            answer, "FAKE", ""))
        cfg = config.load(str(tree / "repo"))
        decide(Action(SHELL, str(tree / "repo"), command="ls", tool="Bash"),
               claude_sandbox=True)
        got.append((json.dumps(install.wiring(cfg), sort_keys=True),
                    json.dumps(install.local_wiring(cfg, str(tree / "repo")), sort_keys=True),
                    seen[-1],
                    repr(claude_settings.no_phi_relaxed(cfg, str(tree / "repo"),
                                                        str(tree / "home")))))
    assert got[0] == got[1] == got[2]
