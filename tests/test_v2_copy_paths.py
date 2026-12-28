"""`phiward copy`: each local path is resolved once, and the checks and the programs the copy runs
(rsync, cp, mkdir, the pull's tar) get that same string. A local path with a `..` part, or one that
starts with `~`, is refused: give the full path. Made-up trees only (conftest `tree`)."""

import io
import os

import pytest

from phiward import copying
from helpers import CONFINE_WHY


def _copy(tree, *args, cwd=None):
    out = io.StringIO()
    code = copying.execute(list(args), str(cwd or tree / "repo"), dict(os.environ), out)
    return code, out.getvalue()


def _linked(tree):
    """T/pub/lnk -> T/else/a/b: `lnk/../..` is T/pub as text, T/else for the kernel."""
    (tree / "else" / "a" / "b").mkdir(parents=True)
    os.symlink(tree / "else" / "a" / "b", tree / "pub" / "lnk")


def _nothing_under(folder):
    return not folder.exists() or not any(p.is_file() for p in folder.rglob("*"))


def test_a_destination_through_a_link_and_dotdot_is_refused(tree):
    _linked(tree)
    src = tree / "phi" / "FAKE-PT-0001.bam"
    code, out = _copy(tree, str(src), str(tree / "pub" / "lnk" / ".." / ".." / "phi" / "x.bam"))
    assert code == 2 and "`..`" in out, out
    assert _nothing_under(tree / "else") and not (tree / "phi" / "x.bam").exists()


@pytest.mark.parametrize("how", ["dst", "src", "pull"])
def test_a_local_path_with_dotdot_is_refused(tree, how):
    phi = tree / "phi"
    if how == "dst":
        args = [str(phi / "FAKE-PT-0001.bam"), str(phi / "sub" / ".." / "x.bam")]
    elif how == "src":
        args = [str(phi / "sub" / ".." / "FAKE-PT-0001.bam"), str(phi / "copies") + "/"]
    else:
        args = ["hpc-test:/work/me/res", str(phi / "sub" / ".." / "pulled")]
    code, out = _copy(tree, *args)
    assert code == 2 and "`..`" in out, out
    assert not (phi / "x.bam").exists() and not (phi / "copies").exists()
    assert not (phi / "pulled").exists()


def test_a_destination_starting_with_tilde_is_refused(tree):
    # a folder named `~` in the working folder, leading elsewhere: the copy must not follow it
    (tree / "repo" / "~").mkdir()
    (tree / "else").mkdir()
    os.symlink(tree / "else", tree / "repo" / "~" / "phi")
    code, out = _copy(tree, str(tree / "phi" / "FAKE-PT-0001.bam"), "~/phi/")
    assert code == 2 and "`~`" in out, out
    assert _nothing_under(tree / "else")


def test_a_source_starting_with_tilde_is_refused(tree):
    proj = tree / "repo" / "~" / "proj" / ".Claude"
    proj.mkdir(parents=True)
    (proj / "settings.json").write_text("{}")
    (tree / "phi" / "copies").mkdir()
    code, out = _copy(tree, "~/proj/", str(tree / "phi" / "copies") + "/")
    assert code == 2 and "`~`" in out, out
    assert _nothing_under(tree / "phi" / "copies")


@pytest.mark.skipif(CONFINE_WHY is not None, reason="no confinement backend")
@pytest.mark.parametrize("spec", ["proj/", "proj/.", "."])
def test_a_relative_source_keeps_its_contents_marker(tree, spec):
    proj = tree / "repo" / "proj"
    proj.mkdir()
    (proj / "result.txt").write_text("made-up result\n")
    dst = tree / "phi" / "copies"
    cwd = proj if spec == "." else tree / "repo"
    code, out = _copy(tree, spec, str(dst) + "/", cwd=cwd)
    assert code == 0, out
    # the folder's contents, not the folder: as rsync reads `src/`, `src/.` and `.`
    assert (dst / "result.txt").read_text() == "made-up result\n"
    assert not (dst / "proj").exists()


@pytest.mark.skipif(CONFINE_WHY is not None, reason="no confinement backend")
@pytest.mark.parametrize("where", ["", ".claude/worktrees/w"])
def test_a_relative_path_without_dotdot_still_copies(tree, where):
    # also from a Claude Code worktree: the `.claude` above it does not count
    cwd = tree / "repo" / where
    cwd.mkdir(parents=True, exist_ok=True)
    (cwd / "notes.txt").write_text("made-up note\n")
    code, out = _copy(tree, "notes.txt", str(tree / "phi" / "copies") + "/", cwd=cwd)
    assert code == 0, out
    assert (tree / "phi" / "copies" / "notes.txt").read_text() == "made-up note\n"


@pytest.mark.parametrize("arg", ["", "~other/x"])
def test_an_empty_or_tilde_user_source_is_refused(tree, arg):
    (tree / "phi" / "copies").mkdir()
    code, out = _copy(tree, arg, str(tree / "phi" / "copies") + "/")
    assert code == 2 and "give the full path" in out, out
    assert _nothing_under(tree / "phi" / "copies")


def test_a_push_with_a_dotdot_source_is_refused(tree):
    code, out = _copy(tree, str(tree / "phi" / "sub" / ".." / "FAKE-PT-0001.bam"),
                      "hpc-test:/work/me/x")
    assert code == 2 and "`..`" in out, out


@pytest.mark.skipif(CONFINE_WHY is not None, reason="no confinement backend")
def test_a_name_starting_with_tilde_is_copied_when_written_with_dot_slash(tree):
    (tree / "repo" / "~notes.txt").write_text("made-up note\n")
    code, out = _copy(tree, "./~notes.txt", str(tree / "phi" / "copies") + "/")
    assert code == 0, out
    assert (tree / "phi" / "copies" / "~notes.txt").read_text() == "made-up note\n"


# --- what is enforced today (issue #4): a copy never lands outside a protected root ---------------------

def _user_cfg(extra):
    from pathlib import Path
    p = Path(os.environ["PHIWARD_CONFIG"])
    p.write_text(p.read_text() + extra)


def test_a_pull_into_an_unprotected_folder_is_refused(tree):
    _user_cfg('[copy]\nremotes = ["hpc-test:/work/me"]\n')
    code, out = _copy(tree, "hpc-test:/work/me/res", str(tree / "pub" / "pulled"))
    assert code == 2 and not (tree / "pub" / "pulled").exists(), out


def test_a_copy_into_a_root_only_a_repo_config_adds_is_refused(tree):
    (tree / "pub" / "repo-root").mkdir()
    (tree / "repo" / ".phiward.toml").write_text(
        f'[protected_paths]\nroots = ["{tree}/pub/repo-root"]\n')
    code, out = _copy(tree, str(tree / "phi" / "FAKE-PT-0001.bam"), str(tree / "pub" / "repo-root") + "/")
    assert code == 2 and _nothing_under(tree / "pub" / "repo-root"), out


def test_a_copy_into_a_pattern_match_is_refused(tree):
    dst = tree / "runs" / "run1" / "panel" / "c"
    code, out = _copy(tree, str(tree / "phi" / "FAKE-PT-0001.bam"), str(dst) + "/")
    assert code == 2 and not dst.exists(), out


def test_a_copy_through_a_dangling_link_into_a_root_is_refused(tree):
    os.symlink(tree / "phi" / "not-yet", tree / "pub" / "dangling")
    code, out = _copy(tree, str(tree / "phi" / "FAKE-PT-0001.bam"), str(tree / "pub" / "dangling") + "/")
    assert code == 2 and not (tree / "phi" / "not-yet").exists(), out
