"""What Claude Code keeps of its conversations (`~/.claude/projects`, `history.jsonl` and the like), and
its temporary files: a session that the hook protects (Mode A) opens its own, not those of other
projects. Made-up files only."""

import io
import json
import os
import re

import pytest

from phiward import claude_settings, config, hidden, install, shellmask
from phiward.adapters import claude


def slug(folder):
    """The name of a project's folder in `projects` (Claude Code's documentation)."""
    return re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(folder))


def write(path, text="FAKE\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def store(conf, name):
    """The files of one project in the config folder `conf`."""
    at = conf / "projects" / name
    write(at / "s1.jsonl")
    write(at / "s1" / "tool-results" / "big.txt")
    write(at / "memory" / "MEMORY.md")
    return at


@pytest.fixture()
def conf(tree, monkeypatch):
    c = tree / "home" / ".claude"
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("PHIWARD_LAUNCH_DEPTH", raising=False)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tree / "repo"))
    write(tree / "home" / "phiward.toml", f'[protected_paths]\nroots = ["{tree}/phi"]\n')
    for name in (slug(tree / "repo"), slug(tree / "repo") + "-2", "-data-other"):
        store(c, name)
    write(c / "projects" / (slug(tree / "repo") + ".0f3a") / "connector-downloads" / "a.csv")
    write(c / "projects" / "-data-other.0f3a" / "connector-downloads" / "a.csv")
    for rel in ("history.jsonl", "paste-cache/1.txt", "file-history/s2/a@v1", "usage-data/report.html"):
        write(c / rel)
    return c


@pytest.fixture()
def hook(tree, conf):
    """hook(tool, input): why phiward's hook refuses the call, or "" when it lets it go on."""
    def call(tool, inp, project=None, transcript=None, **more):
        at = conf / "projects" / slug(project or tree / "repo")
        out, err = io.StringIO(), io.StringIO()
        code = claude.main(io.StringIO(json.dumps({
            "hook_event_name": "PreToolUse", "permission_mode": "default", "session_id": "s1",
            "cwd": str(project or tree / "repo"), "tool_name": tool, "tool_input": inp,
            "transcript_path": str(transcript or at / "s1.jsonl"), **more})), out, err)
        assert code in (0, 2)
        return err.getvalue() if code else out.getvalue()
    return call


def calls(path):
    """The calls that name `path`: Claude Code's file tools, and an MCP server's."""
    return [("Read", {"file_path": path}), ("Grep", {"pattern": "MRN", "path": path}),
            ("mcp__files__read_file", {"path": path}), ("mcp__files__run", {"note": f"open {path} please"})]


OWN = ["{own}/s1.jsonl", "{own}/s1/tool-results/big.txt", "{own}/memory/MEMORY.md", "{own}.0f3a/connector-downloads/a.csv"]
OTHERS = ["{other}/s1.jsonl", "{other}/s1/tool-results/big.txt", "{other}/memory/MEMORY.md",
          "{other}.0f3a/connector-downloads/a.csv", "{own}-2/s1.jsonl", "{own}/../-data-other/s1.jsonl",
          "{conf}/history.jsonl", "{conf}/paste-cache/1.txt", "{conf}/file-history/s2/a@v1", "{conf}/usage-data/report.html"]


@pytest.mark.parametrize("home", ["written out", "~", "another folder, scrubbed"])
def test_a_session_opens_its_own_conversation_and_no_other(tree, conf, hook, home):
    """`scrubbed`: Claude Code gives the hook no CLAUDE_CONFIG_DIR (CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1)."""
    at, said = "~/.claude" if home == "~" else str(conf), {}
    if home.startswith("another"):
        at = str(conf.rename(tree / "home" / "conf"))
        said = {"transcript": f"{at}/projects/{slug(tree / 'repo')}/s1.jsonl"}
    names = {"conf": at, "own": f"{at}/projects/{slug(tree / 'repo')}", "other": f"{at}/projects/-data-other"}
    for f in OWN:
        for tool, inp in calls(f.format(**names)):
            assert hook(tool, inp, **said) == "", (tool, f)
    for f in OTHERS:
        for tool, inp in calls(f.format(**names)):
            assert "phiward" in hook(tool, inp, **said), (tool, f)


