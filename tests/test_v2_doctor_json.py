"""`phiward doctor --json`: one JSON object with stable fields, the same exit status as the text
doctor, no path or value from the user's data, "unknown" where doctor cannot decide; and doctor's
warning when the phiward plugin's version is not the package's. Made-up trees only."""

import json
import os

from helpers import protect, user_settings
from phiward import __version__, doctor

KEYS = {"schema", "kind", "exit", "versions", "config", "protected", "mode", "layers", "packs",
        "pinned_programs", "network_limit", "grants", "weakenings", "report", "steps"}
SERVER = "fake-srv-9137"
HOST = "fake-host-4421.example"


def _doctor(monkeypatch, tree, capsys, *args):
    monkeypatch.chdir(tree / "repo")
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    code = doctor.main(list(args))
    return code, capsys.readouterr().out


def _json(monkeypatch, tree, capsys):
    code, out = _doctor(monkeypatch, tree, capsys, "--json")
    return code, json.loads(out)


def test_one_object_with_every_field_and_the_text_exit(tree, home, monkeypatch, capsys):
    protect(tree, [], best_effort=False)
    text_code, _ = _doctor(monkeypatch, tree, capsys)
    code, data = _json(monkeypatch, tree, capsys)
    assert set(data) == KEYS, sorted(data)
    assert data["schema"] == 1 and data["kind"] == "doctor"
    assert code == text_code == data["exit"]
    assert data["config"] == "ok" and data["protected"] == {"roots": 1, "patterns": 0}
    assert data["versions"]["phiward"] == __version__
    assert data["mode"] == "none" and data["layers"]["hook"] is False
    assert data["packs"] == {"builtin": ["genomics"], "other": 0}
    assert all(isinstance(s, str) and "\n" not in s for s in data["steps"]), data["steps"]
    assert "phiward install claude --user --write" in data["steps"][0], data["steps"]
    assert data["pinned_programs"]["listed"] == "any"
    assert data["pinned_programs"]["found_not_pinned"] == "unknown"  # no pins file yet
    assert data["report"]["warnings"] >= 1 and data["report"]["folded"] is True


def test_a_config_problem_is_exit_1_and_the_rest_unknown(tree, home, monkeypatch, capsys):
    from pathlib import Path
    Path(os.environ["PHIWARD_CONFIG"]).write_text("[protected_paths\n")
    text_code, _ = _doctor(monkeypatch, tree, capsys)
    code, data = _json(monkeypatch, tree, capsys)
    assert code == text_code == data["exit"] == 1
    assert data["config"] == "problem"
    for k in ("protected", "mode", "layers", "packs", "pinned_programs", "network_limit",
              "grants", "weakenings"):
        assert data[k] == "unknown", (k, data[k])


def test_no_protected_paths_keeps_the_text_exit(tree, home, monkeypatch, capsys):
    from pathlib import Path
    Path(os.environ["PHIWARD_CONFIG"]).write_text("[protected_paths]\nroots = []\n")
    text_code, _ = _doctor(monkeypatch, tree, capsys)
    code, data = _json(monkeypatch, tree, capsys)
    assert code == text_code == data["exit"]
    assert data["config"] == "no_protected_paths"
    assert any("phiward setup" in s for s in data["steps"]), data["steps"]


def test_no_path_or_name_from_the_users_data(tree, home, monkeypatch, capsys):
    protect(tree, [f"{tree}/runs/*/panel"], best_effort=False)
    with open(os.environ["PHIWARD_CONFIG"], "a") as fh:
        fh.write(f'[broker]\nwrite_to = ["{tree}/pub"]\n')
    (tree / "home" / ".claude.json").write_text(json.dumps(
        {"mcpServers": {SERVER: {"command": "fake-mcp-prog"}}}))
    user_settings(tree, {"sandbox": {"enabled": True, "network": {
        "strictAllowlist": True, "allowedDomains": [HOST]}}})
    _code, text = _doctor(monkeypatch, tree, capsys)
    assert SERVER in text and HOST in text  # the text doctor names them: the test has teeth
    _code, out = _doctor(monkeypatch, tree, capsys, "--json")
    for value in (str(tree), SERVER, HOST, "FAKE-PT", "fake-mcp-prog", "pub"):
        assert value not in out, value
    data = json.loads(out)
    assert data["network_limit"] == {"shell": "allowlist", "hosts": 1, "configured": False}
    assert data["grants"]["write_to"] == 1


def test_a_field_doctor_cannot_decide_is_unknown(tree, home, monkeypatch, capsys):
    protect(tree, [], best_effort=False)

    def boom(*_a, **_k):
        raise OSError("made-up failure")
    # a field only the JSON reads: that field alone, the exit doctor's
    text_code, _ = _doctor(monkeypatch, tree, capsys)
    monkeypatch.setattr(doctor, "_builtin_packs", boom)
    code, data = _json(monkeypatch, tree, capsys)
    assert data["packs"] == "unknown" and code == text_code == data["exit"]
    assert data["protected"] == {"roots": 1, "patterns": 0}
    # a check the text doctor makes too: doctor fails (exit 1), and every field says unknown
    monkeypatch.setattr(doctor, "_network_state", boom)
    code, data = _json(monkeypatch, tree, capsys)
    assert set(data) == KEYS and code == data["exit"] == 1
    assert data["network_limit"] == data["mode"] == "unknown"


def test_json_with_another_option_is_a_usage_error(tree, home, monkeypatch, capsys):
    protect(tree, [], best_effort=False)
    for other in ("--verbose", "--headless", "--show-paths"):
        code, _ = _doctor(monkeypatch, tree, capsys, "--json", other)
        assert code == 2, other


