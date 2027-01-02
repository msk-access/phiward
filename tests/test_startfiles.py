"""The files Claude Code sends as instructions (startfiles.py): checked when a session starts; with
an identifier in one, each prompt is held (Mode A) or the start is refused (launch). Made-up
values only."""

import io
import json
import os
import sys

import pytest

from phiward import config, nameindex, promptscan, session_note, startfiles, wholetool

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

    def call(module, event, **more):
        p = {"hook_event_name": event, "session_id": call.session, "cwd": str(place / "work" / "repo"),
             "transcript_path": str(call.conf / "projects" / slug / "s1.jsonl"), **more}
        out = io.StringIO()
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(p)))
        monkeypatch.setattr(sys, "stdout", out)
        module.main(["claude"])
        return json.loads(out.getvalue()) if out.getvalue() else None

    call.session, call.conf = "s1", place / ".claude"
    call.start = lambda source="startup": call(session_note, "SessionStart", source=source)
    call.prompt = lambda text="fix the tests": call(promptscan, "UserPromptSubmit", prompt=text)
    call.memory = call.conf / "projects" / slug / "memory" / "MEMORY.md"
    return call


@pytest.fixture(params=["mode a", "launch", "launch, another home", "launch, scrubbed"])
def mode(request, place, hook, monkeypatch):
    """Under `launch` no start hook runs, ~/.phiward takes no file, and Claude Code's config folder is
    the session's own. On macOS, a session whose HOME is not the account's home has no proof that it
    is launched. `/clear` gives a new session ID, and with CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1 a hook gets
    no CLAUDE_CONFIG_DIR (both measured with Claude Code 2.1.327)."""
    if request.param == "mode a":
        hook.clear = lambda: hook.start("clear")
        hook.start()
        yield
        return
    own = place / ".phiward" / "tools" / "claude" / "runs" / "r1" / "config"
    own.mkdir(parents=True)
    nameindex.refresh(config.load(str(place / "work" / "repo")))  # `launch` makes it before the session
    hook.conf = own
    if request.param != "launch, scrubbed":
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(own))
    monkeypatch.setenv("PHIWARD_LAUNCH_DEPTH", "1")
    monkeypatch.setattr(wholetool, "already_confined", lambda env: request.param == "launch")
    (place / ".phiward").chmod(0o500)
    hook.clear = lambda: setattr(hook, "session", "s2")
    yield
    (place / ".phiward").chmod(0o700)


def write(path, text=BAD):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


PLACES = ["work/repo/CLAUDE.md", "work/repo/CLAUDE.local.md", "work/CLAUDE.md",
          "work/repo/.claude/CLAUDE.md", "work/repo/.claude/rules/deep/style.md",
          "work/repo/sub/CLAUDE.md", "work/repo/.claude/skills/qc/SKILL.md",
          "work/repo/.claude/commands/run.md", ".claude/CLAUDE.md", ".claude/rules/mine.md",
          # sent in place of a CLAUDE.md that is missing (measured with Claude Code 2.1.327)
          "work/repo/AGENTS.md", "work/repo/.claude/AGENTS.md", "work/AGENTS.md",
          "work/repo/sub/AGENTS.md", ".claude/AGENTS.md",
          "work/repo/.claude/output-styles/brief.md", ".claude/output-styles/mine.md",
          "work/repo/.claude/agent-memory/qc/MEMORY.md", "work/.claude/skills/qc/SKILL.md"]


# how an import may be written, and is followed (measured with Claude Code 2.1.327)
IMPORTS = ["- see @Design\\ Docs/api.md", "**@Design\\ Docs/api.md**", "_@Design\\ Docs/api.md_",
           "see @Design\\ Docs/api.md#part", "| a | @./Design\\ Docs/api.md |"]


@pytest.mark.parametrize("where", PLACES + IMPORTS + ["memory", "import", "link", "linked rules", "linked skill",
                                                       "scrubbed", "scrubbed, a memory folder of its own"])
def test_an_identifier_in_an_instruction_file_holds_the_prompts(place, hook, where):
    (place / "work" / ".git").mkdir()  # the top of the repository: skills count up to there
    if where == "memory":
        f = write(hook.memory)
    elif where.startswith("scrubbed"):  # only the transcript's path names the config folder then (see `mode`)
        hook.conf = place / "conf"
        write(hook.conf / "settings.json", json.dumps({"autoMemoryDirectory": str(place / "mem")}))
        f = write(place / "mem" / "MEMORY.md" if "memory" in where else hook.conf / "CLAUDE.md")
    elif where == "import":
        f = write(place / "work" / "repo" / "notes" / "plan.md")
        write(place / "work" / "repo" / "CLAUDE.md", "Read @docs/start.md first\n")
        write(place / "work" / "repo" / "docs" / "start.md", "See @../notes/plan.md.\n")
    elif where in IMPORTS:
        f = write(place / "work" / "repo" / "Design Docs" / "api.md")
        write(place / "work" / "repo" / "CLAUDE.md", where + "\n")
    elif where.startswith("linked"):
        f = write(place / "elsewhere" / "shared" / "SKILL.md")
        at = place / "work" / "repo" / ".claude" / ("rules" if "rules" in where else "skills")
        at.mkdir(parents=True)
        os.symlink(f.parent, at / "shared")
        os.symlink(at, f.parent / "back")  # and a link back up ends the walk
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


