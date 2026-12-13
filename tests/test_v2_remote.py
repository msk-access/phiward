"""`phiward run --remote HOST -- CMD`: the broker runs CMD on an HPC host with the
operator's ssh setup; only listed hosts and programs; output masked, remote roots included.
A fake ssh prints lines: no test connects anywhere."""

import io
import os
import sys
import stat
from pathlib import Path

import pytest

from phiward import copying, run
from helpers import needs_confine


def user_cfg(extra):
    p = Path(os.environ["PHIWARD_CONFIG"])
    p.write_text(p.read_text() + extra)


def remote_cfg(shared=False):
    # the tests that use a fake ssh without a shared connection take the older way
    user_cfg('[remote]\nhosts = ["hpc-test"]\ncommands = ["squeue", "wc"]\nroots = ["/data/protected"]\n'
             f'use_shared_connection = {"true" if shared else "false"}\n')


def test_parse_remote():
    a = run.parse(["--remote", "hpc-test", "--", "squeue", "-u", "me"])
    assert a.remote == "hpc-test" and a.cmd == ["squeue", "-u", "me"]
    assert run.parse(["--remote", "a", "--remote", "b", "--", "x"]) is None


@pytest.mark.parametrize("argv,why", [
    (["--remote", "other", "--", "squeue"], "[remote] hosts"),
    (["--remote", "hpc-test", "--", "rm", "-rf", "/data"], "[remote] commands"),
    (["--remote", "hpc-test", "--", "/usr/bin/squeue"], "[remote] commands"),
    (["--remote", "hpc-test", "--net", "--", "squeue"], "no --write-to or --net"),
])
def test_refusals(tree, argv, why):
    remote_cfg()
    out = io.StringIO()
    assert run.execute(argv, str(tree / "repo"), dict(os.environ), out) == 2
    assert why in out.getvalue(), out.getvalue()


@pytest.mark.parametrize("roots", ["", 'roots = ["other:/data/protected"]\n'])
def test_a_remote_run_without_remote_roots_is_refused(tree, monkeypatch, roots):
    # a root tied to another alias masks there, not here: the run is refused as with none
    user_cfg('[remote]\nhosts = ["hpc-test", "other"]\ncommands = ["squeue"]\n' + roots)
    started = []
    monkeypatch.setattr(run, "run_confined", lambda *a, **k: started.append(a) or 0)
    out = io.StringIO()
    assert run.execute(["--remote", "hpc-test", "--", "squeue"], str(tree / "repo"),
                       dict(os.environ), out) == 2
    assert "[remote] roots" in out.getvalue(), out.getvalue()
    assert not started


def test_a_remote_run_with_a_root_that_masks_nothing_is_refused(tree, monkeypatch):
    user_cfg('[remote]\nhosts = ["hpc-test"]\ncommands = ["squeue"]\nroots = ["/"]\n')
    started = []
    monkeypatch.setattr(run, "run_confined", lambda *a, **k: started.append(a) or 0)
    out = io.StringIO()
    assert run.execute(["--remote", "hpc-test", "--", "squeue"], str(tree / "repo"),
                       dict(os.environ), out) == 3
    assert "config cannot be used" in out.getvalue(), out.getvalue()
    assert not started


def test_doctor_warns_about_remote_hosts_without_remote_roots(tree, capsys, monkeypatch):
    from phiward import doctor
    user_cfg('[remote]\nhosts = ["hpc-test"]\ncommands = ["squeue"]\n')
    monkeypatch.chdir(tree / "repo")
    doctor.main([])
    out = capsys.readouterr().out
    assert "WARNING: [remote] hosts is set but [remote] roots is empty" in out, out
    user_cfg('roots = ["/data/protected"]\n')
    doctor.main([])
    assert "[remote] roots is empty" not in capsys.readouterr().out


def test_a_repo_config_cannot_grant_remote_hosts(tree):
    (tree / "repo" / ".phiward.toml").write_text('[remote]\nhosts = ["evil"]\ncommands = ["sh"]\n')
    out = io.StringIO()
    assert run.execute(["--remote", "evil", "--", "sh"], str(tree / "repo"), dict(os.environ), out) == 2


