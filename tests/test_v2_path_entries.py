"""Claude Code's PATH, judged as a whole (all platforms).

Claude Code and its hooks start programs by bare name, found on Claude Code's PATH, outside the
sandbox. So every entry of that PATH counts: an empty or relative one, or one the agent can
write (the project's `.venv/bin`, an allowWrite folder, a gateway write folder), leaves the
shell unconfined, a gateway call included, and a file tool may not write a program into any
PATH folder. The bwrap and socat checks (test_v2_sandbox_bwrap_judgement.py) stay as they are.

Made-up trees and stubs only.
"""

import json
import os
import sys

import pytest

from phiward import adapters, claude_settings, config, doctor, session_note
from phiward.core import ALLOW, ASK, DENY, FILE_WRITE, SHELL, Action, Decision


def _path(*parts):
    return ":".join(str(p) for p in parts)


@pytest.fixture
def sysbin(tree):
    """A made-up system folder: not one the agent writes."""
    d = tree / "sys" / "bin"
    d.mkdir(parents=True)
    return d


@pytest.fixture
def proj(tree, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tree / "repo"))
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    return tree / "repo"


def _reason(tree, write_to=()):
    return claude_settings.path_reason(str(tree / "repo"), str(tree / "home"), list(write_to))


def _user_settings(tree, data):
    s = claude_settings.user_dir(str(tree / "home"))
    os.makedirs(s, exist_ok=True)
    with open(os.path.join(s, "settings.json"), "w") as fh:
        json.dump(data, fh)
    return os.path.join(s, "settings.json")


def _confined_but_path(monkeypatch):
    """The openers, the excludedCommands list and the bwrap check all pass."""
    monkeypatch.setattr(claude_settings, "named_project_holds", lambda cwd: True)
    monkeypatch.setattr(claude_settings, "shell_reason", lambda *a, **k: None)
    monkeypatch.setattr(claude_settings, "excluded_entries", lambda *a, **k: [])
    monkeypatch.setattr(claude_settings, "sandbox_programs_reason", lambda *a, **k: None)


def _decided(tree, monkeypatch, path, command="ls"):
    """The action the hook hands to the guards for a sandboxed Bash call, with `path` as the
    hook's (Claude Code's) PATH."""
    monkeypatch.setenv("PATH", path)
    _confined_but_path(monkeypatch)
    seen = {}

    def dispatch(action, cfg, guards):
        seen["action"] = action
        return Decision(ALLOW)
    monkeypatch.setattr(adapters, "dispatch", dispatch)
    adapters.decide(Action(SHELL, str(tree / "repo"), command=command, tool="Bash"),
                    claude_sandbox=True)
    return seen["action"]


def _hook(tree, monkeypatch, path, command):
    """The hook's whole decision for a Bash call (the guards run)."""
    monkeypatch.setenv("PATH", path)
    _confined_but_path(monkeypatch)
    return adapters.decide(Action(SHELL, str(tree / "repo"), command=command, tool="Bash"),
                           claude_sandbox=True)


def _write(tree, monkeypatch, path, target, tool="Write"):
    monkeypatch.setenv("PATH", path)
    return adapters.decide(Action(FILE_WRITE, str(tree / "repo"), paths=(str(target),),
                                  tool=tool))


def _set_best_effort(on):
    with open(os.environ["PHIWARD_CONFIG"]) as fh:
        text = fh.read()
    text = text.replace("best_effort = true", f"best_effort = {'true' if on else 'false'}")
    with open(os.environ["PHIWARD_CONFIG"], "w") as fh:
        fh.write(text)


# --- the judgement, on every platform --------------------------------------------------------

@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_a_project_venv_on_path_is_refused_with_the_deactivate_step(tree, proj, sysbin,
                                                                    monkeypatch, platform):
    monkeypatch.setattr(sys, "platform", platform)
    venv = proj / ".venv"
    (venv / "bin").mkdir(parents=True)
    monkeypatch.setenv("VIRTUAL_ENV", str(venv))
    monkeypatch.setenv("PATH", _path(venv / "bin", sysbin))
    r = _reason(tree)
    assert r is not None and str(venv / "bin") in r.text, r
    assert "deactivate" in r.step and "uv run" in r.step, r


def test_an_entry_after_the_system_folders_is_refused_too(tree, proj, sysbin, monkeypatch):
    (proj / ".venv" / "bin").mkdir(parents=True)
    monkeypatch.setenv("PATH", _path(sysbin, proj / ".venv" / "bin"))
    r = _reason(tree)
    assert r is not None and ".venv" in r.text, r


def test_a_trailing_empty_entry_is_refused_and_named(tree, proj, sysbin, monkeypatch):
    monkeypatch.setenv("PATH", _path(sysbin) + ":")
    r = _reason(tree)
    assert r is not None and "empty" in r.text and "`:`" in r.step, r


