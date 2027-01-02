# Decisions

What the maintainer decided, and ideas that were turned down. Read before you propose a change in
one of these areas; propose a turned-down idea again only with a new reason. One entry per
decision, newest at the top of its section. Public text: no names, hosts or paths of anyone.

## Decided

- **`install` keeps the first backup** (2026-12-23). `settings.json.phiward.bak` is the user's file
  from before phiward. A file that holds phiward entries is never written over it, and an older,
  different backup of the user's moves to the next free `.phiward.bak.N`. There is no removal
  command: the docs say to put the backup back and add later changes again.
- **A broker whose code changed refuses** (2026-12-23). It compares the content of phiward's own
  files with what it found at its start, not the version: two builds can have the same version. It
  does not end or restart itself: new code takes effect only when the operator restarts it.
- **`launch` reads the trusted copy and never writes it** (2026-12-22). Its own entries go into
  the session's config folder only. Settings it cannot use stop the start, and `add` and `accept`
  refuse them: "cannot read" is never taken as "empty". A `settings.json` changed on
  disk since it was accepted is still set aside in quarantine, and the session starts without it.
  A `.claude.json` changed on disk is not used, and `add` and `accept` refuse to write into it.
  Both files are refused when nested more than 100 levels deep, counted in the text before it is
  parsed: Python's own limit depends on its version, the stack and the caller.
- **A pins file holds only the keys phiward writes** (2026-12-19). `[pinned] derived` (a list of
  folders, each starting with /), `[programs]` and `[approved_on]`. Any other key, or a `derived`
  that is not such a list, makes the file one that cannot be read, so the config is unusable:
  a hand-edited list (the recovery asks for one) or a misspelt table never pins nothing in
  silence. A new key in a later phiward is therefore a breaking change for older nodes on a
  shared home, which upgrade together (docs/hpc.md).
- **Each finding gets a class before work starts** (2026-12-17). The typical setups are two:
  Claude Code on a Mac that reaches a cluster over Kerberos ssh, and Claude Code on a cluster
  login node, where the home folder is shared across login nodes.
  1. Fix for the release: a typical setup hits it, protected data or a path reaches the model,
     or a guard fails open. The fix is at the source, with a red test.
  2. State it: only a rare setup hits it (for example several brokers on one host that share a
     home or a cache), and the result is safe (a refusal, or a leftover that cleanup or doctor
     reports). One sentence in the docs names the limit.
  3. Later: rare and safe as in class 2, and the fix is large or adds a mechanism. It gets the
     class 2 docs sentence now, and the fix goes to the follow-up list.

  An unsafe result is class 1 however rare: protected data or a path reaches the model, a guard
  fails open, or data is lost (for example, a broker removes another broker's live folder).
  Classes 2 and 3 hold only findings whose result is safe.

  A review finding in class 2 or 3 does not hold a pull request: it becomes the docs sentence,
  and for class 3 also a follow-up entry. The user agrees to each such split, as
  [review-rounds.md](rules/review-rounds.md) ("Done means done") requires. A regression caused by
  the pull request's own fixes follows its class. A class 1 regression is fixed in the same pull
  request. A class 2 or 3 regression does not hold it: merge what passed review and move the rest
  to a new pull request, with the user's agreement.
- **The decision log holds a closed set of fields and rules** (B1, 2026-12-11). One line per
  refusal of the hook, the prompt scan, the broker and the launch proxy, and per request the
  broker hands to `run` or `copy` (`ran`, with the exit status they report), in the broker's log
  folder (already hidden). Each layer has a fixed list of rules; anything else is written as
  `other`, so no caller can put a path or a value in it. Allows are not logged (Claude Code's
  OTel export has them). When it cannot be written, nothing goes elsewhere and no decision
  changes; doctor warns. Inside a `launch` session nothing is written (`PHIWARD_HOOK_ROOTS`
  set): an agent that sets it in Mode A can only drop a line, never change a decision.
- **The IPC sockets stay in every sandbox list; the machine decides only messages and install's
  check** (PR 7, 2026-11-30). The bubblewrap version no longer takes the Docker and Kerberos
  KCM sockets out of Claude Code's sandbox lists: that left them to a seccomp filter that can
  fail open, and the version was wrong both ways (RHEL 8's 0.4.0-3.el8_10 hides a socket).
  `machine` probes the judged bwrap on a socket of phiward's own in a private folder
  (`$XDG_RUNTIME_DIR` when it is a private tmpfs, else a fresh folder in `/dev/shm` when it is
  a tmpfs, else one in `~/.phiward`, whose NFS case is not measured); no list reads the answer.
  On Linux, `install claude --write` refuses when the probe says no, with the step of the
  arch: setup's env on x86_64 (`exec $SHELL -l` when `~/claude-env` is made but not on PATH),
  old_bubblewrap or `run --remote` on aarch64, `run --remote` or the admins' update elsewhere;
  "unknown" writes, with the row's step. No `bwrap --version` is run anywhere.
- **`[shell] old_bubblewrap`: the last resort, user config only, no end date.** It takes the
  sockets out of the lists, only on Linux x86_64 and aarch64 (`hidden.sockets_blocked`); doctor
  lists it as ignored elsewhere. setup offers it only after `~/claude-env` was declined or
  could not be made, or where it is no fix (Claude Code 2.1.346 and newer runs the system's
  bwrap when there is one), and only when the probe says no (never for a missing bwrap), and writes it
  in the config diff before the wiring. Each session start and doctor name what it costs; on a
  node whose bubblewrap hides a socket, doctor and setup offer its removal.
- **A group may not write the bwrap the sandbox runs, unless the user accepts it.** Group write
  on the prefix, `bin/`, `lib/` or the file refuses, with setup's step: `~/claude-env` (the
  default), `chmod -R go-w`, or `[shell] group_writable_ok = ["GROUP:FOLDER"]` (user config,
  the folder by realpath, each group of an item that is group-writable, as the refusal names
  them): then a warning, and setup's next check in the same run counts it. The model is git's
  `safe.directory`, keyed also on the group. Only the user's own items can be accepted: one
  another account owns, root included, stays refused.
- **The session note says "phiward changed" from a settings read alone**, beside
  `machine.note_line`'s probe (which stays: a home shared by nodes with different bubblewraps
  needs it). Linux with the socket filter, old_bubblewrap off, an IPC socket that exists here,
  `shell_reason` with no hidden path None (the sandbox is on and its bwrap passes), and with
  that socket as the hidden list not None.

