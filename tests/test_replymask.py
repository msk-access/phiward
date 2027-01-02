"""What the Grep and Glob tools and an MCP server give back is masked before it is sent
(replymask.py, a PostToolUse hook). The shapes are those of Claude Code 2.1.327. An error reply goes
through a small plugin (replymod.py), run here in node with a stand-in for Claude Code. Made-up values only."""

import copy
import io
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from phiward import cli, config, doctor, install, replymask, replymod, sanitize, wholetool
from helpers import Tty, protect, user_settings

MRN, SHOWN = "case MRN: 99900012, seen", "case MRN: <MRNID>, seen"
BLOCK = {"type": "text", "text": MRN}
IMAGE = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}}
REPLIES = [  # (tool, its reply, the reply as sent)
    ("Grep", {"mode": "content", "numFiles": 0, "filenames": [], "content": f"2:{MRN}\n9:x", "numLines": 2},
     {"mode": "content", "numFiles": 0, "filenames": [], "content": f"2:{SHOWN}\n9:x", "numLines": 2}),
    ("Grep", {"mode": "files_with_matches", "filenames": ["a.py", "FAKE-PT-0001.txt"], "numFiles": 2},
     {"mode": "files_with_matches", "filenames": ["a.py", "<ENTRY>.txt"], "numFiles": 2}),
    ("Glob", {"filenames": ["FAKE-PT-0001.txt"], "numFiles": 1}, {"filenames": ["<ENTRY>.txt"], "numFiles": 1}),
    ("mcp__notes__lookup", [BLOCK, IMAGE], [dict(BLOCK, text=SHOWN), IMAGE]),
    ("mcp__notes__lookup", '{"mrn":"99900012","n":3}', '{"mrn":"<MRNID>","n":3}'),
    ("mcp__notes__query", "mrn,patient_name\r\n99900012,Jane Example\r\n", "mrn,patient_name\r\n<MRNID>,<NAME>\r\n"),
    ("mcp__notes__query", "0      Example\r\n1    Sampleton\r\nName: last_name, dtype: object",
     "0      <NAME>\r\n1    <NAME>\r\nName: last_name, dtype: object"),
    ("ReadMcpResourceTool", {"contents": [{"uri": "note://1", "mimeType": "text/plain", "text": MRN}]},
     {"contents": [{"uri": "note://1", "mimeType": "text/plain", "text": SHOWN}]}),
    # a text in JSON (what a tool that returns a text sends) has lines and tables of its own; numbers stay
    ("mcp__notes__list", '{"result": "last_name,n\\nExample,2\\n","n": 1.50}',
     '{"result": "last_name,n\\n<NAME>,2\\n","n": 1.50}'),
    ("mcp__notes__list", '[{"by": "bot"}, {"by": "Jos\\u00e9 Mu\\u00f1oz"}, {"by": "Zo\\u00eb"}]',
     '[{"by": "bot"}, {"by": "<NAME>"}, {"by": "Zo\\u00eb"}]'),
    # an answer with fields (`structuredContent`) comes as its JSON text, on one line: records, and a table as lists
    ("mcp__db__query", '{"patients":[{"mrn":99900012,"patient_name":"Jane Example","dob":"1950-01-02"}],"n":1}',
     '{"patients":[{"mrn":<MRNID>,"patient_name":"<NAME>","dob":"<DATE>"}],"n":1}'),
    ("mcp__db__query", '{"columns":["mrn","patient_name","n"],"rows":[[99900012,"Jane Example",3],[99912345,"Omar Sampleton",4]]}',
     '{"columns":["mrn","patient_name","n"],"rows":[[<MRNID>,"<NAME>",3],[<MRNID>,"<NAME>",4]]}'),
    ("Grep", {"mode": "content", "content": "v.csv:1:last_name,n\nv.csv:2:Example,2"},
     {"mode": "content", "content": "v.csv:1:last_name,n\nv.csv:2:<NAME>,2"}),
]


