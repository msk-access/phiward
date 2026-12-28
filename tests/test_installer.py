"""The one-line installer, `install.sh` (`sh -c "$(curl -fsSL .../install.sh)"`).

No network: a copy of the script gets the sha256 of a made-up uv archive in place of the pinned
ones, and `PHIWARD_UV_BASE` points at a `file://` folder that holds it. The made-up `uv` and
`phiward` only log what they were asked. A pty stands in for the terminal.
"""
import hashlib
import io
import os
import platform
import pty
import re
import select
import shlex
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest

from phiward import __version__

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "install.sh"
UV_VERSION = "0.13.12"

pytestmark = pytest.mark.skipif(
    sys.platform not in ("darwin", "linux") or not shutil.which("curl"),
    reason="install.sh runs on macOS and Linux and downloads with curl")

FAKE_UV = r"""#!/bin/sh
echo "uv $*" >> "$FAKE_LOG"
echo "ran $0 $1 $2" >> "$FAKE_LOG"
case "$1" in
  --version) [ -n "$FAKE_UV_BROKEN" ] && exit 126; echo "uv 0.13.12"; exit 0 ;;
esac
case "$1 $2" in
  "tool dir") echo "$FAKE_BIN" ;;
  "tool install")
    echo "env UV_NO_MODIFY_PATH=${UV_NO_MODIFY_PATH:-} umask=$(umask)" >> "$FAKE_LOG"
    mkdir -p "$FAKE_BIN"
    printf '%s\n' '#!/bin/sh' \
      'echo "phiward $* cwd=$(pwd) tty=$([ -t 0 ] && echo yes || echo no) umask=$(umask)" >> "$FAKE_LOG"' \
      'exit "${FAKE_SETUP_RC:-0}"' \
      > "$FAKE_BIN/phiward"
    chmod 755 "$FAKE_BIN/phiward" ;;
  "tool update-shell") [ -z "$FAKE_UPDATE_SHELL_FAILS" ] ;;
esac
"""


def _target():
    m = platform.machine().lower()
    arch = {"arm64": "aarch64", "aarch64": "aarch64", "x86_64": "x86_64", "amd64": "x86_64"}[m]
    return f"{arch}-apple-darwin" if sys.platform == "darwin" else f"{arch}-unknown-linux-gnu"


def _archive(dist: Path) -> str:
    """A made-up uv release archive at dist/VERSION/uv-TARGET.tar.gz; returns its sha256."""
    t = _target()
    out = dist / UV_VERSION / f"uv-{t}.tar.gz"
    out.parent.mkdir(parents=True)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name in ("uv", "uvx"):
            data = FAKE_UV.encode()
            info = tarfile.TarInfo(f"uv-{t}/{name}")
            info.size, info.mode = len(data), 0o755
            tar.addfile(info, io.BytesIO(data))
    out.write_bytes(buf.getvalue())
    return hashlib.sha256(buf.getvalue()).hexdigest()


class Kit:
    def __init__(self, tmp: Path, pins: bool = False):
        self.home = tmp / "home"
        self.tmpdir = tmp / "tmp"
        self.dist = tmp / "dist"
        for d in (self.home, self.tmpdir):
            d.mkdir()
        self.log = tmp / "log.txt"
        self.bin = self.home / ".local" / "bin"
        sha = _archive(self.dist)
        text = SCRIPT.read_text() if SCRIPT.exists() else ""
        self.text = text if pins else re.sub(r"\b[0-9a-f]{64}\b", sha, text)
        self.path = "/usr/bin:/bin:/usr/sbin:/sbin"

    def env(self, **extra):
        env = {"HOME": str(self.home), "TMPDIR": str(self.tmpdir), "PATH": self.path,
               "TERM": "dumb", "SHELL": "/bin/bash", "PHIWARD_UV_BASE": self.dist.as_uri(),
               "FAKE_LOG": str(self.log), "FAKE_BIN": str(self.bin)}
        env.update(extra)
        return env

    def logged(self) -> str:
        return self.log.read_text() if self.log.exists() else ""

    def run(self, answer: str = "y\n", text: str = None, tty: bool = True, umask: int = 0o002,
            cwd=None,
            **extra):
        """Run `sh -c TEXT` as the documented line does; with tty, a pty is its stdin and
        `answer` is typed ahead. No controlling terminal, so /dev/tty cannot be opened."""
        argv = ["/bin/sh", "-c", self.text if text is None else text, "sh"]
        env = self.env(**extra)

        def pre():
            os.umask(umask)
        if not tty:
            p = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                               cwd=cwd,
                               text=True, timeout=60, start_new_session=True, preexec_fn=pre)
            return p.returncode, p.stdout + p.stderr
        master, slave = pty.openpty()
        # typed ahead before the child starts, while this process holds the slave open: once a
        # child that exits at once (a cut download) and this process have both closed it, a
        # write to the master fails (EIO on macOS)
        os.write(master, answer.encode())
        p = subprocess.Popen(argv, env=env, stdin=slave, stdout=slave, stderr=slave, cwd=cwd,
                             start_new_session=True, preexec_fn=pre)
        os.close(slave)
        out, deadline = b"", time.monotonic() + 60
        while time.monotonic() < deadline:
            r, _, _ = select.select([master], [], [], 0.2)
            if r:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                out += chunk
            elif p.poll() is not None:
                break
        rc = p.wait(timeout=10)
        os.close(master)
        return rc, out.decode(errors="replace")