- **setup skips the questions of a part whose row is "no"** (PR 6c, 2026-11-30). The rows of
  the first screen (`machine`) still never reach a guard, the hook, the wiring or launch. They
  may now remove questions from setup: only the gateway's, only on "no", never on "unknown".
  A skipped question is never looser than its Enter: the config keeps what it has, a new
  real-data config still gets `@genomics`, no write place is added and no program approved.
  Mode A "no" skips nothing: the [network] answer costs nothing where the sandbox cannot run.
  The launchers row has no offer of its own: the wiring at the end of setup already fixes
  phiward's own modes (`install.fix_own_modes`); setup says so before it asks. The folder of
  `claude` on PATH is fixed with no question, in the Machine part and in install before the
  version is read: with umask 002 it hid the version, and the wiring silently left out the
  protected patterns. Only inside the home folder, never the home folder itself, top down and
  never through a link; claude's own install tree is not changed (no check reads it).

- **`[no_phi] folders`: the operator's opt-out for folders with no PHI, Mode A only.** User
  config only, exact absolute folders (not their subfolders). Where the session's project is a
  listed folder that passes its check, the hook acts as with `[shell] best_effort` for Bash
  and Monitor, and only when the sandbox openers alone leave the shell unconfined
  (`claude_settings.no_phi_reason`; neither `filesystem.disabled` nor the unix socket and Mach
  service openers are among them, by the operator's decision: Docker's daemon runs outside
  the sandbox, so Docker goes through `excludedCommands`): every other cause keeps
  the blanket refusal, so `denyRead` holds for every root. No Claude Code setting is written. Load checks only the text (a
  relative entry is a problem); the hook checks the one matching entry: no link on its path, a
  real folder, launch's project rule without PATH, not inside or above a protected path; a
  failing entry is not relaxed, and a missing one relaxes nothing. Kept on: protected roots,
  the prompt scan, the project scan (it warns and does not stop), the asks for files that run
  later, the guard files. `launch` runs as usual there, with a NOTE (it stays all or nothing).
  Shown at start and in doctor, not at the end (phiward has no step there in Mode A). (Why:
  the operator asked for a way to work where there is no PHI, not a refusal of the tool. Turned
  down with it: dropping the asks for files that run later there, and making launch refuse a
  listed folder.)
