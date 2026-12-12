"""`~/claude-env` (the bubblewrap and socat `phiward setup` makes, with their env) is protected
like phiward's own files (`config.sandbox_denied`): the wiring's `denyWrite`, in the user file,
the local file and the committed project file, and its Edit deny rules hold the whole folder.
Also before setup makes it: the folder is protected from the first session on, so nothing but
setup puts it there. The shell counts as confined only when the sandbox denies it. Made-up trees
only."""

import json
import os

import pytest

from phiward import claude_env, config, install
from helpers import confinement, protect


def _home():
    return os.environ["HOME"]


def _expand(entries, home):
    return [os.path.join(home, x[2:]) if x.startswith("~/") else x for x in entries]


def _make_env(home):
    """A made-up ~/claude-env as setup leaves it, with setup's record."""
    env = claude_env.env_dir(home)
    os.makedirs(os.path.join(env, "sandbox-bin"))
    os.makedirs(os.path.join(env, "env", "bin"))
    for p in (os.path.join(env, "sandbox-bin", "bwrap"), os.path.join(env, "env", "bin", "socat")):
        with open(p, "w") as f:
            f.write("#!/bin/sh\n")
        os.chmod(p, 0o755)
    text = "0" * 64 + "  sandbox-bin/bwrap\n"
    os.makedirs(os.path.dirname(claude_env.record_for(home, text)), exist_ok=True)
    with open(claude_env.record_for(home, text), "w") as f:
        f.write(text)
    return env


@pytest.mark.parametrize("made", [True, False], ids=["made", "not-made-yet"])
def test_the_wiring_protects_the_claude_env_folder(tree, made):
    home = _home()
    env = claude_env.env_dir(home)
    if made:
        _make_env(home)
    assert os.path.isdir(env) is made
    cfg = config.load(str(tree / "repo"))
    user = install.wiring(cfg)
    assert env in _expand(user["sandbox"]["filesystem"]["denyWrite"], home)
    rules = user["permissions"]["deny"]
    assert "Edit(~/claude-env)" in rules and "Edit(~/claude-env/**)" in rules, rules
    local = install.local_wiring(cfg, str(tree / "repo"))
    assert env in _expand(local["sandbox"]["filesystem"]["denyWrite"], home)
    project = install.wiring(cfg, project=True)["sandbox"]["filesystem"]["denyWrite"]
    assert "~/claude-env" in project


def test_a_sandbox_that_does_not_deny_the_claude_env_folder_is_not_confined(tree):
    protect(tree, [], best_effort=False)
    _make_env(_home())
    cfg = config.load(str(tree / "repo"))
    fs = install.wiring(cfg)["sandbox"]["filesystem"]
    fs = dict(fs, denyWrite=[x for x in fs["denyWrite"]
                             if not x.rstrip("/").endswith("claude-env")])
    s = tree / "home" / ".claude" / "settings.json"
    s.parent.mkdir(parents=True, exist_ok=True)
    s.write_text(json.dumps({"sandbox": {"enabled": True, "failIfUnavailable": True,
                                         "allowUnsandboxedCommands": False, "filesystem": fs}}))
    ok, why = confinement(str(tree / "repo"), str(tree / "home"), cfg.all_roots,
                          cfg.patterns, config.guard_files())
    assert not ok and "denyWrite" in why, why


def test_an_allowwrite_by_the_real_path_of_a_linked_home_reopens_it(tree, monkeypatch):
    link = tree / "homelink"
    os.symlink(str(tree / "home"), str(link))
    monkeypatch.setenv("HOME", str(link))
    cfg = protect(tree, [], best_effort=False)
    _make_env(str(link))
    s = tree / "home" / ".claude" / "settings.json"
    s.parent.mkdir(parents=True, exist_ok=True)
    s.write_text(json.dumps(install.wiring(cfg)))

    def confined():
        return confinement(str(tree / "repo"), str(link), cfg.all_roots, cfg.patterns,
                           config.guard_files())
    ok, why = confined()
    assert ok, why
    p = tree / "repo" / ".claude" / "settings.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    for base in (str(link), os.path.realpath(str(tree / "home"))):
        entry = os.path.join(base, "claude-env", "sandbox-bin")
        p.write_text(json.dumps({"sandbox": {"filesystem": {"allowWrite": [entry]}}}))
        ok, why = confined()
        assert not ok and "claude-env" in why, (entry, why)
