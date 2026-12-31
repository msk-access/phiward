# HPC: Kerberos, mounts, `copy` and `run --remote`

- **For:** people whose agent runs on their own computer (a Mac in the examples), in a Claude Code
  session (Mode A) or under `phiward launch` (Mode B), and who reach an HPC cluster with a
  Kerberos ticket and a shared SSH connection (`kinit`, then `ssh -fN`).
- **You will have:** the agent working with HPC through the gateway, with masked output.

**Use one host name everywhere:** the `Host` in your `~/.ssh/config`, the `Host` in phiward's
ssh config, `[remote] hosts`, and the host part of `[copy] remotes`. `ControlPath ~/.ssh/cm-%C`
matches only when `HostName`, `User` and `Port` are the same in both ssh configs.

**The rule:** the agent may work with HPC, but protected data reaches the model only masked.
Hence two paths:

| Path | Who holds your ticket and SSH connection | What comes back to the model |
|---|---|---|
| The agent's own shell (`ssh cluster cat …`) | nobody: it fails, because the sandbox (Mode A: Claude Code's; Mode B: phiward's) hides your keys, config and connection socket. With phiward's hook alone and no sandbox it would not fail. | nothing |
| The gateway (`phiward copy`, `phiward run --remote`) | your broker, outside the sandbox | masked output |

How a remote run goes:

```mermaid
sequenceDiagram
  participant A as The agent (sandboxed)
  participant B as Your broker (your computer)
  participant S as Your shared SSH connection
  participant C as The cluster
  A->>B: phiward run --remote hpc -- squeue -u you
  B->>S: the listed program, through your connection
  S->>C: runs as you
  Note over C: Nothing confines the command on the cluster: keep to counts
  C-->>B: output
  B-->>A: output, with protected paths and names masked
```

## One-time setup

