"""`phiward run --remote HOST -- CMD`: the broker runs CMD on an HPC host with the
operator's ssh setup; only listed hosts and programs; output masked, remote roots included.
A fake ssh prints lines: no test connects anywhere."""

import io
import os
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


def test_a_remote_run_without_remote_roots_is_refused(tree, monkeypatch):
    user_cfg('[remote]\nhosts = ["hpc-test"]\ncommands = ["squeue"]\n')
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
    # phiward's watchdog starts first (`sh -c SCRIPT;`), then the words, quoted as before, with
    # an empty stdin
    assert cmd[-1].startswith("sh -c '") and \
        cmd[-1].endswith("; wc -l 'a; rm -rf ~' '$(id)' </dev/null"), cmd[-1]
    assert "BatchMode=yes" in cmd and "ProxyCommand=none" in cmd and "-T" in cmd


def _login_shells():
    return [s for s in ("/bin/sh", "/bin/dash", "/bin/bash", "/bin/zsh", "/bin/tcsh", "/bin/csh",
                        "/usr/bin/fish") if os.path.exists(s)]


def _lives(pid):
    """The process runs (not a zombie: in a container whose first process reaps nothing, one
    that ended stays one)."""
    import subprocess
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        r = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
        state = r.stdout.strip()
        return bool(state) and not state.startswith("Z")


@pytest.mark.parametrize("login", _login_shells())
@pytest.mark.parametrize("channel", ["pipes", "socket"])
@pytest.mark.parametrize("ssh_goes", [False, True], ids=["ends", "ssh-goes"])
def test_a_remote_command_ends_when_its_ssh_goes(tree, monkeypatch, login, channel, ssh_goes):
    """sshd runs the remote command through the login shell, with no terminal, and sends it no
    signal when the ssh client goes (a cancel, a broker that stops): only its stdin closes.
    phiward's watchdog then ends the command and what it started, also a program that ignores
    SIGTERM. While ssh stays, the command runs as before: same output, same exit status, an
    empty stdin, and the session ends when the command does (sshd on Linux gives the command
    one socket for stdin and stdout: the watchdog must not hold it)."""
    import signal
    import socket
    import subprocess
    import time
    monkeypatch.setattr(copying, "system_program", lambda name: "/usr/bin/ssh")
    from phiward import config, remote
    cfg = config.load(str(tree / "repo"))
    cfg.use_shared_connection = False
    rt, why = remote.route(cfg, "hpc-test")
    assert rt is not None, why
    kid, deaf = tree / "pub" / "kid", tree / "pub" / "deaf"
    # when ssh goes, the command and its child ignore SIGTERM (the watchdog's SIGKILL ends them);
    # at a normal end, one leftover ignores it too, off the session's socket: alive until then
    script = (("trap '' TERM; " if ssh_goes else
               f"(trap '' TERM; exec sleep 30) </dev/null >/dev/null 2>&1 & echo $! > {deaf}; ")
              + f"sleep 30 & echo $! > {kid}; "
              "echo 'FAKE-PT-0001 started'; read x; echo \"in=$x\"; "
              + ("sleep 30" if ssh_goes else "exit 7"))
    word = run._remote_argv(rt, "hpc-test", ["sh", "-c", script])[-1]
    if channel == "socket":
        mine, theirs = socket.socketpair()
        p = subprocess.Popen([login, "-c", word], stdin=theirs, stdout=theirs,
                             stderr=subprocess.STDOUT, start_new_session=True)
        theirs.close()
        reader = mine.makefile("rb")
        hang_up = lambda: mine.shutdown(socket.SHUT_WR)  # noqa: E731
    else:  # a pipe that stays open while ssh runs
        p = subprocess.Popen([login, "-c", word], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, start_new_session=True)
        reader, hang_up = p.stdout, p.stdin.close
    try:
        assert reader.readline() == b"FAKE-PT-0001 started\n"
        if ssh_goes:
            hang_up()  # what sshd does when the channel closes
            assert p.wait(timeout=10) != 0
            child = int(kid.read_text())
            end = time.time() + 10
            while time.time() < end:
                if not _lives(child):
                    break
                time.sleep(0.05)
            else:
                raise AssertionError("the command's child still runs")
        else:
            line = reader.readline()
            assert (line, p.wait(timeout=10)) == (b"in=\n", 7)
            hang_up()  # sshd closes the command's stdin once the command exited
            # the session's end comes with the command's, and what it left running ends: on
            # SIGTERM, before the SIGKILL that ends the deaf one (the watchdog holds no socket)
            assert reader.read() == b""
            assert _lives(int(deaf.read_text()))
    finally:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        reader.close()
        if channel == "socket":
            mine.close()
        else:
            p.stdin.close()


