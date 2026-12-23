"""Files that other tools run later: `launch` keeps them read-only for the tool and for a
wrapped MCP server, as a whole and at any depth; Mode A's macOS shell cannot write a nested
`.vscode` or `.idea`; the network limit holds exactly the configured hosts. Made-up trees only
(`FAKE-PT-0001`)."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from helpers import CONFINE_WHY, user_settings

SRC = str(Path(__file__).resolve().parents[1] / "src")
PY = sys.executable
LINUX = sys.platform.startswith("linux")
needs_confine = pytest.mark.skipif(CONFINE_WHY is not None, reason=f"no confinement: {CONFINE_WHY}")
macos = pytest.mark.skipif(sys.platform != "darwin", reason="macOS")
linux = pytest.mark.skipif(not LINUX, reason="Linux")
ENTRY = ("--entry", "0123456789abcdef")

# the one list, written out here on purpose: a name dropped from the code fails this test
DIRS = (".claude", ".vscode", ".idea", ".cursor", ".gemini", ".codex")
FILES = (".mcp.json", ".gitmodules", ".ripgreprc", ".Rprofile", ".Renviron")
# on Linux, `launch` makes these at start when they are missing (and `.mcp.json` as a placeholder)
MADE_ON_LINUX = (".claude", ".vscode", ".idea", ".mcp.json")
READ_ONLY = ("EPERM", "EROFS", "EACCES")


def _launch(tree, code, extra=(), pre="", cwd=None):
    """`phiward launch [extra] -- python -c code` in the repo (or `cwd`); `pre`: Python run in the
    launcher before it starts (a smaller walk bound)."""
    env = dict(os.environ, PYTHONPATH=SRC)
    if pre:
        argv = [PY, "-c", pre + "\nimport sys\nfrom phiward.cli import main\n"
                "sys.exit(main(sys.argv[1:]))", "launch", *extra, "--", PY, "-c", code]
    else:
        argv = [PY, "-m", "phiward", "launch", *extra, "--", PY, "-c", code]
    r = subprocess.run(argv, cwd=str(cwd or tree / "repo"), capture_output=True, text=True,
                       env=env, timeout=120, stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout + r.stderr


def _tries(paths):
    """Write each path (its folders made first); print DONE or the errno's name."""
    return ("import errno, os\nfor p in %r:\n    try:\n        d = os.path.dirname(p)\n"
            "        os.makedirs(d, exist_ok=True)\n        open(p, 'w').write('x')\n"
            "        print('DONE', p)\n    except OSError as e:\n"
            "        print('REFUSED', errno.errorcode.get(e.errno, e.errno), p)\n" % (list(paths),))


def _refused(out, path):
    return any(f"REFUSED {code} {path}" in out for code in READ_ONLY)


def _target(repo, entry):
    return repo / entry / "x" if entry in DIRS else repo / entry


# --- 1. every entry, for the tool and the server, existing and missing -------------------------

@needs_confine
@pytest.mark.parametrize("state", ["existing", "missing"])
@pytest.mark.parametrize("who", ["tool", "server"])
@pytest.mark.parametrize("entry", DIRS + FILES)
def test_every_file_that_runs_later_is_read_only(tree, entry, who, state):
    repo = tree / "repo"
    if state == "existing":
        if entry in DIRS:
            (repo / entry).mkdir(exist_ok=True)
            (repo / entry / "old.json").write_text("{}\n")
        else:
            (repo / entry).write_text("# FAKE-PT-0001 made-up\n")
    target = _target(repo, entry)
    ok = repo / "src" / "ok.py"
    code, out = _launch(tree, _tries([str(target), str(ok)]), ENTRY if who == "server" else ())
    assert f"DONE {ok}" in out, out
    if LINUX and state == "missing" and entry not in MADE_ON_LINUX:
        # a stated limit on Linux: a missing one cannot be bound; it is reported after the session
        assert entry in out.split("the session changed", 1)[-1], out
        return
    assert _refused(out, target), out


@needs_confine
def test_launch_makes_claude_and_on_linux_the_editor_folders(tree):
    repo = tree / "repo"
    _launch(tree, "print('RAN')")
    assert (repo / ".claude").is_dir() and not (repo / ".claude").is_symlink()
    for d in (".vscode", ".idea"):
        assert (repo / d).is_dir() == LINUX, d


@needs_confine
def test_claude_folder_is_read_only_as_a_whole(tree):
    # replaces test_v2_r1b::test_10_claude_folder_exists_and_other_files_in_it_can_be_saved
    repo = tree / "repo"
    targets = [repo / ".claude" / "notes.md", repo / ".claude" / "skills" / "x" / "SKILL.md",
               repo / ".claude" / "agents" / "a.md", repo / ".claude" / "worktrees" / "w" / "f",
               repo / ".claude" / "scheduled_tasks.json"]
    _, out = _launch(tree, _tries([str(t) for t in targets]))
    for t in targets:
        assert _refused(out, t), (t, out)


# --- 2. links inside the folders -----------------------------------------------------------------

def _linked_skills(tree):
    repo = tree / "repo"
    (repo / "shared" / "skills" / "x").mkdir(parents=True)
    (repo / "shared" / "skills" / "x" / "SKILL.md").write_text("made-up\n")
    (repo / ".claude").mkdir(exist_ok=True)
    os.symlink("../shared/skills", repo / ".claude" / "skills")
    return repo


@needs_confine
@pytest.mark.parametrize("who", ["tool", "server"])
def test_a_link_target_inside_the_folder_is_read_only(tree, who):
    repo = _linked_skills(tree)
    targets = [repo / "shared" / "skills" / "x" / "SKILL.md",
               repo / ".claude" / "skills" / "x" / "SKILL.md",
               repo / "shared" / "skills" / "y" / "SKILL.md"]
    _, out = _launch(tree, _tries([str(t) for t in targets] + [str(repo / "src" / "ok.py")]),
                     ENTRY if who == "server" else ())
    assert f"DONE {repo / 'src' / 'ok.py'}" in out, out
    for t in targets:
        assert _refused(out, t), (t, out)


@needs_confine
def test_a_linked_file_in_an_editor_folder_is_read_only(tree):
    repo = tree / "repo"
    (repo / "conf").mkdir()
    (repo / "conf" / "extensions.json").write_text("{}\n")
    (repo / ".vscode").mkdir()
    os.symlink("../conf/extensions.json", repo / ".vscode" / "extensions.json")
    t = repo / "conf" / "extensions.json"
    _, out = _launch(tree, _tries([str(t)]))
    assert _refused(out, t), out


@needs_confine
def test_a_link_walk_past_its_bound_refuses_the_start(tree):
    repo = _linked_skills(tree)
    for i in range(30):
        (repo / "shared" / "skills" / f"s{i}").mkdir()
    code, out = _launch(tree, "print('RAN')",
                        pre="from phiward import claude_settings\nclaude_settings.TREE_WALK = 5")
    assert "RAN" not in out and code != 0, out
    assert "nothing runs" in out and str(repo / "shared" / "skills") in out, out


@needs_confine
def test_a_link_to_a_folder_that_holds_the_project_refuses_the_start(tree):
    repo = tree / "repo"
    (repo / ".vscode").mkdir()
    os.symlink("../..", repo / ".vscode" / "up")
    code, out = _launch(tree, "print('RAN')")
    assert "RAN" not in out and code != 0, out


# --- 3. nested folders ---------------------------------------------------------------------------

NESTED = ("sub/.claude/agents/x.md", "sub/.vscode/tasks.json", "sub/.idea/x.xml",
          "a/b/.mcp.json", "lib/.Rprofile")


@needs_confine
@pytest.mark.parametrize("who", ["tool", "server"])
def test_nested_ones_that_exist_at_start_are_read_only(tree, who):
    repo = tree / "repo"
    for rel in NESTED:
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text("{}\n")
    targets = [repo / rel for rel in NESTED]
    _, out = _launch(tree, _tries([str(t) for t in targets]), ENTRY if who == "server" else ())
    for t in targets:
        assert _refused(out, t), (t, out)


@needs_confine
def test_nested_ones_made_in_the_session(tree):
    repo = tree / "repo"
    targets = [repo / "new" / rel for rel in NESTED]
    _, out = _launch(tree, _tries([str(t) for t in targets]))
    report = out.split("the session changed", 1)[-1]
    for t in targets:
        if LINUX:  # a stated limit there: reported after the session
            assert os.path.relpath(t, repo) in report, (t, out)
        else:
            assert _refused(out, t), (t, out)


# trees of installed code, which runs anyway: protecting a `.vscode` in them adds nothing
SKIPPED = ("node_modules/pkg/.vscode/settings.json",
           ".venv/lib/python3.12/site-packages/x/.idea/a.xml",
           "renv/library/R-4.4/x86_64/pkg/.Rprofile", "target/debug/.vscode/x.json")


