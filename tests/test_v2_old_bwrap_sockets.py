"""A socket in the hidden list, where the bubblewrap cannot hide one (an HPC node, 2026-11-25).

Claude Code's sandbox (sandbox-runtime) cannot apply a denyRead or denyWrite that names a socket
on such a bubblewrap: it makes a file at the place and fails ("bwrap: Can't create file at
/run/.heim_org.h5l.kcm-socket: No such device or address"), so every Bash call failed on a
RHEL 8 node where the Kerberos KCM socket exists. The sockets of the IPC list stay in every list
by default (the way out is ~/claude-env, which `phiward setup` makes); only `[shell]
old_bubblewrap` in the user config takes them out, and only where the sandbox has its seccomp
filter for new Unix sockets (Linux x86_64 and aarch64); doctor says so. The file tools'
permission rules then leave them out too, and the hook still refuses a file tool on them. Made-up
paths only."""

import json
import os

import pytest

from phiward import claude_settings, config, doctor, hidden, install, machine
from phiward.adapters import decide
from phiward.core import SHELL, Action


def _node(monkeypatch, plat, arch):
    monkeypatch.setattr(hidden, "_platform", lambda: (plat, arch))


def _old_bubblewrap(tree):
    """`[shell] old_bubblewrap = true` in the tree's user config."""
    p = tree / "home" / "phiward.toml"
    p.write_text(p.read_text().replace("[shell]\n", "[shell]\nold_bubblewrap = true\n", 1))


def _sandbox_entries(w):
    fs = w["sandbox"]["filesystem"]
    return fs["denyRead"] + fs["denyWrite"]


def _fake_socket(tree, monkeypatch):
    """A made-up path in the IPC socket list, present on this machine (as the KCM socket is on
    the node), so the hook's and doctor's lists, which keep only paths that exist, hold it."""
    sock = tree / "run" / "fake-kcm-socket"
    sock.parent.mkdir(exist_ok=True)
    sock.write_text("")
    monkeypatch.setattr(hidden, "IPC_SOCKETS", hidden.IPC_SOCKETS + (str(sock),))
    monkeypatch.setattr(hidden, "IPC_PATHS", hidden.IPC_PATHS + (str(sock),))
    return str(sock)


def _install(tree, cfg):
    settings = os.path.join(claude_settings.user_dir(str(tree / "home")), "settings.json")
    os.makedirs(os.path.dirname(settings), exist_ok=True)
    with open(settings, "w") as fh:
        json.dump(install.wiring(cfg), fh)


@pytest.mark.parametrize("plat, arch, key, kept", [
    ("linux", "x86_64", True, False), ("linux", "aarch64", True, False),
    ("linux", "x86_64", False, True),     # the default: every list holds them
    ("linux", "ppc64le", True, True),     # no seccomp filter for sockets there: ignored
    ("darwin", "arm64", True, True)])
def test_the_sockets_leave_the_sandbox_lists_only_with_old_bubblewrap_and_the_filter(
        tree, monkeypatch, plat, arch, key, kept):
    _node(monkeypatch, plat, arch)
    if key:
        _old_bubblewrap(tree)
    w = install.wiring(config.load(str(tree / "repo")))
    listed = [e for e in _sandbox_entries(w) if "kcm-socket" in e or "docker.sock" in e]
    assert bool(listed) == kept, listed
    # Claude Code merges the Read and Edit deny rules into its sandbox too ("Paths and domains
    # from both sandbox settings and permission rules are merged into the final sandbox
    # configuration", code.claude.com/docs/en/sandboxing), so the whole file must leave them out
    # (the HPC rerun of 2026-11-25 failed on the rules); phiward's hook still refuses a file tool
    # that names them
    text = json.dumps(w)
    assert ("kcm-socket" in text or "docker.sock" in text) == kept, text
    # the folders of the IPC list stay: bubblewrap mounts over a folder
    assert any(e.endswith("/run/munge") for e in _sandbox_entries(w)), _sandbox_entries(w)


def test_the_filter_is_known_only_on_linux_x86_64_and_aarch64():
    assert hidden.sockets_blocked("linux", "x86_64") and hidden.sockets_blocked("linux", "aarch64")
    assert not hidden.sockets_blocked("linux", "ppc64le")
    assert not hidden.sockets_blocked("darwin", "arm64")


def test_the_hook_judges_the_sandbox_by_the_list_install_wrote(tree, monkeypatch):
    _node(monkeypatch, "linux", "x86_64")
    sock = _fake_socket(tree, monkeypatch)
    seen = {}

    def reason(*a, **k):
        seen["hidden"] = list(k.get("hidden") or [])
        return None
    monkeypatch.setattr(claude_settings, "named_project_holds", lambda cwd: True)
    monkeypatch.setattr(claude_settings, "shell_reason", reason)
    # by default the hook expects the socket in the sandbox's lists
    decide(Action(SHELL, str(tree / "repo"), command="ls", tool="Bash"), claude_sandbox=True)
    assert sock in seen["hidden"], seen
    # with old_bubblewrap, not
    _old_bubblewrap(tree)
    decide(Action(SHELL, str(tree / "repo"), command="ls", tool="Bash"), claude_sandbox=True)
    assert "hidden" in seen and sock not in seen["hidden"], seen


def test_doctor_counts_a_fresh_install_and_says_what_the_sockets_rest_on(tree, monkeypatch):
    _node(monkeypatch, "linux", "x86_64")
    sock = _fake_socket(tree, monkeypatch)
    monkeypatch.setattr(machine, "mode_a", lambda project, home, **k: None)
    _old_bubblewrap(tree)
    cfg = config.load(str(tree / "repo"))
    _install(tree, cfg)
    out = "\n".join(doctor.mode_report(str(tree / "repo"), str(tree / "home"), cfg))
    line = next(ln for ln in out.splitlines() if "hidden list in the sandbox" in ln)
    assert "WARNING" not in line, out
    assert "old_bubblewrap" in out and "seccomp" in out, out
    # the same settings without the key: not enough (fail closed)
    p = tree / "home" / "phiward.toml"
    p.write_text(p.read_text().replace("old_bubblewrap = true\n", ""))
    cfg = config.load(str(tree / "repo"))
    out = "\n".join(doctor.mode_report(str(tree / "repo"), str(tree / "home"), cfg))
    line = next(ln for ln in out.splitlines() if "hidden list in the sandbox" in ln)
    assert "WARNING" in line and "seccomp" not in out, (sock, out)


def test_the_hook_still_refuses_a_file_tool_on_a_left_out_socket(tree, monkeypatch):
    from phiward.core import DENY, FILE_READ
    _node(monkeypatch, "linux", "x86_64")
    _old_bubblewrap(tree)
    d = decide(Action(FILE_READ, str(tree / "repo"), paths=["/run/.heim_org.h5l.kcm-socket"],
                      tool="Read"))
    assert d.verdict == DENY, d.reason


def test_the_local_file_leaves_the_sockets_out_too(tree, monkeypatch):
    _node(monkeypatch, "linux", "x86_64")
    _old_bubblewrap(tree)
    w = install.local_wiring(config.load(str(tree / "repo")), str(tree / "repo"))
    text = json.dumps(w)
    assert "kcm-socket" not in text and "docker.sock" not in text, text