def _all_files(d: Path):
    return sorted(str(p.relative_to(d)) for p in d.rglob("*"))


# --- the script as a file -----------------------------------------------------------------------

def test_the_last_line_calls_main_and_the_body_is_a_function():
    lines = [ln for ln in SCRIPT.read_text().splitlines() if ln.strip()]
    assert lines[0].startswith("#!/bin/sh")
    assert lines[-1] == '{ main "$@"; exit; }'


def test_every_cut_of_the_download_runs_nothing(tmp_path):
    """A download cut short, at any line or inside the last one, writes nothing and downloads
    nothing, even with a terminal and a yes typed ahead: the call is inside braces, which run
    only when the closing one arrives."""
    kit = Kit(tmp_path)
    assert kit.text
    lines = kit.text.splitlines(keepends=True)
    cuts = ["".join(lines[:k]) for k in range(len(lines))]
    full = "".join(lines)
    last = '{ main "$@"; exit; }\n'
    assert full.endswith("\n" + last)
    # inside the last line: every cut but the newline's
    cuts += [full[:len(full) - n] for n in range(2, len(last) + 1)]
    assert len(cuts) > 100
    for cut in cuts:
        kit.run(text=cut)
        assert _all_files(kit.home) == [] and _all_files(kit.tmpdir) == [], cut[-80:]
        assert kit.logged() == "", cut[-80:]


def test_the_pinned_phiward_version_is_this_release():
    m = re.search(r'^PHIWARD_VERSION="?([^"\s]+)"?$', SCRIPT.read_text(), re.M)
    assert m and m.group(1) == __version__


def test_the_uv_pins_name_four_targets_each_with_a_sha256():
    text = SCRIPT.read_text()
    assert re.search(rf'^UV_VERSION="?{re.escape(UV_VERSION)}"?$', text, re.M)
    for t in ("aarch64-apple-darwin", "x86_64-apple-darwin", "x86_64-unknown-linux-gnu",
              "aarch64-unknown-linux-gnu"):
        assert re.search(rf"{t}\)\s+echo [0-9a-f]{{64}}", text), t


# The last tag made before install.sh was in the repository: a URL that names it is a 404.
LAST_RELEASE_WITHOUT_INSTALLER = "0.2.0b3"


def test_every_installer_url_names_this_release():
    """The script's own comment names this release's URL; any URL of it in the docs names this
    release too, and only once this release is newer than the last tag without install.sh.
    (Until a release holds install.sh, the docs give none: releasing.md.)"""
    url = f"https://raw.githubusercontent.com/msk-access/phiward/v{__version__}/install.sh"
    assert url in SCRIPT.read_text()
    docs = [ROOT / "README.md", ROOT / "CHANGELOG.md", *sorted((ROOT / "docs").rglob("*.md"))]
    for doc in docs:
        text = doc.read_text()
        named = set(re.findall(r"msk-access/phiward/v([0-9][0-9a-z.]*)/install\.sh", text))
        assert named <= {__version__}, (doc, named)
        assert not named or __version__ != LAST_RELEASE_WITHOUT_INSTALLER, (doc, named)


