"""setup keeps only the @genomics programs it finds, and the plugin's note when nothing is set up.

Setup's real-data choice used to write `["@genomics"]` whatever this machine has, and doctor
then warned about each program the broker could not find. Setup now looks each program of the
pack up on the PATH the broker searches (phiward's own safe-path rule, not a bare lookup),
keeps those it finds, and says in one line which it left out. It never writes an empty list,
which would mean any program: with none found it keeps `@genomics` and names the step.

With the plugin installed (its hooks get CLAUDE_PLUGIN_ROOT) and no phiward config at all, the
session note says, in one line, that phiward is not set up and to type /phiward:setup. With a
config, the note is as before.

Made-up trees and programs only.
"""

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from phiward import config, pin, setup_cmd
from helpers import stub_wiring

SRC = str(Path(__file__).resolve().parents[1] / "src")
PACK = config.COMMAND_PRESETS["genomics"]


def _bin(home, names, name="tools"):
    """A folder of made-up programs (each a tiny script) under the test's home folder."""
    b = home / name / "bin"
    b.mkdir(parents=True, exist_ok=True)
    for n in names:
        p = b / n
        p.write_text("#!/bin/sh\nexit 0\n")
        p.chmod(0o755)
    os.chmod(b, 0o755)
    os.chmod(b.parent, 0o755)
    return b


@pytest.fixture
def mac(tree, home, monkeypatch):
    """setup as on macOS (no machine rows), with the pin step and the wiring stubbed."""
    monkeypatch.setattr(sys, "platform", "darwin")
    stub_wiring(monkeypatch)  # never the real install
    monkeypatch.setattr(pin, "describe", lambda cfg, env, records=None: [])
    monkeypatch.setattr(pin, "write_pins", lambda cfg, env=None, approve=True, programs=None, **k: None)
    return home


def _dialogue(home, answers, cfg_text=""):
    path = home / ".config" / "phiward" / "config.toml"
    if cfg_text:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(cfg_text)
    out = io.StringIO()
    ask = setup_cmd.Ask(io.StringIO("\n".join(answers) + "\n"), out)
    try:
        setup_cmd.dialogue(ask, str(path), str(home), dict(os.environ))
    except EOFError:
        pass
    return out.getvalue(), path


def _real_data(home):
    """Choice 1: one root, Enter for the results and scripts folders, no network limit, no
    identifier rules, no HPC, write."""
    return ["1", str(home.parent / "phi"), "", "", "", "n", "1", "n", "y", "y", "n"]


def _commands(path):
    cfg = config.load(str(path.parent), env=dict(os.environ, PHIWARD_CONFIG=str(path)))
    assert not cfg.problem, cfg.problem
    return cfg.command_lists


# --- U2: the programs setup keeps ----------------------------------------------------------------

def test_setup_keeps_only_the_programs_it_finds_and_names_the_rest(mac, monkeypatch):
    b = _bin(mac, ["wc", "ls"])
    monkeypatch.setenv("PATH", str(b))
    text, path = _dialogue(mac, _real_data(mac))
    assert "Written:" in text, text
    assert _commands(path) == [["wc", "ls"]], text  # in the pack's order
    assert "Left out of @genomics" in text and "samtools" in text, text
    flat = " ".join(text.split())  # setup wraps its text at 80 columns
    assert "the broker will not run them" in flat and "Now: wc, ls" in text, text


def test_setup_keeps_the_pack_name_when_every_program_is_found(mac, monkeypatch):
    b = _bin(mac, PACK)
    monkeypatch.setenv("PATH", str(b))
    text, path = _dialogue(mac, _real_data(mac))
    assert _commands(path) == [["@genomics"]], text
    assert "Left out" not in text, text


def test_with_none_found_setup_keeps_the_closed_list_and_names_the_step(mac, monkeypatch):
    b = _bin(mac, [])
    monkeypatch.setenv("PATH", str(b))
    text, path = _dialogue(mac, _real_data(mac))
    assert _commands(path) == [["@genomics"]], text  # never [] (any program)
    assert "None of @genomics" in text and "phiward doctor" in text, text