@pytest.fixture(params=[["hook", "claude"], ["hook", "claude", "--launched"]], ids=["hook", "launched"])
def reply(request, tree, monkeypatch):
    """reply(tool, value): what the hook puts in its place, or None when it leaves it."""
    protect(tree, [])
    (tree / "phi" / "FAKE-PT-0001").mkdir()
    (tree / "phi" / "names.txt").write_text("José Muñoz\n", encoding="utf-8")
    with open(os.environ["PHIWARD_CONFIG"], "a") as fh:
        fh.write(f'[sanitize]\nnames_from = ["{tree}/phi/names.txt"]\n')
    if "--launched" in request.param:  # as `launch` sets it: the fast hook answers
        monkeypatch.setenv("PHIWARD_HOOK_ROOTS", json.dumps([str(tree / "phi")]))

    def call(tool, value, **inp):
        payload = {"hook_event_name": "PostToolUse", "cwd": str(tree / "repo"), "permission_mode": "default",
                   "tool_name": tool, "tool_input": inp, "tool_response": copy.deepcopy(value)}
        out = io.StringIO()
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
        monkeypatch.setattr(sys, "stdout", out)
        assert cli.main(request.param) == 0
        if not out.getvalue():
            return None
        got = json.loads(out.getvalue())["hookSpecificOutput"]
        assert got["hookEventName"] == "PostToolUse"
        return got["updatedToolOutput"]
    return call


@pytest.mark.parametrize("tool,value,shown", REPLIES)
def test_an_identifier_in_a_reply_is_masked_and_the_shape_kept(reply, tool, value, shown):
    assert reply(tool, value) == shown
    assert reply(tool, shown) is None  # nothing to mask: the reply stays as it is


def test_a_row_that_grep_finds_is_read_under_the_header_of_its_file(reply, tree):
    (tree / "repo" / "v.csv").write_text("last_name,n\nExample,99900012\n")
    for content, inp in (("v.csv:2:Example,99900012", {}), ("2:Example,99900012", {"path": str(tree / "repo" / "v.csv")}),
                         ("v.csv-2-Example,99900012", {"path": "."}), ("Example,99900012", {"path": "v.csv"})):
        got = reply("Grep", {"mode": "content", "content": content}, pattern="x", **inp)
        assert got == {"mode": "content", "content": content.replace("Example", "<NAME>")}
    f = tree / "elsewhere" / "v.csv"  # an absolute path before the line
    f.parent.mkdir()
    f.write_text("last_name,n\nExample,99900012\n")
    for mark in ("{}:2:", "{}:", "{}-2-"):
        got = reply("Grep", {"mode": "content", "content": mark.format(f) + "Example,99900012"}, pattern="x", path=str(f.parent))
        assert got["content"].endswith("<NAME>,99900012")
    for inp in ({"path": str(f), "tail": 1}, {"paths": ["w.csv", str(f)]}, {"files": [{"path": str(f), "tail": 1}]},  # a file server of MCP
                {"command": f"tail -n 1 {f}"}, {"uri": f"file://{f}"}, {"uri": f"file://{f.parent}/%76.csv"}):
        assert reply("mcp__files__read_text", "Example,99900012", **inp) == "<NAME>,99900012"


def test_the_files_that_a_search_finds_are_not_all_read(reply, tree):
    for i in range(6000):
        f = tree / "repo" / f"p{i % 100}" / f"m{i}.py"
        f.parent.mkdir(exist_ok=True)
        f.write_text(f"import os, sys, m{i}\n" + "x = 1, 2, 3\n" * 200)
    for tool, inp in (("Glob", {"pattern": "**/*.py"}), ("Grep", {"pattern": "x", "glob": "**/*.py"})):
        began = time.monotonic()
        reply(tool, {"filenames": ["p1/m1.py"], "content": "ok"}, **inp)
        assert time.monotonic() - began < 0.5


