"""setup downloads the pinned micromamba (under the fix's one yes).

`claude_env.fetch` reads the conda-forge package with the standard library, into a new file in a
fresh work folder (O_EXCL|O_NOFOLLOW), with a socket timeout, an overall deadline and a size cap.
The package is checked against its pinned sha256 before anything is unpacked. Then only the
regular file `bin/micromamba` is taken from it, and checked against its own pinned sha256 before
it is made runnable and moved to `~/.phiward/tools/micromamba` (a rename, never through a link).
Anything else refuses, with the manual steps and the bundle's way, and nothing runs.

A made-up opener stands in for the network: it never reaches it.
"""

import bz2
import hashlib
import io
import os
import shlex
import socket
import stat
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request

import pytest

from phiward import claude_env

GOOD = b"FAKE-micromamba\n" * 100
MEMBER = "bin/micromamba"


def package(*members):
    """A made-up .tar.bz2 of (name, bytes) files, or (name, tar type, link target) others."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:bz2") as tf:
        for name, what, *link in members:
            ti = tarfile.TarInfo(name)
            if link:
                ti.type, ti.linkname = what, link[0]
                tf.addfile(ti)
            else:
                ti.size, ti.mode = len(what), 0o755
                tf.addfile(ti, io.BytesIO(what))
    return buf.getvalue()


PKG = package(("info/index.json", b"{}"), (MEMBER, GOOD))


def _pin(monkeypatch, data):
    """`data` is the package phiward pins."""
    monkeypatch.setattr(claude_env, "MICROMAMBA_PKG_SHA256", hashlib.sha256(data).hexdigest(),
                        raising=False)


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def opener(data=PKG, seen=None, error=None):
    def urlopen(url, timeout=None):
        if seen is not None:
            seen.append((url, timeout))
        if error is not None:
            raise error
        return Resp(data)
    return urlopen


@pytest.fixture
def home(tree, monkeypatch):
    from phiward import selfcheck
    h = tree / "home"
    os.chmod(h, 0o755)
    monkeypatch.setattr(selfcheck, "_home", lambda: str(h))
    monkeypatch.setattr(claude_env, "MICROMAMBA_SHA256", hashlib.sha256(GOOD).hexdigest())
    _pin(monkeypatch, PKG)
    return h


def _tool(home):
    return home / ".phiward" / "tools" / "micromamba"


def _left(home):
    parent = home / ".phiward" / "claude-env-new"
    return os.listdir(parent) if parent.exists() else []


def test_the_pinned_file_is_placed_runnable_and_checked(home):
    seen = []
    assert claude_env.fetch(str(home), opener(seen=seen)) is None
    t = _tool(home)
    assert t.read_bytes() == GOOD and stat.S_IMODE(t.stat().st_mode) == 0o700
    assert stat.S_IMODE(t.parent.stat().st_mode) == 0o700
    assert seen == [(claude_env.MICROMAMBA_URL, claude_env.FETCH_TIMEOUT)], seen
    assert 0 < claude_env.FETCH_TIMEOUT <= 60
    assert not _left(home)  # the work folder is gone
    assert claude_env.tool_problem(str(home)) is None


def _refused(home, r):
    """Refused, nothing in place or left behind, and both ways on are named."""
    assert r is not None and not r.ok, r
    assert not os.path.lexists(_tool(home)) and not _left(home)
    assert claude_env.MICROMAMBA_URL in r.text and "--bubblewrap-bundle" in r.text, r.text


# the last one holds the pinned binary, and is still not the pinned package
@pytest.mark.parametrize("data", [b"FAKE-other\n", PKG[:-7], GOOD,
                                  package((MEMBER, GOOD), ("FAKE-more", b"x"))],
                         ids=["wrong", "truncated", "bare-binary", "other-package"])
def test_bytes_that_are_not_the_pinned_ones_are_refused(home, data):
    _refused(home, claude_env.fetch(str(home), opener(data)))


@pytest.mark.parametrize("data", [
    package((MEMBER, GOOD + b"x")),
    package(("FAKE/bin/micromamba", GOOD)),
    package(("FAKE-real", GOOD), (MEMBER, tarfile.SYMTYPE, "../FAKE-real")),
    package(("FAKE-real", GOOD), (MEMBER, tarfile.LNKTYPE, "FAKE-real")),
    package((MEMBER, tarfile.DIRTYPE, "")),
    bz2.compress(b"FAKE-not a tar file"),
    PKG[:len(PKG) // 2],
    b"FAKE-not bzip2",
], ids=["other-binary", "no-member", "symlink", "hardlink", "folder", "not-tar", "truncated",
        "not-bzip2"])
def test_a_pinned_package_without_the_pinned_binary_is_refused(home, monkeypatch, data):
    _pin(monkeypatch, data)
    _refused(home, claude_env.fetch(str(home), opener(data)))


def test_only_the_one_file_is_taken_from_the_package(home, tmp_path, monkeypatch):
    data = package(("../FAKE-up", b"x"), (str(tmp_path / "FAKE-abs"), b"x"), ("bin/bwrap", b"x"),
                   (MEMBER, GOOD), ("../../tools/FAKE-late", b"x"))
    _pin(monkeypatch, data)
    assert claude_env.fetch(str(home), opener(data)) is None
    assert _tool(home).read_bytes() == GOOD
    assert os.listdir(_tool(home).parent) == ["micromamba"]
    assert sorted(os.listdir(home / ".phiward")) == ["claude-env-new", "tools"] and not _left(home)
    assert not (tmp_path / "FAKE-abs").exists()


def test_a_python_without_bz2_is_refused_before_the_download(home, monkeypatch):
    monkeypatch.setitem(sys.modules, "bz2", None)  # what `import bz2` finds: ImportError
    seen = []
    r = claude_env.fetch(str(home), opener(seen=seen))
    _refused(home, r)
    assert "bz2" in r.text and not seen, (r.text, seen)


def test_the_printed_steps_put_the_pinned_binary_in_place(home, tmp_path):
    # the commands as printed, in a shell; curl and bzip2 (GNU tar runs it) are stubs, so the
    # test needs neither the network nor a bzip2 on the machine
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    (tmp_path / "FAKE.tar.bz2").write_bytes(PKG)
    py = shlex.quote(sys.executable)
    for name, body in (
            ("curl", f'echo "$@" > {tmp_path}/curl-args; exec cat {tmp_path}/FAKE.tar.bz2'),
            ("bzip2", f"exec {py} -c 'import bz2, sys; sys.stdout.buffer.write("
                      "bz2.decompress(sys.stdin.buffer.read()))'")):
        (stubs / name).write_text(f"#!/bin/sh\n{body}\n")
        (stubs / name).chmod(0o755)
    _tool(home).parent.mkdir(parents=True)
    _tool(home).write_bytes(b"FAKE-partial")  # a wrong file from an earlier try
    text = claude_env.tool_problem(str(home)).text
    cmds = "\n".join(ln for ln in text.split("\n") if ln.startswith("  "))
    r = subprocess.run(["/bin/sh", "-ec", cmds], capture_output=True, text=True, timeout=60,
                       env={"HOME": str(home), "PATH": f"{stubs}:/usr/bin:/bin"})
    assert r.returncode == 0, (cmds, r.stderr)
    assert claude_env.MICROMAMBA_URL in (tmp_path / "curl-args").read_text()
    assert claude_env.tool_problem(str(home)) is None
    assert stat.S_IMODE(_tool(home).stat().st_mode) == 0o700
    assert os.listdir(_tool(home).parent) == ["micromamba"]


def test_a_link_at_the_target_is_never_written_through(home, tmp_path):
    other = tmp_path / "FAKE-elsewhere"
    other.write_text("FAKE-mine\n")
    _tool(home).parent.mkdir(parents=True)
    os.symlink(other, _tool(home))
    r = claude_env.fetch(str(home), opener())
    assert r is not None and not r.ok, r
    assert os.path.islink(_tool(home)) and other.read_text() == "FAKE-mine\n"


def test_a_tools_folder_that_is_a_link_is_refused(home, tmp_path):
    other = tmp_path / "FAKE-tools"
    other.mkdir()
    (home / ".phiward").mkdir(mode=0o700)
    os.symlink(other, home / ".phiward" / "tools")
    r = claude_env.fetch(str(home), opener())
    assert r is not None and not r.ok and not os.listdir(other), r


@pytest.mark.parametrize("size", [len(PKG), len(GOOD)], ids=["package", "binary"])
def test_a_file_larger_than_the_cap_is_refused(home, monkeypatch, size):
    assert len(PKG) < len(GOOD)  # so the second case downloads the whole package
    monkeypatch.setattr(claude_env, "FETCH_CAP", size - 1)
    r = claude_env.fetch(str(home), opener())
    assert r is not None and not r.ok and "larger" in r.text, r
    assert not os.path.lexists(_tool(home)) and not _left(home)


def test_a_server_that_does_not_answer_is_refused(home):
    r = claude_env.fetch(str(home), opener(error=socket.timeout("timed out")))
    assert r is not None and not r.ok and "timeout" in r.text, r
    assert not os.path.lexists(_tool(home)) and not _left(home)


def test_a_download_past_the_deadline_is_refused(home, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(claude_env.time, "monotonic", lambda: clock[0])

    class Slow(Resp):
        def read1(self, n=-1):
            clock[0] += claude_env.FETCH_DEADLINE / 3
            return super().read1(16)
    r = claude_env.fetch(str(home), lambda url, timeout=None: Slow(PKG))
    assert r is not None and not r.ok and "longer" in r.text, r
    assert not os.path.lexists(_tool(home)) and not _left(home)


def test_a_wrong_file_of_ones_own_is_replaced(home):
    _tool(home).parent.mkdir(parents=True)
    _tool(home).write_bytes(b"FAKE-partial")
    assert claude_env.fetch(str(home), opener()) is None
    assert _tool(home).read_bytes() == GOOD


def test_make_says_when_the_tool_can_be_fetched(home, monkeypatch):
    from phiward import hidden
    monkeypatch.setattr(hidden, "_platform", lambda: ("linux", "x86_64"))
    monkeypatch.setattr(claude_env, "_env_home", lambda: str(home))
    r = claude_env.make(str(home))
    assert not r.ok and r.fetch, r


def test_tests_never_reach_the_network(home):
    # conftest replaces the opener for every test: a test that runs setup's real fetch refuses
    r = claude_env.fetch(str(home))
    assert r is not None and not r.ok and not os.path.lexists(_tool(home)), r


def test_a_slow_drip_is_cut_off_by_the_deadline(home, monkeypatch):
    # a read of 64 KiB can wait for its bytes one by one, each under the socket timeout: the
    # deadline must hold inside it too (a local made-up server, no network)
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    def serve():
        c, _ = srv.accept()
        c.recv(4096)
        c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n")
        try:
            for _ in range(25):
                c.sendall(b"x")
                time.sleep(0.2)
        except OSError:
            pass
        finally:
            c.close()
            srv.close()
    threading.Thread(target=serve, daemon=True).start()
    monkeypatch.setattr(claude_env, "FETCH_TIMEOUT", 2)
    monkeypatch.setattr(claude_env, "FETCH_DEADLINE", 1)
    start = time.monotonic()
    r = claude_env.fetch(str(home), lambda url, timeout: urllib.request.urlopen(
        f"http://127.0.0.1:{port}/", timeout=timeout))
    assert r is not None and not r.ok and "longer" in r.text, r
    assert time.monotonic() - start < 2.5
    assert not os.path.lexists(_tool(home)) and not _left(home)


def test_a_phiward_folder_that_is_a_link_is_refused(home):
    other = home / "FAKE-elsewhere"
    other.mkdir(mode=0o700)
    os.symlink(other, home / ".phiward")
    r = claude_env.fetch(str(home), opener())
    assert r is not None and not r.ok, r
    assert not os.listdir(other), os.listdir(other)
