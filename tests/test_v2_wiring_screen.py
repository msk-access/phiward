"""setup's Wiring step: a short screen of what the wiring changes, before the write, and a
question whose default is No. Enter writes nothing; `?` shows the full diff; a file changed
after the screen is not written; every change the merge makes is named by a line of the screen,
and a change no line names shows the full diff before the question. `install claude --write`
by hand keeps its full diff. Made-up trees only."""

import io
import json
import random
import sys
from pathlib import Path

import pytest

from phiward import config, install, setup_cmd


@pytest.fixture
def mac(tree, home, monkeypatch):
    """setup's Wiring and Broker steps as on macOS, in the operator's own terminal; the broker
    question is answered, the service never written."""
    from helpers import Tty
    from phiward import service
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "stdin", Tty())
    monkeypatch.chdir(tree / "repo")
    monkeypatch.setattr(service, "no_manager_text", lambda: "")
    monkeypatch.setattr(service, "main", lambda argv: 2)
    del setup_cmd._WRITES[:]
    return home


def _settings(home):
    return home / ".claude" / "settings.json"


def _finish(home, answers):
    out = io.StringIO()
    ask = setup_cmd.Ask(io.StringIO("".join(a + "\n" for a in answers)), out)
    path = str(home / "phiward.toml")
    setup_cmd._finish(ask, path, str(home), {"PHIWARD_CONFIG": path, "HOME": str(home)},
                      None, False, [], None)
    return out.getvalue()


def test_enter_writes_nothing(mac):
    text = _finish(mac, ["", "n"])  # Enter at the wiring question; no to the broker
    assert "Write these changes? (? shows the full diff) [y/N]" in text, text
    assert not _settings(mac).exists()
    assert "not wired" in text, text


def test_the_screen_comes_before_the_question_and_yes_writes(mac, tree):
    other = tree / "other"  # another Claude Code profile phiward recorded: the same yes
    other.mkdir(mode=0o700)
    (other / "settings.json").write_text(json.dumps({"env": {"CLAUDE_CODE_SHELL": "zsh"}}))
    (mac / ".phiward").mkdir(exist_ok=True)
    (mac / ".phiward" / "claude-config-dirs").write_text(f"{other}\n")
    text = _finish(mac, ["y", "n"])
    before = text.split("Write these changes?")[0]
    assert "~/.claude/settings.json" in before and str(other / "settings.json") in before
    # what the yes overwrites there is on the screen too
    assert f"{other / 'settings.json'}: env.CLAUDE_CODE_SHELL was 'zsh'" in " ".join(
        before.split()), before
    assert "hooks (PreToolUse" in before and "deny rules" in before, before
    assert "(now)" not in text  # no full diff: the screen sums it up
    for s in (_settings(mac), other / "settings.json"):
        assert json.loads(s.read_text())["sandbox"]["enabled"] is True


def test_question_mark_shows_the_full_diff_then_asks_again(mac):
    text = _finish(mac, ["?", "", "n"])
    assert "(now)" in text and "(new)" in text, text
    assert text.count("Write these changes?") == 2
    assert not _settings(mac).exists()


def test_a_file_changed_after_the_screen_is_not_written(mac, monkeypatch):
    s = _settings(mac)
    s.parent.mkdir()
    s.write_text("{}\n")
    real = install.preview
    calls = []

    def preview(p):
        got = real(p)
        if not calls:  # after the first screen is read: another program writes the file
            s.write_text('{"model": "FAKE-other"}\n')
        calls.append(1)
        return got
    monkeypatch.setattr(install, "preview", preview)
    text = _finish(mac, ["y", "", "n"])  # yes to the first screen; Enter to the second
    assert json.loads(s.read_text()) == {"model": "FAKE-other"}
    assert text.count("Write these changes?") == 2, text
    assert "changed" in text


@pytest.mark.parametrize("when", ["after-the-screen", "at-the-question"])
def test_write_stops_when_the_file_differs_from_the_preview(tree, home, monkeypatch, capsys,
                                                            when):
    from helpers import Tty
    monkeypatch.setattr(sys, "stdin", Tty())
    monkeypatch.chdir(tree / "repo")
    s = _settings(home)
    s.parent.mkdir()
    s.write_text("{}\n")
    bak = s.parent / (s.name + ".phiward.bak")  # an earlier backup: a stopped write keeps it
    bak.write_text('{"model": "FAKE-earlier"}\n')
    if when == "at-the-question":  # `install --write` by hand: another program writes the file
        def answer(_q=""):        # while the question waits; its edit is kept
            s.write_text('{"model": "FAKE-other"}\n')
            return "y"
        monkeypatch.setattr("builtins.input", answer)
        assert install.main(["claude", "--user", "--write"]) != 0
        assert json.loads(s.read_text()) == {"model": "FAKE-other"}
        assert json.loads(bak.read_text()) == {"model": "FAKE-earlier"}
        return
    p = install.prepare(["claude", "--user", "--write"])
    pv = install.preview(p)
    s.write_text('{"model": "FAKE-other"}\n')
    assert install._write_shown(pv.target, pv.want, pv.before_text) == install.CHANGED
    assert json.loads(s.read_text()) == {"model": "FAKE-other"}
    assert json.loads(bak.read_text()) == {"model": "FAKE-earlier"}


