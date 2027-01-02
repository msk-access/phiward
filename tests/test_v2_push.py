"""HPC requests through the operator's shared connection (no credential, no network
but its socket), and pushes as a one-way stream read by the broker itself.

A fake ssh stands in for the real one: it answers `-G` (the control socket) and `-O check` like
ssh, and otherwise records what it receives. It also tries to read a fake key, which the
profile must refuse. The real push and pull against a cluster are checked by hand."""

import errno
import io
import json
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from pathlib import Path

import pytest

from phiward import config, confine, copying, remote, run
from phiward.sanitize import Sanitizer
from helpers import CONFINE_WHY, needs_confine


def user_cfg(extra):
    p = Path(os.environ["PHIWARD_CONFIG"])
    p.write_text(p.read_text() + extra)


@pytest.fixture()
def hpc(tree, monkeypatch):
    """A fake shared connection: a listening unix socket under a short ~/.ssh (the trust rule
    wants it there; unix socket names are short), a fake ssh, a sink for what it gets."""
    home = Path(tempfile.mkdtemp(prefix="pwh-", dir="/tmp"))
    monkeypatch.setenv("HOME", str(home))
    (home / ".ssh").mkdir(mode=0o700)
    sock = str(home / ".ssh" / "cm")
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(sock)
    srv.listen(1)
    # what the fake remote receives: a test folder, not a protected root (the gateway writes
    # only its grants); a real push writes nothing locally, ssh only talks to its socket
    sinkdir = tree / "sink"
    sinkdir.mkdir()
    sink = sinkdir / "received.tar"
    from phiward import run as runmod
    real_run = runmod.run_confined

    def with_sink(cmd, cfg, san, write_to, *a, **k):
        return real_run(cmd, cfg, san, list(write_to) + [str(sinkdir)], *a, **k)
    monkeypatch.setattr(runmod, "run_confined", with_sink)
    key = home / ".ssh" / "id_fake"
    key.write_text("FAKE-PRIVATE-KEY\n")
    outbox = tree / "pub" / "outbox"  # what the fake remote sends on a pull
    (outbox / "res").mkdir(parents=True)
    (outbox / "res" / "summary.tsv").write_text("count\t3\n")
    fake = tree / "pub" / "fake-ssh"
    fake.write_text(
        "#!/bin/sh\n"
        'case " $* " in\n'
        # as real ssh -G: the host name and user too (the broker reads them at start)
        f'  *" -G "*) printf "hostname hpc-test\\nuser FAKE-PT-0001\\ncontrolpath {sock}\\n"; '
        'exit 0;;\n'
        '  *" -O "*) exit 0;;\n'
        f'  *"tar -c"*) cd {outbox} && exec tar -c -f - res;;\n'
        "esac\n"
        f"cat {key} 2>/dev/null\n"
        f"cat > {sink}\n"
        "echo received\n")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(copying, "system_program",
                        lambda name: str(fake) if name == "ssh" else
                        next((p for p in (f"/usr/bin/{name}", f"/bin/{name}") if os.path.exists(p)), None))
    ssh_cfg = tree / "home" / "phiward-ssh"
    ssh_cfg.write_text(f"Host hpc-test\n  ControlPath {sock}\n  ControlMaster no\n")
    # a push lands only under [remote] roots: the folder the pushes go to is one ([copy] stays
    # last: tests append keys to it)
    user_cfg('\n[remote]\nroots = ["/work/me"]\n'
             f'[copy]\nremotes = ["hpc-test:/work/me"]\nssh_config = "{ssh_cfg}"\n')
    yield {"sock": sock, "sink": sink, "srv": srv, "home": home, "key": key}
    srv.close()
    import shutil
    shutil.rmtree(home, ignore_errors=True)


def fake_visible(tree):
    # Linux: a request through the shared connection gets a fresh /tmp, so a fake ssh that lives
    # in a test tree under /tmp is not there (the real one is /usr/bin/ssh)
    if sys.platform.startswith("linux") and str(tree).startswith("/tmp/"):
        pytest.skip("Linux: the test tree is under /tmp, which the request replaces; run with --basetemp")


def push(tree, *args):
    out = io.StringIO()
    code = copying.execute(list(args), str(tree / "repo"), dict(os.environ), out)
    return code, out.getvalue()


def names_in(sink):
    """The names in a push's stream, after its first line."""
    data = sink.read_bytes()
    assert data.startswith(remote.PUSH_LINE), data[:40]
    with tarfile.open(fileobj=io.BytesIO(data[len(remote.PUSH_LINE):])) as t:
        return sorted(m.name for m in t.getmembers())


# --- the shared connection ----------------------------------------------------------------------

def test_no_control_path_is_refused(tree, monkeypatch):
    from phiward import config
    if remote._ssh() is None:
        pytest.skip("no system ssh")  # then that is the answer, before the config
    user_cfg('\n[copy]\nremotes = ["hpc-test:/work/me"]\n')
    sock, why = remote.shared_socket(config.load(str(tree / "repo")), "hpc-test")
    # no [copy] ssh_config at all: the refusal points to the one-time HPC setup
    assert sock == "" and "ssh_config" in why and "hpc.md" in why


def test_a_connection_that_is_not_running_is_refused(tree, hpc):
    hpc["srv"].close()
    os.unlink(hpc["sock"])
    code, out = push(tree, "README.md", "hpc-test:/work/me")
    assert code == 2 and "ssh -fN hpc-test" in out, out
    assert not hpc["sink"].exists()


@needs_confine
@pytest.mark.parametrize("stdin", ["stream", "none"])
def test_a_push_whose_stream_does_not_reach_the_host_is_never_reported_sent(tree, hpc, stdin):
    """The host's receiving script runs as it would there. When ssh gives it no stdin (a
    `StdinNull yes` in the ssh config, which a push without the shared connection reads), no
    stream arrives: the script refuses, and the push says it failed, never "copy
    sent". With the stream, the file arrives."""
    fake_visible(tree)
    there = hpc["sink"].parent / "remote"
    fake = tree / "pub" / "fake-ssh"
    fake.write_text(
        "#!/bin/sh\n"
        'case " $* " in\n'
        f'  *" -G "*) echo "controlpath {hpc["sock"]}"; exit 0;;\n'
        '  *" -O "*) exit 0;;\n'
        "esac\n"
        'for a; do last=$a; done\n'  # the remote command, run here with /work/me moved
        f'last=$(printf "%s" "$last" | sed "s#/work/me#{there}#")\n'
        + ('exec /bin/sh -c "$last" </dev/null\n' if stdin == "none" else
           'exec /bin/sh -c "$last"\n'))
    code, out = push(tree, "README.md", "hpc-test:/work/me/proj")
    if stdin == "stream":
        assert code == 0 and "copy sent" in out, out
        assert (there / "proj" / "README.md").exists()
    else:
        assert code != 0 and "copy sent" not in out, out
        assert "no data reached the host" in out and "StdinNull yes" in out, out


def test_the_route_reads_no_credential_and_has_no_network(tree, hpc):
    from phiward import config
    rt, why = remote.route(config.load(str(tree / "repo")), "hpc-test")
    assert rt is not None, why
    assert rt.socket == os.path.realpath(hpc["sock"]) and rt.net is False
    assert str(hpc["home"] / ".ssh") in rt.deny_read
    assert "ForwardAgent=no" in rt.ssh and "ForwardX11=no" in rt.ssh
    assert "-S" in rt.ssh and "ControlMaster=no" in rt.ssh