# --- refusals ------------------------------------------------------------------------------------

def test_without_a_terminal_it_refuses_and_writes_nothing(tmp_path):
    kit = Kit(tmp_path)
    rc, out = kit.run(tty=False)
    assert rc != 0 and "terminal" in out
    assert _all_files(kit.home) == [] and _all_files(kit.tmpdir) == [] and kit.logged() == ""


def test_an_archive_that_does_not_match_the_pin_is_refused(tmp_path):
    kit = Kit(tmp_path, pins=True)
    rc, out = kit.run()
    assert rc != 0 and "sha256" in out
    assert _all_files(kit.home) == [] and _all_files(kit.tmpdir) == [] and kit.logged() == ""


def test_without_a_sha256_tool_it_refuses(tmp_path):
    kit = Kit(tmp_path)
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("uname", "curl", "tar", "mktemp", "rm", "mkdir", "cp", "mv", "chmod", "cat",
                 "find"):
        found = shutil.which(name)
        if found:
            os.symlink(found, tools / name)
    kit.path = str(tools)
    rc, out = kit.run()
    assert rc != 0 and "sha256sum" in out and "shasum" in out
    assert _all_files(kit.home) == [] and kit.logged() == ""


@pytest.mark.parametrize("mode, sub", [
    (0o775, ".local"), (0o757, ".local"), (0o775, "my tools"), (0o775, "it's")])
def test_a_bin_folder_others_can_write_is_refused_before_the_question(tmp_path, mode, sub):
    kit = Kit(tmp_path)
    kit.bin = kit.home / sub / "bin"
    kit.bin.mkdir(parents=True)
    kit.bin.chmod(mode)
    rc, out = kit.run()
    assert rc != 0 and "writable by others" in out and "[y/N]" not in out, out
    shown = (str(kit.bin) if sub == ".local" else  # else one word for the shell
             "'" + str(kit.bin).replace("'", "'\\''") + "'")
    assert f"Fix: `chmod go-w {shown}`, then run the line again." in out, out
    assert _all_files(kit.home) == [sub, f"{sub}/bin"] and _all_files(kit.tmpdir) == []
    assert "tool install" not in kit.logged() and "update-shell" not in kit.logged()


def test_a_parent_of_the_bin_folder_others_can_write_is_refused(tmp_path):
    kit = Kit(tmp_path)
    (kit.home / ".local").mkdir()
    (kit.home / ".local").chmod(0o775)
    rc, out = kit.run()
    assert rc != 0 and "writable by others" in out and "[y/N]" not in out, out
    assert f"Fix: `chmod go-w {kit.home / '.local'}`, then run the line again." in out, out
    assert _all_files(kit.home) == [".local"] and _all_files(kit.tmpdir) == []
    assert "tool install" not in kit.logged()


def test_a_bin_folder_linked_under_a_folder_others_can_write_is_refused(tmp_path):
    kit = Kit(tmp_path)
    shared = tmp_path / "shared"
    (shared / "bin").mkdir(parents=True)
    (shared / "bin").chmod(0o755)
    shared.chmod(0o777)
    (kit.home / ".local").mkdir()
    (kit.home / ".local" / "bin").symlink_to(shared / "bin")
    rc, out = kit.run()
    assert rc != 0 and "writable by others" in out and "[y/N]" not in out, out
    assert "tool install" not in kit.logged() and list((shared / "bin").iterdir()) == []


def test_a_link_on_the_way_in_a_folder_others_can_write_is_refused(tmp_path):
    kit = Kit(tmp_path)
    safe = tmp_path / "safe"
    (safe / "bin").mkdir(parents=True)
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "link").symlink_to(safe)
    shared.chmod(0o777)
    kit.bin = shared / "link" / "bin"
    rc, out = kit.run()
    assert rc != 0 and "writable by others" in out and "[y/N]" not in out, out
    assert "tool install" not in kit.logged() and list((safe / "bin").iterdir()) == []


