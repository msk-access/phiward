"""Mode A (a Claude Code session wired by the hook) gets the same hidden list as
launch and the gateway: the hook refuses it to the file tools and in shell text, `install`
writes it into Claude Code's sandbox and permission rules, and `doctor` reports the layers."""

import json
import os
import sys

import pytest

from helpers import launcher_by_path

PHIWARD = "phiward"  # the launcher by its path, set by launcher_by_path

from phiward import claude_settings, config, doctor, hidden, install
from phiward.core import DENY, FILE_READ, FILE_SEARCH, FILE_WRITE, SHELL, Action
from phiward.guards import protected_paths


def file_action(t, kind, path):
    cwd = str(t / "repo")
    return protected_paths.check(Action(kind, cwd, paths=[path]), config.load(cwd))


def shell(t, command, confined=False):
    cwd = str(t / "repo")
    return protected_paths.check(Action(SHELL, cwd, command=command, confined=confined),
                                 config.load(cwd))


@pytest.fixture()
def creds(tree):
    home = tree / "home"
    (home / ".ssh").mkdir()
    (home / ".ssh" / "id_fake").write_text("FAKE-KEY\n")
    (home / ".aws").mkdir()
    (home / ".aws" / "credentials").write_text("FAKE\n")
    (home / ".zsh_history").write_text("FAKE\n")
    return home


@pytest.mark.parametrize("rel", [".ssh/id_fake", ".aws/credentials", ".zsh_history",
                                 ".ssh/config"])
def test_the_file_tools_cannot_read_the_hidden_list(tree, creds, rel):
    assert file_action(tree, FILE_READ, str(creds / rel)).verdict == DENY
    assert file_action(tree, FILE_WRITE, str(creds / rel)).verdict == DENY


def test_a_search_of_the_ssh_folder_is_refused(tree, creds):
    assert file_action(tree, FILE_SEARCH, str(creds / ".ssh")).verdict == DENY


def test_a_kerberos_cache_by_name_is_refused(tree):
    p = f"/tmp/krb5cc_{os.getuid()}_newname"
    assert file_action(tree, FILE_READ, p).verdict == DENY


def test_a_link_in_the_project_to_a_key_is_refused(tree, creds):
    os.symlink(creds / ".ssh" / "id_fake", tree / "repo" / "k")
    assert file_action(tree, FILE_READ, str(tree / "repo" / "k")).verdict == DENY


@pytest.mark.parametrize("confined", [False, True])
def test_shell_text_naming_a_credential_is_refused(tree, creds, confined):
    assert shell(tree, "cat ~/.ssh/config", confined).verdict == DENY
    assert shell(tree, f"head {creds}/.aws/credentials", confined).verdict == DENY


def test_ordinary_project_work_is_untouched(tree, creds):
    assert file_action(tree, FILE_READ, str(tree / "repo" / "README.md")).verdict != DENY
    assert shell(tree, "wc -l README.md", True).verdict != DENY


def test_install_writes_the_hidden_list_into_sandbox_and_rules(tree, creds):
    cfg = config.load(str(tree / "repo"))
    w = install.wiring(cfg)
    # paths under the home folder are written ~/...: a settings file holds no user name
    assert "~/.ssh" in w["sandbox"]["filesystem"]["denyRead"]
    assert "Read(~/.ssh/**)" in w["permissions"]["deny"]
    assert "Edit(~/.ssh/**)" in w["permissions"]["deny"]
    assert f"Read(/{tree}/phi/**)" in w["permissions"]["deny"]
    # later caches by name: on Linux only the operator's uid, never krb5cc* (every user's ticket
    # on a shared login node: too many paths for bubblewrap; tests/test_krb5_own_uid.py)
    ticket = "/tmp/krb5cc*" if sys.platform == "darwin" else f"/tmp/krb5cc_{os.getuid()}_*"
    assert ticket in w["sandbox"]["filesystem"]["denyRead"]
    merged = install.merge({"permissions": {"deny": ["Bash(rm *)"]}}, w)
    assert "Bash(rm *)" in merged["permissions"]["deny"]
    assert "Read(~/.ssh)" in merged["permissions"]["deny"]
    assert install.merge(merged, w) == merged  # merging again changes nothing


