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
import stat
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
REAL_PROBE_PARENT = machine._probe_parent  # before conftest's short_probe points it elsewhere
REAL_PRESENT = hidden.present_sockets  # before conftest says no socket exists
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
    monkeypatch.setattr(hidden, "present_sockets", REAL_PRESENT)
    yield p
    s.close()
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def node(tree, monkeypatch, fake_socket, short_probe):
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


def test_install_never_sends_to_the_env_where_the_systems_bubblewrap_runs(tree, lin, monkeypatch,
                                                                            capsys):
    _row(monkeypatch, "no", machine.NO_STEP_ARM)
    _prog(tree / "home" / "claude-env" / "sandbox-bin", "bwrap", GOOD_BWRAP)
    assert _install(tree, monkeypatch) == 2
    err = capsys.readouterr().err
    assert "old_bubblewrap" in err and "dnf update bubblewrap" in err, err
    assert "exec $SHELL" not in err and "claude-env" not in err, err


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
    # its own socket, in a private folder of its own (where: the test of _probe_parent), gone
    # after
    sock = calls[1][calls[1].index("/dev/null") + 1]
    assert os.path.basename(os.path.dirname(sock)).startswith("probe-"), sock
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


def _dialogue(tree, answers, monkeypatch, socat=lambda: "yes"):
    from helpers import stub_wiring
    wired = []
    stub_wiring(monkeypatch, wired)  # a made-up screen; each write (a yes) is recorded
    monkeypatch.setattr(machine, "gateway", lambda: machine.Row(machine.GATEWAY, "yes", "", ""))
    monkeypatch.setattr(machine, "launchers", lambda: machine.Row(machine.LAUNCHERS, "yes", "",
                                                                  ""))
    monkeypatch.setattr(machine, "socat", lambda p, h, a: machine.Row(machine.SOCAT, socat(), "",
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
    def mode_a(p, h, **k):
        r = _judged(tree, lin)
        return (machine.Row(machine.MODE_A, "yes", "", "") if r is None else
                machine.Row(machine.MODE_A, "unknown", r.text, r.step, r.groups))
    monkeypatch.setattr(machine, "mode_a", mode_a)
    text, wired = _dialogue(tree, ["3", "y", "y", "y"], monkeypatch)  # ...; y: the wiring
    cfg = config.load(str(tree / "repo"))
    assert not cfg.problem, cfg.problem
    assert f"{g}:{os.path.realpath(lin)}" in cfg.shell_group_writable_ok, text
    assert wired, text


def _probe_runs(tree, monkeypatch):
    """Each run of the accepted bubblewrap (the probe), with whether the user config held the
    acceptance at that moment. The judgement is the real one (`machine.mode_a`)."""
    runs = []

    def probe(bwrap, home, run=None, sysctl=""):
        runs.append("group_writable_ok" in (tree / "home" / "phiward.toml").read_text())
        return "yes", "FAKE-probe", ""
    monkeypatch.setattr(machine, "own_socket_probe", probe)
    return runs


def test_the_accepted_bubblewrap_runs_only_after_the_write_is_confirmed(tree, lin, monkeypatch):
    _keepable(tree)
    (lin / "bin").chmod(0o775)
    runs = _probe_runs(tree, monkeypatch)
    # accept, keep, write; then y at the wiring (its default is No now)
    text, wired = _dialogue(tree, ["3", "y", "y", "y"], monkeypatch)
    assert runs and all(runs), (runs, text)  # checked, and only once the write was confirmed
    assert wired, text


def test_a_declined_write_never_runs_the_accepted_bubblewrap(tree, lin, monkeypatch):
    _keepable(tree)
    (lin / "bin").chmod(0o775)
    runs = _probe_runs(tree, monkeypatch)
    text, wired = _dialogue(tree, ["3", "y", "n"], monkeypatch)  # accept, keep, no write
    assert runs == [], text
    assert "group_writable_ok" not in (tree / "home" / "phiward.toml").read_text()


def test_setup_offers_old_bubblewrap_after_the_env_is_declined(tree, lin, monkeypatch):
    _keepable(tree)
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: machine.Row(
        machine.MODE_A, "no", "FAKE-cannot hide", machine.NO_STEP))
    text, wired = _dialogue(tree, ["n", "y", "y", "y", "y"], monkeypatch)  # ...; y: the wiring
    cfg = config.load(str(tree / "repo"))
    assert cfg.shell_old_bubblewrap, text
    assert wired, text  # written before the wiring, which then counts it


@pytest.mark.parametrize("socat, answers", [("yes", ["y", "y", "y", "y"]),
                                            ("no", ["y", "y", "y", "y", "y", "y"])])
def test_setup_ends_wired_in_one_run_where_the_systems_bubblewrap_runs(tree, lin, monkeypatch,
                                                                       socat, answers):
    # Claude Code runs the system's old bubblewrap: no full env (it would not run), socat alone
    # when it is missing, then old_bubblewrap, then the wiring
    from phiward import claude_env
    _keepable(tree)
    made = []

    def make(h, only_socat=False):
        made.append(only_socat)
        return claude_env.Result(True, "Made FAKE-env")
    monkeypatch.setattr(claude_env, "make", make)
    monkeypatch.setattr(claude_env, "add_path_line", lambda *a: (True, "Added FAKE-line"))
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: machine.Row(
        machine.MODE_A, "no", "FAKE-cannot hide", machine.NO_STEP_ARM))
    text, wired = _dialogue(tree, answers, monkeypatch, socat=lambda: "yes" if made else socat)
    assert "Fix it now?" not in text, text
    assert made == ([] if socat == "yes" else [True]), text
    assert "on a node with internet" not in text, text
    assert config.load(str(tree / "repo")).shell_old_bubblewrap, text
    assert wired, text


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