def test_an_existing_program_list_is_kept(mac, tree, monkeypatch):
    b = _bin(mac, ["wc"])
    monkeypatch.setenv("PATH", str(b))
    cfg = '[protected_paths]\nroots = ["%s"]\n[broker]\ncommands = ["FAKE-tool"]\n' % (tree / "phi")
    text, path = _dialogue(mac, ["1", "", "", "", "", "n", "1", "n", "y", "y", "n"],
                             cfg_text=cfg)  # keep the roots, add none
    assert "Written:" in text, text
    assert _commands(path) == [["FAKE-tool"]], text
    assert "Left out" not in text, text


@pytest.mark.parametrize("mode", [0o775, 0o757])  # a group member, or any account, can write it
def test_a_program_in_a_folder_others_can_write_is_not_found(mac, monkeypatch, mode):
    good = _bin(mac, ["wc"])
    shared = _bin(mac, ["ls"], name="shared")
    os.chmod(shared, mode)
    monkeypatch.setenv("PATH", f"{good}:{shared}")
    text, path = _dialogue(mac, _real_data(mac))
    assert _commands(path) == [["wc"]], text
    assert "Left out of @genomics" in text, text


def test_the_no_gateway_path_also_keeps_only_what_it_finds(tree, home, monkeypatch):
    from test_v2_setup_rows import _rows
    monkeypatch.setattr(sys, "platform", "linux")
    stub_wiring(monkeypatch)  # never the real install
    _rows(monkeypatch, gateway="no")
    b = _bin(home, ["wc"])
    monkeypatch.setenv("PATH", str(b))
    text, path = _dialogue(home, ["1", str(tree / "phi"), "", "n", "1", "y"])
    assert _commands(path) == [["wc"]], text
    assert "Left out of @genomics" in text, text


def _no_gateway_linux(home, monkeypatch, names):
    from test_v2_setup_rows import _rows
    monkeypatch.setattr(sys, "platform", "linux")
    stub_wiring(monkeypatch)  # never the real install
    _rows(monkeypatch, gateway="no")
    monkeypatch.setenv("PATH", str(_bin(home, names)))


def test_choice_3_without_the_gateway_still_writes_a_closed_list(tree, home, monkeypatch):
    # the programs question is skipped; a new config must not mean "any program" on another
    # node of the same home where the gateway runs
    _no_gateway_linux(home, monkeypatch, ["wc"])
    text, path = _dialogue(home, ["3", str(tree / "phi"), "", "", "n", "1", "y"])
    assert "Written:" in text, text
    assert _commands(path) == [["wc"]], text
    assert "Left out of @genomics" in text, text


def test_choice_3_without_the_gateway_keeps_an_existing_list(tree, home, monkeypatch):
    _no_gateway_linux(home, monkeypatch, ["wc"])
    cfg = '[protected_paths]\nroots = ["%s"]\n[broker]\ncommands = ["FAKE-tool"]\n' % (tree / "phi")
    text, path = _dialogue(home, ["n", "3", "", "", "n", "1", "y"], cfg_text=cfg)
    assert _commands(path) == [["FAKE-tool"]], text


# --- U3: the plugin's note with no config --------------------------------------------------------

def _note(cwd, env):
    r = subprocess.run([sys.executable, "-m", "phiward", "session-note", "claude"],
                       input=json.dumps({"cwd": str(cwd), "hook_event_name": "SessionStart"}),
                       capture_output=True, text=True, env=dict(env, PYTHONPATH=SRC))
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout) if r.stdout else {}


def _no_config(tree, monkeypatch):
    monkeypatch.delenv("PHIWARD_CONFIG", raising=False)
    monkeypatch.setenv("HOME", str(tree / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tree / "home" / ".config"))
    assert not os.path.lexists(config.user_config_path())


