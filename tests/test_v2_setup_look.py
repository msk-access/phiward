"""How `phiward setup` looks: its parts, the width of its text, the plain mode, the summary, the
stop message, and that its defaults stay as they were.

setup names five fixed parts (Machine, Config, Wiring, Broker, Summary) as `Step N of 5`; a part
not run here shows as `-` in the summary. Its text is wrapped to 80 columns, and no paragraph is
longer than 3 lines. Colour and symbols only on a terminal with a UTF-8 locale, no NO_COLOR and
a TERM that is not dumb; else plain ASCII. The summary ends with `Next: exec $SHELL -l`. A stop
(Ctrl-C, end of input) lists every write made so far.

Made-up trees and stub rows only. The Linux tests patch `sys.platform`, so they run on a Mac too.
"""

import ast
import inspect
import io
import os
import re
import sys
from pathlib import Path

import pytest

from phiward import claude_env, hidden, machine, mcp_config, pin, service, setup_cmd

from helpers import needs_confine

SRC = Path(__file__).resolve().parents[1] / "src" / "phiward" / "setup_cmd.py"


# --- the defaults stay as they were ------------------------------------------------------------

def _words(node):
    """The first words of a question, from its source (a literal, an f-string or a sum)."""
    text = re.sub(r"\bf(['\"])", r"\1", ast.unparse(node)).replace("\\n", " ")
    text = re.sub(r"[^A-Za-z0-9 ~/\[\]=?_-]", " ", text)
    return " ".join(text.split()[:5])


def _defaults():
    """Every question setup asks, with the source of its default: `yes(q, default)` (no default:
    False) and `line(prompt) or default` (none: "")."""
    tree = ast.parse(SRC.read_text())
    parent = {}
    for n in ast.walk(tree):
        for c in ast.iter_child_nodes(n):
            parent[c] = n
    out = []
    for n in ast.walk(tree):
        if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and isinstance(n.func.value, ast.Name) and n.func.value.id in ("ask", "self")
                and n.func.attr in ("yes", "line")):
            continue
        if ast.unparse(n.args[0]) == "f'{question} {hint} '":
            continue  # yes() itself
        if n.func.attr == "yes":
            d = ast.unparse(n.args[1]) if len(n.args) > 1 else "False"
            for k in n.keywords:
                if k.arg == "default":
                    d = ast.unparse(k.value)
        else:
            p = parent.get(n)
            while isinstance(p, ast.Call):  # .lower() and the like
                p = parent.get(p)
            if isinstance(p, ast.Attribute):
                p = parent.get(parent.get(p))
            d = ast.unparse(p.values[1]) if isinstance(p, ast.BoolOp) and \
                isinstance(p.op, ast.Or) and len(p.values) > 1 else ""
        out.append((n.func.attr, _words(n.args[0]), d))
    return sorted(out)


# measured on the code before the change (2026-12-02): every question and its default
DEFAULTS = sorted([
    ("line", "Add one an empty line", ""),
    ("line", "Choose 1 2 or 3", "current"),
    ("line", "Choose 1 2 or 3", "'1'"),
    ("line", "Choose names or n for", "default"),
    ("line", "Its login host exactly as", "dflt"),
    ("line", "Protected folders on the cluster", ""),
    ("line", "Results folder [ suggest ]", "suggest"),
    ("line", "Short name for the cluster", "old_alias"),
    ("line", "Your scripts folder Enter for", ""),
    ("line", "Your user name there as", "udflt"),
    ("line", "Your work folder there absolute", "wdflt"),
    # the wiring's question (it replaced "Wire Claude Code for every ... now? [Y/n]"): its
    # default moved from Yes to No, so Enter writes nothing to the user's Claude Code settings
    ("line", "Write these changes? ? shows", "'n'"),
    ("yes", "Add socat now?", "True"),
    ("yes", "Allow --net?", "bool(br.get('net', False))"),
    ("yes", "Approve these found program s", "default"),
    ("yes", "Do you work with an", "False"),
    ("yes", "Fix it now?", "True"),
    # an alias the answers send to another account, or whose account ssh cannot say: its old
    # copy remotes go unless kept
    ("yes", "Keep them for user login", "False"),
    # remotes set for the short name only (no ssh config of phiward's): kept unless dropped.
    # Both reduce to one key here; test_v2_setup_rows'
    # test_a_retargeted_alias_asks_about_its_old_copy_remotes tells them apart (Enter in each)
    ("yes", "Keep them for user login", "True"),
    ("yes", "Keep your config as it", "True"),
    ("yes", "Limit the network of shell", "bool(nw.get('limit', profile == 1))"),
    ("yes", "Put ~/claude-env/sandbox-bin first on PATH", "True"),
    # phiward's own ssh config, changed to the HPC answers (Enter: yes, as they were typed)
    ("yes", "Put your answers first in", "True"),
    ("yes", "Remove [shell] old_bubblewrap?", "False"),
    ("yes", "Remove all of these and", "False"),
    ("yes", "Set [shell] old_bubblewrap = true?", "False"),
    ("yes", "Start the broker at every", "True"),
    # bare [remote] roots of a one-cluster config, when a second cluster is added
    ("yes", "Tie them to reached[0] the", "True"),
    ("yes", "Use these team settings?", "False"),
    ("yes", "Write it to path ?", "False"),
    ("yes", "Write it to path ?", "True"),
])


