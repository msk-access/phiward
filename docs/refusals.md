# What is refused, and the way around it

phiward refuses some things that typical work meets. This page lists them: what works, what is
refused and why, and the way around each one. Each refusal names its next step in one line, and
`phiward doctor` warns about the ones it can see before you start. The refusals that are the
product itself (a read of protected data, a credential, a guard file) are in
[daily-use.md](daily-use.md#when-a-command-is-refused).

Run `phiward doctor` in the project folder first. Its section "launch (Mode B)" runs the start
checks of `phiward launch` without starting anything, and its Claude Code section covers Mode A.

## What works

- Edits, builds and tests in the project: `pytest`, `npm run dev`, `git status`, `git commit`.
- Package installs into the project (`.venv`, `node_modules`), with the caches below.
- Work with protected data through the gateway: `phiward run -- CMD`, `phiward copy SRC DST`.
- Under `phiward launch`: HTTPS to public hosts through phiward's proxy (with `[network] limit`,
  only the hosts you list), private ranges you list,
  and `--resume` and `-c` (this project's transcripts are kept).

## `phiward launch` (Mode B)

**No protected paths yet.** Launch says:
no protected paths are configured: there is nothing to confine; run `(cd ~ && phiward setup)` first

**The folder cannot be the project.** Launch refuses `/`, your home folder or a folder above it,
a dot folder in your home, `~/Library` on macOS, and a folder that holds a phiward folder. Each
of them is writable as a whole in a session, and other programs run what is there later. The
message ends: ); start the tool in a project folder

Launch also refuses a folder inside or above a protected path, and doctor warns about it: the
session would reach the protected data. The message is: this folder is inside or above a
protected path; start the tool in a project folder

**A folder on PATH inside the project** (an activated `.venv`, direnv, `node_modules/.bin`). Your
own shell runs what is there after the session, and the session could write there. The message
names the entry and the step. For an activated `.venv`: run `deactivate` (or take the entry
off PATH), then start again; in the session, use `.venv/bin/python` or `uv run`. For any other
entry: take it off PATH (for direnv, `direnv deny`), then start again. Doctor names the entry
relative to the project (`--show-paths` names it in full). An empty entry (a leading or
trailing `:`, or `::`), `.` or another relative entry is refused too: it names the folder your
shell is in, the project or a folder of it. So is an entry with a `..` part: a link on the way
decides where it leads, and the session can make one. Doctor names a relative entry as written.
It names an absolute entry with `..` by the folder it leads to in the project, or as "an entry"
when it leads out of the project (`--show-paths` names both in full). Remove the entry from PATH (or write a `..` entry as the folder it leads to,
when that is outside the project), then start again.

**A settings file or folder that is a link** (`.claude` or `.vscode` linked to a dotfiles
repository). A session's writes would reach a file a later plain run reads. The message ends:
in the project is a link; replace it with a real file or folder

**A git folder that a session could reach another way.** Launch keeps git's control files
(hooks, config and the others) read-only. It refuses to start where it cannot, and gives a
command with the real paths filled in. Run it in your own terminal, then start launch again.
Doctor says the same before the start.

- A `.git` that is a link (to `store.git`, say). The message ends:
  is a link, which a session could replace; make it a `.git` file that names the git folder

  The command replaces the link with a `.git` file, git's own pointer to a git folder. Git
  uses the same folder as before.
- A `.git` file that names its git folder through a link in the project. The message ends:
  a link in a place the session writes; write the real path in it
- A `.git` file that names a folder in the project that is not a git folder (or none). The
  message ends:
  which is not a git folder, in a place the session writes; remove the .git file, or make it
  name the git folder
- A folder above a control entry that is a link (a linked `.git/objects`: git reads
  `objects/info/alternates` in it, a list of other object stores), and on Linux a
  control entry that is itself a link (`.git/hooks -> ../githooks`, shared lab hooks). The
  message ends:
  is a link, which a session could replace; replace it with a copy of what it leads to

  The command is `cp -a TARGET .git/hooks.new && rm .git/hooks && mv .git/hooks.new
  .git/hooks`. For a second working folder of a repository, use `git worktree add` instead of
  linked git folders.
- A link in a hooks folder that leads through another link in the project. The message ends:
  a link in a place the session writes, which a session could replace; point it at the real
  path
- A hook with a second name (a hard link, `ln scripts/pre-commit .git/hooks/pre-commit`). A
  change to the other name would change the hook. The message ends:
  has a second name (a hard link), and a change made through that name would change the hook;
  make it a file of its own

  git's `.sample` hooks do not count: git never runs them.