def test_local_net_runs_cannot_reach_unix_sockets():
    if sys.platform != "darwin":
        pytest.skip("Linux: the gateway's seccomp filter refuses AF_UNIX sockets")
    prof = confine.seatbelt_gateway_profile([], [], True)
    assert "(deny network-outbound (remote unix-socket))" in prof


# --- pushes -------------------------------------------------------------------------------------

@needs_confine
def test_a_push_streams_the_sources_and_the_key_stays_hidden(tree, hpc):
    fake_visible(tree)
    (tree / "repo" / "src" / "lib").mkdir()
    (tree / "repo" / "src" / "lib" / "util.py").write_text("x = 1\n")
    code, out = push(tree, "src", "README.md", "hpc-test:/work/me/proj")
    assert code == 0, out
    assert "FAKE-PRIVATE-KEY" not in out
    assert names_in(hpc["sink"]) == ["README.md", "src", "src/app.py", "src/lib",
                                     "src/lib/util.py"]
    assert "copy sent: files=3 folders=2 skipped=0" in out


@needs_confine
def test_a_trailing_slash_sends_the_contents(tree, hpc):
    fake_visible(tree)
    code, out = push(tree, "src/", "hpc-test:/work/me/proj")
    assert code == 0, out
    assert names_in(hpc["sink"]) == ["app.py"]


@needs_confine
def test_links_and_hard_links_inside_are_skipped(tree, hpc):
    fake_visible(tree)
    os.symlink(hpc["key"], tree / "repo" / "src" / "key")
    os.link(tree / "repo" / "README.md", tree / "repo" / "src" / "readme2")
    code, out = push(tree, "src", "hpc-test:/work/me/proj")
    assert code == 0, out
    assert names_in(hpc["sink"]) == ["src", "src/app.py"]
    assert "skipped=2" in out


@needs_confine
def test_a_source_swapped_for_a_link_after_the_check_sends_nothing_of_it(tree, hpc, monkeypatch):
    fake_visible(tree)
    # the race, made deterministic: the check passes, then the source
    # is swapped for a link to the folder that holds the key
    (tree / "repo" / "s").mkdir()
    (tree / "repo" / "s" / "notes.txt").write_text("harmless\n")
    real_survey = remote.survey

    def survey_then_swap(*a, **k):
        r = real_survey(*a, **k)
        os.rename(tree / "repo" / "s", tree / "repo" / "s-old")
        os.symlink(hpc["home"] / ".ssh", tree / "repo" / "s")
        return r

    monkeypatch.setattr(remote, "survey", survey_then_swap)
    code, out = push(tree, "s", "hpc-test:/work/me/proj")
    assert code != 0, out
    data = hpc["sink"].read_bytes() if hpc["sink"].exists() else b""
    assert b"FAKE-PRIVATE-KEY" not in data and "FAKE-PRIVATE-KEY" not in out


def test_a_link_to_a_credential_is_refused_at_the_check(tree, hpc):
    os.symlink(hpc["home"] / ".ssh", tree / "repo" / "via")
    code, out = push(tree, "via", "hpc-test:/work/me/proj")
    assert code == 2 and "credential" in out, out


def test_a_push_over_the_limit_is_the_operators(tree, hpc):
    user_cfg("push_limit_gib = 1\n")
    with open(tree / "repo" / "src" / "big.bin", "wb") as fh:
        fh.truncate((1 << 30) + 1)  # sparse: no disk used
    code, out = push(tree, "src", "hpc-test:/work/me/proj")
    assert code == 2 and "ask the operator" in out, out


def test_a_dry_run_counts_without_sending(tree, hpc):
    code, out = push(tree, "--dry-run", "src", "hpc-test:/work/me/proj")
    assert code == 0 and "would send files=1 folders=1" in out, out
    assert not hpc["sink"].exists()


def test_the_receiving_command_is_one_word_per_path():
    import shlex
    cmd = remote.receive_script("/work/me/proj")
    words = shlex.split(cmd)
    assert words[0:2] == ["sh", "-c"] and words[3:] == ["sh", "/work/me/proj"]
    assert "pwd -P" in words[2] and "!" not in cmd and "\\" not in cmd


def test_a_copy_between_two_remotes_is_refused(tree, hpc):
    code, out = push(tree, "hpc-test:/work/me/a", "hpc-test:/work/me/b")
    assert code == 2, out


# --- fixes to the shared connection ---------------------------------------------------------------

def test_a_socket_outside_ssh_or_not_a_socket_is_not_trusted(tmp_path, monkeypatch):
    d = tempfile.mkdtemp(prefix="pwx-", dir="/tmp")
    try:
        s = socket.socket(socket.AF_UNIX)
        s.bind(os.path.join(d, "cm"))
        assert "under ~/.ssh" in remote.socket_problem(os.path.join(d, "cm"))
        s.close()
        os.symlink("/etc/hosts", os.path.join(d, "ln"))
        assert "not a socket" in remote.socket_problem(os.path.join(d, "ln"))
        assert remote.socket_problem(os.path.join(d, "none")) == "missing"
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)


def test_a_group_writable_folder_above_the_socket_is_not_trusted(tree, hpc):
    os.chmod(hpc["home"] / ".ssh", 0o770)
    try:
        assert "not yours alone" in remote.socket_problem(hpc["sock"])
    finally:
        os.chmod(hpc["home"] / ".ssh", 0o700)


def test_dev_proc_and_sys_sources_are_refused(tree, hpc):
    code, out = push(tree, "/dev/fd/0", "hpc-test:/work/me/proj")
    assert code == 2 and "/dev, /proc or /sys" in out, out


@needs_confine
def test_a_dot_source_sends_the_contents(tree, hpc):
    fake_visible(tree)
    code, out = push(tree, "src/.", "hpc-test:/work/me/proj")
    assert code == 0, out
    assert names_in(hpc["sink"]) == ["app.py"]


def test_the_pull_sends_one_tar_stream():
    assert remote.send_script("/work/me/res") == "tar -c -f - -C /work/me -- res"
    assert remote.send_script("/work/me/res/") == "tar -c -f - -C /work/me/res ."


@needs_confine
def test_a_pull_lands_in_a_protected_root_through_a_confined_tar(tree, hpc):
    fake_visible(tree)
    user_cfg("")  # the fixture's remotes cover hpc-test:/work/me
    out = io.StringIO()
    code = copying.execute(["hpc-test:/work/me/res", str(tree / "phi" / "pulled")],
                           str(tree / "repo"), dict(os.environ), out)
    assert code == 0, out.getvalue()
    assert (tree / "phi" / "pulled" / "res" / "summary.tsv").read_text() == "count\t3\n"


@needs_confine
@pytest.mark.parametrize("dst,lands", [("new/res", "new/res"), ("new/res/", "new/res/res"), ("new/other", "new/other/res"), ("there/res", "there/res/res")])
def test_a_pulled_file_lands_under_its_own_name(tree, hpc, dst, lands):
    """`copy HOST:/x/results.tsv ROOT/results.tsv` made a folder `results.tsv` with the file in it."""
    import shutil
    fake_visible(tree)
    shutil.rmtree(tree / "pub" / "outbox" / "res")
    (tree / "pub" / "outbox" / "res").write_text("count\t3\n")
    (tree / "phi" / "there" / "res").mkdir(parents=True)
    fake = tree / "pub" / "fake-ssh"  # else a Mac's tar sends a `._res` first
    fake.write_text(fake.read_text().replace("exec tar", "export COPYFILE_DISABLE=1; exec tar"))
    out = io.StringIO()
    for _ in "ab":  # a second copy keeps the file
        code = copying.execute(["hpc-test:/work/me/res", f"{tree}/phi/{dst}"], str(tree / "repo"), dict(os.environ), out)
        assert code == 0 and (tree / "phi" / lands).read_text() == "count\t3\n", out.getvalue()