def test_after_a_move_to_another_folder_its_files_are_checked(place, hook, mode):
    """`/cd` keeps the session and sends the new folder's CLAUDE.md: the hook's `cwd` moves,
    $CLAUDE_PROJECT_DIR stays (measured with Claude Code 2.1.327)."""
    write(place / "clean" / "CLAUDE.md", "Our cohort\n")
    other = write(place / "other" / "CLAUDE.md")

    def ask(cwd):
        return hook(promptscan, "UserPromptSubmit", prompt="fix the tests", cwd=str(cwd))
    assert ask(place / "work" / "repo" / "sub") is None and ask(place / "clean") is None
    assert "CLAUDE.md, line 3" in ask(other.parent)["reason"]
    other.write_text("Our cohort\n")  # mended, but Claude Code still holds what it read there
    assert "CLAUDE.md, line 3" in ask(other.parent)["reason"] and "line 3" in ask(place / "work" / "repo")["reason"]
    hook.clear()
    assert ask(other.parent) is None and ask(place / "work" / "repo") is None


@pytest.mark.parametrize("mode", ["launch", "launch, another home"], indirect=True)
def test_a_launched_session_cannot_clear_a_folder_itself(place, hook, mode):
    """It can write its own record: that spares no folder outside the project."""
    assert hook.prompt() is None
    records = [os.path.join(d, n) for d, _, names in os.walk(os.environ["CLAUDE_CONFIG_DIR"]) for n in names]
    assert records
    for r in records:
        with open(r, "w") as fh:
            json.dump({"why": "", "tops": ["/"]}, fh)
    other = write(place / "other" / "CLAUDE.md").parent
    assert "line 3" in hook(promptscan, "UserPromptSubmit", prompt="fix the tests", cwd=str(other))["reason"]


@pytest.mark.parametrize("conf", [".claude", "own"])
def test_a_hold_that_cannot_be_kept_still_stops_the_prompt(place, hook, monkeypatch, conf):
    """A mended file would let the old text go out, as nothing remembers the hold. In Mode A it is kept
    in ~/.phiward/held, also with a config folder of the user's own."""
    if conf == "own":
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(place / conf))
    f = write(place / "work" / "repo" / "CLAUDE.md")
    hook.start()
    kept = place / ".phiward" / "held"
    for e in kept.iterdir():
        e.unlink()
    kept.chmod(0o500)
    try:
        assert hook.prompt()["decision"] == "block"
        f.write_text("Our cohort\n")
        assert hook.prompt()["decision"] == "block"
    finally:
        kept.chmod(0o700)


@pytest.mark.parametrize("source", ["compact", "resume"])
@pytest.mark.parametrize("end", ["the check fails", "the hook is ended before it is done"])
def test_a_check_that_fails_later_does_not_leave_the_old_answer(place, hook, monkeypatch, source, end):
    f = write(place / "work" / "repo" / "CLAUDE.md", "Our cohort\n")
    hook.start()
    assert hook.prompt() is None
    f.write_text(BAD)
    with monkeypatch.context() as m:
        if end == "the check fails":
            m.setattr(startfiles, "check", lambda *_a, **_k: 1 / 0)
            hook.start(source)
        else:  # Claude Code ends a start hook after its 10 seconds
            def ended(*_a):
                raise KeyboardInterrupt
            m.setattr(session_note, "_names_cut", ended)
            with pytest.raises(KeyboardInterrupt):
                hook.start(source)
    assert hook.prompt()["decision"] == "block"


def test_a_home_folder_without_hard_links_holds_no_clean_session(place, hook, monkeypatch):
    write(place / "work" / "repo" / "CLAUDE.md", "Our cohort\n")

    def no_link(*_a, **_k):
        raise OSError(95, "not supported")
    monkeypatch.setattr(os, "link", no_link)
    hook.start()
    assert hook.prompt() is None


def test_the_projects_own_skills_do_not_wait_for_the_walk(place, hook, monkeypatch):
    monkeypatch.setattr(startfiles, "BUDGET", 0.0)
    write(place / "work" / "repo" / ".claude" / "skills" / "qc" / "SKILL.md")
    hook.start()
    assert hook.prompt()["decision"] == "block"


def test_a_file_too_large_to_check_is_said_to_be_that(place, hook):
    write(place / "work" / "repo" / "docs" / "all.md", "plain words\n" * 100_000)
    write(place / "work" / "repo" / "CLAUDE.md", "See @docs/all.md\n")
    hook.start()
    why = hook.prompt()["reason"]
    assert "all.md" in why and "too large to check" in why and "identifier" not in why


def test_a_prompt_with_no_start_before_it_is_checked_too(place, hook):
    write(place / "work" / "repo" / "CLAUDE.md")
    assert hook.prompt()["decision"] == "block"


