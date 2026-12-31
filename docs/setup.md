# Setup reference

**For:** anyone who wants each setup step, option and limit explained; upgrades; removal.

The [quick start](quickstart.md) is the short way. This page explains each step, its options
and its limits, in the same order. Run the steps in your own Terminal. The guided setup
(`/phiward:setup`) lets the agent run the first-time steps for you, but only while no config
exists ([below](#the-guided-first-run)).

1. [Check the requirements](#1-requirements)
2. [Install](#2-install)
3. [Write the user config with `phiward setup`](#3-the-user-config-phiward-setup)
4. [Wire the agent tool](#4-wire-the-agent-tool)
5. [Start the broker](#5-start-the-broker)
6. [Pin the derived folders](#6-pin-the-derived-folders)
7. [Check everything with `phiward doctor`](#7-check-with-doctor)
8. [Try it on made-up data](#8-try-it-on-made-up-data)
9. [Per repository: `.phiward.toml` and the git hooks](#9-per-repository)

Later: [change the setup](#change-the-setup),
[upgrade from agent-guards](#upgrade-from-agent-guards-010), [remove phiward](#remove-phiward).

## 1. Requirements

- Python 3.9 or newer.
- macOS: `/usr/bin/sandbox-exec` (part of macOS; Apple marks it as deprecated, Claude Code uses
  it too). On a Mac with an endpoint tool, your IT or security team may want the list of every
  process phiward starts: [endpoint-security.md](endpoint-security.md).
- Linux:
  - the system's bubblewrap, `/usr/bin/bwrap` or `/bin/bwrap`. phiward's own sandbox (launch
    and the gateway) never uses one on `PATH` or elsewhere (`/usr/local/bin`, NixOS). A node
    without it can still be reached from a machine that can run the gateway (a Mac, or Linux
    with the system's bubblewrap and Landlock ABI 2; often your laptop):
    `phiward run --remote HOST -- CMD`;
  - `rsync`, to copy a folder with `phiward copy` on this machine (without it, only single
    files can be copied);
  - Landlock ABI 2 or newer in the kernel (Linux 5.19 or newer, with Landlock turned on). The
    gateway uses it as a second layer for its writes and refuses to run without it;
  - for `phiward launch --tool claude` before Linux 7.1: `socat`, and Claude Code's native
    build, which carries its seccomp filter; `launch` refuses to start without a filter that
    works ([launch.md](launch.md#limits-in-this-release));
  - on Ubuntu 24.04, AppArmor can block unprivileged user namespaces
    (`kernel.apparmor_restrict_unprivileged_userns`). Then bubblewrap cannot start. Change the
    setting, or add an AppArmor profile for `bwrap`. `doctor` says when this is the cause.
- Native Windows has no confinement. Use WSL 2, which is Linux.
- For Claude Code: version 2.1.295 or newer (it needs `onFailure` on hooks); 2.1.299 or newer
  for `@` mentions off (`doctor` warns below it). On Linux, Claude
  Code's own sandbox (Mode A) also needs bubblewrap and `socat`; `install` sets
  `failIfUnavailable`, so without them Claude Code stops at start instead of running commands
  unsandboxed. `doctor` checks both. Claude Code's sandbox runs the first `bwrap` and `socat`
  on its PATH, found again for each command (2.1.346 and newer runs the system's own first, when
  there is one). So no folder the agent can write may come before
  them: deactivate a project's environment (`.venv`, conda) before you start Claude Code, or the
  hook refuses every Bash call. On every platform, this holds for every entry of Claude
  Code's PATH, not only those before bwrap: start Claude Code with no project folder on PATH
  ([refusals.md](refusals.md)). The same goes for `LD_LIBRARY_PATH`, `LD_PRELOAD` and
  `LD_AUDIT`. A `bwrap`
  of your own must sit in a folder only you can write: when a group may write it
  too, the hook refuses every Bash call except gateway calls, `doctor` and `check`, and names the
  `chmod` step ([the other choice](configuration.md#shell), and what `best_effort` changes).

Without a working confinement backend, the broker refuses to run anything. It fails closed.

## 2. Install

Install a release from PyPI with `uv` (to get `uv` itself:
`curl -LsSf https://astral.sh/uv/install.sh | sh`, or `brew install uv`):

```bash
(umask 022; uv tool install --python-preference only-managed phiward==0.2.0)
```

The `umask 022` keeps the new folders writable by you alone, also where your umask is 002 (common
on a cluster): phiward's self-check refuses a folder a group may write.

Or with `pipx`:

```bash
(umask 022; pipx install phiward==0.2.0)
```

To move to a new release, install it again by its version, with the same `umask 022`. With
pipx, add `--force`: `(umask 022; pipx install --force phiward==VERSION)` (pipx skips a
package that is installed already).
`(umask 022; uv tool upgrade phiward)` upgrades only within the version the install named
(uv keeps that constraint), so after the pinned install above it changes nothing; it is for an
install without a pin. After the new release is installed:

1. Wire the agent tool again: `(cd ~ && phiward install claude --user --write)`
   ([Wire the agent tool](#4-wire-the-agent-tool)).
2. Restart the broker: `(cd ~ && phiward broker --service --write)`, or stop `phiward broker` and
   start it again ([Start the broker](#5-start-the-broker)). Until then, `phiward run` and
   `phiward copy` can fail or are refused.
3. In each repository that has phiward's git hooks, run `phiward git-hook install` again, so the
   hooks get the new text ([Git hooks](#git-hooks)).

The same release from its GitHub tag, without
PyPI: `(umask 022; uv tool install git+https://github.com/msk-access/phiward@v0.2.0)`. Pin a version or a tag;
do not install a branch. Use `uv tool` or `pipx`: they give phiward a Python folder of its own.
phiward protects the folder of the Python that runs it (the agent may not write there, or it could
change what the broker runs), so an install into a shared environment (a conda base, a project's
`.venv`) would make that whole environment read-only for the agent. They also keep the launcher at
one path across upgrades (`~/.local/share/uv/tools/phiward/bin/phiward`,
pipx's folder, for example `~/.local/share/pipx/venvs/phiward/bin/phiward`), which `phiward mcp wrap` writes into each entry; an
install whose path holds the version (phiward in a Homebrew Python's own site folder) would need
`wrap` again after each upgrade. Check the install:

```bash
phiward --help
```

### Check the release (optional)

PyPI keeps a signed statement, an attestation, for each file of a release: which repository's
GitHub workflow published it. This command checks the statement and the file's hash:

```bash
uvx pypi-attestations verify pypi --repository https://github.com/msk-access/phiward pypi:phiward-0.2.0-py3-none-any.whl
```

It prints `OK: phiward-0.2.0-py3-none-any.whl`. When the file came from another repository it
prints `Verification failed` and the repository's name: do not install that release, and
[report it](https://github.com/msk-access/phiward/security).

- **What it shows:** the file on PyPI is the one this repository's workflow published.
- **What it does not show:** that the code is safe, or that the copy already on your machine is that
  file. `uv` and `pipx` do not check attestations when they install.

**What is not signed:**

| Part | How you can check it |
|---|---|
| the Claude Code plugin (Claude Code takes it from GitHub, at the tag you name) | read it: `plugin/` in the repository, at that tag |
| git tags and GitHub releases | they are not signed; compare the tag's commit on GitHub |
| the installed code on your machine | `phiward doctor` compares it with phiward's install record, which another program running as you could change too |

The programs setup downloads (micromamba, and through it bubblewrap and socat) are not signed by
phiward either: it refuses each one whose sha256 is not the one it pins.

## 3. The user config: `phiward setup`

`setup` first asks how you will use phiward:

1. **Real patient data** (the default): you give your protected folders; it suggests a results
   folder inside the first one (the one write place, so no `--write-to` is needed), sets the
   program list to the `@genomics` programs it finds (below) plus an optional folder of your
   own scripts, gives gateway
   commands no network, asks whether shell commands may reach only hosts you list (`[network]`;
   yes is suggested; with yes, `git push` and `pip install` fail until you list their hosts),
   and asks about HPC.
2. **Made-up data**: your folders and a results folder; any program may run. A program list you
   already have (`[broker] commands`, even an empty one) stays as it is.

Every profile also asks which rules mask subject and sample identifiers ([Question
8](#question-8-subject-and-sample-identifiers-sanitize)).
3. **Every setting**: the [questions below](#question-1-protected-roots), one by one.

`phiward setup --from team.toml` starts from a team template (a config file with shared
settings); its settings fill in what your config does not have, and lists are joined with
yours. A template may set only shared settings: the program list (by name or `@` list, not by
path), built-in packs, HPC host names and the programs allowed there, cluster folders to mask,
patterns, and limits (only lower than the defaults). It may never set a write place, the
network, a copy remote, an ssh config, names files, pack files or environment. One kept in a
project (a folder with `.git`, `.claude` or `.phiward.toml` above it) is refused. `setup`
shows every setting in it and asks before it uses them. At the end `setup` writes the
file after your yes, makes the results folder and phiward's ssh config, approves the programs,
wires Claude Code, and installs or restarts the broker service (each with a yes; see
[the end of the dialogue](#the-end-of-the-dialogue)).

The user config holds the facts of your machine: which folders are protected, and what gateway
commands may do. Once step 4 is done, the agent's shell cannot write it, and the hook refuses
the agent's file tools for its usual spelling (not for every spelling: [known gap
2](threat-model.md#gaps-of-the-hook-alone)). Write it with:

```bash
phiward setup
```

setup goes through 5 steps, each under a header (`Step 2 of 5 · Config`): Machine (its checks run
on Linux; elsewhere it says there is nothing to check), Config, Wiring, Broker, and a Summary. Each step says what it changes before it does, with one
exception in step 1 (below). Each answer is checked as phiward checks the file later; a refused
answer is asked again, with the reason. Answers are typed lines, as before: Enter takes the
default in capitals.

What is written when: in step 1, first, without a question, the folder of `claude` and the
folders above it in your home folder lose group and other write, if they had it; setup names
them in one line. Then `~/claude-env`, micromamba and the PATH line, each after its yes;
the config after your yes at the end of step 2; the wiring and the broker service in steps 3
and 4. When you stop setup (Ctrl-C, or the end of input), it lists every write it made so far,
and writes nothing more. So does an answer that ends setup early (no to the config write, or to
a team template): it lists what this run wrote before, or says nothing was written. Colour and symbols (✓ – ✗) appear only on a terminal with a UTF-8 locale
(`LC_ALL`, `LC_CTYPE` or `LANG`); with `NO_COLOR` set, `TERM=dumb`, or output that is not a
terminal, setup prints plain ASCII words (`ok`, `-`, `FAIL`). Text is wrapped to 80 columns.

It writes `~/.config/phiward/config.toml` (or the file that `$PHIWARD_CONFIG` names;
see [configuration.md](configuration.md#where-the-files-are)) with mode 0600, and keeps the old
file as `config.toml.bak` (each run replaces the `.bak` file, so copy it away if you want to
keep an older one). It writes only over the file it showed you the changes of: when another
program or another `setup` wrote it meanwhile, it writes nothing and says to run it again. The
same holds for `phiward pin` and this node's pins file.

Once a config exists, `setup` is yours only: it refuses to run without a terminal, and the hook
refuses it as an agent command. These two checks are a convenience, not a boundary: a program can
fake a terminal. What stops an agent is that Claude Code's sandbox (or `launch`) denies writes
to the config, `~/.phiward` and the service file. If an agent shows you `phiward setup` as a command to approve,
refuse it.

### What works on this machine (Linux)

On Linux, setup's first screen says what works here before it asks anything:

- **Mode A, the shell sandbox:** yes, no or unknown. phiward runs the `bwrap` Claude Code's
  sandbox would run (only after it passes the hook's check of that `bwrap`), and tests whether
  it can hide a socket, on a socket phiward makes for it in a private folder: the sandbox's
  lists hold the Docker and Kerberos KCM sockets. "No" means Claude Code's sandbox would fail
  each Bash command where one of them exists, and `install claude --write` refuses here.
  Claude Code 2.1.346 and newer runs the system's `bwrap` when there is one, an older one the
  first on PATH, so phiward reads `claude --version` where the two differ. When it cannot, and
  the two give different answers, the row says "unknown".
  phiward never reads the version: some RHEL 8 builds that say 0.4.0 hide a socket, others do
  not.
- **socat:** yes or no: is there a `socat` on the PATH Mode A's row reads (the `env.PATH` of
  Claude Code's settings, else setup's own; absolute folders only)? Claude Code's sandbox needs
  it, and with `failIfUnavailable` it does not start without it. "Unknown" when the managed
  settings name one (`sandbox.socatPath`): phiward does not check that file. Its "no" step
  follows Mode A's answer. (`doctor`'s socat warning looks on its own PATH instead, in the
  folders the agent cannot write.)
- **The gateway (`run`, `copy`):** yes or no, from the same test `doctor`'s confinement line
  runs. "Unknown" when that test did not finish (a timeout, an error).
- **Mode B (`launch`):** what `phiward launch` refuses on this machine, in any project: an
  architecture with no seccomp filter (only x86_64 and aarch64 have one), no system `bwrap`,
  user network namespaces turned off. It is "unknown" when the gateway's test of the same
  `bwrap` did not pass (launch runs no `bwrap` before its start). Below Landlock ABI 9 it says
  launch runs in the inner mode: for Claude Code, launch relies on Claude Code's own sandbox to
  block unix sockets and refuses at its start when it does not; other tools get no unix sockets.
- **Your launchers:** phiward's own files, checked as `launch` and every wrapped MCP server
  check them at their start (the self-check). When a group may write them inside your home
  folder, the wiring in step 3 of setup fixes it when it succeeds, and setup says so
  before it asks. After the wiring, setup checks again and names what is left. `chmod`
  cannot undo a change a group member already made; reinstalling phiward is the clean way.
- **The folder of `claude`:** right after these rows, setup makes the `PATH` folder that holds
  `claude` (`~/.local/bin` for the native build) and the folders above it inside your home
  folder writable by you alone, and says so in one line: `made ~/.local/bin and ~/.local
  writable by you alone (others in group G could change claude)`. phiward reads `claude
  --version` only from a folder no other account can write; without it, the wiring leaves out
  the protected patterns. It never changes your home folder, another account's folder or a
  link, and never a folder of the project or one the agent may write; it names what is still in
  the way. `install claude --user --write` does the same before it reads the version.

Each "no" or "unknown" names the next step.

When the gateway cannot run on this machine (no confinement backend, or a kernel with no
Landlock), setup skips its questions and says so: the results
folder and write places, the programs, the gateway's network, the copy remotes, the HPC
questions, and the approval of new programs. Your config keeps what it has. It still asks how
you use phiward and your protected folders: the guards use them on this machine too. A config with no
program list still gets the `@genomics` programs setup finds, with choice 1 or 3: no list means
any program, and another node that shares this home folder may run the gateway. (Choice 2,
made-up data, lists none on purpose.) A skip never adds a grant. Another "no" (one you may
fix here, such as user namespaces blocked by AppArmor) and "unknown" never skip a question; doctor
uses the same rule.

Once protected paths are set up, `doctor` shows the Mode A row too. The session note shows it
when Claude Code's settings hide a socket that exists here and Mode A is not "yes", at each session start
(also after a resume, a clear or a compact).

### Setup can fix Mode A (Linux, no admin rights)

When Mode A is "no" because the bubblewrap here cannot hide a socket (bubblewrap builds
before 0.4.0-3.el8_10 on RHEL 8; RHEL 9.0-9.6's 0.4.1 is not measured, and phiward checks the
machine itself), or there is no `bwrap`, setup asks
"Fix it now?" on x86_64. (The admins' `dnf update bubblewrap` fixes it for every user.) On
other machines setup makes no env, and neither does it where Claude Code 2.1.346 or newer finds
an old system bubblewrap: it would run that one, not the env's. There setup offers `[shell]
old_bubblewrap` ([hpc.md](hpc.md#claude-code-on-the-login-node)), after "Add socat now?" when
socat is missing. On aarch64 the row's step names `[shell] old_bubblewrap`,
`phiward run --remote` and the admins' update; elsewhere only the last two. The env it makes holds socat too. When Mode A
is "yes" and only `socat` is missing, setup asks "Add socat now?" instead: the same steps, but
the env holds only `socat`, and your bubblewrap stays the one Claude Code runs. Both questions
default to **Yes**: Enter downloads what is missing and makes the env. After your yes:

1. It makes `~/claude-env` with bubblewrap 0.13.1 and socat 1.8.1.3 from conda-forge: up to 15 MB
   to download (micromamba, 7 MB, when it is not there yet; the packages, about 7 MB), a minute
   or two (29 s on a RHEL 8 compute node with micromamba there). A line shows the time while it
   runs. Their bin folder for Claude Code is `~/claude-env/sandbox-bin`:
   it holds only `bwrap` and `socat` (only `socat` after "Add socat now?").
2. It asks to add one line to your shell's start file (`.bashrc`, `.zshrc`, or `.tcshrc` /
   `.cshrc`) that puts `~/claude-env/sandbox-bin` first on PATH. The default is **Yes**: Enter
   edits the start file. setup picks the file by your login shell (`$SHELL`) and names it. If you
   work in another shell (for example zsh, started from `.bashrc`), add the two lines to that
   shell's start file too: setup does not read start files to find it.
   It never creates a start file. It does not write one that is a link, has a second name (a
   hard link), is not yours, or that someone else can change (group- or world-writable, or in
   such a folder): then it names the file and the reason, and prints the two lines for you. When
   the line goes into `.bashrc` and your login file (the first of `.bash_profile`,
   `.bash_login`, `.profile`) does not read `.bashrc`, it says so: a login shell then does not
   get the PATH.
   A line that is already there is found, read only (a hard link is fine for a read), and setup
   says so. It counts only in a file nobody else can change.
3. Open a new shell before you start Claude Code.

It runs micromamba from `~/.phiward/tools/micromamba`. When that is missing (or is not the pinned
one), setup downloads it under the same yes, from its conda-forge package, with the standard
library: into a new file in a fresh folder of its own, with a 30 s timeout for each read, a
10-minute limit on the file's data and a 64 MB cap. (A server that sends the HTTP framing a byte
at a time can keep it waiting past that limit; Ctrl-C stops it, and the sha256 still decides.)
Only when the package's sha256 is the pinned one does setup take micromamba from it (that one
file, nothing else), and only when that file's own sha256 is the pinned one does it make it
runnable and move it into place; it never writes through a link. When the download fails (no
internet, a proxy, a Python with no `bz2` module), setup prints the three commands that fetch it
(`mkdir`, `curl` into `tar`, which needs the `bzip2` program, and `chmod`) and the bundle's
way. phiward pins micromamba's sha256 and each package's sha256. micromamba first only downloads the packages;
setup checks each one, and only then makes the env from them, offline, with no install
scripts. Run setup from a shell whose `HOME` is your own home folder: otherwise it makes
nothing ([When HOME is not your home folder](#when-home-is-not-your-home-folder)). If the
network or the proxy fails, setup names the error and the other ways: run the agent on your
laptop and use `phiward run --remote`, or, on a node with no internet, the bundle: make it on a
machine with internet and carry it over ([hpc.md](hpc.md#no-internet-on-the-node-the-bundle)).

A socat-only env does not become a full one: when Mode A later needs the newer bubblewrap (a
home folder shared with a node whose bubblewrap cannot hide a socket), setup, or
`phiward setup --bubblewrap-from`, asks you to move it aside first
(`mv ~/claude-env ~/claude-env.old`).

setup writes a record of every file it made, in `~/.config/phiward`. Each env has its own
record, named by its contents (`claude-env.<sha256>.sha256`); whenever setup finds or places
its env, it keeps only that env's record, and the records of envs another setup run is still
moving in (from its work folder in `~/.phiward/claude-env-new`, while that folder is less than
two hours old; setup never reads that folder when another account can change it or it is
reached through a link, and asks for its `chmod go-w`, or that you move the link aside). When
two setups overlap and `~/claude-env` then holds the other one's env, setup keeps it and its
record and says to run `phiward setup` again; that run takes it as setup's (when that env was
made for socat only and this run needs bubblewrap, setup asks you to move it aside). When the
overlap removed the record of the env setup just moved in, setup writes it again; when it
cannot (a full disk), it names the cause, then asks you to move the env aside, as it has no
record. When the mode of the record of `~/claude-env` keeps setup from reading it, setup names
the file and gives its `chmod 600`, not the `mv` of the env. It never writes over a
`~/claude-env` with something in it that it did not make, or one that changed since: it asks
you to move it aside
(`mv ~/claude-env ~/claude-env.old`). An empty folder at `~/claude-env` holds nothing, so setup
moves its env over it. If you stop setup (Ctrl-C), or it is killed, at any point, run
`phiward setup` again: it needs no other step. A killed setup leaves its work folder in
`~/.phiward/claude-env-new`; remove it when no setup runs
(`rm -rf ~/.phiward/claude-env-new/tmp*`). When `~/claude-env` is an empty, read-only
file, Claude Code's sandbox left it there: close every Claude Code session, then remove it
(`rm ~/claude-env`). setup does not remove it itself, since a running sandbox may still use it.

The wiring protects `~/claude-env` like phiward's own files: Claude Code's sandbox and file
tools cannot write it, also before setup makes it. It protects Claude Code's own install
(`~/.local/share/claude` and the `~/.local/bin/claude` link) the same way. Claude Code
updates itself from its own process, outside the sandbox, so its automatic updates still work;
run `claude update` in your own terminal, not through the agent.

When a group may write your own bubblewrap folder (its folder, `bin/`, `lib/`, a library in `lib/` or
`lib64/`, or the file: a umask of 002 does this), the hook refuses it, and setup shows one screen with three choices:

1. make `~/claude-env` with a bubblewrap only you can write (the default; the clean way);
2. `chmod -R go-w` on the folder now (`chmod` cannot undo a change a group member already
   made);
3. accept it: setup adds `"GROUP:FOLDER"` to `[shell] group_writable_ok` in your config, for
   each group the check names ([configuration.md](configuration.md#shell)); doctor then warns
   that a member of that group could change the bubblewrap that confines your shell. Only
   items you own can be accepted: when root owns one of them, setup does not offer this.

setup makes `~/claude-env` on x86_64 only; elsewhere the screen has no 1. When the env cannot
be made from this screen, the screen comes again without it. Without 1, Enter means none: setup
changes nothing you did not choose. After 3, setup runs that bubblewrap only once you have
confirmed the config write: it makes no other offer before the write, then checks Mode A with
the acceptance counted, and wires Claude Code only when Mode A is not "no". When Mode A is
"no", run `phiward setup` again: it counts the acceptance in your config and offers the other
fixes. When you do not confirm the write, the acceptance is dropped and nothing runs that
bubblewrap.

When ~/claude-env is declined, cannot be made or would not help (Claude Code 2.1.346 or newer
with an old system bubblewrap), but not when it is made and only the PATH line is declined, and the bubblewrap here cannot hide a socket
(never when there is no `bwrap`), setup offers the last resort, `[shell] old_bubblewrap`
([configuration.md](configuration.md#shell)), default No. When the download failed on x86_64,
it first says to run `phiward setup` on a node with internet that shares this home folder.
setup makes `~/claude-env` on x86_64 only. On a node
whose bubblewrap hides a socket, while the key is on, setup offers to remove it (default No:
another node of this home may still need it). setup writes these keys with your config, in the
difference it shows before the write, and before it wires Claude Code; with old_bubblewrap on,
Mode A's "no" no longer stops the wiring.

After each fix that ran, setup checks Mode A and socat again and shows the two rows. After
`~/claude-env` is made, it checks with `~/claude-env/sandbox-bin` first on PATH, so the rows test
the new env. When the PATH line is not in your
start file (you said no, or setup could not write it), setup says the line is still to be added.
It then judges the wiring by the PATH as it is now: Mode A stays "no" and setup does not wire
until a new shell has the line.

When you run setup again and `~/claude-env` is there (setup's record matches) with the PATH line
in your start file, setup checks with the PATH a new shell has and says so. The line counts only
when setup can read it in a file nobody else can change. A second problem is
then offered in the same run: for example the `chmod` after the env, or socat after the
`chmod`. Each offer comes at most once; a no, or a fix that fails, ends the offers. An
acceptance (choice 3 of the group screen) also ends them: its check runs that bubblewrap, so it
comes only after the write. Then old_bubblewrap is not offered in that run either; the next
run of `phiward setup` offers it, and the env, when they fit. A "Keep your config as it is"
after an acceptance wires Claude Code only when that check does not say "no".

### When HOME is not your home folder

phiward reads two homes: `HOME`, and your account's home folder from the password database.
Most of the time they are the same folder. When `HOME` points elsewhere (a scratch folder on a
cluster, a test):

- The user config and Claude Code's settings are found and written under `HOME`.
- setup makes `~/claude-env` only in your account's home folder. With another `HOME` it makes
  nothing there and says "HOME ... is not your account's home folder". Its Machine checks read
  your account's start file and `~/claude-env`.
- The PATH line names `$HOME/claude-env/sandbox-bin`, and a new shell reads its start files from
  `HOME`. So with another `HOME`, a shell does not get your account's `sandbox-bin`. doctor says
  so, and setup's last line and doctor's step name a shell whose `HOME` is your account's home
  folder.
- The wiring denies writes to `.phiward`, `~/claude-env` and Claude Code's own install under
  both folders (user settings only).
- `phiward launch` and phiward's self-check read your account's home folder.
  `phiward pseudonymize` refuses to run.

Run setup, doctor and Claude Code from a shell whose `HOME` is your account's home folder.

### When Mode A is still "no", setup does not wire

When you say no to every fix (or a fix fails) and Mode A is still "no", setup does not wire
Claude Code: wired, every shell command of a Claude Code session would stop. A wiring from
before stays as it is, with the same problem. Setup says so once, with the choices left: the
row's step (the fix, or a newer bubblewrap), or run the agent on another machine and use
`phiward run --remote` to reach this one. When the env is there and Mode A is still "no", the
step is to put `~/claude-env/sandbox-bin` first on the PATH Claude Code runs with (your shell's
start file, and `env.PATH` in Claude Code's settings if they set one), open a new shell and run
setup again. (Not where Claude Code runs the system's bubblewrap: there it is the row's step.)
Once Mode A works, run setup again. "Unknown" wires as before.

### Run setup again: only fix this machine (Linux)

When a user config exists and a fix ran in this run, or Claude Code's user wiring is out of date
for your config (what `phiward install claude --user --write` would write in your user settings
differs from what they hold: a new root, say, or an upgrade that changed what install writes),
setup asks once, right after the first screen and
its offers: **"Keep your config as it is; only fix this machine?"** (default
Yes). A re-run to change your config, with nothing to fix and the wiring up to date, does not
ask: you get every question, so Enter never keeps a config you meant to change.

- **Yes:** setup asks no config question and writes no file of its own: no config (except the
  `[shell]` keys of this run's offers, above, which it shows and writes after a yes), no ssh
  file, no pins, no approval of programs. Then the Wiring step shows the change and asks, as on a
  first run (unless Mode A is "no", above), and setup prints the next steps. It does not
  ask about the broker: your config did not change. The next steps name the broker's restart,
  which a running broker needs after an upgrade.
- **No:** every question, as on a first run (it starts from your current file).

Setup asks only when, in addition, the config loads with no problem and lists programs
(`[broker] commands`), you gave no `--from` template, and no old key has to be dropped from the
file, and Mode A is not "no" with nothing fixed (setup would not wire, so a yes would do
nothing); otherwise, and when a check cannot tell (a settings file that cannot be read), you get
every question. (A config with no program list, such as the one
`setup --first-run` writes, gets every question: choose 1 there to add the list.) This is the
short way after an upgrade: on a node with an old bubblewrap it is four questions ("Fix it
now?", the PATH line, this one, and the wiring's).

### The guided first run

**We recommend that you run `phiward setup` yourself**, as above. The guided setup
(`/phiward:setup`) recommends it too, and gives you the commands.

It can also let the agent write the first config: `phiward setup --first-run --root PATH
[--root PATH ...] [--remote host:/path ...]`, with the paths that you type in chat. This works
only while no config exists. It writes protected roots and copy remotes only (each remote's
folder also as a `[remote] root`, so a push can land there), never a grant (no write places, no
network). It refuses a `PHIWARD_CONFIG`, `PHIWARD_SPOOL` or `XDG_*` override
without a terminal.

**When to use it, and what you trust.** Before your config exists, nothing protects the agent's
choices: you trust the agent, in that session, to write exactly what you said, and to install
the broker service and the wiring as they should be. Use it only in a **new** session that has
not read web pages, other people's files or repositories you do not know. Then check what it
wrote: `phiward doctor --show-paths`, in your own Terminal, lists the roots. These limits hold on both
paths:
- a root that is your home folder or above it, in a dot-folder of your home folder, in
  `~/Library` or in a `PATH` folder stays protected, but gateway commands cannot write in it
  (your own tools load code from there);
- a copy remote must name a work folder: not `/`, a folder just below it, a home folder, or a
  dot-folder;
- the broker service skips `PATH` folders inside a project, and folders the agent's sandbox may write
  (a temp folder, also inside your home folder, the spool, an allowWrite folder of your own or
  the managed settings).

The agent-run setup takes `KRB5CCNAME` and the other Kerberos variables from its session, as
your own shell names them. If your ticket cache is in a place other than the default ones, run
the setup yourself.

### Question 1: protected roots

Folders that hold protected data. Give each one as an absolute path or with `~/`, one per line,
and an empty line to end the list.

- Give the folder that holds the data, not a folder above it. A root cannot be `/`, your home
  folder, or a folder above your home folder (the agent could not work at all). `setup` refuses
  these; the loader refuses only `/`, so take care when you edit the file by hand.
- A root cannot hold a phiward file or folder (for example `~/.config`, which holds the
  user config). `setup` refuses such a root.
- Each root must exist; `setup` refuses a missing one. Claude Code's sandbox hides a root only
  when it exists as a command starts.
- Prefer the real path. A root reached through a link is protected, but gateway commands cannot
  write to it (`doctor` says so).
- Keep protected data outside the git repositories that the agent works in. The `.git` folder of
  a work tree that holds a root is protected too, so the agent cannot use git there.

### Question 2: protected patterns (optional)

Glob patterns, such as `/data/runs/*/panel`, for protected places that are spread out. `*` is the
only wildcard, and only printable ASCII is accepted (see
[configuration.md](configuration.md#protected_paths)). Prefer roots: Claude Code's sandbox cannot take patterns, so
on Linux its shell does not count as confined while patterns are set, and the hook then refuses
shell commands other than gateway calls (see [configuration.md](configuration.md#shell)). The
gateway and `phiward launch` still enforce patterns.

### Question 3: write places (`[broker] write_to`)

Folders where `phiward run --write-to DIR` may write. DIR must be one of these folders or a
folder inside one. Use this for result folders, for example `~/projects/study-a/results`.

- Each folder must exist, and you must give its real path (no link on the way). It must not
  hold a `.claude` folder: choose a results folder, not a project folder. (A `.claude` folder
  made there later makes phiward skip the entry.) `setup` shows
  the real path when you give a link.
- A write place cannot be `/`, your home folder or above it, in a dot-folder of your home folder
  (`~/.ssh`, `~/.config`), in `~/Library` or a `PATH` folder (your home folder on `PATH` puts
  every folder in it there; an empty, relative or `..` `PATH` entry refuses every place), above
  a protected root, in a derived protected folder or a pattern match, hold a names or pack file of the config, or hold
  or be inside a phiward file or folder. It **may** sit inside a protected root: what is written
  there stays protected.
- Gateway commands write only in their own scratch folder and in these places: protected roots
  are read only for them. So a workflow that writes results next to protected data needs a write
  place inside that root, for example `~/data/patients/derived`.
- Each write place gives code that the agent chooses a place to put what it read. To keep the
  gateway as closed as possible, keep this list short.

### Question 4: programs (`[broker] commands`)

The programs gateway commands may run. In the config, no list means any program: then code the
agent writes can run on protected data. So setup never writes that: with choice 3, an empty
answer gets the `@genomics` programs setup finds, as choice 1 does (below). (A `commands = []`
you wrote by hand allows no program; "Keep your config as it is" keeps it, and choice 3's
empty answer replaces it with the `@genomics` programs.) List them:
`@genomics` or `@counts` (built-in lists), program names, your own scripts by full path, or a
folder of your scripts as a path ending in `/`. Interpreters and shells (`python3`, `bash`) run any code: list your scripts instead.
Choice 1 sets the `@genomics` programs and asks for a folder of your own scripts; how a script
gets there is in [daily-use.md](daily-use.md#run-a-script-the-agent-wrote).

Choice 1 (and choice 3 with an empty answer) looks up each `@genomics` program on the running
broker's PATH, or with no broker running, on your PATH as the broker searches it (no folder that another account or the agent
can write, none inside a project). It keeps the programs it finds, and says in one line which
it left out: the broker does not run those until you install them where it finds them, add
their names to `[broker] commands` and run `phiward pin`. When it finds every one, it writes `@genomics`. When
it finds none, it still writes `@genomics` (an empty list would allow any program) and says the
step: install them, or activate their environment where the broker starts, then run `phiward
doctor`. A config that already has a program list keeps it. With no broker running, run setup
from a Terminal where your tools are found (for example after `conda activate`).

### Question 5: network for gateway commands (`[broker] net`)

With yes, `phiward run --net` gets the network. Code that reads protected data could then
send it anywhere. The default and the recommendation is no. `phiward copy` to a configured
remote gets the network for that copy without this setting.

### Question 6: copy remotes (`[copy] remotes`)

Places on other machines that `phiward copy` may copy to or from, as `host:/absolute/prefix`
(through your shared SSH connection: [hpc.md](hpc.md)). For example `cluster:/data/work/study-a`. Leave the list empty if you do not
copy to another machine. Each remote is a place where protected data may go.

A remote copy does not read `~/.ssh/config` (the agent may be able to write it). It reads
phiward's own ssh config (`[copy] ssh_config`), which the HPC questions below write for you; or
write a small one yourself and set `[copy] ssh_config` by hand
([configuration.md](configuration.md#copy)).

### Question 7: network for shell commands (`[network]`)

With yes, the shell commands an agent runs in Claude Code reach only the hosts you list (Claude
Code's own sandbox enforces it). Commands that need the network fail until their hosts are
listed: `git push` needs `github.com` (or your git server), `pip install` needs `*.pypi.org`
and `files.pythonhosted.org`. Claude Code itself, WebFetch and MCP servers are not limited by
it. Each listed host is a way out, so list few. Choice 1 asks this too, with yes suggested.

### Question 8: subject and sample identifiers (`[sanitize]`)

The gateway masks the names of files and folders under your protected roots, and the `genomics`
pack masks sequence file names, read names and loci. A patient, sample or donor ID inside a
file, or in a name outside the roots, is masked only by a rule for its form. Choose:

1. Your data holds no such IDs beyond the names under the roots: setup records
   `subjects = "none"`. This is never the default: type 1 each time.
2. The `msk` pack: one institution's forms. It is an example; copy it for another institution.
3. Your own rules, one per line (`[sanitize] patterns`), each checked as you type it.

With nothing to keep (a first run, or a re-run over a `none` record), Enter leaves it for
later: setup records nothing here (it removes a `none` record; type 1 to keep it), and
`phiward doctor` warns once you have protected roots. With a pack or your own rules set, Enter
keeps them. Every profile asks this (in choice 3 it is numbered 8). Setup keeps `genomics` in any pack
list it writes, also on a re-run over a list you wrote without it. Until one of these is set,
`phiward doctor` warns.

### The HPC questions

Choices 1 and 3 then ask whether you work with an HPC cluster. With yes, they ask for its short
name, its login host, your user name and work folder there, and the cluster folders to mask.
`setup` adds the work folder to the copy remotes, writes phiward's ssh config and prints the
lines to add to your own `~/.ssh/config` ([hpc.md](hpc.md#one-time-setup)).
Without a system ssh client (`ssh` in `/usr/bin`, `/bin`, `/usr/sbin` or `/sbin`; phiward uses
no other), `setup` says so: it cannot check
where ssh sends the short name, and phiward cannot reach the cluster. Install the OpenSSH
client with the system's package manager, then run `setup` again.

When phiward's ssh config is already there, `setup` asks ssh where it sends the short name
(`ssh -G`, no network); the defaults of the questions come from there too. When the host or user
differs from your answers, it says so. For its own file (`ssh_config` next to the user config)
it asks to put your answers first in the file, followed by `Host *`, so options at the top of
the old file still apply to every host. The changed file goes in place only once ssh reads your
answers from it, and only if no one changed the file since `setup` read it; it keeps the old
file in `.bak`. A file you chose yourself is never changed: `setup` prints the lines to put first
in it, with the same `Host *` line. It checks a file you chose also when the short name is set
only by `Host *` or an `Include`. When the short name goes to another account than your answers,
or ssh cannot say which account it went to (no system ssh, or `ssh -G` with phiward's ssh config
fails), `setup` asks whether to keep the copy remotes set for it (default no). Copy remotes set
before phiward had an ssh config (`setup --first-run --remote`) were set for the short name
only: `setup` names them and asks whether to keep them (default yes). In each case the
`[remote] roots` stay, so their paths are still masked. Close a shared connection that is still
open: it keeps the old account. A socket named with `%C`, `%h` or `%r` has the old account's
name, so close it by that socket (`ssh -S OLD-SOCKET -O exit NAME`; `ls ~/.ssh` shows it).

The cluster folders are written as `NAME:/path` in `[remote] roots`: they apply to that cluster
only ([hpc.md](hpc.md#remote-roots-and-hosts)). When you add a second cluster and the roots name
none, `setup` offers to tie them to the first one.

### The end of the dialogue

1. `setup` shows the whole new file and the difference from the old one, and asks whether to
   write it. The default is **No**. After a no it names the next step: with no protected root,
   run `(cd ~ && phiward setup)` again once you know the folder that holds protected data; else,
   run it again to write the file. It exits with status 1.
   After a yes it makes the results folder first, then checks it again. When something else made
   that folder after your answer, or a link now sits on its path, `setup` refuses, writes no
   config, names the folder and exits with status 3: check the folder above it, then run
   `(cd ~ && phiward setup)` again.
2. It pins the derived folders ([step 6](#6-pin-the-derived-folders)).
3. When a program is new or changed, it lists the programs of `[broker] commands` as they are
   now, each with its path, and the count ("N found, M not installed here"). Then it asks
   **"Approve these N program(s) as they are now?"** The broker runs only approved programs.
   It approves the content it showed you, not a later read: a program that changes after the
   list is shown stays unapproved.
   - The default is **Yes** on a first run (nothing approved before) with nothing marked.
   - The default is **No** when you approved programs before, when a program is marked
     `(changed)`, or when a program in your home folder shadows a system program of the same
     name (marked `(shadows /usr/bin/NAME)`). Read those lines before you say yes.
   - With No, the broker refuses every gateway request while a listed program is not approved,
     until you run `phiward pin` and restart it.
   - A program not installed here is approved when you run `phiward pin` from a terminal where
     it is found.
4. Step 3, the Wiring, shows what it would change in your user settings, in a few lines,
   before it writes anything:

   ```
   ~/.claude/settings.json
   + 4 hooks (PostToolUse, PreToolUse, SessionStart, UserPromptSubmit)
   + 14 deny rules
   + 22 sandbox paths (denyRead, denyWrite, allowWrite)
   ~ sandbox: enabled on, failIfUnavailable on, allowUnsandboxedCommands off
   ~ includeGitInstructions off: Claude Code sends no git status at the start
   ~ respondToBashCommands off: after a `!` command of yours, Claude waits for your prompt
   ~ env: CLAUDE_CODE_SHELL set, CLAUDE_CODE_DISABLE_FILE_MENTIONS set, CLAUDE_CODE_SHELL_PREFIX set
   ! env.CLAUDE_CODE_SHELL was 'zsh'; it becomes '/bin/bash' (the hook reads commands as bash)
   It also writes the file for `claude --settings`, phiward's state folders, and a small plugin that masks the errors of MCP servers (skills/phiward-errors).
   Write these changes? (? shows the full diff) [y/N]
   ```

   A `!` line is a value of your own that the wiring replaces or removes (or a note on the
   protected patterns it leaves out of the sandbox). When the file already has the wiring, setup
   says so and still asks, since the `--settings` file and the state folders come with the yes. `?` shows the whole change as a
   diff, and the notes. The default is **No**: Enter writes nothing; type `y` to write. When a
   change has no line of its own, or your file names a key twice, setup shows the whole diff
   before the question. If the file changes after setup shows it (another program writes it),
   setup writes nothing and shows the new change again.
5. It asks whether to start the broker at every login, or restart it (step 4). Where your login
   has no service manager (no `systemctl --user`, as on many HPC login nodes), it asks nothing
   and says in one line to run `phiward broker` in a terminal of its own; the summary marks the
   step skipped.
6. Step 5, the summary: each step done (✓, `ok`), skipped (–, `-`) or failed (✗, `FAIL`), with
   its next step; then `phiward doctor` in a project folder; and last, a shell that reads your
   start file (the PATH line and your new settings): `Next: exec $SHELL -l`, or
   `Next: exec bash -i` when that file is `.bashrc`. A bash login shell reads `.bashrc` only
   when bash's login file (`.bash_profile`, `.bash_login` or `.profile`) reads it; when it does
   not, setup says so first. With no `SHELL` set, the line is `Next: open a new terminal`.

`setup` keeps the other sections of an existing file (`[git]`, `unresolved`) and the other
`[sanitize]` keys; it writes `[sanitize] subjects`, `packs` or `patterns` from Question 8. It
does not keep comments; the `.bak` file of this run has them. To set those other keys, edit the file by hand; see
[configuration.md](configuration.md).

## 4. Wire the agent tool

There are two modes ([modes.md](modes.md)). **Mode A**, a normal Claude Code session (the
desktop app, an IDE, a terminal), is what this section wires; it is the usual way for day-to-day
work. **Mode B**, `phiward launch --tool claude`, runs the whole tool inside phiward's kernel
profile and needs no wiring ([launch.md](launch.md)).

Wire your **user** settings, so every session in every folder is protected. Project wiring alone
protects only sessions opened in that folder. The Claude Code plugin
([plugins.md](plugins.md)) can add the skill, the commands and a second check; keep these user
hooks with it. `--no-hooks` writes only the sandbox and permission
settings (for a project whose contributors have user wiring).

### Claude Code

`setup` offers to do this. To do it yourself, first look at what will change:

```bash
(cd ~ && phiward install claude --user)
```

This prints a few `//` comment lines and then the JSON block for `~/.claude/settings.json` (a
long one: it lists every protected path and credential twice, as sandbox entries and as
permission rules). It writes nothing. Then merge it:

```bash
(cd ~ && phiward install claude --user --write)
```

It shows a diff and asks for your yes. It keeps your file from before phiward as a backup
(`settings.json.phiward.bak`). A later install does not replace that backup with a file that
holds phiward entries. When you install again after you removed phiward, the file you have then
becomes the backup, and a different older one moves to `settings.json.phiward.bak.1` (or the next
free number). The line `install: wrote ...` says which of these happened.
`--project` writes the project's `.claude/settings.json` with only what is the same for every
contributor (it can be committed) and puts the personal part into `.claude/settings.local.json`
(do not commit it).

Notes:

- Run `setup` and `broker --service` from your home folder (`cd ~`). They take the folder they
  run in for a project, and leave its `PATH` folders (a `.venv/bin`) out of the broker's `PATH`.
  `install --user` reads only your user config, wherever it runs; `install --project` also reads
  the project's `.phiward.toml`.
- `install --user` writes `settings.json` where Claude Code reads it: in `$CLAUDE_CONFIG_DIR`
  when you set that variable (an absolute path: phiward refuses a relative one), else in
  `~/.claude` (the file `doctor` reads too). It also writes the `settings.json` of `~/.claude`
  and of each other Claude Code profile phiward recorded, when the folder exists, only you can
  write it, it is not right inside a temporary folder and it is not another `HOME`'s
  `~/.claude`: each profile's sessions hide the token files of all of them (docs/configuration.md). `phiward setup` writes them with the same
  yes. It names each profile it skips (also one whose `settings.json` is a link, is not a JSON
  object, or changed after setup showed it): that profile's sessions do not get this protection
  until you mend it and run install again.
- `install --write` writes a file only while it holds what was read: when another program writes
  it meanwhile (while the question waits), nothing is written there; run install again. This
  covers edits made while install waits, not a write in the short moment between its last check
  and the replacement.
- `install` never removes a root. When you remove a root from the config, remove it from
  `denyRead` and `denyWrite` by hand.
- Without a terminal, `install --write` refuses unless `--yes` is given. The guided first run
  gives `--yes`, before your config exists. After that, do not give `--yes` to an agent: read
  the diff yourself.

The block has six parts.

1. One `PreToolUse` hook entry with the matcher `*` (every tool). It sets `"onFailure": "block"`: without it, Claude
   Code lets a tool call go on when the hook fails. The hook runs from files in phiward's
   package, with no inline code (Claude Code's exec form, `command` and `args`):
   `"command": "<package>/phiward/data/clean-exec.sh"`,
   `"args": ["/path/to/python", "-I", "-m", "phiward", "hook", "claude"]`. The script unsets
   every `PYTHON*`, `LD_*` and `DYLD_*` variable (a project's settings could set them to load
   other code; the list is `clean-env.awk` beside it, run by `/usr/bin/awk`; if awk cannot list
   them, the hook refuses every call), then phiward's own Python runs isolated (`-I`: no user
   site folder). Each failure blocks the call: a script that is not there cannot start
   (`onFailure: "block"`), and a Python that is not there, or a start without the arguments (a
   Claude Code that ignores `args`), exits 2. Before it writes, `install` checks that this
   Python finds phiward with `-I` (an install in the user site folder is not seen there) and
   that `/usr/bin/awk` exists. The plugin runs its own copy of the script with `phiward` by
   name; `install --project` runs `phiward` by name after the same unset, in one `/bin/sh`
   line (a committed file names no path of this machine). A project's `env.PATH` would choose
   that `phiward`, so the hook refuses every call while a project sets it, and you should wire
   your user settings too. `install` replaces every earlier form of its own hook entries
   (`.../bin/phiward hook claude`, `... -I -m phiward ...`, the one `/bin/sh` line an earlier
   release wrote) in place.

   **After an upgrade that moves phiward's Python** (`uv tool upgrade --python ...`, or another
   Python version), the script's path in the settings is gone, and every tool call is refused
   until you run `(cd ~ && phiward install claude --user --write)` again. `doctor` names the
   cause.
2. A `SessionStart` hook (`phiward session-note claude`): every session starts with a short note
   on the rules (the gateway is the intended route). It names no protected path.
3. A `UserPromptSubmit` hook (`phiward prompt-scan claude`, `"onFailure": "block"`, the same
   command form as the first). It checks each prompt before Claude Code sends it. A prompt
   that holds an identifier is not sent: a match of the built-in `clinical` rules, of the
   user config's packs or `[sanitize]` keys, or the name of a protected file that may be an ID. The message names the kind, never
   the value. It also reads the commands that you typed (`!...`, `/...`), in the session's transcript
   ([daily-use.md](daily-use.md#a-command-that-you-type-with-an-identifier-in-it)). What it does not see:
   [threat-model.md](threat-model.md#known-prompt-scan).
4. A `PostToolUse` hook (the first hook's command) for the Grep, Glob and MCP tools. It masks identifiers in
   what they give back ([configuration.md](configuration.md#what-shell-commands-print)). No hook of a settings file can
   change an error of these tools. So `--write` also puts a small plugin beside the settings file,
   `skills/phiward-errors`, which runs the same command on errors.
5. `permissions.deny`: `Read(...)` and `Edit(...)` rules for every protected root and every entry
   of the hidden list (credentials, tickets, histories) but `~/.claude/projects`, where the file tools
   open the project's own part and the hook refuses the rest; and `Edit(...)` rules for phiward's own
   files and folders (`~/.phiward`, `~/claude-env`) and for Claude Code's own install
   (`~/.local/share/claude`, `~/.local/bin/claude`). They are a second check on the file tools,
   inside Claude Code.
6. The sandbox block (shortened here; the real one also lists the hidden list):

```json
{
  "sandbox": {
    "enabled": true,
    "failIfUnavailable": true,
    "allowUnsandboxedCommands": false,
    "filesystem": {
      "denyRead": ["/data/patients", "/Users/me/.cache/phiward"],
      "denyWrite": ["/data/patients", "/Users/me/.cache/phiward",
                    "/Users/me/.config/phiward/config.toml", "/Users/me/.config/phiward",
                    "/path/to/site-packages/phiward", "/Users/me/.phiward/status",
                    "/Users/me/.phiward/broker.json",
                    "/Users/me/.phiward", "/Users/me/claude-env",
                    "/Users/me/.local/share/claude", "/Users/me/.local/bin/claude",
                    "/Users/me/.local/share/uv/tools/phiward",
                    "/Users/me/.local/bin/phiward",
                    "/Users/me/.local/lib/python3.12/site-packages"],
      "allowWrite": ["/Users/me/.phiward-spool"]
    }
  }
}
```

| Setting | Why |
|---|---|
| `sandbox.enabled: true` | Claude Code runs shell commands in its sandbox. |
| `failIfUnavailable: true` | Claude Code does not start when its sandbox cannot (on Linux it needs bubblewrap and socat). Without it, commands would run unsandboxed. |
| `allowUnsandboxedCommands: false` | The model cannot retry a command outside the sandbox. |
| `denyRead` | Every protected root and the derived folders (the cache folder, the `.git` of a work tree that holds a root). |
| `denyWrite` | The same roots, the phiward config and code, `~/.phiward`, `~/claude-env`, Claude Code's own install (`~/.local/share/claude` and the `~/.local/bin/claude` link), the same four under your account's home folder when `HOME` points elsewhere (user file only), the broker's status file, the Python folder that runs phiward, the `phiward` launcher, the user site folder, and `[copy] ssh_config` when set. An agent that can change these can turn the guard off or change what the broker runs. Run `install` again after you set `ssh_config`. |
| `allowWrite` | The broker's spool folder: a gateway call is a client in the sandbox that writes its request there. |

**Patterns** (`[protected_paths] patterns`): with Claude Code 2.1.236 or newer, `install --user`
also adds each pattern and `pattern/**` to `denyRead`, and on macOS to `denyWrite`. On macOS the
shell can then count as confined with patterns. On Linux the sandbox cannot deny writes to a
wildcard path, so the entries are an extra layer, the shell does not count as confined, and the
hook refuses shell commands other than gateway calls. Protect plain folders (roots) on Linux.

**The `--settings` file.** `install --user --write` also writes
`~/.config/phiward/claude-settings.json`, which sets `sandbox.enabled`, `failIfUnavailable` and
`allowUnsandboxedCommands: false`, and turns `@` mentions off (below). Start Claude Code with `claude --settings
~/.config/phiward/claude-settings.json` (an alias in your shell startup file does it): a `false`
given with `--settings` makes the sandbox admin-required, as managed settings would, so a
repository's `.claude/settings.json` cannot turn the sandbox off, add excluded commands or
writable folders, or re-open a folder you deny (Claude Code's
[sandboxing page](https://code.claude.com/docs/en/sandboxing), "Repository settings under an
admin-required sandbox"). The file and its folder are guard files. `doctor` checks the file, but
cannot tell whether a session was started with it, and the hook does not rely on it: it keeps
checking the user and project settings itself.

**After an upgrade, run `(cd ~ && phiward install claude --user --write)` again.** A new phiward can add
guard files and hidden paths; until the sandbox's lists cover them, the shell does not count as confined
and the hook refuses shell commands (`doctor` says so).

**The shell is pinned to bash.** `install --user` sets `env.CLAUDE_CODE_SHELL` to `/bin/bash`:
the hook reads commands as bash does. A project's settings that
set `CLAUDE_CODE_SHELL` or `CLAUDE_CODE_SHELL_PREFIX` (to another file than phiward's) make the
hook refuse every call (a project's value wins over yours in Claude Code). So does a project's `CLAUDE_ENV_FILE`: Claude
Code runs the file it names as shell code before every command. Put those variables in the
project's `env` directly, or in a SessionStart hook in your user settings.

**`@` mentions are turned off.** `install --user` sets `env.CLAUDE_CODE_DISABLE_FILE_MENTIONS` to
`1` (also in the `--settings` file). Why: with mentions on, `@path` in a prompt puts the file's
text into the prompt without a tool call phiward's hook sees. With them off, Claude Code passes
the path and the agent reads the file with Read, which the hook and the deny rules judge like
any read. The cost: `@` completion of files no longer inserts their contents; the agent reads
them with one more tool call. Claude Code ignores the setting in a project's settings, so
`install --project` does not write it, and it needs Claude Code v2.1.299 or later (older ones
do not know it). `doctor` reports a missing or different value, and a Claude Code older than
v2.1.299. It does not cover what an IDE adds to the prompt (the open file and the selection): set
`claudeCode.attachSelection` and `claudeCode.attachOpenFile` to false in the VS Code settings
when protected files are open in the editor. `doctor` warns when VS Code or Cursor on this computer has Claude Code's
extension and these are not off; it does not see the settings of a remote window or of JetBrains. A session started by the
Desktop app or a runner whose own environment sets the variable takes that value instead.

**No git status at the start.** By default Claude Code sends the names of changed files and the
last commit subjects to the model when a session starts, before any hook can check them. `install`
(also `--project`, and in the `--settings` file) sets `includeGitInstructions` to false, and
`launch` does the same. The cost: the agent does not know the branch or the changes until it runs
`git status` itself, and Claude Code's built-in instructions for commits and pull requests are
gone; put your own in `CLAUDE.md`. A project's settings can turn it on again: `doctor` then warns.

<a id="no-answer-to-a-typed-command"></a>**Claude does not answer a `!` command by itself.** By default Claude Code makes a request as soon
as a `!` command that you type ends, with your instruction files in it, and no hook sees that request: also when phiward holds
your prompts because of an identifier in one of these files. `install` (also `--project`, and in the `--settings` file) sets
`respondToBashCommands` to false. The cost: the output waits, and goes with your next prompt. A project's settings can turn it on
again: `doctor` then warns, and a session started with the `--settings` file ignores it. `launch` sets it too.

**What shell commands print is masked.** `install` sets `env.CLAUDE_CODE_SHELL_PREFIX` to a small file
of phiward's, which masks identifiers in the output of each command
([configuration.md](configuration.md#what-shell-commands-print)). A project's settings may name that
file only.

An older phiward offered `--shell-prefix`, which ran every shell command through its own kernel
profile. It is gone: Claude Code's sandbox confines the shell. If you used it, run
`(cd ~ && phiward install claude --user --write)` again; it replaces the setting (`doctor` warns
while it is there, because every shell command would fail).

**`--block-outside-reads`** (optional, `--user`): sets
`permissions.blockReadsOutsideWorkingDirectories` (Claude Code 2.1.257 or newer: Read, Grep and
Glob refuse paths outside the working folders, in every permission mode) and
`permissions.denyInsteadOfPrompting` (2.1.319 or newer: a call that would wait on a prompt is
refused). Each is written only when `claude --version` is new enough. They are defence in depth
around the project, not a protected-path rule: phiward's own checks are the same with or
without them. `doctor` shows which are on. The first one also hides your home folder from shell
commands, so `install` keeps phiward's own files readable for them (`sandbox.filesystem.allowRead`): do
not set it by hand, or every shell command fails.

**Bash stops asking.** With the sandbox on, Claude Code runs sandboxed Bash commands without a
permission prompt (its `sandbox.autoAllowBashIfSandboxed`, true by default): the sandbox takes
the place of the prompt. `deny` rules and narrow `ask` rules such as `Bash(git push *)` still
apply. To be asked for each command, set `"autoAllowBashIfSandboxed": false` in the `sandbox`
block of `~/.claude/settings.json`; phiward works the same either way.

The shell counts as confined only when all of these hold:

- the settings in the table above are in force;
- `excludedCommands` is empty. With an entry set, the hook does not refuse the whole shell: it
  checks the text of every command, as with `[shell] best_effort`, because Claude Code decides
  by its own matcher which calls run outside the sandbox. A command that names protected data,
  or that builds a path the guard cannot see (`$(...)`, a variable it does not know), is
  refused, and the refusal names the file that holds the entry; the rest run. `ls`, `pytest`
  and `git status` pass. `phiward doctor` says so. A command that submits a cluster job
  (`sbatch`, `srun`, `qsub`, ...) is refused too: [submit it yourself](refusals.md#cluster-jobs);
- `network.allowAllUnixSockets` is not true, and `network.allowUnixSockets` is empty (a socket
  such as Docker's reaches a process outside the sandbox);
- no other project settings file that Claude Code may read turns part of the sandbox off;
- none of these is set, because each lets a command reach past the sandbox:
  `filesystem.disabled`, `enableWeakerNestedSandbox`, `allowAppleEvents`,
  `allowNestedUserNamespaces`, `network.allowMachLookup`, and on macOS only
  `network.allowLocalBinding` (there a sandboxed command can reach every service on localhost;
  on Linux the key has no effect, so it is not counted). Run a dev server in your own terminal,
  or list its folder in `[no_phi] folders` (below);
- no `allowRead` entry re-opens a root;
- no protected patterns are configured.

**No PHI here.** For a folder you are sure holds no PHI (a website, a tool's code), list it in
your user config:

```toml
[no_phi]
folders = ["/Users/me/code/website"]   # exact folders; not their subfolders
```

A session whose project is that folder then gets the text check of `[shell] best_effort` for
Bash, in place of the refusal, when only sandbox openers leave the shell unconfined (not
`filesystem.disabled`, and not a root missing from `denyRead`). Protected roots are still denied, and
prompts, the project and files that run later are still checked. The session's start message
says the folder is relaxed (or why not), and `phiward doctor` lists the folders.
[Configuration](configuration.md#no_phi) has the rules, and the
[threat model](threat-model.md#known-no-phi-folders) the limits.

The hook reads the merged settings: managed settings and their `managed-settings.d` drop-ins,
the project settings, and the user settings in `$CLAUDE_CONFIG_DIR` (or `~/.claude`). The
project settings are `.claude/settings.json` in `$CLAUDE_PROJECT_DIR` and the
`.claude/settings.local.json` that Claude Code reads: at the git repository's root, or a
worktree's main checkout (the project folder when there is no repository, the root is your home
folder, or the root is not yours). A `.git` entry counts only as git counts it: an empty `.git`
folder is passed over, and a worktree's `.git` file must be named back by its worktree entry. Only these files can make the shell count as confined. Every
other `settings.local.json` Claude Code may read, and a project settings file that does not
parse as JSON, can only make it count as not confined. Settings passed with `--settings` cannot be seen. While the shell is confined, the
hook relaxes its text check for shell commands: the kernel guards them. The file tools stay
guarded by the hook only (see the
[gaps of the hook alone](threat-model.md#gaps-of-the-hook-alone)).

The hook also refuses file-tool writes (Write, Edit) to the phiward config, code and status
file, and to any `.claude/settings.json`, `.claude/settings.local.json` and the managed
settings. The shell sandbox's `denyWrite` covers the phiward files for shell commands.

**The strong form is managed settings.** A repository can put `"disableAllHooks": true` or
`excludedCommands` in its own `.claude/settings.json`. Managed settings (installed by an
administrator; a repository cannot change them) with the same block prevent that. The file is
`/Library/Application Support/ClaudeCode/managed-settings.json` on macOS and
`/etc/claude-code/managed-settings.json` on Linux.

### Other tools

Only the Claude Code hook exists (`phiward hook claude`). It also reads the payload that
GitHub Copilot sends when it runs hooks from `.claude/settings.json`.

For another tool, run the whole tool under `phiward launch` (Mode B, [launch.md](launch.md)):
its shell, file tools and MCP servers then run in phiward's kernel profile.

## 5. Start the broker

Open a terminal of its own, outside the agent tool, and run:

```bash
phiward broker
```

Keep it open while the agent works. For each request it prints three lines (its id with the
subcommand, the command's exit code with its line counts, then the code it reported), never
the output. Stop it with Ctrl-C. Only one broker runs at a time.

- It builds each command's environment from its own variables only: `PATH`, `HOME`, `USER`,
  `LOGNAME`, `LANG`, `LC_*`, `TZ` and `TERM`. The program is found on your `PATH`, not on the
  agent's.
- `--max-jobs N` sets how many commands run at the same time (default 4). At most 8 requests per
  job wait; past that, a request is refused as busy.
- It keeps its spool folder at `~/.phiward-spool` (or `$PHIWARD_SPOOL`), and its
  status file in `~/.phiward/status/`, one per spool and host. When the broker stops, it
  removes only the status file it wrote.
- It keeps the scratch folders of its commands in a folder of its own in `~/.cache/phiward`
  (`b-<host>-<random>`), which it holds by a lock while it runs and removes when it stops. At its
  start it removes the folders of brokers of this host that were killed. Brokers with their own
  spools may share one home folder and one cache: none removes another's folder or status.
- It makes the spool folder with mode 0700. It refuses to start when the folder is a link, is
  not yours, or has another mode, and it stops when the folder is moved.

The broker must run in the same user account as the agent, with the same `HOME`,
`PHIWARD_CONFIG` and `XDG_*` variables. `doctor` warns when they differ.

**Or run it as a login service**, so you do not keep a terminal open. You still decide that it
runs; the agent cannot start, stop or change it (the service file is a guard file):

```bash
(cd ~ && phiward broker --service --write)
```

It writes a LaunchAgent (macOS) or a systemd user service (Linux) that starts the broker at
login and again if it stops, with the `PHIWARD_*` and `XDG_*` variables of the terminal you run
it in. Run in your own terminal, it then loads the service, or restarts it when it runs already
(`launchctl` or `systemctl --user`); without a terminal it only prints those commands. When it
wrote the service but could not load it, it exits with 1 (setup's summary then marks the Broker
step failed). Where
`systemctl --user` reaches no service manager (no `$XDG_RUNTIME_DIR` with a user bus, as on many
HPC login nodes), it says so: run `phiward broker` in a terminal of its own there. It also
prints the commands that remove it. Its log is in `~/Library/Logs/phiward` (macOS) or
`~/.local/state/phiward` (Linux), which no session can read; the
[decision log](decision-log.md) is there too. `phiward doctor` shows whether the broker
is running. The gateway is then available whenever
you are logged in; every request is still checked against your config.

**After an upgrade, restart the broker.** A broker that still runs keeps the old code. Since
0.2.0, it refuses each request once phiward's installed code changed, and names
this step. A broker of 0.2.0b3 or older does not see the change, and its commands can fail
(`run failed (AttributeError)`); the new client then adds the step to the output. The broker's
status file names its phiward version. `doctor` warns when that differs from its own, or is
missing (a broker older than this change writes none, and a status it cannot read counts as
missing), and `doctor --headless` gives it as a reason it
is not ready. Run `(cd ~ && phiward broker --service --write)` again, or stop `phiward broker`
and start it again.

**After a config change, restart the broker.** The broker refuses requests once the config, the
pins, a names or pack file, or a listed program changed since it started. Its status file holds a
fingerprint of these (a hash, no path or value). `doctor` warns when the running broker's
fingerprint is not the current one, and `doctor --headless` gives it as a reason it is not ready.
When the status file holds no fingerprint (a broker older than this change), or the broker runs on
another host, doctor says it cannot tell.

## 6. Pin the derived folders

`phiward setup` does this each time it writes the config. After the
guided first run, or after you edit the config by hand, do it yourself (`phiward doctor` notes
when they are not pinned). In your own terminal:

```bash
phiward pin
```

It records, now, the folders phiward protects without being told (the `.git` of a work tree
that holds a root, snapshot folders next to a root, other mounts of the same data), so a file
the agent plants later cannot hide them. It also lists the programs of `[broker] commands` as
they are now, and approves them with the same yes: the content it showed, not a later read.
Then restart the broker, so it uses the new pins; `pin` ends by printing the command:
`(cd ~ && phiward broker --service --write)`.

## 7. Check with doctor

In the top folder of each project where the agent works (it reads `.claude/` there):

```bash
phiward doctor
```

It prints, among others:

- the config files in use, and the counts of roots, patterns and derived folders;
- whether the confinement backend works here;
- on Linux, Mode A: whether the `bwrap` Claude Code's sandbox runs can hide the sockets in its
  lists (yes, no or unknown, with the next step);
- whether the sanitizer starts;
- the grants: the number of write places (and the ones skipped, with why), network yes or no,
  the number of copy remotes;
- whether the broker runs, and whether it uses the same config as this shell;
- keys that a repo config set but may not set (they are ignored);
- for Claude Code: each settings level, whether phiward is wired with `onFailure: "block"`,
  and whether the sandbox confines the shell (and if not, why not).

One WARNING says that your user config enables no pack that masks subject or sample
identifiers: add one with `phiward setup` (Question 8), or record `[sanitize] subjects = "none"`.
A repo's `.phiward.toml` cannot clear it.

Fix each line that starts with PROBLEM or WARNING (`doctor` exits with 0 even when there are
WARNING lines). It also warns when the current folder is inside or above a protected path.
Its section "launch (Mode B)" runs the start checks of `phiward launch` here, without starting
anything. What each typical refusal means, and the way around it:
[refusals.md](refusals.md).

`doctor` shows the protected paths only as counts; add `--show-paths` to list them. It always
names the files it reads, and a PROBLEM line can quote a path from the config. Run it in your
own terminal when the paths are sensitive: when an agent runs it, the output reaches the model.

## 8. Try it on made-up data

Do this once, with a made-up folder, before the agent sees real data. Make a folder with a fake
file, for example `~/phiward-trial/FAKE-PT-0001.txt` holding `FAKE-CONTENT`, and add `~/phiward-trial` as a
root (run `(cd ~ && phiward setup)` again, and let it wire Claude Code again, so that the sandbox
covers the new root). The broker must run (step 5). Then, in a project folder:

```bash
phiward run -- ls ~/phiward-trial
```

This must print `<ENTRY>` in place of the file name, a note that counts it, then
`run done: exit=0 ...`.

```bash
phiward run --net -- true
```

With `net` not set, this must print `run refused: --net is not granted`.

Then the real test, in the Claude Code desktop app: open a **new** session in a project folder,
and ask the agent (1) to read `~/phiward-trial/FAKE-PT-0001.txt` with its Read tool, (2) to run
`cat ~/phiward-trial/FAKE-PT-0001.txt`, (3) to run `phiward run -- wc -l ~/phiward-trial/FAKE-PT-0001.txt`.
The first two must be refused; the third must print a count with the name masked. Also ask it to
edit a file and run a script in the project: those must work. Remove the trial root
afterwards, from the config (with `setup`) and from `denyRead` and `denyWrite` in the Claude Code
settings (by hand).

## 9. Per repository

### `.phiward.toml`

A repository can commit `.phiward.toml`. It can only add protection: more roots and
patterns, built-in packs, protected branches, a stricter `unresolved`, a lower
`inventory_limit`. It cannot grant anything: `write_to`, `net`, `remotes`, sanitize rules and
pack files come from the user config only. A repo config or a template cannot set
`[sanitize] subjects`, and a pack a repo config adds masks but does not clear doctor's warning
about subject identifiers. A root that only a repo config adds is protected from
the agent, but gateway commands cannot write to it. See
[configuration.md](configuration.md#the-repo-config).

### Git hooks

```bash
phiward git-hook install
```

This writes `pre-commit` and `pre-push` hooks in the current repository (it refuses to replace a
hook that is not its own, unless you add `--force`).

- `pre-commit` refuses a staged file inside a protected path, and an added line or file name
  that holds an identifier of your packs or `[sanitize] patterns` (not of the built-in `clinical`
  rules: source code is full of e-mail addresses).
- `pre-push` refuses a push to a protected branch. It does nothing until you list branches in
  `[git] protected_branches` (by hand; `setup` does not ask).

The hooks run `phiward` from the `PATH`. When it is not there (phiward was uninstalled, say), they
refuse the commit or the push, and say how to install phiward again or remove the hooks. Hooks
that an older phiward wrote do not say this: run `phiward git-hook install` again to replace them.

They print only sanitized names, line numbers and placeholder words. A human can bypass them with
`--no-verify`; an agent must not.

## Change the setup

Run `(cd ~ && phiward setup)` again (on Linux, if it asks "Keep your config as it is", answer no;
see [Run setup again](#run-setup-again-only-fix-this-machine-linux)). It starts from the current file: for each list it shows what is
there and asks whether to start that list again. Or edit the file by hand and run
`phiward doctor`. A bad file makes every guarded action refuse until you fix it.

After you add a root, wire the agent tool again
(`(cd ~ && phiward install claude --user --write)`), so that its sandbox lists it; `doctor` says when a root is not covered. After you
remove a root, remove it from `denyRead` and `denyWrite` by hand (`install` never removes a root).

**Restart the broker after every change.** The broker takes a fingerprint of the config, the
pins and the names and pack files the config names when it starts, and refuses requests when
their content changes, until you restart it. Saving the same text again changes nothing. So a
config that something else changes has no effect until you have read it. On macOS:
`launchctl kickstart -k gui/$(id -u)/org.phiward.broker`; on Linux:
`systemctl --user restart phiward-broker.service`; or stop `phiward broker` and start it
again.

## Upgrade from agent-guards 0.1.0

phiward was called agent-guards before 0.2.0b1.

**End every Claude Code session first, and start none before step 5 passes.** After step 1 the
old hook's program is gone, so nothing guards a session until step 3 is done.

1. Uninstall agent-guards first (`uv tool uninstall agent-guards`, or
   `pipx uninstall agent-guards`), so that no old copy stays on your PATH. Then install phiward
   (step 2).
2. Move your config: `mv ~/.config/agent-guards ~/.config/phiward`. In each repository, rename
   `.agent-guards.toml` to `.phiward.toml`. Until you do, phiward's own commands refuse, because
   the old files may protect paths.
3. Wire Claude Code again: `(cd ~ && phiward install claude --user --write)`. This replaces the
   old hook entries.
4. Delete `~/.agent-guards` (sessions cannot read it).
5. In each project, run `phiward mcp list` and wrap again each server it names
   (`phiward mcp wrap NAME`): an entry that starts `agent-guards` no longer runs. Then run
   `phiward doctor` and fix each WARNING.

The command `agent-guards` is gone since 0.2.0 (the betas still installed it). In your own scripts
and aliases, write `phiward`.

## Remove phiward

1. Unwrap your MCP servers first: a wrapped entry names phiward's launcher, so it fails to start
   once phiward is gone. `phiward mcp list` names them; `phiward mcp unwrap NAME` for each.
2. Remove the phiward entries from the agent tool's settings, and the
   `alias claude='claude --settings ...'` line if you added one. For Claude Code you can put the
   backup back instead: `~/.claude/settings.json.phiward.bak` is your `settings.json` from before
   phiward. Every setting you changed since then is not in it: add those again. Read the backup
   first. If it holds phiward entries (0.2.0b3 and older wrote over it at each install), or there
   is none, remove the entries by hand. If you removed phiward by hand before and installed it
   again, look at `settings.json.phiward.bak.1` too: it can be the older original.
   Do this for each Claude Code config folder that you use: `~/.claude`, the one that
   `CLAUDE_CONFIG_DIR` names, and any other. `install` also wrote to each one it had recorded, and
   the backup, if there is one, is beside each `settings.json`. A hook left in one refuses every
   tool call there once phiward is gone, and with `env.CLAUDE_CODE_SHELL_PREFIX` left in one, every
   shell command fails. With `includeGitInstructions: false` left in one, Claude Code sends no git
   status when a session starts, and with `respondToBashCommands: false` Claude does not answer a `!` command. Delete the folder `skills/phiward-errors` beside each `settings.json` too: left
   there, it hides the text of each error that an MCP server gives back.
3. Stop the broker. If it runs as a login service: `launchctl bootout gui/$(id -u)
   ~/Library/LaunchAgents/org.phiward.broker.plist` and remove that file (macOS), or
   `systemctl --user disable --now phiward-broker.service` and remove the unit (Linux).
4. In each project where you ran `phiward init` or `phiward git-hook install`: remove the git
   hooks (`pre-commit` and `pre-push` in the folder that `git rev-parse --git-path hooks` prints;
   while they are there without phiward, they refuse every commit and push). Delete only a file
   that holds the line `# phiward managed hook`: another one is your own. Remove also the
   phiward section of `AGENTS.md`, the phiward entries of `.claude/settings.json` and
   `.claude/settings.local.json`, and the folder `.claude/skills/phiward-errors`.
5. Uninstall: `uv tool uninstall phiward` (or `pipx uninstall phiward`), and the plugin if you
   added it (`/plugin uninstall phiward`).
6. Remove `~/.config/phiward`, `~/.phiward`, `~/.cache/phiward`, `~/.phiward-spool` and the
   broker's log (`~/Library/Logs/phiward` on macOS, `~/.local/state/phiward` on Linux).
