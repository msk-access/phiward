"""The broker's version in its status file (pre-release P7): after an upgrade, a broker that
still runs keeps the old code. Doctor and `doctor --headless` say so when the running broker's
version differs from doctor's own, or is missing (an older broker writes none). This process
stands in for the running broker: it writes the status file and the spool's heartbeat.
A gateway command says the same step: a broker whose installed code changed refuses each
request, and the client names the step when a broker from before that check answers."""

import io
import json
import os
import shutil
import socket
import threading
import time

import pytest

from phiward import __version__, broker, config, doctor, procinfo

RESTART = "(cd ~ && phiward broker --service --write)"


def _stand_in_broker(version):
    """A live broker (this process) that wrote the status file, with `version` or none."""
    me = procinfo.info(os.getpid())
    st = {"v": 1, "pid": os.getpid(), "start": me[1], "host": socket.gethostname(),
          "config": config.user_config_path(), "cache": config.cache_dir(),
          "spool": config.spool_dir(), "roots": config.load("/").user_roots,
          "patterns": config.load("/").user_patterns}
    if version is not None:
        st["version"] = version
    os.makedirs(os.path.dirname(config.status_path()), mode=0o700, exist_ok=True)
    with open(config.status_path(), "w", encoding="utf-8") as fh:
        json.dump(st, fh)
    os.chmod(config.status_path(), 0o600)
    os.makedirs(config.spool_dir(), mode=0o700, exist_ok=True)
    with open(os.path.join(config.spool_dir(), "broker.alive"), "w"):
        pass
    assert broker.running(config.spool_dir()) == "here"


def _doctor(tree, monkeypatch, capsys):
    monkeypatch.chdir(tree / "repo")
    doctor.main([])
    return capsys.readouterr().out


def _version_lines(out):
    return [ln for ln in out.splitlines() if "broker" in ln and "version" in ln]


def test_the_status_file_holds_the_version(tree):
    assert broker._status()["version"] == __version__


def test_the_reader_keeps_the_version(tree):
    _stand_in_broker("0.0.1")
    assert broker.read_status(config.spool_dir()).get("version") == "0.0.1"


@pytest.mark.parametrize("version", ["0.0.1", None])
def test_doctor_warns_on_another_or_a_missing_version(tree, monkeypatch, capsys, version):
    _stand_in_broker(version)
    lines = _version_lines(_doctor(tree, monkeypatch, capsys))
    assert len(lines) == 1 and lines[0].startswith("WARNING: "), lines
    assert RESTART in lines[0] and "stop and start `phiward broker`" in lines[0], lines
    assert __version__ in lines[0], lines
    if version:
        assert version in lines[0], lines


def test_doctor_is_silent_on_the_same_version(tree, monkeypatch, capsys):
    _stand_in_broker(__version__)
    out = _doctor(tree, monkeypatch, capsys)
    assert "broker: running" in out, out
    assert _version_lines(out) == [], out


@pytest.mark.parametrize("version", ["0.0.1", None])
def test_headless_names_another_or_a_missing_version(tree, version):
    _stand_in_broker(version)
    probs = [p for p in doctor.headless_problems(str(tree / "repo"), str(tree / "home"))
             if "version" in p]
    assert len(probs) == 1 and RESTART in probs[0], probs


def test_a_status_that_cannot_be_read_while_the_broker_runs_counts_as_missing(
        tree, monkeypatch, capsys):
    # `running` says yes, the read just after it fails (the file replaced or gone between them)
    _stand_in_broker(__version__)
    monkeypatch.setattr(broker, "read_status", lambda spool=None: {})
    probs = [p for p in doctor.headless_problems(str(tree / "repo"), str(tree / "home"))
             if "version" in p]
    assert len(probs) == 1 and RESTART in probs[0], probs
    lines = _version_lines(_doctor(tree, monkeypatch, capsys))
    assert len(lines) == 1 and lines[0].startswith("WARNING: "), lines


def test_no_version_line_when_no_broker_runs(tree, monkeypatch, capsys):
    assert not broker.running(config.spool_dir())
    out = _doctor(tree, monkeypatch, capsys)
    assert _version_lines(out) == [], out
    probs = doctor.headless_problems(str(tree / "repo"), str(tree / "home"))
    assert not [p for p in probs if "version" in p], probs


def test_headless_is_silent_on_the_same_version(tree):
    _stand_in_broker(__version__)
    probs = doctor.headless_problems(str(tree / "repo"), str(tree / "home"))
    assert not [p for p in probs if "version" in p], probs


# ---- the gateway command's own step -------------------------------------------------------------

