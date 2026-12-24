"""The rename from agent-guards to phiward (v0.2.0b1). The betas also installed the old command;
0.2.0 does not. An old copy may still be on the machine, so the checks that refuse or protect the
program cover both names, and nothing trusts the old one; the old config files are refused, never
ignored."""

import os
import re
from pathlib import Path

import pytest

from phiward import config, gateway, hidden, mcp_config
from helpers import installed_site


@pytest.mark.parametrize("cmd", [
    "agent-guards setup", "/opt/bin/agent-guards carryover accept 1", "python -m agent_guards pin",
    "phiward setup", "x; agent-guards pin add /p",
])
def test_operator_commands_are_found_under_both_names(cmd):
    assert gateway.is_operator_command(cmd)


def test_only_the_new_name_is_a_gateway_call():
    assert gateway.parse_call("phiward run -- wc -l f") is not None
    # the old name is not a gateway call: it is judged like any command (fails closed)
    assert gateway.parse_call("agent-guards run -- wc -l f") is None


def test_an_old_repo_config_is_refused(tree):
    (tree / "repo" / ".agent-guards.toml").write_text('[paths]\nroots = ["/x"]\n')
    cfg = config.load(str(tree / "repo"))
    assert ".phiward.toml" in cfg.problem


def test_an_old_user_config_is_refused(tree, monkeypatch):
    xdg = tree / "xdg"
    (xdg / "agent-guards").mkdir(parents=True)
    (xdg / "agent-guards" / "config.toml").write_text("")
    env = dict(os.environ, XDG_CONFIG_HOME=str(xdg))
    env.pop("PHIWARD_CONFIG", None)
    cfg = config.load(str(tree / "repo"), env)
    assert "~/.config/phiward" in cfg.problem


def test_sessions_cannot_read_the_old_state_folder():
    assert ".agent-guards" in hidden.CREDENTIALS


def test_phiward_is_the_only_command_installed():
    text = (Path(__file__).parent.parent / "pyproject.toml").read_text(encoding="utf-8")
    scripts = re.search(r"^\[project\.scripts\]\n(.*?)^\[", text, re.M | re.S)
    assert re.findall(r"^([\w-]+) *=", scripts.group(1), re.M) == ["phiward"]


@pytest.mark.parametrize("recorded", [True, False])
def test_the_old_command_is_not_the_launcher(tree, monkeypatch, recorded):
    # a server entry that starts an old copy does not count as wrapped, whether the install
    # record names the launcher or PATH does (a source checkout); its program is still known, so
    # `wrap` writes it again with phiward
    from phiward import selfcheck
    record, pkg, exe = installed_site(tree, scripts=("phiward", "agent-guards"))
    old = os.path.join(os.path.dirname(exe), "agent-guards")
    got = selfcheck.launcher_scripts(record, pkg) if recorded else None
    monkeypatch.setattr(selfcheck, "launcher_scripts", lambda *a, **k: got)
    monkeypatch.setenv("PATH", os.path.dirname(exe))
    mcp_config._launcher_exes.cache_clear()
    args = ["launch", "--entry", "00000000000000c1", "--", "npx", "-y", "some-server"]
    assert mcp_config.entry_state({"command": exe, "args": args}) == "wrapped"
    assert mcp_config.entry_state({"command": old, "args": args}) == "bare"
    assert "not the installed launcher" in mcp_config.launcher_problem(
        {"command": old, "args": args})
    mcp_config._launcher_exes.cache_clear()


def test_an_old_command_left_on_path_is_a_guard_file(tree):
    bin_ = tree / "bin"
    bin_.mkdir()
    for n in ("phiward", "agent-guards"):
        (bin_ / n).write_text("#!/bin/sh\n")
        os.chmod(bin_ / n, 0o755)
    files = config.guard_files(dict(os.environ, PATH=str(bin_)))
    assert str(bin_ / "agent-guards") in files and str(bin_ / "phiward") in files
