"""What a shell command of a session prints is masked (shellmask.py): Claude Code runs each shell
command through the file CLAUDE_CODE_SHELL_PREFIX names. Made-up values only."""

import gzip
import io
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest

from phiward import adapters, claude_settings, config, core, doctor, install, nameindex, run, sanitize, shellmask, wholetool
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


@pytest.mark.parametrize("command,runs", [
    ("grep -n case notes.md", False), ("grep -n \"First case\" 'notes.md'", False), ("head -n 1 notes.md", False), ("grep -n case none.md", True),
    ("grep -n case notes.md | cat", True), ("cat notes.md", True), ("head -n 9 notes.md", True), ("grep -n case ok.md", True), ("grep -n \"it's\" ok.md", True)])
def test_a_command_that_makes_claude_code_keep_such_a_file_does_not_run(shell, tree, command, runs):
    """A `!` command and the shell lines of a custom command meet no hook: the file they read was sent as it is after a change
    or `/compact` (measured with Claude Code 2.1.327). The line is the one it gives the launcher."""
    (tree / "repo" / "ok.md").write_text("a case, it's fine\n")
    twice = '"' + command.replace('"', '\\"') + '"'
    # an env file of the session puts its lines before the command
    for own, quoted in (("", shlex.quote(command)), ("export NOTE='a b' # it's mine\n: && ", shlex.quote(command)),
                        ('eval "$(true)" && ', twice), ("export A=" + "a" * 21_000 + " && ", shlex.quote(command))):
        r = shell(f"source {tree}/none.sh 2>/dev/null || true && {own}{{ \\builtin shopt -u extglob; }} >/dev/null 2>&1 || true && eval {quoted} < /dev/null")
        if runs:
            assert (r.returncode, r.stdout, r.stderr) == (lambda p: (p.returncode, p.stdout, p.stderr))(shell(command))
        else:
            assert r.returncode == 3 and not r.stdout and "| cat" in r.stderr
        assert "99900012" not in r.stdout + r.stderr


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


FRAME = "        mrn   last_name         dob\\n0  99912345   Sampleton  1951-02-03\\n"  # pandas
WAITS = shellmask.WAITS.decode()


@pytest.mark.parametrize("first,then,at_the_end,later", [
    # the start of an identifier, also of one with spaces or a colour in it
    *((first, then, WAITS, "\n" + later) for first, then, later in (
        ("case MRN: 999", "00012, seen", "case MRN: <MRNID>, seen"), ("case MRN: ", "99900012, seen", "case MRN: <MRNID>, seen"),
        ("MRN: \\033[1m9990", "0012\\033[0m ok", "MRN: <MRNID> ok"), ("SSN: 123 45 67", "89 ok", "SSN: <SSNID> ok"), ("id 123-45", "-6789", "id <SSNID>"),
        ("DOB: Jan 2, 19", "50 ok", "DOB: <DATE> ok"), ("dob 2 Jan", " 1950 ok", "dob <DATE> ok"), ("'dob': datetime.date(1950, 1", ", 2) ok", "'dob': datetime.date(<DATE>) ok"),
        ("call 212-555", "-0143 now", "call <PHONENO> now"), ("call (212) 555-01", "43 now", "call <PHONENO> now"), ("phone: 212 555 01", "43 now", "phone: <PHONENO> now"))),
    ("seen\\ndob 1950-0", "1-02 ok", "seen\n" + WAITS, "dob <DATE> ok"), ("patient_name: Jane ", "Example", "patient_name: <NAME>", "patient_name: <NAME>"),
    # half of a table's row: the header in the line, in a line before, and in a file the command names
    ("mrn,last_name,dob\\n99900012,Exam", "ple,1950-01-02", "\n<MRNID>,<NAME>", "\n<MRNID>,<NAME>,<DATE>"),
    ("last_name,mrn\\nKim", ",99900012", "\n<NAME>", "\n<NAME>,<MRNID>"), ("99900012,Exam", "ple,1950-01-02", "<MRNID>,<NAME>", "<MRNID>,<NAME>,<DATE>"),
    ('{"columns": ["mrn", "last_name"], "rows": [[99900012, "Exam', 'ple"]]}', "", '"rows": [[<MRNID>, "<NAME>"]]}'),
    (FRAME + "1  9990001", "2     Example  1950-01-02", "\n1  <MRNID>", "\n1  <MRNID>     <NAME>  <DATE>"),
    (FRAME + "1  99900012     Exam", "ple  1950-01-02", "\n1  <MRNID>     <NAME>", "\n1  <MRNID>     <NAME>  <DATE>"),
    ("  mrn      last_name  dob\\n1 99900012 Exam", "ple    1950-01-02", "\n1 <MRNID> <NAME>", "\n1 <MRNID> <NAME>    <DATE>"),  # R
    # the program ends, and its line has no end
    ("mrn,last_name,dob\\n99900012,Exam", None, "\n<MRNID>,<NAME>", "\n<MRNID>,<NAME>"), ("MRN: 9990", None, WAITS, WAITS),
    ("step 12 of", " 33 ok", "step 12 of", "step 12 of 33 ok"), ("1 of 3\\r2 of 3", "\\r3 of 3", "1 of 3\r2 of 3", "1 of 3\r2 of 3\r3 of 3")])