def test_the_hand_run_write_keeps_its_full_diff(tree, home, monkeypatch, capsys):
    from helpers import Tty
    monkeypatch.setattr(sys, "stdin", Tty())
    monkeypatch.chdir(tree / "repo")
    assert install.main(["claude", "--user", "--write", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "(now)" in out and "(new)" in out and '"PreToolUse"' in out


# --- the summary claims every change ----------------------------------------------------------

def _random_current(rng, want):
    """A settings file as a user may have it: other tools' hooks and rules, values of their own,
    and phiward's own entries from before."""
    cur = {}
    if rng.random() < 0.7:
        hooks = cur.setdefault("hooks", {})
        for ev in ("PreToolUse", "PostToolUse", "SessionStart", "UserPromptSubmit"):
            if rng.random() < 0.5:
                gs = [{"matcher": rng.choice(["Bash", "Read", "*"]),
                       "hooks": [{"type": "command", "command": f"FAKE-tool-{i}"}]}
                      for i in range(rng.randint(0, 3))]
                if rng.random() < 0.4 and want["hooks"].get(ev):
                    gs.append(json.loads(json.dumps(rng.choice(want["hooks"][ev]))))
                hooks[ev] = gs
    if rng.random() < 0.7:
        deny = [f"Read(/FAKE/{i}/**)" for i in range(rng.randint(0, 4))]
        if rng.random() < 0.5:
            deny += rng.sample(want["permissions"]["deny"],
                               k=min(len(want["permissions"]["deny"]), rng.randint(0, 3)))
        cur["permissions"] = {"deny": deny, "allow": ["Bash(ls)"]}
        if rng.random() < 0.3:
            cur["permissions"]["defaultMode"] = "plan"
        if rng.random() < 0.3:
            cur["permissions"]["denyInsteadOfPrompting"] = False
    if rng.random() < 0.7:
        sb = cur.setdefault("sandbox", {})
        for k in ("enabled", "failIfUnavailable", "allowUnsandboxedCommands"):
            if rng.random() < 0.5:
                sb[k] = rng.choice([True, False])
        if rng.random() < 0.5:
            sb["excludedCommands"] = rng.sample(["docker", "FAKE-x"], k=rng.randint(0, 2))
        if rng.random() < 0.5:
            sb["filesystem"] = {k: [f"/FAKE/{k}/{i}" for i in range(rng.randint(0, 3))]
                                for k in ("denyRead", "denyWrite", "allowWrite")
                                if rng.random() < 0.6}
        if rng.random() < 0.5:
            sb["network"] = {"allowedDomains": rng.sample(["a.FAKE", "b.FAKE", "c.FAKE"],
                                                          k=rng.randint(0, 3))}
            if rng.random() < 0.5:
                sb["network"]["strictAllowlist"] = False
    if rng.random() < 0.6:
        env = {"FAKE_VAR": "1"}
        for k in ("CLAUDE_CODE_SHELL", install.MENTIONS_OFF):
            if rng.random() < 0.5:
                env[k] = rng.choice(["zsh", "0", "1", "bash"])
        if rng.random() < 0.3:
            env["CLAUDE_CODE_SHELL_PREFIX"] = config.shell_prefix_path()
        cur["env"] = env
    if rng.random() < 0.3:
        cur["model"] = "FAKE-model"
    return cur


def _want(tree, network):
    """The wiring; `network`: None (no limit), or the allowed_domains list's text."""
    text = (tree / "home" / "phiward.toml").read_text()
    if network is not None:
        text += f'[network]\nlimit = true\nallowed_domains = [{network}]\n'
    (tree / "home" / "phiward.toml").write_text(text)
    cfg = config.load("/")
    assert not cfg.problem, cfg.problem
    return install.wiring(cfg, version=(2, 1, 400), block_reads=True)


@pytest.mark.parametrize("network", [None, "", '"a.FAKE"'])
def test_every_change_of_a_random_merge_is_claimed_by_a_line(tree, home, network):
    want = _want(tree, network)
    for seed in range(300):
        rng = random.Random(seed)
        cur = _random_current(rng, want)
        after = install.merge(cur, want)
        changes = install.changes(cur, after)
        assert all(install.claim(c) for c in changes), (seed, [c for c in changes
                                                              if not install.claim(c)])
        lines = install.summary(cur, after)
        assert lines is not None, seed
        assert lines or after == cur, seed


def test_a_change_no_line_claims_gives_no_summary():
    assert install.summary({}, {"FAKE-new-kind": {"x": 1}}) is None
    assert install.summary({"model": "a"}, {"model": "b"}) is None
    assert install.summary({}, {"sandbox": {"enabled": True}}) == ["~ sandbox: enabled on"]


def test_a_stubbed_new_kind_shows_the_full_diff_before_the_question(mac, monkeypatch):
    real = install.merge

    def merge(current, want):
        out = real(current, want)
        out["FAKE-new-kind"] = {"on": True}
        return out
    monkeypatch.setattr(install, "merge", merge)
    text = _finish(mac, ["", "n"])
    before = text.split("Write these changes?")[0]
    assert "(new)" in before and "FAKE-new-kind" in before, before
    assert not _settings(mac).exists()


def test_a_duplicate_key_shows_the_full_diff(tree, home, monkeypatch):
    from helpers import Tty
    monkeypatch.setattr(sys, "stdin", Tty())
    monkeypatch.chdir(tree / "repo")
    s = _settings(home)
    s.parent.mkdir()
    s.write_text('{"env": {"FAKE": "1"}, "env": {"FAKE": "2"}}\n')
    pv = install.preview(install.prepare(["claude", "--user", "--write"]))
    assert pv.lines is None


def test_an_overwrite_of_the_users_value_stays_on_the_screen(mac):
    s = _settings(mac)
    s.parent.mkdir()
    s.write_text(json.dumps({"env": {"CLAUDE_CODE_SHELL": "zsh"}}) + "\n")
    text = _finish(mac, ["", "n"])
    before = text.split("Write these changes?")[0]
    assert "env.CLAUDE_CODE_SHELL was 'zsh'" in before, before


# --- the review's findings ----------------------------------------------------------------------

@pytest.mark.parametrize("state", ["missing", "stale"])
def test_setup_mends_the_file_that_masks_shell_output(mac, state):
    from phiward import shellmask
    _finish(mac, ["y", "n"])
    launcher = Path(shellmask.launcher_path())
    launcher.unlink()
    if state == "stale":  # an upgrade moved phiward's Python
        launcher.write_text("#!/bin/sh\nexec /gone/python -I -m phiward shell-mask\n")
        launcher.chmod(0o755)
    assert "already has the phiward wiring" in _finish(mac, ["y", "n"])
    assert shellmask.launcher_works()


def test_an_already_wired_file_writes_no_settings_file_without_a_yes(mac):
    import os
    _finish(mac, ["y", "n"])
    launch = config.launch_settings_path()
    os.unlink(launch)
    text = _finish(mac, ["", "n"])  # Enter: nothing is written, also not the --settings file
    assert "already has the phiward wiring" in text, text
    assert not os.path.exists(launch), text


def test_an_empty_container_no_line_names_gives_no_summary():
    assert install.summary({}, {"FAKE-new-kind": []}) is None
    assert install.summary({}, {"FAKE-new-kind": {}}) is None
    assert install.summary({"FAKE-old": []}, {}) is None


def test_the_merge_removing_an_empty_excluded_commands_is_on_the_screen(tree, home):
    want = _want(tree, None)
    cur = install.merge({}, want)
    cur["sandbox"]["excludedCommands"] = []
    after = install.merge(cur, want)
    assert after != cur
    lines = install.summary(cur, after)
    assert lines is None or any("excludedCommands" in ln for ln in lines), lines


@pytest.mark.parametrize("own", [{"sandbox": {"allowUnsandboxedCommands": True}},
                                 {"sandbox": {"enabled": False}},
                                 {"env": {"CLAUDE_CODE_DISABLE_FILE_MENTIONS": "0"}}])
def test_a_users_own_value_replaced_gets_a_bang_line(mac, own):
    s = _settings(mac)
    s.parent.mkdir()
    s.write_text(json.dumps(own) + "\n")
    before = _finish(mac, ["", "n"]).split("Write these changes?")[0]
    key = list(list(own.values())[0])[0]
    assert any(ln.lstrip().startswith("!") and key in ln for ln in before.splitlines()), before


# --- a fresh settings file (the common case): the short screen, never the full diff -----------

@pytest.mark.parametrize("hosts", ["", '"a.FAKE"'])
def test_a_fresh_file_gets_the_short_screen(tree, home, hosts):
    # as on a cluster: the network limit on with no host listed (allowedDomains: [])
    text = (tree / "home" / "phiward.toml").read_text()
    (tree / "home" / "phiward.toml").write_text(
        text + f"[network]\nlimit = true\nallowed_domains = [{hosts}]\n")
    cfg = config.load("/")
    assert not cfg.problem, cfg.problem
    for version in (None, (2, 1, 400)):
        want = install.wiring(cfg, version=version)
        after = install.merge({}, want)
        lines = install.summary({}, after)
        assert lines is not None, [c for c in install.changes({}, after) if not install.claim(c)]
        if not hosts:
            assert any("no host" in ln for ln in lines), lines


def test_an_empty_list_the_wiring_adds_is_named():
    after = {"sandbox": {"filesystem": {"allowWrite": []}}, "permissions": {"deny": []}}
    assert install.summary({}, after) is not None
