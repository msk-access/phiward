"""`phiward run --remote HOST -- CMD`: the broker runs CMD on an HPC host with the
operator's ssh setup; only listed hosts and programs; output masked, remote roots included.
A fake ssh prints lines: no test connects anywhere."""

import io
import os
import re
import subprocess
import sys
import stat
import time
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
    fake.write_text(f"#!/bin/sh\ncase \" $* \" in *\" -G \"*) echo hostname hpc-test; exit 0;; esac\n"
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
            end = time.monotonic() + 10
            while len(seen) < 2 and time.monotonic() < end:
                seen = _running(token)
                time.sleep(0.05)
            seen = _running(token)  # one more look after the last sleep
            assert len(seen) == 2, (seen, out.getvalue())
            cancel.set()  # the broker ends ssh: its stdin closes on the host
            cancelled_at = time.monotonic()
        t.join(30)
        assert done, out.getvalue()
        text = out.getvalue()
        if ssh_goes:
            assert done == [130], text
            end = time.monotonic() + 10
            while any(map(_lives, seen)) and time.monotonic() < end:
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


@needs_confine
@pytest.mark.parametrize("what", ["remote-run", "copy"])
@pytest.mark.parametrize("shared", [True, False], ids=["shared-connection", "own-login"])
@pytest.mark.parametrize("says", ["stdinnull yes", "stdinnull no", ""],
                         ids=["set", "set-for-commands-only", "older-ssh"])
def test_only_a_remote_runs_ssh_overrides_stdinnull(tree, monkeypatch, says, shared, what):
    """A config's `StdinNull yes` would end every remote run at once (its watchdog reads the end
    of stdin as the client gone), also one under `Match command`, which `ssh -G` does not show.
    Without the shared connection ssh reads the config: a remote run's ssh that knows the
    setting (`ssh -G` names it) gets `StdinNull=no`; an older ssh, which would refuse the
    option, does not. Through the shared connection ssh reads no config, so nothing to override.
    A copy's ssh never does: the operator's setting stands for what a push sends."""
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
    assert ("StdinNull=no" in ssh) is (what == "remote-run" and not shared and bool(says)), ssh


@needs_confine
@pytest.mark.parametrize("says", ["", "hostname hpc-test\nstdinnull no\nstdinnull no"],
                         ids=["empty", "twice"])
def test_a_remote_run_whose_ssh_gives_no_answer_is_refused(tree, monkeypatch, says):
    """Without the shared connection, a remote run asks `ssh -G` (no config) whether this ssh
    knows StdinNull. An answer that exits 0 but names no host, or names a setting twice, is no
    answer: the run is refused, never started as if this ssh did not know the setting."""
    fake = tree / "pub" / "fake-ssh"
    fake.parent.mkdir(exist_ok=True)
    fake.write_text("#!/bin/sh\n" + (f"printf '{says}\\n'\n" if says else ""))
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(copying, "system_program", lambda name: str(fake))
    user_cfg('[remote]\nhosts = ["hpc-test"]\ncommands = ["sh"]\nroots = ["/data/protected"]\n'
             "use_shared_connection = false\n")
    started = []
    monkeypatch.setattr(run, "run_confined", lambda cmd, *a, **k: started.append(cmd) or 0)
    out = io.StringIO()
    code = run.execute(["--remote", "hpc-test", "--", "sh", "-c", "true"], str(tree / "repo"),
                       dict(os.environ), out)
    said = out.getvalue()
    assert code == 2 and not started, said
    assert "gave no answer phiward can read" in said and "StdinNull" in said, said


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
    fake.write_text(f"#!/bin/sh\ncase \" $* \" in *\" -G \"*) echo hostname hpc-test; exit 0;; esac\n"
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


# --- names printed without their path -------------------------------------------------------------

# made-up entries of the folder a cluster would protect: below, what a command prints of them
CLUSTER = ["Reyes_Omar/tumor.bam", "12345678/panel/final/deep/old/Achebe-Tanaka.vcf.gz",
           "S19-20482.pdf", "lindqvist/notes.txt"]
SQUEUE = "squeue() { echo '  JOBID PARTITION NAME ST'; echo '  771 cpu align_Reyes_Omar R'; }; "
# a job's name in SLURM's default width: 8 characters in `squeue`, 10 with a `+` in `sacct`
NARROW = ("squeue() { printf '%7s %9.9s %8.8s %2s\\n' JOBID PARTITION NAME ST 771 cpu Reyes_Omar R 772 cpu relabel_all R; }; "
          "sacct() { printf '%-7s %-9.9s+ %10s\\n' 771 Reyes_Omar cpu 772 relabel_all cpu; }; ")


@pytest.fixture()
def cluster(tree, monkeypatch):
    """(the protected folder of a made-up host, how a command there is run): the fake sshd runs
    the words in a login shell with a `squeue` of its own."""
    from phiward import remotenames
    monkeypatch.setattr(remotenames, "_KNOWN", {})
    root = tree / "cluster" / "protected"
    for name in CLUSTER:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("made up\n")
    user_cfg('[remote]\nhosts = ["hpc-test"]\ncommands = ["ls", "squeue", "sacct", "echo", "tail", "grep", "zgrep"]\n'
             f'roots = ["hpc-test:{root}"]\nuse_shared_connection = false\n')
    _fake_sshd(tree, monkeypatch, ["/bin/bash", "-c", SQUEUE + 'eval "$0"'])

    def ask(*words):
        out = io.StringIO()
        code = run.execute(["--remote", "hpc-test", "--", *words], str(tree / "repo"),
                           dict(os.environ), out)
        return code, out.getvalue()
    return root, ask


@needs_confine
@pytest.mark.parametrize("words", [["ls", "{root}"], ["ls", "-R", "{root}"], ["squeue"],
                                   ["echo", "reyes_omar", "Lindqvist", "achebe_tanaka.vcf.gz"]])
def test_a_name_under_a_remote_root_is_masked_without_its_path(cluster, words):
    root, ask = cluster
    code, said = ask(*(w.format(root=root) for w in words))
    assert code == 0 and "<ENTRY>" in said, said
    low = said.lower()
    assert not [n for n in ("reyes", "omar", "12345678", "s19-20482", "lindqvist", "achebe",
                            "tanaka") if n in low], said
    assert words != ["squeue"] or "771 cpu" in said, said


@needs_confine
def test_the_names_of_a_host_are_listed_anew_after_a_while(cluster, monkeypatch):
    from phiward import remotenames
    root, ask = cluster
    ask("ls", str(root))
    (root / "Novak_Silva").mkdir()
    assert "Novak_Silva" in ask("ls", str(root))[1]  # one listing serves for a while
    known = {k: v._replace(due=0.0) for k, v in remotenames._KNOWN.items()}
    monkeypatch.setattr(remotenames, "_KNOWN", known)
    until = time.monotonic() + 30
    while "Novak_Silva" in ask("ls", str(root))[1]:  # the new listing runs beside the command
        assert time.monotonic() < until
        time.sleep(0.2)


@needs_confine
@pytest.mark.parametrize("why", ["time", "limit"])
def test_a_listing_cut_short_masks_the_upper_names_and_says_so(cluster, tree, monkeypatch, why):
    from phiward import remotenames
    root, ask = cluster
    assert "not all names" not in ask("ls", str(root))[1]
    monkeypatch.setattr(remotenames, "_KNOWN", {})
    if why == "time":  # the second walk, below the upper folders, takes too long
        monkeypatch.setattr(remotenames, "SECONDS", 3.0)
        monkeypatch.setattr(remotenames, "SCRIPT", remotenames.SCRIPT.replace(
            "find -H", '[ "$d" = 4 ] || sleep 60; find -H'))
    else:
        user_cfg("[sanitize]\ninventory_limit = 9\n")
        for i in range(9):
            (root / "Reyes_Omar" / "a" / "b" / "c" / f"deep{i}.txt").parent.mkdir(
                parents=True, exist_ok=True)
            (root / "Reyes_Omar" / "a" / "b" / "c" / f"deep{i}.txt").write_text("made up\n")
    began = time.monotonic()
    code, said = ask("ls", str(root))
    assert code == 0 and "not all names" in said and time.monotonic() - began < 30, said
    assert "Reyes" not in said and "S19-20482" not in said, said


@needs_confine
@pytest.mark.parametrize("how", ["not there", "not readable"])
def test_a_root_that_cannot_be_listed_is_said(cluster, how):
    root, ask = cluster
    if how == "not there":
        root.rename(root.parent / "elsewhere")
    else:
        root.chmod(0)
    try:
        code, said = ask("squeue")
    finally:
        (root if root.exists() else root.parent).chmod(0o755)
    assert code == 0 and "not all names" in said, said


@needs_confine
@pytest.mark.parametrize("program", ["squeue", "sacct"])
def test_a_name_cut_to_the_width_of_its_column_is_masked(cluster, tree, monkeypatch, program):
    _root, ask = cluster
    _fake_sshd(tree, monkeypatch, ["/bin/bash", "-c", NARROW + 'eval "$0"'])
    code, said = ask(program)
    assert code == 0 and "<ENTRY>" in said and "relabel_" in said and "Reyes" not in said, said


@needs_confine
def test_a_run_that_waits_for_a_listing_can_be_cancelled(cluster, tree, monkeypatch):
    import threading
    from phiward import remotenames
    _root, ask = cluster
    monkeypatch.setattr(remotenames, "SCRIPT", remotenames.SCRIPT.replace("for d in", "sleep 5; for d in", 1))
    began, real, gone, out, code = [], run.start, threading.Event(), io.StringIO(), []
    monkeypatch.setattr(run, "start", lambda argv, *a, **k: (began.append(" ".join(argv)), real(argv, *a, **k))[1])
    first = threading.Thread(target=ask, args=("squeue",))
    first.start()
    until = time.monotonic() + 30
    while not began and time.monotonic() < until:
        time.sleep(0.05)
    second = threading.Thread(target=lambda: code.append(run.execute(
        ["--remote", "hpc-test", "--", "echo", "FAKE-second"], str(tree / "repo"), dict(os.environ), out,
        cancelled=gone.is_set)))
    second.start()
    time.sleep(0.5)
    gone.set()
    second.join(3)
    waits = second.is_alive()
    first.join()
    second.join()
    assert not waits and code == [130] and not [c for c in began if "FAKE-second" in c], out.getvalue()


@needs_confine
def test_a_new_listing_makes_its_masks_before_a_run_needs_them(cluster, monkeypatch):
    """With 200,000 names they take 15 seconds."""
    import threading
    from phiward import inventory, remotenames
    root, ask = cluster
    ask("squeue")
    (root / "Novak_Silva").mkdir()
    monkeypatch.setattr(remotenames, "_KNOWN", {k: v._replace(due=0.0) for k, v in remotenames._KNOWN.items()})
    made, real = [], inventory._trie_regex
    monkeypatch.setattr(inventory, "_trie_regex",
                        lambda w: (made.append(threading.current_thread() is threading.main_thread()), real(w))[1])
    until = time.monotonic() + 30
    while "Novak_Silva" in ask("ls", str(root))[1]:
        assert time.monotonic() < until
        time.sleep(0.2)
    assert made and not any(made)


@needs_confine
@pytest.mark.parametrize("words", [
    ["tail", "-n", "2", "{root}/c.csv"], ["grep", "-n", "TP53", "{root}/old/c.tsv"], ["grep", "-rhn", "TP53", "{root}"],
    ["grep", "-rn", "TP53", "{work}"], ["grep", "-rn", "TP53", "{work}/deep"], ["zgrep", "TP53", "{work}/x y.csv.gz"], ["--table", "tail", "-n", "2", "{root}/c.csv"],
    ["tail", "-n", "2", "cohort"], ["grep", "-rhn", "TP53", "deep"]])  # in the home folder, where a login starts
def test_a_row_of_a_file_on_a_host_is_read_under_its_header(cluster, tree, monkeypatch, words):
    import gzip
    root, _ask = cluster
    user_cfg("[sanitize]\ntable = true\n")
    text = "mrn,last_name,dob,gene,vaf\n" + "99900012,Example,1950-01-02,TP53,0.25\n99900013,Sampleton,1961-11-30,TP53,0.25\n"
    work = tree / "cluster" / "work"
    deep = work / "deep" / "2024" / "site1" / "batch2" / "run"
    for p, body in ((root / "c.csv", text), (root / "old" / "c.tsv", text.replace(",", "\t")), (work / "runs" / "c.csv", text),
                    (deep / "c.tab", text.replace(",", "\t")), (work / "deep" / "C.CSV", text), (work / "deep" / "cohort", text), (work / "cohort", text)):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    (work / "x y.csv.gz").write_bytes(gzip.compress(text.encode()))
    _fake_sshd(tree, monkeypatch, ["/bin/bash", "-c", f'cd {work}; eval "$0"'])
    table = words[:1] == ["--table"]
    out = io.StringIO()
    code = run.execute(["--remote", "hpc-test", *["--table"][:table], "--",
                        *(w.format(root=root, work=work) for w in words[table:])], str(tree / "repo"), dict(os.environ), out)
    said = out.getvalue()
    assert code == 0 and "TP53" in said and "0.25" in said, said
    assert not re.search("9990001|Example|Sampleton|19[56]", said), said


@needs_confine
def test_many_files_with_no_ending_hide_no_table_on_a_host(cluster, tree):
    _root, ask = cluster
    work = tree / "cluster" / "work"
    for i in range(1200):  # of git, and the programs of an environment
        f = work / (f".git/objects/{i % 20:02x}/{i:038x}" if i % 2 else f"env/bin/tool{i}")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x\n")
    (work / "results").mkdir()
    (work / "results" / "c.csv").write_text("mrn,last_name,dob,gene\n99900012,Example,1950-01-02,TP53\n")
    _code, said = ask("grep", "-rn", "TP53", str(work))
    assert "TP53" in said and not re.search("9990001|Example|1950", said), said


@needs_confine
def test_a_run_that_names_more_files_than_are_read_says_so(cluster, tree):
    _root, ask = cluster
    names = [tree / "cluster" / "work" / f"n{i:03}.csv" for i in range(501)]
    names[0].parent.mkdir()
    for n in names:
        n.write_text("gene,n\nTP53,1\n")
    for words, said_so in ((["tail", "-n", "1", *names[:3]], False), (["tail", "-n", "1", *names], True),
                           (["grep", "-n", names[0].parent, names[0]], False), (["grep"], False)):  # the word a grep looks for is no folder
        _code, said = ask(*map(str, words))
        assert ("header lines" in said) == said_so, said[-400:]


@needs_confine
def test_a_remote_run_whose_names_cannot_be_listed_is_refused(cluster, tree, monkeypatch):
    _root, ask = cluster
    fake = tree / "pub" / "fake-ssh"
    fake.write_text("#!/bin/sh\ncase \" $* \" in *\" -G \"*) echo hostname hpc-test; exit 0;; esac\n"
                    "echo 'ssh: could not connect' >&2\nexit 255\n")
    code, said = ask("squeue")
    assert code == 2 and "could not list the names" in said and "ssh hpc-test" in said, said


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
@pytest.mark.parametrize("where", ["ssh", "config-dir-outside-home", "config-dir-in-home",
                                   "config-dir-recorded", "bad-record", "relative-config-dir",
                                   "job-home"])
def test_a_gateway_command_cannot_read_credentials(tree, monkeypatch, where):
    # an SSH key, and Claude Code's login in a config folder that is not ~/.claude: named by
    # the broker's own env, or only by the record the hook keeps (a broker from an older
    # login service); a record that cannot be read runs nothing
    folder = {"ssh": tree / "home" / ".ssh", "config-dir-outside-home": tree / "claude-conf",
              "config-dir-in-home": tree / "home" / "myconf", "bad-record": tree / "pub" / "x",
              "config-dir-recorded": tree / "claude-conf",
              "relative-config-dir": tree / "home" / "relcc",
              "job-home": tree / "jobhome" / ".claude"}[where]
    folder.mkdir(parents=True)
    secret = folder / ("id_fake" if where == "ssh" else ".credentials.json")
    secret.write_text("FAKE-PRIVATE-KEY\n")
    if where.startswith("config-dir"):
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(folder))
    if where == "config-dir-recorded":
        import json
        from phiward.adapters import claude
        p = {"session_id": "s", "hook_event_name": "PreToolUse", "cwd": str(tree / "repo"),
             "permission_mode": "default", "tool_name": "Bash", "tool_input": {"command": "ls"}}
        claude.main(io.StringIO(json.dumps(p)), io.StringIO(), io.StringIO())
        monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    if where == "job-home":
        # a job that sets its own HOME: the hook records $HOME/.claude in the account's record
        # too, which a broker started in the account's home folder reads
        import json
        from phiward import pathid
        from phiward.adapters import claude
        home = str(tree / "home")
        monkeypatch.setattr(pathid, "account_home", lambda: home)
        (tree / "home" / ".phiward").mkdir(exist_ok=True)
        monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
        monkeypatch.setenv("HOME", str(tree / "jobhome"))
        p = {"session_id": "s", "hook_event_name": "PreToolUse", "cwd": str(tree / "repo"),
             "permission_mode": "default", "tool_name": "Bash", "tool_input": {"command": "ls"}}
        claude.main(io.StringIO(json.dumps(p)), io.StringIO(), io.StringIO())
        monkeypatch.setenv("HOME", home)
    if where == "relative-config-dir":  # which folder is unknown: refused, with the step
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", "rel/cc")
    if where == "bad-record":
        rec = tree / "home" / ".phiward" / "claude-config-dirs"
        rec.parent.mkdir(exist_ok=True)
        rec.write_text("rel/cc\n")
    out = io.StringIO()
    run.execute(["--", "cat", str(secret)], str(tree / "repo"), dict(os.environ), out)
    assert "FAKE-PRIVATE-KEY" not in out.getvalue(), out.getvalue()
    if where == "relative-config-dir":
        assert "absolute path" in out.getvalue(), out.getvalue()
    if where == "bad-record":  # a copy too, with the step
        out = io.StringIO()
        copying.execute([str(secret), str(tree / "phi" / "x")], str(tree / "repo"),
                        dict(os.environ), out)
        assert "claude-config-dirs" in out.getvalue(), out.getvalue()


def test_a_names_file_through_a_link_or_with_two_names_is_refused(tree):
    from phiward import config
    cfg = config.load(str(tree / "repo"))
    (tree / "phi" / "n.tsv").write_text("runs/FAKE-PT-0001/x.bam\n")
    os.symlink(tree / "phi", tree / "repo" / "d")
    os.link(tree / "phi" / "n.tsv", tree / "phi" / "n2.tsv")
    for n in (str(tree / "phi" / "n.tsv"), "d/n.tsv"):
        a = run.parse(["--names-from", n, "--", "wc"])
        assert run._sanitizer_options(a, str(tree / "repo"), cfg)[0] == run.NAMES_OUTSIDE


@needs_confine
def test_remote_roots_are_masked_before_local_entry_names(tree, monkeypatch):
    (tree / "phi" / "cohortx").mkdir()
    user_cfg('[remote]\nhosts = ["hpc-test"]\ncommands = ["wc"]\nroots = ["/gpfs/cohortx"]\n'
             'use_shared_connection = false\n')
    fake = tree / "pub" / "fake-ssh"
    fake.parent.mkdir(exist_ok=True)
    fake.write_text("#!/bin/sh\ncase \" $* \" in *\" -G \"*) echo hostname hpc-test; exit 0;; "
                    "*phiward-names*) echo phiward-names; echo phiward-end; exit 0;; esac\n"
                    "echo '12 /gpfs/cohortx/P-0012345-T01-IM6/sample a.bam'\n")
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


def _broker_run(tmp_path, args, cwd):
    """What the broker answers to one request (its run_job, as for a request in its spool)."""
    from phiward import broker
    from test_decision_log import _JobSpool
    b = broker.Broker(_JobSpool({"cmd": "run", "args": args, "cwd": cwd}), io.StringIO())
    return lambda: _broker_answer(b, tmp_path)


def _broker_answer(b, tmp_path):
    out = tmp_path / "FAKE-answer.log"
    b.run_job("r1", os.open(str(out), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
    b.notes.join()
    return out.read_text(errors="replace")


@needs_confine
@pytest.mark.parametrize("later", ["unchanged", "no-group-name", "another-account",
                                   "ssh-cannot-say", "ssh-never-could-say",
                                   "no-scratch-at-start", "no-ssh"])
def test_queued_work_refuses_an_alias_retargeted_since_the_broker_started(tree, tmp_path,
                                                                          monkeypatch, later):
    # the broker takes each alias's account at start (ssh -G, in the gateway); a request to an
    # alias that ssh now sends elsewhere (the ssh config, an Include) is refused until the
    # broker restarts
    from phiward import remote
    if remote._ssh() is None:
        pytest.skip("no system ssh")
    # phiward's own ssh config is in the config's fingerprint; a file it includes is not
    inc = tmp_path / "FAKE-inc"
    cp = f"ControlPath {tmp_path}/cm-%C\n"  # read only by ssh -G, in the gateway
    inc.write_text("FAKE-not-an-option yes\n" if later == "ssh-never-could-say"  # ssh -G fails
                   else "Host hpc-test\n  HostName old.example.invalid\n  User FAKE-old\n  " + cp)
    ssh = tmp_path / "FAKE-ssh_config"
    ssh.write_text(f"Include {inc}\n")
    user_cfg(f'[copy]\nssh_config = "{ssh}"\n[remote]\nhosts = ["hpc-test"]\n'
             'commands = ["squeue"]\nroots = ["/data/p"]\n')
    if later == "no-group-name":  # a group with no name (LDAP): ssh still reads (Linux)
        import grp

        def no_name(gid):
            raise KeyError(gid)
        monkeypatch.setattr(grp, "getgrgid", no_name)
    with monkeypatch.context() as start:
        if later == "no-scratch-at-start":  # ssh's scratch folder cannot be made at start
            import tempfile

            def no_scratch(*a, **k):
                raise OSError(28, "FAKE no space left")
            start.setattr(tempfile, "mkdtemp", no_scratch)
        if later == "no-ssh":  # no system ssh on the broker's host
            start.setattr(remote, "_ssh", lambda: None)
        answer = _broker_run(tmp_path, ["--remote", "hpc-test", "--", "squeue"],
                             str(tree / "repo"))
    if later == "no-ssh":
        monkeypatch.setattr(remote, "_ssh", lambda: None)
        got = answer()
        assert "refused" in got and "no system ssh" in got and "OpenSSH" in got, got
        assert "ssh config" not in got, got  # not the cause
        return
    if later in ("unchanged", "no-group-name"):  # on to the next step: no shared connection
        got = answer()
        # the ControlPath came from ssh in the gateway (else: "names no ControlPath")
        assert "start your shared connection" in got and "ControlPath" not in got, got
        assert "another account" not in got, got
        return
    if later not in ("ssh-never-could-say", "no-scratch-at-start"):  # no account at start
        inc.write_text("Host hpc-test\n  HostName new.example.invalid\n  User FAKE-old\n  " + cp
                       if later == "another-account" else "FAKE-not-an-option yes\n")
    got = answer()
    assert "refused" in got and "restarts the broker" in got and "hpc-test" in got, got
    # the cause as it is: another account, or no answer from ssh
    assert ("another account" in got) == (later == "another-account"), got
    when = {"ssh-cannot-say": " now ", "ssh-never-could-say": "when the broker started",
            "no-scratch-at-start": "when the broker started"}.get(later)
    assert when is None or when in got, got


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
    monkeypatch.delenv("FAKE_VAR", raising=False)  # doctor's ssh gets no FAKE_VAR: nor the probe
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
    if where == "variable" and "Unable to expand" not in subprocess.run(
            [remote._ssh(), "-G", "-v", "-F", str(ssh), "--", "hpc-test"], capture_output=True,
            text=True, stdin=subprocess.DEVNULL, timeout=30).stderr:
        # this ssh reads `${FAKE_VAR}` as written: a name under ~/.ssh, checked and fine
        assert not asked and "ssh config includes" not in out, out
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
@pytest.mark.parametrize("ask", ["socket", "socket-open", "listing", "transfer"])
def test_a_match_exec_never_runs_outside_the_gateway_for_a_request(tree, tmp_path,
                                                                  monkeypatch, ask):
    # a `Match exec` in a file the ssh config includes runs when ssh reads the config: the
    # broker reads it only in the gateway (`ssh -G`: no write outside a scratch folder, no
    # network), and gives ssh no config at all to check or use the shared connection
    from phiward import remote, remotenames
    if remote._ssh() is None:
        pytest.skip("no system ssh")
    home = Path(os.path.expanduser("~"))
    (home / ".ssh").mkdir(mode=0o700, exist_ok=True)
    os.chmod(home / ".ssh", 0o700)
    ran = tmp_path / "FAKE-ran"  # outside the gateway's write places
    # socket-open: a socket is at the ControlPath (not ssh's: it takes a call and closes it);
    # listing, transfer: the request goes through it as through a live connection (its listing of
    # names; the command itself, the names being known)
    cp = home / ".ssh" / "c" if ask != "socket" else f"{tmp_path}/cm-%C"
    inc = home / ".ssh" / "FAKE-inc"
    inc.write_text(f'Match exec "touch {ran}; echo FAKE-EXEC-RAN >&2; false"\n'
                   "  User FAKE-other\n"
                   f"Host hpc-test\n  HostName fake.example.invalid\n  ControlPath {cp}\n")
    os.chmod(inc, 0o600)
    ssh = tmp_path / "FAKE-ssh_config"
    # what ssh says when it reads this file is seen in the answer
    ssh.write_text(f"Include {inc}\nHost hpc-test\n  User FAKE-PT-0001\n"
                   + ("  LogLevel DEBUG1\n" if ask == "transfer" else ""))
    user_cfg(f'[copy]\nssh_config = "{ssh}"\n[remote]\nhosts = ["hpc-test"]\n'
             'commands = ["squeue"]\nroots = ["/data/p"]\n')
    import socket
    import threading
    listen = socket.socket(socket.AF_UNIX)
    try:
        if ask != "socket":
            monkeypatch.chdir(cp.parent)  # a short name: a socket's path has a length limit
            listen.bind(cp.name)
            listen.listen(8)

            def take():
                while True:
                    try:
                        listen.accept()[0].close()
                    except OSError:
                        return
            threading.Thread(target=take, daemon=True).start()
        if ask in ("listing", "transfer"):  # as if `ssh -O check` had found the connection up
            monkeypatch.setattr(remote, "shared_socket", lambda cfg, host, timeout=10:
                                (os.path.realpath(cp), ""))
        if ask == "transfer":
            monkeypatch.setattr(remotenames, "of", lambda *a: remotenames.Names(frozenset(), False, 0))
        answer = _broker_run(tmp_path, ["--remote", "hpc-test", "--", "squeue"],
                             str(tree / "repo"))
        got = answer()
    finally:
        if ask != "socket":
            try:
                listen.shutdown(socket.SHUT_RDWR)  # wakes the thread in accept() (Linux)
            except OSError:
                pass
            if os.path.exists(cp):
                os.unlink(cp)
        listen.close()
    if ask == "listing":  # ssh ran, through the socket, and the made-up socket gave no names
        assert "could not list the names" in got and "debug1:" not in got, got
    elif ask != "transfer":
        # the ControlPath was read (else: "names no ControlPath")
        assert "start your shared connection" in got and "ControlPath" not in got, got
    else:  # ssh ran, through the socket, and read no config
        assert "run refused" not in got and "remote run done" in got, got
        assert "debug1:" not in got, got
    assert not ran.exists() and "FAKE-EXEC-RAN" not in got, got


@needs_confine
@pytest.mark.parametrize("ask", ["spoof", "erase", "partial", "bytes"])
def test_doctor_is_not_misled_by_a_match_exec_that_writes_into_what_ssh_says(
        tree, capsys, monkeypatch, ask):
    # doctor reads which files ssh reads from ssh's messages (`ssh -G -v`), which a `Match
    # exec` writes into too, one way per case. `\144` is "d", so the command ssh echoes in its
    # messages does not hold the words it prints. A whole line only adds a file doctor checks;
    # a line cut or bytes that are not text: doctor says it could not check
    from phiward import doctor, remote
    if remote._ssh() is None:
        pytest.skip("no system ssh")
    home = Path(os.path.expanduser("~"))
    (home / ".ssh").mkdir(mode=0o700, exist_ok=True)
    os.chmod(home / ".ssh", 0o700)
    spoof = {
        "spoof": "; ".join(f"printf '%s\\n' >/proc/$PPID/fd/{fd}" % k for fd in (1, 2)
                           for k in ("user FAKE-spoof", "hostname spoof.invalid",
                                     r"\144ebug1: Reading configuration data /FAKE-spoof")),
        "erase": "perl -e 'truncate(STDERR, 0)'",  # what ssh said before (a pipe: kept)
        "partial": "printf FAKE >&2",  # the start of ssh's next line
        "bytes": r"printf '\377' >&2",
    }[ask]
    # read after the exec, and in a folder a session may write: doctor must still name it
    late = tree / "repo" / "FAKE-late"
    late.write_text("")
    os.chmod(late, 0o600)
    inc = home / ".ssh" / "FAKE-inc"
    inc.write_text(f'Match exec "{spoof}; false"\n  User FAKE-other\nInclude {late}\n'
                   "Host hpc-test\n  HostName fake.example.invalid\n")
    os.chmod(inc, 0o600)
    ssh = home / ".config" / "phiward" / "ssh_config"
    ssh.parent.mkdir(parents=True, exist_ok=True)
    ssh.write_text(f"Include {inc}\nHost hpc-test\n  User FAKE-PT-0001\n")
    user_cfg(f'[copy]\nssh_config = "{ssh}"\n[remote]\nhosts = ["hpc-test"]\n'
             'commands = ["squeue"]\nroots = ["hpc-test:/data/p"]\n')
    monkeypatch.chdir(tree / "repo")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)  # the operator's terminal
    doctor.main(["--show-paths"])
    out = " ".join(capsys.readouterr().out.split())
    if ask in ("partial", "bytes"):
        assert "WARNING: could not ask ssh which files it reads for hpc-test" in out, out
    else:
        assert f"includes {late}, and " in out, out