def test_a_line_that_goes_on_after_the_command_is_judged_whole(shell, tree, first, then, at_the_end, later):
    """A program in the background writes half of a line before the command ends, and the rest after it."""
    out, go, tables = tree / "out.txt", tree / "go", "b.csv c.csv" if first[0] == "9" else ""
    (tree / "repo" / "b.csv").write_text("mrn,n\n99900077,3\n")
    (tree / "repo" / "c.csv").write_text("mrn,last_name,dob\n99900077,Quill,1960-03-04\n")
    rest = f"; printf -- {shlex.quote(then + chr(92) + 'n')}" if then is not None else ""
    bad = "999|1950|Jan|Kim|Exam|212|555|123|951"
    with open(out, "w") as fh:
        subprocess.run([shellmask.launcher_path(), f"(printf {shlex.quote(first)}; touch half; while ! [ -e {go} ]; do sleep 0.05; done{rest}) & "
                        f"while ! [ -e half ]; do sleep 0.05; done; : {tables}"], cwd=tree / "repo", stdout=fh, stderr=fh, timeout=60)
    with open(out, newline="") as fh:
        was = fh.read()
        assert at_the_end in was and not re.search(bad, was), was
        go.touch()
        t, said = time.monotonic(), was
        while time.monotonic() - t < (20 if rest else 1) and not said.endswith("\n"):
            time.sleep(0.05)
            said += fh.read()
    assert said.endswith(later + "\n" * bool(rest)) and not re.search(bad + "|00012|0143|6789", said), said


@pytest.mark.parametrize("command,shown", [
    # `npm run dev & sleep 3; curl localhost:3000/health`: the answer has no line end
    ("(sleep 60) & printf '{\"status\":\"ok\"}'", '{"status":"ok"}'),
    ("(sleep 60) & printf '{\"columns\": [\"mrn\", \"n\"], \"rows\": [[99900012, 3]]}'", '"rows": [[<MRNID>, 3]]}'),  # a whole answer
    ("(sleep 60) & printf 'mrn,n\\n99900012,33'", "mrn,n\n<MRNID>,33"),
    ("(sleep 60) & printf 200", "200"), ("(sleep 60) & printf 'HTTP 200 in 0.0123'", "HTTP 200 in 0.0123"), ("(sleep 60) & printf 1.24.0", "1.24.0"),
    ("(sleep 60) & printf 'TP53 1234'", "TP53 1234"), ("(sleep 60) & printf 'x%.0s' $(seq 1 30000)", "x" * 30000),
    *((f"(sleep 60) & (printf 'mrn,last_name,dob\\n99900012,Example,1950-01-02') | head -c 34{end}", "mrn,last_name,dob\n<MRNID>,<NAME>") for end in ("", "; echo")),
    ("(while :; do echo step 12 of 33 ok; done) & sleep 0.2; echo started", "started\n")])
def test_the_command_ends_with_all_it_printed(shell, tree, command, shown):
    """Whatever a program left in the background does: these two run far longer than the wait."""
    out = tree / "out.txt"
    (tree / "repo" / "c.csv").write_text("mrn,n\n99900012,3\n")
    with open(out, "w") as fh:
        p = subprocess.Popen([shellmask.launcher_path(), command], cwd=tree / "repo", stdout=fh,
                             stderr=fh, start_new_session=True)
        try:
            p.wait(15)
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


