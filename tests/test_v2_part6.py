"""Part 6: read blocking outside the project (`--block-outside-reads`), each setting from the
Claude Code version that knows it. Made-up trees only; the real `claude` never runs."""

import json
import sys

import pytest

from phiward import claude_settings, config, doctor, install, nameindex, shellmask
from helpers import Tty

BLOCK = claude_settings.VERSION_BLOCK_READS
PROMPTS = claude_settings.VERSION_DENY_PROMPTS


@pytest.mark.parametrize("version,want", [
    (None, {}), ((2, 1, 200), {}),
    (BLOCK, {"blockReadsOutsideWorkingDirectories": True}),
    (PROMPTS, {"blockReadsOutsideWorkingDirectories": True, "denyInsteadOfPrompting": True})])
def test_the_wiring_sets_what_this_claude_code_knows(tree, version, want):
    perms = install.wiring(config.load(str(tree / "repo")), version=version,
                           block_reads=True)["permissions"]
    assert {k: v for k, v in perms.items() if k != "deny"} == want


def test_the_settings_are_off_unless_asked_and_merged_when_asked(tree):
    cfg = config.load(str(tree / "repo"))
    plain = install.wiring(cfg, version=PROMPTS)
    assert set(plain["permissions"]) == {"deny"}
    merged = install.merge({"permissions": {"allow": ["Bash(ls)"]}},
                           install.wiring(cfg, version=PROMPTS, block_reads=True))
    assert merged["permissions"]["blockReadsOutsideWorkingDirectories"] is True
    assert merged["permissions"]["denyInsteadOfPrompting"] is True
    assert merged["permissions"]["allow"] == ["Bash(ls)"]


def test_with_it_the_sandbox_can_still_read_what_masks_shell_output(tree, home, monkeypatch):
    """The option hides the home folder from shell commands too, and each one starts through
    phiward's file: without these every command fails."""
    real = home / "py" / "3.12.1"
    (real / "bin").mkdir(parents=True)
    (real / "bin" / "python3").write_text("")
    (home / "py" / "3.12").symlink_to(real)
    (home / "tool" / "bin").mkdir(parents=True)
    (home / "tool" / "bin" / "python").symlink_to(home / "py" / "3.12" / "bin" / "python3")
    for k, v in (("executable", home / "tool" / "bin" / "python"), ("prefix", home / "tool"),
                 ("base_prefix", home / "py" / "3.12")):
        monkeypatch.setattr(sys, k, str(v))
    pack = home / "site" / "pack.toml"  # a pack file of the operator's own
    pack.parent.mkdir()
    pack.write_text("[pack]\nname = 'site'\nidentifiers = ['ZZ-\\d+ => <SITEID>']\n")
    user = config.user_config_path()
    with open(user, "a") as fh:
        fh.write(f'[sanitize]\npacks = ["genomics", "{pack}"]\n')
    cfg = config.load(str(tree / "repo"))
    asked = install.wiring(cfg, version=PROMPTS, block_reads=True)["sandbox"]["filesystem"]
    allowed = [str(home / x[2:]) if x.startswith("~/") else x for x in asked["allowRead"]]
    for need in (shellmask.launcher_path(), nameindex._file(cfg), user, pack,
                 shellmask.__file__, home / "tool" / "bin" / "python", home / "py" / "3.12",
                 real / "bin" / "python3"):
        assert any(str(need).startswith(a + "/") or str(need) == a for a in allowed), (need, allowed)
    assert str(home) not in allowed
    # without the option too: the settings may hide the home folder already
    assert install.wiring(cfg, version=PROMPTS)["sandbox"]["filesystem"]["allowRead"] == asked["allowRead"]


@pytest.mark.parametrize("argv,version", [(["--project"], PROMPTS), ([], None), ([], (2, 1, 200))])
def test_install_refuses_where_it_cannot_hold(tree, monkeypatch, capsys, argv, version):
    monkeypatch.setattr(claude_settings, "claude_version", lambda: version)
    monkeypatch.setattr(sys, "stdin", Tty())
    monkeypatch.chdir(tree / "repo")
    assert install.main(["claude", "--block-outside-reads", "--write", "--yes"] + argv) == 2
    assert "--block-outside-reads" in capsys.readouterr().err


def test_doctor_reports_read_blocking(tree, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tree / "home"))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tree / "repo"))
    monkeypatch.chdir(tree / "repo")
    user = tree / "home" / ".claude" / "settings.json"
    user.parent.mkdir(parents=True, exist_ok=True)
    user.write_text(json.dumps({"permissions": {"blockReadsOutsideWorkingDirectories": True}}))
    doctor.main([])
    assert "read blocking outside the project: blockReadsOutsideWorkingDirectories" in \
        capsys.readouterr().out
