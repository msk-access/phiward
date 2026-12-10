"""A copy does not deliver what Claude Code or git reads from a folder (`.claude`, CLAUDE.md,
CLAUDE.local.md, AGENTS.md, .mcp.json, `.git`): a local copy whose sources hold one, or whose
destination is one, is refused before anything is written; a pull skips them, as it skips
`.claude`. Names that only look alike are copied. Made-up trees only (conftest `tree`)."""

import io
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from phiward import confine, copying, remote
from helpers import CONFINE_WHY

needs_confine = pytest.mark.skipif(CONFINE_WHY is not None, reason=f"no confinement: {CONFINE_WHY}")
# written out on purpose: a name dropped from the code fails these tests
NAMES = (".claude", "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".mcp.json", ".git")


def _copy(tree, *args):
    out = io.StringIO()
    code = copying.execute(list(args), str(tree / "repo"), dict(os.environ), out)
    return code, out.getvalue()


def _put(path):
    """A made-up file, or for `.claude` and `.git` a folder holding one."""
    if path.name.casefold() in (".claude", ".git"):
        path.mkdir(parents=True)
        (path / "config").write_text("FAKE-PT-0001 made-up\n")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("FAKE-PT-0001 made-up\n")


def test_the_list_is_the_gateway_s_and_the_pull_s():
    import ast
    assert confine.GATEWAY_READ_ONLY == NAMES
    # the extractor runs by path and imports nothing of phiward, so its list is written out
    tree = ast.parse(Path(remote.EXTRACTOR).read_text())
    skip = [n.value for n in tree.body if isinstance(n, ast.Assign)
            and any(getattr(t, "id", "") == "SKIP_NAMES" for t in n.targets)]
    assert skip and ast.literal_eval(skip[0]) == NAMES


@needs_confine
@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("where", ["top", "deep", "other-case"])
def test_a_folder_copy_that_holds_one_is_refused(tree, name, where):
    src = tree / "phi" / "src"
    rel = {"top": Path(name), "deep": Path("a") / "b" / name,
           "other-case": Path("a") / name.swapcase()}[where]
    _put(src / rel)
    (src / "ok.txt").write_text("ok\n")
    dst = tree / "phi" / "copies"
    code, out = _copy(tree, str(src) + "/", str(dst) + "/")
    assert code == 2 and "copy without it" in out, out
    assert not dst.exists(), out


@needs_confine
@pytest.mark.parametrize("name", NAMES)
def test_a_source_that_is_one_is_refused(tree, name):
    src = tree / "phi" / "a" / name
    _put(src)
    dst = tree / "phi" / "copies"
    code, out = _copy(tree, str(src), str(dst) + "/")
    assert code == 2 and "copy without it" in out, out
    assert not dst.exists(), out


@needs_confine
@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("deep", [False, True])
def test_a_destination_named_so_is_refused(tree, name, deep):
    dst = tree / "phi" / "copies"
    dst.mkdir()
    target = dst / name / "x.bam" if deep else dst / name
    code, out = _copy(tree, str(tree / "phi" / "FAKE-PT-0001.bam"), str(target))
    assert code == 2, out
    assert not os.path.lexists(dst / name), out


@needs_confine
def test_names_that_only_look_alike_are_copied(tree):
    src = tree / "phi" / "src"
    alike = ["notes_CLAUDE.md", "CLAUDE.md.bak", "x.git", ".gitignore", ".github/ci.yml",
             "AGENTS.mdx", "mcp.json"]
    for a in alike:
        (src / a).parent.mkdir(parents=True, exist_ok=True)
        (src / a).write_text("ok\n")
    dst = tree / "phi" / "copies"
    code, out = _copy(tree, str(src) + "/", str(dst) + "/")
    assert code == 0, out
    assert all((dst / a).read_text() == "ok\n" for a in alike)


def test_the_rsync_command_leaves_each_out(monkeypatch):
    monkeypatch.setattr(copying, "system_program", lambda name: f"/usr/bin/{name}")
    cmd = copying.rsync_command(["/a/", "/b/"], False)
    for name in NAMES:
        assert f"--exclude={name}" in cmd or f"--exclude={name}/" in cmd, cmd


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("spelled", ["same", "other-case"])
def test_a_pull_skips_each(tmp_path, name, spelled):
    n = name if spelled == "same" else name.swapcase()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for member in (n, f"a/{n}", f"b/{n}/config", "ok.txt"):
            ti = tarfile.TarInfo(member)
            ti.size = 3
            t.addfile(ti, io.BytesIO(b"ok\n"))
    dest = tmp_path / "d"
    r = subprocess.run([sys.executable, "-I", remote.EXTRACTOR, str(dest)],
                       input=buf.getvalue(), capture_output=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert (dest / "ok.txt").read_text() == "ok\n"
    assert not os.path.lexists(dest / n) and not os.path.lexists(dest / "a" / n)
    assert not os.path.lexists(dest / "b" / n)


@needs_confine
@pytest.mark.parametrize("name", [".git", ".GIT", ".claude"])
@pytest.mark.parametrize("spec", ["contents", "inside", "link", "link-contents"])
def test_a_source_given_as_its_contents_inside_it_or_through_a_link_is_refused(tree, name, spec):
    """`.git/.` (rsync's "the folder's contents"), a folder inside one, and a link with an
    ordinary name that leads to one: each would land git's files (a bare repository) or Claude
    Code's at the destination under another name."""
    g = tree / "phi" / "repo" / name
    (g / "hooks").mkdir(parents=True)
    (g / "config").write_text("FAKE-PT-0001 made-up\n")
    (tree / "phi" / "lnk").symlink_to(g)
    src = {"contents": f"{g}/.", "inside": f"{g}/hooks/", "link": f"{tree}/phi/lnk/",
           "link-contents": f"{tree}/phi/lnk/."}[spec]
    dst = tree / "phi" / "copies"
    code, out = _copy(tree, src, str(dst) + "/")
    assert code == 2 and "copy without it" in out, out
    assert not dst.exists(), out
