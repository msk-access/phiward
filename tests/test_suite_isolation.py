"""The suite itself: a child process never sees the operator's real home folder, finds no
`claude` on PATH, and a run never writes inside a git work tree or a `.claude` folder. Made-up
trees only."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = str(ROOT / "src")
PY = sys.executable


def test_a_child_sees_the_made_up_home(tree):
    code = ("import os, pwd; from phiward import claude_env, pathid; "
            "print(pwd.getpwuid(os.getuid()).pw_dir); print(pathid.account_home()); "
            "print(claude_env.account_home())")
    r = subprocess.run([PY, "-c", code], capture_output=True, text=True, timeout=60,
                       env=dict(os.environ, PYTHONPATH=SRC))
    home = os.path.realpath(os.environ["HOME"])
    got = [os.path.realpath(ln) for ln in r.stdout.splitlines()]
    assert got == [home, home, home], r.stdout + r.stderr


def test_no_path_folder_holds_a_claude(tmp_path):
    """A child inherits PATH: with no `claude` on it, no child runs the real one (`claude
    --version`) or changes its folder (install's fix). A test's own made-up `claude` is put
    on PATH by the test."""
    import conftest
    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    for d in (a, b, c):
        d.mkdir()
    (a / "claude").write_text("#!/bin/sh\n")
    assert conftest._without_real_claude(f"{a}:{b}:{c}") == f"{b}:{c}"
    assert not [e for e in os.environ["PATH"].split(":")
                if os.path.lexists(os.path.join(e or ".", "claude"))]


def test_a_child_with_the_real_home_fails_the_test():
    import pwd
    env = dict(os.environ, HOME=pwd.getpwuid(os.getuid()).pw_dir)
    with pytest.raises(pytest.fail.Exception, match="real home"):
        subprocess.run(["true"], env=env, timeout=60)


@pytest.mark.parametrize("place", ["git", "claude", "temproot", "same"])
def test_the_suite_refuses_a_basetemp_in_a_repository_or_a_claude_folder(tmp_path, place):
    """temproot: the basetemp is safe, but PYTEST_DEBUG_TEMPROOT (where the run's made-up HOME
    goes) is in a repository. same: PYTEST_DEBUG_TEMPROOT is the basetemp, which pytest empties
    after the run's HOME is made there."""
    home = tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(HOME=str(home), GIT_CONFIG_NOSYSTEM="1")
    if place != "claude":
        repo = tmp_path / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True, env=env, timeout=60)
        base = repo / "tmp"
    if place == "temproot":
        base.mkdir()
        env["PYTEST_DEBUG_TEMPROOT"] = str(base)
        base = tmp_path / "safe"
    elif place == "claude":
        base = tmp_path / "proj" / ".claude" / "tmp"
    elif place == "same":
        base = tmp_path / "pt"
        base.mkdir()
        env["PYTEST_DEBUG_TEMPROOT"] = str(base)
    r = subprocess.run([PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--basetemp={base}",
                        "tests/test_sandbox_check_judge.py::test_a_failed_control_commit_is_"
                        "inconclusive"], cwd=str(ROOT), capture_output=True, text=True,
                       timeout=300, env=env)
    assert r.returncode != 0, r.stdout + r.stderr
    assert "--basetemp=/tmp/phiward-pt" in r.stdout + r.stderr, r.stdout + r.stderr
    assert not base.exists() or not list(base.glob("*"))
    if place in ("git", "temproot"):
        assert not list((tmp_path / "repo" / "tmp").glob("*"))
        log = subprocess.run(["git", "-C", str(tmp_path / "repo"), "log", "--oneline"],
                             capture_output=True, text=True, env=env, timeout=60)
        assert log.stdout == "", log.stdout
