"""The two reasons the hook layer is not on that `doctor --json` gives (an enabled plugin with no
installed copy; a Claude Code older than 2.1.295, with no `onFailure`) are also given by the
text doctor and by `doctor --headless`, each with one step. Made-up trees only."""


import os

from helpers import protect, user_settings
from phiward import claude_settings, doctor
from test_v2_doctor_json import _doctor, _json, _plugin
from phiward import __version__

NO_COPY = "has no installed copy"
OLD = "no `onFailure`"


def _version(monkeypatch, v):
    monkeypatch.setattr(claude_settings, "claude_version", lambda: v)


def _headless(tree):
    return doctor.headless_problems(str(tree / "repo"), str(tree / "home"))


def _no_copy(tree):
    protect(tree, [], best_effort=False)
    user_settings(tree, {"enabledPlugins": {"phiward@phiward": True}})


def _old_claude(tree, monkeypatch):
    protect(tree, [], best_effort=False)
    _plugin(tree, __version__)
    _version(monkeypatch, (2, 1, 200))


def test_text_warns_when_the_plugin_has_no_installed_copy(tree, home, monkeypatch, capsys):
    _no_copy(tree)
    _version(monkeypatch, doctor.MENTIONS_MIN_VERSION)
    _code, out = _doctor(monkeypatch, tree, capsys)
    lines = [ln for ln in out.splitlines() if NO_COPY in ln]
    assert len(lines) == 1 and lines[0].startswith("WARNING:"), out  # said once
    assert "hooks do not run" in lines[0], lines
    assert out.count("claude plugin install phiward@phiward") == 1, out
    _code, data = _json(monkeypatch, tree, capsys)
    assert data["report"]["warnings"] == sum("WARNING:" in ln for ln in out.splitlines())
    assert "claude plugin install phiward@phiward" in lines[0], lines


def test_headless_lists_a_plugin_with_no_installed_copy(tree, home, monkeypatch):
    _no_copy(tree)
    _version(monkeypatch, doctor.MENTIONS_MIN_VERSION)
    probs = [p for p in _headless(tree) if "hooks do not run" in p]
    assert len(probs) == 1 and "claude plugin install phiward@phiward" in probs[0], probs


def test_text_warns_when_claude_code_has_no_on_failure(tree, home, monkeypatch, capsys):
    _old_claude(tree, monkeypatch)
    _code, out = _doctor(monkeypatch, tree, capsys)
    lines = [ln for ln in out.splitlines() if OLD in ln]
    assert len(lines) == 1 and lines[0].startswith("WARNING:"), out
    assert "2.1.200" in lines[0] and "2.1.295" in lines[0] and "update Claude Code" in lines[0]


def test_headless_lists_a_claude_code_with_no_on_failure(tree, home, monkeypatch):
    _old_claude(tree, monkeypatch)
    probs = [p for p in _headless(tree) if OLD in p]
    assert len(probs) == 1 and "update Claude Code" in probs[0], probs


def test_json_gives_the_same_step_as_text_and_headless(tree, home, monkeypatch, capsys):
    _old_claude(tree, monkeypatch)
    step = doctor.hook_layer_warnings(str(tree / "repo"), str(tree / "home"))[0][1]
    _code, data = _json(monkeypatch, tree, capsys)
    assert data["layers"]["hook"] == "problem" and step in data["steps"], data["steps"]
    _code, out = _doctor(monkeypatch, tree, capsys)
    assert step in out
    assert any(step in p for p in _headless(tree))


def test_nothing_to_say_with_a_copy_and_a_new_enough_claude_code(tree, home, monkeypatch, capsys):
    protect(tree, [], best_effort=False)
    _plugin(tree, __version__)
    for v in (doctor.MENTIONS_PROBLEM_BELOW, None):  # an unreadable version is not a warning
        _version(monkeypatch, v)
        assert doctor.hook_layer_warnings(str(tree / "repo"), str(tree / "home")) == []
        _code, out = _doctor(monkeypatch, tree, capsys)
        assert OLD not in out and NO_COPY not in out, out
        assert not [p for p in _headless(tree) if OLD in p or "hooks do not run" in p]


def test_a_plugin_that_is_off_says_nothing(tree, home, monkeypatch):
    protect(tree, [], best_effort=False)
    user_settings(tree, {"enabledPlugins": {"phiward@phiward": False}})
    _version(monkeypatch, doctor.MENTIONS_MIN_VERSION)
    assert doctor.hook_layer_warnings(str(tree / "repo"), str(tree / "home")) == []


def test_json_gives_no_hook_step_when_the_config_cannot_be_used(tree, home, monkeypatch, capsys):
    _version(monkeypatch, (2, 1, 200))
    open(os.environ["PHIWARD_CONFIG"], "w").write("[protected_paths\n")  # not valid TOML
    _code, data = _json(monkeypatch, tree, capsys)
    assert data["config"] == "problem" and doctor.ONFAILURE_STEP not in data["steps"], data
