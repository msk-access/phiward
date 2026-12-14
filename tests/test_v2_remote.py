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
        if os.path.isdir("/proc/self"):
            return False  # reaped since the kill above
        r = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
        state = r.stdout.strip()
        return bool(state) and not state.startswith("Z")


# A fake ssh that does what sshd does with a remote command run without a terminal: the login
# shell runs it in a session of its own; ssh's stdin reaches the command's (one socket for stdin
# and stdout, as sshd on Linux may give, or pipes) until ssh ends; the session ends when the
# command has exited and its output is closed. A `deaf=PID` line names a process to look at
# then: the fake says whether it still ran when the session ended.
_FAKE_SSHD = """
import os, socket, subprocess, sys, threading, time
login, channel, word = {login!r}, {channel!r}, sys.argv[-1]
if channel == "socket":
    mine, theirs = socket.socketpair()
    p = subprocess.Popen(login + [word], stdin=theirs, stdout=theirs, stderr=subprocess.STDOUT,
                         start_new_session=True)
    theirs.close()
    send, hang_up, reader = mine.sendall, lambda: mine.shutdown(socket.SHUT_WR), mine.makefile("rb")
else:
    p = subprocess.Popen(login + [word], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, start_new_session=True)
    send = lambda b: (p.stdin.write(b), p.stdin.flush())
    hang_up, reader = p.stdin.close, p.stdout
gone = threading.Lock()
def close():
    with gone:
        try:
            hang_up()
        except (OSError, ValueError):
            pass
def relay():
    try:
        while True:
            b = os.read(0, 65536)
            if not b:
                break
            send(b)
    except (OSError, ValueError):
        pass
    close()  # ssh's stdin ended
threading.Thread(target=relay, daemon=True).start()
threading.Thread(target=lambda: (p.wait(), close()), daemon=True).start()  # sshd: command ended
deaf = None
for line in reader:
    if line.startswith(b"deaf="):
        deaf = int(line[5:])
        continue
    sys.stdout.buffer.write(line)
    sys.stdout.flush()
code = p.wait()
if deaf:
    # a zombie (killed, not yet reaped) does not run: its state, where /proc says it; else
    # (no `ps` in the profile) it is looked at again a moment later, once reaped
    def runs():
        try:
            with open(f"/proc/{{deaf}}/stat") as fh:
                return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
        except FileNotFoundError:
            if os.path.isdir("/proc/self"):
                return False
        try:
            os.kill(deaf, 0)
        except OSError:
            return False
        return True
    said = "yes" if runs() and (time.sleep(0.2) or runs()) else "no"
    print("left running at the session end: " + said, flush=True)
os._exit(code if code >= 0 else 255)
"""


def _fake_sshd(tree, monkeypatch, login, channel="pipes"):
    import sys
    (tree / "pub").mkdir(exist_ok=True)
    py = tree / "pub" / "fake_sshd.py"
    py.write_text(_FAKE_SSHD.format(login=login, channel=channel))
    fake = tree / "pub" / "fake-ssh"
    # `ssh -G` (the config query) ends at once, as the real one does for a config it reads
    fake.write_text(f"#!/bin/sh\ncase \" $* \" in *\" -G \"*) exit 0;; esac\n"
                    f"exec {sys.executable} -I {py} \"$@\"\n")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(copying, "system_program", lambda name: str(fake))


class _Said(io.StringIO):
    """The run's output; `seen` is set once `line` was written."""

    def __init__(self, line):
        import threading
        super().__init__()
        self.line, self.seen = line, threading.Event()

    def write(self, text):
        if self.line in text:
            self.seen.set()
        return super().write(text)


