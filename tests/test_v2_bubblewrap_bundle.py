"""The offline route to ~/claude-env: a bundle made on a machine with internet, carried to a node
with none, and installed there.

`phiward setup --bubblewrap-bundle FILE` makes the env as setup does online (the pinned
micromamba, the pinned packages), for linux-64, and packs it into one tar file with links
dereferenced. It prints a code: the first 12 hex digits of the file's sha256.
`phiward setup --bubblewrap-from FILE` on the node refuses a bundle in a place a session can
write, asks for the code and compares it with the bytes it read, unpacks only regular files and
folders into a fresh 0700 folder beside ~/claude-env, then judges, probes and moves it into place
as the online route does.

Made-up trees and tar files built here, the stub micromamba of test_v2_setup_offers (it never
reaches the network), and a stub probe only.
"""

import hashlib
import io
import os
import stat
import tarfile

import pytest

from phiward import bundle, claude_env, hidden, setup_cmd
from test_v2_setup_offers import _calls, lin  # noqa: F401 - the fixture

CODE_LEN = 24  # 96 bits: no file with the same code can be made (a review finding)


class _Term(io.StringIO):
    def isatty(self):
        return True


def _bundle_dir(home):
    d = home / "FAKE-carry"
    d.mkdir(mode=0o700, exist_ok=True)
    return d


def _make(home, name="claude-env.tar.gz"):
    out = _bundle_dir(home) / name
    r = bundle.make_bundle(str(home), str(out), str(home))
    assert r.ok, r.text
    return out, r


def _code(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()[:CODE_LEN]


def _install(home, path, code=None, cwd=None):
    typed = code if code is not None else _code(path)
    return bundle.install_bundle(str(home), str(path), cwd or str(home), lambda: typed)


def _tar(path, members):
    """A made-up bundle: members as (TarInfo, bytes or None)."""
    with tarfile.open(str(path), "w:gz") as tf:
        for ti, data in members:
            tf.addfile(ti, io.BytesIO(data) if data is not None else None)
    os.chmod(str(path), 0o600)
    return path


def _ti(name, kind=tarfile.REGTYPE, mode=0o644, data=b"", linkname=""):
    ti = tarfile.TarInfo(name)
    ti.type, ti.mode, ti.linkname = kind, mode, linkname
    if kind == tarfile.REGTYPE:
        ti.size = len(data)
    return ti, (data if kind == tarfile.REGTYPE else None)


def _good_members():
    out = [_ti("claude-env", tarfile.DIRTYPE, 0o755)]
    for d in ("bin", "lib", "sandbox-bin"):
        out.append(_ti(f"claude-env/{d}", tarfile.DIRTYPE, 0o755))
    for d in ("bin", "sandbox-bin"):
        for n in ("bwrap", "socat"):
            out.append(_ti(f"claude-env/{d}/{n}", mode=0o755, data=b"#!/bin/sh\nexit 0\n"))
    out.append(_ti("claude-env/lib/libcap.so.2", data=b"x"))
    return out


def _nothing_made(home):
    assert not os.path.lexists(claude_env.env_dir(str(home)))
    assert not claude_env.records(str(home))
    parent = claude_env.new_parent(str(home))
    assert not os.path.isdir(parent) or os.listdir(parent) == []


# --- making the bundle ---------------------------------------------------------------------------

def test_the_bundle_is_made_for_linux_64_and_prints_its_code(lin):  # noqa: F811
    out, r = _make(lin)
    c = _code(out)
    assert " ".join(c[i:i + 4] for i in range(0, CODE_LEN, 4)) in r.text  # in groups of four
    calls = _calls(lin)
    assert len(calls) == 2  # the download, then the create from the checked archives
    for c in calls:
        i = c["argv"].index("--platform")
        assert c["argv"][i + 1] == "linux-64"
        assert c["env"].get("CONDA_OVERRIDE_GLIBC") == "2.17"
    assert not os.path.lexists(claude_env.env_dir(str(lin)))  # a bundle, not an env here
    assert stat.S_IMODE(os.stat(out).st_mode) == 0o600
    assert os.listdir(claude_env.new_parent(str(lin))) == []


def test_the_bundle_holds_only_files_and_folders_with_no_group_write(lin):  # noqa: F811
    out, _r = _make(lin)
    with tarfile.open(str(out)) as tf:
        members = tf.getmembers()
    names = {m.name for m in members}
    assert "claude-env/sandbox-bin/bwrap" in names and "claude-env/sandbox-bin/socat" in names
    assert "claude-env/lib/libcap.so.2" in names  # the stub's link, dereferenced
    for m in members:
        assert m.isdir() or m.isfile(), m.name
        assert not m.mode & 0o7022, (m.name, oct(m.mode))
        assert m.name.split("/")[0] == "claude-env"


def test_the_bundle_is_never_written_over_an_existing_file(lin):  # noqa: F811
    out = _bundle_dir(lin) / "FAKE-there.tar.gz"
    out.write_bytes(b"FAKE-keep")
    r = bundle.make_bundle(str(lin), str(out), str(lin))
    assert not r.ok and out.read_bytes() == b"FAKE-keep"
    assert _calls(lin) == []


@pytest.mark.parametrize("where", ["project", "tmp"])
def test_the_bundle_is_not_written_where_a_session_can_write(lin, tree, where):  # noqa: F811
    d = tree / "FAKE-PROJECT" if where == "project" else tree / "tmp"
    d.mkdir(exist_ok=True)
    if where == "project":
        (d / ".git").mkdir()
    r = bundle.make_bundle(str(lin), str(d / "b.tar.gz"), str(lin))
    assert not r.ok and "Next:" in r.text
    assert not (d / "b.tar.gz").exists()
    assert _calls(lin) == []  # refused before anything ran


def test_the_bundle_is_made_only_where_the_pinned_micromamba_runs(lin, monkeypatch):  # noqa: F811
    monkeypatch.setattr(hidden, "_platform", lambda: ("darwin", "arm64"))
    r = bundle.make_bundle(str(lin), str(_bundle_dir(lin) / "b.tar.gz"), str(lin))
    assert not r.ok and "x86_64 Linux" in r.text
    assert _calls(lin) == []


# --- installing it -------------------------------------------------------------------------------

def test_the_right_code_makes_claude_env_and_its_record(lin, monkeypatch):  # noqa: F811
    out, _r = _make(lin)
    probed = []
    monkeypatch.setattr(claude_env, "_probe", lambda b, s: probed.append(b) or ("yes", "", ""))
    r = _install(lin, out)
    assert r.ok, r.text
    home = str(lin)
    assert claude_env.state(home) == "ours"
    # probed where it was unpacked, before the move into place
    assert len(probed) == 1 and probed[0].startswith(claude_env.new_parent(home) + "/")
    assert probed[0].endswith("/claude-env/sandbox-bin/bwrap")
    for d, dirs, files in os.walk(claude_env.env_dir(home)):
        for n in dirs + files:
            st = os.lstat(os.path.join(d, n))
            assert stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)
            assert not st.st_mode & 0o7022
    assert os.listdir(claude_env.new_parent(home)) == []


