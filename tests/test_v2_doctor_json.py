"""`phiward doctor --json`, also the configuration report: one JSON object with stable fields,
the same exit status as the text doctor, no path or value from the user's data, "unknown" where
doctor cannot decide; and doctor's warning when the phiward plugin's version is not the
package's. Made-up trees only."""

import json
import os

import pytest

from helpers import protect, user_settings
from phiward import __version__, doctor

KEYS = {"schema", "kind", "exit", "versions", "config", "broker_config", "protected", "mode",
        "layers", "packs", "pinned_programs", "network_limit", "grants", "weakenings", "report",
        "steps", "platform", "machine", "mcp"}
MACHINE = {"mode_a", "socat", "gateway", "mode_b", "mode_b_inner", "launchers"}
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
    assert data["packs"] == {"builtin": ["clinical", "genomics"], "other": 0}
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
    # what does not read phiward's config stays known
    assert data["platform"] in ("linux", "macos", "other")
    assert set(data["machine"]) == MACHINE and isinstance(data["mcp"], dict), data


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
    assert data["mcp"] == {"servers": 1, "wrapped": 0, "remote": 0, "not_wrapped": 1,
                           "cannot_wrap": 0}
    assert any("phiward mcp wrap --all" in st for st in data["steps"]), data["steps"]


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


# --- a layer reads as on only when doctor confirms it works ---------------------------------

def _wired_by_plugin(tree, **extra):
    """phiward wired by its plugin, enabled in the user settings (plus `extra` there)."""
    _plugin(tree, __version__)
    user_settings(tree, dict({"enabledPlugins": {"phiward@phiward": True}}, **extra))


def _claude(monkeypatch, version=doctor.MENTIONS_MIN_VERSION):
    from phiward import claude_settings
    monkeypatch.setattr(claude_settings, "claude_version", lambda: version)


def test_a_wired_hook_with_no_problem_is_on(tree, home, monkeypatch, capsys):
    protect(tree, [], best_effort=False)
    _claude(monkeypatch)
    _wired_by_plugin(tree)
    _code, data = _json(monkeypatch, tree, capsys)
    assert data["layers"]["hook"] is True and data["mode"] == "A", data
    assert data["layers"]["plugin"] is True


def test_disable_all_hooks_is_not_an_on_hook(tree, home, monkeypatch, capsys):
    protect(tree, [], best_effort=False)
    _wired_by_plugin(tree, disableAllHooks=True)
    _code, data = _json(monkeypatch, tree, capsys)
    assert data["layers"]["hook"] == "problem" and data["mode"] == "problem", data
    assert data["layers"]["plugin"] == "problem"
    assert data["steps"][-1].startswith("run `phiward doctor`"), data["steps"]


def test_a_project_path_with_the_plugin_is_not_an_on_hook(tree, home, monkeypatch, capsys):
    protect(tree, [], best_effort=False)
    _wired_by_plugin(tree)
    proj = tree / "repo" / ".claude"
    proj.mkdir()
    (proj / "settings.json").write_text(json.dumps({"env": {"PATH": "/fake/bin"}}))
    _code, data = _json(monkeypatch, tree, capsys)
    assert data["layers"]["hook"] == "problem" and data["mode"] == "problem", data
    assert data["layers"]["plugin"] == "problem"


def test_file_mentions_off_needs_a_claude_code_that_knows_it(tree, home, monkeypatch, capsys):
    from phiward import claude_settings, install
    protect(tree, [], best_effort=False)
    user_settings(tree, {"env": {install.MENTIONS_OFF: "1"}})
    for version, want in (((2, 1, 200), False), ((2, 1, 297), False), (None, "unknown"),
                          (doctor.MENTIONS_MIN_VERSION, True)):
        monkeypatch.setattr(claude_settings, "claude_version", lambda v=version: v)
        _code, data = _json(monkeypatch, tree, capsys)
        assert data["layers"]["file_mentions_off"] == want, (version, data["layers"])
    user_settings(tree, {})
    _code, data = _json(monkeypatch, tree, capsys)
    assert data["layers"]["file_mentions_off"] is False