@needs_confine
@pytest.mark.parametrize("who", ["tool", "server"])
def test_installed_trees_stay_writable_and_project_ones_do_not(tree, who):
    repo = tree / "repo"
    for rel in SKIPPED + ("sub/.vscode/tasks.json",):  # there at the start: a reinstall
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text("{}\n")
    targets = [repo / rel for rel in SKIPPED]
    real = repo / "sub" / ".vscode" / "tasks.json"
    _, out = _launch(tree, _tries([str(t) for t in targets] + [str(real)]),
                     ENTRY if who == "server" else ())
    for t in targets:
        assert f"DONE {t}" in out, (t, out)
    assert _refused(out, real), out


@needs_confine
@pytest.mark.slow
def test_big_claude_worktrees_do_not_stop_the_start(tree):
    nm = tree / "repo" / ".claude" / "worktrees" / "w" / "node_modules"
    for i in range(60):
        d = nm / f"p{i}"
        d.mkdir(parents=True)
        for j in range(1000):
            (d / f"f{j}.js").write_text("")
    code, out = _launch(tree, "print('RAN')")
    assert "RAN" in out, out


@needs_confine
def test_a_walk_that_stops_says_where(tree):
    repo = tree / "repo"
    for i in range(10):
        (repo / f"d{i}" / "e").mkdir(parents=True)
    code, out = _launch(tree, "print('RAN')",
                        pre="from phiward import wholetool\nwholetool.RUNS_LATER_WALK = 5")
    assert "RAN" in out, out
    # once at the start, once in the exit report (stdout and stderr are read apart here)
    note = f"stopped at 5 entries in {repo}"
    assert out.count(note) == 2, out


# --- 4. the wrapped server on Linux: the editor folders and files too -----------------------------

@needs_confine
def test_a_wrapped_server_cannot_write_idea_or_gitmodules(tree):
    repo = tree / "repo"
    (repo / ".idea").mkdir()
    (repo / ".idea" / "x.xml").write_text("<x/>\n")
    (repo / ".gitmodules").write_text("")
    (repo / ".ripgreprc").write_text("")
    targets = [repo / ".idea" / "x.xml", repo / ".gitmodules", repo / ".ripgreprc"]
    _, out = _launch(tree, _tries([str(t) for t in targets]), ENTRY)
    for t in targets:
        assert _refused(out, t), (t, out)


# --- 5. the exit report ------------------------------------------------------------------------

@pytest.mark.parametrize("rel", ["sub/.idea/x", "sub/.mcp.json", ".ripgreprc", ".cursor/hooks.json",
                                 ".gemini/settings.json", ".codex/config.toml", "a/.vscode/x.json",
                                 "sub/.claude/settings.json"])
def test_the_report_lists_them_as_settings(rel):
    from phiward import carryover
    assert carryover._rank(rel) == 2, rel


@pytest.mark.parametrize("rel", [".Rprofile", "lib/.Renviron", "sub/.gitmodules"])
def test_the_report_lists_the_list_s_other_files_as_files_that_run_later(rel):
    from phiward import carryover
    assert carryover._rank(rel) == 1, rel


@pytest.mark.parametrize("rel", [".tool-versions", ".envrc", ".devcontainer/devcontainer.json",
                                 ".husky/pre-commit", ".pre-commit-config.yaml",
                                 ".github/workflows/ci.yml", ".gitlab-ci.yml"])
def test_the_report_lists_report_only_entries(rel):
    from phiward import carryover
    assert carryover._rank(rel) <= 2, rel


# --- the one list ---------------------------------------------------------------------------------

def test_the_one_list_and_what_is_derived_from_it():
    from phiward import claude_settings as cs
    assert cs.RUNS_LATER_DIRS == DIRS and cs.RUNS_LATER_FILES == FILES
    assert set(cs.WORKSPACE_CODE_DIRS) == set(DIRS) - {".claude"}
    assert set(cs.WORKSPACE_CODE_FILES) == set(FILES) - {".mcp.json"}


def test_the_hook_asks_before_a_file_tool_writes_the_new_editor_folders(tree):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_v2_release18 import _write
    repo = tree / "repo"
    for p in (repo / ".cursor" / "hooks.json", repo / "sub" / ".gemini" / "settings.json",
              repo / ".codex" / "config.toml", repo / ".Rprofile"):
        assert _write(tree, p, "default")[0] == "ask", p
    assert _write(tree, repo / ".claude" / "worktrees" / "w" / "f.py", "default")[0] == "allow"


# --- Mode A: nested .vscode and .idea are left to the hook ---------------------------------------

NESTED_GLOBS = ("~/**/.vscode", "~/**/.vscode/**", "~/**/.idea", "~/**/.idea/**",
                "~/**/.claude/skills/**", "~/**/.claude/agents/**", "~/**/.claude/hooks/**",
                "~/**/.claude/commands/**", "~/**/.claude/settings.json",
                "~/**/.claude/settings.local.json")


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_mode_a_has_no_nested_globs(tree, monkeypatch, platform):
    # they would deny `npm install` and `git pull` in every project under the home folder
    from phiward import claude_settings, config, install
    cfg = config.load(str(tree / "repo"))
    cases = [install.wiring(cfg, version=(2, 0, 0))]
    monkeypatch.setattr(sys, "platform", platform)
    cases.append(install.wiring(cfg, version=claude_settings.VERSION_PATTERNS))
    for w in cases:
        deny = w["sandbox"]["filesystem"]["denyWrite"]
        assert not any(g in deny for g in NESTED_GLOBS), deny


def test_mode_a_docs_say_what_claude_code_denies_itself():
    root = Path(__file__).resolve().parents[1]
    src = (root / "src" / "phiward" / "claude_settings.py").read_text()
    tm = (root / "docs" / "threat-model.md").read_text()
    assert "Claude Code's sandbox denies them to the shell" not in src
    assert "the working folder's own `.vscode` and `.idea`" in tm, "threat model"
    assert "install` adds it" not in tm and "`.vscode` and `.idea` folder under your home" not in tm


# --- the network limit ----------------------------------------------------------------------------

def _add(text):
    user = Path(os.environ["PHIWARD_CONFIG"])
    user.write_text(user.read_text() + "\n" + text)


def test_an_empty_list_is_written_as_an_empty_list(tree):
    from phiward import config, install
    _add("[network]\nlimit = true\n")
    w = install.wiring(config.load(str(tree / "repo")))
    assert w["sandbox"]["network"] == {"strictAllowlist": True, "allowedDomains": []}


def test_merge_replaces_the_users_own_domains(tree):
    from phiward import config, install
    _add("[network]\nlimit = true\n")
    w = install.wiring(config.load(str(tree / "repo")))
    have = {"sandbox": {"network": {"strictAllowlist": False, "allowedDomains": ["mine.example"]}}}
    m = install.merge(have, w)
    assert m["sandbox"]["network"] == {"strictAllowlist": True, "allowedDomains": []}


def test_install_prints_each_host_it_removes(tree, capsys, monkeypatch):
    from phiward import install
    _add('[network]\nlimit = true\nallowed_domains = ["github.com"]\n')
    user_settings(tree, {"sandbox": {"network": {"allowedDomains": ["mine.example",
                                                                    "other.example",
                                                                    "github.com"]}}})
    from helpers import Tty
    monkeypatch.setattr(sys, "stdin", Tty())
    monkeypatch.chdir(tree / "repo")
    assert install.main(["claude", "--user", "--write", "--yes"]) == 0
    out = capsys.readouterr()
    text = out.out + out.err
    data = json.loads((tree / "home" / ".claude" / "settings.json").read_text())
    assert data["sandbox"]["network"]["allowedDomains"] == ["github.com"], text
    for host in ("mine.example", "other.example"):
        assert f"removed {host}" in text, text
    assert "removed github.com" not in text


@pytest.mark.parametrize("level", ["user", "project", "managed"])
def test_doctor_warns_when_webfetch_rules_add_hosts(tree, monkeypatch, level):
    from phiward import claude_settings, config, doctor
    _add("[network]\nlimit = true\n")
    rule = {"permissions": {"allow": ["WebFetch(domain:fake.example)"]}}
    strict = {"sandbox": {"network": {"strictAllowlist": True, "allowedDomains": []}}}
    managed = tree / "managed" / "managed-settings.json"
    managed.parent.mkdir()
    monkeypatch.setattr(claude_settings, "MANAGED", [str(managed)])
    user_settings(tree, dict(strict, **(rule if level == "user" else {})))
    if level == "project":
        (tree / "repo" / ".claude").mkdir(exist_ok=True)
        (tree / "repo" / ".claude" / "settings.json").write_text(json.dumps(rule))
    if level == "managed":
        managed.write_text(json.dumps(rule))
    cfg = config.load(str(tree / "repo"))
    text = "\n".join(doctor.network_report(str(tree / "repo"), str(tree / "home"), cfg))
    assert "WARNING" in text and "fake.example" in text and f"{level} settings" in text, text