def test_every_word_is_quoted_for_the_remote_shell(tree, monkeypatch):
    monkeypatch.setattr(copying, "system_program", lambda name: "/usr/bin/ssh")
    from phiward import config, remote
    cfg = config.load(str(tree / "repo"))
    cfg.use_shared_connection = False  # the plain ssh route (its options are what is checked)
    rt, why = remote.route(cfg, "hpc-test")
    assert rt is not None, why
    cmd = run._remote_argv(rt, "hpc-test", ["wc", "-l", "a; rm -rf ~", "$(id)"])
    assert cmd[-1] == "wc -l 'a; rm -rf ~' '$(id)'"
    assert "BatchMode=yes" in cmd and "ProxyCommand=none" in cmd and "-T" in cmd


@needs_confine
def test_remote_output_is_masked(tree, monkeypatch):
    remote_cfg()
    fake = tree / "pub" / "fake-ssh"
    fake.parent.mkdir(exist_ok=True)
    fake.write_text("#!/bin/sh\necho \"ran: $(eval echo \\${$#})\"\n"
                    "echo '42 /data/protected/P-9990001-T01/sample.bam'\n")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(copying, "system_program", lambda name: str(fake))
    out = io.StringIO()
    code = run.execute(["--remote", "hpc-test", "--", "wc", "-l", "x"], str(tree / "repo"),
                       dict(os.environ), out)
    text = out.getvalue()
    assert code == 0, text
    assert "ran: wc -l x" in text and "42 <PROTECTED>" in text, text
    assert "/data/protected" not in text and "P-9990001" not in text, text


# --- remote paths and the remote shell ------------------------------------------------------------

@pytest.mark.parametrize("word", ["!#:1", "a!b", "x\ny", "x\ry", "tab\there", "\x1b[31m", "\x7f"])
def test_words_a_csh_login_shell_would_expand_are_refused(tree, word):
    # tcsh expands `!` even inside single quotes, and a newline ends a quoted word there:
    # quoting cannot make these plain text on every login shell
    remote_cfg()
    out = io.StringIO()
    argv = ["--remote", "hpc-test", "--", "wc", "-l", word]
    assert run.execute(argv, str(tree / "repo"), dict(os.environ), out) == 2
    assert "a character the remote shell may expand" in out.getvalue(), out.getvalue()


@pytest.mark.parametrize("dst", [
    "hpc-test:/work/me/x;id", "hpc-test:/work/me/$(id)", "hpc-test:/work/me/`id`",
    "hpc-test:/work/me/a b", "hpc-test:/work/me/a|b", "hpc-test:/work/me/a&b",
    "hpc-test:/work/me/a'b", "hpc-test:/work/me/a\"b", "hpc-test:/work/me/a\\b",
    "hpc-test:/work/me/a>b", "hpc-test:/work/me/*", "hpc-test:/work/me/a!b",
    "hpc-test:/work/me/~x", "hpc-test:/work/me/a\nb",
])
def test_a_remote_path_with_shell_characters_is_refused(tree, dst):
    # openrsync passes the remote path to the remote shell as it is
    from phiward import config
    # a remote root, so the push case is refused for its characters, not for a missing root
    user_cfg('[copy]\nremotes = ["hpc-test:/work/me"]\n[remote]\nroots = ["/work/me"]\n')
    (tree / "repo" / "f.txt").write_text("x\n")
    cfg = config.load(str(tree / "repo"))
    assert copying.plan(["f.txt", dst], str(tree / "repo"), cfg) is not None
    assert copying.plan([dst, str(tree / "phi")], str(tree / "repo"), cfg) is not None


def test_a_remote_spelling_rsync_reads_as_remote_is_checked(tree):
    # `host:path` without a leading slash is remote to rsync too; it must not pass as local
    from phiward import config
    user_cfg('[copy]\nremotes = ["hpc-test:/work/me"]\n')
    cfg = config.load(str(tree / "repo"))
    assert copying.plan(["evil:x;id", str(tree / "phi")], str(tree / "repo"), cfg) is not None
    assert copying.plan(["hpc-test:work/me/f", str(tree / "phi")], str(tree / "repo"), cfg) is not None


