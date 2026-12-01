"""setup's socat row and its offer (PR 6d).

Claude Code's sandbox on Linux needs socat as well as bubblewrap; with failIfUnavailable it does
not start without it. setup's first screen has a "socat" row: is there a socat on the PATH Mode
A's row reads? When Mode A is "yes" and socat is "no", setup offers to make `~/claude-env` with
socat only, then the PATH line, as the fix of Mode A does (one code path). When Mode A is "no",
that fix holds socat already: no second offer. "unknown" offers nothing. The row only picks a
message.

Made-up trees and stub rows only. The Linux tests patch `sys.platform`, so they run on a Mac too.
"""

import io
import json
import os
import sys

import pytest

from phiward import claude_env, claude_settings, config, hidden, machine, setup_cmd


def never(*a, **k):
    raise AssertionError(f"ran {a}")


@pytest.fixture
def lin(tree, home, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(hidden, "_platform", lambda: ("linux", "x86_64"))  # an x86_64 node
    monkeypatch.setattr(setup_cmd, "wire", lambda b="": True)  # never the real install
    monkeypatch.setattr(claude_settings, "MANAGED", [str(tree / "FAKE-etc" / "managed.json")])
    monkeypatch.setattr(claude_env, "account_home", lambda: str(home))
    return home


def _exe(folder, name="socat"):
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / name
    f.write_text("#!/bin/sh\nexit 0\n")
    f.chmod(0o755)
    return f


def _rows(monkeypatch, mode_a="yes", socat="no"):
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: machine.Row(
        machine.MODE_A, mode_a, "FAKE-mode-a", machine.NO_STEP if mode_a == "no" else ""))
    monkeypatch.setattr(machine, "socat", lambda p, h, a: machine.Row(
        machine.SOCAT, socat, "FAKE-socat", ""))
    monkeypatch.setattr(machine, "gateway", lambda: machine.Row(machine.GATEWAY, "yes", "", ""))
    monkeypatch.setattr(machine, "mode_b", lambda g, la: machine.Row(machine.MODE_B, "yes", "",
                                                                     ""))
    monkeypatch.setattr(machine, "launchers", lambda: machine.Row(machine.LAUNCHERS, "yes", "",
                                                                  ""))


def _dialogue(home, answers):
    out = io.StringIO()
    ask = setup_cmd.Ask(io.StringIO("\n".join(answers) + "\n"), out)
    try:
        setup_cmd.dialogue(ask, str(home / ".config" / "phiward" / "config.toml"), str(home),
                           dict(os.environ))
    except EOFError:
        pass
    return out.getvalue()


# --- the row ------------------------------------------------------------------------------------

def test_the_row_finds_socat_on_the_path_mode_a_reads(lin, tree, monkeypatch):
    sb = tree / "FAKE-bin"
    found = _exe(sb)
    settings = lin / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"env": {"PATH": f"{sb}:/usr/bin:/bin"}}))
    monkeypatch.setenv("PATH", "/FAKE-nowhere")  # the settings PATH comes first, as Mode A's
    row = machine.socat("", str(lin), "yes")
    assert row.answer == "yes" and str(found) in row.text, row


def test_no_socat_is_no_and_the_step_follows_mode_a(lin, tree, monkeypatch):
    monkeypatch.setenv("PATH", str(tree / "FAKE-empty"))
    row = machine.socat("", str(lin), "yes")
    assert row.answer == "no" and row.step == machine.SOCAT_STEP, row
    # Mode A no: its fix holds socat; unknown: setup offers nothing, so the step names none
    assert machine.socat("", str(lin), "no").step == machine.SOCAT_FIX_STEP
    for a in ("unknown", None):
        step = machine.socat("", str(lin), a).step
        assert step == machine.SOCAT_SELF_STEP and "setup" not in step, step


def test_a_relative_path_entry_is_not_where_claude_code_looks(lin, tree, monkeypatch):
    _exe(tree / "repo")
    monkeypatch.chdir(tree / "repo")
    monkeypatch.setenv("PATH", "FAKE-rel")  # no absolute entry at all
    assert machine.socat("", str(lin), "yes").answer == "no"
    monkeypatch.setenv("PATH", ":.:FAKE-rel")
    assert machine.socat("", str(lin), "yes").answer == "no"


