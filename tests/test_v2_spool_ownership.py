"""Two brokers may share a home folder and a cache while each serves its own spool
(`PHIWARD_SPOOL`); on a cluster the home and the cache may be shared across hosts too. A broker
removes and rewrites only what it owns: its own scratch folder (held by a lock for its whole
life) and its own status file (one per spool and host). What it cannot tie to itself it leaves,
and doctor names it with the step that removes it."""

import fcntl
import io
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

import socket as socket_mod

from phiward import broker as brokermod, config, run
from phiward.sanitize import Sanitizer
from helpers import needs_confine
from test_v2_push import TAG, _kill, _running, _wait_for


def _scratch_folders(cache):
    """Every request's scratch folder in the cache, at either depth phiward used."""
    out = set()
    for top, dirs, _ in os.walk(cache):
        for d in dirs:
            if d.startswith(run.SCRATCH_PREFIXES):
                out.add(os.path.join(top, d))
        if top != str(cache):
            dirs[:] = []
    return out


def _second_broker(monkeypatch, spool, when):
    """Run a second broker in this process with its own `spool`, and stop it (SIGTERM, as its
    service manager does) `when`: as it is built (cancelled), in its start (answering what an
    earlier broker left), or once it said it is ready (a normal stop). The patches end with it."""
    with monkeypatch.context() as mp:
        mp.setenv("PHIWARD_SPOOL", spool)
        handlers = {}
        real_signal = signal.signal

        def install(sig, handler):  # the stop signals are recorded, every other one installed
            if sig in (signal.SIGTERM, signal.SIGHUP):
                handlers[sig] = handler
                return signal.SIG_DFL
            return real_signal(sig, handler)
        mp.setattr(brokermod.signal, "signal", install)

        def term():
            handlers[signal.SIGTERM](signal.SIGTERM, None)
        B = brokermod.Broker
        real_init, real_lost, real_say, real_serve = B.__init__, B.answer_lost, B.say, B.serve

        def init(self, *a, **k):
            if when == "cancelled":
                term()
            real_init(self, *a, **k)

        def answer_lost(self):
            if when == "in-start":
                term()
            return real_lost(self)

        def say(self, msg):
            if when == "ready" and msg == self.ready_line():
                term()
            return real_say(self, msg)

        def serve(self):
            self.max_jobs = 0  # no worker threads left behind in this process
            return real_serve(self)
        mp.setattr(B, "__init__", init)
        mp.setattr(B, "answer_lost", answer_lost)
        mp.setattr(B, "say", say)
        mp.setattr(B, "serve", serve)
        return brokermod.main([])


@pytest.mark.parametrize("when", ["cancelled", "in-start"])
def test_a_broker_stopped_in_its_start_writes_no_status(tree, monkeypatch, tmp_path, when):
    """A broker stopped as it is built or in its start serves nothing: it writes no status,
    so it also replaces and removes none. Another broker's file at the same name (two
    containers with one host name and one home folder) stays as it was."""
    spool = str(tmp_path / "spool-b")
    monkeypatch.setenv("PHIWARD_SPOOL", spool)
    path = config.status_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    theirs = json.dumps({"v": 1, "pid": 1, "host": "FAKE-other", "spool": spool,
                         "owner": "0" * 32})
    Path(path).write_text(theirs)
    assert _second_broker(monkeypatch, spool, when) == 0
    assert os.path.exists(path) and Path(path).read_text() == theirs, \
        f"{when}: the stopped broker replaced or removed the other one's status"


