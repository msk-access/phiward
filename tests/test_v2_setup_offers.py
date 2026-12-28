"""setup makes ~/claude-env (PR 6a).

On a Linux node whose bubblewrap cannot hide a socket (or that has no bwrap), setup
offers, after a yes, to make `~/claude-env` with a newer bubblewrap and socat from conda-forge.
It runs a micromamba pinned by sha256, from a copy in a fresh folder under `~/.phiward`, with a
fresh package cache, an explicit file of pinned packages, and checks each archive's pinned
sha256. Then it copies bwrap and socat into `sandbox-bin/`, removes group write, judges and
probes the result, writes a record of what it made, and moves it into place with one rename. It
never writes over or deletes anything with content that it did not make.

Made-up trees, a stub micromamba (it writes a made-up tree and never reaches the network), and
stub probes only. The Linux tests patch `sys.platform`, so they run on a Mac too.
"""

import ast
import errno
import hashlib
import io
import os
import shutil
import stat
import sys
import time
from pathlib import Path

import pytest

from phiward import adapters, claude_env, claude_settings, hidden, machine, setup_cmd
from phiward.core import DENY, FILE_WRITE, Action

SRC = Path(__file__).resolve().parents[1] / "src" / "phiward"
REAL_SYSTEM = claude_settings.SYSTEM_PREFIXES
ARCHIVE_SHA = hashlib.sha256(b"FAKE-archive\n").hexdigest()
URLS = ("https://conda.anaconda.org/conda-forge/linux-64/bubblewrap-9.9-FAKE_0.conda",
        "https://conda.anaconda.org/conda-forge/noarch/FAKE-dep-1.0-x_0.conda")

# the stub micromamba: it records its argv, environment and explicit file (plain sh: its PATH is
# /usr/bin:/bin, where a container may have no python3), then makes what a create makes: the
# archives in the package cache, and an env whose files a umask 002 left group-writable
STUB = r"""#!/bin/sh
d="$(dirname "$0")/../../FAKE-calls"; mkdir -p "$d"
c="$d/$(ls "$d" | wc -l | tr -d ' ')"; mkdir "$c"
for a in "$@"; do printf '%s\n' "$a"; done > "$c/argv"; env > "$c/env"
prev=""; for a in "$@"; do [ "$prev" = --file ] && cp "$a" "$c/explicit"; prev="$a"; done
[ -e "$(dirname "$0")/../../FAKE-fail" ] && { echo "error    libmamba could not reach the channel" >&2; exit 1; }
p=""; dl=""; while [ $# -gt 0 ]; do [ "$1" = --prefix ] && p="$2"; [ "$1" = --download-only ] && dl=1; shift; done
if [ -n "$dl" ]; then
  for u in @URLS@; do f="$CONDA_PKGS_DIRS/https/${u#https://}"; mkdir -p "$(dirname "$f")"; printf 'FAKE-archive\n' > "$f"; done
  exit 0
fi
mkdir -p "$p/bin" "$p/lib"
printf '#!/bin/sh\nexit 0\n' > "$p/bin/bwrap"; printf '#!/bin/sh\nexit 0\n' > "$p/bin/socat"
printf 'x' > "$p/lib/libcap.so.2.78"; ln -s libcap.so.2.78 "$p/lib/libcap.so.2"
printf 'x' > "$p/bin/openssl"
chmod 775 "$p" "$p/bin" "$p/lib" "$p/bin/bwrap" "$p/bin/socat" "$p/bin/openssl"
exit 0
""".replace("@URLS@", " ".join(URLS))


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@pytest.fixture
def lin(tree, home, monkeypatch):
    """Linux x86_64, made-up system and temp folders, the account's home = the tree's home, a
    pinned stub micromamba in `~/.phiward/tools`, made-up pins, and a probe that says yes."""
    monkeypatch.setattr(sys, "platform", "linux")
    (tree / "tmp").mkdir(exist_ok=True)
    monkeypatch.setattr(claude_settings, "_temp_roots", lambda: [str(tree / "tmp")])
    monkeypatch.setattr(claude_settings, "SYSTEM_PREFIXES",
                        tuple(str(tree) + s for s in REAL_SYSTEM), raising=False)
    monkeypatch.setattr(claude_settings, "_launch_env", dict)
    monkeypatch.setattr(claude_env, "account_home", lambda: str(home))
    monkeypatch.setattr(claude_env, "_env_home", lambda: str(home))
    monkeypatch.setattr(hidden, "_platform", lambda: ("linux", "x86_64"))
    tools = home / ".phiward" / "tools"
    tools.mkdir(parents=True)
    mm = tools / "micromamba"
    mm.write_text(STUB)
    mm.chmod(0o755)
    monkeypatch.setattr(claude_env, "MICROMAMBA_SHA256", _sha(mm))
    monkeypatch.setattr(claude_env, "PACKAGES", tuple((u, "0" * 32, ARCHIVE_SHA) for u in URLS))
    monkeypatch.setattr(claude_env, "_probe", lambda bwrap, sock: ("yes", "", ""))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tree / "repo"))
    # socat is there (PR 6d): its row and offer are tested in test_v2_setup_socat
    monkeypatch.setattr(machine, "socat", lambda p, h, a: machine.Row(machine.SOCAT, "yes", "",
                                                                      ""))
    return home


def _calls(home):
    d = home / ".phiward" / "FAKE-calls"
    out = []
    for c in sorted(d.iterdir(), key=lambda x: int(x.name)) if d.exists() else []:
        env = dict(x.split("=", 1) for x in (c / "env").read_text().splitlines() if "=" in x)
        ex = c / "explicit"
        out.append({"argv": (c / "argv").read_text().splitlines(), "env": env,
                    "explicit": ex.read_text() if ex.exists() else ""})
    return out


def _no_group_write(root):
    for d, _dirs, files in os.walk(root):
        for n in [d] + [os.path.join(d, f) for f in files]:
            st = os.lstat(n)
            if not stat.S_ISLNK(st.st_mode):
                assert not st.st_mode & 0o022, n


# --- the fix -----------------------------------------------------------------------------------

def test_the_fix_makes_the_env_and_its_record(lin):
    r = claude_env.make(str(lin))
    assert r.ok, r.text
    env = lin / "claude-env"
    assert sorted(os.listdir(env / "sandbox-bin")) == ["bwrap", "socat"]
    _no_group_write(env)
    assert claude_env.state(str(lin)) == "ours"
    assert not os.listdir(lin / ".phiward" / "claude-env-new")  # the work folder is gone