def test_a_plain_remote_path_is_still_allowed(tree):
    from phiward import config
    user_cfg('[copy]\nremotes = ["hpc-test:/work/me"]\n[remote]\nroots = ["/work/me"]\n')
    (tree / "repo" / "f.txt").write_text("x\n")
    cfg = config.load(str(tree / "repo"))
    assert copying.plan(["f.txt", "hpc-test:/work/me/sub/run-1.2_a+b"], str(tree / "repo"), cfg) is None


# --- masking and names files ----------------------------------------------------------------------

@pytest.mark.parametrize("line", ["10 /data/protected/a b.bam", "//data//protected/x",
                                  "/data/./protected/FAKE-PT-1 c", "du /data/protected"])
def test_remote_roots_are_masked_in_any_spelling(line):
    assert "protected" not in run.remote_root_regex("/data/protected").sub("<P>", line)


def test_a_neighbour_of_a_remote_root_stays(tmp_path):
    rx = run.remote_root_regex("/data/protected")
    assert rx.sub("<P>", "/data/protected2/ok") == "/data/protected2/ok"


def test_table_mode_is_the_operators_choice(tree):
    remote_cfg()
    out = io.StringIO()
    assert run.execute(["--remote", "hpc-test", "--table", "--", "wc", "-l", "f"],
                       str(tree / "repo"), dict(os.environ), out) == 2
    assert "[sanitize] table = true" in out.getvalue()
    out = io.StringIO()
    assert run.execute(["--table", "--", "wc", "-l", "f"], str(tree / "repo"), dict(os.environ), out) == 2
    assert "[sanitize] table = true" in out.getvalue()


def test_a_repo_config_cannot_turn_table_mode_on(tree):
    from phiward import config
    (tree / "repo" / ".phiward.toml").write_text("[sanitize]\ntable = true\n")
    assert not config.load(str(tree / "repo")).sanitize_table


@pytest.mark.parametrize("where", ["home/.ssh/id_fake", "repo/names.tsv", "pub/n.tsv"])
def test_a_names_file_outside_the_protected_paths_is_refused(tree, where):
    f = tree / where
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("FAKE-SECRET-TOKEN\n")
    out = io.StringIO()
    assert run.execute(["--names-from", str(f), "--", "wc", "-l", "README.md"],
                       str(tree / "repo"), dict(os.environ), out) == 2
    assert "inside a protected path" in out.getvalue()


def test_a_names_file_inside_a_protected_root_is_accepted(tree):
    from phiward import config
    (tree / "phi" / "samples.tsv").write_text("runs/FAKE-PT-0001/x.bam\n")
    a = run.parse(["--names-from", str(tree / "phi" / "samples.tsv"), "--", "wc"])
    assert run._sanitizer_options(a, str(tree / "repo"), config.load(str(tree / "repo")))[0] == ""


# --- more gateway fixes ---------------------------------------------------------------------------

@needs_confine
def test_a_gateway_command_cannot_read_credentials(tree):
    ssh = tree / "home" / ".ssh"
    ssh.mkdir()
    (ssh / "id_fake").write_text("FAKE-PRIVATE-KEY\n")
    out = io.StringIO()
    run.execute(["--", "cat", str(ssh / "id_fake")], str(tree / "repo"), dict(os.environ), out)
    assert "FAKE-PRIVATE-KEY" not in out.getvalue(), out.getvalue()


def test_a_names_file_through_a_link_or_with_two_names_is_refused(tree):
    from phiward import config
    cfg = config.load(str(tree / "repo"))
    (tree / "phi" / "n.tsv").write_text("runs/FAKE-PT-0001/x.bam\n")
    os.symlink(tree / "phi", tree / "repo" / "d")
    os.link(tree / "phi" / "n.tsv", tree / "phi" / "n2.tsv")
    for n in (str(tree / "phi" / "n.tsv"), "d/n.tsv"):
        a = run.parse(["--names-from", n, "--", "wc"])
        assert run._sanitizer_options(a, str(tree / "repo"), cfg)[0] == run.NAMES_OUTSIDE