@needs_confine
@pytest.mark.parametrize("when", ["cancelled", "in-start", "ready"])
def test_a_second_broker_leaves_the_first_ones_scratch_and_status(tree, broker, monkeypatch,
                                                                   tmp_path, when):
    """Broker A runs a request; broker B (the same home and cache, its own spool) starts and
    stops: cancelled as it is built, stopped in its start, or stopped normally. A's request
    and its scratch folder go on, and doctor and pin still read A's own status for A's spool,
    never B's."""
    spool_a = broker.spool
    word = {"cancelled": "641.1", "in-start": "643.1", "ready": "647.1"}[when] + TAG
    client = subprocess.Popen([sys.executable, "-m", "phiward", "run", "--", "/bin/sleep", word],
                              cwd=str(tree / "repo"), stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
    try:
        # the client's own command line has `word` too: the request runs once its folder is
        # made and its command started
        assert _wait_for(lambda: _scratch_folders(config.cache_dir()) and
                         len(_running(word)) >= 2, 30), "A's request never ran"
        live = _scratch_folders(config.cache_dir())
        procs = sorted(_running(word))
        assert brokermod.running(spool_a) == "here"
        seen = brokermod.read_status(spool_a)
        assert seen.get("spool") == spool_a
        spool_b = str(tmp_path / "spool-b")
        _second_broker(monkeypatch, spool_b, when)
        gone = [d for d in live if not os.path.isdir(d)]
        assert gone == [], f"{when}: B removed A's live scratch: {gone}"
        # every process of A's request still runs (the sandbox may have started one more since)
        ended = sorted(set(procs) - set(_running(word)))
        assert ended == [], f"{when}: A's request ended with B's stop: {ended}"
        assert brokermod.running(spool_a) == "here", f"{when}: A's status went"
        assert brokermod.read_status(spool_a) == seen, f"{when}: A's status changed"
        assert brokermod.read_status(spool_b) == {}, f"{when}: a status for B's spool"
    finally:
        client.terminate()
        client.wait(30)
        _kill(word)


def _status_files():
    return sorted(str(p) for p in (Path(os.environ["HOME"]) / ".phiward").rglob("*.json"))


def test_a_status_is_read_only_for_its_own_spool_and_host(tree, monkeypatch, tmp_path):
    """Spools at one path on two hosts of a cluster (a node's own /tmp, one home folder): each
    host's broker writes a status of its own, and a reader takes only its own host's, never
    another host's PATH, roots or version (that broker may serve another spool at the same
    path). A fresh heartbeat with no broker of this host is a broker on another host only when
    another host's status file for the spool is there (its name, never what is in it): the
    heartbeat alone is in the spool, which the agent writes. A status that names another spool
    is never used for this one."""
    import socket
    spool = tmp_path / "spool"
    spool.mkdir(mode=0o700)
    monkeypatch.setenv("PHIWARD_SPOOL", str(spool))
    (spool / "broker.alive").write_text("")  # a fresh heartbeat in this host's spool
    real = socket.gethostname()
    assert brokermod.running(str(spool)) == "", "a heartbeat alone counted as a broker"
    with monkeypatch.context() as mp:
        mp.setattr(socket, "gethostname", lambda: "FAKE-node2")
        brokermod.write_status()
    # an older phiward's broker on a third host: its single status file is not read either
    legacy = Path(config.legacy_status_path())
    legacy.write_text(json.dumps({"v": 1, "pid": 1, "host": "FAKE-node3", "spool": str(spool)}))
    os.chmod(legacy, 0o600)
    assert brokermod.running(str(spool)) == "on another host"
    assert brokermod.read_status(str(spool)) == {}, "another host's status was read"
    legacy.unlink()
    brokermod.write_status()
    assert len(_status_files()) == 2, "one host's status replaced the other's"
    mine = brokermod.read_status(str(spool))
    assert mine.get("host") == real and brokermod.running(str(spool)) == "here", mine
    for f in _status_files():  # a status that names another spool is not this spool's
        data = json.loads(Path(f).read_text())
        data["spool"] = str(tmp_path / "FAKE-other-spool")
        Path(f).write_text(json.dumps(data))
    assert brokermod.read_status(str(spool)) == {}
    assert brokermod.running(str(spool)) == "on another host"
    os.unlink(spool / "broker.alive")
    assert brokermod.running(str(spool)) == ""


def test_brokers_in_two_containers_keep_a_status_file_each(tree, monkeypatch, tmp_path):
    """Two containers with one host name, one home folder and one spool path, each with its
    own spool folder (and its own PID namespace, on Linux): each broker writes a status file
    of its own, so neither replaces or removes the other's, and the other container's broker
    is not taken for one on another host."""
    spool = tmp_path / "spool"
    spool.mkdir(mode=0o700)
    monkeypatch.setenv("PHIWARD_SPOOL", str(spool))
    real = os.readlink
    ns = {"now": "pid:[4026531001]"}

    def readlink(path, *a, **k):
        return ns["now"] if path == "/proc/self/ns/pid" else real(path, *a, **k)
    monkeypatch.setattr(os, "readlink", readlink)
    brokermod.write_status()  # container 1's broker
    ours = config.status_path()
    before = Path(ours).read_text()
    ns["now"] = "pid:[4026531002]"  # container 2: its broker writes, then stops
    theirs = config.status_path()
    assert theirs != ours, "the two containers share one status file"
    Path(theirs).write_text(json.dumps({"v": 1, "pid": 1, "host": "FAKE-other",
                                        "spool": str(spool), "owner": "0" * 32}))
    (spool / "broker.alive").write_text("")  # its heartbeat (one spool path, its own folder)
    assert brokermod.running(str(spool)) == "", "the other container's broker counted"
    ns["now"] = "pid:[4026531001]"
    assert Path(ours).read_text() == before, "the other container replaced it"
    assert brokermod.running(str(spool)) == "here"
    # a host whose name starts with this one's (node1, node1-a) is still another host
    os.unlink(ours)
    monkeypatch.setattr(socket_mod, "gethostname", lambda: "FAKE-node1")
    other = config.status_path(host="FAKE-node1-a")
    os.rename(theirs, other)
    assert brokermod.running(str(spool)) == "on another host", "node1-a taken for this host"


def test_a_broker_writes_its_status_again_when_another_one_replaced_it(tree, monkeypatch,
                                                                       tmp_path):
    """Another broker wrote the same status file (it started and stopped: two containers with
    one host name and one home folder): this one writes its own again at its next status
    write, also when its status did not change."""
    monkeypatch.setenv("PHIWARD_SPOOL", str(tmp_path / "spool"))
    last = brokermod.write_status()
    path = config.status_path()
    Path(path).write_text(json.dumps({"v": 1, "pid": 1, "host": "FAKE-other", "owner": "0" * 32}))
    brokermod.write_status(last)
    assert brokermod._owner_of(path) == brokermod._OWNER
    os.unlink(path)  # the other one removed the file it wrote
    brokermod.write_status(last)
    assert brokermod._owner_of(path) == brokermod._OWNER
    # a changed status whose write fails (a full disk) is written at the next status write
    old = json.loads(Path(path).read_text())
    with monkeypatch.context() as mp:
        def fail(*a, **k):
            raise OSError(28, "FAKE: no space left")
        mp.setattr(brokermod.safeio, "write_new", fail)
        got = brokermod.write_status(last, "FAKE-print")
    assert json.loads(Path(path).read_text()) == old
    brokermod.write_status(got, "FAKE-print")
    assert json.loads(Path(path).read_text()).get("config_print") == "FAKE-print", \
        "the failed write was never made again"


@pytest.mark.parametrize("killed", [False, True])
def test_a_stopping_broker_leaves_a_status_another_broker_wrote_before(tree, monkeypatch,
                                                                       tmp_path, killed):
    """The other broker replaced this one's status file earlier: at this one's stop the file
    stays, also when the file system gave it the inode number this one's file had, and also
    when this one is killed as it checks the file."""
    monkeypatch.setenv("PHIWARD_SPOOL", str(tmp_path / "spool"))
    brokermod.write_status()
    path = config.status_path()
    theirs = json.dumps({"v": 1, "pid": 1, "host": "FAKE-other", "spool": "/FAKE-spool",
                         "owner": "0" * 32})
    with open(path, "w") as fh:  # in this one's inode: as a reused inode number looks
        fh.write(theirs)
    if killed:
        def die(p):
            raise SystemExit("FAKE: killed")
        monkeypatch.setattr(brokermod, "_owner_of", die)
        with pytest.raises(SystemExit):
            brokermod.remove_status()
    else:
        brokermod.remove_status()
    assert Path(path).read_text() == theirs, "the other broker's status went"
    assert os.listdir(os.path.dirname(path)) == [os.path.basename(path)]


def _owned(cache, host, held):
    """A broker's scratch folder of `host`, with a request's folder in it; `held`: its owner
    still runs (the lock is held, here by this test's open file)."""
    d = Path(cache) / f"b-{host}-{os.urandom(8).hex()}"
    (d / "run-FAKE").mkdir(parents=True, mode=0o700)
    fd = os.open(str(d / "owner.lock"), os.O_WRONLY | os.O_CREAT, 0o600)
    if held:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return d, fd
    os.close(fd)
    return d, None


def test_a_broker_start_removes_only_a_stopped_brokers_scratch_of_this_host(tree, monkeypatch,
                                                                            tmp_path, capsys):
    """At its start a broker removes the scratch folders that a broker of this host left when
    it was killed (its lock is free). It leaves a running broker's (its lock is held), another
    host's (a lock there may not reach here) and an older phiward's (at the top of the cache:
    no owner to ask), and removes its own at its stop. Doctor names what is left, with the
    step that removes it."""
    cache = config.cache_dir()
    os.makedirs(cache, mode=0o700, exist_ok=True)
    dead, _ = _owned(cache, config.host_word(), held=False)
    live, fd = _owned(cache, config.host_word(), held=True)
    # a start killed before its folder got its name: its lock is free too
    half = Path(cache) / f".new-{config.host_word()}-FAKE"
    half.mkdir()
    (half / run.OWNER_LOCK).write_text("")
    elsewhere, _ = _owned(cache, "FAKE-node9", held=False)
    old = Path(cache) / "run-FAKE-old"
    old.mkdir()
    try:
        assert _second_broker(monkeypatch, str(tmp_path / "spool"), "ready") == 0
        assert not dead.exists(), "a killed broker's scratch is left"
        assert not half.exists(), "a killed start's half-made scratch is left"
        assert live.is_dir() and elsewhere.is_dir() and old.is_dir()
        assert sorted(n for n in os.listdir(cache) if n.startswith("b-")) == \
            sorted([live.name, elsewhere.name]), "the broker left its own scratch folder"
        from phiward import doctor
        capsys.readouterr()
        doctor.main([])
        out = capsys.readouterr().out
        assert "2 scratch folder(s)" in out and "a broker on another host" in out, out
        assert "FAKE-node9" not in out, "a host name without --show-paths"
        assert str(old) not in out and elsewhere.name not in out, "a path without --show-paths"
        from helpers import Tty
        with monkeypatch.context() as mp:
            mp.setattr(sys, "stdin", Tty())
            doctor.main(["--show-paths"])
        shown = capsys.readouterr().out
        assert str(old) in shown and str(elsewhere) in shown, shown
        assert live.name not in out + shown, "a running broker's scratch is not left over"
        assert old.is_dir() and elsewhere.is_dir(), "doctor removed what it reports"
    finally:
        os.close(fd)


@pytest.mark.no_broker_scratch
def test_without_its_broker_no_command_runs_or_makes_scratch(tree):
    """Only the broker runs commands, in the scratch folder it owns: without one, a command is
    refused and no folder is made in the cache."""
    cfg = config.load(str(tree / "repo"))
    out = io.StringIO()
    code = run.run_confined(["/bin/echo", "FAKE-x"], cfg, Sanitizer.from_config(cfg), [],
                            False, out)
    assert code != 0 and "FAKE-x" not in out.getvalue(), out.getvalue()
    assert not os.path.isdir(cfg.cache_dir) or _scratch_folders(cfg.cache_dir) == set()


def test_a_lock_that_cannot_be_checked_keeps_the_folder_and_doctor_names_it(tree, monkeypatch):
    """A file system where the lock cannot be taken or tested (an NFS client that refuses it,
    Lustre without `flock`): the folder of a broker of this host is not removed, as its owner
    cannot be told, and doctor names it."""
    import errno
    cache = config.cache_dir()
    os.makedirs(cache, mode=0o700, exist_ok=True)
    left, _ = _owned(cache, config.host_word(), held=False)

    def flock(fd, op):
        raise OSError(errno.EBADF, "FAKE: no lock on this file system")
    monkeypatch.setattr(fcntl, "flock", flock)
    assert run.sweep_scratch(cache) == 0 and left.is_dir()
    assert str(left) in [p for p, _why in run.left_scratch(cache)]


def test_a_killed_brokers_folder_is_removed_where_a_lock_needs_a_writable_file(tree,
                                                                               monkeypatch):
    """An NFS client takes an exclusive lock only on a file open for writing: the check of a
    killed broker's lock opens it so, and its folder is removed."""
    import errno
    cache = config.cache_dir()
    os.makedirs(cache, mode=0o700, exist_ok=True)
    dead, _ = _owned(cache, config.host_word(), held=False)
    real = fcntl.flock

    def flock(fd, op):
        if op & fcntl.LOCK_EX and fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY:
            raise OSError(errno.EBADF, "FAKE: NFS wants it open for writing")
        return real(fd, op)
    monkeypatch.setattr(fcntl, "flock", flock)
    assert run.sweep_scratch(cache) == 1 and not dead.exists()


def test_a_removal_that_stops_part_way_is_finished_by_the_next_start(tree, monkeypatch,
                                                                     tmp_path):
    """A broker of this host is killed while it removes a scratch folder (or a file in it cannot
    be removed yet): the folder keeps its lock file until the rest is gone, so the next broker
    start still knows it as this host's and finishes the removal."""
    cache = config.cache_dir()
    os.makedirs(cache, mode=0o700, exist_ok=True)
    starts = []

    def start():  # a broker with a spool of its own each time
        starts.append(None)
        assert _second_broker(monkeypatch, str(tmp_path / f"spool{len(starts)}"), "ready") == 0
    real = os.unlink

    def unlink(p, *a, **k):
        if os.path.basename(str(p)) == "FAKE-PT-0001.txt":
            raise OSError(13, "FAKE: killed here")
        return real(p, *a, **k)
    for _ in range(4):  # with any order of the folder's entries
        dead, _ = _owned(cache, config.host_word(), held=False)
        (dead / "run-FAKE" / "FAKE-PT-0001.txt").write_text("FAKE")
        with monkeypatch.context() as mp:
            mp.setattr(os, "unlink", unlink)
            start()
        assert (dead / run.OWNER_LOCK).exists(), "the lock went before the rest"
        start()
        assert not dead.exists(), "the next start left the rest"
    # a file made in the folder while it is removed (a killed command not gone yet)
    late, _ = _owned(cache, config.host_word(), held=False)
    real_remove = run.safeio.remove_tree

    def remove(p):
        got = real_remove(p)
        if late.is_dir():
            (late / "FAKE-PT-0001.late").write_text("FAKE")
        return got
    with monkeypatch.context() as mp:
        mp.setattr(run.safeio, "remove_tree", remove)
        start()
    assert (late / run.OWNER_LOCK).exists(), "the lock went before the rest"
    start()
    assert not late.exists()
    # a removal killed between its lock file and the folder: the empty folder goes; an empty
    # folder of a start being made stays
    empty = Path(cache) / f"b-{config.host_word()}-{'0' * 16}"
    empty.mkdir()
    making = Path(cache) / f".new-{config.host_word()}-FAKE"
    making.mkdir()
    start()
    assert not empty.exists() and making.is_dir()


def test_a_broker_start_never_removes_the_folder_another_start_is_making(tree, monkeypatch):
    """Two brokers of this host (their own spools) start at once: one's sweep runs while the
    other makes its scratch folder. The folder being made is never free to take, so it stays
    and that broker starts."""
    cache = config.cache_dir()
    os.makedirs(cache, mode=0o700, exist_ok=True)
    real = fcntl.flock
    swept = []

    def flock(fd, op):
        if not swept:  # the other broker's sweep, just before this one takes its lock
            swept.append(None)
            swept[0] = run.sweep_scratch(cache)
        return real(fd, op)
    monkeypatch.setattr(fcntl, "flock", flock)
    run.own_scratch(cache)
    try:
        assert swept == [0], "the other start removed the folder being made"
        assert os.path.isdir(run.scratch_root())
    finally:
        assert run.release_scratch()