def test_micromamba_runs_from_a_copy_with_a_fresh_cache_and_pinned_packages(lin, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://FAKE-proxy:3128")
    monkeypatch.setenv("SSL_CERT_FILE", str(lin / "FAKE-ca.pem"))
    monkeypatch.setenv("CONDA_PKGS_DIRS", str(lin / ".mamba" / "pkgs"))
    monkeypatch.setenv("MAMBA_ROOT_PREFIX", str(lin / "micromamba"))
    assert claude_env.make(str(lin)).ok
    first, second = _calls(lin)  # download only; then, after the sha256 check, offline
    assert "--download-only" in first["argv"] and "--offline" in second["argv"], (first, second)
    argv, env, text = first["argv"], first["env"], first["explicit"]
    for a in (first["argv"], second["argv"]):
        assert a[:1] == ["create"] and "--no-rc" in a and "--skip-run-link-scripts" in a, a
    assert "--always-copy" in argv, argv
    assert "--no-env" not in argv, argv  # it would drop CONDA_PKGS_DIRS (X3)
    explicit = Path(argv[argv.index("--file") + 1])
    work = explicit.parent
    assert work.parent == lin / ".phiward" / "claude-env-new", explicit
    assert text.startswith("@EXPLICIT\n"), text
    lines = [x for x in text.splitlines() if x.startswith("https://")]
    assert lines == [f"{u}#{'0' * 32}" for u in URLS], lines
    assert env["MAMBA_ROOT_PREFIX"].startswith(str(work)), env
    assert env["CONDA_PKGS_DIRS"].startswith(str(work)), env
    assert env["PATH"] == "/usr/bin:/bin" and env["HTTPS_PROXY"] == "http://FAKE-proxy:3128"
    assert env["HOME"].startswith(str(work)), env  # micromamba writes nothing in the real home
    assert env["SSL_CERT_FILE"] == str(lin / "FAKE-ca.pem")  # safe: phiward checks the sha256s
    assert not {k for k in env if k.startswith(("CONDA_", "MAMBA_"))} - {
        "CONDA_PKGS_DIRS", "MAMBA_ROOT_PREFIX"}, env


@pytest.mark.parametrize("how", ["changed", "missing"])
def test_a_micromamba_that_is_not_the_pinned_one_is_never_run(lin, how):
    mm = lin / ".phiward" / "tools" / "micromamba"
    if how == "changed":
        mm.write_text(STUB + "# FAKE-change\n")
    else:
        mm.unlink()
    r = claude_env.make(str(lin))
    assert not r.ok and not _calls(lin)
    assert "(umask 077 && mkdir -p ~/.phiward/tools)" in r.text, r.text  # parents too: 700
    assert claude_env.MICROMAMBA_VERSION in r.text, r.text
    assert not (lin / "claude-env").exists()


def test_an_archive_that_is_not_the_pinned_one_makes_nothing(lin, monkeypatch):
    monkeypatch.setattr(claude_env, "PACKAGES", tuple((u, "0" * 32, "f" * 64) for u in URLS))
    r = claude_env.make(str(lin))
    assert not r.ok and not (lin / "claude-env").exists()
    assert "FAKE-dep" in r.text or "bubblewrap-9.9" in r.text, r.text  # the archive is named
    assert [c for c in _calls(lin) if "--download-only" not in c["argv"]] == []  # never made


def test_a_failed_create_names_run_remote(lin):
    (lin / ".phiward" / "FAKE-fail").write_text("")
    r = claude_env.make(str(lin))
    assert not r.ok and "run --remote" in r.text and "could not reach" in r.text, r.text
    assert not (lin / "claude-env").exists()


def test_a_probe_that_does_not_say_yes_makes_nothing(lin, monkeypatch):
    monkeypatch.setattr(claude_env, "_probe", lambda b, s: ("no", "FAKE-reason", "x"))
    r = claude_env.make(str(lin))
    assert not r.ok and "FAKE-reason" in r.text and not (lin / "claude-env").exists()


def test_a_change_after_the_move_is_never_ours(lin, monkeypatch):
    real = claude_env.manifest
    n = []

    def manifest(root):
        n.append(root)
        return real(root) if len(n) == 1 else "FAKE-other"
    monkeypatch.setattr(claude_env, "manifest", manifest)
    r = claude_env.make(str(lin))
    assert not r.ok and "mv ~/claude-env ~/claude-env.old" in r.text, r.text
    assert claude_env.state(str(lin)) == "changed"  # setup's record vouches for its build only


def test_an_interrupt_during_the_create_leaves_no_env(lin, monkeypatch):
    def stop(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(claude_env.subprocess, "run", stop)
    with pytest.raises(KeyboardInterrupt):
        claude_env.make(str(lin))
    assert not (lin / "claude-env").exists()
    assert not os.listdir(lin / ".phiward" / "claude-env-new")  # the work folder is gone
    assert claude_env.state(str(lin)) == "none"


def test_an_env_with_no_record_is_never_written_over(lin):
    env = lin / "claude-env" / "bin"
    env.mkdir(parents=True)
    (env / "bwrap").write_text("FAKE-mine")
    before = (env / "bwrap").stat()
    assert claude_env.state(str(lin)) == "foreign"
    r = claude_env.make(str(lin))
    assert not r.ok and "mv ~/claude-env ~/claude-env.old" in r.text, r.text
    assert not _calls(lin)
    after = (env / "bwrap").stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


def test_an_env_whose_record_does_not_match_is_changed(lin):
    assert claude_env.make(str(lin)).ok
    lib = lin / "claude-env" / "lib" / "libcap.so.2.78"
    lib.chmod(0o644)
    lib.write_text("FAKE-swap")
    lib.chmod(0o444)
    assert claude_env.state(str(lin)) == "changed"


def test_the_record_is_found_from_the_account_not_the_environment(lin, monkeypatch, tree):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tree / "FAKE-xdg"))
    monkeypatch.setenv("PHIWARD_CONFIG", str(tree / "FAKE-xdg" / "c.toml"))
    monkeypatch.setenv("HOME", str(tree / "FAKE-other-home"))
    rec = claude_env.record_for(str(lin), "FAKE-manifest\n")
    sha = hashlib.sha256(b"FAKE-manifest\n").hexdigest()
    assert rec == str(lin / ".config" / "phiward" / f"claude-env.{sha}.sha256")


@pytest.mark.parametrize("why", ["arch", "home", "fs", "records-unlistable",
                                 "records-no-access"])
def test_each_refusal_before_the_create_names_its_step(lin, monkeypatch, why):
    if why == "arch":
        monkeypatch.setattr(hidden, "_platform", lambda: ("linux", "aarch64"))
        word = "run --remote"
    elif why == "home":
        monkeypatch.setattr(claude_env, "_home_problem", lambda h: "FAKE-group-writable home")
        word = "FAKE-group-writable home"
    elif why == "fs":
        monkeypatch.setattr(claude_env, "_same_fs", lambda a, b: False)
        word = "run --remote"
    else:  # setup cannot list, read or write its records: never "has no record, mv". The
        # error is injected: a runner as root would pass any mode
        d = str(lin / ".config" / "phiward")
        os.makedirs(d, exist_ok=True)
        (lin / "claude-env").mkdir()
        (lin / "claude-env" / "FAKE-x").write_text("x")
        if why == "records-unlistable":
            real_listdir = os.listdir

            def listdir(path="."):
                if str(path) == d:
                    raise PermissionError(13, "FAKE-denied")
                return real_listdir(path)
            monkeypatch.setattr(claude_env.os, "listdir", listdir)
        else:  # it lists, but cannot open or remove a record (mode 0400 or 0500)
            real_access = os.access
            monkeypatch.setattr(claude_env.os, "access",
                                lambda path, mode, **k: False if str(path) == d
                                else real_access(path, mode, **k))
        word = "chmod 700 ~/.config/phiward"
    r = claude_env.make(str(lin))
    assert not r.ok and word in r.text and not _calls(lin), r.text


def test_only_socat_is_added_when_the_system_bwrap_is_good(lin):
    assert claude_env.make(str(lin), only_socat=True).ok
    assert os.listdir(lin / "claude-env" / "sandbox-bin") == ["socat"]


def test_a_file_with_a_second_name_is_refused_by_the_manifest(lin, tmp_path):
    root = tmp_path / "FAKE-env"
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "bwrap").write_text("x")
    os.link(root / "bin" / "bwrap", tmp_path / "FAKE-second")
    with pytest.raises(ValueError):
        claude_env.manifest(str(root))


@pytest.mark.parametrize("target", ["../../FAKE-out", "/FAKE-abs"])
def test_a_link_out_of_the_env_is_refused_by_the_manifest(lin, tmp_path, target):
    root = tmp_path / "FAKE-env"
    (root / "lib").mkdir(parents=True)
    os.symlink(target, root / "lib" / "x")
    with pytest.raises(ValueError):
        claude_env.manifest(str(root))


# --- the PATH line -------------------------------------------------------------------------------

def test_the_path_line_goes_into_bashrc_once(lin):
    (lin / ".bashrc").write_text("# FAKE\n")
    (lin / ".bash_profile").write_text("# FAKE\n")
    for _ in range(2):
        claude_env.add_path_line(str(lin), "/bin/bash")
    text = (lin / ".bashrc").read_text()
    assert text.count(claude_env.MARK) == 1 and "sandbox-bin" in text, text
    assert (lin / ".bash_profile").read_text() == "# FAKE\n"


def test_no_start_file_is_created(lin):
    done, text = claude_env.add_path_line(str(lin), "/bin/bash")
    assert not done and "sandbox-bin" in text and not (lin / ".bashrc").exists()


@pytest.mark.parametrize("how", ["link", "second-name"])
def test_a_start_file_that_is_a_link_or_has_a_second_name_is_not_written(lin, tmp_path, how):
    other = tmp_path / "FAKE-dotfiles-bashrc"
    other.write_text("# FAKE\n")
    if how == "link":
        os.symlink(other, lin / ".bashrc")
    else:
        os.link(other, lin / ".bashrc")
    done, text = claude_env.add_path_line(str(lin), "/bin/bash")
    assert not done and "sandbox-bin" in text and other.read_text() == "# FAKE\n"


def test_tcsh_gets_setenv_and_falls_back_to_cshrc(lin):
    (lin / ".cshrc").write_text("# FAKE\n")
    assert claude_env.add_path_line(str(lin), "/bin/tcsh")[0]
    assert "setenv PATH" in (lin / ".cshrc").read_text()


# --- the guards (tighter) ------------------------------------------------------------------------

@pytest.mark.parametrize("rel", [".phiward/tools/micromamba", ".phiward/claude-env-new/x/env",
                                 ".tcshrc", ".cshrc", ".login"])
def test_a_file_tool_may_not_write_phiwards_folder_or_a_tcsh_start_file(lin, tree, rel):
    d = adapters.decide(Action(FILE_WRITE, str(tree / "repo"), paths=(str(lin / rel),),
                               tool="Write"))
    assert d.verdict == DENY, d


def _tool(folder, name):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text("#!/bin/sh\n")
    (folder / name).chmod(0o755)


def test_the_lib_beside_sandbox_bin_is_judged(lin, tree):
    # sandbox-bin's bwrap loads from $ORIGIN/../lib: group write there is refused (PR 7), with
    # the chmod of the env in setup's step, as one that another account may write is
    env = lin / "claude-env"
    _tool(env / "sandbox-bin", "bwrap")
    (env / "lib").mkdir()
    (env / "lib").chmod(0o775)
    r = claude_settings.sandbox_program_problem("bwrap", str(env / "sandbox-bin"),
                                                str(tree / "repo"), str(lin))
    assert r is not None and str(env / "lib") in r.text, r
    assert f"`chmod -R go-w {env}`" in r.step, r
    (env / "lib").chmod(0o777)
    r = claude_settings.sandbox_program_problem("bwrap", str(env / "sandbox-bin"),
                                                str(tree / "repo"), str(lin))
    assert r is not None and str(env / "lib") in r.text, r


def test_a_group_writable_parent_of_a_folder_with_another_name_stays_refused(lin, tree):
    grp = lin / "FAKE-grp-tools"
    _tool(grp / "tools", "bwrap")
    grp.chmod(0o775)
    r = claude_settings.sandbox_program_problem("bwrap", str(grp / "tools"),
                                                str(tree / "repo"), str(lin))
    assert r is not None, r


