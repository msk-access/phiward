"""The broker's replies in the spool: each file is published whole (every byte, then a rename),
and a reply that cannot be written yet is kept whole (with `lost`) and written once it can, for as
long as its client waits, also across a broker that is killed. Made-up ids and trees only; a
spool folder made read-only stands in for a full disk."""

import errno
import io
import json
import os
import shutil
import tempfile
import threading
import time

import pytest
from helpers import needs_confine

from phiward import broker

RID = "f" * 32
root_ignores_modes = pytest.mark.skipif(os.geteuid() == 0, reason="root ignores a folder's mode")


@pytest.fixture()
def spool(tree, monkeypatch):
    path = tempfile.mkdtemp(prefix="ags-", dir="/tmp")
    os.rmdir(path)  # Spool makes it, mode 0700
    monkeypatch.setenv("PHIWARD_SPOOL", path)
    s = broker.Spool(path)
    yield s
    os.chmod(path, 0o700)
    shutil.rmtree(path, ignore_errors=True)


def _names(s):
    return sorted(s.names())


# ---- one publish helper -------------------------------------------------------------------------

@pytest.mark.parametrize("writes,whole", [(1, True), (0, False)], ids=["short", "none"])
def test_a_reply_is_published_whole_or_not_at_all(spool, monkeypatch, writes, whole):
    """A write that takes fewer bytes than asked (a file size limit, a disk that fills) is
    written on until every byte is there; a write that takes none fails, and leaves nothing."""
    real = os.write

    def short(fd, data):
        return real(fd, bytes(data[:writes])) if writes else 0
    data = json.dumps({"exit": 7, "lost": True}).encode()
    monkeypatch.setattr(os, "write", short)
    try:
        spool.write_new(f"done-{RID}.json", data)
    except OSError:
        assert not whole
    else:
        assert whole
    finally:
        monkeypatch.setattr(os, "write", real)
    if whole:
        assert (_names(spool), open(os.path.join(spool.path, f"done-{RID}.json"), "rb").read()) \
            == ([f"done-{RID}.json"], data)
    else:
        assert _names(spool) == []