def test_doctor_reports_the_mode_and_missing_layers(tree, creds, monkeypatch):
    monkeypatch.delenv("PHIWARD_LAUNCH_DEPTH", raising=False)
    # an installed phiward on PATH: "wrapped" means the command is that program
    bin_ = tree / "bin"
    bin_.mkdir()
    (bin_ / "phiward").write_text("#!/bin/sh\n")
    (bin_ / "phiward").chmod(0o755)
    launcher_by_path(monkeypatch, sys.modules[__name__], bin_ / "phiward")
    monkeypatch.setenv("PATH", f"{bin_}:{os.environ.get('PATH', '')}")
    cfg = config.load(str(tree / "repo"))
    (tree / "repo" / ".mcp.json").write_text(json.dumps({"mcpServers": {
        "plain": {"command": "npx", "args": ["some-server"]},
        "wrapped": {"command": PHIWARD,
                    "args": ["launch", "--entry", "00000000000000f1", "--", "npx", "x"]},
        "remote": {"type": "http", "url": "https://example.org/mcp"}}}))
    lines = doctor.mode_report(str(tree / "repo"), str(creds), cfg)
    text = "\n".join(lines)
    assert "mode: none" in text and "WARNING" in text  # not wired here
    assert "launch --`): plain." in text and text.rstrip().endswith("`phiward mcp wrap plain`"), \
        text  # only the unwrapped one is named


def test_doctor_under_launch_says_mode_b(tree, creds, monkeypatch):
    monkeypatch.setenv("PHIWARD_LAUNCH_DEPTH", "1")
    cfg = config.load(str(tree / "repo"))
    assert "mode: B" in doctor.mode_report(str(tree / "repo"), str(creds), cfg)[0]


def test_the_one_list_is_shared():
    from phiward import run, wholetool
    assert wholetool._credentials is hidden.credentials
    assert set(hidden.paths()) <= set(run.gateway_hidden(config.Config()))


# --- fixes to the hidden list ---------------------------------------------------------------------

def test_mode_a_keeps_claude_codes_own_folder_usable(tree, creds):
    claude = creds / ".claude"
    # its own project's memory; that of another project is refused (test_stored_conversations)
    own = os.path.relpath(hidden.own_folder(str(tree / "repo"), str(claude)), claude)
    (claude / own / "memory").mkdir(parents=True)
    for rel in (f"{own}/memory/MEMORY.md", "skills/s/SKILL.md", "plans/p.md"):
        assert file_action(tree, FILE_READ, str(claude / rel)).verdict != DENY, rel
    assert file_action(tree, FILE_READ, str(claude / ".credentials.json")).verdict == DENY
    assert file_action(tree, FILE_READ, str(creds / ".claude.json")).verdict == DENY


def test_a_project_settings_file_holds_no_user_name(tree, creds):
    w = install.wiring(config.load(str(tree / "repo")), project=True)
    text = json.dumps({"p": w["permissions"], "s": w["sandbox"]["filesystem"]["denyRead"]})
    hidden_part = [r for r in w["permissions"]["deny"] if str(tree / "phi") not in r]
    assert all(str(creds) not in r for r in hidden_part), hidden_part
    assert "/tmp/krb5cc" not in text


def test_monitor_commands_are_checked_as_shell():
    from phiward.adapters import claude
    from phiward.core import SHELL as S
    action, _ = claude.to_action({"tool_name": "Monitor", "tool_input": {"command": "cat ~/.ssh/x"},
                                  "cwd": "/"})
    assert action.kind == S
    assert install.MATCHERS == ["*"]  # every tool, Monitor too (round 14)