# --- where it is offered -------------------------------------------------------------------------

def _imports(f):
    out = set()
    for node in ast.walk(ast.parse(f.read_text())):
        if isinstance(node, ast.ImportFrom):
            out.update(a.name for a in node.names)
            out.add(node.module or "")
        elif isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
    return {n.rsplit(".", 1)[-1] for n in out}


def test_only_setup_imports_the_fix():
    mods = {f.stem: _imports(f) for f in SRC.rglob("*.py") if "__pycache__" not in f.parts}
    # the offline bundle (bundle.py) makes the same env; only setup imports it. doctor reads
    # only: whether a new shell gets ~/claude-env/sandbox-bin (its "open a new shell" NOTE;
    # test_v2_doctor_first checks that doctor changes no file there)
    assert {m for m, i in mods.items() if "claude_env" in i} == {"setup_cmd", "bundle", "doctor"}
    assert {m for m, i in mods.items() if "bundle" in i} == {"setup_cmd"}
    used = {n.attr for n in ast.walk(ast.parse((SRC / "doctor.py").read_text()))
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
            and n.value.id == "claude_env"}
    # login_note became new_shell (it calls login_note): one step for doctor and setup's end
    assert used == {"account_home", "new_shell", "path_line_file", "sandbox_bin"}, used


def test_machines_steps_name_setup_first():
    for step in (machine.NO_STEP, machine.NEEDS_STEP):  # for the operator, never the agent
        assert step.startswith("the operator runs `phiward setup`"), step


def _dialogue(home, answers):
    out = io.StringIO()
    ask = setup_cmd.Ask(io.StringIO("\n".join(answers) + "\n"), out)
    try:
        setup_cmd.dialogue(ask, str(home / ".config" / "phiward" / "config.toml"), str(home),
                           dict(os.environ))
    except EOFError:
        pass
    return out.getvalue()


def _rows(monkeypatch, answer):
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: machine.Row(
        machine.MODE_A, answer, "FAKE-cannot hide" if answer == "no" else "",
        machine.NO_STEP if answer == "no" else ""))
    monkeypatch.setattr(machine, "gateway", lambda: machine.Row(machine.GATEWAY, "yes", "", ""))


def test_setup_offers_the_fix_when_mode_a_is_no(lin, monkeypatch):
    _rows(monkeypatch, "no")
    made = []
    monkeypatch.setattr(claude_env, "make", lambda h, only_socat=False: made.append(h) or
                        claude_env.Result(True, "FAKE-done"))
    monkeypatch.setattr(claude_env, "add_path_line", lambda h, sh, env=None: (True, "FAKE-line"))
    text = _dialogue(lin, ["y", "y"])
    assert "Fix it now?" in text and made == [str(lin)], text


def test_setup_does_not_offer_the_fix_when_mode_a_is_yes(lin, monkeypatch):
    _rows(monkeypatch, "yes")
    assert "Fix it now?" not in _dialogue(lin, [])


def test_the_wiring_after_the_fix_finds_the_new_bubblewrap_first(lin, monkeypatch):
    from phiward import install
    seen = []
    # the wiring is read (and judged) by `preview_wiring` now, before the question
    monkeypatch.setattr(install, "prepare", lambda argv: seen.append(os.environ["PATH"]) or 2)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    setup_cmd.preview_wiring(str(lin / "claude-env" / "sandbox-bin"))
    assert seen == [str(lin / "claude-env" / "sandbox-bin") + ":/usr/bin:/bin"], seen
    assert os.environ["PATH"].startswith(str(lin / "claude-env" / "sandbox-bin"))


def test_setup_offers_chmod_for_the_operators_own_group_writable_bubblewrap(lin, monkeypatch):
    prefix = lin / "FAKE-conda"
    (prefix / "bin").mkdir(parents=True)
    (prefix / "bin" / "bwrap").write_text("x")
    (prefix / "bin").chmod(0o775)
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: machine.Row(
        machine.MODE_A, "unknown", "FAKE-group may write",
        claude_settings.GROUP_STEP.format(fix=prefix)))
    monkeypatch.setattr(machine, "gateway", lambda: machine.Row(machine.GATEWAY, "yes", "", ""))
    text = _dialogue(lin, ["2"])  # the group-write screen's chmod (PR 7)
    assert "cannot undo a change a group member already made" in text, text
    assert not (prefix / "bin").stat().st_mode & 0o022


def test_an_interrupt_after_the_fix_says_what_was_made(monkeypatch):
    class Tty(io.StringIO):
        def isatty(self):
            return True

    def dialogue(*a, **k):
        setup_cmd._WRITES.append("made ~/claude-env")
        raise KeyboardInterrupt
    monkeypatch.setattr(setup_cmd, "dialogue", dialogue)
    out = Tty()
    assert setup_cmd.main([], Tty(""), out) == 1
    assert "Before the stop it:\n  - made ~/claude-env\n" in out.getvalue(), out.getvalue()


# --- review round on 6a --------------------------------------------------------------------------

def test_a_home_that_is_not_the_accounts_makes_nothing(lin, monkeypatch, tree):
    # the guards deny ~/.phiward by $HOME: setup works only where they look
    monkeypatch.setattr(claude_env, "_env_home", lambda: str(tree / "FAKE-other-home"))
    r = claude_env.make(str(lin))
    assert not r.ok and "HOME" in r.text and not _calls(lin), r.text


def test_an_env_that_is_a_link_is_not_ours(lin, tmp_path):
    assert claude_env.make(str(lin)).ok
    copy = tmp_path / "FAKE-copy"
    os.rename(lin / "claude-env", copy)
    os.symlink(copy, lin / "claude-env")
    assert claude_env.state(str(lin)) == "changed"


def test_a_socat_only_env_is_not_enough_when_bwrap_is_needed(lin):
    assert claude_env.make(str(lin), only_socat=True).ok
    r = claude_env.make(str(lin))
    assert not r.ok and "mv ~/claude-env" in r.text, r.text


def test_a_name_with_a_newline_is_refused_by_the_manifest(tmp_path):
    root = tmp_path / "FAKE-env"
    root.mkdir()
    (root / "a\nb").write_text("x")
    with pytest.raises(ValueError):
        claude_env.manifest(str(root))


def test_setup_offers_the_fix_when_there_is_no_bwrap(lin, monkeypatch):
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: machine.Row(
        machine.MODE_A, "no", machine.NO_BWRAP, machine.NEEDS_STEP))
    monkeypatch.setattr(machine, "gateway", lambda: machine.Row(machine.GATEWAY, "yes", "", ""))
    monkeypatch.setattr(claude_env, "make", lambda h, only_socat=False: claude_env.Result(
        False, "FAKE-refused"))
    text = _dialogue(lin, ["y"])
    assert "Fix it now?" in text and "FAKE-refused" in text, text
    assert "first on PATH" not in text and not setup_cmd._FIXED, text  # no PATH offer


def test_the_wiring_keeps_path_when_the_line_was_not_added(lin, monkeypatch):
    _rows(monkeypatch, "no")
    monkeypatch.setattr(claude_env, "make", lambda h, only_socat=False: claude_env.Result(
        True, "FAKE-done"))
    text = _dialogue(lin, ["y", "n"])
    assert "Before you start Claude Code" in text and not setup_cmd._FIXED, text


def test_the_chmod_offer_says_what_it_could_not_change(lin, monkeypatch):
    prefix = lin / "FAKE-conda"
    (prefix / "bin").mkdir(parents=True)
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: machine.Row(
        machine.MODE_A, "unknown", "FAKE-group may write",
        claude_settings.GROUP_STEP.format(fix=prefix)))
    monkeypatch.setattr(machine, "gateway", lambda: machine.Row(machine.GATEWAY, "yes", "", ""))
    monkeypatch.setattr(claude_env, "remove_group_write", lambda p: [str(prefix / "bin" / "x")])
    text = _dialogue(lin, ["2"])  # the group-write screen's chmod (PR 7)
    assert "could not" in text and str(prefix / "bin" / "x") in text, text
    assert "Done" not in text, text


def test_mode_as_chmod_step_covers_the_lib_beside_sandbox_bin(lin, tree, monkeypatch):
    env = lin / "claude-env"
    _tool(env / "sandbox-bin", "bwrap")
    (env / "lib").mkdir()
    (env / "lib").chmod(0o775)
    monkeypatch.setenv("PATH", str(env / "sandbox-bin"))
    monkeypatch.setattr(claude_settings, "sandbox_paths", lambda p, h: [])
    row = machine.mode_a("", str(lin))
    assert row.answer == "unknown" and f"`chmod -R go-w {env}`" in row.step, row


def test_the_work_folders_are_made_private_whatever_the_umask(lin):
    # measured: with umask 002 a `mkdir -p` leaves ~/.phiward group-writable, and setup refused
    import shutil
    shutil.rmtree(lin / ".phiward" / "claude-env-new", ignore_errors=True)
    old = os.umask(0o002)
    try:
        assert claude_env.make(str(lin)).ok
    finally:
        os.umask(old)
    assert stat.S_IMODE((lin / ".phiward" / "claude-env-new").stat().st_mode) == 0o700