def test_a_wrong_code_is_refused_and_nothing_is_made(lin):  # noqa: F811
    out, _r = _make(lin)
    wrong = "1" * CODE_LEN if _code(out) != "1" * CODE_LEN else "2" * CODE_LEN
    r = _install(lin, out, code=wrong)
    assert not r.ok and "code" in r.text
    _nothing_made(lin)


def test_a_short_code_is_refused(lin):  # noqa: F811
    out, _r = _make(lin)
    r = _install(lin, out, code=_code(out)[:4])
    assert not r.ok
    _nothing_made(lin)


def test_the_code_is_checked_against_the_bytes_that_are_unpacked(lin):  # noqa: F811
    """A file swapped while setup waits for the code: the bytes it read are the ones it checks
    and unpacks, never the new file."""
    out, _r = _make(lin)
    first = _code(out)
    bad = _tar(_bundle_dir(lin) / "FAKE-other.tar.gz", _good_members() + [
        _ti("claude-env/FAKE-swapped", data=b"swapped")])

    def typed():
        os.replace(str(bad), str(out))
        return first

    r = bundle.install_bundle(str(lin), str(out), str(lin), typed)
    assert r.ok, r.text
    assert not os.path.lexists(os.path.join(claude_env.env_dir(str(lin)), "FAKE-swapped"))


@pytest.mark.parametrize("where", ["project", "tmp", "link"])
def test_a_bundle_a_session_can_write_is_refused(lin, tree, where):  # noqa: F811
    out, _r = _make(lin)
    if where == "link":
        p = _bundle_dir(lin) / "FAKE-link.tar.gz"
        p.symlink_to(out)
    else:
        d = tree / "FAKE-PROJECT" if where == "project" else tree / "tmp"
        d.mkdir(exist_ok=True)
        if where == "project":
            (d / ".git").mkdir()
        p = d / "claude-env.tar.gz"
        p.write_bytes(out.read_bytes())
    asked = []
    r = bundle.install_bundle(str(lin), str(p), str(lin), lambda: asked.append(1) or _code(out))
    assert not r.ok and "Next: copy it to a folder only you can write" in r.text, r.text
    assert asked == []  # refused before the code is asked
    _nothing_made(lin)


def test_a_bundle_in_the_current_project_folder_is_refused(lin, tree):  # noqa: F811
    out, _r = _make(lin)
    proj = tree / "FAKE-work"
    proj.mkdir()
    p = proj / "claude-env.tar.gz"
    p.write_bytes(out.read_bytes())
    r = bundle.install_bundle(str(lin), str(p), str(proj), lambda: _code(out))
    assert not r.ok and "Next: copy it" in r.text


