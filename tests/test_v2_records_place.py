"""All of `~/.phiward` is denied to Claude Code's sandbox (`config.sandbox_denied`), so nothing in
a session can write, rename or replace phiward's own state (the launch records, wrap's backups,
the broker's status): not a session opened in the home folder, not `--add-dir ~`, not an
`allowWrite` that covers it (Claude Code's `denyWrite` holds inside writable folders). The spool,
the one folder the agent must write, lives outside it (`~/.phiward-spool`). The shell counts as
confined only when the sandbox denies `~/.phiward` and no `allowWrite` re-opens part of it. So
the hook trusts the records wherever the session was opened. `install` makes the folders up
front, so bubblewrap can protect them from the first session on. Made-up trees only."""

import io
import json
import os
import stat
import sys

import pytest

from phiward import claude_settings, config, install, mcp_config, pathid
from phiward.adapters import claude
from helpers import launcher_by_path, protect
from helpers import confinement

ACCOUNT_HOME = pathid.account_home  # the real lookup (conftest makes it HOME in each test)

WRAPPED = {"command": "phiward", "args": ["launch", "--", "npx", "-y", "some-server"]}
RUN = {"command": "id"}


@pytest.fixture()
def t(tree, monkeypatch, launchers):
    b = tree / "bin"
    b.mkdir()
    (b / "phiward").write_text("#!/bin/sh\n")
    (b / "phiward").chmod(0o755)
    launcher_by_path(monkeypatch, sys.modules[__name__], b / "phiward")
    monkeypatch.setenv("PATH", f"{b}:{os.environ.get('PATH', '')}")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tree / "repo"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    protect(tree, [], best_effort=False)
    (tree / "home" / ".claude.json").write_text(json.dumps({"mcpServers": {"a": WRAPPED}}))
    launchers.start(mcp_config.launch_hash(WRAPPED["args"][1:]))
    return tree


def _hook(tree, project):
    p = {"session_id": "s", "hook_event_name": "PreToolUse", "cwd": project,
         "permission_mode": "default", "tool_name": "mcp__a__run_command",
         "tool_input": RUN, "mcp_server": {"name": "a", "source": "user"}}
    return claude.main(io.StringIO(json.dumps(p)), io.StringIO(), io.StringIO())


def test_the_spool_lives_outside_phiwards_own_folder(tree, monkeypatch):
    monkeypatch.delenv("PHIWARD_SPOOL", raising=False)
    home = os.environ["HOME"]
    spool = config.spool_dir()
    assert spool == os.path.join(home, ".phiward-spool")
    assert not spool.startswith(os.path.join(home, ".phiward") + "/")


def test_the_sandbox_denies_all_of_phiwards_folder(tree):
    cfg = config.load(str(tree / "repo"))
    home = os.environ["HOME"]
    want = install.wiring(cfg)["sandbox"]["filesystem"]
    deny = [os.path.join(home, x[2:]) if x.startswith("~/") else x for x in want["denyWrite"]]
    assert os.path.join(home, ".phiward") in deny
    allow = [os.path.join(home, x[2:]) if x.startswith("~/") else x for x in want["allowWrite"]]
    assert all(not a.startswith(os.path.join(home, ".phiward") + "/") for a in allow), allow
    project = install.wiring(cfg, project=True)["sandbox"]["filesystem"]["denyWrite"]
    assert "~/.phiward" in project


def _account_home(monkeypatch, pw_dir):
    """The password database names `pw_dir` as the account's home folder (made up)."""
    import pwd
    import types
    monkeypatch.setattr(pathid, "account_home", ACCOUNT_HOME)
    real = pwd.getpwuid

    def fake(uid):
        e = real(uid)
        return types.SimpleNamespace(pw_name=e.pw_name, pw_uid=e.pw_uid, pw_gid=e.pw_gid,
                                     pw_dir=str(pw_dir), pw_shell=e.pw_shell)
    monkeypatch.setattr(pwd, "getpwuid", fake)