def test_a_group_writable_phiward_folder_is_refused_with_its_chmod(lin):
    (lin / ".phiward").chmod(0o775)
    r = claude_env.make(str(lin))
    assert not r.ok and "chmod go-w ~/.phiward" in r.text and not _calls(lin), r.text


def test_a_group_writable_home_names_its_chmod(lin, monkeypatch):
    # measured on HPC: the refusal said only "run doctor"; the step is the chmod
    from phiward import selfcheck
    monkeypatch.setattr(claude_env, "_home_problem", lambda h: selfcheck.HOME_PROBLEM)
    r = claude_env.make(str(lin))
    assert not r.ok and "`chmod g-w ~`" in r.text and not _calls(lin), r.text


# --- the 0.2.0b3 review's follow-ups --------------------------------------------------------------

def test_an_interrupt_after_the_move_leaves_an_env_that_is_ours(lin, monkeypatch):
    real = os.rename
    target = str(lin / "claude-env")

    def rename(src, dst, *a, **k):
        real(src, dst, *a, **k)
        if dst == target:
            raise KeyboardInterrupt
    monkeypatch.setattr(claude_env.os, "rename", rename)
    with pytest.raises(KeyboardInterrupt):
        claude_env.make(str(lin))
    monkeypatch.setattr(claude_env.os, "rename", real)
    assert claude_env.state(str(lin)) == "ours"  # never "foreign": no `mv` needed


@pytest.mark.parametrize("how", ["interrupt", "kill"])
def test_an_interrupt_before_the_move_leaves_no_env_and_setup_makes_it_again(
        lin, monkeypatch, how):
    """Ctrl-C, or a kill that runs no clean-up at all (a forked child that exits at once), just
    before the move: no ~/claude-env, and the next setup makes it with no step."""
    real = os.rename
    target = str(lin / "claude-env")

    def rename(src, dst, *a, **k):
        if dst == target:
            if how == "kill":
                os._exit(9)
            raise KeyboardInterrupt
        real(src, dst, *a, **k)
    monkeypatch.setattr(claude_env.os, "rename", rename)
    if how == "kill":
        pid = os.fork()
        if pid == 0:  # the child never returns to pytest
            try:
                claude_env.make(str(lin))
            finally:
                os._exit(0)
        assert os.waitpid(pid, 0)[1] >> 8 == 9  # it was stopped at the move
    else:
        with pytest.raises(KeyboardInterrupt):
            claude_env.make(str(lin))
    monkeypatch.setattr(claude_env.os, "rename", real)
    assert claude_env.state(str(lin)) == "none"
    r = claude_env.make(str(lin))
    assert r.ok and "mv " not in r.text and "rm " not in r.text, r.text
    assert claude_env.state(str(lin)) == "ours"


@pytest.mark.parametrize("what", ["empty-before", "empty-during", "folder-with-a-file",
                                  "placeholder", "rename-fails", "empty-busy"])
def test_what_appears_at_claude_env_with_content_is_never_written_over(lin, monkeypatch, what):
    """An empty folder at ~/claude-env, there before setup looks or made just before the move:
    it holds nothing, so setup moves the env over it (no step). A folder with a file in it, or
    the sandbox's empty file, made just before the move: setup refuses with the step that moves
    it aside and keeps it; no record vouches for it. A move that fails for another reason leaves
    no folder, names the error and says to run setup again. An empty folder setup cannot move
    over (a mount point: EBUSY) gets the `rmdir` that removes it."""
    target = lin / "claude-env"
    if what in ("empty-before", "empty-busy"):
        target.mkdir()
    if what == "empty-busy":
        real = os.rename

        def rename(src, dst, *a, **k):
            if dst == str(target):
                raise OSError(16, "Device or resource busy")
            real(src, dst, *a, **k)
        monkeypatch.setattr(claude_env.os, "rename", rename)
    elif what != "empty-before":
        real = os.rename

        def rename(src, dst, *a, **k):
            if dst == str(target):
                if what == "rename-fails":
                    raise PermissionError(13, "FAKE-refused")
                if what == "placeholder":
                    target.write_text("")
                    target.chmod(0o444)
                else:
                    target.mkdir()
                    if what == "folder-with-a-file":
                        (target / "FAKE-x").write_text("FAKE-theirs")
            real(src, dst, *a, **k)
        monkeypatch.setattr(claude_env.os, "rename", rename)
    r = claude_env.make(str(lin))
    if what == "empty-busy":
        assert not r.ok and "rmdir ~/claude-env" in r.text, r.text
        assert "appeared" not in r.text and target.is_dir(), r.text
        return
    if what.startswith("empty"):
        assert r.ok and "mv " not in r.text, r.text
        assert claude_env.state(str(lin)) == "ours"
        return
    assert not r.ok
    if what == "rename-fails":
        assert "FAKE-refused" in r.text and "mv ~/claude-env" not in r.text, r.text
        assert "`phiward setup` again" in r.text and "run --remote" not in r.text, r.text
        assert claude_env.state(str(lin)) == "none"
        return
    if what == "placeholder":
        assert "rm ~/claude-env" in r.text and target.is_file(), r.text
        assert claude_env.state(str(lin)) == "placeholder"
        return
    assert "mv ~/claude-env ~/claude-env.old" in r.text, r.text
    assert os.listdir(target) == ["FAKE-x"]
    assert claude_env.state(str(lin)) == "changed"  # setup's record vouches for its build only


def _records(home):
    d = Path(home) / ".config" / "phiward"
    return {n: (d / n).read_bytes() for n in os.listdir(d)
            if n.startswith("claude-env.") and n.endswith(".sha256")}


@pytest.mark.parametrize("first", ["full", "socat-only", "record-gone-at-the-move"])
def test_a_setup_that_finished_first_keeps_its_env_and_record(lin, monkeypatch, first):
    """Two setups pass the first look while ~/claude-env is absent; one finishes first. The
    later one never touches the env or the record that is there. It asks for no `mv` when that
    env holds what it needs; an env made for socat only, when bubblewrap is needed too, gets the
    step that moves it aside. When this setup's record is gone at the move (another run's
    cleanup listed it before this run began), the env there holds exactly the files that record
    names: setup writes it again, and the env is setup's."""
    home = str(lin)
    if first == "record-gone-at-the-move":  # another run's cleanup removed it: written again
        target = str(lin / "claude-env")
        real_rename = os.rename

        def rename(src, dst, *a, **k):
            real_rename(src, dst, *a, **k)
            if dst == target:
                for n in _records(home):
                    os.unlink(lin / ".config" / "phiward" / n)
        monkeypatch.setattr(claude_env.os, "rename", rename)
        r = claude_env.make(home)
        assert r.ok and r.text.startswith("Made ~/claude-env"), r.text
        assert len(_records(home)) == 1 and claude_env.state(home) == "ours"
        return
    assert claude_env.make(home, only_socat=first == "socat-only").ok
    kept = _records(home)
    assert len(kept) == 1, kept
    monkeypatch.setattr(claude_env, "preflight", lambda home, names=(): None)  # it looked before the first
    r = claude_env.make(home)
    assert {n: b for n, b in _records(home).items() if n in kept} == kept
    assert claude_env.state(home) == "ours"
    if first == "socat-only":
        assert not r.ok and "mv ~/claude-env ~/claude-env.old" in r.text, r.text
    else:  # another run's env: kept, and this run did not make it
        assert r.ok and "mv ~/claude-env" not in r.text, r.text
        assert not r.text.startswith("Made"), r.text


_ROOT = pytest.mark.skipif(os.geteuid() == 0, reason="root ignores the mode")


@pytest.mark.parametrize("how", ["placed", "interrupt-after-move", "move-reported-failed",
                                 "unlink-fails", "list-fails", "swapped-after-the-move", "new-record-gone",
                                 "later-run-in-flight", "aside-empty-folder", "aside-placeholder",
                                 "moved-before-the-look", "staging-gone",
                                 "new-record-gone-and-swapped", "new-record-gone-disk-full",
                                 "new-record-gone-and-moved-aside",
                                 pytest.param("folder-read-only", marks=_ROOT),
                                 pytest.param("folder-unreadable", marks=_ROOT)])