def test_plugin_on_with_an_unknown_version_is_on(tree, home, monkeypatch, capsys):
    protect(tree, [], best_effort=False)
    _claude(monkeypatch)
    _plugin(tree, "not-a-release")
    _code, data = _json(monkeypatch, tree, capsys)
    assert data["versions"]["plugin"] == "unknown"
    assert data["layers"]["plugin"] is True, data["layers"]


# --- the plugin step names what to do for each cause ----------------------------------------

def test_an_unreadable_settings_file_gets_the_settings_step(tree, home, monkeypatch, capsys):
    protect(tree, [], best_effort=False)
    _plugin(tree, "0.1.9")
    proj = tree / "repo" / ".claude"
    proj.mkdir()
    (proj / "settings.json").write_text("{not json")
    lines = _lines(tree)
    assert len(lines) == 1 and "cannot tell" in lines[0], lines
    assert "valid JSON" in lines[0] and "marketplace" not in lines[0], lines
    _code, data = _json(monkeypatch, tree, capsys)
    assert any("valid JSON" in s for s in data["steps"]), data["steps"]
    assert not any("marketplace" in s for s in data["steps"]), data["steps"]


def test_an_enabled_plugin_with_no_copy_gets_the_install_step(tree, home, monkeypatch, capsys):
    protect(tree, [], best_effort=False)
    user_settings(tree, {"enabledPlugins": {"phiward@phiward": True}})
    lines = _lines(tree)
    assert len(lines) == 1 and "no installed copy" in lines[0], lines
    assert "claude plugin install phiward@phiward" in lines[0]
    assert "marketplace remove" not in lines[0]
    _code, data = _json(monkeypatch, tree, capsys)
    assert any("claude plugin install phiward@phiward" in s and "marketplace remove" not in s
               for s in data["steps"]), data["steps"]


def test_a_project_pin_to_another_repo_is_not_this_release(tree):
    _plugin(tree, "0.1.9")
    proj = tree / "repo" / ".claude"
    proj.mkdir()
    (proj / "settings.json").write_text(json.dumps({"extraKnownMarketplaces": {"phiward": {
        "source": {"source": "github", "repo": "fake-fork/phiward",
                   "ref": f"v{__version__}"}}}}))
    lines = _lines(tree)
    assert len(lines) == 1 and "claude plugin update" not in lines[0].split("then")[0], lines
    assert "msk-access/phiward" in lines[0] and "fake-fork" not in lines[0], lines
    assert ".claude/settings.json" in lines[0]


def test_a_pin_in_the_local_file_names_that_file(tree):
    from phiward import claude_settings
    _plugin(tree, "0.1.9")
    local = claude_settings.local_file(str(tree / "repo"), str(tree / "home"))
    os.makedirs(os.path.dirname(local), exist_ok=True)
    with open(local, "w") as fh:
        json.dump({"extraKnownMarketplaces": {"phiward": {"source": {
            "source": "github", "repo": "msk-access/phiward", "ref": "v0.1.9"}}}}, fh)
    lines = _lines(tree)
    assert len(lines) == 1 and "settings.local.json" in lines[0], lines


def test_doctor_that_cannot_finish_keeps_versions_and_report_objects(tree, home, monkeypatch,
                                                                     capsys):
    def boom(*_a, **_k):
        raise OSError("made-up failure")
    monkeypatch.setattr(doctor, "main", boom)
    assert doctor.json_main() == 1
    data = json.loads(capsys.readouterr().out)
    assert set(data) == KEYS and data["config"] == "unknown"
    assert data["platform"] == data["machine"] == data["mcp"] == "unknown"
    assert data["versions"] == {"phiward": __version__, "plugin": "unknown",
                                "claude_code": "unknown"}
    assert data["report"] == dict.fromkeys(("problems", "warnings", "notes", "folded"),
                                           "unknown")


