"""What a shell command of a session prints is masked (shellmask.py): Claude Code runs each shell
command through the file CLAUDE_CODE_SHELL_PREFIX names. Made-up values only."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from phiward import adapters, claude_settings, config, core, doctor, install, nameindex, shellmask, wholetool
from helpers import needs_confine, protect, tool_py

SRC = str(Path(__file__).resolve().parents[1] / "src")
MRN = "MRN: 99900012"
TAIL = " && pwd -P >| {cwd}"  # what Claude Code puts after a tool's command


@pytest.fixture()
def shell(tree, monkeypatch):
    """shell(command): the command run by the launcher file `install` writes, as Claude Code runs a
    tool's command; .plain(command): by bash alone; .cwd: the file it leaves its folder in."""
    protect(tree, [])
    (tree / "repo" / "notes.md").write_text(f"First case\n{MRN}, seen\n")
    py = tree / "python"  # as phiward's own Python: it finds phiward with -I
    py.write_text(f'#!/bin/sh\n[ "$1" = -I ] || exit 9\nshift\nPYTHONPATH={SRC} exec {sys.executable} "$@"\n')
    py.chmod(0o755)
    launcher = shellmask.write_launcher(str(py))
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PROJECT_DIR", "PYTHONPATH")}
    env["CLAUDE_CODE_SHELL"] = "/bin/bash"
    for k in ("LANG", "LC_ALL", "LC_CTYPE"):  # the C locale: Python changes LC_CTYPE there
        env.pop(k, None)

    def run(argv, extra):
        return subprocess.run(argv, cwd=tree / "repo", env=dict(env, **extra), text=True,
                              errors="surrogateescape", capture_output=True, timeout=60, stdin=subprocess.DEVNULL)

    def call(command, tail=True, **extra):
        return run([launcher, command + (TAIL.format(cwd=call.cwd) if tail else "")], extra)

    call.cwd = tree / "cwd.txt"
    call.plain = lambda command, **extra: run(["/bin/bash", "-c", command], extra)
    return call


@pytest.mark.parametrize("command,code", [
    ("cat notes.md", 0), ("cat notes.md; exit 3", 3), ("cat notes.md >&2; false", 1),
    ("printf 'no newline, " + MRN + "'", 0), ("printf 'MRN\\t99900012\\n'", 0), ("eval 'cat notes.md'", 0),
    ("(sleep 0.3; cat notes.md) & wait", 0), ("head -c 30 notes.md | tee /dev/stderr", 0)])
def test_an_identifier_is_masked_and_the_exit_status_kept(shell, command, code):
    got, plain = shell(command), shell.plain(command)
    assert "99900012" in plain.stdout + plain.stderr
    assert "99900012" not in got.stdout + got.stderr and "<MRNID>" in got.stdout + got.stderr
    assert got.returncode == plain.returncode == code


@pytest.mark.parametrize("command", [
    "echo out; echo err >&2; exit 7", "set -o pipefail; yes | head -1", "kill -9 $$", "kill $$",
    "printf 'a\\nb'", "printf 'a\\r\\n\\n\\n'", "printf '\\377\\376x\\n'", "cat", "nosuchprogram_x",
    "seq 1 20000", "env | cut -d= -f1 | grep -v '^_$\\|^__CF' | sort", "echo $LC_CTYPE $LANG", "ulimit -n", "echo chr7:55249071 a@b.org",
    "trap '' PIPE; echo x", "echo $0",
    # text with nothing to mask stays as it was: colours, a line drawn again, other characters
    "printf '\\033[32mpassed\\033[0m\\n10%%\\r20%%\\rdone'", "echo 'x² 10⁻³ µg ½ … ™ a\u00a0b'",
    "printf 'My\\\\ File\\0b\\0'", "LC_CTYPE=C; echo $LC_CTYPE"])
def test_an_ordinary_command_behaves_as_without_it(shell, command):
    env = {"LC_CTYPE": "C"} if command.startswith("LC_CTYPE=C;") else {}
    command = command.replace("LC_CTYPE=C; ", "")
    got, plain = shell(command, tail=False, **env), shell.plain(command, **env)
    same = ("stdout", "stderr", "returncode")
    assert [getattr(got, k) for k in same] == [getattr(plain, k) for k in same]


def test_the_folder_a_command_changes_to_is_kept(shell, tree):
    (tree / "repo" / "sub").mkdir()
    shell("cd sub")
    assert shell.cwd.read_text() == f"{(tree / 'repo' / 'sub').resolve()}\n"