def test_a_request_that_cannot_be_moved_into_place_leaves_no_temporary_file(spool, monkeypatch):
    """The client's request goes through the same publish step: when it fails, the client says
    so and the spool holds no half request and no temporary file."""
    open(os.path.join(spool.path, "broker.alive"), "w").close()

    def no_rename(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(os, "rename", no_rename)
    out = io.StringIO()
    assert broker.client("run", ["--", "true"], out, env=dict(os.environ)) == 3
    assert "could not be written" in out.getvalue(), out.getvalue()
    assert _names(spool) == ["broker.alive"]


# ---- one reply record ---------------------------------------------------------------------------

def _full(spool):
    os.chmod(spool.path, 0o500)
    return lambda: os.chmod(spool.path, 0o700)


def _owe(b, spool, how):
    """A reply the broker cannot write: the end of a run (exit 7), or the answer to a request
    an earlier broker left (lost)."""
    if how == "lost":
        b.answer_lost()
        return {"exit": 3, "lost": True}
    b.finish(RID, {"exit": 7})
    return {"exit": 7}


def _reply(spool):
    with open(os.path.join(spool.path, f"done-{RID}.json")) as fh:
        return json.load(fh)


@root_ignores_modes
@pytest.mark.parametrize("lookup", ["found", "denied"])
@pytest.mark.parametrize("how", ["ran", "lost"])
def test_a_reply_that_cannot_be_written_yet_is_written_whole_later(tree, spool, monkeypatch, how,
                                                                   lookup):
    """However long the disk stays full (past the hourly cleanup's age), the broker tries again
    while the client waits, and the reply arrives whole: a lost request still says so. The log
    says what to do, then that it is written. `denied`: a try where the client's output file
    cannot be looked up (an error other than not found) does not take its client for gone."""
    log = io.StringIO()
    b = broker.Broker(spool, log)
    # the request's output file is there before the disk fills (its client waits on it)
    out = f"out-{RID}.log"
    open(os.path.join(spool.path, out), "w").close()
    real = os.stat
    clear = _full(spool)
    try:
        want = _owe(b, spool, how)
        assert not os.path.isfile(os.path.join(spool.path, f"done-{RID}.json"))
        later = time.time() + 2 * broker.GC_SECONDS
        monkeypatch.setattr(broker.time, "time", lambda: later)

        def stat(name, *a, **k):
            if name == out:
                raise OSError(errno.EACCES, "Permission denied")
            return real(name, *a, **k)
        if lookup == "denied":
            monkeypatch.setattr(os, "stat", stat)
        b.retry_late()  # still owed: tried again, not given up
    finally:
        monkeypatch.setattr(os, "stat", real)
        clear()
    b.retry_late()
    assert _reply(spool) == want
    said = log.getvalue()
    assert "the broker tries again every second" in said and "written now" in said, said
    assert "not tried again" not in said, said


@root_ignores_modes
@pytest.mark.parametrize("left", ["cancel-marker", "no-marker", "while-written", "while-run",
                                  "unlink-fails"])
def test_a_reply_whose_client_left_is_not_tried_again(tree, spool, monkeypatch, left):
    """The client left: its cancel marker, or, when the full disk took no marker, the output
    file it removes as it leaves, also while the command ran or the broker failed to write the
    reply. The reply is dropped with what the client left behind (its output file, which it
    could not remove, and its marker): no done file comes, so the cleanup would keep them.
    `unlink-fails`: a removal that fails once is tried again, the reply still not."""
    log = io.StringIO()
    b = broker.Broker(spool, log)
    out = os.path.join(spool.path, f"out-{RID}.log")
    open(out, "w").close()
    if left == "while-written":
        real = b.write_done

        def write_done(rid, reply):  # the client leaves as the write fails
            b.write_done = real
            os.unlink(out)
            return OSError(errno.ENOSPC, "No space left on device")
        b.write_done = write_done
        b.finish(RID, {"exit": 7})
    else:
        if left == "while-run":
            os.unlink(out)
        clear = _full(spool)
        try:
            b.finish(RID, {"exit": 7})
        finally:
            clear()
        if left in ("cancel-marker", "unlink-fails"):
            open(os.path.join(spool.path, f"cancel-{RID}"), "w").close()
        elif left == "no-marker":
            os.unlink(out)
    if left == "unlink-fails":
        real_unlink = os.unlink

        def unlink(name, *a, **k):  # the spool folder is briefly not writable
            if name == f"out-{RID}.log":
                monkeypatch.setattr(os, "unlink", real_unlink)
                raise OSError(errno.EACCES, "Permission denied")
            return real_unlink(name, *a, **k)
        monkeypatch.setattr(os, "unlink", unlink)
    b.retry_late()
    b.retry_late()
    assert not os.path.exists(os.path.join(spool.path, f"done-{RID}.json"))
    assert "written now" not in log.getvalue()
    assert not {f"out-{RID}.log", f"cancel-{RID}"} & set(_names(spool))


@root_ignores_modes
def test_a_broker_killed_while_it_owes_a_reply_leaves_it_to_the_next_one(tree, spool):
    """The first broker answers a request an earlier one left, but the disk is full; its hourly
    cleanup keeps the request's files, and it is killed. The next broker answers the client."""
    first = broker.Broker(spool, io.StringIO())
    open(os.path.join(spool.path, f"out-{RID}.log"), "w").close()
    clear = _full(spool)
    try:
        first.answer_lost()
    finally:
        clear()
    old = time.time() - 2 * broker.GC_SECONDS
    os.utime(os.path.join(spool.path, f"out-{RID}.log"), (old, old))
    first.cleanup()  # what the main loop runs once a minute
    assert f"out-{RID}.log" in _names(spool)
    # killed here: its memory is gone; the next broker starts
    broker.Broker(spool, io.StringIO()).answer_lost()
    assert _reply(spool) == {"exit": 3, "lost": True}


def test_a_done_file_that_cannot_be_looked_up_is_not_taken_for_missing(tree, spool, monkeypatch):
    """At the start, a request's done file that cannot be looked up (an error other than not
    found) may hold its answer: the broker leaves it as it is, and its log says why and what to
    do. Once the lookup works again, the next start finds the answer and leaves it too."""
    for name, text in ((f"job-{RID}.json", ""), (f"out-{RID}.log", ""),
                       (f"done-{RID}.json", json.dumps({"exit": 0}))):
        with open(os.path.join(spool.path, name), "w") as fh:
            fh.write(text)
    real = os.stat

    def stat(name, *a, **k):
        if name == f"done-{RID}.json":
            raise OSError(errno.EIO, "Input/output error")
        return real(name, *a, **k)
    log = io.StringIO()
    monkeypatch.setattr(os, "stat", stat)
    try:
        broker.Broker(spool, log).answer_lost()
    finally:
        monkeypatch.setattr(os, "stat", real)
    assert _reply(spool) == {"exit": 0}
    assert {f"job-{RID}.json", f"out-{RID}.log"} <= set(_names(spool))
    said = log.getvalue()
    assert "cannot be looked up (Input/output error)" in said and "restart the broker" in said, \
        said
    again = io.StringIO()
    broker.Broker(spool, again).answer_lost()
    assert _reply(spool) == {"exit": 0} and again.getvalue() == ""


def _age(spool):
    """Every spool file made older than the hourly cleanup's age."""
    old = time.time() - 2 * broker.GC_SECONDS
    for name in spool.names():
        os.utime(os.path.join(spool.path, name), (old, old), follow_symlinks=False)


@pytest.mark.parametrize("left", [["out"], ["job"], ["job", "out"]],
                         ids=["running", "claimed", "queued"])
def test_a_request_whose_done_file_cannot_be_looked_up_outlives_the_hourly_cleanup(
        tree, spool, monkeypatch, left):
    """At the start, an earlier broker's request whose done file cannot be looked up is left as
    it is, and the log asks for a restart. While the lookup fails, the hourly cleanup keeps the
    request's trace however old, so the restart still answers its client."""
    for kind in left:
        name = f"job-{RID}.json" if kind == "job" else f"out-{RID}.log"
        open(os.path.join(spool.path, name), "w").close()
    real = os.stat

    def stat(name, *a, **k):
        if name == f"done-{RID}.json":
            raise OSError(errno.EIO, "Input/output error")
        return real(name, *a, **k)
    monkeypatch.setattr(os, "stat", stat)
    try:
        b = broker.Broker(spool, io.StringIO())
        b.answer_lost()
        _age(spool)
        b.cleanup()  # the lookup still fails an hour later
    finally:
        monkeypatch.setattr(os, "stat", real)
    broker.Broker(spool, io.StringIO()).answer_lost()  # the restart the log asks for
    assert _reply(spool) == {"exit": 3, "lost": True}, _names(spool)


@root_ignores_modes
def test_a_kept_reply_never_keeps_the_clients_words(tree, spool, monkeypatch):
    """A request's words (its job file) that could not be removed when it ran (the unlink
    failed), and whose reply waits for room on the disk: the hourly cleanup removes them like
    any other old file. Only the output file and the cancel marker stay."""
    _can_run(monkeypatch)
    b = broker.Broker(spool, io.StringIO())
    with open(os.path.join(spool.path, f"req-{RID}.json"), "w") as fh:
        fh.write('{"v": 1, "cmd": "run", "args": ["FAKE-PT-0001"], "cwd": "/"}')
    b.claim(RID, f"req-{RID}.json")
    rid, outfd = b.jobs.get()
    open(os.path.join(spool.path, f"cancel-{RID}"), "w").close()
    real_unlink = b.spool.unlink
    monkeypatch.setattr(b.spool, "unlink",
                        lambda n: None if n.startswith("job-") else real_unlink(n))
    real = b.write_done
    b.write_done = lambda r, reply: OSError(errno.ENOSPC, "No space left on device")
    b.run_job(rid, outfd)  # cancelled before it started; its reply does not fit
    b.write_done = real
    monkeypatch.setattr(b.spool, "unlink", real_unlink)
    assert RID in b.owed and f"job-{RID}.json" in _names(spool)
    _age(spool)
    b.cleanup()
    assert _names(spool) == sorted([f"out-{RID}.log", f"cancel-{RID}"])


def _can_run(monkeypatch):
    """The gateway can run here (a Linux host without Landlock refuses every claim)."""
    from phiward import confine
    monkeypatch.setattr(confine, "landlock_problem", lambda: "")


def _queued(b, spool, rids):
    """Requests claimed and queued, as the main loop does (no worker takes them here)."""
    for r in rids:
        open(os.path.join(spool.path, f"req-{r}.json"), "w").close()
        b.claim(r, f"req-{r}.json")
    assert b.jobs.qsize() == len(rids)
    while not b.jobs.empty():
        os.close(b.jobs.get()[1])


@root_ignores_modes
def test_at_most_late_max_replies_wait(tree, spool, monkeypatch):
    """Past LATE_MAX replies that wait, the next one is not kept, and the log says the client
    waits until it is stopped; a run that was queued counts only once its reply waits."""
    monkeypatch.setattr(broker, "LATE_MAX", 2)
    log = io.StringIO()
    _can_run(monkeypatch)
    b = broker.Broker(spool, log)
    rids = [f"{i:032x}" for i in range(4)]
    _queued(b, spool, rids)
    clear = _full(spool)
    try:
        for r in rids:
            b.finish(r, {"exit": 0})
    finally:
        clear()
    b.retry_late()
    done = [r for r in rids if os.path.exists(os.path.join(spool.path, f"done-{r}.json"))]
    assert done == rids[:2], _names(spool)
    assert log.getvalue().count("others wait: not kept") == 2, log.getvalue()


@root_ignores_modes
@pytest.mark.parametrize("when", ["at-once", "on-retry"])
def test_a_reply_blocked_by_something_at_its_path_is_said_once_and_dropped(tree, spool, when):
    """Something at the reply's own path (a folder) is not a full disk: the client refuses what
    is there and leaves, so the reply is not kept; the log says what to remove."""
    log = io.StringIO()
    b = broker.Broker(spool, log)
    open(os.path.join(spool.path, f"out-{RID}.log"), "w").close()
    blocker = os.path.join(spool.path, f"done-{RID}.json")
    if when == "on-retry":
        clear = _full(spool)
        try:
            b.finish(RID, {"exit": 7})
        finally:
            clear()
    os.mkdir(blocker)
    open(os.path.join(blocker, "x"), "w").close()
    if when == "at-once":
        b.finish(RID, {"exit": 7})
    else:
        b.retry_late()
    b.retry_late()
    assert RID not in b.owed and os.path.isdir(blocker)
    assert log.getvalue().count("Remove what is at that path") == 1, log.getvalue()


@root_ignores_modes
@pytest.mark.parametrize("left", [["job"], ["job", "out"]], ids=["claimed", "queued"])
def test_a_lost_request_found_on_a_full_disk_is_answered_once_it_can_be(tree, spool, left):
    """An earlier broker was killed after its claim (job-), before or after it made the output
    file, and the disk is full when the next broker starts: the client still waits (no cancel
    marker), so the reply is kept, said once, and written when the disk has room, even with no
    output file for the client to remove."""
    for kind in left:
        name = f"job-{RID}.json" if kind == "job" else f"out-{RID}.log"
        open(os.path.join(spool.path, name), "w").close()
    log = io.StringIO()
    b = broker.Broker(spool, log)
    clear = _full(spool)
    try:
        b.answer_lost()
    finally:
        clear()
    b.retry_late()
    assert _reply(spool) == {"exit": 3, "lost": True}
    said = log.getvalue()
    assert said.count("an earlier broker ended") == 1 and said.count("tries again") == 1, said


@pytest.mark.parametrize("then", ["retried", "killed"])
def test_a_request_refused_on_a_full_disk_is_still_answered(tree, spool, monkeypatch, then):
    """The broker cannot make a request's output file (a full disk), nor write its refusal: the
    reply is kept for the waiting client and written once it can be; a broker killed before
    that leaves the request to the next one (its trace is an empty output file, made in the room
    the job file left: the client's words are gone). A request that is a second name of another
    file leaves that file as it was."""
    other = tree / "pub" / "other.json"
    other.parent.mkdir(exist_ok=True)
    words = '{"v": 1, "cmd": "run", "args": ["FAKE-PT-0001"]}'
    other.write_text(words)
    os.link(str(other), os.path.join(spool.path, f"req-{RID}.json"))
    b = broker.Broker(spool, io.StringIO())

    real_create = b.spool.create

    failed = []

    def create(name):  # the output file does not fit at the claim; an empty one does once the
        if name.startswith("out-") and not failed:  # job file is gone (the common case: when
            failed.append(name)  # it does not either, no trace stays, as before)
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_create(name)
    monkeypatch.setattr(b.spool, "create", create)
    real = b.write_done

    def write_done(rid, reply):  # the disk is full once
        b.write_done = real
        return OSError(errno.ENOSPC, "No space left on device")
    b.write_done = write_done
    b.claim(RID, f"req-{RID}.json")
    assert not os.path.exists(os.path.join(spool.path, f"job-{RID}.json"))
    if then == "retried":
        b.retry_late()
        assert _reply(spool) == {"exit": 3}
    else:
        out = os.path.join(spool.path, f"out-{RID}.log")
        assert os.path.getsize(out) == 0 and os.stat(out).st_nlink == 1
        broker.Broker(spool, io.StringIO()).answer_lost()  # the next broker
        assert _reply(spool) == {"exit": 3, "lost": True}
    assert other.read_text() == words


def test_the_hourly_cleanup_keeps_what_a_queued_request_needs(tree, spool, monkeypatch):
    """A request that waits its turn behind long runs keeps its output file (its trace) and its
    cancel marker however old: a cancel made more than an hour before its turn still stops it.
    Its job file, the client's words, is never kept: past an hour it goes, and the request is
    refused at its turn."""
    _can_run(monkeypatch)
    b = broker.Broker(spool, io.StringIO())
    _queued(b, spool, [RID])
    names = [f"job-{RID}.json", f"out-{RID}.log", f"cancel-{RID}"]
    open(os.path.join(spool.path, f"cancel-{RID}"), "w").close()
    old = time.time() - 2 * broker.GC_SECONDS
    for name in names:
        os.utime(os.path.join(spool.path, name), (old, old))
    b.cleanup()
    assert _names(spool) == sorted(names[1:])


@needs_confine
def test_no_cancel_lookup_outlives_the_request(tree, spool, monkeypatch):
    """Only the thread that runs a request looks up its cancel marker: when the request ends,
    no lookup is still under way that could fail after its result was decided (and send its
    process group a kill after it ended)."""
    out, others = io.StringIO(), []
    real = os.stat
    ended = threading.Event()

    def stat(name, *a, **k):
        if name == f"cancel-{RID}" and threading.current_thread() is not runner:
            others.append(1)
            ended.wait(5)  # a lookup still under way when the request ends, then it fails
            raise OSError(errno.EIO, "Input/output error")
        return real(name, *a, **k)
    b = broker.Broker(spool, io.StringIO())
    body = {"cmd": "run", "args": ["--", "sh", "-c", "sleep 1.5"], "cwd": str(tree / "repo")}
    got = []
    runner = threading.Thread(target=lambda: got.append(b.execute(RID, body, out)), daemon=True)
    monkeypatch.setattr(os, "stat", stat)
    try:
        runner.start()
        runner.join(20)
    finally:
        ended.set()
        monkeypatch.setattr(os, "stat", real)
    assert got == [0] and others == [], (got, others, out.getvalue())


@needs_confine
def test_a_cancel_marker_that_cannot_be_looked_up_once_stops_the_command(tree, spool,
                                                                          monkeypatch):
    """While a command runs, the thread that runs it checks the cancel marker. One lookup that
    fails (an error other than not found) still stops the command: a later lookup that works
    does not make it "not cancelled" again."""
    out, failed = io.StringIO(), []
    real = os.stat
    me = threading.current_thread

    def stat(name, *a, **k):
        if name == f"cancel-{RID}" and not failed and me() is runner and \
                "STARTED" in out.getvalue():
            failed.append(1)  # once, in the thread that reads the output
            raise OSError(errno.EIO, "Input/output error")
        return real(name, *a, **k)
    b = broker.Broker(spool, io.StringIO())
    body = {"cmd": "run", "args": ["--", "sh", "-c", "echo STARTED; exec sleep 600"],
            "cwd": str(tree / "repo")}
    got = []
    runner = threading.Thread(target=lambda: got.append(b.execute(RID, body, out)), daemon=True)
    monkeypatch.setattr(os, "stat", stat)
    from phiward import run
    try:
        runner.start()
        runner.join(20)
        stopped = not runner.is_alive()  # by the broker, before the cleanup below
    finally:
        run.end_all()  # what the test left running, on a failure
        runner.join(10)
        monkeypatch.setattr(os, "stat", real)
    assert stopped and failed and got == [3], out.getvalue()
    assert "cancel marker cannot be looked up (Input/output error)" in out.getvalue(), \
        out.getvalue()