def test_a_bin_folder_still_missing_after_mkdir_is_refused(tmp_path):
    kit = Kit(tmp_path)
    shim = tmp_path / "shim"
    shim.mkdir()
    (shim / "mkdir").write_text(
        '#!/bin/sh\ncase "$*" in *.local/bin*) exit 0 ;; esac\nexec /bin/mkdir "$@"\n')
    (shim / "mkdir").chmod(0o755)
    kit.path = f"{shim}:{kit.path}"
    rc, out = kit.run()
    assert rc != 0 and "[y/N]" in out and f"{kit.bin} is missing after mkdir" in out, out
    assert "tool install" not in kit.logged()


def test_a_bin_folder_mkdir_cannot_make_is_refused_with_a_step(tmp_path):
    kit = Kit(tmp_path)
    (kit.home / ".local").mkdir()
    (kit.home / ".local").chmod(0o555)
    try:
        rc, out = kit.run()
    finally:
        (kit.home / ".local").chmod(0o755)
    line = " ".join(out.split())
    assert rc != 0 and "[y/N]" in line and f"cannot make {kit.bin}" in line, out
    assert "set UV_TOOL_BIN_DIR to a folder of yours" in line and "tool install" not in kit.logged()


def test_a_link_planted_while_it_makes_the_bin_folder_makes_nothing_there(tmp_path):
    kit = Kit(tmp_path)
    shared = tmp_path / "shared"
    (shared / "elsewhere").mkdir(parents=True)
    shared.chmod(0o777)
    local = kit.home / ".local"
    shim = tmp_path / "shim"
    shim.mkdir()
    (shim / "mkdir").write_text(
        "#!/bin/sh\n"
        f'case "$*" in *.local*) [ -e "{local}" ] || [ -L "{local}" ] ||'
        f' /bin/ln -s "{shared}/elsewhere" "{local}" ;; esac\n'
        'exec /bin/mkdir "$@"\n')
    (shim / "mkdir").chmod(0o755)
    kit.path = f"{shim}:{kit.path}"
    rc, out = kit.run()
    assert rc != 0 and "[y/N]" in out and "writable by others" in out, out
    assert list((shared / "elsewhere").iterdir()) == [] and "tool install" not in kit.logged()


def test_a_folder_check_that_fails_refuses(tmp_path):
    kit = Kit(tmp_path)
    kit.bin.mkdir(parents=True)
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "find").write_text("#!/bin/sh\nexit 1\n")
    (broken / "find").chmod(0o755)
    kit.path = f"{broken}:{kit.path}"
    rc, out = kit.run()
    assert rc != 0 and "writable by others" in out and "[y/N]" not in out, out
    assert "Whose it is could not be checked (find failed)" in out and "chmod" not in out, out
    assert "Check that `find` works here" in out, out
    assert "tool install" not in kit.logged()


STEP_OTHER = ("run the line with your account's own home folder as HOME, or set "
              "UV_TOOL_BIN_DIR to a folder of yours (its folders yours or root's, and not "
              "writable by others), or ask the admins to remove group and other write on ")


def _id(kit, tmp_path, uid):
    """A made-up `id` that says this account is `uid`."""
    shim = tmp_path / "shim"
    shim.mkdir()
    (shim / "id").write_text(f'#!/bin/sh\necho {uid}\n')
    (shim / "id").chmod(0o755)
    kit.path = f"{shim}:{kit.path}"


