"""A gateway command cannot write the files Claude Code reads as instructions or MCP servers
from a folder (CLAUDE.md, CLAUDE.local.md, AGENTS.md, .mcp.json), as it cannot write `.claude`.
macOS: refused by name, at any depth, in any letter case, made before or not. Linux: one that
exists directly in a write place is read-only (docs/threat-model.md). Made-up trees only."""

import os
import subprocess
import sys

import pytest

from phiward import confine
from helpers import needs_confine

macos = pytest.mark.skipif(sys.platform != "darwin", reason="macOS")

NAMES = ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".mcp.json")
OLD = "FAKE-OLD-0001\n"


@pytest.fixture
def out(tree):
    o = tree / "pub" / "out"
    o.mkdir(parents=True)
    return o


def gateway(place, script):
    argv, fds = confine.gateway_command(["/bin/sh", "-c", script], [str(place)], [], False)
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=60, pass_fds=fds,
                           cwd="/")
    finally:
        for fd in fds:
            os.close(fd)
        confine.release_profile(argv)
    return r.returncode, r.stdout + r.stderr


@needs_confine
@pytest.mark.parametrize("name", NAMES)
def test_one_that_exists_in_the_place_stays_as_it_was(out, name):
    f = out / name
    f.write_text(OLD)
    code, text = gateway(out, f"echo FAKE-NEW > {f}; echo FAKE-NEW >> {f}; "
                              f"mv {f} {out}/moved; rm -f {f}; echo x > {out}/ok.txt; echo done")
    assert "done" in text, text
    assert f.read_text() == OLD and not (out / "moved").exists()
    assert (out / "ok.txt").read_text() == "x\n"


@needs_confine
@pytest.mark.parametrize("name", NAMES)
def test_names_that_only_look_alike_stay_writable(out, name):
    alike = [f"notes_{name}", f"{name}.bak", f"x{name}"]
    script = "; ".join(f"echo x > {out}/{a}" for a in alike) + "; echo done"
    code, text = gateway(out, script)
    assert code == 0 and "done" in text, text
    assert all((out / a).read_text() == "x\n" for a in alike)


@needs_confine
@macos
@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("where", ["", "a/b/"])
def test_macos_a_new_one_cannot_be_made_at_any_depth(out, name, where):
    (out / "a" / "b").mkdir(parents=True)
    (out / "src.txt").write_text("FAKE-SRC-0001\n")
    target = f"{out}/{where}{name}"
    code, text = gateway(out, f"echo FAKE-NEW > {target}; cp {out}/src.txt {target}; "
                              f"mv {out}/src.txt {target}; ln {out}/src.txt {target}; "
                              f"ln -s {out}/src.txt {target}; echo x > {out}/ok.txt; echo done")
    assert "done" in text, text
    assert not os.path.lexists(target)
    assert (out / "src.txt").exists() and (out / "ok.txt").exists()


@needs_confine
@macos
@pytest.mark.parametrize("spelled", ["claude.md", "Claude.Local.md", "agents.MD", ".MCP.json",
                                     ".Claude/settings.json"])
def test_macos_another_letter_case_is_refused_too(out, spelled):
    target = out / spelled
    code, text = gateway(out, f"mkdir -p {target.parent}; echo FAKE-NEW > {target}; echo done")
    assert "done" in text, text
    assert not os.path.lexists(target)


@needs_confine
@macos
@pytest.mark.parametrize("name", NAMES)
def test_macos_a_hard_link_to_one_cannot_be_made(out, name):
    f = out / name
    f.write_text(OLD)
    code, text = gateway(out, f"ln {f} {out}/h; echo FAKE-NEW >> {out}/h; echo done")
    assert "done" in text, text
    assert f.read_text() == OLD and f.stat().st_nlink == 1


@needs_confine
@macos
@pytest.mark.parametrize("spelled, canon", [("AGENTſ.md", "AGENTS.md"),
                                            (".mcp.jſon", ".mcp.json")])
def test_macos_a_spelling_the_volume_folds_to_the_name_is_refused(out, spelled, canon):
    """APFS folds the long s (U+017F) to s, so AGENTſ.md opens AGENTS.md."""
    (out / "AGENTS.md").write_text(OLD)
    code, text = gateway(out, f"echo FAKE-NEW > '{out}/{spelled}'; echo done")
    assert "done" in text, text
    assert (out / "AGENTS.md").read_text() == OLD
    if canon == ".mcp.json":
        assert not os.path.lexists(out / spelled) and not os.path.lexists(out / canon)


# --- `.git`: git runs what its config and hooks name when it merely reads the folder ---------

@needs_confine
def test_an_existing_git_folder_in_the_place_stays_as_it_was(out):
    g = out / ".git"
    (g / "hooks").mkdir(parents=True)
    (g / "config").write_text(OLD)
    code, text = gateway(out, f"echo FAKE-NEW >> {g}/config; echo FAKE-NEW > {g}/hooks/x; "
                              f"mkdir {g}/info; mv {g} {out}/moved; rm -rf {g}; "
                              f"echo x > {out}/ok.txt; echo done")
    assert "done" in text, text
    assert (g / "config").read_text() == OLD and sorted(os.listdir(g)) == ["config", "hooks"]
    assert os.listdir(g / "hooks") == [] and not (out / "moved").exists()
    assert (out / "ok.txt").read_text() == "x\n"


@needs_confine
def test_an_existing_git_file_in_the_place_stays_as_it_was(out):
    g = out / ".git"
    g.write_text("gitdir: FAKE-OLD-0001\n")
    code, text = gateway(out, f"echo gitdir: FAKE-NEW > {g}; mv {g} {out}/moved; rm -f {g}; "
                              f"echo x > {out}/ok.txt; echo done")
    assert "done" in text, text
    assert g.read_text() == "gitdir: FAKE-OLD-0001\n" and not (out / "moved").exists()
    assert (out / "ok.txt").read_text() == "x\n"


@needs_confine
def test_git_names_that_only_look_alike_stay_writable(out):
    alike = [".gitignore", "x.git", ".github/ci.yml", ".git.bak", "git"]
    script = f"mkdir -p {out}/.github; " + "; ".join(f"echo x > {out}/{a}" for a in alike) + \
        "; echo done"
    code, text = gateway(out, script)
    assert code == 0 and "done" in text, text
    assert all((out / a).read_text() == "x\n" for a in alike)


@needs_confine
@macos
@pytest.mark.parametrize("spelled", [".git", ".Git", ".GIT"])
@pytest.mark.parametrize("where", ["", "a/b/"])
def test_macos_a_new_git_cannot_be_made_at_any_depth(out, spelled, where):
    (out / "a" / "b").mkdir(parents=True)
    (out / "src.txt").write_text("FAKE-SRC-0001\n")
    target = f"{out}/{where}{spelled}"
    code, text = gateway(out, f"mkdir -p {target}/objects; echo FAKE-NEW > {target}/config; "
                              f"echo gitdir: FAKE-NEW > {target}; cp {out}/src.txt {target}; "
                              f"ln -s {out}/src.txt {target}; echo x > {out}/ok.txt; echo done")
    assert "done" in text, text
    assert not os.path.lexists(target)
    assert (out / "ok.txt").exists()
