"""Pictures and PDFs, which no rule can check: phiward asks before Claude Code's Read opens one, warns or refuses, as
`[sanitize] pictures` says (filecheck.py); one pasted into a prompt is sent with a warning, or stopped (promptscan.py). Made-up files only."""

import io
import json
import os
import sys

import pytest

from phiward import cli, config, gateway, setup_cmd, shellmask
from helpers import protect

NEXT = ("phiward setup --pictures warn", "phiward setup --pictures block")


@pytest.fixture()
def choose(tree):
    def write(value="", more=""):
        protect(tree, [])
        with open(os.environ["PHIWARD_CONFIG"], "a") as fh:
            fh.write("[sanitize]\n" + (f'pictures = "{value}"\n' if value else "") + more)
    return write


@pytest.fixture(params=[["hook", "claude"], ["hook", "claude", "--launched"]], ids=["hook", "launched"])
def read(request, tree, monkeypatch, capsys):
    """read(path, tool, mode): what the hook answers: ("ask", the reason), ("warn", the message), ("refused", why) or ("", "")."""
    monkeypatch.setenv(shellmask.PREFIX, shellmask.launcher_path())
    if "--launched" in request.param:
        monkeypatch.setenv("PHIWARD_HOOK_ROOTS", json.dumps([str(tree / "phi")]))

    def call(path, tool="Read", mode="default"):
        payload = {"hook_event_name": "PreToolUse", "cwd": str(tree / "repo"), "permission_mode": mode,
                   "tool_name": tool, "tool_input": {"file_path": str(path)}}
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
        code = cli.main(request.param)
        out, err = capsys.readouterr()
        if code:
            assert code == 2 and err and not out
            return "refused", err
        reply = json.loads(out) if out else {}
        asked = reply.get("hookSpecificOutput", {})
        assert not asked or asked["hookEventName"] == "PreToolUse" and asked["permissionDecision"] == "ask"
        return ("ask", asked["permissionDecisionReason"]) if asked else ("warn", reply["systemMessage"]) if reply else ("", "")
    return call


@pytest.mark.parametrize("name", ["scan.png", "Report.PDF", "a b.jpeg"])
@pytest.mark.parametrize("value,want", [("", "ask"), ("ask", "ask"), ("warn", "warn"), ("block", "refused")])
def test_read_of_a_picture_or_a_pdf_asks_warns_or_is_refused(choose, read, tree, value, want, name):
    choose(value)
    (tree / "repo" / name).write_bytes(b"\x89PNG made up")
    os.symlink(tree / "repo" / name, tree / "repo" / "link")
    for path in (tree / "repo" / name, name, tree / "repo" / "link"):
        got, said = read(path)
        assert got == want and name not in said and said.startswith("phiward cannot look inside")
        assert [n in said for n in NEXT] == [want == "ask", want in ("ask", "warn")]
        assert ("pdftotext" in said) == (name.endswith("PDF") and want != "warn")


@pytest.mark.parametrize("real,name,text,want", [
    ("shot 9.41\u202fAM.png", "shot 9.41 AM.png", b"\x89PNG", True), ("ab12", "link.png", b"\x89PNG", True), ("ab12", "link.pdf", b"%PDF-", True),
    ("figure", "figure", b"\x89PNG", True), ("figure", "figure", b"\xff\xd8\xff\xe0", True), ("figure", "figure", b"GIF89a", True),
    ("figure", "figure", b"RIFF\0\0\0\0WEBP", True), ("ab12", "link", b"\x89PNG", True), ("scan.png", "link", b"made up", True),
    ("Makefile", "Makefile", b"all:\n", False), ("RIFFS", "RIFFS", b"RIFF is a word", False), ("figure.dat", "figure.dat", b"\x89PNG", False)])
def test_a_picture_that_read_finds_by_another_name_or_its_first_bytes(choose, read, tree, real, name, text, want):
    """Read tries the narrow space of a macOS screenshot, goes by a link's own name, and looks at the first bytes of a file with no
    extension (measured with a PNG in the real Claude Code 2.1.327)."""
    choose("block")
    (tree / "repo" / real).write_bytes(text)
    if name.startswith("link"):
        os.symlink(tree / "repo" / real, tree / "repo" / name)
    assert read(name)[0] == ("refused" if want else "")


@pytest.mark.parametrize("mode", ["acceptEdits", "plan", "auto", "dontAsk", "bypassPermissions", "a new one"])
def test_the_question_is_put_in_every_permission_mode(choose, read, tree, mode):
    choose()
    (tree / "repo" / "scan.png").write_bytes(b"made up")
    assert read("scan.png", mode=mode)[0] == "ask"


def test_nothing_is_asked_for_other_calls(choose, read, tree):
    repo = tree / "repo"
    choose("block", f'scan_allow = ["{repo}/figures"]\n')
    (repo / "figures").mkdir()
    for n in ("figures/plot.png", "scan.png", "notes.md", "drawing.svg", "LICENSE"):
        (repo / n).write_text("made up")
    got = {n: read(n) for n in ("figures/plot.png", "figures/none.png", "notes.md", "drawing.svg", "LICENSE", "none", ".")}
    assert set(got.values()) == {("", "")}, got
    assert not read("scan.png", tool="Write")[0] and not read("scan.png", tool="Edit")[0]