@pytest.mark.parametrize("why", ["config", "time"])
def test_a_reply_that_cannot_be_checked_is_not_shown(reply, monkeypatch, why):
    if why == "config":
        with open(os.environ["PHIWARD_CONFIG"], "a") as fh:
            fh.write("[sanitize\n")
    else:
        monkeypatch.setattr(replymask, "SECONDS", 1e-6)
    for tool, value, _shown in REPLIES:
        got = reply(tool, value)
        assert "99900012" not in json.dumps(got) and replymask.NOT_SHOWN in json.dumps(got)
        assert type(got) is type(value) and (not isinstance(value, dict) or set(got) == set(value))
        assert not isinstance(value, dict) or got.get("mode") == value.get("mode")


def test_an_answer_that_comes_as_an_object_is_read_with_its_keys(reply, monkeypatch):
    """Claude Code 2.1.327 gives its JSON text; were it the object, no value may be read without its key."""
    value = {"mrn": 99900012, "by_mrn": {"99900013": [{"patient_name": "Jane Example", "dob": "1950-01-02"}]}, "n": 3}
    bad = ("9990001", "Jane", "Example", "1950")
    table = {"rows": [[99900012, "Jane Example", "1950-01-02"]], "columns": ["mrn", "patient_name", "dob"], "n": 3}
    for v in (value, [value], table, json.dumps(table, indent=2), [{"type": "text", "text": json.dumps(table, indent=2)}]):
        got = reply("mcp__db__query", v)
        assert not [b for b in bad if b in json.dumps(got)] and '"n": 3' in (got if isinstance(got, str) else got[0]["text"])
    monkeypatch.setattr(replymask, "SECONDS", 1e-6)
    assert reply("mcp__db__query", value) == replymask.NOT_SHOWN


def test_the_time_limit_holds_inside_one_long_line(reply, monkeypatch):
    """Claude Code sends the reply as it was when the hook takes more than its 10 seconds."""
    assert reply("mcp__notes__get", "ok") is None  # the names are read once
    monkeypatch.setattr(replymask, "SECONDS", 0.3)
    start = time.monotonic()
    assert reply("mcp__notes__get", MRN + " é ü 中" * 150_000) == replymask.NOT_SHOWN
    assert time.monotonic() - start < 1.5


def test_the_time_limit_holds_when_the_work_loses_an_alarm(reply, monkeypatch):
    """An error raised while the alarm passes (a folder closed twice in a walk) takes its place, and may be held."""
    make = sanitize.text_sanitizer

    def slow(cfg):
        try:
            time.sleep(5)
        except BaseException:
            pass
        time.sleep(1.5)
        return make(cfg)
    monkeypatch.setattr(sanitize, "text_sanitizer", slow)
    monkeypatch.setattr(replymask, "SECONDS", 0.1)
    assert reply("mcp__notes__get", MRN) == replymask.NOT_SHOWN


def test_each_wiring_runs_the_hook_on_these_replies(tree):
    cfg = config.load(str(tree / "repo"))
    launched = {}
    wholetool.ADAPTERS["claude"].turn_own_sandbox_off(launched)
    for data in (install.wiring(cfg), install.wiring(cfg, project=True), launched):
        (group,) = data["hooks"]["PostToolUse"]
        (own,) = data["hooks"]["PreToolUse"]
        assert group["matcher"] == install.REPLIES and "mcp__.*" in install.REPLIES
        for key in ("command", "args"):
            assert group["hooks"][0].get(key) == own["hooks"][0].get(key)


def test_install_adds_the_entry_once_and_doctor_misses_it(tree):
    want = install.wiring(config.load(str(tree / "repo")))
    older = copy.deepcopy(want)
    del older["hooks"]["PostToolUse"]
    mine = {"matcher": "Write", "hooks": [{"type": "command", "command": "/opt/tools/format"}]}
    older["hooks"]["PostToolUse"] = [mine]

    def problems(data):
        user_settings(tree, data)
        return [p for p in doctor.wiring_state(str(tree / "repo"), str(tree / "home")).problems if "replies" in p]
    assert problems(older)
    merged = install.merge(older, want)
    assert merged["hooks"]["PostToolUse"] == [mine, *want["hooks"]["PostToolUse"]]
    assert install.merge(merged, want) == merged and not problems(merged)
    # a project's file of an older release beside it: the hooks of each level run
    (tree / "repo" / ".claude").mkdir()
    (tree / "repo" / ".claude" / "settings.json").write_text(json.dumps(dict(older, hooks={
        "PreToolUse": older["hooks"]["PreToolUse"]})))
    assert not problems(merged) and problems(older)


