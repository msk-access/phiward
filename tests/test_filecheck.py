"""Claude Code's Read and Edit do not open a project file that holds an identifier (filecheck.py, in the
PreToolUse hook): they would send it as it is. The shell shows it masked. Made-up values only."""

import io
import json
import os
import sys
import time

import pytest

from phiward import cli, filecheck, replymask, shellmask
from helpers import protect

MRN = "First case\nMRN: 99900012, seen\n"


@pytest.fixture(params=[["hook", "claude"], ["hook", "claude", "--launched"]], ids=["hook", "launched"])
def opens(request, tree, monkeypatch, capsys):
    """opens(tool, path, **input): "" when the hook lets the call go on, or the reason it refuses with."""
    protect(tree, [])
    (tree / "phi" / "names.txt").write_text("José Muñoz\n", encoding="utf-8")
    with open(os.environ["PHIWARD_CONFIG"], "a") as fh:
        fh.write(f'[sanitize]\nnames_from = ["{tree}/phi/names.txt"]\nscan_allow = ["{tree}/repo/made_up"]\n')
    monkeypatch.setenv(shellmask.PREFIX, shellmask.launcher_path())
    if "--launched" in request.param:  # as `launch` sets it: the fast hook answers
        monkeypatch.setenv("PHIWARD_HOOK_ROOTS", json.dumps([str(tree / "phi")]))

    def call(tool, path="", **inp):
        key = "command" if tool == "Bash" else "notebook_path" if tool == "NotebookEdit" else "file_path"
        payload = {"hook_event_name": "PreToolUse", "cwd": str(tree / "repo"), "permission_mode": "default",
                   "tool_name": tool, "tool_input": {key: str(path), **inp}}
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
        code = cli.main(request.param)
        out, err = capsys.readouterr()
        assert (code, out) == ((2, "") if err else (0, ""))
        return err
    return call


@pytest.mark.parametrize("text,line,kind", [
    (MRN, 2, "<MRNID>"), ("id,last_name\n7,Example\n", 2, "<NAME>"), ("x\r\ny\r\nseen by José Muñoz\r\n", 3, "<NAME>"),
    ("DOB: 1961-02-03", 1, "<DATE>"), (MRN.encode("utf-16"), 2, "<MRNID>"),
    ("0      Example\n1    Sampleton\nName: last_name, dtype: object\n", 1, "<NAME>")])
def test_a_file_with_an_identifier_is_not_opened(opens, tree, text, line, kind):
    f = tree / "repo" / "notes.md"
    f.write_bytes(text if isinstance(text, bytes) else text.encode())
    for tool in ("Read", "Edit", "MultiEdit", "Write", "NotebookEdit"):
        why = opens(tool, f)
        assert f"line {line} " in why and kind in why and "cat -n" in why
        assert not any(v in why for v in ("99900012", "Example", "Muñoz", "1961"))


def test_other_files_open_as_before(opens, tree):
    repo = tree / "repo"
    (repo / "made_up").mkdir()
    for name, text in {"a.py": "last_name = args.name\nprint(1)\n", "made_up/b.csv": MRN, "plot.png": "\x89PNG " + MRN}.items():
        (repo / name).write_text(text)
        os.symlink(repo / name, repo / ("link_" + os.path.basename(name)))
        assert not opens("Read", repo / name) and not opens("Edit", repo / name)
        assert not opens("Read", repo / ("link_" + os.path.basename(name)))
    assert not opens("Write", repo / "new.md", content=MRN) and not opens("Read", repo) and not opens("Read", "none.md")
    (repo / "notes.md").write_text(MRN)
    os.symlink(repo / "notes.md", repo / "link.md")
    assert opens("Read", repo / "link.md") and opens("Read", "notes.md")


@pytest.mark.parametrize("command,refused", [
    # Claude Code keeps the file that a plain grep names, and can send it again as it is
    ("grep -n case notes.md", True), ("rg case ./notes.md", True), ("\\grep 'a|case' notes.md", True), ("X=1 egrep -i case 'notes.md'", True),
    ("grep -n case notes.md | cat", False), ("grep -n case clean.md", False), ("cat -n notes.md", False),
    ("cd src && grep -n case ../notes.md", False), ("grep -rn case .", False)])
def test_a_plain_grep_of_such_a_file_is_sent_through_a_pipe(opens, tree, command, refused):
    (tree / "repo" / "notes.md").write_text(MRN)
    (tree / "repo" / "clean.md").write_text("a case\n")
    why = opens("Bash", command)
    assert bool(why) == refused and ("| cat" in why) == refused


@pytest.mark.parametrize("why", ["config", "time", "size"])
def test_a_file_that_cannot_be_checked_is_not_opened(opens, tree, monkeypatch, why):
    f = tree / "repo" / "notes.md"
    f.write_text("nothing here\n" * 200_000)
    assert not opens("Read", tree / "repo" / "README.md")
    if why == "config":
        with open(os.environ["PHIWARD_CONFIG"], "a") as fh:
            fh.write("[sanitize\n")
    elif why == "time":
        monkeypatch.setattr(replymask, "SECONDS", 0.2)
    else:
        monkeypatch.setattr(filecheck, "LIMIT", 1000)
    start = time.monotonic()
    assert opens("Read", f)
    assert time.monotonic() - start < 1.5


def test_the_reason_names_the_shell_only_where_it_is_masked(opens, tree, monkeypatch):
    (tree / "repo" / "notes.md").write_text(MRN)
    monkeypatch.delenv(shellmask.PREFIX)
    for why in (opens("Read", tree / "repo" / "notes.md"), opens("Bash", "grep case notes.md")):
        assert "cat" not in why and "phiward install claude" in why