# --- rows that a command prints without the header line of their file --------------------------------

ROWS = ["mrn,last_name,dob,gene,reads", "99900012,Example,1950-01-02,TP53,20000000", "99900013,Sampleton,1961-11-30,TP53,30000000"]
PRINTS = [
    "tail -n 2 c.csv", "grep -n TP53 c.csv", "sed -n '2,3p' c.csv | cat", "awk -F, '$4 == \"TP53\"' ./c.csv", "sort c.csv", "cd data && tail -2 t.tsv",
    "grep -rn TP53 data", "grep -h TP53 *.csv", "bash -c \"grep TP53 'my file.csv'\"", "gzip -dc c.csv.gz | tail -n 1", "tail -n 2 data/portal.txt",
    "echo; echo 'a,b,c,d,e'; tail -n 1 c.csv", "F=c.csv; tail -n 1 $F",
    # the path is absolute, holds a variable or a space, or stands in quotes
    "grep -rn TP53 $PWD/data", "grep -r TP53 \"${PWD}/data\"", "tail -n 2 $HOME/h.csv", "D=data; tail -n 2 $D/t.tsv",
    "PYTHON -c \"print(open('c.csv').readlines()[-1])\"", "grep -r TP53 'My Data'", "tail -n 1 'c [v2].csv'",
    # the command makes the file, or writes another table over it
    "PYTHON export.py && tail -n 2 out.csv", "cut -d, -f1-6 c.csv > small.csv; tail -n 2 small.csv",
    "cp c.csv words.csv; tail -n 2 words.csv", "PYTHON new.py && tail -n 2 res/*.csv", "PYTHON new.py hits; tail -n 2 hits",
    "mkdir -p res && cd res && PYTHON ../new.py cohort.xls && tail -n 2 cohort.xls",
    # many files and folders with no table in them come first
    "cat many/*.txt | wc -l; tail -n 2 c.csv", "grep -rn TP53 many data", "ls -d */; cd data; tail -n 2 t.tsv",
    # lines above the header, and a cell with a line break
    "tail -n 1 data/groups.csv", "tail -n 1 data/names.txt", "tail -n 1 data/note.csv",
    # the command changes what stands between the cells, or before the row
    "COLUMN; tail -n 2 c.csv | column -t -s,", "COLUMN; tail -n 2 data/t.tsv | column -t", "tail -n 2 c.csv | tr , '\\t'",
    "diff c.csv d.csv; true", "diff data/t.tsv d.tsv; true", "diff -u d.tsv data/t.tsv; true",
    # the command picks the columns, or writes the row in another way: known by the values of the file
    "awk -F, '{print $1, $2, $3, $4, $5}' c.csv", "tail -n 1 c.csv | cut -d, -f1,2,4,5", "awk 'NR > 1 {print $5, $4, $2, $1}' data/t.tsv",
    "tail -n 2 c.csv | tr , ';'", "tail -n 2 c.csv | while read l; do echo \"row: $l\"; done", "tail -n 2 data/r.txt", "gzip -dc c.csv.gz | awk -F, '{print $4, $3, $1, $5}'",
    "PYTHON -c \"for l in open('c.csv'): print(l.split(',')[4].strip(), l.split(',')[3], l.split(',')[0])\"",
    "cut -d, -f1,4,5 c.csv > small.csv; awk -F, '{print $1, $2, $3}' small.csv",
    # two header lines, a cell with a line break, a quote that no other one closes
    "awk -F, 'NR > 2 {print $5, $4, $3, $1}' data/groups.csv", "PYTHON -c \"import csv; [print(r['mrn'], r['last_name'], r['dob'], r['gene'], r['reads']) for r in csv.DictReader(open('data/first.csv'))]\"",
    "awk -F'\\t' 'NR > 1 {print $6, $5, $4, $3, $2}' data/lone.tsv",
    # a compressed file that is cut, or has more after its end; it is read as far as it goes
    "gzip -dc long.csv.gz 2>/dev/null | head -n 3 | tail -n 2", "gzip -dc more.csv.gz 2>/dev/null | head -n 3 | tail -n 2"]