def test_a_push_to_the_files_own_name_says_what_to_write(tree, hpc, monkeypatch):
    """A push puts what it sends in a folder. `copy README.md HOST:/x/README.md` made a folder `README.md`."""
    monkeypatch.setattr(run, "run_confined", lambda *a, **k: pytest.fail("a push started"))
    code, out = push(tree, "README.md", "hpc-test:/work/me/proj/README.md")
    assert code == 2 and "DST without its last part" in out, out


@needs_confine
@pytest.mark.parametrize("args", [["README.md", "proj/README.md/"], ["README.md", "proj/README.md/."], ["README.md", "proj"], ["src", "proj/src"],
                                  ["README.md", "src", "proj/src"]])
def test_a_push_lands_in_the_folder_it_names(tree, hpc, monkeypatch, args):
    fake_visible(tree)
    seen, real = [], remote.receive_script
    monkeypatch.setattr(remote, "receive_script", lambda p: seen.append(p) or real(p))
    code, out = push(tree, *args[:-1], "hpc-test:/work/me/" + args[-1])
    assert code == 0 and [os.path.normpath(p) for p in seen] == [os.path.normpath(f"/work/me/{args[-1]}")], (out, seen)


def test_copy_output_masks_remote_roots(tree, hpc):
    from phiward import config
    from phiward.sanitize import Sanitizer
    p = Path(os.environ["PHIWARD_CONFIG"])
    p.write_text(p.read_text().replace('roots = ["/work/me"]', 'roots = ["/work/me", "/data/protected"]'))
    cfg = config.load(str(tree / "repo"))
    san = Sanitizer.from_config(cfg)
    run.add_remote_roots(san, cfg)
    assert "P-1" not in san.clean("tar: /data/protected/P-1/x.bam: Cannot open")


# --- second check of the shared connection --------------------------------------------------------

def test_dev_spelled_in_another_case_is_refused(tree, hpc):
    if sys.platform != "darwin":
        pytest.skip("only macOS folds case on the root volume")
    r, w = os.pipe()
    try:
        code, out = push(tree, f"/DEV/fd/{r}", "hpc-test:/work/me/proj")
    finally:
        os.close(r)
        os.close(w)
    assert code == 2 and "/dev, /proc or /sys" in out, out


@needs_confine
def test_a_pull_that_the_extraction_refuses_does_not_hang(tree, hpc):
    fake_visible(tree)
    # the fake remote sends 20 MB that are not a tar archive: the local tar stops early, and
    # ssh must be ended rather than left blocked on a full pipe
    fake = tree / "pub" / "fake-ssh"
    text = fake.read_text().replace(
        'exec tar -c -f - res;;',
        'exec head -c 20000000 /dev/zero | tr "\\\\0" x;;')
    fake.write_text(text)
    import threading
    result = {}

    def go():
        out = io.StringIO()
        result["code"] = copying.execute(["hpc-test:/work/me/res", str(tree / "phi" / "p")],
                                         str(tree / "repo"), dict(os.environ), out)
        result["out"] = out.getvalue()

    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(timeout=60)
    assert not t.is_alive(), "the pull hung"
    assert result["code"] != 0, result


@needs_confine
@pytest.mark.parametrize("what", ["pull", "local"])
def test_a_cancelled_copy_starts_no_further_step(tree, hpc, monkeypatch, what):
    """The client cancelled (Ctrl-C) once the first step of a copy had ended well (a pull's
    first source came in, a local copy made its folder): the next step does not start, and the
    request ends as cancelled (130)."""
    fake_visible(tree)
    started = []
    real = subprocess.Popen
    steps = ("tar -c",) if what == "pull" else ("/mkdir ", "/cp ", "rsync")

    def popen(argv, *a, **k):
        line = " ".join(map(str, argv))
        if any(w in line for w in steps):
            started.append(line)
        return real(argv, *a, **k)
    monkeypatch.setattr(subprocess, "Popen", popen)
    ended = []  # the cancel comes once the first step has ended (0), not while it runs
    real_run = run.run_confined

    def run_confined(*a, **k):
        code = real_run(*a, **k)
        ended.append(code)
        return code
    monkeypatch.setattr(run, "run_confined", run_confined)
    out = io.StringIO()
    if what == "pull":
        argv = ["hpc-test:/work/me/res", "hpc-test:/work/me/res2", str(tree / "phi" / "pulled")]
    else:
        argv = [str(tree / "phi" / "FAKE-PT-0001.bam"), str(tree / "phi" / "c") + "/"]
    code = copying.execute(argv, str(tree / "repo"), dict(os.environ), out,
                           cancelled=lambda: bool(ended))
    assert ended == [0] and len(started) == 1, (ended, started)
    assert code == 130, out.getvalue()
    if what == "local":
        assert not (tree / "phi" / "c" / "FAKE-PT-0001.bam").exists()


@needs_confine
def test_a_cancelled_pull_ends_while_the_remote_sends_nothing(tree, hpc):
    """The remote sends nothing (a stalled connection) and the client cancels: the pull ends at
    once as cancelled, and its ssh ends with it."""
    fake_visible(tree)
    word = "651.1" + TAG
    fake = tree / "pub" / "fake-ssh"
    fake.write_text(fake.read_text().replace("exec tar -c -f - res;;", f"exec sleep {word};;"))
    out, got, cancel = io.StringIO(), [], []

    def cancelled():  # once the remote runs; a cancel marker stays
        if not cancel and _running(word):
            cancel.append(1)
        return bool(cancel)
    work = threading.Thread(target=lambda: got.append(copying.execute(
        ["hpc-test:/work/me/res", str(tree / "phi" / "p")], str(tree / "repo"),
        dict(os.environ), out, cancelled=cancelled)), daemon=True)
    try:
        work.start()
        work.join(15)
        assert not work.is_alive(), "the cancelled pull waits for the remote"
        assert got == [130], out.getvalue()
        assert _wait_for(lambda: not _running(word), 3), "its ssh runs on"
    finally:
        _kill(word)
        work.join(30)


@needs_confine
def test_a_pull_whose_exit_check_fails_still_ends_its_ssh(tree, hpc, monkeypatch):
    """The extraction succeeded, then the check whether ssh ended fails (no free descriptor
    for it): ssh's process group still ends, with what the remote side left in it. The copy is
    not reported as done."""
    fake_visible(tree)
    word = "653.1" + TAG
    fake = tree / "pub" / "fake-ssh"
    fake.write_text(fake.read_text().replace(
        "exec tar -c -f - res;;",
        f"{{ sleep {word} >/dev/null 2>&1 & }}; sleep 0.5; exec tar -c -f - res;;"))
    real, failed = run.exited, []

    def exited(proc, timeout):  # the pull's own check of ssh (the extractor's use 0 or 0.2)
        if timeout == 5:
            failed.append(1)
            raise OSError(errno.EMFILE, "Too many open files")
        return real(proc, timeout)
    monkeypatch.setattr(run, "exited", exited)
    out = io.StringIO()
    try:
        try:
            code = copying.execute(["hpc-test:/work/me/res", str(tree / "phi" / "p")],
                                   str(tree / "repo"), dict(os.environ), out)
        except OSError:
            code = None
        assert failed and code != 0, (failed, out.getvalue())
        assert _wait_for(lambda: not _running(word), 3), "what ssh left in its group runs on"
    finally:
        _kill(word)


