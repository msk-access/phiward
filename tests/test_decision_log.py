"""The decision log (`decisions.jsonl` in the broker's log folder, which no session can read): one
JSON line for each refusal of the hook, the prompt scan, the broker and the launch proxy, with a
fixed set of fields and never a path or a value. When it cannot be written, the decision stays
and nothing goes elsewhere; doctor says so. The broker's own log: each line has a date, and at
its size limit it moves to an older file and says so. Made-up trees and names only."""

import base64
import errno
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

SRC = str(Path(__file__).resolve().parents[1] / "src")
KEYS = {"time", "layer", "decision", "rule"}


def _folder(tree):
    from phiward import service
    return Path(service.log_folder(str(tree / "home")))


def _log(tree):
    return _folder(tree) / "decisions.jsonl"


def _entries(tree):
    p = _log(tree)
    return [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []


def _hook(tree, path, tool="Read", cwd=None):
    from phiward.adapters import claude
    inp = {"file_path": str(path)} if tool == "Read" else {"file_path": str(path), "content": "x"}
    p = {"session_id": "f", "hook_event_name": "PreToolUse", "cwd": str(cwd or tree / "repo"),
         "permission_mode": "default", "tool_name": tool, "tool_input": inp}
    out, err = io.StringIO(), io.StringIO()
    code = claude.main(io.StringIO(json.dumps(p)), out, err)
    return code, out.getvalue(), err.getvalue()


def _hook_deny(tree, monkeypatch):
    code, out, err = _hook(tree, tree / "phi" / "FAKE-PT-0001.bam")
    assert code == 2, (out, err)


def _hook_ask(tree, monkeypatch):
    """A session in the home folder writes a start-up file: the hook asks."""
    home = tree / "home"
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(home))
    return _hook(tree, home / ".local" / "bin" / "git", tool="Write", cwd=home)


def _scan(tree, text):
    payload = {"hook_event_name": "UserPromptSubmit", "session_id": "s", "prompt": text,
               "cwd": str(tree / "repo"), "transcript_path": "/dev/null",
               "permission_mode": "default"}
    return subprocess.run([sys.executable, "-m", "phiward", "prompt-scan", "claude"],
                          input=json.dumps(payload), capture_output=True, text=True,
                          env=dict(os.environ, PYTHONPATH=SRC), cwd=str(tree / "repo"),
                          timeout=60)


def _user_pattern(placeholder):
    with open(os.environ["PHIWARD_CONFIG"], "a", encoding="utf-8") as fh:
        fh.write(f"[sanitize]\npatterns = ['FAKE-PT-\\d{{4}} => {placeholder}']\n")


def _prompt_block(tree, monkeypatch):
    _user_pattern("<SUBJECT>")
    r = _scan(tree, "look at FAKE-PT-0007 please")
    assert r.returncode == 2, (r.stdout, r.stderr)


class _Spool:
    def exists(self, name):
        return False

    found = exists  # a lookup that fails is never asked for here


def _broker_refusal(tree, monkeypatch):
    from phiward import broker
    b = broker.Broker(_Spool(), io.StringIO())
    monkeypatch.setattr(broker, "config_print", lambda path=None: "changed")
    out = io.StringIO()
    code = b.execute("r1", {"cmd": "run",
                            "args": ["--", "cat", str(tree / "phi" / "FAKE-PT-0001.bam")],
                            "cwd": str(tree / "repo")}, out)
    assert code == 3, out.getvalue()
    b.notes.join()  # the broker's entries are written by a thread of their own


def _proxy_line(timeout=5):
    """The status line a proxy with an empty host list answers a CONNECT with ("" when none
    came in `timeout` seconds)."""
    from phiward import netproxy
    p = netproxy.Proxy("f" * 32, hosts=[], own_addresses=lambda: set())
    p.listen_loopback()
    p.serve()
    try:
        c = socket.create_connection(("127.0.0.1", p.port), timeout=timeout)
        auth = base64.b64encode(b"phiward:" + b"f" * 32).decode()
        c.sendall(f"CONNECT fake-pt-0001.example.invalid:443 HTTP/1.1\r\n"
                  f"Proxy-Authorization: Basic {auth}\r\n\r\n".encode())
        try:
            line = c.recv(4096).split(b"\r\n")[0]
        except socket.timeout:
            line = b""
        c.close()
    finally:
        p.close()
    return line