@pytest.fixture()
def tables(tree):
    """The same made-up table in files of the project, with its name, date and numbers."""
    repo, text = tree / "repo", "\n".join(ROWS) + "\n"
    (repo / "data").mkdir()
    for name in ("c.csv", "my file.csv"):
        (repo / name).write_text(text)
    (repo / "c.csv.gz").write_bytes(gzip.compress(text.encode()))
    (repo / "data" / "t.tsv").write_text(text.replace(",", "\t"))
    (repo / "data" / "portal.txt").write_text("#Made-up export\n#version 2\n" + text.replace(",", "\t"))
    (repo / "data" / "groups.csv").write_text(",".join(["Patient"] * 3 + ["Tumor"] * (ROWS[0].count(",") - 2)) + "\n" + text)
    (repo / "data" / "names.txt").write_text(  # as cBioPortal has it: names to show above the header
        ("#" + ROWS[0].replace("mrn", "Patient Identifier").replace("dob", "Birth") + "\n#" + ROWS[0] + "\n#1" + ",1" * ROWS[0].count(",") + "\n" + text).replace(",", "\t"))
    (repo / "data" / "note.csv").write_text("\n".join([ROWS[0] + ",note", ROWS[1] + ',"Well, stable, no pain.\nBack in May"', ROWS[2] + ",ok"]) + "\n")
    (repo / "data" / "lone.tsv").write_text("size\t" + text.replace(",", "\t").replace("\n9", '\n5"\t9').replace("5\"", '"5', 1))
    (repo / "data" / "first.csv").write_text(f'note,{ROWS[0]}\nok,{ROWS[1]}\n"Well, stable.\nBack in May",{ROWS[2]}\n')
    long = gzip.compress((text + "".join(f"{99910000 + i},Example,1950-01-02,TP53,{i * 7919 % 1000003}\n" for i in range(20_000))).encode())
    (repo / "long.csv.gz").write_bytes(long[:len(long) * 3 // 4])
    (repo / "more.csv.gz").write_bytes(long + b"more")
    (repo / "My Data").mkdir()
    for path in (repo / "My Data" / "m.csv", repo / "c [v2].csv", tree / "home" / "h.csv"):
        path.write_text(text)
    (repo / "d.csv").write_text(text.replace("TP53", "KRAS TP53"))
    (repo / "d.tsv").write_text(text.replace("TP53", "KRAS").replace(",", "\t"))
    (repo / "words.csv").write_text("last_name,n\n")  # a header with no row
    (repo / "in.dat").write_text(text)
    (repo / "data" / "r.txt").write_text(  # as R's write.table has it
        " ".join(f'"{x}"' for x in ROWS[0].split(",")) + "\n" + "".join(f'"{i}" {row.replace(",", " ")}\n' for i, row in enumerate(ROWS[1:], 1)))
    (repo / "race.csv").write_text("mrn,last_name,race,site,n\n99900012,White,Black,Lung,41\n99900013,Grace,White,Colon,17\n99900014,Sampleton,White,Lung,8\n")
    (repo / "export.py").write_text("open('out.csv', 'w').write(open('in.dat').read())\n")
    (repo / "new.py").write_text("import os, sys\nout = [*sys.argv, 'res/cohort.csv'][1]\nos.makedirs(os.path.dirname(out) or '.', exist_ok=True)\n"
                                 "open(out, 'w').write(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'in.dat')).read())\n")
    (repo / "many").mkdir()
    for i in range(300, 501):
        (repo / "many" / f"r{i}.txt").write_text("gene TP53\n")
        if i < 309:
            (repo / f"d{i}").mkdir()
    return repo


@pytest.mark.parametrize("command", PRINTS)
def test_a_row_without_its_header_is_read_under_the_one_of_its_file(tables, shell, command):
    # not every machine has `column`, or `python3` on PATH
    command = command.replace("PYTHON", sys.executable).replace("COLUMN", "column() { tr '\\t,' '~~' | sed 's/~/  /g'; }")
    got = shell(command)
    plain = shell.plain(command)
    assert plain.stdout.count("9990001") and not re.search("9990001|Example|Sampleton|19[56]", got.stdout), got.stdout
    assert got.returncode == 0 and "TP53" in got.stdout and "0000000" in got.stdout  # a count of eight digits stays
    assert len(got.stdout.splitlines()) == len(plain.stdout.splitlines())


NOTES = "mrn,note,last_name,dob\n99900010,ok,Example,1949-01-01\n"
LONG_NOTE = '"' + "\n".join(f"line {i} of the note" for i in range(60)) + '"'
SHORT_NOTES = "".join(f'9990001{i},"Well, stable.\nBack in May",Sampleton,1961-11-30\n' for i in range(2, 5))
RECORDS = "PYTHON -c \"import csv; [print(r['mrn'], r['last_name'], r['dob']) for r in list(csv.DictReader(open('f.txt')))[1:]]\""


@pytest.mark.parametrize("text,command", [
    ("mrn\n99900012\n99900013\n", "tail -n 2 f.txt"), ("mrn\n99900012\n99900013\n", "sort f.txt | uniq -c"),
    ("# export\ndob\n1950-01-02\n1961-11-30\n", "grep -n 19 f.txt"),
    ("patient_name\nJane Example\nOmar Sampleton\n", "tail -n 2 f.txt"), ('patient_name\n"Example, Jane"\n"Sampleton, Omar"\n', "tail -n 2 f.txt"),
    # a quote that is never closed
    ('note,mrn,last_name\nok,99900013,Sampleton\n"no pain,99900012,Example\n', "cat f.txt"),
    ('note,mrn,last_name\nok,99900013,Sampleton\n",99900012,Example\n', "tail -n 1 f.txt"),
    # notes of many lines, a quote as R writes it, and ends of lines of two kinds
    (NOTES + f"99900012,{LONG_NOTE},Sampleton,1950-01-02\n", RECORDS), (NOTES + f"99900011,{LONG_NOTE},Example,1950-01-02\n" + SHORT_NOTES, RECORDS),
    (NOTES + '99900011,"5\\" mass",Example,1950-01-02\n' + SHORT_NOTES, RECORDS),
    (NOTES + '99900011,"Pain:\nfever, cough, rash, none\nBack in May",Sampleton,1950-01-02\n', RECORDS),
    (f"mrn,note,last_name,dob\n99900012,{LONG_NOTE},Example,1950-01-02\n99900013,ok,Sampleton,1961-11-30\n", "tail -n 1 f.txt"),
    ("mrn,last_name,dob\r99900012,Example,1950-01-02\r99900013,Sampleton,1961-11-30\n", "tr '\\r' '\\n' < f.txt | tail -n 1 | awk -F, '{print $3, $2, $1}'"),
    ("patient_name\nJane Example\nOmar Ann Sampleton\n", 'while read m; do echo "case $m came"; done < f.txt')])
def test_one_column_and_an_open_quote_show_no_value(tree, shell, text, command):
    command = command.replace("PYTHON", sys.executable)
    (tree / "repo" / "f.txt").write_bytes(text.encode())
    assert re.search("Example|Sampleton|9990001|19[56]", shell.plain(command).stdout)
    got = shell(command).stdout
    assert got.strip() and sanitize.WITHHELD not in got and not re.search("Example|Sampleton|9990001|19[56]", got), got


@pytest.mark.parametrize("command,shown", [
    # a name alone, on a line with nothing but words of the table
    ("awk -F, '$5 > 10 {print $2, $4}' race.csv | tail -n 1", "<NAME> Colon"), ("tail -n 1 race.csv | cut -d, -f2,5", "<NAME>,8"),
    ("tail -n 1 race.csv | cut -d, -f2", "<NAME>"), ("tail -n 1 race.csv | cut -d, -f1,2", "<MRNID>,<NAME>"),
    ("tail -n 1 far.csv", "<MRNID>,<NAME>,<NAME>,5"), ("tail -n 1 far.csv | awk -F, '{print $4, $3, $2}'", "5 <NAME> <NAME>"),
    ("tail -n 1 han.csv | cut -d, -f2", "<NAME>"), ("tail -n 1 han.csv | awk -F, '{print $4, $2, $1}'", "5 <NAME> <MRNID>"),
    ("awk -F, -v OFS=, 'NR > 1 {print $1, $3, $2, $4}' swap.csv", "<MRNID>,<NAME>,<NAME>,Lung\n<MRNID>,<NAME>,<NAME>,Lung"),
    ("tail -n 1 irish.csv | cut -d, -f2,4", "<NAME>,Lung"), ("tail -n 1 irish.csv | cut -d, -f3", "<NAME> B"),
    # a word of another column, and one in a sentence, may be no name
    ("tail -n 3 race.csv | cut -d, -f3 | sort | uniq -c | sed 's/^ *//'", "1 Black\n2 White"),
    ("wc -l < race.csv >/dev/null; echo 'Grace period: 3 days'", "Grace period: 3 days"), ("cat race.csv | cut -d, -f3,4 | tail -n 2", "White,Colon\nWhite,Lung"),
    ("tail -n 3 race.csv", "<MRNID>,<NAME>,Black,Lung,41\n<MRNID>,<NAME>,<NAME>,Colon,17\n<MRNID>,<NAME>,<NAME>,Lung,8"),
    # but not a name in a sentence, an address or a file's name of its row
    ("tail -n 1 mail.csv | cut -d, -f2", "<NAME>"), ("tail -n 1 mail.csv | awk -F, '{print $1, $5}'", "<MRNID> 5"),
    # one column
    ("while read m; do echo \"case $m\"; done < ids.txt", "case mrn\ncase <MRNID>"), ("for p in $(tail -n 1 tel.txt); do echo call $p; done", "call <PHONENO>")])
def test_a_value_of_a_table_is_known_without_its_column(tables, shell, command, shown):
    (tables / "ids.txt").write_text("mrn\n99900012\n")
    (tables / "tel.txt").write_text("phone\n2125550143\n")
    (tables / "far.csv").write_text("mrn,last_name,first_name,n\n99900012,Nguyễn,Łukasz,5\n", encoding="utf-8")
    (tables / "han.csv").write_text("mrn,last_name,dob,n\n99900012,李伟,1950-01-02,5\n", encoding="utf-8")
    (tables / "irish.csv").write_text("mrn,last_name,first_name,site\n99900012,O'Testy,Ann B,Lung\n")
    (tables / "swap.csv").write_text("mrn,last_name,surgeon,site\n99900012,Example,Sampleton,Lung\n99900013,Sampleton,Example,Lung\n")
    (tables / "mail.csv").write_text("mrn,last_name,note,report,n\n12345,Sampleton,seen with the Sampleton family,reports/Sampleton_Omar.pdf,5\n")
    assert shell(command).stdout.strip() == shown


def test_the_values_of_a_large_table_hold_no_command_up(tables, shell):
    """Its first rows count, and so does the small table after it."""
    (tables / "big.csv").write_text(ROWS[0] + "\n" + "".join(f"{10000000 + i},Example,19{i % 90 + 10}-01-02,TP53,{i * 7919 % 1000003}\n" for i in range(900_000)))
    began = time.monotonic()
    out = shell("wc -l < big.csv; head -n 2 big.csv | tail -n 1 | cut -d, -f1,2,3; tail -n 1 c.csv | cut -d, -f1,2,4").stdout.split()
    assert out == ["900001", "<MRNID>,<NAME>,<DATE>", "<MRNID>,<NAME>,TP53"]
    assert time.monotonic() - began < 6


def test_an_error_while_a_table_is_read_shows_no_line(tables, monkeypatch):
    from phiward import nameindex, tablefiles

    def fails(*_a):
        raise MemoryError
    monkeypatch.setattr(nameindex.Index, "add_name", fails)
    san = sanitize.text_sanitizer(config.load(str(tables)))
    lines = sanitize.Lines(sanitize.TextTable(san, files=tablefiles.Files(["c.csv"], str(tables), values=True)))
    assert {out for _line, out in lines.read(["Example 1950-01-02", "Sampleton 1961-11-30", "Done"])} == {sanitize.WITHHELD}


def test_a_file_that_a_command_names_changes_no_other_line(tables, shell):
    (tables / "notes.md").write_text("# Columns\nlast_name, dob\n\nThe rows, the sites, and the day.\n")
    (tables / "ids.txt").write_text("mrn\n99900012\n")
    (tables / "people.txt").write_text("last_name\nExample\n")
    (tables / "quoted.txt").write_text('patient_name\nMary Ann Example\n"Sampleton, Omar"\n')
    (tables / "phones.txt").write_text('phone\n(212) 555-0143\n"(212) 555-0144"\n')
    for command in ("tail c.csv >/dev/null; echo 'loss,0.1,2,TP53,99900512'", "seq 99900512 99900514 | paste -s -d, - c.csv.gz words.csv | head -1",
                    "wc -l words.csv; echo Done, 5 files", "wc -l notes.md; echo Done, 5 files",
                    "wc -l ids.txt; echo Done; echo 12 rows; echo 99900512 reads", "wc -l notes.md; echo Done", "wc -l < quoted.txt; echo done", "wc -l phones.txt",
                    "wc -l people.txt; echo 'Succeeded : 48'; echo 'Mem:   263841512  18423312'; echo 'Total = 9999'"):
        assert shell(command).stdout == shell.plain(command).stdout


def test_a_file_that_cannot_be_read_stops_no_command(tables, shell):
    (tables / "bad.csv.gz").write_bytes(b"\x1f\x8b\x08\x00" + b"\x00" * 6 + b"\xff" * 100)  # damaged
    (tables / "report.sh").write_text("echo 'bad.csv.gz: 3 rows'\n")
    for command in ("ls bad.csv.gz", "gzip -t bad.csv.gz; echo $?", "sh report.sh", "rm bad.csv.gz; ls *.gz",
                    r"grep -cE '[\w\-.]+' notes.md"):  # Python before 3.11 cannot read this pattern
        assert shell(command, tail=False).stdout == shell.plain(command).stdout or command.startswith("rm")
    assert not (tables / "bad.csv.gz").exists()


@pytest.mark.parametrize("command,printed", [(c, None) for c in (
    "cd wide; : <<'EOF'\n" + "".join(f"b[{i}] = a[{i}] * c[{i + 1}]\nif d[{i}] > e[{i}]: f[{i}] = *g[{i}]\n" for i in range(50)) + "EOF",
    "cd wide; for i in {1..1000}; do echo \"items[$i].name: ok\"; done", "ls wide/s*.txt | tail -n 1")] + [
    # the masks of 40,000 lines take their time in any folder
    ("cd wide; wc -l " + " ".join(f"sample_{i:05}.txt" for i in range(50)) + " >/dev/null; seq 1 40000", "seq 1 40000")], ids=["words", "output", "pattern", "files"])
def test_a_large_folder_does_not_hold_a_command_up(tables, shell, command, printed):
    (tables / "wide").mkdir()
    for i in range(10_000):
        (tables / "wide" / f"sample_{i:05}.txt").write_text(f"mrn,last_name,n\n999{i:05},Example,{i}\n")
    took = []
    for run_it, what in ((shell, printed) if printed else (shell.plain, command), (shell, command)):
        began = time.monotonic()
        assert run_it(what).returncode == 0
        took.append(time.monotonic() - began)
    assert took[1] < took[0] + 2, took


@needs_confine
def test_the_gateway_reads_the_header_of_a_protected_table(tree, tables):
    root = tree / "phi"
    (root / "c.csv").write_text("\n".join(ROWS) + "\n")
    out = io.StringIO()
    assert run.execute(["--", "tail", "-n", "2", str(root / "c.csv")], str(tree / "repo"), dict(os.environ), out) == 0
    assert "TP53" in out.getvalue() and not re.search("9990001|Example|Sampleton|19[56]", out.getvalue()), out.getvalue()
    (root / "t.tsv").write_text("\n".join(ROWS).replace(",", "\t") + "\n")
    assert run.execute(["--", "grep", "-rn", "TP53", str(root)], str(tree / "repo"), dict(os.environ), out) == 0
    assert "TP53" in out.getvalue() and not re.search("9990001|Example|Sampleton|19[56]", out.getvalue()), out.getvalue()
    assert run.execute(["--", "awk", "{print $4, $3, $2}", str(root / "t.tsv")], str(tree / "repo"), dict(os.environ), out) == 0
    assert "TP53 <DATE> <NAME>" in out.getvalue() and not re.search("Example|Sampleton|19[56]", out.getvalue()), out.getvalue()


@needs_confine
def test_a_file_that_the_gateway_hides_changes_no_other_line(tree):
    """Else the masks of another line say whether it is a table with a column of names."""
    f, said = tree / "home" / ".ssh" / "x.csv", []
    f.parent.mkdir(exist_ok=True)
    for text in ("a,b,c\n1,2,3\n", "mrn,last_name,n\n99900012,Example,3\n"):
        f.write_text(text)
        out = io.StringIO()
        run.execute(["--", "sh", "-c", f"cat {f}; echo Aaa,Qqqrr,zz"], str(tree / "repo"), dict(os.environ), out)
        said.append(out.getvalue())
    assert "Aaa,Qqqrr,zz" in said[0] == said[1], said