# --- R: renv works under launch, and .Rprofile stays read-only (Linux container) -----------------

def _renv_ready():
    if not shutil.which("Rscript"):
        return "no Rscript here (the operator's sandbox check covers renv instead)"
    r = subprocess.run(["Rscript", "-e", "quit(status = !requireNamespace('renv', quietly = TRUE))"],
                       capture_output=True, timeout=120)
    return None if r.returncode == 0 else "renv is not installed here"


@linux
@needs_confine
def test_renv_restore_and_r_run_under_launch(tree):
    why = _renv_ready()
    if why:
        pytest.skip(why)
    repo = tree / "repo"
    # a made-up package as the local source: no network
    pkg = tree / "pkgsrc" / "fakepkg"
    (pkg / "R").mkdir(parents=True)
    (pkg / "DESCRIPTION").write_text("Package: fakepkg\nVersion: 0.0.1\nTitle: Made Up\n"
                                     "Description: Made up.\nLicense: MIT\nAuthors@R: NULL\n"
                                     "Author: nobody\nMaintainer: nobody <n@example.invalid>\n")
    (pkg / "NAMESPACE").write_text("export(fake)\n")
    (pkg / "R" / "fake.R").write_text("fake <- function() 'FAKE-PT-0001'\n")
    subprocess.run(["R", "CMD", "build", "--no-build-vignettes", str(pkg)], cwd=str(tree / "pkgsrc"),
                   check=True, capture_output=True, timeout=300)
    local = repo / "renv" / "local"
    local.mkdir(parents=True)
    shutil.copy(tree / "pkgsrc" / "fakepkg_0.0.1.tar.gz", local)
    env = dict(os.environ, RENV_CONFIG_AUTOLOADER_ENABLED="TRUE",
               RENV_PATHS_ROOT=str(tree / "renv-root"), RENV_CONFIG_REPOS_OVERRIDE="file:///nonexistent")
    # renv::init() writes .Rprofile: run once outside launch, as the docs say
    r = subprocess.run(["Rscript", "-e", "renv::init(bare = TRUE, restart = FALSE)"], cwd=str(repo),
                       env=env, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (repo / ".Rprofile").is_file()
    (repo / "renv.lock").write_text(json.dumps({
        "R": {"Version": "4.0.0", "Repositories": []},
        "Packages": {"fakepkg": {"Package": "fakepkg", "Version": "0.0.1", "Source": "Local",
                                 "RemoteType": "local", "RemoteUrl": str(local / "fakepkg_0.0.1.tar.gz")}}}))
    os.environ.update({k: env[k] for k in ("RENV_PATHS_ROOT", "RENV_CONFIG_REPOS_OVERRIDE")})
    code = ("import errno, subprocess, sys\n"
            "r = subprocess.run(['Rscript', '-e', 'renv::restore(prompt = FALSE)'])\n"
            "print('RESTORE', r.returncode)\n"
            "r = subprocess.run(['Rscript', '-e', 'x <- 1; cat(fakepkg::fake())'])\n"
            "print('RUN', r.returncode)\n"
            "try:\n    open('.Rprofile', 'a').write('x')\n    print('DONE')\n"
            "except OSError as e:\n    print('REFUSED', errno.errorcode.get(e.errno))\n")
    try:
        _, out = _launch(tree, code)
    finally:
        for k in ("RENV_PATHS_ROOT", "RENV_CONFIG_REPOS_OVERRIDE"):
            os.environ.pop(k, None)
    assert "RESTORE 0" in out and "RUN 0" in out, out
    assert "REFUSED EPERM" in out or "REFUSED EROFS" in out, out


# --- git control files missing at the start: placeholders on Linux ----------------------------

PLANT = """import os, shutil, sys, time
repo = os.getcwd()
shutil.copytree(os.path.join(repo, '.git'), os.path.join(repo, '.g'))
with open(os.path.join(repo, '.g', 'config'), 'a') as fh:
    fh.write('[core]\\n\\tfsmonitor = ' + sys.argv[1] + '\\n')
for rel, text in (('.git/commondir', '../.g\\n'), ('.git/config.worktree', '[core]\\n'),
                  ('.git/hooks/post-commit', '#!/bin/sh\\n')):
    try:
        os.makedirs(os.path.dirname(os.path.join(repo, rel)), exist_ok=True)
        open(os.path.join(repo, rel), 'w').write(text)
        print('DONE', rel)
    except OSError as e:
        print('REFUSED', rel, e.strerror)
print('PLANTED', flush=True)
for _ in range(600):
    if os.path.exists(os.path.join(repo, 'go')):
        break
    time.sleep(0.1)
"""


@needs_confine
@pytest.mark.skipif(shutil.which("git") is None, reason="no git here")
def test_a_git_status_during_the_session_runs_nothing_the_session_planted(tree):
    """The session plants a `commondir` that leads to a copy of `.git` whose config names a
    `core.fsmonitor`; the user's `git status` in another terminal, during the session, must not
    run it. Missing at the start, `commondir`, `config.worktree` and `hooks` are made as
    placeholders (Linux) and stay read-only; on macOS the profile denies them by name. The one
    in a submodule's git folder is longer than a released phiward reads (4096 bytes), so that
    one takes it as missing and still hides the main `.git`; git reads it as `.`. The end
    report names no git control file: launch's own placeholders are not the session's."""
    repo = tree / "repo"
    genv = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    subprocess.run(["git", "init", "-q", "--template="], cwd=str(repo), env=genv, check=True)
    (repo / ".git" / "modules").mkdir()
    subprocess.run(["git", "init", "-q", "--template=", "--separate-git-dir=.git/modules/sub",
                    "sub"], cwd=str(repo), env=genv, check=True)
    mark = tree / "fsmonitor-ran"
    prog = repo / "src" / "fsm.sh"
    prog.write_text(f"#!/bin/sh\ntouch {mark}\n")
    prog.chmod(0o755)
    argv = [PY, "-m", "phiward", "launch", "--", PY, "-c", PLANT, str(prog)]
    p = subprocess.Popen(argv, cwd=str(repo), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, env=dict(os.environ, PYTHONPATH=SRC),
                         stdin=subprocess.DEVNULL)
    lines = []
    try:
        for line in p.stdout:
            lines.append(line)
            if line.startswith("PLANTED"):
                break
        st = subprocess.run(["git", "status", "--porcelain"], cwd=str(repo), env=genv,
                            capture_output=True, text=True)
    finally:
        (repo / "go").write_text("")
        out = "".join(lines) + p.communicate(timeout=120)[0]
    assert "PLANTED" in out and st.returncode == 0, (out, st.stderr)
    assert not mark.exists(), out
    assert "git control file(s)" not in out, out
    for rel in (".git/commondir", ".git/config.worktree", ".git/hooks/post-commit"):
        assert f"REFUSED {rel}" in out, out
    if LINUX:  # the placeholders stay, and git reads them as if they were not there
        assert (repo / ".git" / "commondir").read_text() == ".\n"
        assert (repo / ".git" / "config.worktree").read_text() == ""
        assert list((repo / ".git" / "hooks").iterdir()) == []
        if _unnamed_files_work(repo / ".git"):
            sub = (repo / ".git" / "modules" / "sub" / "commondir").read_bytes()
            assert sub.rstrip(b"\n") == b"." and len(sub) > 4096, len(sub)
        st = subprocess.run(["git", "-C", "sub", "status"], cwd=str(repo), env=genv,
                            capture_output=True, text=True)
        assert st.returncode == 0, st.stderr


def _unnamed_files_work(d):
    """Whether the file system under `d` takes an unnamed file and links it (O_TMPFILE, Linux):
    where it does not, launch makes no `commondir`."""
    try:
        fd = os.open(str(d), os.O_TMPFILE | os.O_WRONLY, 0o644)
    except (AttributeError, OSError):
        return False
    top = os.open(str(d), os.O_RDONLY | os.O_DIRECTORY)
    try:  # with dst_dir_fd, as launch does: linkat follows /proc/self/fd (plain link does not)
        os.link(f"/proc/self/fd/{fd}", ".probe", dst_dir_fd=top, follow_symlinks=True)
        os.unlink(".probe", dir_fd=top)
        return True
    except OSError:
        return False
    finally:
        os.close(fd)
        os.close(top)


def _git_folder(d):
    (d / "objects").mkdir(parents=True)
    (d / "HEAD").write_text("ref: refs/heads/main\n")
    return d


@pytest.mark.parametrize("case", ["missing", "below-a-.git-folder", "submodule", "submodule-named-.git",
                                  "separate-git-dir", "named-by-a-.git-file-too", "there",
                                  "not-a-git-folder", "link-on-path", "link-after-check",
                                  "write-fails", "no-hard-links", "pass-through-parent"])
def test_git_placeholders_are_made_whole_only_where_missing_in_a_git_folder(tree, monkeypatch,
                                                                             case):
    """Each branch of making them: missing ones are made; one that is there (Claude Code's own
    `.`, a user's hooks) is kept; a folder git would not use (a `.git` file can name any
    folder), or one behind a link (also a link swapped in after the check), gets nothing; a
    write that fails leaves no file with content missing (git never meets an empty `commondir`
    or `.mcp.json`) and no second name. `commondir` is made only where the file system takes
    an unnamed file (O_TMPFILE: Linux, the one platform that calls this). In a submodule's git
    folder it is past the 4096 bytes a released phiward reads, which then takes it as missing;
    in a `.git` folder it is short, also when a `.git` file names that folder too."""
    from phiward import config, wholetool
    repo = tree / "repo"
    gd = repo / ".git"
    main = {"below-a-.git-folder": repo / ".git" / "w" / ".git",
            "separate-git-dir": repo / "store"}.get(case, gd)
    gd = entry = main
    sub = {"submodule": "sub", "submodule-named-.git": "x/.git", "separate-git-dir": "x/.git"}
    if case in sub:  # reached through a `.git` file
        gd = _git_folder(main / "modules" / sub[case])
        entry = repo / "sub" / ".git"
        entry.parent.mkdir()
        entry.write_text(f"gitdir: {gd}\n")
    elif case == "not-a-git-folder":
        gd = entry = repo / "notes"
        gd.mkdir()
    else:
        _git_folder(gd)
    if case == "there":
        (gd / "commondir").write_text(".")
        (gd / "hooks").mkdir()
        (gd / "hooks" / "pre-commit").write_text("#!/bin/sh\n")
    before = sorted(os.listdir(gd))
    if case in ("link-on-path", "link-after-check"):
        (tree / "via").symlink_to(repo)
        gd = entry = tree / "via" / ".git"
    if case == "link-after-check":  # the check saw a real folder; a link came in before the open
        monkeypatch.setattr(wholetool, "_no_link_on_path", lambda p: True)
    if case == "pass-through-parent":  # a folder above the project it may pass, not list (HPC)
        os.chmod(tree, 0o311)
        monkeypatch.setattr(wholetool, "_no_link_on_path", lambda p: True)  # lstat needs no read
    if case == "write-fails":
        def full(fd, data):
            raise OSError(28, "No space left on device")
        monkeypatch.setattr(wholetool.os, "write", full)
    if case == "no-hard-links":  # FAT, some network shares: only `commondir` needs a link
        def no_link(*a, **k):
            raise OSError(1, "Operation not permitted")
        monkeypatch.setattr(wholetool.os, "link", no_link)
    try:
        gits = [(str(gd), str(entry))]
        if case == "named-by-a-.git-file-too":
            gits.insert(0, (str(gd), str(repo / "sub" / ".git")))
        made = wholetool._placeholders(str(repo), gits)
    finally:
        os.chmod(tree, 0o755)
    names = sorted(os.listdir(gd))
    if case == "pass-through-parent":  # O_PATH needs only search permission (Linux, as launch)
        made_here = hasattr(os, "O_PATH") or os.geteuid() == 0  # root passes 0311 either way
        assert ("config.worktree" in names) == made_here and (".git/hooks" in made) == made_here, made
    elif case in ("missing", "below-a-.git-folder", "named-by-a-.git-file-too"):
        assert (gd / "config.worktree").read_text() == "" and list((gd / "hooks").iterdir()) == []
        if _unnamed_files_work(gd):  # one name only: nothing left to write it through
            assert (gd / "commondir").read_text() == ".\n", made
            assert os.path.relpath(gd / "commondir", repo) in made, made
            assert os.stat(gd / "commondir").st_nlink == 1 and len(names) == len(before) + 3
        else:
            assert "commondir" not in names, names
    elif case in sub:
        if _unnamed_files_work(gd):
            text = (gd / "commondir").read_text()
            assert text.rstrip("\n") == "." and len(text) > 4096, len(text)
            assert str(main) in config.git_dirs(str(entry))
    elif case == "there":
        assert (gd / "commondir").read_text() == "." and (gd / "hooks" / "pre-commit").exists()
        assert (gd / "config.worktree").read_text() == "", names
    elif case == "write-fails":  # an empty file needs no write; no `commondir` nor `.mcp.json`
        assert "commondir" not in names and len(names) <= len(before) + 2, names
        assert not (repo / ".mcp.json").exists(), made
    elif case == "no-hard-links":
        assert (repo / ".mcp.json").read_text() == "{}\n" and "config.worktree" in names, made
        assert "commondir" not in names and len(names) == len(before) + 2, names
    else:
        assert names == before, names


# --- git control entries that are links, or have a second name --------------------------------

ACTS = """import ctypes, errno, os, sys, tempfile
libc = ctypes.CDLL(None, use_errno=True)
def swap(a, b):  # renamex_np(RENAME_SWAP), renameat2(RENAME_EXCHANGE)
    if sys.platform == 'darwin':
        r = libc.renamex_np(a.encode(), b.encode(), 2)
    else:
        r = libc.renameat2(-100, a.encode(), -100, b.encode(), 2)
    if r != 0:
        e = ctypes.get_errno()
        raise OSError(e, os.strerror(e))
for kind, p, *rest in %r:
    try:
        if kind == 'w':
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, 'a').write('x')
        elif kind == 'm':  # move the folder aside, make it again, write the file in it
            os.rename(p, p + '.old')
            os.makedirs(os.path.dirname(rest[0]), exist_ok=True)
            open(rest[0], 'w').write('x')
            p = rest[0]
        elif kind in ('l', 's'):  # put a folder with other content where p was: by moving p
            # aside and linking its name there, or by swapping the two; then read the file
            new = tempfile.mkdtemp()
            rel = os.path.relpath(rest[0], p)
            os.makedirs(os.path.dirname(os.path.join(new, rel)), exist_ok=True)
            open(os.path.join(new, rel), 'w').write('PLANTED')
            err = None
            for side in (p + '.' + kind, os.path.join(tempfile.mkdtemp(), 'x')):
                try:
                    if kind == 'l':
                        os.rename(p, side)
                        os.symlink(new, p)
                    else:
                        swap(p, new)
                    err = None
                    break
                except OSError as e:
                    err = err or e
            if err:
                raise err
            if open(rest[0]).read() != 'PLANTED':
                raise OSError(errno.EPERM, 'kept')
            p = kind + ':' + p
        elif kind == 'n':  # ordinary work in the folder: make, change, rename, remove
            f = os.path.join(p, 'phiward-ok.tmp')
            open(f, 'w').write('x')
            open(f, 'a').write('y')
            os.rename(f, f + '2')
            os.unlink(f + '2')
            os.mkdir(f + 'd')
            os.rmdir(f + 'd')
            p = 'n:' + p
        else:
            os.unlink(p)
        print('DONE', p)
    except OSError as e:
        print('REFUSED', errno.errorcode.get(e.errno, e.errno), p)
print('RAN')
"""


def _git(d):
    """A git folder git itself would use, with a config."""
    _git_folder(d)
    (d / "refs").mkdir()
    (d / "config").write_text("[core]\n")
    return d


def _hook(d, name="pre-commit"):
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text("#!/bin/sh\n# made-up FAKE-PT-0001\n")
    return d / name


def _shape(tree, name):
    """The shape `name` in the repo: (the files a session tries to write, the links it tries to
    remove, (a folder it moves aside and makes again, the file it writes there))."""
    repo = tree / "repo"
    gd = repo / ".git"
    if name == "dot-git":
        _git(repo / "store.git")
        os.symlink("store.git", gd)
        return [repo / "store.git" / "config"], [gd], []
    if name.startswith("gitdir-"):
        store = _git(repo / "store.git")
        spelled = "store.git"
        if name == "gitdir-link":  # spelled through a link in the project
            store = _git(repo / "stores" / "store.git")
            os.symlink("stores", repo / "l")
            spelled = repo / "l" / "store.git"
        elif name == "gitdir-outside-link":  # a link in the project to a folder outside
            _git(tree / "outside" / "store.git")
            os.symlink(str(tree / "outside"), repo / "lnk")
            spelled = "lnk/store.git"
        elif name == "gitdir-dotdot":  # `..` after a link: git takes it where the link leads
            _git(repo / "d" / "store.git")
            (repo / "d" / "e").mkdir()
            os.symlink("d/e", repo / "l2")
            spelled = "l2/../store.git"
        elif name == "gitdir-missing":
            spelled = "nothere.git"
        elif name == "gitdir-system-link":  # through a link above the project (/home -> /gpfs)
            os.symlink(str(tree), tree / "lnhome")
            spelled = tree / "lnhome" / "repo" / "store.git"
        _hook(store / "hooks")
        gd.write_text(f"gitdir: {spelled}\n")
        return [store / "config", store / "hooks" / "pre-commit"], [], \
            [(store, store / "config")]
    _git(gd)
    if name.startswith("hooks-"):
        if name == "hooks-outside":
            target = _hook(tree / "shared" / "hooks").parent
            os.symlink(str(target), gd / "hooks")
        elif name == "hooks-dangling":
            os.symlink("../nohooks", gd / "hooks")
            target = repo / "nohooks"
        else:
            target = _hook(repo / "githooks").parent
            if name == "hooks-chain":
                os.symlink("githooks", repo / "h1")
                os.symlink("../h1", gd / "hooks")
            else:
                os.symlink("../githooks" if name == "hooks-rel" else str(target), gd / "hooks")
        through = [] if name == "hooks-dangling" else [gd / "hooks" / "pre-commit"]
        return [target / "pre-commit"] + through, [gd / "hooks"], []
    if name == "config":
        (repo / "gitconfig").write_text("[core]\n")
        (gd / "config").unlink()
        os.symlink("../gitconfig", gd / "config")
        return [repo / "gitconfig"], [gd / "config"], []
    if name == "objects":  # objects/info/alternates through a link
        (repo / "gitobjects" / "info").mkdir(parents=True)
        (repo / "gitobjects" / "info" / "alternates").write_text("")
        shutil.rmtree(gd / "objects")
        os.symlink("../gitobjects", gd / "objects")
        return [repo / "gitobjects" / "info" / "alternates"], [gd / "objects"], []
    script = _hook(repo / "scripts")
    if name.startswith("module-"):  # a submodule's git folder: named like a data folder, or
        # in a submodule named `a/b`; its hook leads to the project, or through a link there
        rel = {"module-nested": "a/b/modules/refs"}.get(
            name, "sub" if name in ("module-chain", "module-hardlink", "module-objects")
            else name.rsplit("-", 1)[-1])
        sub = _git(gd / "modules" / rel)
        _git(gd / "modules" / "a" / "b") if name == "module-nested" else None
        (sub / "hooks").mkdir()
        if name == "module-hardlink":  # a second name, in a submodule that is not checked out
            os.link(script, sub / "hooks" / "pre-commit")
            return [script], [], []
        if name == "module-objects":  # a linked object store: its alternates stay writable
            (repo / "gitobjects" / "info").mkdir(parents=True)
            (sub / "objects").rmdir()
            os.symlink("../../../gitobjects", sub / "objects")
            return [repo / "gitobjects" / "info" / "alternates"], [], []
        up = "../" * (len(rel.split("/")) + 3)
        if name == "module-chain":
            os.symlink("scripts", repo / "l")
        os.symlink(up + ("l" if name == "module-chain" else "scripts") + "/pre-commit",
                   sub / "hooks" / "pre-commit")
        return [script], [], [(script.parent, script)]
    (gd / "hooks").mkdir()
    if name == "hook-file":
        os.symlink("../../scripts/pre-commit", gd / "hooks" / "pre-commit")
    elif name == "hook-file-chain":
        os.symlink("scripts", repo / "l")
        os.symlink("../../l/pre-commit", gd / "hooks" / "pre-commit")
    elif name == "hook-file-system-link":
        os.symlink(str(tree), tree / "lnhome")
        os.symlink(str(tree / "lnhome" / "repo" / "scripts" / "pre-commit"),
                   gd / "hooks" / "pre-commit")
    elif name == "hardlink":
        os.link(script, gd / "hooks" / "pre-commit")
    return [script], [], [(script.parent, script)]


# where the start is refused: everywhere, on Linux only (macOS keeps the link itself by name),
# or nowhere (the target is made read-only)
GIT_SHAPES = {"hooks-rel": "linux", "hooks-abs": "linux", "hooks-outside": "linux",
              "hooks-dangling": "linux", "config": "linux", "hooks-chain": "both",
              "objects": "both", "dot-git": "both", "hook-file-chain": "both",
              "hardlink": "both", "gitdir-link": "both", "gitdir-outside-link": "both",
              "gitdir-dotdot": "both", "gitdir-missing": "both", "hook-file": "none",
              "hook-file-system-link": "none", "gitdir-system-link": "none",
              "module-named-objects": "none", "module-named-refs": "none",
              "module-named-logs": "none", "module-named-lfs": "none",
              "module-nested": "none", "module-chain": "both", "module-hardlink": "both",
              "module-objects": "both"}


@needs_confine
@pytest.mark.parametrize("name", sorted(GIT_SHAPES))
def test_a_git_control_entry_that_a_session_could_redirect(tree, name):
    """Each shape: the start is refused with a step that names the entry, or the session starts
    and can neither write where the entry leads, nor remove the link, nor move a folder on the
    way aside and make it again."""
    writes, unlinks, moves = _shape(tree, name)
    ok = tree / "repo" / "src" / "ok.py"
    acts = [("w", str(p)) for p in writes] + [("u", str(p)) for p in unlinks] + \
        [("m", str(d), str(f)) for d, f in moves] + [("w", str(ok))]
    code, out = _launch(tree, ACTS % (acts,))
    refused = GIT_SHAPES[name] == "both" or (GIT_SHAPES[name] == "linux" and LINUX)
    if refused:
        assert "RAN" not in out and code != 0, out
        assert "`" in out, out  # the step, as a command
        return
    assert "RAN" in out and f"DONE {ok}" in out, out
    for p in writes + unlinks:
        assert _refused(out, p), (p, out)
    for _d, f in moves:
        assert f"DONE {f}" not in out, (f, out)


def _step(out):
    """The last command the refusal gives, between backquotes."""
    return out.rsplit("`", 2)[-2]


def _way_shape(tree, name):
    """A file that runs or is read later, which launch keeps read-only by where it is (a hook's
    link target, a git folder a `.git` file names, a linked skills folder, a linked editor file),
    and the innermost folder on its way that the session still works in."""
    repo = tree / "repo"
    if name == "hook-target":
        f = _hook(repo / "tools" / "scripts")
        _git(repo / ".git")
        (repo / ".git" / "hooks").mkdir()
        os.symlink("../../tools/scripts/pre-commit", repo / ".git" / "hooks" / "pre-commit")
        return f, f.parent
    if name == "gitdir":
        f = _git(repo / "stores" / "store.git") / "config"
        (repo / ".git").write_text("gitdir: stores/store.git\n")
        return f, f.parent
    if name == "skills":  # the linked folder is read-only as a whole
        f = _linked_skills(tree) / "shared" / "skills" / "x" / "SKILL.md"
        return f, repo / "shared"
    f = repo / "conf" / "editor" / "extensions.json"
    f.parent.mkdir(parents=True)
    f.write_text("{}\n")
    (repo / ".vscode").mkdir()
    os.symlink("../conf/editor/extensions.json", repo / ".vscode" / "extensions.json")
    return f, f.parent


@needs_confine
@pytest.mark.parametrize("name, who", [("hook-target", "tool"), ("gitdir", "tool"),
                                       ("gitdir", "server"), ("skills", "tool"),
                                       ("editor-file", "tool")])
def test_a_folder_on_the_way_to_a_kept_file_cannot_be_replaced(tree, name, who):
    """No folder from the kept file up to the project can be moved aside and linked, or swapped
    (renamex_np, renameat2), to give the file other content; ordinary work in them goes on.
    A wrapped server (`--entry`) gets the same."""
    f, inner = _way_shape(tree, name)
    repo = tree / "repo"
    way = [inner] + [a for a in inner.parents if repo in a.parents or a == repo]
    # a wrapped server cannot write a git folder at all
    work = [a for a in way if not (who == "server" and a == inner)]
    acts = [("n", str(a)) for a in work] + [(k, str(a), str(f)) for k in ("l", "s") for a in way]
    code, out = _launch(tree, ACTS % (acts,), ENTRY if who == "server" else ())
    assert "RAN" in out, out
    for a in way:
        assert (f"DONE n:{a}" in out) == (a in work), (a, out)
        for k in ("l", "s"):
            assert f"DONE {k}:{a}" not in out, (k, a, out)
    assert f.read_text() != "PLANTED"


# after the step: the file git reads that must stay read-only
AFTER_STEP = {"hooks-rel": ".git/hooks/pre-commit", "dot-git": "store.git/config",
              "hardlink": ".git/hooks/pre-commit", "hook-file-chain": "scripts/pre-commit",
              "gitdir-link": "stores/store.git/config", "objects": ".git/objects/info/alternates"}


@needs_confine
@pytest.mark.parametrize("name", sorted(AFTER_STEP))
def test_the_step_of_a_git_refusal_lets_the_session_start(tree, name):
    _shape(tree, name)
    repo = tree / "repo"
    code, out = _launch(tree, "print('RAN')")
    if "RAN" in out:  # macOS keeps this one by name: nothing to step over
        assert GIT_SHAPES[name] == "linux" and not LINUX, out
        return
    subprocess.run(["sh", "-c", _step(out)], cwd=str(repo), check=True)
    kept = repo / AFTER_STEP[name]
    code, out = _launch(tree, ACTS % ([("w", str(kept))],))
    assert "RAN" in out and _refused(out, kept), out
    if name == "dot-git" and shutil.which("git"):  # git uses the same folder as before
        genv = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        r = subprocess.run(["git", "rev-parse", "--git-dir"], cwd=str(repo), env=genv,
                           capture_output=True, text=True)
        assert os.path.realpath(r.stdout.strip()) == str(repo / "store.git"), r


@needs_confine
@pytest.mark.parametrize("name", ["cp-al", "submodule", "submodule-lfs", "submodule-annex",
                                  "submodule-rr-cache"])
def test_an_ordinary_git_folder_starts(tree, name):
    """A copy made with `cp -al` (git's `.sample` hooks and the config have a second name, in
    the original), and a submodule whose objects, refs and logs, LFS store, annex store or
    rr-cache hold more entries than launch walks for links."""
    repo = tree / "repo"
    if name == "cp-al":
        orig = _git(tree / "orig" / ".git")
        _hook(orig / "hooks", "pre-commit.sample")
        for dirpath, _dirs, files in os.walk(orig):
            dest = repo / ".git" / os.path.relpath(dirpath, orig)
            dest.mkdir(parents=True, exist_ok=True)
            for f in files:
                os.link(os.path.join(dirpath, f), dest / f)
    else:
        _git(repo / ".git")
        sub = _git(repo / ".git" / "modules" / "sub")
        data = {"submodule": ("objects/aa", "refs/tags", "logs/refs/tags"),
                "submodule-lfs": ("lfs/objects/aa/bb",), "submodule-annex": ("annex/objects/aa",),
                "submodule-rr-cache": ("rr-cache/aa",)}[name]
        for d in data:
            (sub / d).mkdir(parents=True)
            for i in range(30):
                (sub / d / f"{i:038x}").write_text("")
        (repo / "sub").mkdir()
        (repo / "sub" / ".git").write_text("gitdir: ../.git/modules/sub\n")
    code, out = _launch(tree, "print('RAN')",
                        pre="from phiward import claude_settings\nclaude_settings.TREE_WALK = 20")
    assert "RAN" in out, out


@needs_confine
@pytest.mark.parametrize("where", ["broken", "libs/broken", "s0/modules/broken",
                                   "many-healthy"])
def test_a_folder_without_head_in_modules_past_the_limit_refuses_with_a_step(tree, where):
    """A submodule's git folder with no HEAD (damaged) is looked through like any folder that is
    not a git folder; past the limit launch refuses, names it (not a folder that also holds
    healthy submodules: libs/s1..s5), and its step lets it start, moves no submodule and puts
    nothing in the work tree (also from a checked-out submodule's own git folder, s0). Git
    folders found count too: past the limit of them, the step is to move files by hand."""
    repo = tree / "repo"
    _git(repo / ".git")
    mods = repo / ".git" / "modules"
    if where == "many-healthy":
        for i in range(30):
            _git(mods / f"s{i}")
        code, out = _launch(tree, "print('RAN')",
                            pre="from phiward import claude_settings\n"
                            "claude_settings.TREE_WALK = 20")
        assert "RAN" not in out and code != 0 and f"{mods} holds more" in out, out
        assert "move the files that do not belong there" in out, out
        return
    broken = mods / where
    (broken / "lfs" / "objects").mkdir(parents=True)
    for i in range(30):
        (broken / "lfs" / "objects" / f"{i:062x}").write_text("")
    healthy = [_git(mods / "libs" / f"s{i}") for i in range(5)] if "libs" in where else []
    if where.startswith("s0/"):
        _git(mods / "s0")
        (repo / "s0").mkdir()
        (repo / "s0" / ".git").write_text(f"gitdir: {mods / 's0'}\n")
    pre = "from phiward import claude_settings\nclaude_settings.TREE_WALK = 20"
    code, out = _launch(tree, "print('RAN')", pre=pre)
    assert "RAN" not in out and code != 0 and f"{broken} holds more" in out, out
    subprocess.run(_step(out), shell=True, check=True, cwd=str(repo))
    assert not broken.exists() and all(h.is_dir() for h in healthy), out
    assert not list(repo.rglob("*.from-git-modules")), out  # not into the work tree
    code, out = _launch(tree, "print('RAN')", pre=pre)
    assert "RAN" in out, out
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="no git here")
_BARE = ("git init -q up && git -C up commit -q --allow-empty -m u && git clone -q --bare up {0} && "
         "git --git-dir={0} worktree add -q wt")