- **`launch` keeps this project's transcripts, by default.** `--resume` and `-c` are daily use.
  `[launch] keep_transcripts = false` (user config only) turns it off. phiward never parses a
  transcript (Claude Code's format is internal): launch names one folder
  (`CLAUDE_CODE_PROJECT_DIR_NAME`, 16 hex of the project path's sha256) and moves it whole,
  plain files and real folders only, without `memory/` (an instruction, kept under `--memory`
  and quarantine) and `mcp-tasks/`; it merges into a copy under the carry-over lock and renames
  it into place. A planted transcript is an instruction carried across sessions: a stated limit
  (`open-transcripts`), not quarantined. The permission mode is not pinned: Claude Code does not
  restore bypass on resume (re-read at each release, docs/releasing.md).
- **An activated `.venv` is still refused under `launch`, with its own step.** Rejected: making
  the PATH folders read-only and starting anyway (pip, uv and npm write `.venv/bin` on nearly
  every install).
- **`launch`'s proxy refusals name the way out.** The reason goes in the 403 status line too
  (most clients print only that), a private address names `[launch] private_networks`, refused
  hosts are listed at exit, and an `ANTHROPIC_BASE_URL` the proxy would refuse stops the start.
  Nothing is allowed that was refused before.
- **Mode A: an `excludedCommands` entry gives every shell call the text check.** While the
  merged list phiward reads (`claude_settings.excluded_entries`, every `confining_folders`
  folder) is not empty, every Bash and Monitor call gets `[shell] best_effort`'s text check,
  not the blanket refusal; `confinement_reason` keeps its meaning (doctor, launch's inner mode).
  (Why: Claude Code matches entries by its own text matcher. Three review rounds of predicting
  which calls it excludes (`maybe_excluded`) each found a bypass: quotes, wrappers and
  assignments, `:*`, backslash-newline, `*` inside a word. The guess was removed. Cost: while
  an entry is set, D8 refuses paths built from what the guard cannot see; entries from an MDM
  profile, server-managed settings or `--settings` are not seen.)
- **While an entry is set, the job programs (`sbatch`, `srun`, ...) are refused by name**
  (`JOB_PROGRAMS`): any word of a command counts, whichever entry it is, so this too predicts
  nothing. From a program that only reads or prints its words (`_ONLY_TEXT`: `grep`, `git`), or
  `command -v`, the rest is text. What that lets by (`git bisect run sbatch`) and a name built one
  shell deeper (`echo 'sbatch x' | bash`) are rare; the hook is a first layer. A gateway command that submits jobs was turned down: RHEL 8 has no gateway, and the
  operator can submit in a terminal of their own.
- **`sandbox.network.allowLocalBinding` opens the sandbox on macOS only,** decided when the
  check runs (`sys.platform`), not at import. (Why: Claude Code's docs say it reaches every
  local service on macOS and has no effect on Linux. Cost: if a Linux release gives it an
  effect, this is wrong; the release check reads the docs again.)
- **macOS `launch` allows binds, and states the limit.** A session can listen on any address,
  so a server it starts on every interface is reachable from the LAN; it can serve what the
  session can read, never a protected root. (Why not a deny: Seatbelt's `localhost` filter
  for binds also matches `0.0.0.0` and `::`, and a literal address cannot be named, so loopback
  cannot be kept alone; a total deny breaks localhost dev servers, test fixtures and Claude
  Code's sign-in callback.) The threat model and launch.md say it, and advise
  `--bind 127.0.0.1`. Linux has its own network namespace and is not affected.
- **The project scan walks the project itself, with no git.** One `os.scandir` walk, following
  no link, covers tracked, untracked and git-ignored files alike (a copied CSV sits in an
  ignored `data/`). (Why no git: `git ls-files` reads the project's `.git/config`
  (`core.fsmonitor`) and `git log -p` runs its diff drivers and textconv; both run code an
  agent may have written, outside any sandbox. Cost: no history and no commit messages; the
  pre-commit hook covers new commits.) It uses subject kinds only (`sanitize.subject_sanitizer`:
  the effective packs, so a repo file can only add refusals, and the user's patterns; no
  dates, positions, numbers, roots, entry names or `names_from`, which a project holds
  everywhere). Launch refuses on a finding (2 s; over it, warn and start); doctor scans with no
  limit and warns, `--headless` fails; in Mode A the SessionStart note warns within 2 s and
  never stops a session. Output: kinds, counts, and masked paths only with `--show-paths`.
  `[sanitize] scan_allow` is user config only, by absolute path (a hash was turned down: test
  fixtures change often). Under a budget the walk lists every name first, then reads the
  instruction files and then the smallest files, 64 KiB each: the rules' regexes are most of
  the cost (about 0.4 us per 40-character line per rule), so a line no rule matches as written
  skips the sanitizer's other steps only when it is plain (ASCII, no control character, `\` or
  `%`), where that skip is exact (a test checks it).
- **The `clinical` rules are always on, and the project scan and the pre-commit hook leave them
  out.** They need a label
  or a form that ordinary text does not have (measured on made-up text: 0 of 400 ordinary
  prompts, 1 of 100 near misses). `[sanitize] packs` cannot turn them off, as a list written before
  0.2.1 would. They do not count as a rule for the site's sample IDs (doctor's warning, the
  note of `run`). A bare MRN in a prompt is stopped only with the site's length and only alone on
  a line or in a table cell: anywhere in the text it stopped 12 of 100 near misses. (Why not in the
  project scan: `launch` stops on a finding, and an e-mail address is in 1 of 6 source files.)
- **In text mode a column header is read as the label before each cell** (`sanitize.TextTable`):
  `dob` over `1950-01-02` is masked as `dob: 1950-01-02` is, by the `clinical` rules alone. So
  there is no second list of headers, and a count (`n_patients`, `41`) stays. The wide list of
  `--table` is not used here: it hid ordinary counts. A CSV cell in quotes is read with the `csv`
  module (names are written `"Last, First"`); `--table` itself still turns such a row into text.
- **A prompt is stopped for the name of an entry under a root, but not for an everyday one**
  (`nameindex`): 8 characters or more (6 with three digits) with a letter and a digit, or two or
  more capitalised words. With every name that has a separator or a capital letter, `README.md`,
  `Makefile`, `Dockerfile`, `environment.yml` and `requirements.txt` stopped 5 of 400 ordinary
  prompts; with this rule, none. In a path below a root or a `[remote]` root each name with a digit
  counts, and each with two words that start with a capital letter (`may_be_id`); the path itself is no reason to stop. Before 0.2.1 it was, and the prompts that people type
  to start work ("count the lines of ~/data/patients/cohort.maf") were stopped. `@` before such a path
  stops the prompt: Claude Code sends the file by itself (measured with 2.1.327, 41 spellings: no
  path without `@` does). Turned down: letting `run2.tsv`, `chr7.vcf.gz` or a date through in such a path. Each rule that did so
  also let IDs through (`P1`, `pt7`, a folder named after a birth date). The names are salted digests in `~/.phiward/names`, made at the
  start of a session: a prompt check has 10 seconds, and under `launch` it cannot read the roots.
  A session can read that folder: the masks of its shell output need it in the sandbox.
- **A line of `names_from` with no `/` is a plain list** (a person or an ID): before, it gave no
  name and the gateway refused every command. A person's name counts in both orders; one name
  alone (`Example`) is masked in output only, as many are ordinary words.
- **Shell output is masked by wrapping the command, not by a hook** (`shellmask`): a PostToolUse hook
  does not run for a failed command, and Claude Code sends the original when such a hook crashes or is late.
  The wrapper masks everything but what Claude Code gives `CLAUDE_PROJECT_DIR` to (hooks, servers): the
  other way round, a command without the expected text around it was shown raw. A `[no_phi]` folder is
  masked too: a command there can print another project's file.
- **The replies of Grep, Glob and MCP tools are masked by a hook** (`replymask`), as nothing can wrap them.
  Claude Code sends the original when the hook dies, so it has a time limit of its own below Claude Code's.
- **An identifier in an instruction file holds the session, it does not warn** (`startfiles`):
  Claude Code sends these files with each request and no hook can change them. The answer is made
  when Claude Code reads the files (SessionStart) and kept until it reads them again: a check of
  the file at each prompt would let the old text go out once the file is mended. The `clinical`
  rules count here, unlike in the project scan, but not e-mail addresses (in 38 of 488 public
  READMEs; the other rules together in 3).
- **The masking check tests the user's own rules by their own examples.** `[sanitize]
  examples` is user config only and holds made-up values; phiward never makes examples from a
  regex (such a value only proves the regex matches itself), and the built-in packs' values live
  in the tests (the self-check covers the installed packs). A value passes only when nothing but
  placeholders is left of it, in text and table mode, and the prompt scan blocks it; a made-up
  path below each root, protected pattern and remote root is cleaned too. The words name
  indexes only. Doctor warns, launch refuses, `--headless` lists it; the broker checks once at
  its start and refuses every request while it fails (a fixed config is a changed config, so
  the restart checks again). Any error is a failure. (Why: a rule edited or weakened still
  loads, and nothing else would notice. Cost: a config that started before may be refused.)
- **`phiward pseudonymize` is the operator's own command.** It joins `gateway.OPERATOR_ONLY` and
  refuses without a tty on stdin and stdout; the boundary is the key folder,
  `~/.phiward/backups/keys`, below a folder hidden in all three modes and made at install (it
  refuses until then). Codes are `S` and 4 digits drawn with `secrets` from the unused ones; a
  key is only appended to. The output is a new file only inside a user protected root, rows
  shuffled by default (`--keep-order`); every ID-glob column is coded, dropped or kept by name;
  messages give the row count only. One key per ID kind. (Why: the agent can read the
  operator's terminal, gateway commands read roots, and counts of new IDs confirm planted
  guesses. Cost: refused before install; masked reads only.)
- **`phiward pseudonymize` reads more kinds by the extension chain.** `.tsv`, `.csv`, `.txt`
  (a TSV of 2 or more columns: free text is refused) and `.maf`, each also `.gz`; the content
  must fit the chain, and OUT has the same one. gzip is read in chunks up to 1 GiB expanded
  and written with `gzip.compress(mtime=0)` (no input header field), checked by reading it
  back. A MAF keeps only a `#version` line with a number and its coded headers; the operator names
  the barcode columns and keeps the other ID-glob columns by name. One scan of the whole
  output (codes, headers and the kept line included) replaces the scan of kept cells; the draw
  skips a code it would flag. Any exception in reading or writing is one fixed refusal.
  Parquet is never read (convert it first).
  (Why: one shape for every kind, and what is written is what was scanned. Cost: a long
  `--keep` for a MAF; Parquet needs a step.)
- **`phiward pseudonymize` codes Markdown pipe tables.** Only tables and blank lines; every
  other line is free text, refused (decision C). Each line of a table starts and ends with
  `|`, and the second is the alignment row. A line with a backslash or a backtick is refused
  (an escaped pipe or a code span has no safe split), and so is a line with `<`, `[` or `]`
  (no inline HTML, links or images: parsing them as CommonMark does was tried in review and
  removed), a body row of alignment cells only (two tables with no blank line between them),
  and a header with emphasis or an entity (it would dodge the ID-glob rule). Each table goes through the table rules
  (`build`) with the names its header holds; each name is in some table; one draw knows the
  IDs and values of all tables. Only a table with a coded column is shuffled. The scan reads
  each cell raw and in each round of NFKC, `sanitize.unescape` and `html.unescape` (a
  superset of the entities CommonMark decodes), each also with emphasis marks removed; a
  cell still changing after 4 rounds is the one fixed refusal. In every kind, the scan reads
  every Unicode dash (Pd, and U+2212, U+2043, U+02D7, U+30FC) as `-`, and an ID of 5 or
  more characters with a letter is also matched with every character but letters and digits
  removed from it and the field; digit-only IDs are never joined. Two IDs are twins (refused)
  exactly when they share a form the scan reads (`_twin_forms`: each of `_forms`, and the
  letters and digits only of a long one with a letter): one rule, the scan's forms, so two IDs
  that are the same once normalized never get two codes (Arabic-Indic digits, `%2D`,
  `FAKE PT 0001`, `FAKE.PT.0001` were missed before). One ID inside a longer one
  (`FAKE-PT-0001`, `FAKE-PT-00011`) is not a twin. Cost: a key that already holds a twin
  pair cannot code either ID again; start a new key.
  (Why: the same rules as a table, and a cell's rendered or decoded form is what a reader
  sees. Cost: tables with escaped pipes or code spans, and reports with prose, are refused.)
- **The pseudonymize scan reads an invisible mark as nothing, and allows a mark only where that
  is safe.** In the text of every round of decoding (and each Markdown reading), a control
  character other than a tab, a line break or a CRLF is refused in every field, and so is an
  invisible mark (`drop_invisible`), except in kept free text (a body cell, a JSON value): there
  a run of marks right beside an anchor passes. An anchor is a non-ASCII So, Sk or Me character
  that NFKC, the case fold and the dash fold leave as it is and that no form of an ID holds: in
  no word for any rule of the scan, so a mark beside it, read as nothing or as an edge, moves no
  ID's edge. A text still changing after 4 rounds is refused. A line break or a tab is an edge,
  as a space is (`999\n0002` holds no `9990002`). (Why: one reading, and the marks it cannot
  read safely are refused where they enter. Cost: ideographic variation selectors, a mark after
  a letter, `™` or an arrow, and ANSI colour codes in kept text are refused.)
- **`phiward pseudonymize` codes JSON values at key paths.** `--columns`, `--drop` and
  `--keep` take paths (`.` a key, `[]` every element; keys matched exactly). A coded value is
  a string or an integer (a string code); `null` stays; other kinds are refused. Keys that are
  IDs are refused, not coded (decision F): every key passes the sanitizer unchanged and the
  scan. The ID-glob rule applies to scalar paths only (`samples[]`, `samples[].id`; a `[]` at
  the end of a path is dropped for this): a key that holds only objects or arrays needs no
  name (a rule for containers was tried in review and removed). `--drop` takes a container
  whole. A path that matches nothing or meets another kind of value is refused. Only the
  array at the last `[]` of a coded path that goes on to a key is shuffled, and that is
  refused when an array of the same length sits beside it (pairing by position), unless
  `--keep-order`, which stays one switch for the whole run; a coded path ending in `[]` needs
  `--keep-order`. Duplicate keys, `NaN`, `Infinity`, a number out of range, more than 4300
  digits, nesting past 100 and a lone surrogate are the one fixed refusal; any top level is
  taken. The scan also reads a whole number as its integer (`1234.0`). Output:
  `json.dumps(ensure_ascii=False, indent=2)`, read back and compared with the kinds; the run
  prints a fixed line, no count (decision G). `main` turns any unexpected exception into one
  fixed text, and a new key file a failed run made is removed. (Why: the same rules as a
  table, with the path as the header. Cost: keys with `.` or `[` cannot be named.)
- **`phiward pseudonymize` codes a VCF's sample names.** All of them, with no `--columns`,
  `--drop` or `--keep`. A name that is a word (a short stop list), has no digit or is under 3
  characters is refused; `--keep-samples N` keeps one by sample number, out of the key, with
  no name typed (decision J). The `##` lines come from an allow list (`fileformat`, `INFO`,
  `FORMAT`, `FILTER`, `ALT`), each passing the sanitizer unchanged; `contig` keeps its `ID`
  only (decision K). The `#CHROM` line keeps its fixed headers and the codes take the sample
  names' places (decision E). Records keep their order and values; the sample columns are
  shuffled, one permutation for every line. The scan reads each tab field whole and split on
  `; , = | :`, and the draw avoids each of those parts. The stop list is matched on the
  NFKC, case-folded name. Two IDs with one NFKC, case-folded form but other text (in the
  input, or in the input and the key) are refused, in every kind (one rule, in the draw). A
  BGZF input must end with the EOF block. BGZF in gives BGZF out (blocks of 0xff00 bytes, the EOF block), plain gzip
  gives plain gzip, a mix is refused (decision H); 1 GiB in memory, no streaming path
  (decision I). (Why: a word in the key links unrelated subjects; `tabix` needs sorted
  records and BGZF. Cost: provenance in dropped lines; genotypes stay.)
- **`phiward run --table` reads CSV/TSV by column.** Cells under an identifier header (a
  built-in glob list plus `[sanitize] id_columns`, user config only, additive) are masked whole;
  plain numbers pass only in parsed cells of other columns; every other line is text mode.
  `[sanitize] table = true` still gates it and stays off by default. The git hook and
  `phiward sanitize --table` keep the per-line meaning. (Why: the column, not the shape, tells an
  identifier from a measurement. Cost: a forged header or an unmatched column still passes
  numbers; stated in the threat model.)
- **The built-in ID column list is broad and cannot be shortened** (some numeric columns show
  `<IDCOL>`).
- **One table per output.** The header may only be the first non-empty line, never looks like
  data (no 3-digit run, no identifier rule match), and names an identifier column (else the
  output is text: a table without one keeps no numbers; prose with commas is not a header). The first line that is not a row that
  fits (an empty line, another field count, a quote or escape, no plain-number cell, as in a
  second header) ends column mode for the rest of the output. (Why: two rounds of rules for a
  second header leaked; the mechanism was removed. Cost: a first line of data is read as a
  header, stated in the threat model.)
- **When `--table` finds no header, one fixed note says so** (no count).
- **Which CI cells run when.** A pull request runs Python 3.9 and 3.14 on Ubuntu 24.04 and 3.14
  on the newest Ubuntu (3 cells); a push to develop runs every version from 3.9 to 3.14 on Ubuntu
  (7 cells). macOS joins (13 cells) for every other event: a release or hotfix branch push, the
  tag (through `workflow_call`), a manual run. The short Python list is chosen only for a
  `pull_request` event, and macOS is left out only for a `pull_request` or a push to develop,
  never by any other branch or ref, so a new event gets the most. A push to main runs nothing:
  its tag runs the suite before publishing. Each pull request gets the macOS suite on 3.9 and
  3.14 in a fresh Tart VM on a maintainer's Mac (`scripts/mac-check/vm.sh`, with
  `GITHUB_ACTIONS=1`, so the runner-only tests run too). (Every cell runs the whole suite. The
  reason is the queue: GitHub's macOS runners are shared and few; runs waited 11 to 47 minutes,
  and jobs were cancelled unstarted, each a manual re-run. What it costs: a bug only on macOS
  with 3.10 to 3.13 is found at the release branch, or by `vm.sh --all`.)
- **A program list entry is the file that runs.** Under `[broker] commands`, a bare name runs what
  the broker's `PATH` finds, called by that name alone; a path entry is a real file (no link, no
  `..` on it) and runs as itself; a folder entry runs a name in that folder. A repository's list
  only narrows the user's. (Every earlier rule that matched a path to a name, or kept the name
  given, opened a hole.)