def test_a_config_that_cannot_be_used_never_lowers_the_question(choose, read, tree):
    choose("warn", "nonsense = 1\n")
    (tree / "repo" / "scan.png").write_bytes(b"made up")
    assert read("scan.png")[0] in ("ask", "refused")


@pytest.mark.parametrize("bad", ["off", "Warn"])
def test_the_setting_is_the_users_alone(choose, tree, bad):
    choose(bad)
    assert "sanitize.pictures" in config.load(str(tree / "repo")).problem
    choose()
    (tree / "repo" / ".phiward.toml").write_text('[sanitize]\npictures = "warn"\n')
    cfg = config.load(str(tree / "repo"))
    assert "sanitize.pictures" in cfg.ignored and cfg.sanitize_pictures == "ask"


# --- pasted into a prompt -------------------------------------------------------------------------

@pytest.mark.parametrize("value,blocked", [("", False), ("warn", False), ("block", True)])
@pytest.mark.parametrize("kind", ["image", "document"])
def test_a_pasted_picture_or_pdf_is_sent_with_a_warning_or_stopped(choose, tree, monkeypatch, capsys, value, blocked, kind):
    choose(value)

    def ask(**more):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
            {"hook_event_name": "UserPromptSubmit", "cwd": str(tree / "repo"), "prompt": "what is this?", "transcript_path": "/dev/null", **more})))
        return cli.main(["prompt-scan", "claude"]), capsys.readouterr().out
    assert ask() == ask(attachments=[]) == (0, "")
    code, out = ask(attachments=[{"type": kind, "media_type": "made/up", "file_path": "/made/up/Example.png"}])
    reply = json.loads(out)
    said = reply["reason" if blocked else "systemMessage"]
    assert (code, reply.get("decision")) == ((2, "block") if blocked else (0, None))
    assert "Example" not in out and (NEXT[1] in said) == (not blocked)


# --- the choice for next time ---------------------------------------------------------------------

class Term(io.StringIO):
    def isatty(self):
        return True


@pytest.mark.parametrize("answer,want", [("y\n", "block"), ("n\n", "ask")])
def test_setup_writes_the_choice_after_a_yes_and_keeps_the_rest(choose, tree, answer, want):
    choose("", 'mrn_digits = 8\n')
    out = Term()
    setup_cmd.main(["--pictures", "block"], Term(answer), out)
    cfg = config.load(str(tree / "repo"))
    assert (cfg.sanitize_pictures, cfg.sanitize_mrn_digits, cfg.problem) == (want, 8, "") and cfg.roots
    assert '+pictures = "block"' in out.getvalue()
    assert ("phiward broker --service --write" in out.getvalue()) == (want == "block")  # it refuses until it is restarted


@pytest.mark.parametrize("argv", [["--pictures"], ["--pictures", "off"], ["--pictures", "warn", "x"]])
def test_setup_takes_the_three_choices_only(choose, tree, argv):
    choose("block")
    assert setup_cmd.main(argv, Term("y\n"), Term()) == 2
    assert setup_cmd.main(["--pictures", "warn"], io.StringIO("y\n"), io.StringIO()) == 2  # no terminal: an agent's call
    assert config.load(str(tree / "repo")).sanitize_pictures == "block"
    assert gateway.is_operator_command("phiward setup --pictures warn")


# --- text selected in an editor --------------------------------------------------------------------

OFF = '"claudeCode.attachSelection": false,\n  "claudeCode.attachOpenFile" : false'


@pytest.mark.parametrize("extension,settings,said", [
    ("anthropic.claude-code-2.1.358", None, True), ("anthropic.claude-code-2.1.358", '{\n  "x": 1}', True),
    ("anthropic.claude-code-2.1.358", '{\n  // ' + OFF.replace("\n", "\n  //") + "\n}", True),
    ("anthropic.claude-code-2.1.358", '{\n  "claudeCode.attachSelection": false}', True),
    ("anthropic.claude-code-2.1.358", "{\n  // mine\n  " + OFF + ",\n}", False), ("anthropic.claude-code-2.1.358", "{" + OFF + "}", False),
    ("other.extension-1", None, False)])
@pytest.mark.parametrize("editor,folder", [("Code", ".vscode"), ("Cursor", ".cursor")])
def test_doctor_warns_when_an_editor_adds_the_selection(tree, monkeypatch, tmp_path, editor, folder, extension, settings, said):
    from phiward import doctor
    home = tmp_path / "someone"
    (home / folder / "extensions" / extension).mkdir(parents=True)
    place = home / ("Library/Application Support" if sys.platform == "darwin" else ".config") / editor / "User"
    place.mkdir(parents=True)
    if settings:
        (place / "settings.json").write_text(settings)
    lines = doctor.editor_lines(str(home))
    assert [ln.startswith("WARNING: ") and "claudeCode.attachSelection" in ln for ln in lines] == [True] * said