def test_an_older_env_put_back_is_not_ours(lin, monkeypatch, how):
    """Each env has its own record, named by what it holds. Wherever setup ends with its env in
    place (it placed it; a rerun after an interrupt right after the move finds it; the move
    happened but reported an error, as an NFS retry can), it keeps only that env's record. An
    env setup made before (here, a socat-only one moved aside), put back at ~/claude-env later,
    is not setup's, also when it is put back between the look that decides and the removals:
    (when its own record is removed after the move, the env holds exactly what it names, so
    setup writes it again; when the env goes from its work folder before the move, nothing was
    made)
    its record goes, and the last look refuses with the `mv`. When this run's env is moved
    aside before that look, nothing is removed (a later run's record, written before its own
    move, stays) and the step fits what is there. When the older
    records cannot all go, setup is refused and the env it placed counts as one of setup's
    writes. The step fits the cause: a record folder whose mode changed after the move (it
    cannot be listed, read or changed) gets the `chmod`; a record that cannot go for another
    reason (an immutable flag) gets the error and no `chmod`. A file of the operator's whose
    name only looks like a record is kept."""
    home = str(lin)
    d = lin / ".config" / "phiward"
    assert claude_env.make(home, only_socat=True).ok
    notes = d / "claude-env.FAKE-notes.sha256"
    notes.write_text("FAKE-PT-0001 my own sums\n")
    os.rename(lin / "claude-env", lin / "claude-env.old")
    target = str(lin / "claude-env")
    real_rename, real_unlink = os.rename, os.unlink
    if how == "interrupt-after-move":
        def rename(src, dst, *a, **k):
            real_rename(src, dst, *a, **k)
            if dst == target:
                raise KeyboardInterrupt
        monkeypatch.setattr(claude_env.os, "rename", rename)
        with pytest.raises(KeyboardInterrupt):
            claude_env.make(home)
        monkeypatch.setattr(claude_env.os, "rename", real_rename)
    elif how == "move-reported-failed":
        def rename(src, dst, *a, **k):
            real_rename(src, dst, *a, **k)
            if dst == target:
                raise FileNotFoundError(2, "FAKE-retry")
        monkeypatch.setattr(claude_env.os, "rename", rename)
    elif how == "unlink-fails":
        def unlink(path, *a, **k):
            if os.path.basename(str(path)).startswith("claude-env."):
                raise PermissionError(1, "FAKE-immutable")
            real_unlink(path, *a, **k)
        monkeypatch.setattr(claude_env.os, "unlink", unlink)
    elif how == "list-fails":  # the record folder's mode changes after the move
        real_listdir = os.listdir

        def listdir(path="."):
            if str(path) == str(d) and os.path.lexists(target):
                raise PermissionError(13, "FAKE-denied")
            return real_listdir(path)
        monkeypatch.setattr(claude_env.os, "listdir", listdir)
    elif how == "swapped-after-the-move":  # the older env is put back after setup's look
        real_manifest = claude_env.manifest

        def manifest(root):
            out = real_manifest(root)
            if root == target and not os.path.lexists(lin / "FAKE-placed"):
                real_rename(target, str(lin / "FAKE-placed"))
                real_rename(str(lin / "claude-env.old"), target)
            return out
        monkeypatch.setattr(claude_env, "manifest", manifest)
    elif how in ("later-run-in-flight", "aside-empty-folder", "aside-placeholder"):
        later = lin / "FAKE-later"  # moved aside after the look; a later run's record is
        # written before its own move, or an empty folder or the sandbox's file appears
        (later / "sandbox-bin").mkdir(parents=True)  # what a full env holds
        for name in ("bwrap", "socat"):
            (later / "sandbox-bin" / name).write_text("FAKE-PT-0001\n")
        real_manifest = claude_env.manifest

        def aside():
            real_rename(target, str(lin / "FAKE-placed"))
            text = real_manifest(str(later))
            (d / os.path.basename(claude_env.record_for(home, text))).write_text(text)
            if how == "aside-empty-folder":
                os.mkdir(target)
            elif how == "aside-placeholder":
                Path(target).write_text("")
                os.chmod(target, 0o444)

        def manifest(root):  # after the look that decides, before the removals
            out = real_manifest(root)
            if root == target and not os.path.lexists(lin / "FAKE-placed"):
                aside()
            return out

        def rename(src, dst, *a, **k):  # before the look
            real_rename(src, dst, *a, **k)
            if dst == target:
                aside()
        if how == "later-run-in-flight":
            monkeypatch.setattr(claude_env, "manifest", manifest)
        else:
            monkeypatch.setattr(claude_env.os, "rename", rename)
    elif how == "moved-before-the-look":  # moved aside right after setup's rename
        def rename(src, dst, *a, **k):
            real_rename(src, dst, *a, **k)
            if dst == target:
                real_rename(target, str(lin / "FAKE-aside"))
        monkeypatch.setattr(claude_env.os, "rename", rename)
    elif how == "staging-gone":  # the env goes from its work folder before the move
        def rename(src, dst, *a, **k):
            if dst == target:
                shutil.rmtree(src)
                raise FileNotFoundError(2, "FAKE-gone")
            real_rename(src, dst, *a, **k)
        monkeypatch.setattr(claude_env.os, "rename", rename)
        r = claude_env.make(home)
        assert not r.ok and not r.text.startswith("Made"), r.text
        assert "could not move the new env" in r.text, r.text
        assert claude_env.state(home) == "none"
        return
    elif how.startswith("new-record-gone-"):  # its record goes after the move; then the env is
        before = set(_records(home))       # another (no record is written for it) or the disk
        mine = lin / "FAKE-mine"           # is full (the cause, then the `mv`: no record)

        def rename(src, dst, *a, **k):
            real_rename(src, dst, *a, **k)
            if dst == target:
                for n in set(_records(home)) - before:
                    real_unlink(d / n)
                if how.endswith("moved-aside"):  # the operator moves it away at once
                    real_rename(target, str(lin / "FAKE-placed"))
                if how.endswith("swapped"):
                    real_rename(target, str(lin / "FAKE-placed"))
                    mine.mkdir()
                    (mine / "FAKE-tool").write_text("FAKE-PT-0001\n")
                    real_rename(str(mine), target)
        monkeypatch.setattr(claude_env.os, "rename", rename)
        if how.endswith("disk-full"):
            def write_new(path, text, *a, **k):
                if os.path.lexists(target):
                    raise OSError(errno.ENOSPC, "No space left on device")
                return real_write_new(path, text, *a, **k)
            real_write_new = claude_env.safeio.write_new
            monkeypatch.setattr(claude_env.safeio, "write_new", write_new)
        r = claude_env.make(home)
        assert not r.ok and r.text.startswith("Made ~/claude-env"), r.text
        assert set(_records(home)) == before, _records(home)  # none written, none removed
        if how.endswith("swapped"):
            assert "Next: " + claude_env.MOVE_STEP in r.text, r.text
        elif how.endswith("moved-aside"):  # nothing at ~/claude-env: no `mv`, setup again
            assert r.text.endswith("Next: run `phiward setup` again"), r.text
            assert "mv ~/claude-env" not in r.text, r.text
        else:  # the cause first; the env has no record now, so the next setup needs the `mv`
            assert "fix what the error names (No space left" in r.text, r.text
            assert r.text.endswith("then " + claude_env.MOVE_STEP), r.text
            monkeypatch.setattr(claude_env.safeio, "write_new", real_write_new)
            os.rename(target, lin / "FAKE-aside")
            assert claude_env.make(home).ok
        return
    elif how == "new-record-gone":  # another run's cleanup removes the record setup just wrote
        before = set(_records(home))

        def rename(src, dst, *a, **k):
            real_rename(src, dst, *a, **k)
            if dst == target:
                for n in set(_records(home)) - before:
                    real_unlink(d / n)
        monkeypatch.setattr(claude_env.os, "rename", rename)
    elif how.startswith("folder-"):  # the operator changes the folder's mode after the move
        mode = 0o500 if how == "folder-read-only" else 0o600

        def rename(src, dst, *a, **k):
            real_rename(src, dst, *a, **k)
            if dst == target:
                os.chmod(d, mode)
        monkeypatch.setattr(claude_env.os, "rename", rename)
    if how not in ("placed", "interrupt-after-move", "move-reported-failed", "new-record-gone"):
        del setup_cmd._WRITES[:]  # through setup: the placement is counted
        out = io.StringIO()
        try:
            assert not setup_cmd._make_env(setup_cmd.Ask(io.StringIO("n\n"), out),
                                           {"SHELL": "/bin/bash"})
        finally:
            os.chmod(d, 0o700)
        assert "made ~/claude-env" in setup_cmd._WRITES, setup_cmd._WRITES
        text = " ".join(out.getvalue().split())
        assert "Made ~/claude-env" in text, text
        if how == "unlink-fails":  # the folder is fine: no chmod; the error and the file
            assert "chmod" not in text and "FAKE-immutable" in text, text
            assert "run `rm ~/.config/phiward/claude-env." in text, text
            assert "immutable flag" in text, text
        elif how == "folder-read-only":
            assert "chmod 700 ~/.config/phiward && rm ~/.config/phiward/claude-env." in text, text
        elif how == "later-run-in-flight":  # nothing removed; the later env, moved in, is ours
            monkeypatch.setattr(claude_env, "manifest", real_manifest)
            assert "cannot find the record of ~/claude-env" in text, text
            assert "Next: run `phiward setup` again" in text, text
            assert "mv ~/claude-env" not in text and "chmod" not in text, text
            os.rename(lin / "FAKE-later", lin / "claude-env")
            assert claude_env.state(home) == "ours"
            r = claude_env.make(home)  # the rerun keeps it
            assert r.ok and "there already" in r.text, r.text
            assert len(_records(home)) == 2, _records(home)  # the later env's, the operator's
        elif how == "moved-before-the-look":
            assert "cannot find the record of ~/claude-env" in text, text
            assert "Next: run `phiward setup` again" in text and "run --remote" not in text, text
        elif how.startswith("aside-"):  # the step fits what is there; nothing removed
            assert "mv ~/claude-env" not in text and "chmod" not in text, text
            assert len(_records(home)) == 4, _records(home)
            if how == "aside-placeholder":
                assert "Next: close every Claude Code session, then run `rm ~/claude-env`" in text
            else:
                assert "cannot find the record of ~/claude-env" in text, text
                assert "Next: run `phiward setup` again" in text, text
                r = claude_env.make(home)  # the rerun moves its env over the empty folder
                assert r.ok and r.text.startswith("Made"), r.text
        elif how == "swapped-after-the-move":
            monkeypatch.setattr(claude_env, "manifest", real_manifest)
            assert "cannot find the record of ~/claude-env" in text, text
            assert "mv ~/claude-env ~/claude-env.old" in text, text
            assert claude_env.state(home) == "changed"  # put back after the look: not ours
        else:
            assert "chmod 700 ~/.config/phiward" in text, text
        if how == "folder-unreadable":  # it cannot be changed: the older record stays
            assert len(_records(home)) == 3, _records(home)
        assert notes.exists()
        return
    r = claude_env.make(home)
    monkeypatch.setattr(claude_env.os, "rename", real_rename)
    monkeypatch.setattr(claude_env.os, "unlink", real_unlink)
    assert notes.exists()
    assert r.ok, r.text
    if how != "interrupt-after-move":  # this run's move happened (also when it said it failed)
        assert r.text.startswith("Made ~/claude-env"), r.text
    assert len(_records(home)) == 2, _records(home)  # its own record and the operator's file
    os.rename(lin / "claude-env", lin / "FAKE-aside")
    os.rename(lin / "claude-env.old", lin / "claude-env")
    assert claude_env.state(home) == "changed"