@pytest.mark.parametrize("there", ["foreign", "setup-made-socat-only"])
def test_an_existing_claude_env_is_never_written_over(lin, there):  # noqa: F811
    """What is at ~/claude-env stays. An env setup made for socat only holds no bubblewrap:
    the bundle is not "installed" on it, and the step moves it aside."""
    out, _r = _make(lin)
    if there == "setup-made-socat-only":
        assert claude_env.make(str(lin), only_socat=True).ok
        r = _install(lin, out)
        assert not r.ok and "made for socat only" in r.text, r.text
        assert "mv ~/claude-env ~/claude-env.old" in r.text, r.text
        assert not (lin / "claude-env" / "sandbox-bin" / "bwrap").exists()
        return
    os.mkdir(claude_env.env_dir(str(lin)))
    (lin / "claude-env" / "FAKE-mine").write_text("keep")
    r = _install(lin, out)
    assert not r.ok and "mv ~/claude-env" in r.text
    assert (lin / "claude-env" / "FAKE-mine").read_text() == "keep"


def test_a_probe_that_does_not_say_yes_places_nothing(lin, monkeypatch):  # noqa: F811
    out, _r = _make(lin)
    monkeypatch.setattr(claude_env, "_probe", lambda b, s: ("no", "FAKE-reason", "x"))
    r = _install(lin, out)
    assert not r.ok and "FAKE-reason" in r.text
    _nothing_made(lin)


BAD = {
    "dotdot": [_ti("claude-env/../FAKE-x", data=b"out")],
    "dotdot-top": [_ti("../FAKE-x", data=b"out")],
    "absolute": [_ti("/FAKE-abs-x", data=b"out")],
    "symlink": [_ti("claude-env/FAKE-l", tarfile.SYMTYPE, linkname="../../FAKE-x")],
    "hardlink": [_ti("claude-env/FAKE-h", tarfile.LNKTYPE, linkname="claude-env/bin/bwrap")],
    "fifo": [_ti("claude-env/FAKE-fifo", tarfile.FIFOTYPE)],
    "chardev": [_ti("claude-env/FAKE-dev", tarfile.CHRTYPE)],
    "setuid": [_ti("claude-env/FAKE-suid", mode=0o4755, data=b"x")],
    "setgid": [_ti("claude-env/FAKE-sgid", mode=0o2755, data=b"x")],
    "other-top": [_ti("FAKE-elsewhere", data=b"x")],
    "twice": [_ti("claude-env/lib/libcap.so.2", data=b"y")],
    "control": [_ti("claude-env/FAKE-\x1bx", data=b"x")],
}


@pytest.mark.parametrize("kind", sorted(BAD))
def test_anything_but_files_and_folders_refuses_it(lin, tree, kind):  # noqa: F811
    p = _tar(_bundle_dir(lin) / f"FAKE-{kind}.tar.gz", _good_members() + BAD[kind])
    r = _install(lin, p)
    assert not r.ok and "Next:" in r.text, r.text
    _nothing_made(lin)
    for gone in (tree / "FAKE-x", lin / "FAKE-x", lin / "FAKE-elsewhere",
                 lin / ".phiward" / "FAKE-x"):
        assert not gone.exists()
    assert not os.path.lexists("/FAKE-abs-x")


def test_a_bundle_without_the_two_programs_is_refused(lin):  # noqa: F811
    p = _tar(_bundle_dir(lin) / "FAKE-empty.tar.gz",
             [m for m in _good_members() if m[0].name != "claude-env/sandbox-bin/bwrap"])
    r = _install(lin, p)
    assert not r.ok
    _nothing_made(lin)


def test_a_file_that_is_not_a_bundle_is_refused(lin):  # noqa: F811
    p = _bundle_dir(lin) / "FAKE-not.tar.gz"
    p.write_bytes(b"FAKE-not-a-tar")
    p.chmod(0o600)
    r = _install(lin, p)
    assert not r.ok and "Next:" in r.text
    _nothing_made(lin)


def test_modes_are_masked_on_the_way_in(lin):  # noqa: F811
    p = _tar(_bundle_dir(lin) / "FAKE-modes.tar.gz",
             _good_members() + [_ti("claude-env/FAKE-open", mode=0o777, data=b"x")])
    r = _install(lin, p)
    assert r.ok, r.text
    st = os.stat(os.path.join(claude_env.env_dir(str(lin)), "FAKE-open"))
    assert stat.S_IMODE(st.st_mode) == 0o755


# --- where setup offers it -----------------------------------------------------------------------