def test_the_key_is_kept_while_the_systems_bubblewrap_still_needs_it(tree, lin, monkeypatch):
    # yes only through ~/claude-env and an older Claude Code: its next update needs the key
    _keepable(tree)
    _user_config(tree, "[shell]\nold_bubblewrap = true\n")
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: machine.Row(
        machine.MODE_A, "yes", "FAKE", "FAKE-after-an-update"))
    text, _wired = _dialogue(tree, ["y", "y", "y"], monkeypatch)
    assert "Remove [shell] old_bubblewrap?" not in text, text
    assert config.load(str(tree / "repo")).shell_old_bubblewrap, text
    out = "\n".join(doctor.mode_report(str(tree / "repo"), str(tree / "home"),
                                       config.load(str(tree / "repo"))))
    assert "FAKE-after-an-update" in out and "remove old_bubblewrap" not in out, out


def test_setup_repairs_the_folder_of_claude_before_the_first_check(tree, lin, monkeypatch):
    # the first check may read `claude --version`, which needs that folder repaired
    _keepable(tree)
    order = []
    monkeypatch.setattr(install, "claude_folder_lines", lambda: order.append("folder") or [])
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: order.append("check") or
                        machine.Row(machine.MODE_A, "yes", "", ""))
    _dialogue(tree, ["y", "y"], monkeypatch)
    assert order[0] == "folder" and "check" in order, order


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


# --- the review's fixes ------------------------------------------------------------------------

def _stat_as(monkeypatch, path, **fields):
    """`os.stat` of `path` (a real one) with `fields` changed (st_uid, st_gid, st_mode)."""
    real_stat = os.stat
    path = os.path.realpath(str(path))

    def fake(p, *a, **k):
        st = real_stat(p, *a, **k)
        if os.path.realpath(os.fspath(p)) != path:
            return st
        v = {n: getattr(st, n) for n in ("st_mode", "st_ino", "st_dev", "st_nlink", "st_uid",
                                         "st_gid", "st_size", "st_atime", "st_mtime",
                                         "st_ctime")}
        v.update(fields)
        return os.stat_result([v[n] for n in ("st_mode", "st_ino", "st_dev", "st_nlink",
                                              "st_uid", "st_gid", "st_size", "st_atime",
                                              "st_mtime", "st_ctime")])
    monkeypatch.setattr(os, "stat", fake)


def _judging_mode_a(tree, lin, after="yes", step=""):
    """Mode A as setup's check gives it: the judgement's refusal (with its groups), else
    `after` with `step` (the probe's answer)."""
    def mode_a(p, h, **k):
        r = _judged(tree, lin)
        return (machine.Row(machine.MODE_A, after, "FAKE-probe", step) if r is None else
                machine.Row(machine.MODE_A, "unknown", r.text, r.step, r.groups))
    return mode_a


def test_setup_accepts_the_group_of_a_lib_whose_group_is_not_the_prefixs(tree, lin, monkeypatch):
    _keepable(tree)
    lib = lin / "lib"
    st = os.stat(lib)
    other = st.st_gid + 4242  # a made-up group number, not the prefix's
    _stat_as(monkeypatch, lib, st_gid=other, st_mode=st.st_mode | 0o020)
    want = f"{claude_settings.group_name(other)}:{os.path.realpath(lin)}"
    monkeypatch.setattr(machine, "mode_a", _judging_mode_a(tree, lin))
    text, wired = _dialogue(tree, ["3", "y", "y", "y"], monkeypatch)  # ...; y: the wiring
    assert want in config.load(str(tree / "repo")).shell_group_writable_ok, text
    assert text.count("Choose 1, 2 or 3") == 1 and wired, text