def _processes(pids, since):
    """For a failure only: each of `pids` (/proc status: State, PPid, NSpid, NSsid; stat: pgid,
    sid), every process's pid, ppid, pgid, sid, state and command (never the environment), and
    the seconds since `since` (time.monotonic)."""
    import time

    def stat(pid):
        with open(f"/proc/{pid}/stat") as fh:
            f = fh.read().rsplit(")", 1)[1].split()
        return f"state={f[0]} ppid={f[1]} pgid={f[2]} sid={f[3]}"
    if not os.path.isdir("/proc/self"):
        return "no /proc"
    lines = [f"{time.monotonic() - since:.1f} s since the cancel"]
    for pid in pids:
        try:
            with open(f"/proc/{pid}/status") as fh:
                st = [ln for ln in fh.read().splitlines()
                      if ln.split(":")[0] in ("State", "PPid", "NSpid", "NSsid")]
            lines.append(f"survivor {pid}: {stat(pid)}; " + "; ".join(st))
        except OSError as exc:
            lines.append(f"survivor {pid}: {exc.strerror}")
    lines.append("pid ppid pgid sid state command:")
    for d in sorted(filter(str.isdigit, os.listdir("/proc")), key=int):
        try:
            with open(f"/proc/{d}/cmdline", "rb") as fh:
                cmd = fh.read().replace(b"\0", b" ").decode("utf-8", "replace")[:120]
            lines.append(f"{d} {stat(d)} {cmd}")
        except OSError:
            pass
    return "\n".join(lines)


def _running(token):
    """The pids of processes whose command line is `sleep TOKEN` that still run."""
    import subprocess
    if os.path.isdir("/proc/self"):
        pids = []
        for d in filter(str.isdigit, os.listdir("/proc")):
            try:
                with open(f"/proc/{d}/cmdline", "rb") as fh:
                    if fh.read() == f"sleep\0{token}\0".encode():
                        pids.append(int(d))
            except OSError:
                pass
    else:
        r = subprocess.run(["ps", "-A", "-o", "pid=,args="], capture_output=True, text=True)
        pids = [int(pid) for pid, _, cmd in (line.strip().partition(" ") for line in
                                             r.stdout.splitlines()) if cmd.strip() == f"sleep {token}"]
    return [pid for pid in pids if _lives(pid)]


@needs_confine
@pytest.mark.parametrize("login", _login_shells())
@pytest.mark.parametrize("channel", ["pipes", "socket"])
@pytest.mark.parametrize("ssh_goes", [False, True], ids=["ends", "ssh-goes"])
def test_a_remote_command_ends_when_its_ssh_goes(tree, monkeypatch, login, channel, ssh_goes):
    """sshd runs the remote command through the login shell, with no terminal, and sends it no
    signal when the ssh client goes (a cancel, a broker that stops): only its stdin closes.
    phiward's watchdog then ends the command and what it started, also a program that ignores
    SIGTERM. While ssh stays, the command runs as before: same output, an empty stdin, and the
    session ends when the command does (sshd on Linux gives the command one socket for stdin
    and stdout: the watchdog must not hold it)."""
    import random
    import threading
    import time
    user_cfg('[remote]\nhosts = ["hpc-test"]\ncommands = ["sh"]\nroots = ["/data/protected"]\n'
             'use_shared_connection = false\n')
    _fake_sshd(tree, monkeypatch, [login, "-c"], channel)
    token = f"30.{random.randrange(10**6):06d}"
    # when ssh goes, the command and its child ignore SIGTERM (the watchdog's SIGKILL ends them);
    # at a normal end, one leftover ignores it too, off the session's channel: alive until then
    # (every process the command starts is `sleep TOKEN`: one search finds them all)
    script = (("trap '' TERM; " if ssh_goes else
               f"(trap '' TERM; exec sh -c 'echo deaf=$$; exec sleep {token} >/dev/null 2>&1' "
               "</dev/null) & ")
              + f"sleep {token} & "
              "echo 'remote command started'; read x; echo \"in=$x\"; "
              + (f"sleep {token}" if ssh_goes else "sleep 0.5; echo 'remote command finished'; "
                 "exit 7"))
    out = _Said("remote command started")
    done, cancel, seen = [], threading.Event(), []
    t = threading.Thread(target=lambda: done.append(run.execute(
        ["--remote", "hpc-test", "--", "sh", "-c", script], str(tree / "repo"),
        dict(os.environ), out, cancelled=cancel.is_set)))
    t.start()
    try:
        if ssh_goes:
            # the command's child and its own last `sleep` run before the cancel: seen here
            end = time.time() + 10
            while len(seen) < 2 and time.time() < end:
                seen = _running(token)
                time.sleep(0.05)
            assert len(seen) == 2, (seen, out.getvalue())
            cancel.set()  # the broker ends ssh: its stdin closes on the host
            cancelled_at = time.monotonic()
        t.join(30)
        assert done, out.getvalue()
        text = out.getvalue()
        if ssh_goes:
            assert done == [130], text
            end = time.time() + 10
            while any(map(_lives, seen)) and time.time() < end:
                time.sleep(0.05)
            assert not any(map(_lives, seen)) and not _running(token), \
                "the command or its child still runs\n" + _processes(seen, cancelled_at)
        else:
            # what it left running ends with the session, on SIGTERM; the deaf one still ran
            # when the session ended (the watchdog held no channel past the command's end)
            assert done == [1] and "in=\n" in text and "remote command finished" in text, text
            assert "left running at the session end: yes" in text, text
    finally:
        for pid in _running(token):
            os.kill(pid, 9)