def test_an_enabled_plugin_with_no_copy_is_not_an_on_hook(tree, home, monkeypatch, capsys):
    protect(tree, [], best_effort=False)
    user_settings(tree, {"enabledPlugins": {"phiward@phiward": True}})
    _code, data = _json(monkeypatch, tree, capsys)
    assert data["layers"]["hook"] == "problem" and data["mode"] == "problem", data
    assert data["layers"]["plugin"] == "problem"


def test_a_claude_code_without_on_failure_is_not_an_on_hook(tree, home, monkeypatch, capsys):
    from phiward import claude_settings
    protect(tree, [], best_effort=False)
    _wired_by_plugin(tree)
    for version, want in (((2, 1, 200), "problem"), (None, "unknown"),
                          (doctor.MENTIONS_PROBLEM_BELOW, True)):
        monkeypatch.setattr(claude_settings, "claude_version", lambda v=version: v)
        _code, data = _json(monkeypatch, tree, capsys)
        assert data["layers"]["hook"] == want, (version, data["layers"])
        assert data["mode"] == {True: "A"}.get(want, want)


def test_a_pin_from_another_source_gets_a_step_that_clears(tree):
    _plugin(tree, "0.1.9")
    proj = tree / "repo" / ".claude"
    proj.mkdir()
    (proj / "settings.json").write_text(json.dumps({"extraKnownMarketplaces": {"phiward": {
        "source": {"source": "git", "url": "https://fake-host-4421.example/fork.git",
                   "ref": "v0.1.9"}}}}))
    lines = _lines(tree)
    assert len(lines) == 1 and '"source": "github"' in lines[0], lines
    assert "fake-host" not in lines[0]


def test_a_pin_names_the_repo_in_any_case(tree):
    _plugin(tree, "0.1.9")
    proj = tree / "repo" / ".claude"
    proj.mkdir()
    (proj / "settings.json").write_text(json.dumps({"extraKnownMarketplaces": {"phiward": {
        "source": {"source": "github", "repo": "MSK-Access/phiward",
                   "ref": f"v{__version__}"}}}}))
    lines = _lines(tree)
    assert len(lines) == 1 and "claude plugin update phiward@phiward" in lines[0], lines
    assert "extraKnownMarketplaces" not in lines[0]


# --- the configuration report's fields: MCP wrapping, pinned programs, what the machine can do --

BARE = {"command": "npx", "args": ["-y", "fake-mcp-prog"]}
HERE = {"type": "http", "url": "http://127.0.0.1:9/mcp"}
REMOTE = {"type": "http", "url": "https://fake-host-4421.example/mcp"}


def _mcp_tree(tree, monkeypatch):
    b = tree / "bin"
    b.mkdir(exist_ok=True)
    (b / "phiward").write_text("#!/bin/sh\n")
    (b / "phiward").chmod(0o755)
    monkeypatch.setenv("PATH", f"{b}:{os.environ.get('PATH', '')}")
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    protect(tree, [], best_effort=False)


def _launched(tree, eid):
    return {"command": str(tree / "bin" / "phiward"),
            "args": ["launch", "--entry", eid, "--", "npx", "srv"]}


def _servers(tree, user, local=None, project=None):
    data = {"mcpServers": user}
    if local is not None:
        data["projects"] = {str(tree / "repo"): {"mcpServers": local}}
    (tree / "home" / ".claude.json").write_text(json.dumps(data))
    if project is not None:
        (tree / "repo" / ".mcp.json").write_text(json.dumps({"mcpServers": project}))