def test_after_the_acceptance_mode_a_is_checked_after_the_write_and_the_next_run_offers_the_env(
        tree, lin, monkeypatch):
    _keepable(tree)
    (lin / "bin").chmod(0o775)
    monkeypatch.setattr(machine, "mode_a", _judging_mode_a(tree, lin, "no", machine.NO_STEP))
    text, wired = _dialogue(tree, ["3", "y", "y"], monkeypatch)  # accept, keep, write
    # the check that runs the accepted bubblewrap comes after the write, so no offer in between
    assert "Fix it now?" not in text and "Checked again after the fix" not in text, text
    assert "Checked now that your config holds the acceptance" in text, text
    assert config.load(str(tree / "repo")).shell_group_writable_ok, text
    assert not wired and "Not wired" in text, text  # Mode A is no after the write
    # the next run counts the written acceptance: the env, then old_bubblewrap
    text, wired = _dialogue(tree, ["n", "y", "y", "y", "y"], monkeypatch)  # ...; y: the wiring
    assert "Fix it now?" in text, text
    cfg = config.load(str(tree / "repo"))
    assert cfg.shell_old_bubblewrap and cfg.shell_group_writable_ok, text
    assert wired, text


def test_when_the_env_of_the_group_screen_fails_the_other_ways_follow(tree, lin, monkeypatch):
    from phiward import claude_env
    _keepable(tree)
    (lin / "bin").chmod(0o775)
    monkeypatch.setattr(claude_env, "make", lambda h, only_socat=False: claude_env.Result(
        False, "FAKE: the env could not be made"))
    monkeypatch.setattr(machine, "mode_a", _judging_mode_a(tree, lin, "no", machine.NO_STEP))
    text, _wired = _dialogue(tree, ["1", "3", "y", "y"], monkeypatch)
    assert "Choose 2 or 3, or n for none" in text, text   # the screen again, without the env
    assert "Fix it now?" not in text, text                 # not offered again
    # old_bubblewrap needs the probe's no, and the probe runs only after the write
    assert "old_bubblewrap" not in text.split("Written:")[0], text
    assert config.load(str(tree / "repo")).shell_group_writable_ok, text


def test_a_root_owned_group_writable_item_stays_refused_even_when_listed(tree, lin, monkeypatch):
    st = os.stat(lin / "lib")
    _stat_as(monkeypatch, lin / "lib", st_uid=0, st_mode=st.st_mode | 0o020)
    g = claude_settings.group_name(st.st_gid)
    _user_config(tree, f'[shell]\ngroup_writable_ok = ["{g}:{os.path.realpath(lin)}"]\n')
    assert _judged(tree, lin) is not None


def test_the_note_says_nothing_of_a_change_when_the_sandbox_is_off(tree, lin, fake_socket,
                                                                   monkeypatch, capsys):
    from phiward import wholetool
    monkeypatch.setattr(wholetool, "already_confined", lambda env: False)
    monkeypatch.setenv("HOME", str(tree / "home"))
    _settings(tree).parent.mkdir(parents=True, exist_ok=True)
    _settings(tree).write_text(json.dumps({"sandbox": {"enabled": False}}))
    out = _note(tree, monkeypatch, capsys)
    assert session_note.CHANGED not in out.get("systemMessage", ""), out


@pytest.mark.parametrize("arch, step", [
    ("x86_64", "SETUP_STEP"), ("aarch64", "ARM_STEP"), ("ppc64le", "OTHER_STEP")])
def test_installs_refusal_names_the_ways_this_arch_has(tree, lin, monkeypatch, capsys, arch,
                                                      step):
    monkeypatch.setattr(hidden, "_platform", lambda: ("linux", arch))
    _row(monkeypatch, "no", machine.NO_STEP)
    assert _install(tree, monkeypatch) == 2
    err = capsys.readouterr().err
    assert getattr(install, step) in err, err


def test_off_x86_64_setup_does_not_send_the_operator_to_a_node_with_internet(tree, lin,
                                                                            monkeypatch):
    _keepable(tree)
    monkeypatch.setattr(hidden, "_platform", lambda: ("linux", "aarch64"))
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: machine.Row(
        machine.MODE_A, "no", "FAKE-cannot hide", machine.NO_STEP))
    text, _wired = _dialogue(tree, ["y", "y", "y", "y"], monkeypatch)
    assert "old_bubblewrap" in text and "node with internet" not in text, text