def test_listed_names_and_entry_names_are_masked(shell, tree):
    names = tree / "names.txt"
    names.write_text("Zyx Quorvath\nTrevanion\n")
    cfg = Path(os.environ["PHIWARD_CONFIG"])
    cfg.write_text(cfg.read_text() + f'[sanitize]\nnames_from = ["{names}"]\n')
    (tree / "phi" / "cohort_k7731").mkdir()
    nameindex.refresh(config.load(str(tree / "repo")))
    got = shell("echo Zyx Quorvath in cohort_k7731, trevanion too").stdout
    assert got == "<NAME> in <ENTRY>, <NAME> too\n"
    # a character that starts a new line, a new page or the next name of `find -print0`
    for sep in ("\\r", "\\0", "\\f", "\\v"):
        got = shell(f"printf 'cohort_k7731{sep}Zyx Quorvath{sep}Next{sep}'").stdout
        assert "k7731" not in got and "Quorvath" not in got and "Next" in got, repr(sep)


def test_a_table_with_windows_line_ends_is_read_with_its_header(shell):
    got = shell("printf 'dob\\tsite\\r\\n1950-01-02\\tNY\\r\\n1951-02-03\\tLA\\r\\n'").stdout
    assert "195" not in got and "NY" in got and got.count("\n") == 3


@pytest.mark.parametrize("command", [
    "echo 'step 1  done'; sleep 9", "for i in $(seq 1 60); do echo \"step $i  done\"; sleep 0.2; done"])
def test_a_column_named_below_its_values_is_masked_and_no_line_waits_long(shell, tree, command):
    """pandas prints the name of a Series last: lines that may be its rows wait for it."""
    series = "printf '0    99900012\\n1    99912345\\nName: mrn, dtype: object'"
    assert shell(series, tail=False).stdout == "0    <MRNID>\n1    <MRNID>\nName: mrn, dtype: object"
    out = tree / "out.txt"
    with open(out, "w") as fh:
        p = subprocess.Popen([shellmask.launcher_path(), command], cwd=tree / "repo",
                             stdout=fh, stderr=fh, start_new_session=True)
        try:
            t = time.monotonic()
            while time.monotonic() - t < 7 and not out.read_text():
                time.sleep(0.1)
            assert out.read_text().startswith("step 1  done\n") and p.poll() is None
        finally:
            os.killpg(p.pid, 9)
            p.wait()
    # what waits when the command ends comes before the end, also with a program left behind
    with open(out, "w") as fh:
        subprocess.run([shellmask.launcher_path(), "(sleep 3) & echo 'step 1  done'"], cwd=tree / "repo",
                       stdout=fh, stderr=fh, timeout=60)
    assert out.read_text() == "step 1  done\n"


def test_a_program_left_in_the_background_does_not_hold_the_command(shell, tree):
    t = time.monotonic()
    out = tree / "out.txt"
    with open(out, "w") as fh:  # as Claude Code: the command's output goes to a file
        subprocess.run([shellmask.launcher_path(), "(sleep 2; cat notes.md) & echo started"],
                       cwd=tree / "repo", stdout=fh, stderr=fh, timeout=60)
    assert time.monotonic() - t < 1.9 and out.read_text() == "started\n"
    while time.monotonic() - t < 20 and "case" not in out.read_text():
        time.sleep(0.1)
    time.sleep(0.2)
    assert "99900012" not in out.read_text() and "<MRNID>" in out.read_text()


@pytest.mark.parametrize("command,shown", [
    # `npm run dev & sleep 3; curl localhost:3000/health`: the answer has no line end
    ("(sleep 3) & printf '{\"status\":\"ok\"}'", '{"status":"ok"}'),
    ("(i=0; while [ $i -lt 150000 ]; do echo step 12 of 33 ok; i=$((i+1)); done) & sleep 0.2; "
     "echo started", "started\n")])
def test_the_command_ends_with_all_it_printed(shell, tree, command, shown):
    """Whatever a program left in the background does."""
    out = tree / "out.txt"
    with open(out, "w") as fh:
        p = subprocess.Popen([shellmask.launcher_path(), command], cwd=tree / "repo", stdout=fh,
                             stderr=fh, start_new_session=True)
        try:
            p.wait(2.9)
            assert shown in out.read_text()
        finally:
            os.killpg(p.pid, 9)


def test_a_hook_or_a_server_only_runs(shell, tree):
    """Claude Code gives those CLAUDE_PROJECT_DIR; a project's `env` may give it to a tool's
    command too, which ends in the line that saves the folder."""
    project = str(tree / "repo")
    assert "99900012" in shell("cat notes.md", tail=False, CLAUDE_PROJECT_DIR=project).stdout
    assert "99900012" not in shell("cat notes.md", CLAUDE_PROJECT_DIR=project).stdout
    assert "99900012" not in shell("cat notes.md", tail=False).stdout