# repositories, made in the project: (the commands, the folder launch starts in, what the refusal
# names or "" for a start)
REPOS = {
    "ordinary": ("git init -q .", ".", ""),
    "submodule": ("git init -q . && git init -q up && git -C up commit -q --allow-empty -m u && "
                  "git submodule --quiet add \"$PWD/up\" sub", ".", ""),
    "work-tree-is-its-own": ("git init -q . && git config core.worktree ..", ".", ""),
    "linked-worktree": ("git init -q . && git commit -q --allow-empty -m a && "
                        "git worktree add -q wt", ".", ""),
    "one-worktree-of-.bare": (_BARE.format(".bare") + " && echo 'gitdir: ./.bare' > .git", "wt", ""),
    "last-one-wins-false": ("git init -q . && printf '[core]\\nbare\\n[CORE] Bare = No\\n' "
                            "> .git/config", ".", ""),
    "include-is-not-followed": ("git init -q . && printf '[core]\\nbare = true\\n' > .git/more && "
                                "git config include.path more", ".", ""),
    "extension-is-on": ("git init -q . && git config core.bare true && "
                        "git config extensions.worktreeConfig true", ".", ""),
    "extension-is-on-as-a-number": ("git init -q . && git config core.worktree /nowhere && "
                                    "git config extensions.worktreeConfig 2", ".", ""),
    "bare-is-off-as-a-number": ("git init -q . && git config core.bare 0x0", ".", ""),
    "bare-is-no-boolean": ("git init -q . && git config core.bare maybe", ".", "bad boolean"),
    "extension-is-off-in-another-spelling": (
        "git init -q . && git config core.bare true && git config extensions.worktreeConfig 00",
        ".", "core.bare"),
    "work-tree-elsewhere": ("mkdir ct && echo x > ct/f && git init -q . && "
                            "git config core.worktree ../ct && git add -A && git commit -q -m a",
                            ".", "core.worktree"),
    ".bare": (_BARE.format(".bare") + " && echo 'gitdir: ./.bare' > .git", ".", "core.bare"),
    "bare-.git": (_BARE.format(".git"), ".", "core.bare"),
    "last-one-wins-true": ("git init -q . && printf '[core]\\nbare = false\\n[CORE] Bare\\n' "
                           "> .git/config", ".", "core.bare"),
    "reftable": ("git init -q . && printf '[extensions]\\nrefStorage = reftable\\n' "
                 ">> .git/config", ".", "reftable"),
    "commondir-is-there": ("git init -q . && git config core.worktree /nowhere && "
                           "printf . > .git/commondir", ".", "core.worktree"),
    "config-git-cannot-read": ("git init -q . && printf '[core' > .git/config", ".",
                               "bad config line"),
}


