# Commands

**For:** looking up a command or an option. The guides say when and why to use each one.

Each section follows the command's own help (`phiward COMMAND --help`): its usage lines, word
for word, and one line for each subcommand and option. The help is the long form. A test
(`tests/test_docs_cli.py`) fails when this page and the help disagree.

The parsers are written by hand. For `phiward mcp list`, `wrap` and `unwrap`, the test also
checks the options against the parser. For the other commands, nothing checks the help against
the parser.

Also: `phiward --version` (or `phiward version`, `-V`) prints the installed version, and
`phiward --help` lists the commands.

## The operator's commands

Run these in your own terminal, not through an agent.

### phiward setup

The first-time setup: it asks questions and writes the user config.
Guide: [Set up](quickstart.md#2-set-it-up). Detail: [setup.md](setup.md#3-the-user-config-phiward-setup).

```text
usage: phiward setup [--from TEAM.toml]
       phiward setup --first-run --root PATH [--root PATH]... [--remote HOST:/PATH]...
       phiward setup --pictures ask|warn|block
       phiward setup --bubblewrap-bundle FILE | --bubblewrap-from FILE
```

| Option | What it does |
|---|---|
| `--from FILE` | Start from a team template: its settings fill in what your config does not have. |
| `--first-run` | Write the first user config without questions. Only when none exists. |
| `--root PATH` | With `--first-run`: a protected root. |
| `--remote HOST:/PATH` | With `--first-run`: a copy remote. |
| `--pictures CHOICE` | `ask`, `warn` or `block`: what phiward does with a picture or a PDF, which it cannot check for names and IDs: it asks you before Claude opens one (the default), only warns, or lets none be opened or sent ([configuration.md](configuration.md#pictures)). It shows the change and writes it after a yes |
| `--bubblewrap-bundle FILE` | On x86_64 Linux with internet: make `~/claude-env`'s bubblewrap and socat into a bundle file, and print its code ([hpc.md](hpc.md#no-internet-on-the-node-the-bundle)). |
| `--bubblewrap-from FILE` | On a node with no internet: make `~/claude-env` from the bundle, after you type its code. |
| `-h`, `--help` | Show the help. |

### phiward pin

Approve the programs of your user config's `[broker] commands` on this node (a project's
`.phiward.toml` list only narrows what runs, so it is not approved), and record the derived protected
folders, in this node's own pins file (`pinned/<node>.toml` next to the config). Nodes that
share your home folder each keep their own ([hpc.md](hpc.md#claude-code-on-the-login-node)).
A pin holds a lock while it writes, on the node's own disk (`/tmp/phiward-<uid>/`); when it
cannot get the lock (another pin on this node still writes after 30 s, or no lock can be had),
it refuses.
Guide: [Run a script the agent wrote](daily-use.md#run-a-script-the-agent-wrote).

```text
usage: phiward pin
```

| Option | What it does |
|---|---|
| `-h`, `--help` | Show the help. |

### phiward broker

Run the gateway commands outside the agent. Start it yourself.
Guide: [Start the broker](setup.md#5-start-the-broker).

```text
usage: phiward broker [--max-jobs N]
       phiward broker --service [--write]
```

| Option | What it does |
|---|---|
| `--max-jobs N` | Run at most N gateway commands at the same time (default 4). |
| `--service` | Print the login service for the broker, and the command that loads it. |
| `--write` | With `--service`: write the service file. |
| `-h`, `--help` | Show the help. |

At its start the broker runs the masking check once
([configuration.md](configuration.md#sanitize)). While it fails, the broker refuses every
request (`refused: the masking check failed when the broker started`); fix the config and
restart the broker.

### phiward carryover

Read and keep what `phiward launch` sessions put in quarantine.
Guide: [When a session ends](launch.md#when-a-session-ends).

```text
usage: phiward carryover status [--tool NAME]
       phiward carryover add PATH [--as NAME] [--tool NAME]
       phiward carryover show [--tool NAME]
       phiward carryover accept ID [ITEM...] [--tool NAME]
       phiward carryover reset [--tool NAME]
```

| Command or option | What it does |
|---|---|
| `status` | Show the size of each carry-over folder, and what it costs to delete it. |
| `add PATH` | Put an instruction file or folder of your own into the trusted copy. A `settings.json` that launch cannot use is refused, with the place in it. |
| `show` | List the changes in quarantine, each with its ID and items. |
| `accept ID [ITEM...]` | Keep a change from quarantine, all of it or the named items. |
| `reset` | Make the record again from the trusted copy, when it cannot be read. |
| `--as NAME` | With `add`: the name it gets in the trusted copy. |
| `--tool NAME` | The agent tool (default: `claude`). |
| `-h`, `--help` | Show the help. |

### phiward pseudonymize

Make a copy of one table in which the identifier columns you name hold codes (`S0042`).
Guide: [Give the agent pseudonymized data](daily-use.md#give-the-agent-pseudonymized-data-phiward-pseudonymize).
What it does not hide: [the threat model](threat-model.md#known-limits).

```text
usage: phiward pseudonymize (--new-key NAME [--prefix P] | --key NAME)
                            --columns H[=NEW],... [--drop H,...] [--keep H,...]
                            [--keep-order] IN OUT
       phiward pseudonymize (--new-key NAME [--prefix P] | --key NAME)
                            [--keep-samples N,...] [--keep-order] IN.vcf OUT.vcf
       phiward pseudonymize (--new-key NAME [--prefix P] | --key NAME)
                            --columns PATH,... [--drop PATH,...] [--keep PATH,...]
                            [--keep-order] IN.json OUT.json
```

| Option | What it does |
|---|---|
| `--new-key NAME` | Start a new key. |
| `--key NAME` | Extend an existing key: known IDs keep their codes. |
| `--prefix P` | With `--new-key`: 1 to 3 capital letters before the digits (default `S`). |
| `--columns H[=NEW],...` | The identifier columns to code (in JSON, key paths). |
| `--drop H,...` | Columns (in JSON, key paths) to leave out. |
| `--keep H,...` | Columns (in JSON, key paths) that look like identifiers, kept as they are on your word. |
| `--keep-samples N,...` | With a VCF: keep the names of these samples, on your word. |
| `--keep-order` | Keep the order of the rows, of a VCF's sample columns or of JSON arrays. |
| `--` | End the options. IN and OUT follow. |
| `-h`, `--help` | Show the help, with the rules for each kind of file. |

## Wire a project and a tool

### phiward init

Set up a project: the rules in `AGENTS.md`, the Claude Code settings, the git hooks.
It only adds.
Guide: [Set up each project](quickstart.md#3-set-up-each-project-and-check-it).

```text
usage: phiward init [--root DIR]...
```

| Option | What it does |
|---|---|
| `--root DIR` | Add DIR to the project's protected folders (`.phiward.toml`). |
| `-h`, `--help` | Show the help. |

### phiward install claude

Print the wiring for Claude Code, or write it after a diff and a yes.
Detail: [setup.md](setup.md#claude-code).

```text
usage: phiward install claude [--user|--project] [--no-hooks] [--block-outside-reads] [--write [--yes]]
       phiward install claude --json
```

| Option | What it does |
|---|---|
| `--user` | The user settings, `~/.claude/settings.json` (the default). |
| `--project` | The project settings, `.claude/settings.json` and `.claude/settings.local.json`. |
| `--no-hooks` | Write only the sandbox and permission settings, not the hooks. |
| `--block-outside-reads` | With `--user`: also set up to two Claude Code permission settings, as defence in depth around the project. Each is set only when the installed Claude Code takes it: which ones, and from which version, is in [setup.md](setup.md#claude-code). |
| `--write` | Merge the wiring into the settings file, show the difference, write it after a yes. |
| `--yes` | With `--write`: write without the question. |
| `--json` | Print the user wiring as one JSON object, for an unattended run. See [unattended.md](unattended.md). |
| `-h`, `--help` | Show the help. |

### phiward doctor

Show the config in force and what may turn the guards off (on Linux, also when `phiward launch`
cannot start because there are no network namespaces).
Guide: [Check with doctor](setup.md#7-check-with-doctor).

```text
usage: phiward doctor [--verbose] [--show-paths | --headless]
       phiward doctor --json
```

| Option | What it does |
|---|---|
| `--verbose`, `-v` | Every check on its own line, and the detail counts. |
| `--show-paths` | Also print the protected paths and the recorded Claude Code config folders (by default only their counts), and the project files the project scan found (masked, with line numbers). |
| `--headless` | A short check before an unattended run: exit 0 when the session would be guarded. See [unattended.md](unattended.md). |
| `--json` | The same checks as one JSON object: the configuration report, for a reviewer, a script or a status page (below). It takes no other option. |
| `-h`, `--help` | Show the help. |

Before the sanitizer line, doctor prints two NOTEs when they apply (both need protected paths,
or a running broker). In the home folder
or above it: the checks are for a Claude Code session started there; run doctor in a project
folder. On Linux, when your start file gives a new shell `~/claude-env/sandbox-bin` (setup put it
there, and setup's checks read that PATH) but this shell lacks it: open a shell that reads that
file and run doctor again. For `.bashrc` that is `exec bash -i`, because a login shell reads
`.bashrc` only when bash's login file (`.bash_profile`, `.bash_login` or `.profile`) reads it.
When that file is there and does not read it, the NOTE says so, as setup does. For another
start file it is
`exec $SHELL -l`, and with no `SHELL` set, a new terminal. When `HOME` is not your account's
home folder, the NOTE says that a new shell reads its start files from `HOME`, so it does not
get the line, and names a shell whose `HOME` is your account's. The WARNINGs below stay as they
are.

After the sanitizer line, doctor prints the masking check: `masking check: ok (...)`, or a
WARNING for each value of `[sanitize] examples` that is not fully masked and each root whose
made-up path came out unmasked or is not refused by the hook, each `[network] limit` host the
self-test decides wrongly, and a NOTE for each of your rules that no example tests
([configuration.md](configuration.md#sanitize)). It names index numbers only. A failure does
not change the exit status; `--headless` lists it as a reason.

Then doctor prints the project scan ([launch.md](launch.md#the-project-scan)), with no time
limit: `project scan: ok (N files)`, or `WARNING: project scan: found <SUBJECT> in 3 files,
<SAMPLEID> in 1 file name; ...`. With `--show-paths`, it lists each file as
`data/<SUBJECT>.csv: line 2: <SUBJECT>` (the path masked, at most 50 files). A NOTE counts
what it did not read. In `/`, the home folder or above it, it says `project scan: skipped (not
a project folder)` (an activated `.venv`, on `PATH` or with phiward installed in it, does not
skip it); with no rule for subject IDs, `project scan: off`. A finding does not
change the exit status; `--headless` lists it as a reason (it scans for 2 s at most).

Before the `Claude Code:` section, doctor warns when the hook layer cannot be on for a reason
outside the wiring: the phiward plugin is enabled but has no installed copy, or Claude Code is
older than 2.1.295 (no `onFailure`, so a hook that fails to start lets the tool call run). Each
WARNING names one step. `--headless` lists each as a reason. With phiward wired, `--json`
reports `layers.hook` as `"problem"` and gives the same step in `steps`.

#### The object of `doctor --json`

`phiward doctor --json` runs the same checks and prints one JSON object. Its exit status is
doctor's. It holds counts, yes or no, release numbers and fixed words, and never a path, a
server name, a host or another value from your data. A field doctor cannot decide says
`"unknown"`. A layer reads as on (`true`) only when doctor confirms it works. A new key may
appear, also inside an object; a key that goes or changes its meaning raises `schema`.

The object is also phiward's configuration report: what is on, what is protected (as counts),
which programs are approved, how the MCP servers run and what this machine can do. To file it
with an IRB or a security review, run it in the project folder:
`phiward doctor --json > phiward-report.json`. Which [known limits](threat-model.md#known-limits)
apply depends on `platform`, `mode` and `machine`.

When doctor itself cannot finish, the exit status is 1. When doctor finishes but the object
cannot be built, the exit status is doctor's. In both cases `config` and every field after it
are `"unknown"`, and `steps` is the step to run `phiward doctor`. A relative
`$CLAUDE_CONFIG_DIR` (or one with a `..` part) gives the same object with exit 1, and `steps` is
the one step that fixes it: set it to an absolute path with no `..` part. `versions` and `report` stay objects in every case: their values
are `"unknown"` then (but `versions.phiward`).

| Key | What it holds |
|---|---|
| `schema`, `kind`, `exit` | `1`, `"doctor"`, and doctor's exit status. |
| `versions` | `phiward`; `plugin` (the phiward plugin's release here, `null` when it is off, `"unknown"` when doctor cannot tell); `claude_code`. |
| `config` | `"ok"`, `"problem"`, `"no_protected_paths"`, or `"unknown"` (the object could not be built, above). With `"problem"`, these fields are the string `"unknown"`: `protected`, `mode`, `layers`, `packs`, `pinned_programs`, `network_limit`, `grants`, `weakenings` (`platform`, `machine` and `mcp` stay filled; `machine`'s Mode A answer may still read phiward's config, as Mode A's check does). When a Claude Code settings file cannot be read, what the settings decide (`mode`, `hook`, `isolated_hook`, `plugin`, `shell_sandboxed`, `file_mentions_off`, `network_limit`) is `"unknown"`. |
| `broker_config` | Whether the running broker uses the current config: `"current"`, `"changed"` (it refuses every request until it restarts), `"unknown"` (an older broker, a broker on another host, or doctor cannot compute it), or `null` when no broker runs. With `"changed"` or `"unknown"`, a step says to restart the broker. |
| `platform` | `"linux"`, `"macos"` or `"other"`. |
| `machine` | What this machine can do, as `phiward setup`'s first screen says it: `mode_a`, `socat`, `gateway`, `mode_b`, `launchers`, each `"yes"`, `"no"` or `"unknown"`, or `null` where the check does not exist on this platform (`mode_a`, `socat` and `mode_b` are Linux only). `mode_b_inner` is yes when Mode B runs in its inner mode (a Landlock without unix-socket rules: for Claude Code, launch relies on Claude Code's own sandbox to block unix sockets), `null` when `mode_b` is not yes. `gateway` is `"unknown"` when the confinement test did not finish, where `layers.confinement_works` says no. |
| `mcp` | The MCP servers of `.claude.json` (in `$CLAUDE_CONFIG_DIR` when that is set, else the home folder; also this project's entry; a relative `$CLAUDE_CONFIG_DIR`, or one with a `..` part, is refused, as said above) and the project's `.mcp.json`, by name (a name defined in two places counts once): `servers`, and how many are `wrapped`, `remote`, `not_wrapped` (`phiward mcp wrap` can wrap them) and `cannot_wrap` (they run with your rights and phiward cannot wrap them). `"unknown"` when one of those files cannot be read. Servers from plugins, managed settings and claude.ai connectors are not counted. The counts are the config files as they are now: a Claude Code session started before a change runs its servers as they were until it starts again. With `not_wrapped` above 0, a step says to run `phiward mcp wrap --all` in the project folder. |
| `protected` | How many protected `roots` and `patterns`. |
| `mode` | `"A"` (a Claude Code session wired by phiward), `"B"` (`phiward launch`), `"none"`, or `"problem"` (`hook` is `"problem"`). |
| `layers` | Which layers are on: `hook`, `isolated_hook`, `plugin`, `shell_sandboxed`, `file_mentions_off` (yes or no); `confinement` (`"seatbelt"`, `"bwrap"` or `"none"`) and `confinement_works`; `broker` (`"running"` or `"not_running"`). `hook` is `"problem"` when phiward is wired but the hook may not run or may let a tool run: doctor reports a problem with the wiring (for example `disableAllHooks`, or a project's `env.PATH` with a hook that runs `phiward` by name), the phiward plugin is enabled with no installed copy, or Claude Code is older than 2.1.295 (no `onFailure`). It is `"unknown"` when doctor cannot read Claude Code's version. `isolated_hook` and `plugin` follow `hook` when they would be on. `plugin` is yes when the plugin is enabled and installed, also when its release is `"unknown"`. `file_mentions_off` is yes only with a Claude Code that knows the setting (2.1.299 on); `"unknown"` when doctor cannot read Claude Code's version. |
| `packs` | The built-in packs in use (`builtin`; `clinical` always is), and how many others (`other`: pack files). |
| `pinned_programs` | `listed` (how many programs `[broker] commands` lists, or `"any"`), `not_approved`, `pins` (`"ok"`, `"none"` or `"unreadable"`), `found_not_pinned`, `pinned_not_found`; `approved` (how many of this node's approved programs carry a content hash) and `fingerprint` (`"sha256:"` and one hash over every approved record, each a program's content hash and path; `null` when the approved list is empty; both `"unknown"` when this node's approvals cannot be read). The same approved programs at the same paths give the same fingerprint, so a reviewer can tell that the stored approvals are the ones reviewed. Whether the broker enforces them is `listed` and `not_approved`: with `listed` `"any"` (no `[broker] commands`), approvals are not used. The hash confirms a list a reader already has; it does not reveal one. `pins` is `"none"` only when there is no pins file at all (no `pinned.toml`, and no node's file in `pinned/`); any pins file that cannot be looked at, read or followed (a link that leads nowhere), a node's file that is a link, and one with a key phiward does not write or a `[pinned] derived` that is not a list of folders (each starting with /) is `"unreadable"`. With protected paths, such a file makes the config unusable: `config` is then `"problem"` and this field `"unknown"`. |
| `network_limit` | The shell's limit (Mode A): `shell` (`"allowlist"` or `"open"`), `hosts` (how many; `null` when open), `configured` (`[network] limit`). |
| `grants` | `write_to` (how many `[broker] write_to` folders), `network` (the network grant, yes or no), `copy_remotes` (how many), `launch_write_to` (how many `[launch] write_to` folders). |
| `weakenings` | `shell_best_effort` and `old_bubblewrap` (yes or no). |
| `report` | How many `problems`, `warnings` and `notes` the text doctor prints, and `folded` (the Claude Code parts shown as one step). |
| `steps` | One step on each line, the first one first. With a warning or a problem, when `hook` is `"problem"`, or when a step cannot be found, the last step is to run `phiward doctor` in your own terminal and follow each line. |

### phiward mcp list, wrap and unwrap

Show your MCP servers, and run each one in phiward's kernel profile (wrap) or as it was (unwrap).
Guide: [Wrap an MCP server](modes.md#wrap-an-mcp-server-mode-a).

```text
usage: phiward mcp wrap NAME...|--all [--yes|-y]
       phiward mcp unwrap NAME... [--yes|-y]   (only in your own terminal, even with --yes)
       phiward mcp list
```

| Command or option | What it does |
|---|---|
| `list` | Say which servers are wrapped, and the command for each that is not. |
| `wrap NAME...` | Run these servers under `phiward launch`. It shows the change and asks first. |
| `unwrap NAME...` | Run these servers as they were. Only in your own terminal. |
| `--all` | With `wrap`: every server. One that cannot be wrapped is left as it is. |
| `--yes`, `-y` | Change the files without the question. |
| `-h`, `--help` | Show the help. |

## Work with protected data

### phiward run

Run a command with read access to protected data, and print its output masked.
Guide: [Work with protected data](daily-use.md#work-with-protected-data-phiward-run).
On HPC: [hpc.md](hpc.md).

```text
usage: phiward run [--write-to DIR]... [--net] [--names-from FILE]... [--table] -- CMD [ARG]...
       phiward run --remote HOST [--names-from FILE]... [--table] -- CMD [ARG]...
```

| Option | What it does |
|---|---|
| `--write-to DIR` | Let CMD write in DIR, a `[broker] write_to` folder or a folder inside one. |
| `--net` | Let CMD use the network (needs `[broker] net = true`). |
| `--names-from FILE` | Also mask the names listed in FILE. |
| `--table` | Read CSV or TSV output by column (needs `[sanitize] table = true`). |
| `--remote HOST` | Run CMD on an HPC host in `[remote] hosts`. |
| `--` | End the options. CMD and its arguments follow. |
| `-h`, `--help` | Show the help. |

### phiward copy

Copy into a protected folder or a configured remote. Nothing is printed.
Guide: [Copy protected data](daily-use.md#copy-protected-data-phiward-copy).
On HPC: [hpc.md](hpc.md#phiward-copy).

```text
usage: phiward copy [--dry-run] SRC... DST
```

| Option | What it does |
|---|---|
| `--dry-run` | Check the request and copy nothing. Only as the first word. |
| `-h`, `--help` | Show the help. |

### phiward launch

Run a whole agent tool, or one program, in phiward's kernel profile (Mode B).
Guide: [Mode B: phiward launch](launch.md).

```text
usage: phiward launch [--tool NAME] [--memory] [--report FILE] [--entry ID] [--] [PROGRAM [ARG]...]
```

| Option | What it does |
|---|---|
| `--tool NAME` | The agent tool: `claude`, or `generic` (the default). |
| `--memory` | Turn Claude Code's auto memory on. |
| `--report FILE` | Write a JSON report there when launch ends, for a run with nobody watching. Remove FILE before each run: some ends write none, such as a refusal before launch checks its place ([unattended.md](unattended.md#mode-b-with-nobody-watching)). |
| `--entry ID` | Written by `phiward mcp wrap` into a wrapped server's entry. Not for you to type. |
| `--` | End the options. PROGRAM and its arguments follow. |
| `-h`, `--help` | Show the help. |

Before the tool starts, launch runs the project scan for 2 s at most
([launch.md](launch.md#the-project-scan)). On a finding it refuses: `phiward launch: the
project scan found <SUBJECT> in 3 files: move the data under a protected root, pseudonymize it
(phiward pseudonymize), or allow the files ([sanitize] scan_allow); phiward doctor --show-paths
lists them; nothing runs`. When it stops at its limit, the tool starts after one line: `phiward
launch: NOTE: the project scan stopped at its 2 s limit after N files; run phiward doctor for
the full scan`. When it finished but left part unread: `phiward launch: NOTE: the project scan
did not read all of the project (3 files read only to their head); phiward doctor gives the
counts`.

The session writes the project and the `[launch] write_to` folders of your user config
([launch.md](launch.md#more-folders-to-write)), which launch checks and names at the start.

### phiward check

Show what the guard decides for a shell command, and why. Nothing runs.
Guide: [Check a command](daily-use.md#check-a-command-phiward-check).

```text
usage: phiward check [--cwd DIR] -- COMMAND...
```

| Option | What it does |
|---|---|
| `--cwd DIR` | Decide as if the command ran in DIR. |
| `-h`, `--help` | Show the help. |

### phiward sanitize

Mask protected paths and identifiers in text: stdin in, the masked text out.
Guide: [Filter your own output](daily-use.md#filter-your-own-output-phiward-sanitize).

```text
usage: phiward sanitize [--table] [--names-from FILE]...
       phiward sanitize --selftest
       phiward sanitize [--names-from FILE]... --check FILE...
       phiward sanitize [--names-from FILE]... --check-table FILE...
```

| Option | What it does |
|---|---|
| `--names-from FILE` | Also mask the names in FILE, a list or an index file. |
| `--table` | Mask each line as a table row (needs `[sanitize] table = true`). |
| `--check FILE...` | Report what the files would leak. Exit 1 when something would. |
| `--check-table FILE...` | The same, for files read as tables. |
| `--selftest` | Run the sanitizer's own made-up cases. |
| `-h`, `--help` | Show the help. |

## Called by tools

You rarely run these yourself. `phiward install claude` and `phiward init` write them into the
settings and the git hooks.

### phiward hook claude

Read a Claude Code hook payload on stdin, and reply as Claude Code expects.
Detail: [setup.md](setup.md#claude-code).

```text
usage: phiward hook claude
```

| Option | What it does |
|---|---|
| `-h`, `--help` | Show the help (`phiward hook --help`). |

### phiward session-note claude

The start-of-session note, run by Claude Code as a SessionStart hook.
Detail: [setup.md](setup.md#claude-code).

```text
usage: phiward session-note claude   (reads the hook payload on stdin)
```

| Option | What it does |
|---|---|
| `-h`, `--help` | Show the help (`phiward session-note --help`). |

### phiward prompt-scan claude

The check of each prompt before Claude Code sends it, run as a UserPromptSubmit hook. A prompt
that holds a match of the built-in `clinical` rules, of the user config's packs or `[sanitize]`
keys, or the name of a protected file that may be an ID, is not sent; the reply names the kind, never the value. After a
command that you typed (`!...`, or a built-in one) with an identifier in it, no prompt is sent until it is out of the
conversation.
Detail: [threat-model.md](threat-model.md#known-prompt-scan).

```text
usage: phiward prompt-scan claude   (reads the hook payload on stdin)
```

| Option | What it does |
|---|---|
| `-h`, `--help` | Show the help (`phiward prompt-scan --help`). |

### phiward shell-mask

Runs one shell command of a Claude Code session and masks the identifiers in what it prints. The file
that `phiward install claude` writes starts it; you do not run it yourself.
Detail: [configuration.md](configuration.md#what-shell-commands-print).

```text
usage: phiward shell-mask --locale LC_CTYPE -- COMMAND   (run by the file that `phiward install claude` writes)
```

| Option | What it does |
|---|---|
| `--locale` | The variable `LC_CTYPE` as the command must see it; empty when it is not set. |
| `-h`, `--help` | Show the help. |

### phiward mcp

phiward's gateway as an MCP server on stdin and stdout, which Claude Code starts.
Detail: [configuration.md](configuration.md#mcp-servers).

```text
usage: phiward mcp   (an MCP server on stdin and stdout)
       phiward mcp list|wrap|unwrap ...   your own MCP servers: see `phiward mcp list --help`
```

| Option | What it does |
|---|---|
| `-h`, `--help` | Show the help, with the server's tools. |

### phiward git-hook

Run a git hook, or install the hooks.
Detail: [setup.md](setup.md#git-hooks).

```text
usage: phiward git-hook pre-commit | pre-push | install [--force]
```

| Command or option | What it does |
|---|---|
| `pre-commit` | Check the staged changes. git runs it before a commit. |
| `pre-push` | Check the branches to be pushed. git runs it before a push. |
| `install` | Write both hooks into this repository's hooks folder. |
| `--force` | With `install`: replace hooks that are there already. |
| `-h`, `--help` | Show the help (`phiward git-hook --help`). |