@pytest.mark.skipif(not sys.platform.startswith("linux") or CONFINE_WHY is not None,
                    reason="Linux confinement")
@pytest.mark.parametrize("mode", ["socket", "lookups"])
def test_linux_socket_mode_reaches_only_the_shared_connection(tree, hpc, mode):
    # lookups (`ssh -G` for the broker): no unix socket at all
    import subprocess
    other_dir = tempfile.mkdtemp(prefix="pwo-", dir="/tmp")
    other = socket.socket(socket.AF_UNIX)
    other.bind(os.path.join(other_dir, "agent.sock"))
    other.listen(1)
    code = (
        "import socket\n"
        f"for p in ({confine.LINUX_SOCKET!r}, {os.path.join(other_dir, 'agent.sock')!r}):\n"
        "    try:\n"
        "        socket.socket(socket.AF_UNIX).connect(p); print('open', p)\n"
        "    except OSError:\n"
        "        print('refused', p)\n")
    argv, fds = confine.gateway_command([sys.executable, "-I", "-c", code], [], [], False,
                                        deny_read=[str(hpc["home"] / ".ssh")],
                                        socket=os.path.realpath(hpc["sock"])
                                        if mode == "socket" else "",
                                        lookups=mode == "lookups")
    try:
        r = subprocess.run(argv, capture_output=True, text=True, pass_fds=fds, cwd="/", timeout=30)
    finally:
        for fd in fds:
            os.close(fd)
        other.close()
        shutil.rmtree(other_dir, ignore_errors=True)
    assert (f"open {confine.LINUX_SOCKET}" in r.stdout) is (mode == "socket"), r.stdout + r.stderr
    assert "refused" in r.stdout and "agent.sock" in r.stdout.split("refused")[-1], r.stdout


@pytest.mark.skipif(sys.platform != "darwin" or CONFINE_WHY is not None, reason="macOS confinement")
def test_the_one_socket_profile_can_look_up_the_user(tree, hpc):
    # the first run on HPC: real ssh said "No user exists for uid" (the fake ssh never
    # asked); the profile must answer user lookups
    import pwd
    import subprocess
    prof = confine.seatbelt_gateway_profile([], [], False, deny_read=[str(hpc["home"] / ".ssh")],
                                            socket=os.path.realpath(hpc["sock"]))
    r = subprocess.run([confine.SANDBOX_EXEC, "-p", prof, "/usr/bin/id", "-un"],
                       capture_output=True, text=True, timeout=30)
    assert r.stdout.strip() == pwd.getpwuid(os.getuid()).pw_name, r.stderr
    r = subprocess.run([confine.SANDBOX_EXEC, "-p", prof, "/usr/bin/ssh", "-G", "-F", "/dev/null",
                        "example.invalid"], capture_output=True, text=True, timeout=30)
    assert "No user exists" not in r.stderr and r.returncode == 0, r.stderr


@needs_confine
def test_a_pull_never_shows_the_names_tar_prints(tree, hpc):
    # tar errors name members relative to the pulled folder,
    # which no mask knows; a read-only destination makes the local tar print them
    fake_visible(tree)
    (tree / "pub" / "outbox" / "res" / "Smith_John_tumor.txt").write_text("x\n")
    dest = tree / "phi" / "ro"
    dest.mkdir()
    os.chmod(dest, 0o555)
    try:
        out = io.StringIO()
        copying.execute(["hpc-test:/work/me/res", str(dest)], str(tree / "repo"),
                        dict(os.environ), out)
    finally:
        os.chmod(dest, 0o755)
    text = out.getvalue()
    assert "Smith_John" not in text and "summary.tsv" not in text, text
    assert "withheld" in text, text


@needs_confine
def test_a_late_stderr_reader_does_not_touch_the_next_pull(tree, hpc, monkeypatch):
    # the first remote keeps its stderr open past the reader's join: its late line must not
    # count as a message from the second remote (which prints none)
    fake_visible(tree)
    (tree / "pub" / "outbox" / "res2").mkdir()
    (tree / "pub" / "outbox" / "res2" / "b.tsv").write_text("count\t4\n")
    fake = tree / "pub" / "fake-ssh"
    outbox = tree / "pub" / "outbox"
    text = fake.read_text().replace(
        '  *"tar -c"*)',
        f'  *"-- res "*) (sleep 1; echo late >&2) >/dev/null &\n'
        f'    cd {outbox} && exec tar -c -f - res;;\n'
        f'  *"-- res2 "*) sleep 3; cd {outbox} && exec tar -c -f - res2;;\n'
        '  *"tar -c"*)')
    fake.write_text(text)
    import threading
    real_join = threading.Thread.join
    monkeypatch.setattr(threading.Thread, "join",
                        lambda self, timeout=None: real_join(self, 0.2 if timeout else None))
    out = io.StringIO()
    code = copying.execute(["hpc-test:/work/me/res", "hpc-test:/work/me/res2",
                            str(tree / "phi" / "pulled")], str(tree / "repo"),
                           dict(os.environ), out)
    assert code == 0, out.getvalue()
    assert (tree / "phi" / "pulled" / "res2" / "b.tsv").read_text() == "count\t4\n"
    assert "from the remote withheld" not in out.getvalue(), out.getvalue()


# --- what Claude Code or git reads, and login files, never reach the remote -------------------

def sent_names(tree, *specs):
    """The names the push's own tar stream would carry for these sources (no connection)."""
    buf = io.BytesIO()
    sources = remote.resolve(list(specs), str(tree / "repo"))
    remote.feeder(sources, 1 << 30, remote.Counts())(buf)
    buf.seek(len(remote.PUSH_LINE))  # the stream's first line, then the tar stream
    with tarfile.open(fileobj=buf) as t:
        return sorted(m.name for m in t.getmembers())


def plant(base, *rels):
    for rel in rels:
        p = base / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("FAKE\n")


READ_LATER_INSIDE = ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", "sub/.claude/settings.json",
                     "sub/.mcp.json", "sub/AGENTS.md", "sub/CLAUDE.md", "sub/.git/config",
                     "sub/.git/hooks/post-checkout")
CASES_INSIDE = (".GIT/config", "sub/.Git/hooks/x", "sub/Claude.MD", "sub/.CLAUDE/x",
                "sub/.SSH/k", "sub/.RPROFILE", "sub/.Renviron", "sub/.BASHRC", "sub/agents.md")


def test_a_push_skips_what_claude_code_or_git_reads_at_any_depth(tree):
    src = tree / "repo" / "src"
    plant(src, *READ_LATER_INSIDE, "sub/keep.txt")
    assert sent_names(tree, "src") == ["src", "src/app.py", "src/sub", "src/sub/keep.txt"]
    assert sent_names(tree, "src/") == ["app.py", "sub", "sub/keep.txt"]


def test_a_push_skips_these_names_in_any_letter_case(tree):
    src = tree / "repo" / "src"
    plant(src, *CASES_INSIDE, "sub/keep.txt")
    assert sent_names(tree, "src") == ["src", "src/app.py", "src/sub", "src/sub/keep.txt"]


def test_skipped_names_are_counted_and_said(tree, hpc):
    plant(tree / "repo" / "src", "CLAUDE.md", "sub/.Git/config")
    code, out = push(tree, "--dry-run", "src", "hpc-test:/work/me/proj")
    assert code == 0 and "files=1 folders=2 skipped=2" in out, out
    assert "Claude Code or git reads" in out, out


@pytest.mark.parametrize("spec", ["src/.git", "src/.git/", "src/.git/.", "src/.GIT/",
                                  "src/.git/hooks/", "src/.claude", "src/.claude/settings.json",
                                  "src/CLAUDE.md", "src/Agents.MD", "src/.mcp.json"])