def _plugin(tree, version, enabled=True, project_path=None):
    """A made-up install of the phiward plugin at `version`, enabled in the user settings (made
    for the project `project_path` only, when given)."""
    cache = tree / "home" / ".claude" / "plugins" / "cache" / "phiward" / "phiward" / "x"
    (cache / ".claude-plugin").mkdir(parents=True)
    (cache / ".claude-plugin" / "plugin.json").write_text(json.dumps(
        {"name": "phiward", "version": version}))
    (tree / "home" / ".claude" / "plugins" / "installed_plugins.json").write_text(json.dumps(
        {"version": 2, "plugins": {"phiward@phiward": [
            dict({"scope": "project" if project_path else "user", "installPath": str(cache),
                  "version": version},
                 **({"projectPath": str(project_path)} if project_path else {}))]}}))
    user_settings(tree, {"enabledPlugins": {"phiward@phiward": enabled}})


def _lines(tree):
    return doctor.plugin_version_lines(str(tree / "repo"), str(tree / "home"))


def test_the_same_version_says_nothing(tree):
    _plugin(tree, __version__)
    assert _lines(tree) == []


def test_another_version_warns_with_the_step(tree):
    _plugin(tree, "0.1.9")
    lines = _lines(tree)
    assert len(lines) == 1 and lines[0].startswith("WARNING:"), lines
    assert "0.1.9" in lines[0] and __version__ in lines[0]
    assert f"claude plugin marketplace add msk-access/phiward#v{__version__}" in lines[0]


def test_a_version_with_other_text_is_not_printed(tree):
    _plugin(tree, "0.2.0b2 FAKE-PT-0001")
    lines = _lines(tree)
    assert len(lines) == 1 and "cannot tell" in lines[0], lines
    assert "FAKE-PT" not in lines[0]


def test_a_plugin_that_is_off_says_nothing(tree):
    _plugin(tree, "0.1.9", enabled=False)
    assert _lines(tree) == []


def test_doctor_and_json_show_the_plugin_version(tree, home, monkeypatch, capsys):
    protect(tree, [], best_effort=False)
    _plugin(tree, "0.1.9")
    _code, text = _doctor(monkeypatch, tree, capsys)
    assert any(ln.startswith("WARNING:") and "0.1.9" in ln for ln in text.splitlines()), text
    _code, data = _json(monkeypatch, tree, capsys)
    assert data["versions"]["plugin"] == "0.1.9"
    assert any(f"#v{__version__}" in s for s in data["steps"]), data["steps"]


def test_a_project_ref_gets_the_project_step(tree):
    _plugin(tree, "0.1.9")
    proj = tree / "repo" / ".claude"
    proj.mkdir()
    (proj / "settings.json").write_text(json.dumps({"extraKnownMarketplaces": {"phiward": {
        "source": {"source": "github", "repo": "msk-access/phiward", "ref": "v0.1.9"}}}}))
    lines = _lines(tree)
    assert len(lines) == 1 and "extraKnownMarketplaces" in lines[0], lines
    assert f"v{__version__}" in lines[0] and "marketplace remove" not in lines[0]


def test_an_unreadable_settings_file_cannot_tell(tree, home, monkeypatch, capsys):
    protect(tree, [], best_effort=False)
    _plugin(tree, "0.1.9")
    (tree / "home" / ".claude" / "settings.json").write_text("{not json")
    lines = _lines(tree)
    assert len(lines) == 1 and "cannot tell" in lines[0], lines
    _code, data = _json(monkeypatch, tree, capsys)
    assert data["versions"]["plugin"] == "unknown" and data["layers"]["plugin"] == "unknown"


def test_unreadable_user_settings_are_unknown_not_off(tree, home, monkeypatch, capsys):
    protect(tree, [], best_effort=False)
    (tree / "home" / ".claude").mkdir(parents=True, exist_ok=True)
    (tree / "home" / ".claude" / "settings.json").write_text("{not json")
    _code, data = _json(monkeypatch, tree, capsys)
    for got in (data["layers"]["hook"], data["layers"]["isolated_hook"], data["mode"],
                data["layers"]["file_mentions_off"], data["layers"]["shell_sandboxed"],
                data["network_limit"]):
        assert got == "unknown", data
    assert not any("phiward install claude" in s for s in data["steps"]), data["steps"]


def test_a_project_that_pins_this_release_gets_the_update_step(tree):
    _plugin(tree, "0.1.9")
    proj = tree / "repo" / ".claude"
    proj.mkdir()
    (proj / "settings.json").write_text(json.dumps({"extraKnownMarketplaces": {"phiward": {
        "source": {"source": "github", "repo": "msk-access/phiward",
                   "ref": f"v{__version__}"}}}}))
    lines = _lines(tree)
    assert len(lines) == 1 and "marketplace remove" not in lines[0], lines
    assert "claude plugin update phiward@phiward" in lines[0]


def test_text_and_json_read_the_same_project(tree, home, monkeypatch, capsys):
    # no protected paths: the text doctor stops early, and still reads the project the JSON reads
    from pathlib import Path
    Path(os.environ["PHIWARD_CONFIG"]).write_text("[protected_paths]\nroots = []\n")
    other = tree / "other"
    other.mkdir()
    _plugin(tree, "0.1.9", project_path=other)
    monkeypatch.chdir(tree / "repo")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(other))
    doctor.main([])
    text = capsys.readouterr().out
    doctor.main(["--json"])
    data = json.loads(capsys.readouterr().out)
    assert data["versions"]["plugin"] == "0.1.9"
    assert any(ln.startswith("WARNING:") and "0.1.9" in ln for ln in text.splitlines()), text