def _proxy_refusal(tree, monkeypatch):
    import threading
    from phiward import decisionlog
    written, real = threading.Event(), decisionlog.record

    def record(*a, **k):
        real(*a, **k)
        written.set()
    monkeypatch.setattr(decisionlog, "record", record)
    line = _proxy_line()
    assert b" 403 " in line, line
    assert written.wait(10)  # the line is written after the answer is sent


REFUSALS = {"hook": (_hook_deny, "deny", "protected-paths"),
            "prompt_scan": (_prompt_block, "block", "identifier"),
            "broker": (_broker_refusal, "refuse", "config_changed"),
            "launch_proxy": (_proxy_refusal, "refuse", "not_listed")}


@pytest.mark.parametrize("layer", sorted(REFUSALS))
def test_a_refusal_is_logged_with_fixed_fields_and_no_value(tree, monkeypatch, layer):
    act, decision, rule = REFUSALS[layer]
    act(tree, monkeypatch)
    got = _entries(tree)
    assert [(e["layer"], e["decision"], e["rule"]) for e in got] == [(layer, decision, rule)]
    assert set(got[0]) == KEYS, got
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d", got[0]["time"]), got
    text = _log(tree).read_text()
    for value in ("FAKE-PT", "fake-pt", str(tree), "example.invalid"):
        assert value not in text, (value, text)
    assert (_log(tree).stat().st_mode & 0o777) == 0o600


def test_a_user_placeholder_is_logged_as_an_identifier_never_by_its_name(tree):
    _user_pattern("<SMITH_J>")
    assert _scan(tree, "look at FAKE-PT-0007 please").returncode == 2
    assert [e["rule"] for e in _entries(tree)] == ["identifier"]
    assert "SMITH" not in _log(tree).read_text()


@pytest.mark.parametrize("layer,decision,rule", [
    ("hook", "deny", "FAKE-PT-0001"), ("hook", "deny", "data/FAKE-PT-0001.bam"),
    ("hook", "deny", "<SMITH_J>"), ("launch_proxy", "refuse", "10.0.0.5"),
    ("broker", "refuse", "host.example.org"), ("hook", "deny", "")])
def test_a_rule_outside_the_layers_set_is_written_as_other(tree, layer, decision, rule):
    from phiward import decisionlog
    decisionlog.record(layer, decision, rule)
    assert [e["rule"] for e in _entries(tree)] == ["other"]
    assert rule == "" or rule not in _log(tree).read_text()


@pytest.mark.parametrize("layer,decision", [("FAKE-PT-0001", "deny"), ("hook", "FAKE-PT-0001"),
                                            ("hook", "refuse"), ("broker", "deny")])
def test_an_unknown_layer_or_decision_writes_nothing(tree, layer, decision):
    from phiward import decisionlog
    decisionlog.record(layer, decision, "error")
    assert _entries(tree) == []


def test_nothing_is_written_inside_a_launch_session(tree, monkeypatch):
    from phiward import decisionlog
    monkeypatch.setenv("PHIWARD_HOOK_ROOTS", "[]")
    decisionlog.record("hook", "deny", "error")
    assert not _folder(tree).exists()


def _folder_is_a_file(tree):
    _folder(tree).write_text("")


def _folder_is_a_link(tree):
    os.symlink(tree / "pub", _folder(tree))


def _folder_others_write(tree):
    _folder(tree).mkdir()
    os.chmod(_folder(tree), 0o777)


def _file_is_a_link(tree):
    _folder(tree).mkdir(mode=0o700)
    os.symlink(tree / "pub" / "decisions.jsonl", _log(tree))


def _file_has_another_name(tree):
    _folder(tree).mkdir(mode=0o700)
    (tree / "pub" / "planted").write_text("")
    os.link(tree / "pub" / "planted", _log(tree))


def _file_is_a_fifo(tree):
    _folder(tree).mkdir(mode=0o700)
    os.mkfifo(_log(tree))


def _file_others_write(tree):
    _folder(tree).mkdir(mode=0o700)
    _log(tree).write_text("")
    os.chmod(_log(tree), 0o666)


