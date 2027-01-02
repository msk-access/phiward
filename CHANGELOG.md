# Changelog

All notable changes to phiward. Dates are UTC. Versions follow semantic versioning; until
1.0, a minor version may change behaviour.

## [Unreleased]

### Added

- The `clinical` rules, always on in the gateway's output and in the prompt check: an MRN, a name
  or a date after its label, phone numbers, e-mail addresses, pathology accession numbers and
  SSNs. A name may be in any alphabet. The label stays (`MRN: <MRNID>`). **A prompt that holds one is now stopped.** The project
  scan and the pre-commit hook do not use them.
- The same rules read a table's column header as the label of the cells below it, in the gateway's
  output without `--table`, in `phiward sanitize` and in the prompt check: a name under
  `patient_name`, a date under `dob`. Tables with tabs, commas, `|` or runs of spaces are read, those
  that pandas, polars, R, psql and sqlite3 print, HTML tables (a notebook file holds one for each table
  it shows), one pandas column alone, several columns below one header (`agg`, `pivot`), a label
  beside its values (`df.T`, `df.to_dict("list")`, R's `str()`), and a table written as lists
  (`{"columns": [...], "rows": [[...]]}`, `df.to_json(orient="split")`), also with Python's `datetime.date(1950, 1, 2)` in it, as numpy prints it, and as a
  loop over the columns does (`mrn -> [...]`).
- A table row that a command prints without its header line (`tail cohort.csv`, `grep -n`, `sed -n`, the Grep
  tool) is read under the header of its file, in the shell, the gateway (on a cluster too, for a file of any name) and the answers of
  the Grep tool and of MCP tools whose call names the file.
- When a shell command or `phiward run` names a table, the MRNs, names, birth dates, phone numbers and SSNs in its columns
  are masked however the command prints them (`awk '{print $1, $4}'`, `cut`, `tr`, `echo "row: $line"`), also in a table
  split by spaces ([what is not covered](docs/configuration.md#picked-columns)).
- The sample names in the header of a VCF, BCF, SAM, BAM or CRAM file that a command names are masked in what the command
  prints (`samtools view -H`, `bcftools query -l`), and so is a header line by its form
  ([what is not covered](docs/configuration.md#sample-names)).
- `[sanitize] mrn_digits` (user config): how many digits your site's MRNs have. A prompt with such
  a number alone on a line or in a table cell is stopped; a genome position is not.
- A pack rule may name a group `masked_part`: only that part is replaced.
- `[sanitize] names_from` takes a plain list too: a person's name or an ID on each line, or in
  the cells of a tab-separated or CSV file, with first, middle and last name in one cell or in three. A
  person's name is masked in both orders and any separators.
- **A prompt with a name of such a list, or with the name of a file or folder under a protected
  root, is stopped** when the name is long enough and not an everyday one. The names are kept as
  salted digests in `~/.phiward/names`, made when a session starts.
- **With your own table of patients as a `names_from` list, its MRNs, birth dates and names are masked
  with no label near them** (`df["mrn"].tolist()`, an R vector, the names that `table()` counts), and a prompt
  with one is stopped. A first or a last name counts beside another one, or on three lines in a row
  (docs/configuration.md). Numbers in a list were left out before. The table may be split by tabs, commas, `|` or
  `;`; `doctor` warns when it can read no value of an MRN or birth date column.
- **phiward asks before Claude opens a picture or a PDF**, which no rule can check: they were sent with no word. `phiward setup
  --pictures warn` or `block` changes that, also for one pasted into a prompt, which is sent with a warning by default
  ([pictures](docs/configuration.md#pictures)).
- `doctor` warns when VS Code or Cursor adds the text you select to your prompts, and names the two settings that stop it.
- `doctor` warns of short IDs (`PT7`, `AB12`, `1234`) under the protected paths and in a `names_from` list: a session's output
  and prompts show them unless a rule in `[sanitize] patterns` has their form
  ([short IDs](docs/configuration.md#short-ids)). A list with nothing that phiward can mask is refused, as before, now with what to do.
- A name after the quoted keys `first`, `last` and `fname` (`{"first": "Jane"}`) is masked, and so are the
  cells under the headers `fname`, and `first` and `last` in one table.

### Changed

- **A prompt may name your protected folder and the files there with everyday names** ("count the lines of
  `~/data/patients/cohort.maf`"). Before, each such prompt was stopped. In such a path a name with a digit (`FAKE-PT-0001`)
  or with two capitalised words still stops the prompt, also that of a new file or of one on a cluster ([what counts](docs/configuration.md#sanitize)).
- **`@` before a protected path stops the prompt in each form that makes Claude Code send the file**, also through a link (`@table`), before `?`
  or `!`, and inside a quoted sentence. Some of these were sent where mentions are on (`install --project`).
- The agent may run `phiward check -- CMD` for a command with a protected path (it runs nothing), and `phiward copy --help`.
  The hook refused both.
- `phiward copy` of one file from a cluster, with a destination that ends in the file's name, writes that file. Before, it made
  a folder of that name with the file in it. The same copy to a cluster is refused, with the form to use.
- The note at the start of a session no longer tells the agent not to read a project file that holds an identifier, when the shell masks it:
  the note and the refusal of the Read tool now name the same way. Some sessions stopped there.
- The rules for agents say to look first for a program that the project already has, before they write a script that you must read and move.
- The `genomics` pack no longer masks an exit code (`1:0`) or a time (`12:46`, `00:12:31`) as a position: with no `chr` before the
  colon, three digits or more must follow (`7:123456`).
- **The output of `phiward run --remote` is masked for names printed without their path** (`ls`, a
  job's name in `squeue`), as `<ENTRY>`. The broker lists the names under the host's `[remote] roots`
  over the shared connection, for 45 seconds at most, and keeps them in its memory. A run whose
  names cannot be listed is refused; one whose listing was cut short, or that names a folder it cannot read, says
  so (docs/hpc.md). A job's name that `squeue` or `sacct` cut to its column is masked too.
- **What a session's shell commands print is masked**: an MRN, a name or an ID in a project file, a
  job log or a traceback shows as `<MRNID>`, `<NAME>` and so on. `install` sets
  `env.CLAUDE_CODE_SHELL_PREFIX` for it (docs/configuration.md). When a background program may still go on with the last
  line, that line can wait for its end. Run `phiward install claude --user --write` again.
- **The Read and Edit tools do not open a project file that holds an identifier**: Claude Code keeps a file it
  opened, and can send it later as it is. The refusal names the line and the kind, and points to the
  shell (`cat -n FILE | cat`), where the file is masked. The same goes for Write on such a file, and for a plain
  `grep`, `head`, `tail`, `sed -n` or long `cat` of one (add `| cat`). `[sanitize] scan_allow` spares files of made-up
  values.
- **What the Grep and Glob tools and MCP servers give back is masked** by the same rules (a `PostToolUse`
  hook; `install`, `launch` and the plugin have it). Their errors, which no hook of a settings file can
  change, are masked by a small Claude Code plugin that `install` writes beside the settings
  (`skills/phiward-errors`); `launch` and phiward's plugin have it too.
- **The hook refuses programs that submit a cluster job (`sbatch`, `srun`, `qsub`, ...) while
  `sandbox.excludedCommands` is not empty.** A job runs with no sandbox and its log lands in the
  project. Submit it in your own terminal (docs/refusals.md).
- **With an identifier in an instruction file that Claude Code sends by itself (`CLAUDE.md`,
  `AGENTS.md`, rules, their imports, the memory index), no prompt is sent, and `launch` does not
  start.** The same holds for such a file in a protected folder, which phiward does not open. The message
  names the file, the line and the kind. Mend the file, then `/clear` (docs/daily-use.md).
- **Claude Code no longer sends the git status and the last commit subjects when a session starts**
  (`includeGitInstructions: false`, written by `install`; `launch` too). They hold file names and
  commit messages, and no hook sees them. The agent runs `git status` when it needs it. Run
  `phiward install claude --user --write` again.
- **Claude no longer answers a `!` command by itself** (`respondToBashCommands: false`, written by `install`): that answer was a
  request with your instruction files in it, also while phiward held your prompts because of an identifier in one of them. The
  output now goes with your next prompt. Run `phiward install claude --user --write` again.
- **After a command that you type with an identifier in it (`!grep -c "MRN: 99900012" notes.md`, `/rename ...`), no prompt is sent** until
  the command is out of the conversation: Claude Code sends it as you typed it with each prompt after it. Type `/clear`, or go back
  with `/rewind` (docs/daily-use.md). `/compact` and `/btw` still send it.
- **A `!grep` that you type, or a `grep` in a custom command, is refused on a file that holds an identifier**, as the agent's own
  is: its output was masked, but Claude Code kept the file and sent it later as it is. Add `| cat`. The same goes for a `head`, `tail`,
  `sed -n` or long `cat` that prints nothing to mask from such a file.
- **A session no longer reads the conversations of your other projects.** Claude Code keeps them as plain text in
  `~/.claude` (`projects`, `history.jsonl`, `paste-cache`, `file-history`, `usage-data`, `image-cache`,
  `feedback-bundles`), also those from before you had phiward, and a session with the hook could open them. Now its
  sandbox and the hook hide them. A session opens its own transcripts, saved long output and memory with the Read tool;
  a shell command (`jq`, `grep`) no longer opens them (docs/modes.md). **Run `phiward install claude --user --write`
  again, and in each project where you used `--project` that form too: until then the hook refuses shell commands and
  names this step.**
- **Nor does it open their temporary files.** Claude Code keeps the output of background commands and scratch files of all
  projects in one temp folder (`/tmp/claude-<your user ID>`). The hook refuses a call that names those of another project;
  `phiward run -- CMD FILE` shows them masked. `launch` hides that folder. A script that builds the path can still open
  them in Mode A (docs/modes.md).
- Gateway output: a long number printed as `99900012.0` or `9.9900012e+07`, and eight digits in
  groups (`999-00012`, `9990 0012`, `99.900.012`), are masked as `<NUM>`.
- `[sanitize] patterns` are also tried with each `_` read as `-` (`FAKE_PT_0001`), and the `msk`
  pack masks its sample IDs written with `_` or joined to other text. The project scan finds them
  too, so `launch` can stop on a file it let through before.
- `doctor --json` lists `clinical` under `packs`.

### Fixed

- A `names_from` file without a `/` in it (a plain list) made the gateway refuse every command.
- Gateway output: a name right before a form feed or a NUL (`find -print0`) was shown.
- The prompt check missed a protected path with a space in it when it was written from the home
  folder (`~/my data/a.csv`) or from the session's folder.
- `launch` no longer refuses to start on a project file with an escaped backslash before a space
  (`"\\ "`, as in Python's own `tomllib`): the project scan reported it as `<WITHHELD>`.
- Under `launch --tool claude` on Linux before 7.1, gateway commands (`phiward run`, `phiward
  copy`) work again: Claude Code's own sandbox could not write the spool.
- With `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` the hooks took `~/.claude` for Claude Code's folder, also when
  `CLAUDE_CONFIG_DIR` names another one: Claude Code does not give them that variable then. They now find the
  folder by the session's own transcript.

## [0.2.0] - 2026-12-28

### Added

- `phiward doctor --json` is also the configuration report, to file with an IRB or a security
  review. It gains `platform`, `machine` (what this machine can do, as setup's first screen
  says it), `mcp` (how many MCP servers are wrapped, remote, not wrapped or cannot be wrapped)
  and, under `pinned_programs`, `approved` and a `fingerprint` of the approved programs. Still
  no path or name from your data (docs/cli.md).
- `[remote] roots` entries may name their host: `HOST:/path` applies to that host only, `/path`
  to every host (as before). A `run --remote` and a push need a root for that host; remote
  output is masked by every root. `setup` writes the `HOST:/path` form and offers to tie bare
  roots to the first cluster when you add a second; `doctor` warns about a bare root when the
  config reaches two or more hosts. An older phiward refuses the `HOST:/path` form.

- A one-line installer, `install.sh`, served from each release tag:
  `sh -c "$(curl -fsSL https://raw.githubusercontent.com/msk-access/phiward/v0.2.0/install.sh)"`.
  It shows what it will do and asks once. It downloads uv's release archive and refuses it unless
  its sha256 is the one the script pins, installs phiward with that uv and a Python of its own
  (umask 022), puts uv's bin folder on PATH when it is not (`uv tool update-shell`), and starts
  `phiward setup`. A download cut short runs nothing. tcsh: run the line through `bash -c`. The
  quick start gives this line first, and keeps the step-by-step commands.
- A decision log, `decisions.jsonl` in the broker's log folder (`~/Library/Logs/phiward` on
  macOS, `~/.local/state/phiward` on Linux), which no session can read. It has one JSON line for
  each refusal of the hook, the prompt scan, the broker and the launch proxy, and each gateway
  request the broker ran: the time, the layer, the decision and the rule (from a fixed list),
  never a path or a value. At 10 MiB it moves to `decisions.jsonl.1`. When it cannot be written,
  no decision changes and `phiward doctor` warns. docs/decision-log.md describes it, and Claude
  Code's OpenTelemetry export as a second source.

### Changed

- `launch` no longer writes the trusted `settings.json`: it adds its own hooks to the session's
  copy only. A trusted `settings.json` or `.claude.json` that cannot be used (a comment, a
  trailing comma, not UTF-8, larger than 64 MiB, nested more than 100 levels deep, ...) stops the
  start with the line and the step, and nothing is changed. `phiward carryover add` and `accept`
  never put such a file into the trusted copy, and `doctor` warns about one. A `settings.json` over 1 MiB now works. **If you
  added a `settings.json` before this release,** look at
  `~/.phiward/carryover/claude/trusted/settings.json`: when your rules are not in it, add your
  file again. A file you added but never started with is now checked too: when `sandbox`, `hooks` or
  a hook event in it has the wrong form, correct it and add it again. An older phiward on the
  same home folder still writes that copy, and replaces a `settings.json` over 1 MiB with its own.
  So upgrade it on each machine, and end the sessions of the new version before you use an older
  one there: it can throw away what they changed.
- `phiward carryover add` and `accept` say when another trusted file is missing or was changed on
  disk. Before, they dropped it from the record and no later start named it. When the trusted
  `.claude.json` itself was changed on disk, they refuse until you move it away. Before, they
  took its keys as trusted, or replaced it when it could not be read.
- When the record of a session cannot be read, `launch` says why and what was not kept.
- When `launch` was killed, or the disk was full, while it ended a session, the next start names that
  session: its changes to instructions and settings, and its transcripts, may not all have been
  kept. Before, nothing said so. A start that is refused now also prints what it found out about
  earlier sessions.
- The exit report names more of git's state files as files that run later: `git-rebase-todo` and
  `strategy` of a paused rebase, and `opts` of a paused cherry-pick.
- macOS: when two `.git` files name the same git folder, each is read-only in the session.
- A refused start does not save the record of trusted files, so the next start still says which
  trusted file it does not use.
- `doctor`, `install` and `mcp` name the line and column of a Claude Code JSON file they cannot
  read.

- `launch`: a write to a file that runs later (`.claude`, `.vscode`, `.Rprofile`, `.mcp.json`
  and the like) or to a git control file (`.git/hooks`, `.git/config`) still fails, as before,
  but the agent now gets one line with the next step beside the kernel's error: change it in
  your own terminal, or use `phiward carryover add`. A new hook in the session's settings,
  on Claude Code's `PostToolUseFailure` event, adds it; it never refuses anything. It covers
  the file tools; a shell command gets the error alone. `doctor` and docs/refusals.md now
  name the Linux error too ("Read-only file system"; macOS: "Operation not permitted").

- Scratch folders at the top of `~/.cache/phiward` (`run-*` and `pull-*`, left by a broker before
  this release that was killed) are no longer removed when a broker starts: no running broker
  can tell whether they are in use. `doctor` counts them, with the folders of brokers on other
  hosts, and says how to remove them (stop the older broker, then `rm -rf` each); `doctor
  --show-paths`, in your own terminal, names them, as it names the spools of its warning that a
  broker runs with another spool than the shell's. The broker's
  status file moved from `~/.phiward/broker.json` to `~/.phiward/status/`; settings written
  before deny all of `~/.phiward` already, so nothing needs rewriting.
- A relative `CLAUDE_CONFIG_DIR` is refused. Claude Code takes it in the folder it starts in, so
  phiward could read another `settings.json` or `.claude.json` than Claude Code does (and
  `doctor` could send you to wrap servers in another file). Now every phiward command refuses
  with this cause: the hooks (when Claude Code loads them: every tool call and every prompt),
  `mcp`, `install`, `setup`, `launch`, `run`, `copy`, the git hooks and the broker. `doctor` reports a PROBLEM (`--json`: exit 1, `mcp`
  is `"unknown"`). `launch --report` then writes no report (remove the old one before each
  run, below). If you use a relative path, set the absolute path of the folder you meant.
  An empty value still counts as unset. An absolute value with a `..` part is refused the
  same way: after a link, `..` leads the file system to another folder than the path's
  spelling names, and phiward would hide and record the wrong one.
- A script that runs `launch --report FILE` removes FILE before each run (`rm -f FILE`, and
  stops when that fails), or gives each run a new path (runs that may overlap each need one).
  Some ends write no report (`launch` refuses before it can check the report's place, the place
  is refused or `CLAUDE_CONFIG_DIR` is relative; it does not start or crashes), and an earlier
  run's report could pass for this one. No report after the run, an exit status other than 0,
  or `needs_review: true`: stop (docs/unattended.md, `launch --help`).
- `launch` and gateway commands hide Claude Code's config folder where `CLAUDE_CONFIG_DIR`
  puts it, as they hide `~/.claude`. When it is the home folder or above it, they hide its
  login files. A project or a `[launch] write_to` folder inside it is refused, and so is a
  `[launch] write_to` folder that holds it: pick a folder outside it. phiward records each
  such folder in `~/.phiward/claude-config-dirs` (its hook, `install claude --user --write`
  and `launch` add it; to drop a folder you no longer use, write the record again without
  its line, as below), so gateway commands hide it whatever the broker's own environment
  (not a `--remote` request with `use_shared_connection = false`, whose ssh logs in itself
  and can read your credentials).
  `doctor` gives the number of recorded folders (`--show-paths` lists them). When it cannot
  be read or written, `launch`, gateway commands, install and the hook refuse, the project
  scan warns, `doctor` fails, and a `[no_phi]`
  folder is not relaxed (docs/configuration.md). The step to mend it keeps every folder
  still in use and never leaves the record missing: close every Claude Code session that
  uses the home folder (a folder it adds meanwhile would be dropped), write a new file, then
  `mv` it over the record. A record that is a folder, or a link to one, is renamed first,
  with the broker stopped on every machine that shares the home folder until `phiward
  doctor` passes: while it is renamed, gateway commands do not hide the recorded folders.
  The `mv` command in the step quotes its paths (a home folder with a space). A line with a
  `..` part is refused. A record that is not a plain file (a FIFO) is refused
  without waiting, and so is a link whose target is gone, at
  the record, at `~/.phiward` or at the home folder (the step there: bring back the target),
  also when the link comes back while phiward reads. Printing the wiring (`install claude
  --user` without `--write`) does not read the record. A folder
  whose name holds a control character, even through a link, and a write that would pass 1
  MiB are refused before the record is changed. A `[no_phi]` folder inside a recorded folder
  is not relaxed either. A job that sets a new `CLAUDE_CONFIG_DIR` for each run adds a line
  each time: drop them the same way when the runs are done (at 256 lines phiward refuses).
  `launch` and gateway commands also hide `~/.claude.json.backup`.
- `phiward setup` and `phiward pin` approve the program content they showed (one read).
- `phiward setup` checks phiward's ssh config for the HPC short name with `ssh -G`. When it sends
  the name to another host or user than your answers, setup says so, offers to put your answers
  first in its own file (the old file in `.bak`), and prints the lines for a file you chose.
- `phiward setup` makes the results folder itself after your yes, then checks it again; a folder
  made by something else, or a link on its path, is refused before the config is written.
- Setup is no longer ok when, right after it placed `~/claude-env`, the env there is not the
  one it moved or no record vouches for it (the records folder's mode, the env or its record
  changed during the run). Before, it was ok. One look at `~/claude-env` decides. Setup
  removes the other records only when the record of the env it moved vouches for it, and keeps
  the records of envs a later setup run is still moving in from its work folder (a run writes
  its record before it moves its env in). When another run's cleanup removed the record of
  the env this run just moved in, setup writes it again: the env holds exactly what it names
  (when that write fails, the step names the cause, then the `mv`: the env has no record).
  Setup never reads `~/.phiward/claude-env-new` when another account can change it or a link
  leads to it; it asks for its `chmod go-w`, or to move the link aside.
  Whenever its move happened (also when the move reported an error and its env is at
  `~/claude-env`), it says it made the env. A record
  whose mode keeps setup from reading it is named, with its `chmod 600`, instead of the `mv`
  of a healthy env; a record of the name a run is about to write that it cannot use is
  written anew (a folder of that name gets its `mv`). An env with a name or a link target that
  is not UTF-8 is refused with the `mv`; before, setup stopped with a traceback. It gives the
  step for what is there:
  `chmod 700 ~/.config/phiward` for the folder's mode; `phiward setup` again when
  `~/claude-env` is gone, or holds another env setup made (it is kept), or holds an empty
  folder; the `mv` for another env setup made for socat only when bubblewrap is needed (also
  for `phiward setup --bubblewrap-from`, which before was ok on it and placed no bubblewrap);
  the `rm` for the empty file Claude Code's sandbox leaves; else the `mv`. When an
  older record cannot be removed, the `chmod` is given only when the folder's mode is the
  cause; otherwise the error and the file are named.
- Each line of the broker's log starts with the date as well as the time. At the broker's start,
  a log over 50 MiB moves to `broker.log.1` and the new log says so; before, it was emptied with
  no notice.
- `phiward setup` is easier to follow: 5 fixed steps under a header (Machine, Config, Wiring,
  Broker, Summary), text wrapped to 80 columns with no paragraph over 3 lines, and a summary that
  marks each step done, skipped or failed, with its next step, ending with
  `Next: exec $SHELL -l`. Colour and symbols only on a terminal with a UTF-8 locale; with
  `NO_COLOR`, `TERM=dumb` or no terminal, plain ASCII. Answers and their defaults are as before.
- setup's Wiring step shows, in a few lines, what it changes in your user settings (hooks, deny
  rules, sandbox paths, and each value of your own it replaces) before it writes, and asks
  "Write these changes? (? shows the full diff) [y/N]". The default is now No: Enter writes
  nothing. A change with no line of its own shows the whole diff first. If the file changes after
  it is shown, nothing is written and the screen comes again. The fix-only question no longer
  covers the wiring ("Keep your config as it is; only fix this machine?").
  `phiward install claude --write` by hand still shows the whole diff.
- While it makes `~/claude-env`, setup shows a line with the time it takes.
- setup downloads the pinned micromamba itself, under the same "Fix it now?" yes (checked by its
  sha256 before it runs; a 30 s timeout, a 64 MB cap). Before, it printed three commands to run.
  It comes from conda-forge's package, not from the GitHub release: that release's file was
  replaced on 2026-12-18, so the commands 0.2.0b3 prints end with a file setup refuses.
- When you stop setup (Ctrl-C), it lists every write it made so far (the PATH line included).
  The docs no longer say that nothing is written until the end.
- The install line is `(umask 022; uv tool install ...)`: on a cluster with umask 002, the new
  folders stay writable by you alone.
- The wiring protects `~/claude-env` like phiward's own files (`denyWrite` and the file tools'
  deny rules), also before setup makes it. After the upgrade, run
  `(cd ~ && phiward install claude --user --write)` again: until then the hook does not count
  the shell as confined, and its refusal names that step.
- The wiring protects Claude Code's own install (`~/.local/share/claude` and the
  `~/.local/bin/claude` link) the same way, whether or not it is there. Claude Code's own
  updater is not affected. Run `install` again, as above.
- When `~/claude-env` is an empty, read-only file that Claude Code's sandbox left there, setup
  says so and asks you to close Claude Code and remove that file, instead of moving it aside.
- setup places `~/claude-env` with one rename and never undoes a step. Each env has its own
  record in `~/.config/phiward`, named by its contents (`claude-env.<sha256>.sha256`); setup
  keeps only the record of the env in place, so an older env put back is not setup's. A setup
  stopped or killed at any point needs no `mv`: run it again. An empty folder at `~/claude-env` is
  replaced (it holds nothing). The 0.2.0b3 record (`claude-env.sha256`) is still read. Going
  back to 0.2.0b3 after this: its setup sees a new env as not its own and asks you to move it.
- Claude Code's PATH is judged as a whole, on every platform. While an entry is a folder the
  agent can write (an activated project `.venv`, direnv, an allowWrite or `write_to` folder) or
  an empty or relative entry, the hook refuses every Bash call, gateway calls and
  `[shell] best_effort` included. The
  message, the session note and `phiward doctor` name the entry and the step (`deactivate`,
  `conda deactivate`, `direnv deny`). Start Claude Code with no project folder on PATH; in the
  session, use `.venv/bin/python` or `uv run`.
- A file tool may not write a file directly in a folder on Claude Code's PATH (before, outside
  the project it asked), also through another name of that file (a link or a hard link).
- When the bwrap check (Linux) and the PATH check both refuse a Bash call, the message names
  both, with both steps.
- A gateway command may not write a `.git` folder or file in a write place, as `.claude` (on
  Linux, one that exists at the top of the place). A local copy refuses a source that is, holds or
  is inside `.claude`, `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, `.mcp.json` or `.git` (copy
  without it); a pull skips them. A push refuses a source that is or is inside one of them (also
  `x/.git/`, `x/.git/.` and a link to one), skips them inside what it sends, at any depth, and
  compares these names and the login files it skips in any letter case (`.GIT`, `.Rprofile`). The
  `.claude` that holds Claude Code's worktrees (`.claude/worktrees/NAME`) does not count, for a
  push or a local copy. A push refuses a login folder given as its contents (`sub/.ssh/`,
  `sub/.config/.`), whose files would land without the folder's name; the folders above the one
  named do not count (`~/.julia/dev/PKG/` is pushed).
- Upgrading with an endpoint security tool: a local copy's rsync command line (C2 in
  `docs/endpoint-security.md`) has more `--exclude` arguments. Update the C2 matcher when you
  upgrade, or local copies are blocked.

### Removed

- The command `agent-guards`, the name before 0.2.0b1, which the betas installed as an alias of
  `phiward`. Write `phiward` in your own scripts and aliases. No beta wrote the old command into
  your settings (a deny rule for the folder `~/.agent-guards` stays). An MCP server entry that starts `agent-guards launch` no longer counts as wrapped: run
  `phiward mcp wrap NAME`.

### Fixed

- `install claude` writes no `denyWrite` entry inside another one. On Linux, a missing file named
  inside a read-only folder (`~/.config/phiward/pinned.toml`) could stop Claude Code's sandbox, so
  every Bash call failed ("bwrap: Can't create file ...: Read-only file system").
  Run `(cd ~ && phiward install claude --user --write)` after the upgrade: it also takes the
  entries inside phiward's own places (its folders and its Python), which an older phiward wrote,
  out of your settings. In a project wired with `phiward init` or `--project`, also run
  `phiward install claude --project --write` there, and commit the changed `.claude/settings.json`.
- On Linux, `setup`, `install`, `doctor` and the session note check the bubblewrap that Claude
  Code really runs. Claude Code 2.1.346 and newer runs the system's one when there is one, whatever
  is first on PATH. On RHEL 8 with an old system bubblewrap, phiward called the one in
  `~/claude-env` fine while every Bash call failed. Now setup offers `[shell] old_bubblewrap`
  there, and names the admins' `dnf update bubblewrap`. With Claude Code 2.1.345 or older,
  `~/claude-env` works as before, and doctor says what an update changes.
- After an upgrade, a broker that still runs the old code refuses each request and names the step
  (`(cd ~ && phiward broker --service --write)`, or stop and start `phiward broker`). It takes a
  fingerprint of phiward's code when it starts. A broker of 0.2.0b3 or older cannot do this: when
  one answers, `phiward run` adds the step if the exit code is 3, and `phiward copy` if the copy
  fails. Before, the user saw only `run failed (AttributeError)`. The decision log has the rule
  `code_changed`.
- A git hook that finds no phiward (after `uv tool uninstall phiward`, say) still refuses, and now
  says that phiward is not installed and how to install it again or remove the hook. It no longer
  tries `python3 -m phiward`, which could import a package planted in the repository. Run
  `phiward git-hook install` in each repository to replace the hooks an older phiward wrote.
- `phiward install claude --write` keeps the first backup: `settings.json.phiward.bak` is your file
  from before phiward, and a later install does not write over it. An older, different backup moves
  to `.phiward.bak.1` (or the next free number). The printed line says what was kept. 0.2.0b3 wrote
  over the backup at each install.
- The Linux requirements name `rsync`: `phiward copy` needs it to copy a folder on the same
  machine.
- The project scan (the session note, `doctor`, `doctor --headless`) runs while an activated
  `.venv`, or another folder of the project, is on `PATH`, while `PATH` holds an empty,
  relative or `..` entry, and while the project holds a phiward file or folder (such as
  phiward's launcher, installed in the project's `.venv`). Before, it skipped such a project,
  and doctor said `project scan: skipped (not a project folder)`: in a typical Python project
  in Mode A, nothing warned of subject IDs outside the protected roots. `phiward launch` still
  refuses to start there.
- When a job's own `HOME` cannot add its folder to the record in your account's home folder,
  `install` no longer gives the step meant for a Claude Code session (set `HOME` to your
  account's home folder, or use `phiward launch`); the hook still gives it.
- `phiward launch` refuses a `PATH` entry with a `..` part, as it refuses an empty or relative
  one: a link on the way decides where it leads, and the session could make that link lead into
  the project (before, `<project>/x/../../bin` passed the start check). The step: remove it from
  `PATH` (or write it as the folder it leads to, when that is outside the project), then start
  again. An activated `.venv` written with `..` still gets the `deactivate` step. Without
  `--show-paths`, doctor names an absolute `..` entry that leads out of the project as "an
  entry" (a relative entry is named as written, as before). For a `[launch] write_to` folder,
  launch and the write-place check now give the same reason.
- A `[broker] write_to` folder, a `[launch] write_to` folder and a copy's destination are
  refused while `PATH` holds an empty, relative or `..` entry. Such an entry names a folder by
  where your shell stands (it may stand in a results folder later) or by a link on the way, so
  a program the gateway writes there could run in your shell. Before, these entries were
  skipped. The message says to remove the entry from `PATH`. With a `[broker] write_to` set,
  that makes the whole config unusable while the entry is there: every guarded action, install
  and pin refuse until it is removed (a trailing `:`, as `PATH=$X:$PATH` with `X` unset, is
  one).
- With your home folder (or a folder above it) on `PATH`, every write place in your home folder
  is still refused (a program there loads code from its subfolders), but the message now says
  why and the step: take that entry off `PATH` and keep programs in `~/bin`.
- `phiward pin` no longer crashes when the path of its pins file holds a byte that is not
  UTF-8. The lock is keyed by the path's bytes on disk, so a pin under any locale takes the same
  lock for the same file. (A pin of an older phiward and one of this version, run at the same
  moment under a non-UTF-8 locale on a non-ASCII path, can still take two locks.)
- A pull that is killed partway (a cancel, a broker stop) no longer leaves a partial file
  under its real name, which the next pull kept as if it were whole. Each file is written under
  a hidden name (`.phiward-part-…`) and linked to its name once whole. The hidden file of a
  killed pull stays. A protected folder on a file system that refuses hard links (exFAT, for
  one) now fails each file of a pull (docs/hpc.md).
- Two brokers that share a home folder and a cache, each with its own spool (`PHIWARD_SPOOL`),
  no longer remove or rewrite each other's state, however a broker stops (as it starts, or
  later). Each broker owns a scratch folder in the cache, `b-<host>-<random>`, by a lock it holds
  while it runs; its commands' scratch goes there. At its start a broker removes only the
  folders of this host's brokers that were killed (their lock is free), never a running broker's
  or another host's; at its stop, its own. Its lock file goes last, so a removal that stops part
  way is finished by the next start. The status file is one per spool and host, in
  `~/.phiward/status/`; `doctor` and `pin` read only this host's status for their spool, never
  another host's (that broker may serve another spool at the same path). A fresh heartbeat with
  no broker of this host, and another host's status file for the spool, shows as "running (on
  another host)", whose version and config doctor cannot check (`--headless` then says the
  version is not given). A broker removes only the status file it wrote; when another broker wrote or removed its file, it writes its own again
  at its next status write (within 2 s), as it does a status write that failed. A broker stopped
  in its start, before its first status write, writes no status, so it replaces or removes none.
  On Linux a status file's name also has the broker's PID namespace, so brokers in two
  containers with one host name and one home folder keep one each, and doctor does not take the
  other container's broker for one on another host. `doctor` also names the spools
  that this host's brokers serve when none serves the shell's.
- A cancel ends a request at once and leaves the right trace at every step: a pull whose remote
  sends nothing ends when the client cancels (it waited for the remote); a local copy starts
  no further step after a cancel; and the cancel marker is looked up only by the request's own
  thread, so a lookup that fails cannot come after the request's result was decided.
- A broker whose output does not go to `broker.log` (for example one with its own spool, in
  the same home as the login service's) no longer moves that log to `broker.log.1` when it is
  full: only the broker that writes it does.
- A client that cancels a request and cannot remove its output file (a full disk) no longer
  leaves that file and its cancel marker in the spool: when the broker drops the reply it owed
  that client, it removes both. (A removal that fails, on a spool that is briefly not
  writable, leaves that file in the spool, which the agent cannot read.)
- Login nodes that share a home folder no longer undo each other's program approvals or pinned
  folders, also when they pin at the same moment. Each node writes only its own pins file,
  `pinned/<node>.toml` next to the config, with the listed programs as it finds them and the
  folders it pins; every load protects the folders of all nodes. Two pins on one node take turns
  through a lock on the node's own disk (`/tmp/phiward-<uid>/`); a pin that cannot get it in
  30 s, or cannot lock there, refuses. The node name is the host name;
  on macOS it is the computer's local host name only (System Settings, Sharing), which does not
  change with Wi-Fi or a VPN. A node with no such name approves nothing, and pin and setup there
  refuse and say how to set one. A broker reads its own node's approvals, and a pin on another
  node stops it only when the pinned folders change. `pinned.toml` is no longer written: its
  folders stay pinned, and a node with no file of its own uses its approvals until it pins. The
  agent cannot write `pinned/`, also with `PHIWARD_CONFIG` set. A pins file that cannot be read
  makes the config unusable, so the guards refuse rather than drop the folders it pins;
  `doctor --show-paths` names it, and the fix is to repair it; only one that cannot be repaired
  is replaced with an empty file (never removed), the folders you know it pinned are added to a
  `[pinned] derived` list there by hand (`phiward pin` adds back only the folders it finds), and
  `phiward pin` runs on its node at once. A pins file with a key phiward does not write (a
  misspelt table), a `[pinned] derived` that is not a list of folders each starting with / (a
  `~/` or relative entry, which was ignored before), or a node's file that is a link, counts as
  one that cannot be read; `doctor --show-paths` says why for each. Setup's "no" to the approval
  keeps the approvals made before; when they cannot be read, setup does not pin and says to run
  `phiward pin`.
  A `pinned/` that cannot be listed (also a link to nowhere) is a problem too, and a load whose
  pins files change while it reads them reads them again. Another name in
  `pinned/` blocks nothing; `doctor` names it. A pin (or setup) refuses, and keeps its file as
  it is, when the new file would be past what its readers read (1 MiB). `doctor` says when a
  folder that is no longer found is in `pinned.toml`, which you edit by hand, and
  `doctor --json` counts this node's approvals. Node names are in lower case. Upgrade every node
  of a shared home together; before a rollback, copy the nodes' pinned folders into
  `pinned.toml`, and after it run `phiward pin` on each node.
- When the broker stops, no process group it started runs on: also a command that was still
  starting at the stop (the stop waits for its start 5 s at most; what already runs ends at
  once), what a command that
  already ended left in its group, a pull's ssh, an `ssh -G` with the helpers its `Match exec`
  started, and the check of a shared connection (`ssh -O check`). Nothing starts after the stop. A stop while
  the broker starts ends that start, as a Ctrl-C does: ssh is asked about no further alias,
  and the config is not checked further, also when a check waits on a slow file system (one
  that does not return at all still holds the stop). An `ssh -G` of the
  broker that does not answer in 10 s, or that a Ctrl-C interrupts, ends with its helpers too;
  `doctor` and `setup` run it in your terminal, so a Ctrl-C or a closed terminal ends it and
  its helpers (after 10 s with no answer, only ssh ends, as before). When a command, a pull's
  ssh or an `ssh -G` of the broker ends, what it left running in its process group ends with
  it (a pull's ssh also when the check whether it ended fails), and phiward never signals a process group by a number that may be another's: a process
  is reaped only after its group was ended. (A program that leaves its process group is not
  followed: docs/threat-model.md. On macOS, a broker that has run out of file descriptors ends a
  running command, which then fails, as it cannot watch it.)
- An MCP entry that starts `phiward launch` but has no `--` and a program after it (for
  example `{"command": "phiward", "args": ["launch"]}`) is no longer one `phiward mcp wrap`
  can change. `doctor` and the hook's advice offered `wrap` for it, which `wrap` refused. Now
  `mcp list`, `wrap`, `doctor` and the hook all say the same: fix the entry, or remove it and
  add the server again, and `doctor --json` counts it in `mcp.cannot_wrap`. A name with an entry that `wrap` gives a new id (a copy) still gets
  `wrap` from `doctor`, as from `list`.
- The broker refuses requests after `[copy] ssh_config` changes, and a request to a host that
  ssh now sends to another account than at its start (an `Include`), or for which ssh could not
  name the account (at the start or at the request), until it is restarted.
  The broker and `doctor` run `ssh -G` in the gateway (no network, no unix socket, no write
  outside a scratch folder), so a `Match exec` in an included file cannot change files or reach
  the network or a shared connection.
  The check of a shared connection (`ssh -O check`) and a copy through it give ssh no config.
  `doctor` warns about a file the ssh config includes (or names and is not there yet) that is
  not under `~/.ssh` or the user config's folder, that is reached through a link, or that
  another account or group can change.
- `setup`, `phiward pin` and setup's ssh repair write a file only over the content they read and
  showed (another writer meanwhile: nothing is written), and the ssh repair goes in place only
  once ssh reads the answers from it. Each write is flushed to the disk before it replaces the
  file. A file they found missing is written only while its name is still free, so a file
  another program makes meanwhile is kept. That takes a hard link: on a file system without
  them (FAT, some network shares), `setup`, `setup --first-run`, `phiward init` and
  `phiward pin` write nothing, say so, and say to make an empty file there first. For
  phiward's ssh config, setup shows the whole block to write there instead.
- `setup` reads the cluster defaults with `ssh -G` (no own ssh_config parser), expands `$HOME` in
  paths as the loader does, prints `Host *` after the lines to put in a file you chose, says to
  close an open shared connection after the account changes, and asks whether to keep the copy
  remotes of an alias that now goes to another account, or for which ssh cannot say which
  account it went to (default no), or that were set before phiward had an ssh config
  (default yes).
- Without a system ssh client, `setup` says so at the HPC step: it cannot check the cluster's
  short name, and phiward cannot reach the cluster. It names the step to install one.
- A results folder made by another program while `setup` checked the answer is refused.

- `phiward run --remote`: a command on the host now ends when its ssh goes (a cancel, a broker
  that stops), also a program that ignores SIGTERM and what it started in the command's
  process group. The login shell still runs the command, so its functions (`module`) work.
  Without the shared connection (`use_shared_connection = false`), ssh reads the ssh config:
  phiward passes `StdinNull=no` to a remote run's ssh that knows it (OpenSSH 8.7 and later), so
  a `StdinNull yes` there, also one under `Match command`, does not end a run at once. A push
  keeps the config's setting.
  `setup` gives the `ssh -G` command that shows ssh's error when it cannot check phiward's ssh
  config.
- `phiward copy` to a host: a push whose stream does not reach the host (without the shared
  connection, an ssh config that sets `StdinNull yes` for it, also under `Match command`) fails
  with the setting to check.
  Before, with a `tar` that takes an empty stream for an empty archive (bsdtar), it said
  `copy sent` though nothing arrived. The stream now starts with a fixed line that the host
  checks before it unpacks.
- The broker: a done file and a request are written whole or not at all. A reply that cannot be
  written yet (a full disk) is kept and written once it can be, while its client waits. A broker
  killed while a reply waits leaves the request to the next broker, which answers it as lost, so
  the client does not wait forever. A request's trace is its output file: the hourly cleanup
  keeps it and the cancel marker until the done file is known to be there, so a cancel still
  stops a request that waits its turn. The cleanup never keeps a job file (the client's words):
  as before, a request that waits more than an hour is refused at its turn.
- The broker no longer reads a spool file that cannot be looked up (an error other than "not
  found", such as an I/O error) as missing. A request whose cancel marker cannot be looked up is
  refused, or its command is stopped and its result not trusted (exit 3), with the cause and the
  next step; before, it ran on. At the start, a done file that cannot be looked up is left as
  it is, and the request's trace outlives the hourly cleanup until the restart answers it;
  before, it was replaced with "lost". A kept reply is dropped only when its client's
  output file is found missing.
- `phiward copy` from a host: a pull that was cancelled between two sources stops there.
- setup's `~/claude-env`: a setup stopped with Ctrl-C, or killed, at any point no longer leaves
  an empty `~/claude-env` that the next setup asked you to move aside, and says it made the env
  only when a record of its own vouches for it (see Changed: one rename, records by content).
- The release check (`scripts/sandbox-check`, Linux) also checks that a `.git` already in a
  gateway write place stays read-only.
- `phiward pseudonymize`:
  - An invisible mark (a format character, a variation selector, a Hangul filler) or a
    control character in a field is refused, also once escapes are decoded: the scan read it
    as nothing, so an ID with marks around it (`999%30002<mark>7`) was not found. In a body
    cell or a JSON value, marks right beside an emoji or a symbol pass, so a family emoji, a
    keycap and a flag are no longer refused. A line break or a tab is an edge, as a space is.
    Escapes still changing after 4 rounds are refused. A variation selector after a letter,
    a digit or a sign NFKC turns into letters (`™️`, `ℹ️`) or after punctuation (`‼️`, `↔️`) is
    now refused.
  - A new code is never a kept value of the input as the scan reads it (`S٠٠٠١`, `S%39999`).
  - In Markdown, an underscore between two letters or digits in any script (`FAKEé_1x`) is
    no longer taken for emphasis, nor is a lone underscore beside a combining mark (an
    accent written as a second character, `e` and U+0301, or a vowel sign; in a header, the
    one underscore of its row). Such an ID and the same ID without the underscore are two
    IDs, as `A_1` and `A1` are.
  - A value to code with a line or paragraph separator (U+2028, U+2029) is refused, as a
    line break is.
  - A key ID with escapes or entities nested too deep to read is refused with its key line,
    and a value to code with them is refused with its column, path or sample, not as "the
    input cannot be read".
- A first install with every default (the install test of 2026-12-10):
  - On macOS, setup's step count starts at `Step 1 of 5 · Machine` ("Nothing to check on this
    system"); before, it started at Step 2.
  - setup's last line opens a shell that reads your start file: `Next: exec bash -i` when it is
    `.bashrc` (with setup's note when bash's login file does not read it), `Next: exec $SHELL -l`
    for another file, and `Next: open a new terminal` when `SHELL` is not set. doctor's NOTE
    uses the same step. When `HOME` is not your account's home folder, a new shell reads its
    start files from `HOME` and does not get the PATH line: doctor says so, and both name a
    shell whose `HOME` is your account's home folder.
  - After a no to the team template (`setup --from`), setup names the next step.
  - doctor shows listed programs that are not approved as a NOTE, not a WARNING, where the
    gateway cannot run on this machine (no backend, no Landlock). When its check cannot decide
    (it did not finish, or the profile did not run for this process), the WARNING stays. An
    error in the check is a WARNING on the confinement line, not a stop. setup uses the same
    rule: it skips the gateway's questions only where the gateway cannot run on this machine;
    another "no" (one you may fix here) asks them, as "unknown" does.
  - `install.sh` follows a link on the way to uv's bin folder where `find` has no `-lname`
    (busybox, as on Alpine): it reads the link with `readlink` where that shows the whole
    target. Before, every such link was refused as a line break. It reads every name on the way
    before it makes a folder, so a name it refuses after a missing folder leaves nothing made.
  - `install.sh` names every folder on the way to uv's bin folder that others can change, in
    one refusal, with one `chmod go-w` for yours. A name with a line break on the way (or in a
    link's target) is refused with its own message. When it
    cannot change to your home folder, it says setup did not start (not
    "did not finish"). When `uv tool update-shell` failed, the step to add the folder to PATH
    is said again at the end, also when setup finished.
  - setup's subjects question (`[sanitize]`) no longer asks again on Enter: with nothing to
    keep, Enter leaves it for later. setup records nothing (a `none` record goes), and doctor
    warns as before. `"none"` is still never the default.
  - After a no to the config write, setup names the next step.
  - When setup does not finish, `install.sh` says that phiward is installed and keeps setup's
    exit status; when uv's bin folder was not on PATH, it says to open a new terminal first
    (or, when `uv tool update-shell` failed, to add the folder to PATH first).
  - `install.sh`'s refusal of a bin folder others could change names the folder that fails and
    a step that works for it (`chmod go-w` on yours, the path quoted when it needs it; for
    another account's, your own home
    folder as `HOME`, `UV_TOOL_BIN_DIR`, or the admins). A mkdir that fails, a folder missing
    after mkdir, a loop of links, a part that is not a folder and a failing check each get
    their own text and step.
  - doctor, in the home folder or above it, says its checks are for a session started there.
    When setup's `~/claude-env` is there (Linux) and your start file gives a new shell its
    `sandbox-bin`, but this shell lacks it, doctor names a shell that reads that file:
    `exec bash -i` for `.bashrc`. It also names bash's login file when that file does not
    read `.bashrc`.
- setup's PATH line, as a RHEL 8 cluster run met it:
  - When setup cannot write your start file, it names the file and the reason (a hard link,
    a link, not yours, writable by others or in such a folder) instead of only "Add these two
    lines". It no longer writes a start file that others in your group can change.
  - A PATH line already in your start file is found, read only, also in a file with a second
    name, and setup says so. It counts only in a file nobody else can change.
  - setup names the start file it chose (by `$SHELL`) and says to add the lines to the start
    file of another shell you work in.
- After the fix, "Checked again" tests the new `~/claude-env`, also when the PATH line was not
  added, and then says the line is still to be added. A run with the env there and the PATH
  line in the start file judges Mode A by the PATH a new shell has: it no longer skips the
  wiring as "Mode A cannot work".
- A no to the config write (or to a team template) said "Nothing was written." after setup had
  made `~/claude-env`. It now lists what this run wrote before.
- When the gateway cannot run, setup now says which questions it still asks, and why.
- "no protected paths" is said once (in the config step), not again in the wiring step. Under
  setup, the wiring says its `chmod` of phiward's own Python in one short line with a count;
  `phiward install` by hand keeps the list.
- **Claude Code's sandbox starts on a shared login node again.** The wiring denied every
  `krb5cc*` file in the temp folders; Claude Code expands each such glob, and a login node holds
  every user's ticket (3307 measured), so the sandbox needed more than bubblewrap's 9000
  arguments and no shell command ran. On Linux, Claude Code's sandbox lists and the gateway now
  name only your own `krb5cc_<uid>`, `krb5cc_<uid>_*` and `krb5cc_<uid>.*`. Other users' caches
  are mode 0600 and theirs, so the sandbox could not read them anyway. macOS keeps every
  `krb5cc*` name (its sandbox matches a glob by name), and so does the hook.
- **A group-writable `~/.local/bin` no longer hides Claude Code's version.** With umask 002,
  `install claude --user --write` silently left the protected patterns out of the wiring and
  refused `--block-outside-reads`, because phiward reads `claude --version` only from a folder
  no other account can write. `setup` (in its Machine part) and `install` now make the `PATH`
  folder of `claude` and the folders above it inside your home folder writable by you alone
  first, and say so in one line. They never change your home folder, another account's folder
  or a link. The quickstart's hand `chmod go-w ~/.local ~/.local/bin` is gone.
- setup offered `[shell] old_bubblewrap` after it had made `~/claude-env`, when the PATH line
  could not be added. It now names the PATH step instead.
- For contributors: the test suite keeps out of your home folder and the repository that runs
  it. The run and the child processes its tests start have a made-up home folder (for most
  Python children also in the password database; tests/README.md names the limits), no
  `claude` is on PATH, and the suite refuses to start with a temp folder inside a git work tree
  or a `.claude` folder.
- Where `systemctl --user` reaches no service manager (an HPC login node: no `$XDG_RUNTIME_DIR`,
  not lingering), setup asked to start the broker at every login and could not. It now says so in
  one line, asks nothing, and names `phiward broker` in a terminal of its own; `phiward broker
  --service --write` says the same.
- setup's summary said the broker "starts at every login" when the service could not be loaded.
  `phiward broker --service --write` now exits with 1 when it wrote the service but could not load
  it, and setup marks the step failed.

### Security

- The broker finds the programs of `[broker] commands` once, when it starts, on the `PATH` it
  has then, and gives every command that `PATH`: a folder or program added later (earlier on
  `PATH`, or in a listed folder) is not searched or run until `phiward pin` and a restart, and
  requests are refused until then. Approval now also covers the files behind a link to a folder
  in a listed folder, and never covers a listed folder with a subfolder you can enter but phiward
  cannot list (a subfolder you cannot enter is skipped: the broker finds nothing there). A
  `[broker] commands` entry with a NUL character makes the config unusable.
- `phiward pin` approves only your user config's `[broker] commands`. Before, in a project, it
  also approved the paths of the project's `.phiward.toml` list, though what runs always came
  from your user list (a project list only narrows it). If you relied on that, put the program
  in `[broker] commands` of your user config, run `phiward pin` and restart the broker; pin
  says so when the project has a list.
- `phiward launch` does not start when a place the session writes (the project, a `[launch]
  write_to` folder, the spool, phiward's tool folder, the macOS per-user temp folder) holds or is
  inside a script or folder that `[broker] commands` of your user config names, a program the
  gateway would run from such a folder or find by its name, or a folder of the broker's `PATH`
  (also one not made yet, or a link anywhere on the way, in a chain too); also when phiward
  cannot look at that way (a folder you can enter but not list). It judges what the broker
  finds, on the `PATH` of the broker that will answer: the one running here, else the one the
  login service records, else your shell's; the step for a `PATH` folder fits where it comes
  from, and a service file it cannot read refuses too; so does a link in a `PATH` folder that
  leads into a place the session writes (a tool installed as a link, which a listed script may
  call by name). A path the broker may look at (a `PATH` folder, a link in one, a listed program)
  that you cannot follow either (a folder only root enters, a link loop) is skipped: the broker,
  which runs as you, finds nothing there; one phiward cannot tell about (another error, a folder
  you can enter but not list) refuses. A broker on another host gets a NOTE:
  launch cannot see its `PATH`. It compares folders by identity, so another spelling (letter
  case on macOS, a link) is the same place; `doctor` says the same. `pin`, `doctor` and setup
  take the same `PATH` as the broker. The session writes
  such a place as a whole, so it could change a program the gateway runs on protected
  data. Keep your scripts apart from them: set their new place in `[broker] commands`, run
  `phiward pin` and restart the broker (docs/refusals.md). A project's own `.phiward.toml` list does not count.
- On Linux, `launch` makes a missing `commondir` (holding `.`), `config.worktree` (empty) and
  `hooks` (an empty folder) in each git folder it finds at the start, and binds them read-only.
  Before, a session could plant them, and a `git status` you ran in another terminal during the
  session ran what they named; the report at the end of the session named them only afterwards. They
  stay in `.git`. With `commondir` there, git ignores `core.bare` and `core.worktree`, and cannot
  commit to refs in the reftable format. So `launch` does not start in a repository that sets
  `core.bare = true`, a `core.worktree` that names another folder, or reftable refs, and names a
  place where it does: a clone, or a linked worktree (which cannot commit); `doctor` says so too
  (docs/refusals.md). A submodule and a linked worktree start as before. `launch` and
  `doctor` read the config of each git folder themselves and run no git for it. Where phiward is not
  certain what git reads there (mostly a file edited by hand), `launch` refuses and names the file,
  the cause and the step. It also refuses `core.bare = true` or another `core.worktree` in a config
  with `extensions.worktreeConfig` on, whatever the version of git (docs/refusals.md).
  docs/launch.md lists the small changes that stay. Not covered: a nested repository the session
  makes and stages into the index (docs/launch.md). Do not remove the placeholders while a session
  runs. Going back to an older phiward needs no step for them: in a submodule's git folder,
  `commondir` is padded with newlines, so an older phiward takes it as missing and still hides the
  main `.git`. Two exceptions (docs/launch.md): a `commondir` in the git folder of a submodule or
  worktree that holds only `.` and at most one newline, which `launch` did not make there, and
  the `doctor` of 0.2.0b1, which warns about `.git/commondir` and says to remove the folder it
  names. That folder is your `.git`: never remove it.
- `PHIWARD_SPOOL` is checked as a place the session writes. `launch` does not start, and
  `install` refuses, when it is a link, the home folder or a folder above it, another
  dot-folder of the home folder, `~/Library` or a `PATH` folder. They also refuse when it is
  inside or above `~/.phiward`, a phiward file, a protected root or pattern, or a credential,
  or when it is in or holds a `.git`, `.vscode`, `.claude` or `.mcp.json`. `doctor` reports
  it. A session that leaves such entries in its spool blocks later starts. Empty the spool
  from your own terminal to recover (docs/refusals.md).
- A Claude Code session that is not launched could read the sign-in token file
  (`.credentials.json`) of another Claude Code profile: it hid only its own profile's login
  files. It now also hides the token file of `~/.claude` and of each folder in
  `~/.phiward/claude-config-dirs`. Another profile's `.claude.json` is not counted, and it can
  hold an API key saved by `/login`, and MCP server env values: until install runs again, a
  session can read it. Install denies the token file of every profile it knows and the
  `.claude.json` inside each profile's folder; the `.claude.json` beside another home's
  `~/.claude` stays readable. `install claude --user --write` and `phiward setup` write the same
  wiring into the settings of `~/.claude` and of each recorded folder that only you can write
  (not one right inside a temporary folder, nor another `HOME`'s `~/.claude`), name the ones
  they skip, and keep every profile's `settings.json` and `.claude.json` out of reach of the
  others' sessions (also the `.claude.json` beside another home's `~/.claude`, where that home
  keeps it); the hook asks before a write to another profile's skills, hooks or plugins. The
  committed project settings (`--project`) name only the default `~/.claude`'s login files, so
  they are the same for every writer; the local file names this writer's own other profiles
  (only their login files: the standard entries inside a profile folder, such as
  `~/.config/gh` under a `CLAUDE_CONFIG_DIR` of `~/.config`, stay in the committed file). A
  profile whose settings have a part of another shape than Claude Code's (`"hooks": []`) is
  named and skipped; it no longer stops setup. That is for the other profiles: when the main
  profile's settings have such a part, install writes nothing and stops, as before. `install
  --write` writes each settings file only while it holds what was read: an edit another program
  makes while the question waits is kept, nothing is written there, and its earlier backup stays.
  A settings file only you can read, an empty one too, stays so after the write (before, it
  became `0644`).
  A write in the short moment between that check and the replacement is not caught. When a new profile gets a token file, run install again and start Claude Code
  again: until then the hook refuses the other profiles' shell commands, with that step.
- A job that sets its own `HOME`: Claude Code's folder there (`$HOME/.claude`) was not
  recorded, so a gateway command from a broker in your account's home folder could read its
  login. When `CLAUDE_CONFIG_DIR` is not set, the hook and install now record it (when it is a link, both the link's place, beside
  which that home keeps its `.claude.json`, and its target), also in the record of your account's home folder
  (when its `~/.phiward` is there); such a session hides the token file of the account's own
  `~/.claude`; and a gateway grant can no longer be a folder that holds or
  is inside that home folder's `~/.phiward`, `~/claude-env` or Claude Code's own install. The
  hook now reads the record on every call, also with no `CLAUDE_CONFIG_DIR`, and refuses when
  it cannot.
- A job that sets its own `HOME` also hides the login files of your account's home folder
  (`~/.ssh`, `~/.netrc` and the rest of the hidden list), in the hook, `launch`, gateway commands
  and install's `denyRead`; before, only `HOME`'s were hidden. Your account's home folder and its
  dot-folders, `~/Library` and the startup places in it are now refused as write places (a
  spool, a `[broker]` or `[launch] write_to` folder, an `allowWrite` entry), as `HOME`'s are.
  The committed project settings (`--project`) still name no account home; its personal file
  (`settings.local.json`) denies them, also when the account's home folder lies below `HOME`.
- The hook counts the shell as confined only when `denyWrite` also holds what install denies
  beyond phiward's own files (every profile's `settings.json` and `.claude.json`, the shell's
  startup files), where that lies in a folder the session may write (the project, `allowWrite`,
  `additionalDirectories`; not a temporary folder). `doctor` and the `[no_phi]` relaxing judge
  the shell the same way. Before, a shell command could rewrite a profile kept in the project.
  With settings from an older install, run install again.
- A recorded link to another home's `~/.claude` did not guard the `.claude.json` beside its
  target (that home's own): the hook let a file tool write it. It now refuses that write too.
- Upgrade if you set `CLAUDE_CONFIG_DIR`. `launch` and gateway commands hid only `~/.claude`
  and `~/.claude.json`, so a `launch` session or a gateway command could read Claude Code's
  login in the folder `CLAUDE_CONFIG_DIR` names. They now hide that folder (see Changed),
  except a `--remote` request with `use_shared_connection = false`, which reads your
  credentials by design.

## [0.2.0b3] - 2026-12-01

### What changes for you (upgrading from 0.2.0b2)

The release notes have the same steps as a checklist:
[docs/release-notes/v0.2.0b3.md](docs/release-notes/v0.2.0b3.md).

**Do these once, in your own terminal, in this order.**

1. **Install the new version.** Use the install line in
   [docs/quickstart.md](docs/quickstart.md#1-install-phiward), with `--force`.
2. **Restart the broker:** `(cd ~ && phiward broker --service --write)`, or stop
   `phiward broker` and start it again.
3. **Re-run `(cd ~ && phiward install claude --user --write)`.** The sandbox now also keeps
   Claude Code from writing your shell startup files, and keeps the Docker and Kerberos
   sockets in its lists on every bubblewrap. Until you re-run it, `doctor` warns.
4. **Linux: if `install` refuses** because the bubblewrap here cannot hide a socket (a stock
   bubblewrap 0.4, as on RHEL 8 before its 2026 update), follow its step. On x86_64,
   `phiward setup` offers to make `~/claude-env`, a bubblewrap and socat of your own, without
   admin rights ([docs/setup.md](docs/setup.md#setup-can-fix-mode-a-linux-no-admin-rights)).
   On aarch64 it offers `[shell] old_bubblewrap`, the last resort
   ([docs/configuration.md](docs/configuration.md#shell)).
5. Run `phiward doctor` and fix each WARNING. Each one names its step.

### Changed

- **Claude Code's sandbox lists keep the Docker and Kerberos sockets on every bubblewrap.**
  phiward no longer reads the bubblewrap version. On Linux it asks the machine: a short test on
  a socket of its own says whether this bubblewrap can hide a socket. `install` runs it before
  it writes, refuses on "no" with a step, and notes "unknown".
- **phiward's own bubblewrap is the system one only** (`/usr/bin/bwrap` or `/bin/bwrap`). The
  gateway and `launch` never use a `bwrap` found on PATH.
- **The broker refuses at once where the gateway cannot run** (Linux without Landlock ABI 2),
  before any gateway starts, and names `phiward run --remote HOST -- CMD`.
- **Every refusal names a step its reader can take.** A config problem says "the operator runs
  `phiward doctor` in their own terminal".
- **The hook counts no Bash call as confined** while a folder before `bwrap` or `socat` on
  Claude Code's PATH is empty, relative, or one the agent can change.
- **Shell-code paths:** a project's settings that set `CLAUDE_ENV_FILE` are refused, and the
  sandbox's `denyWrite` holds the shell startup files (`~/.bashrc.d` too).
- **Setup writes only the `@genomics` programs it finds,** and says in one line which it left
  out. Where the gateway cannot run, its third choice also writes that closed list, never
  "any program".
- **The check of the `bwrap` and `socat` Claude Code's sandbox runs** also covers the libraries
  in their `lib/` and `lib64/` folders. While such a program is refused, a file tool may not
  write those folders.

### Added

- **Setup says first what this machine can run** (Linux): Mode A, socat, the gateway, Mode B
  and your launchers, each "no" with one step
  ([docs/setup.md](docs/setup.md#what-works-on-this-machine-linux)).
- **Setup can fix Mode A without admin rights** (Linux x86_64): it offers to make
  `~/claude-env` with a pinned bubblewrap and socat, or only socat.
- **Run setup again to only fix this machine:** with a config, setup asks once whether to keep
  it as it is and only fix the machine and wire Claude Code.
- **`[shell] old_bubblewrap`** and **`[shell] group_writable_ok`**, in your user config only
  ([docs/configuration.md](docs/configuration.md#shell)).
- **The plugin's session note** says "phiward is not set up, type `/phiward:setup`" when there
  is no user config. It reads your user config alone: a repository's `.phiward.toml` does not
  hide it.
- `phiward doctor --json`: the same checks as one JSON object (the mode, the layers that are on,
  the packs, the pinned programs, the network limit, the grants, the counts of warnings, one
  step on each line), with doctor's exit status. Never a path or a value from your data; a
  field doctor cannot decide says "unknown", and a layer reads as on only when it works: `hook`
  and `mode` say "problem" when the wiring has a problem ([docs/cli.md](docs/cli.md#phiward-doctor)).
- `phiward doctor` warns when the phiward plugin is another release than the package, with the
  step for its cause. A project's marketplace pin must name the phiward repository as well as
  the release ([docs/plugins.md](docs/plugins.md)).

### Fixed

- **The project scan under launch's time limit.** When the limit ran out inside a file, the
  scan counted that file as read and dropped an ID its earlier lines held, so `launch` went on
  with its note instead of refusing. An ID found before the limit now refuses, as
  [docs/launch.md](docs/launch.md) says.

## [0.2.0b2] - 2026-11-25

### What changes for you (upgrading from 0.2.0b1)

The release notes have the same steps as a checklist:
[docs/release-notes/v0.2.0b2.md](docs/release-notes/v0.2.0b2.md).

**Do these once, in your own terminal, in this order.**

1. **Install the new version.** Use the install line in
   [docs/quickstart.md](docs/quickstart.md#1-install-phiward), with `--force`.
2. **Restart the broker.** A broker that runs keeps the old code until it restarts. Run
   `(cd ~ && phiward broker --service --write)`; it restarts the login service. Without the
   service, stop `phiward broker` and start it again. `phiward doctor` now warns while the
   running broker's version differs from its own, and `doctor --headless` is not ready.
3. **Re-run `(cd ~ && phiward install claude --user --write)`. It is required.**
   - It adds the prompt check (a `UserPromptSubmit` hook), the setting that turns `@` mentions
     off, and `~/.phiward/profiles` to the hidden list. It rewrites the hooks in the new form.
   - Until you run it, `doctor` warns, and `doctor --headless` is not ready (no prompt check).
   - On macOS, until you run it, the hook refuses every shell command but a gateway call once
     the broker has run: the sandbox does not hide the new `~/.phiward/profiles`.
   - **Hosts you added by hand.** With `[network] limit` on, `install` now sets
     `sandbox.network.allowedDomains` to exactly your `[network] allowed_domains`. It prints
     each host it removes. Move each host you added to the settings by hand into
     `[network] allowed_domains` first, or `git push` and `pip install` to it fail.
   - Run it again after any upgrade that moves phiward's Python. Until then every tool call is
     refused, and `doctor` names the cause.
4. **A project you wired with `phiward install claude --project --write`:** run that command
   again in the project. Its committed hooks have no prompt check, so `doctor --headless`
   reports the project as not ready. Projects set up with `phiward init` only are not affected.
5. **Plugin users:** add the marketplace again with this release's tag, as
   [docs/plugins.md](docs/plugins.md) says. The plugin stays at the tag you added, with that
   release's hooks.
6. Run `phiward doctor` and fix each WARNING. Each one names its step. `doctor` does not
   check the plugin's version: plugin users check step 5 by hand, in `/plugin` in Claude
   Code. The plugin's version must match `phiward --version`.

**Claude Code:** 2.1.295 or newer, as before. 2.1.299 or newer turns `@` mentions off;
`doctor` warns below it.

**Refusals you may meet now.** Each refusal names its fix.

- **A `[remote] roots` entry that is not absolute** (`~/data`, `data`) makes the config
  unusable. Then every guarded action refuses: the hook, the gateway and `launch`. Write the
  remote's absolute path.
- **A push with no `[remote] roots`.** `phiward copy` to a remote now writes only under
  `[remote] roots`; with none, every push is refused. Run `(cd ~ && phiward setup)`, which makes
  each copy remote's folder a remote root, or add each remote's folder to `[remote] roots`.
  `doctor` warns about a copy remote without one.
- **An empty or relative `PATH` entry** (a leading or trailing `:`, `::`, `.`, `bin`) stops
  `launch`, and every MCP server wrapped by `phiward mcp wrap`: such a server then "failed to
  connect". `phiward doctor` names the entry. Remove it from `PATH` (often a trailing `:` in
  your shell startup file).
- **A `[broker] commands` program the broker does not find.** `doctor` now warns about each
  one (setup's `@genomics` lists several, such as `samtools`). Start the broker from a terminal
  where the program works, list it by its full path, or remove the ones you do not use.
- **`launch --tool claude` and the program it runs.** On macOS and Linux it refuses a Claude
  Code older than 2.1.295, a tool that gives no Claude Code version, a shim or wrapper (`npx`,
  `env`, a script), and an npm build without its `package.json`. Run Claude Code's own
  binary, or use `--tool generic`.
- **`launch --tool claude` and your own `--settings`** (Linux below 7.1). launch passes its own
  `--settings`, and Claude Code keeps only one. Yours is dropped when its content is the same as
  the file `install` writes, from this release or the earlier one. Any other `--settings` stops
  the start. If it is phiward's file, run `(cd ~ && phiward install claude --user --write)`.
- **`hook claude` answers `PreToolUse` only.** A `hook claude` entry you wired by hand under
  another event (`PostToolUse`, ...) now exits 2 there, with a refusal that names
  `phiward doctor`. What Claude Code does with exit 2 depends on the event. Remove the entry;
  phiward's hooks go under `PreToolUse` and, for the prompt check, `UserPromptSubmit`.
- **The masking check.** `launch` refuses to start, and the broker refuses every request,
  when a root, a protected pattern, a `[remote] roots` entry or a `[sanitize] examples` value
  does not come out fully masked. Run `phiward doctor`: it names the entry, the rule or the
  root by number.
- **The project scan.** `launch` refuses a project whose files or file names hold subject or
  sample IDs. Run `phiward doctor --show-paths` to see the files. Move the data under a
  protected root, or list made-up files in `[sanitize] scan_allow`.
- **`launch` network.** The tool reaches the network only through phiward's proxy, which
  refuses this machine and private addresses. List the private ranges you need in
  `[launch] private_networks`. On Linux, `launch` needs network namespaces.
- **Linux:** `launch` refuses `/tmp` itself as the project or the spool. A folder below `/tmp`
  works.
- **Files that run later** are read-only under `launch`. In Mode A the hook now asks before a
  file tool writes `.cursor`, `.gemini`, `.codex`, `.Rprofile` or `.Renviron`, and refuses
  where it cannot ask.
- **Copies:** a local path with `..`, a quoted `~` or an empty one is refused. Give the full
  path.
- **Doctor** warns until your user config masks subject IDs (a pack, patterns or
  `names_from`) or records `[sanitize] subjects = "none"`. `phiward setup` asks.

**Changed defaults and new options** (user config only):

- `[launch] keep_transcripts` is **on by default**. `launch --tool claude` now keeps each
  project's transcripts in `~/.phiward/carryover/claude/transcripts/`, so `--resume` and `-c`
  work. To keep nothing, set it to `false`.
- `[no_phi] folders`: exact folders you are sure hold no PHI. There, in Mode A, a shell that
  only a sandbox opener such as `allowLocalBinding` (macOS) leaves unconfined gets the text
  check, not the refusal. Nothing to do unless you need it.
- `[launch] write_to`: more folders a `launch` session may write, besides the project. launch
  checks each one at its start. Nothing to do unless you need it.
- Also new: `[launch] private_networks`, `[sanitize] examples`, `scan_allow` and
  `id_columns`.

### Added

- `[launch] write_to` (user config only): folders a `phiward launch` session may write besides
  the project (a sibling repository, a shared output folder). launch checks each one when it
  starts and refuses, naming the entry, for a file, a link, or a folder that overlaps a
  protected path, a derived folder, a place where files run later (home, its dot-folders,
  `~/Library`, `PATH`), a phiward file, the spool, a credential or a `[broker] write_to` folder.
  A missing entry is skipped with a NOTE; one inside the project is dropped. Each folder gets
  the project's rules: files that run later and git control files read-only (on Linux what
  exists at the start; launch makes nothing there), the project scan in the same 2 s budget
  (the instruction files of every folder first), and the end report under the folder's name.
  launch names the folders at the start and in `--report` (`write_to`); `--tool claude` gets
  `--add-dir D` for each; `phiward doctor` counts them and gives the same refusals. The
  broker's `PATH` filter and `pseudonymize` treat them as agent-writable. SIGHUP and SIGTERM
  now end the wait, not the launcher, so the end report still comes (exit 128 + the signal;
  one ignored at the start, as under `nohup`, stays ignored); after such a signal, a SIGKILL
  or a crash the next launch names the folders of the session that did not finish.
- `[no_phi] folders` (user config only): exact folders you are sure hold no PHI. In Mode A, a
  session whose project is a listed folder gets the text check of `[shell] best_effort` for
  Bash and Monitor, in place of the refusal, when only the sandbox openers (on macOS,
  `allowLocalBinding` for a dev server; never `filesystem.disabled`, a unix socket or
  `allowMachLookup`) leave the shell
  unconfined. Any other cause, such as a root missing from `denyRead`, keeps the refusal. Protected roots, the prompt scan, the project scan and the asks for files
  that run later stay on. The hook checks the one entry that matches the session's project: a
  link on its path, a place `launch` refuses as a project, or a folder inside or above a
  protected path is not relaxed. A relative entry is a bad config; a missing one relaxes
  nothing. The session's start message says whether it is relaxed (and warns when the project
  scan finds identifiers there); `phiward doctor` lists the folders. `phiward launch` runs as
  usual in a listed folder, with a NOTE. The `allowLocalBinding` refusal names `[no_phi]
  folders` as a way out. The start message and doctor use the hook's own test, so where the
  hook keeps the refusal (a unix socket, a root missing from `denyRead`) they say "not
  relaxed", with the reason and its step.
- The masking check, and `[sanitize] examples` (user config only): made-up values in the form
  of your own rules (`FAKE-PT-0001` for `FAKE-PT-\d{4} => <SUBJECT>`), never real ones.
  `phiward doctor`, `phiward launch` and the broker at its start check that each value is fully
  masked (only placeholders left, in text and table mode) and blocked by the prompt scan, and
  that a made-up path below each root, protected pattern and `[remote] roots` entry comes out
  masked. It names index numbers only. Doctor warns (the exit status is unchanged) and notes
  each rule no example tests; `doctor --headless` lists a failure.
- The project scan: subject and sample IDs in the project's own files and file names, outside
  the protected roots. One walk of the project, with no git, following no link: every name
  first, then the content, the instruction files first and then the smallest files,
  git-ignored files too; the first 64 KiB of each text file (doctor: 1 MiB; gzip, BGZF and
  UTF-16 read too). A folder named after an ID is one finding. It uses the subject rules only (your patterns and pack files, and
  the built-in packs in force), never positions, numbers, dates or roots, and names kinds,
  counts and masked paths only. `phiward launch` refuses on a finding (2 s budget; over it, it
  starts with a NOTE); `phiward doctor` scans with no limit and warns (`--show-paths` lists the
  files, `--headless` lists a finding as a reason); in Mode A the SessionStart note warns within
  2 s (under launch it does not scan again). `[sanitize] scan_allow` (user config only, absolute paths) allows files of made-up IDs.
  The leak test's launch leg allows its own `notes.md`, and a new step expects the refusal.
- `phiward pseudonymize` (the operator's, in a terminal) makes a copy of one CSV/TSV table with
  the identifier columns you name coded (`S0042`: drawn at random, the same code for the same ID
  in every table of one key). The key stays in `~/.phiward/backups/keys`, hidden from every
  session, launch and gateway command; the copy is a new file inside a protected root, its rows
  shuffled by default. Every column that looks like an identifier must be coded, dropped or
  kept by name. The hook refuses it as an agent command, and its messages give the row count
  only (issue #1). It reads `.tsv`, `.csv`, `.txt` (a TSV of 2 or more columns) and MAF
  (`.maf`: only a `#version` line with a number is kept, the coded barcode columns keep their
  headers), each also gzip-compressed (`.tsv.gz`, read up to 1 GiB expanded; the copy is gzip
  with no name or time, checked by reading it back). The extensions decide the kind and the
  content must fit them; OUT has the same extensions. No field of the copy, codes, headers and
  the kept line included, may hold an ID of the run or the key, also in another Unicode form
  or escaped. VCF (`.vcf`, `.vcf.gz`): the sample names are coded, with no `--columns`; only
  the `fileformat`, `INFO`, `FORMAT`, `FILTER`, `ALT` and `contig` (its ID only) `##` lines
  are kept; a sample name that is a word (`TUMOR`), has no digit or is under 3 characters is
  refused unless kept by number with `--keep-samples N`; the records keep their order and the
  sample columns are shuffled. A bgzip (BGZF) input, which must end with its EOF block, gives
  a BGZF copy that `tabix` indexes. Two IDs that are the same once normalized (another letter case,
  Unicode form, dash, digits or escape, or for an ID with a letter other separators) are
  refused, in every kind. JSON (`.json`, `.json.gz`): `--columns` takes key paths
  (`samples[].id`, `patient.mrn`); a string or an integer there gets a code, `null` stays;
  every key that looks like an identifier and holds values is named by its path; a key
  twice, `NaN`, `Infinity`, a lone surrogate and deep nesting are refused; the array of
  objects at the last `[]` of a coded path is shuffled (refused beside an array of the same
  length, unless `--keep-order`), and a path ending in `[]` needs `--keep-order`. Any
  unexpected error of a run is one fixed refusal, and a new key the failed run made is
  removed. Markdown (`.md`, `.md.gz`): only pipe tables and blank lines (any other line is
  free text, refused); a line with a backslash, a backtick, `<`, `[` or `]`, a second
  alignment row in a table and a header with emphasis or an entity are refused; each table
  follows the table rules with the names its header holds, one code per ID across tables; the
  rows of a coded table are shuffled; the scan also reads each cell with its HTML entities
  decoded and its emphasis removed. In every kind, the scan reads Unicode
  dashes as `-`, and an ID with a letter is also found with its separators removed
  (`FAKE PT 0001`); the twin rule uses the scan's own forms. Parquet is not read (convert it
  to TSV first).
- `phiward run` (and `run --remote`) ends with a note that counts the placeholders in the
  lines shown and the lines the sanitizer withheld. From 20 shown lines with no identifier
  placeholder, it says so (issue #5). The broker log gets the same counts. Copies get no note.
- `phiward setup` asks, in every profile, which rules mask subject and sample identifiers:
  none (recorded as `[sanitize] subjects = "none"`, never the default), the `msk` example pack,
  or your own patterns. `phiward doctor` warns while the user config has none of these;
  `doctor --headless` prints a NOTE and stays ready (issue #3). A script that looks for WARNING
  in doctor's output sees this one until it is answered.
- A command reference: [docs/cli.md](docs/cli.md). A test fails when it and a command's help
  disagree.
- The prompt scan: a `UserPromptSubmit` hook (`phiward prompt-scan claude`, `onFailure:
  block`) that `install` writes in the user and project wiring and the plugin, and `launch`
  writes beside the fast hook. A prompt that the sanitizer would change is not sent: a match of
  the user config's packs or `[sanitize] patterns`, or a path below a protected root or a
  `[remote] roots` entry (also as `~/...`, `$HOME/...` or a relative path). The message names
  the kind, never the value. Built-in packs label rules that are details (`detail`; genomics:
  file and read names), and the scan leaves those and the positions out; with the `dates`
  pack on, a date blocks. Entry names, `names_from` and derived roots do not count. It fails
  closed. `doctor` reports a missing or weak prompt entry, warns of other prompt hooks and of a
  user pack file inside a root. It is a tripwire for honest pasting, not a boundary: the limits
  are in [docs/threat-model.md](docs/threat-model.md#known-prompt-scan). `hook claude` and
  the fast hook now refuse a payload of any event but `PreToolUse`.

### Changed

- Mode A: a `sandbox.excludedCommands` entry no longer stops the whole shell. Claude Code
  matches entries against each call's text with its own matcher, which phiward does not copy;
  so while the list it reads is not empty, every Bash and Monitor call gets the text check of
  `[shell] best_effort`. A command that names protected data, or a path the guard cannot see
  (`$(...)`, an unknown variable), is refused, and the refusal names the file that holds the
  entry and the way out; `ls`, `pytest` and `git status` run. `phiward doctor` says so on its
  "sandbox confines the shell" line. Not seen: an entry from an MDM profile, server-managed
  settings or `--settings` (threat model: `known-excluded-commands`).
- Mode A on Linux: `sandbox.network.allowLocalBinding` no longer counts as opening the sandbox
  (Claude Code's docs: it has no effect there). On macOS it still does. The step says to run a
  dev server in your own terminal, or to list a folder with no PHI in `[no_phi] folders`.
- `phiward launch` routes the tool's network through a proxy that allows only public addresses.
  The tool has no direct outbound IP connection: on macOS its profile allows only the proxy's random port on
  loopback, TCP only (held on both 127.0.0.1 and [::1]); on Linux the session has a network namespace of
  its own, and a relay on the session's own 127.0.0.1 gets each connection to the proxy as one end
  of a socket pair from the launcher (no socket with a path leads to the proxy, so this works
  also where the tool cannot make unix sockets; a pair that cannot be passed is a refusal). The
  proxy runs in the launcher, outside the profile. It takes CONNECT tunnels only (to any port), needs a token
  for the session, looks a name up once, checks every address, and connects to the checked addresses in turn
  (a short timeout each, so broken IPv6 does not stop a connection). It refuses this
  machine, the local link and the private ranges; `[launch] private_networks` in the user config
  (never a project's) lists private ranges it may reach, connected to directly. A `HTTPS_PROXY`
  in the terminal is chained by checked address only, for public addresses. The tool's proxy variables all name the session's proxy and
  `NO_PROXY` is empty. What this breaks is in docs/launch.md (servers on this machine, also on
  macOS one the session starts; tools that ignore the proxy variables; UDP; on Linux, name
  lookups inside the session). `launch` refuses to start when the proxy cannot start, and on
  Linux where network namespaces are not available, which `doctor` reports. On macOS the
  profile no longer allows the `nsurlsessiond`, `networkd`, `ocspd` and system `trustd`
  services (the user's `trustd` agent stays: it reads the OS trust store). On macOS a session can still
  listen on any address (Seatbelt cannot limit binds to loopback): bind local servers to
  `127.0.0.1`. The launcher raises
  its own soft limit of open files, so carry-over and the report still run while 64 tunnels are
  held. On Linux the session's network namespace keeps abstract unix sockets apart, on every
  kernel.
- `phiward launch --tool claude` keeps this project's transcripts between sessions, so
  `--resume` and `-c` work. Before, nothing was shared between sessions. `launch` sets
  `CLAUDE_CODE_PROJECT_DIR_NAME` (16 hex digits of the project's path hash) and copies only that
  folder, whole and never read, to `~/.phiward/carryover/claude/transcripts/` at the end and
  back at the start: plain files and real folders only, never `memory/` or `mcp-tasks/`, merged
  under the carry-over lock, at most 500 MiB for each project. `[launch] keep_transcripts =
  false` (user config only) turns it off, and a resume flag then gets a NOTE. `carryover
  status` lists the store. A resumed session reads what an earlier one wrote as its history: a
  stated limit (threat model, `open-transcripts`).
- `phiward launch` with an activated `.venv` (a project folder on `PATH`) still refuses, but now
  names the entry and says to run `deactivate` (or take it off `PATH`), not "start the tool in a
  project folder".
- `launch`'s proxy says why in a refusal's status line (`403 phiward: <why>`), names `[launch]
  private_networks` for a private address, and lists the refused hosts at exit (also in
  `--report`). With `--tool claude`, an `ANTHROPIC_BASE_URL` the proxy would refuse (not
  `https://`, this machine, a private range not listed) stops the start.
- On Linux, a `launch` session's Claude Code settings set `sandbox.allowUnsandboxedCommands:
  false`: a Bash command is not retried outside Claude Code's own sandbox.
- `phiward launch` and the broker may now refuse a config they used to accept: when the masking
  check fails, launch refuses to start (`the masking check failed: ...; run phiward doctor`),
  and the broker refuses every request until the config is fixed and the broker restarted.
  With no `[sanitize] examples`, only the roots are checked. To fix any failure, run
  `phiward doctor`: it names the entry, the rule or the root by number.
- `phiward launch` may now refuse a project it used to start: when the project scan finds a
  subject or sample ID in a project file or a file name (`the project scan found <SUBJECT> in
  3 files: ...`). To fix it, run `phiward doctor --show-paths` in your own terminal (it lists the
  files, masked, with line numbers), then move the data under a protected root or pseudonymize
  it (`phiward pseudonymize`). For files of made-up IDs, add them to `[sanitize] scan_allow` in
  your user config. A project too large for the scan's 2 s starts with a NOTE.
- The hooks phiward writes run from files in its package, with no inline code. The user
  wiring's hooks are in Claude Code's exec form: the command is `data/clean-exec.sh` (it clears
  the Python and loader variables, listed in `data/clean-env.awk`), and phiward's own Python
  with `-I -m phiward ...` are its arguments. The plugin runs its own copy of the script, and
  its MCP server is `phiward mcp` with no shell. The hooks under `launch` run
  `<python> -I -S <package>/phiward/entry.py ...`, now with `onFailure: "block"` on the fast
  hook too. Each failure still blocks: a script that is not there cannot start, a Python or
  `phiward` that is not there, an awk list that cannot be read, or a start without the
  arguments exits 2, and `entry.py` exits 2 when phiward's code cannot be loaded.
  `launch --tool claude` refuses, on macOS and Linux, a Claude Code older than 2.1.295, or a
  tool that gives no Claude Code version (run Claude Code's own program directly, or use
  `--tool generic`). It starts only a native binary to ask the version (from `/`), never a
  program inside the project or the session's folders; for the npm build it reads the
  package's `package.json`, and a shim or a wrapper is refused.
  `install --project` keeps its one
  `/bin/sh` line. **Re-install (required):** run `(cd ~ && phiward install claude --user
  --write)` once; it replaces the old entries in place. Until then `doctor` warns that they
  are in the older form, and `doctor --headless` is not ready (no prompt check). After an
  upgrade that moves phiward's Python, every tool call is refused until you run it again;
  `doctor` names the cause.
- The `msk` example pack no longer has path rules: `<PATIENTPATH>` (a path holding
  `inputs/patient`) and `<CLINICALPATH>` (a path under `/clinical/`) are gone. They were
  examples of one folder layout, not facts about any institution. A user who relied on them
  must add those folders as protected roots (`[protected_paths] roots`), or add a
  `[sanitize] patterns` rule for a custom path shape.
- The `msk` example pack's `<DONOR>` and `<CMOID>` rules leave ordinary words of code and
  prompts as written, and keep masking the IDs they are for. `<DONOR>` needs a digit in the
  name (`DonorFake-7`, not `donor_id`, `donors` or `DonorSearch`). `<CMOID>` needs a digit in
  the ID or six capital letters (`C-FAKE01`, `C-ABCDEF`, not `C-string` or `c-header`). So with
  `msk` on, these words no longer block a prompt, and output keeps them.
- macOS: the gateway's kernel profile is a file, run with `/usr/bin/sandbox-exec -f FILE`,
  instead of the profile's text in the command line. The file is new for each request, in
  `~/.phiward/profiles` (made 0700; the file 0600, removed when the request ends; files older
  than a day are removed when the broker starts). A request is refused, with a message, when
  `~/.phiward` is a link, another account's or writable by other accounts, or when `profiles`
  is a link or another account's. `~/.phiward/profiles` is on the hidden list: Claude Code's
  sandbox, the permission rules and the hook keep sessions from reading or writing it, and
  gateway commands cannot read it. Under `phiward launch` the tool's profile denies reading
  it. An existing wiring needs `(cd ~ && phiward install claude --user --write)` again: until
  then, once the broker has made the folder, the sandbox does not hide it, so the hook refuses
  every shell command but a gateway call, and `doctor` warns.
- macOS: the login service runs `/bin/launchctl` by its full path, not from `PATH`.
- `phiward copy` puts no code in a command line. A pull unpacks with `phiward/tar_extract.py`,
  a file of the installed package, run as `<python> -I FILE DEST`; a missing file fails the
  pull, and nothing is written. A local copy makes its destination folder with `/bin/mkdir -p`
  as its own step, in the same profile and write place as the copy, and copies only when that
  step succeeded (its output adds a line `copy (make the folder) done: exit=0`). A dry run
  without rsync runs the system `true`. The remote side of a push and a pull is unchanged.
- macOS: `phiward launch` starts the tool as `/usr/bin/sandbox-exec -f FILE TOOL ARGS...`, with
  no Python helper in between. The tool's profile is a file in `~/.phiward/profiles`, under the
  same rules as the gateway's, removed when the tool ends. A program name is found on the
  session's `PATH` before the start; when there is none, launch says so and exits 127. The tool
  now starts with SIGPIPE at its default. Launch no longer checks at start whether it runs
  inside another sandbox: there `sandbox-exec` cannot apply the profile, and nothing runs. When
  the tool exits with an error within a few seconds of its start, launch adds a line that
  points to `phiward doctor`, which names a start inside another sandbox or a profile that
  does not compile.
- macOS: a launch inside a session no longer trusts `HOME` to find the session. With a `HOME`
  that is not the account's, a launch inside a session builds its own profile, and nothing
  runs.
- `@path` mentions are turned off in the user settings and the `--settings` file
  (`env.CLAUDE_CODE_DISABLE_FILE_MENTIONS=1`; Claude Code v2.1.299+; ignored in project
  settings, so none is written there). A mention would put a file's text into the prompt without
  a tool call the hook sees; now it is a Read. Cost: `@` completion no longer inserts file
  contents; the agent reads the file with Read. The IDE's open-file and selection context is not
  covered. `doctor` reports a missing value and a Claude Code older than v2.1.299 (a problem
  below 2.1.295). Re-run `(cd ~ && phiward install claude --user --write)`. On Linux below
  7.1, `launch --tool claude` passes the same value in its own `--settings`.
- Linux: `launch` no longer masks host unix sockets by name; the kernel limits them. From
  Landlock ABI 9 (Linux 7.1) the session reaches only the unix sockets it made itself (and the
  name-service ones), and a helper that cannot apply this stops the start. Below ABI 9,
  `--tool claude` relies on Claude Code's sandbox to block unix sockets for Bash: `launch`
  passes `--settings` that turn it on (`enabled`, `failIfUnavailable`, no unsandboxed
  retries) as the last arguments of whatever it runs, and refuses to start when that sandbox
  cannot apply its filter (the native binary's, run as Claude Code runs it, does not block
  unix sockets in the session; the session could replace it; another architecture than
  x86_64 or aarch64), when settings open it, or when a `--` is among the arguments. The
  filter judged is that of the program that runs, and only Claude Code's native build is
  accepted (a JavaScript program, `env`, `npx`, `node` or a wrapper that adds arguments is
  refused). launch's `--settings` holds what the file `install` writes holds, mentions off
  included. Your own `--settings` is dropped when its content is that file's, from this
  release or the earlier one; any other one (another key or value, an allow, a hook, a file
  that does not parse) stops the start, and the refusal says to rerun
  `phiward install claude --user --write`. A Claude Code command (`claude mcp`, `daemon`, `rc`)
  stops the start too, also after options and hidden ones:
  `launch` asks the program that runs (`claude WORD --help` has a Usage line of its own), and a
  help that cannot be read stops the start. Below
  ABI 9, `--tool generic` and a wrapped MCP server cannot make unix sockets at all (also their
  own; socketpairs and pipes work). The warnings about Landlock scopes are gone.
- `launch` makes files that other tools run later read-only, for the tool and a wrapped MCP
  server alike: the `.claude`, `.vscode`, `.idea`, `.cursor`, `.gemini` and `.codex` folders as
  a whole, `.mcp.json`, `.gitmodules`, `.ripgreprc`, `.Rprofile` and `.Renviron`, at any depth on
  macOS and, on Linux, those that exist at the start (it makes `.claude`, `.vscode` and `.idea`
  if there are none). What a link inside them leads to is read-only too; `launch` refuses to
  start where it cannot tell. So skills, hooks and editor settings are edited outside `launch`,
  `--worktree`, agent worktrees (`isolation: worktree`) and `/loop` durable tasks do not work
  inside it, a `git pull`, `checkout` or `switch` that changes a tracked file in those folders
  fails partway there (run it in your own terminal), and `renv::init()` runs once
  outside it. A wrapped server on Linux can no longer write `.idea`, `.gitmodules` or
  `.ripgreprc` (they were read-only only on macOS). The hook also asks before a file tool writes
  `.cursor`, `.gemini`, `.codex`, `.Rprofile` or `.Renviron` anywhere in a project (in the modes
  that do not prompt, it refuses), and the exit report lists them, and `.tool-versions`, at any
  depth. Files in `.cursor/rules/` are now listed as settings, not as instructions for models.
  Trees of installed code (`node_modules`, `.venv`, `venv`, `site-packages`, `renv/library`,
  `.tox`, `target`, `.git`, `__pycache__`, `.mypy_cache`, `.pytest_cache`, `.ruff_cache`;
  `SKIP_TREES` in `wholetool.py`) are left writable, and `.claude/worktrees` is not walked for
  links; where the walk stops at its bound, `launch` says so at the start and in the exit report.
- `[network] limit`: `install` replaces `sandbox.network.allowedDomains` in your user settings
  with exactly `allowed_domains` and prints each host it removes (it used to keep the hosts
  already there). `doctor` warns about each level (managed, user, project) whose
  `WebFetch(domain:...)` allow rules add hosts, and about listed hosts the config does not have.
- `phiward run --table` reads CSV/TSV output by column (issue #2): a cell under an identifier
  header (a built-in list, plus `[sanitize] id_columns` in the user config) is masked whole as
  `<IDCOL>`, whatever its shape; a plain number passes only in a parsed cell of another column.
  One table per output, its header the first line, which must name an identifier column (else
  the whole output is text: a table without one keeps no numbers); from the first line that is
  not a row of it, the rest is masked as text. Output without a header line, or with a line
  before it (a warning on stderr too), is masked as text, with a note that says so; before,
  every number in it was kept. `phiward sanitize --table` and the git hooks keep the per-line
  meaning.
- A push (`phiward copy` to a remote) goes only under `[remote] roots`, where remote output is
  masked; with no remote root, every push is refused (issue #4). `phiward setup` makes each copy
  remote's folder a remote root, and `phiward doctor` warns about a copy remote without one.
- The `genomics` pack's number rule masks a run of 5 or more digits next to a comma too
  (`1234567,7654321` becomes `<NUM>,<NUM>`), as the docs say; only a decimal such as
  `12345.678` keeps its digits.
- `phiward copy` makes each local path absolute once, and every check and the copy itself use
  that path. A local path with a `..` part, or one that starts with `~` (quoted), or an empty
  one, is refused: give the full path.
- Identifier rules (packs and `[sanitize] patterns`) match in any letter case, and the `msk`
  pack's rules also match an ID right after `_`. Where a file or identifier rule matches the text
  around a name under a root, the name reads as that rule's placeholder, as a name that does not
  exist would; nothing is masked less than before.
- Entry names now match across dashes, digits and separators. The sanitizer reads every dash
  (U+2010, U+2013, U+2212, ...) as `-`, in lines and names alike, to find names in other
  spellings; pack rules written with `-` match those spellings too, also with no inventory. Other
  decimal digits (Arabic-Indic `٠١`, ...) are matched as ASCII digits, by entry names and by pack
  rules (Python 3.9 knows fewer of them than later versions). The masked line is printed as
  written. A name of 5 or more letters and digits, with a letter, is also masked with its
  separators (`-`, `_`, `.`, a space) changed or left out: `FAKE-PT-0001` masks `FAKE_PT_0001`,
  `FAKE PT 0001` and `FAKEPT0001`. Shorter names, digits-only names and names with a separator at
  either end are matched as written only; a name whose stem is matched that way
  (`FAKE-PT-0001.bam`) is matched whole as written only, so its extension stays for the file
  rules. The sanitizer masks a line as before, then masks the names in other spellings, and each
  rule's matches on the line read that way, in the text it left; its placeholders stay as they
  are, so a line is never masked less than before. Such a mask takes the whole of a number it
  starts or ends inside (`SAM_PLE12:00`; across a comma only a number of a million or more, and
  only in text mode), and overlapping ones become one placeholder: `<PROTECTED>` when a protected
  path is in it, else a rule's match that covers them all, else `<ENTRY>` when a name is in it,
  else that of the first. In a table read by column (`--table`), the row is masked as before, then
  these masks are made in each cell but an ID cell on its own; the table ends only where it ended
  before (a row that only these masks keep from its second pass is withheld). A root whose name
  holds another dash also matches a path written with `-`, so the hook and the git hooks refuse
  that spelling too. Generic names under a root (`sample_01`) now also mask text such as
  `sample 01`.

### Fixed

- **Mode A on Linux with bubblewrap before 0.5 (RHEL 8):** every Bash call failed where the
  Kerberos KCM socket exists ("bwrap: Can't create file at /run/.heim_org.h5l.kcm-socket"):
  Claude Code's sandbox cannot hide a socket by path there. On such a node only (Linux x86_64
  and aarch64), phiward now leaves the Docker and KCM sockets out of the sandbox's lists, and
  Claude Code's seccomp filter for new Unix sockets keeps a shell command from them; doctor
  says so in a NOTE. They leave the Read and Edit deny rules too, which Claude Code merges into
  its sandbox; phiward's hook still refuses a file tool that names them. Elsewhere nothing changes.
  The sandbox check has a new probe for that filter (`unix-socket`). Run
  `(cd ~ && phiward install claude --user --write)` again on the node.
- After an upgrade, `doctor` said "broker: running" for a broker that still ran the old code.
  The broker now writes its phiward version into its status file. `doctor` warns when it
  differs from its own or is missing (an older broker writes none; a status that cannot be
  read counts as missing), with the restart step, and
  `doctor --headless` gives it as a reason it is not ready. The request protocol is unchanged.
- Three refusals now name their next step: no confinement backend (install bubblewrap and have
  it on the PATH, on Linux), an upstream `HTTPS_PROXY` that is not `http://` (unset it for
  `launch`, or give an `http://` proxy), and Landlock ABI below 2 (Linux 5.19 or newer with
  Landlock on).
- A pull no longer needs `mkdir` and `tar` on this machine. phiward refused a pull without
  them, but it never ran them: the remote runs `tar`, and phiward's own extractor unpacks.
- The Mode A session note says when the project scan could not run, and names `phiward doctor`;
  in a `[no_phi] folders` folder the person's message says so too. It said nothing before.
- A pull counted any file it could not write as "kept", and a write that failed partway left a
  truncated file that the next pull kept. Only a file that exists is kept now. A file or folder
  it cannot make or write in full (no permission, no space) fails the pull; a partly written
  file is removed. A stream that ends early (a dropped connection, a killed remote tar) stops
  the pull with one line, not a traceback, and the file it was writing is removed too.
- `phiward doctor`'s launch section decides the project folder with launch's own checks, not a
  copy of them. It now also warns when the folder is inside or above a protected path, and,
  as launch does, names the first problem only.
- `launch` refuses an empty `PATH` entry (a leading or trailing `:`, or `::`), `.` and any
  other relative entry. It names the folder the shell is in: the project, where the tool runs,
  or a folder of it after the session. The check skipped such entries, so a program the session
  wrote there could run later. The step says to remove the entry. `phiward doctor` gives the
  same refusal, and the `[launch] write_to` check refuses such an entry too.
- Linux: the broker makes its cache folder (`~/.cache/phiward`) when it starts. While a
  command runs, Claude Code's own sandbox puts an empty read-only file at each denied path
  that does not exist, and the cache folder is denied: a first `phiward run` from a session
  (no `launch`) failed with `run failed (FileExistsError)`. A file left at that place (or
  above it) is never removed: the broker refuses to start, names it and says to remove it.
  The sandbox check's stand-in
  now leaves the same files, and an unclassified gateway failure notes its first line
  (words of letters only; any other word shown as `<x>`).
- Linux: under `phiward launch` the session's `TMPDIR`, `TMUX_TMPDIR` and
  `CLAUDE_CODE_TMPDIR` are `/tmp`, the name the session's view gives its own temp folder, not
  that folder's full path under `~/.phiward`. A unix socket's path holds at most 107 bytes, and
  under the full path Claude Code's sandbox could not make its bridge sockets
  (`Failed to create bridge sockets after 5 attempts`: Bash did not run under
  `launch --tool claude`), nor tmux its socket. So `launch` on Linux refuses a project or
  spool that is `/tmp` (it would cover the session's own `/tmp` with the shared one); a folder
  below `/tmp` works.
- A `[remote] roots` entry that is not absolute (`~/data`, `data`) makes the config unusable;
  the sanitizer never masked it as written. Until the entry is absolute, every guarded action
  refuses (the hook, the gateway, `launch`), as with any config that cannot be used. The
  message names the entry by number. Write the remote's absolute path (`/data1/me/data`).
- macOS: `doctor`'s gateway self-test runs `/usr/bin/true` by its full path, not `true`
  from `PATH`.
- macOS: the gateway's profile and `phiward launch`'s tool profile also deny mounting file
  systems and creating launchd jobs.
- `--help` after a subcommand prints the help and changes nothing (`carryover status --help`,
  `install claude --help`, `git-hook install --help`); before, it printed the usage as an error
  or refused without a terminal. Every command's help lists its options.
- Linux: `phiward launch` no longer fails to start (`bwrap: Can't get type of source ...`,
  `Can't find source path /proc/self/fd/N`) when the host removes an entry of a rebuilt folder
  while the session starts (systemd's private folders in `/var/tmp`, on GitHub's runners). The
  entry is left out of the view. A short window stays: an entry removed between bubblewrap's own
  check and its mount still stops the start (`Can't bind mount ...`). The session's view is now
  checked against what was checked before the tool starts; an entry the host replaces while the
  session starts stops the start (nothing runs; start again).
- Linux: a wrapped MCP server inside `phiward launch` (Mode B) now starts. Its own launch used
  to wrap itself again and fail on the read-only `~/.phiward`. A launch inside a session now
  runs its command directly, under the session's own profile, as on macOS. Anything else
  builds the full profile, and refuses where `~/.phiward` cannot be written. The sandbox
  check's stub run expects `PASS Mode B` on Linux.
- `date` is a placeholder word: a names file with a path part `date` no longer turns the dates
  pack's `<DATE>` into `<<NAME>>`.
- On Linux with an older C library (RHEL 8), carry-over no longer crashes when it gives a
  session's folder back its owner bits (a refused `phiward launch` ended with a traceback).
- Linux: before a `phiward run` or `phiward copy` command starts, the gateway confirms that each
  folder and file it binds (the write places, a `.claude` folder in one, the ssh config, the
  shared connection's socket) is, inside, the same file it found at that name before the start
  (a link not followed), mounted at that name. Anything it cannot confirm, an error included,
  stops the request (nothing runs). Some settings that ran before now stop the request: a
  hidden path at or above a write place or at its `.claude` (before, the command ran with it
  masked or without writes there), and a bind listed twice.

### Docs

- The quick start says, before install, what a RHEL 8 node cannot run (the gateway) and which
  way to choose, and how to keep `~/.local/bin` and `uv` writable by you alone on a cluster.
  hpc.md has a table of what works on which node. Setup's programs question says that doctor
  warns about a listed program it cannot find.
- `docs/endpoint-security.md`, for IT and security teams: what phiward installs and writes,
  and every process it starts on macOS, with its parent, image, how often it runs, its exact
  command line and a command-line regex of at most 256 characters. A test records what phiward
  starts and checks the page's list both ways. setup.md, launch.md, the troubleshooting list and
  the threat model link to it.
- A "Small counts" section in `docs/daily-use.md`: masking hides identifiers, not small counts;
  suppress counts of 7 or fewer, round the rest to 5, and watch for differencing (after
  OpenSAFELY's rules). phiward does not enforce it. The rules that `phiward init` adds now say so.
- why.md and threat-model.md say whom phiward is built against: an honest user, and an
  agent that text it reads can mislead; not a determined attacker who already runs code on the
  machine.

### For maintainers

- A leak test for typical sessions (`tests/test_leak_typical.py`; no change to phiward itself):
  a scripted session is replayed through the session note, the prompt scan, the hook, the
  gateway and `phiward mcp`, in Mode A with a full and a default config, and under `phiward
  launch` on Linux. Made-up values planted under a root, in the project and in pasted prompts
  must come out refused, masked, blocked or sent as the threat model says; a pack file weakened,
  a pattern edited or a root removed in the config must be found. What it does not cover is in
  the threat model (`known-leak-test`).
- The release check with the real Claude Code (`scripts/sandbox-check`) runs on Linux too:
  `check.sh` on a real machine (`SBX_BASE`), or `linux.sh` in a container with Claude Code
  pinned by a lock file. One session per mode (`MODES`, A and B), new probes (the Read tool,
  `phiward run` from the session, the git hook, the parents' environment, doctor before and
  after, and with `REMOTE` push, run and pull through the shared connection), reason classes
  per platform, a facts file, and a verdict per mode. The token is replaced by `<TOKEN>` in
  every kept file. `--stub` checks the plumbing with a stand-in claude (issue #6).
  `SBX_BASE` may be a folder below your home folder (not the home folder itself), and is
  refused when it or a folder above it holds `CLAUDE.md`, `CLAUDE.local.md`, `.claude`,
  `.git`, `.mcp.json`, `.phiward.toml`, `.agent-guards.toml` or `AGENTS.md`, also right before
  each session. `SBX_TOOLS` puts a folder that holds only socat (a cluster has none) on the
  session's PATH, when it and its socat pass phiward's own rule for a PATH folder. The check
  starts itself again under an empty environment (only its own variables, HOME, TMPDIR, TERM
  and PATH cross), runs in its own folder with its own home, and takes the token only at its
  prompt, no longer from `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY`. claude and uv, found
  through your PATH, must pass the same rule before the prompt. `SBX_WHEEL` with
  `SBX_WHEEL_SHA256` installs a wheel built beforehand, checked by its sha256, so the node needs
  no package index. `linux.sh` with
  `SBX_SH=bash` runs the stub with bash as `/bin/sh`.
  The parents' environment probe scans every process the session can see in `/proc` and
  records only counts and PIDs, never a name or a value; a credential variable's name from
  `token-names.txt` in any of them fails the mode. `CLAUDE_CODE_MESSAGING_TOKEN`, which Claude
  Code gives to Bash commands on purpose, is only counted and noted. An exported token is
  not used, but it is in the start environment of your shell and of the check's first start,
  so the check warns: paste the token when `check.sh` asks for it.
- Two tests of the output cap restart the broker after changing the config, so they test the
  cap; before, every run in them was refused and their bounds held trivially.

## [0.2.0b1] - 2026-11-18 (beta)

The first public release. phiward keeps protected data (for example patient data) out of what
an AI coding agent sends to its model provider. Read
[docs/threat-model.md](docs/threat-model.md) before you rely on it, and
[docs/release-notes/v0.2.0b1.md](docs/release-notes/v0.2.0b1.md) for what is tested.

### Added
- **Mode A**, a Claude Code session wired by `phiward install claude --user --write`: a hook
  on every tool, Claude Code's sandbox settings and permission rules for the protected roots
  and patterns, credentials and histories (the hidden list), and the files that run later
  (settings, skills, hooks, git's control files, editor settings).
- **Mode B**, `phiward launch`: the whole agent tool in a kernel profile (macOS Seatbelt,
  Linux bubblewrap), with stateless carry-over and quarantine (`phiward carryover`).
- **The gateway**: `phiward run -- CMD` and `phiward copy` run through a broker outside the
  agent, in a kernel profile, and print masked output (protected paths, entry names,
  identifiers). `[broker] commands` limits the programs; grants for write places and the
  network come from the user config only.
- **MCP servers**: `phiward mcp list|wrap|unwrap` runs a local server in the kernel profile; the
  hook trusts a wrapped server only while it runs so, with the profile the hook would build.
- **HPC** through your own shared SSH connection: `phiward run --remote HOST -- CMD`, and
  copies to and from approved remotes.
- **Setup and checks**: `phiward setup` (profiles, a results folder, a program list, the login
  service), `phiward init` for a project, `phiward doctor` (also `--headless` for unattended
  agents), the Claude Code plugin (`/phiward:setup`) and a start-of-session note.
- **Sanitizer packs** (`genomics`, `dates`, and an example institution pack) and your own
  names files and patterns.

### Upgrading from agent-guards (a private pre-release)
Uninstall agent-guards, install phiward, move `~/.config/agent-guards` to
`~/.config/phiward` (and a repo's `.agent-guards.toml` to `.phiward.toml`), then run
`phiward setup` (choice 1), `phiward mcp list` and `phiward doctor`. The `agent-guards` command
stays as an alias during the beta.

### Limits
What phiward does not protect, and every known gap, is in
[docs/threat-model.md](docs/threat-model.md).
- Out of the box, masking inside file contents covers only sequence and alignment file names,
  read names and loci (the `genomics` pack). Subject and sample identifiers inside files are
  masked only with a pack that has them (the `msk` example), your own `[sanitize] patterns` or
  `names_from`. The gateway masks entry names under the protected roots (4 characters or
  longer). Planned for 0.2.0b2: setup asks, doctor warns, and the output says what was masked
  ([#3](https://github.com/msk-access/phiward/issues/3),
  [#5](https://github.com/msk-access/phiward/issues/5)).
