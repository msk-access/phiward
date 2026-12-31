"""What Claude Code keeps of its conversations (`~/.claude/projects`, `history.jsonl` and the like):
a session that the hook protects (Mode A) opens its own, not those of other projects. Made-up
files only."""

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
    def call(tool, inp, project=None, transcript=None):
        at = conf / "projects" / slug(project or tree / "repo")
        out, err = io.StringIO(), io.StringIO()
        code = claude.main(io.StringIO(json.dumps({
            "hook_event_name": "PreToolUse", "permission_mode": "default", "session_id": "s1",
            "cwd": str(project or tree / "repo"), "tool_name": tool, "tool_input": inp,
            "transcript_path": str(transcript or at / "s1.jsonl")})), out, err)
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


@pytest.mark.parametrize("home", ["written out", "~"])
def test_a_session_opens_its_own_conversation_and_no_other(tree, conf, hook, home):
    at = str(conf) if home == "written out" else "~/.claude"
    names = {"conf": at, "own": f"{at}/projects/{slug(tree / 'repo')}", "other": f"{at}/projects/-data-other"}
    for f in OWN:
        for tool, inp in calls(f.format(**names)):
            assert hook(tool, inp) == "", (tool, f)
    for f in OTHERS:
        for tool, inp in calls(f.format(**names)):
            assert "phiward" in hook(tool, inp), (tool, f)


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