@pytest.mark.parametrize("case", ["one", "many", "root"])
def test_a_folder_of_another_account_names_it_and_a_step_that_works(tmp_path, case):
    """A folder on the way that is not yours (root's group-writable /scratch, for one): chmod
    cannot fix it, so the step is your own home folder, or the admins. One such folder: root's
    /usr/bin as the bin folder. Several: a made-up `id` makes this account another one, so its
    own folders on the way stand in for another account's, and all of them are named. (This
    test used the made-up `id` alone and asserted the one-folder text; since every folder is
    named, that case names several, and /usr/bin keeps the one-folder text covered.)
    The /usr/bin case answers no: run as root, /usr/bin passes the check, and a yes would install
    into it (CodeRabbit on #160). `root` plays that run with a made-up `id` of 0: the question
    comes, the no installs nothing, and nothing is written to /usr/bin."""
    kit = Kit(tmp_path)
    if case == "one" and os.geteuid() == 0:
        pytest.skip("as root, /usr/bin is the account's own: no refusal to check")
    if case == "many":
        _id(kit, tmp_path, 4242424)
    else:
        kit.bin = Path("/usr/bin")
    if case == "root":
        _id(kit, tmp_path, 0)
    rc, out = kit.run(answer="n\n")
    if case == "root":
        assert rc != 0 and "[y/N]" in out and "Nothing installed" in out, out
        assert "cannot write" not in out and "tool install" not in kit.logged(), out
        return
    assert rc != 0 and "[y/N]" not in out and "tool install" not in kit.logged(), out
    line = " ".join(out.split())
    if case == "many":
        assert ("folders on the way to uv's bin folder are not yours alone (another owner, or "
                "writable by others): refused.") in line, out
        for d in (tmp_path, kit.home):  # .local is not there yet: the walk ends at it
            assert f"{d} (another account's)" in line, out
        assert f"chmod cannot fix another account's: {STEP_OTHER}them." in line, out
        assert line.endswith("Then run the line again."), out
    else:
        assert ("/usr/bin is not yours alone (another owner, or writable by others): refused. "
                f"It belongs to another account, so chmod cannot fix it: {STEP_OTHER}/usr/bin."
                ) in line, out
    assert "chmod go-w" not in line, out


def test_every_folder_of_yours_others_can_write_is_named_in_one_round(tmp_path):
    """The HPC install test: a refusal named one folder, so a second run found the next. Every
    folder on the way that fails is named at once, with one chmod for those that are yours."""
    kit = Kit(tmp_path)
    kit.bin.mkdir(parents=True)
    for d in (kit.home / ".local", kit.bin):
        d.chmod(0o775)
    rc, out = kit.run()
    assert rc != 0 and "[y/N]" not in out and "tool install" not in kit.logged(), out
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    assert lines[-5:] == [
        "phiward installer: 2 folders on the way to uv's bin folder are not yours alone "
        "(another owner, or writable by others): refused.",
        f"{kit.home / '.local'} (yours)", f"{kit.bin} (yours)",
        f"Fix yours: `chmod go-w {kit.home / '.local'} {kit.bin}`.",
        "Then run the line again."], out


def test_a_folder_a_link_leads_back_to_is_named_once(tmp_path):
    """Links on the way that lead through a second folder and back to one already named: each
    folder is named once (the diff review: it was named again after another one)."""
    kit = Kit(tmp_path)
    one, two = tmp_path / "one", tmp_path / "two"
    (one / "b").mkdir(parents=True)
    two.mkdir()
    (one / "l").symlink_to(two / "m")
    (two / "m").symlink_to(one / "b")
    one.chmod(0o775)
    two.chmod(0o775)
    kit.bin = one / "l" / "bin"
    rc, out = kit.run()
    assert rc != 0 and "[y/N]" not in out and "tool install" not in kit.logged(), out
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    assert lines[-5:] == [
        "phiward installer: 2 folders on the way to uv's bin folder are not yours alone "
        "(another owner, or writable by others): refused.",
        f"{one} (yours)", f"{two} (yours)", f"Fix yours: `chmod go-w {one} {two}`.",
        "Then run the line again."], out


def _busybox(kit, tmp_path, readlink_shows_all=True, find_lname=False):
    """Put a `find` with no -lname (as busybox's: it says so and exits 1) first on the PATH,
    unless find_lname, and a readlink that prints a link's target and one line break (as
    busybox's and GNU's), or one that hides a trailing line break of the target (as macOS's)."""
    shim = tmp_path / "busybox"
    shim.mkdir()
    real = shutil.which("find", path=kit.path)
    (shim / "find").write_text(
        '#!/bin/sh\ncase " $* " in *" -lname "*) [ -n "%s" ] || { echo "find: unrecognized: '
        '-lname" >&2; exit 1; } ;; esac\nexec %s "$@"\n' % ("yes" if find_lname else "", shlex.quote(real)))
    strip = "" if readlink_shows_all else ".rstrip(chr(10))"  # no quote: it is in sh's
    (shim / "readlink").write_text(
        f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -c 'import os, sys; "
        f"sys.stdout.write(os.readlink(sys.argv[1]){strip} + chr(10))' \"$1\"\n")
    for name in ("find", "readlink"):
        (shim / name).chmod(0o755)
    kit.path = f"{shim}:{kit.path}"