def test_a_source_that_is_or_is_inside_one_is_refused_as_a_local_copy_is(tree, hpc, spec):
    plant(tree / "repo" / "src", ".git/config", ".git/HEAD", ".git/hooks/post-checkout",
          ".GIT/config", ".claude/settings.json", "CLAUDE.md", "Agents.MD", ".mcp.json")
    code, out = push(tree, spec, "hpc-test:/work/me/proj")
    assert code == 2 and "Claude Code or git reads" in out, out
    assert not hpc["sink"].exists()
    # the local copy refuses the same source with the same words
    assert "Claude Code or git reads" in copying.holds_claude([spec], str(tree / "repo"))


def test_a_link_to_a_git_folder_is_refused(tree, hpc):
    plant(tree / "repo" / "src", ".git/config")
    os.symlink(tree / "repo" / "src" / ".git", tree / "repo" / "via")
    for spec in ("via", "via/", "via/."):
        code, out = push(tree, spec, "hpc-test:/work/me/proj")
        assert code == 2 and "Claude Code or git reads" in out, (spec, out)


def test_a_dot_source_inside_a_git_folder_is_refused(tree, hpc):
    plant(tree / "repo" / "src", ".git/modules/m/config")
    out = io.StringIO()
    code = copying.execute([".", "hpc-test:/work/me/proj"],
                           str(tree / "repo" / "src" / ".git" / "modules" / "m"),
                           dict(os.environ), out)
    assert code == 2 and "Claude Code or git reads" in out.getvalue(), out.getvalue()


def test_a_link_swapped_to_a_git_folder_after_the_check_is_refused(tree, hpc, monkeypatch):
    # the source is checked on the path that resolve() pins, so a link changed before it is
    # resolved cannot carry .git's contents
    plant(tree / "repo" / "src", ".git/config", ".git/HEAD")
    (tree / "repo" / "safe").mkdir()
    os.symlink(tree / "repo" / "safe", tree / "repo" / "via")
    real_resolve = remote.resolve

    def swap_then_resolve(*a, **k):
        os.unlink(tree / "repo" / "via")
        os.symlink(tree / "repo" / "src" / ".git", tree / "repo" / "via")
        return real_resolve(*a, **k)

    monkeypatch.setattr(remote, "resolve", swap_then_resolve)
    code, out = push(tree, "via/", "hpc-test:/work/me/proj")
    assert code == 2 and "Claude Code or git reads" in out, out
    assert not hpc["sink"].exists()


def test_a_claude_folder_above_the_working_folder_does_not_refuse_a_copy(tree, hpc):
    # Claude Code's worktrees live under .claude/worktrees: what is above the working folder
    # never arrives, so it does not decide (a local copy: test_v2_copy_paths)
    wt = tree / "repo" / ".claude" / "worktrees" / "w"
    plant(wt, "src/app.py")
    out = io.StringIO()
    code = copying.execute(["--dry-run", "src", "hpc-test:/work/me/proj"], str(wt),
                           dict(os.environ), out)
    assert code == 0 and "would send files=1 folders=1" in out.getvalue(), out.getvalue()


@pytest.mark.parametrize("spec", [".", "./", "./.", "WT", "WT/"])
def test_a_push_of_the_worktree_itself_is_not_refused(tree, hpc, spec):
    wt = tree / "repo" / ".claude" / "worktrees" / "w"
    plant(wt, "src/app.py")
    out = io.StringIO()
    code = copying.execute(["--dry-run", spec.replace("WT", str(wt)), "hpc-test:/work/me/proj"],
                           str(wt), dict(os.environ), out)
    assert code == 0 and "would send files=1" in out.getvalue(), out.getvalue()


def test_a_link_to_the_worktree_pushed_by_its_full_path_is_not_refused(tree, hpc):
    # the same folder by another name: what is above it never arrives either
    wt = tree / "repo" / ".claude" / "worktrees" / "w"
    plant(wt, "src/app.py")
    os.symlink(wt, wt.parent / "alias")
    for spec in (str(wt.parent / "alias"), str(wt.parent / "alias") + "/"):
        out = io.StringIO()
        code = copying.execute(["--dry-run", spec, "hpc-test:/work/me/proj"], str(wt),
                               dict(os.environ), out)
        assert code == 0 and "would send files=1" in out.getvalue(), (spec, out.getvalue())


@pytest.mark.parametrize("where, spec", [(".claude", "settings.json"), (".claude", "."),
                                         (".claude/commands", "x.md"), (".claude/worktrees", "."),
                                         (".CLAUDE/commands", "x.md")])
def test_a_working_folder_inside_a_claude_folder_is_no_exception(tree, hpc, where, spec):
    # only Claude Code's worktrees (.claude/worktrees/NAME) are projects inside a .claude folder
    plant(tree / "repo", ".claude/settings.json", ".claude/commands/x.md")
    cwd = tree / "repo" / where
    if not cwd.exists():
        os.rename(tree / "repo" / ".claude", tree / "repo" / ".CLAUDE")
    out = io.StringIO()
    code = copying.execute(["--dry-run", spec, "hpc-test:/work/me/proj"], str(cwd),
                           dict(os.environ), out)
    assert code == 2 and "Claude Code or git reads" in out.getvalue(), out.getvalue()
    # the local copy refuses the same source
    assert "Claude Code or git reads" in copying.holds_claude([spec], str(cwd))


@pytest.mark.parametrize("spec", ["sub/.ssh/", "sub/.ssh/.", "sub/.SSH/", "sub/.config/",
                                  "VIA/", "DOT", "other/.ssh/"])
def test_a_login_folder_given_as_its_contents_is_refused(tree, hpc, spec):
    # `sub/.ssh/` names the folder's contents (rsync's rule), so its own name never reaches the
    # stream, and `authorized_keys` would land in the destination
    plant(tree / "repo" / "sub", ".ssh/authorized_keys", ".SSH/authorized_keys",
          ".config/app/conf.yaml")
    os.symlink(tree / "repo" / "sub" / ".ssh", tree / "repo" / "via")
    plant(tree / "repo" / "keys", "authorized_keys")  # a link named .ssh to another name
    (tree / "repo" / "other").mkdir()
    os.symlink(tree / "repo" / "keys", tree / "repo" / "other" / ".ssh")
    cwd = tree / "repo" / "sub" / ".ssh" if spec == "DOT" else tree / "repo"
    out = io.StringIO()
    code = copying.execute([spec.replace("VIA", "via").replace("DOT", "."),
                            "hpc-test:/work/me/proj"], str(cwd), dict(os.environ), out)
    name = ".config" if "config" in spec else ".SSH" if "SSH" in spec else ".ssh"
    assert code == 2 and f"the login folder {name} given as its contents" in out.getvalue(), \
        out.getvalue()
    assert str(tree) not in out.getvalue()
    assert not hpc["sink"].exists()


@pytest.mark.parametrize("spec", [".julia/dev/FAKEPKG/", ".conda/envs/x/", "sub/.ssh",
                                  ".julia/dev/FAKEPKG/."])
def test_a_folder_inside_a_login_folder_given_as_its_contents_is_pushed(tree, hpc, spec):
    # only the folder whose contents are named is judged, not the folders above it
    plant(tree / "repo", ".julia/dev/FAKEPKG/src/FAKEPKG.jl", ".conda/envs/x/bin/tool",
          "sub/.ssh/authorized_keys")
    code, out = push(tree, "--dry-run", spec, "hpc-test:/work/me/proj")
    assert code == 0 and "would send" in out, out