def test_a_search_of_all_conversations_is_refused(conf, hook):
    for tool, inp in (("Grep", {"pattern": "MRN", "path": f"{conf}/projects"}),
                      ("Glob", {"pattern": f"{conf}/projects/*/*.jsonl"}),
                      ("Glob", {"pattern": "*/*.jsonl", "path": f"{conf}/projects"}),
                      ("mcp__files__search", {"path": f"{conf}/projects", "pattern": "MRN"})):
        assert "phiward" in hook(tool, inp), (tool, inp)


def test_a_link_to_another_conversation_is_not_followed(tree, conf, hook):
    os.symlink(conf / "projects" / "-data-other", conf / "projects" / slug(tree / "repo") / "link")
    os.symlink(conf / "projects" / "-data-other", tree / "repo" / "link")
    for at in (conf / "projects" / slug(tree / "repo"), tree / "repo"):
        for tool, inp in calls(f"{at}/link/s1.jsonl")[:3]:
            assert "phiward" in hook(tool, inp), (tool, at)
    # an MCP server's tool: relative, as an address, with the dots written in code
    own, up = conf / "projects" / slug(tree / "repo"), os.path.relpath(conf, tree / "repo")
    for f in ("link/s1.jsonl", f"file://{tree}/repo/link/s1.jsonl", f"file://{own}/%2e%2e/-data-other/s1.jsonl",
              f"{up}/projects/-data-other/s1.jsonl", f"file://{conf}/projects/%2Ddata%2Dother/s1.jsonl"):
        assert "phiward" in hook("mcp__files__run", {"target": f}), f
    assert hook("mcp__files__run", {"target": f"{up}/projects/{slug(tree / 'repo')}/s1.jsonl"}) == ""


def test_a_session_writes_its_own_memory_only(tree, conf, hook):
    own = conf / "projects" / slug(tree / "repo") / "memory"
    assert hook("Write", {"file_path": f"{own}/new.md", "content": "a fact"}) == ""
    assert "phiward" in hook("Write", {"file_path": f"{conf}/projects/-data-other/memory/new.md", "content": "a fact"})


@pytest.mark.parametrize("end", ["*/s1.jsonl", "?2/s1.jsonl", "[-]2/s1.jsonl", "{,-2}/s1.jsonl", "@(-2)/s1.jsonl"])
def test_a_wildcard_after_the_own_name_is_refused(tree, conf, hook, end):
    # `<own>*` also names `<own>-2`, the folder of another project
    own = f"{conf}/projects/{slug(tree / 'repo')}"
    assert "phiward" in hook("Glob", {"pattern": own + end})
    assert "phiward" in hook("mcp__files__read_multiple", {"path": own + end})


@pytest.mark.parametrize("space", [" ", "\n", "\ufeff", "\u00a0"])
def test_a_space_before_a_path_hides_nothing(tree, conf, hook, space):
    # Claude Code takes it off the path of Grep and Glob after the hook saw it (measured with 2.1.327)
    up = os.path.relpath(conf, tree / "repo")
    for path in (f"{conf}/projects/-data-other", f"{up}/projects/-data-other", "../phi"):
        for tool in ("Grep", "Glob"):
            assert "phiward" in hook(tool, {"pattern": "*", "path": space + path}), (tool, path)
    assert "phiward" in hook("mcp__files__read_file", {"path": f"{space}{up}/projects/-data-other/s1.jsonl"})
    assert hook("Grep", {"pattern": "*", "path": space}) == ""


def repository(git):
    write(git / "HEAD", "ref: refs/heads/main\n")
    for d in ("objects", "refs"):
        (git / d).mkdir(exist_ok=True)