def _recorded_env(home, root, socat_only=False):
    """A made-up env at `root` with its record: one a later setup run built and recorded."""
    os.makedirs(os.path.join(root, "sandbox-bin"))
    for name in ("bwrap", "socat")[1 if socat_only else 0:]:
        Path(root, "sandbox-bin", name).write_text("FAKE-PT-0001\n")
    text = claude_env.manifest(root)
    rec = claude_env.record_for(home, text)
    os.makedirs(os.path.dirname(rec), mode=0o700, exist_ok=True)
    Path(rec).write_text(text)
    return os.path.basename(claude_env.record_for(home, text))


@pytest.mark.parametrize("when", ["in-its-work-folder", "in-a-bundle-work-folder",
                                  "in-a-stale-work-folder", "being-built",
                                  "moved-in-before-the-look", "moved-in-after-the-look",
                                  "socat-only-moved-in-after-the-look", "aged-work-folder",
                                  "work-parent-others-can-write", "phiward-folder-is-a-link"])
def test_a_record_another_run_may_still_place_is_kept(lin, monkeypatch, when):
    """A setup run writes its record while its env waits in its work folder, then moves the env
    in with one rename. Another run that removes older records keeps that record whether the
    env still waits (a run on another node of a shared home; make's `env` or the bundle's
    `claude-env`) or was moved in before or after the look that decides (the first env moved
    aside by the operator); moved in, the env is setup's, and this run is refused: the env
    there is not the one it placed (run setup again, which keeps it; when it was made for socat
    only and this run needs bubblewrap, the step moves it aside). A run whose build left its
    work folder untouched for longer than STALE_WORK keeps its record through another run's
    cleanup while it moves (it touches the folder first). A work folder untouched for longer than any
    run takes is a killed run's: its env keeps nothing. A work folder another account can
    change, or one reached through a link, is never read (it could make every setup scan without end): setup refuses with its
    chmod. An env setup cannot read there (a
    build in progress) is passed over."""
    home = str(lin)
    target = str(lin / "claude-env")
    if when in ("work-parent-others-can-write", "phiward-folder-is-a-link"):  # never read
        assert claude_env.make(home).ok
        kept = _records(home)
        if when == "phiward-folder-is-a-link":
            os.rename(lin / ".phiward", lin / "FAKE-phiward")
            os.symlink("FAKE-phiward", lin / ".phiward")
        else:
            os.chmod(lin / ".phiward" / "claude-env-new", 0o777)
        read = []
        real_manifest = claude_env.manifest
        monkeypatch.setattr(claude_env, "manifest",
                            lambda root: read.append(root) or real_manifest(root))
        r = claude_env.make(home)
        assert not r.ok and "chmod go-w ~/.phiward ~/.phiward/claude-env-new" in r.text, r.text
        if when == "phiward-folder-is-a-link":
            assert "/.phiward is a link" in r.text, r.text
        assert not [p for p in read if "claude-env-new" in str(p)], read
        assert _records(home) == kept
        return
    if when == "aged-work-folder":  # another run's cleanup while this one moves its env in
        assert claude_env.make(home, only_socat=True).ok
        os.rename(target, lin / "FAKE-aside")
        real_build, real_rename = claude_env.build, os.rename
        kept = []

        def build(home_, work, *a, **k):
            out = real_build(home_, work, *a, **k)
            old = time.time() - claude_env.STALE_WORK - 60
            os.utime(work, (old, old))
            return out

        def rename(src, dst, *a, **k):
            if dst == target:  # the env setup made before is back; its run cleans up
                real_rename(str(lin / "FAKE-aside"), target)
                assert claude_env.make(home, only_socat=True).ok  # it keeps its env
                kept.append(set(_records(home)))
                real_rename(target, str(lin / "FAKE-aside"))
            real_rename(src, dst, *a, **k)
        monkeypatch.setattr(claude_env, "build", build)
        monkeypatch.setattr(claude_env.os, "rename", rename)
        r = claude_env.make(home)
        monkeypatch.setattr(claude_env.os, "rename", real_rename)
        assert r.ok, r.text
        assert len(kept[0]) == 2, kept  # the env's in place and this run's, on its way in
        assert claude_env.state(home) == "ours"
        return
    if when.endswith("moved-in-after-the-look"):  # in its work folder at the look: kept
        work = lin / ".phiward" / "claude-env-new" / "tmpFAKE"
        os.makedirs(work, mode=0o700)
        os.chmod(lin / ".phiward", 0o700)
        os.chmod(lin / ".phiward" / "claude-env-new", 0o700)
        later = _recorded_env(home, str(work / "env"), socat_only=when.startswith("socat"))
        real_rename, real_look = os.rename, claude_env._look
        moved = []

        def rename(src, dst, *a, **k):
            real_rename(src, dst, *a, **k)
            if dst == target:
                moved.append(True)
        monkeypatch.setattr(claude_env.os, "rename", rename)

        def look(h):
            out = real_look(h)
            if moved == [True]:
                moved.append(True)
                real_rename(target, str(lin / "FAKE-placed"))
                real_rename(str(work / "env"), target)
            return out
        monkeypatch.setattr(claude_env, "_look", look)
        r = claude_env.make(home)
        monkeypatch.setattr(claude_env, "_look", real_look)
        monkeypatch.setattr(claude_env.os, "rename", real_rename)
        assert len(moved) == 2 and not r.ok and r.text.startswith("Made"), r.text
        if when.startswith("socat"):  # it lacks what this run needs: the rerun cannot use it
            assert "made for socat only" in r.text, r.text
            assert "Next: " + claude_env.MOVE_STEP in r.text, r.text
        else:
            assert "it is kept. Next: run `phiward setup` again" in r.text, r.text
        assert later in _records(home)
        assert claude_env.state(home) == "ours"
        return
    if when != "moved-in-before-the-look":
        work = lin / ".phiward" / "claude-env-new" / "tmpFAKE"
        os.makedirs(work, mode=0o700)
        os.chmod(lin / ".phiward", 0o700)
        os.chmod(lin / ".phiward" / "claude-env-new", 0o700)
        name = "claude-env" if when == "in-a-bundle-work-folder" else "env"
        later = _recorded_env(home, str(work / name))
        if when == "being-built":  # a second name: the manifest refuses it
            os.link(work / name / "sandbox-bin" / "socat", work / name / "FAKE-socat2")
        age = claude_env.STALE_WORK + 60 if when == "in-a-stale-work-folder" else 60
        os.utime(work, (time.time() - age, time.time() - age))
        assert claude_env.make(home).ok
        if when in ("in-a-stale-work-folder", "being-built"):
            assert later not in _records(home)
            return
        os.rename(target, lin / "FAKE-aside")
        os.rename(work / name, target)
        assert later in _records(home)
        assert claude_env.state(home) == "ours"
        return
    else:
        later = _recorded_env(home, str(lin / "FAKE-later"))
        real_rename, real_records = os.rename, claude_env.records
        moved = []

        def rename(src, dst, *a, **k):
            real_rename(src, dst, *a, **k)
            if dst == target:
                moved.append(True)
        monkeypatch.setattr(claude_env.os, "rename", rename)

        def records(h):  # the removals list the records, then the envs are swapped
            out = real_records(h)
            if moved == [True]:
                moved.append(True)
                real_rename(target, str(lin / "FAKE-placed"))
                real_rename(str(lin / "FAKE-later"), target)
            return out
        monkeypatch.setattr(claude_env, "records", records)
        r = claude_env.make(home)  # its look finds the later env: kept, not ours to keep
        assert not r.ok and r.text.startswith("Made ~/claude-env"), r.text
        assert "it is kept. Next: run `phiward setup` again" in r.text, r.text
        monkeypatch.setattr(claude_env, "records", real_records)
        monkeypatch.setattr(claude_env.os, "rename", real_rename)
        assert len(moved) == 2
    assert later in _records(home)
    assert claude_env.state(home) == "ours"


@pytest.mark.parametrize("what", [pytest.param("mode", marks=_ROOT), "link", "other-text",
                                  "not-utf8", pytest.param("stale-mode", marks=_ROOT),
                                  pytest.param("own-name-before-the-move", marks=_ROOT),
                                  "own-name-other-text", "own-name-folder",
                                  "own-name-disk-full",
                                  pytest.param("own-name-folder-mode", marks=_ROOT),
                                  pytest.param("mode-after-the-move", marks=_ROOT)])