@needs_confine
def test_a_function_of_the_remote_login_shell_still_runs(tree, monkeypatch):
    """A listed name may be a function of the login shell (Lmod's `module`, from the host's
    bashrc): the login shell runs the words itself, as before the watchdog."""
    user_cfg('[remote]\nhosts = ["hpc-test"]\ncommands = ["module"]\nroots = ["/data/protected"]\n'
             'use_shared_connection = false\n')
    _fake_sshd(tree, monkeypatch, ["/bin/bash", "-c", "module() { echo \"ran module $*\"; }; eval \"$0\""])
    out = io.StringIO()
    code = run.execute(["--remote", "hpc-test", "--", "module", "avail"], str(tree / "repo"),
                       dict(os.environ), out)
    assert code == 0 and "ran module avail\n" in out.getvalue(), out.getvalue()


@pytest.mark.parametrize("what", ["remote-run", "copy"])
@pytest.mark.parametrize("shared", [True, False], ids=["shared-connection", "own-login"])
@pytest.mark.parametrize("says", ["stdinnull yes", "stdinnull no", ""],
                         ids=["set", "set-for-commands-only", "older-ssh"])
def test_only_a_remote_runs_ssh_overrides_stdinnull(tree, monkeypatch, says, shared, what):
    """A config's `StdinNull yes` would end every remote run at once (its watchdog reads the end
    of stdin as the client gone). `ssh -G` has no command, so it misses a `Match command` or
    `Match sessiontype` that sets it for the real run: a remote run's ssh that knows the setting
    (`ssh -G` names it) gets `StdinNull=no`; an older ssh, which would refuse the option, does
    not. A copy's ssh never does: the operator's setting stands for what a push sends."""
    from phiward import config, remote
    fake = tree / "pub" / "fake-ssh"
    fake.parent.mkdir(exist_ok=True)
    fake.write_text("#!/bin/sh\necho 'hostname hpc-test'\n"
                    + (f"echo '{says}'\n" if says else ""))
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(copying, "system_program", lambda name: str(fake))
    monkeypatch.setattr(remote, "shared_socket",
                        lambda cfg, host, **_: (str(tree / "pub" / "s"), ""))
    if what == "remote-run":  # `phiward run --remote`, up to the start of its ssh
        user_cfg('[remote]\nhosts = ["hpc-test"]\ncommands = ["sh"]\n'
                 'roots = ["/data/protected"]\n'
                 + ("" if shared else "use_shared_connection = false\n"))
        started = []
        monkeypatch.setattr(run, "run_confined",
                            lambda cmd, *a, **k: started.append(cmd) or 0)
        out = io.StringIO()
        code = run.execute(["--remote", "hpc-test", "--", "sh", "-c", "true"],
                           str(tree / "repo"), dict(os.environ), out)
        assert code == 0 and len(started) == 1, out.getvalue()
        ssh = started[0]
    else:
        cfg = config.load(str(tree / "repo"))
        cfg.use_shared_connection = shared
        rt, why = remote.route(cfg, "hpc-test")
        assert rt is not None, why
        ssh = rt.ssh
    assert ("StdinNull=no" in ssh) is (what == "remote-run" and bool(says)), ssh


