"""An empty PATH entry (a leading or trailing `:`, or `::`) means the folder the shell stands in,
and `.` or another relative entry is resolved against it. launch runs the tool in the project,
and the operator's own shell stands in the project or a folder of it after the session: there,
such an entry names a folder of the project, and a program the session wrote there runs later.
Which folder a later command stands in cannot be known (a subfolder turns `../bin` into the
project's `bin`), so launch refuses every empty or relative entry, fail-closed, and its step says
to remove it. An entry with a `..` part is refused the same way: a link on the way decides where
it leads, and the session can make one (`<project>/x/../../bin` leads into the project once `x`
is a link to a folder two levels down in it). An absolute entry outside the project is not
refused. Made-up trees only."""

import os

import pytest

from phiward import config, doctor, projectscan, wholetool

RELATIVE = [":/usr/bin", "/usr/bin:", "/usr/bin::/bin", ".:/usr/bin", "bin:/usr/bin",
            "../elsewhere/bin:/usr/bin", "~/bin:/usr/bin", "", "/usr/bin/../bin:/usr/bin"]


def _env(path):
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    env["PATH"] = path
    return env


def _refusal(tree, env):
    with pytest.raises(wholetool.LaunchError) as exc:
        wholetool.build(["/bin/echo", "x"], str(tree / "repo"), env, wholetool.ADAPTERS["generic"])
    return str(exc.value)


@pytest.mark.parametrize("path", RELATIVE)
def test_an_empty_or_relative_entry_is_found(tree, path):
    (tree / "repo" / "bin").mkdir(parents=True, exist_ok=True)
    proj = os.path.realpath(tree / "repo")
    assert wholetool._path_entry_inside(proj, _env(path)), path


@pytest.mark.parametrize("path", RELATIVE)
def test_launch_refuses_an_empty_or_relative_entry_and_says_to_remove_it(tree, path):
    msg = _refusal(tree, _env(path))
    dotdot = path.startswith("/") and ".." in path
    assert ("with `..`" if dotdot else "empty or relative") in msg, msg
    assert "remove" in msg.lower() and "deactivate" not in msg, msg


@pytest.mark.parametrize("kind", ["empty", "dotdot"])
def test_doctor_warns_about_an_empty_or_dotdot_entry(tree, kind):
    project = str(tree / "repo")
    entry = f"{tree}/FAKE-PT-0001/x/../bin"
    path = {"empty": "/usr/bin::/bin", "dotdot": f"{entry}:/usr/bin"}[kind]
    out = "\n".join(doctor.launch_report(project, str(tree / "home"), config.load(project),
                                         env=_env(path), platform="darwin",
                                         version=(2, 1, 300), installed=True))
    assert "WARNING" in out, out
    assert ("empty or relative" if kind == "empty" else "with `..`") in out, out
    assert "FAKE-PT-0001" not in out, out  # named in full only with --show-paths


def test_a_write_to_folder_refuses_an_empty_entry_and_names_it(tree):
    other = tree / "other"
    other.mkdir()
    cfg = config.load(str(tree / "repo"))
    why = wholetool.launch_write_problem(str(other), cfg, _env("/usr/bin:"))
    assert why == wholetool.PATH_RELATIVE and "empty or relative" in why, why


# the scan skips a project an entry may lead into; a `..` entry that leads out of it is launch's
# concern only, and must not turn the scan off
@pytest.mark.parametrize("path, skipped", [
    ("/usr/bin::/bin", True), ("{p}/src/../bin:/usr/bin", True), ("/usr/bin/../bin:/bin", False)])
def test_the_project_scan_names_an_empty_entry(tree, monkeypatch, path, skipped):
    (tree / "repo" / "src").mkdir(parents=True, exist_ok=True)
    (tree / "repo" / "bin").mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", path.format(p=tree / "repo"))
    cfg = config.load(str(tree / "repo"))
    why = projectscan.place_problem(cfg, str(tree / "repo"))
    assert bool(why) is skipped, why


def test_the_step_names_the_entry_once():
    msg = wholetool._path_step(wholetool.EMPTY_PATH_ENTRY, {})
    assert msg.count("an empty") == 1, msg


def test_an_absolute_entry_outside_the_project_is_not_refused(tree):
    (tree / "sys" / "bin").mkdir(parents=True)
    proj = os.path.realpath(tree / "repo")
    assert wholetool._path_entry_inside(proj, _env(f"{tree}/sys/bin:/usr/bin:/bin")) == ""