def work_tree(git, side):
    """The files that `git worktree add` makes (no git command runs)."""
    repository(git)
    entry = git / "worktrees" / side.name
    write(entry / "HEAD", "ref: refs/heads/side\n")
    write(entry / "commondir", "../..\n")
    write(entry / "gitdir", f"{side}/.git\n")
    write(side / ".git", f"gitdir: {entry}\n")
    return side


@pytest.mark.parametrize("git", ["repo/.git", "hub/.bare"])
def test_a_linked_work_tree_shares_the_memory_of_its_repository(tree, conf, hook, monkeypatch, git):
    # Claude Code keeps one memory for a repository and its work trees (for a bare one, under the
    # name of its folder); each has its own conversations
    side = work_tree(tree / git, tree / "side")
    store(conf, slug(side))
    main = store(conf, slug(tree / git.replace("/.git", "")))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(side))
    for path, opens in ((main / "memory" / "MEMORY.md", True), (main / "s1.jsonl", False),
                        (conf / "projects" / slug(side) / "s1.jsonl", True)):
        assert (hook("Read", {"file_path": str(path)}, project=side) == "") is opens, path
    assert hook("Write", {"file_path": f"{main}/memory/MEMORY.md", "content": "a fact"}, project=side) == ""


@pytest.mark.parametrize("planted", [True, False])
def test_the_memory_of_another_repository_is_not_the_sessions_own(tree, conf, hook, monkeypatch, planted):
    inner = tree / "repo" / "clone"
    repository(tree / "repo" / ".git")
    if planted:  # a `.git` file that the repository it names does not know: a session can write one
        write(inner / ".git", f"gitdir: {tree}/repo/.git\n")
    else:  # a clone inside another repository's folder: Claude Code takes the nearest
        repository(inner / ".git")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(inner))
    f = conf / "projects" / slug(tree / "repo") / "memory" / "MEMORY.md"
    assert "phiward" in hook("Read", {"file_path": str(f)}, project=inner)


@pytest.mark.parametrize("transcript", ["/dev/null", "{conf}/projects/x.jsonl", "{tree}/repo/x/s1.jsonl"])
def test_an_odd_transcript_opens_nothing_more(tree, conf, hook, transcript):
    at = transcript.format(conf=conf, tree=tree)
    assert "phiward" in hook("Read", {"file_path": f"{conf}/projects/-data-other/s1.jsonl"}, transcript=at)


def wire(tree, conf, project=False):
    """The settings that `phiward install claude` writes, with `--project` in the project too."""
    cfg = config.load(str(tree / "repo"))
    write(conf / "settings.json", json.dumps(install.wiring(cfg)))
    if project:
        write(tree / "repo" / ".claude" / "settings.json", json.dumps(install.wiring(cfg, project=True)))
        write(tree / "repo" / ".claude" / "settings.local.json",
              json.dumps(install.local_wiring(cfg, str(tree / "repo"))))
    return cfg


def why_not_confined(tree, cfg):
    secret = [h for h in hidden.for_sandbox(hidden.paths(None, cfg, session=True), cfg) if os.path.lexists(h)]
    r = claude_settings.shell_reason(str(tree / "repo"), str(tree / "home"), cfg.all_roots, cfg.patterns,
                                     claude_settings.hook_guard(str(tree / "repo"), str(tree / "home"), cfg), hidden=secret)
    return r.text if r else ""