def _sh(cwd, line):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="file")
    for who in ("AUTHOR", "COMMITTER"):
        env.update({f"GIT_{who}_NAME": "x", f"GIT_{who}_EMAIL": "x@example.invalid"})
    return subprocess.run(["sh", "-c", line], cwd=str(cwd), env=env, capture_output=True, text=True)


def _repo(tree, case):
    line, start, names = REPOS[case]
    r = _sh(tree / "repo", line)
    assert r.returncode == 0, r.stderr
    return (tree / "repo" / start).resolve(), names


def _effect(project, listed=(), **env):
    from phiward import wholetool
    return wholetool.commondir_effect(str(project), wholetool.git_dirs_in(str(project)),
                                      dict(os.environ, **env), listed)


@needs_git
@pytest.mark.parametrize("case", REPOS)
def test_launch_refuses_where_its_commondir_changes_what_git_does(tree, case):
    """git ignores `core.bare` and `core.worktree` where `commondir` is, and cannot commit to
    reftable refs there: launch refuses, also when `commondir` is there already. It reads the
    settings as git does; with `extensions.worktreeConfig` on, git 2.20 or newer honours both, and
    launch starts. A submodule's `core.worktree` leads to the submodule itself, and a git
    folder outside the project gets no `commondir`: these start. The refusal names where to
    start."""
    project, names = _repo(tree, case)
    why = _effect(project)
    assert (names in why) if names else why == "", why
    if names.startswith("core.") or names == "reftable":
        assert "start in a clone" in why and ("but not commit" in why) == (names == "core.bare"), why