def test_doctor_reads_only_this_projects_mcp_servers(tree, creds, monkeypatch):
    monkeypatch.delenv("PHIWARD_LAUNCH_DEPTH", raising=False)
    (creds / ".claude.json").write_text(json.dumps({"projects": {
        "/somewhere/else": {"mcpServers": {"other": {"command": "npx", "args": ["x"]}}}}}))
    lines = doctor.mode_report(str(tree / "repo"), str(creds), config.load(str(tree / "repo")))
    assert "other" not in "\n".join(lines)


def test_a_non_file_ticket_cache_is_reported(monkeypatch):
    monkeypatch.setenv("KRB5CCNAME", "KEYRING:persistent:1000")
    assert hidden.non_file_tickets() == "KEYRING"
    monkeypatch.setenv("KRB5CCNAME", "FILE:/tmp/krb5cc_1000")
    assert hidden.non_file_tickets() == ""


@pytest.mark.parametrize("session", ["own", "config-dir", "default"])
def test_the_config_dirs_own_account_file_is_hidden(tree, creds, monkeypatch, session):
    conf = tree / "cfgdir"
    conf.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(conf))
    if session == "own":
        assert file_action(tree, FILE_READ, str(conf / ".claude.json")).verdict == DENY
        return
    # another profile phiward recorded: its sign-in token file is hidden from every session
    # (Mode A), whichever profile the session is in; its .claude.json is not (docs)
    other = tree / "other"
    other.mkdir()
    (creds / ".phiward").mkdir(exist_ok=True)
    job = tree / "jobhome" / ".claude"  # another HOME's default folder: .claude.json beside it
    job.mkdir(parents=True)
    # a line written by hand that is a link to a third home's default folder: the .claude.json
    # beside the folder it leads to is that home's
    third = tree / "thirdhome" / ".claude"
    third.mkdir(parents=True)
    os.symlink(third, tree / "profile-link")
    (creds / ".phiward" / "claude-config-dirs").write_text(
        f"{other}\n{job}\n{tree / 'profile-link'}\n")
    if session == "default":
        monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    assert file_action(tree, FILE_READ, str(other / ".credentials.json")).verdict == DENY
    # so is what it keeps of its conversations; the rest of its folder stays readable
    assert file_action(tree, FILE_READ, str(other / "projects" / "p.md")).verdict == DENY
    assert file_action(tree, FILE_READ, str(other / "plans" / "p.md")).verdict != DENY
    # nor rewrite that profile's wiring (install writes the same wiring into each profile), nor
    # its code places (skills, hooks, plugins), which that profile's sessions run later
    assert file_action(tree, FILE_WRITE, str(other / "settings.json")).verdict == DENY
    # its .claude.json names MCP servers that profile's sessions start
    assert file_action(tree, FILE_WRITE, str(other / ".claude.json")).verdict == DENY
    assert file_action(tree, FILE_WRITE, str(job.parent / ".claude.json")).verdict == DENY
    assert file_action(tree, FILE_WRITE, str(third.parent / ".claude.json")).verdict == DENY
    for rel in ("skills/x/SKILL.md", "hooks/h.sh", "plugins/p/hooks/hooks.json"):
        assert file_action(tree, FILE_WRITE, str(other / rel)).verdict != "allow", rel