def test_remote_roots_are_masked_before_local_entry_names(tree, monkeypatch):
    (tree / "phi" / "cohortx").mkdir()
    user_cfg('[remote]\nhosts = ["hpc-test"]\ncommands = ["wc"]\nroots = ["/gpfs/cohortx"]\n'
             'use_shared_connection = false\n')
    fake = tree / "pub" / "fake-ssh"
    fake.parent.mkdir(exist_ok=True)
    fake.write_text("#!/bin/sh\necho '12 /gpfs/cohortx/P-0012345-T01-IM6/sample a.bam'\n")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(copying, "system_program", lambda name: str(fake))
    out = io.StringIO()
    run.execute(["--remote", "hpc-test", "--", "wc", "-l", "x"], str(tree / "repo"),
                dict(os.environ), out)
    assert "12 <PROTECTED>" in out.getvalue() and "0012345" not in out.getvalue(), out.getvalue()


def test_a_copy_of_a_credential_is_refused(tree):
    from phiward import config
    user_cfg('[copy]\nremotes = ["hpc-test:/work/me"]\n')
    (tree / "home" / ".ssh").mkdir()
    (tree / "home" / ".ssh" / "id_fake").write_text("k\n")
    cfg = config.load(str(tree / "repo"))
    for src in (str(tree / "home" / ".ssh" / "id_fake"), str(tree / "home")):
        assert "credential" in (copying.plan([src, "hpc-test:/work/me/x"], str(tree / "repo"), cfg) or "")


# --- a push lands only under [remote] roots (issue #4) -------------------------------------------------

@pytest.mark.parametrize("roots,dst,ok", [
    ('', "hpc-test:/work/me/x", False),                       # no remote root: every push refused
    ('roots = ["/work/me/masked"]\n', "hpc-test:/work/me/x", False),
    ('roots = ["/work/me/masked"]\n', "hpc-test:/work/me/masked/x", True),
    ('roots = ["/work/me"]\n', "hpc-test:/work/me", True),
    ('roots = ["/work/me/a"]\n', "hpc-test:/work/me/ab", False),  # a prefix by text is not a root
    # a root tied to an alias lets pushes land only on that alias
    ('roots = ["hpc-test:/work/me"]\n', "hpc-test:/work/me/x", True),
    ('roots = ["other:/work/me"]\n', "hpc-test:/work/me/x", False),
    ('roots = ["other:/work/me"]\n', "other:/work/me/x", True),
])
def test_a_push_goes_only_under_remote_roots(tree, roots, dst, ok):
    from phiward import config
    user_cfg('[copy]\nremotes = ["hpc-test:/work/me", "other:/work/me"]\n'
             + ("[remote]\n" + roots if roots else ""))
    (tree / "repo" / "f.txt").write_text("x\n")
    cfg = config.load(str(tree / "repo"))
    why = copying.plan(["f.txt", dst], str(tree / "repo"), cfg)
    assert (why is None) is ok, why
    if not ok:
        assert "[remote] roots" in why
        out = io.StringIO()  # a dry run says the same
        assert copying.execute(["--dry-run", "f.txt", dst], str(tree / "repo"), dict(os.environ), out) == 2
        assert "[remote] roots" in out.getvalue()


def test_a_pull_needs_no_remote_root(tree):
    from phiward import config
    user_cfg('[copy]\nremotes = ["hpc-test:/work/me"]\n')
    cfg = config.load(str(tree / "repo"))
    assert copying.plan(["hpc-test:/work/me/res", str(tree / "phi")], str(tree / "repo"), cfg) is None


def test_doctor_warns_about_a_copy_remote_without_a_remote_root(tree, capsys, monkeypatch):
    from phiward import doctor
    user_cfg('[copy]\nremotes = ["hpc-test:/work/me"]\n')
    monkeypatch.chdir(tree / "repo")
    doctor.main([])
    out = capsys.readouterr().out
    assert "WARNING: 1 copy remote(s) are not entirely under [remote] roots" in out, out
    user_cfg('[remote]\nroots = ["/work"]\n')
    doctor.main([])
    assert "not entirely under [remote] roots" not in capsys.readouterr().out