def _upgrade(pkg, how):
    if how == "changed":
        (pkg / "copying.py").write_text("NEW = 1\n")
    elif how == "added":
        (pkg / "guards" / "fake_new.py").write_text("NEW = 1\n")
    elif how == "gone":
        shutil.rmtree(pkg)
    elif how == "same content":  # the same release installed again
        text = (pkg / "copying.py").read_bytes()
        (pkg / "copying.py").unlink()
        (pkg / "copying.py").write_bytes(text)
        (pkg / "__pycache__").mkdir(exist_ok=True)
        (pkg / "__pycache__" / "copying.fake.pyc").write_bytes(b"x")


@pytest.mark.parametrize("cmd", ["run", "copy"])
@pytest.mark.parametrize("how,refused", [("changed", True), ("added", True), ("gone", True),
                                         ("gone before the start", True),
                                         ("same content", False)])
def test_a_broker_whose_code_changed_refuses_with_the_step(tree, tmp_path, monkeypatch, how,
                                                           refused, cmd):
    """The files of the package this broker started from (a copy here) change while it runs: no
    command starts in a mix of old and new code. What cannot be read never counts as the same."""
    from phiward import confine, copying, run
    pkg = tmp_path / "site" / "phiward"
    shutil.copytree(os.path.dirname(broker.__file__), pkg,
                    ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(broker, "__file__", str(pkg / "broker.py"))
    monkeypatch.setattr(confine, "landlock_problem", lambda: "")
    ran = []
    for mod in (run, copying):
        monkeypatch.setattr(mod, "execute", lambda *a, **k: ran.append(1) or 0)
    if how == "gone before the start":
        shutil.rmtree(pkg)
    spool = broker.Spool(str(tmp_path / "spool"))
    b = broker.Broker(spool, io.StringIO())
    _upgrade(pkg, how)
    rid = "ab" * 16
    with open(os.path.join(spool.path, f"req-{rid}.json"), "w", encoding="utf-8") as fh:
        json.dump({"v": 1, "cmd": cmd, "args": ["--", "true"], "cwd": str(tree / "repo"),
                   "env": {}}, fh)
    b.claim(rid, f"req-{rid}.json")
    b.run_job(*b.jobs.get(timeout=5))
    with open(os.path.join(spool.path, f"out-{rid}.log"), encoding="utf-8") as fh:
        text = fh.read()
    with open(os.path.join(spool.path, f"done-{rid}.json"), encoding="utf-8") as fh:
        code = json.load(fh)["exit"]
    if refused:
        assert ran == [] and code == 3, text
        assert text.startswith("refused: ") and RESTART in text, text
        assert "stop and start `phiward broker`" in text, text
        assert str(tmp_path) not in text, text
    else:
        assert ran == [1] and code == 0 and text == "", text


@pytest.mark.parametrize("name,reply,step", [
    ("run", {"exit": 3}, True), ("copy", {"exit": 3}, True), ("copy", {"exit": 1}, True),
    ("run", {"exit": 1}, False),  # the command's own code (`grep -c`, no match): only its output
    ("run", {"exit": 0}, False), ("copy", {"exit": 0}, False),
    ("run", {"v": 1, "exit": 3}, False), ("copy", {"v": 1, "exit": 1}, False)])
def test_the_client_names_the_step_when_an_older_broker_answers(tree, monkeypatch, name, reply,
                                                                step):
    """A broker of 0.2.0b3 or older writes a done file with no `v`: after an upgrade its
    commands fail with `run failed (AttributeError)` and nothing else. The exit code stays."""
    spool = tree / "spool"
    spool.mkdir(mode=0o700)
    monkeypatch.setenv("PHIWARD_SPOOL", str(spool))
    (spool / "broker.alive").touch()

    def answer():
        for _ in range(500):
            reqs = list(spool.glob("req-*.json"))
            if reqs:
                rid = reqs[0].name[4:-5]
                (spool / f"out-{rid}.log").write_text(f"{name} failed (AttributeError)\n")
                (spool / "tmp").write_text(json.dumps(reply))
                os.rename(spool / "tmp", spool / f"done-{rid}.json")
                return
            time.sleep(0.01)
    t = threading.Thread(target=answer)
    t.start()
    out = io.StringIO()
    code = broker.client(name, ["--", "true"], out)
    t.join()
    first, *rest = out.getvalue().splitlines()
    assert code == reply["exit"] and first == f"{name} failed (AttributeError)"
    if step:
        assert len(rest) == 1 and rest[0].startswith(f"{name}: "), rest
        assert RESTART in rest[0] and "stop and start `phiward broker`" in rest[0], rest
    else:
        assert rest == []
