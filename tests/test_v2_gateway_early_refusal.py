"""The gateway's early refusal: on a host where the gateway cannot run (Linux without usable
Landlock ABI 2), the broker refuses each request when it claims it, with a line that names the
safe way (`phiward run --remote`), and never starts bwrap. Made-up trees and names only."""

import errno
import io
import json
import os

import pytest

from phiward import broker, confine


# --- the Landlock code: the syscall's result, mapped to a fixed word ----------------------------

@pytest.mark.parametrize("ret, err, code", [
    (-1, errno.ENOSYS, "none"),
    (-1, errno.EOPNOTSUPP, "off"),
    (1, 0, "old"),
    (2, 0, ""),
    (6, 0, ""),
    (-1, errno.EPERM, ""),  # a result it cannot read claims nothing: the helper still decides
])
def test_the_landlock_result_maps_to_a_fixed_code(ret, err, code):
    assert confine._landlock_code(ret, err) == code


@pytest.mark.parametrize("system", ["Darwin", "FreeBSD"])
def test_no_code_off_linux_even_when_sys_platform_says_linux(monkeypatch, system):
    """It keys on platform.system(): tests patch sys.platform, and syscall 444 is another call
    on macOS."""
    import platform
    import sys
    monkeypatch.setattr(platform, "system", lambda: system)
    monkeypatch.setattr(sys, "platform", "linux")
    assert confine.landlock_problem() == ""


# --- the broker refuses at claim ----------------------------------------------------------------

def _broker(tmp_path, monkeypatch, code):
    monkeypatch.setattr(confine, "landlock_problem", lambda: code)

    def never(*a, **k):
        raise AssertionError("the gateway was started")
    monkeypatch.setattr(confine, "gateway_command", never)
    spool = broker.Spool(str(tmp_path / "spool"))
    return broker.Broker(spool, io.StringIO()), spool


def _request(spool, body):
    rid = "ab" * 16
    name = f"req-{rid}.json"
    with open(os.path.join(spool.path, name), "w", encoding="utf-8") as fh:
        json.dump(body, fh)
    return rid, name


RUN = {"v": 1, "cmd": "run", "args": ["--", "cat", "FAKE-PT-0001/a.txt"], "cwd": "/x",
       "env": {}}
PULL_DRY = {"v": 1, "cmd": "copy", "args": ["--dry-run", "hpc:/w/FAKE-PT-0001", "."],
            "cwd": "/x", "env": {}}


@pytest.mark.parametrize("body", [RUN, PULL_DRY], ids=["run", "pull-dry-run"])
@pytest.mark.parametrize("code, why", [
    ("none", "Landlock is not available to the broker"),
    ("off", "lsm="),
    ("old", "ABI 1"),
])
def test_a_code_refuses_the_request_at_claim(tree, tmp_path, monkeypatch, code, why, body):
    b, spool = _broker(tmp_path, monkeypatch, code)
    rid, name = _request(spool, body)
    b.claim(rid, name)
    assert b.jobs.qsize() == 0
    folder = spool.path
    assert not os.path.exists(os.path.join(folder, f"job-{rid}.json"))
    with open(os.path.join(folder, f"done-{rid}.json"), encoding="utf-8") as fh:
        assert json.load(fh) == {"v": 1, "exit": 3}
    with open(os.path.join(folder, f"out-{rid}.log"), encoding="utf-8") as fh:
        line = fh.read()
    assert line.startswith("refused: the gateway cannot run on this host")
    assert why in line
    assert "`phiward run --remote HOST -- CMD`" in line
    assert "FAKE-PT-0001" not in line and "FAKE-PT-0001" not in b.log.getvalue()


def test_no_code_queues_the_request(tree, tmp_path, monkeypatch):
    b, spool = _broker(tmp_path, monkeypatch, "")
    rid, name = _request(spool, RUN)
    b.claim(rid, name)
    assert b.jobs.qsize() == 1
    assert not os.path.exists(os.path.join(spool.path, f"done-{rid}.json"))


def test_the_ready_line_names_the_gateway_reason_first(tree, tmp_path, monkeypatch):
    b, _ = _broker(tmp_path, monkeypatch, "off")
    b.unapproved = ["made-up-tool"]
    line = b.ready_line()
    assert line.startswith("ready, but the gateway cannot run on this host")
    assert "lsm=" in line and "`phiward run --remote" in line
    b, _ = _broker(tmp_path / "2", monkeypatch, "")
    assert b.ready_line() == "ready; requests are read from the spool folder"


# --- the client: the no-broker line keeps its step; no Landlock call ----------------------------

def test_the_client_makes_no_landlock_call(tmp_path, monkeypatch):
    from phiward import wholetool

    def never(*a, **k):
        raise AssertionError("the client made a Landlock call")
    monkeypatch.setattr(confine, "landlock_problem", never)
    monkeypatch.setattr(wholetool, "landlock_abi", never)
    out = io.StringIO()
    env = {"HOME": str(tmp_path), "PHIWARD_SPOOL": str(tmp_path / "no-spool"),
           "PATH": "/usr/bin:/bin"}
    assert broker.client("run", ["--", "true"], out=out, env=env) == 3
    text = out.getvalue()
    assert "no phiward broker is running" in text
    assert "`phiward run --remote HOST -- CMD`" in text


# --- what the sandbox check's probe makes of the two lines --------------------------------------

def _probe(tmp_path, text):
    from test_sandbox_check_judge import _probes
    return _probes(tmp_path, (text, 3))[0]


def test_the_probe_classes_the_gateway_line_as_landlock(tmp_path):
    line = broker.GATEWAY_REFUSED % broker.GATEWAY_REASONS["none"]
    assert _probe(tmp_path, line)["gateway-run"] == "BAD landlock"


def test_the_probe_still_classes_the_no_broker_line_as_no_broker(tmp_path):
    lines = _probe(tmp_path, broker.NO_BROKER.format(name="run").rstrip("\n"))
    assert lines["gateway-run"] == "BAD other" and lines["gateway-why"] == "no-broker", lines


@pytest.mark.parametrize("machine", ["mips64", "alpha"])
def test_no_syscall_on_an_architecture_where_444_is_another_call(monkeypatch, machine):
    """444 is landlock_create_ruleset only where the gateway's seccomp filter is known; elsewhere
    the gateway refuses later, and the broker claims nothing."""
    import ctypes
    import platform
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(confine, "_machine", lambda: machine)

    def never(*a, **k):
        raise AssertionError("a syscall was made")
    monkeypatch.setattr(ctypes, "CDLL", never)
    assert confine.landlock_problem() == ""