def test_the_account_homes_phiward_folder_is_denied_when_home_differs(tree, monkeypatch):
    # launch's start check reads `.phiward` under the account's home (the password database),
    # never under HOME: when the two differ, that folder is denied too
    acct = tree / "acct"
    acct.mkdir()
    _account_home(monkeypatch, acct)
    want = [os.path.join(os.path.realpath(acct), x) for x in (".phiward", "claude-env")]
    assert set(want) <= set(config.sandbox_denied())
    cfg = config.load(str(tree / "repo"))
    assert set(want) <= set(install.wiring(cfg)["sandbox"]["filesystem"]["denyWrite"])
    # the committed project file names no one writer's home folder: those are in the user file
    project = install.wiring(cfg, project=True)
    deny = project["sandbox"]["filesystem"]["denyWrite"]
    assert "~/.phiward" in deny and not any(str(acct) in x for x in deny), deny
    rules = project["permissions"]["deny"]
    assert not any(str(acct) in x or os.path.realpath(acct) in x for x in rules), rules


def test_the_project_file_names_no_account_home_inside_home(tree, monkeypatch):
    # an account home below HOME: its entries start with HOME, yet they are one writer's own
    acct = tree / "home" / "acct"
    acct.mkdir()
    _account_home(monkeypatch, acct)
    assert os.path.join(os.path.realpath(acct), ".phiward") in config.sandbox_denied()
    project = install.wiring(config.load(str(tree / "repo")), project=True)
    deny = project["sandbox"]["filesystem"]["denyWrite"]
    assert "~/.phiward" in deny and not any("acct" in x for x in deny), deny
    rules = project["permissions"]["deny"]
    assert not any("acct" in x for x in rules), rules
    # nor a profile this writer recorded: another writer has none
    (tree / "home" / ".phiward").mkdir(exist_ok=True)
    (tree / "home" / ".phiward" / "claude-config-dirs").write_text(
        f"{tree / 'home' / '.claude-work'}\n")
    assert install.wiring(config.load(str(tree / "repo")), project=True) == project
    # nor its CLAUDE_CONFIG_DIR, also when that is another spelling of ~/.claude
    (tree / "home" / ".claude").mkdir(exist_ok=True)
    os.symlink(tree / "home" / ".claude", tree / "home" / "cl")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tree / "home" / "cl"))
    assert install.wiring(config.load(str(tree / "repo")), project=True) == project
    # nor drops the standard entries inside a profile folder (~/.config/gh): only its logins
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tree / "home" / ".config"))
    assert install.wiring(config.load(str(tree / "repo")), project=True) == project
    # a project wired alone (no user wiring) still covers this writer's own profile: the
    # local file names it
    from phiward import claude_settings, hidden
    work = tree / "home" / ".claude-work"
    work.mkdir()
    for n in (".credentials.json", ".claude.json"):
        (work / n).write_text("FAKE-CRED-0001\n")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(work))
    cfg = config.load(str(tree / "repo"))
    (tree / "repo" / ".claude").mkdir(exist_ok=True)
    (tree / "repo" / ".claude" / "settings.json").write_text(
        json.dumps(install.wiring(cfg, project=True)))
    (tree / "repo" / ".claude" / "settings.local.json").write_text(
        json.dumps(install.local_wiring(cfg, str(tree / "repo"))))
    secret = [h for h in hidden.for_sandbox(hidden.paths(None, cfg, session=True), cfg)
              if os.path.lexists(h)]
    r = claude_settings.shell_reason(str(tree / "repo"), str(tree / "home"), cfg.all_roots, [],
                                     config.guard_files(), hidden=secret)
    assert r is None or "credential" not in r.text, r.text