def test_every_question_keeps_its_default():
    assert _defaults() == DEFAULTS


# --- a fresh run on a Linux node whose bubblewrap cannot hide a socket -------------------------

@pytest.fixture
def fresh(tree, home, monkeypatch):
    """Linux x86_64, Mode A no until ~/claude-env is made (stubbed), then yes; every @genomics
    program found; the wiring, the pins and the broker service stubbed."""
    from helpers import pack_bin
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(hidden, "_platform", lambda: ("linux", "x86_64"))
    monkeypatch.setattr(hidden, "sockets_blocked", lambda: True)
    monkeypatch.setattr(claude_env, "account_home", lambda: str(home))
    monkeypatch.setenv("PATH", pack_bin(home) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("SHELL", "/bin/bash")
    answers = iter(["no", "yes"])
    last = ["no"]

    def mode_a(p, h, **k):
        last[0] = next(answers, last[0])
        a = last[0]
        return machine.Row(machine.MODE_A, a, "FAKE-cannot hide a socket" if a == "no" else
                           "it hides a socket", machine.NO_STEP if a == "no" else "")
    monkeypatch.setattr(machine, "mode_a", mode_a)
    monkeypatch.setattr(machine, "socat", lambda p, h, a: machine.Row(machine.SOCAT, "yes", "",
                                                                      ""))
    monkeypatch.setattr(machine, "gateway", lambda: machine.Row(machine.GATEWAY, "yes", "", ""))
    monkeypatch.setattr(machine, "mode_b", lambda g, la: machine.Row(machine.MODE_B, "yes", "",
                                                                     ""))
    monkeypatch.setattr(machine, "launchers", lambda: machine.Row(machine.LAUNCHERS, "yes", "",
                                                                  ""))
    monkeypatch.setattr(claude_env, "fetch", lambda h: None, raising=False)
    monkeypatch.setattr(claude_env, "make", lambda h, only_socat=False: claude_env.Result(
        True, "Made ~/claude-env in 48 s: bubblewrap 0.13.1 and socat 1.8.1.3 in "
              "~/claude-env/sandbox-bin."))
    monkeypatch.setattr(claude_env, "add_path_line", lambda h, sh, env=None: (
        True, f"Added the PATH line to {h}/.bashrc. Open a new shell."))
    monkeypatch.setattr(pin, "describe", lambda cfg, env, records=None: ["/usr/bin/FAKE-tool  (new)"])
    monkeypatch.setattr(pin, "write_pins", lambda *a, **k: None)
    from helpers import stub_wiring
    stub_wiring(monkeypatch)  # a made-up screen; the write says it worked
    monkeypatch.setattr(service, "main", lambda argv: 0)
    monkeypatch.setattr(service, "no_manager_text", lambda: "")  # a user manager is there
    monkeypatch.setattr(mcp_config, "servers", lambda cwd, home: {})
    return home


FRESH = ["y", "y",            # fix it now; the PATH line
         "1", "@ROOT@", "",   # real data; one root
         "", "",              # the results folder: the suggestion; no scripts folder
         "n", "1", "n",       # the shell's network; no subject IDs; no HPC
         "y", "y", "y", "y"]  # write; approve; wire; the broker


def _run(home, tree, answers=FRESH, ask_class=None):
    out = io.StringIO()
    cls = ask_class or setup_cmd.Ask
    ask = cls(io.StringIO("\n".join(a.replace("@ROOT@", str(tree / "phi")) for a in answers)
                          + "\n"), out)
    code = None
    try:
        code = setup_cmd.dialogue(ask, str(home / ".config" / "phiward" / "config.toml"),
                                  str(home), dict(os.environ))
    except EOFError:
        pass
    return code, out.getvalue()


class Echo(setup_cmd.Ask):
    """An Ask that shows each answer and its Enter, as a terminal does."""

    def line(self, prompt):
        got = super().line(prompt)
        self.fout.write(got + "\n")
        return got


class Rec(Echo):
    """An Ask that measures what it says: the longest run of prose lines (a paragraph: says with
    no blank line, prompt or code between them, after wrapping)."""

    def __init__(self, fin, fout, style="plain"):
        super().__init__(fin, fout, style=style)
        self.run = 0
        self.longest = 0

    def say(self, msg=""):
        n = len(self.wrap(msg)) if msg else 0
        self.run = self.run + n if n else 0
        if self.run > self.longest:
            self.where = msg
        self.longest = max(self.longest, self.run)
        super().say(msg)

    def line(self, prompt):
        self.run = 0
        return super().line(prompt)

    def code(self, msg):
        self.run = 0
        super().code(msg)


def _ascii(text):
    return all(ord(c) < 128 for c in text)


# --- the parts -----------------------------------------------------------------------------------

def test_the_parts_have_fixed_headers_in_order(fresh, tree):
    code, out = _run(fresh, tree)
    assert code == 0, out
    heads = re.findall(r"^Step (\d) of 5 - (\w+)$", out, re.M)
    assert heads == [("1", "Machine"), ("2", "Config"), ("3", "Wiring"), ("4", "Broker"),
                     ("5", "Summary")], out


def test_on_macos_the_machine_part_is_not_run_and_shows_as_skipped(fresh, tree, monkeypatch):
    # it asserted no "Step 1 of 5" here, so a macOS run started at "Step 2 of 5" (found by the
    # macOS install test); the Machine step now shows, with nothing to check, before Config
    monkeypatch.setattr(sys, "platform", "darwin")
    code, out = _run(fresh, tree, FRESH[2:])
    assert code == 0, out
    heads = re.findall(r"^Step (\d) of 5 - (\w+)$", out, re.M)
    assert heads[:2] == [("1", "Machine"), ("2", "Config")], out
    machine_part = out.split("Step 1 of 5 - Machine", 1)[1].split("Step 2 of 5", 1)[0]
    assert machine_part.strip() == "Nothing to check on this system.", machine_part
    summary = out.split("Step 5 of 5 - Summary", 1)[1]
    assert re.search(r"^  -\s+Machine\b", summary, re.M), summary


# --- the width and the paragraphs ---------------------------------------------------------------

def test_text_fits_80_columns_and_no_paragraph_is_longer_than_3_lines(fresh, tree):
    asks = []

    def make(fin, fout):
        asks.append(Rec(fin, fout))
        return asks[0]
    code, out = _run(fresh, tree, ask_class=make)
    assert code == 0, out
    wide = [ln for ln in out.splitlines() if len(ln) > 80 and
            max(len(w) for w in ln.split()) < 40]  # a long path cannot be broken
    assert not wide, wide
    assert asks[0].longest <= 3, (asks[0].longest, asks[0].where)


def test_a_wrapped_prompt_still_ends_in_its_hint():
    out = io.StringIO()
    ask = setup_cmd.Ask(io.StringIO("y\n"), out)
    assert ask.yes("FAKE " * 30 + "question?", True)
    assert out.getvalue().endswith("[Y/n] ") and max(len(x) for x in
                                                       out.getvalue().splitlines()) <= 80


# --- plain and styled -----------------------------------------------------------------------------

class TtyOut(io.StringIO):
    def isatty(self):
        return True


@pytest.mark.parametrize("env,tty,want", [
    ({"LANG": "en_US.UTF-8", "TERM": "xterm"}, True, "styled"),
    ({"LANG": "en_US.utf8", "TERM": "xterm"}, True, "styled"),
    ({"LANG": "en_US.UTF-8", "TERM": "xterm"}, False, "plain"),
    ({"LANG": "en_US.UTF-8", "TERM": "xterm", "NO_COLOR": "1"}, True, "plain"),
    ({"LANG": "en_US.UTF-8", "TERM": "xterm", "NO_COLOR": ""}, True, "styled"),
    ({"LANG": "en_US.UTF-8", "TERM": "dumb"}, True, "plain"),
    ({"LANG": "C", "TERM": "xterm"}, True, "plain"),
    ({"TERM": "xterm"}, True, "plain"),
    ({"LANG": "en_US.UTF-8", "LC_ALL": "C", "TERM": "xterm"}, True, "plain"),
    ({"LANG": "C", "LC_CTYPE": "C.UTF-8", "TERM": "xterm"}, True, "styled"),
    ({"LANG": "en_US.UTF-8", "LC_ALL": "", "TERM": "xterm"}, True, "styled"),
])
def test_the_style_follows_the_terminal_and_the_locale(env, tty, want):
    stream = TtyOut() if tty else io.StringIO()
    assert setup_cmd.style_for(stream, env) == want


def test_the_plain_run_is_ascii_with_no_escape_codes(fresh, tree):
    _code, out = _run(fresh, tree)
    assert "\x1b" not in out and _ascii(out.replace(str(tree), "T")), out


def test_the_styled_run_has_symbols_and_colour(fresh, tree):
    _code, out = _run(fresh, tree, ask_class=lambda i, o: Echo(i, o, style="styled"))
    assert "Step 1 of 5 · Machine" in out and "✓" in out and "\x1b[" in out, out
    for ln in out.splitlines():  # never a colour after a prompt's hint (the pty drivers)
        assert not re.search(r"[\]>] ?\x1b", ln), ln


# --- the summary ----------------------------------------------------------------------------------

def test_the_summary_marks_each_part_and_ends_with_a_new_shell(fresh, tree):
    _code, out = _run(fresh, tree)
    summary = out.split("Step 5 of 5 - Summary", 1)[1]
    for part in ("Machine", "Config", "Wiring", "Broker"):
        assert re.search(rf"^  ok\s+{part}\b", summary, re.M), (part, summary)
    assert out.rstrip().splitlines()[-1] == "Next: exec $SHELL -l", out


@pytest.mark.parametrize("shell, files, note, last", [
    ("/bin/bash", {".bashrc": "# FAKE\n", ".bash_profile": ". ~/.bashrc\n"}, False,
     "Next: exec bash -i"),
    ("/bin/bash", {".bashrc": "# FAKE\n", ".bash_profile": "# FAKE: reads nothing else\n"},
     True, "Next: exec bash -i"),
    ("/bin/bash", {".bash_profile": "# FAKE\n"}, False, "Next: exec $SHELL -l"),
    ("/bin/zsh", {".zshrc": "# FAKE\n"}, False, "Next: exec $SHELL -l"),
    ("", {".profile": "# FAKE\n"}, False, "Next: open a new terminal"),
])
def test_the_last_step_gives_a_shell_that_reads_the_start_file(
        fresh, tree, monkeypatch, shell, files, note, last):
    """#154's fix for doctor, in setup's last line: a bash login shell reads .bashrc only through
    bash's login file, so for .bashrc it is `exec bash -i`, with setup's note when that login
    file does not read it. With no SHELL, `exec $SHELL -l` would run `exec -l`: open a new
    terminal."""
    if shell:
        monkeypatch.setenv("SHELL", shell)
    else:
        monkeypatch.delenv("SHELL", raising=False)
    monkeypatch.delenv("ZDOTDIR", raising=False)
    for name, text in files.items():
        (fresh / name).write_text(text)
    _code, out = _run(fresh, tree)
    lines = out.rstrip().splitlines()
    assert lines[-1] == last, out
    summary = " ".join(out.split("Step 5 of 5", 1)[1].split())  # the note wraps with the path
    assert ("does not read ~/.bashrc" in summary) is note, out


def test_the_summary_marks_a_failed_wiring_and_a_skipped_broker(fresh, tree, monkeypatch):
    from helpers import stub_wiring
    stub_wiring(monkeypatch, ok=False)  # the write fails
    _code, out = _run(fresh, tree, FRESH[:-1] + ["n"])
    summary = out.split("Step 5 of 5 - Summary", 1)[1]
    assert re.search(r"^  FAIL\s+Wiring\b", summary, re.M), summary
    assert any(f"`{setup_cmd.WIRE_STEP}`" in ln for ln in summary.splitlines()), summary
    assert re.search(r"^  -\s+Broker\b", summary, re.M), summary
    assert "phiward broker --service --write" in summary, summary
    assert out.rstrip().splitlines()[-1] == "Next: exec $SHELL -l", out


def test_with_no_user_service_manager_the_broker_part_says_so_and_asks_nothing(fresh, tree,
                                                                              monkeypatch):
    # an HPC login node: systemctl is there, but `systemctl --user` reaches no manager (no
    # XDG_RUNTIME_DIR, not lingering). One plain line with the way that works; no question.
    monkeypatch.setattr(service, "no_manager_text", lambda: "FAKE-no user manager\n")
    calls = []
    monkeypatch.setattr(service, "main", lambda argv: calls.append(argv) or 0)
    _code, out = _run(fresh, tree, FRESH[:-1])  # no answer for the broker
    broker = out.split("Step 4 of 5 - Broker", 1)[1].split("Step 5 of 5", 1)[0]
    assert "Start the broker" not in broker and not calls, broker
    assert "`phiward broker`" in broker and len(broker.strip().splitlines()) <= 2, broker
    summary = out.split("Step 5 of 5 - Summary", 1)[1]
    assert re.search(r"^  -\s+Broker\b", summary, re.M), summary
    assert "`phiward broker`" in summary and "--service" not in summary, summary
    assert out.rstrip().splitlines()[-1] == "Next: exec $SHELL -l", out


def test_systemctl_with_no_user_bus_counts_as_no_service_manager(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(service.shutil, "which", lambda name, path=None: "/usr/bin/" + name)
    assert service.no_manager_text() == ""  # conftest: a user bus is there
    monkeypatch.setattr(service, "_has_user_bus", lambda: False)
    text = service.no_manager_text()
    assert "systemctl --user" in text and "`phiward broker`" in text, text


@pytest.mark.parametrize("env,files,want", [
    ({}, [], False),                                            # no XDG_RUNTIME_DIR
    ({"XDG_RUNTIME_DIR": "@D@"}, [], False),                    # no bus in it
    ({"XDG_RUNTIME_DIR": "@D@"}, ["bus"], True),
    ({"XDG_RUNTIME_DIR": "@D@"}, ["systemd/private"], True),
    ({"XDG_RUNTIME_DIR": "relative"}, [], False),
])
def test_the_user_bus_is_found_only_where_systemctl_user_can_reach_it(tmp_path, env, files, want):
    d = tmp_path / "run-user-FAKE"
    for f in files:
        (d / f).parent.mkdir(parents=True, exist_ok=True)
        (d / f).write_text("")
    env = {k: v.replace("@D@", str(d)) for k, v in env.items()}
    assert service.user_bus(env) is want


# --- the progress line ----------------------------------------------------------------------------

def test_a_progress_line_comes_before_the_env_is_made(fresh, tree):
    _code, out = _run(fresh, tree)
    assert "Making ~/claude-env ..." in out, out
    assert out.index("Making ~/claude-env ...") < out.index("Made ~/claude-env"), out


def test_the_styled_progress_line_counts_and_stops(fresh, tree, monkeypatch):
    import threading
    import time
    import types
    real = claude_env.make

    def slow(h, only_socat=False):
        time.sleep(1.3)
        return real.__wrapped__(h) if hasattr(real, "__wrapped__") else claude_env.Result(
            True, "Made ~/claude-env in 1 s: FAKE")
    monkeypatch.setattr(claude_env, "make", slow)
    started = []

    joined = []

    class Seen(threading.Thread):  # the threads setup starts: other tests' threads may come
        def start(self):            # and go meanwhile, so the count of all of them is no test
            started.append(self)
            super().start()

        def join(self, timeout=None):
            super().join(timeout)
            if not self.is_alive():
                joined.append(self)
    # setup's own name only: the threading module is every module's, and a thread another
    # test left may start meanwhile
    monkeypatch.setattr(setup_cmd, "threading",
                        types.SimpleNamespace(Thread=Seen, Event=threading.Event))
    _code, out = _run(fresh, tree, ask_class=lambda i, o: setup_cmd.Ask(i, o, style="styled"))
    assert "\r" in out and "0:01" in out, out
    # setup waited for each thread to end: one that ended on its own before this check, but that
    # setup never waited for, could still be writing when setup prints its next line
    assert started and all(t in joined for t in started), (started, joined)


# --- the stop message -----------------------------------------------------------------------------

def test_a_stop_lists_every_write_so_far(fresh, tree, monkeypatch):
    path = fresh / ".config" / "phiward" / "config.toml"
    monkeypatch.setenv("PHIWARD_CONFIG", str(path))
    (fresh / ".bashrc").write_text("# FAKE\n")
    monkeypatch.setattr(claude_env, "add_path_line", lambda h, sh, env=None: (
        True, f"Added the PATH line to {h}/.bashrc. Open a new shell."))
    out = TtyOut()
    tty_in = TtyOut("y\ny\n")  # fix it now; the PATH line; then the input ends
    assert setup_cmd.main([], tty_in, out) == 1
    stop = out.getvalue().rsplit("setup stopped", 1)[1]
    assert "~/claude-env" in stop and str(fresh / ".bashrc") in stop, stop
    assert "nothing more" not in stop.lower() or "~/claude-env" in stop, stop


def test_a_stop_before_any_write_says_nothing_was_written(fresh, tree, monkeypatch):
    monkeypatch.setenv("PHIWARD_CONFIG", str(fresh / ".config" / "phiward" / "config.toml"))
    out = TtyOut()
    assert setup_cmd.main([], TtyOut("n\n"), out) == 1  # no fix; then the input ends
    assert "setup stopped; nothing was written." in out.getvalue(), out.getvalue()


@pytest.mark.parametrize("root, step", [
    (False, "Next: once you know the folder that holds protected data, run `(cd ~ && phiward "
            "setup)` again and give it."),
    (True, "Next: run `(cd ~ && phiward setup)` again to write it."),
])
@needs_confine  # without confinement, setup asks first whether to fix it
def test_enter_at_every_question_ends_with_the_next_step(tree, tmp_path, root, step):
    """A new user who presses Enter at every question (the subjects question included) gets
    through, writes nothing (the write question's default is No), and ends on one next step."""
    from test_v2_release_review import _drive_setup
    cfg = tmp_path / "cfg" / "config.toml"
    cfg.parent.mkdir()
    answers = (["", str(tree / "phi")] if root else []) + [""] * 40
    code, out = _drive_setup(tree, answers, cfg)
    assert code == 1 and not cfg.exists(), out[-1500:]
    assert " ".join(out.split()).endswith(step), out[-1500:]
    # one step after the declined write (the Machine screen's rows, on Linux, name their own)
    assert "Nothing was written." in out, out[-1500:]
    assert out.split("Nothing was written.")[-1].count("Next:") == 1, out[-1500:]


# --- the download, under the fix's one yes --------------------------------------------------------

def test_setup_downloads_micromamba_under_the_fix_yes(fresh, tree, monkeypatch):
    calls = []

    def make(h, only_socat=False):
        calls.append("make")
        if len(calls) == 1:
            return claude_env.Result(False, "FAKE-no tool", fetch=True)
        return claude_env.Result(True, "Made ~/claude-env in 3 s: FAKE")
    monkeypatch.setattr(claude_env, "make", make)
    monkeypatch.setattr(claude_env, "fetch", lambda h: calls.append("fetch"))
    _code, out = _run(fresh, tree)
    assert calls == ["make", "fetch", "make"], calls
    assert out.count("[Y/n]") + out.count("[y/N]") == FRESH_QUESTIONS, out  # no new question
    assert "Downloaded micromamba" in out and "FAKE-no tool" not in out, out


def test_a_failed_download_makes_nothing_and_names_the_steps(fresh, tree, monkeypatch):
    calls = []

    def make(h, only_socat=False):
        calls.append("make")
        return claude_env.Result(False, "FAKE-no tool", fetch=True)
    monkeypatch.setattr(claude_env, "make", make)
    monkeypatch.setattr(claude_env, "fetch", lambda h: claude_env.Result(False, "FAKE-offline"))
    _code, out = _run(fresh, tree, ["y", "n"])
    assert calls == ["make"] and "FAKE-offline" in out, out
    assert "first on PATH" not in out, out


FRESH_QUESTIONS = 8  # the [Y/n] and [y/N] questions of FRESH


# --- old_bubblewrap after ~/claude-env was made (it was offered again) ----------------------------

def test_no_old_bubblewrap_offer_once_the_env_is_ready_but_not_on_path(fresh, tree, monkeypatch):
    # the PATH line could not be added (a start file that is a link, or none): Mode A still
    # reads a PATH without sandbox-bin and says no, but ~/claude-env is there
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: machine.Row(
        machine.MODE_A, "no", "FAKE-cannot hide a socket", machine.NO_STEP))
    monkeypatch.setattr(claude_env, "add_path_line", lambda h, sh, env=None: (
        False, "Add these two lines to your shell's start file, then open a new shell:"))
    _code, out = _run(fresh, tree, ["y", "y"])
    assert "Made ~/claude-env" in out, out
    assert "Set [shell] old_bubblewrap" not in out, out


def test_old_bubblewrap_is_still_offered_after_a_declined_env(fresh, tree, monkeypatch):
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: machine.Row(
        machine.MODE_A, "no", "FAKE-cannot hide a socket", machine.NO_STEP))
    _code, out = _run(fresh, tree, ["n"])
    assert "Set [shell] old_bubblewrap" in out, out