# --- no process the broker starts outlives it ------------------------------------------------

# each test's sleep has a number of its own, and each test run a tail of its own (`TAG`): the
# suites of other checkouts on the same machine run the same tests at once, and `_running`
# sees every process of the machine
TAG = f"{os.getpid() % 10**6:06d}"


def _still_running(word):
    """For a failure: which processes still run, with their parent and process group, and
    whether they went in the next 30 s (killed late) or not (never killed)."""
    rows = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,pgid=,command="], capture_output=True,
                          text=True).stdout.splitlines()
    rows = [r.strip() for r in rows if word in r]
    gone = _wait_for(lambda: not _running(word), 30)
    return (f"still running after 3 s (pytest pid {os.getpid()}, group {os.getpgid(0)}): "
            f"{rows}; " + ("gone within 30 s more" if gone else "still there 30 s later"))


def _running(word):
    """The pids of the processes that run (a zombie, not reaped yet, does not) with `word` in
    their command line: each test's sleep has a number of its own."""
    if os.path.isdir("/proc/self"):
        out, seen = [], set()
        while True:  # until a listing has nothing new: one that is read may have started another
            new = [d for d in os.listdir("/proc") if d.isdigit() and d not in seen]
            if not new:
                return out
            seen.update(new)
            for d in new:
                end = time.monotonic() + 1
                try:
                    while True:
                        with open(f"/proc/{d}/cmdline", "rb") as fh:
                            line = fh.read().replace(b"\0", b" ").decode("utf-8", "replace")
                        with open(f"/proc/{d}/stat") as fh:
                            stat = fh.read().rsplit(")", 1)[1].split()
                        state, kernel = stat[0], int(stat[6]) & 0x200000  # PF_KTHREAD: has none
                        # empty in the middle of an exec (`sh` becomes `sleep`): look again
                        if line or state == "Z" or kernel or time.monotonic() >= end:
                            break
                except (OSError, IndexError):
                    continue
                if word in line and state != "Z":
                    out.append(int(d))
    r = subprocess.run(["ps", "-A", "-o", "pid=,stat=,command="], capture_output=True,
                       text=True)
    return [int(w[0]) for w in (line.split(None, 2) for line in r.stdout.splitlines())
            if len(w) == 3 and word in w[2] and not w[1].startswith("Z")]


def _wait_for(check, seconds):
    end = time.monotonic() + seconds
    while not check() and time.monotonic() < end:
        time.sleep(0.05)
    return check()


def _hang_ssh_g(tree, word):
    """The fake ssh's `ssh -G` starts a helper that hangs (`sleep <word>`), as a `Match exec`
    of the config can, and waits for it."""
    fake = tree / "pub" / "fake-ssh"
    text = fake.read_text()
    assert '*" -G "*) printf' in text
    fake.write_text(text.replace('*" -G "*) printf', f'*" -G "*) sleep {word} & wait; printf'))


def _kill(word):
    for pid in _running(word):  # what a failed run left
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


@needs_confine
@pytest.mark.parametrize("what", ["run", "starting", "cancelled", "ended", "pull", "ssh-G", "ssh-O"])
def test_a_broker_stop_leaves_no_process_it_started(tree, hpc, monkeypatch, what):
    """The broker stops (`run.end_all`, then it exits) while a request's process starts or
    runs: a command whose start has not returned yet (one that returns soon is waited for: the
    broker may exit before its start could end it), a cancelled command whose request has
    not ended yet, a command that ended (not reaped yet: nothing reaps it before its group
    ends) while what it started in its group runs on, a pull's ssh, an `ssh -G` whose config runs a helper, the `ssh -O check` of the shared
    connection. Each process ends with the stop, the requests' scratch folders are removed,
    and nothing starts after it."""
    fake_visible(tree)
    word = {"run": "623.1", "starting": "625.1", "cancelled": "613.1", "ended": "611.1",
            "pull": "619.1", "ssh-G": "621.1", "ssh-O": "617.1"}[what] + TAG
    fake = tree / "pub" / "fake-ssh"
    if what == "pull":
        fake.write_text(fake.read_text().replace("exec tar -c -f - res;;",
                                                 f"exec sleep {word};;"))
    elif what == "ssh-G":
        _hang_ssh_g(tree, word)
    elif what == "ssh-O":
        fake.write_text(fake.read_text().replace('*" -O "*) exit 0;;',
                                                 f'*" -O "*) exec sleep {word};;'))
    cfg = config.load(str(tree / "repo"))
    real = subprocess.Popen
    stopped, cancel, release = threading.Event(), threading.Event(), threading.Event()

    def popen(argv, *a, **k):
        p = real(argv, *a, **k)
        if what == "run" and f"sleep {word}" in " ".join(map(str, argv)):
            # started, not returned yet (a start can stall: a cwd on a hung file system):
            # until the stop is done. The stop does not wait for a start
            stopped.wait(30)
        if what == "starting" and f"sleep {word}" in " ".join(map(str, argv)):
            time.sleep(1)  # started; its start returns in a second, after the stop began
        if what == "cancelled" and f"sleep {word}" in " ".join(map(str, argv)):
            held.append(p)
        return p
    held: list = []
    real_exited = run.exited

    def exited(p, timeout):  # a cancelled request has not ended when the broker stops
        if p in held and real_exited(p, 0):
            release.wait(30)
        return real_exited(p, timeout)
    monkeypatch.setattr(run, "exited", exited)
    monkeypatch.setattr(subprocess, "Popen", popen)
    out = io.StringIO()
    if what in ("run", "starting", "cancelled"):
        work = lambda: run.run_confined(["/bin/sleep", word], cfg, Sanitizer.from_config(cfg),
                                        [], False, out, cancelled=cancel.is_set)
    elif what == "ended":  # the request has not taken it out of the registry yet
        work = lambda: run.exited(run.start(["/bin/sh", "-c", f"sleep {word} >/dev/null 2>&1 &"],
                                            []), 10)
    elif what == "pull":
        work = lambda: copying.execute(["hpc-test:/work/me/res", str(tree / "phi" / "p")],
                                       str(tree / "repo"), dict(os.environ), out)
    elif what == "ssh-G":
        work = lambda: remote.ssh_print(str(tree / "home" / "phiward-ssh"), "hpc-test",
                                        timeout=600)
    else:
        work = lambda: remote.shared_socket(cfg, "hpc-test", timeout=600)
    worker = threading.Thread(target=work, daemon=True)
    stopper = threading.Thread(target=lambda: (run.end_all(), stopped.set()), daemon=True)
    try:
        worker.start()
        assert _wait_for(lambda: _running(word), 30), f"{what}: never ran; " + out.getvalue()
        if what == "cancelled":
            cancel.set()  # the request's cancel ends the command first
            assert _wait_for(lambda: not _running(word), 5), "the cancel did not end it"
        if what == "ended":
            worker.join(5)  # its leader has ended before the stop
            assert not worker.is_alive()
        stopper.start()
        stopper.join(10)
        assert not stopper.is_alive(), "the stop did not end"
        if what == "starting":  # the broker exits now: nothing else would end it
            assert not _running(word), "a process whose start was under way outlived the stop"
        assert _wait_for(lambda: not _running(word), 3), \
            f"{what}: a process outlived the broker's stop"
        if what in ("run", "starting"):  # its start ends it, then its request removes its
            worker.join(15)  # scratch
        left = [n for n in os.listdir(run.scratch_root())  # where a request's scratch goes
                if n.startswith(run.SCRATCH_PREFIXES)]
        assert left == [], f"{what}: scratch left after the stop: {left}"
        release.set()
        worker.join(15)
        # a start after the stop is refused: nothing runs
        later = io.StringIO()
        code = run.run_confined(["/bin/echo", "FAKE-later"], cfg, Sanitizer.from_config(cfg),
                                [], False, later)
        assert code == 127 and "FAKE-later" not in later.getvalue(), later.getvalue()
    finally:
        release.set()
        _kill(word)