@pytest.mark.parametrize("shared", [True, False], ids=["shared-connection", "own-login"])
@pytest.mark.parametrize("how", ["hangs", "interrupted", "cannot-start", "rejected"])
def test_an_ssh_config_that_cannot_be_read_is_said_once(tree, monkeypatch, shared, how):
    """`ssh -G` does not answer in time (a `Match exec` whose helper hangs), is interrupted
    (Ctrl-C), cannot start, or rejects the config (exits nonzero): the request is refused at
    once, with no second try that would wait as long again, and not run without knowing whether
    ssh would read its stdin. The helper the query started ends with it, also when Ctrl-C comes
    before Python has finished starting ssh (a loaded machine), and the refusal names the cause
    and where to look."""
    import random
    import signal
    import subprocess
    import time
    from phiward import remote
    # long enough for a loaded machine to start the fake ssh and its helper
    monkeypatch.setattr(remote, "ASK_SECONDS", 5 if how == "hangs" else 60)
    pub = tree / "pub"
    pub.mkdir(exist_ok=True)
    token = f"30.{random.randrange(10**6):06d}"
    fake = pub / "fake-ssh"
    # a Match exec helper that hangs: started by ssh, in ssh's process group; when
    # interrupted, Ctrl-C comes once it runs (to the process that asks ssh, as a terminal's
    # would): only an `ssh -G` that is asked can send it
    ask = (f'  *" -G "*) echo x >> {pub}/asked; echo "line 2: Bad configuration option" >&2\n'
           "     exit 255;;\n" if how == "rejected" else
           f'  *" -G "*) echo x >> {pub}/asked; sleep {token} & echo $! > {pub}/helper\n'
           + (f"     kill -INT $PPID; : > {pub}/sent\n" if how == "interrupted" else "")
           + f"     exec sleep {token};;\n")
    fake.write_text("#!/bin/sh\n"
                    'case " $* " in\n'
                    + ask +
                    "esac\n"
                    f"echo x >> {pub}/ran\n")
    if how != "cannot-start":
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(copying, "system_program", lambda name: str(fake))
    remote_cfg(shared)
    ssh_config = pub / "ssh_config"
    ssh_config.write_text("Host hpc-test\n  HostName hpc.invalid\n")
    user_cfg(f'[copy]\nssh_config = "{ssh_config}"\n')
    out = io.StringIO()
    argv = ["--remote", "hpc-test", "--", "wc", "-l", "x"]
    try:
        if how == "interrupted":
            start = subprocess.Popen.__init__

            def slow_start(self, args, *a, **kw):
                # ssh runs, and Python is slow to finish starting it: Ctrl-C comes first
                start(self, args, *a, **kw)
                end = time.monotonic() + 30
                while "-G" in args and not (pub / "sent").exists() and time.monotonic() < end:
                    time.sleep(0.01)
                if "-G" in args:
                    time.sleep(0.05)  # the signal sent: it has come, not only been sent
            monkeypatch.setattr(subprocess.Popen, "__init__", slow_start)
            # Python's own Ctrl-C handler, also where this run was started with SIGINT ignored
            old = signal.signal(signal.SIGINT, signal.default_int_handler)
            try:
                with pytest.raises(KeyboardInterrupt):
                    run.execute(argv, str(tree / "repo"), dict(os.environ), out)
            finally:
                signal.signal(signal.SIGINT, old)
        else:
            assert run.execute(argv, str(tree / "repo"), dict(os.environ), out) == 2
        said = out.getvalue()
        assert not (pub / "ran").exists(), said
        if how == "cannot-start":
            assert "could not start" in said and "Match exec" not in said, said
            assert f"Check that `{fake} -V` runs" in said, said
            return
        assert (pub / "asked").read_text() == "x\n", said
        if how == "rejected":
            # the cause is the config ssh rejects, not a setting it seems to lack
            assert "ControlPath" not in said, said
            assert f"`{fake} -G -F {ssh_config} -- hpc-test` failed (exit status 255)" in said, said
            assert f"Run it to see ssh's error in {ssh_config}" in said, said
            assert "only PATH and HOME" in said, said
            # ssh's error may quote the config: it is not passed on
            assert "Bad configuration option" not in said, said
            return
        helper = int((pub / "helper").read_text())
        if how == "hangs":
            assert "`ssh -G hpc-test` did not answer within 5 seconds" in said, said
            assert f"the `Match exec` lines and the `Include`s of {ssh_config}" in said, said
        # killed with its process group: it ends a moment later (ssh, not it, is reaped)
        end = time.monotonic() + 10
        while (_lives(helper) or _running(token)) and time.monotonic() < end:
            time.sleep(0.05)
        assert not _lives(helper) and not _running(token), "the query's helper still runs"
    finally:
        for pid in _running(token):
            os.kill(pid, 9)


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
    fake.write_text(f"#!/bin/sh\ncase \" $* \" in *\" -G \"*) exit 0;; esac\n"
                    f"for last; do :; done\nPATH={wc.parent}:$PATH exec /bin/sh -c \"$last\"\n")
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