def _older_file_is_a_folder(tree):
    """The move at the size limit cannot go where the older file is."""
    _folder(tree).mkdir(mode=0o700)
    (_folder(tree) / "decisions.jsonl.1").mkdir()


def _folder_read_only(tree):
    """The file can take a line, but the folder cannot take the move at the size limit."""
    _folder(tree).mkdir(mode=0o700)
    _log(tree).write_text("")
    os.chmod(_folder(tree), 0o500)


@pytest.mark.parametrize("spoil", [_folder_is_a_file, _folder_is_a_link, _folder_others_write,
                                   _file_is_a_link, _file_has_another_name, _file_is_a_fifo,
                                   _file_others_write, _older_file_is_a_folder,
                                   _folder_read_only])
def test_a_log_that_cannot_be_written_changes_no_decision_and_doctor_says_so(tree, capsys,
                                                                          monkeypatch, spoil):
    _folder(tree).parent.mkdir(parents=True, exist_ok=True)
    spoil(tree)
    try:
        code, out, err = _hook(tree, tree / "phi" / "FAKE-PT-0001.bam")
        assert code == 2 and "protected" in err, (out, err)
        with monkeypatch.context() as m:
            code, out, err = _hook_ask(tree, m)
        assert code == 0 and json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "ask"
        assert [(p.name, p.read_text()) for p in (tree / "pub").iterdir()] in (
            [], [("planted", "")])
        from phiward import doctor
        doctor.main([])
        printed = capsys.readouterr().out
        assert "WARNING: the decision log" in printed, printed
        if spoil is _older_file_is_a_folder:  # the warning names the move and the full path
            older = "~/" + str((_folder(tree) / "decisions.jsonl.1").relative_to(tree / "home"))
            assert f"cannot move to {older} when it reaches 10 MiB" in printed, printed
    finally:
        if _folder(tree).is_dir() and not _folder(tree).is_symlink():
            os.chmod(_folder(tree), 0o700)  # so the tree can be removed


@pytest.mark.parametrize("older_is_a_link", [False, True])
def test_a_full_log_moves_to_the_older_file_and_the_new_one_says_so(tree, older_is_a_link):
    from phiward import decisionlog
    decisionlog.record("hook", "deny", "error")
    older = _log(tree).with_name("decisions.jsonl.1")
    target = tree / "pub" / "older-target.txt"
    if older_is_a_link:  # the move replaces the link itself: doctor has nothing to say
        target.write_text("FAKE-PT-0001\n")
        os.symlink(target, older)
        assert decisionlog.doctor_lines() == []
    with open(_log(tree), "r+b") as fh:
        fh.truncate(decisionlog.LIMIT + 1)  # sparse: no disk used
    decisionlog.record("hook", "ask", "protected-paths")
    assert not older.is_symlink()
    assert older.stat().st_size == decisionlog.LIMIT + 1
    if older_is_a_link:
        assert target.read_text() == "FAKE-PT-0001\n"
    assert [(e["decision"], e["rule"]) for e in _entries(tree)] == [
        ("rotated", "size_limit"), ("ask", "protected-paths")]


@pytest.mark.parametrize("address,rule", [
    ("x", "not_an_address"), ("64:ff9b:1::1", "translated"), ("192.0.2.7", "own_address"),
    ("127.0.0.1", "local"), ("240.0.0.1", "not_public"), ("10.0.0.5", "private")])
def test_each_reason_the_proxy_refuses_an_address_has_its_rule(address, rule):
    from phiward import netproxy
    import ipaddress
    why = netproxy.address_problem(address, {ipaddress.ip_address("192.0.2.7")})
    assert netproxy.LOG_RULES[why] == rule


def test_the_proxy_answers_a_refusal_before_it_writes_the_log(tree, monkeypatch):
    import threading
    from phiward import decisionlog
    entered, release, done = threading.Event(), threading.Event(), threading.Event()

    def stalled(*a, **k):
        entered.set()
        release.wait(10)
        done.set()
    monkeypatch.setattr(decisionlog, "record", stalled)
    try:
        line = _proxy_line(timeout=3)  # a stalled log must not hold the answer back
        # the proxy's worker reaches the log while this stand-in is still in place, and ends
        # before the test does (Proxy.close does not join its workers)
        assert entered.wait(10)
    finally:
        release.set()
        assert done.wait(10)
    assert b" 403 " in line, line