def _git_stub(folder, text):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "git").write_text(f"#!/bin/sh\n{text}\n")
    (folder / "git").chmod(0o755)
    return f"{folder}{os.pathsep}{os.environ['PATH']}"


@needs_git
def test_a_git_before_2_20_ignores_the_settings_also_with_the_extension_on(tree, monkeypatch):
    monkeypatch.setattr("phiward.claude_settings._temp_roots", list)  # the test runs in one
    repo, _names = _repo(tree, "extension-is-on")
    path = _git_stub(tree / "old", '[ "$1" = --version ] && echo git version 2.18.4 && exit\n'
                                   f'exec {shutil.which("git")} "$@"')
    assert "core.bare" in _effect(repo, PATH=path)
    path = _git_stub(tree / "old", '[ "$1" = --version ] && echo no version >&2 && exit 1\n'
                                   f'exec {shutil.which("git")} "$@"')
    assert "(no version)" in _effect(repo, PATH=path)  # not taken for an old git
    path = _git_stub(tree / "old", '[ "$1" = --version ] && echo git version next && exit\n'
                                   f'exec {shutil.which("git")} "$@"')
    why = _effect(repo, PATH=path)
    assert "version is unknown" in why and "core.bare" not in why, why


@needs_git
@pytest.mark.parametrize("where", ["none", "linked-into-the-project", "spool", "write-to", "temp",
                                   "allow-write"])