def test_a_function_of_the_remote_login_shell_still_runs(tree, monkeypatch):
    """A listed name may be a function of the login shell (Lmod's `module`, from the host's
    bashrc): the login shell runs the words itself, as before the watchdog."""
    import subprocess
    monkeypatch.setattr(copying, "system_program", lambda name: "/usr/bin/ssh")
    from phiward import config, remote
    cfg = config.load(str(tree / "repo"))
    cfg.use_shared_connection = False
    rt, why = remote.route(cfg, "hpc-test")
    assert rt is not None, why
    word = run._remote_argv(rt, "hpc-test", ["module", "avail"])[-1]
    r = subprocess.run(["/bin/bash", "-c", "module() { echo \"FAKE-PT-0001 module $*\"; }; "
                        "export -f module; exec bash -c \"$0\"", word],
                       stdin=subprocess.PIPE, capture_output=True, text=True, timeout=10,
                       start_new_session=True)  # as sshd starts it: the watchdog ends this group
    assert (r.returncode, r.stdout) == (0, "FAKE-PT-0001 module avail\n"), r


@pytest.mark.parametrize("shared", [True, False], ids=["shared-connection", "own-login"])
@pytest.mark.parametrize("sets", [True, False])
def test_ssh_always_reads_its_stdin(tree, monkeypatch, sets, shared):
    """A config's `StdinNull yes` would end a push's stream, and every remote run at once (its
    watchdog reads the end of stdin as the client gone): ssh gets `StdinNull=no` then, read
    from what the config sets for the host (`ssh -G`); otherwise nothing new."""
    from phiward import config, remote
    fake = tree / "pub" / "fake-ssh"
    fake.parent.mkdir(exist_ok=True)
    fake.write_text("#!/bin/sh\necho 'hostname hpc-test'\n"
                    + ("echo 'stdinnull yes'\n" if sets else ""))
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(copying, "system_program", lambda name: str(fake))
    monkeypatch.setattr(remote, "shared_socket",
                        lambda cfg, host, **_: (str(tree / "pub" / "s"), ""))
    cfg = config.load(str(tree / "repo"))
    cfg.use_shared_connection = shared
    rt, why = remote.route(cfg, "hpc-test")
    assert rt is not None, why
    assert ("StdinNull=no" in rt.ssh) is sets, rt.ssh


def test_an_ssh_config_that_cannot_be_read_is_said_once(tree, monkeypatch):
    """`ssh -G` fails (a `Match exec` that hangs past the timeout): the shared connection's
    route is refused at once, with no second try that would wait as long again."""
    from phiward import config, remote
    monkeypatch.setattr(copying, "system_program", lambda name: "/usr/bin/ssh")
    asked = []
    monkeypatch.setattr(remote, "ssh_settings", lambda cfg, host, timeout=10: asked.append(1))
    rt, why = remote.route(config.load(str(tree / "repo")), "hpc-test")
    assert (rt, why, len(asked)) == (None, "ssh could not read its config", 1)


@needs_confine
def test_remote_output_is_masked(tree, monkeypatch):
    remote_cfg()
    # the fake ssh runs the remote command as sshd would (its stdin passed on); the remote wc
    # says what it got
    (tree / "pub" / "bin").mkdir(parents=True, exist_ok=True)
    wc = tree / "pub" / "bin" / "wc"
    wc.write_text("#!/bin/sh\necho \"ran: wc $*\"\n"
                  "echo '42 /data/protected/P-9990001-T01/sample.bam'\n")
    wc.chmod(wc.stat().st_mode | stat.S_IXUSR)
    fake = tree / "pub" / "fake-ssh"
    fake.write_text(f"#!/bin/sh\nfor last; do :; done\nPATH={wc.parent}:$PATH exec /bin/sh -c \"$last\"\n")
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
])
def test_a_push_goes_only_under_remote_roots(tree, roots, dst, ok):
    from phiward import config
    user_cfg('[copy]\nremotes = ["hpc-test:/work/me"]\n' + ("[remote]\n" + roots if roots else ""))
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