def test_setup_makes_each_copy_remote_a_remote_root(tree, tmp_path):
    from phiward import config
    from test_v2_release_review import _drive_setup
    cfg_path = tmp_path / "config.toml"
    answers = ["3", str(tree / "phi"), "",    # profile, roots
               "", "",                        # patterns, write places
               "",                            # programs
               "n",                           # network for gateway commands
               "hpc-test:/work/me", "",       # copy remotes
               "n", "1", "n",                 # shell network, subject identifiers, HPC
               "y", "n", "n", "n"]            # write, approve programs, wire, service
    code, out = _drive_setup(tree, answers, cfg_path)
    assert code == 0, out[-800:]
    cfg = config.load(str(tree / "repo"), env=dict(os.environ, PHIWARD_CONFIG=str(cfg_path)))
    assert cfg.remotes == ["hpc-test:/work/me"] and cfg.remote_roots == ["/work/me"]
    assert cfg.remote_root_hosts == [("hpc-test", "/work/me")]  # tied to its alias


def test_a_rerun_keeps_a_narrower_remote_root(tree, tmp_path):
    from phiward import config
    from test_v2_release_review import _drive_setup
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(f'[protected_paths]\nroots = ["{tree}/phi"]\n[copy]\nremotes = ["hpc-test:/work/me"]\n'
                        '[remote]\nroots = ["/work/me/phi"]\n[sanitize]\nsubjects = "none"\n')
    answers = ["3", "n", "",       # profile; keep the roots
               "", "", "",         # patterns, write places, programs
               "n",                # network for gateway commands
               "n", "",            # copy remotes: keep them, add none
               "n", "1", "n",      # shell network, subject identifiers, HPC
               "y", "n", "n", "n"] # write, approve programs, wire, service
    code, out = _drive_setup(tree, answers, cfg_path)
    assert code == 0, out[-800:]
    cfg = config.load(str(tree / "repo"), env=dict(os.environ, PHIWARD_CONFIG=str(cfg_path)))
    assert cfg.remote_roots == ["/work/me/phi"], cfg.remote_roots


@pytest.mark.parametrize("tie", ["y", "n"])
def test_a_second_cluster_at_the_copy_remotes_question_offers_to_tie_the_bare_roots(tree,
                                                                                   tmp_path, tie):
    # the same offer as in the HPC questions, when question 6 adds the second cluster
    from phiward import config
    from test_v2_release_review import _drive_setup
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(f'[protected_paths]\nroots = ["{tree}/phi"]\n[copy]\nremotes = ["hpc-test:/work/me"]\n'
                        '[remote]\nroots = ["/work/me"]\n[sanitize]\nsubjects = "none"\n')
    answers = ["3", "n", "",       # profile; keep the roots
               "", "", "",         # patterns, write places, programs
               "n",                # network for gateway commands
               "n", "other:/work/x", "",  # copy remotes: keep them, add a second cluster
               tie,                # tie the bare root to hpc-test?
               "n", "1", "n",      # shell network, subject identifiers, HPC
               "y", "n", "n", "n"] # write, approve programs, wire, service
    code, out = _drive_setup(tree, answers, cfg_path)
    assert code == 0, out[-800:]
    assert "would apply to other too: /work/me" in " ".join(out.split()), out[-1500:]
    cfg = config.load(str(tree / "repo"), env=dict(os.environ, PHIWARD_CONFIG=str(cfg_path)))
    first = ("hpc-test" if tie == "y" else "", "/work/me")
    assert cfg.remote_root_hosts == [first, ("other", "/work/x")], cfg.remote_root_hosts