@pytest.mark.parametrize("project", [False, True])
def test_the_sandbox_hides_every_conversation(tree, conf, project):
    cfg = wire(tree, conf, project)
    f = conf / "settings.json"
    if project:
        f.unlink()
        f = tree / "repo" / ".claude" / "settings.json"
    w = json.loads(f.read_text())
    assert not {f"~/.claude/{n}" for n in hidden.STORES} - set(w["sandbox"]["filesystem"]["denyRead"])
    # a deny rule for `projects` would close the session's own memory to the file tools
    assert "Read(~/.claude/history.jsonl)" in w["permissions"]["deny"]
    assert not [r for r in w["permissions"]["deny"] if "projects" in r]
    assert why_not_confined(tree, cfg) == ""
    own = f"~/.claude/projects/{slug(tree / 'repo')}"
    if project:
        f = tree / "repo" / ".claude" / "settings.local.json"
        w = json.loads(f.read_text())
    for opened in (own, "~/.claude/projects", "~/.claude/projects/-data-other", "~/.claude/projects/*", "~/.claude/history.jsonl"):
        w["sandbox"]["filesystem"]["allowRead"] = [opened]
        f.write_text(json.dumps(w))
        assert "allowRead" in why_not_confined(tree, cfg), opened


def test_settings_from_an_older_install_are_named(tree, conf):
    cfg = wire(tree, conf)
    f = conf / "settings.json"
    w = json.loads(f.read_text())
    w["sandbox"]["filesystem"]["denyRead"].remove("~/.claude/projects")
    f.write_text(json.dumps(w))
    assert "denyRead" in why_not_confined(tree, cfg)


@pytest.mark.parametrize("project", [False, True])
def test_a_shell_command_opens_no_stored_conversation(tree, conf, hook, project):
    # the sandbox hides them all, so the refusal names the tool that opens the session's own
    wire(tree, conf, project)
    said = hook("Bash", {"command": f"jq . {conf}/projects/{slug(tree / 'repo')}/s1/tool-results/big.txt"})
    assert "Read tool" in said and "phiward run" not in said
    assert hook("Bash", {"command": "ls"}) == ""
    assert "phiward" in hook("Bash", {"command": f"tail -5 {conf}/history.jsonl"})


def test_a_config_folder_that_is_the_home_folder_hides_no_code(tree, conf, hook, monkeypatch):
    # `~/projects` is where many people keep their code
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tree / "home"))
    code = write(tree / "home" / "projects" / "tool" / "main.py", "print(1)\n")
    assert hook("Read", {"file_path": str(code)}) == ""
    assert "phiward" in hook("Read", {"file_path": str(write(tree / "home" / "history.jsonl"))})


def test_the_conversations_of_another_profile_are_refused(tree, conf, hook):
    other = tree / "home" / "work-profile"
    store(other, slug(tree / "repo"))
    write(tree / "home" / ".phiward" / "claude-config-dirs", f"{other}\n")
    cfg = config.load(str(tree / "repo"))
    write(conf / "settings.json", json.dumps(install.wiring(cfg)))
    for rel in (f"projects/{slug(tree / 'repo')}/s1.jsonl", "history.jsonl"):
        assert "phiward" in hook("Read", {"file_path": str(other / rel)}), rel
        assert "phiward" in hook("Bash", {"command": f"cat {other / rel}"}), rel
    w = json.loads((conf / "settings.json").read_text())
    assert "~/work-profile/projects" in w["sandbox"]["filesystem"]["denyRead"]
    # a profile that is new since the last install does not stop this one's shell
    w["sandbox"]["filesystem"]["denyRead"].remove("~/work-profile/projects")
    (conf / "settings.json").write_text(json.dumps(w))
    assert why_not_confined(tree, cfg) == ""


@pytest.mark.parametrize("project", [False, True])
def test_saved_output_with_an_identifier_names_a_way_that_works(tree, conf, hook, project, monkeypatch):
    wire(tree, conf, project)
    monkeypatch.setenv(shellmask.PREFIX, shellmask.launcher_path())
    big = write(conf / "projects" / slug(tree / "repo") / "s1" / "tool-results" / "mcp.txt", "MRN: 99900012\n")
    said = hook("Read", {"file_path": str(big)})
    assert "ask the tool for less" in said and "in the shell" not in said
    monkeypatch.setenv("PHIWARD_LAUNCH_DEPTH", "1")  # there the shell opens the session's own folder
    assert "in the shell" in hook("Read", {"file_path": str(big)})


