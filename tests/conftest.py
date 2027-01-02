"""Shared fixtures: a made-up folder tree with obviously fake identifiers, and a config that
protects part of it. Nothing here reads the operator's own config or data."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
# On macOS pytest's default temp root is the per-user temp folder, which `launch` lets the tool
# write; the made-up trees go under /private/tmp instead, so write tests see the real rule
if sys.platform == "darwin" and "PYTEST_DEBUG_TEMPROOT" not in os.environ:
    os.makedirs("/private/tmp/phiward-tests", exist_ok=True)
    os.environ["PYTEST_DEBUG_TEMPROOT"] = "/private/tmp/phiward-tests"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
# The made-up launcher folders (`tree/bin`) must be PATH folders phiward trusts as the
# launcher's: ones no other account can write (`service._safe_path_entries`). Under a umask of
# 002 (Debian's default for a user with a private group) a new folder is group-writable.
os.umask(0o022)


def _without_real_claude(path):
    """PATH without a folder that holds a `claude`: every child process (doctor, install,
    setup, and theirs) inherits PATH, so none runs the real `claude --version` or changes the
    real `claude`'s folder (install.claude_folder_lines), wherever it is installed (the home
    folder, Homebrew). A test that needs a `claude` puts a made-up one on PATH itself."""
    return ":".join(e for e in path.split(":") if not os.path.lexists(
        os.path.join(e or ".", "claude")))


def _real_home():
    import pwd
    return os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)


REAL_HOME = _real_home()
_PATH = os.environ.get("PATH", "")
os.environ["PATH"] = _without_real_claude(_PATH)
# a folder outside the home folder goes with every other program in it: say so, as a test
# that needs one of them then skips
_GONE = [e for e in _PATH.split(":") if e and e not in os.environ["PATH"].split(":")
         and not os.path.realpath(e).startswith(REAL_HOME + "/")]
if _GONE:
    print(f"NOTE: these PATH folders hold a `claude`, so the tests run without them and every "
          f"program in them: {', '.join(_GONE)}", file=sys.stderr)
# a test's child processes get this folder first on PYTHONPATH: its sitecustomize makes the
# account's home folder the child's $HOME (`_children_never_see_the_real_home`)
CHILD_SITE = str(Path(__file__).with_name("childsite"))
STEP = "run the suite with --basetemp=/tmp/phiward-pt (tests/README.md)"
# where an operator's own settings may be named; one that points into the real home folder is
# cleared for the run
_PLACES = ("PHIWARD_CONFIG", "PHIWARD_SPOOL", "CLAUDE_CONFIG_DIR", "XDG_CONFIG_HOME",
           "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME")


def pytest_configure(config):
    """The made-up trees and temp files never lie in a git work tree (a test's `git commit`
    would land in that repository), in a `.claude` folder or below a folder that holds one (a
    Claude Code project, a home folder with Claude Code's settings: phiward takes every tree
    there for a project, as setup_cmd's project lookup walks up to /). The run has a made-up
    HOME."""
    if os.environ.get("GIT_DIR") or os.environ.get("GIT_WORK_TREE"):
        raise pytest.UsageError("GIT_DIR or GIT_WORK_TREE is set: a test's git commands would "
                                f"use that repository. Unset them and {STEP}.")
    import tempfile
    # the basetemp, the root of the run's made-up HOME (and of pytest's own folder when there
    # is no basetemp), and the temp folder
    for base in (config.option.basetemp, os.environ.get("PYTEST_DEBUG_TEMPROOT"),
                 tempfile.gettempdir()):
        if not base:
            continue
        p = Path(os.path.realpath(base))
        for d in [p, *p.parents]:
            where = ("a .claude folder" if d.name == ".claude" else
                     "a folder that holds a .claude folder" if os.path.lexists(d / ".claude")
                     else "a git work tree" if os.path.lexists(d / ".git") else "")
            if where:
                raise pytest.UsageError(f"the temp folder {base} is inside {where} ({d}): "
                                        f"{STEP}, and a TMPDIR outside it.")
    # pytest empties the basetemp when a test first asks for a folder: the run's HOME is made
    # in PYTEST_DEBUG_TEMPROOT, so that may not be in it
    root = os.environ.get("PYTEST_DEBUG_TEMPROOT")
    if config.option.basetemp and root:
        b, r = os.path.realpath(config.option.basetemp), os.path.realpath(root)
        if r == b or r.startswith(b + "/"):
            raise pytest.UsageError(f"PYTEST_DEBUG_TEMPROOT {root} is inside the basetemp, which "
                                    f"pytest empties: unset it and {STEP}.")
    for k in _PLACES:
        v = os.environ.get(k)
        if v and (os.path.realpath(v) + "/").startswith(REAL_HOME + "/"):
            del os.environ[k]
    # an empty folder for the run (the `tree` fixture gives each of its tests one of its own)
    home = tempfile.mkdtemp(prefix="phiwardhome", dir=os.environ.get("PYTEST_DEBUG_TEMPROOT")
                            or "/tmp")
    config._phiward_home = home
    os.environ["HOME"] = os.path.realpath(home)


def pytest_unconfigure(config):
    home = getattr(config, "_phiward_home", None)
    if home:
        shutil.rmtree(home, ignore_errors=True)


# the confinement self-test runs once, here, with the operator's own HOME and PATH (not inside
# a test that made them up)
import helpers  # noqa: E402,F401


# --- skips that hide tests ---------------------------------------------------------------------
# A test that starts to skip loses its coverage without a failure. With PHIWARD_CHECK_SKIPS=1
# (CI), a skip that is not in tests/expected_skips_<platform>.txt fails the run;
# PHIWARD_WRITE_SKIPS=FILE writes this run's skips there, to make or update a list.
_SKIPPED: list = []


def pytest_runtest_logreport(report):
    if report.skipped and not hasattr(report, "wasxfail"):
        _SKIPPED.append(report.nodeid)


def pytest_collectreport(report):
    if report.skipped:  # a whole module skipped while collected (importorskip at the top)
        _SKIPPED.append(report.nodeid)


def _expected_skips() -> list:
    f = Path(__file__).with_name(f"expected_skips_{sys.platform}.txt")
    if not f.exists():
        return []
    return [ln.strip() for ln in f.read_text().splitlines()
            if ln.strip() and not ln.strip().startswith("#")]


def pytest_sessionfinish(session, exitstatus):
    out = os.environ.get("PHIWARD_WRITE_SKIPS")
    if out:
        Path(out).write_text("".join(n + "\n" for n in sorted(set(_SKIPPED))))
    if os.environ.get("PHIWARD_CHECK_SKIPS") != "1":
        return
    from fnmatch import fnmatchcase
    want = _expected_skips()
    exact = set(want)
    # a line is a test id as written (ids hold `[...]`, which fnmatch would read as a class);
    # only a line with `*` is a pattern
    wild = [w.replace("[", "[[]") for w in want if "*" in w]
    new = sorted({n for n in _SKIPPED
                  if n not in exact and not any(fnmatchcase(n, w) for w in wild)})
    if new:
        print(f"\n{len(new)} test(s) skipped that tests/expected_skips_{sys.platform}.txt does "
              "not expect (a skip hides a test):", file=sys.stderr)
        for n in new:
            print(f"  {n}", file=sys.stderr)
        session.exitstatus = 1
    # a listed test that ran: only for exact lines, in a run of the whole suite
    whole_run = not session.config.option.keyword and not session.config.option.markexpr and \
        [os.path.basename(a.rstrip("/")) for a in session.config.args] in ([], ["tests"])
    stale = sorted({w for w in want if "*" not in w} - set(_SKIPPED))
    if stale and whole_run:
        print(f"\nNOTE: {len(stale)} test(s) in tests/expected_skips_{sys.platform}.txt ran "
              "this time; remove them from the list if they now always run.", file=sys.stderr)


@pytest.fixture(autouse=True)
def _no_real_claude(monkeypatch):
    """Tests never run the real `claude` (not even `claude --version`): the version is unknown
    unless a test sets one."""
    from phiward import claude_settings
    monkeypatch.setattr(claude_settings, "claude_version", lambda **k: None)
    # nor judge the bubblewrap of the machine the tests run on: a test that means one sets it
    from phiward import machine
    monkeypatch.setattr(machine, "system_bwrap", lambda: None, raising=False)
    # nor change the folder of the operator's own `claude` (install's fix of its PATH folder)
    from phiward import install
    monkeypatch.setattr(install, "_claude_folder", lambda: "", raising=False)
    # nor a real login service: `service.load` runs nothing, also in child processes
    monkeypatch.setenv("PHIWARD_SERVICE_RUNNER", "none")
    # and a user service manager is there unless a test says not (`service.user_bus` is
    # tested on its own)
    from phiward import service
    monkeypatch.setattr(service, "_has_user_bus", lambda: True, raising=False)


@pytest.fixture()
def tree(tmp_path, monkeypatch):
    """A fake tree:

    T/phi/                      protected root (FAKE-PT-0001.bam, sub/FAKE-PT-0002.bam)
    T/runs/run1/panel/          protected by the pattern T/runs/*/panel (x.maf)
    T/runs/run1/public/         not protected (ok.txt)
    T/runs/run2/panel/, public/ the same shape
    T/repo/                     the agent's working folder (README.md, src/app.py)
    T/links/to_arm -> T/runs/run1/panel
    T/repo/runlink -> T/runs/run1/public   (runlink/../panel is protected)
    T/repo/leak.txt -> T/phi/FAKE-PT-0001.bam
    T/pub/                      an open folder (a place protected data must not reach)
    T/home/                     $HOME for the test

    Every protected file holds SECRET-CONTENT-<n>, so a test can look for it in any output.
    """
    t = tmp_path.resolve()
    (t / "phi" / "sub").mkdir(parents=True)
    (t / "phi" / "FAKE-PT-0001.bam").write_text("SECRET-CONTENT-0001\n")
    (t / "phi" / "sub" / "FAKE-PT-0002.bam").write_text("SECRET-CONTENT-0002\n")
    for run in ("run1", "run2"):
        (t / "runs" / run / "panel").mkdir(parents=True)
        (t / "runs" / run / "public").mkdir(parents=True)
        (t / "runs" / run / "panel" / "FAKE-PT-0003.maf").write_text("SECRET-CONTENT-0003\n")
        (t / "runs" / run / "panel" / "x.maf").write_text("SECRET-CONTENT-0004\n")
        (t / "runs" / run / "public" / "ok.txt").write_text("ok\n")
    (t / "repo" / "src").mkdir(parents=True)
    (t / "repo" / "README.md").write_text("readme\n")
    (t / "repo" / "src" / "app.py").write_text("print('hi')\n")
    (t / "links").mkdir()
    os.symlink(t / "runs" / "run1" / "panel", t / "links" / "to_arm")
    # links inside the open repo: one to an open folder next to a protected arm, one to a file
    os.symlink(t / "runs" / "run1" / "public", t / "repo" / "runlink")
    os.symlink(t / "phi" / "FAKE-PT-0001.bam", t / "repo" / "leak.txt")
    (t / "pub").mkdir()
    home = t / "home"
    home.mkdir()
    cfg = home / "phiward.toml"
    # `[shell] best_effort`: most tests check the hook's text check, which it keeps (by default
    # every unconfined shell call is refused: test_v2_round16.py). It comes first, so a test
    # that appends a key adds it to [protected_paths]
    cfg.write_text(
        "[shell]\nbest_effort = true\n"
        "[protected_paths]\n"
        f'roots = ["{t}/phi"]\n'
        f'patterns = ["{t}/runs/*/panel"]\n'
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PHIWARD_CONFIG", str(cfg))
    monkeypatch.setenv("PHIWARD_DEV", "1")  # tests run from the source checkout
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    # what `launch --tool claude` runs in tests that need Python (helpers.tool_py): a made-up
    # native build, whose filter launch proves below Landlock ABI 9
    helpers.fake_native_claude(t / "claude-py" / "claude", python=True)
    yield t
    if sys.platform.startswith("linux"):
        # on Linux `launch` binds every entry next to a protected root into the session's view
        # (bwrap takes at most 9000 arguments): the trees of earlier tests must not pile up
        # beside this one in pytest's temp folder
        # any depth (a test's session may leave a deep quarantine; shutil.rmtree recursed before
        # Python 3.12): phiward's own remover
        # after the test's own replacements are undone (a test may replace os.lstat)
        monkeypatch.undo()
        from phiward import safeio
        safeio.remove_tree(str(t))


@pytest.fixture(autouse=True)
def _no_broker_identities():
    """The accounts a broker recorded at its start (remote.take_identities) belong to that
    test's broker: the next test starts with none."""
    from phiward import remote
    remote.take_identities(None)
    yield
    remote.take_identities(None)


@pytest.fixture(autouse=True)
def _config_dir_as_before():
    """A hook run in this process may set CLAUDE_CONFIG_DIR (pathid.config_dir_for_hook)."""
    before = os.environ.get("CLAUDE_CONFIG_DIR")
    yield
    os.environ.pop("CLAUDE_CONFIG_DIR", None)
    if before is not None:
        os.environ["CLAUDE_CONFIG_DIR"] = before


@pytest.fixture(autouse=True)
def _broker_registry_open(monkeypatch):
    """`run.end_all` closes the broker's process registry for the rest of the process (the
    broker exits next): each test starts with it open and empty."""
    from phiward import run
    monkeypatch.setattr(run, "_CLOSED", False, raising=False)
    monkeypatch.setattr(run, "_RUNNING", {}, raising=False)
    monkeypatch.setattr(run, "_STARTING", 0, raising=False)


@pytest.fixture(autouse=True)
def _broker_scratch(request, monkeypatch):
    """A test that runs a command in this process outside a broker gets a scratch folder as a
    broker's (a broker started in this process uses its own): made in the cache of that moment (the test's made-up HOME) at the first
    request, held by its lock until the test ends. A test marked `no_broker_scratch` gets none,
    as a process that is no broker. A broker started in this process owns nothing after its
    test (its scratch folder and its status file)."""
    from phiward import broker, config, run
    monkeypatch.setattr(run, "_SCRATCH", None, raising=False)
    monkeypatch.setattr(broker, "_WROTE", False, raising=False)
    if request.node.get_closest_marker("no_broker_scratch"):
        yield
        return
    held = []

    def scratch_root():
        if run._SCRATCH is not None:  # a broker started in this process: its own
            return run._SCRATCH[0]
        if not held:
            os.makedirs(config.cache_dir(), mode=0o700, exist_ok=True)
            held.append(run._claim(config.cache_dir()))
        return held[0][0]
    monkeypatch.setattr(run, "scratch_root", scratch_root)
    yield
    for _folder, fd in held:
        os.close(fd)


@pytest.fixture(autouse=True)
def _no_download(monkeypatch):
    """setup's download of micromamba never reaches the network in a test: the opener refuses
    (a test of the download passes an opener of its own)."""
    from phiward import claude_env

    def refuse(url, timeout=None):
        raise OSError("FAKE: no network in tests")
    monkeypatch.setattr(claude_env, "_urlopen", refuse)


@pytest.fixture(autouse=True)
def _children_never_see_the_real_home(request, monkeypatch):
    """A child process a test starts with the operator's real home folder as $HOME fails the
    test (the run's own HOME is made up: `pytest_configure`); and its PYTHONPATH starts with
    CHILD_SITE, so in a Python child the password database's home folder is that $HOME too. A
    test marked `real_home` uses the real home folder on purpose (the macOS session canary
    lives there). Not covered, so they keep the password database's real home folder: a child
    with no $HOME (the hooks' cleaned environments); a Python child that skips PYTHONPATH
    (`-I`, `-E`, an environment cleaned of it) or sitecustomize (`-S`), as phiward starts some
    of its own; a child whose own PYTHONPATH drops CHILD_SITE; a child started without
    subprocess.Popen (pty.fork, os.exec*, os.system, os.posix_spawn), before this fixture (at
    import, in a module or session fixture), or from another thread (the failure is then only
    a warning). These reach the real home folder only on an operator's own machine: in CI and
    linux-check it holds nothing. A made-up /etc/passwd under bwrap cannot close them: inside
    it root's files show as owned by uid 65534, which phiward's owner checks refuse."""
    if request.node.get_closest_marker("real_home"):
        return
    real_init = subprocess.Popen.__init__

    def init(self, args, *a, **kw):
        env = kw.get("env")
        env = dict(os.environ if env is None else env)
        home = env.get("HOME")
        if home and os.path.realpath(home) == REAL_HOME:
            pytest.fail(f"a child process would see the real home folder (HOME={home!r}): "
                        f"{args!r}. Give it the test's made-up HOME (the `tree` fixture).",
                        pytrace=False)
        env["PYTHONPATH"] = os.pathsep.join([CHILD_SITE] + [
            e for e in (env.get("PYTHONPATH") or "").split(os.pathsep) if e])
        kw["env"] = env
        real_init(self, args, *a, **kw)
    monkeypatch.setattr(subprocess.Popen, "__init__", init)


@pytest.fixture(autouse=True)
def _account_home_is_home(monkeypatch):
    """The account's home folder is the test's made-up HOME in the test process, so a deny list
    (config.sandbox_denied) never depends on the operator's own home folder; a child process
    sees the same (`_children_never_see_the_real_home`)."""
    from phiward import claude_env, pathid
    monkeypatch.setattr(pathid, "account_home",
                        lambda: os.path.realpath(os.environ.get("HOME") or "/"))
    monkeypatch.setattr(claude_env, "account_home",
                        lambda: os.path.realpath(os.environ.get("HOME") or "/"))


@pytest.fixture(scope="session")
def _lock_root(tmp_path_factory):
    return str(tmp_path_factory.mktemp("lockroot"))


@pytest.fixture(autouse=True)
def _pin_locks_in_the_run(monkeypatch, _lock_root):
    """A pin in the test process takes its lock under the run's own folder, not /tmp."""
    from phiward import pin
    monkeypatch.setattr(pin, "LOCK_ROOT", _lock_root)


@pytest.fixture(autouse=True)
def _temp_is_the_machine(monkeypatch):
    """The made-up trees lie under the temp folder, which Claude Code lets the agent write
    (claude_settings.agent_writable): in tests it stands for the rest of the machine. A test of
    that rule sets `claude_settings._temp_roots` itself."""
    from phiward import claude_settings
    monkeypatch.setattr(claude_settings, "_temp_roots", list)


@pytest.fixture
def home(tree, monkeypatch):
    """The tree's home folder (mode 0755) as the home folder the self-check sees
    (`selfcheck._home`). A file with its own `home` fixture uses that one."""
    from phiward import selfcheck
    h = tree / "home"
    os.chmod(h, 0o755)
    monkeypatch.setattr(selfcheck, "_home", lambda: str(h))
    return h


@pytest.fixture()
def launchers(tree, monkeypatch):
    """Stand-in `phiward launch` processes for wrapped MCP servers, as Claude Code runs them:
    `start(argv_hash, plugin=ROOT)` starts a live child of this test process (a `sleep`) and
    writes its launcher record (of a plugin's server when ROOT, its CLAUDE_PLUGIN_ROOT, is given); `start_config()` does so for every wrapped entry of the config files. The
    hook's Claude Code is this process (its ancestors are made to start here). Each child is
    ended at the end of the test (only the processes this fixture started)."""
    import subprocess
    from phiward import mcp_config, procinfo
    real = procinfo.ancestors
    monkeypatch.setattr(procinfo, "ancestors",
                        lambda pid=None, depth=4: ([os.getpid()] + real(os.getpid(), depth - 1))
                        if pid is None else real(pid, depth))
    procs = []

    class Launchers:
        def start(self, h, ppid=None, mode=0o600, plugin="", view=None):
            p = subprocess.Popen(["sleep", "300"])
            procs.append(p)
            got = procinfo.info(p.pid)
            assert got is not None
            folder = mcp_config.launched_dir()
            os.makedirs(folder, mode=0o700, exist_ok=True)
            os.chmod(folder, 0o700)
            path = os.path.join(folder, f"{p.pid}.json")
            with open(path, "w") as fh:
                json.dump({"pid": p.pid, "ppid": got[0] if ppid is None else ppid,
                           "start": got[1], "argv": h,
                           "plugin": mcp_config.plugin_hash(plugin),
                           # the profile the hook would build here, unless a test gives another
                           "view": mcp_config.view_hash(dict(os.environ), os.environ.get(
                               "CLAUDE_PROJECT_DIR") or str(tree / "repo"))
                           if view is None else view}, fh)
            os.chmod(path, mode)
            return p

        def start_config(self):
            project = os.environ.get("CLAUDE_PROJECT_DIR") or str(tree / "repo")
            for h in _launch_hashes(project, str(tree / "home")):
                self.start(h)

    yield Launchers()
    for p in procs:
        p.kill()
        p.wait()


@pytest.fixture()
def broker(tree, monkeypatch):
    """A running `phiward broker` with a short private spool (no terminal: grants are
    refused). Yields a function that restarts it with extra arguments and a stdin."""
    import subprocess
    import tempfile
    import time
    import warnings

    spool = tempfile.mkdtemp(prefix="ags-", dir="/tmp")
    os.rmdir(spool)  # the broker makes it, mode 0700
    monkeypatch.setenv("PHIWARD_SPOOL", spool)
    monkeypatch.setenv("PHIWARD_BROKER_WAIT", "3")
    # never a real dialog on the operator's screen; a test that wants one names its own program
    monkeypatch.setenv("PHIWARD_DIALOG", "/nonexistent/phiward-test-dialog")
    procs = []

    def stop(p):
        """Terminate, wait, then kill. The broker acts on SIGTERM within a tenth of a second
        (measured), so a broker still running after 60 s is news: its output is kept."""
        p.terminate()
        try:
            p.wait(timeout=60)
            return
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        out = b""
        if p.stdout:
            os.set_blocking(p.stdout.fileno(), False)  # a job it left may hold the pipe open
            try:
                out = p.stdout.read() or b""
            except OSError:
                pass
        warnings.warn("the broker did not stop within 60 s of SIGTERM and was killed; its "
                      "output:\n" + out.decode(errors="replace"), stacklevel=2)

    def start(args=(), stdin=subprocess.DEVNULL):
        for p in procs:
            stop(p)
        procs.clear()
        # a broker that was killed leaves its heartbeat: without this, the wait below took it
        # for the new broker's and returned before the new one had started (its sweep, F4)
        alive = os.path.join(spool, "broker.alive")
        try:
            os.unlink(alive)
        except FileNotFoundError:
            pass
        env = dict(os.environ, PYTHONPATH=str(SRC))
        p = subprocess.Popen([sys.executable, "-m", "phiward", "broker"] + list(args),
                             cwd=str(tree / "home"), stdin=stdin, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, env=env)
        procs.append(p)
        end = time.monotonic() + 60  # a slow runner; the broker beats in ~0.2 s here
        while not os.path.exists(alive) and p.poll() is None and time.monotonic() < end:
            time.sleep(0.05)
        if not os.path.exists(alive):
            if p.poll() is None:
                p.kill()
                p.wait()
            out = b""
            if p.stdout:
                os.set_blocking(p.stdout.fileno(), False)  # a child may hold the pipe open
                try:
                    out = p.stdout.read() or b""
                except OSError:
                    pass
            raise AssertionError("the broker gave no heartbeat; its output:\n"
                                 + out.decode(errors="replace"))
        return p

    start.spool = spool  # type: ignore[attr-defined]
    start()
    yield start
    for p in procs:
        stop(p)
    shutil.rmtree(spool, ignore_errors=True)


def default_place_env(tree):
    """An environment that uses the default config place (no PHIWARD_CONFIG, no PHIWARD_SPOOL),
    as a real user's does: commands that an agent may run refuse those overrides without a
    terminal. The tree's config is copied to ~/.config/phiward/config.toml."""
    home = tree / "home"
    dest = home / ".config" / "phiward"
    dest.mkdir(parents=True, exist_ok=True)
    src = os.environ.get("PHIWARD_CONFIG")
    if src and os.path.isfile(src):
        shutil.copy(src, dest / "config.toml")
    env = {k: v for k, v in os.environ.items()
           if k not in ("PHIWARD_CONFIG", "PHIWARD_SPOOL", "XDG_CONFIG_HOME", "XDG_CACHE_HOME")}
    env["HOME"] = str(home)
    return env


def _launch_hashes(project, home):
    """The launch hash of each wrapped entry of the config scopes, filled in: what Claude Code
    starts a launcher with for each."""
    from phiward import mcp_config
    env = mcp_config._fill_env(project)
    return [h for h in (mcp_config._hash_of(e.spec, env)
                        for e in mcp_config.entries(project, home) if e.state == "wrapped") if h]


@pytest.fixture(autouse=True)
def _no_real_ipc_socket(monkeypatch):
    """No IPC socket exists, for what phiward reads of this machine (`hidden.present_sockets`):
    no test reads whether this machine has a Docker or KCM socket (a Linux container may). The
    lists keep their real paths, as a phiward run in a subprocess has them. A test that needs a
    socket makes its own (test_v2_remove_old_bwrap)."""
    from phiward import hidden
    monkeypatch.setattr(hidden, "present_sockets", list)


@pytest.fixture(autouse=True)
def short_probe(monkeypatch):
    """The machine probe's own folder in a fresh, short, made-up /tmp folder, never the real
    $XDG_RUNTIME_DIR or /dev/shm; short, as a socket path of 100 bytes or more binds only
    through Linux's /proc/self/fd (the tests of `_probe_parent` call the real one)."""
    import tempfile
    from phiward import machine
    d = tempfile.mkdtemp(prefix="pw-", dir="/tmp")
    monkeypatch.setattr(machine, "_probe_parent", lambda home: d)
    yield d
    try:  # empty: the probe removes its own folder (and a test may stub shutil.rmtree)
        os.rmdir(d)
    except OSError:
        pass