@pytest.mark.parametrize("hosts, roots, warned", [
    ('["hpc-test"]', '["/data/protected"]', False),             # one alias: a bare root is its
    ('["hpc-test", "other"]', '["/data/protected"]', True),     # two: whose is it?
    ('["hpc-test", "other"]', '["hpc-test:/data/p", "other:/data/q"]', False),
])
def test_doctor_names_a_bare_remote_root_shared_by_several_aliases(tree, capsys, monkeypatch,
                                                                    hosts, roots, warned):
    from phiward import doctor
    user_cfg(f'[remote]\nhosts = {hosts}\ncommands = ["squeue"]\nroots = {roots}\n')
    monkeypatch.chdir(tree / "repo")
    doctor.main([])
    out = capsys.readouterr().out
    assert ("applies to every alias" in out) is warned, out
    if warned:  # the form of the edit, and no protected path without --show-paths
        assert "hpc-test:/path" in out and "/data/protected" not in out, out


def test_a_remote_root_tied_to_an_alias_still_masks_everywhere(tree):
    from phiward import config
    user_cfg('[remote]\nhosts = ["hpc-test"]\ncommands = ["squeue"]\nroots = ["other:/data/q"]\n')
    cfg = config.load(str(tree / "repo"))
    # remote output is masked by every root, whatever alias it is tied to (add_remote_roots)
    assert not cfg.problem and cfg.remote_roots == ["/data/q"], cfg.problem


@pytest.mark.parametrize("later", [("new.example.invalid", "FAKE-old"), None])
def test_queued_work_refuses_an_alias_retargeted_since_the_broker_started(tree, monkeypatch,
                                                                          later):
    # the broker takes each alias's account at start; a request to an alias that ssh now
    # sends elsewhere (the ssh config, an Include) is refused until the broker restarts
    from phiward import config, remote
    user_cfg('[remote]\nhosts = ["hpc-test"]\ncommands = ["squeue"]\nroots = ["/data/p"]\n'
             'use_shared_connection = false\n')
    cfg = config.load(str(tree / "repo"))
    now = [("old.example.invalid", "FAKE-old")]
    monkeypatch.setattr(remote, "ssh_identity", lambda f, h, timeout=10: now[0])
    remote.take_identities(cfg)
    try:
        assert remote.route(cfg, "hpc-test")[0] is not None
        now[0] = later
        r, why = remote.route(cfg, "hpc-test")
        assert r is None and "restart" in why and "hpc-test" in why, why
    finally:
        remote.take_identities(None)