def test_the_plugin_note_says_not_set_up_with_no_config(tree, monkeypatch):
    _no_config(tree, monkeypatch)
    out = _note(tree / "repo", dict(os.environ, CLAUDE_PLUGIN_ROOT=str(tree / "FAKE-plugin")))
    assert "/phiward:setup" in out.get("systemMessage", ""), out
    assert "not set up" in out["hookSpecificOutput"]["additionalContext"], out


def test_without_the_plugin_no_config_says_nothing_new(tree, monkeypatch):
    _no_config(tree, monkeypatch)
    env = dict(os.environ)
    env.pop("CLAUDE_PLUGIN_ROOT", None)
    assert "/phiward:setup" not in json.dumps(_note(tree / "repo", env))


def test_with_a_config_the_plugin_note_is_unchanged(tree):
    env = dict(os.environ, CLAUDE_PLUGIN_ROOT=str(tree / "FAKE-plugin"))
    base = dict(os.environ)
    base.pop("CLAUDE_PLUGIN_ROOT", None)
    out = _note(tree / "repo", env)
    assert "/phiward:setup" not in json.dumps(out)
    assert out == _note(tree / "repo", base)


def test_a_config_without_roots_is_set_up(tree, monkeypatch):
    p = tree / "FAKE-empty.toml"
    p.write_text("[broker]\nnet = false\n")
    monkeypatch.setenv("PHIWARD_CONFIG", str(p))
    out = _note(tree / "repo", dict(os.environ, CLAUDE_PLUGIN_ROOT=str(tree / "FAKE-plugin")))
    assert "/phiward:setup" not in json.dumps(out)


def test_the_running_brokers_path_decides(mac, monkeypatch):
    from phiward import broker
    b = _bin(mac, ["wc"])
    other = _bin(mac, ["ls"], name="other")
    monkeypatch.setenv("PATH", str(other))  # this terminal has ls; the broker that runs has wc
    monkeypatch.setattr(broker, "_serving", lambda spool: ("here", {"path_written": str(b)}))
    text, path = _dialogue(mac, _real_data(mac))
    assert _commands(path) == [["wc"]], text


def test_a_project_config_does_not_hide_the_note(tree, monkeypatch):
    _no_config(tree, monkeypatch)
    (tree / "repo" / ".phiward.toml").write_text("[broker]\nnet = false\n")
    out = _note(tree / "repo", dict(os.environ, CLAUDE_PLUGIN_ROOT=str(tree / "FAKE-plugin")))
    assert "/phiward:setup" in out.get("systemMessage", ""), out


def test_a_user_config_that_cannot_be_read_gets_no_not_set_up_line(tree, monkeypatch):
    _no_config(tree, monkeypatch)
    p = Path(config.user_config_path())
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("[protected_paths\n")  # does not parse
    out = _note(tree / "repo", dict(os.environ, CLAUDE_PLUGIN_ROOT=str(tree / "FAKE-plugin")))
    assert "/phiward:setup" not in json.dumps(out)


def test_a_lookup_that_fails_keeps_the_closed_list(mac, monkeypatch):
    def boom(name):
        raise OSError("FAKE")
    monkeypatch.setattr(setup_cmd, "pack_programs", boom)
    text, path = _dialogue(mac, _real_data(mac))
    assert _commands(path) == [["@genomics"]], text
    assert "Could not look up the @genomics programs" in text, text


def test_a_project_config_with_roots_does_not_hide_the_note(tree, monkeypatch):
    # a cloned repo's .phiward.toml is not this computer's set-up: only the user config is
    _no_config(tree, monkeypatch)
    (tree / "repo" / ".phiward.toml").write_text(
        '[protected_paths]\nroots = ["%s"]\n' % (tree / "phi"))
    out = _note(tree / "repo", dict(os.environ, CLAUDE_PLUGIN_ROOT=str(tree / "FAKE-plugin")))
    assert "/phiward:setup" in out.get("systemMessage", ""), out
    assert str(tree / "phi") not in json.dumps(out), out  # the note never names a path
