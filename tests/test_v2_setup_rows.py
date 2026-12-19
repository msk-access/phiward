"""setup's first screen: the Mode B and launchers rows, and the questions of a part that cannot
work here (PR 6c).

The first screen says what works on this machine before any question. Mode B's row comes from
the start checks `phiward launch` runs that depend on the machine (a bwrap, a network namespace,
the Landlock ABI and the architecture, an installed phiward). The launchers row judges the files
phiward is started from by the self-check's rule. setup then skips the gateway's questions where
the gateway cannot run on this machine (`machine.gateway_cannot_run`, the rule doctor uses), says
so in one line, and a skipped question never opens anything. Another "no" and "unknown" never
skip. The rows only pick messages: no decision reads them.

Made-up trees and stub rows only. The Linux tests patch `sys.platform`, so they run on a Mac too.
"""

import errno
import io
import os
import sys

import pytest

from phiward import claude_env, config, confine, hidden, machine, selfcheck, setup_cmd
from phiward import wholetool


def never(*a, **k):
    raise AssertionError(f"ran {a}")


@pytest.fixture
def lin(tree, home, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(hidden, "_platform", lambda: ("linux", "x86_64"))  # an x86_64 node
    from helpers import stub_wiring
    stub_wiring(monkeypatch)  # never the real install
    return home


def _row(part, answer, text="", step=""):
    return machine.Row(part, answer, text, step)


YES = {"gateway": "yes", "launchers": "yes"}


def _rows(monkeypatch, mode_a="yes", gateway="yes", mode_b="yes", launchers="yes",
          launchers_step="", gateway_text=None):
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: _row(
        machine.MODE_A, mode_a, "FAKE-mode-a", machine.NO_STEP if mode_a == "no" else ""))
    # a "no" is one the gateway cannot run with (no backend), unless the test names another
    if gateway_text is None:
        gateway_text = confine.NO_BACKEND if gateway == "no" else "FAKE-gateway"
    monkeypatch.setattr(machine, "gateway", lambda: _row(
        machine.GATEWAY, gateway, gateway_text, machine.REMOTE if gateway == "no" else ""))
    monkeypatch.setattr(machine, "mode_b", lambda g, la: _row(machine.MODE_B, mode_b,
                                                              "FAKE-mode-b"))
    monkeypatch.setattr(machine, "launchers", lambda: _row(machine.LAUNCHERS, launchers,
                                                           "FAKE-launchers", launchers_step))
    # socat is there (PR 6d): its offer is tested in test_v2_setup_socat
    monkeypatch.setattr(machine, "socat", lambda p, h, a: _row(machine.SOCAT, "yes"))


def _dialogue(home, answers, cfg_text=""):
    path = home / ".config" / "phiward" / "config.toml"
    if cfg_text:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(cfg_text)
    out = io.StringIO()
    ask = setup_cmd.Ask(io.StringIO("\n".join(answers) + "\n"), out)
    code = None
    try:
        code = setup_cmd.dialogue(ask, str(path), str(home), dict(os.environ))
    except EOFError:
        pass
    return code, out.getvalue(), path


# --- the Mode B row ----------------------------------------------------------------------------

GW_YES = machine.Row(machine.GATEWAY, "yes", "", "")
LA_YES = machine.Row(machine.LAUNCHERS, "yes", "", "")


@pytest.fixture
def mb(tree, monkeypatch):
    """Linux x86_64, a made-up system bwrap, user namespaces on, Landlock ABI 9; each test
    changes one of them. Nothing may run (launch runs no bwrap before its start either)."""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(confine, "system_bwrap", lambda: str(tree / "FAKE-bwrap"))
    sysctl = tree / "FAKE-max_net_namespaces"
    sysctl.write_text("15000\n")
    monkeypatch.setattr(confine, "NETNS_SYSCTL", str(sysctl))
    monkeypatch.setattr(confine, "_machine", lambda: "x86_64")
    monkeypatch.setattr(wholetool, "landlock_abi", lambda: 9)
    monkeypatch.setattr("subprocess.run", never)
    return sysctl


def test_mode_b_is_yes_on_a_machine_launch_starts_on(mb):
    row = machine.mode_b(GW_YES, LA_YES)
    assert row.part == machine.MODE_B and row.answer == "yes", row


def test_mode_b_is_no_without_a_system_bwrap(mb, monkeypatch):
    monkeypatch.setattr(confine, "system_bwrap", lambda: None)
    row = machine.mode_b(GW_YES, LA_YES)
    assert row.answer == "no" and row.text == confine.NO_BACKEND and row.step, row


def test_mode_b_is_no_when_user_network_namespaces_are_off(mb):
    mb.write_text("0\n")
    row = machine.mode_b(GW_YES, LA_YES)
    assert row.answer == "no" and "max_net_namespaces is 0" in row.text, row
    assert row.step == machine.NETNS_STEP, row


@pytest.mark.parametrize("abi", [3, 9])
def test_mode_b_is_no_on_an_arch_with_no_filter_at_any_abi(mb, monkeypatch, abi):
    monkeypatch.setattr(wholetool, "landlock_abi", lambda: abi)
    monkeypatch.setattr(confine, "_machine", lambda: "FAKE-arch")
    row = machine.mode_b(GW_YES, LA_YES)
    assert row.answer == "no" and "FAKE-arch" in row.text, row


def test_mode_b_below_abi_9_says_the_inner_mode_and_its_start_check(mb, monkeypatch):
    monkeypatch.setattr(wholetool, "landlock_abi", lambda: 3)
    row = machine.mode_b(GW_YES, LA_YES)
    assert row.answer == "yes" and "inner mode" in row.text and "refuses" in row.text, row


@pytest.mark.parametrize("answer", ["no", "unknown"])
def test_mode_b_follows_the_launchers_row(mb, answer):
    row = machine.mode_b(GW_YES, machine.Row(machine.LAUNCHERS, answer, "FAKE", "FAKE-step"))
    assert row.answer == answer and machine.LAUNCHERS in row.step, row