# --- error replies: the plugin --------------------------------------------------------------------

DRIVER = """import { register } from './mcp-errors.mjs'
import { spawn } from 'node:child_process'
const [row, root, ...env] = process.argv.slice(2)
const run = (argv, { stdin }) => new Promise((ok, no) => {
  const p = spawn(argv[0], argv.slice(1), { env: { ...process.env, ...JSON.parse(env[0]) } })
  let stdout = ''
  p.stdout.on('data', (d) => { stdout += d })
  p.on('error', no)
  p.on('close', (exitCode) => ok({ exitCode, stdout, stderr: '' }))
  p.stdin.on('error', () => {})
  p.stdin.end(stdin)
})
let hook, instead
register((event, matcher, h) => {
  if (event !== 'session.append' || matcher.door !== 'tool-result') throw new Error(event)
  hook = h
  return { catch: (c) => { instead = c } }
})
const e = JSON.parse(row), next = async (x) => x, $ = { plugin: { root }, process: { run } }
console.log(JSON.stringify(await hook($, e, next).catch(() => instead($, e, next))))
"""


@pytest.fixture
def error_row(tree, tmp_path):
    """error_row(tool, content): the content that Claude Code keeps of that error, by the plugin that
    `install` writes for the settings `wiring` (or by the folder of phiward's own plugin)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("no node")
    protect(tree, [])

    def call(tool, content, is_error=True, wiring=None, env=None):
        top = tmp_path / "config"
        if wiring is None:
            wiring = install.wiring(config.load(str(tree / "repo")))
        folder = Path(wiring) if isinstance(wiring, (str, Path)) else Path(replymod.write(str(top), wiring))
        (tmp_path / "mcp-errors.mjs").write_text((folder / "hooks" / "mcp-errors.js").read_text())
        (tmp_path / "driver.mjs").write_text(DRIVER)
        block = {"type": "tool_result", "tool_use_id": "t1", "content": content}
        if is_error:
            block["is_error"] = True
        row = {"door": "tool-result", "origin": {"kind": "tool", "tool": tool},
               "message": {"type": "user", "role": "user", "content": [block, {"type": "text", "text": "x"}]}}
        r = subprocess.run([node, str(tmp_path / "driver.mjs"), json.dumps(row), str(folder), json.dumps(env or {})],
                           capture_output=True, text=True, timeout=60, cwd=str(tree / "repo"))
        assert r.returncode == 0, r.stderr
        got = json.loads(r.stdout)
        kept = got["message"]["content"][0].pop("content")
        block.pop("content")
        row["message"]["content"][0] = block
        assert got == row  # the error flag, the ids and the other blocks stay
        return kept
    return call


@pytest.mark.parametrize("tool,content,shown", [
    ("mcp__notes__lookup", f"no such note: {MRN}", f"no such note: {SHOWN}"),
    ("mcp__notes__lookup", [BLOCK, IMAGE], [dict(BLOCK, text=SHOWN), IMAGE]),
    ("mcp__notes__lookup", "no such note", "no such note"),
    ("Grep", f"Path does not exist: {MRN}", f"Path does not exist: {SHOWN}"),
])
def test_an_error_reply_is_masked_and_stays_an_error(error_row, tool, content, shown):
    assert error_row(tool, content) == shown


def test_only_an_error_reply_of_these_tools_goes_through_the_plugin(error_row):
    """The hook masks the other replies, and a shell command's output has its own mask."""
    assert error_row("mcp__notes__lookup", MRN, is_error=False) == MRN
    assert error_row("Read", MRN) == MRN