@pytest.mark.parametrize("where", ["in-project", "outside", "other-local-file"])
def test_the_shell_needs_another_profiles_wiring_denied_where_the_sandbox_writes(
        tree, monkeypatch, where):
    # install denies every profile's settings to the sandbox; the hook counts the shell as
    # confined only when that entry is there for a profile the sandbox could write (one in the
    # project, or in an allowWrite of any settings.local.json Claude Code may read), not for
    # one it cannot (no step for a folder outside every write place)
    from helpers import git_repo, protect
    from phiward import adapters
    from phiward.core import ALLOW, SHELL, Action, Decision
    protect(tree, [], best_effort=False)
    project = tree / "repo"
    other = tree / "repo" / "cfg-other" if where == "in-project" else tree / "other"
    other.mkdir()
    if where == "other-local-file":
        # a folder of a work tree: Claude Code reads the root's settings.local.json, and may
        # read the folder's own, which lets the sandbox write the other profile
        git_repo(tree / "repo")
        project = tree / "repo" / "sub"
        (project / ".claude").mkdir(parents=True)
        (project / ".claude" / "settings.local.json").write_text(json.dumps(
            {"sandbox": {"filesystem": {"allowWrite": [str(other)]}}}))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
    (tree / "home" / ".phiward").mkdir(exist_ok=True)
    (tree / "home" / ".phiward" / "claude-config-dirs").write_text(f"{other}\n")
    cfg = config.load(str(tree / "repo"))
    want = install.wiring(cfg)
    deny = want["sandbox"]["filesystem"]["denyWrite"]
    gone = str(other / "settings.json")
    seen = {}

    def dispatch(action, cfg, guards):
        seen["action"] = action
        return Decision(ALLOW)
    monkeypatch.setattr(adapters, "dispatch", dispatch)

    def confined(denied):
        want["sandbox"]["filesystem"]["denyWrite"] = denied
        s = tree / "home" / ".claude" / "settings.json"
        s.parent.mkdir(parents=True, exist_ok=True)
        s.write_text(json.dumps(want))
        adapters.decide(Action(SHELL, str(project), command="ls", tool="Bash"),
                        claude_sandbox=True, claude_code=True)
        return seen["action"].confined, seen["action"].unconfined_why
    assert gone in deny
    ok, why = confined(deny)
    assert ok, why  # what install writes counts as confined
    ok, why = confined([d for d in deny if d != gone])  # an install from before the change
    if where != "outside":
        assert not ok and "denyWrite" in why, why
    else:
        assert ok, why


@pytest.mark.parametrize("where", ["outside-home", "in-home", "home", "home/", "home-link", "/"])
def test_launch_and_the_gateway_hide_the_config_dir_wherever_it_is(tree, where):
    home = tree / "home"
    (tree / "home-link").symlink_to(home)
    conf = {"outside-home": str(tree / "cfgdir"), "in-home": str(home / "myconf"),
            "home": str(home), "home/": str(home) + "/", "home-link": str(tree / "home-link"),
            "/": "/"}[where]
    env = {"HOME": str(home), "CLAUDE_CONFIG_DIR": conf}
    listed = hidden.paths(env)
    if where in ("outside-home", "in-home"):
        assert conf in listed
    else:  # the home folder or above it, in any spelling: its login files, not the folder
        assert not {str(home), conf, conf.rstrip("/") or "/"} & set(listed)
        assert os.path.join(conf, ".credentials.json") in listed
    # Mode A keeps the folder usable: its login files only
    session = hidden.paths(env, session=True)
    assert os.path.join(conf, ".credentials.json") in session and conf not in session


@pytest.mark.timeout(60)
@pytest.mark.parametrize("case", ["mode-a", "launched", "unwritable", "bad-line", "stale",
                                  "control-char", "control-char-link", "fifo", "too-large",
                                  "dangling-link", "dangling-dir-link", "dangling-home",
                                  "link-back", "dotdot-line", "dir-link", "dir-space-home",
                                  "own-home", "own-home-link", "default-bad-record",
                                  "account-unwritable"])
