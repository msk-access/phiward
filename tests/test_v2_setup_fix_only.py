"""setup's fix-only path, the check again after each fix, and no wiring while Mode A is "no"
(PR 6e).

On Linux, when a user config exists, setup asks once, after the machine rows and their offers,
whether to keep the config as it is and only fix this machine (the Wiring step then shows the
change and asks, as on a first run): only when a
fix ran in this run, or when Claude Code's user wiring is out of date for the config (what
install would write differs from what the settings hold). Else every question, as before: a
re-run to change the config never meets a default yes that keeps it. A yes skips
every config question and writes no config, no backup, no ssh file and no approval. After each
fix that ran, setup checks Mode A and socat again, so a second problem is offered in the same
run. While Mode A is still "no", setup does not wire Claude Code (every shell command of a
session would stop) and says once which choices remain. macOS is as before.

Made-up trees and stub rows only. The Linux tests patch `sys.platform`, so they run on a Mac too.
"""

import io
import json
import os
import sys

import pytest

from phiward import claude_env, config, hidden, install, machine, pin, setup_cmd


def never(*a, **k):
    raise AssertionError(f"ran {a}")


@pytest.fixture
def wired(monkeypatch):
    from helpers import stub_wiring
    seen = []
    stub_wiring(monkeypatch, seen)  # each write (a yes) records the sandbox-bin of its screen
    return seen