@pytest.mark.parametrize("broken", ["config", "python", "index", "hidden config"])
def test_a_command_that_cannot_be_masked_does_not_run(shell, tree, monkeypatch, broken):
    if broken == "config":
        Path(os.environ["PHIWARD_CONFIG"]).write_text("roots = [\n")
    elif broken == "python":
        (tree / "python").unlink()
    elif broken == "hidden config":  # a sandbox that hides ~/.config: as if there were none
        cfg = Path(os.environ["PHIWARD_CONFIG"])
        home = Path(config.user_config_path({"HOME": os.environ["HOME"]}))
        home.parent.mkdir(parents=True)
        cfg.rename(home)
        monkeypatch.delenv("PHIWARD_CONFIG")
        shellmask.write_launcher(str(tree / "python"))
        home.rename(cfg)
        (tree / "repo" / "notes.md").write_text("cohort_k7731, 99900012\n")
    else:
        nameindex.refresh(config.load(str(tree / "repo")))
        for f in Path(os.environ["HOME"], ".phiward", "names").iterdir():
            f.write_text("{")
    got = shell("cat notes.md; touch ran", **({"PHIWARD_CONFIG": ""} if " " in broken else {}))
    assert got.returncode != 0 and "99900012" not in got.stdout + got.stderr
    assert not (tree / "repo" / "ran").exists()
    assert broken == "python" or "phiward: this command did not run" in got.stderr


# --- the wiring -----------------------------------------------------------------------------------

def test_the_user_wiring_names_the_launcher_and_keeps_the_operators_own(tree):
    want = install.wiring(config.load(str(tree / "repo")))
    path = shellmask.launcher_path()
    assert install.merge({}, want)["env"][shellmask.PREFIX] == path
    own = {"env": {shellmask.PREFIX: "/opt/site/logger"}}
    assert install.merge(own, want)["env"][shellmask.PREFIX] == "/opt/site/logger"
    old = {"env": {shellmask.PREFIX: config.shell_prefix_path()}}
    assert install.merge(old, want)["env"][shellmask.PREFIX] == path


def _install(tree):
    target = Path(os.environ["HOME"], ".claude", "settings.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    assert install._write(str(target), install.wiring(config.load("/")), [], ["--yes"]) == 0


def test_install_writes_the_file_its_setting_names(tree, monkeypatch):
    monkeypatch.setenv("HOME", str(tree / "josé"))  # JSON writes this letter as an escape
    _install(tree)
    assert os.access(shellmask.launcher_path(), os.X_OK)


@pytest.mark.parametrize("launcher", ["as written", "python gone", "masks nothing", "missing"])
def test_doctor_says_whether_the_file_masks(tree, monkeypatch, capsys, launcher):
    protect(tree, [])
    _install(tree)
    f = Path(shellmask.launcher_path())
    if launcher == "python gone":
        shellmask.write_launcher(str(tree / "gone" / "python"))
    elif launcher == "masks nothing":
        f.write_text('#!/bin/sh\nexec /bin/bash -c "$1"\n')
    elif launcher == "missing":
        f.unlink()
    monkeypatch.chdir(tree / "repo")
    capsys.readouterr()
    doctor.main([])
    said = [ln for ln in capsys.readouterr().out.splitlines() if "shell commands print" in ln]
    assert len(said) == 1 and ("masked: yes" in said[0]) == (launcher == "as written"), said
    assert launcher == "as written" or "phiward install claude --user --write" in said[0]


def test_a_project_install_names_it_in_the_personal_file_only(tree):
    cfg = config.load(str(tree / "repo"))
    shared, mine = install.wiring(cfg, project=True), install.local_wiring(cfg)
    assert shellmask.PREFIX not in json.dumps(shared)
    assert mine["env"] == {shellmask.PREFIX: shellmask.launcher_path()}


@needs_confine
def test_launch_names_the_file_for_its_session(tree):
    protect(tree, [])
    _cmd, env, fds, _project, _ready, proxy = wholetool.build(
        [tool_py(tree)], str(tree / "repo"), dict(os.environ), wholetool.ADAPTERS["claude"])
    for fd in fds:
        os.close(fd)
    proxy.close()
    assert env[shellmask.PREFIX] == shellmask.launcher_path() and shellmask.launcher_works()


def test_the_hook_takes_phiwards_own_prefix_in_a_project_and_no_other(tree):
    f = tree / "repo" / ".claude" / "settings.local.json"
    f.parent.mkdir(exist_ok=True)
    for value, found in ((shellmask.launcher_path(), []), ("/opt/other", [shellmask.PREFIX])):
        f.write_text(json.dumps({"env": {shellmask.PREFIX: value}}))
        assert claude_settings.project_redirects(str(tree / "repo"), os.environ["HOME"]) == found


def test_a_folder_with_roots_of_its_own_gets_its_names_before_the_call(tree, monkeypatch):
    protect(tree, [])
    cfg = config.load(str(tree / "repo"))
    assert not os.path.exists(nameindex._file(cfg))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tree / "repo"))
    adapters.decide(core.Action(core.SHELL, tool="Bash", command="ls", cwd=str(tree / "repo")),
                    claude_sandbox=True, claude_code=True)
    assert os.path.exists(nameindex._file(cfg))