def test_the_hook_records_claude_codes_config_folder(tree, monkeypatch, case):
    # a broker started from an older login service does not know the folder: phiward keeps a
    # record of it, which the hook writes before each tool call (not under launch)
    from phiward.adapters import claude
    import io
    home, conf = tree / "home", tree / "cfgdir"
    conf.mkdir()
    rec = home / ".phiward" / "claude-config-dirs"
    rec.parent.mkdir(exist_ok=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(conf))
    if case == "launched":
        monkeypatch.setenv("PHIWARD_LAUNCH_DEPTH", "1")
    if case == "unwritable":
        rec.mkdir()
    if case == "bad-line":
        rec.write_text("rel/cc\n")
    if case == "stale":  # a folder that seems gone (unmounted, another node's) is kept
        rec.write_text(f"{tree / 'gone'}\n")
    if case == "control-char":
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", f"{conf}\n/x")
    if case == "control-char-link":  # the folder's own name, once links are resolved
        (tree / "cc\n").mkdir()
        (tree / "cc\n" / "x").mkdir()
        os.symlink(tree / "cc\n" / "x", tree / "link")
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tree / "link"))
    if case == "fifo":  # a read must not wait for a writer
        os.mkfifo(rec)
    if case == "too-large":  # the record would pass its 1 MiB limit
        rec.write_text(f"{tree / 'gone'}\n")
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(conf) + ("/" + "a" * 200) * 5300)
    if case == "dangling-link":  # its target is gone (an unmounted volume): not "no record"
        os.symlink(tree / "gone.rec", rec)
    if case == "dangling-dir-link":
        rec.parent.rmdir()
        os.symlink(tree / "gone.d", rec.parent)
    if case == "dangling-home":  # the home folder itself leads nowhere
        home = tree / "home-link"
        os.symlink(tree / "gone.home", home)
        monkeypatch.setenv("HOME", str(home))
        rec = home / ".phiward" / "claude-config-dirs"
    if case == "dotdot-line":  # after a link, `..` names another folder than its spelling
        rec.write_text(f"{tree / 'lnk'}/../cc\n")
    if case == "dir-link":  # `mv` onto a link to a folder puts the file inside the folder
        (tree / "rec.d").mkdir()
        os.symlink(tree / "rec.d", rec)
    if case == "dir-space-home":  # the step's `mv` must keep a path with a space in one word
        home = tree / "FAKE home"
        (home / ".phiward").mkdir(parents=True)
        monkeypatch.setenv("HOME", str(home))
        rec = home / ".phiward" / "claude-config-dirs"
        rec.mkdir()
    if case in ("own-home", "own-home-link", "account-unwritable"):
        # a job that sets its own HOME (no CLAUDE_CONFIG_DIR): Claude Code's folder is
        # $HOME/.claude there; a broker or session in the account's home folder must hide it too
        from phiward import pathid
        monkeypatch.setattr(pathid, "account_home", lambda: str(home))
        monkeypatch.delenv("CLAUDE_CONFIG_DIR")
        job = tree / "jobhome"
        if case == "own-home-link":  # $HOME/.claude is a link to a folder elsewhere
            (tree / "profiles" / "cfg").mkdir(parents=True)
            job.mkdir()
            os.symlink(tree / "profiles" / "cfg", job / ".claude")
        else:
            (job / ".claude").mkdir(parents=True)
        (job / ".claude" / ".credentials.json").write_text("FAKE-CRED-0001\n")
        monkeypatch.setenv("HOME", str(job))
        if case == "account-unwritable":  # the account's record can be read, not written
            (rec.parent / "claude-config-dirs.lock").mkdir()
    if case == "default-bad-record":  # the default profile reads the record too (fail closed)
        monkeypatch.delenv("CLAUDE_CONFIG_DIR")
        rec.write_text("rel/cc\n")
    if case == "link-back":  # the link comes back (a volume mounts) while the gateway reads
        rec.parent.rmdir()
        os.symlink(tree / "gone.d", rec.parent)
        lexists = os.path.lexists
        def mount(path):
            there = lexists(path)
            if str(path) == str(rec.parent) and not (tree / "gone.d").exists():
                (tree / "gone.d").mkdir()
                (tree / "gone.d" / "claude-config-dirs").write_text(f"{tree / 'gone'}\n")
            return there
        monkeypatch.setattr(os.path, "lexists", mount)
        assert str(tree / "gone") in hidden.paths({"HOME": str(home)})
        return
    before = rec.read_text() if rec.is_file() else None
    p = {"session_id": "s", "hook_event_name": "PreToolUse", "cwd": str(tree / "repo"),
         "permission_mode": "default", "tool_name": "Read",
         "tool_input": {"file_path": str(tree / "repo" / "README.md")}}
    err = io.StringIO()
    code = claude.main(io.StringIO(json.dumps(p)), io.StringIO(), err)
    if case in ("unwritable", "bad-line", "control-char", "control-char-link", "fifo",
                "too-large", "dangling-link", "dangling-dir-link", "dangling-home",
                "dotdot-line", "dir-link", "dir-space-home", "default-bad-record",
                "account-unwritable"):
        assert code == 2 and "claude-config-dirs" in err.getvalue(), err.getvalue()
        if case == "account-unwritable":
            assert "set HOME to" in err.getvalue() and "phiward launch" in err.getvalue()
            # install's refusal names the record and its own step, not one for a Claude Code
            # session (neither another HOME nor launch makes install write that record)
            import contextlib
            from helpers import Tty
            monkeypatch.setattr(sys, "stdin", Tty())
            monkeypatch.chdir(tree / "repo")
            monkeypatch.setenv("PHIWARD_DEV", "1")
            said = io.StringIO()
            with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
                assert install.main(["claude", "--user", "--write", "--yes"]) != 0
            text = said.getvalue()
            assert "claude-config-dirs" in text and "phiward doctor" in text, text
            assert "phiward launch" not in text and "set HOME" not in text, text
            # with CLAUDE_CONFIG_DIR set, neither would help: not offered
            monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(conf))
            with pytest.raises(hidden.RecordError) as exc:
                hidden.record_config_dir(dict(os.environ))
            assert "phiward launch" not in str(exc.value), exc.value
        # the step keeps the folders still in use, and the record is never missing on the
        # way: a gateway command in that window would not hide them
        assert "remove it" not in err.getvalue() and "aside" not in err.getvalue()
        text = err.getvalue()
        if case in ("dangling-dir-link", "dangling-home"):  # no place for a new file there
            assert "target of" in text and "next to" not in text, text
        elif case not in ("control-char", "control-char-link", "too-large",
                          "account-unwritable"):  # a read error
            # nothing adds a folder between the new file and the `mv` (it would be dropped)
            assert "close every Claude Code session" in text and "`mv`" in text, text
        # `mv` onto a folder puts the file inside it
        folders = ("unwritable", "dir-link", "dir-space-home")
        assert ("is a folder" in text) == (case in folders), text
        if "is a folder" in text:
            # while it is renamed the record is missing: no gateway command may run then
            assert "stop the phiward broker on every machine" in text, text
            assert "start the broker again" in text.lower(), text
            import re
            import shlex
            mv = re.search(r"\(`(mv [^`]*)`\)", text)
            words = shlex.split(mv.group(1)) if mv else []
            assert len(words) == 3 and words[2] == words[1] + ".old", text
            assert os.path.samefile(words[1], rec), text
        # a refused write leaves the record as it was
        assert (rec.read_text() if rec.is_file() else None) == before
        assert os.path.islink(rec) == (case in ("dangling-link", "dir-link"))
        if case.startswith("dangling"):  # the gateway refuses too
            with pytest.raises(hidden.RecordError):
                hidden.paths({"HOME": str(home)})
        return
    assert code == 0, err.getvalue()
    if case in ("own-home", "own-home-link"):
        own = str(tree / ("profiles/cfg" if case == "own-home-link" else "jobhome/.claude"))
        for h in (home, tree / "jobhome"):  # the account's record and the job's
            assert own in hidden.paths({"HOME": str(h)}), h
            # Claude Code keeps that profile's .claude.json beside $HOME/.claude, link or not:
            # no session in either home may rewrite the MCP servers it starts
            beside = str(tree / "jobhome" / ".claude.json")
            assert beside in claude_settings.profile_settings(str(h), {"HOME": str(h)}), h
        # a Mode A session in the account's home folder: the job's token file, not its folder
        session = hidden.paths({"HOME": str(home)}, session=True)
        assert os.path.join(own, ".credentials.json") in session and own not in session
        # and a session in the job's HOME: the account's own default profile's token file
        session = hidden.paths({"HOME": str(tree / "jobhome")}, session=True)
        assert str(home / ".claude" / ".credentials.json") in session
        return
    listed = hidden.paths({"HOME": str(home)})
    assert (str(conf) in listed) == (case != "launched")
    assert (str(tree / "gone") in listed) == (case == "stale")


