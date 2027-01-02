# The tests

Every test uses made-up folder trees with obviously fake identifiers (`FAKE-PT-0001`,
`SECRET-CONTENT-0001`); nothing reads a real config or real data. `conftest.py` makes the trees
and the fixtures (`tree`, `broker`, `launchers`, `home`); `helpers.py` holds the shared helpers
(`CONFINE_WHY`, `needs_confine`, `protect`, `gone`, `ready_line`, `write_file`...).

## Running them

```bash
uv run --with pytest --with pytest-timeout python -m pytest --timeout=300 \
  --basetemp=/tmp/phiward-pt
```

- `--basetemp` (macOS): the made-up trees go outside the per-user temp folder, as in CI. That
  folder is a session's write place, so launch would refuse the made-up Claude Code there. Not
  under your home folder either: a `.claude` there makes every tree a project. pytest empties
  the folder on each run. (On Linux a session replaces `/tmp`; CI uses `$RUNNER_TEMP`.) The
  suite refuses to start when the folder, `PYTEST_DEBUG_TEMPROOT` or `TMPDIR` is inside a git
  work tree (a test's commit would land in that repository), a `.claude` folder or a folder
  that holds one (a Claude Code project, your home folder), and when
  `PYTEST_DEBUG_TEMPROOT` (where the run's made-up `HOME` goes) is inside the basetemp, which
  pytest empties. On Linux, the SBX_TOOLS tests of `test_sandbox_check_judge` need a
  basetemp outside `/tmp` (CI's and linux-check's are); with one in `/tmp` they skip.
- Your home folder stays out of the run: the run and each tree have a made-up `HOME`, and a
  child process with your real `HOME` fails its test. A Python child also sees that `HOME` in
  the password database (`tests/childsite/sitecustomize.py`). No `claude` is on PATH: a PATH
  folder that holds one is left out (a NOTE names one outside your home folder); a test that
  needs a `claude` puts a made-up one there. Settings variables that point into your home
  folder (`PHIWARD_CONFIG`, `CLAUDE_CONFIG_DIR`, `XDG_*`) are cleared. Limits: a test marked
  `real_home` uses the real home folder on purpose (the macOS session canary, CI only), and a
  child with no `HOME`, or a Python child started with `-I`, `-E` or `-S` (phiward starts some
  of its own so), still finds your home folder in the password database
  (`_children_never_see_the_real_home` in conftest.py lists all). This matters on your own
  machine only: in CI and in linux-check the account's home folder holds nothing. Run the
  suite in linux-check (a Linux container) to keep your home folder out entirely. A made-up
  `/etc/passwd` under bubblewrap cannot close the gap: inside it, root's files show as owned
  by uid 65534, so phiward's owner checks would refuse files that no real account owns.

- `-m "not slow"`: the quick loop; it leaves out the cost and property tests over many entries
  (marked `slow`). Every full run and CI run them.
- A test that needs the kernel sandbox (macOS `sandbox-exec`, Linux `bwrap`) skips without one;
  with `PHIWARD_REQUIRE_CONFINE=1` (CI) a missing backend fails the run instead.
- `PHIWARD_CHECK_SKIPS=1` (CI) fails the run on a skip not listed in
  `expected_skips_<platform>.txt`; `PHIWARD_WRITE_SKIPS=FILE` writes this run's skips.
- Linux in Docker, two Python versions and two layouts: `docs/releasing.md`.
- macOS in a fresh VM, with the tests that run only where `GITHUB_ACTIONS` is set:
  `sh scripts/mac-check/vm.sh` ([CONTRIBUTING.md](../CONTRIBUTING.md), "macOS tests in a VM").
  CI runs macOS only for a release or hotfix branch, a tag and a manual run.
- The renv test of test_v2_runs_later needs `Rscript`, renv and bubblewrap, so it skips in CI
  and in `scripts/linux-check`. Run it in a Linux container that
  has them (Ubuntu 24.04: `apt-get install python3-venv bubblewrap r-base-core r-cran-renv`),
  with `PHIWARD_REQUIRE_CONFINE=1`, before a change to launch's list ships.
- `scripts/linux-check` makes `/etc/nsswitch.conf` a link, as authselect does on RHEL. CI's
  is a plain file. So the broker tests of test_v2_remote check the gateway's user lookup
  through such a link only in linux-check: run it before a change to that lookup ships.

## Where a feature is tested

Many files are named after the review round that found what they test; a file's docstring
says what it holds. By feature:

| Feature | Files |
|---|---|
| The config | test_config, test_v2_rename |
| The one-line installer, `install.sh` (a cut download runs nothing, uv's sha256 pin, no terminal, one yes, what it installs and starts, the versions it and the docs name) | test_installer |
| The hook: protected paths in shell and file tools | test_protected_paths, test_v2_p0a, test_v2_p0a2, test_v2_p0a3, test_v2_p0a4, test_v2_round8, test_v2_round9, test_v2_round10, test_v2_round11, test_v2_round12, test_v2_round13, test_v2_round14, test_v2_round15, test_v2_round16, test_v2_round17, test_v2_shell_code_paths, test_v2_properties, test_v2_fuzz, test_v2_usability, test_v2_final_review, test_v2_release18, test_v2_release18d, test_v2_release18f |
| Globs | test_v2_glob_cases |
| Credentials and other hidden places | test_v2_hidden, test_v2_modes, test_krb5_own_uid |
| Claude Code's sandbox settings and confinement | test_install_and_sandbox, test_v2_part2, test_v2_part3, test_v2_part6, test_v2_sandbox_boundary, test_v2_reason_steps, test_v2_steps_match_install, test_v2_excluded_per_call, test_v2_no_phi, test_v2_records_place, test_v2_claude_env_protected, test_v2_claude_install_protected, test_v2_launch_settings, test_v2_old_settings, test_v2_network, test_v2_file_mentions, test_v2_sandbox_shell_code |
| The hooks phiward writes, run from files in the package (the script, its variable list, `entry.py`, the plugin's copies, old entries replaced, doctor's notes, launch's Claude Code floor on macOS) | test_hooks_from_files |
| Tools other than Bash (MCP tools, Copilot) | test_v2_tool_rule, test_v2_shell_names, test_v2_refusal_words, test_v2_mcp_source |
| MCP: wrap, list, launch records, launcher | test_v2_mcp_wrap, test_v2_mcp_wrap_cmd, test_v2_wrap_shared, test_v2_backups, test_v2_entry_id, test_v2_one_answer, test_v2_one_wrapped, test_v2_twin_count, test_v2_launch_records, test_v2_launcher_identity, test_v2_launcher_owner, test_v2_launcher_path, test_v2_path_risk, test_v2_attacks, test_v2_review_round3, test_v2_review_round4 |
| The broker's version in its status file, at doctor and `--headless` | test_broker_version |
| The broker stops on SIGTERM and SIGHUP at any point of its loop (the handler takes no lock) | test_broker_stop |
| The broker's config fingerprint in its status file, at doctor, `--headless` and `--json` | test_broker_config_print |
| Two brokers with their own spools in one home and cache: each removes and rewrites only its own scratch folder and status file; doctor names the scratch no running broker owns | test_v2_spool_ownership |
| The gateway and the broker | test_confinement, test_round2, test_round3, test_round4, test_round5, test_v2_broker_path_writable, test_v2_broker_replies, test_v2_speed, test_v2_probe_bugs, test_v2_release_review, test_v2_placeholder_counts, test_v2_gateway_places, test_v2_gateway_instruction_files, test_macos_gateway_profile_file, test_macos_inline_code |
| HPC: remote runs and pushes; copy run from files | test_v2_remote, test_v2_push, test_macos_copy_from_files |
| `phiward copy`: local paths resolved once; a local copy or a pull delivers no file Claude Code or git reads (a push sends some of them) | test_v2_copy_paths, test_v2_copy_instruction_files |
| `phiward pseudonymize` (codes, the key folder hidden also when made later, the places, the messages; the kinds, gzip and BGZF, MAF, VCF, JSON, Markdown, the scan of the output; invisible marks in IDs, the warning for reused codes the sanitizer masks) | test_pseudonymize, test_pseudonymize_formats, test_pseudonymize_marks |
| The prompt scan (the core, `prompt-scan claude`, the wiring in both modes, doctor, the corpus of ordinary prompts, speed) | test_promptscan |
| The masking check (`[sanitize] examples` and the roots, at doctor, launch and the broker's start; the prompt scan's build and check) | test_phicheck |
| The masking check asks the hooks about the made-up path below each root and pattern | test_phicheck_hook |
| The masking check's self-test of `[network] limit` (a listed host allowed, an unlisted one refused) | test_phicheck_network |
| The leak test for typical sessions: a scripted session (`data/leak_session.jsonl`, stream-json shape) replayed through the session note, the prompt scan, the hook, the gateway and `phiward mcp`, in Mode A with two configs and under launch (Linux; `notes.md` allowed by `[sanitize] scan_allow`); planted values (`leak_values.py`) checked by kind and place; a control session; faults made through the config; launch refused by the project scan for the `notes.md` plant. The driver is `leak_session.py`. Not covered (the test's docstring, and the threat model's `known-leak-test`): `CLAUDE.md` and other instruction files, the git status in the system prompt, `!` commands, MCP servers that are not wrapped, compaction, Claude Code's own sandbox in Mode A, IDs in project files outside the roots in Mode A (sent; the note warns), and Claude Code's own file tools (the replay's Read, Grep and Glob are models of them) | test_leak_typical |
| What a session's shell commands print is masked: the command behaves as without the wrapper, hooks and servers only run, nothing runs when the masks cannot be built, the wiring; table rows printed without their header line | test_shellmask |
| Sample names that stand only in the header of a VCF, BCF, SAM, BAM or CRAM file: masked in what a command prints, here and on a host | test_sample_names |
| What no rule can check: a picture or a PDF that Read opens (asked, warned or refused) or that is pasted into a prompt, `setup --pictures`, and doctor's warning about the text selected in an editor | test_pictures |
| Read, Edit, Write and the plain shell commands whose file Claude Code keeps do not open a project file with an identifier; a file that cannot be checked; what the refusal says | test_filecheck |
| What Grep, Glob and MCP servers give back is masked: each shape of Claude Code's, a reply that cannot be checked, the wiring; their errors: the small plugin, where install and launch put it, doctor's line | test_replymask |
| What Claude Code keeps of its conversations (`~/.claude/projects`, `history.jsonl`): a session opens its own part, not that of other projects; the same for Claude Code's temp folder | test_stored_conversations |
| Instruction files (`CLAUDE.md`, rules, imports, the memory index): checked at the session's start, the prompts held until they are read again, `launch` refuses | test_startfiles |
| Names in prompts and lists (a plain list in `names_from`, entry names under the roots, the digests in `~/.phiward/names`, who can read them, a protected path with a space) | test_nameindex |
| The project scan (subject rules only, the walk without git, what is read and skipped, `[sanitize] scan_allow`, launch, doctor and `--headless`, the SessionStart note, never the matched text, speed on a large made-up project) | test_projectscan |
| The sanitizer | test_sanitize, test_columns, test_v2_dates, test_v2_id_names, test_v2_subjects, test_entry_spellings |
| `launch` (the whole tool in the kernel profile) | test_v2_w1, test_v2_w1b, test_v2_r1, test_v2_r1b, test_v2_view, test_v2_launch_races, test_v2_beta, test_macos_profile_mount_jobs, test_macos_launch_no_helper |
| `launch`'s `[launch] write_to` folders (the key, the start checks and refusals, a missing entry, the read-only rules per folder on macOS and Linux, the shared scan budget, the start line, the end report, doctor, SIGHUP and SIGTERM, the record of an unfinished session, the broker's PATH filter and pseudonymize, `--add-dir`) | test_launch_write_to |
| `launch --tool claude` and the operator's `--settings`: the file `install` writes is accepted by its content; one that says more or other, or does not parse, is refused | test_launch_install_settings |
| `launch`'s network: the proxy (token, the address check, an upstream proxy, limits, refusals that name `[launch] private_networks` and the list at exit), the macOS profile's one port, Linux's network namespace and relay, the `ANTHROPIC_BASE_URL` check at start | test_v2_launch_network |
| `[network] limit` under `launch`: the proxy allows only `[network] allowed_domains` (names, `*.`, IP literals, `:port`, read as Mode A reads them) and the model provider's host; one config gives Mode A and the proxy the same list | test_launch_network_limit |
| `launch`'s start step for a project folder on `PATH` (an activated `.venv`) | test_v2_launch_path_step |
| `launch`'s refusal of an empty or relative `PATH` entry (`::`, a leading or trailing `:`, `.`, `bin`) or one with `..`, in doctor and for `[launch] write_to` | test_launch_path_relative |
| The one-line step of each typical refusal, doctor's launch section, the session note's limits, doctor's Mode A notes (package caches, Grep above a root, programs not on the broker's PATH) | test_v2_refusal_next_steps |
| Each refusal names a step its reader can take: the operator's doctor step for a config problem, the operator's step when the hook cannot run, doctor WARNINGs with their fix, the note's loader keys | test_v2_refusal_reader_steps |
| phiward's own bubblewrap is the system one: a bwrap on PATH is never the backend, and the gateway runs /usr/bin/bwrap or /bin/bwrap | test_v2_system_bwrap |
| On Linux without usable Landlock ABI 2 the broker refuses each request at claim, naming `phiward run --remote`, and the gateway never starts | test_v2_gateway_early_refusal |
| the bwrap and socat Claude Code's sandbox finds on PATH: a folder the agent can write before them is refused; a group-writable prefix is refused unless `[shell] group_writable_ok` lists it | test_v2_sandbox_bwrap_judgement |
| Claude Code's PATH as a whole, on every platform: an entry the agent can write (or an empty or relative one) refuses every Bash call, gateway calls and best_effort included; a file tool may not write into a PATH folder; the note and doctor name the entry and the step | test_v2_path_entries |
| what this machine can do: the probe of the judged bwrap (does it hide a socket of phiward's own), setup's first screen, doctor's Mode A row and the session note's line; no decision reads it | test_v2_machine_probe |
| setup's fix: ~/claude-env from a pinned micromamba and pinned packages, its record, the PATH line, never over what setup did not make; the guards on ~/.phiward and tcsh's start files | test_v2_setup_offers |
| `doctor --json` (its fields, the exit status of the text doctor, no path or name from the user's data, "unknown" where doctor cannot tell) and doctor's warning when the phiward plugin is another release than the package (the step by where the plugin comes from, never other text from its files) | test_v2_doctor_json |
| The two reasons the hook layer is not on (the plugin enabled with no installed copy, Claude Code older than 2.1.295) in doctor's text, `--headless` and `--json`, each with one step | test_v2_doctor_hook_layer |
| setup's first screen: the Mode B and launchers rows; the gateway's questions skipped when it is "no", never looser than Enter | test_v2_setup_rows |
| the offline bundle: made for linux-64 and packed with links dereferenced, its code; on the node refused where a session can write, a wrong code, a swapped file, `..`, absolute names, links, hard links, fifos, devices and setuid bits; unpacked, judged, probed and moved into place | test_v2_bubblewrap_bundle |
| setup's socat row (the PATH Mode A reads, managed socatPath unknown) and its socat-only ~/claude-env offer when Mode A is yes | test_v2_setup_socat |
| setup's real-data program list (only the @genomics programs found on the broker's PATH, never empty) and the plugin's note with no config (type /phiward:setup) | test_v2_setup_programs_note |
| setup's fix-only path (asked after a fix or with an out-of-date wiring; an existing config kept as it is, no config write), the check again after each fix, no wiring while Mode A is "no" | test_v2_setup_fix_only |
| setup's look: the 5 step headers, text wrapped to 80 columns, plain mode (NO_COLOR, TERM=dumb, no TTY, no UTF-8 locale), progress lines, the summary, the stop's list of writes, every question's default (the wiring's is No), no old_bubblewrap offer once ~/claude-env is there | test_v2_setup_look |
| setup's Wiring screen: a few lines before the write, default No (Enter writes nothing), `?` shows the full diff, a file changed after the screen is not written, every change of a random merge claimed by a line, a change no line claims (or a key named twice) shows the full diff; `install --write` by hand keeps its full diff | test_v2_wiring_screen |
| setup's download of the pinned micromamba: only the one file of a package with the pinned sha256, placed only with its own pinned sha256, never through a link, a size cap, a socket timeout and a deadline; tests never reach the network | test_v2_setup_fetch |
| Kept transcripts under `launch` (`--resume`, `-c`, `[launch] keep_transcripts`: the folder name, out at the end and in at the start, the merge, the cap, links and left-out names) | test_v2_launch_resume |
| Unix sockets under `launch` on Linux (Landlock ABI 9; below it Claude Code's seccomp filter for `--tool claude`, and no unix sockets for other tools). `conftest.py` plants a made-up native Claude Code that runs as Python (`helpers.tool_py`) | test_v2_launch_sockets, test_v2_nested_launch |
| Files that other tools run later (read-only under `launch` for the tool and a wrapped server, at any depth, with link targets; Mode A's nested `.vscode` and `.idea` on macOS; the network limit's exact host list; renv under `launch`, Linux with R) | test_v2_runs_later |
| A launch inside a session (a wrapped MCP server in Mode B; the Linux seccomp fingerprint) | test_v2_nested_launch, test_v2_w1 |
| Carry-over | test_v2_carryover, test_v2_s17, test_v2_old_glibc |
| phiward's own Python (the self-check) | test_v2_selfcheck, test_v2_full_check, test_v2_fault_place, test_v2_one_rule, test_v2_python_reads, test_v2_round7, test_v2_release8, test_v2_release9, test_v2_release10, test_v2_release11, test_v2_release12, test_v2_release13, test_v2_release14, test_v2_release16, test_v2_claude_folder |
| `doctor`, `setup`, `init`, onboarding | test_v2_doctor_first, test_v2_onboard, test_copy_and_adapter, test_v2_note_service, test_v2_review_final |
| Unattended agents (headless, the SDK) | test_v2_unattended |
| Git hooks | test_githooks |
| The decision log (a fixed set of fields, never a path or a value; no fallback when it cannot be written; doctor's warning; its size limit) and the broker log's dates and size limit | test_decision_log |
| The docs' links and anchors, and the docs the code names | test_docs_links |
| The command reference (docs/cli.md) against each command's help | test_docs_cli |
| The refusals page (docs/refusals.md) against the messages it quotes | test_docs_refusals |
| The configuration table (docs/configuration.md) against the loader's keys | test_docs_config |
| The threat model's limit anchors against tests/limit_ids.txt | test_docs_limits |
| The page for security teams (docs/endpoint-security.md): its command lines and regexes, and on macOS every process phiward starts, recorded and checked against the rule and the page | test_docs_endpoint_security, test_macos_processes |
| The agent harness (AGENTS.md, .agents, .claude) | test_harness |
| The test suite itself: made-up home folders for every child, no `claude` on PATH (a run with one on PATH leaves its folder out), no temp folder in a repository, a `.claude` folder or a folder that holds one | test_suite_isolation |
| The judge of the real Claude Code check (scripts/sandbox-check: per platform and mode, the facts, the token redaction) | test_sandbox_check_judge |
| Fixes from the first CI runs on GitHub (bubblewrap mounts, two launches at once, deep scratch folders) | test_v2_github_ci |
| Sockets of the hidden list where the bubblewrap cannot hide one: in every list unless `[shell] old_bubblewrap` (an HPC node with the KCM socket) | test_v2_old_bwrap_sockets |
| The sockets stay in every list (no `bwrap --version`); the probe on its own socket; install's machine check; `[shell] old_bubblewrap` and `group_writable_ok`; setup's group-write screen and its old_bubblewrap offers; the session note's settings-only line | test_v2_remove_old_bwrap |