@pytest.mark.parametrize("why", ["config", "gone", "fails"])
def test_an_error_reply_that_cannot_be_checked_is_not_shown(error_row, tree, why):
    wiring = install.wiring(config.load(str(tree / "repo")))
    (group,) = wiring["hooks"]["PostToolUse"]
    if why == "config":
        with open(os.environ["PHIWARD_CONFIG"], "a") as fh:
            fh.write("[sanitize\n")
    elif why == "gone":  # phiward's Python moved
        group["hooks"][0]["args"][0] = str(tree / "gone" / "python")
    else:
        group["hooks"][0]["command"] = "/usr/bin/false"
    for content in (MRN, [BLOCK, BLOCK]):
        got = json.dumps(error_row("mcp__notes__lookup", content, wiring=wiring))
        assert "99900012" not in got and replymask.NOT_SHOWN in got


def test_the_project_launch_and_plugin_forms_mask_an_error_too(error_row, tree):
    launched, bin_ = {}, tree / "bin"
    wholetool.ADAPTERS["claude"].turn_own_sandbox_off(launched)
    bin_.mkdir()
    (bin_ / "phiward").write_text(f'#!/bin/sh\nexec "{sys.executable}" -I -m phiward "$@"\n')
    (bin_ / "phiward").chmod(0o755)
    path = {"PATH": f"{bin_}:/usr/bin:/bin"}
    for wiring in (install.wiring(config.load(str(tree / "repo")), project=True), launched,
                   Path(__file__).parent.parent / "plugin"):
        assert error_row("mcp__notes__lookup", MRN, wiring=wiring, env=path) == SHOWN
    assert error_row("mcp__notes__lookup", MRN, wiring=wiring, env={"PATH": "/usr/bin:/bin"}) == replymask.NOT_SHOWN


def test_the_plugin_of_the_package_and_phiwards_own_plugin_hold_one_module():
    root = Path(__file__).parent.parent
    text = (root / "src" / "phiward" / "data" / "mcp-errors.js").read_text()
    assert (root / "plugin" / "hooks" / "mcp-errors.js").read_text() == text
    assert json.loads((root / "plugin" / "hooks" / "hooks.json").read_text())["modules"] == ["./mcp-errors.js"]
    assert f"/^({install.REPLIES})$/" in text and json.dumps(replymask.NOT_SHOWN) in text
    assert '"data/*.js"' in (root / "pyproject.toml").read_text()


def _install(tree, monkeypatch, *args):
    monkeypatch.setattr(sys, "stdin", Tty())
    monkeypatch.chdir(tree / "repo")
    return install.main(["claude", "--write", "--yes", *args])


def test_install_writes_the_plugin_beside_each_settings_file(tree, monkeypatch, capsys):
    """The user's folder, another profile's, a project's; written again when it changed or is gone."""
    home, other = tree / "home" / ".claude", tree / "home" / "work-claude"
    for d in (home, other):
        d.mkdir(mode=0o700)
    (tree / "home" / ".phiward").mkdir(mode=0o700, exist_ok=True)
    (tree / "home" / ".phiward" / "claude-config-dirs").write_text(f"{other}\n")
    assert _install(tree, monkeypatch, "--user") == 0
    assert "skills/phiward-errors" in capsys.readouterr().out
    for d in (home, other):
        top = d / "skills" / "phiward-errors"
        assert json.loads((top / ".claude-plugin" / "plugin.json").read_text())["name"] == "phiward-errors"
        assert json.loads((top / "hooks" / "hooks.json").read_text())["modules"] == ["./mcp-errors.js"]
        assert json.dumps(sys.executable) in (top / "hooks" / "mcp-errors.js").read_text()
        assert not any(p.stat().st_mode & 0o022 for p in [top.parent, top, *top.rglob("*")])
        (top / "hooks" / "mcp-errors.js").write_text("changed")
    assert _install(tree, monkeypatch, "--user") == 0  # the settings hold the wiring already
    for d in (home, other):
        assert "changed" not in (d / "skills" / "phiward-errors" / "hooks" / "mcp-errors.js").read_text()
    assert _install(tree, monkeypatch, "--project") == 0
    text = (tree / "repo" / ".claude" / "skills" / "phiward-errors" / "hooks" / "mcp-errors.js").read_text()
    assert str(tree) not in text and sys.executable not in text  # a file for every contributor