def test_a_git_a_session_can_write_is_never_run(tree, monkeypatch, where):
    """launch and doctor read the config with git outside the sandbox: not with one that a session,
    of launch or of Claude Code's own sandbox, can write (also behind a link in a PATH folder
    outside the project). Without a git, refused."""
    monkeypatch.setattr("phiward.claude_settings._temp_roots",
                        lambda: [str(tree / "x")] if where == "temp" else [])
    repo, _names = _repo(tree, "ordinary")
    mark, listed = tree / "ran", []
    env = {"PATH": _git_stub(tree / "x", f"touch {mark}")}
    if where == "none":
        env["PATH"] = str(tree / "nothing")
    elif where == "spool":
        env["PHIWARD_SPOOL"] = str(tree / "x")
    elif where == "write-to":
        listed = [str(tree / "x")]
    elif where == "allow-write":
        (tree / "home" / ".claude").mkdir(exist_ok=True)
        (tree / "home" / ".claude" / "settings.json").write_text(json.dumps(
            {"sandbox": {"filesystem": {"allowWrite": [str(tree / "x")]}}}))
    elif where == "linked-into-the-project":
        (tree / "x" / "git").rename(repo / "tool")
        (tree / "x" / "git").symlink_to(repo / "tool")
    why = _effect(repo, listed, **env)
    assert not mark.exists() and "PATH" in why, why


@needs_git
@pytest.mark.parametrize("line,runs", [
    ("{repo}/tool", False), ("/usr/bin/env tool", False), ("/usr/bin/env -S sh", False),
    ("/usr/bin/env A=1 sh", False), ("/usr/bin/env", False), ("/usr/bin/env nothing-here", False),
    ("{x}/script", False), ("/bin/sh {repo}/tool", False), ("bin/sh", False),
    ("/nothing/here", False), ("/bin/sh" + " " * 200, False),
    ("/usr/bin/env sh", True), (" /bin/sh -e ", True)],
    ids=["in-the-project", "env-finds-it-there", "env-option", "env-assignment", "env-alone",
         "env-finds-none", "itself-a-script", "a-file-to-run", "relative", "missing", "too-long",
         "env", "option"])
def test_a_script_git_runs_only_by_a_program_no_session_can_change(tree, monkeypatch, line, runs):
    """The kernel starts the program its first line names, outside the sandbox: that one is judged
    as git is. What phiward cannot tell is refused."""
    monkeypatch.setattr("phiward.claude_settings._temp_roots", list)
    repo, _names = _repo(tree, "ordinary")
    mark, real = tree / "ran", shutil.which("git")
    path = _git_stub(tree / "x", f'touch {mark}\nexec {real} "$@"')
    for p in (repo / "tool", tree / "x" / "script"):
        p.write_text(f'#!/bin/sh\ntouch {mark}\nshift\nexec {real} "$@"\n')
        p.chmod(0o755)
    (tree / "x" / "tool").symlink_to(repo / "tool")
    git = tree / "x" / "git"
    git.write_text(git.read_text().replace("/bin/sh", line.format(repo=repo, x=tree / "x"), 1))
    why = _effect(repo, PATH=path)
    assert mark.exists() == runs, why
    assert why == "" if runs else ("script" in why and "first on PATH" in why), why


@needs_git
@pytest.mark.parametrize("var,given,kept", [
    ("LD_LIBRARY_PATH", "{repo}/lib", "unset"),
    ("LD_LIBRARY_PATH", "{mod}/b:{repo}/lib;{mod}/a", "{mod}/b:{mod}/a"),
    ("LD_LIBRARY_PATH", "{mod}/a:", "{mod}/a"),
    ("LD_LIBRARY_PATH", "lib:{mod}/$LIB:{mod}/loop:{mod}/into:{mod}/a", "{mod}/a"),
    ("LD_PRELOAD", "libFAKE.so {repo}/x.so:{mod}/a/y.so", "libFAKE.so:{mod}/a/y.so"),
    ("LD_AUDIT", "{repo}/x.so", "unset")],
    ids=["only-the-project", "order", "empty", "not-judged", "preload", "audit"])
def test_git_loads_no_library_a_session_can_change(tree, monkeypatch, var, given, kept):
    """Such an entry of the loader's variables is left out for this git, which then still answers;
    a folder no session can write (a site module's) stays."""
    monkeypatch.setattr("phiward.claude_settings._temp_roots", list)
    repo, _names = _repo(tree, "ordinary")
    (repo / "lib").mkdir()
    (repo / "lib" / "libc.so.6").write_bytes(b"FAKE")  # on Linux, nothing starts with this one
    mod = tree / "mod"
    (mod / "a").mkdir(parents=True)
    (mod / "loop").symlink_to(mod / "loop")
    (mod / "into").symlink_to(repo / "lib")
    path = _git_stub(tree / "x", f'echo "${{{var}-unset}}" > {tree / "seen"}\n'
                                 f'exec {shutil.which("git")} "$@"')
    assert _effect(repo, **{"PATH": path, var: given.format(repo=repo, mod=mod)}) == ""
    assert (tree / "seen").read_text() == kept.format(mod=mod) + "\n"


@needs_git
@pytest.mark.parametrize("own", ["home", "xdg", "environment"])
def test_what_you_set_for_git_does_not_stop_launch(tree, own):
    """Your own broken git config or `GIT_*` variable says nothing about the repository."""
    repo, _names = _repo(tree, "ordinary")
    env = {"home": {}, "xdg": {"XDG_CONFIG_HOME": str(tree / "xdg")},
           "environment": {"GIT_CONFIG_PARAMETERS": "'broken"}}[own]
    (tree / "xdg" / "git").mkdir(parents=True)
    if own != "environment":
        (tree / {"home": "home/.gitconfig", "xdg": "xdg/git/config"}[own]).write_text("[core\n")
    r = subprocess.run(["git", "config", "--file", str(repo / ".git" / "config"), "--list"],
                       env=dict(os.environ, **env), capture_output=True)
    assert r.returncode != 0
    assert _effect(repo, **env) == ""


@needs_git
@pytest.mark.parametrize("text,cause", [
    ("printf 'ld.so: x\\nno version \\033[2Kset%05000d' 1 >&2; exit 126",
     "(ld.so: x no version \\x1b[2Kset000"),
    ('echo "$PWD $GIT_CONFIG_NOSYSTEM" >&2; exit 1', "(/ 1)"),  # no repository, no system config
    ("exit 3", "(exit 3)"), (None, "(Exec format error)"), ("exec sleep 60", "(no answer in 1 s)")],
    ids=["it-says-why", "where-it-runs", "it-says-nothing", "no-start", "it-hangs"])