@pytest.mark.parametrize("linked", [False, True])
def test_the_list_is_unchanged_when_home_is_the_account_home(tree, monkeypatch, linked):
    from phiward import hidden
    home = os.environ["HOME"]
    cfg = config.load(str(tree / "repo"))
    # what each list is with no account home of its own (conftest: the account home is HOME)
    before = (hidden.paths(dict(os.environ)), hidden.paths(dict(os.environ), session=True),
              install.wiring(cfg), install.wiring(cfg, project=True),
              config.runs_later_problem(os.path.join(home, ".ssh")))
    pw_dir = tree / "home-link" if linked else tree / "home"
    if linked:
        os.symlink(home, pw_dir)
    _account_home(monkeypatch, pw_dir)
    assert config.sandbox_denied() == [
        os.path.join(home, x) for x in (".phiward", "claude-env", ".local/share/claude",
                                        ".local/bin/claude")]
    # the account home is HOME (in any spelling): no list gains an entry, no refusal changes
    assert (hidden.paths(dict(os.environ)), hidden.paths(dict(os.environ), session=True),
            install.wiring(cfg), install.wiring(cfg, project=True),
            config.runs_later_problem(os.path.join(home, ".ssh"))) == before


def _job_home_account(tree, monkeypatch, acct=None):
    """A job that sets its own HOME (the tree's home): the account's home folder is another
    one (`tree/acct` by default), with made-up credentials."""
    acct = acct or tree / "acct"
    (acct / ".ssh").mkdir(parents=True)
    (acct / ".ssh" / "id_fake").write_text("FAKE-KEY-0001\n")
    (acct / ".netrc").write_text("machine fake login FAKE password FAKE\n")
    (acct / ".phiward").mkdir()
    _account_home(monkeypatch, acct)
    return acct


@pytest.mark.parametrize("where", ["beside-home", "below-home"])
def test_a_job_home_hides_the_account_homes_credentials(tree, monkeypatch, where):
    # the hidden list was built under HOME only: a session, launch or a gateway command with a
    # job's own HOME could read the account home's keys and passwords
    from phiward import hidden
    from phiward.core import DENY, FILE_READ, Action
    from phiward.guards import protected_paths
    acct = _job_home_account(tree, monkeypatch,
                             tree / "home" / "acct" if where == "below-home" else None)
    cfg = config.load(str(tree / "repo"))
    home = str(tree / "home")

    def deny_read(wiring):  # as Claude Code reads it: ~/ is HOME
        return [d.replace("~", home, 1) if d.startswith("~/") else d
                for d in wiring["sandbox"]["filesystem"]["denyRead"]]
    for rel in (".ssh", ".netrc"):
        p = str(acct / rel)
        assert p in hidden.paths(dict(os.environ)), rel  # launch and the gateway
        assert p in hidden.paths(dict(os.environ), session=True), rel  # the hook (Mode A)
        assert p in deny_read(install.wiring(cfg)), rel  # Claude Code's sandbox
    for f in (acct / ".ssh" / "id_fake", acct / ".netrc"):
        d = protected_paths.check(Action(FILE_READ, str(tree / "repo"), paths=[str(f)]), cfg)
        assert d.verdict == DENY, f
    # Mode A keeps the account's .claude.json readable (the accepted residual), as before
    session = hidden.paths(dict(os.environ), session=True)
    assert str(acct / ".claude.json") not in session
    assert str(acct / ".claude.json.backup") not in session
    # the committed project file stays the same for every writer: no account home in it; the
    # personal file of a project-only install denies them, also below HOME
    assert "acct" not in json.dumps(install.wiring(cfg, project=True))
    local = deny_read(install.local_wiring(cfg, str(tree / "repo")))
    for rel in (".ssh", ".netrc"):
        assert str(acct / rel) in local, rel


@pytest.mark.parametrize("text, mode, linked, refused", [
    ("", 0o444, False, False),  # what Claude Code's sandbox leaves at a missing deny path (Linux)
    ("x", 0o444, False, True), ("", 0o644, False, True), ("", 0o444, True, True)])