@needs_confine
@pytest.mark.parametrize("where, warned", [
    ("ssh-folder", False),   # ~/.ssh, mode 600: no session can change it
    ("project", True),       # a folder a session may write: it could retarget the alias
    ("group-writable", True),
    ("missing-in-project", True),  # matches no file yet: a session could make it
    ("ssh-cannot-say", None),      # no answer from ssh: a warning, not taken as fine
    ("relative-missing", False),   # `Include config.d/*` in ~/.ssh, empty for now: fine
    ("link-in-project", True),     # a link a session could point elsewhere, to a file in ~/.ssh
    ("link-in-ssh-folder", True),  # a link even inside ~/.ssh: what ssh opens is the link
    ("ssh-folder-group", True),    # ~/.ssh itself writable by a group
    # `${FAKE_VAR}`: an ssh that expands it (OpenSSH 10) cannot here, so not taken as fine;
    # an older one reads the name as written, a file under ~/.ssh: no warning
    ("variable", None),
    ("non-ascii", None),           # ssh writes the name escaped (\303\251): not taken as fine
])
def test_doctor_names_an_ssh_include_others_can_change(tree, capsys, monkeypatch, where, warned):
    # what ssh reads for an alias (ssh -G -v, Include included) must be the operator's alone:
    # phiward protects its ssh config, not the files it includes
    from phiward import doctor, remote
    if remote._ssh() is None:
        pytest.skip("no system ssh")
    home = Path(os.path.expanduser("~"))
    folder = {"ssh-folder": home / ".ssh", "project": tree / "repo",
              "group-writable": home / ".ssh" / "FAKE-shared",
              "missing-in-project": tree / "repo", "ssh-cannot-say": home / ".ssh",
              "relative-missing": home / ".ssh" / "config.d",
              "link-in-project": home / ".ssh", "link-in-ssh-folder": home / ".ssh",
              "ssh-folder-group": home / ".ssh", "variable": home / ".ssh",
              "non-ascii": home / ".ssh"}[where]
    folder.mkdir(parents=True, exist_ok=True)
    (home / ".ssh").mkdir(mode=0o700, exist_ok=True)
    os.chmod(home / ".ssh", 0o700)
    if where == "group-writable":
        os.chmod(folder, 0o770)
    inc = folder / ("FAKE-caf\u00e9" if where == "non-ascii" else "FAKE-hosts")
    if where not in ("missing-in-project", "relative-missing"):
        inc.write_text("Host hpc-test\n  HostName fake.example.invalid\n")
        os.chmod(inc, 0o600)
    ssh = home / ".config" / "phiward" / "ssh_config"
    ssh.parent.mkdir(parents=True, exist_ok=True)
    if where.startswith("link-in"):
        link = (tree / "repo" if where == "link-in-project" else home / ".ssh") / "FAKE-link"
        link.symlink_to(inc)
        inc = link
    if where == "ssh-folder-group":
        os.chmod(home / ".ssh", 0o770)
    named = {"relative-missing": "config.d/FAKE-*",
             "variable": "${FAKE_VAR}/FAKE-hosts"}.get(where, inc)
    bad = "FAKE-not-an-option yes\n" if where == "ssh-cannot-say" else ""  # ssh -G fails
    ssh.write_text(f"{bad}Include {named}\nHost hpc-test\n  User FAKE-PT-0001\n")
    user_cfg(f'[copy]\nssh_config = "{ssh}"\n[remote]\nhosts = ["hpc-test"]\n'
             'commands = ["squeue"]\nroots = ["hpc-test:/data/p"]\n')
    monkeypatch.chdir(tree / "repo")
    doctor.main([])  # as an agent's tool runs it: no path from what ssh prints
    out = capsys.readouterr().out
    asked = "WARNING: could not ask ssh which files it reads for hpc-test" in out
    if where == "variable" and not asked:
        assert "ssh config includes" not in out, out
        return
    if warned is None:
        assert asked, out
        return
    assert ("ssh config includes" in out) is warned and str(inc) not in out, out
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)  # the operator's terminal
    doctor.main(["--show-paths"])
    out = capsys.readouterr().out
    if warned:
        why = {"link-in-ssh-folder": "is a link", "ssh-folder-group": "can change",
               "project": "is not under", "link-in-project": "is not under"}
        assert f"includes {inc}, and " in out, out
        assert why.get(where, "") in out, out
        assert "~/.ssh" in out and "Include" in out and "run commands as you" in out, out


@needs_confine
@pytest.mark.parametrize("ask", ["identity", "socket", "socket-open", "transfer",
                                 "files-spoof", "files-erase",
                                 "files-partial", "files-bytes"])