- **What is checked is what starts.** A file is read once; a link is never followed again between a
  check and its use.
- **A session in the home folder is not confined.** Its sandbox may write the places that start
  programs later (`~/.config`, `~/.local/bin`, `~/Library/LaunchAgents`).
- **Copies never replace an existing file** (local copies, pulls, pushes).
- **The agent sees only success or failure** of a gateway command (`exit=0` or `exit=1`); the real
  status and counts go to the broker's log.
- **Protected roots are read only for gateway commands;** they write only in `[broker] write_to`.
- **The network is open by default** in both modes; `[network] limit` narrows the shell's.
- **The standard library only;** no dependency is added, also not for tests (beyond pytest and
  pytest-timeout).
- **Plans stay local** (`.agents/plans/`); findings that are not fixed yet are reported privately.
- **Linux: a launch knows it is inside a session by a seccomp fingerprint.** The tool's filter
  answers syscall 360 (unassigned on x86_64 and aarch64) with errno 3917; only that exact errno
  counts, and the launch then runs its command directly, as on macOS. Any process may install such a filter on itself and its children, so the fingerprint is not a secret: forging it needs code running in the launcher or one of its ancestors, and such code could skip `launch` anyway.
  Any launch inside a session, also for another project, runs under the outer profile (that
  project's repo config is not applied), as on macOS.
- **`[launch] write_to` folders are second projects for the kernel profile** (the operator,
  2026-11-23). User config only; checked when launch starts, never by the hook (a missing
  sibling disk must not stop the hook in every project). Each one gets the project's start
  checks, the gateway's grant check, and no overlap with what a session may not read (a
  `[broker] write_to` folder, credentials); then the project's read-only rules, scan and end
  report. Decided with it:
  - a listed folder inside the project is dropped (the project is written already); one inside
    another listed folder is dropped, the outer kept;
  - a missing entry is skipped with a NOTE and a doctor line; it adds no write place;
  - no placeholders in a listed folder: what exists at the start is read-only; on Linux a
    missing one can be made, and the end report names it ("It cannot be for every write
    folder");
  - launch adds `--add-dir D` for each folder to `--tool claude`;
  - one shared 2 s scan budget for the project and every listed folder, the instruction files
    of every folder first; those not read in time refuse.

## Turned down

- **A new hidden folder for the decision log (`~/.phiward/log`):** a hidden path that exists but
  is not in an older install's denyRead makes the hook refuse every sandboxed Bash call until a
  reinstall. The broker's log folder is hidden already.
- **Masking fields of a decision log entry (as OPA does):** an entry is built from fixed fields
  instead, so there is nothing to mask.
- **A second reading of the pseudonymize scan with every invisible mark as an edge** (and a
  window around each mark, later): every mark was read one way or the other, never each one its
  own way, and each decoder (escapes, surrogate pairs, the latin-1 fallback, entities with
  leading zeros, ANSI sequences, emphasis) opened one more gap. The scan reads a mark as
  nothing and refuses a mark that is not beside an anchor (decided above).

- **A bubblewrap version gate for the IPC sockets** (removed in PR 7): the version does not say
  whether a build hides a socket; the probe does. Also not Debian's user-private-group rule to
  allow group write: sssd and LDAP member lists can be incomplete, so it would often be "cannot
  decide".
- **For the Linux view's entries: a retry, `--ro-bind-fd`, or binding them by descriptor.** bwrap
  (0.9.0) reads a descriptor's name back and mounts that name, also with `--ro-bind-fd`, and
  cannot mount a removed entry by descriptor. A retry hides the race. The entries are bound by
  name with `--ro-bind-try`, and the helper checks the view before the tool runs.
- **A pseudonymized table outside the protected roots after a check that nothing would be
  masked:** false assurance; the check does not see names in free text, zip codes, ages or rare
  diagnoses.
- **The pseudonymize key in a protected root, or in a new hidden folder:** gateway commands read
  roots (a key line no rule matches comes back whole), and a hidden path made after a profile was
  built is not hidden from it.
- **Parquet in `phiward pseudonymize`** (an optional `pyarrow`, or a reader by hand): a large
  native library in the process that holds the key folder, or thousands of lines over
  untrusted bytes. The operator converts it to TSV.
- **Free text in `phiward pseudonymize`** (`.txt` prose, replacing the key's IDs as tokens):
  the scan finds only IDs phiward knows, so a name or another subject's ID would stay beside
  the codes.
- **Parsing quoted CSV in `run --table`:** one more parser in a guard; a quoted row is text mode.
  Revisit with a real need.
- **`phiward sanitize --table` by column:** the hook and manual use stay per line.
- **A repo file adding ID columns:** `id_columns` is user config only for now, though it would
  only add masks.
- **Regex header matching:** globs only.
- **Running the tests in parallel (pytest-xdist):** a new test dependency, and timing tests depend
  on running alone.
- **Regrouping the test files by feature:** helpers of the same name differ from file to file, so a
  move can change what a test checks. `tests/README.md` indexes the files instead.
- **A separate quick CI matrix:** CI runs the whole suite on every cell. (A pull request runs
  fewer cells, never fewer tests on a system it runs: see "Which CI cells run when".)
- **A supervisor that kills a gateway command's leftover processes on macOS:** the command can kill
  the supervisor first; the limit is stated in the threat model.
- **Generic /proc signals for "inside a session" on Linux** (`NoNewPrivs`, `Seccomp: 2`, a user
  or PID namespace): Docker, systemd and Claude Code's own sandbox show them too, so a launch
  there would skip its own profile. The seccomp fingerprint is used instead.
- **Falling back to a private run folder when `~/.phiward` cannot be written:** that also happens
  outside a session (read-only or root-squashed home folders), where the server's caches would
  go to a folder the agent can write. Refuse instead.
- **Repository roots only inside the repository:** a repo config protects folders next to it
  (`../secret`); the name listing this allows is stated in the threat model.
- **An idempotent read of the escaped space** (`\\` and `\ ` in one pass, or `\ ` until nothing
  changes): `unfolded` reads a backslash pair before a space again on a second call, and the
  sanitizer's decoded look and the pseudonymize scan rely on that to find a quoted name
  (`"FAKE\\ Jane"` for `FAKE\ Jane`). Each idempotent rule tried masks less in some quoted
  spelling; a test pins the quoted case.
