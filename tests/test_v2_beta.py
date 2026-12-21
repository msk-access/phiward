"""The beta fixes."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from phiward import inventory
from helpers import needs_confine, tool_py

SRC = str(Path(__file__).resolve().parents[1] / "src")
PY = sys.executable
macos = pytest.mark.skipif(sys.platform != "darwin", reason="macOS")
linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux")


def ag(args, cwd, env=None, stdin=None):
    e = dict(os.environ, PYTHONPATH=SRC)
    e.update(env or {})
    r = subprocess.run([PY, "-m", "phiward", *args], cwd=str(cwd), capture_output=True,
                       text=True, env=e, input=stdin, timeout=120)
    return r.returncode, r.stdout, r.stderr


def payload(tree, tool, inp):
    return json.dumps({"hook_event_name": "PreToolUse", "cwd": str(tree / "repo"),
                       "permission_mode": "default", "tool_name": tool, "tool_input": inp})


# --- the inventory sees every current name (findings 2, 3) ------------------------------------

def test_b2_a_name_added_in_the_same_tick_is_seen(tree):
    d = tree / "phi" / "sub"
    stop = set()
    inventory.build([str(tree / "phi")], [], 10000, stop)
    st = os.stat(d)
    (d / "FAKE-SAMETICK-AAAA.bam").write_text("")
    os.utime(d, ns=(st.st_atime_ns, st.st_mtime_ns))  # a coarse clock: the time did not move
    names = inventory.build([str(tree / "phi")], [], 10000, stop)
    assert any("fake-sametick-aaaa" in n for n in names)


def test_b3_a_root_written_as_a_link_is_listed_every_time(tree):
    os.symlink(tree / "phi", tree / "linkroot")
    inventory.build([str(tree / "linkroot")], [], 10000, set())
    (tree / "phi" / "FAKE-VIA-LINK-BBBB.bam").write_text("")
    names = inventory.build([str(tree / "linkroot")], [], 10000, set())
    assert any("fake-via-link-bbbb" in n for n in names)


# --- the fast hook (findings 6, 7, 8, 10) -------------------------------------------------------

def _fast(tree):
    return {"PHIWARD_HOOK_ROOTS": json.dumps([str(tree / "phi")])}


def test_b6_the_variable_alone_does_not_choose_the_fast_hook(tree):
    code, _, err = ag(["hook", "claude"], tree / "repo", {"PHIWARD_HOOK_ROOTS": "[]"},
                      payload(tree, "Read", {"file_path": str(tree / "phi" / "FAKE-PT-0001.bam")}))
    assert code == 2, err


def test_b7_the_fast_hook_allows_a_gateway_call(tree):
    code, _, err = ag(["hook", "claude", "--launched"], tree / "repo", _fast(tree),
                      payload(tree, "Bash", {"command": f"phiward run -- wc -l {tree}/phi/FAKE-PT-0001.bam"}))
    assert code == 0, err


def test_b7_the_fast_hook_still_refuses_a_plain_read(tree):
    code, _, err = ag(["hook", "claude", "--launched"], tree / "repo", _fast(tree),
                      payload(tree, "Read", {"file_path": str(tree / "phi" / "FAKE-PT-0001.bam")}))
    assert code == 2 and "phiward run" in err


def test_b8_writing_a_script_that_names_the_data_folder_is_allowed(tree):
    code, _, err = ag(["hook", "claude", "--launched"], tree / "repo", _fast(tree),
                      payload(tree, "Write", {"file_path": str(tree / "repo" / "count.py"),
                                              "content": f"print(len(open('{tree}/phi/x').read()))"}))
    assert code == 0, err


# --- a write the kernel refused to a file that runs later gets the step (T4) --------------------

def failed(tree, tool, inp, error, cwd=None):
    return json.dumps({"hook_event_name": "PostToolUseFailure", "cwd": str(cwd or tree / "repo"),
                       "tool_name": tool, "tool_input": inp, "tool_use_id": "FAKE-ID",
                       "error": error})


def _tops(tree, *tops):
    return dict(_fast(tree), PHIWARD_HOOK_TOPS=json.dumps([str(t) for t in tops or
                                                           [tree / "repo"]]))


EPERM = "EPERM: operation not permitted, open '{}'"
EROFS = "EROFS: read-only file system, open '{}'"


@pytest.mark.parametrize("tool,field,rel,error,named", [
    ("Write", "file_path", ".vscode/settings.json", EPERM, ".vscode"),
    ("Edit", "file_path", ".Rprofile", EROFS, ".Rprofile"),
    ("MultiEdit", "file_path", "sub/.claude/skills/x/SKILL.md", EPERM, ".claude"),
    ("NotebookEdit", "notebook_path", "sub/.IDEA/x.ipynb", EPERM, ".IDEA"),
    ("Write", "file_path", ".mcp.json", EPERM, ".mcp.json"),
    ("Write", "file_path", ".git/hooks/pre-commit", EROFS, ".git/hooks"),
    ("Edit", "file_path", "sub/.git/config", EPERM, ".git/config"),
    ("Bash", "command", "echo 'x' > .Rprofile", "/bin/sh: 1: cannot create .Rprofile: "
                                                 "Operation not permitted", ".Rprofile"),
    ("Bash", "command", "cp a .git/hooks/post-commit", "cp: cannot create regular file "
                                                       "'.git/hooks/post-commit': Read-only file "
                                                       "system", ".git/hooks"),
])
def test_b12_a_refused_write_to_a_file_that_runs_later_gets_the_step(tree, tool, field, rel,
                                                                       error, named):
    target = rel if tool == "Bash" else str(tree / "repo" / rel)
    code, out, err = ag(["hook", "claude", "--launched", "--failed"], tree / "repo",
                        _tops(tree), failed(tree, tool, {field: target}, error.format(target)))
    assert code == 0, err
    got = json.loads(out)["hookSpecificOutput"]
    assert got["hookEventName"] == "PostToolUseFailure", out
    assert named in got["additionalContext"] and "own terminal" in got["additionalContext"], out


@pytest.mark.parametrize("case", ["other-error", "plain-name", "name-above-the-top",
                                  "outside-the-tops", "no-tops", "tops-not-json", "nul",
                                  "not-json", "interrupt", "read", "bash-name-above-the-top",
                                  "bash-outside-the-tops", "bash-command-names-it",
                                  "bash-other-line"])
def test_b13_other_failures_get_no_runs_later_step(tree, case):
    repo = tree / "repo"
    env, cwd = _tops(tree), repo
    tool, inp, error = "Write", {"file_path": str(repo / ".vscode" / "settings.json")}, EPERM
    if case == "other-error":
        error = "ENOENT: no such file or directory, open '{}'"
    elif case == "plain-name":
        inp = {"file_path": str(repo / "count.py")}
    elif case == "name-above-the-top":  # a project below a `.claude` folder (a worktree)
        cwd = tree / "w" / ".claude" / "worktrees" / "p"
        env, inp = _tops(tree, cwd), {"file_path": str(cwd / "data.csv")}
    elif case == "outside-the-tops":
        inp = {"file_path": str(tree / "other" / ".vscode" / "settings.json")}
    elif case == "no-tops":
        env = _fast(tree)
    elif case == "tops-not-json":
        env = dict(_fast(tree), PHIWARD_HOOK_TOPS="[not json")
    elif case == "nul":
        inp = {"file_path": str(repo / ".vscode" / "a\x00b")}
    elif case == "read":
        tool = "Read"
    elif case == "bash-name-above-the-top":
        cwd = tree / "w" / ".claude" / "worktrees" / "p"
        env, tool = _tops(tree, cwd), "Bash"
        inp = {"command": "echo x > data/FAKE-PT-0001.txt"}
        error = f"bash: {cwd}/data/FAKE-PT-0001.txt: Operation not permitted"
    elif case == "bash-outside-the-tops":
        t = tree / "other" / ".vscode" / "settings.json"
        tool, inp, error = "Bash", {"command": f"echo x > {t}"}, f"bash: {t}: Operation not permitted"
    elif case == "bash-command-names-it":  # the error names a file elsewhere
        tool, inp = "Bash", {"command": "python3 .claude/hooks/gen.py > /etc/out.txt"}
        error = "bash: /etc/out.txt: Operation not permitted"
    elif case == "bash-other-line":  # a listed name on one line, a refused read on another
        tool, inp = "Bash", {"command": "git status --short; cat /x/FAKE-PT-0001.txt"}
        error = ("Exit code 1\n M .vscode/settings.json\n"
                 "cat: /x/FAKE-PT-0001.txt: Operation not permitted")
    stdin = "{not json" if case == "not-json" else failed(
        tree, tool, inp, error.format(inp.get("file_path")), cwd)
    if case == "interrupt":
        stdin = json.dumps(dict(json.loads(stdin), is_interrupt=True))
    code, out, err = ag(["hook", "claude", "--launched", "--failed"], repo, env, stdin)
    assert code == 0 and out == "", (code, out, err)


def test_b15_the_hook_names_what_launch_keeps_read_only():
    from phiward import fasthook, wholetool  # the hook loads no phiward code: its own copy
    assert (fasthook.LATER_DIRS, fasthook.LATER_FILES, fasthook.GIT_CONTROL) == (
        wholetool.RUNS_LATER_DIRS, wholetool.RUNS_LATER_FILES, wholetool.GIT_CONTROL)


@needs_confine
def test_b14_a_launched_write_to_a_file_that_runs_later_is_refused_with_the_step(tree):
    """End to end: in a session the kernel refuses the write (EPERM on macOS, EROFS on Linux),
    and the hook launch wires for a failed call turns that error into the step."""
    entry = str(Path(SRC) / "phiward" / "entry.py")
    code = (
        "import json, os, subprocess, sys\n"
        "t = os.path.join(os.getcwd(), '.vscode', 'settings.json')\n"
        "try:\n"
        "    os.makedirs(os.path.dirname(t), exist_ok=True)\n"
        "    open(t, 'w').close()\n"
        "    print('WROTE')\n"
        "except OSError as e:\n"
        "    p = json.dumps({'hook_event_name': 'PostToolUseFailure', 'cwd': os.getcwd(),\n"
        "                    'tool_name': 'Write', 'tool_input': {'file_path': t},\n"
        "                    'error': str(e)})\n"
        f"    r = subprocess.run([{PY!r}, '-I', '-S', {entry!r}, 'hook', 'claude', '--launched',\n"
        "                        '--failed'], input=p, capture_output=True, text=True)\n"
        "    print('HOOK', r.returncode, r.stdout.strip())\n"
        "print('TOOL-RAN')\n")
    r = subprocess.run([PY, "-m", "phiward", "launch", "--tool", "claude", "--",
                        tool_py(tree), "-c", code], cwd=str(tree / "repo"),
                       capture_output=True, text=True, env=dict(os.environ, PYTHONPATH=SRC),
                       timeout=120)
    assert "TOOL-RAN" in r.stdout and "WROTE" not in r.stdout, r.stdout + r.stderr
    line = next(x for x in r.stdout.splitlines() if x.startswith("HOOK "))
    got = json.loads(line.split(" ", 2)[2])["hookSpecificOutput"]["additionalContext"]
    assert line.startswith("HOOK 0 ") and ".vscode" in got and "own terminal" in got, line


# --- the output cap holds (finding 11) ----------------------------------------------------------

@needs_confine
def test_b11_the_cap_holds_with_alternating_lines(tree, broker):
    p = Path(os.environ["PHIWARD_CONFIG"])
    p.write_text(p.read_text() + "[broker]\nmax_output_lines = 50\n")
    broker()  # a changed config takes effect when the operator restarts the broker
    _, out, _ = ag(["run", "--", PY, "-c", "for i in range(10000): print('a' if i % 4 < 2 else 'b')"],
                   tree / "repo")
    assert len(out.splitlines()) <= 53, len(out.splitlines())


# --- memory: a planted link never exposes a root (finding 1; carry-over replaced the binds) -------

@needs_confine
@linux
def test_b1_a_planted_memory_link_does_not_mount_a_root(tree):
    folder = tree / "home" / ".phiward" / "tools" / "claude"
    (folder / "projects").mkdir(parents=True)
    os.symlink(os.path.relpath(tree / "phi", folder / "projects"), folder / "projects" / "evil")
    env = dict(os.environ, PYTHONPATH=SRC)
    r = subprocess.run([PY, "-m", "phiward", "launch", "--tool", "claude", "--memory", "--",
                        tool_py(tree), "-c",
                        f"import os\ntry:\n    print(os.listdir({str(tree / 'phi')!r}))\n"
                        "except OSError:\n    pass\nprint('TOOL-RAN')"], cwd=str(tree / "repo"),
                       capture_output=True, text=True, env=env, timeout=120)
    assert "FAKE-PT" not in r.stdout, r.stdout + r.stderr
    assert "TOOL-RAN" in r.stdout, r.stdout + r.stderr  # a refused start cannot pass


# --- HPC variables, settings.local.json, .claude/.vscode ----------------------------------------

@needs_confine
@pytest.mark.parametrize("var", ["LD_LIBRARY_PATH", "MODULEPATH", "LMOD_CMD", "PKG_CONFIG_PATH"])
def test_b9_module_system_variables_pass(tree, var):
    env = dict(os.environ, PYTHONPATH=SRC, **{var: "/opt/x"})
    r = subprocess.run([PY, "-m", "phiward", "launch", "--", PY, "-c",
                        f"import os; print('HAS', {var!r} in os.environ)"], cwd=str(tree / "repo"),
                       capture_output=True, text=True, env=env, timeout=60)
    assert "HAS True" in r.stdout, r.stdout + r.stderr


@needs_confine
def test_l3_settings_local_json_is_read_only(tree):
    (tree / "repo" / ".claude").mkdir()
    f = tree / "repo" / ".claude" / "settings.local.json"
    f.write_text("{}\n")
    env = dict(os.environ, PYTHONPATH=SRC)
    r = subprocess.run([PY, "-m", "phiward", "launch", "--", PY, "-c",
                        f"open({str(f)!r}, 'w').write('{{\"hooks\": {{}}}}')"], cwd=str(tree / "repo"),
                       capture_output=True, text=True, env=env, timeout=60)
    assert f.read_text() == "{}\n", r.stdout + r.stderr


@needs_confine
@macos
def test_l1_a_missing_claude_folder_cannot_be_made_a_link(tree):
    target = tree / "pub"
    env = dict(os.environ, PYTHONPATH=SRC)
    r = subprocess.run([PY, "-m", "phiward", "launch", "--", PY, "-c",
                        f"import os\ntry:\n    os.symlink({str(target)!r}, {str(tree / 'repo' / '.claude')!r})\n"
                        "    print('LINKED')\nexcept OSError as e:\n    print('REFUSED', e.errno)\n"],
                       cwd=str(tree / "repo"), capture_output=True, text=True, env=env, timeout=60)
    assert "LINKED" not in r.stdout, r.stdout + r.stderr


@needs_confine
def test_beta3_long_line_notices_count_toward_the_cap(tree, broker):
    p = Path(os.environ["PHIWARD_CONFIG"])
    p.write_text(p.read_text() + "[broker]\nmax_output_lines = 20\n")
    broker()  # a changed config takes effect when the operator restarts the broker
    _, out, _ = ag(["run", "--", PY, "-c", "import sys\nfor i in range(200): sys.stdout.write('x' * 70000 + '\\n')"],
                   tree / "repo")
    assert len(out.splitlines()) <= 23, len(out.splitlines())


@needs_confine
@pytest.mark.parametrize("rel", [".claude", ".vscode", ".mcp.json"])
def test_beta4_a_settings_path_that_is_a_link_stops_launch(tree, rel):
    os.symlink(tree / "pub", tree / "repo" / rel)
    env = dict(os.environ, PYTHONPATH=SRC)
    r = subprocess.run([PY, "-m", "phiward", "launch", "--", PY, "-c", "print('RAN')"],
                       cwd=str(tree / "repo"), capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode != 0 and "is a link" in r.stderr and "RAN" not in r.stdout, r.stderr


def test_beta_carryover_is_operator_only():
    from phiward import gateway
    assert gateway.is_operator_command("phiward carryover accept 1")
    assert gateway.is_operator_command("x=$(phiward carryover accept 1")