@pytest.mark.parametrize("answer", ["no", "unknown"])
def test_mode_b_is_unknown_when_the_gateways_test_of_its_bwrap_did_not_pass(mb, answer):
    row = machine.mode_b(machine.Row(machine.GATEWAY, answer, "FAKE", "FAKE-step"), LA_YES)
    assert row.answer == "unknown" and row.step == "FAKE-step", row


def test_mode_b_is_unknown_when_a_check_fails(mb, monkeypatch):
    def boom():
        raise OSError("FAKE")
    monkeypatch.setattr(wholetool, "landlock_abi", boom)
    row = machine.mode_b(GW_YES, LA_YES)
    assert row.answer == "unknown" and row.step == config.DOCTOR_STEP, row


def test_mode_b_has_no_row_off_linux(mb, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert machine.mode_b(GW_YES, LA_YES) is None


# --- the gateway row: a test that did not finish is unknown -------------------------------------

def test_a_gateway_test_that_did_not_finish_is_unknown(monkeypatch):
    monkeypatch.setattr(confine, "self_test", lambda: f"{confine.BACKEND_FAILED} (TimeoutExpired)")
    assert machine.gateway().answer == "unknown"
    monkeypatch.setattr(confine, "self_test", lambda: confine.NO_BACKEND)
    assert machine.gateway().answer == "no"


# --- the launchers row: launch's own self-check --------------------------------------------------

def test_the_launchers_row_is_yes_when_the_self_check_passes(monkeypatch):
    monkeypatch.setattr(selfcheck, "check_isolated", lambda: (True, []))
    row = machine.launchers()
    assert row.part == machine.LAUNCHERS and row.answer == "yes", row


def test_the_launchers_row_gives_launchs_refusal_and_step(monkeypatch, home):
    bad = [f"{home}/.local/share/uv/tools/phiward/: {selfcheck.WRITABLE}"]
    monkeypatch.setattr(selfcheck, "check_isolated", lambda: (True, bad))
    row = machine.launchers()
    assert row.answer == "no" and row.text == selfcheck.refusal(bad), row
    assert row.step == selfcheck.fix_text(bad, selfcheck._running_package()), row


def test_a_self_check_with_no_answer_is_unknown(monkeypatch):
    monkeypatch.setattr(selfcheck, "check_isolated", lambda: (True, [selfcheck.CHECK_SLOW]))
    assert machine.launchers().answer == "unknown"


def test_a_source_checkout_is_no_unless_phiward_dev(monkeypatch):
    monkeypatch.setattr(selfcheck, "check_isolated", lambda: (False, []))
    monkeypatch.delenv("PHIWARD_DEV", raising=False)
    row = machine.launchers()
    assert row.answer == "no" and "uv tool or pipx" in row.step, row
    monkeypatch.setenv("PHIWARD_DEV", "1")  # launch starts from a checkout then
    assert machine.launchers().answer == "unknown"


# --- the first screen and the skips --------------------------------------------------------------

def test_the_first_screen_has_four_rows(lin, monkeypatch):
    _rows(monkeypatch)
    _code, text, _p = _dialogue(lin, [])
    for part in (machine.MODE_A, machine.GATEWAY, machine.MODE_B, machine.LAUNCHERS):
        assert part in text, text


# profile 1: roots, then (with the gateway) results folder, scripts folder; then network, the
# subjects question, HPC, write
P1_GATEWAY_PROMPTS = ("Results folder", "Your scripts folder", "HPC cluster")


def test_a_gateway_that_cannot_run_skips_its_questions_and_says_so(lin, monkeypatch):
    from helpers import pack_bin
    _rows(monkeypatch, gateway="no")
    monkeypatch.setenv("PATH", pack_bin(lin))  # every @genomics program: the list keeps its name
    _code, text, path = _dialogue(lin, ["1", str(lin.parent / "phi"), "", "n", "1", "y"])
    assert "Written:" in text, text
    for p in P1_GATEWAY_PROMPTS:
        assert p not in text, (p, text)
    assert "Skipped the gateway's questions" in text, text
    data = path.read_text()
    assert '"@genomics"' in data and "write_to" not in data, data  # closed, no new grant


@pytest.mark.parametrize("answer", ["$HOME/FAKE-scripts", "${HOME}/FAKE-scripts"])
def test_a_scripts_folder_is_asked_in_the_form_the_loader_reads(lin, monkeypatch, answer):
    # [broker] commands entries are read with `~/` only: a `$HOME` one is refused at the
    # question, where it can be fixed, never written and refused by the loader later
    _rows(monkeypatch)
    (lin / "FAKE-scripts").mkdir()
    _code, text, _p = _dialogue(lin, ["1", str(lin.parent / "phi"), "", "", answer,
                                         "~/FAKE-scripts"])
    flat = " ".join(text.split())
    assert "Refused: it must be absolute (or start with ~/)" in flat, text
    assert flat.count("Your scripts folder") == 2, text


def test_a_skip_keeps_what_the_config_has(lin, monkeypatch):
    _rows(monkeypatch, gateway="no")
    old = ("[protected_paths]\nroots = [\"%s\"]\n[broker]\ncommands = [\"FAKE-tool\"]\n"
           "write_to = [\"%s\"]\nnet = true\n[copy]\nremotes = [\"FAKE-hpc:/FAKE/work\"]\n"
           % (lin.parent / "phi", lin.parent / "phi" / "sub"))
    # "n": not the fix-only path (PR 6e), every question
    _code, text, path = _dialogue(lin, ["n", "3", "n", "", "n", "", "1", "y"], cfg_text=old)
    assert "Written:" in text, text
    for p in ("3. Write places", "4. Programs", "5. Network for gateway", "6. Copy remotes"):
        assert p not in text, (p, text)
    data = path.read_text()
    assert "FAKE-tool" in data and "FAKE-hpc:/FAKE/work" in data and "/sub" in data, data
    assert "net = true" in data, data  # kept, as Enter keeps it


@pytest.mark.parametrize("answer, why", [
    ("unknown", None), ("yes", None), ("no", "FAKE-inside another sandbox")])
def test_a_gateway_that_can_run_here_or_is_unknown_skips_nothing(lin, monkeypatch, answer, why):
    # a "no" that is not "cannot run on this machine" (doctor's rule) may be fixed here: asked
    _rows(monkeypatch, gateway=answer, gateway_text=why)
    _code, text, _p = _dialogue(lin, ["1", str(lin.parent / "phi"), "", ""])
    assert "Results folder" in text and "Skipped the gateway" not in text, text


def test_mode_a_no_skips_no_question(lin, monkeypatch):
    # [network] costs nothing where Mode A cannot run, and Enter's answer stays the closed one
    _rows(monkeypatch, mode_a="no")
    monkeypatch.setattr(claude_env, "make", never)  # never the real fix, whatever the answers
    _code, text, _p = _dialogue(lin, ["n", "1", str(lin.parent / "phi"), "", "", "", ""])
    assert "Limit the network of shell commands?" in text and "Skipped the gateway" not in text, text


def test_own_modes_are_fixed_by_the_wiring_and_setup_says_so(lin, monkeypatch):
    _rows(monkeypatch, launchers="no", launchers_step=selfcheck.INSTALL_FIXES)
    _code, text, _p = _dialogue(lin, ["1", str(lin.parent / "phi"), "", "", "", "n", "1", "n",
                                     "y", "y", "y", "n"])
    flat = " ".join(text.split())  # setup wraps its text at 80 columns
    assert "the wiring in step 3" in flat, text
    assert "cannot undo a change a group member already made" in flat, text


def test_a_skipped_gateway_approves_no_program(lin, monkeypatch):
    from phiward import pin
    _rows(monkeypatch, gateway="no")
    monkeypatch.setattr(pin, "describe", lambda cfg, env, records=None: ["FAKE-tool (new)"])
    seen = []
    monkeypatch.setattr(pin, "write_pins", lambda cfg, env=None, approve=True, programs=None, **k: seen.append(approve))
    _code, text, _p = _dialogue(lin, ["1", str(lin.parent / "phi"), "", "n", "1", "y", "n"])
    assert "Approve these" not in text and seen == [False], text


def test_a_skip_on_a_fresh_profile_3_config_writes_a_closed_list(lin, monkeypatch):
    _rows(monkeypatch, gateway="no")
    _code, text, path = _dialogue(lin, ["3", str(lin.parent / "phi"), "", "", "n", "1", "y"])
    assert "Written:" in text, text
    data = path.read_text()
    assert "write_to" not in data, data  # a skip adds no grant
    # no list would mean any program, on another node of this home that runs the gateway
    assert "commands" in data and "commands = []" not in data, data


def test_a_skip_on_profile_2_makes_no_results_folder(lin, monkeypatch):
    _rows(monkeypatch, gateway="no")
    _code, text, path = _dialogue(lin, ["2", str(lin.parent / "phi"), "", "1", "y"])
    assert "Written:" in text and "Results folder" not in text, text
    assert not (lin.parent / "phi" / "phiward-results").exists()
    assert "write_to" not in path.read_text()


def test_a_gateway_test_that_raises_is_unknown(monkeypatch):
    def boom():
        raise RuntimeError("FAKE")
    monkeypatch.setattr(confine, "self_test", boom)
    row = machine.gateway()
    assert row.answer == "unknown" and row.step == config.DOCTOR_STEP, row


def test_mode_b_names_the_launchers_before_a_missing_bwrap(mb, monkeypatch):
    # launch checks phiward's own files first (wholetool.build)
    monkeypatch.setattr(confine, "system_bwrap", lambda: None)
    row = machine.mode_b(GW_YES, machine.Row(machine.LAUNCHERS, "no", "FAKE", "FAKE-step"))
    assert row.answer == "no" and machine.LAUNCHERS in row.step, row


def test_no_wiring_line_for_a_fault_the_wiring_does_not_fix(lin, monkeypatch):
    _rows(monkeypatch, launchers="no", launchers_step="FAKE-chmod outside the home folder")
    _code, text, _p = _dialogue(lin, ["1", str(lin.parent / "phi")])
    assert "the wiring near the end of setup" not in text, text


def test_after_the_wiring_setup_says_what_is_left(lin, monkeypatch):
    _rows(monkeypatch, launchers="no", launchers_step=selfcheck.INSTALL_FIXES)
    _code, text, _p = _dialogue(lin, ["1", str(lin.parent / "phi"), "", "", "", "n", "1", "n",
                                      "y", "y", "y", "n"])
    assert "Your launchers still fail: FAKE-launchers" in text, text


def test_an_empty_answer_on_profile_3_with_a_working_gateway_writes_a_closed_list(lin,
                                                                                  monkeypatch):
    # roots, patterns, write places, programs (empty), --net, remotes, [network], identifiers,
    # HPC, the write, then the approval, the wiring and the broker
    _rows(monkeypatch)
    _code, text, path = _dialogue(lin, ["3", str(lin.parent / "phi"), "", "", "", "", "", "",
                                        "", "1", "n", "y", "n", "n", "n"])
    assert "Written:" in text, text
    data = path.read_text()
    # no list would mean any program: the empty answer gets the @genomics programs setup finds
    assert "commands" in data and "commands = []" not in data, data
    assert "Empty: any program" not in text, text


def test_a_hand_written_empty_list_is_still_offered_keep_and_stays_closed(lin, monkeypatch):
    # `commands = []` by hand, with an out-of-date wiring: Keep is offered, and it stays closed
    from phiward import install
    _rows(monkeypatch)
    monkeypatch.setattr(install, "user_wiring_current", lambda cfg, home: False)
    _code, text, path = _dialogue(lin, ["y"], "[broker]\ncommands = []\n")
    assert "Keep your config as it is" in text, text
    assert path.read_text() == "[broker]\ncommands = []\n"
    cfg = config.load("/", env=dict(os.environ, PHIWARD_CONFIG=str(path)))
    assert cfg.command_lists == [[]], cfg.command_lists


@pytest.mark.parametrize("gateway", ["yes", "no"])
def test_made_up_data_keeps_a_hand_written_empty_list_closed(lin, monkeypatch, gateway):
    # `commands = []` by hand means no program; choice 2 (made-up data) asks no program question,
    # and its cleanup of empty lists must not drop the key: no key means any program
    from phiward import install
    _rows(monkeypatch, gateway=gateway)
    monkeypatch.setattr(install, "user_wiring_current", lambda cfg, home: True)  # no Keep
    _code, text, path = _dialogue(lin, ["2", str(lin.parent / "phi"), "", "", "1", "y", "n",
                                        "n", "n"],
                                  "[broker]\ncommands = []\n")
    assert "Written:" in text, text
    cfg = config.load("/", env=dict(os.environ, PHIWARD_CONFIG=str(path)))
    assert cfg.command_lists == [[]], (cfg.command_lists, path.read_text())


# --- texts and exits, as a real cluster run met them ---------------------------------------------

def _a_write_before(monkeypatch):
    """The Machine step writes (its chmod of the claude folder), so the stop list has one."""
    from phiward import install
    monkeypatch.setattr(install, "claude_folder_lines", lambda: ["made FAKE-claude-folder private"])


def test_a_declined_config_write_names_what_was_written_before(lin, monkeypatch):
    _rows(monkeypatch, gateway="no")
    _a_write_before(monkeypatch)
    code, text, path = _dialogue(lin, ["1", str(lin.parent / "phi"), "", "n", "1", "n"])
    assert code == 1 and not path.exists(), text
    assert "Nothing was written" not in text and "FAKE-claude-folder" in text.split(
        "Write it to")[1], text


def test_a_declined_team_names_what_was_written_before(lin, monkeypatch):
    _rows(monkeypatch)
    _a_write_before(monkeypatch)
    out = io.StringIO()
    ask = setup_cmd.Ask(io.StringIO("n\n"), out)
    path = lin / ".config" / "phiward" / "config.toml"
    code = setup_cmd.dialogue(ask, str(path), str(lin), dict(os.environ),
                              {"broker": {"net": False}}, "FAKE-team")
    text = out.getvalue()
    assert code == 1 and "Nothing was written" not in text, text
    assert "FAKE-claude-folder" in text.split("Use these team settings")[1], text
    # a no ends setup with the next step, not only with what was written
    assert " ".join(text.split()).endswith(
        "Next: `(cd ~ && phiward setup)` without `--from` sets up without the team settings; "
        "with `--from` again, it uses them."), text


def test_the_skip_says_what_is_still_asked(lin, monkeypatch):
    _rows(monkeypatch, gateway="no")
    _code, text, _p = _dialogue(lin, ["1", str(lin.parent / "phi"), "", "n", "1", "y"])
    assert "Still asked" in text, text


def test_no_protected_paths_is_said_once(lin, monkeypatch):
    from phiward import install
    _rows(monkeypatch, gateway="no")
    seen = []
    real = setup_cmd._wiring
    monkeypatch.setattr(setup_cmd, "_wiring",
                        lambda ask, home: seen.append(list(install.UNDER_SETUP)) or real(ask, home))
    _code, text, _p = _dialogue(lin, ["1", "", "n", "1", "y", "n"])
    assert text.count("no protected paths") == 1, text
    assert seen == [[True]] and install.UNDER_SETUP == [], seen


def test_install_under_setup_says_no_note_and_one_short_chmod_line(monkeypatch, capsys):
    from phiward import install
    monkeypatch.setattr(selfcheck, "launcher_scripts", lambda *a: frozenset())
    monkeypatch.setattr(selfcheck, "python_places",
                        lambda *a, **k: selfcheck.Places("", [], [], "", ""))
    monkeypatch.setattr(selfcheck, "fix_modes",
                        lambda *a, **k: [f"/FAKE/p{i}/__pycache__" for i in range(59)])
    monkeypatch.setattr(selfcheck, "check_python", lambda places: [])
    monkeypatch.setattr(install, "UNDER_SETUP", [True])
    install.fix_own_modes()
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and "59" in out and "/FAKE/p0" not in out, out


def test_a_declined_fix_only_write_does_not_say_nothing_was_written(lin, monkeypatch):
    path = lin / ".config" / "phiward" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('[broker]\ncommands = ["@genomics"]\n')
    path.chmod(0o600)
    monkeypatch.setattr(setup_cmd, "_WRITES", ["made ~/claude-env"])
    monkeypatch.setattr(setup_cmd, "_PENDING", {"group_writable_ok": ["FAKE-group:/FAKE/prefix"]})
    out = io.StringIO()
    ask = setup_cmd.Ask(io.StringIO("n\n"), out)
    got = setup_cmd._write_pending(ask, str(path), dict(os.environ),
                                   {"broker": {"commands": ["@genomics"]}})
    assert got is None and "Nothing was written." not in out.getvalue(), out.getvalue()


def _changing_records(monkeypatch):
    """program_record as a program that changes after its first scan: the first call gives
    the content shown, every later one a new content."""
    from phiward import pin
    calls = []

    def record(cfg, path=None):
        calls.append(1)
        return [("a" if len(calls) == 1 else "b") * 64 + "  /FAKE/bin/FAKE-tool"]
    monkeypatch.setattr(pin, "program_record", record)
    return "a" * 64 + "  /FAKE/bin/FAKE-tool"


@pytest.mark.parametrize("before", [False, True])
def test_setup_records_the_programs_it_showed(lin, monkeypatch, before):
    # the approval is the scan the operator saw, also when nothing is new (no question): a
    # program that changes after it stays unapproved (the broker refuses it)
    from phiward import pin
    _rows(monkeypatch)
    shown = _changing_records(monkeypatch)
    path = lin / ".config" / "phiward" / "config.toml"
    env = dict(os.environ, PHIWARD_CONFIG=str(path))
    if before:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(pin.pins_path(env), "w") as fh:
            fh.write(f'[programs]\napproved = ["{shown}"]\n')
    answers = ["1", str(lin.parent / "phi"), "", "", "", "n", "1", "n", "y", "y", "n", "n", "n"]
    _code, text, _p = _dialogue(lin, answers)
    assert "Written:" in text, text
    assert pin.read_approved(env) == [shown], text


def _plant_before_the_write(monkeypatch, plant):
    """Runs `plant` when setup asks whether to write the config: after every answer was
    checked, before anything is made."""
    real = setup_cmd.Ask.yes

    def yes(self, question, default=False):
        if question.startswith("Write it to"):
            plant()
        return real(self, question, default)
    monkeypatch.setattr(setup_cmd.Ask, "yes", yes)


@pytest.mark.parametrize("case", ["first", "rerun", "made-since", "made-at-the-move",
                                  "no-hard-links"])
def test_setup_writes_the_config_only_over_the_file_it_read(lin, monkeypatch, case):
    # an empty or half-written config loads, with nothing protected: a reader sees the file
    # setup read or the whole new one. A config another program made after setup read the
    # folder is kept as it is, also one made after the last look, as the new file moves into
    # place (made-at-the-move). Mode 0600, the old file in .bak, no temp file left
    from helpers import pack_bin
    _rows(monkeypatch, gateway="no")
    monkeypatch.setenv("PATH", pack_bin(lin))
    path = lin / ".config" / "phiward" / "config.toml"
    old = f'[protected_paths]\nroots = ["{lin.parent / "phi"}"]\n'
    other = "# FAKE-PT-0001 made by another program\n"
    states = []  # what a reader sees at each move into place
    real, real_link = os.replace, os.link

    def move(a, b, real=real):
        if b == str(path):
            if case == "made-at-the-move":  # another program makes it as the new one moves in
                path.write_text(other)
            states.append(path.read_text() if path.exists() else None)
        return real(a, b)
    monkeypatch.setattr(os, "replace", move)
    monkeypatch.setattr(os, "link", lambda a, b, **kw: move(a, b, lambda a, b: real_link(
        a, b, **kw)))
    if case == "no-hard-links":  # FAT, some shares: a new file cannot get its name by a link
        def no_link(a, b, **kw):
            raise OSError(errno.EPERM, "Operation not permitted")
        monkeypatch.setattr(os, "link", no_link)
    if case == "made-since":
        def plant():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(other)
        _plant_before_the_write(monkeypatch, plant)
    answers = (["n", "3", "n", "", "n", "", "1", "y"] if case == "rerun"
               else ["1", str(lin.parent / "phi"), "", "n", "1", "y"])
    _code, text, _p = _dialogue(lin, answers, cfg_text=old if case == "rerun" else "")
    flat = " ".join(text.split())
    names = [n.name for n in path.parent.iterdir()]
    assert not [n for n in names if n.endswith(".tmp")], names
    bak = path.parent / "config.toml.bak"
    if case == "no-hard-links":  # nothing written, the cause and the next step, no traceback
        assert not path.exists() and f"{path}: its file system has no hard links" in flat, text
        assert f"touch {path}" in flat and "Nothing was written." in flat, text
        assert "Then run `(cd ~ && phiward setup)` again" in flat, text
        return
    if case in ("made-since", "made-at-the-move"):
        assert path.read_text() == other and "changed since setup read it" in flat, text
        assert states == ([other] if case == "made-at-the-move" else []) \
            and not bak.exists(), states
        return
    assert "Written:" in text, text
    assert states == [None if case == "first" else old], states
    assert os.stat(path).st_mode & 0o777 == 0o600 and os.stat(path).st_nlink == 1
    assert bak.read_text() == old if case == "rerun" else not bak.exists()


def _swap_parent_for_a_link(phi, other):
    os.rename(phi, str(phi) + "-moved")
    os.symlink(other, phi)


@pytest.mark.parametrize("plant", ["none", "folder", "link-in-the-path", "folder-during-check"])
def test_the_results_folder_is_the_folder_setup_checked(lin, monkeypatch, plant):
    # the results folder is made after the yes: setup's own (0700); one that appeared since
    # the answer (also while the answer was checked), or a folder above it swapped for a link,
    # is refused before the config is written
    _rows(monkeypatch)
    phi = lin.parent / "phi"
    other = lin.parent / "pub"
    want = phi / "phiward-results"
    if plant == "folder":
        _plant_before_the_write(monkeypatch, want.mkdir)
    elif plant == "folder-during-check":
        real = config.grant_problem

        def grant_problem(p, *a, **k):
            if p == str(want) and not want.exists():
                want.mkdir()  # another program, between the check and the decision
            return real(p, *a, **k)
        monkeypatch.setattr(config, "grant_problem", grant_problem)
    elif plant != "none":
        _plant_before_the_write(monkeypatch, lambda: _swap_parent_for_a_link(phi, other))
    code, text, path = _dialogue(lin, ["1", str(phi), "", "", "", "n", "1", "n", "y", "y",
                                       "n", "n", "n"])
    if plant == "none":
        st = os.lstat(want)
        assert path.exists() and st.st_uid == os.getuid() and st.st_mode & 0o777 == 0o700, text
        return
    assert code == 3 and not path.exists(), text
    flat = " ".join(text.split())
    assert f"Refused: the results folder {want}" in flat and "phiward setup" in flat, text
    if plant not in ("folder", "folder-during-check"):
        made = os.path.join(os.path.realpath(other), "phiward-results")
        assert f"made at {made}" in flat and "give the real folder" not in flat, text
        assert "Nothing was written" not in text and f"made a folder at {made}" in flat, text


OLD_SSH = "Host FAKE-hpc\n  HostName old.example.invalid\n  User FAKE-old\n  ControlPath ~/.ssh/cm-%C\n"
# options for every host first, then the alias and another host
GLOBAL_SSH = ("ControlPath ~/.ssh/cm-%C\nHost FAKE-hpc\n  HostName old.example.invalid\n"
              "  User FAKE-old\nHost FAKE-other\n  HostName other.example.invalid\n")
# the alias set only by `Host *`, with no entry of its own
STAR_SSH = "Host *\n  HostName old.example.invalid\n  User FAKE-old\n"


@pytest.mark.parametrize("where, login, old", [
    ("default", "new.example.invalid", OLD_SSH),     # phiward's own file, at the default path
    ("named", "new.example.invalid", OLD_SSH),       # a file the operator named: never edited
    ("default", "OLD.example.invalid", OLD_SSH),     # the same host (ssh folds case): no word
    ("default", "new.example.invalid", GLOBAL_SSH),  # the other hosts keep the global options
    ("named", "new.example.invalid", STAR_SSH),      # checked also with no `Host FAKE-hpc`
    ("home-var", "new.example.invalid", OLD_SSH),    # named as $HOME/..., as the loader reads it
    ("named-link", "new.example.invalid", OLD_SSH),  # a link (a dotfile manager): still checked
], ids=["own", "named", "same-host", "global-options", "host-star", "home-var", "named-link"])
def test_phiwards_ssh_config_sends_the_alias_where_the_answers_say(lin, monkeypatch, where,
                                                                   login, old):
    # the alias is compared with the answers, by what ssh itself reads (`ssh -G`); setup
    # fixes its own file after a yes, and names the fix for another one
    from phiward import pin
    if not remote_ssh():
        pytest.skip("no system ssh")  # CI and linux-check have one, and fail an unlisted skip
    _rows(monkeypatch)
    monkeypatch.setattr(pin, "program_record", lambda cfg, path=None: [])
    folder = lin / ".config" / "phiward"
    folder.mkdir(parents=True)
    own = folder / "ssh_config"
    ssh = own if where == "default" else lin / "FAKE-ssh_config" if where == "home-var" \
        else lin.parent / "pub" / "FAKE-ssh_config"
    if where == "named-link":
        ssh.symlink_to(lin.parent / "pub" / "FAKE-ssh_config-real")
    ssh.write_text(old)
    cfg = ""
    if where in ("named", "named-link"):
        cfg = f'[copy]\nssh_config = "{ssh}"\n'
    if where == "home-var":
        cfg = '[copy]\nssh_config = "$HOME/FAKE-ssh_config"\n'
    user = "FAKE-old"
    answers = [
        "1", str(lin.parent / "phi"), "", "", "", "n", "1",
        "y", "FAKE-hpc", login, user, "/FAKE/work", "",  # HPC
        "y", "y", "n", "n", "n", "n"]
    _code, text, path = _dialogue(lin, answers, cfg_text=cfg)
    flat = " ".join(text.split())
    assert path.exists(), text
    if login.startswith("OLD"):
        assert "sends FAKE-hpc to" not in flat and ssh.read_text() == old, text
        return
    assert f"{ssh} sends FAKE-hpc to FAKE-old@old.example.invalid" in flat, text
    # a shared connection still open keeps the account it logged in with
    assert "ssh -S OLD-SOCKET -O exit FAKE-hpc" in flat, text  # its socket has the old name
    if where == "default":
        assert "HostName new.example.invalid" in ssh.read_text(), text
        got = _ssh_g(ssh, "FAKE-hpc")
        assert got["hostname"] == "new.example.invalid" and got["user"] == "FAKE-old", got
        assert (folder / "ssh_config.bak").read_text() == old
        assert "controlpath" in _ssh_g(ssh, "FAKE-other") or old != GLOBAL_SSH, text
    else:
        assert ssh.read_text() == old, text  # never edited
        assert "HostName new.example.invalid" in flat and str(ssh) in flat, text
        assert "put these lines first" in flat, text
        # as printed, the lines keep the options above them for every other host
        block = text[text.index("put these lines first"):]
        assert block.index("Host *") > block.index("User FAKE-old"), block


@pytest.mark.parametrize("case", ["check-fails", "changed"])
def test_the_ssh_repair_is_checked_before_it_is_written(lin, monkeypatch, case):
    # the repair goes in place only once ssh reads the answers from it, and only over the file
    # setup read: else phiward's file stays as it is, with no .bak, and setup names the lines
    from phiward import pin, remote
    if case == "changed" and remote._ssh() is None:
        pytest.skip("no system ssh")
    _rows(monkeypatch)
    monkeypatch.setattr(pin, "program_record", lambda cfg, path=None: [])
    folder = lin / ".config" / "phiward"
    folder.mkdir(parents=True)
    own = folder / "ssh_config"
    own.write_text(OLD_SSH)
    other = OLD_SSH + "# FAKE-PT-0001 edit\n"
    if case == "check-fails":  # ssh keeps reading the old account, whatever the file says
        monkeypatch.setattr(remote, "ssh_identity",
                            lambda f, h, **k: ("old.example.invalid", "FAKE-old"))
    else:
        real = setup_cmd.Ask.yes

        def yes(self, question, default=False):
            if question.startswith("Put your answers first"):
                own.write_text(other)  # another editor, between the read and the write
            return real(self, question, default)
        monkeypatch.setattr(setup_cmd.Ask, "yes", yes)
    answers = ["1", str(lin.parent / "phi"), "", "", "", "n", "1",
               "y", "FAKE-hpc", "new.example.invalid", "FAKE-old", "/FAKE/work", "",
               "y", "y", "n", "n", "n", "n"]
    _code, text, path = _dialogue(lin, answers)
    flat = " ".join(text.split())
    assert path.exists(), text
    assert own.read_text() == (OLD_SSH if case == "check-fails" else other), text
    assert not (folder / "ssh_config.bak").exists(), text
    assert "Not changed" in flat and "put these lines first" in flat, text
    assert "changed since" in flat if case == "changed" else "does not read" in flat, text


def test_without_an_ssh_client_setup_says_so(lin, monkeypatch):
    # phiward reaches a cluster only through the system ssh, and setup checks the answers with
    # it: without one, setup says so and what to install, and still keeps the answers
    from phiward import pin, remote
    _rows(monkeypatch)
    monkeypatch.setattr(pin, "program_record", lambda cfg, path=None: [])
    monkeypatch.setattr(remote, "_ssh", lambda: None)
    cfg = '[copy]\nremotes = ["FAKE-a:/FAKE/w"]\n[remote]\nhosts = ["FAKE-a"]\n'
    answers = ["1", str(lin.parent / "phi"), "", "", "", "n", "1",
               "y", "FAKE-a", "new.example.invalid", "FAKE-new", "/FAKE/x", "",
               "y", "y", "n", "n", "n", "n"]
    _code, text, path = _dialogue(lin, answers, cfg_text=cfg)
    flat = " ".join(text.split())
    assert "No system ssh here" in flat and "run setup again" in flat, text
    got = config.load("/", env=dict(os.environ, PHIWARD_CONFIG=str(path)))
    assert "FAKE-a:/FAKE/x" in got.remotes, text


@pytest.mark.parametrize("tie", ["y", "n"])
def test_a_second_cluster_offers_to_tie_the_bare_roots(lin, monkeypatch, tie):
    # a bare [remote] root applies to every alias: when a config that reached one cluster gets
    # a second, setup offers to tie the bare roots to the first; the new cluster's root is
    # written tied to it, with a note that an older phiward refuses that form
    from phiward import pin
    _rows(monkeypatch)
    monkeypatch.setattr(pin, "program_record", lambda cfg, path=None: [])
    cfg = ('[copy]\nremotes = ["FAKE-a:/FAKE/w"]\n'
           '[remote]\nhosts = ["FAKE-a"]\nroots = ["/FAKE/w"]\n')
    answers = ["1", str(lin.parent / "phi"), "", "", "", "n", "1",
               "y", "FAKE-b", "new.example.invalid", "FAKE-new", "/FAKE/x", "", tie,
               "y", "y", "n", "n", "n", "n"]
    _code, text, path = _dialogue(lin, answers, cfg_text=cfg)
    flat = " ".join(text.split())
    assert "would apply to FAKE-b too: /FAKE/w" in flat, text
    assert "An older phiward refuses that form" in flat, text
    got = config.load("/", env=dict(os.environ, PHIWARD_CONFIG=str(path)))
    first = ("FAKE-a" if tie == "y" else "", "/FAKE/w")
    assert got.remote_root_hosts == [first, ("FAKE-b", "/FAKE/x")], text


def test_the_cluster_defaults_come_from_what_ssh_reads(lin, monkeypatch):
    # an alias set by `Host *` (no `Host FAKE-hpc` line) still gives its login host and user as
    # the defaults: Enter keeps them
    from phiward import pin
    if not remote_ssh():
        pytest.skip("no system ssh")
    _rows(monkeypatch)
    monkeypatch.setattr(pin, "program_record", lambda cfg, path=None: [])
    ssh = lin.parent / "pub" / "FAKE-ssh_config"
    ssh.write_text(STAR_SSH)
    cfg = (f'[copy]\nssh_config = "{ssh}"\nremotes = ["FAKE-hpc:/FAKE/work"]\n'
           '[remote]\nhosts = ["FAKE-hpc"]\nroots = ["FAKE-hpc:/FAKE/work"]\n')
    answers = ["1", str(lin.parent / "phi"), "", "", "", "n", "1",
               "y", "", "", "", "", "",
               "y", "y", "n", "n", "n", "n"]
    _code, text, path = _dialogue(lin, answers, cfg_text=cfg)
    assert "[old.example.invalid]" in text and "[FAKE-old]" in text, text
    assert path.exists() and "sends FAKE-hpc to" not in text, text


@pytest.mark.parametrize("keep", ["n", "y", ""])  # "": Enter, the default
@pytest.mark.parametrize("why", ["another-account", "ssh-cannot-say", "no-ssh",
                                 "no-ssh-config"])
def test_a_retargeted_alias_asks_about_its_old_copy_remotes(lin, monkeypatch, keep, why):
    # the answers send the alias to another account, or ssh cannot say which account it went
    # to (an unknown account is never the answered one): its old copy remotes are asked about
    # (default no); its roots stay, since a root dropped would stop masking that path
    from phiward import pin, remote
    if why == "no-ssh":
        monkeypatch.setattr(remote, "_ssh", lambda: None)
    elif remote._ssh() is None:
        pytest.skip("no system ssh")  # setup asks ssh where the alias goes
    _rows(monkeypatch)
    monkeypatch.setattr(pin, "program_record", lambda cfg, path=None: [])
    ssh = lin.parent / "pub" / "FAKE-ssh_config"
    ssh.write_text("FAKE-not-an-option yes\n" + OLD_SSH if why == "ssh-cannot-say" else OLD_SSH)
    # no-ssh-config: as `setup --first-run --remote` writes it, remotes for the short name only
    own = "" if why == "no-ssh-config" else f'ssh_config = "{ssh}"\n'
    cfg = (f'[copy]\n{own}remotes = ["FAKE-hpc:/FAKE/oldwork"]\n'
           '[remote]\nhosts = ["FAKE-hpc"]\nroots = ["FAKE-hpc:/FAKE/oldwork"]\n')
    answers = ["1", str(lin.parent / "phi"), "", "", "", "n", "1",
               "y", "", "new.example.invalid", "FAKE-new", "/FAKE/work", keep, "",
               "y", "y", "n", "n", "n", "n"]
    _code, text, path = _dialogue(lin, answers, cfg_text=cfg)
    flat = " ".join(text.split())
    # each case its own question and default: "too? [Y/n]" only with no ssh config yet
    kept_by_default = why == "no-ssh-config"
    asked = ("Keep them for FAKE-new@new.example.invalid too? [Y/n]" if kept_by_default
             else "Keep them for FAKE-new@new.example.invalid? [y/N]")
    assert "FAKE-hpc:/FAKE/oldwork" in flat and asked in flat, text
    # the cause as it is: the account ssh names, or why setup cannot tell
    assert ("FAKE-old@old.example.invalid" in flat) is (why == "another-account"), text
    cause = {"ssh-cannot-say": f"`ssh -G -F {ssh} FAKE-hpc` failed or took over 10 s",
             "no-ssh": "there is no system ssh"}.get(why)
    assert cause is None or ("cannot tell which account FAKE-hpc went to" in flat
                             and cause in flat), text
    if why == "no-ssh-config":  # set for the short name, no account: kept unless dropped
        assert "set for the short name FAKE-hpc only" in flat and "account" not in \
            flat.split("set for the short name")[1][:120], text
    got = config.load("/", env=dict(os.environ, PHIWARD_CONFIG=str(path)))
    kept = keep == "y" or (keep == "" and kept_by_default)
    assert ("FAKE-hpc:/FAKE/oldwork" in got.remotes) is kept, text
    assert "FAKE-hpc:/FAKE/work" in got.remotes, text
    assert "/FAKE/oldwork" in got.remote_roots, text


def test_without_hard_links_setup_shows_the_ssh_config_to_write(lin, monkeypatch):
    # phiward's ssh config is new, and its file system has no hard links: it is not written.
    # An empty file would give ssh no ControlPath, so setup shows the whole block (the
    # ControlPath too) and the file to put it in
    from phiward import pin, remote
    if remote._ssh() is None:
        pytest.skip("no system ssh")  # setup asks ssh where the alias goes
    _rows(monkeypatch)
    monkeypatch.setattr(pin, "program_record", lambda cfg, path=None: [])

    def no_link(*a, **kw):
        raise OSError(errno.EPERM, "Operation not permitted")  # FAT, some shares
    monkeypatch.setattr(os, "link", no_link)
    cfg = ('[copy]\nremotes = ["FAKE-hpc:/FAKE/oldwork"]\n'
           '[remote]\nhosts = ["FAKE-hpc"]\nroots = ["FAKE-hpc:/FAKE/oldwork"]\n')
    answers = ["1", str(lin.parent / "phi"), "", "", "", "n", "1",
               "y", "", "new.example.invalid", "FAKE-new", "/FAKE/work", "y", "",
               "y", "y", "n", "n", "n", "n"]
    _code, text, path = _dialogue(lin, answers, cfg_text=cfg)
    own = path.parent / "ssh_config"
    flat = " ".join(text.split())
    assert not own.exists() and f"Write these lines to {own}" in flat, text
    shown = flat.split(f"Write these lines to {own}")[1][:400]
    for line in ("Host FAKE-hpc", "HostName new.example.invalid", "User FAKE-new",
                 "ControlPath ~/.ssh/cm-%C", "ControlMaster no",
                 "then run `(cd ~ && phiward setup)` again"):
        assert line in shown, text
    assert f"touch {own}" not in flat, text


def remote_ssh():
    from phiward import remote
    return remote._ssh()


def _ssh_g(path, host):
    import subprocess
    r = subprocess.run([remote_ssh(), "-G", "-F", str(path), "--", host], capture_output=True,
                       text=True, stdin=subprocess.DEVNULL)
    return dict(line.split(" ", 1) for line in r.stdout.splitlines() if " " in line)


@pytest.mark.parametrize("bad", ["FAKE new", "FAKE%u", "-oFAKE"])
def test_the_user_name_for_the_cluster_is_one_word(lin, monkeypatch, bad):
    # the user name goes into phiward's ssh config as it is typed: a name ssh cannot read is
    # refused at the question, and phiward's own file stays as it was
    from phiward import pin, remote
    if remote._ssh() is None:
        pytest.skip("no system ssh")  # setup asks ssh where the alias goes
    _rows(monkeypatch)
    monkeypatch.setattr(pin, "program_record", lambda cfg, path=None: [])
    folder = lin / ".config" / "phiward"
    folder.mkdir(parents=True)
    own = folder / "ssh_config"
    own.write_text(OLD_SSH)
    answers = ["1", str(lin.parent / "phi"), "", "", "", "n", "1",
               "y", "FAKE-hpc", "new.example.invalid", bad, "FAKE-new", "/FAKE/work", "",
               "y", "y", "n", "n", "n", "n"]
    _code, text, _path = _dialogue(lin, answers)
    assert "Refused: give the user name" in text, text
    assert "User FAKE-new" in own.read_text(), text


def test_a_no_with_approvals_that_cannot_be_read_says_only_why_nothing_was_pinned(lin,
                                                                                  monkeypatch):
    # this node's approvals cannot be read (None, never "none"): a "no" keeps nothing, so setup
    # never says "Nothing is approved yet" (or that it kept them); the write refuses and its
    # message is the one setup shows
    from phiward import pin, safeio
    _rows(monkeypatch)
    monkeypatch.setattr(pin, "describe", lambda cfg, env, records=None: ["FAKE-tool (new)"])
    monkeypatch.setattr(pin, "this_node_approvals", lambda env=None: None)

    def refuse(cfg, env=None, approve=True, programs=None, **k):
        assert approve is False
        raise safeio.CheckFailed("FAKE-the approvals cannot be read")
    monkeypatch.setattr(pin, "write_pins", refuse)
    _code, text, _p = _dialogue(lin, ["1", str(lin.parent / "phi"), "", "", "", "n", "1", "n",
                                     "y", "n", "n", "n", "n"])  # ..., no HPC, write, a "no"
    assert "as they are now? [y/N]" in text, text  # not a first approval: never Yes by default
    assert "Not pinned (FAKE-the approvals cannot be read)" in text, text
    assert "Nothing is approved yet" not in text and "Kept your earlier" not in text, text