def test_a_record_that_cannot_be_read_gets_its_own_step(lin, monkeypatch, what):
    """A record whose mode keeps setup from reading it does not decide "no record": for the env
    at ~/claude-env, setup refuses before it builds with the chmod of that file, and no `mv` of
    the env; the same after the move ("Made" first). A record no chmod fixes (a link, also to
    a file it cannot read; text that is not what its name says, or not UTF-8) vouches for
    nothing, as no record does: the env gets the `mv` at once. A record of the name this run
    is about to write that it cannot use (the same env built again) is written anew, as its
    name says only these files; a folder of that name is refused with the step that moves it
    aside, and nothing is placed. The record of another env that cannot be read blocks
    nothing."""
    home = str(lin)
    d = lin / ".config" / "phiward"
    if what.startswith("own-name-"):
        assert claude_env.make(home).ok
        (rec,) = _records(home)
        text = (d / rec).read_text()
        os.rename(lin / "claude-env", lin / "FAKE-aside")  # the same env is built again
        if what == "own-name-before-the-move":
            (d / rec).chmod(0)
        elif what == "own-name-other-text":
            (d / rec).write_text("FAKE-PT-0001 changed\n")
        elif what == "own-name-folder":
            (d / rec).unlink()
            (d / rec).mkdir()
        else:
            (d / rec).unlink()
            if what == "own-name-disk-full":
                def write_new(path, text, *a, **k):
                    raise OSError(errno.ENOSPC, "No space left on device")
                monkeypatch.setattr(claude_env.safeio, "write_new", write_new)
            else:  # the folder's mode changes during the run, after preflight's look
                real_utime = os.utime

                def utime(path, *a, **k):
                    real_utime(path, *a, **k)
                    os.chmod(d, 0o500)
                monkeypatch.setattr(claude_env.os, "utime", utime)
        try:
            r = claude_env.make(home)
        finally:
            os.chmod(d, 0o700)
        if what in ("own-name-folder", "own-name-disk-full", "own-name-folder-mode"):
            assert not r.ok and "nothing was placed" in r.text, r.text
            step = {"own-name-folder": f"run `mv ~/.config/phiward/{rec} "
                                       f"~/.config/phiward/{rec}.old`",
                    "own-name-disk-full": "fix what the error names, then run `phiward "
                                          "setup` again",
                    "own-name-folder-mode": "run `chmod 700 ~/.config/phiward`"}[what]
            assert step in r.text and "mv ~/claude-env" not in r.text, r.text
            assert not os.path.lexists(lin / "claude-env")
            return
        assert r.ok and r.text.startswith("Made"), r.text
        assert (d / rec).read_text() == text
        return
    if what == "mode-after-the-move":
        real_rename = os.rename

        def rename(src, dst, *a, **k):
            real_rename(src, dst, *a, **k)
            if dst == str(lin / "claude-env"):
                for n in os.listdir(d):
                    (d / n).chmod(0)
        monkeypatch.setattr(claude_env.os, "rename", rename)
        r = claude_env.make(home)
        for n in os.listdir(d):
            (d / n).chmod(0o600)
        assert not r.ok and r.text.startswith("Made ~/claude-env"), r.text
        assert "cannot use the record" in r.text and "run `chmod 600 ~/.config" in r.text, r.text
        return
    if what == "stale-mode":
        assert claude_env.make(home, only_socat=True).ok
        (old,) = _records(home)
        os.rename(lin / "claude-env", lin / "claude-env.old")
        (d / old).chmod(0)
        r = claude_env.make(home)
        assert r.ok and old not in os.listdir(d), r.text  # names only: it cannot be read
        return
    assert claude_env.make(home).ok
    (rec,) = _records(home)
    path = d / rec
    if what == "mode":
        path.chmod(0)
        step = f"run `chmod 600 ~/.config/phiward/{rec}`"
    else:  # no chmod fixes these: the env's own step, at once
        if what == "other-text":
            path.write_text("FAKE-PT-0001 changed\n")
        elif what == "not-utf8":
            path.write_bytes(b"\xff\xfe FAKE-PT-0001\n")
        else:
            os.rename(path, d / "FAKE-copy")
            os.symlink("FAKE-copy", path)
            (d / "FAKE-copy").chmod(0)
        r = claude_env.make(home)
        assert not r.ok and "mv ~/claude-env ~/claude-env.old" in r.text, r.text
        assert "chmod" not in r.text and "cannot use" not in r.text, r.text
        return
    r = claude_env.make(home)
    assert not r.ok and step in r.text and "cannot use the record" in r.text, r.text
    assert "mv ~/claude-env" not in r.text, r.text
    if what == "mode":
        path.chmod(0o600)
    else:
        os.unlink(path)
        os.rename(d / "FAKE-copy", path)
    assert claude_env.make(home).ok


def test_an_env_with_the_record_of_0_2_0b3_stays_ours(lin, monkeypatch):
    """0.2.0b3 kept one record, `~/.config/phiward/claude-env.sha256`: its env is still setup's,
    and doctor still finds the PATH line by it."""
    home = str(lin)
    assert claude_env.make(home).ok
    d = lin / ".config" / "phiward"
    (rec,) = _records(home)
    os.rename(d / rec, d / "claude-env.sha256")
    assert claude_env.state(home) == "ours"
    assert claude_env.make(home).ok
    # a record of the new name that cannot be read vouches for nothing, and the old one still
    # does
    (d / rec).write_text("FAKE-unreadable\n")
    real_read = claude_env.safeio.read_text
    monkeypatch.setattr(claude_env.safeio, "read_text",
                        lambda p, *a, **k: (_ for _ in ()).throw(PermissionError(13, "FAKE"))
                        if os.path.basename(p) == rec else real_read(p, *a, **k))
    assert claude_env.state(home) == "ours"


def test_the_path_line_names_a_login_file_that_does_not_read_bashrc(lin):
    (lin / ".bashrc").write_text("# FAKE\n")
    (lin / ".bash_profile").write_text("# FAKE: reads nothing else\n")
    done, text = claude_env.add_path_line(str(lin), "/bin/bash")
    assert done and ".bash_profile" in text, text
    assert (lin / ".bash_profile").read_text() == "# FAKE: reads nothing else\n"


def test_the_path_line_says_nothing_more_when_the_login_file_reads_bashrc(lin):
    (lin / ".bashrc").write_text("# FAKE\n")
    (lin / ".bash_profile").write_text("[ -f ~/.bashrc ] && . ~/.bashrc\n")
    done, text = claude_env.add_path_line(str(lin), "/bin/bash")
    assert done and ".bash_profile" not in text, text


def test_chmod_never_goes_through_a_top_folder_that_is_a_link(lin, tmp_path):
    other = tmp_path / "FAKE-other" / "bin"
    other.mkdir(parents=True)
    (other / "FAKE-tool").write_text("x")
    (other / "FAKE-tool").chmod(0o775)
    link = lin / "FAKE-prefix"
    os.symlink(other.parent, link)
    left = claude_env.remove_group_write(str(link))
    assert left == [str(link)], left
    assert (other / "FAKE-tool").stat().st_mode & 0o020  # unchanged


def test_append_line_never_waits_on_a_fifo(tmp_path):
    import threading
    from phiward import safeio
    fifo = tmp_path / "FAKE-bashrc"
    os.mkfifo(fifo)
    got = []

    def go():
        try:
            safeio.append_line(str(fifo), "x\n")
            got.append("written")
        except OSError as exc:
            got.append(type(exc).__name__)
    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(5)
    if t.is_alive():  # free the thread before the test fails
        fd = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
        t.join(5)
        os.close(fd)
        pytest.fail("append_line waited on a FIFO with no reader")
    assert got and got[0] != "written", got


def test_the_note_skips_a_login_file_bash_skips(lin):
    # bash reads the first of the three that exists and is readable: a dangling link is not,
    # so bash reads .profile, which reads .bashrc: a login shell gets the PATH
    (lin / ".bashrc").write_text("# FAKE\n")
    os.symlink(lin / "FAKE-nothing", lin / ".bash_profile")
    (lin / ".profile").write_text(". ~/.bashrc\n")
    done, text = claude_env.add_path_line(str(lin), "/bin/bash")
    assert done and "Note:" not in text, text


# --- the start file, as a real cluster run met it ----------------------------------------------

def _line_in(f, shell="/bin/bash"):
    f.write_text("# FAKE\n" + claude_env.MARK + "\n" + claude_env.path_line(shell) + "\n")


def test_a_start_file_with_a_second_name_is_named_with_the_reason(lin, tmp_path):
    other = tmp_path / "FAKE-dotfiles-bashrc"
    other.write_text("# FAKE\n")
    os.link(other, lin / ".bashrc")
    done, text = claude_env.add_path_line(str(lin), "/bin/bash")
    assert not done and str(lin / ".bashrc") in text and "hard link" in text, text
    assert other.read_text() == "# FAKE\n"


def test_a_start_file_others_in_its_group_may_change_is_not_written(lin):
    (lin / ".bashrc").write_text("# FAKE\n")
    (lin / ".bashrc").chmod(0o664)
    done, text = claude_env.add_path_line(str(lin), "/bin/bash")
    assert not done and "group" in text and str(lin / ".bashrc") in text, text
    assert (lin / ".bashrc").read_text() == "# FAKE\n"