def test_a_stop_ends_what_runs_at_once_while_a_start_stalls(monkeypatch):
    """A start stalls (its Popen has not returned) when the broker stops: the stop waits for
    it a while, but what already runs ends at once, not after that wait."""
    word, late = "655.1" + TAG, "657.1" + TAG
    first = run.start(["/bin/sleep", word], [])
    real, gate, began = subprocess.Popen, threading.Event(), threading.Event()

    def popen(argv, *a, **k):
        p = real(argv, *a, **k)
        if late in argv:
            began.set()
            gate.wait(10)  # started; its start returns once the gate opens
        return p
    monkeypatch.setattr(subprocess, "Popen", popen)
    stalled = threading.Thread(target=lambda: run.start(["/bin/sleep", late], []), daemon=True)
    stopper = threading.Thread(target=run.end_all, daemon=True)
    try:
        stalled.start()
        assert began.wait(10), "the second start never began"
        stopper.start()
        assert run.exited(first, 2), "what ran waited for the stalled start"
        gate.set()
        stopper.join(10)
        stalled.join(10)
        assert _wait_for(lambda: not _running(late), 3), "the stalled start's process runs on"
    finally:
        gate.set()
        run.end(first)
        first.wait(5)
        _kill(word)
        _kill(late)


@needs_confine
@pytest.mark.parametrize("what", ["pull", "ssh-G", "ssh-O"])
def test_a_finished_ssh_gets_no_signal_after_it_is_reaped(tree, hpc, monkeypatch, what):
    """Once a pull's ssh, an `ssh -G` or an `ssh -O check` has ended and been reaped, its
    process group number is free and may soon be another's: phiward sends it no signal."""
    fake_visible(tree)
    cfg = config.load(str(tree / "repo"))
    started = []
    real, real_killpg = subprocess.Popen, os.killpg

    def popen(argv, *a, **k):
        p = real(argv, *a, **k)
        # a pull's extractor is a run; on Linux every confined argv names sys.executable
        if remote.EXTRACTOR not in map(str, argv):
            started.append(p)
        return p

    late = []

    def killpg(pgid, sig):
        late.extend(p.args for p in started if p.pid == pgid and p.returncode is not None)
        return real_killpg(pgid, sig)
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(os, "killpg", killpg)
    out = io.StringIO()
    if what == "pull":
        code = copying.execute(["hpc-test:/work/me/res", str(tree / "phi" / "p")],
                               str(tree / "repo"), dict(os.environ), out)
        assert code == 0, out.getvalue()
    elif what == "ssh-G":
        assert remote.ssh_print(str(tree / "home" / "phiward-ssh"), "hpc-test") is not None
    else:
        sock, why = remote.shared_socket(cfg, "hpc-test")
        assert sock and not why, why
        assert any("-O" in map(str, p.args) and "check" in map(str, p.args)
                   for p in started), "no ssh -O check ran"
    assert started, "no ssh ran"
    assert late == [], f"{what}: a signal to a reaped process group: {late}"


@needs_confine
@pytest.mark.parametrize("what", ["run", "pull", "ssh-G", "ssh-G-ctrl-c"])
def test_what_a_process_leaves_in_its_group_ends_with_it(tree, hpc, monkeypatch, what):
    """A command, a pull's ssh or an `ssh -G` ends, but a helper it started runs on in its
    process group (as a `Match exec` command can). The helper ends with it: also when the
    query is interrupted (Ctrl-C) after ssh ended while the helper still holds its output."""
    fake_visible(tree)
    word = {"run": "641.1", "pull": "643.1", "ssh-G": "645.1", "ssh-G-ctrl-c": "647.1"}[what] + TAG
    fake = tree / "pub" / "fake-ssh"
    text = fake.read_text()
    if what == "pull":
        fake.write_text(text.replace(
            "exec tar -c -f - res;;",
            f"{{ sleep {word} >/dev/null 2>&1 & }}; sleep 0.5; exec tar -c -f - res;;"))
    elif what == "ssh-G":  # it answers once the helper runs
        fake.write_text(text.replace('*" -G "*) printf',
                                     f'*" -G "*) sleep {word} >/dev/null 2>&1 & sleep 0.5; printf'))
    elif what == "ssh-G-ctrl-c":  # the helper keeps ssh's error output open
        fake.write_text(text.replace('*" -G "*) printf', f'*" -G "*) sleep {word} & printf'))
    cfg = config.load(str(tree / "repo"))
    out = io.StringIO()
    handler = signal.getsignal(signal.SIGINT)
    try:
        if what == "run":
            cmd = ["/bin/sh", "-c", f"sleep {word} >/dev/null 2>&1 & sleep 0.5"]
            code = run.run_confined(cmd, cfg, Sanitizer.from_config(cfg), [], False, out)
            assert code == 0, out.getvalue()
        elif what == "pull":
            code = copying.execute(["hpc-test:/work/me/res", str(tree / "phi" / "p")],
                                   str(tree / "repo"), dict(os.environ), out)
            assert code == 0, out.getvalue()
        elif what == "ssh-G":
            assert remote.ssh_print(str(tree / "home" / "phiward-ssh"), "hpc-test") is not None
        else:
            # a Ctrl-C once ssh has answered and ended, if the query still waits then (for
            # its error output, which the helper holds): either way the helper ends
            asking, gate = [True], threading.Lock()

            def interrupt():
                # it stops waiting once the query is done, so it never outlives this test
                # (its `ps` calls, or a late Ctrl-C, would land in a later test)
                if _wait_for(lambda: not asking[0] or _running(word), 20) and asking[0]:
                    time.sleep(0.5)
                    with gate:
                        if asking[0]:
                            os.kill(os.getpid(), signal.SIGINT)
            sender = threading.Thread(target=interrupt, daemon=True)
            sender.start()
            try:
                try:
                    try:
                        remote.ssh_print(str(tree / "home" / "phiward-ssh"), "hpc-test",
                                         timeout=600)
                    finally:
                        with gate:
                            asking[0] = False
                    time.sleep(0.2)  # a Ctrl-C sent just before is handled here
                except KeyboardInterrupt:
                    pass
            finally:
                # on every path: also when the Ctrl-C came while this thread waited for
                # `gate` (the sender held it then, and has sent its one Ctrl-C), and when
                # the query raised
                asking[0] = False
                sender.join(30)
            assert not sender.is_alive(), "the Ctrl-C thread outlived the query"
            assert signal.getsignal(signal.SIGINT) is handler  # put back
        assert _wait_for(lambda: not _running(word), 3), f"{what}: its helper runs on"
    finally:
        _kill(word)