def test_a_failed_download_names_the_bundle_step(lin):  # noqa: F811
    (lin / ".phiward" / "FAKE-fail").write_text("")
    r = claude_env.make(str(lin))
    assert not r.ok and "--bubblewrap-bundle" in r.text and "--bubblewrap-from" in r.text


def test_no_micromamba_here_names_the_bundle_step(lin):  # noqa: F811
    os.unlink(claude_env.tool_path(str(lin)))
    r = claude_env.make(str(lin))
    assert not r.ok and "--bubblewrap-bundle" in r.text


def test_setup_installs_it_after_the_code_with_path_line(lin, monkeypatch):  # noqa: F811
    out, _r = _make(lin)
    monkeypatch.setattr(claude_env, "add_path_line", lambda h, sh, env=None: (True, "FAKE-line"))
    fout = _Term()
    rc = setup_cmd.main(["--bubblewrap-from", str(out)], _Term(_code(out) + "\ny\n"), fout)
    assert rc == 0, fout.getvalue()
    assert claude_env.state(str(lin)) == "ours"
    assert "FAKE-line" in fout.getvalue()
    assert _code(out) not in fout.getvalue()  # setup never shows the code it expects


def test_setup_makes_a_bundle_and_prints_its_code(lin):  # noqa: F811
    out = _bundle_dir(lin) / "b.tar.gz"
    fout = _Term()
    rc = setup_cmd.main(["--bubblewrap-bundle", str(out)], _Term(""), fout)
    assert rc == 0, fout.getvalue()
    assert _code(out)[:4] + " " + _code(out)[4:8] in fout.getvalue()


@pytest.mark.parametrize("flag", ["--bubblewrap-bundle", "--bubblewrap-from"])
def test_the_bundle_flags_need_a_terminal(lin, flag):  # noqa: F811
    out = _bundle_dir(lin) / "b.tar.gz"
    rc = setup_cmd.main([flag, str(out)], io.StringIO(""), io.StringIO())
    assert rc == 2
    assert not out.exists() and claude_env.state(str(lin)) == "none"


def test_the_code_may_be_typed_in_groups(lin):  # noqa: F811
    out, _r = _make(lin)
    c = _code(out)
    r = _install(lin, out, code=" ".join(c[i:i + 4] for i in range(0, CODE_LEN, 4)).upper())
    assert r.ok, r.text


def test_a_twelve_digit_code_is_not_enough(lin):  # noqa: F811
    out, _r = _make(lin)
    r = _install(lin, out, code=_code(out)[:12])
    assert not r.ok
    _nothing_made(lin)


def test_sandbox_bin_holds_only_bwrap_and_socat(lin):  # noqa: F811
    """Everything in sandbox-bin goes first on PATH: a bundled `git` would stand in for yours."""
    p = _tar(_bundle_dir(lin) / "FAKE-extra.tar.gz",
             _good_members() + [_ti("claude-env/sandbox-bin/git", mode=0o755, data=b"x")])
    r = _install(lin, p)
    assert not r.ok and "setup does not use this bundle" in r.text, r.text
    _nothing_made(lin)


def test_a_file_under_a_file_is_refused_before_anything_is_written(lin):  # noqa: F811
    p = _tar(_bundle_dir(lin) / "FAKE-under.tar.gz",
             _good_members() + [_ti("claude-env/FAKE-a", data=b"x"),
                                _ti("claude-env/FAKE-a/b", data=b"y")])
    r = _install(lin, p)
    assert not r.ok and "setup does not use this bundle" in r.text, r.text
    _nothing_made(lin)


def test_the_limits_hold_while_the_members_are_read(lin, monkeypatch):  # noqa: F811
    """The members are read one by one, never all at once (a bomb of headers)."""
    def never(self):
        raise AssertionError("getmembers reads the whole archive first")
    monkeypatch.setattr(tarfile.TarFile, "getmembers", never)
    monkeypatch.setattr(bundle, "MAX_MEMBERS", 5)
    p = _tar(_bundle_dir(lin) / "FAKE-many.tar.gz", _good_members())
    r = _install(lin, p)
    assert not r.ok and "entries" in r.text, r.text
    _nothing_made(lin)


def test_the_unpacked_size_is_capped(lin, monkeypatch):  # noqa: F811
    monkeypatch.setattr(bundle, "MAX_DATA", 1000)
    p = _tar(_bundle_dir(lin) / "FAKE-big.tar.gz",
             _good_members() + [_ti("claude-env/FAKE-big", data=b"0" * 5000)])
    r = _install(lin, p)
    assert not r.ok and "setup does not use this bundle" in r.text, r.text
    _nothing_made(lin)


def test_no_micromamba_makes_no_work_folder(lin):  # noqa: F811
    os.unlink(claude_env.tool_path(str(lin)))
    assert not claude_env.make(str(lin)).ok
    assert not os.path.lexists(claude_env.new_parent(str(lin)))