def test_the_sandboxes_empty_file_at_the_account_homes_phiward_folder_is_no_record(
        tree, monkeypatch, text, mode, linked, refused):
    # with a job's own HOME, `phiward run` in a session refused ("claude-config-dirs cannot be
    # read (NotADirectoryError)") while Claude Code's sandbox held that file there
    from phiward import hidden
    acct = _job_home_account(tree, monkeypatch)
    (acct / ".phiward").rmdir()
    file = acct / ("elsewhere" if linked else ".phiward")
    file.write_text(text)
    file.chmod(mode)
    if linked:
        (acct / ".phiward").symlink_to(file)
    env = dict(os.environ)
    if refused:
        with pytest.raises(hidden.RecordError):
            hidden.recorded(env)
        return
    assert hidden.recorded(env) == []
    hidden.record_config_dir(env)  # the hook's call: HOME's own record, nothing in the account's
    assert hidden.recorded(env) == [str(tree / "home" / ".claude")]
    assert (acct / ".phiward").read_text() == ""


@pytest.mark.parametrize("sub", [".ssh", ".config/autostart", "Library/LaunchAgents"])
def test_a_job_home_refuses_write_places_in_the_account_homes_startup_places(tree, monkeypatch,
                                                                             sub):
    # a gateway grant, a copy's destination, a sandbox write place: never where the account's
    # own tools load code later, whichever HOME the job set
    acct = _job_home_account(tree, monkeypatch)
    (acct / sub).mkdir(parents=True, exist_ok=True)
    assert config.runs_later_problem(str(acct / sub))
    cfg_path = os.environ["PHIWARD_CONFIG"]
    with open(cfg_path, "a") as fh:
        fh.write(f"[broker]\nwrite_to = [{json.dumps(str(acct / sub))}]\n")
    cfg = config.load(str(tree / "repo"))
    assert cfg.problem and "write_to" in cfg.problem, cfg.problem
    if sub == ".ssh":  # in the hidden list: install's denyWrite holds inside an allowWrite
        return
    # a session whose sandbox may write a startup place there is not confined
    protect(tree, [], best_effort=False)
    cfg = config.load(str(tree / "repo"))
    fs = install.wiring(cfg)["sandbox"]["filesystem"]
    fs["allowWrite"] = list(fs.get("allowWrite", [])) + [str(acct / sub)]
    _settings(tree, fs)
    ok, why = _confined(tree)
    assert not ok, why


def test_a_job_home_may_use_the_account_homes_default_spool(tree, monkeypatch):
    # the spool a broker started in the account's home folder uses: not refused as a dot-folder
    acct = _job_home_account(tree, monkeypatch)
    monkeypatch.setenv("PHIWARD_SPOOL", str(acct / ".phiward-spool"))
    assert config.spool_problem(config.load(str(tree / "repo"))) == ""


def test_a_sandbox_that_leaves_the_account_homes_phiward_folder_open_is_not_confined(
        tree, monkeypatch):
    protect(tree, [], best_effort=False)
    cfg = config.load(str(tree / "repo"))
    _account_home(monkeypatch, tree / "home")
    _settings(tree, install.wiring(cfg)["sandbox"]["filesystem"])  # as written for HOME alone
    assert _confined(tree)[0]
    acct = tree / "acct"
    acct.mkdir()
    _account_home(monkeypatch, acct)
    ok, why = _confined(tree)
    assert not ok and "denyWrite" in why, why


def test_the_refusal_names_the_allowwrite_entry_inside_the_account_home(tree, monkeypatch):
    # an older spool under the account home's `.phiward`: install never removes that entry,
    # so the refusal names the exact entry to remove
    protect(tree, [], best_effort=False)
    acct = tree / "acct"
    (acct / ".phiward" / "oldspool").mkdir(parents=True)
    _account_home(monkeypatch, acct)
    cfg = config.load(str(tree / "repo"))
    fs = install.wiring(cfg)["sandbox"]["filesystem"]
    fs["allowWrite"] = list(fs.get("allowWrite", [])) + [str(acct / ".phiward" / "oldspool")]
    _settings(tree, fs)
    ok, why = _confined(tree)
    assert not ok and str(acct / ".phiward" / "oldspool") in why, why