@pytest.mark.parametrize("kind, want", [
    ("wrapped", {"wrapped": 1}),
    ("remote", {"remote": 1}),
    ("bare", {"not_wrapped": 1}),
    ("here", {"cannot_wrap": 1}),
    ("copied", {"not_wrapped": 2}),  # two entries share one id: `wrap` gives each its own
    ("one name, wrapped and bare", {"not_wrapped": 1}),  # user and local scope: one name
    ("one name, remote and bare", {"not_wrapped": 1}),
    ("runner", {"cannot_wrap": 1}),  # starts phiward through another program
    ("changed", {"cannot_wrap": 1}),  # its `cwd` changes what runs
    ("malformed", {"cannot_wrap": 1}),  # its `launch` has no `--` and a program after it
    ("not an object", {}),  # no server phiward can read: nothing to count
])
def test_mcp_counts_each_kind_once(tree, home, monkeypatch, capsys, kind, want):
    _mcp_tree(tree, monkeypatch)
    w = _launched(tree, "00000000000000c1")
    if kind == "wrapped":
        _servers(tree, {"fake-srv-1": w})
    elif kind == "remote":
        _servers(tree, {"fake-srv-1": REMOTE})
    elif kind == "bare":
        _servers(tree, {"fake-srv-1": BARE})
    elif kind == "here":
        _servers(tree, {"fake-srv-1": HERE})
    elif kind == "copied":
        _servers(tree, {"fake-srv-1": w, "fake-srv-2": dict(w)})
    elif kind == "one name, wrapped and bare":
        _servers(tree, {"fake-srv-1": w}, local={"fake-srv-1": BARE})
    elif kind == "one name, remote and bare":
        _servers(tree, {"fake-srv-1": REMOTE}, local={"fake-srv-1": BARE})
    elif kind == "runner":
        _servers(tree, {"fake-srv-1": {"command": "uvx", "args": [
            "phiward", "launch", "--entry", "00000000000000c1", "--", "npx", "srv"]}})
    elif kind == "changed":
        _servers(tree, {"fake-srv-1": dict(w, cwd=str(tree / "repo"))})
    elif kind == "malformed":
        _servers(tree, {"fake-srv-1": {"command": "phiward", "args": ["launch"]}})
    else:
        _servers(tree, {"fake-srv-1": "fake-mcp-prog"})
    _code, out = _doctor(monkeypatch, tree, capsys, "--json")
    assert "fake-srv" not in out and "fake-host" not in out and "fake-mcp-prog" not in out
    mcp = json.loads(out)["mcp"]
    counts = dict.fromkeys(("wrapped", "remote", "not_wrapped", "cannot_wrap"), 0)
    counts.update(want)
    assert mcp == dict(counts, servers=sum(counts.values())), mcp


def test_an_mcp_file_that_cannot_be_read_is_unknown(tree, home, monkeypatch, capsys):
    _mcp_tree(tree, monkeypatch)
    _servers(tree, {"fake-srv-1": _launched(tree, "00000000000000c1")})
    (tree / "repo" / ".mcp.json").write_text('{"mcpServers": {"fake-srv-2": ')
    _code, data = _json(monkeypatch, tree, capsys)
    assert data["mcp"] == "unknown", data["mcp"]


def _pins(text):
    from phiward import pin
    with open(pin.pins_path(), "w") as fh:
        fh.write(text)


def _approved(records):
    return "[programs]\napproved = " + json.dumps(records) + "\n"


@pytest.mark.parametrize("bad", ["own", "another node's", "the file from before",
                                 "not a node's file", "an editor's backup", "the folder",
                                 "the folder, a link to nowhere", "own, derived is text",
                                 "own, a misspelt table", "own, a relative folder",
                                 "own, pinned is not a table", "own, a link to a plain file"])
