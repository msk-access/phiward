"""The broker's config fingerprint in its status file: the broker refuses requests once the
config changed since it started, so doctor (text, `--headless`, `--json`) says when the running
broker's fingerprint is not the current config's, with one step (restart the broker). A status
file without the fingerprint (an older broker) is "cannot tell", never "fine". This process
stands in for the running broker: it writes the status file and the spool's heartbeat."""

import json
import os
import socket

import pytest

from phiward import __version__, broker, config, doctor, procinfo

RESTART = "(cd ~ && phiward broker --service --write)"


def _stand_in_broker(fingerprint, path=None):
    """A live broker (this process) of this version that wrote the status file, with
    `fingerprint` or none."""
    me = procinfo.info(os.getpid())
    st = {"v": 1, "version": __version__, "pid": os.getpid(), "start": me[1],
          "host": socket.gethostname(), "config": config.user_config_path(),
          "cache": config.cache_dir(), "spool": config.spool_dir(),
          "roots": config.load("/").user_roots, "patterns": config.load("/").user_patterns,
          "path": path if path is not None else broker.command_env().get("PATH", "")}
    if fingerprint is not None:
        st["config_print"] = fingerprint
    os.makedirs(os.path.dirname(config.status_path()), mode=0o700, exist_ok=True)
    with open(config.status_path(), "w", encoding="utf-8") as fh:
        json.dump(st, fh)
    os.chmod(config.status_path(), 0o600)
    os.makedirs(config.spool_dir(), mode=0o700, exist_ok=True)
    with open(os.path.join(config.spool_dir(), "broker.alive"), "w"):
        pass
    assert broker.running(config.spool_dir()) == "here"


def _current():
    return broker.config_print(broker.command_env().get("PATH", ""))


def _doctor(tree, monkeypatch, capsys):
    monkeypatch.chdir(tree / "repo")
    doctor.main([])
    return capsys.readouterr().out


def _json(tree, monkeypatch, capsys):
    monkeypatch.chdir(tree / "repo")
    doctor.main(["--json"])
    return json.loads(capsys.readouterr().out)


def _lines(out):
    return [ln for ln in out.splitlines() if "broker" in ln and "config" in ln
            and ("changed" in ln or "cannot tell" in ln)]


def _headless(tree):
    probs = doctor.headless_problems(str(tree / "repo"), str(tree / "home"))
    notes = doctor.headless_notes(str(tree / "repo"))
    pick = lambda xs: [x for x in xs if "broker" in x and "config" in x  # noqa: E731
                       and ("changed" in x or "cannot tell" in x)]
    return pick(probs), pick(notes)


def test_the_status_file_holds_the_fingerprint_a_hash_only(tree):
    fp = _current()
    st = broker._status(fp)
    assert st["config_print"] == fp
    assert len(fp) == 64 and all(c in "0123456789abcdef" for c in fp)
    broker.write_status(None, fp)
    with open(config.status_path(), encoding="utf-8") as fh:
        assert json.load(fh)["config_print"] == fp


def test_the_broker_writes_the_fingerprint_it_took_at_start(tree, monkeypatch):
    b = broker.Broker.__new__(broker.Broker)
    real = broker.write_status

    def write_status(last=None, fingerprint=None, path=None):
        got = real(last, fingerprint, path)
        b.stopping = True  # a stop signal comes now: the loop never starts
        return got
    monkeypatch.setattr(broker, "write_status", write_status)
    b.config_print = "ab" * 32
    b.path = "/usr/bin:/bin"
    b.stopping = False  # a broker stopped before it serves writes no status
    # (test_v2_spool_ownership.py::test_a_broker_stopped_in_its_start_writes_no_status)
    b.max_jobs = 0
    b.log = open(os.devnull, "w")
    b.spool = None
    b.ready_line = lambda: ""
    b.serve()
    with open(config.status_path(), encoding="utf-8") as fh:
        assert json.load(fh)["config_print"] == "ab" * 32