@pytest.mark.parametrize("busybox", [True, False])
def test_a_link_of_yours_on_the_way_is_followed(tmp_path, busybox):
    """busybox's find has no -lname: a link of yours on the way to a private bin folder is
    followed (its target read with readlink) and the install goes on. With a readlink that
    hides a trailing line break (macOS's), find's -lname checks the target and it goes on too."""
    kit = Kit(tmp_path)
    (kit.home / "t" / "bin").mkdir(parents=True)
    (kit.home / "l").symlink_to("t")
    kit.bin = kit.home / "l" / "bin"
    _busybox(kit, tmp_path, readlink_shows_all=busybox, find_lname=not busybox)
    rc, out = kit.run()
    assert rc == 0 and "line break" not in out, out
    assert (kit.home / "t" / "bin" / "uv").read_text() == FAKE_UV


def test_a_folder_others_can_write_after_a_missing_one_is_refused_before_anything_is_made(
        tmp_path):
    """The walk goes on past a missing folder: a `..` back to a folder others can write is
    judged before the question, so mkdir makes nothing."""
    kit = Kit(tmp_path)
    shared = kit.home / "shared"
    shared.mkdir()
    shared.chmod(0o777)
    kit.bin = kit.home / "new" / ".." / "shared" / "bin"
    rc, out = kit.run()
    assert rc != 0 and "writable by others" in out and "[y/N]" not in out, out
    assert _all_files(kit.home) == ["shared"] and "tool install" not in kit.logged()


@pytest.mark.parametrize("case", [
    "name", "names", "link", "link-lname", "link-busybox", "inner-busybox", "hidden-busybox",
    "missing"])
def test_a_line_break_in_a_name_on_the_way_is_refused(tmp_path, case):
    """A name with a line break, on the way to the bin folder or in a link's target, is refused
    whatever its mode: a command substitution drops a trailing one, so a check could judge
    another folder than the one the install writes to (CodeRabbit on #160: a link to `t` + a
    line break, read as `t`). This test said such a folder is judged by its mode; that let the
    link through, and a list of names kept with line breaks could take one name for another.
    Also where find has no -lname (busybox): readlink is read only where it shows a trailing
    line break; where it does not (hidden-busybox), links are refused. link-lname: a readlink
    that hides it (macOS's), so find's -lname says it. A line break after a
    missing folder is refused before anything is made (it was found only after mkdir)."""
    kit = Kit(tmp_path)
    if case.startswith(("link", "inner", "hidden")):
        target = {"inner-busybox": "t\nu", "hidden-busybox": "t"}.get(case, "t\n")
        (kit.home / "t" / "bin").mkdir(parents=True)  # private: the check would pass on it
        if target != "t":
            (kit.home / target / "bin").mkdir(parents=True)
            (kit.home / target).chmod(0o777)
        (kit.home / "l").symlink_to(target)
        kit.bin = kit.home / "l" / "bin"
        bad = kit.home / target
        if case != "link":
            _busybox(kit, tmp_path, readlink_shows_all=case.endswith("busybox")
                     and case != "hidden-busybox", find_lname=case == "link-lname")
    elif case == "missing":
        bad = kit.home / "new" / "x\n"
        kit.bin = bad / "bin"
    else:
        bad = kit.home / ("tools\n" if case == "name" else "x\n\n")
        bad.mkdir()
        bad.chmod(0o755)
        kit.bin = bad / "bin"
    rc, out = kit.run()
    out = out.replace("\r\n", "\n")
    assert rc != 0 and "[y/N]" not in out and "tool install" not in kit.logged(), out
    bad = kit.home / "l" if case.startswith(("link", "inner", "hidden")) else bad
    assert f"{bad} has a line break in its name or its link's target" in out, out
    if case == "missing":
        assert _all_files(kit.home) == [], out  # nothing made