def test_a_path_line_already_in_a_start_file_with_a_second_name_is_recognised(lin, tmp_path):
    other = tmp_path / "FAKE-dotfiles-bashrc"
    _line_in(other)
    os.link(other, lin / ".bashrc")
    before = other.read_text()
    done, text = claude_env.add_path_line(str(lin), "/bin/bash")
    assert done and "already" in text and "Add these two lines" not in text, text
    assert other.read_text() == before  # read only


def test_a_path_line_in_a_file_others_may_change_does_not_count(lin):
    _line_in(lin / ".bashrc")
    (lin / ".bashrc").chmod(0o664)
    assert not claude_env.has_path_line(str(lin / ".bashrc"), "/bin/bash")
    assert not claude_env.add_path_line(str(lin), "/bin/bash")[0]


def test_the_mark_without_the_line_does_not_count(lin):
    (lin / ".bashrc").write_text(claude_env.MARK + "\nPATH=/FAKE:$PATH\n")
    assert not claude_env.has_path_line(str(lin / ".bashrc"), "/bin/bash")
    done, _text = claude_env.add_path_line(str(lin), "/bin/bash")
    assert not done


def test_the_text_names_the_start_file_and_other_shells(lin):
    (lin / ".bashrc").write_text("# FAKE\n")
    done, text = claude_env.add_path_line(str(lin), "/bin/bash")
    assert done and str(lin / ".bashrc") in text and "another shell" in text, text


def _mode_a_by_path(home):
    """Mode A yes only when ~/claude-env/sandbox-bin is first on this process's PATH."""
    first = str(home / "claude-env" / "sandbox-bin")

    def mode_a(p, h, **k):
        yes = os.environ.get("PATH", "").split(os.pathsep)[0] == first
        return machine.Row(machine.MODE_A, "yes" if yes else "no",
                           "" if yes else "FAKE-cannot hide", "" if yes else machine.NO_STEP)
    return mode_a


def _machine(home, answers, env):
    out = io.StringIO()
    ask = setup_cmd.Ask(io.StringIO("\n".join(answers) + "\n"), out)
    for lst in (setup_cmd._FIXED, setup_cmd._MADE, setup_cmd._READY, setup_cmd._FAILED,
                setup_cmd._WRITES):
        del lst[:]
    setup_cmd._PENDING.clear()
    try:
        row = setup_cmd._machine(ask, str(home), env, {})[0]
    except EOFError:  # a question the test did not expect
        row = None
    return row, out.getvalue()


def test_the_recheck_tests_the_new_env_when_the_path_line_is_not_added(lin, monkeypatch, tmp_path):
    monkeypatch.setattr(machine, "mode_a", _mode_a_by_path(lin))
    monkeypatch.setattr(machine, "gateway", lambda: machine.Row(machine.GATEWAY, "yes", "", ""))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    other = tmp_path / "FAKE-dotfiles-bashrc"
    other.write_text("# FAKE\n")
    os.link(other, lin / ".bashrc")  # the line cannot be added
    row, out = _machine(lin, ["y", "y"], dict(os.environ, SHELL="/bin/bash"))
    after = out.split("Checked again", 1)[1]
    assert "Mode A" in after and "yes" in after.split("\n")[1:3][0] + after, out
    assert "still to be added" in after, out
    assert row.answer == "no", row  # the wiring judges the PATH a new shell has: still the old
    assert os.environ["PATH"] == "/usr/bin:/bin"


def test_a_path_line_found_in_the_start_file_counts_for_the_machine_step(lin, monkeypatch,
                                                                       tmp_path):
    assert claude_env.make(str(lin)).ok
    monkeypatch.setattr(machine, "mode_a", _mode_a_by_path(lin))
    monkeypatch.setattr(machine, "gateway", lambda: machine.Row(machine.GATEWAY, "yes", "", ""))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    other = tmp_path / "FAKE-dotfiles-bashrc"
    _line_in(other)
    os.link(other, lin / ".bashrc")
    row, out = _machine(lin, [], dict(os.environ, SHELL="/bin/bash"))
    assert row is not None and row.answer == "yes" and "Fix it now?" not in out, out
    assert str(lin / ".bashrc") in out, out
    assert setup_cmd._FIXED == [str(lin / "claude-env" / "sandbox-bin")]


def test_a_path_line_setup_cannot_trust_does_not_count(lin, monkeypatch):
    assert claude_env.make(str(lin)).ok
    monkeypatch.setattr(machine, "mode_a", _mode_a_by_path(lin))
    monkeypatch.setattr(machine, "gateway", lambda: machine.Row(machine.GATEWAY, "yes", "", ""))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    _line_in(lin / ".bashrc")
    (lin / ".bashrc").chmod(0o664)
    _row, out = _machine(lin, ["n", "n"], dict(os.environ, SHELL="/bin/bash"))
    assert "Fix it now?" in out and not setup_cmd._FIXED, out


def test_the_recheck_row_tests_the_new_env(lin, monkeypatch, tmp_path):
    monkeypatch.setattr(machine, "mode_a", _mode_a_by_path(lin))
    monkeypatch.setattr(machine, "gateway", lambda: machine.Row(machine.GATEWAY, "yes", "", ""))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    other = tmp_path / "FAKE-dotfiles-bashrc"
    other.write_text("# FAKE\n")
    os.link(other, lin / ".bashrc")
    _row, out = _machine(lin, ["y", "y"], dict(os.environ, SHELL="/bin/bash"))
    after = out.split("Checked again", 1)[1].split("still to be added", 1)[0]
    assert "FAKE-cannot hide" not in after, out


def test_a_found_path_line_keeps_mode_as_own_next_step(lin, monkeypatch):
    # the env and the line are there, and Mode A is no for another reason: its own step, not
    # "put sandbox-bin first on PATH" (that is done already)
    assert claude_env.make(str(lin)).ok
    monkeypatch.setattr(machine, "mode_a", lambda p, h, **k: machine.Row(
        machine.MODE_A, "no", "FAKE-no user namespaces", "FAKE-ask your admins"))
    monkeypatch.setattr(machine, "gateway", lambda: machine.Row(machine.GATEWAY, "yes", "", ""))
    _line_in(lin / ".bashrc")
    (lin / ".bashrc").chmod(0o644)
    row, out = _machine(lin, [], dict(os.environ, SHELL="/bin/bash"))
    assert setup_cmd._FIXED and row.answer == "no", out
    assert "FAKE-ask your admins" in setup_cmd._not_wired_step(row)


def test_a_look_that_fails_once_gives_the_step_for_what_is_there(lin, monkeypatch):
    """When the look that decides cannot read ~/claude-env, and the env there is setup's by the
    time the step is chosen, the step is to run setup again (it keeps it), not the `mv`."""
    home = str(lin)
    real_manifest = claude_env.manifest
    target = str(lin / "claude-env")
    failed = []

    def manifest(root):
        if root == target and not failed:
            failed.append(True)
            raise PermissionError(13, "FAKE-denied")
        return real_manifest(root)
    monkeypatch.setattr(claude_env, "manifest", manifest)
    real_rename = os.rename
    monkeypatch.setattr(claude_env.os, "rename",
                        lambda src, dst, *a, **k: (failed.clear(), real_rename(src, dst))[1])
    r = claude_env.make(home)
    assert failed and not r.ok and r.text.startswith("Made ~/claude-env"), r.text
    assert "Next: run `phiward setup` again" in r.text and "mv ~/claude-env" not in r.text, r.text


@pytest.mark.parametrize("what", ["name", "link-target"])
def test_a_name_that_is_not_utf8_is_refused_not_a_crash(lin, monkeypatch, what):
    """A file name or a link target in ~/claude-env that is not UTF-8 cannot be in its record:
    setup refuses with the step that moves the folder aside; it does not stop with a
    traceback. (The name is injected: macOS's file system refuses to make it; Linux's takes
    it.)"""
    home = str(lin)
    env = lin / "claude-env"
    assert claude_env.make(home, only_socat=True).ok  # a record: setup takes the manifest
    (env / "FAKE-x").write_text("x")
    if what == "link-target":
        os.symlink(b"FAKE-\xff", os.fsencode(str(env / "FAKE-link")))
        r = claude_env.make(home, only_socat=True)
        assert not r.ok and "changed since setup made it" in r.text, r.text
        assert "Next: " + claude_env.MOVE_STEP in r.text, r.text
        assert claude_env.state(home) == "changed"
        return
    bad = os.fsdecode(b"FAKE-\xff")
    real_listdir, real_lstat = os.listdir, os.lstat
    monkeypatch.setattr(claude_env.os, "listdir",
                        lambda path=".": real_listdir(path) + [bad]
                        if os.path.normpath(str(path)) == str(env) else real_listdir(path))
    monkeypatch.setattr(claude_env.os, "lstat",  # it looks like the file beside it
                        lambda path, *a, **k: real_lstat(str(path).replace(bad, "FAKE-x"),
                                                         *a, **k))
    real_sha = claude_env._sha256
    monkeypatch.setattr(claude_env, "_sha256",
                        lambda path: real_sha(str(path).replace(bad, "FAKE-x")))
    r = claude_env.make(home, only_socat=True)
    assert not r.ok and "changed since setup made it" in r.text, r.text
    assert "Next: " + claude_env.MOVE_STEP in r.text, r.text
    assert claude_env.state(home) == "changed"