def test_managed_socat_path_is_unknown(lin, tree, monkeypatch):
    m = tree / "FAKE-etc" / "managed.json"
    m.parent.mkdir()
    m.write_text(json.dumps({"sandbox": {"socatPath": "/FAKE/socat"}}))
    monkeypatch.setenv("PATH", str(tree / "FAKE-empty"))
    row = machine.socat("", str(lin), "yes")
    assert row.answer == "unknown" and "socatPath" in row.text and row.step, row


def test_the_row_is_unknown_when_it_cannot_look(lin, monkeypatch):
    def boom(*a):
        raise OSError("FAKE")
    monkeypatch.setattr(claude_settings, "sandbox_paths", boom)
    row = machine.socat("", str(lin), "yes")
    assert row.answer == "unknown" and row.step == config.DOCTOR_STEP, row


def test_no_row_off_linux(monkeypatch, tree):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert machine.socat("", str(tree / "home"), "yes") is None


def test_the_steps_are_for_the_operator():
    assert machine.SOCAT_STEP.startswith("the operator runs `phiward setup`")
    for step in (machine.SOCAT_FIX_STEP, machine.SOCAT_SELF_STEP):
        assert "the operator" in step or "Mode A" in step, step
        assert not step.lower().startswith(("install", "run ")), step


# --- the screen and the offer -------------------------------------------------------------------

def test_the_screen_shows_socat_after_mode_a(lin, monkeypatch):
    _rows(monkeypatch, socat="yes")
    text = _dialogue(lin, [])
    assert text.index(machine.MODE_A) < text.index("FAKE-socat") < text.index(machine.GATEWAY)


def _stub_make(monkeypatch, made):
    monkeypatch.setattr(claude_env, "make", lambda h, only_socat=False: made.append(
        (h, only_socat)) or claude_env.Result(True, "Made FAKE"))
    monkeypatch.setattr(claude_env, "add_path_line", lambda h, sh, env=None: (True, "FAKE-line"))


def test_mode_a_yes_and_no_socat_offers_socat_only(lin, monkeypatch):
    _rows(monkeypatch)
    made = []
    _stub_make(monkeypatch, made)
    text = _dialogue(lin, ["y", "y"])
    assert "Add socat now?" in text and "Fix it now?" not in text, text
    assert made == [(str(lin), True)], made
    assert "FAKE-line" in text and setup_cmd._FIXED == [claude_env.sandbox_bin(str(lin))]
    assert setup_cmd._MADE == [True]


def test_a_no_to_the_socat_offer_makes_nothing(lin, monkeypatch):
    _rows(monkeypatch)
    monkeypatch.setattr(claude_env, "make", never)
    text = _dialogue(lin, ["n"])
    assert "Add socat now?" in text and "How will you use phiward?" in text, text


def test_mode_a_no_gets_only_the_full_fix(lin, monkeypatch):
    _rows(monkeypatch, mode_a="no")
    made = []
    _stub_make(monkeypatch, made)
    text = _dialogue(lin, ["y", "y"])
    assert "Fix it now?" in text and "Add socat now?" not in text, text
    assert made == [(str(lin), False)], made


@pytest.mark.parametrize("mode_a,socat", [("unknown", "no"), ("yes", "yes"),
                                          ("yes", "unknown")])
def test_no_socat_offer_otherwise(lin, monkeypatch, mode_a, socat):
    _rows(monkeypatch, mode_a=mode_a, socat=socat)
    monkeypatch.setattr(claude_env, "make", never)
    assert "Add socat now?" not in _dialogue(lin, [])


def test_a_managed_file_that_cannot_be_read_is_unknown(lin, tree, monkeypatch):
    m = tree / "FAKE-etc" / "managed.json"
    m.parent.mkdir()
    m.write_text("{bad")  # it may name a socat: phiward cannot tell
    monkeypatch.setenv("PATH", str(tree / "FAKE-empty"))
    row = machine.socat("", str(lin), "yes")
    assert row.answer == "unknown" and str(m) in row.text, row