def test_no_yes_writes_nothing(tmp_path):
    kit = Kit(tmp_path)
    for answer in ("n\n", "\n", "\x04"):
        rc, out = kit.run(answer=answer)
        assert rc != 0, out
        assert f"phiward {__version__}" in out and f"uv {UV_VERSION}" in out, out
        assert _all_files(kit.home) == [] and _all_files(kit.tmpdir) == [], answer
        assert "tool install" not in kit.logged()


# --- the install ---------------------------------------------------------------------------------

@pytest.mark.parametrize("setup_rc, on_path, update_fails", [
    (1, True, False), (3, False, False), (1, False, True)])
def test_a_setup_that_did_not_finish_says_phiward_is_installed(
        tmp_path, setup_rc, on_path, update_fails):
    """setup's own last lines name its step; the installer adds that phiward is installed, keeps
    setup's exit status, and, when the bin folder was not on PATH, says to open a new terminal
    (or, when `uv tool update-shell` failed, to add the folder to PATH first)."""
    kit = Kit(tmp_path)
    if on_path:
        kit.path = f"{kit.bin}:{kit.path}"
    extra = {"FAKE_UPDATE_SHELL_FAILS": "1"} if update_fails else {}
    rc, out = kit.run(FAKE_SETUP_RC=str(setup_rc), **extra)
    assert rc == setup_rc, out
    lines = [" ".join(ln.split()) for ln in out.splitlines() if ln.strip()]
    step = ([] if on_path else
            ["Add ~/.local/bin to PATH in your shell's start file, then open a new terminal, so "
             "that your shell finds phiward."] if update_fails else
            ["Open a new terminal first, so that your shell finds phiward."])
    tail = [f"phiward {__version__} is installed in ~/.local/bin. setup did not finish (exit "
            f"status {setup_rc}); its last lines above say why and what to do next."] + step
    assert lines[-len(tail):] == tail, out


def test_a_failed_update_shell_is_said_again_at_the_end(tmp_path):
    """setup's own lines come after the update-shell failure: the step to add the folder to PATH
    is said again at the end, also when setup finished."""
    kit = Kit(tmp_path)
    rc, out = kit.run(FAKE_UPDATE_SHELL_FAILS="1")
    assert rc == 0, out
    lines = [" ".join(ln.split()) for ln in out.splitlines() if ln.strip()]
    assert lines[-1] == ("Add ~/.local/bin to PATH in your shell's start file, then open a new "
                         "terminal, so that your shell finds phiward."), out


def test_a_relative_tmpdir_is_cleaned_up_after_setup(tmp_path):
    """The temporary folder goes at the end, also when TMPDIR is relative: the change to the
    home folder for setup does not move it (CodeRabbit on #160)."""
    kit = Kit(tmp_path)
    kit.path = f"{kit.bin}:{kit.path}"
    rc, out = kit.run(TMPDIR="tmp", cwd=str(tmp_path))
    assert rc == 0, out
    assert _all_files(kit.tmpdir) == [] and _all_files(kit.home / "tmp") == [], out


def test_a_home_folder_it_cannot_enter_says_setup_did_not_start(tmp_path):
    """A failed `cd "$HOME"` is not a setup that did not finish: setup never ran."""
    kit = Kit(tmp_path)
    kit.bin = tmp_path / "tools" / "bin"
    gone = tmp_path / "gone"
    kit.path = f"{kit.bin}:{kit.path}"
    rc, out = kit.run(HOME=str(gone))
    assert rc == 1, out
    assert "phiward setup" not in kit.logged() and "did not finish" not in out, out
    line = " ".join(out.split())
    assert line.endswith(
        f"phiward {__version__} is installed in {kit.bin}. setup did not start: the installer "
        f"cannot change to your home folder ({gone}). Next: check that HOME names your home "
        "folder, then run `(cd ~ && phiward setup)`."), out


def test_yes_installs_uv_and_phiward_and_starts_setup(tmp_path):
    kit = Kit(tmp_path)
    kit.path = f"{kit.bin}:{kit.path}"
    rc, out = kit.run()
    assert rc == 0, out
    log = kit.logged()
    assert (kit.bin / "uv").read_text() == FAKE_UV
    assert (kit.bin / "uv").stat().st_mode & 0o777 == 0o755
    assert (kit.bin / "uvx").exists()
    assert f"uv tool install --python-preference only-managed phiward=={__version__}" in log
    assert "env UV_NO_MODIFY_PATH=1 umask=0022" in log
    assert f"phiward setup cwd={kit.home} tty=yes umask=0022" in log
    assert "update-shell" not in log
    assert _all_files(kit.tmpdir) == []