class _JobSpool:
    """A spool with one request (`body`), or one it cannot read (`body` None)."""

    path = "/made-up/spool"

    def __init__(self, body, cancelled=False, unknown_from=0):
        self.body, self.cancelled = body, cancelled
        # from this lookup of a cancel marker on (1: the first), it fails (not "not found")
        self.unknown_from, self.lookups, self.done = unknown_from, 0, None

    def read_request(self, name):
        from phiward import broker
        if self.body is None:
            raise broker.SpoolError("not a request")
        return self.body

    def exists(self, name):
        return self.cancelled and name.startswith("cancel-")

    def found(self, name):
        if name.startswith("cancel-"):
            self.lookups += 1
            if self.unknown_from and self.lookups >= self.unknown_from:
                raise OSError(errno.EIO, "Input/output error")
        return self.exists(name)

    def unlink(self, name):
        pass

    def write_new(self, name, data):
        self.done = json.loads(data)


@pytest.mark.parametrize("case,want", [
    ("unreadable", [("refuse", "bad_request", None)]),
    ("cancelled", [("refuse", "cancelled", None)]),
    ("crashed", [("failed", "error", None)]),
    ("ran", [("ran", "run", 0)]),
    ("cancel-unknown-before", [("failed", "error", None)]),
    ("cancel-unknown-while", [("ran", "run", 3)])])
def test_each_gateway_request_gets_one_entry(tree, monkeypatch, case, want):
    """`cancel-unknown-*`: a cancel marker that cannot be looked up (an error other than not
    found), before the command starts or while it runs, is never taken for "not cancelled": the
    request is refused or stopped, and its output says why and what to do."""
    from phiward import broker, run
    body = {"cmd": "run", "args": ["--", "true"], "cwd": str(tree / "repo")}
    spool = _JobSpool(None if case == "unreadable" else body, cancelled=case == "cancelled",
                      unknown_from={"cancel-unknown-before": 1,
                                    "cancel-unknown-while": 2}.get(case, 0))
    b = broker.Broker(spool, io.StringIO())
    ran = []
    if case == "crashed":
        monkeypatch.setattr(run, "execute", lambda *a, **k: 1 / 0)
    else:
        # the command's own checks of its cancel marker, while it runs
        monkeypatch.setattr(run, "execute",
                            lambda args, cwd, env, out, cancelled, programs=None: ran.append(1) or
                            (130 if cancelled() else 0))
    fd = os.open(str(tree / "out.log"), os.O_WRONLY | os.O_CREAT, 0o600)
    b.run_job("r1", fd)
    b.notes.join()
    got = [(e["decision"], e["rule"], e.get("exit")) for e in _entries(tree)]
    assert got == want
    if case.startswith("cancel-unknown"):
        out = (tree / "out.log").read_text()
        assert spool.done == {"v": 1, "exit": 3} and ran == ([1] if case.endswith("while") else []), out
        assert "cancel marker cannot be looked up (Input/output error)" in out, out
        assert "restarts the broker" in out and spool.path not in out, out


class _ClaimSpool(_JobSpool):
    """A spool folder whose output file for a request already exists (a refusal at claim)."""

    def __init__(self, path, body):
        super().__init__(body)
        self.fd, self.written = os.open(path, os.O_RDONLY | os.O_DIRECTORY), []

    def exists(self, name):
        return False

    found = exists  # a lookup that fails is never asked for here

    def create(self, name):
        raise OSError("exists")

    def write_new(self, name, data):
        self.written.append(name)