def test_a_relative_entry_is_refused(tree, proj, sysbin, monkeypatch):
    monkeypatch.setenv("PATH", _path(sysbin, "bin"))
    r = _reason(tree)
    assert r is not None and "'bin'" in r.text, r


def test_an_allow_write_folder_on_path_is_refused_and_named(tree, proj, sysbin, monkeypatch):
    tools = tree / "tools"
    (tools / "bin").mkdir(parents=True)
    _user_settings(tree, {"sandbox": {"filesystem": {"allowWrite": [str(tools)]}}})
    monkeypatch.setenv("PATH", _path(sysbin, tools / "bin"))
    r = _reason(tree)
    assert r is not None and str(tools / "bin") in r.text, r


def test_a_missing_entry_in_the_project_is_refused(tree, proj, sysbin, monkeypatch):
    monkeypatch.setenv("PATH", _path(sysbin, proj / "node_modules" / ".bin"))
    r = _reason(tree)
    assert r is not None and "node_modules" in r.text, r


def test_a_gateway_write_folder_on_path_is_refused(tree, proj, sysbin, monkeypatch):
    res = tree / "results"
    (res / "bin").mkdir(parents=True)
    monkeypatch.setenv("PATH", _path(sysbin, res / "bin"))
    r = _reason(tree, write_to=[str(res)])
    assert r is not None and str(res / "bin") in r.text, r


def test_a_launch_write_folder_on_path_is_refused(tree, proj, sysbin, monkeypatch):
    out = tree / "out"
    (out / "bin").mkdir(parents=True)
    with open(os.environ["PHIWARD_CONFIG"], "a") as fh:
        fh.write(f'[launch]\nwrite_to = ["{out}"]\n')
    monkeypatch.setenv("PATH", _path(sysbin, out / "bin"))
    r = _reason(tree)
    assert r is not None and str(out / "bin") in r.text, r


def test_a_settings_env_path_is_judged_and_named(tree, proj, sysbin, monkeypatch):
    (proj / ".venv" / "bin").mkdir(parents=True)
    f = _user_settings(tree, {"env": {"PATH": _path(proj / ".venv" / "bin", sysbin)}})
    monkeypatch.setenv("PATH", _path(sysbin))
    r = _reason(tree)
    assert r is not None and f in r.step, r


def test_a_safe_path_passes(tree, proj, sysbin, monkeypatch):
    monkeypatch.setenv("PATH", _path(sysbin, tree / "home" / "miniconda3" / "bin"))
    assert _reason(tree) is None


# --- the hook ---------------------------------------------------------------------------------

@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_the_hook_marks_the_shell_unconfined(tree, proj, sysbin, monkeypatch, platform):
    monkeypatch.setattr(sys, "platform", platform)
    (proj / ".venv" / "bin").mkdir(parents=True)
    a = _decided(tree, monkeypatch, _path(proj / ".venv" / "bin", sysbin))
    assert not a.confined and a.path_unsafe and ".venv" in a.unconfined_why, a


def test_the_hook_judges_a_broker_write_folder_on_a_settings_path(tree, proj, sysbin,
                                                                 monkeypatch):
    # the hook's own PATH does not hold it (that one is the config's own check)
    res = tree / "results"
    (res / "bin").mkdir(parents=True)
    with open(os.environ["PHIWARD_CONFIG"], "a") as fh:
        fh.write(f'[broker]\nwrite_to = ["{res}"]\n')
    _user_settings(tree, {"env": {"PATH": _path(sysbin, res / "bin")}})
    a = _decided(tree, monkeypatch, _path(sysbin))
    assert a.path_unsafe and str(res / "bin") in a.unconfined_why, a


def test_best_effort_does_not_let_a_copy_onto_path_through(tree, proj, sysbin, monkeypatch):
    _set_best_effort(True)
    (proj / ".venv" / "bin").mkdir(parents=True)
    d = _hook(tree, monkeypatch, _path(proj / ".venv" / "bin", sysbin),
              "cp README.md .venv/bin/tool")
    assert d.verdict == DENY and ".venv" in d.reason, d


@pytest.mark.parametrize("best_effort", [True, False])
def test_a_gateway_call_is_refused_too(tree, proj, sysbin, monkeypatch, best_effort):
    _set_best_effort(best_effort)
    (proj / ".venv" / "bin").mkdir(parents=True)
    d = _hook(tree, monkeypatch, _path(proj / ".venv" / "bin", sysbin), "phiward run -- ls")
    assert d.verdict == DENY and ".venv" in d.reason, d