def _text(node):
    """The text of a string expression in the source, each value it formats as `X`; None when
    it is not made of literals."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "X" for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = _text(node.left), _text(node.right)
        return None if a is None or b is None else a + b
    if isinstance(node, ast.IfExp):
        a, b = _text(node.body), _text(node.orelse)
        return None if a is None or b is None else max(a, b, key=len)
    return None


def test_every_paragraph_setup_says_is_3_lines_or_fewer():
    ask = setup_cmd.Ask(io.StringIO(), io.StringIO())
    long = []
    for n in ast.walk(ast.parse(SRC.read_text())):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and \
                n.func.attr == "say" and n.args:
            t = _text(n.args[0])
            if t is not None and len(ask.wrap(t)) > 3:
                long.append((n.lineno, t))
    assert not long, long


# --- lines to copy stay whole (review of the first draft) ----------------------------------------

def test_the_summary_keeps_each_next_command_whole(monkeypatch):
    monkeypatch.setattr(mcp_config, "servers", lambda cwd, home: {})
    out = io.StringIO()
    setup_cmd._summary(setup_cmd.Ask(io.StringIO(), out),
                       machine.Row(machine.MODE_A, "yes", "", ""), None, False, False, True,
                       ("skip", f"not started. Next: {setup_cmd.BROKER_STEP}"),
                       ["Host FAKE-hpc", "  HostName FAKE-hpc.example"])
    lines = out.getvalue().splitlines()
    for cmd in (setup_cmd.WIRE_STEP, "(cd ~ && phiward broker --service --write)",
                "ssh -fN FAKE-hpc"):
        assert any(cmd in ln for ln in lines), (cmd, out.getvalue())


def test_a_result_with_commands_keeps_each_command_line_whole(tmp_path):
    # the bundle's way prints claude_env's texts too: the curl line is copied as it is
    from phiward import bundle
    out = io.StringIO()
    text = claude_env.tool_problem(str(tmp_path)).text
    setup_cmd._tell(setup_cmd.Ask(io.StringIO(), out), "", text)
    want = (f"curl -fsSL {claude_env.MICROMAMBA_URL} | tar -xjf - -C ~/.phiward/tools "
            "--strip-components=1 bin/micromamba")
    assert any(want in ln for ln in out.getvalue().splitlines()), out.getvalue()
    src = inspect.getsource(bundle.main)
    assert "ask.say(r.text)" not in src and "ask.say(text)" not in src


def test_escape_codes_are_not_counted_in_the_width():
    ask = setup_cmd.Ask(io.StringIO(), io.StringIO(), style="styled")
    msg = f"{ask.mark('fail')} " + "x" * 70 + " " + "y" * 7 + " FAKE-more"
    assert [setup_cmd._shown(x) for x in ask.wrap(msg)] == ask.wrap(setup_cmd._shown(msg))


def test_wrapping_keeps_the_spaces_that_align_a_row():
    ask = setup_cmd.Ask(io.StringIO(), io.StringIO())
    row = "  ok    Wiring   " + " ".join(["FAKE-word"] * 12)
    got = ask.wrap(row, hang=17)
    assert got[0].startswith("  ok    Wiring   FAKE-word") and len(got) == 2, got
    assert got[1].startswith(" " * 17 + "FAKE-word"), got
    assert all(len(x) <= setup_cmd.WIDTH for x in got), got


# --- the summary and the stop list say what really happened (review of the first draft) -------

@pytest.mark.parametrize("rc,written", [(1, True), (2, False)],
                         ids=["written-not-loaded", "no-launcher"])
def test_a_broker_service_that_did_not_start_is_not_ok(fresh, tree, monkeypatch, rc, written):
    # service.main: 1 when it wrote the service but could not load it, 2 when it wrote nothing
    monkeypatch.setattr(service, "main", lambda argv: rc)
    _code, out = _run(fresh, tree)
    summary = out.split("Step 5 of 5 - Summary", 1)[1]
    assert "starts at every login" not in summary, summary
    assert re.search(r"^  FAIL\s+Broker\b", summary, re.M), summary
    assert ("login service" in " ".join(setup_cmd._WRITES)) is written, setup_cmd._WRITES


def test_the_service_says_when_it_wrote_but_could_not_load(tree, monkeypatch):
    from helpers import installed_site
    from phiward import selfcheck
    _record, _pkg, exe = installed_site(tree)
    monkeypatch.setattr(mcp_config, "installed_launcher", lambda: str(exe))
    monkeypatch.setattr(selfcheck, "launcher_scripts",
                        lambda record=None, package_dir=None: frozenset({os.path.realpath(exe)}))
    monkeypatch.setenv("HOME", str(tree / "home"))
    for k in ("PHIWARD_CONFIG", "PHIWARD_SPOOL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(service, "no_manager_text", lambda: "")
    monkeypatch.setattr(service, "load", lambda path, runner=None: False)
    monkeypatch.setattr(sys, "stdin", TtyOut(""))
    import contextlib
    with contextlib.redirect_stdout(io.StringIO()) as got:
        assert service.main(["--write"]) == 1
    assert "could not be loaded" in got.getvalue(), got.getvalue()


def test_a_chmod_that_failed_halfway_is_listed(tmp_path, monkeypatch):
    prefix = tmp_path / "FAKE-bwrap-prefix"
    (prefix / "bin").mkdir(parents=True)
    monkeypatch.setattr(claude_env, "remove_group_write", lambda p: [str(prefix / "FAKE-left")])
    monkeypatch.setattr(setup_cmd, "_env_here", lambda: False)
    row = machine.Row(machine.MODE_A, "unknown", "FAKE", f"run `chmod -R go-w {prefix}`")
    del setup_cmd._WRITES[:]
    setup_cmd._offer_group(setup_cmd.Ask(io.StringIO("2\n"), io.StringIO()), row, {})
    assert any(str(prefix) in w and "part" in w for w in setup_cmd._WRITES), setup_cmd._WRITES


def test_a_stop_during_a_write_lists_it(fresh, tree, monkeypatch):
    def main(argv):
        raise KeyboardInterrupt  # while systemctl runs: the service file may be written
    monkeypatch.setattr(service, "main", main)
    with pytest.raises(KeyboardInterrupt):
        _run(fresh, tree)
    assert "broker" in setup_cmd.stopped() and "stopped during it" in setup_cmd.stopped()


# --- the last resort stays where only it helps (review of the fixes) -----------------------------

@pytest.mark.parametrize("arch,step", [("aarch64", "NO_STEP_ARM"), ("x86_64", "NO_STEP")])
def test_an_env_from_another_run_does_not_hide_the_last_resort(monkeypatch, arch, step):
    # a shared home with an env made on an x86_64 node (no use on aarch64), or one made for
    # socat only: only this run's made env means "what is left is the PATH"
    monkeypatch.setattr(hidden, "_platform", lambda: ("linux", arch))
    monkeypatch.setattr(hidden, "sockets_blocked", lambda: True)
    monkeypatch.setattr(claude_env, "state", lambda h: "ours")
    monkeypatch.setattr(claude_env, "account_home", lambda: "/nonexistent/FAKE-home")
    monkeypatch.setattr(setup_cmd, "_READY", [])
    out = io.StringIO()
    row = machine.Row(machine.MODE_A, "no", "FAKE-cannot hide a socket", getattr(machine, step))
    setup_cmd._offer_old(setup_cmd.Ask(io.StringIO("n\n"), out), row)
    assert "Set [shell] old_bubblewrap" in out.getvalue(), out.getvalue()


def test_the_bundle_prints_the_path_line_whole_when_declined():
    from phiward import bundle
    src = inspect.getsource(bundle.main)
    assert 'ask.code("  " + claude_env.path_line(shell))' in src, src


def test_the_claude_folder_chmod_is_in_the_stop_list(fresh, tree, monkeypatch):
    # the Machine step may make the folder of `claude` writable by the operator alone: a write
    from phiward import install
    line = "made ~/FAKE-bin writable by you alone (others in group FAKE could change claude)"
    monkeypatch.setattr(install, "claude_folder_lines", lambda: [line])

    def main(argv):
        raise KeyboardInterrupt
    monkeypatch.setattr(service, "main", main)
    with pytest.raises(KeyboardInterrupt):
        _run(fresh, tree)
    assert line in setup_cmd.stopped(), setup_cmd.stopped()


def test_under_another_home_the_last_step_is_a_shell_with_the_accounts_home(fresh, tree,
                                                                            monkeypatch):
    """setup's PATH line goes into the account's start file, and a new shell reads HOME's: with
    another HOME, `exec bash -i` would read the wrong .bashrc (the diff review)."""
    (fresh / ".bashrc").write_text("# FAKE\n")
    alt = tree / "althome"
    alt.mkdir()
    (alt / ".bashrc").write_text("# FAKE\n")
    monkeypatch.setenv("HOME", str(alt))
    _code, out = _run(fresh, tree)
    assert out.rstrip().splitlines()[-1] == f"Next: open a shell whose HOME is {fresh}", out