def test_a_pins_file_that_cannot_be_read_is_reported_and_stops_the_broker(tree, home, monkeypatch,
                                                                         capsys, bad):
    # every node's pinned folders protect this node, so a pins file that cannot be read changes
    # the broker's fingerprint and makes the config unusable: the guards refuse rather than run
    # without the folders it pins, and doctor --show-paths names it. Only this node's own file
    # makes its approvals unknown (none are taken from the file from before instead). Another
    # name in pinned/ is never read, so it blocks nothing: doctor names it. (The config was
    # usable before, without that file's folders; the fourth case was counted as unreadable.)
    from phiward import broker, config, pin
    protect(tree, [], best_effort=False)
    monkeypatch.setattr(pin, "node_name", lambda: "fake-node1.example")
    rec = f"{'a' * 64}  {tree}/FAKE-PT-0001/bin/fake-prog"
    _pins(_approved([rec]))
    os.makedirs(pin.pins_folder(), exist_ok=True)
    other = os.path.join(pin.pins_folder(), "fake-node2.example.toml")
    for f in (pin.node_file(), other):
        with open(f, "w") as fh:
            fh.write(_approved([rec]))
    running = broker.config_print()
    target = {"own": pin.node_file(), "another node's": other, "the file from before":
              pin.pins_path(), "not a node's file": os.path.join(pin.pins_folder(), "Node 3.toml"),
              "an editor's backup": pin.node_file() + "~"}
    # a file, or a link to nowhere, in place of the folder: it cannot be listed (the link was
    # taken for no folder at all, so every node's folders were dropped with no refusal)
    target["the folder"] = target["the folder, a link to nowhere"] = pin.pins_folder()
    for case in ("derived is text", "a misspelt table", "a relative folder",
                 "pinned is not a table", "a link to a plain file"):
        target["own, " + case] = pin.node_file()
    # a list by hand that pins nothing (the recovery says to write one) is never taken for none
    shape = {"own, derived is text": '[pinned]\nderived = "/FAKE/x"\n\n',
             "own, a misspelt table": '[pined]\nderived = ["/FAKE/x"]\n\n',
             "own, a relative folder": '[pinned]\nderived = ["FAKE/x"]\n\n',
             # [pinned] given as a value, not a table: read_pins gave [] and refused, never raised
             "own, pinned is not a table": 'pinned = "/FAKE/x"\n\n'}
    stray = bad in ("not a node's file", "an editor's backup")
    folder = bad.startswith("the folder")
    if folder:
        import shutil
        shutil.rmtree(target[bad])
    if bad == "the folder, a link to nowhere":
        os.symlink(str(tree / "nowhere"), target[bad])
    elif bad == "own, a link to a plain file":
        os.remove(target[bad])  # read: a link is never followed there, whatever it leads to
        (tree / "FAKE-pins.toml").write_text(_approved([rec]))
        os.symlink(str(tree / "FAKE-pins.toml"), target[bad])
    elif bad in shape:
        with open(target[bad], "w") as fh:
            fh.write(shape[bad] + _approved([rec]))
    else:
        with open(target[bad], "w") as fh:
            fh.write(_approved([rec]) if stray else "[[[\n")
    assert (broker.config_print() == running) == stray
    problem = config.load(str(tree / "repo")).problem
    if stray:
        assert problem == "" and pin.pins_state() == "ok", problem
    else:
        assert "pins file" in problem and "phiward doctor" in problem, problem
        assert "remove" not in problem, problem
        # never "an empty file" for the folder: that would drop every node's pins
        assert ("empty file" in problem) == (not folder), problem
        if not folder:  # repair first; an empty file only after that, then a pin on its node
            assert problem.index("repair") < problem.index("empty file"), problem
            assert "`phiward pin` on its node" in problem, problem
            assert "by hand" in problem, problem  # pin adds back only what it finds
            # the file from before belongs to no node: the advice says so for it alone
            assert ("pinned.toml" in problem) == (bad == "the file from before"), problem
        assert "repo config" not in problem, problem
        _code, data = _json(monkeypatch, tree, capsys)
        assert data["config"] == "problem", data  # (it reported pins "unreadable" before)
        assert pin.pins_state() == "unreadable"
    assert pin.read_approved() == ([] if bad.startswith("own") or folder else [rec])
    if not stray:  # a prompt is blocked, and the reason does not blame the repo config
        from phiward import promptscan
        verdict = promptscan.prompt_verdict("hello", config.load(str(tree / "repo")),
                                            str(tree / "repo"))
        assert verdict[0] and "repo config" not in str(verdict), verdict
    import io

    class Tty(io.StringIO):
        def isatty(self):
            return True
    monkeypatch.setattr("sys.stdin", Tty())  # --show-paths runs only in the operator's terminal
    _code, text = _doctor(monkeypatch, tree, capsys, "--show-paths")
    said = "not a node's pins file, never read" if stray else "cannot be read"
    assert f"{said}: {target[bad]}" in text, text
    why = {"own, a link to a plain file": "a link"}.get(bad, "[pinned] derived" if bad in shape
                                                        else "")
    assert why in text.split(f"{said}: {target[bad]}", 1)[1].split("\n", 1)[0], text