@pytest.mark.parametrize("who", ["setup", pytest.param("doctor", marks=needs_confine)])
def test_a_closed_terminal_ends_the_ssh_g_of_setup_and_doctor(tree, hpc, who):
    """setup and doctor ask `ssh -G` as the operator's own ssh would, in the terminal: when the
    terminal closes (a hangup to its process group) while a `Match exec` helper hangs, ssh and
    the helper end with it. The broker's queries run in groups of their own instead."""
    if who == "doctor":
        fake_visible(tree)
    word = {"setup": "631.1", "doctor": "633.1"}[who] + TAG
    _hang_ssh_g(tree, word)
    ask = ("remote.ssh_identity(cfg, 'hpc-test', timeout=600, confined=False)" if who == "setup"
           else "remote.files_read(cfg, 'hpc-test', timeout=600)")
    script = (f"from phiward import copying, remote\n"
              f"copying.system_program = lambda n: {str(tree / 'pub' / 'fake-ssh')!r} "
              f"if n == 'ssh' else '/bin/' + n\n"
              f"cfg = {str(tree / 'home' / 'phiward-ssh')!r}\n{ask}\n")
    # the terminal: a process group of its own, as a shell's job is
    term = subprocess.Popen([sys.executable, "-c", script], start_new_session=True,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert _wait_for(lambda: _running(word), 30), "the helper never ran"
        os.killpg(term.pid, signal.SIGHUP)
        term.wait(10)
        assert _wait_for(lambda: not _running(word), 5), f"{who}: the helper outlived the terminal"
    finally:
        if term.poll() is None:  # reaped: its number may be another's now
            os.killpg(term.pid, signal.SIGKILL)
            term.wait(10)
        _kill(word)


@needs_confine
@pytest.mark.parametrize("how", ["timeout", "ctrl-c"])
def test_an_ssh_g_that_hangs_or_is_interrupted_ends_with_its_helper(tree, hpc, monkeypatch,
                                                                    how):
    """`ssh -G` reads the ssh config, whose `Match exec` may start a helper that hangs. On the
    query's timeout, or a Ctrl-C while ssh starts (a broker run in the foreground),
    ssh and the helper end, and the call returns at once."""
    fake_visible(tree)
    word = {"timeout": "627.1", "ctrl-c": "629.1"}[how] + TAG
    _hang_ssh_g(tree, word)
    real = subprocess.Popen

    def popen(argv, *a, **k):
        p = real(argv, *a, **k)
        if "-G" in argv:
            assert _wait_for(lambda: _running(word), 10), "the helper never ran"
            if how == "ctrl-c":
                os.kill(os.getpid(), signal.SIGINT)
                time.sleep(0.5)  # Python runs the handler here, before Popen returns
        return p
    monkeypatch.setattr(subprocess, "Popen", popen)
    ssh_cfg = str(tree / "home" / "phiward-ssh")
    handler = signal.getsignal(signal.SIGINT)
    try:
        if how == "ctrl-c":
            with pytest.raises(KeyboardInterrupt):
                remote.ssh_print(ssh_cfg, "hpc-test", timeout=600)
            assert signal.getsignal(signal.SIGINT) is handler  # put back
        else:
            got = []
            t = threading.Thread(target=lambda: got.append(
                remote.ssh_print(ssh_cfg, "hpc-test", timeout=1)), daemon=True)
            t.start()
            t.join(15)
            assert not t.is_alive(), "the query waits for its helper"
            assert got == [None], got
        assert _wait_for(lambda: not _running(word), 3), "the query's helper still runs"
    finally:
        _kill(word)


@needs_confine
@pytest.mark.parametrize("when", [
    "asking", "about-to-ask", "starting-ssh", "checking"])
def test_a_stop_while_the_broker_starts_asks_ssh_no_further(tree, hpc, monkeypatch, when):
    """The broker's start asks `ssh -G` which account each alias reaches, then checks the
    config. A stop (SIGTERM) meanwhile, while a query runs, just before one starts, while ssh
    starts, or while a check waits on a stalled file system, ends the start there: no further
    alias is asked, nothing is checked after the stop, the broker stops within one query's
    time limit (a service manager kills it soon after a stop), and no query's helper runs
    on."""
    fake_visible(tree)
    word = "611.1" + TAG
    _hang_ssh_g(tree, word)
    cfg = Path(os.environ["PHIWARD_CONFIG"])
    text = cfg.read_text()
    assert 'remotes = ["hpc-test:/work/me"]' in text
    cfg.write_text(text.replace('remotes = ["hpc-test:/work/me"]',
                                'remotes = ["hpc-test:/work/me", "hpc-two:/work/me"]'))
    from phiward import broker
    handlers = {}
    real_signal = signal.signal

    before = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGHUP)}

    def install(sig, handler):  # the stop signals are recorded too (put back at the end)
        if sig in (signal.SIGTERM, signal.SIGHUP):
            handlers[sig] = handler
        return real_signal(sig, handler)
    monkeypatch.setattr(broker.signal, "signal", install)
    from phiward import phicheck
    checked = []

    def check(*a, **k):  # a check that waits on a stalled file system
        checked.append(1)
        time.sleep(30)
        raise AssertionError("a stop does not end a stalled check")
    monkeypatch.setattr(phicheck, "check", check)
    real_serve = broker.Broker.serve

    def serve(self):
        self.max_jobs = 0  # no worker threads left behind in this process
        return real_serve(self)
    monkeypatch.setattr(broker.Broker, "serve", serve)
    asked = []
    real = subprocess.Popen

    def popen(argv, *a, **k):
        if "-G" in argv:
            asked.append(argv)
            if when == "starting-ssh":  # as a signal that comes while ssh starts
                handlers[signal.SIGTERM](signal.SIGTERM, None)
        return real(argv, *a, **k)
    monkeypatch.setattr(subprocess, "Popen", popen)

    def stop_once(ready):  # a real SIGTERM: Python runs its handler in the main thread
        if _wait_for(ready, 20):
            os.kill(os.getpid(), signal.SIGTERM)
    if when == "asking":
        threading.Thread(target=stop_once, args=(lambda: _running(word),), daemon=True).start()
    elif when == "checking":
        monkeypatch.setattr(remote, "ssh_identity", lambda *a, **k: None)
        threading.Thread(target=stop_once, args=(lambda: checked,), daemon=True).start()
    elif when == "about-to-ask":  # the stop comes after the start looked for one, before ssh
        real_gateway = remote.confine.gateway_command

        def gateway_command(*a, **k):
            handlers[signal.SIGTERM](signal.SIGTERM, None)
            return real_gateway(*a, **k)
        monkeypatch.setattr(remote.confine, "gateway_command", gateway_command)
    # another broker (its own spool, the same home and cache) serves on: a broker stopped in
    # its start leaves its status and its scratch alone
    import fcntl
    from phiward import config
    other = json.dumps({"v": 1, "pid": os.getppid(), "spool": "/FAKE-other-spool"})
    theirs = config.status_path(dict(os.environ, PHIWARD_SPOOL="/FAKE-other-spool"))
    os.makedirs(os.path.dirname(theirs), mode=0o700, exist_ok=True)
    Path(theirs).write_text(other)
    os.chmod(theirs, 0o600)
    live = Path(config.cache_dir()) / f"b-{config.host_word()}-{'f' * 16}"
    (live / "run-FAKE-other").mkdir(parents=True)
    lock = os.open(str(live / run.OWNER_LOCK), os.O_WRONLY | os.O_CREAT, 0o600)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # its broker runs
    began = time.monotonic()
    try:
        assert broker.main([]) == 0
        took = time.monotonic() - began
        n = {"asking": 1, "starting-ssh": 1}.get(when, 0)
        assert len(asked) == n and took < 15, (len(asked), took)
        assert checked == ([1] if when == "checking" else []), "a check ran after the stop"
        assert _wait_for(lambda: not _running(word), 3), _still_running(word)
        assert Path(theirs).read_text() == other, "another broker's status went"
        assert (live / "run-FAKE-other").is_dir(), "another broker's scratch went"
    finally:
        for sig, old in before.items():
            real_signal(sig, old)
        os.close(lock)
        _kill(word)