The easy way: `phiward setup`, answer yes to the HPC question, and give the cluster's short
name, login host, your user name and your work folder. It writes phiward's ssh config and the
`[copy]` and `[remote]` settings, and prints the lines for your `~/.ssh/config`. When phiward's
ssh config sends that name to another host or user than your answers, setup says so and
offers to fix its own file ([setup.md](setup.md#the-hpc-questions)). Then do step 4 below.
The steps by hand, which do the same:

Use one host name everywhere below (here `hpc`).

1. In `~/.ssh/config`, add these lines to your existing entry for host `hpc` (keep its
   `HostName`, `User` and `GSSAPIAuthentication` lines):

   ```
     ControlMaster auto
     ControlPath ~/.ssh/cm-%C
     ControlPersist 8h
   ```

2. Write phiward's own ssh config, `~/.config/phiward/ssh_config`, with the **same** `Host`,
   `HostName`, `User` and `ControlPath`, and `ControlMaster no`:

   ```
   Host hpc
     HostName <login host>
     User <you>
     ControlPath ~/.ssh/cm-%C
     ControlMaster no
   ```

   `%C` stands for the host, user and port, so they must be the same in both files.
3. Edit `~/.config/phiward/config.toml`.
   - In the `[copy]` section, add `ssh_config = "~/.config/phiward/ssh_config"`, and make sure
     `remotes` holds your HPC work folder. `setup` may have made this section already: **do not
     add a second `[copy]` section**; a second one makes the file invalid.
   - Add a `[remote]` section at the end:

   ```toml
   [remote]
   hosts = ["hpc"]
   commands = ["squeue", "sacct", "sinfo"]
   roots = ["hpc:/data/protected"]
   ```

   Then run `phiward doctor`: a mistake in the file shows as a `PROBLEM`. If the broker runs
   already, restart it: it refuses requests after the config changes, until you do
   ([setup.md](setup.md#change-the-setup)).
4. Before each session that uses HPC, in Terminal:

   ```bash
   kinit you@REALM
   ```

   ```bash
   ssh -fN hpc
   ```

5. Test it:

   ```bash
   phiward run --remote hpc -- squeue -u you
   ```

The sections below explain what each part does and allows.

## What the session can never use

- your Kerberos ticket caches **that are files**: the file `KRB5CCNAME` names, on Linux
  your `krb5cc_<uid>`, `krb5cc_<uid>_*` and `krb5cc_<uid>.*` files in `/tmp`, `/var/tmp` and
  `/dev/shm`, on macOS any `krb5cc*` file in `/tmp`, `/var/tmp` and the per-user temp folder,
  and `/run/user/<uid>` on Linux. A cache kept by the macOS credential service (`API:`, the default when `KRB5CCNAME` is not set) or by
  the Linux keyring or KCM is not a file; Mode B blocks the Linux keyring, and `doctor` warns
  when your cache is not a file ([modes.md](modes.md));
- `~/.ssh` (keys, config, known hosts), the SSH agent, and the socket of your shared connection
  (outside unix sockets are refused).

## Mounted HPC storage

Put the **mount path** of protected HPC folders in your protected roots (for example the folder
where the cluster's protected storage is mounted on your Mac), with `phiward setup` or in the user
config. On Linux, phiward also protects other mounts of the same data that it can see (alias
mounts). **On macOS it does not detect them:** list every mount path of the data as a root. `phiward run -- CMD` on that data runs through the broker, with masked output.

## Your shared connection holds the login

Every request to HPC (a copy to or from a remote, `run --remote`) goes through **your shared SSH
connection**. You start it; phiward's ssh joins it through its control socket, which needs no key
and no ticket. So:
- no request can read `~/.ssh` (keys, config, known hosts), a ticket cache or a keytab;
- a request has **no network** except that one socket, and only the system `ssh`, with options
  phiward fixes (no forwarding of any kind), ever talks to it;
- if the connection is not running, the request is refused with a message. phiward never logs in
  by itself.

The socket carries your full login: a program that could speak ssh's protocol on it could ask
your connection for forwarding or new channels. That is why nothing but the system ssh touches
it (rsync does not), and why phiward trusts a socket only when it is yours, is not a link, and
lies under `~/.ssh` (or `/run/user/<uid>`) in folders that only you can write: a socket the agent
made first somewhere else is refused. On Linux a request also gets fresh, empty `/tmp`, `/var/tmp` and
home folders, so the sockets there are out of reach; a socket in another folder you can write
(for example `/scratch`) that was renamed after it was made is not, but only ssh runs there.
Files your ssh config `Include`s from your home are not visible to it on Linux.

Keep phiward's ssh config outside `~/.ssh`. Its `ControlPath` must be under `~/.ssh`
(setup step 2).

`[remote] use_shared_connection = false` turns this off: ssh then logs in itself, so a request
can read your key or ticket and has the network. The agent still cannot choose ssh's options or
the paths, but a bug in ssh or rsync that the other end exploits could then reach a credential.

## `phiward copy`

`phiward copy SRC... DST` copies without printing names. The destination must be inside one
of your protected roots (by its real path, with no link on the way, and not a pattern match or a
`.claude` or `.git` folder), or under a remote you approved in the user config. What Claude Code
or git reads from a folder (a `.claude` folder, `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`,
`.mcp.json`, `.git`) is not copied to this machine: a local copy whose source is or holds one is
refused (copy without it), and a pull skips them. A push refuses a source that is or is inside
one of them (`proj/.git/`, `proj/.claude`, a link to one) and skips them inside what it sends:

```toml
[copy]
remotes = ["hpc:/work/yourname/project"]
ssh_config = "~/.config/phiward/ssh_config"
push_limit_gib = 5        # a larger push is yours to do (default 5)
```

A remote must name a **work folder** on the cluster: not `/`, not a folder just below it
(`/home`, `/data`), not a home folder (a folder named `home`, `home1`, `homes` or `users`, or
one just inside it, wherever it is: `/home/you`, `/gpfs/home/you`), and not inside a dot-folder
(`.ssh`, `.config`). `setup` refuses these, and `copy` ignores such a remote. A copy never goes
into a dot-folder either. A push to your home folder could otherwise plant your login files
there; if your cluster names home folders another way, name a work folder yourself.

Copies may go:
- from an unprotected folder (the project) to an approved remote, under a `[remote] roots`
  folder;
- from a protected folder to a protected folder or to an approved remote, under a `[remote]
  roots` folder;
- from an approved remote to a protected folder.

Give local paths in full: a local path with a `..` part, or one that starts with a quoted `~`,
is refused. A push goes only under a `[remote] roots` folder, where remote output is masked;
with no remote root, every push is refused (setup makes each new copy remote's folder one). Locally,
what lands is inside a protected root. On the cluster it is masked only under `[remote] roots`,
and a link there can carry a push outside one.

**A push** (local sources to a remote) does not use rsync. A source may be any file or folder
that is not a credential, not above one, and not in `/dev`, `/proc` or `/sys`. Your broker checks each source,
resolves it once, opens it without following links, and sends what it reads as a tar stream to
`tar -x` in the remote folder (made if missing). So:
- a link put on a source path after the check makes the push stop; nothing behind it is sent;
- links, special files and files with a second name (hard links) inside a source are skipped and
  counted, never followed;
- files that a shell, ssh or a tool reads at login or when you enter a folder are skipped and
  counted, at any depth: `.ssh`, `.bashrc`, `.profile`, `.zshrc`, `.gitconfig`, `.envrc`,
  `.config`, `.local`, `.ipython`, `.Rprofile` and similar; and every name that starts with `.`
  at the top of the destination. Copy them yourself if you need them there;
- what Claude Code or git reads from a folder (`.claude`, `CLAUDE.md`, `CLAUDE.local.md`,
  `AGENTS.md`, `.mcp.json`, `.git`) is skipped and counted at any depth. These names and the
  login files are compared in any letter case (`.GIT`, `.RPROFILE`). A source that is or is
  inside one of them is refused, as a local copy refuses it; the `.claude` that holds Claude
  Code's worktrees (`.claude/worktrees/NAME`) does not count for a source in one. Names cannot tell a folder that is laid
  out as a git repository under another name (`HEAD`, `config`, `objects`): read what an agent
  pushed before you run git there;
- the remote side cannot ask for anything: the stream goes one way;
- `src` lands as `DEST/src`, `src/` and `src/.` land as its contents; the destination is a
  folder. One file with a destination that ends in its own name (`copy results.tsv
  cluster:/work/results.tsv`) is refused, since it would land in a new folder `results.tsv`: name the folder (`cluster:/work`).
  A login folder given as its contents (`sub/.ssh/`, `sub/.config/.`) is refused, since
  its files would land without its name: push the files you need by name, or copy them into a
  folder with another name first. The rules above still apply to what you send that way: a file
  of the list (`.envrc`) is skipped at any depth, and one whose name starts with `.` is skipped
  when it lands at the top. Only the folder named counts: `~/.julia/dev/PKG/` is pushed;
- every push sends everything named (no resume), but **files that exist on the cluster are
  kept, never replaced**, and pushed files arrive without the executable bit (`0644`; folders
  `0755`): an agent cannot replace a job script you run later. To update a file there, delete
  it yourself first, or `chmod +x` a script you pushed;
- over `push_limit_gib`, the push is refused: copy it yourself.

The result is counts (`copy sent: files=N folders=N skipped=N`, then what `skipped` covers) and whatever the remote side
prints, masked like `run --remote` output (your `[remote] roots` included).

**A pull** (remote sources to a protected folder) does not use rsync either: `tar -c` on the
remote streams through the shared connection into phiward's own extractor, a file in the
installed package (`phiward/tar_extract.py`, run by path with phiward's Python), in the gateway
profile. It writes only inside protected roots, reads no credential and has no network at all.
Every pull sends everything named (no resume); files that exist in the protected folder are
kept, never replaced. The destination is a folder, but one file with a destination that ends in its own name (`copy cluster:/work/results.tsv
~/data/patients/results.tsv`) lands under that name, unless a folder has it. Under another name (`count1.tsv`) it lands in a folder of that name. What the remote sends lands inside the protected
folder: plain files and folders only; links and special files are skipped. A file or folder
that cannot be made or written in full there (no permission, no space) fails the pull. A
partly written file is removed, and the rest is still written. A stream that ends early (a
dropped connection, a killed remote tar) stops the pull and fails it: the file being written
is removed, and the files that arrived whole before it stay.

Each file is written under a hidden name of its own (`.phiward-part-` and a random suffix) and
gets its real name only once it is whole. So a pull that is killed partway (a cancel, a broker
stop) leaves no partial file under the real name, and the next pull writes that file again. It
leaves the hidden file, which no later pull removes: delete it yourself when no pull runs.
Until you do, a push or a copy of that folder sends the hidden file too. A pull killed just as
a file got its name can leave that file with the hidden name as a second name: a push skips it
and counts it with the files that have a second name, until the hidden file is deleted. The
protected folder must be on a file system with hard links: on one that refuses them (exFAT,
for one), each file fails. A share that a Mac mounts over SMB may refuse them too: pull into a
folder on the Mac's own disk, then copy the files to the share.

A remote path may hold only letters, digits and `. _ + - /`, so it is one plain word for the
remote shell. An argument with a `:` before its first `/` is remote, as rsync reads it: write a
local name with a `:` as `./name`. A source that is or holds a credential (`~/.ssh`, your home)
is refused. A copy between two remotes is refused.

<a id="remote-run"></a>
## `phiward run --remote HOST -- CMD`

Your broker runs CMD on the host through your shared connection, and masks what comes back.

```toml
[remote]
hosts = ["cluster"]                     # hosts the agent may name
commands = ["squeue", "sacct", "sinfo", "wc", "du"]   # programs it may run there; empty = none
roots = ["cluster:/data/protected"]        # protected paths on the host, masked in the output
```

```bash
phiward run --remote cluster -- squeue -u yourname
```

- Only hosts in `[remote] hosts` and programs in `[remote] commands` are allowed, and only
  when `[remote] roots` names at least one folder for that host. These keys
  come from your user config only; a repo config cannot set them. The program is one bare name.
  Every word reaches the remote shell quoted, so `;`, `$()` and the like are plain text there.
  A word with `!`, a newline or another control character is refused: a csh or tcsh login
  shell expands `!` even inside quotes.
- **Nothing confines the command on the cluster.** It runs as you. The list of commands is what
  limits its effects there. Each program you add is a decision: `sbatch` submits a job that can
  run anything, and `cat` or `head` print contents, which masking does not hide beyond names and
  identifiers.
- The output is masked like local gateway output: your protected roots, the names under them,
  identifier patterns, names files and packs, plus every path under `[remote] roots`, in its
  absolute spellings (`//`, `/./`). A word with a `..` part is refused. After a remote root, the rest of the path up to a
  tab or the end of the line is masked, since a name may hold spaces: put counts before paths
  (`wc`, `du` do).
- <a id="remote-names"></a>**A name printed without its path is masked too**, as `<ENTRY>`: what
  `ls /data/protected` prints, or a sample's name inside a job's name (`squeue`, `sacct`). For this
  the broker lists the names of the files and folders under the host's `[remote] roots`, with
  `find` over the same connection. It reads names only, never what a file holds. The names stay in
  the broker's memory: they are in no file, and neither the agent nor the log gets them.
  - The listing runs on the login node, for 45 seconds at most. The first remote run on a host
    waits for it. A later run starts a new one beside it when the last is older than 10 minutes
    (longer when the last one took more than 30 seconds).
  - The upper four levels come first. When the listing is cut short, after 45 seconds or at
    [`[sanitize] inventory_limit`](configuration.md#sanitize) names, each run says so: a name in a
    deep folder may then be shown. A run says the same when a folder of `roots` is not there or cannot be
    read: check its path.
  - When the listing cannot start (the connection is down), the run is refused.
  - `squeue` prints 8 characters of a job's name, and `sacct` 10. A word there of 8 characters or more that a
    listed name starts with is masked as well. A shorter part (`align_Re` of `align_Reyes_Omar`) is not.
  - **Not covered:** a file or folder made since the last listing, a name shorter than 4 characters
    (6 when it is only digits), and what is in a folder you cannot list or behind a link that
    leads out of the root.
  - An everyday word that is also the name of a file or folder there is masked as well, as in local
    output. So name the protected folder in `roots`, not a whole project with its code.
- **A row of a table printed without its header line** (`tail cohort.tsv`, `grep`) is masked by its column too.
  For this the broker first reads the first lines of the files that the command names, and with a `grep` those of the
  files below its folders whose name holds `.csv`, `.tsv`, `.tab`, `.txt` or `.maf`, and then of those with no ending.
  It reads 500 files and takes 10 seconds at most. When there are more, or it cannot read them, the run says so
  ([what is not covered](configuration.md#rows-without-header)).
  - **Not covered:** columns that a command picks without the header line, or prints with spaces between them
    (`awk '{print $1, $4}'`), and a file that a shell command names from another folder
    (`sh -c "cd /folder && tail c.csv"`, when `sh` is in `[remote] commands`). The names and dates in such rows are
    shown, and the run does not say so. List the table in [`names_from`](configuration.md#own-table). Or give the
    file's full path, and print whole rows.
- **A sample's name in the header of a VCF or BAM file** is masked in the header's lines, and in what
  `bcftools query -l` and `samtools samples` print ([configuration.md](configuration.md#sample-names)).
- It uses the system `ssh` through the shared connection's socket with no ssh config
  (`-F /dev/null`: the socket is all it needs), or, with `use_shared_connection = false`, with
  `-F` your `[copy] ssh_config`. Either way with `BatchMode=yes`, no proxy or local command, no
  forwarding, no terminal.
- **A run that stops early stops on the host too.** Without a terminal, sshd sends a remote
  command no signal when ssh goes, so phiward starts a small `sh` watchdog beside it: when the
  host's sshd closes the session (Ctrl-C, the broker stops), the command and what it started get
  SIGTERM, then SIGKILL a second later. When the network drops, sshd closes the session only once
  it notices the connection is gone, which can take long: check on the host before you run the
  command again. At the normal end of a run, the watchdog also ends a background process the
  command left behind in its process group (`nohup x &`). A process that starts a session or a
  process group of its own (`setsid`, `tmux`, a job `sbatch` submits, a shell with job control)
  is not ended. Your login shell still runs the command, so its functions (`module`, say) work
  as before, and the command's stdin is empty, as before. Your login files do not get that
  empty stdin: a line in them that reads stdin (`read`, a tool that asks) waits until Ctrl-C.
  Without the shared connection, ssh reads your ssh config: phiward passes `StdinNull=no` to a
  remote run's ssh that knows it, so a `StdinNull yes` there does not end the run at once. A
  push keeps that setting. Its stream starts with a fixed line, and the host refuses a push
  whose first line does not arrive, so a `StdinNull yes` that applies to a push (also under
  `Match command`) makes it fail, never look sent.
- **Tested against a real cluster** from macOS: remote runs, a push, a pull into a protected
  folder, a refused push of `~/.ssh`, the session's own `ssh` failing, and a refusal with the
  shared connection stopped.

### Remote roots and hosts

A `[remote] roots` entry is `HOST:/path` (it applies to that host only) or `/path` (it applies
to every host). `phiward setup` writes the `HOST:/path` form. A run on a host, and a push to it,
need a root for that host. Remote output is masked by every root, whatever host it names.
Two short names for one cluster (a login and a transfer node) are two hosts: give a root for
each. When the config reaches two or more hosts, `phiward doctor` warns about a `/path` entry
and names the `HOST:/path` edit. An older phiward refuses the `HOST:/path` form: update phiward
on every machine that reads your home.

### When the ssh config changes

The broker refuses every request after `[copy] ssh_config` changes, and a request to a host
that ssh now sends to another account (for example through an `Include`), or for which ssh
cannot say which account it reaches, until you restart it.
A shared connection that is still open keeps the account it logged in with. Close it before you
change the host or the user (`ssh -O exit HOST`), then log in again. With `ControlPath
~/.ssh/cm-%C` (or `%h`, `%r`) the socket's name follows the host and the user, so after the
change `ssh -O exit HOST` looks for a new name: close the old one by its socket
(`ssh -S OLD-SOCKET -O exit HOST`; `ls ~/.ssh` shows it, and `ssh -G HOST | grep controlpath`
before the change names it). `setup`, `doctor` and the
broker ask ssh with `ssh -G`, which also runs the `Match exec` commands of your ssh config. The
broker and `doctor` run it in the gateway: no network, no unix socket (no SSH agent or shared
connection), and no write outside a scratch folder. ssh's answer goes to files the gateway
cannot write. On Linux, ssh there reads your user name from a passwd file phiward writes for
it. A `Match localnetwork` sees no network there: the broker cannot tell which account it would
choose on your real network. Do not use it to choose the account of a host phiward reaches.
`setup` runs it in your terminal, as your own `ssh` does. A request through the shared
connection gives ssh no config at all: the socket is all it needs. Each `ssh -G` of the
broker runs in a process group of its own: when it does not answer in 10 s, on a Ctrl-C, or
when the broker stops, ssh and what its `Match exec` started end together. In `doctor` and
`setup` it runs in your terminal's process group, as your own `ssh` does: a Ctrl-C or a closed
terminal ends ssh and what its `Match exec` started. After 10 s with no answer, only ssh ends
(on Linux, doctor's gateway ends with it, and so does what its `Match exec` started).
When the broker's `ssh -G` ends, a process its `Match exec` left in the background in ssh's
process group ends with it. In `doctor` and `setup`, as with your own `ssh`, such a process
runs on in your terminal's group (on Linux, doctor's gateway ends it when ssh ends).

phiward protects `[copy] ssh_config` from sessions, but not a file it includes. `phiward doctor`
asks ssh which files it reads for each host (`ssh -G -v`). It warns about an included file, or
one an `Include` names that does not exist yet, that is not under `~/.ssh` or the folder of
your user config (when `PHIWARD_CONFIG` is not set), that is reached through a link, or that
another account or group can change. Such a file can run commands as you and send copies to
another account. Move it under `~/.ssh` (mode 600) and change the `Include` line, or remove
the `Include`. The warning names the file only with `--show-paths`, in your own terminal.
This check is best effort against a config that runs code: a `Match exec` writes into the
same messages of ssh that `doctor` reads. A whole line it adds only adds a file to check. When
a line looks cut or changed, or ssh names a file that is not ASCII (it escapes the name),
`doctor` warns that it could not check, and never takes that as fine.

## Claude Code on the login node

You can also run Claude Code on the HPC login node itself, as one user without admin rights.
Its sandbox then confines the shell there (Mode A), with phiward's hook. The gateway works there
only on a kernel with Landlock (see below). **Check first that your centre allows it:** many allow
agents only on compute nodes, inside a job ([your centre's rules](hpc-rules.md)).

| Your node (`uname -r`, `bwrap --version`) | The hook and Claude Code's sandbox (Mode A) | The gateway (`phiward run`, `copy`) |
|---|---|---|
| Linux 5.19 or newer, a bubblewrap that hides a socket | yes | yes |
| RHEL 8: kernel 4.18 | yes, with a bubblewrap that hides a socket (below) | no: run the agent on your laptop and use `phiward run --remote` |

What the node needs:

- **Landlock ABI 2 or newer** in the kernel (Linux 5.19 or newer) for the gateway: `phiward run`
  refuses to run without it. A RHEL 8 node (kernel 4.18) has no Landlock: there the hook and
  Claude Code's sandbox work, and the gateway does not. `phiward doctor` says which.
- **A bubblewrap that can hide a socket**, with user namespaces. The settings `install` writes
  hide the Docker and Kerberos KCM sockets from the shell. A bubblewrap that cannot hide a
  socket fails every Bash call there ("bwrap: Can't create file at
  /run/.heim_org.h5l.kcm-socket: No such device or address"). Measured: bubblewrap builds
  before 0.4.0-3.el8_10 on RHEL 8 cannot; 0.4.0-3.el8_10 and newer releases can. RHEL
  9.0-9.6's 0.4.1 and later RHEL 9 builds are not measured; phiward checks the machine itself. The version number does not tell, so
  phiward asks the bubblewrap itself: setup's first screen, `phiward doctor` and
  `install claude --write` run the bubblewrap Claude Code runs on a socket phiward makes for
  it. Where it cannot, install writes nothing and names `phiward setup`.

  Claude Code 2.1.346 and newer runs the system's bubblewrap when there is one, whatever is first
  on PATH (measured on RHEL 8). So where the system has an old one, way 2 helps only Claude Code
  2.1.345 and older. An update of Claude Code can turn a "yes" into a "no": run `phiward doctor`
  after one. setup and install read your Claude Code's version, and offer only what works with it.

  Your ways, best first:

  1. the admins run `dnf update bubblewrap`;
  2. for Claude Code 2.1.345 and older, or a node with no system bubblewrap: `phiward setup`
     makes `~/claude-env` with a newer bubblewrap from conda-forge, without
     admin rights, on x86_64 only (a minute or two; it downloads the pinned micromamba itself
     when it is missing; [setup.md](setup.md#setup-can-fix-mode-a-linux-no-admin-rights)).
     One `~/claude-env` serves every node that shares the home folder. A node with no
     internet gets it from a bundle ([below](#no-internet-on-the-node-the-bundle));
  3. the last resort, when neither works: setup offers `[shell]
     old_bubblewrap` in your user config ([configuration.md](configuration.md#shell)). The
     sockets then leave the sandbox's lists and the permission rules on every Linux node of
     this home (the hook still refuses a file tool that names them), and only Claude Code's
     seccomp filter for new Unix sockets keeps a shell command from them. Each session start
     and `phiward doctor` say so. Check the filter once: ask the agent to run
     `python3 -c 'import socket; socket.socket(socket.AF_UNIX)'` in Bash. It must fail with
     "Operation not permitted"; if it works, do not use Mode A on that node. On a node whose
     bubblewrap hides a socket, doctor says when the key is no longer needed, and setup offers
     to remove it.
- **`claude` in a folder only you can write.** With umask 002, `~/.local/bin` is
  group-writable, and phiward does not read `claude --version` there (the wiring would leave out
  the protected patterns). `phiward setup` and `install claude --user --write` make it and
  `~/.local` writable by you alone, and say so; a home folder others can write stays as it is
  (`chmod go-w ~`).
- **socat on the PATH.** Without admin rights, `phiward setup` offers to make `~/claude-env`
  with socat when Mode A works and socat is missing ([setup.md](setup.md)), and the env it makes
  for the bubblewrap holds socat too. (`sandbox.socatPath` would name it too, but Claude Code
  reads it only from managed settings.) For the release check below, the folder must pass
  phiward's rule for a PATH folder (no other account can write it or a folder above it), for
  example `~/claude-env/sandbox-bin` or `~/phiward-sbx/tools/bin`.
- **Claude Code 2.1.295 or newer**, as everywhere. It tells the hook which MCP server each tool
  belongs to. `bash tools/check-claude-mcp-source.sh` (from a phiward
  checkout) shows what yours sends.

### Install on the node

In your own terminal on the node (bash, the usual login shell), one line installs phiward and
starts `phiward setup`:

```bash
sh -c "$(curl -fsSL https://raw.githubusercontent.com/msk-access/phiward/v0.2.0/install.sh)"
```

It asks once before it writes. It runs with umask 022, so the folders it makes are writable
by you alone, also where your umask is 002. It downloads uv's release archive and refuses it
unless its sha256 is the one the script pins (it needs `sha256sum` or `shasum`). uv then
installs phiward with a Python of its own, and setup starts in your home folder. uv takes
phiward from PyPI and checks it by TLS only (no pinned sha256). When it says that uv's bin
folder is not on your PATH, open a new terminal (`exec $SHELL -l`) after setup, before the
steps below. It needs internet. The [bundle](#no-internet-on-the-node-the-bundle) carries
only the sandbox tools, for a node where phiward is already installed. If `/tmp` is mounted noexec, it says so:
run it again with `TMPDIR` set to a folder of your own. It refuses a bin folder that others
could change (through a folder or link on its path), before its question. It names the first
folder that fails and a step that works: `chmod go-w` on a folder of yours; for a folder of
another account (a root-owned `/scratch` that its group may write, for one), run it with your
account's own home folder as `HOME`, or ask the admins to remove group and other write.

In tcsh, which has no `$(...)`, run it through bash:

```bash
bash -c 'sh -c "$(curl -fsSL https://raw.githubusercontent.com/msk-access/phiward/v0.2.0/install.sh)"'
```

To read the script before it runs, download it, compare its sha256 with the one in the
release notes of that version, then run it:

```bash
curl -fsSLO https://raw.githubusercontent.com/msk-access/phiward/v0.2.0/install.sh
```

```bash
sha256sum install.sh
```

```bash
sh install.sh
```

Without the installer, the steps are those of the [quick start](quickstart.md#1-install-phiward).

Then, in your own terminal on the node, open a new terminal (`exec $SHELL -l`), so that the bare
`phiward` below is found. Then:

1. `(cd ~ && phiward setup)` (the installer has started it already): protect the data folders as
   roots. On Linux, protected patterns make the
   hook refuse shell commands, so use roots.
2. `(cd ~ && phiward install claude --user --write)`. It writes the hooks and sandbox entries into
   `~/.claude/settings.json`, and the file for `claude --settings`.
3. Start Claude Code with that file, for example with an alias in your own shell startup file:
   `alias claude='claude --settings ~/.config/phiward/claude-settings.json'`. With it, the
   sandbox is admin-required without admin rights: a repository's settings cannot turn it off,
   exclude commands or add writable folders.
4. Start the broker in a terminal of its own on the node, and run `phiward doctor`.

Brokers on several nodes may share your home folder and its cache. Each uses a scratch folder
and a status file of its own, and removes only its own. `doctor` reads only the status of this
node's broker: a broker that serves the spool from another node shows as "running (on another
host)", and doctor cannot check its version or config there (`doctor --headless` is not ready
on that node). Run the agent, and `phiward pin`, on the broker's node: elsewhere pin cannot see
the broker's PATH and finds the programs on the shell's own. Containers with one host name and
one home folder each keep a status file of their own too: on Linux its name has the container's
PID namespace. A known limit: two brokers in one PID namespace with the same host name, home
folder and spool path but different spool folders share one status file and write it in turn
every 2 s, so doctor there shows each one's status in turn, and `phiward pin` may approve the
programs on the other broker's PATH. This is rare, and safe: each broker checks every request
against its own config and approvals, so after such a pin this broker refuses requests (once it
restarts) until you run `phiward pin` again. A broker that was killed leaves its
scratch folder: the next broker on that node removes it. `doctor` counts the scratch folders of
brokers on other nodes (`doctor --show-paths` names them); remove one by hand only when no broker runs on that node any more.
The broker holds its scratch folder by a lock (`flock`), so the cache must be on a file system
that takes one (Lustre: mounted with `-o flock`); where it cannot, the broker does not start and
says why. Point `XDG_CACHE_HOME` at a local folder of the node if needed. Where a folder's lock
cannot be checked, the broker leaves the folder, and `doctor` lists it too.

Login nodes that share your home folder each keep their own pins file, named by the node's host
name: `pinned/<node>.toml` next to your config. The name is in lower case, as host names do not
tell case apart: two names that differ only in case are one node. On a Mac the name is the local
host name (System Settings > General > Sharing); a Mac with none pins nothing until one is set.
`phiward pin` on a node writes only that node's file, with the programs as that node finds them
and the protected folders it finds, so two nodes that pin at the same moment never undo each
other, and a running broker on another node goes on. Two pins on one node (from two repos, or
setup) take turns: each holds a lock while it writes. The lock is on the node's own disk, in
`/tmp/phiward-<uid>/`, because a home folder on NFS or Lustre may not lock at all. It is the
same folder for every shell, whatever `TMPDIR` says. Pins take turns only where they see the
same `/tmp`: run `phiward pin` on the login node, not in a SLURM job with a private `/tmp`. A
pin that waits more than 30 s for the lock, or cannot lock there, refuses and writes nothing. So
does a pin whose `/tmp/phiward-<uid>` is a link, is open to other users, or belongs to another
user: the message says who can remove it. Every node protects the folders that any node pinned.
So run `phiward pin` on each node where a broker runs, also after you change a listed program:
until then, that node keeps the version it approved. A folder pinned on another node is dropped
there, not here; one in the `pinned.toml` from before is dropped by editing that file by hand
(`doctor` says which ones are there). That file stays as it is, read but never written: its
folders stay pinned, and a node with no file of its own uses its approvals until it pins. So
never remove a node's file: its approvals from before would count again. A pin on another node
that adds a folder (one only that node has, a mount of its own) makes this node's broker ask to
be restarted too. For a node that no longer runs a broker, replace its file with an empty one by
hand. Containers with one host name and one home folder share one file: give each its own host
name (`--hostname`) or home folder. Upgrade every node of a shared home together: an older
phiward does not know `pinned/`, so its hook does not keep the agent from writing there, and its
`pin` and `setup` write `pinned.toml`, which a node with a file of its own no longer reads for
approvals. An older phiward reads only `pinned.toml`: before a rollback, copy the folders under
`[pinned] derived` in each `pinned/<node>.toml` into the same list in `pinned.toml`, keeping
what is there (it does not find again a folder only a node's file held). After the rollback, run
`phiward pin` on each node to approve its programs again. A pins file that cannot be read makes
the config unusable: every guarded action is refused until you repair it (`doctor --show-paths`
names it; an editor shows what it holds). Only if it cannot be repaired, replace it with an
empty file, add the folders you know it pinned to a `[pinned] derived` list there by hand
(`phiward pin` adds back only the folders it finds now), then run `phiward pin` on its node at
once: until then that node approves nothing. A node's file that is a link, a key phiward does
not write (a misspelt table), or a `[pinned] derived` that is not a list of folders, each
starting with /, counts as a file that cannot be read; `doctor --show-paths` says why for each.
A `pinned/` that cannot be listed makes the config unusable too: make it a folder you can read,
never a file. Another name in `pinned/` (an editor's backup) is never read and blocks nothing;
`doctor` names it. A pin also refuses, and leaves its file as it is, when the file would grow
past what phiward reads (1 MiB).

A probe of Claude Code's sandbox engine (`@anthropic-ai/sandbox-runtime` 0.0.81) on a RHEL 8
login node (kernel 4.18, bubblewrap 0.4.0) passed all 21 tests:

- a made-up root under `/scratch` was hidden by its real path, through a home folder link
  (`~/work -> ...`) and by a wildcard;
- the project and the temporary folder stayed writable;
- the settings files, `.mcp.json`, `.bashrc` and the folders next to the project could not be
  written;
- the direct network was blocked.

A home folder on NFS was not part of that probe. The release check with the real Claude Code
(`scripts/sandbox-check/check.sh`, [releasing.md](releasing.md)) runs on Linux too. On a RHEL 8
compute node (2026-12-25, with the bubblewrap of `~/claude-env` and Claude Code 2.1.340) every
Mode A line passed; the gateway refused there (no Landlock), as documented, so the check's
verdict was INCONCLUSIVE, for doctor's Landlock warning. `install` refuses a bubblewrap that
cannot hide a socket, such as RHEL 8's 0.4.0, so on such a node give the check the bubblewrap of
`~/claude-env`, and a Claude Code of 2.1.345 or older (a newer one runs the node's own
bubblewrap, so `install` refuses there): SBX_TOOLS may hold `bwrap` and `socat`, and `~/claude-env/sandbox-bin` holds
both. `install` and the sessions then find that bwrap first, as in your own shell. To run it,
as an interactive job:

1. Make a folder for it below your home folder, `~/phiward-sbx/run` (SBX_BASE). For SBX_TOOLS,
   use `~/claude-env/sandbox-bin`: run `(cd ~ && phiward setup)` first if you have no
   `~/claude-env`. (Where the node's own bubblewrap hides a socket, a folder with socat alone
   will do, such as `~/phiward-sbx/tools/bin`.) Run `chmod go-w ~`, and `chmod go-w` on
   SBX_BASE, SBX_TOOLS, the folders between them and your home folder, and SBX_TOOLS's socat
   and bwrap (and what they link to): the check
   refuses a tools folder, a socat or a bwrap another account could write.
2. Get the token first: `claude setup-token`, with your `~/.claude` where it is. Keep the
   token for step 4.
3. Move away any `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, `.claude`, `.git`, `.mcp.json`,
   `.phiward.toml` or `.agent-guards.toml` in your home folder or a folder above
   `~/phiward-sbx/run` (your `~/.claude` too). Claude Code and phiward read them from a folder
   above the session's, so the check refuses while they are there, also right before each
   session. Start no `claude` until the check is done: it may make `~/.claude` again.
4. Build the wheel on your laptop, from a clean checkout of the commit to test:
   `uv build --wheel --out-dir dist .`, then `shasum -a 256 dist/phiward-*.whl` (or
   `sha256sum`). Copy the wheel to `~/phiward-sbx/wheel/` on the cluster (`chmod go-w` on it and
   its folder) and keep the sha256. Copy the source of the same commit too, for example
   `git archive COMMIT | ssh HOST 'mkdir -p ~/phiward-sbx/src && tar -x -C ~/phiward-sbx/src'`:
   that copy has no `.git`, so the check needs `SBX_SRC`. The `uv` and `claude` on the PATH must
   pass phiward's rule (no other account can write them or a folder above them): on many
   clusters `~/.local/bin` and conda are group-writable, so install both into a folder such as
   `~/phiward-sbx/bin` and put it first. Give uv's Python as the argument when it is not in
   `~/.local/share/uv/python`. On a node without Landlock (RHEL 8), set `MODES=A`. Then, from
   `~/phiward-sbx/src`, run
   `srun --pty --job-name auto-sbx-check env PATH=$HOME/phiward-sbx/bin:/usr/bin:/bin MODES=A
   SBX_SRC=$HOME/phiward-sbx/src SBX_BASE=$HOME/phiward-sbx/run
   SBX_TOOLS=$HOME/claude-env/sandbox-bin SBX_WHEEL=$HOME/phiward-sbx/wheel/phiward-VERSION-py3-none-any.whl
   SBX_WHEEL_SHA256=SHA256 sh scripts/sandbox-check/check.sh PYTHON`, with `sh`, not `bash`,
   and your site's partition options, and paste the token when it asks (`--pty` gives it the
   terminal it needs). It takes none from the environment. Its output names the bwrap on
   `install`'s PATH (`bwrap: .../claude-env/sandbox-bin/bwrap`). With the wheel, the node
   needs no package index, only `api.anthropic.com`. The check starts itself again under an
   empty environment, which drops proxy and CA variables on purpose (`HTTPS_PROXY`, `NO_PROXY`,
   `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE` and the like), so run it on a node that reaches
   `api.anthropic.com` directly. There is no SBX_ variable for a proxy yet. Without SBX_WHEEL
   the check builds the wheel itself and needs a package index too.
5. Put the names back.

### No internet on the node: the bundle

The clinical nodes have no public internet and do not share the home folder with the research
cluster, so setup cannot fetch `~/claude-env` there. Make it once where there is internet, carry
it over, and install it:

1. On an x86_64 Linux machine with internet (a research node, or an x86_64 Linux container on
   your laptop), with phiward installed, in your own terminal:

   ```bash
   phiward setup --bubblewrap-bundle ~/claude-env.tar.gz
   ```

   It makes the same env as setup's online fix (the pinned micromamba and packages; here it
   prints the three commands that fetch micromamba when it is missing), packs it
   into one file of regular files and folders (about 17 MB), and prints a code of 24
   characters, in groups of four. Write the code down. It never writes over a file, or into a place a session can
   write.
2. Copy the file to your home folder on the node, your usual way (for example one `scp`).
3. On the node, in your own terminal:

   ```bash
   phiward setup --bubblewrap-from ~/claude-env.tar.gz
   ```

   Type the code when it asks. setup reads the file once and checks the code against what it
   read. It then makes `~/claude-env` from it, as the online fix does: it checks and probes the
   new bubblewrap before it moves it into place, and writes the same record. It offers the
   PATH line. Then run `phiward setup` again to wire Claude Code.

   setup puts the PATH line in the start file of your login shell (`$SHELL`) and names it. If
   your `.bashrc` starts another shell (for example `exec zsh`), add the two lines to that
   shell's start file too. A start file with a second name (a hard link, common with dotfile
   managers), or one others in your group can change, is not written: setup says why and prints
   the two lines. A line that is already there counts once setup can read it in a file nobody
   else can change.

setup refuses a bundle in a place a session can write (a project, a temp folder) or that
another account can change: copy it to a folder only you can write, such as your home folder.
It refuses a wrong code, and a bundle that holds anything but regular files and folders under
`claude-env/` (a link, a `..`, a setuid bit), or more than `bwrap` and `socat` in
`claude-env/sandbox-bin`. It never writes over a `~/claude-env` with something in it.

## Rules for the operator

- Start the shared connection yourself; phiward never logs in.
- Until you trust the lists you wrote, read every HPC request the agent proposes before it runs
  (Claude Code asks you before it runs a command, unless you allowed it). This is your habit, not
  a phiward feature: phiward itself never asks at run time; your config decides.
- Keep `[remote] commands` short. Prefer commands that print counts and states, with small counts hidden ([Small counts](daily-use.md#small-counts)).
- The HPC side's own rules (partitions, job names, where clinical data may be read, where an agent
  may run) still apply: [your centre's rules](hpc-rules.md).
- The release check's remote probes (`REMOTE`, `REMOTE_DIR`) use an ssh config of their own that
  can only join the shared connection you start for them (no key, no ticket). Give a new, empty
  folder: the check writes only under it, and deletes nothing. Remove it yourself afterwards.

Next: [daily use](daily-use.md).