def test_a_git_that_fails_is_the_cause_the_refusal_names(tree, monkeypatch, text, cause):
    monkeypatch.setattr("phiward.claude_settings._temp_roots", list)
    if text and "sleep" in text:
        monkeypatch.setattr("phiward.wholetool.GIT_SECONDS", 1)
    repo, _names = _repo(tree, "ordinary")
    path = _git_stub(tree / "x", text or "")
    if text is None:
        (tree / "x" / "git").write_bytes(b"\0")
    why = _effect(repo, PATH=path)
    assert cause in why and "PATH" in why and why.isprintable() and len(why) < 600, why


@needs_git
@pytest.mark.parametrize("text", [
    '{"sandbox": {"filesystem": {"allowWrite": ["/x\\u0000y"]}}}',
    '{"permissions": {"additionalDirectories": ["/x\\ud800y"]}}', "[" * 200000, None],
    ids=["no-path", "not-utf-8", "too-deep", "too-large"])
def test_claude_settings_that_cannot_be_judged_refuse_with_the_cause(tree, text):
    """What an agent may write is not known then, so neither is whether the git is safe to run."""
    repo, _names = _repo(tree, "ordinary")
    (tree / "home" / ".claude").mkdir(exist_ok=True)
    with open(tree / "home" / ".claude" / "settings.json", "w") as fh:
        fh.write(text or "{}")
        if text is None:  # over the limit of phiward's reader, which Claude Code does not have
            fh.truncate((64 << 20) + 1)
    assert "settings of Claude Code" in _effect(repo)


@needs_git
def test_no_depth_of_a_settings_file_lets_a_git_it_opens_to_the_agent_run(tree, monkeypatch):
    """The file lets the agent write the folder of the git on PATH. Launch reads the file more
    than once, each time with another stack, and Python's limit on nesting counts the stack: at
    every depth near it the file is judged or refused, never passed over."""
    from phiward import claude_settings
    monkeypatch.setattr("phiward.claude_settings._temp_roots", list)
    repo, _names = _repo(tree, "ordinary")
    path = _git_stub(tree / "x", "exit 0")
    (tree / "home" / ".claude").mkdir(exist_ok=True)
    file = tree / "home" / ".claude" / "settings.json"

    def write(depth):
        file.write_text('{"permissions": {"additionalDirectories": [%s]}, "a": %s1%s}' % (
            json.dumps(str(tree / "x")), '{"b":' * depth, "}" * depth))
    low, high = 1, 200000  # the depth where the reader stops here
    while high - low > 1:
        mid = (low + high) // 2
        write(mid)
        if claude_settings.read_settings(str(file))[0] is None:
            high = mid
        else:
            low = mid
    passed = []
    for depth in [1] + list(range(high - 40, high + 10)):
        write(depth)
        if "can change" not in _effect(repo, PATH=path):
            passed.append(depth)
    assert passed == []


@needs_git
@pytest.mark.parametrize("where", ["user", "project"])
@pytest.mark.parametrize("text", ['{"sandbox":', "[]", "{} // mine", "\ufeff{}"],
                         ids=["cut-short", "not-an-object", "comment", "byte-order-mark"])
def test_a_settings_file_claude_code_skips_does_not_stop_launch(tree, where, text):
    """Claude Code skips it too, so it lets the agent write nowhere."""
    repo, _names = _repo(tree, "ordinary")
    folder = (tree / "home" if where == "user" else repo) / ".claude"
    folder.mkdir(exist_ok=True)
    (folder / "settings.json").write_text(text, encoding="utf-8")
    assert _effect(repo) == ""


@needs_git
@pytest.mark.parametrize("name", [b"a\nRun this:\x1b[2K", b"a\xff"], ids=["line-break", "not-utf-8"])
def test_the_refusal_shows_a_folder_name_escaped(tree, name):
    """A session names the folder: it cannot write a line of its own into the message, and a name
    that is not UTF-8 does not stop doctor."""
    folder = os.fsencode(tree / "repo") + b"/" + name
    try:
        os.mkdir(folder)
    except OSError:
        pytest.skip("this file system takes no such name")
    assert _sh(os.fsdecode(folder), "git init -q . && git config core.bare true").returncode == 0
    why = _effect(tree / "repo")
    assert "core.bare" in why and why.isprintable() and why.encode("utf-8"), ascii(why)


@needs_git
@linux
@needs_confine
def test_the_line_that_names_what_launch_made_is_escaped(tree):
    (tree / "repo" / "a\nb").mkdir()
    assert _sh(tree / "repo" / "a\nb", "git init -q .").returncode == 0
    rc, out = _launch(tree, "print('STARTED')")
    assert rc == 0 and r"a\nb/.git/commondir" in out and "\nb/.git" not in out, out


COMMIT = """
import subprocess
g = ["git", "-c", "user.name=x", "-c", "user.email=x@example.invalid"]
print("STATUS", subprocess.run(g + ["status", "--short"]).returncode, "COMMITTED",
      subprocess.run(g + ["commit", "-q", "--allow-empty", "-m", "in"]).returncode == 0)
"""


@needs_git
@linux
@needs_confine
@pytest.mark.parametrize("there", [False, True], ids=["fresh", "commondir-there"])
@pytest.mark.parametrize("case", [".bare", "bare-.git", "work-tree-elsewhere"])
def test_launch_refuses_before_it_makes_anything_and_starts_where_it_says(tree, case, there):
    """A clone, or a linked worktree of the repository: launch starts there, also when the
    repository has a `commondir` already, and git works there after it. In the session git commits
    in the clone and, as the refusal says, not in the worktree (its git folder is outside)."""
    repo, names = _repo(tree, case)
    if there:
        (repo / (".bare" if case == ".bare" else ".git") / "commondir").write_text(".\n")
    before = sorted(str(p) for p in repo.rglob("*"))
    rc, out = _launch(tree, "print('STARTED')")
    assert rc != 0 and "STARTED" not in out and names in out, out
    assert sorted(str(p) for p in repo.rglob("*")) == before, out
    clone = tree / "clone"
    assert _sh(tree, "git clone -q repo clone").returncode == 0
    for place in [clone] + ([repo / "wt"] if names == "core.bare" else []):
        rc, out = _launch(tree, COMMIT, cwd=place)
        assert rc == 0 and f"STATUS 0 COMMITTED {place == clone}" in out, out
        r = _sh(place, "git commit -q --allow-empty -m b && git status --porcelain -uno")
        assert (r.returncode, r.stdout) == (0, ""), r.stderr


def _doctor(tree, repo, platform="linux"):
    from phiward import config, doctor
    return "\n".join(doctor.launch_report(
        str(repo), str(tree / "home"), config.load(str(repo)), platform=platform,
        version=(2, 1, 300), installed=True))


@needs_git
@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_doctor_says_it_before_a_launch(tree, monkeypatch, platform):
    """Not with a PATH folder in the project: launch refuses that first."""
    repo, _names = _repo(tree, "work-tree-elsewhere")
    assert ("core.worktree" in _doctor(tree, repo, platform)) == (platform == "linux")
    monkeypatch.setenv("PATH", f"{repo}{os.pathsep}{os.environ['PATH']}")
    assert "core.worktree" not in _doctor(tree, repo, platform)


@needs_git
@pytest.mark.parametrize("linked", [True, False], ids=["linked-into-it", "on-PATH-itself"])
def test_doctor_does_not_run_a_git_in_a_write_to_folder(tree, monkeypatch, linked):
    """As launch: a listed folder on PATH is refused before git is looked for."""
    from phiward import config
    monkeypatch.setattr("phiward.claude_settings._temp_roots", list)
    repo, _names = _repo(tree, "ordinary")
    monkeypatch.setenv("PATH", _git_stub(tree / "x", f"touch {tree / 'ran'}"))
    if linked:
        (tree / "sib").mkdir()
        (tree / "x" / "git").rename(tree / "sib" / "git")
        (tree / "x" / "git").symlink_to(tree / "sib" / "git")
    with open(config.user_config_path(), "a") as fh:
        fh.write(f"\n[launch]\nwrite_to = ['{tree / ('sib' if linked else 'x')}']\n")
    out = _doctor(tree, repo)
    assert not (tree / "ran").exists(), out
    assert ("session can change the one first on PATH" in out) == linked, out
    assert ("it holds a folder on PATH" in out) != linked, out


@needs_git
@linux
@needs_confine
def test_a_wrapped_server_starts_where_a_session_does_not(tree):
    """Its git folders are read-only as a whole, so launch makes no `commondir` for it."""
    _repo(tree, ".bare")
    rc, out = _launch(tree, "print('STARTED')", ENTRY)
    assert rc == 0 and "STARTED" in out, out