def test_the_pinned_fingerprint_follows_the_approved_list(tree, home, monkeypatch, capsys):
    protect(tree, [], best_effort=False)
    prog = f"{tree}/FAKE-PT-0001/bin/fake-prog"
    a, b = f"{'a' * 64}  {prog}-a", f"{'b' * 64}  {prog}-b"
    missing = f"missing  {prog}-c"

    def report():
        _code, out = _doctor(monkeypatch, tree, capsys, "--json")
        assert "FAKE-PT" not in out and str(tree) not in out
        return json.loads(out)["pinned_programs"]
    got = report()  # no pins file
    assert got["pins"] == "none" and got["approved"] == 0 and got["fingerprint"] is None, got
    _pins(_approved([a, b, missing]))
    got = report()
    assert got["approved"] == 2, got  # records with a content hash only
    first = got["fingerprint"]
    assert isinstance(first, str) and first.startswith("sha256:") and len(first) == 71, first
    _pins(_approved([missing, b, a]))
    assert report()["fingerprint"] == first  # the order does not matter
    _pins(_approved([a.replace("a" * 64, "c" * 64), b, missing]))
    assert report()["fingerprint"] not in (first, None)  # one record changed
    _pins(_approved([a, b, missing, a]))
    got = report()
    assert got["fingerprint"] == first and got["approved"] == 2, got  # a duplicate counts once
    _pins(_approved([f"{a}\n{b}", missing]))
    assert report()["fingerprint"] != first  # a record with a line break is one record
    _pins(_approved([missing]))
    got = report()
    assert got["approved"] == 0 and isinstance(got["fingerprint"], str), got  # a list, not empty
    for bad in (f'[programs]\napproved = "{a}"\n', f'[programs]\napproved = ["{a}", 7]\n',
                "programs = 1\n"):
        _pins(bad)
        got = report()
        assert got["approved"] == got["fingerprint"] == "unknown", (bad, got)
        assert got["pins"] != "unknown" and got["listed"] == "any", (bad, got)  # known still
    _pins("[programs\napproved = [")
    # a pins file that cannot be read makes the config unusable: the field is unknown (it
    # reported pins "unreadable" and unknown approvals before)
    assert report() == "unknown"


def _row(part, answer):
    from phiward import machine
    return machine.Row(part, answer, f"made-up text in {PATHLIKE}", f"step: rm {PATHLIKE}")


PATHLIKE = "/fake/FAKE-PT-0001/bwrap"