def test_a_project_file_names_no_home_path_at_all(tree, creds, monkeypatch):
    monkeypatch.setenv("HOME", str(creds))
    w = install.wiring(config.load(str(tree / "repo")), project=True)
    text = json.dumps(w)
    assert str(creds) not in text, [x for x in json.dumps(w).split('"') if str(creds) in x][:5]
    cmd = w["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    assert cmd.endswith(" phiward hook claude'") and "not installed" in cmd


def test_an_unset_ticket_name_uses_the_configured_default(tree, monkeypatch):
    conf = tree / "krb5.conf"
    conf.write_text("[libdefaults]\n default_ccache_name = KEYRING:persistent:%{uid}\n")
    monkeypatch.delenv("KRB5CCNAME", raising=False)
    monkeypatch.setenv("KRB5_CONFIG", str(conf))
    assert hidden.non_file_tickets() == "KEYRING"


def test_a_project_install_puts_this_machines_entries_in_the_local_file(tree, creds, monkeypatch):
    import subprocess
    import sys
    from pathlib import Path
    monkeypatch.setenv("KRB5CCNAME", "FILE:/tmp/krb5cc_test_phiward")
    from conftest import default_place_env
    src = str(Path(__file__).resolve().parents[1] / "src")
    r = subprocess.run([sys.executable, "-m", "phiward", "install", "claude", "--project",
                        "--write", "--yes"], cwd=str(tree / "repo"), capture_output=True,
                       text=True, env=dict(default_place_env(tree), PYTHONPATH=src))
    assert r.returncode == 0, r.stdout + r.stderr
    shared = json.loads((tree / "repo" / ".claude" / "settings.json").read_text())
    local = json.loads((tree / "repo" / ".claude" / "settings.local.json").read_text())
    assert "/tmp/krb5cc_test_phiward" not in json.dumps(shared)
    assert "/tmp/krb5cc_test_phiward" in local["sandbox"]["filesystem"]["denyRead"]
    assert "Read(//tmp/krb5cc_test_phiward)" in local["permissions"]["deny"]


def test_the_committed_file_holds_no_personal_root_and_the_local_file_does(tree, creds):
    cfg = config.load(str(tree / "repo"))
    shared = json.dumps(install.wiring(cfg, project=True, project_dir=str(tree / "repo")))
    local = install.local_wiring(cfg, str(tree / "repo"))
    assert str(tree / "phi") not in shared and "phiward.toml" not in shared
    assert str(tree / "phi") in json.dumps(local["sandbox"]["filesystem"]["denyRead"])
    assert any("phiward.toml" in x for x in local["sandbox"]["filesystem"]["denyWrite"])


def test_a_repo_root_inside_the_project_is_committed_as_relative(tree, creds):
    (tree / "repo" / "data").mkdir()
    (tree / "repo" / ".phiward.toml").write_text('[protected_paths]\nroots = ["%s"]\n'
                                                 % (tree / "repo" / "data"))
    cfg = config.load(str(tree / "repo"))
    w = install.wiring(cfg, project=True, project_dir=str(tree / "repo"))
    assert "./data" in w["sandbox"]["filesystem"]["denyRead"]
    assert "Read(./data/**)" in w["permissions"]["deny"]


def test_a_missing_phiward_gives_a_clear_refusal():
    import subprocess
    r = subprocess.run(["/bin/sh", "-c", install.PROJECT_HOOK.split("sh -c ", 1)[1].strip("'")],
                       capture_output=True, text=True, env={"PATH": "/nonexistent"})
    assert r.returncode == 2 and "phiward is not installed" in r.stderr