@pytest.mark.parametrize("step", ["claim", "run_job"])
def test_a_stalled_log_holds_back_no_answer_of_the_broker(tree, monkeypatch, step):
    import threading
    from phiward import broker, decisionlog, run
    entered, release = threading.Event(), threading.Event()

    def stalled(*a, **k):
        entered.set()
        release.wait(10)
    monkeypatch.setattr(decisionlog, "record", stalled)
    monkeypatch.setattr(run, "execute", lambda *a, **k: 0)
    spool = tree / "spool"
    spool.mkdir()
    (spool / "req-r1.json").write_text("")
    body = {"cmd": "run", "args": ["--", "true"], "cwd": str(tree / "repo")}
    b = broker.Broker(_ClaimSpool(str(spool), body), io.StringIO())
    if step == "claim":
        go = lambda: b.claim("r1", "req-r1.json")  # noqa: E731
    else:
        fd = os.open(str(tree / "out.log"), os.O_WRONLY | os.O_CREAT, 0o600)
        go = lambda: b.run_job("r1", fd)  # noqa: E731
    import threading as t
    th = t.Thread(target=go, daemon=True)
    th.start()
    try:
        th.join(3)
        assert not th.is_alive(), "the broker waited on the log"
        assert b.spool.written == ["done-r1.json"]
        assert entered.wait(10)  # the entry still reaches the log
    finally:
        release.set()
        th.join(10)
        b.notes.join()
        os.close(b.spool.fd)


def test_a_broker_that_stops_writes_the_entries_that_wait(tree, monkeypatch):
    import threading
    from phiward import broker, decisionlog
    real, slow = decisionlog.record, threading.Event()

    def record(*a, **k):
        slow.wait(0.3)  # a slow log, not a stalled one
        real(*a, **k)
    monkeypatch.setattr(decisionlog, "record", record)
    b = broker.Broker(_Spool(), io.StringIO())
    b.note("refuse", "busy")
    b.drain()  # what the broker does when it stops
    assert [(e["decision"], e["rule"]) for e in _entries(tree)] == [("refuse", "busy")]


def test_a_line_left_without_its_end_does_not_swallow_the_next_entry(tree):
    _folder(tree).mkdir(parents=True, mode=0o700)
    _log(tree).write_text('{"time": "2026-')  # a write the disk cut short
    _hook(tree, tree / "phi" / "FAKE-PT-0001.bam")
    last = json.loads(_log(tree).read_text().splitlines()[-1])
    assert (last["layer"], last["decision"]) == ("hook", "deny")


# ---- the broker's own log -----------------------------------------------------------------------

@pytest.mark.parametrize("stderr_is_the_log", [False, True], ids=["pipe", "login-service"])
def test_a_full_broker_log_moves_to_the_older_file_and_says_so(tree, monkeypatch,
                                                               stderr_is_the_log):
    """The broker that writes broker.log (the login service's) moves it to broker.log.1 when it
    is full, and says so. Another broker (its own spool, the same home: its output goes
    elsewhere) leaves that log alone: it is not its own to move."""
    spool = tempfile.mkdtemp(prefix="ags-", dir="/tmp")
    os.rmdir(spool)
    monkeypatch.setenv("PHIWARD_SPOOL", spool)
    monkeypatch.setenv("PHIWARD_DIALOG", "/nonexistent/phiward-test-dialog")
    _folder(tree).mkdir(parents=True, mode=0o700)
    logf = _folder(tree) / "broker.log"
    with open(logf, "wb") as fh:
        fh.write(b"[broker 12:00:00] an old line\n")
        fh.truncate(50 * 1024 * 1024 + 1)  # sparse: no disk used
    env = dict(os.environ, PYTHONPATH=SRC)
    err = open(logf, "ab") if stderr_is_the_log else subprocess.PIPE
    p = subprocess.Popen([sys.executable, "-m", "phiward", "broker"], cwd=str(tree / "home"),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err, env=env)
    try:
        alive = os.path.join(spool, "broker.alive")
        for _ in range(200):
            if os.path.exists(alive) or p.poll() is not None:
                break
            time.sleep(0.05)
        assert p.poll() is None and os.path.exists(alive), "the broker did not start"
    finally:
        p.terminate()
        said = (p.communicate(timeout=60)[1] or b"").decode()
        if stderr_is_the_log:
            err.close()
        shutil.rmtree(spool, ignore_errors=True)
    older = logf.with_name("broker.log.1")
    if not stderr_is_the_log:
        assert not older.exists() and logf.stat().st_size == 50 * 1024 * 1024 + 1
        assert "broker.log" not in said, said
        return
    assert older.stat().st_size == 50 * 1024 * 1024 + 1
    if stderr_is_the_log:
        said = logf.read_text()
    lines = said.splitlines()
    assert lines and "broker.log.1" in lines[0], said
    assert all(re.match(r"\[broker \d{4}-\d\d-\d\d \d\d:\d\d:\d\d\] ", ln) for ln in lines), said