def test_machine_answers_come_from_the_machine_rows(tree, home, monkeypatch, capsys):
    from phiward import machine, wholetool
    protect(tree, [], best_effort=False)
    seen = {}

    def mode_b(gw, la):
        seen["rows"] = (gw.answer, la.answer)
        return _row(machine.MODE_B, "yes")
    monkeypatch.setattr(machine, "mode_a", lambda *a, **k: _row(machine.MODE_A, "no"))
    monkeypatch.setattr(machine, "socat", lambda *a, **k: _row(machine.SOCAT, "unknown"))
    monkeypatch.setattr(machine, "gateway", lambda: _row(machine.GATEWAY, "yes"))
    monkeypatch.setattr(machine, "launchers", lambda: _row(machine.LAUNCHERS, "yes"))
    monkeypatch.setattr(machine, "mode_b", mode_b)
    monkeypatch.setattr(wholetool, "landlock_abi", lambda: wholetool.UNIX_ABI - 1)
    _code, out = _doctor(monkeypatch, tree, capsys, "--json")
    assert "FAKE-PT" not in out and "made-up text" not in out
    data = json.loads(out)
    assert data["machine"] == {"mode_a": "no", "socat": "unknown", "gateway": "yes",
                               "mode_b": "yes", "mode_b_inner": True, "launchers": "yes"}
    assert seen["rows"] == ("yes", "yes")  # Mode B's row is judged from the same rows
    assert data["platform"] in ("linux", "macos", "other")

    # a row that does not exist here is null; a part that fails is unknown, that part alone
    def boom(*_a, **_k):
        raise OSError("made-up failure")
    monkeypatch.setattr(machine, "mode_a", lambda *a, **k: None)
    monkeypatch.setattr(machine, "mode_b", lambda *a, **k: None)
    monkeypatch.setattr(machine, "socat", boom)
    _code, data = _json(monkeypatch, tree, capsys)
    assert data["machine"] == {"mode_a": None, "socat": "unknown", "gateway": "yes",
                               "mode_b": None, "mode_b_inner": None, "launchers": "yes"}


def test_a_pins_link_that_leads_nowhere_is_unreadable_not_none(tree, home, monkeypatch, capsys):
    from phiward import pin
    protect(tree, [], best_effort=False)
    os.symlink(str(tree / "nowhere" / "pinned.toml"), pin.pins_path())
    # the config cannot be used then (this test read pins "unreadable" in the field before)
    _code, data = _json(monkeypatch, tree, capsys)
    assert data["config"] == "problem" and data["pinned_programs"] == "unknown", data
    assert pin.pins_state() == "unreadable"


def test_an_mcp_file_that_is_a_fifo_does_not_hold_doctor(tree, home, monkeypatch, capsys):
    import threading
    from pathlib import Path
    Path(os.environ["PHIWARD_CONFIG"]).write_text("[protected_paths\n")  # a config problem too
    fifo = tree / "repo" / ".mcp.json"
    os.mkfifo(str(fifo))
    done = []
    t = threading.Thread(target=lambda: done.append(_doctor(monkeypatch, tree, capsys, "--json")),
                         daemon=True)
    t.start()
    t.join(20)
    in_time = bool(done)
    if not in_time:  # let a blocked open go, so the test ends
        fd = os.open(str(fifo), os.O_WRONLY | os.O_NONBLOCK)
        os.close(fd)
        t.join(5)
    assert in_time, "doctor --json waited on the .mcp.json FIFO"
    data = json.loads(done[0][1])
    assert data["config"] == "problem" and data["mcp"] == "unknown", data


@pytest.mark.parametrize("why", ["a path through a file", "a folder that cannot be read"])
def test_a_pins_file_that_cannot_be_looked_at_is_unreadable(tree, home, monkeypatch, capsys,
                                                            why):
    from phiward import pin
    protect(tree, [], best_effort=False)
    (tree / "a-file").write_text("")  # lstat of a path below it fails, but not as "missing"
    where = str(tree / "a-file" / "pinned.toml")
    monkeypatch.setattr(pin, "pins_path", lambda *a, **k: where)
    if why == "a folder that cannot be read":  # as for mode 000, also when the tests run as root
        lstat = os.lstat

        def denied(path, *a, **k):
            if os.fspath(path) == where:
                raise PermissionError(13, "made-up: permission denied", where)
            return lstat(path, *a, **k)
        monkeypatch.setattr(os, "lstat", denied)
    # a pins file that cannot be read makes the config unusable, so its fields are unknown
    # (this test read them in "pinned_programs" before: pins "unreadable", approvals unknown)
    _code, data = _json(monkeypatch, tree, capsys)
    assert data["config"] == "problem" and data["pinned_programs"] == "unknown", data
    assert pin.pins_state() == "unreadable"