def test_an_excluded_commands_list_does_not_hide_a_path_refusal(tree, proj, sysbin,
                                                                monkeypatch):
    _set_best_effort(False)
    (proj / ".venv" / "bin").mkdir(parents=True)
    monkeypatch.setenv("PATH", _path(proj / ".venv" / "bin", sysbin))
    _confined_but_path(monkeypatch)
    monkeypatch.setattr(claude_settings, "excluded_entries", lambda *a, **k: ["docker"])
    monkeypatch.setattr(claude_settings, "excluded_step", lambda *a, **k: ("f", "step"))
    d = adapters.decide(Action(SHELL, str(tree / "repo"), command="ls", tool="Bash"),
                        claude_sandbox=True)
    assert d.verdict == DENY and ".venv" in d.reason, d


def test_a_safe_path_leaves_the_shell_confined(tree, proj, sysbin, monkeypatch):
    a = _decided(tree, monkeypatch, _path(sysbin))
    assert a.confined and not a.path_unsafe, a


# --- the file tools ---------------------------------------------------------------------------

@pytest.mark.parametrize("tool", ["Write", "NotebookEdit", "mcp__fs__write_file"])
def test_a_file_tool_may_not_write_into_a_project_path_folder(tree, proj, sysbin, monkeypatch,
                                                              tool):
    (proj / ".venv" / "bin").mkdir(parents=True)
    d = _write(tree, monkeypatch, _path(proj / ".venv" / "bin", sysbin),
               proj / ".venv" / "bin" / "tool", tool=tool)
    assert d.verdict == DENY, d


def test_a_write_into_a_home_path_folder_is_refused_not_asked(tree, proj, sysbin, monkeypatch):
    hb = tree / "home" / "bin"
    hb.mkdir()
    d = _write(tree, monkeypatch, _path(sysbin, hb), hb / "tool")
    assert d.verdict == DENY, d


def test_a_write_into_a_missing_path_folder_is_refused(tree, proj, sysbin, monkeypatch):
    d = _write(tree, monkeypatch, _path(sysbin, tree / "home" / "tools" / "bin"),
               tree / "home" / "tools" / "bin" / "tool")
    assert d.verdict == DENY, d


def test_a_write_into_a_settings_path_folder_is_refused(tree, proj, sysbin, monkeypatch):
    (proj / "tools").mkdir()
    _user_settings(tree, {"env": {"PATH": _path(proj / "tools", sysbin)}})
    d = _write(tree, monkeypatch, _path(sysbin), proj / "tools" / "tool")
    assert d.verdict == DENY, d


def test_a_write_below_a_path_folder_is_not_this_rule(tree, proj, sysbin, monkeypatch):
    # only what is IN a PATH folder is found by name: a project on PATH keeps its files writable
    d = _write(tree, monkeypatch, _path(proj, sysbin), proj / "src" / "app.py")
    assert d.verdict != DENY, d


# --- what the person sees -----------------------------------------------------------------------

def test_the_session_note_says_it_before_the_first_refusal(tree, proj, sysbin, monkeypatch):
    (proj / ".venv" / "bin").mkdir(parents=True)
    monkeypatch.setenv("VIRTUAL_ENV", str(proj / ".venv"))
    monkeypatch.setenv("PATH", _path(proj / ".venv" / "bin", sysbin))
    text = session_note.note(config.load(str(proj)), str(proj), found="")
    assert ".venv" in text and "deactivate" in text, text


def test_doctor_names_the_entry_and_the_step(tree, proj, sysbin, monkeypatch):
    (proj / ".venv" / "bin").mkdir(parents=True)
    monkeypatch.setenv("VIRTUAL_ENV", str(proj / ".venv"))
    monkeypatch.setenv("PATH", _path(proj / ".venv" / "bin", sysbin))
    text = "\n".join(doctor.path_lines(str(proj), str(tree / "home"), config.load(str(proj))))
    assert ".venv" in text and "deactivate" in text, text


# --- review round 1 (2026-12-04) ------------------------------------------------------------

def test_a_call_that_leaves_the_sandbox_is_refused_too(tree, proj, sysbin, monkeypatch):
    # review 1: `dangerouslyDisableSandbox` makes the call unconfined, not the PATH safe
    import io
    from phiward.adapters import claude
    _set_best_effort(False)
    (proj / ".venv" / "bin").mkdir(parents=True)
    monkeypatch.setenv("PATH", _path(proj / ".venv" / "bin", sysbin))
    payload = {"hook_event_name": "PreToolUse", "permission_mode": "default", "cwd": str(proj),
               "tool_name": "Bash",
               "tool_input": {"command": "phiward run -- ls", "dangerouslyDisableSandbox": True}}
    err = io.StringIO()
    rc = claude.main(io.StringIO(json.dumps(payload)), io.StringIO(), err)
    assert rc == 2 and ".venv" in err.getvalue(), err.getvalue()