def test_the_reader_keeps_only_a_hash(tree):
    _stand_in_broker("0" * 64)
    assert broker.read_status(config.spool_dir()).get("config_print") == "0" * 64
    _stand_in_broker("/a/path/not/a/hash")
    assert "config_print" not in broker.read_status(config.spool_dir())


def test_doctor_warns_when_the_config_changed(tree, monkeypatch, capsys):
    _stand_in_broker("0" * 64)
    lines = _lines(_doctor(tree, monkeypatch, capsys))
    assert len(lines) == 1 and lines[0].startswith("WARNING: "), lines
    assert RESTART in lines[0], lines
    probs, notes = _headless(tree)
    assert len(probs) == 1 and RESTART in probs[0] and not notes, (probs, notes)


def test_doctor_is_silent_when_the_config_is_the_same(tree, monkeypatch, capsys):
    _stand_in_broker(_current())
    out = _doctor(tree, monkeypatch, capsys)
    assert "broker: running" in out, out
    assert _lines(out) == [], out
    assert _headless(tree) == ([], [])


@pytest.mark.parametrize("what", ["config", "ssh_config"])
def test_a_change_after_the_start_is_seen(tree, monkeypatch, capsys, what):
    # also a change of phiward's ssh config alone: queued work must not go to another account
    ssh = tree / "pub" / "FAKE-ssh_config"
    ssh.write_text("Host FAKE-hpc\n  HostName old.example.invalid\n")
    with open(config.user_config_path(), "a", encoding="utf-8") as fh:
        fh.write(f'\n[copy]\nssh_config = "{ssh}"\n')
    _stand_in_broker(_current())
    if what == "ssh_config":
        ssh.write_text("Host FAKE-hpc\n  HostName new.example.invalid\n")
    else:
        with open(config.user_config_path(), "a", encoding="utf-8") as fh:
            fh.write("\n# FAKE-PT-0001 edit\n")
    lines = _lines(_doctor(tree, monkeypatch, capsys))
    assert len(lines) == 1 and lines[0].startswith("WARNING: "), lines


def test_an_old_status_without_the_fingerprint_is_unknown_not_fine(tree, monkeypatch, capsys):
    _stand_in_broker(None)
    lines = _lines(_doctor(tree, monkeypatch, capsys))
    assert len(lines) == 1 and "cannot tell" in lines[0], lines
    assert RESTART in lines[0], lines
    probs, notes = _headless(tree)
    assert not probs and len(notes) == 1 and "cannot tell" in notes[0], (probs, notes)


@pytest.mark.parametrize("fingerprint,want", [("0" * 64, "changed"), (None, "unknown")])
def test_json_says_changed_or_unknown_with_one_step(tree, monkeypatch, capsys, fingerprint,
                                                    want):
    _stand_in_broker(fingerprint)
    rep = _json(tree, monkeypatch, capsys)
    assert rep["broker_config"] == want, rep
    restart = [s for s in rep["steps"] if "restart the broker" in s]
    assert len(restart) == 1 and RESTART in restart[0], rep["steps"]


def test_json_says_current_with_no_step(tree, monkeypatch, capsys):
    _stand_in_broker(_current())
    rep = _json(tree, monkeypatch, capsys)
    assert rep["broker_config"] == "current", rep
    assert not [s for s in rep["steps"] if "restart the broker" in s], rep["steps"]


def test_no_line_when_no_broker_runs(tree, monkeypatch, capsys):
    assert not broker.running(config.spool_dir())
    assert _lines(_doctor(tree, monkeypatch, capsys)) == []
    assert _headless(tree) == ([], [])
    assert _json(tree, monkeypatch, capsys)["broker_config"] is None


# --- the review round: a listed program replaced, a PATH folder doctor runs in, a raise -----

