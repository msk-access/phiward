"""What the Grep and Glob tools and an MCP server give back is masked before it is sent
(replymask.py, a PostToolUse hook). The shapes are those of Claude Code 2.1.327. Made-up values only."""

import copy
import io
import json
import os
import sys
import time

import pytest

from phiward import cli, config, doctor, install, replymask, wholetool
from helpers import protect, user_settings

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

    def call(tool, value):
        payload = {"hook_event_name": "PostToolUse", "cwd": str(tree / "repo"), "permission_mode": "default",
                   "tool_name": tool, "tool_input": {}, "tool_response": copy.deepcopy(value)}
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


def test_the_time_limit_holds_inside_one_long_line(reply, monkeypatch):
    """Claude Code sends the reply as it was when the hook takes more than its 10 seconds."""
    assert reply("mcp__notes__get", "ok") is None  # the names are read once
    monkeypatch.setattr(replymask, "SECONDS", 0.3)
    start = time.monotonic()
    assert reply("mcp__notes__get", MRN + " é ü 中" * 150_000) == replymask.NOT_SHOWN
    assert time.monotonic() - start < 1.5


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