def test_install_goes_on_when_the_plugin_cannot_be_written(tree, monkeypatch, capsys):
    (tree / "home" / ".claude").mkdir()
    (tree / "home" / ".claude" / "skills").write_text("not a folder")
    assert _install(tree, monkeypatch, "--user") == 0
    assert "error replies" in capsys.readouterr().err
    assert (tree / "home" / ".claude" / "settings.json").exists()


def test_doctor_says_whether_error_replies_are_masked(tree, monkeypatch):
    project, home = str(tree / "repo"), str(tree / "home")
    assert _install(tree, monkeypatch, "--user") == 0
    assert "yes" in replymod.report(project, home)
    settings = tree / "home" / ".claude" / "settings.json"
    data = json.loads(settings.read_text())
    settings.write_text(json.dumps(dict(data, enabledPlugins={"phiward-errors@skills-dir": False})))
    assert "WARNING" in replymod.report(project, home) and "enabledPlugins" in replymod.report(project, home)
    settings.write_text(json.dumps(data))
    (tree / "home" / ".claude" / "skills" / "phiward-errors" / "hooks" / "mcp-errors.js").write_text("changed")
    assert "WARNING" in replymod.report(project, home)
    assert _install(tree, monkeypatch, "--project") == 0  # the project's own is one too
    assert "yes" in replymod.report(project, home)
    managed = tree / "managed-settings.json"
    monkeypatch.setattr("phiward.claude_settings.MANAGED", [str(managed)])
    only = {"sec-default@builtin": {"options": {"allowManagedModsOnly": True}}}
    for key, value in (("pluginConfigs", only), ("strictPluginOnlyCustomization", True), ("allowManagedHooksOnly", True),
                       ("disableAllHooks", True), ("strictKnownMarketplaces", [{"source": "github", "repo": "made/up"}]),
                       ("blockedMarketplaces", [{"source": "skills-dir"}])):
        managed.write_text(json.dumps({key: value}))
        shown = replymod.report(project, home)
        assert "WARNING" in shown and (key in shown or "allowManagedModsOnly" in shown)
    managed.write_text(json.dumps({"strictKnownMarketplaces": [{"source": "skills-dir"}]}))
    assert "yes" in replymod.report(project, home)


def test_doctor_looks_at_phiwards_own_plugin_too(tree, monkeypatch):
    project, home, folder = str(tree / "repo"), str(tree / "home"), tree / "home" / ".claude"
    managed, copy = tree / "managed-settings.json", folder / "plugins" / "phiward"
    monkeypatch.setattr("phiward.claude_settings.MANAGED", [str(managed)])
    folder.mkdir()
    on = {"enabledPlugins": {"phiward@phiward": True}}
    (folder / "settings.json").write_text(json.dumps(on))
    assert "plugin update" in replymod.report(project, home)  # no copy is there
    shutil.copytree(Path(__file__).parent.parent / "plugin", copy)
    (folder / "plugins" / "installed_plugins.json").write_text(json.dumps(
        {"version": 2, "plugins": {"phiward@phiward": [{"scope": "user", "installPath": str(copy)}]}}))
    assert "yes" in replymod.report(project, home)
    only = {"pluginConfigs": {"sec-default@builtin": {"options": {"allowManagedModsOnly": True}}}}
    for data, own in (({"allowManagedHooksOnly": True}, "yes"), (only, "yes"), ({"disableAllHooks": True}, "WARNING")):
        managed.write_text(json.dumps(data))
        assert "WARNING" in replymod.report(project, home)
        managed.write_text(json.dumps({**data, **on}))  # the organization turns it on: its hooks run
        assert own in replymod.report(project, home)
    managed.unlink()
    (copy / "hooks" / "mcp-errors.js").write_text("an older one")
    assert "plugin update" in replymod.report(project, home)