def test_a_file_that_only_mentions_such_a_folder_is_written_and_searched(tree, conf, hook):
    # the text of a write and the pattern of a search open nothing
    words = f"The records are in {conf}/projects/-data-other/s1.jsonl"
    f = str(tree / "repo" / "notes.md")
    assert hook("Write", {"file_path": f, "content": words}) == ""
    assert hook("Edit", {"file_path": f, "old_string": "x", "new_string": words}) == ""
    assert hook("Grep", {"pattern": words, "path": str(tree / "repo")}) == ""


# --- Claude Code's temp folder: `<slug>/<session>/` (output of background commands, scratch files) and, in
# the desktop app, `s/<number>/scratchpad`

@pytest.fixture()
def temp(tree, conf, monkeypatch):
    os.symlink(tree / "tmp", tree / "short")  # as `/tmp` is on macOS (`/private/tmp`)
    monkeypatch.setenv("CLAUDE_CODE_TMPDIR", str(tree / "short"))
    t = tree / "tmp" / f"claude-{os.getuid()}"
    own = slug(tree / "repo")
    for rel in (f"{own}/s1/tasks/b.output", f"{own}/s0/tasks/b.output", f"{own}/s1/scratchpad/n.txt", f"{own}-2/s2/tasks/b.output",
                "-data-other/s2/tasks/b.output", "-data-other/s2/scratchpad/n.txt", "s/11/scratchpad/n.txt", "s/22/scratchpad/n.txt",
                "bash-edit-diff/x-1/HEAD", "bundled-skills/2/SKILL.md", "tmp.x1"):
        write(t / rel)
    wire(tree, conf)
    return t


TEMP_OWN = ["{own}/s1/tasks/b.output", "{own}/s0/tasks/b.output", "{own}/s1/scratchpad/n.txt", "s/11/scratchpad/n.txt",
            "s/11/scratchpad/new.txt", "bundled-skills/2/SKILL.md", "tmp.x1"]
TEMP_OTHERS = ["{own}-2/s2/tasks/b.output", "-data-other/s2/tasks/b.output", "-data-other/s2/scratchpad/n.txt",
               "s/22/scratchpad/n.txt", "bash-edit-diff/x-1/HEAD"]


@pytest.mark.parametrize("set_up", [True, False])
def test_a_session_opens_its_own_temporary_files_and_no_other(tree, conf, hook, temp, set_up):
    if not set_up:  # before the first setup only the hidden places are known
        (tree / "home" / "phiward.toml").write_text("")
    pad = str(temp / "s" / "11" / "scratchpad")
    for names, opens in ((TEMP_OWN, True), (TEMP_OTHERS, False)):
        for name in names:
            f = f"{temp}/{name.format(own=slug(tree / 'repo'))}"
            for tool, inp in calls(f) + [("Bash", {"command": f"tail -5 {f}"})]:
                if tool.startswith("mcp__") and not set_up:
                    continue  # its text is judged from the first setup on
                said = hook(tool, inp, scratchpad_dir=pad)
                assert ("phiward" not in said) is opens, (tool, name, said)


def test_a_shell_command_finds_no_other_way_to_the_temporary_files_of_another_project(tree, hook, temp):
    os.symlink(temp / "-data-other", tree / "repo" / "link")
    for command in (f"cd {temp}/-data-other/s2 && cat tasks/b.output", f"cat {temp}/*/*/tasks/b.output", "cat link/s2/tasks/b.output",
                    f"cat {temp}/{slug(tree / 'repo')}/../-data-other/s2/tasks/b.output",
                    f"cd {temp} && cat ./-data-*/s2/tasks/b.output", f"python3 -c 'print(open(\"{temp}/-data-other/s2/tasks/b.output\").read())'"):
        assert "phiward run" in hook("Bash", {"command": command}), command
    # the way out, whose output is masked; a listing of the names; a pattern among the session's own
    for command in (f"phiward run -- cat {temp}/-data-other/s2/tasks/b.output", f"ls {temp}",
                    f"cat {temp}/{slug(tree / 'repo')}/*/tasks/*.output", f"rm {temp}/tmp.*"):
        assert hook("Bash", {"command": command}) == "", command