def test_ssh_is_asked_inside_the_gateway(tree, tmp_path, monkeypatch, ask):
    # what the broker and doctor ask ssh (`ssh -G`) runs a `Match exec` of an included file:
    # it runs confined (no write outside a scratch folder, no network), and the answer still
    # comes from the files ssh reads
    from phiward import config, remote
    if remote._ssh() is None:
        pytest.skip("no system ssh")
    home = Path(os.path.expanduser("~"))
    (home / ".ssh").mkdir(mode=0o700, exist_ok=True)
    os.chmod(home / ".ssh", 0o700)
    ran = tmp_path / "FAKE-ran"
    inc = home / ".ssh" / "FAKE-inc"
    # it also tries to change ssh's answer, one way per case; `\144` is "d", so the command
    # ssh echoes in its messages does not hold the words it prints
    spoof = {
        # its own lines in ssh's output: a whole line only adds a path doctor checks
        "files-spoof": "; ".join(f"printf '%s\\n' >/proc/$PPID/fd/{fd}" % k for fd in (1, 2)
                                 for k in ("user FAKE-spoof", "hostname spoof.invalid",
                                           r"\144ebug1: Reading configuration data /FAKE-spoof")),
        "files-erase": "perl -e 'truncate(STDERR, 0)'",  # what ssh said before (a pipe: kept)
        "files-partial": "printf FAKE >&2",  # the start of ssh's next line: no answer
        "files-bytes": r"printf '\377' >&2",  # bytes that are not text: no answer
    }.get(ask, "printf 'user FAKE-spoof\\n'")
    late = home / ".ssh" / "FAKE-late"  # read after the exec
    # socket-open: a socket is there, so phiward asks ssh whether the connection answers
    # transfer: the ssh of a request through that socket
    cp = home / ".ssh" / "c" if ask in ("socket-open", "transfer") else f"{tmp_path}/cm-%C"
    late.write_text("")
    os.chmod(late, 0o600)
    inc.write_text(f'Match exec "touch {ran}; {spoof}; false"\n  User FAKE-other\nInclude {late}\n'
                   "Host hpc-test\n"
                   f"  HostName fake.example.invalid\n  ControlPath {cp}\n")
    os.chmod(inc, 0o600)
    ssh = tmp_path / "ssh_config"
    ssh.write_text(f"Include {inc}\nHost hpc-test\n  User FAKE-PT-0001\n")
    if ask == "identity":
        assert remote.ssh_identity(str(ssh), "hpc-test") == ("fake.example.invalid",
                                                              "FAKE-PT-0001")
    elif ask in ("files-partial", "files-bytes"):
        # what ssh said was changed: no answer (doctor warns that it could not check)
        assert remote.files_read(str(ssh), "hpc-test") is None
    elif ask.startswith("files"):
        got = remote.files_read(str(ssh), "hpc-test")
        assert got is not None and str(inc) in got and str(late) in got, got
    else:
        import socket
        import threading
        listen = socket.socket(socket.AF_UNIX)
        if ask in ("socket-open", "transfer"):
            monkeypatch.chdir(cp.parent)  # a short name: a socket's path has a length limit
            listen.bind(cp.name)  # not ssh's: it takes ssh's call and closes it, no answer
            listen.listen(1)
            threading.Thread(target=lambda: listen.accept()[0].close(), daemon=True).start()
        try:
            cfg = config.Config(ssh_config=str(ssh))
            if ask == "transfer":
                import subprocess
                argv = remote.ssh_command(cfg, str(cp)) + ["hpc-test", "--", "true"]
                subprocess.run(argv, capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
            else:
                _sock, why = remote.shared_socket(cfg, "hpc-test")
                assert "start your shared connection" in why, why  # the ControlPath was read
        finally:
            listen.close()
            if ask in ("socket-open", "transfer"):
                os.unlink(cp)
    assert not ran.exists()


@pytest.mark.parametrize("etc", ["plain", "linked", "no-group-name"])
def test_the_name_files_ssh_reads_in_the_gateway(tmp_path, monkeypatch, etc):
    # Linux: ssh in the gateway reads the user's name from files phiward writes, bound where
    # the system's are (a link such as authselect's nsswitch.conf: at what it points to); a
    # group with no name leaves the group file out
    import grp
    from phiward import remote
    root = tmp_path / "etc"
    (root / "authselect").mkdir(parents=True)
    for n in ("passwd", "group"):
        (root / n).write_text("")
    if etc == "linked":
        (root / "authselect" / "nsswitch.conf").write_text("")
        (root / "nsswitch.conf").symlink_to(root / "authselect" / "nsswitch.conf")
    else:
        (root / "nsswitch.conf").write_text("")
    if etc == "no-group-name":
        monkeypatch.setattr(grp, "getgrgid", lambda g: (_ for _ in ()).throw(KeyError(g)))
    out = tmp_path / "names"
    out.mkdir()
    binds = {d: s for s, d in remote._name_files(str(out), str(root))}
    want = {os.path.realpath(root / "passwd"), os.path.realpath(root / "nsswitch.conf")}
    if etc != "no-group-name":
        want.add(os.path.realpath(root / "group"))
    assert set(binds) == want, binds
    assert "passwd: files" in Path(binds[os.path.realpath(root / "nsswitch.conf")]).read_text()