def _alive_status(fp, path):
    me = procinfo.info(os.getpid())
    st = {"v": 1, "version": __version__, "pid": os.getpid(), "start": me[1],
          "host": socket.gethostname(), "config": config.user_config_path(),
          "cache": config.cache_dir(), "spool": config.spool_dir(),
          "roots": [], "patterns": [], "path": path, "config_print": fp}
    os.makedirs(os.path.dirname(config.status_path()), mode=0o700, exist_ok=True)
    with open(config.status_path(), "w", encoding="utf-8") as fh:
        json.dump(st, fh)
    os.chmod(config.status_path(), 0o600)
    os.makedirs(config.spool_dir(), mode=0o700, exist_ok=True)
    open(os.path.join(config.spool_dir(), "broker.alive"), "w").close()
    assert broker.running(config.spool_dir()) == "here"


def test_broker_started_from_home_is_current_when_doctor_runs_in_a_folder_on_path(
        tree, monkeypatch, capsys):
    # the operator keeps a listed program in a folder on PATH (FAKE tools folder) and runs
    # doctor from that folder: the broker (started from home) found the program there
    tools = tree / "repo"
    (tools / "bin").mkdir()
    prog = tools / "bin" / "fakeprog"
    prog.write_text("#!/bin/sh\n")
    prog.chmod(0o755)
    cfg = tree / "home" / "phiward.toml"
    cfg.write_text(cfg.read_text().replace("[shell]", "[broker]\ncommands = [\"fakeprog\"]\n[shell]", 1))
    monkeypatch.setenv("PATH", f"{tools / 'bin'}:/usr/bin:/bin")
    monkeypatch.chdir(tree / "home")            # as the service starts it
    fp = broker.config_print()                    # Broker.__init__
    path = broker.command_env().get("PATH", "")   # _status
    assert str(tools / "bin") in path
    _alive_status(fp, path)
    monkeypatch.chdir(tools)                       # the operator runs doctor here
    st = broker.read_status(config.spool_dir())
    assert broker.config_state(st, "here") == "current", st.get("path")


def test_text_doctor_survives_config_print_raising(tree, monkeypatch, capsys):
    _alive_status("0" * 64, broker.command_env().get("PATH", ""))
    def boom(path=None):
        raise ValueError("FAKE")
    monkeypatch.setattr(broker, "config_print", boom)
    monkeypatch.chdir(tree / "repo")
    doctor.main([])  # must not raise
    assert "cannot tell" in capsys.readouterr().out


def test_headless_survives_config_print_raising(tree, monkeypatch, capsys):
    _alive_status("0" * 64, broker.command_env().get("PATH", ""))
    def boom(path=None):
        raise ValueError("FAKE")
    monkeypatch.setattr(broker, "config_print", boom)
    doctor.headless_problems(str(tree / "repo"), str(tree / "home"))
    doctor.headless_notes(str(tree / "repo"))


def test_json_unknown_when_config_print_raises(tree, monkeypatch, capsys):
    _alive_status("0" * 64, broker.command_env().get("PATH", ""))
    def boom(path=None):
        raise ValueError("FAKE")
    monkeypatch.setattr(broker, "config_print", boom)
    monkeypatch.chdir(tree / "repo")
    doctor.main(["--json"])
    rep = json.loads(capsys.readouterr().out)
    assert rep["broker_config"] == doctor.UNKNOWN
    assert [s for s in rep["steps"] if "restart the broker" in s], json.dumps(rep)[:3000]


def test_config_print_sees_a_listed_program_replaced(tree, monkeypatch):
    # the broker's own refusal (Broker.handle: config_print() != self.config_print) must see a
    # listed program replaced on its PATH; the `path` parameter is shadowed by `for path in files`
    bindir = tree / "home" / "bin"
    bindir.mkdir()
    prog = bindir / "fakeprog"
    prog.write_text("#!/bin/sh\necho one\n")
    prog.chmod(0o755)
    cfg = tree / "home" / "phiward.toml"
    cfg.write_text(cfg.read_text().replace("[shell]", "[broker]\ncommands = [\"fakeprog\"]\n[shell]", 1))
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    monkeypatch.chdir(tree / "home")
    before = broker.config_print()
    prog.unlink()
    prog.write_text("#!/bin/sh\necho FAKE-PT-0001 swapped\n")
    prog.chmod(0o755)
    assert broker.config_print() != before