@pytest.mark.parametrize("base", ["short", "tmp"])
@pytest.mark.parametrize("tool, inp", [("Bash", {"command": "python3 - <<'E'\nprint(open('{f}').read())\nE"}), ("Bash", {"command": "awk 'BEGIN { getline l < \"{f}\"; print l }'"}),
                                       ("mcp__files__run", {"note": "open {f} please"}), ("Read", {"file_path": "{f}"})])
def test_a_path_in_code_or_free_text_is_seen_in_both_spellings(tree, hook, temp, base, tool, inp):
    f = f"{tree}/{base}/{temp.name}/-data-other/s2/tasks/b.output"
    assert "temporary files" in hook(tool, {k: v.replace("{f}", f) for k, v in inp.items()})


def test_a_note_may_name_the_temporary_files_of_another_session(tree, hook, temp):
    # what a write puts into a file and what a search looks for open nothing
    note, words = str(write(tree / "repo" / "notes.md")), f"the script is in {temp}/s/22/scratchpad/n.txt"
    for tool, inp in (("Write", {"file_path": note, "content": words}), ("Edit", {"file_path": note, "old_string": "FAKE", "new_string": words}),
                      ("Grep", {"pattern": words, "path": str(tree / "repo")})):
        assert hook(tool, inp) == "", tool
    said = hook("Write", {"file_path": note, "content": f"{words} and {tree}/phi/FAKE-PT-0001.bam"})
    assert "phiward run" in said, said


def test_a_file_search_of_the_whole_temp_folder_is_refused(tree, hook, temp):
    for tool, inp in (("Grep", {"pattern": "MRN", "path": str(temp)}), ("Glob", {"pattern": f"{temp}/*/*/tasks/*"}),
                      ("Glob", {"pattern": f"{temp}/-data-other/**"}), ("Glob", {"pattern": "-data-other/s2/*/*", "path": str(temp)})):
        assert "phiward" in hook(tool, inp), tool
    assert hook("Grep", {"pattern": "MRN", "path": f"{temp}/{slug(tree / 'repo')}"}) == ""


def test_a_session_that_moved_to_another_folder_keeps_its_temporary_files(tree, hook, temp):
    # the folder of a session keeps the name of the project it started in
    write(temp / "-data-other" / "s1" / "tasks" / "b.output")
    for session, opens in (("s1", True), ("s2", False)):
        assert (hook("Bash", {"command": f"cat {temp}/-data-other/{session}/tasks/b.output"}) == "") is opens, session


def test_a_project_inside_the_temp_folder_can_be_worked_on(hook, temp, monkeypatch):
    # a clone in the scratch folder of another session
    project = temp / "-data-other" / "s2" / "scratchpad" / "clone"
    f = str(write(project / "a.py"))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
    for tool, inp in calls(f) + [("Bash", {"command": f"cat {f}"})]:
        assert hook(tool, inp, project=project) == "", tool
    assert "phiward" in hook("Read", {"file_path": f"{temp}/s/22/scratchpad/n.txt"}, project=project)


@pytest.mark.parametrize("var", ["CLAUDE_CODE_TMPDIR", "TMPDIR"])
def test_the_temp_folder_is_found_where_claude_code_makes_it(tree, conf, hook, monkeypatch, var):
    monkeypatch.delenv("CLAUDE_CODE_TMPDIR", raising=False)
    monkeypatch.setenv(var, str(tree / "elsewhere"))
    f = write(tree / "elsewhere" / f"claude-{os.getuid()}" / "-data-other" / "s2" / "tasks" / "b.output")
    assert "temporary files" in hook("Read", {"file_path": str(f)})
    # a program that Claude Code starts may have that folder itself as TMPDIR
    monkeypatch.setenv(var, str(f.parents[3]))
    assert "temporary files" in hook("Read", {"file_path": str(f)})