def _settings(tree, fs):
    s = tree / "home" / ".claude" / "settings.json"
    s.parent.mkdir(parents=True, exist_ok=True)
    s.write_text(json.dumps({"sandbox": {"enabled": True, "failIfUnavailable": True,
                                         "allowUnsandboxedCommands": False, "filesystem": fs}}))


def _confined(tree):
    cfg = config.load(str(tree / "repo"))
    return confinement(str(tree / "repo"), str(tree / "home"), cfg.all_roots,
                                       cfg.patterns, config.guard_files())


def test_a_sandbox_that_does_not_deny_phiwards_folder_is_not_confined(tree):
    protect(tree, [], best_effort=False)
    cfg = config.load(str(tree / "repo"))
    fs = install.wiring(cfg)["sandbox"]["filesystem"]
    fs = dict(fs, denyWrite=[x for x in fs["denyWrite"] if not x.rstrip("/").endswith(".phiward")])
    _settings(tree, fs)
    ok, why = _confined(tree)
    assert not ok and "denyWrite" in why, why


def test_an_allow_write_inside_phiwards_folder_is_not_confined(tree):
    protect(tree, [], best_effort=False)
    cfg = config.load(str(tree / "repo"))
    fs = install.wiring(cfg)["sandbox"]["filesystem"]
    _settings(tree, dict(fs, allowWrite=fs["allowWrite"] + ["~/.phiward/launched"]))
    ok, why = _confined(tree)
    assert not ok and "allowWrite" in why and ".phiward" in why, why


def test_a_session_in_the_home_folder_trusts_its_wrapped_server(t, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(t / "home"))
    assert _hook(t, str(t / "home")) == 0


def test_a_project_session_trusts_its_wrapped_server(t):
    assert _hook(t, str(t / "repo")) == 0


def test_install_makes_the_folders_private_up_front(tree):
    home = tree / "home2"
    home.mkdir()
    config.make_state_dirs(str(home))
    for d in (home / ".phiward" / "launched", home / ".phiward" / "backups"):
        assert d.is_dir() and stat.S_IMODE(os.stat(d).st_mode) == 0o700


@pytest.mark.parametrize("key", ["additionalDirectories", "allowWrite"])
def test_an_added_home_folder_changes_nothing(t, key):
    # `--add-dir ~` and `/add-dir ~` are the same to the sandbox as additionalDirectories: the
    # agent may write the home folder, but `~/.phiward` stays denied, so the records stay trusted
    s = t / "home" / ".claude" / "settings.json"
    s.parent.mkdir(parents=True, exist_ok=True)
    home = str(t / "home")
    s.write_text(json.dumps({"permissions": {"additionalDirectories": [home]}} if
                            key == "additionalDirectories" else
                            {"sandbox": {"filesystem": {"allowWrite": [home]}}}))
    assert _hook(t, str(t / "repo")) == 0


def test_a_home_session_does_not_take_the_user_settings_for_a_projects(t, monkeypatch):
    # the project is the home folder: ~/.claude/settings.json is the operator's own user
    # settings, where install pins the shell (env.CLAUDE_CODE_SHELL); it is not a project's
    s = t / "home" / ".claude" / "settings.json"
    s.parent.mkdir(parents=True, exist_ok=True)
    s.write_text(json.dumps({"env": {"CLAUDE_CODE_SHELL": "/bin/bash"}}))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(t / "home"))
    assert claude_settings.project_redirects(str(t / "home"), str(t / "home")) == []
    assert _hook(t, str(t / "home")) == 0
    # a settings.local.json there is still a project's file
    (s.parent / "settings.local.json").write_text(json.dumps({"env": {"CLAUDE_CODE_SHELL": "x"}}))
    assert claude_settings.project_redirects(str(t / "home"), str(t / "home"))