Launch follows the links in each git folder's control files, its submodules' included (those
in `.git/modules`, also `a/b` and a submodule in a submodule). It walks `hooks`, `info` and the
others as a whole, up to 50,000 entries in one tree and 200,000 in all. Past that, the message
ends "has more entries than launch walks for links"; a hooks folder that large is a link to the
wrong folder, or files that belong elsewhere. A submodule's object, LFS or annex store is never
walked. To find the submodules' git folders, launch looks through the folders in `.git/modules`
that are not git folders, up to 50,000 entries. A folder there without a `HEAD` (a damaged
submodule's git folder) is looked through too, and the git folders found there count. Past
the limit the message names the folder, the highest one that holds no healthy submodule found,
and says:
  move it out of the git folder and out of the work tree

  The command moves it next to the work tree that holds the git folder (the project folder,
  for the project's own). If every such folder also holds a healthy
  submodule (or `.git/modules` holds that many submodules itself), the message asks you to move
  the files that do not belong there yourself. Launch stops looking where the limit is
  reached, so a healthy submodule deeper in that folder may not have been found yet: look
  inside the folder before you run the command. A folder there that launch cannot read is
  skipped: git cannot read it either.

A hook that is a plain link into the project (`.git/hooks/pre-commit ->
../../scripts/pre-commit`) is not refused: where it leads is read-only in the session. The
folders on the way to it (`scripts`), and a git folder a `.git` file names, cannot be renamed,
removed or swapped in the session either; the same holds for where a link in `.claude` or an
editor folder leads (`.claude/skills -> ../shared/skills`: `shared`), and on macOS for the
project and each `[launch] write_to` folder itself. Files inside them can be made, changed and
removed as usual. In the session, `git mv scripts tools` ends `fatal: renaming 'scripts' failed:
Device or resource busy` (Linux) or `Operation not permitted` (macOS).

`git rm -r scripts` depends on the order of the names. When the kept file comes first, it ends
`fatal: git rm: 'scripts/pre-commit':` with the same reason and changes nothing. Otherwise git
shows no error: it deletes the other files, leaves the kept file on disk, and stages all of them as
deleted. To undo that, run `git reset -- scripts`, then `git restore scripts`. This puts back the
last commit's version of each file in `scripts`: if you made or changed one there since, copy it
somewhere else first. `git reset -- scripts` also unstages what you had staged in `scripts` before:
stage that again.

On Linux each such folder is a mount of its own, so `git mv run.sh scripts/run.sh` (a file into
or out of it) ends `Invalid cross-device link`; plain `mv` copies instead and works. Make such
a change in your own terminal, outside the session, then start launch again.

A `.git` file of a worktree whose git folder was pruned names a folder that is no longer there,
so it gets the "which is not a git folder" message. Its command removes the `.git` file; the
worktree's folder is then an ordinary folder, to keep or remove.

**A repository where launch's `commondir` would change what git does** (Linux). Launch keeps a
read-only `commondir` in each git folder of the project, so a session cannot plant one that your own
git would follow ([launch.md](launch.md#what-commondir-changes-in-git)). In some repositories git
then works otherwise, so launch does not start there. The message begins: launch keeps a read-only
`commondir` in each git folder. It names the setting and where to start:

- `core.bare` is on (a `.bare` folder behind a `.git` file, or a bare `.git`, with worktrees): start
  in a clone of that repository, or in a linked worktree of it (a session there can read with git,
  but not commit): its main git folder is outside the project, so you commit in your own terminal.
- `core.worktree` names another folder: start in a clone of that repository.
- The refs are in the reftable format: start in a clone made with `git clone --ref-format=files`. Or
  convert the repository once with git's own `git refs migrate --ref-format=files` (git 2.48 or newer,
  no linked worktrees).

With `extensions.worktreeConfig` on, git 2.20 or newer honours `core.bare` and `core.worktree` also
with a `commondir` there. Launch does not know which git you use, so it refuses all the same. Move the
setting, as git's own documentation says, and launch starts. Run the two commands in the
folder where launch refused, with the git folder the message names (the part before `/config`) in
place of `GITDIR`. Do not leave `--git-dir` out: git could then change another repository. For
`core.bare`:

```
git --git-dir=GITDIR config --worktree core.bare true
git --git-dir=GITDIR config --unset core.bare
```

For `core.worktree`, with the path the config has now in place of `PATH`:

```
git --git-dir=GITDIR config --worktree core.worktree PATH
git --git-dir=GITDIR config --unset core.worktree
```

`git sparse-checkout` of a recent git has done this already.

Launch and `phiward doctor` read each `config` file themselves and start no git. Where phiward is not
certain that every git reads the file as it does, launch refuses. The message begins: launch cannot
be certain what git reads in. It names the file, the cause and the step, then start again:

- a line in a form phiward does not read: one git refuses too (the mark of a merge conflict, a broken
  section header), or one of the three settings below with a tab inside its value, or a space before a
  `\` that carries the value on to the next line. The step: repair or remove it, or write it as a plain name = value line.
- `core.bare` is something else than `true`, `false`, `yes`, `no`, `on`, `off`, `1` or `0`: write true
  or false. (git takes other numbers too.)
- `core.worktree` or `extensions.refStorage` has no value: give it one, or remove that line.
- the `config` is no file phiward can read (a folder, a pipe, no permission), or larger than 4 MiB; repair it.

Where `extensions.refStorage` names something else than `files` or reftable, the message begins:
launch cannot be certain what git does with the refs of. The step is the one for reftable.

What `git init`, `git clone`, `git submodule` and `git sparse-checkout` write is read.

**A place the session writes that holds a gateway program.** Launch refuses to start when the
project, a `[launch] write_to` folder, the spool, the macOS per-user temp folder or phiward's tool
folder holds, or is inside, a script or folder that `[broker] commands` of your user config names
by path, or a program the gateway would run from such a folder (or a subfolder) or find by its
name on the broker's `PATH`. Each link on the way counts, also one in the middle of a chain or
behind a link to a folder, and so does a path not made yet or spelled in another letter case.
For a name, so does each place the broker's search reads on the way to it. Launch judges what
the broker finds, on the `PATH` of the broker that will answer: the one running here; with none
running, the one the login service records, else your shell's. Doctor says the same. The gateway runs those programs on protected data, and a session
writes those places as a whole, so it could change one and run its own code there. The message
names the place, then says: holds, or is inside, a program of [broker] commands or a link on its path, which the gateway runs on protected data, and the session writes it; keep your scripts apart from the places a session writes (the project, [launch] write_to, the spool, phiward's tool folder, the macOS per-user temp folder): move them, set their new place in [broker] commands, run `phiward pin` and restart the broker, or start the tool elsewhere

When the session writes a folder of the broker's `PATH`, launch does not start: a listed
program, or a name a listed script calls, could be found there first. The message names the
folder, whose `PATH` it is and the place, then says: a gateway program, or a name it calls, could be found there first; then the step for where that `PATH` comes from:
- the broker running here: restart the broker from a shell whose PATH leaves that folder out (deactivate the project's environment, or take it off PATH); a broker that runs as the login service gets its PATH from the service file: from such a shell, write it again in your own terminal, `(cd ~ && phiward broker --service --write)`
- the broker's login service (no broker runs): in your own terminal, from a shell whose PATH leaves that folder out (deactivate the project's environment), write the service again: `(cd ~ && phiward broker --service --write)`
- this shell (no broker runs, no login service): start the broker and the tool from a shell whose PATH leaves that folder out (deactivate the project's environment, or take it off PATH)

When a folder of that `PATH` holds a link that leads into a place the session writes (a tool
installed as a link), a listed script that calls it by name would run what the session wrote.
The message names the link, then says: a listed script that calls it by name would run what the session wrote; remove that link, or keep what it leads to apart from the places a session writes, or start the tool elsewhere

Launch judges each path the broker may look at (a folder of that `PATH`, a link in one, a listed
program and each folder on its way) by one rule:
- it leads into, or its way stops at, a place the session writes (one closed to you, which the
  session could open): launch refuses as above;
- else you cannot follow it either (a folder only root can enter, a link loop, a link to
  nothing; a listed folder too): the broker, which runs as you, finds nothing there, and launch starts;
- past a folder phiward finds on the way but cannot look into, what lies beyond is unknown:
  launch skips the path only when you cannot enter that folder either;
- else, when phiward cannot tell (another error, such as one of an NFS home; a folder you can
  enter but not list, whose links launch cannot see), launch does not start. For a folder, the
  message names it, then says: so it cannot tell whether the session writes it; make that folder readable to you, or take it off that PATH: and the step above. For a link, it names the link, then
  says: though you can, so it cannot tell whether it leads into a place the session writes; make the folders on its way readable to you, or remove that link

Launch judges this with your groups. A broker started from a shell with another group (`newgrp`,
`sg`) may enter a folder that you cannot: start the broker and the tool from the same shell.

When no broker runs and the login service's file is there but cannot be read (or records no
PATH), launch does not start: what that broker would search is unknown. The message names the
file, then says: write the file again in your own terminal (`(cd ~ && phiward broker --service --write)`), or start the broker yourself

When the broker that answers runs on another host (login nodes that share your home folder and
the spool), launch cannot see its `PATH`: it judges the programs listed by path, not the folders
of that `PATH`, and starts with a NOTE: the broker that answers runs on another host, so launch cannot check its PATH, nor the programs of [broker] commands it finds there by name; run `phiward doctor` on that host, or start the broker here

When phiward cannot look at the way (a folder you can enter but not list, an error other than
the ones above), launch does not start either. The message names the place, then says: on the way to a program of [broker] commands, so it cannot tell whether the session could change that program; make that way readable to you, or take the entry out of [broker] commands, run `phiward pin` and restart the broker

A path in a project's own `.phiward.toml` list does not count: that list only narrows which
programs run (with no user list, any program may run anyway), and `phiward pin` does not approve
it.

**A `[launch] write_to` folder the session may not write** (a link, a file, a folder above or
inside a protected path, your home or a dot-folder in it, a `PATH` folder, the spool, a
`[broker] write_to` folder). The message names the entry and why, and ends:
; fix or remove it in [launch] write_to of the user config

One that holds or is inside a `[broker] commands` program gets the message of the gateway program
above. An entry that does not exist is skipped with a NOTE. With a listed folder, `--tool claude` gets
`--add-dir` after your arguments, so a `--` among them is refused with the message below, on
every platform. Details: [launch.md](launch.md#more-folders-to-write).

**A `PHIWARD_SPOOL` the session may not write.** The spool is one of the session's write
places, so launch checks it like a `[launch] write_to` folder; `install` refuses it too (Mode A's
sandbox would let the agent write it), and `doctor` reports it. It must be an absolute path and
not a link. It may not be your home folder or a folder above it, a dot-folder in it (the default
`~/.phiward-spool` is the one allowed), `~/Library`, or a `PATH` folder. It may not be inside or
above `~/.phiward`, a phiward file, a `[broker] commands` script, a names or pack file, a
protected path or a credential. It may not be in or hold a `.git` folder or a folder or file
that other tools run code from (`.vscode`, `.claude`, `.mcp.json` and the like). A link above it
is followed, and the place it leads to is checked too. When `HOME` is not your account's home
folder (a job that sets its own `HOME`), these rules for the home folder hold for both: a write
place may not be your account's home folder or a dot-folder of it either (its default
`~/.phiward-spool` is allowed). A spool that holds more than 10,000
entries, or a folder that cannot be read, is refused too. A session can write there, so it can
also leave such entries in the default spool. Then, from your own terminal, empty the spool, or
point `PHIWARD_SPOOL` at a new empty folder, for the broker as well. Restarting the broker does
not clear it. The message names the spool and why, and ends:
; unset it (the default is ~/.phiward-spool) or name a folder of its own

**Settings in the trusted copy that launch cannot use.** Claude Code reads strict JSON: no
comments and no trailing commas. It skips a file it cannot read, so its deny rules and hooks
would not hold. Launch refuses to start instead. The same goes for a file that is not UTF-8,
starts with a byte-order mark, is not an object, is larger than 64 MiB or is nested more than 100
levels deep. It also goes for a
`sandbox`, a `hooks`, or one of the hook events launch adds its own entry to (`PreToolUse`,
`PostToolUse`, `PostToolUseFailure`, `UserPromptSubmit`) of another shape than Claude Code's. The message names
the file and the line, never its content. Doctor warns about it before you start. For
`settings.json` the step is:
In your own terminal, put a corrected copy in its place: `phiward carryover add FILE --as settings.json --tool claude` (FILE is outside ~/.phiward)

`add` writes keys into the trusted `.claude.json` and does not replace it, so its step is:
In your own terminal, first move that file to a folder outside ~/.phiward, then add yours again: `phiward carryover add ~/.claude.json --tool claude`

`phiward carryover add` and `accept` refuse such a file too, and change nothing.
Correct the file the message names, then run the command again. For `accept`, that is the copy in
quarantine; you can also accept the other items by name.

**A trusted `.claude.json` that was changed on disk.** Launch does not use it, and says so once.
`add` and `accept` write keys into that file, so they refuse until you move it away: an edit you
did not accept must not become trusted, and the moved file still has your old keys.
PATH was changed on disk, so it is not used. Nothing was changed. In your own terminal, move that file to a folder outside ~/.phiward, then run the same command again. Read the moved file for keys you want back, and add them

**A wrapper, a shim or an old Claude Code** (`module load` scripts, asdf, mise, volta, a site
`claude` script). Launch needs Claude Code's own program, at the version whose hooks it writes,
and never starts a script to ask. The step:
run Claude Code's own program directly (the native binary, or the npm package's cli.js), not a wrapper or a shim, or use --tool generic for another tool

Launch needs Claude Code 2.1.295 or newer. Doctor judges the build from its files and starts
nothing; for a native binary it uses the version it read, and when that is unknown it says only
launch can tell.

On Linux, the JavaScript (npm) build is refused too: it does not carry Claude Code's seccomp
filter. Update to the native build: `claude install`.

**Files that run later are read-only** (`.claude`, `.vscode`, `.idea`, `.Rprofile`,
`.Renviron`, `.mcp.json` and the like, at any depth; also git's control files such as
`.git/hooks` and `.git/config`). Other tools, or git, run them later, outside the session. The
operating system refuses the write: "Operation not permitted" on macOS, "Read-only file system"
on Linux. Phiward cannot change that error, so doctor says it before the start:
NOTE: in a launch session the files other tools run later are read-only, at any depth: .claude, .vscode, .idea, .Rprofile, .Renviron, .mcp.json and the like (a write gets 'Operation not permitted' on macOS, 'Read-only file system' on Linux; after a file tool's write the agent is told the step). Edit them in a plain terminal, or `phiward carryover add` for Claude Code's own files; run renv::init() once outside launch.

After such a refused write by a file tool (Write, Edit, MultiEdit, NotebookEdit), phiward's hook
adds one line beside the error. A shell command, and a write to the folder a link leads to
(`shared/skills` for `.claude/skills -> ../shared/skills`), get the error alone. The line names the folder
or file that runs later, and ends:
is read-only in a launch session (other tools or git run it later); ask the user to change it in their own terminal, outside launch, or to bring Claude Code's own files in with `phiward carryover add`

So skills, agents, hooks, editor settings, Claude Code's `--worktree` and `/loop` tasks are not
written inside launch.

**The network.** A session reaches only HTTPS (CONNECT) to public addresses through phiward's
proxy. A private address (an internal GitLab, a package mirror) is refused until you list its
range in `[launch] private_networks` of the user config
([configuration.md](configuration.md)). A plain HTTP request gets:
only CONNECT (HTTPS) goes through phiward's proxy; use an https:// URL for the index or mirror

An `ANTHROPIC_BASE_URL` the proxy would refuse (`http://`, this machine, a private range not
listed) stops the start; doctor warns about it. Use Mode A for a model on this machine, or list
the range. Details: [launch.md](launch.md).

**A proxy of your own that is not `http://`.** When `HTTPS_PROXY` (or `ALL_PROXY`) in your
terminal names an `https://` or `socks5://` proxy, launch cannot chain it and stops. Unset it
for `launch`, or give an `http://` proxy.

**No confinement backend.** Launch, `phiward run` and `phiward copy` need macOS
`sandbox-exec`, or on Linux the system's bubblewrap (`/usr/bin/bwrap` or `/bin/bwrap`). Without
one they refuse. phiward never runs a `bwrap` it finds on PATH: a folder early on PATH (a conda
environment, a project's `.venv/bin`) must not choose what confines the gateway. `run --remote`
runs its ssh through the gateway too, so reach a node with no system bubblewrap from a machine
that can run the gateway (a Mac, or Linux with the system's bubblewrap and Landlock ABI 2, Linux
5.19 or newer; often your laptop): `phiward run --remote HOST -- CMD`
([setup.md](setup.md#1-requirements)). A bubblewrap elsewhere (`/usr/local/bin`, NixOS) is not
used either.

**Linux below Landlock ABI 9 (the inner mode).** There Claude Code's own sandbox blocks unix
sockets, and launch passes its own `--settings`, last. So launch refuses your own `--settings`
(put them in managed settings, or in launch's trusted copy with `phiward carryover add FILE --as
settings.json --tool claude`), Claude Code commands such as `claude mcp` and `claude doctor`
(run them outside launch), and a `--` among Claude Code's arguments:
launch passes --add-dir (for [launch] write_to) or --settings to Claude Code as the last arguments, so `--` cannot be among them: drop the `--` and put the prompt last

Doctor names the mode launch would use (Landlock or inner), and checks your settings for the
inner mode.

**The login.** Each session starts with a fresh config folder, so Claude Code asks you to log in
every time. To log in once, run `claude setup-token` and set `CLAUDE_CODE_OAUTH_TOKEN` (the agent
can read it).

**A source checkout.** Launch checks phiward's installed files first. A source checkout or an
editable install has no install record: install with `uv tool` or `pipx`, or set
`PHIWARD_DEV=1` (developers only).

## Mode A: Claude Code with the hook and its sandbox

**The conversations that Claude Code keeps** (`~/.claude/projects`, `~/.claude/history.jsonl` and the
like). They hold what was said and shown in every project, also before you had phiward. The hook says:
This names what Claude Code keeps of its conversations (transcripts, saved output, typed prompts), those of
other projects too, which may hold patient data.
The agent reads its own saved output and memory with the Read tool; shell commands (`jq`, `grep`) do not
open them ([modes.md](modes.md#own-conversation)). When saved output holds an identifier, the Read tool does
not open it either, and the message says: ask the tool for less (a filter, fewer rows), so that its answer is
shown, masked, and not saved. To read an older conversation yourself, use `claude --resume` or your own terminal.

**Temporary files of another project or session** (Claude Code's temp folder, `/tmp/claude-<your user ID>`). The hook says:
This names temporary files of another project or session (Claude Code's temp folder: output of background commands, scratch
files), which may hold patient data.
The agent reads such a file through the gateway, masked, as the message says. Or copy it into the project yourself. A
session's own background output and scratch files open as usual ([modes.md](modes.md#temporary-files)).

**A sandbox opener stops the whole shell.** One of `network.allowLocalBinding` (macOS),
`allowUnixSockets`, `allowAllUnixSockets`, `allowMachLookup`, `filesystem.disabled`,
`enableWeakerNestedSandbox`, `allowAppleEvents` or `allowNestedUserNamespaces` in any settings level
means the shell is not confined, and the hook refuses every command but a gateway call. Doctor's
line "sandbox confines the shell" names the key and the file. Remove the key; run a dev server or
docker in your own terminal. Or, for a folder you are sure holds no PHI, list it in `[no_phi]
folders` of your user config: when `network.allowLocalBinding` (macOS), `enableWeakerNestedSandbox`,
`allowAppleEvents` or `allowNestedUserNamespaces` is the only cause, Bash and Monitor there get the
text check in place of the refusal ([configuration.md](configuration.md#no_phi)). The socket openers
(`allowUnixSockets`, `allowAllUnixSockets`) and `allowMachLookup` are not relaxed, nor is
`filesystem.disabled`: the service behind a socket (Docker's daemon) runs outside the sandbox. For
Docker, use a `sandbox.excludedCommands` entry (`docker *`) instead of the socket. A non-empty
`sandbox.excludedCommands` does not stop the shell: the hook checks the text of every command, and
refuses a path it cannot see ([setup.md](setup.md)).

<a id="cluster-jobs"></a>**Cluster jobs are yours to submit.** A job runs on another node with no sandbox, reads
everything you can, and writes its log where the session reads it. In Claude Code's sandbox and
under `phiward launch`, `sbatch` cannot reach the scheduler, so it fails. With an entry in
`sandbox.excludedCommands`, it could leave the sandbox: the hook then refuses `sbatch`, `srun`,
`salloc`, `qsub`, `qrsh`, `qlogin`, `bsub` and `condor_submit`. Let the agent write the job script,
then submit it in your own terminal. `squeue` and `sacct` pass. From a Mac,
`phiward run --remote HOST -- sbatch job.sh` works once you list `sbatch` in `[remote] commands`
([hpc.md](hpc.md)).

**Package caches are read-only.** Claude Code's sandbox writes only the project and the temp
folder. phiward adds no `allowWrite` for the caches, because a cache a session writes is code a
later run executes. Doctor says:
NOTE: Claude Code's sandbox keeps the package caches outside the project read-only (pip: ~/.cache/pip, or ~/Library/Caches/pip on macOS; uv: ~/.cache/uv; npm: ~/.npm), so an install that writes its cache fails with 'Operation not permitted'. Use `pip install --no-cache-dir`, or set PIP_CACHE_DIR, UV_CACHE_DIR and npm_config_cache to folders under $TMPDIR. phiward adds no allowWrite for them: a cache a session writes is code a later run executes.

Under `phiward launch` the caches are the session's own, so installs work there.

**git with credentials.** The SSH agent, SSH keys and the keychain are hidden from the session.
The session note tells the agent:
git push, pull and fetch that need the operator's SSH key or keychain run in the operator's own terminal

**`@file` mentions.** `phiward install` turns them off: a mention would put a file's text into
the prompt without a tool call the hook sees. Ask the agent to read the file with the Read tool.

<a id="files-that-hold-an-identifier"></a>**Files that hold an identifier.** Read, Edit, Write and
NotebookEdit do not open a project file with an MRN, a labelled name or date, a sample ID or a name of your
lists in it. The message names the line and the kind: Claude Code's own file tools would send it as it is, so
they do not open it. The agent reads the file in the shell instead (`cat -n FILE | cat`), where it is masked, and changes
it there (`sed` by line number, a short script). Claude Code also keeps the file that a plain `grep`, `head`, `tail`,
`sed -n` or long `cat` reads. When such a command is refused, the step is: Run it with `| cat` at its end. This includes a `!`
command that you type, and the shell lines of a custom command.
A file with a line of over 1 MiB that is not a notebook's figure could not be checked, and is not opened either.
When the values are made up (test fixtures), add the file or its folder to `[sanitize] scan_allow` in your
user config ([configuration.md](configuration.md#sanitize)).

**Grep and Glob above a protected root.** When a root sits inside the project (`./data`), a Grep
or Glob from the project folder would list it, so it is refused. Give it a subfolder that holds
no protected folder (`src/`). Doctor warns when the folder is above a root.

**Your own `--settings`.** Claude Code keeps one `--settings`. Put your own settings in your user
settings (`~/.claude/settings.json`) or in managed settings, and start Claude Code with the file
phiward writes (doctor names it).

**Files that run later.** A write to `.vscode/`, `.Rprofile`, a skill or a hook asks you first.
In `-p`, auto, `dontAsk` or `bypassPermissions` mode nobody can be asked, so it is refused: write
the file yourself.

**The hook cannot run.** When phiward's code cannot be loaded, or the hook is wired to another
event, every tool call is refused, and the agent can fix nothing. The message ends with:
"ask the operator to reinstall phiward or to run `(cd ~ && phiward install claude --user --write)`
in their own terminal". When the config cannot be used, or the hook could not decide, the
message ends with "the operator runs `phiward doctor` in their own terminal".

**A folder the agent can write on Claude Code's PATH (every platform).** The hook judges
Claude Code's PATH as a whole: every entry of it, and of each settings `env.PATH`. It refuses
every Bash call, a gateway call too, while an entry is:

- the project or a folder in it (an activated `.venv`, direnv, `node_modules/.bin`);
- a folder the sandbox may write (allowWrite, additionalDirectories), or a `[broker]` or
  `[launch] write_to` folder;
- an empty or relative entry, or one phiward cannot look at.

The message names the entry and the step, in `phiward launch`'s words. For an activated
`.venv`: run `deactivate` (or take the entry off PATH), then start Claude Code again; in the
session, use `.venv/bin/python` or `uv run`. For conda: `conda deactivate`. For any other entry:
take it off PATH (for direnv, `direnv deny`). For a settings `env.PATH`: remove the entry there.
The session note says it at the start, and `phiward doctor` shows it.

**A file tool writes into a folder on PATH.** A file tool may not write a file directly in a
folder on Claude Code's PATH, the project's `.venv/bin` or `~/bin` included (before, outside
the project it asked), also through another name of such a file (a link or a hard link).
Write the file in the project; you move it onto PATH if it belongs there. A file in a folder
below a PATH folder is not affected.

**A folder the agent can write comes before bwrap (Linux).** Claude Code's sandbox runs the
first `bwrap` and `socat` on its PATH (2.1.346 and newer: the system's own first, when there is
one; the hook asks the same of the PATH with every version). The hook counts no Bash call as confined while one of
these comes before them:

- a project folder, or a link in the project that leads elsewhere;
- an empty or relative entry;
- a folder the sandbox may write, or a link through one;
- an entry phiward cannot look at.

The message names the entry. For a PATH from the shell, the step is to start Claude Code again
from a shell that leaves the entry out (a project's environment: deactivate it first). For a
settings `env.PATH`, the step is to remove the entry there. The same holds for
`LD_LIBRARY_PATH`, `LD_PRELOAD` and `LD_AUDIT` when they name a place the agent can change,
because bwrap would load a library from it.

The same rules cover bwrap's libraries: its `lib/` and `lib64/` folders, each entry at their
top (a link by where it leads), and the loader's own folders there (`glibc-hwcaps`, `tls` and
the machine's own, such as `x86_64-linux-gnu`). Not the rest of the tree: the loader does not
search `lib/python3.x`. A `bwrap` with a second name, in a folder another account owns, with a
`lib/` the agent can change, or with a link in `lib/` that leads, at any step, out of bwrap's
folder to a place another account or the agent can change (or to nothing) ends with "installs
bwrap again in a folder only they can write". One that every account may write ends with a
`chmod -R go-w` step. One a group may write is refused too, with `phiward setup` as the step: it offers `~/claude-env` (the
default), the `chmod -R go-w`, or to accept that group for that folder (`[shell]
group_writable_ok`; then it is a doctor warning, "a member of group G could change the bwrap
that confines your shell"). For a bin folder with another name (setup's
`~/claude-env/sandbox-bin`), the `lib/` beside it is judged too. So is each folder the program
or a library it loads names (its RUNPATH or RPATH, as with Homebrew on Linux, and the folder of
its own loader), with the way to it. A bwrap whose folders phiward cannot read this way (an ELF
file it cannot read, a relative or empty RUNPATH entry, `$LIB` or `$PLATFORM`), or that names
a folder holding the project or the home folder, ends with
"installs bwrap again in a folder only they can write". A file tool may not write that
bwrap's `bin/`, `lib/` and `lib64/` folders or the folders it names, also while the bwrap is refused, nor a `bwrap` or `socat` into any
PATH folder, nor anything in `~/.phiward`, nor a bash, zsh or tcsh start
file. A planted bwrap also overrides the text check that
`excludedCommands` and a no-PHI folder would give: no Bash call counts as confined.

**A bubblewrap that cannot hide a socket** (Linux). `install claude --write` refuses: wired,
every Bash call of a session would fail. The step depends on the machine. On x86_64 it is
`phiward setup` in your own terminal: it offers `~/claude-env` with a newer bubblewrap (a
minute or two; it downloads what it needs). setup makes `~/claude-env` on x86_64 only. On aarch64, and
where Claude Code 2.1.346 or newer finds the system's old bubblewrap (it runs that one), the step is setup's `[shell]
old_bubblewrap`, `phiward run --remote` from your laptop, or the admins' `dnf update
bubblewrap`. Elsewhere it is `phiward run --remote` or the admins' update. When `~/claude-env` is made but
your shell's PATH does not have it yet, the step is `exec $SHELL -l`, then install again. With
`[shell] old_bubblewrap` (the last resort, [hpc.md](hpc.md#claude-code-on-the-login-node))
install writes. Settings an earlier install wrote without the sockets make each session start
say "phiward changed": quit Claude Code, run `phiward setup`, then `exec $SHELL -l` and
`claude --continue`. `! phiward setup` inside Claude Code is refused: setup needs your terminal.

**`--block-outside-reads` and an unknown Claude Code version.** `install claude --write
--block-outside-reads` refuses when `claude --version` gave none or an older one; without a
version, the wiring also leaves out the protected patterns. phiward reads the version only from
a `PATH` folder no other account can write. install first makes the folder of `claude` and the
folders above it inside your home folder writable by you alone (with umask 002, `~/.local/bin`
is group-writable), and names what it cannot change: your home folder (`chmod go-w ~`), another
account's folder, a link.

**The guard files.** A file tool's write to the phiward config, Claude Code's settings or
`.mcp.json` is refused. The operator changes these in their own editor or terminal.

**Loader variables.** A project whose Claude Code settings set `env.LD_*` (or another loader key)
gets a line in the session note with the key names, ending "tell the operator". Doctor names
them too ([threat-model.md](threat-model.md)).

## The gateway: `phiward run` and `phiward copy`

**A program not on the broker's PATH.** The broker keeps the PATH of the terminal that started
it, and finds the listed programs on it once, when it starts. Doctor warns about each listed program it does not find there. Start the broker again from a
terminal where the program works (after `conda activate`), or list the program by its full path.
A program you do not use (setup's `@genomics` lists several): remove it from `[broker] commands`.

**The config changed.** The broker refuses requests after any change to the config, the pins or
the listed programs (one changed, or one added to a listed folder or earlier on the broker's
PATH). Check the change, run `phiward pin`, and restart the broker. `phiward doctor` warns when the running broker's config
is not the current one, and says when it cannot tell (an older broker).

**phiward's code changed.** The broker refuses requests once phiward's installed files are not the
ones it started with (an upgrade does this), or cannot be read. Restart it:
`(cd ~ && phiward broker --service --write)`, or stop and start `phiward broker`. If phiward was
removed, or the broker still refuses after the restart, install phiward again first.

**A copy out of a root.** A copy may not take protected data out of the protected folders:
the destination is not inside a protected path of the user config; results leave a root only as `phiward run` output (counts and summaries)

**A write place and PATH.** A `[broker] write_to` folder, a `[launch] write_to` folder and a
copy's destination may not be a `PATH` folder, hold one or be inside one: a program there loads
code from its subfolders. Two cases have a step of their own:
- Your home folder (or a folder above it) on `PATH` makes every folder in your home folder count
  as inside a `PATH` folder. The message says why and ends:
  take that entry off PATH and keep programs in ~/bin
- An empty, relative or `..` entry on `PATH` names a folder by where your shell stands (you may
  stand in a results folder later) or by a link on the way, so no write place is known to be
  safe. The message ends:
  so programs there could run later; remove it from PATH, then start Claude Code or your
  terminal again
  For a `[launch] write_to` folder, these words are the reason in launch's own message for the
  entry, which ends "fix or remove it in [launch] write_to of the user config".

**Linux below Landlock ABI 2.** The gateway uses Landlock as a second layer for its writes and
runs nothing without it. It needs Linux 5.19 or newer with Landlock turned on
([setup.md](setup.md#1-requirements)). The broker checks this when it starts, and its start line
says so. Then it refuses every request at once, with exit 3, before any gateway starts:
`refused: the gateway cannot run on this host: REASON`. REASON says that Landlock is not
available to the broker, that it is turned off at boot (`lsm=`), or that the kernel has only ABI
1. Every request gets this line, dry runs and requests with wrong arguments too. The line names
the safe way: reach this host from a machine that can run the gateway (a Mac, or Linux with the
system's bubblewrap and Landlock ABI 2): `phiward run --remote HOST -- CMD`, or `phiward copy`
there.

More messages of `run` and `copy`: [daily-use.md](daily-use.md#when-a-command-is-refused).
