"""The files Claude Code sends as instructions (startfiles.py): checked when a session starts; with
an identifier in one, each prompt is held (Mode A) or the start is refused (launch). Made-up
values only."""

import io
import json
import os
import sys

import pytest

from phiward import config, promptscan, session_note, startfiles, wholetool

BAD = "Our cohort\n\nFirst patient MRN: 99900012, seen by the team\n"


@pytest.fixture()
def place(tmp_path, monkeypatch):
    """home/ with a protected root home/data and the project home/work/repo."""
    h = tmp_path.resolve() / "home"
    for d in ("data", "work/repo/sub", ".phiward", ".claude"):
        (h / d).mkdir(parents=True)
    monkeypatch.setenv("HOME", str(h))
    for k in ("XDG_CONFIG_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(h / "work" / "repo"))
    monkeypatch.setenv("PHIWARD_CONFIG", str(h / "user.toml"))
    (h / "user.toml").write_text(f'[protected_paths]\nroots = ["{h}/data"]\n')
    return h


@pytest.fixture()
def hook(place, monkeypatch):
    """hook(module, event, **more): what phiward's hook answers, or None when it says nothing."""
    slug = str(place / "work" / "repo").replace("/", "-").replace("_", "-").replace(".", "-")
    transcript = place / ".claude" / "projects" / slug / "s1.jsonl"

    def call(module, event, **more):
        p = {"hook_event_name": event, "session_id": "s1", "cwd": str(place / "work" / "repo"),
             "transcript_path": str(transcript), **more}
        out = io.StringIO()
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(p)))
        monkeypatch.setattr(sys, "stdout", out)
        module.main(["claude"])
        return json.loads(out.getvalue()) if out.getvalue() else None

    call.start = lambda source="startup": call(session_note, "SessionStart", source=source)
    call.prompt = lambda text="fix the tests": call(promptscan, "UserPromptSubmit", prompt=text)
    call.memory = transcript.parent / "memory" / "MEMORY.md"
    return call


def write(path, text=BAD):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


PLACES = ["work/repo/CLAUDE.md", "work/repo/CLAUDE.local.md", "work/CLAUDE.md",
          "work/repo/.claude/CLAUDE.md", "work/repo/.claude/rules/deep/style.md",
          "work/repo/sub/CLAUDE.md", "work/repo/.claude/skills/qc/SKILL.md",
          "work/repo/.claude/commands/run.md", ".claude/CLAUDE.md", ".claude/rules/mine.md"]


@pytest.mark.parametrize("where", PLACES + ["memory", "import", "link"])
def test_an_identifier_in_an_instruction_file_holds_the_prompts(place, hook, where):
    if where == "memory":
        f = write(hook.memory)
    elif where == "import":
        f = write(place / "work" / "repo" / "notes" / "plan.md")
        write(place / "work" / "repo" / "CLAUDE.md", "Read @docs/start.md first\n")
        write(place / "work" / "repo" / "docs" / "start.md", "See @../notes/plan.md.\n")
    elif where == "link":
        f = place / "work" / "repo" / "CLAUDE.md"
        os.symlink(write(place / "elsewhere.md"), f)
    else:
        f = write(place / where)
    said = hook.start()["systemMessage"]
    got = hook.prompt()
    assert got["decision"] == "block"
    for text in (said, got["reason"]):
        assert os.path.basename(f) in text and "line 3" in text and "<MRNID>" in text
        assert "99900012" not in text
    assert "/clear" in got["reason"] and "scan_allow" in got["reason"]


def test_a_listed_name_and_an_entry_name_count_too(place, hook):
    names = write(place / "names.txt", "Zyx Quorvath\n")
    cfg = place / "user.toml"
    cfg.write_text(cfg.read_text() + f'[sanitize]\nnames_from = ["{names}"]\n')
    (place / "data" / "cohort_k7731").mkdir()
    f = place / "work" / "repo" / "CLAUDE.md"
    for text, kind in (("Ask about Zyx Quorvath\n", "<NAME>"), ("Start at cohort_k7731\n", "<ENTRY>")):
        write(f, text)
        hook.start()
        got = hook.prompt()
        assert got["decision"] == "block" and kind in got["reason"], (text, got)


def test_the_hold_lasts_until_the_file_is_read_again(place, hook):
    f = write(place / "work" / "repo" / "CLAUDE.md")
    hook.start()
    f.write_text("Our cohort\n")  # mended, but Claude Code still holds what it read
    assert hook.prompt()["decision"] == "block"
    hook.start("clear")
    assert hook.prompt() is None
    f.write_text(BAD)  # Claude Code still holds the clean text
    assert hook.prompt() is None
    hook.start("compact")
    assert hook.prompt()["decision"] == "block"


def test_a_prompt_with_no_start_before_it_is_checked_too(place, hook):
    write(place / "work" / "repo" / "CLAUDE.md")
    assert hook.prompt()["decision"] == "block"


def test_an_ordinary_instruction_file_holds_nothing(place, hook):
    write(place / "work" / "repo" / "CLAUDE.md", "Contact jane@example.org, @docs/none.md, "
          "released 2026-12-28.\n| name | type |\n|---|---|\n| patient_id | text |\n"
          "Build 20261228, see `@types/node` and chr7:55249071\n")
    assert "systemMessage" not in hook.start() and hook.prompt() is None


def test_scan_allow_spares_a_file(place, hook):
    f = write(place / "work" / "repo" / "CLAUDE.md")
    cfg = place / "user.toml"
    cfg.write_text(cfg.read_text() + f'[sanitize]\nscan_allow = ["{f}"]\n')
    hook.start()
    assert hook.prompt() is None


def test_a_check_that_fails_holds_the_prompts(place, hook, monkeypatch):
    def boom(*_a, **_k):
        raise OSError("no")
    monkeypatch.setattr(startfiles, "check", boom)
    assert hook.prompt()["decision"] == "block"


@pytest.mark.parametrize("where", ["project", "parent", "carried over"])
def test_launch_refuses_to_start(place, monkeypatch, where):
    trusted = place / ".phiward" / "carryover" / "claude" / "trusted"
    f = write({"project": place / "work" / "repo", "parent": place / "work",
               "carried over": trusted}[where] / "CLAUDE.md")
    cfg = config.load(str(place / "work" / "repo"))
    with pytest.raises(wholetool.LaunchError, match=r"CLAUDE\.md, line 3.*<MRNID>") as e:
        wholetool._check_start_files(cfg, [str(place / "work" / "repo")], str(trusted))
    assert "99900012" not in str(e.value) and "scan_allow" in str(e.value) and f.exists()