def _shm(tree, mode):
    d = tree / "FAKE-shm"
    d.mkdir()
    d.chmod(mode)
    return str(d)


@pytest.mark.parametrize("mode, tmpfs, chosen", [
    (0o1777, True, "shm"), (0o1777, False, "home"), (0o777, True, "home")])
def test_the_probe_folder_goes_to_dev_shm_before_the_home(tree, monkeypatch, mode, tmpfs,
                                                          chosen):
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    shm = _shm(tree, mode)
    monkeypatch.setattr(machine, "SHM", shm, raising=False)
    monkeypatch.setattr(machine, "_on_tmpfs", lambda p: tmpfs and p == os.path.realpath(shm))
    got = REAL_PROBE_PARENT(str(tree / "home"))
    assert got == (shm if chosen == "shm" else str(tree / "home" / ".phiward")), got


def test_a_private_xdg_runtime_dir_comes_first(tree, monkeypatch):
    xdg = tree / "FAKE-run-user"
    xdg.mkdir(mode=0o700)
    xdg.chmod(0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(xdg))
    monkeypatch.setattr(machine, "SHM", _shm(tree, 0o1777), raising=False)
    monkeypatch.setattr(machine, "_on_tmpfs", lambda p: True)
    assert REAL_PROBE_PARENT(str(tree / "home")) == str(xdg)


def test_a_socket_that_cannot_be_opened_leaves_no_folder(tree, monkeypatch):
    parent = tree / "FAKE-probe-parent"
    parent.mkdir(mode=0o700)
    monkeypatch.setattr(machine, "_probe_parent", lambda home: str(parent))

    def no_socket(*a, **k):
        raise OSError(24, "FAKE: too many open files")
    monkeypatch.setattr(machine.socket, "socket", no_socket)
    answer, _why, _step = machine.own_socket_probe("/FAKE/bwrap", str(tree / "home"),
                                                   run=lambda cmd, **k: _done(0))
    assert answer == "unknown" and not os.listdir(parent)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc/self/fd is Linux's")
def test_a_long_probe_path_binds_through_proc_self_fd(tmp_path):
    folder = tmp_path / ("d" * 60) / ("e" * 60)
    folder.mkdir(parents=True)
    assert len(os.fsencode(str(folder / "s"))) >= 100
    s = socket.socket(socket.AF_UNIX)
    try:
        path = machine._bind(s, str(folder))
        assert path == str(folder / "s")
        assert stat.S_ISSOCK(os.lstat(path).st_mode)
    finally:
        s.close()


# --- the second review's fixes ---------------------------------------------------------------

def _recording_mode_a(tree, lin, rows, after="yes", step=""):
    inner = _judging_mode_a(tree, lin, after, step)

    def mode_a(p, h, **k):
        rows.append(inner(p, h, **k))
        return rows[-1]
    return mode_a


def test_enter_at_the_group_screen_after_a_failed_env_changes_nothing(tree, lin, monkeypatch):
    from phiward import claude_env
    _keepable(tree)
    (lin / "bin").chmod(0o775)
    chmods = []
    monkeypatch.setattr(claude_env, "remove_group_write", lambda p: chmods.append(p) or [])
    monkeypatch.setattr(claude_env, "make", lambda h, only_socat=False: claude_env.Result(
        False, "FAKE: the env could not be made"))
    monkeypatch.setattr(machine, "mode_a", _judging_mode_a(tree, lin))
    text, _wired = _dialogue(tree, ["1", ""], monkeypatch)
    assert not chmods, text
    assert os.stat(lin / "bin").st_mode & 0o020, text


@pytest.mark.parametrize("arch, name", [
    ("x86_64", "NO_STEP"), ("aarch64", "NO_STEP_ARM"), ("ppc64le", "NO_STEP_OTHER")])
def test_the_probes_no_step_follows_the_arch(tree, lin, monkeypatch, arch, name):
    monkeypatch.setattr(hidden, "_platform", lambda: ("linux", arch))
    calls = []

    def run(cmd, **k):
        calls.append(cmd)
        return _done(0 if len(calls) == 1 else 1)
    row = machine.mode_a(str(tree / "repo"), str(tree / "home"), run=run)
    assert row.answer == "no" and row.step == getattr(machine, name), row
    assert machine.is_no_step(row.step)


