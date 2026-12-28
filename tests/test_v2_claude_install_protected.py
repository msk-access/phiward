"""Claude Code's own install (`~/.local/share/claude`, its versions, and the launcher link
`~/.local/bin/claude`) is protected like phiward's own files (`config.sandbox_denied`): the
wiring's `denyWrite`, in the user file, the local file and the committed project file, and its
Edit deny rules hold both, whether or not they are there. The committed project file names no
installed version. The shell counts as confined only when the sandbox denies both.

And setup tells an empty, read-only file at `~/claude-env` (the mount point Claude Code's
sandbox leaves when it denies the absent folder) from anything else there: it asks to close
Claude Code and remove that file, never to move it aside, and never removes it itself.
Made-up trees only."""

import json
import os

import pytest

from phiward import claude_env, config, hidden, install
from helpers import confinement, protect

SHARE = "~/.local/share/claude"
LINK = "~/.local/bin/claude"


def _home():
    return os.environ["HOME"]


def _expand(entries, home):
    return [os.path.join(home, x[2:]) if x.startswith("~/") else x for x in entries]


def _make_install(home, elsewhere=False):
    """A made-up native install: a version file and the launcher link to it (or, `elsewhere`,
    a link to a `claude` the operator keeps in another folder of their own)."""
    versions = os.path.join(home, ".local", "share", "claude", "versions")
    if elsewhere:
        versions = os.path.join(home, "other")
    os.makedirs(versions)
    exe = os.path.join(versions, "9.9.9")
    with open(exe, "w") as f:
        f.write("#!/bin/sh\n")
    os.chmod(exe, 0o755)
    os.makedirs(os.path.join(home, ".local", "bin"))
    os.symlink(exe, os.path.join(home, ".local", "bin", "claude"))


@pytest.mark.parametrize("made", ["installed", "not-installed", "linked-elsewhere"])
def test_the_wiring_protects_claude_codes_install(tree, made):
    home = _home()
    if made != "not-installed":
        _make_install(home, elsewhere=made == "linked-elsewhere")
    want = [os.path.join(home, x[2:]) for x in (SHARE, LINK)]
    assert all(w in config.sandbox_denied() for w in want)
    cfg = config.load(str(tree / "repo"))
    user = install.wiring(cfg)
    deny = _expand(user["sandbox"]["filesystem"]["denyWrite"], home)
    assert all(w in deny for w in want), deny
    rules = user["permissions"]["deny"]
    for p in (SHARE, LINK):
        assert f"Edit({p})" in rules and f"Edit({p}/**)" in rules, rules
    local = _expand(install.local_wiring(cfg, str(tree / "repo"))["sandbox"]["filesystem"]
                    ["denyWrite"], home)
    assert all(w in local for w in want), local
    project = install.wiring(cfg, project=True)["sandbox"]["filesystem"]["denyWrite"]
    assert SHARE in project and LINK in project, project
    # the same for every writer: no installed version, nor where one writer's link points
    assert not [x for x in project if "/versions/" in x or "/other/" in x], project


@pytest.mark.parametrize("made", [False, True], ids=["not-installed", "installed"])
@pytest.mark.parametrize("left_out", [SHARE, LINK])
def test_a_sandbox_that_does_not_deny_claude_codes_install_is_not_confined(tree, left_out, made):
    protect(tree, [], best_effort=False)
    if made:  # the link's target is in the install folder: the link's own entry is still needed
        _make_install(_home())
    cfg = config.load(str(tree / "repo"))
    fs = install.wiring(cfg)["sandbox"]["filesystem"]
    fs = dict(fs, denyWrite=[x for x in fs["denyWrite"] if x != left_out])
    s = tree / "home" / ".claude" / "settings.json"
    s.parent.mkdir(parents=True, exist_ok=True)
    s.write_text(json.dumps({"sandbox": {"enabled": True, "failIfUnavailable": True,
                                         "allowUnsandboxedCommands": False, "filesystem": fs}}))
    ok, why = confinement(str(tree / "repo"), str(tree / "home"), cfg.all_roots,
                          cfg.patterns, config.guard_files())
    assert not ok and "denyWrite" in why, why


# --- the sandbox's placeholder at an absent ~/claude-env ----------------------------------------

def _file(home, mode=0o444, data=b"", links=1):
    p = claude_env.env_dir(home)
    with open(p, "wb") as f:
        f.write(data)
    for i in range(links - 1):
        os.link(p, p + f".link{i}")
    os.chmod(p, mode)
    return p


def test_an_empty_read_only_file_is_the_sandboxs_placeholder(tree, monkeypatch):
    home = _home()
    p = _file(home)
    assert claude_env.state(home) == "placeholder"
    monkeypatch.setattr(claude_env, "_env_home", lambda: home)
    monkeypatch.setattr(hidden, "arch", lambda: "x86_64")
    monkeypatch.setattr(claude_env, "_home_problem", lambda h: "")
    r = claude_env.preflight(home)
    assert r is not None and not r.ok, r
    assert "rm ~/claude-env" in r.text and "mv ~/claude-env" not in r.text, r.text
    assert "Claude Code" in r.text, r.text
    assert os.path.lexists(p)  # setup never removes it itself


@pytest.mark.parametrize("kind", ["writable", "one-byte", "second-link", "folder", "link"])
def test_anything_else_at_claude_env_stays_foreign(tree, kind):
    home = _home()
    env = claude_env.env_dir(home)
    if kind == "writable":
        _file(home, mode=0o644)
    elif kind == "one-byte":
        _file(home, data=b"x")
    elif kind == "second-link":
        _file(home, links=2)
    elif kind == "folder":
        os.mkdir(env)
    else:
        target = os.path.join(home, "elsewhere")
        _file(home)
        os.rename(env, target)
        os.symlink(target, env)
    assert claude_env.state(home) == "foreign"
