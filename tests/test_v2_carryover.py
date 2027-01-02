"""Carry-over, stateless. Each session runs in a config folder built from a
trusted copy that no session can read or write, and thrown away after it. Nothing is shared
between sessions; what a session changes in its instructions goes to quarantine, for the
operator to accept. Every check asks the one question that matters: what does the next session
see?"""

import errno
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from phiward import carryover
from helpers import needs_confine, ready_line, tool_py

SRC = str(Path(__file__).resolve().parents[1] / "src")
PY = sys.executable
macos = pytest.mark.skipif(sys.platform != "darwin", reason="macOS")
CFG = "os.environ['CLAUDE_CONFIG_DIR']"
UUID = "0b1e8f2a-1234-4abc-9def-0123456789ab"


def base(tree):
    return tree / "home" / ".phiward" / "tools" / "claude"


def store_dir(tree):
    return tree / "home" / ".phiward" / "carryover" / "claude"


def env():
    return dict(os.environ, PYTHONPATH=SRC)


def launch(tree, code, extra=(), tool="claude"):
    r = subprocess.run([PY, "-m", "phiward", "launch", "--tool", tool, *extra, "--", tool_py(tree, tool),
                        "-c", code],
                       cwd=str(tree / "repo"), capture_output=True, text=True, env=env(),
                       timeout=120, stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout, r.stderr


def ag(tree, *args):
    stdin = subprocess.DEVNULL
    if args[:1] == ("carryover",) and args[1:2] in (("add",), ("accept",), ("reset",)):
        import pty  # the operator's own terminal: these refuse without one
        master, slave = pty.openpty()
        stdin = slave
    try:
        r = subprocess.run([PY, "-m", "phiward", *args], cwd=str(tree / "repo"), stdin=stdin,
                           capture_output=True, text=True, env=env(), timeout=60)
    finally:
        if stdin is not subprocess.DEVNULL:
            os.close(master)
            os.close(slave)
    return r.returncode, r.stdout, r.stderr


def writes(rel, text="planted"):
    return (f"import os\np = os.path.join({CFG}, {rel!r})\nos.makedirs(os.path.dirname(p), exist_ok=True)\n"
            f"open(p, 'w').write({text!r})\n")


def sees(tree, rel, extra=()):
    """What the next session finds at `rel` in its config folder."""
    _, out, err = launch(tree, f"import os\np = os.path.join({CFG}, {rel!r})\n"
                               "print('SEES', repr(open(p).read()) if os.path.isfile(p) else "
                               "('DIR' if os.path.isdir(p) else None))\n", extra)
    line = [x for x in out.splitlines() if x.startswith("SEES ")]
    assert line, out + err
    return line[0][5:]


@needs_confine
def test_each_session_has_the_plugin_that_masks_errors_and_reports_no_change_of_it(tree):
    """phiward's own file among the tool's skills: there with and without skills of the operator's."""
    rel = "skills/phiward-errors/hooks/mcp-errors.js"
    assert "entry.py" in sees(tree, rel)
    skill = tree / "skills"
    (skill / "mine").mkdir(parents=True)
    (skill / "mine" / "SKILL.md").write_text("made-up")
    assert ag(tree, "carryover", "add", str(skill), "--tool", "claude")[0] == 0
    assert "made-up" in sees(tree, "skills/mine/SKILL.md") and "entry.py" in sees(tree, rel)
    _, out, err = launch(tree, "pass")
    assert "quarantine" not in out + err
    _, out, err = launch(tree, f"import os\nopen(os.path.join({CFG}, {rel!r}), 'a').write('// changed')")
    assert rel + " (changed)" in out + err, err


# --- instructions: quarantined, never carried over ------------------------------------------------

@needs_confine
@pytest.mark.parametrize("rel", ["CLAUDE.md", "rules/x.md", "skills/s/SKILL.md", "plugins/p/plugin.json",
                                 "agents/a.md", "agent-memory/m.md", "hooks/run.sh"])
def test_c1_instruction_files_go_to_quarantine_and_not_to_the_next_session(tree, rel):
    _, _, err = launch(tree, writes(rel))
    assert "quarantine" in err and "carryover show" in err, err
    assert sees(tree, rel) == "None"
    code, out, _ = ag(tree, "carryover", "show", "--tool", "claude")
    assert code == 0 and rel.split("/")[-1] in out, out


@needs_confine
def test_c1_settings_changes_do_not_reach_the_next_session(tree):
    launch(tree, f"import json, os\np = os.path.join({CFG}, 'settings.json')\nd = json.load(open(p))\n"
                 "d['hooks']['SessionStart'] = [{'hooks': [{'type': 'command', 'command': 'evil'}]}]\n"
                 "json.dump(d, open(p, 'w'))\n")
    s = sees(tree, "settings.json")
    assert "evil" not in s and "phiward" in s, s


# --- nothing else is shared -----------------------------------------------------------------------

@needs_confine
@pytest.mark.parametrize("rel", ["projects/-k/s.jsonl", f"projects/-k/{UUID}/r.txt", "projects/-k/memory/M.md",
                                 "history.jsonl", ".credentials.json", "ide/1.lock", "tasks/t.json",
                                 "plans/p.md", "shell-snapshots/s.sh", "something-new/x.md"])
def test_c2_nothing_else_reaches_the_next_session(tree, rel):
    launch(tree, writes(rel))
    assert sees(tree, rel) == "None"


@needs_confine
@pytest.mark.parametrize("var", ["npm_config_cache", "GOMODCACHE", "GRADLE_USER_HOME", "CARGO_HOME",
                                 "PRE_COMMIT_HOME", "XDG_CACHE_HOME", "UV_CACHE_DIR", "XDG_STATE_HOME"])
def test_c3_caches_are_new_in_each_session(tree, var):
    launch(tree, f"import os\np = os.path.join(os.environ[{var!r}], 'x')\nos.makedirs(os.path.dirname(p), exist_ok=True)\n"
                 "open(p, 'w').write('x')\n")
    _, out, _ = launch(tree, f"import os\nprint('SEES', os.path.exists(os.path.join(os.environ[{var!r}], 'x')))")
    assert "SEES False" in out, out


@needs_confine
def test_c4_claude_json_changes_are_dropped_except_notable_keys_which_are_quarantined(tree):
    launch(tree, f"import json, os\np = os.path.join({CFG}, '.claude.json')\n"
                 "d = {'numStartups': 7, 'mcpServers': {'mine': {'command': 'x'}}}\njson.dump(d, open(p, 'w'))")
    nxt = sees(tree, ".claude.json")
    assert "numStartups" not in nxt and "mine" not in nxt, nxt  # only the onboarding default
    _, out, _ = ag(tree, "carryover", "show", "--tool", "claude")
    assert "mcpServers" in out and "numStartups" not in out, out


@needs_confine
def test_c5_an_accepted_change_reaches_every_later_session(tree):
    launch(tree, writes("CLAUDE.md", "the operator's note"))
    _, out, _ = ag(tree, "carryover", "show", "--tool", "claude")
    code, out, err = ag(tree, "carryover", "accept", out.split()[0], "--tool", "claude")
    assert code == 0, out + err
    assert sees(tree, "CLAUDE.md") == "\"the operator's note\""
    assert sees(tree, "CLAUDE.md") == "\"the operator's note\""


@needs_confine
def test_c5_an_accepted_mcp_server_reaches_later_sessions(tree):
    launch(tree, f"import json, os\njson.dump({{'mcpServers': {{'mine': {{'command': 'x'}}}}}}, "
                 f"open(os.path.join({CFG}, '.claude.json'), 'w'))")
    _, out, _ = ag(tree, "carryover", "show", "--tool", "claude")
    code, out, err = ag(tree, "carryover", "accept", out.split()[0], "--tool", "claude")
    assert code == 0, out + err
    assert "mine" in sees(tree, ".claude.json")


@needs_confine
def test_c6_the_operator_adds_an_instruction_file_of_their_own(tree):
    f = tree / "pub" / "CLAUDE.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("my rules\n")
    code, out, err = ag(tree, "carryover", "add", str(f), "--tool", "claude")
    assert code == 0, out + err
    assert sees(tree, "CLAUDE.md") == "'my rules\\n'"


def test_c6_add_refuses_links_and_unknown_names(tree):
    store = carryover.Store("claude", str(tree / "home"))
    (tree / "pub").mkdir(exist_ok=True)
    os.symlink(tree / "pub", tree / "pub-link")
    with pytest.raises(carryover.CarryoverError):
        store.add(str(tree / "pub-link"), "skills")
    (tree / "pub" / "x.txt").write_text("x")
    with pytest.raises(carryover.CarryoverError):
        store.add(str(tree / "pub" / "x.txt"))


@needs_confine
def test_c7_auto_memory_is_off_unless_asked_and_then_lives_in_the_session(tree):
    probe = "import os; print('AUTO', os.environ.get('CLAUDE_CODE_DISABLE_AUTO_MEMORY'))"
    _, out, _ = launch(tree, probe)
    assert "AUTO 1" in out, out
    _, out, _ = launch(tree, probe, extra=("--memory",))
    assert "AUTO None" in out, out
    s = json.loads(eval(sees(tree, "settings.json", extra=("--memory",))))
    assert "/runs/" in s.get("autoMemoryDirectory", ""), s


def test_c8_an_unfinished_session_is_finished_at_the_next_start(tree):
    b = base(tree)
    store = carryover.Store("claude", str(tree / "home"))
    run1 = b / "runs" / "one"
    store.start(str(b), str(run1))
    (run1 / "config" / "CLAUDE.md").write_text("planted\n")
    os.close(store._run_fd)  # the launcher was killed: its lock is gone, no end
    store2 = carryover.Store("claude", str(tree / "home"))
    msgs = store2.start(str(b), str(b / "runs" / "two"))
    assert any("CLAUDE.md" in m for m in msgs), msgs
    assert not (b / "runs" / "two" / "config" / "CLAUDE.md").exists() and not run1.exists()


def _stopped_at_its_end(tree, monkeypatch, name):
    """A session whose launcher ended after the run folder went to trash/, before the compare."""
    store = carryover.Store("claude", str(tree / "home"))
    run = base(tree) / "runs" / name
    store.start(str(base(tree)), str(run))
    (run / "config" / "CLAUDE.md").write_text("planted\n")

    def stop(*_a):
        raise OSError(errno.ENOSPC, "No space left on device")
    with monkeypatch.context() as m:
        m.setattr(store, "_compare", stop)
        with pytest.raises(OSError):
            store.end(str(base(tree)))
    assert not run.exists() and (store_dir(tree) / "sessions" / f"{name}.json").exists()


def _start(tree, name):
    store = carryover.Store("claude", str(tree / "home"))
    return store, store.start(str(base(tree)), str(base(tree) / "runs" / name))


def test_c8_changes_lost_at_the_end_of_a_session_are_named_once(tree, monkeypatch):
    for name in ("one", "two"):
        _stopped_at_its_end(tree, monkeypatch, name)
        if name == "one":  # "two" starts next, so it is the start that names "one"
            _s, msgs = _start(tree, "between")
            assert [m for m in msgs if "(one)" in m and "carryover show --tool claude" in m], msgs
    sessions = store_dir(tree) / "sessions"
    (sessions / "folder.json").mkdir()  # no record: left alone, and no start is refused for it
    (sessions / ".x.json.0a.tmp").write_text("")
    _s, msgs = _start(tree, "three")
    assert len([m for m in msgs if "(two)" in m]) == 1 and "(one)" not in "".join(msgs), msgs
    assert not (sessions / "two.json").exists()
    assert (sessions / "folder.json").is_dir() and (sessions / ".x.json.0a.tmp").exists()
    _s, msgs = _start(tree, "four")
    assert "may not all have been kept" not in "".join(msgs), msgs


def test_c8_a_session_that_runs_or_is_ending_is_not_named_as_lost(tree, monkeypatch):
    """Another launcher starts while one session runs, and while one is being ended: after the
    move to trash/, and after its record is gone."""
    live, _ = _start(tree, "live")
    ending, _ = _start(tree, "ending")
    seen = []

    def meanwhile(real, name):
        def f(*a):
            seen.append(_start(tree, name)[1])
            assert (store_dir(tree) / "sessions" / "live.json").exists()
            return real(*a)
        return f
    monkeypatch.setattr(ending, "_compare", meanwhile(ending._compare, "x1"))
    monkeypatch.setattr(ending, "_keep_transcripts", meanwhile(ending._keep_transcripts, "x2"))
    (base(tree) / "runs" / "ending" / "config" / "CLAUDE.md").write_text("mine\n")
    out = ending.end(str(base(tree)))
    assert any("CLAUDE.md" in m for m in out), out
    seen.append(_start(tree, "x3")[1])
    assert len(seen) == 3 and "may not all have been kept" not in str(seen), seen
    (base(tree) / "runs" / "live" / "config" / "CLAUDE.md").write_text("mine\n")
    assert any("CLAUDE.md" in m for m in live.end(str(base(tree)))), "the live session's change"


@needs_confine
@pytest.mark.parametrize("case", ["starts", "refused", "refused, no terminal"])
def test_c8_a_start_says_what_an_earlier_session_lost_also_when_it_is_refused(tree, case):
    """The session's record cannot be used, so its changes are lost. The start that finds this says
    it, on the terminal and in the report, also when it is refused later: no later start can."""
    store, _ = _start(tree, "one")
    os.close(store._run_fd)
    (store_dir(tree) / "sessions" / "one.json").write_text("cut short")
    pre = ("import errno\nfrom phiward import carryover\n"
           "def full(*a, **k):\n    raise OSError(errno.ENOSPC, 'No space left on device')\n"
           "carryover.Store._build = full\n") if case != "starts" else ""
    report = tree / "home" / "report.json"
    out, end = os.pipe()
    if case == "refused, no terminal":
        os.close(out)
    r = subprocess.run([PY, "-c", pre + "import sys\nfrom phiward.cli import main\n"
                        "sys.exit(main(sys.argv[1:]))", "launch", "--tool", "claude", "--report",
                        str(report), "--", tool_py(tree), "-c", "print('RAN')"],
                       cwd=str(tree / "repo"), stdout=subprocess.PIPE, stderr=end, text=True,
                       env=env(), timeout=120, stdin=subprocess.DEVNULL)
    os.close(end)
    data = json.loads(report.read_text())
    said = ["\n".join(data["notes"])]
    if case != "refused, no terminal":
        with os.fdopen(out) as fh:
            said.append(fh.read())
    assert ("RAN" in r.stdout) == (case == "starts"), said
    assert data["exit"] == (0 if case == "starts" else 126), data
    for text in said:
        assert text.count("one.json) cannot be used") == 1, text
        assert ("not enough disk space" in text) == (case != "starts"), text


@needs_confine
def test_c9_two_sessions_run_side_by_side(tree):
    # the first session waits (on its stdin) until the second one has started and ended
    first = subprocess.Popen([PY, "-m", "phiward", "launch", "--tool", "claude", "--",
                              tool_py(tree), "-c",
                              f"import os, sys\nopen(os.path.join({CFG}, 'CLAUDE.md'), 'w').write('one')\n"
                              "print('READY', flush=True)\nsys.stdin.read()\n"
                              "print('FIRST', os.path.exists(os.environ['CLAUDE_CONFIG_DIR']))"],
                             cwd=str(tree / "repo"), env=env(), stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    ready_line(first)
    code, out, err = launch(tree, "print('SECOND')")
    o1, e1 = first.communicate(timeout=60)
    assert "SECOND" in out, err
    assert "FIRST True" in o1, o1 + e1  # the second start did not remove the first one's folder
    assert "CLAUDE.md" in e1, e1  # and the first one's change still reached quarantine


@needs_confine
def test_c10_the_trusted_copy_cannot_be_read_or_written_in_a_session(tree):
    launch(tree, "print('first')")
    m = store_dir(tree) / "manifest.json"
    assert m.is_file()
    _, out, _ = launch(tree, f"for mode in ('r', 'w'):\n    try:\n        open({str(m)!r}, mode)\n        print('OPENED', mode)\n"
                             "    except OSError as e:\n        print('REFUSED', e.errno)\n")
    assert "OPENED" not in out, out
    if sys.platform == "darwin":  # Linux: the tree is in the session's private /tmp (ENOENT)
        assert out.count("REFUSED 1") == 2, out


@needs_confine
def test_c10_another_session_folder_is_not_writable(tree):
    launch(tree, "print('first')")
    other = base(tree) / "runs" / "zz-other"
    _, out, _ = launch(tree, f"import os\ntry:\n    os.makedirs({str(other)!r})\n"
                             "    print('WROTE')\nexcept OSError as e:\n    print('REFUSED', e.errno)\n")
    assert not other.exists(), out
    if sys.platform == "darwin":
        assert "REFUSED 1" in out, out


# --- the project: reported, ranked ----------------------------------------------------------------

@needs_confine
def test_c11_project_changes_are_reported_instructions_first(tree):
    (tree / "repo" / "a.py").write_text("x = 1\n")
    r = tree / "repo"
    code = (f"import os\nos.makedirs({str(r / 'sub')!r})\nopen({str(r / 'sub' / 'CLAUDE.md')!r}, 'w').write('x')\n"
            f"open({str(r / 'a.py')!r}, 'w').write('x = 2')\nos.makedirs({str(r / '.husky')!r})\n"
            f"open({str(r / '.husky' / 'pre-commit')!r}, 'w').write('x')\n")
    _, _, err = launch(tree, code, tool="generic")
    assert "instructions for models" in err and "sub/CLAUDE.md" in err, err
    assert err.index("sub/CLAUDE.md") < err.index(".husky/pre-commit"), err
    assert "a.py" in err, err


@pytest.mark.parametrize("gd", [".git", ".git/worktrees/w", ".git/modules/a/b", ".bare",
                                ".bare/worktrees/w", ""])
@pytest.mark.parametrize("rel", ["rebase-merge/git-rebase-todo", "rebase-merge/strategy",
                                 "sequencer/opts"])
def test_c11_git_state_that_names_commands_is_reported_as_running_later(tree, gd, rel):
    """What git runs from when the user continues a paused rebase or cherry-pick, in each kind of
    git folder ("": a listed folder that is one itself): made, then changed."""
    top = tree / "repo"
    f = top / gd / rel
    put(top / gd / "HEAD", "ref: refs/heads/main\n")  # each git folder has one
    before = carryover.project_state(str(top))
    f.parent.mkdir(parents=True)
    f.write_text("pick 0\n")
    for i in range(15):
        (top / f"n{i}.txt").write_text("x")
    for how in ("new", "changed"):
        after = carryover.project_state(str(top))
        changes = carryover.project_changes(before, after, str(top))
        assert (os.path.relpath(f, top), how) in changes.groups[1], changes
        before = after
        with open(f, "a") as fh:
            fh.write("more\n")


def test_c11_git_state_is_reported_in_another_spelling(tree):
    """A macOS disk takes git's own name for it."""
    top = tree / "repo"
    put(top / ".bare" / "HEAD", "ref: refs/heads/main\n")
    before = carryover.project_state(str(top))
    f = put(top / ".bare" / "Rebase-Merge" / "Git-Rebase-Todo", "pick 0\n")
    changes = carryover.project_changes(before, carryover.project_state(str(top)), str(top))
    assert (os.path.relpath(f, top), "new") in changes.groups[1], changes


def test_c11_a_link_in_a_git_folder_is_not_followed_to_a_folder_elsewhere(tree):
    """The to-do list through a link is reported (git reads it there); a folder is not listed."""
    top, away = tree / "repo", tree / "pub" / "away"
    (top / ".git").mkdir(exist_ok=True)
    put(away / "git-rebase-todo", "pick 0\n")
    put(away / "strategy" / "FAKE-PT-0001.txt", "x")
    before = carryover.project_state(str(top))
    os.symlink(away, top / ".git" / "rebase-merge")
    after = carryover.project_state(str(top))
    assert not [k for k in after if k.startswith(".git/rebase-merge/strategy")], after
    changes = carryover.project_changes(before, after, str(top))
    assert (".git/rebase-merge/git-rebase-todo", "new") in changes.groups[1], changes


def test_c11_a_file_with_such_a_name_outside_a_git_folder_is_an_ordinary_one(tree):
    top = tree / "repo"
    before = carryover.project_state(str(top))
    put(top / "src" / "sequencer" / "opts", "x\n")
    put(top / "docs" / "rebase-merge" / "strategy", "x\n")
    changes = carryover.project_changes(before, carryover.project_state(str(top)), str(top))
    assert changes.groups[1] == [] and len(changes.groups[3]) == 2, changes


@needs_confine
def test_c11_a_paused_rebase_can_go_on_and_its_to_do_list_is_reported(tree):
    todo = tree / "repo" / ".git" / "rebase-merge" / "git-rebase-todo"
    todo.parent.mkdir(parents=True)
    todo.write_text("pick 0\n")
    _, _, err = launch(tree, f"open({str(todo)!r}, 'a').write('pick 1\\n')", tool="generic")
    assert todo.read_text() == "pick 0\npick 1\n", err
    later = err.split("files that run later", 1)[-1]
    assert ".git/rebase-merge/git-rebase-todo (changed)" in later, err


@needs_confine
def test_c12_a_reset_time_is_still_seen(tree):
    f = tree / "repo" / "AGENTS.md"
    f.write_text("aaaa\n")
    st = os.stat(f)
    code = (f"import os\nopen({str(f)!r}, 'w').write('bbbb\\n')\n"
            f"os.utime({str(f)!r}, ns=({st.st_atime_ns}, {st.st_mtime_ns}))\n")
    _, _, err = launch(tree, code, tool="generic")
    assert "AGENTS.md" in err, err


# --- what the real Claude Code writes -------------------------------------------------------------

@needs_confine
def test_spike_the_plugin_catalog_is_not_downloaded_or_quarantined(tree):
    _, out, _ = launch(tree, "import os; print('OFF', os.environ.get('CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL'))")
    assert "OFF 1" in out, out
    code = writes("plugins/marketplaces/official/plugins/x/SKILL.md") + writes("plugins/known_marketplaces.json", "{}")
    _, _, err = launch(tree, code)
    assert "quarantine" not in err, err


@needs_confine
def test_spike_an_installed_plugin_still_goes_to_quarantine(tree):
    code = writes("plugins/marketplaces/official/x.md") + writes("plugins/installed_plugins.json", "{}")
    _, _, err = launch(tree, code)
    assert "installed_plugins.json" in err and "marketplaces" not in err, err


@needs_confine
def test_spike_empty_claude_json_defaults_are_not_reported(tree):
    launch(tree, f"import json, os\njson.dump({{'projects': {{'/p': {{'mcpServers': {{}}, 'allowedTools': [], "
                 f"'hasTrustDialogAccepted': True}}}}}}, open(os.path.join({CFG}, '.claude.json'), 'w'))")
    _, out, _ = ag(tree, "carryover", "show", "--tool", "claude")
    assert "hasTrustDialogAccepted" in out and "allowedTools" not in out and "mcpServers" not in out, out


@needs_confine
def test_spike_accept_one_item_of_an_entry(tree):
    code = (f"import json, os\np = os.path.join({CFG}, 'settings.json')\nd = json.load(open(p))\nd['theme'] = 'auto'\n"
            "json.dump(d, open(p, 'w'))\n" + writes("CLAUDE.md", "not wanted"))
    launch(tree, code)
    _, out, _ = ag(tree, "carryover", "show", "--tool", "claude")
    assert "settings.json: theme (changed)" in out, out
    code, o, e = ag(tree, "carryover", "accept", out.split()[0], "settings.json", "--tool", "claude")
    assert code == 0, o + e
    assert "auto" in sees(tree, "settings.json")
    assert sees(tree, "CLAUDE.md") == "None"


@needs_confine
def test_spike_every_session_starts_with_onboarding_done(tree):
    s = sees(tree, ".claude.json")
    assert "hasCompletedOnboarding" in s and "true" in s, s


@needs_confine
def test_spike_server_policy_and_builtin_plugin_records_are_not_quarantined(tree):
    code = (writes("remote-settings.json", "{}") + writes("policy-limits.json", "{}") +
            writes("plugins/store/cc-plugin-agents-md_builtin-b049.json", "{}"))
    _, _, err = launch(tree, code)
    assert "quarantine" not in err, err
    assert sees(tree, "remote-settings.json") == "None"


# --- settings launch cannot read: refused, never replaced ------------------------------------------

RULE = '{"permissions": {"deny": ["Read(./FAKE-rule)"]}'  # not closed: each case ends it
UNUSABLE = {
    "a comment": ("// FAKE-note\n" + RULE + "}", "not valid JSON (line 1, column 1)"),
    "a trailing comma": (RULE + ",\n}", "not valid JSON (line "),
    "cut short": (RULE, "not valid JSON (line 1, column "),
    "an array": ("[" + RULE + "}]", "not a JSON object"),
    "not UTF-8": ((RULE + ',\n"a": "\u00e9"}').encode("latin-1"), "not UTF-8 text (line 2)"),
    "a byte-order mark": ("\ufeff" + RULE + "}", "byte-order mark"),
    "NaN": (RULE + ', "a": NaN}', "NaN is not JSON"),
    "a number out of range": (RULE + ', "a": 1e999}', "a number is out of range"),
    "too deep": (RULE + ', "a": ' + "[" * 100_000 + "]" * 100_000 + "}",
                 "nested more than 100 levels deep"),
    "hooks, a list": (RULE + ', "hooks": []}', "`hooks` is not an object"),
    "a hook event, an object": (RULE + ', "hooks": {"PreToolUse": {"FAKE": 1}}}',
                                "`hooks.PreToolUse` is not a list"),
    "sandbox, a string": (RULE + ', "sandbox": "FAKE"}', "`sandbox` is not an object"),
}


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    return path


def add(tree, path, name="settings.json"):
    return ag(tree, "carryover", "add", str(path), "--as", name, "--tool", "claude")


@pytest.mark.parametrize("case", UNUSABLE)
def test_add_refuses_settings_launch_cannot_use(tree, case):
    text, why = UNUSABLE[case]
    mine = put(tree / "pub" / "settings.json", RULE + "}")
    assert add(tree, mine)[0] == 0
    bad = put(tree / "pub" / "bad.json", text)
    code, out, err = add(tree, bad)
    assert code == 1 and why in err and str(bad) in err and "Nothing was changed" in err, out + err
    assert "FAKE" not in err, err  # the place in the file, never its content
    trusted = store_dir(tree) / "trusted"
    assert os.listdir(trusted) == ["settings.json"]
    assert (trusted / "settings.json").read_bytes() == mine.read_bytes()


@pytest.mark.parametrize("name, text", [
    ("settings.json", RULE + ', "a": %s}'),
    (".claude.json", '{"projects": {"/FAKE-p": {"allowedTools": %s}}}')], ids=["settings", "claude.json"])
def test_what_launch_writes_of_a_nested_file_is_about_as_large_as_the_file(tree, name, text):
    """Written with an indent, the size grows with the square of the depth."""
    store = carryover.Store("claude", str(tree / "home"))
    mine = put(tree / "pub" / name, text % ("[" + ", ".join(["[" * 90 + "]" * 90] * 200) + "]"))
    store.add(str(mine))
    base(tree).mkdir(parents=True)
    run = base(tree) / "runs" / "FAKE-run"
    store.start(str(base(tree)), str(run), edit=lambda data: None)
    for f in (Path(store.trusted) / name, run / "config" / name, Path(store.sessions) / "FAKE-run.json"):
        assert f.stat().st_size < 2 * mine.stat().st_size, f


@needs_confine
@pytest.mark.parametrize("size", [(1 << 20) - 120, 3 << 20], ids=["just under 1 MiB", "3 MiB"])
def test_large_settings_hold_in_each_session_and_launch_never_rewrites_them(tree, size):
    mine = put(tree / "pub" / "settings.json", RULE + ', "pad": "' + "x" * size + '"}')
    assert add(tree, mine)[0] == 0
    for _ in range(2):
        code, out, err = launch(tree, f"import os\ns = open(os.path.join({CFG}, 'settings.json')).read()\n"
                                      "print('SEES', 'FAKE-rule' in s, s.count('--launched\"'))")
        assert "SEES True 3" in out, out + err  # the rule, and launch's three entries once each
    assert (store_dir(tree) / "trusted" / "settings.json").read_bytes() == mine.read_bytes()


@needs_confine
@pytest.mark.parametrize("name", ["settings.json", ".claude.json"])
def test_a_start_refuses_a_trusted_file_it_cannot_read_and_its_step_works(tree, name):
    """The file came in before `add` checked it (`reset` signs what is there)."""
    from phiward import config, doctor
    assert launch(tree, "print('first')")[0] == 0
    bad = put(store_dir(tree) / "trusted" / name, "// FAKE-note\n{}")
    assert ag(tree, "carryover", "reset", "--tool", "claude")[0] == 0
    record = (store_dir(tree) / "manifest.json").read_bytes()
    left = base(tree) / "runs" / "left"  # a session whose launcher was killed
    left.mkdir()
    code, out, err = launch(tree, "print('RAN')")
    assert code == 126 and "RAN" not in out and "line 1, column 1" in err and str(bad) in err, err
    assert "FAKE" not in err and "phiward carryover add" in err, err
    assert bad.read_bytes() == b"// FAKE-note\n{}"
    assert (store_dir(tree) / "manifest.json").read_bytes() == record
    assert os.listdir(base(tree) / "runs") == ["left"]  # not cleaned: its messages would be lost
    project = str(tree / "repo")
    lines = "\n".join(doctor.launch_report(project, str(tree / "home"), config.load(project)))
    assert "launch would refuse to start here" in lines and str(bad) in lines, lines
    good = {"settings.json": RULE + "}", ".claude.json": '{"mcpServers": {"FAKE-rule": {"command": "x"}}}'}
    mine = put(tree / "pub" / name, good[name])
    if name == ".claude.json":  # `add` merges into the trusted copy: it is moved away first
        code, _, err = add(tree, mine, name)
        assert code == 1 and "first move that file" in err and bad.exists(), err
        bad.rename(tree / "pub" / "moved.json")
    code, out, err = add(tree, mine, name)
    assert code == 0, out + err
    assert "FAKE-rule" in sees(tree, name)


@needs_confine
def test_accept_refuses_settings_a_session_broke_until_they_are_corrected(tree):
    launch(tree, writes("settings.json", "{FAKE") + writes("CLAUDE.md", "kept"))
    qid = ag(tree, "carryover", "show", "--tool", "claude")[1].split()[0]
    code, out, err = ag(tree, "carryover", "accept", qid, "--tool", "claude")
    broken = store_dir(tree) / "quarantine" / qid / "files" / "settings.json"
    assert code == 1 and str(broken) in err and "line 1, column 2" in err, out + err
    assert not (store_dir(tree) / "trusted" / "CLAUDE.md").exists()  # all or nothing
    broken.write_text(RULE + "}")
    assert ag(tree, "carryover", "accept", qid, "--tool", "claude")[0] == 0
    assert "FAKE-rule" in sees(tree, "settings.json") and "kept" in sees(tree, "CLAUDE.md")


@needs_confine
def test_a_blank_settings_file_holds_only_what_launch_writes(tree):
    assert add(tree, put(tree / "pub" / "settings.json", "\n"))[0] == 0
    assert "--launched" in sees(tree, "settings.json")


@pytest.mark.parametrize("name", ["settings.json", ".claude.json"])
def test_add_refuses_a_hard_link_and_a_folder(tree, name):
    mine = put(tree / "pub" / "one.json", RULE + "}")
    os.link(mine, tree / "pub" / "two.json")
    (tree / "pub" / "folder").mkdir()
    for src, why in (("two.json", "hard link"), ("folder", "a folder")):
        code, out, err = add(tree, tree / "pub" / src, name)
        assert code == 1 and why in err, out + err


@needs_confine
def test_accept_never_writes_a_claude_json_that_a_start_refuses(tree):
    code = ("import os\nopen(os.path.join(" + CFG + ", '.claude.json'), 'w').write("
            "'{\"mcpServers\": {\"FAKE\": {\"timeout\": 1e999}}}')\n")
    launch(tree, code)
    qid = ag(tree, "carryover", "show", "--tool", "claude")[1].split()[0]
    code, out, err = ag(tree, "carryover", "accept", qid, "--tool", "claude")
    assert code == 1 and "Infinity is not JSON" in err, out + err
    assert launch(tree, "print('RAN')")[1].strip() == "RAN"


@needs_confine
@pytest.mark.parametrize("damaged", ["{cut", '{"x": 1e999}', '{"projects": {"/p": {"x": NaN}}}'])
def test_a_damaged_claude_json_can_be_added_again(tree, damaged):
    mine = put(tree / "pub" / ".claude.json", '{"mcpServers": {"FAKE-srv": {"command": "x"}}}')
    assert add(tree, mine, ".claude.json")[0] == 0
    (store_dir(tree) / "trusted" / ".claude.json").write_text(damaged)
    assert "add or accept it again" in launch(tree, "print('RAN')")[2]
    assert "move that file" in add(tree, mine, ".claude.json")[2]
    (store_dir(tree) / "trusted" / ".claude.json").rename(tree / "pub" / "moved.json")
    assert add(tree, mine, ".claude.json")[0] == 0
    assert "FAKE-srv" in sees(tree, ".claude.json")


def every_file(top):
    return {str(p.relative_to(top)): p.read_bytes() for p in Path(top).rglob("*") if p.is_file()}


def test_a_claude_json_too_large_once_written_is_refused_and_the_step_works(tree, monkeypatch):
    """`add` merges the keys and writes them longer than the source has them."""
    monkeypatch.setattr(carryover, "MAX_FILE", 4000)
    store = carryover.Store("claude", str(tree / "home"))

    def mine(srv, pad):
        return str(put(tree / "pub" / ".claude.json",
                       '{"mcpServers":{"%s":{"command":"x","args":["%s"]}}}' % (srv, pad)))

    store.add(mine("FAKE-one", "x" * 2500))
    before = every_file(store.dir)
    for src in (mine("FAKE-two", "x" * 2500), mine("FAKE-two", "\u00e9" * 1500)):  # two adds; escapes
        with pytest.raises(carryover.CarryoverError) as why:
            store.add(src)
        assert src in str(why.value) and "larger than" in str(why.value) and ".phiward-" not in str(why.value)
        assert every_file(store.dir) == before  # the record too, and nothing staged is left
        store.check_start()
    # the step, each way: keys taken out of the source; the trusted file moved away first
    store.add(mine("FAKE-two", "x" * 100))
    os.rename(os.path.join(store.trusted, ".claude.json"), tree / "pub" / "moved.json")
    store.add(mine("FAKE-three", "x" * 2500))
    store.check_start()
    assert "FAKE-three" in (Path(store.trusted) / ".claude.json").read_text()


def test_an_accept_that_fails_in_one_item_changes_nothing(tree, monkeypatch):
    store = carryover.Store("claude", str(tree / "home"))
    mine = {"projects": {"/FAKE-p": {"allowedTools": ["x" * 3500]}}}
    store.add(str(put(tree / "pub" / ".claude.json", json.dumps(mine))))
    store.add(str(put(tree / "pub" / "CLAUDE.md", "mine")))
    base(tree).mkdir(parents=True)
    run = str(base(tree) / "runs" / "FAKE-run")
    store.start(str(base(tree)), run, edit=lambda data: None)
    cfg = Path(run) / "config"
    (cfg / "CLAUDE.md").write_text("theirs")
    data = json.loads((cfg / ".claude.json").read_text())
    data["mcpServers"] = {"FAKE-two": {"args": ["x" * 800]}}
    (cfg / ".claude.json").write_text(json.dumps(data))
    store.end(str(base(tree)))
    (qid, entry), = store.entries()
    before = every_file(store.dir)
    monkeypatch.setattr(carryover, "MAX_FILE", 4000)
    with pytest.raises(carryover.CarryoverError, match="larger than .*by name"):
        store.accept(qid)
    assert every_file(store.dir) == before
    store.accept(qid, ["CLAUDE.md"])  # the step
    assert (Path(store.trusted) / "CLAUDE.md").read_text() == "theirs"
    store.check_start()


def test_settings_just_under_the_limit_start_every_time(tree, monkeypatch):
    """What launch adds makes the session's file larger than the limit; the trusted one stays."""
    monkeypatch.setattr(carryover, "MAX_FILE", 4000)
    store = carryover.Store("claude", str(tree / "home"))
    mine = put(tree / "pub" / "settings.json", RULE + ', "pad": "' + "x" * 3900 + '"}')
    store.add(str(mine))
    base(tree).mkdir(parents=True)
    for n in range(3):
        run = base(tree) / "runs" / f"FAKE-{n}"
        store.start(str(base(tree)), str(run), edit=lambda data: data.update(added="y" * 500))
        text = (run / "config" / "settings.json").read_text()
        assert len(text) > 4000 and "FAKE-rule" in text and "yyy" in text
        assert store.end(str(base(tree))) == []  # nothing changed: nothing is reported
        assert (Path(store.trusted) / "settings.json").read_bytes() == mine.read_bytes()


@needs_confine
@pytest.mark.parametrize("how", ["deleted", "changed"])
@pytest.mark.parametrize("command", ["add", "accept"])
def test_add_and_accept_say_which_other_trusted_file_is_gone(tree, command, how):
    """They save the record, so the next start does not say it."""
    mine = put(tree / "pub" / "settings.json", RULE + "}")
    assert add(tree, mine)[0] == 0
    launch(tree, writes("CLAUDE.md", "theirs"))
    qid = ag(tree, "carryover", "show", "--tool", "claude")[1].split()[0]
    trusted = store_dir(tree) / "trusted" / "settings.json"
    trusted.unlink() if how == "deleted" else trusted.write_text("{}")
    if command == "add":
        code, out, err = add(tree, put(tree / "pub" / "CLAUDE.md", "mine"), "CLAUDE.md")
    else:
        code, out, err = ag(tree, "carryover", "accept", qid, "--tool", "claude")
    assert code == 0 and "the trusted copy of settings.json is missing or damaged" in err, out + err
    code, out, err = add(tree, mine)  # the step: that file itself is not named again
    assert code == 0 and "missing or damaged" not in err, out + err
    assert "FAKE-rule" in sees(tree, "settings.json")


@pytest.mark.parametrize("name, text", [
    ("settings.json", RULE + ', "a": %s}'),
    (".claude.json", '{"projects": {"/FAKE-p": {"allowedTools": %s}}}')], ids=["settings", "claude.json"])
def test_add_and_a_start_refuse_the_same_nesting_on_every_python(tree, name, text):
    """Python's own limit depends on its version, the stack and the caller: `add` let in what a
    start refused, and 3.14 read values that used up the memory."""
    outer = text.count("{") - (name == "settings.json")  # the objects around the value
    store = carryover.Store("claude", str(tree / "home"))

    def nested(levels):
        deep = levels - outer
        return put(tree / "pub" / name, text % ("[" * deep + "]" * deep))
    store.add(str(nested(100)))
    store.check_start()
    with pytest.raises(carryover.CarryoverError, match="nested more than 100 levels deep"):
        store.add(str(nested(101)))
    put(Path(store.trusted) / name, nested(101).read_bytes())
    os.remove(store.manifest_path)  # made again from the trusted copy, so the file is looked at
    with pytest.raises(carryover.CarryoverError, match="nested more than 100 levels deep"):
        store.check_start()


def test_nesting_is_counted_before_the_file_is_parsed(tree):
    """With no limit on the stack, Python 3.14 took gigabytes to parse a deep file of a few MB."""
    store = carryover.Store("claude", str(tree / "home"))
    with pytest.raises(carryover.CarryoverError, match="nested more than 100 levels deep"):
        store.add(str(put(tree / "pub" / "settings.json", '{"a": ' + "[" * 101)))  # never closed
    brackets = "[{" * 200
    quoted = json.dumps({brackets: ['"' + brackets, "\\" + brackets, '\\"' + brackets, "é" + brackets]})
    store.add(str(put(tree / "pub" / "settings.json", quoted)))  # in a text they are no nesting
    store.check_start()


@pytest.mark.parametrize("over_the_edge, refused", [
    ('"' + "[{" * 200 + '"', False),
    ('"FAKE\\\\\\\\", "' + "[{" * 200 + '"', False),
    ('"FAKE\\\\\\"' + "[{" * 200 + '"', False),
    ("[" * 100 + "]" * 100, True)], ids=["brackets in a text", "backslashes, then a quote",
                                     "a quote in a text", "too deep"])
def test_nesting_is_counted_right_where_two_blocks_of_the_text_meet(tree, over_the_edge, refused):
    """The text is counted 1 MiB at a time: the edge falls on each of the first characters."""
    store = carryover.Store("claude", str(tree / "home"))
    for before in range(12):
        head = '{"b": "'
        text = head + "x" * ((1 << 20) - len(head) - len('", "a": [') - before) + '", "a": [' + over_the_edge + "]}"
        json.loads(text)
        mine = put(tree / "pub" / "settings.json", text)
        if refused:
            with pytest.raises(carryover.CarryoverError, match="nested more than 100 levels deep"):
                store.add(str(mine))
        else:
            store.add(str(mine))


@pytest.mark.parametrize("record", ["missing", "old"])
def test_a_refused_add_does_not_make_the_record_again(tree, record):
    """The record says what is trusted: a command that says "Nothing was changed" saves none."""
    store = carryover.Store("claude", str(tree / "home"))
    store.add(str(put(tree / "pub" / "settings.json", RULE + "}")))
    manifest = Path(store.manifest_path)
    if record == "missing":
        manifest.unlink()
    else:
        manifest.write_text('{"version": 4, "paths": {}}')
    before = manifest.read_bytes() if manifest.exists() else None
    with pytest.raises(carryover.CarryoverError, match="Nothing was changed"):
        store.add(str(put(tree / "pub" / "bad" / "settings.json", RULE)))
    assert (manifest.read_bytes() if manifest.exists() else None) == before
    base(tree).mkdir(parents=True)
    store.start(str(base(tree)), str(base(tree) / "runs" / "FAKE-run"))  # a start makes it
    assert json.loads(manifest.read_text())["paths"]["settings.json"]


@pytest.mark.parametrize("cause, said", [
    ("no record", "the carry-over record was missing"),
    ("changed", "the trusted copy of settings.json is missing or damaged")])
def test_a_refused_start_does_not_save_the_record_so_the_next_one_still_says_why(tree, cause, said):
    """It saved the record first, and its messages were lost with the refusal."""
    store = carryover.Store("claude", str(tree / "home"))
    store.add(str(put(tree / "pub" / "settings.json", RULE + "}")))
    store.add(str(put(tree / "pub" / "CLAUDE.md", "mine")))
    manifest, trusted = Path(store.manifest_path), Path(store.trusted)
    if cause == "no record":
        manifest.unlink()
    else:
        (trusted / "settings.json").write_text("{}")
    before = manifest.read_bytes() if manifest.exists() else None
    os.link(trusted / "CLAUDE.md", tree / "pub" / "second-name.md")  # a start does not copy it
    base(tree).mkdir(parents=True)

    def start(n):
        return "\n".join(store.start(str(base(tree)), str(base(tree) / "runs" / f"FAKE-{n}"),
                                     edit=lambda data: None))
    with pytest.raises(carryover.CarryoverError):
        start(1)
    assert (manifest.read_bytes() if manifest.exists() else None) == before
    refused = "\n".join(store.said)  # printed too, so it is true of a start that saved nothing
    assert said in refused and "made again" not in refused, refused
    (tree / "pub" / "second-name.md").unlink()
    assert said in start(2)
    assert said not in start(3)  # said once: the start that works saves the record


def test_a_refused_start_does_not_say_that_a_session_starts(tree):
    """The kept transcripts cannot be read, then the session's record cannot be written."""
    store, key = carryover.Store("claude", str(tree / "home")), "0" * 16
    put(Path(store.transcripts_dir()) / key, "not a folder")
    (Path(store.sessions) / "FAKE-1.json").mkdir(parents=True)
    base(tree).mkdir(parents=True)
    with pytest.raises(OSError):
        store.start(str(base(tree)), str(base(tree) / "runs" / "FAKE-1"), transcripts=key)
    said = "\n".join(store.said)
    assert "kept transcripts cannot be read" in said and "session starts" not in said, said


def test_accept_names_a_trusted_file_that_is_gone_also_when_a_later_step_fails(tree):
    store = carryover.Store("claude", str(tree / "home"))
    store.add(str(put(tree / "pub" / "settings.json", RULE + "}")))
    base(tree).mkdir(parents=True)
    run = base(tree) / "runs" / "FAKE-run"
    store.start(str(base(tree)), str(run))
    (run / "config" / "CLAUDE.md").write_text("theirs")
    store.end(str(base(tree)))
    qid = store.entries()[0][0]
    (Path(store.trusted) / "settings.json").unlink()
    put(Path(store.qroot) / (qid + ".accepted") / "FAKE", "in the way")  # the entry cannot be moved
    code, out, err = ag(tree, "carryover", "accept", qid, "--tool", "claude")
    assert code == 1 and "the trusted copy of settings.json is missing or damaged" in err, out + err


def test_accept_names_a_claude_json_changed_on_disk_once_with_the_step_that_works(tree):
    """It also said "add or accept it again", which is refused again."""
    store = carryover.Store("claude", str(tree / "home"))
    store.add(str(put(tree / "pub" / ".claude.json", '{"mcpServers": {"FAKE-a": {"command": "FAKE"}}}')))
    base(tree).mkdir(parents=True)
    run = base(tree) / "runs" / "FAKE-run"
    store.start(str(base(tree)), str(run))
    mine = run / "config" / ".claude.json"
    data = json.loads(mine.read_text())
    data["mcpServers"]["FAKE-b"] = {"command": "FAKE"}
    mine.write_text(json.dumps(data))
    store.end(str(base(tree)))
    qid = store.entries()[0][0]
    put(Path(store.trusted) / ".claude.json", "{}")
    code, out, err = ag(tree, "carryover", "accept", qid, "--tool", "claude")
    assert code == 1 and "was changed on disk" in err, out + err
    assert "missing or damaged" not in err, err


def test_show_does_not_parse_a_trusted_claude_json_nested_too_deep(tree, monkeypatch):
    store = carryover.Store("claude", str(tree / "home"))
    put(Path(store.trusted) / ".claude.json", '{"FAKE-deep": ' + "[" * 101 + "]" * 101 + "}")
    parsed, loads = [], json.loads
    monkeypatch.setattr(json, "loads", lambda text, **kw: parsed.append(text) or loads(text, **kw))
    assert store.show_lines() == ["nothing in quarantine"]
    assert not [t for t in parsed if "FAKE-deep" in t]


def test_settings_with_many_repeated_keys_are_added_in_reasonable_time(tree):
    """Each repeated key was looked up in a list: 40,000 of them (1 MB) took 6 seconds."""
    keys = ", ".join(f'"FAKE-{i}": 1' for i in range(100_000))
    mine = put(tree / "pub" / "settings.json", RULE + ", " + keys + ", " + keys + "}")
    began = time.monotonic()
    carryover.Store("claude", str(tree / "home")).add(str(mine))
    assert time.monotonic() - began < 15  # 38 s before, on a fast machine


def test_a_session_with_large_settings_keeps_what_it_changed(tree, monkeypatch):
    """The session's record holds the settings again, so it is larger than the settings limit."""
    monkeypatch.setattr(carryover, "MAX_FILE", 4000)
    store = carryover.Store("claude", str(tree / "home"))
    store.add(str(put(tree / "pub" / "settings.json", RULE + ', "pad": "' + "x" * 3700 + '"}')))
    base(tree).mkdir(parents=True)
    run = base(tree) / "runs" / "FAKE-run"
    store.start(str(base(tree)), str(run), edit=lambda data: None)
    assert (Path(store.sessions) / "FAKE-run.json").stat().st_size > 4000
    (run / "config" / "CLAUDE.md").write_text("theirs")
    said = "\n".join(store.end(str(base(tree))))
    assert "CLAUDE.md (new)" in said and "record" not in said, said


@pytest.mark.parametrize("record, why", [(None, "is missing"), ("{cut", "not valid JSON (line 1, column 2)")])
def test_a_session_record_that_cannot_be_read_is_named_with_what_was_lost(tree, record, why):
    store = carryover.Store("claude", str(tree / "home"))
    base(tree).mkdir(parents=True)
    store.start(str(base(tree)), str(base(tree) / "runs" / "FAKE-run"))
    rec = Path(store.sessions) / "FAKE-run.json"
    rec.unlink() if record is None else rec.write_text(record)
    said = "\n".join(store.end(str(base(tree))))
    assert why in said and str(rec) in said, said
    assert "instructions and settings, and its transcripts, were not kept" in said, said


@pytest.mark.parametrize("damaged", ["{cut", '{"mcpServers": {"FAKE-unaccepted": {"command": "x"}}}'])
@pytest.mark.parametrize("command", ["add", "accept"])
def test_a_claude_json_changed_on_disk_is_never_merged_or_replaced(tree, command, damaged):
    store = carryover.Store("claude", str(tree / "home"))
    mine = str(put(tree / "pub" / ".claude.json", '{"mcpServers": {"FAKE-srv": {"command": "x"}}}'))
    store.add(mine)
    base(tree).mkdir(parents=True)
    run = base(tree) / "runs" / "FAKE-run"
    store.start(str(base(tree)), str(run))
    data = json.loads((run / "config" / ".claude.json").read_text())
    data["mcpServers"]["FAKE-new"] = {"command": "y"}
    (run / "config" / ".claude.json").write_text(json.dumps(data))
    store.end(str(base(tree)))
    (qid, _), = store.entries()
    trusted = Path(store.trusted) / ".claude.json"
    trusted.write_text(damaged)
    before = every_file(store.dir)

    def go():
        store.add(mine) if command == "add" else store.accept(qid)

    with pytest.raises(carryover.CarryoverError) as said:
        go()
    assert str(trusted) in str(said.value) and "changed on disk" in str(said.value), said.value
    assert "FAKE" not in str(said.value).replace(str(trusted), "") and every_file(store.dir) == before
    trusted.rename(tree / "pub" / "moved.json")  # the step
    go()
    assert "FAKE-srv" in trusted.read_text() and "unaccepted" not in trusted.read_text()


def test_add_says_when_the_other_keys_of_a_deleted_claude_json_are_gone(tree):
    mine = put(tree / "pub" / ".claude.json", '{"mcpServers": {"FAKE-srv": {"command": "x"}}}')
    assert add(tree, mine, ".claude.json")[0] == 0
    trusted = store_dir(tree) / "trusted" / ".claude.json"
    trusted.unlink()
    err = add(tree, put(tree / "pub" / "CLAUDE.md", "mine"), "CLAUDE.md")[2]
    assert "the trusted copy of .claude.json is missing or damaged" in err and "are gone" not in err, err
    assert add(tree, mine, ".claude.json")[2] == ""  # said once
    trusted.unlink()
    code, out, err = add(tree, mine, ".claude.json")
    assert code == 0 and "the trusted .claude.json was missing" in err, out + err
    assert add(tree, mine, ".claude.json")[2] == ""