@pytest.mark.parametrize("arch, old", [("aarch64", True), ("ppc64le", False)])
def test_off_x86_64_setup_offers_no_env(tree, lin, monkeypatch, arch, old):
    _keepable(tree)
    monkeypatch.setattr(hidden, "_platform", lambda: ("linux", arch))
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: machine.Row(
        machine.MODE_A, "no", "FAKE-cannot hide", machine.NO_STEP))
    text, _wired = _dialogue(tree, ["y", "y", "y", "y"], monkeypatch)
    assert "Fix it now?" not in text, text
    assert ("Set [shell] old_bubblewrap" in text) == old, text


def test_off_x86_64_the_group_screen_has_no_env(tree, lin, monkeypatch):
    _keepable(tree)
    monkeypatch.setattr(hidden, "_platform", lambda: ("linux", "aarch64"))
    (lin / "bin").chmod(0o775)
    monkeypatch.setattr(machine, "mode_a", _judging_mode_a(tree, lin))
    text, _wired = _dialogue(tree, ["n", "y", "y"], monkeypatch)
    assert "Choose 2 or 3, or n for none [n]" in text, text


def test_setup_accepts_every_group_the_check_names(tree, lin, monkeypatch):
    _keepable(tree)
    st = os.stat(lin / "bin")
    a, b = st.st_gid + 4242, st.st_gid + 4343  # made-up group numbers
    _stat_as(monkeypatch, lin / "bin", st_gid=a, st_mode=st.st_mode | 0o020)
    _stat_as(monkeypatch, lin / "lib", st_gid=b, st_mode=os.stat(lin / "lib").st_mode | 0o020)
    rows = []
    monkeypatch.setattr(machine, "mode_a", _recording_mode_a(tree, lin, rows))
    text, wired = _dialogue(tree, ["3", "y", "y", "y"], monkeypatch)  # ...; y: the wiring
    got = config.load(str(tree / "repo")).shell_group_writable_ok
    for g in (a, b):
        assert f"{claude_settings.group_name(g)}:{os.path.realpath(lin)}" in got, text
    assert rows[0].answer == "unknown" and rows[-1].answer == "yes" and wired, text


def test_no_acceptance_is_offered_when_root_owns_a_group_writable_item(tree, lin, monkeypatch):
    _keepable(tree)
    (lin / "bin").chmod(0o775)
    _stat_as(monkeypatch, lin / "lib", st_uid=0, st_mode=os.stat(lin / "lib").st_mode | 0o020)
    monkeypatch.setattr(machine, "mode_a", _judging_mode_a(tree, lin))
    text, _wired = _dialogue(tree, ["n", "y", "y"], monkeypatch)
    assert "Choose 1 or 2, or n for none" in text, text


def test_a_declined_write_checks_the_machine_again_without_the_acceptance(tree, lin,
                                                                         monkeypatch):
    _keepable(tree)
    (lin / "bin").chmod(0o775)
    rows = []
    monkeypatch.setattr(machine, "mode_a", _recording_mode_a(tree, lin, rows))
    text, _wired = _dialogue(tree, ["3", "y", "n"], monkeypatch)
    # was "Nothing was written.": false once the Machine step wrote (a chmod, ~/claude-env)
    assert "The config was not written." in text, text
    assert rows[-1].answer == "unknown", (rows, text)


def test_a_home_another_account_may_write_gets_no_probe_folder(tree, monkeypatch):
    # a group that may write the home folder could put a folder of its own in place of
    # ~/.phiward between the check and the probe's folder: the probe is then unknown
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.setattr(machine, "SHM", str(tree / "FAKE-no-shm"), raising=False)
    home = tree / "home"
    home.chmod(0o775)
    with pytest.raises(OSError):
        REAL_PROBE_PARENT(str(home))
    home.chmod(0o755)
    assert REAL_PROBE_PARENT(str(home)) == str(home / ".phiward")


def test_setup_never_offers_old_bubblewrap_once_the_env_is_made(tree, lin, monkeypatch):
    # the env is there; only the PATH line was declined: the clean fix is one line away
    from phiward import claude_env
    _keepable(tree)
    monkeypatch.setattr(hidden, "_platform", lambda: ("linux", "x86_64"))
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: machine.Row(
        machine.MODE_A, "no", "FAKE-cannot hide", machine.NO_STEP))
    monkeypatch.setattr(claude_env, "make", lambda h, only_socat=False: claude_env.Result(
        True, "Made FAKE-env"))
    text, _wired = _dialogue(tree, ["y", "n", "y", "y", "y"], monkeypatch)
    assert "Before you start Claude Code" in text, text
    assert "old_bubblewrap" not in text, text