def test_a_uv_already_in_the_folder_is_left_alone(tmp_path):
    kit = Kit(tmp_path)
    kit.bin.mkdir(parents=True)
    mine = "#!/bin/sh\n# the operator's own uv\n"
    (kit.bin / "uv").write_text(mine)
    rc, out = kit.run()
    assert rc == 0, out
    assert (kit.bin / "uv").read_text() == mine and (kit.bin / "uvx").read_text() == FAKE_UV
    assert "tool install --python-preference only-managed" in kit.logged()
    assert _all_files(kit.tmpdir) == []


def test_a_folder_not_on_path_is_added_by_update_shell_under_the_one_yes(tmp_path):
    kit = Kit(tmp_path)
    rc, out = kit.run()
    assert rc == 0, out
    assert "uv tool update-shell" in kit.logged()
    assert "update-shell" in out
    assert out.count("[y/N]") == 1


def test_uv_runs_from_the_checked_copy_not_the_bin_folder(tmp_path):
    """Between the copy and the run, another account that can write the bin folder could swap
    `uv` there: the install runs the copy in the temporary folder that was checked."""
    kit = Kit(tmp_path)
    rc, out = kit.run()
    assert rc == 0, out
    runs = [ln for ln in kit.logged().splitlines() if ln.startswith("ran ")]
    assert runs and all(str(kit.tmpdir) in ln for ln in runs), runs


def test_a_uvx_already_in_the_folder_is_left_alone(tmp_path):
    kit = Kit(tmp_path)
    kit.bin.mkdir(parents=True)
    mine = "#!/bin/sh\n# the operator's own uvx\n"
    (kit.bin / "uvx").write_text(mine)
    rc, out = kit.run()
    assert rc == 0, out
    assert (kit.bin / "uvx").read_text() == mine and (kit.bin / "uv").read_text() == FAKE_UV
    assert [p.name for p in kit.bin.iterdir() if ".tmp" in p.name or "new" in p.name] == []


def test_a_stricter_umask_is_kept(tmp_path):
    kit = Kit(tmp_path)
    rc, out = kit.run(umask=0o077)
    assert rc == 0, out
    assert "umask=0077" in kit.logged() and "umask=0022" not in kit.logged()


def test_a_uv_that_cannot_run_from_the_temporary_folder_names_tmpdir(tmp_path):
    kit = Kit(tmp_path)
    rc, out = kit.run(FAKE_UV_BROKEN="1")
    assert rc != 0 and "TMPDIR" in out
    assert _all_files(kit.home) == [] and _all_files(kit.tmpdir) == []


def test_what_is_typed_after_setup_never_runs_as_a_command(tmp_path):
    """`curl ... | sh`: the script comes on stdin and the questions go to /dev/tty. After setup,
    the shell must not read its next commands from the terminal."""
    kit = Kit(tmp_path)
    planted = tmp_path / "planted"
    r, w = os.pipe()
    pid, master = pty.fork()
    if pid == 0:  # the child has the pty as its controlling terminal
        os.close(w)
        os.dup2(r, 0)
        os.umask(0o002)
        os.execve("/bin/sh", ["/bin/sh"], kit.env())
    os.close(r)
    os.write(w, kit.text.encode())
    os.close(w)
    out = b""
    typed = False
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        ready, _, _ = select.select([master], [], [], 0.2)
        if ready:
            try:
                chunk = os.read(master, 4096)
            except OSError:
                break
            if not chunk:
                break
            out += chunk
            if not typed and b"[y/N]" in out:
                os.write(master, f"y\ntouch {planted}\n".encode())
                typed = True
            if typed and b"phiward setup" in kit.logged().encode():
                time.sleep(0.5)
                os.write(master, b"\x04")
        elif os.waitpid(pid, os.WNOHANG)[0]:
            break
    try:
        os.waitpid(pid, 0)
    except ChildProcessError:
        pass
    os.close(master)
    assert "phiward setup" in kit.logged(), out
    assert not planted.exists()
