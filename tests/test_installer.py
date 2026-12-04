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
case "$1" in
  --version) echo "uv 0.13.12"; exit 0 ;;
esac
case "$1 $2" in
  "tool dir") echo "$FAKE_BIN" ;;
  "tool install")
    echo "env UV_NO_MODIFY_PATH=${UV_NO_MODIFY_PATH:-} umask=$(umask)" >> "$FAKE_LOG"
    mkdir -p "$FAKE_BIN"
    printf '%s\n' '#!/bin/sh' \
      'echo "phiward $* cwd=$(pwd) tty=$([ -t 0 ] && echo yes || echo no) umask=$(umask)" >> "$FAKE_LOG"' \
      > "$FAKE_BIN/phiward"
    chmod 755 "$FAKE_BIN/phiward" ;;
  "tool update-shell") : ;;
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
            **extra):
        """Run `sh -c TEXT` as the documented line does; with tty, a pty is its stdin and
        `answer` is typed ahead. No controlling terminal, so /dev/tty cannot be opened."""
        argv = ["/bin/sh", "-c", self.text if text is None else text, "sh"]
        env = self.env(**extra)

        def pre():
            os.umask(umask)
        if not tty:
            p = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, timeout=60, start_new_session=True, preexec_fn=pre)
            return p.returncode, p.stdout + p.stderr
        master, slave = pty.openpty()
        p = subprocess.Popen(argv, env=env, stdin=slave, stdout=slave, stderr=slave,
                             start_new_session=True, preexec_fn=pre)
        os.close(slave)
        os.write(master, answer.encode())
        out, deadline = b"", time.time() + 60
        while time.time() < deadline:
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
    assert lines[-1] == 'main "$@"'


def test_every_cut_of_the_download_runs_nothing(tmp_path):
    """A download cut short, at any line or inside the last one, writes nothing and downloads
    nothing, even with a terminal and a yes typed ahead. The one exception is a cut that leaves
    `main` or `main ` whole: every function is complete by then, and main takes no arguments,
    so that is the whole program, as the full download runs it."""
    kit = Kit(tmp_path)
    assert kit.text
    lines = kit.text.splitlines(keepends=True)
    cuts = ["".join(lines[:k]) for k in range(len(lines))]
    full = "".join(lines)
    assert full.endswith('\nmain "$@"\n')
    # inside the last line: from `main "$@` (its newline is not a cut) down to `m`
    cuts += [full[:len(full) - n] for n in range(2, len('main "$@"\n'))]
    cuts = [c for c in cuts if not c.endswith(("\nmain", "\nmain "))]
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


def test_the_docs_give_the_installer_from_this_release_tag():
    url = f"https://raw.githubusercontent.com/msk-access/phiward/v{__version__}/install.sh"
    for doc in ("README.md", "docs/quickstart.md", "docs/hpc.md"):
        text = (ROOT / doc).read_text()
        assert url in text, doc
        named = set(re.findall(r"msk-access/phiward/v([0-9][0-9a-z.]*)/install\.sh", text))
        assert named == {__version__}, (doc, named)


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
    for name in ("uname", "curl", "tar", "mktemp", "rm", "mkdir", "cp", "mv", "chmod", "cat"):
        found = shutil.which(name)
        if found:
            os.symlink(found, tools / name)
    kit.path = str(tools)
    rc, out = kit.run()
    assert rc != 0 and "sha256sum" in out and "shasum" in out
    assert _all_files(kit.home) == [] and kit.logged() == ""


def test_no_yes_writes_nothing(tmp_path):
    kit = Kit(tmp_path)
    for answer in ("n\n", "\n", "\x04"):
        rc, out = kit.run(answer=answer)
        assert rc != 0, out
        assert f"phiward {__version__}" in out and f"uv {UV_VERSION}" in out, out
        assert _all_files(kit.home) == [] and _all_files(kit.tmpdir) == [], answer
        assert "tool install" not in kit.logged()


# --- the install ---------------------------------------------------------------------------------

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
    assert (kit.bin / "uv").read_text() == mine and not (kit.bin / "uvx").exists()
    assert "tool install --python-preference only-managed" in kit.logged()
    assert _all_files(kit.tmpdir) == []


def test_a_folder_not_on_path_is_added_by_update_shell_under_the_one_yes(tmp_path):
    kit = Kit(tmp_path)
    rc, out = kit.run()
    assert rc == 0, out
    assert "uv tool update-shell" in kit.logged()
    assert "update-shell" in out
    assert out.count("[y/N]") == 1