def test_an_ordinary_instruction_file_holds_nothing(place, hook):
    write(place / "work" / "repo" / "CLAUDE.md", "Contact jane@example.org, @docs/none.md, "
          "released 2026-12-28.\n| name | type |\n|---|---|\n| patient_id | text |\n"
          "Build 20261228, see `@types/node` and chr7:55249071\n")
    assert "systemMessage" not in hook.start() and hook.prompt() is None


@pytest.mark.parametrize("where", [
    "work/.claude/skills/qc/SKILL.md",  # above the repository
    "work/repo/.claude/skills/qc/references/format.md", "work/repo/.claude/skills/qc/node_modules/p/README.md",
    "work/repo/.claude/skills/group/qc/SKILL.md",  # measured with Claude Code 2.1.327
    # in a protected root or a folder of a pattern, which nothing here may read
    "work/repo/data/a/CLAUDE.md", "work/repo/runs/r1/panel/CLAUDE.md"])
def test_a_file_that_is_not_sent_holds_nothing(place, hook, where):
    (place / "work" / "repo" / ".git").mkdir()
    (place / "work" / "repo" / "data").mkdir()
    cfg = place / "user.toml"
    cfg.write_text(f'[protected_paths]\nroots = ["{place}/data", "{place}/work/repo/data"]\n'
                   f'patterns = ["{place}/work/repo/runs/*/panel"]\n')
    write(place / where)
    hook.start()
    assert hook.prompt() is None


@pytest.mark.parametrize("how", ["import", "import of an import", "link", "linked rules"])
def test_a_file_of_a_protected_folder_holds_the_prompts_unopened(place, hook, monkeypatch, how):
    """Claude Code would send it, whatever it holds."""
    name = "cohort.md"
    f = write(place / "data" / "notes" / name, "relapsed after two cycles\n")
    repo = place / "work" / "repo"
    if how == "link":
        (repo / "CLAUDE.md").symlink_to(f)
    elif how == "linked rules":
        (repo / ".claude" / "rules").mkdir(parents=True)
        (repo / ".claude" / "rules" / "shared").symlink_to(f.parent)
    else:
        write(repo / "CLAUDE.md", f"Our cohort\nSee @{f if how == 'import' else 'plan.md'}\n")
        write(repo / "plan.md", f"Our cohort\nSee @{f}\n")
    opened, read = [], startfiles._read
    monkeypatch.setattr(startfiles, "_read", lambda p: opened.append(p) or read(p))
    hook.start()
    said = hook.prompt()["reason"]
    assert not [p for p in opened if str(place / "data") in p]
    assert "a protected folder" in said and name not in said and "/data" not in said
    assert {"import": "repo/CLAUDE.md, line 2", "import of an import": "repo/plan.md, line 2",
            "link": "repo/CLAUDE.md", "linked rules": "repo/.claude/rules/shared"}[how] in said
    (place / "user.toml").write_text(f'[protected_paths]\nroots = ["{place}/data"]\n[sanitize]\nscan_allow = ["{f}"]\n')
    hook.start("clear")
    assert hook.prompt() is None


def test_scan_allow_spares_a_file(place, hook):
    f = write(place / "work" / "repo" / "CLAUDE.md")
    cfg = place / "user.toml"
    cfg.write_text(cfg.read_text() + f'[sanitize]\nscan_allow = ["{f}"]\n')
    hook.start()
    assert hook.prompt() is None


def test_what_a_spared_file_imports_is_still_checked(place, hook):
    write(place / "work" / "repo" / "docs" / "plan.md")
    f = write(place / "work" / "repo" / "CLAUDE.md", "MRN: 99900099 is made up\nSee @docs/plan.md\n")
    cfg = place / "user.toml"
    cfg.write_text(cfg.read_text() + f'[sanitize]\nscan_allow = ["{f}"]\n')
    hook.start()
    assert "plan.md, line 3" in hook.prompt()["reason"]


def test_a_check_that_fails_holds_the_prompts(place, hook, monkeypatch):
    def boom(*_a, **_k):
        raise OSError("no")
    monkeypatch.setattr(startfiles, "check", boom)
    assert hook.prompt()["decision"] == "block"


@pytest.mark.parametrize("where", ["project", "parent", "agents", "carried over"])
def test_launch_refuses_to_start(place, monkeypatch, where):
    monkeypatch.setenv("PHIWARD_DEV", "1")
    f = write({"project": place / "work" / "repo" / "CLAUDE.md", "parent": place / "work" / "CLAUDE.md",
               "agents": place / "work" / "repo" / "AGENTS.md",
               "carried over": place / ".phiward" / "carryover" / "claude" / "trusted" / "CLAUDE.md"}[where])
    with pytest.raises(wholetool.LaunchError, match=rf"{f.name}, line 3.*<MRNID>") as e:
        wholetool.build(["claude"], str(place / "work" / "repo"), dict(os.environ),
                        wholetool.ADAPTERS["claude"])
    assert "99900012" not in str(e.value) and "scan_allow" in str(e.value)