@pytest.fixture
def lin(tree, home, monkeypatch, wired):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(hidden, "_platform", lambda: ("linux", "x86_64"))  # an x86_64 node
    # old_bubblewrap's offer, after a declined env, is test_v2_remove_old_bwrap's
    monkeypatch.setattr(setup_cmd, "_offer_old", lambda ask, row: None)
    monkeypatch.setattr(claude_env, "account_home", lambda: str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    # the wiring is out of date, so the question comes without a fix; the tests of B change it
    monkeypatch.setattr(install, "user_wiring_current", lambda cfg, home: False, raising=False)
    _rows(monkeypatch)
    return home


def _row(part, answer, text="", step=""):
    return machine.Row(part, answer, text, step)


CHMOD = [""]


def _rows(monkeypatch, mode_a=("yes",), socat="yes"):
    """Stub rows. `mode_a` is a list of answers, one for each check of Mode A (the last one
    repeats); "chmod" is unknown with the operator's own chmod step. Each check's PATH is kept
    in the list the function returns."""
    seen = []
    left = list(mode_a)

    def mode_a_row(p, h, **k):
        seen.append(os.environ.get("PATH", ""))
        a = left.pop(0) if len(left) > 1 else left[0]
        if a == "chmod":
            return machine.Row(machine.MODE_A, "unknown", "FAKE-group may write",
                               f"the operator runs `chmod -R go-w {CHMOD[0]}` in their own "
                               "terminal", ("FAKE-group",))
        return _row(machine.MODE_A, a, "FAKE-mode-a", machine.NO_STEP if a == "no" else "")
    monkeypatch.setattr(machine, "mode_a", mode_a_row)
    monkeypatch.setattr(machine, "socat", lambda p, h, a: _row(machine.SOCAT, socat,
                                                                "FAKE-socat"))
    monkeypatch.setattr(machine, "gateway", lambda: _row(machine.GATEWAY, "yes"))
    monkeypatch.setattr(machine, "mode_b", lambda g, la: _row(machine.MODE_B, "yes"))
    monkeypatch.setattr(machine, "launchers", lambda: _row(machine.LAUNCHERS, "yes"))
    return seen


def _stub_make(monkeypatch, made, ok=True):
    monkeypatch.setattr(claude_env, "make", lambda h, only_socat=False: made.append(
        only_socat) or claude_env.Result(ok, "Made FAKE" if ok else "FAKE-refused"))
    monkeypatch.setattr(claude_env, "add_path_line", lambda h, sh, env=None: (True, "FAKE-line"))


GOOD = '[protected_paths]\nroots = ["%s"]\n[broker]\ncommands = ["@genomics"]\n'


def _dialogue(home, answers, cfg_text="", team=None):
    path = home / ".config" / "phiward" / "config.toml"
    if cfg_text:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(cfg_text)
    out = io.StringIO()
    ask = setup_cmd.Ask(io.StringIO("\n".join(answers) + "\n"), out)
    code = None
    try:
        code = setup_cmd.dialogue(ask, str(path), str(home), dict(os.environ), team,
                                  "FAKE-team.toml" if team else "")
    except EOFError:
        pass
    return code, out.getvalue(), path


FIX_ONLY = "Keep your config as it is; only fix this machine"
FULL = "How will you use phiward?"
WIRE_Q = "Write these changes? (? shows the full diff)"


# --- the fix-only path --------------------------------------------------------------------------

def test_a_yes_keeps_the_config_and_wires(lin, tree, wired, monkeypatch):
    monkeypatch.setattr(pin, "write_pins", never)
    cfg = GOOD % (tree / "phi")
    path = lin / ".config" / "phiward" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text(cfg)
    os.utime(path, (1_000_000, 1_000_000))
    # keep the config; then a yes at the wiring (it asks now, default No: it once came with the
    # fix-only yes, and that question named the wiring)
    code, text, path = _dialogue(lin, ["y", "y"])
    assert code == 0, text
    assert FIX_ONLY in text and FULL not in text, text
    assert path.read_text() == cfg and path.stat().st_mtime == 1_000_000
    assert sorted(os.listdir(path.parent)) == ["config.toml"]  # no .bak, no ssh file
    assert wired == [""], wired
    assert FIX_ONLY + "?" in text, text
    assert WIRE_Q in text and "Start the broker at every login" not in text, text
    # a step, in the summary (step 5)
    assert "phiward broker --service --write" in text.split("Step 5 of 5 - Summary")[1], text
    assert "phiward doctor" in text, text


def test_a_no_runs_the_whole_dialogue(lin, tree, wired):
    _code, text, _p = _dialogue(lin, ["n"], cfg_text=GOOD % (tree / "phi"))
    assert FIX_ONLY in text and FULL in text, text
    assert wired == []


def test_no_config_no_question(lin):
    _code, text, _p = _dialogue(lin, [])
    assert FIX_ONLY not in text and FULL in text, text


def test_macos_is_as_before(lin, tree, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(machine, "mode_a", never)
    _code, text, _p = _dialogue(lin, [], cfg_text=GOOD % (tree / "phi"))
    assert FIX_ONLY not in text and FULL in text, text


def test_a_config_with_a_problem_gets_the_whole_dialogue(lin):
    _code, text, _p = _dialogue(lin, [], cfg_text='[protected_paths]\nroots = "FAKE-not-a-list"\n')
    assert FIX_ONLY not in text and FULL in text, text


def test_a_config_with_no_program_list_gets_the_whole_dialogue(lin, tree):
    # as `setup --first-run` writes it: "run setup again and choose 1" adds the list
    _code, text, _p = _dialogue(lin, [], cfg_text='[protected_paths]\nroots = ["%s"]\n'
                                % (tree / "phi"))
    assert FIX_ONLY not in text and FULL in text, text


def test_a_config_with_a_removed_key_gets_the_whole_dialogue(lin, tree):
    cfg = GOOD % (tree / "phi") + "confirm = true\n"  # in [broker]
    _code, text, _p = _dialogue(lin, [], cfg_text=cfg)
    assert "dropped from the new file" in text and FIX_ONLY not in text, text


def test_a_team_template_gets_the_whole_dialogue(lin, tree):
    team = {"broker": {"commands": ["@counts"]}}
    _code, text, _p = _dialogue(lin, ["y"], cfg_text=GOOD % (tree / "phi"), team=team)
    assert FIX_ONLY not in text and FULL in text, text


def test_a_config_at_another_place_is_the_one_the_wiring_reads(lin, tree, monkeypatch):
    seen = []
    monkeypatch.setattr(setup_cmd, "wire", lambda pv: seen.append(
        os.environ.get("PHIWARD_CONFIG")) or True)
    monkeypatch.delenv("PHIWARD_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tree / "FAKE-xdg"))
    # keep the config, then a yes at the wiring (its default is No now)
    _code, text, path = _dialogue(lin, ["y", "y"], cfg_text=GOOD % (tree / "phi"))
    assert seen == [str(path)], (seen, text)


# --- the check again after each fix ---------------------------------------------------------------

def test_after_the_fix_mode_a_is_checked_with_sandbox_bin_first(lin, monkeypatch):
    prefix = lin / "FAKE-env"
    prefix.mkdir()
    CHMOD[0] = str(prefix)
    seen = _rows(monkeypatch, mode_a=("no", "chmod", "yes"))
    made = []
    _stub_make(monkeypatch, made)
    monkeypatch.setattr(claude_env, "remove_group_write", lambda p: [])
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    _code, text, _p = _dialogue(lin, ["y", "y", "2"])  # fix, PATH line, chmod at the group screen
    assert "Fix it now?" in text and f"chmod -R go-w {prefix}" in text, text
    assert "Choose 1, 2 or 3, or n for none" in text, text
    assert made == [False] and "Checked again" in text, text
    sb = claude_env.sandbox_bin(str(lin))
    assert seen[0] == "/usr/bin:/bin" and seen[1].startswith(sb + os.pathsep), seen
    assert os.environ["PATH"] == "/usr/bin:/bin"  # put back after the check
    assert text.index("Fix it now?") < text.index("chmod -R go-w") < text.index(FULL), text


def test_after_the_chmod_a_missing_socat_is_offered(lin, monkeypatch):
    prefix = lin / "FAKE-env"
    prefix.mkdir()
    CHMOD[0] = str(prefix)
    _rows(monkeypatch, mode_a=("chmod", "yes"), socat="no")
    made = []
    _stub_make(monkeypatch, made)
    monkeypatch.setattr(claude_env, "remove_group_write", lambda p: [])
    _code, text, _p = _dialogue(lin, ["2", "y", "y"])  # chmod at the group screen, socat, PATH
    assert "Add socat now?" in text and made == [True], text


def test_a_declined_offer_is_asked_once(lin, monkeypatch, tree):
    _rows(monkeypatch, mode_a=("no",))
    monkeypatch.setattr(claude_env, "make", never)
    _code, text, _p = _dialogue(lin, ["n", "y"], cfg_text=GOOD % (tree / "phi"))
    assert text.count("Fix it now?") == 1 and "Checked again" not in text, text


def test_a_failed_fix_is_not_offered_again(lin, monkeypatch, tree):
    _rows(monkeypatch, mode_a=("no",))
    made = []
    _stub_make(monkeypatch, made, ok=False)
    _code, text, _p = _dialogue(lin, ["y", "y"], cfg_text=GOOD % (tree / "phi"))
    assert text.count("Fix it now?") == 1 and made == [False], text


# --- no wiring while Mode A is "no" -------------------------------------------------------------

def test_fix_only_with_mode_a_still_no_does_not_wire(lin, monkeypatch, wired, tree):
    # a fix ran (so the question comes), but Mode A is still no after it
    _rows(monkeypatch, mode_a=("no",))
    _stub_make(monkeypatch, [])
    code, text, _p = _dialogue(lin, ["y", "y", "y"], cfg_text=GOOD % (tree / "phi"))
    assert code == 0 and wired == [], text
    assert FIX_ONLY + "?" in text, text  # no "and wire": it will not wire
    assert text.count("Not wired") == 1, text
    assert "phiward run --remote" in text, text
    assert "phiward install claude --user --write)" not in \
        text.split("Step 5 of 5 - Summary")[1], text


def test_the_whole_dialogue_with_mode_a_no_does_not_wire(lin, monkeypatch, wired, tree):
    _rows(monkeypatch, mode_a=("no",))
    monkeypatch.setattr(claude_env, "make", never)
    _code, text, _p = _dialogue(lin, ["n", "1", str(tree / "phi"), "", "", "", "n", "1", "n",
                                      "y", "y", "n", "n"])
    assert "Written:" in text and WIRE_Q not in text and wired == [], text
    assert text.count("Not wired") == 1, text


def test_a_fix_without_the_path_line_leaves_mode_a_no_and_unwired(lin, monkeypatch, wired, tree):
    _rows(monkeypatch, mode_a=("no",))
    made = []
    _stub_make(monkeypatch, made)
    _code, text, _p = _dialogue(lin, ["y", "n", "y"], cfg_text=GOOD % (tree / "phi"))
    assert made == [False] and wired == [] and "Not wired" in text, text


@pytest.mark.parametrize("answer", ["unknown", "yes"])
def test_mode_a_not_no_wires_as_before(lin, monkeypatch, wired, tree, answer):
    _rows(monkeypatch, mode_a=(answer,))
    _code, text, _p = _dialogue(lin, ["1", str(tree / "phi"), "", "", "", "n", "1", "n",
                                      "y", "y", "y", "n"])
    assert WIRE_Q in text and wired == [""] and "Not wired" not in text, text


def test_fix_only_with_mode_a_unknown_wires(lin, monkeypatch, wired, tree):
    _rows(monkeypatch, mode_a=("unknown",))
    # keep the config, then a yes at the wiring (its default is No now)
    code, text, _p = _dialogue(lin, ["y", "y"], cfg_text=GOOD % (tree / "phi"))
    assert code == 0 and wired == [""] and "Not wired" not in text, text


def test_after_a_made_env_mode_a_still_no_names_the_path_claude_code_reads(lin, monkeypatch,
                                                                            wired, tree):
    _rows(monkeypatch, mode_a=("no",))  # e.g. Claude Code's settings set env.PATH
    made = []
    _stub_make(monkeypatch, made)
    _code, text, _p = _dialogue(lin, ["y", "y", "y"], cfg_text=GOOD % (tree / "phi"))
    assert made == [False] and wired == [] and "Checked again" in text, text
    assert "`env.PATH` in Claude Code's settings" in text, text
    assert machine.NO_STEP not in text.split("Not wired")[1], text


def test_macos_runs_to_the_end_as_before(lin, tree, monkeypatch, wired):
    from phiward import service
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(machine, "mode_a", never)
    started = []
    monkeypatch.setattr(service, "main", lambda argv: started.append(argv) or 0)
    # a Mac has launchctl; a Linux CI host running this test as macOS has none
    monkeypatch.setattr(service, "no_manager_text", lambda: "")
    code, text, _p = _dialogue(lin, ["1", "", "", "", "", "n", "1", "n", "y", "y", "y", "y"],
                               cfg_text=GOOD % (tree / "phi"))
    assert code == 0 and FIX_ONLY not in text, text
    assert "Written:" in text and WIRE_Q in text and wired == [""], text
    assert "launchctl" in text and started == [["--write"]], text
    assert "Not wired" not in text and "Checked again" not in text, text


# --- when the question comes (the operator's option B) ------------------------------------------

def test_a_current_wiring_and_no_fix_gets_the_whole_dialogue(lin, tree, monkeypatch):
    monkeypatch.setattr(install, "user_wiring_current", lambda cfg, home: True, raising=False)
    _code, text, _p = _dialogue(lin, [], cfg_text=GOOD % (tree / "phi"))
    assert FIX_ONLY not in text and FULL in text, text


def test_a_fix_in_this_run_asks_even_with_a_current_wiring(lin, tree, monkeypatch):
    monkeypatch.setattr(install, "user_wiring_current", lambda cfg, home: True, raising=False)
    _rows(monkeypatch, mode_a=("no", "yes"))
    made = []
    _stub_make(monkeypatch, made)
    _code, text, _p = _dialogue(lin, ["y", "y"], cfg_text=GOOD % (tree / "phi"))
    assert made == [False] and FIX_ONLY in text, text


def test_a_declined_fix_and_a_current_wiring_get_the_whole_dialogue(lin, tree, monkeypatch):
    monkeypatch.setattr(install, "user_wiring_current", lambda cfg, home: True, raising=False)
    _rows(monkeypatch, mode_a=("no",))
    monkeypatch.setattr(claude_env, "make", never)
    _code, text, _p = _dialogue(lin, ["n"], cfg_text=GOOD % (tree / "phi"))
    assert FIX_ONLY not in text and FULL in text, text


def test_a_wiring_check_that_fails_gets_the_whole_dialogue(lin, tree, monkeypatch):
    def boom(cfg, home):
        raise OSError("FAKE")
    monkeypatch.setattr(install, "user_wiring_current", boom, raising=False)
    _code, text, _p = _dialogue(lin, [], cfg_text=GOOD % (tree / "phi"))
    assert FIX_ONLY not in text and FULL in text, text


def test_the_wiring_is_current_once_install_merged_it(tree, home, monkeypatch):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    path = tree / "FAKE-cfg.toml"
    path.write_text(GOOD % (tree / "phi"))
    cfg = config.load("/", env=dict(os.environ, PHIWARD_CONFIG=str(path)))
    assert not cfg.problem, cfg.problem
    assert install.user_wiring_current(cfg, str(home)) is False  # no settings file
    settings = home / ".claude" / "settings.json"
    settings.parent.mkdir(exist_ok=True)
    settings.write_text(json.dumps(install.merge({}, install.wiring(cfg))))
    assert install.user_wiring_current(cfg, str(home)) is True
    path.write_text('[protected_paths]\nroots = ["%s", "%s"]\n[broker]\ncommands = ["@genomics"]\n'
                    % (tree / "phi", tree / "runs"))
    cfg = config.load("/", env=dict(os.environ, PHIWARD_CONFIG=str(path)))
    assert install.user_wiring_current(cfg, str(home)) is False  # a new root: out of date


def test_mode_a_no_and_no_fix_gets_the_whole_dialogue(lin, tree, monkeypatch):
    # setup would not wire, so the wiring stays out of date: a yes would do nothing
    _rows(monkeypatch, mode_a=("no",))
    monkeypatch.setattr(claude_env, "make", never)
    _code, text, _p = _dialogue(lin, ["n"], cfg_text=GOOD % (tree / "phi"))
    assert FIX_ONLY not in text and FULL in text, text


def test_an_env_that_was_there_with_no_new_path_line_is_no_fix(lin, tree, monkeypatch):
    monkeypatch.setattr(install, "user_wiring_current", lambda cfg, home: True)
    _rows(monkeypatch, mode_a=("no",))
    monkeypatch.setattr(claude_env, "make", lambda h, only_socat=False: claude_env.Result(
        True, "~/claude-env is there already (setup made it)."))
    _code, text, _p = _dialogue(lin, ["y", "n"], cfg_text=GOOD % (tree / "phi"))
    assert "Checked again" not in text and FIX_ONLY not in text and FULL in text, text


def test_a_settings_file_that_cannot_be_read_is_no_answer(tree, home, monkeypatch):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    path = tree / "FAKE-cfg.toml"
    path.write_text(GOOD % (tree / "phi"))
    cfg = config.load("/", env=dict(os.environ, PHIWARD_CONFIG=str(path)))
    settings = home / ".claude" / "settings.json"
    settings.parent.mkdir(exist_ok=True)
    settings.write_text("{FAKE-not-json")
    with pytest.raises(ValueError):
        install.user_wiring_current(cfg, str(home))


def test_the_check_agrees_with_a_real_install(tree, monkeypatch, capsys):
    from helpers import Tty
    from phiward import pathid
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    cfg = config.load("/")
    home = pathid.home()
    assert install.user_wiring_current(cfg, home) is False
    monkeypatch.setattr(sys, "stdin", Tty())
    monkeypatch.chdir(tree / "repo")
    assert install.main(["claude", "--user", "--write", "--yes"]) == 0
    assert install.user_wiring_current(cfg, home) is True
    assert install.main(["claude", "--user", "--write", "--yes"]) == 0
    assert "already has the phiward wiring" in capsys.readouterr().out