def test_a_call_outside_the_project_is_refused_too(tree, proj, sysbin, monkeypatch):
    # review 1: the cwd outside $CLAUDE_PROJECT_DIR (Claude Code keeps a cwd between calls)
    _set_best_effort(True)
    (proj / ".venv" / "bin").mkdir(parents=True)
    monkeypatch.setenv("PATH", _path(proj / ".venv" / "bin", sysbin))
    for command in ("phiward run -- ls", "git status"):
        d = adapters.decide(Action(SHELL, str(tree / "pub"), command=command, tool="Bash"),
                            claude_sandbox=True, claude_code=True)
        assert d.verdict == DENY and "PATH" in d.reason, (command, d)


@pytest.mark.parametrize("kind", ["file", "dangling"])
def test_a_write_through_a_link_into_a_path_folder_is_refused(tree, proj, sysbin, monkeypatch,
                                                               kind):
    # review 1: the target is a link whose own target is in a PATH folder
    target = sysbin / "tool"
    if kind == "file":
        target.write_text("#!/bin/sh\n")
    os.symlink(target, proj / "notes.txt")
    d = _write(tree, monkeypatch, _path(sysbin), proj / "notes.txt")
    assert d.verdict == DENY, d


def test_a_nul_in_a_settings_path_fails_closed(tree, proj, sysbin, monkeypatch):
    # review 1: os.stat raises ValueError for a NUL
    _user_settings(tree, {"env": {"PATH": str(sysbin) + "\u0000x:" + str(sysbin)}})
    monkeypatch.setenv("PATH", _path(sysbin))
    assert _reason(tree) is not None


# --- follow-up (2026-12-04) -------------------------------------------------------------------

@pytest.mark.parametrize("unattended", [False, True])
def test_a_write_through_a_hard_link_into_a_path_folder_is_refused(tree, proj, sysbin,
                                                                    monkeypatch, unattended):
    # the target is another name of a file in a PATH folder: the write lands there, so it is
    # PATH_WRITE (refused), not the hard-link question (asked)
    (sysbin / "tool").write_text("#!/bin/sh\n")
    os.link(sysbin / "tool", proj / "notes.txt")
    monkeypatch.setenv("PATH", _path(sysbin))
    d = adapters.decide(Action(FILE_WRITE, str(proj), paths=(str(proj / "notes.txt"),),
                               tool="Write", can_ask=not unattended))
    assert d.verdict == DENY and "PATH" in d.reason, d


def test_a_hard_link_elsewhere_is_still_only_asked(tree, proj, sysbin, monkeypatch):
    other = tree / "home" / "data"
    other.mkdir()
    (other / "a.txt").write_text("x\n")
    os.link(other / "a.txt", proj / "notes.txt")
    d = _write(tree, monkeypatch, _path(sysbin), proj / "notes.txt")
    assert d.verdict == ASK and "hard link" in d.reason and "PATH" not in d.reason, d


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="needs folder modes")
def test_an_unlistable_path_folder_leaves_the_hard_link_question(tree, proj, sysbin,
                                                                  monkeypatch):
    # fail closed: a PATH folder that cannot be listed is passed over, and the write is still
    # asked as a hard link, never allowed
    (sysbin / "tool").write_text("#!/bin/sh\n")
    os.link(sysbin / "tool", proj / "notes.txt")
    sysbin.chmod(0o300)
    try:
        d = _write(tree, monkeypatch, _path(sysbin), proj / "notes.txt")
    finally:
        sysbin.chmod(0o755)
    assert d.verdict == ASK and "hard link" in d.reason, d


def test_a_bwrap_and_a_path_refusal_name_both_steps(tree, proj, sysbin, monkeypatch):
    # one fix round: the step names the bwrap problem and the PATH entry
    (proj / ".venv" / "bin").mkdir(parents=True)
    monkeypatch.setenv("VIRTUAL_ENV", str(proj / ".venv"))
    monkeypatch.setenv("PATH", _path(proj / ".venv" / "bin", sysbin))
    _confined_but_path(monkeypatch)
    monkeypatch.setattr(claude_settings, "sandbox_programs_reason", lambda *a, **k:
                        claude_settings.Reason("BWRAP-WHY", "BWRAP-STEP"))
    seen = {}

    def dispatch(action, cfg, guards):
        seen["action"] = action
        return Decision(ALLOW)
    monkeypatch.setattr(adapters, "dispatch", dispatch)
    adapters.decide(Action(SHELL, str(proj), command="ls", tool="Bash"), claude_sandbox=True)
    a = seen["action"]
    assert a.path_unsafe and "BWRAP-WHY" in a.unconfined_why and ".venv" in a.unconfined_why, a
    assert "BWRAP-STEP" in a.unconfined_step and "deactivate" in a.unconfined_step, a
