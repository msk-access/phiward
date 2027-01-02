# Configuration reference

This page lists every config key, file place and environment variable. For a first setup, use
`phiward setup` ([setup.md](setup.md)); it writes the keys that matter most.

## Where the files are

phiward reads two files and combines them.

| File | Place | Who writes it | Commit it? |
|---|---|---|---|
| User config | `$PHIWARD_CONFIG`, else `$XDG_CONFIG_HOME/phiward/config.toml`, else `~/.config/phiward/config.toml` | the operator (`phiward setup`, or by hand) | no |
| Repo config | `.phiward.toml`, the first one found from the working folder upward | the repository's maintainers (the agent can edit it too) | yes |

With no config and no protected paths, the guards do nothing. If `$PHIWARD_CONFIG` names a
file that does not exist, the config is bad (see [Fail closed](#fail-closed)).

phiward also uses these places. You do not configure them in a file.

| Place | What it is | The agent may |
|---|---|---|
| `~/.cache/phiward` (or `$XDG_CACHE_HOME/phiward`) | the gateway's scratch folders, while commands run: one folder per running broker (`b-<host>-<random>`), removed when it stops. `doctor` counts the folders that no running broker of this host owns (an older phiward's `run-*` and `pull-*`, another host's) and says how to remove them; `doctor --show-paths` names them | not read or write it |
| `~/.phiward-spool` (or `$PHIWARD_SPOOL`) | requests from clients to the broker | write requests (it must) |
| `~/.phiward/status/` | the brokers' status files, one per spool and host: each broker's phiward version, and the config, cache folder, roots and patterns it uses. (`~/.phiward/broker.json` is an older broker's, read only while it runs) | not write it |
| `~/.phiward/profiles` | macOS: the gateway's kernel profile for each request, one file (mode 0600) that `sandbox-exec -f` reads, removed when the request ends; files left for over a day are removed when the broker starts. The folder is made 0700; a request is refused when `~/.phiward` is a link, another account's, or writable by other accounts | not read or write it |
| `~/.phiward/names` | what a prompt and a session's output are checked for (the names, MRNs and birth dates of `names_from`, and the names of the entries under the roots), as salted digests, never as text: one file for each set of roots and lists, made anew when a session starts | not write it |
| `~/.phiward/bin/mask-output` | the file Claude Code starts each shell command through, so that [what it prints is masked](#what-shell-commands-print) | not write it |
| `~/.claude/skills/phiward-errors` | the small Claude Code plugin that [masks the errors of MCP servers](#what-shell-commands-print); one beside each settings file that `install` writes | not write it without your yes |
| `~/.phiward/held` | for each session, whether its prompts are held for an [instruction file](daily-use.md#an-instruction-file-that-holds-an-identifier); the file's path, the line and the kind, never the value. Under `phiward launch` it is in the session's own folder instead, and goes with it | not write it; under `launch` it can write the record of its own session |
| `~/.phiward/backups/keys` | the keys of `phiward pseudonymize` (ID, a tab, the code), mode 0700; made on first use inside `~/.phiward/backups`, which install makes | not read or write it |

## Who may set what

The agent can edit a repo config, and it chooses the folder that a gateway request comes from.
So a repo config may only **add protection**. Everything that **widens or changes** what a
gateway command can do comes from the user config only.

This table lists every key. The user config may set each one; the column "Repo config" says
what a repo config may do with it. Each key links to its section below.

| Key | Type | Default | Repo config | What it does |
|---|---|---|---|---|
| [`[protected_paths] roots`](#protected_paths) | list of folders | none | adds (the gateway cannot write a repo-only root) | Folders the agent must never read. |
| [`[protected_paths] patterns`](#protected_paths) | list of globs | none | adds | Protected places that are spread out. Prefer roots. |
| [`[protected_paths] unresolved`](#protected_paths) | one of `"allow"`, `"ask"`, `"deny"` | `"deny"` | only stricter | What the hook's text check does with a variable it cannot see. |
| [`[protected_paths] snapshot_names`](#protected_paths) | list of folder names | none (the usual names are always found) | adds | More names of snapshot folders, which are protected too. |
| [`[sanitize] packs`](#sanitize) | list | `["genomics"]` | adds built-in names to the user's list or to the default, never replacing it; pack files are ignored | The pattern packs that mask output, beside the `clinical` pack, which is always on. |
| [`[sanitize] names_from`](#sanitize) | list of files | none | ignored | Your own table of patients, lists of names or IDs, or index files with paths: what they hold is masked, also with no label near it, and a prompt with it is not sent. Keep them inside a protected root. |
| [`[sanitize] patterns`](#sanitize) | list | none | ignored | Extra rules, each `REGEX => <PLACEHOLDER>`. |
| [`[sanitize] subjects`](#sanitize) | text: only `"none"` | not set | ignored | Your record that the data holds no subject or sample IDs beyond the names under the roots. |
| [`[sanitize] pictures`](#pictures) | text: `"ask"`, `"warn"` or `"block"` | `"ask"` | ignored | What to do with a picture or a PDF, which no rule can check. |
| [`[sanitize] inventory_limit`](#sanitize) | whole number | 200000 | only lower | The most entries under the roots. With more, the sanitizer stops (fails closed). |
| [`[sanitize] table`](#sanitize) | true or false | false | ignored | Whether `phiward run --table` may be used (it lets numbers through). |
| [`[sanitize] id_columns`](#sanitize) | list | none | ignored | More column headers whose cells `phiward run --table` masks whole. |
| [`[sanitize] examples`](#sanitize) | list | none | ignored | Made-up values in the form of your own rules, for the masking check. Never a real value. |
| [`[sanitize] scan_allow`](#sanitize) | list of absolute paths | none | ignored | Files and folders the project scan and the check before Read and Edit skip. Only for made-up data. |
| [`[sanitize] mrn_digits`](#sanitize) | whole number, 5 to 12 | none | ignored | How many digits your site's MRNs have: a prompt with such a number alone on a line or in a table cell is not sent. |
| [`[copy] remotes`](#copy) | list of `host:/absolute/prefix` | none | ignored | Places on other machines that `phiward copy` may use. |
| [`[copy] ssh_config`](#copy) | text: a file | none | ignored | The ssh config that every HPC request uses. |
| [`[copy] push_limit_gib`](#copy) | whole number | 5 | ignored | A larger push is refused. |
| [`[remote] hosts`](#remote) | list | none | ignored | The hosts `phiward run --remote` may name. |
| [`[remote] commands`](#remote) | list | none: every remote run is refused | ignored | The programs a remote run may run there. |
| [`[remote] roots`](#remote) | list of `/absolute/path` or `HOST:/absolute/path` | none: every push and every remote run is refused | ignored | Protected paths there: masked, and a push goes only under one for that host. |
| [`[remote] use_shared_connection`](#remote) | true or false | true | ignored | Join your shared SSH connection, so no request reads a key or ticket. |
| [`[launch] pass_env`](#launch) | list | none | ignored | More environment variables for `phiward launch` (the agent can read them). |
| [`[launch] private_networks`](#launch) | list | none | ignored | Private ranges that `phiward launch`'s network proxy may reach. |
| [`[launch] keep_transcripts`](#launch) | true or false | true | ignored | Keep this project's Claude Code transcripts between `launch` sessions, for `--resume` and `-c`. |
| [`[launch] write_to`](#launch) | list of folders | none | ignored | More folders a `phiward launch` session may write besides the project (not `[broker] write_to`). |
| [`[broker] write_to`](#broker) | list of folders | none | ignored | The folders where gateway commands may write. |
| [`[broker] net`](#broker) | true or false | false | ignored | Whether `phiward run --net` gets the network. |
| [`[broker] commands`](#broker) | list | not set: any program may run | narrows: a program must be in every list that is set | The programs gateway commands may run. **Set it for real patient data.** |
| [`[broker] max_output_lines`](#broker) | whole number | 2000 | only lower | The most lines of a gateway command's output that the agent sees. |
| [`[network] limit`](#network) | true or false | false | ignored | Shell commands in Claude Code sessions (Mode A), and `phiward launch` sessions (Mode B), reach only the listed hosts. |
| [`[network] allowed_domains`](#network) | list | none | ignored | The hosts they may reach. Each one is a way out. |
| [`[git] protected_branches`](#git) | list | none | adds | Branches that the pre-push hook keeps from a push. |
| [`[shell] best_effort`](#shell) | true or false | false | ignored | The hook's text check, in place of a refusal, for a shell that no kernel confines. |
| [`[shell] old_bubblewrap`](#shell) | true or false | false | ignored | The last resort for a bubblewrap that cannot hide a socket: the Docker and Kerberos sockets leave Claude Code's sandbox lists (Linux x86_64 and aarch64). |
| [`[shell] group_writable_ok`](#shell) | list of `"group:folder"` | none | ignored | Folders of your own bubblewrap that a group may write, each with that group: a warning, not a refusal. |
| [`[shell] strict`](#shell) | true or false | not set | loads, does nothing | Removed before release. Remove it. |
| [`[shell] commands`](#shell) | list | not set | ignored; does nothing | Removed before release. Remove it. |
| [`[no_phi] folders`](#no_phi) | list of absolute folders | none | ignored | Exact folders you are sure hold no PHI: there a shell that only a sandbox opener leaves unconfined gets the text check, not the refusal (Mode A). |

A repo config that sets an ignored key is not an error. `phiward doctor` lists the ignored
keys. A key that is not in this table is a bad config ([Fail closed](#fail-closed)).

## Every key

A short user config for real patient data, with the safe choices. The sections below say
what each key does.

```toml
[protected_paths]
roots = ["~/data/patients", "~/data/study-a"]

[sanitize]
packs = ["genomics"]
names_from = ["~/data/patients/.names.txt"]   # keep it inside a protected root

[broker]
commands = ["@genomics", "~/pipelines/bin/"]  # set it for real patient data
net = false                                   # leave write_to empty unless you need it

[network]
limit = true
allowed_domains = []   # each host you add is a way out
```

### `[protected_paths]`

- **`roots`** (list of folders). Each is absolute, or starts with `~/` or `$HOME`, and should
  exist. No `..`, no `$` variable other than `$HOME` (or `${HOME}`), no wildcard (`*`, `?`,
  `[`). Claude Code's sandbox (as `install` writes it) denies the
  agent's shell every read and write of each root, and the hook refuses the file tools. The
  gateway can read every root. It writes only in `[broker] write_to` folders, which may sit
  inside a root.
- **`patterns`** (list of globs). Like roots, for places that are spread out. Each is absolute,
  or starts with `~/` or `$HOME`. `*` matches any run
  of characters in one path part, names that start with a dot included; it is the only wildcard.
  `?`, `[...]` and any character outside printable ASCII are refused (the config is then bad, and
  the message suggests a rewrite): give such names as roots. On macOS, letter case does not matter.
  Every part of phiward (hook, the gateway and `launch` profiles, sanitizer, settings check)
  uses this one meaning. On Linux, Claude Code's sandbox cannot hold patterns, so with patterns
  the hook refuses shell commands other than gateway calls; the gateway and `launch` cover the
  folders that match when they start. A match reached through a link
  is neither hidden on that path nor a gateway write place.
- **`snapshot_names`** (list of folder names). Snapshot folders next to a root or above it
  hold old copies of protected files. `.snapshot`, `.snapshots`, `.zfs` and `~snapshot` are found
  without this key; add your site's name here if it differs. Each one found becomes a protected
  folder. A repo config may add names too (it only adds protection). On Linux, other mounts of
  the same file system that show a root (bind mounts, a second mount of one share) are protected
  the same way.
- **`unresolved`** (`"allow"`, `"ask"` or `"deny"`; default `"deny"`). Where the shell is not
  kernel-confined, the hook checks command text only. This is what it does with a `$VARIABLE` or
  text it cannot parse. When the tool cannot ask (Claude Code in a bypass or "don't ask" mode),
  `"ask"` becomes a deny.

### `[sanitize]`

The sanitizer filters everything a gateway command prints, the output of
`phiward sanitize`, and what the git hooks check. It always masks protected paths
(`<PROTECTED>`). For `run` and `copy` it also masks the name of every entry under the roots
(`<ENTRY>`); `sanitize` and the git hooks do not list the roots, so they do not. These keys add
to that.

In text mode (without `--table`) the `genomics` pack masks positions and long numbers
(`<LOCUS>`, `<NUM>`, for example any run of 5 or more digits, also next to a comma). A run
joined to other digits by a dot keeps its digits, as in a decimal (`12345.678`, but also
`1234567.7654321`). A number grouped by commas is masked from a million up (`12,345,678`),
unless a comma touches either end (`1,234,567,`). A smaller one keeps its digits (`123,456`). So
does a number grouped by a dot, a space, an apostrophe or an underscore (`1.234.567`, `1 234 567`,
`1'234'567`, `1_234_567`). Eight digits in the groups an MRN is written in are masked
(`12.345.678`, `9990 0012`, `999-00012`), and so is `99900012.0`. If your data writes numbers in
other groups, add a `[sanitize] patterns` rule for them. `phiward run --table` reads
CSV or TSV output by column instead, one table per output. The header is the first non-empty
line, when it has 2 or more fields split by tabs (else by commas), each with a letter or `_`
first (after an optional `#`), no quote, no run of 3
digits and nothing a rule masks, and when at least one of its columns is an identifier column
(the built-in list or `id_columns`, below). Otherwise the whole output is text, so a table
without an identifier column keeps no numbers under `--table`, and neither does output whose
first line is a warning or prose (`Results, see below`). Ordinary data can still pass these
tests: a first line that holds an identifier word (a row of data printed without its header, as
by `tail -n +2 x.tsv`, or prose such as `sample, mrn`) is read as a header, and the numbers in
its other columns are kept. Under the header, each row
is first masked on the whole line as in table mode (protected paths, entry names, identifier
rules, names). Then a cell under an identifier header (the built-in list or `id_columns`, below)
shows `<IDCOL>`, whatever its shape. A cell of another column keeps a plain number (`7654321`,
`12.5`, `1e-05`, `1,234,567`); any other text in it gets the position rules (`chr1:1234567` is
`<LOCUS>`). Then names and rule matches in other spellings are masked inside each cell on
its own. Other spellings are another dash, other digits or other separators. This pass skips
ID cells and never crosses a delimiter. The first line that is not such a row ends column
mode: it and every later line are
masked as text. Such a line is an empty line, a row with another field count, a quote, a
backslash or a `%XX` escape, a row with no plain-number cell (another header, as from `cat
a.csv b.csv`, or a row of words such as `TP53,BRCA1`), and a line too long to read. A row
that fails the second pass only because of the masks in other spellings is withheld; column
mode goes on. Output
without a header line, or with a line before it (a warning on stderr too), is all text.
When no header was found, the output ends with a note that says so. Rules that span cells in
text mode do not match cell by cell: under `chrom` and `pos`, `chr1` and `1234567` are both
shown. So a record number in a column whose header is not on the list would pass: `--table` is
off unless you turn it on with `table = true` (user config only). Turn it on only when
identifiers in your data are caught by a pack, a pattern or a column header, not by the number
rule. `phiward sanitize --table` and the git hooks read no columns: they mask each line as in
table mode (identifiers only; numbers and positions are kept).

An entry name shorter than 4 characters (6 when it is only digits), as written and without its
invisible marks, is not masked, and neither is
one that is a common word of the built-in stop list (for example `patient`, `normal`, `tumour`,
`bam`, `runs`, `test`). Lines and names are compared with invisible marks removed (zero-width
spaces, direction marks, variation selectors, Hangul fillers), so a `patterns` rule never sees
one, and with every dash read as `-` and every decimal digit as ASCII. A name of 5 or more letters and digits, with a letter, is also masked
with its separators (`-`, `_`, `.`, a space; not a tab) changed or left out: `FAKE-PT-0001`
masks `FAKE_PT_0001`, `FAKE PT 0001` and `FAKEPT0001`. Shorter and digits-only names, and
names with a separator at either end, are masked only as written. A name with a control
character (a line break, a tab, a carriage return) is also masked piece by piece, as tools print
it split or with `?`. What is not matched is
listed in the
[threat model](threat-model.md#known-sanitizer-short-names).

<a id="short-ids"></a>**A short ID (`PT7`, `AB12`, `HN_07`, `1234`) needs a rule of its own.** The gateway masks such an entry name
from the lengths above on. The output of a session's own shell, what its tools give back and your prompts show it, also when a
`names_from` list has it: there a name or an ID counts from 8 characters, or 6 with three digits, as shorter ones are often
ordinary words (`TP53`, `run1`). `phiward doctor` warns when the protected paths or a list hold short IDs; it gives how many,
not which. Run it in your own terminal: a session cannot read those folders. To mask them everywhere, write their form in your user config:

```toml
[sanitize]
patterns = ['\bPT[0-9]{1,3}\b => <SUBJECTID>']
```

- **`packs`** (list). Built-in packs are `clinical` (always on, also when this list does not
  name it), `genomics` (the default), `dates` and `msk` (one institution's identifiers; an
  example, not a default). No pack masks a folder layout: list your clinical
  folders in `[protected_paths]`, or add a `[sanitize] patterns` rule for a custom path shape.
  A name with `/` is the path of a pack file of your own (user config only). A pack file has the lists `paths`, `identifiers`,
  `positions` and `keep_files`; the format is at the top of
  `phiward/packs/genomics.toml` in the installed package. A pack file must be a regular
  file, not a link. A built-in pack may also list `detail`: placeholders of its own `paths` and
  `identifiers` rules that are details, not identifiers (`genomics`: `<BAMFILE>` and `<READ>`).
  The prompt scan leaves them out; output masking does not. In a pack file of your own the key
  is checked and has no effect: every rule of your pack files counts as an identifier. A rule
  with a group named `masked_part` replaces only that group:
  `MRN: (?P<masked_part>\d+) => <MRNID>` shows `MRN: <MRNID>`.
- **`mrn_digits`** (whole number, 5 to 12; user config only). How many digits your site's MRNs
  have. A prompt with a number of that length alone on a line or in a cell of a table (cells
  split by tabs), also between quotes or with `.0` behind it, is then not sent. A position in a
  VCF, BED or MAF row (`chr7`, a tab, `55249071`) is no reason to stop. A bare number inside a
  sentence, a log line or a traceback is still sent: put `MRN` before it and it is stopped. In
  the gateway's output every number of five or more digits is masked with or without this key.
- **`names_from`** (list of files). Two kinds of line, and one file may hold both:
  - **A plain list:** a person or an ID on each line, or in the cells of a tab-separated or CSV
    file, with no path on the line (`99900012`, a tab, `Jane Q. Example`). A person's name is masked as `<NAME>` in any letter
    case, in both orders and with other separators or none: `Example, Jane`, `EXAMPLE^JANE`,
    `jane_example`; as one word of fewer than 7 letters only in mixed case (`MaLe`, not `male`).
    First, middle and last name may each have a cell (`first_name`, `firstname`, `fname`). A
    single name of 4 or more letters alone on a line is masked in output, but does not stop a
    prompt. An ID counts when it has a
    letter and 8 characters, or 6 with three digits. When the first line is a header (`mrn`,
    `patient_name`) with a column for people's names, only such columns and those of IDs are read.
    Without a header every cell counts: the words of another column (`Kappa Clinic`) are masked too,
    so keep the header.
  - **An index file's line:** in each tab-separated field that holds a `/`, every path part of 4
    or more characters, the part before its first dot, and its `-`/`_`/`.` pieces are masked as
    `<NAME>` (never a stop word or a bare number).

  <a id="own-table"></a>**The values of your own table are masked with no label near them**
  (`df["mrn"].tolist()`, an R vector, the names that `table()` counts), in output, in what the tools
  give back and in a file that Read opens; a prompt with one is not sent. The best list is the table itself, with
  its header (`mrn,first_name,last_name,dob`), its columns split by tabs, commas, `|` or `;`, as Excel, R, pandas and
  psql write them. `doctor` warns when it can read no value of an MRN or birth date column. Of it count:
  - a number of 6 to 12 digits below a header such as `mrn` or `patient_id` (without a header, in any
    column), as `<MRNID>`; not a genome position (`chr7:99900012`) or a part of a decimal number;
  - a full birth date, below a header such as `dob` or without one, as `<DATE>`, also in another
    form (`01/02/1950`, `2 Jan 1950`, `02-JAN-50`), and with a midnight after it; not the time of a log line;
  - a first or a last name with a capital letter, beside another one (only marks, digits or a middle
    initial between them), or at the same place on three lines in a row. A line with such a name
    waits for the two lines after it, at most one second;
  - the first and the last name of one person, on two lines in a row or with a key between them
    (`first='Jane', last='Example'`).

  One first or last name alone stays, as many are ordinary words (`Grace period`): so do two lines
  of last names of two people, and a name alone in small letters.

  A file must be a regular file, not a link. Keep these files inside a protected root: elsewhere the
  agent can read the list. `--names-from FILE` on `run` follows the same rules, and its file
  must be inside a protected path of the user config: the broker reads it outside the sandbox,
  and a file elsewhere would let the agent test what it holds.
- **`table`** (true or false, default false; user config only). Whether `--table` may be used.
- **`id_columns`** (list; user config only). Column headers whose cells `phiward run --table`
  masks whole, added to the built-in list (which cannot be shortened). Each entry is a header or
  a glob (`*`, `?`, `[...]`) of at most 64 letters, digits, spaces and `_ - . # * ? [ ] !`.
  Headers and entries are compared in one form: spaces around them and one leading `#` removed,
  letter case ignored, and each run of spaces, `-` and `.` read as `_`. So `"Patient ID"`
  matches the headers `Patient ID`, `patient-id` and `#PATIENT.ID`. The built-in list:
  `id`, `id*`, `*id`, `*_ids`, `*_id_*`, `pt`, `pt_*`, `*_pt`, `subj*`, `*sample*`,
  `*patient*`, `*subject*`, `*donor*`, `*mrn*`, `*barcode*`, `*accession*`, `*specimen*`,
  `*record*`, `*chart*`, `*encounter*`, `*visit*`, `*ssn*`, `*phone*`, `*zip*`, `*_no`,
  `*number*`, `case`, `case_*`, `*_case`, `*birth*`, `*dob*`, `*num`, `*nbr`, `*rec*`, `acc*`,
  `caseno`, `ptno`, `patno`, `labno`, `empi`, `fin`, `csn`, `participant*`, `individual*`,
  `proband*`, `person*`, `*date*` (dates are identifiers too). It is broad on purpose: some
  numeric columns (`n_samples`, `valid`, `records`, `read_number`, `accuracy`, `precision`,
  `direction`, `recall`, `update_date`) show `<IDCOL>` too. Names it does not catch (`HospNo`,
  `hn`, `kit`, `tube`, a lab's own codes) belong in `id_columns`.
- **`patterns`** (list). Each entry is `REGEX => <PLACEHOLDER>`. Like every identifier rule of a
  pack, it matches in any letter case; write `(?-i:...)` around a part that must keep its case.
  Your patterns are also tried with each `_` read as `-`, so a rule for `FAKE-PT-0001` masks
  `FAKE_PT_0001` too, also with `_` on either side of it. An ID joined to a letter
  (`xFAKE-PT-0001`) is masked only when your rule has no `\b` at that end.
  A word in an ID's shape is masked too (with the `msk` pack, `C-STRING` or `donor_v2`), the
  git hook refuses a commit that holds it as it would an identifier, and `phiward sanitize
  --check` counts it. To check that your rules match your data, run a command over it: the
  note at the end of `phiward run` counts the placeholders shown and says when no identifier
  placeholder was shown. A new rule (or name) can also mask codes that a `phiward pseudonymize`
  key gave before: the agent then sees them masked. Old codes are kept, and a run that reuses
  one prints a warning with the lines of the key that hold them (never the codes, which the
  rule now protects); change the rule, or start a new key. The warning checks each code alone,
  so a rule that matches a code only beside other text gives none.
- **`examples`** (list; user config only). Made-up values in the same form as the IDs your
  own rules mask (`[sanitize] patterns` and the `paths` and `identifiers` rules of your pack
  files). Never a real ID: the agent can read the config. For example, with the pattern
  `FAKE-PT-\d{4} => <SUBJECT>`, write `examples = ["FAKE-PT-0001"]`. The masking check (run
  by `phiward doctor`, `phiward launch` and the broker at its start) puts each value in a line
  and cleans it as the gateway does, in text mode and in table mode. A value passes only when
  nothing but placeholders is left of it (`P-<NUM>-T01-IM6` fails), and when the prompt scan
  blocks it. A rule that matches no example is not tested: doctor says so in a NOTE. The check
  also cleans a made-up path below each protected root, each protected pattern and each
  `[remote] roots` entry, and asks the hooks about it: a Read of the made-up path below each
  protected root and pattern must be refused by the hook of a Claude Code session, and the one
  below each root by the fast hook of `phiward launch`. A hook that allows it (or asks) fails
  the check. With `[network] limit`, it also decides a made-up host of each `allowed_domains`
  entry (allowed) and a made-up unlisted host (refused), as Mode A decides, over the list
  phiward writes into Claude Code's user settings and the one launch's proxy gets
  ([`[network]`](#network)). No connection is made. What it says names only index numbers ("examples entry 2", "pack
  file 1, rule 3", "remote root 1"), never a value, a rule, a pack path or a root. On a
  failure, doctor warns, launch refuses to start, and the broker refuses every request until
  the config is fixed and the broker restarted. phiward never makes examples from a regex:
  such a value only proves that the regex matches itself.
- **`scan_allow`** (list of absolute paths, or starting with `~/`; user config only). Files and
  folders the project scan does not read, name or content ([launch.md](launch.md#the-project-scan)),
  nor the [check of instruction files](daily-use.md#an-instruction-file-that-holds-an-identifier),
  nor the check before Read and Edit ([below](#what-shell-commands-print)).
  A path is allowed when it, as resolved, is an entry or lies below one. No globs. An instruction
  file in a protected folder must be listed itself or by its folder. Allow only
  files of made-up IDs, such as a `tests/` or `fixtures/` folder: an allowed file that later
  gets a real ID is not seen. A relative entry is a bad config; a repo config's value is
  ignored. `phiward doctor` counts the allowed entries.
- <a id="pictures"></a>**`pictures`** (user config only). phiward cannot look inside a picture or a PDF, so no rule finds a name in
  a scanned report or a screenshot. Set it with `phiward setup --pictures VALUE` in your own terminal:

  | Value | Claude opens a PNG, JPEG, GIF, WebP or PDF file | You paste one into a prompt (Claude Code 2.1.348 or newer) |
  |---|---|---|
  | `"ask"` (the default) | Claude Code asks you first, in every permission mode; where nobody can answer (`claude -p`), it is not opened | it is sent, with a warning: a prompt hook cannot ask |
  | `"warn"` | it is opened, with a warning | it is sent, with a warning |
  | `"block"` | it is not opened | the prompt is not sent |

  A file or folder in `scan_allow` opens with no question. That turns off the identifier check of every file there too, so list
  only a folder with nothing but such pictures (your figures, papers, manuals). The text of a PDF can be read in the shell, where it
  is masked: `pdftotext report.pdf -` (a scan has no text). **Not covered:** a picture inside a notebook or in the answer of an MCP
  tool (a browser's screenshot), one pasted with an older Claude Code, and one that you name with `@` where mentions are on
  (`phiward launch` on macOS and on Linux 7.1 or newer, [why](threat-model.md#known-file-mentions)).
- **`subjects`** (user config only). Only `"none"`: your record that the protected data holds no
  subject or sample identifiers beyond the names under the roots. Without it, and without a
  rule that masks them (the `msk` pack, a pack file of your own with an identifier rule whose
  placeholder is not `<BAMFILE>`, `<READ>` or `<DATE>`, `patterns` or `names_from`), `phiward doctor` warns. `phiward setup` asks; `"none"` is never
  its default (Enter there leaves the key unset). A repo config or a team template cannot set it.
- **`inventory_limit`** (whole number, default 200000). The sanitizer lists every entry under the
  roots each time a gateway command starts. With more entries than this, it stops (fails
  closed). Raise it for a very large root, or narrow the root. For the names under `[remote] roots`
  it is where the listing stops; the run goes on and says so ([hpc.md](hpc.md#remote-names)).

Built-in packs: `genomics` (the default), `msk`, and `dates` (v0.2, off by default: dates and
times become `<DATE>`, for example the dates `ls -l` prints).

**The `clinical` pack is always on.** No key turns it off. It masks what a label or the form
itself gives away, in the gateway's output and in the prompt check:

| It masks | Examples (made up) | Shown as |
|---|---|---|
| an MRN (5 to 12 digits; 7 or more after `MR#`) after its label | `MRN: 99900012`, `df["mrn"] == "99900012"`, `MR# 99900012` | `MRN: <MRNID>` |
| a name in a name field, in any alphabet | `Patient: Jane Example`, `last_name=Łukasz`, `last_name=EXAMPLE`, `full_name: Jane Example`, `{"first": "Jane", "last": "Example"}`, `EXAMPLE^JANE` | `Patient: <NAME>` |
| a date after what it is the date of (birth, death, visit, admission, discharge) | `DOB: 1950-01-02`, `admitted on 2 Jan 1950`, `'dob': datetime.date(1950, 1, 2)` | `DOB: <DATE>` |
| a phone number | `(212) 555-0143`, `+1 212 555 0143`, `phone: 2125550143` | `<PHONENO>` |
| an e-mail address | `jane@example.org` | `<EMAILADDR>` |
| a pathology accession number | `S99-00012`, `SP-99-00012`, `acc# s99-12` | `<ACCESSIONID>` |
| an SSN | `123-45-6789`, `SSN: 123 45 6789` | `<SSNID>` |

A column header counts as the label of the cells below it: `1950-01-02` under `dob` is masked as
`dob: 1950-01-02` is. It also holds without `--table`. It covers:
- tables split by tabs, commas, `|` or runs of spaces, and those that pandas, polars, R, psql,
  sqlite3 and `column -t` print, also with what `grep -n`, `cat -n`, a diff or a notebook file puts
  before each line, or with other text before the header (`print("df:", df)`, `logging.info(df)`);
- the other forms of a table in a notebook file: HTML, and for R also LaTeX and Markdown;
- several columns below one header (`df.groupby("sex").agg({"dob": ["min", "max"]})`, `df.pivot()`);
- a label and its values side by side: `df.iloc[0]`, `df.T`, `df.to_dict("list")`, JSON by column,
  and in R `t()`, `str()`, `glimpse()`, `summary()` and `dput()`;
- a table written as lists, one for the column names and one for each row, as database servers, `df.to_json(orient="split")`
  and `csv.reader` give it: `{"columns": ["mrn", "dob"], "rows": [[99900012, "1950-01-02"]]}`. It may be on one line, or go
  on over many lines with the column names first. numpy's form counts too (`print(df.columns.values); print(df.values)`).
  In a call, or after ` = ` in a script, such lists count as rows once one of them holds an MRN, a date or a phone number
  in its column: most lists there are not patients. In a JSON file, `"comparisons": [["Primary", "Metastasis"]]` next to
  the names of as many columns looks like a table, and `Primary` under `patient_name` is masked;
- a column's name at the start of a line with a list of its values, as `for c in df: print(c, df[c].unique())` prints it, and
  the types of numpy and of databases beside a label (`'mrn': np.int64(99900012)`, `Decimal('99900012')`);
- one pandas column (`print(df["dob"])`). Its name comes last, so lines that may be its values wait
  for the line after them, at most one second (in `phiward sanitize`, for the next line);
- the names that a merge, a repeated column and R's `read.csv()` give (`dob_x`, `dob.1`, `Date.of.Birth`);
- the short headers `fname`, and `first` and `last` when a table has both.

The same value again in the row, in a file name, is masked with it. A count such as `41` under
`n_patients` stays. An empty line ends a table.

<a id="rows-without-header"></a>**A row that a command prints without the header line** (`tail cohort.csv`,
`grep TP53 cohort.csv`, `sed -n '81,160p' cohort.csv`) is masked too. phiward reads the first lines of each
file that the command names (also one that the command itself makes), and of each file whose name stands before a
line (`grep -rn`), and takes the header from there: one of the first ten lines. The tools of an MCP server are covered
when the call names the file. A line of the same command with as many cells is read under that header too, so a word in
another line can show as `<NAME>`. Files on a cluster are covered as well ([hpc.md](hpc.md#remote-names)).

<a id="picked-columns"></a>**A command that picks columns or writes the row in another way** (`awk '{print $1, $4}'`, `cut`,
`tr , ';'`, `echo "row: $line"`) is covered in a session's shell and in `phiward run`. phiward reads the MRNs, names, birth
dates, phone numbers and SSNs in the columns of each table that the command names, and masks them wherever that command
prints them. They stay in memory, and only until the command ends. A first or last name is masked beside another one,
beside an MRN or a date of the table, on three lines in a row, and on a line that holds only words of the table. An
everyday word that is also a name in the table can show as `<NAME>` there (`White` as a race). A large table makes a
command that prints something up to two seconds slower.

Not covered:
- a file that a program opens without the command naming it, or that the command puts together (`{a,b}.csv`,
  `$(cat list.txt)`, `for n in a b; do tail $n.csv; done`);
- a table whose header line is not one of the first ten lines, a table split by `;`, and a file that is neither text nor
  gzip (Excel, SQLite, Parquet, `.zip`, `.bz2`);
- a first or last name alone in a sentence (`Miles has TP53`), or alone when it is also a value in another column of the
  table (`White` as a race);
- a number of fewer than five digits, and a value that the command changes (a part of it, a code made from it);
- a name of one character (`王`), and one in a script with vowel signs, such as Hindi or Thai;
- the picked columns of a table on a cluster, and in an answer of the Grep tool or of an MCP tool. The same goes for what
  comes after the first 16 MB of a table (less when the command names several large ones), or after two seconds of
  reading. Whole rows are masked there, single columns are not;
- the files that phiward did not get to, when a pattern names thousands: it looks for at most two seconds.

There, list the table in [`names_from`](#own-table), or print whole rows with the header line first:
`(head -1 FILE; tail -5 FILE) | cat`.

<a id="sample-names"></a>**A sample's name that stands only inside a VCF, BCF, SAM, BAM or CRAM file** is masked as
`<SAMPLEID>`. phiward reads the header of each such file that the command names, and masks its sample names where the
command prints them as a word: `samtools view -H`, `bcftools query -l`, the columns after `FORMAT`, the command lines that
tools record in a header, a file name, an error message. A header line is known by its form too, also as pandas prints it
or a notebook file keeps it. So a header line that you paste into a prompt stops the prompt, and Read and Edit do not open
a text file with one. That can be source code too: for a test file with made-up names, use [`scan_allow`](#sanitize).
- Shown: a role (`TUMOR`, `normal`, `sample_1`), and a name of one letter or of one or two digits. The names of public
  samples (`NA12878`) are masked.
- A number of three to five digits, and a name of the letters A, C, G, T and N alone (`AG`), could be a count or bases. They
  are masked in a header and at the start of a line, as a list of samples prints them, and not elsewhere.
- When a sample's name is an everyday word (`relapse`), that word is masked in all that such a command prints.
- On a cluster: header lines, with the names in them also in the lines below, `bcftools query -l` and `samtools samples`.
- **Not covered:** the file names inside an archive (`tar tf`, `unzip -l`), a file that the command does not name, and the
  files that phiward did not get to when a pattern names thousands: it looks for at most two seconds.

For those, write a rule for the form of your sample IDs in [`patterns`](#sanitize), or put the IDs in a
[`names_from`](#sanitize) list. A list does not find a [short ID](#short-ids) (`PT7`).

**A value with no label near it is masked only when it is in your own table, or in a table that the command
[names](#picked-columns):** `df["dob"].unique()`, `.tolist()`, `df.values`, an R vector, and names that are row names or
that `table()` counts. A script seldom names its table in the command, so name that table in
[`names_from`](#own-table). Without it, only the gateway masks some of these: a
number of five digits or more. A table split by `;` is not read.

It does not mask a name in free text, a name written in small letters or of one character (`J`, `王`), a date
with no such label (turn on `dates`), an accession number in small letters with no label, or, in a prompt, ten digits in a row or
with spaces only (`212 555 0143`) that have no label. Your own `patterns` and the other packs are
applied first, so what they mask shows their placeholder. It says nothing about your
site's subject or sample IDs, so `doctor` still asks for a rule for those. The project scan and
the pre-commit hook do not use it: source code is full of e-mail addresses and made-up rows.

**These keys also block prompts.** Before Claude Code sends a prompt, the prompt scan asks
whether it holds an identifier; if so, the prompt is not sent. Seven groups count:
- every rule of the `clinical` pack (above);
- a number of `mrn_digits` digits alone on a line or in a table cell, when that key is set;
- every rule of `[sanitize] patterns`, and every rule of a pack file named in `packs`;
- the rules of the built-in packs in the user config's `packs` (the default `genomics` when it
  names none), except those a pack lists as `detail`. So `msk` IDs block, and with the `dates`
  pack on, a date blocks too (`the 2026-11-22 release`). With `genomics` alone, file names,
  read names, positions and numbers do not block;
- in a path below a protected root, a pattern or a `[remote] roots` entry, a name with a digit or with two words that start with a
  capital letter (below). A path with everyday names is sent (`~/data/patients/cohort.maf`);
- `@` before a path below a protected root or pattern: Claude Code would send what the file holds;
- what a `names_from` list holds: a person's name, an ID with a digit, an MRN, a birth date;
- the name of a file or folder under a protected root, when no ordinary prompt would hold it: 8
  characters or more (6 with three digits) with a letter and a digit (`FAKE-PT-0001`,
  `visit3_kappa.csv`), or two or more capitalised words (`Example_Jane`). `README.md`,
  `raw_data`, `run2` and a name in small letters (`jane_example`) are sent. A digit of the file type
  (`counts.h5ad`) does not count.

The last two are looked up in a list made when the session starts, so a file that arrives later
is not in it. The start of the session says when not all names could be read: a root that is not
there or cannot be read, or folders that take more than 3 seconds to list.

**In a path**, phiward sees that a name belongs to a protected folder, so it does not need the list. A new file and one on
a cluster count too, and each digit counts: `PT7`, `sub-01`, `1950-01-02`, also `run2.tsv` and `slurm-12345678.out`. Only a year alone
(`2024`), the file type (`counts.h5ad`) and a line number (`cohort.maf:12`) do not count. A name of two words that start with a capital
letter counts as well (`EXAMPLE_JANE`, `Final_Report`). To send such a prompt, write `*` for the name, or name only the folder. One word (`Example`,
`ExampleJane`) and a name in small letters (`jane_example`) are sent. The names in the path of the root itself do not count.

What does not count: other names of files and folders under the roots, a repo config's packs (`patterns` and pack files are user config only anyway),
and the derived protected folders. Details and limits:
[threat-model.md](threat-model.md#known-prompt-scan).

### `[copy]`

- **`remotes`** (list of `host:/absolute/prefix`). `phiward copy` may use a place under one
  of these as a source or a destination; a push lands only under a `[remote] roots` folder too.
  `..` is refused. How pushes and pulls work:
  [hpc.md](hpc.md#phiward-copy).
- **`push_limit_gib`** (whole number, default 5; user config only). A push larger than this is
  refused: copy it yourself.
- **`ssh_config`** (a file; default none). The ssh config that every HPC request uses
  (`ssh -F FILE`, never `~/.ssh/config` unless you name it), with the system `ssh` from
  `/usr/bin`, `/bin`, `/usr/sbin` or `/sbin`, never from your `PATH`, and `ProxyCommand`,
  `ProxyJump` and `LocalCommand` off, `BatchMode=yes`. It must name the host's `ControlPath`
  (the shared connection, [hpc.md](hpc.md)). Keep it outside `~/.ssh`; it becomes a guard file
  (the agent may not write it). An `Include` in it would read files the agent may write. The
  value must be absolute (or start with `~/`).

### `[remote]`

For `phiward run --remote HOST -- CMD` ([hpc.md](hpc.md)). User config only.
- **`hosts`** (list): the hosts a remote run may name.
- **`commands`** (list): the programs it may run there, as bare names. The default is empty,
  which refuses every remote run. Nothing confines a command on the remote side: this list is
  what limits its effects.
- **`roots`** (list of absolute paths on the remote host, each as `/path` for every host or
  `HOST:/path` for that host only; a `~/` or relative entry, or one that names no folder such
  as `/`, is refused when the config loads): masked in the output as `<PROTECTED>`, every root
  on every host, and the names of the files and folders under it as `<ENTRY>`
  ([hpc.md](hpc.md#remote-names)). A push (`phiward copy` to a remote) goes only under a root for that host, and
  a remote run needs one for its host: with none, it is refused, as no remote path would be
  masked. `phiward setup` makes each new copy remote's folder one, as `HOST:/path`; add the
  other protected folders on the host yourself ([hpc.md](hpc.md#remote-roots-and-hosts)).
- **After an upgrade:** an older phiward accepted a `roots` entry that names no folder (such
  as `/`), which masks nothing. Now the whole config is refused, so every phiward command
  refuses, local ones too. `phiward doctor` names the entry by its number: remove it, or
  write a protected folder on the remote host in its place.
- **`use_shared_connection`** (`true` or `false`; default `true`). Every HPC request joins your
  shared SSH connection and reads no credential ([hpc.md](hpc.md)). `false`: ssh logs in itself,
  so requests can read your key or ticket and have the network.

### `[launch]`

- **`pass_env`** (list): environment variables passed to a launched tool besides the built-in
  allow-list. The agent can read whatever you pass. The proxy variables are always the session's
  own proxy ([launch.md](launch.md#the-network)).
- **`private_networks`** (list of networks or addresses; default none): private ranges the session's
  network proxy may reach, for example `["10.20.0.0/16"]` for an internal Git server or an HPC web
  service. Each entry must be a network (`10.20.0.0/16`) or one address (`10.20.0.5`), inside
  `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `100.64.0.0/10` or `fc00::/7`; anything else is a
  problem. This machine's own addresses, loopback and the local link stay refused. Every service in
  a listed range is reachable from the session.
- **`keep_transcripts`** (`true` or `false`; default `true`): keep this project's Claude Code
  transcripts between `launch --tool claude` sessions, so `--resume` and `-c` find earlier
  sessions. phiward never reads them. A resumed session reads what an earlier session wrote, as
  its history ([the limit](threat-model.md#open-transcripts)). With `false`, each session starts
  with no history, and a resume flag gets a NOTE. Where they are and how to delete them:
  [launch.md](launch.md#when-a-session-ends).
- **`write_to`** (list of folders; default none): folders a `phiward launch` session may write
  besides the project, for example a sibling repository or a shared output folder. Each entry
  is absolute (or starts with `~/`) and has no `..`; only the user config sets it. The hook does
  not check the entries: launch checks them when it starts, so a bad entry stops only launch.
  - An entry that does not exist is skipped, with a NOTE.
  - An entry inside the project is dropped (the project is written already).
  - launch refuses to start, naming the entry, for one that is a file or a link, has a link on
    its path, is inside or above a protected path, a derived folder or a pattern match, is `/`,
    the home folder or above it, a dot-folder of the home folder, in `~/Library`, is, holds or is
    inside a `PATH` folder (your home folder on `PATH` makes that every folder in it; an empty,
    relative or `..` `PATH` entry refuses every folder), holds a phiward file (the config, the
    spool), or overlaps a `[broker] write_to` folder or a credential. It also refuses one that
    holds or is inside a program the gateway runs for `[broker] commands`, a link on its way,
    or a folder of the broker's `PATH` or what a link there leads to ([refusals.md](refusals.md)). On Linux that refuses `/tmp`: it holds the default
    Kerberos ticket cache.
  - Not `[broker] write_to`: that one is the gateway's grant to write *inside* roots, hidden
    from a session; this one is what the session itself writes, and may never overlap a root or
    a `[broker] write_to` folder. What a session may do there: [launch.md](launch.md#more-folders-to-write).

### `[broker]`

The grants. Nothing asks the operator at run time: what is not written here is refused.

- **`write_to`** (list of folders; default none). With exactly one folder here, gateway commands
  may write in it without `--write-to` (the default results folder). `phiward run --write-to DIR` is allowed only
  when DIR resolves to one of these folders or a folder inside one. When the config loads, each
  entry is checked:
  - an entry that does not exist yet is skipped (`doctor` counts it);
  - an entry reached through a link is skipped (`doctor` counts it): whoever can change the link
    would choose the place. Name the real folder;
  - an entry that holds a `.claude` folder is skipped (`doctor` counts it); a `--write-to` to it
    is refused as a folder that is not granted;
  - an entry that is `/`, the home folder or above it, in a dot-folder of the home folder, in
    `~/Library` or a `PATH` folder, above a protected root, in a derived protected folder or a
    pattern match, that holds a names or pack file of the config, or that holds or is inside a
    phiward file or folder (the config, the code, the spool, the status file, the interpreter
    folder) is a problem: the config is bad. So is every entry while `PATH` holds an empty,
    relative or `..` entry; with your home folder on `PATH`, every entry in your home folder is
    inside a `PATH` folder. Each message says the step
    ([refusals.md](refusals.md#the-gateway-phiward-run-and-phiward-copy));
  - an entry **inside** a protected root is fine: gateway commands write only in `write_to`
    folders (protected roots are read only for them), and what they write there stays
    protected.
  - on Linux, a request whose write place is at or below a path the gateway hides (credentials,
    traces) stops before its command runs.
  - not the folders a `phiward launch` session writes: those are [`[launch] write_to`](#launch).
- **`net`** (`true` or `false`; default `false`). With `true`, `phiward run --net` gets the
  network. On macOS it may also look up DNS; local unix sockets stay blocked (an SSH agent's or
  a shared connection's socket would log in to HPC as you). On Linux it gets the host network
  (unix sockets stay blocked).
- **`commands`** (list; default: not set, so any program may run). The programs that
  `phiward run` may run on protected data. An entry is:
  - a bare name: a program found on the broker's `PATH` by that name, called by that name
    (`wc`, not `/usr/bin/wc`);
  - `@genomics` or `@counts`: a built-in list (`samtools`, `bedtools`, `tabix`, `bgzip`,
    `mosdepth`, `seqkit`, `wc`, `uniq`, `cut`, `du`, checksums, `ls`, `file`, `stat`, `head`,
    `tail`, `zcat`, `gzip`, `gunzip`; `@counts` is the counting part). None of them runs other
    code it is given, but some (`samtools`, `seqkit`) can count or select records by a value
    the agent gives (see the [threat model](threat-model.md)). `fastqc`, `multiqc`, `bcftools`
    and `sort` are left out on purpose: each can be told to start another program or load a
    library;
  - a path: one file, for example your own script, written as its real path: a path with a
    link on it lists nothing (`phiward pin` and `doctor` say so), because what is checked and
    what starts must be the same file. List a link by its name instead (a multi-call program
    such as busybox then acts as that name), or list its folder. A script's `#!` interpreter
    is not part of what you approve: point it at an interpreter the agent cannot change;
  - a folder (ending in `/`): every program in it, for example `~/pipelines/bin/`, called by
    its path or its name in that folder (a link in the folder runs as that link, as in
    Homebrew's `bin`).

  What runs is always the entry of your user config that lists it, never a link of the
  agent's: a repo config's list can only narrow yours.

  When it is set, any other program is refused. A listed program starts in a private folder, not
  in the agent's: give paths in full. You approve the listed programs as they are:
  `phiward setup` does it when it writes the config, and `phiward pin` does it again. The broker
  runs no listed program whose content differs from what you approved, and refuses requests
  when one changes while it runs. After you update a listed program, check it and run `phiward pin`, then
  restart the broker. Approval is per node, in the node's own pins file
  (`pinned/<node>.toml` next to the config): the node is named by its host name, or on macOS by
  the computer's local host name only (System Settings > General > Sharing > Local hostname),
  which does not change with Wi-Fi or a VPN. A node with no such name approves nothing, and
  `phiward pin` there says so. Nodes that share your home folder each write only their own
  file. Run `phiward pin` on each node that runs a broker.
  Approval covers every file of a listed folder and its subfolders, also those behind a link to
  a folder there, so keep a script's helpers there; a folder with more than 2000 files is never
  approved (the message names the folder or link where the count passed), nor is one with a
  subfolder you can enter but phiward cannot list (a subfolder you cannot enter is skipped: the
  broker finds nothing there). The broker finds the listed programs once, when it starts, on
  the PATH it has then, and gives every command that PATH: a program or folder added later
  runs only after `phiward pin` and a restart. Only this user config's list is approved; a
  project's `.phiward.toml` list only narrows what runs. Files and
  folders named by path, and listed programs you own, are protected from agent writes
  (`(cd ~ && phiward install claude --user --write)`; run it again after you change the list).
  `phiward launch` does not start when a place the session writes (the project, a `[launch]
  write_to` folder, the spool, phiward's tool folder, the macOS per-user temp folder) holds or
  is inside a file or folder named here, a program found in such a folder or by its name, a
  link on its path, or a folder of the broker's `PATH`: keep your scripts where no session
  writes. Launch, `pin` and `doctor` take the `PATH` of the broker that will answer: the one
  running here, else the one the login service records, else your shell's. A broker started
  later with another `PATH` is judged only by the approvals: it refuses every request when a
  listed program differs from them. A broker on another host (login nodes that share your
  home): launch cannot see its `PATH` and says so in a NOTE; run `phiward doctor` on that host.
  A listed name whose letters are stored in another Unicode form (macOS) is not found: it is
  "not installed", and the broker refuses it. `pin` and `doctor` name the programs that are
  new, changed or not installed. **Set it when you work with real patient data**: without it, code
  that the agent writes can run on protected data and print what it reads in a form masking
  does not catch (for example encoded). A program that runs other code it is given (an
  interpreter, a shell, `git`, `find`, `xargs`, `make`, `sort`, a workflow engine) undoes the
  list: list your own scripts, kept outside the projects the agent works in, instead.
  `phiward doctor` warns about such entries. A repo config may set its own list too; a program must then be in both.
  `run --remote` has its own list (`[remote] commands`).
- **`max_output_lines`** (whole number, default 2000). The most lines of a gateway command's
  output (`run`, `run --remote` and `copy`) that the agent sees. The lines after that are
  counted, not shown, and a last line says how many were withheld. A notice such as
  `[3 more identical line(s)]` counts as a line; the placeholder note after the output does
  not, and counts only the lines shown. A repo config may only lower this value. To
  see more, write the results to a file in a `write_to` folder inside a protected root, and
  print a summary.

A grant gives code that the agent chooses that capability. To keep the gateway as closed as
possible, leave `write_to` empty and `net` false (and `[copy] remotes` empty); this still is not
a defence against a hijacked agent. See [threat-model.md](threat-model.md).

### `[network]`

The network of the shell commands that an agent runs in a Claude Code session (Mode A). With
`limit = true`, `(cd ~ && phiward install claude --user --write)` writes Claude Code's own
`sandbox.network.strictAllowlist` and `allowedDomains` into your user settings: shell commands
then reach only the listed hosts, and are refused all others without a question. A repository's
settings cannot add hosts or proxy ports (Claude Code ignores them while the user settings set
`strictAllowlist`). They can still take a command out of the sandbox
(`sandbox.excludedCommands`), and an excluded command reaches any host: `phiward doctor` warns
then. Needs Claude Code 2.1.285 or newer.

**Each listed host is a way out.** Code the agent writes can send what it reads to any listed
host, for example in a gist, an issue or a push to `github.com`. Claude Code's proxy decides by
the host name the client gives, so a host behind a shared front (a CDN) can reach others behind
it. A shared host by its exact name (`raw.githubusercontent.com`, `s3.amazonaws.com`) serves
anyone's content, so it is a way out to every account behind it; phiward refuses only the
wildcard forms. List only the hosts you need, and as narrowly as you can.

- **`limit`** (true or false, default false). `setup` asks, and suggests yes for real data.
- **`allowed_domains`** (list): the hosts shell commands may reach, for example `github.com`,
  `*.pypi.org` (every subdomain) or `github.com:443` (one port). An IPv4 address is written
  as it is (`203.0.113.5`), an IPv6 address in brackets (`[2001:db8::1]`). Not a name that ends
  in a number (`*.4.4`), not an address in another spelling (`0x7f000001`), not `*`, not a URL, and not a
  wildcard over a top-level or two-part public suffix (`*.com`, `*.co.uk`) or over, or below, a
  common shared hosting name where anyone can have a site (`*.github.io`, `*.amazonaws.com`,
  `*.s3.amazonaws.com`, `*.vercel.app`, ...). This is a short list, not the whole public suffix list: check a
  wildcard yourself. Empty: no host at all (Claude Code 2.1.219 and newer read an empty
  `allowedDomains` under `strictAllowlist` as no host). Hosts of `WebFetch(domain:...)` allow
  rules count too, at every level (managed, user and project settings): `phiward doctor` warns
  for each level that has one.

What it does not limit in Mode A: Claude Code's own connection to the model provider, the
WebFetch and WebSearch tools, MCP servers and hooks.

In Mode B (`phiward launch`) the same two keys limit the session's proxy, and so everything the
session sends: the tool, its shell commands, MCP servers and hooks. The proxy reads each entry as
Mode A does and refuses every other host. It adds the model provider's host for Claude Code
(`ANTHROPIC_BASE_URL`'s host and port, else `api.anthropic.com:443`). An empty list then leaves
only that host. That host is still a way out: what the session sends the model, and the
WebSearch tool's queries, which the provider runs. `install` is not needed for this: `launch` reads the user config each time
([launch.md](launch.md#the-network)).

The masking check ([`[sanitize]`](#sanitize)) tests the limit without a connection: in the
list phiward writes into Claude Code's user settings and the one launch's proxy gets, a made-up
host of each entry must be allowed, and a made-up host of no entry refused, by phiward's own
reading of the entries (the one launch's proxy uses). It does not read the settings file
written earlier (`phiward doctor` checks that file), and it cannot test Claude Code's own matcher.

With `limit = true`,
`install` replaces `sandbox.network.allowedDomains` in your user settings with exactly
`allowed_domains`, and prints each host it removes. To open the network again, set
`limit = false` and edit `sandbox.network` in `~/.claude/settings.json` yourself. `phiward
doctor` shows how many hosts are open, and warns about hosts in the settings that the config
does not list.

### `[git]`

- **`protected_branches`** (list). The pre-push hook refuses a push that changes or deletes one.

### Keys that are gone

| Key | Gone since | What to do |
|---|---|---|
| `[broker] confirm` | 0.0.x | Remove it. Grants are `write_to` and `net`. |
| `[broker] prompt` | 0.0.x | Remove it. Nothing asks at run time. |

A file that still sets one is a bad config, with a message that says this. `phiward setup`
drops them.

### `[shell]`

```toml
[shell]
best_effort = true     # default false; user config only
old_bubblewrap = true  # default false; user config only; Linux x86_64 and aarch64
group_writable_ok = ["mylab:/home/me/claude-env"]  # default none; user config only
```

A shell is **confined** when the kernel decides what its commands can read: Claude Code's
sandbox, as `install claude --user --write` sets it. `phiward doctor` says whether it holds,
and why not.

By default, phiward's hook refuses every command of a shell that is not confined. Only a
phiward command written as the whole command runs there:

- the gateway: `phiward run -- CMD ...` and `phiward copy SRC... DST`;
- `phiward doctor` and `phiward check -- CMD` (`check` answers as if the command ran in the
  sandbox).

The refusal says how to fix it. This applies once protected paths are set; before the first
setup, only the hidden list is checked, by the text check (best effort).

One cause is handled apart: when the shell is not confined only because Claude Code's
`sandbox.excludedCommands` is not empty, every command gets the text check below, as with
`best_effort`, with no setting needed. Claude Code decides which calls run outside the sandbox;
phiward does not guess (threat model: `known-excluded-commands`).

**`best_effort = true`** keeps the old behaviour: a shell command that no kernel confines gets
the hook's text check instead of a refusal. That check cannot read shell text completely
([threat model](threat-model.md)), so use it only where Claude Code's sandbox cannot run
(GitHub Copilot, which runs phiward's hook without it; a Linux machine without a usable
bubblewrap). For real data there, prefer `phiward launch`. `doctor` warns while it is on. Only your user config can set it.

**`old_bubblewrap = true`** is the last resort for a bubblewrap that cannot hide a socket
(bubblewrap builds before 0.4.0-3.el8_10 on RHEL 8; RHEL 9.0-9.6's 0.4.1 is not measured,
and phiward checks the machine itself;
[hpc.md](hpc.md#claude-code-on-the-login-node)). The Docker and Kerberos KCM sockets then
leave the sandbox's lists and the permission rules that `install` writes, so Bash works there.
Only Claude Code's seccomp filter for new Unix sockets then keeps a shell command from them. The
key lives in your user config, so it holds on every Linux node of this home folder. It counts
only on Linux x86_64 and aarch64 (where that filter is); elsewhere doctor lists it as ignored.
Each session start and `phiward doctor` say while it is on. `phiward setup` offers it only
when `~/claude-env` was declined, could not be made or would not help (Claude Code 2.1.346 and
newer runs the system's bubblewrap when there is one), and offers to remove it on a node whose
bubblewrap hides a socket. It has no end date: the admins' `dnf update bubblewrap` ends the
need for it.

**`group_writable_ok`** lists folders of your own bubblewrap (the folder `chmod -R go-w` would
cover) that a group may write, each with that group, as `"GROUP:FOLDER"` (split at the first
`:`; the folder is compared by its real path). By default the hook refuses a bubblewrap whose
folder, `bin/`, `lib/`, a library in `lib/` or `lib64/` or file a group may write: a member of that group
could change the program that confines your shell. For a listed folder with the same group it
is a doctor warning instead. `phiward setup` writes the entry, with each group its check names,
when you choose to accept it. Only items you own can be accepted: a folder, `bin/`, `lib/`,
library or file that another account owns, root included, stays refused (its way is
`~/claude-env`). The example's entry covers what a group may write inside `~/claude-env`
(`sandbox-bin/`, `lib/`, the bwrap and its libraries) only while `~/claude-env` itself is not
group-writable: the hook judges that folder, and the way to it, with a stricter rule that
names no group and accepts none.

`[shell] strict` and `[shell] commands` (strict mode, removed before release) still load and
do nothing: the default refusal replaces strict mode. Remove them when you next edit the file.

### What shell commands print

A file in the project can hold an identifier: a cluster job's log, a notebook, a small table. phiward
masks what a session's shell commands print, before Claude Code gets it: `cat run.log` shows
`<MRNID>` where the file holds an MRN. This covers failed commands, commands in the background, the
shell lines of a custom command, and a `!` command that you type.

- **How:** `install` sets `env.CLAUDE_CODE_SHELL_PREFIX` to `~/.phiward/bin/mask-output`. Claude Code
  starts each shell command through that file. Hooks and MCP servers go through it too, but only run.
  `install --project` puts the setting in `.claude/settings.local.json`; `launch` sets it itself. A
  plugin cannot set it: with only the plugin, run `(cd ~ && phiward install claude --user --write)`.
- **The rules:** your subject and sample IDs (packs, `[sanitize] patterns`), the names of your lists and of
  the entries under the roots, and the built-in rules for MRNs, names and dates with a label, phone
  numbers, accession numbers and SSNs. Not e-mail addresses, positions, plain numbers, file names
  or the paths of the roots: scripts must stay usable.
- **What it does not change:** the exit status, the folder a `cd` leaves you in, pipes and redirects.
  `cp a b` and `cmd > file` write the real text.
- **A last line with no line end, while a program that the command started in the background still runs:** the program may write
  the rest of that line later. So a line that can end with the start of an identifier (`case MRN: 999`) waits, and a note says
  so. It comes, masked, when it ends. It does not come when the program stops before that. In a line of more than 20,000
  characters, each number at its end counts as such a start. `; echo` after the command ends the line.
- **When the masks cannot be built** (a broken config, or one the sandbox hides), the command does
  not run and says so. `install` keeps the files it reads open to the sandbox
  (`sandbox.filesystem.allowRead`).
- **Your own prefix stays:** if you set `CLAUDE_CODE_SHELL_PREFIX` yourself, `install` leaves it and
  `doctor` warns that nothing is masked.

**What the Grep and Glob tools and MCP servers give back** is masked by the same rules, by phiward's hook
(`PostToolUse`). It covers tables, JSON (a text inside it too) and resources of an MCP server. When the hook cannot check
a reply, a note takes its place.

**The Read and Edit tools do not open a file that holds an identifier**, by the same rules: Claude Code keeps
a file it opened, and can send it again later as it is. phiward's hook refuses the call and names the
line and the kind, never the text. The agent then reads the file in the shell (`cat -n FILE | cat`), masked, and changes
it there ([refusals.md](refusals.md#files-that-hold-an-identifier)). The same goes for Write and
NotebookEdit on a file that is there. Claude Code also keeps the file of some plain shell commands: a `grep` of one file,
a `head`, `tail` or `sed -n` of a part with nothing to mask, and a `cat` of a long file. With an identifier anywhere in
the file, such a command is refused too, and goes through with `| cat` at its end. That holds for a `!` command that you
type as well, and for the shell lines of a custom command: a custom command with such a line does not run until you
add `| cat` to it. The Monitor tool's commands are checked the same way. The check reads the whole file first, which takes a few
seconds for each MB; `| cat` avoids that too. The files of [`[sanitize] scan_allow`](#sanitize) are not checked. Pictures and PDFs have [a setting
of their own](#pictures). A file that takes more than 7 seconds to check is not opened.

**An error that one of these tools gives back** is masked by a small Claude Code plugin, `phiward-errors`, since
Claude Code lets no hook of a settings file change an error. `install` writes it beside the settings file
(`~/.claude/skills/phiward-errors`), `launch` puts it into the session, and phiward's own plugin holds the same
code. `/plugin` lists it. An organization's managed settings can keep it from loading: `doctor` says whether these errors are
masked ([limits](threat-model.md#known-shell-output)).

### `[no_phi]`

```toml
[no_phi]
# exact folders you are sure hold no PHI; not their subfolders. User config only
folders = ["/Users/me/code/website", "~/code/tool-x"]
```

A way to work in a folder that holds no PHI when a sandbox setting you need there (on macOS,
`network.allowLocalBinding` for a dev server) makes the shell count as not confined. In a
listed folder, the hook acts as with [`[shell] best_effort`](#shell), for sessions there only:
a Bash or Monitor command gets the text check, not the refusal. No Claude Code setting is
written.

- **Only the sandbox openers.** The folder is relaxed only when the openers alone keep the
  shell from counting as confined: `enableWeakerNestedSandbox`, `allowAppleEvents`,
  `allowNestedUserNamespaces` and `network.allowLocalBinding` (macOS). Not `filesystem.disabled`:
  with it nothing denies a read. Not the socket and service openers
  (`network.allowUnixSockets`, `network.allowAllUnixSockets`, `network.allowMachLookup`): what
  answers there, such as Docker's daemon, runs outside the sandbox and can read a root. For
  Docker, use a `sandbox.excludedCommands` entry (`docker *`) instead: the hook then checks the
  text of every command, in every folder. Any other cause keeps the refusal too: a root or
  hidden path missing from `denyRead` (run install again), an `allowRead` that re-opens one, a
  startup folder the sandbox may write, a settings file that does not parse, or protected
  patterns. So `denyRead` always holds in a relaxed folder.
- **Claude Code's own shell only.** Other tools that run commands (an MCP server's, for
  example) run with no sandbox, and are refused as everywhere.

- **Exact folders.** The session's project (`$CLAUDE_PROJECT_DIR`) must be the entry itself;
  a subfolder is not relaxed. Each entry is an absolute path (or starts with `~/`); a relative
  one is a bad config.
- **Checked in the hook,** only the entry that matches the session's project. It is not
  relaxed when there is a link on its path, when it is a place `phiward launch` refuses as a
  project (`/`, the home folder or above it, a dot-folder in it, `~/Library`, a folder that
  holds phiward's own files, a folder inside Claude Code's config folder), or when it is
  inside or above a protected path. The session's start message and `phiward doctor` use the
  hook's own test: when a listed folder is not relaxed, for these reasons or for the settings
  above, they say why, and give the step when there is one. An entry that does not exist
  relaxes nothing; `phiward doctor` notes it.
- **What stays on:** protected roots and the hidden list (the text check, `permissions.deny`
  and `denyRead`), the prompt scan, the project scan at the start of a session, the asks for
  files that run later and for writes outside the project, and the guard files. When the
  project scan finds identifiers in a listed folder, the start message warns; the folder stays
  relaxed, so take it off the list.
- **`phiward launch`** runs as usual in a listed folder, with a NOTE: it confines the whole
  tool all the same.
- **Shown** at the start of each session there (Claude Code's start message) and by `phiward
  doctor`. Nothing is shown at the session's end: phiward has no step there in Mode A.

No variable or flag of its own sets it. Which file is the user config is chosen as for every
user-only key: `PHIWARD_CONFIG`, else `XDG_CONFIG_HOME`, else `~/.config/phiward/config.toml`
([Where the files are](#where-the-files-are)). The limits are in the
[threat model](threat-model.md#known-no-phi-folders).

## MCP servers

An MCP server is a program Claude Code starts, outside its sandbox, with your rights. phiward
judges a server's tools by what confines them, not by guessing from their fields. `phiward mcp
list` shows what each of your servers is and what to do about it; `phiward mcp wrap NAME` wraps
one ([modes.md](modes.md#wrap-an-mcp-server-mode-a)).

- A tool of a server **wrapped** in `phiward launch --` runs in phiward's kernel profile: it works
  as usual, with the text check of its input. The hook trusts it as wrapped only while it really
  runs so: each `phiward launch` keeps a record of its own process, and the hook looks for a live
  one started with the entry's own id under its own Claude Code. So after `phiward mcp wrap`, start
  Claude Code again; `/resume`, `/clear` and compaction change nothing. A wrapped entry whose `env`
  sets PATH, HOME, `PHIWARD_*`, `XDG_*`, `PYTHON*`, `LD_*` or `DYLD_*`, or that has a `cwd`, counts
  as not wrapped: those change what runs. How the hook tells:
  [threat-model.md](threat-model.md#how-the-hook-trusts-a-wrapped-mcp-server).
- A tool whose **name** says it runs commands on this machine (`run_in_terminal`, `write_bash`,
  `run_command`, `execute_command`, `executeCode`, `start_process`, `run_python`, `send_keys`,
  `interact_with_process`), from any other server or from Copilot, may make only one whole
  gateway call: one `command` (or `cmd`, `script`, `input`) string or one `argv` list, with no
  other options than a description, a title, a timeout (a number), a background flag (true or
  false) or this folder as `cwd`. Everything else is refused, and the refusal says what to do
  for that kind of server. JavaScript in a browser (a tool or server named for the browser:
  Chrome's `execute_javascript`) is not a shell, and neither is a name that only reads
  (`read_terminal`, `search_shell_history`) or a terminal tool given only a folder or a title
  (`open_terminal_tab`). A local query tool (`execute_sql`) is: a local database can run
  commands. Its remote server's tools work. Container exec (`docker_exec`) is a shell too. The
  desktop app's own `_consent` field (true or false) does not count as an option; any other
  field does.
- With `[shell] best_effort` on, such a tool gets the text check in place of the exact form,
  as Bash does (Copilot's `run_in_terminal` is its shell).
- **Every other tool** (a docs query, a coupon `code`, a Slack message) works, with every
  string of its input checked for protected paths, also percent-decoded (a `file://` URL), and
  a string that looks like a path (a `/`, `~`, or a file name with an extension) by where it
  really leads, from this folder and from the project folder (a link into a protected folder,
  or a new file in one). Such a string may not name the files that control the guards either
  (`.mcp.json`, Claude Code's settings, phiward's own files), since a local server could write
  them; a web address (`https://...`) and the input of a remote server may, since nothing here
  is written. A web address is still followed as a path (a local server may join it to its
  folder, where a link may be named `https:`). One that climbs above its host
  (`https://x/../../f`, `https://../f`, also percent-encoded), or one whose scheme names
  something in this folder or the project folder (a file or link `https:`), may not name those
  files either. A link made after the check (by a Bash call in the same turn), or in a folder
  the server joins paths to that is neither of these, is not seen. This check cannot be complete: the server may start from another
  folder, or a link may change after the check. Wrapping is the boundary.
  For a bare local server this text check is not a boundary: the server itself can read what
  you can. `doctor` names such servers; wrap
  the ones you use with protected data nearby.


### Which server a tool belongs to

Claude Code 2.1.274 and newer tells the hook each MCP
tool's server and where its definition came from (`mcp_server.source`). phiward reads that
scope's entry, by its exact name:

| source | phiward reads | its tools |
|---|---|---|
| `local`, `project`, `user` | `~/.claude.json` (this project's entry, or the top level) or the project's `.mcp.json` | wrapped or remote: as such; else bare |
| `plugin` | the plugin's installed `.mcp.json` or `plugin.json`, in the copies that apply to this project (one installed for another project does not; a local or project copy before a user one); an entry of this plugin phiward cannot read makes it bare, other plugins' entries are not read | wrapped (the plugin itself runs it under `phiward launch`) or remote: as such; else bare (`phiward mcp wrap` does not change a plugin's files: they are replaced on update) |
| `claudeai` (a claude.ai connector) | nothing | remote |
| `sdk` (the app's own servers, such as the desktop app's `terminal`) and any other source | nothing | bare |

A server reached by URL counts as remote only when its URL surely names another
machine; any URL phiward cannot read strictly counts as this machine. A server on this
machine (an IDE's) runs outside Claude Code, so phiward cannot wrap it, and its command tools
may make only gateway calls. A config entry phiward cannot read (`args` that is not a list
of strings) counts as not wrapped, and does not change how the others are read. The detail:
[threat-model.md](threat-model.md#how-the-hook-trusts-a-wrapped-mcp-server).

A config file of another scope cannot speak for the server, however it names it. With an
older Claude Code (and with Copilot) the hook knows only the tool's name: then only your own
config (`~/.claude.json`) can make a server wrapped or remote, and a server of `.mcp.json`
counts as bare. `doctor` warns when Claude Code is too old. To see what your Claude Code
sends, run `bash tools/check-claude-mcp-source.sh` from a phiward checkout (it runs `claude
-p` once, in a temporary project, and changes no settings of yours).


## The repo config

`.phiward.toml` uses the same sections and keys, with the limits in
[Who may set what](#who-may-set-what). An example:

```toml
[protected_paths]
roots = ["~/data/study-a"]

[sanitize]
packs = ["genomics"]

[git]
protected_branches = ["main"]
```

Do not rely on a repo config alone for protection: the agent can edit its repository. Put the
roots that matter in the user config.

## Fail closed

A config file that cannot be read, does not parse, has an unknown section or key, has a bad
value, sets a key that is gone, or has a `write_to` entry that may not be granted, is a **bad
config**. A repo config must also be a regular file, not a link, and not inside a protected
path. With a bad config, every guarded action is refused until you fix it: the hook,
`phiward run` and `copy` all refuse. `phiward doctor` prints the problem.
For a repo config, the message the agent sees quotes nothing from the file (it may be a link
into a protected folder); `phiward doctor --show-paths`, in your own terminal, shows why.

## Derived protected folders

When there is at least one protected path, two more folders are protected without being in the
config:

- the cache folder (it holds the gateway's scratch folders while commands run);
- the `.git` of a work tree that holds a root (git keeps copies of its files there). The agent
  then cannot use git in that work tree. Keep protected data outside the repositories that the
  agent works in.

## Environment variables

Set these in the shell where you start the agent tool **and** in the shell where you start the
broker, with the same values. **The Claude Code desktop app does not see variables you set in a
terminal:** for Mode A, keep the default places and do not set `PHIWARD_CONFIG` or
`PHIWARD_SPOOL` (or set them in the `env` block of the Claude Code settings and for the broker
service alike). `doctor` warns when the broker uses another config, cache folder
or set of roots.

| Variable | Effect |
|---|---|
| `PHIWARD_CONFIG` | The user config file. Must name an existing file. |
| `XDG_CONFIG_HOME` | The base of the default user config place. |
| `XDG_CACHE_HOME` | The base of the cache folder. |
| `PHIWARD_SPOOL` | The broker's spool folder (default `~/.phiward-spool`). The agent writes its requests there, so it must be a folder of its own: an absolute path, not a link, not your home folder or above it, not another dot-folder of it, `~/Library` or a `PATH` folder, not in or above `~/.phiward`, phiward's files, a protected path or a credential, and not in or holding a `.git` folder or files other tools run code from (`.vscode`, `.claude`, `.mcp.json`). `install` and `launch` refuse another one, and `doctor` reports it: [the full list](refusals.md). |
| `PHIWARD_BROKER_WAIT` | Seconds a client waits for the broker to claim its request (default 10). |
| `PHIWARD_DEV` | `1`: `launch` and `install --user --write` work from a source checkout, without phiward's check of its own installed files. For development only. |
| `CLAUDE_PROJECT_DIR` | Set by Claude Code for hooks. Without it, the hook cannot find the project settings, so it does not treat the shell as confined. |
| `CLAUDE_CONFIG_DIR` | Claude Code's user settings folder (default `~/.claude`). When it is set, Claude Code reads `.claude.json` (its user and local MCP servers) from it in place of `~/.claude.json`, and so do `mcp list`, `wrap`, `doctor` and the hook. It must be an absolute path with no `..` part: Claude Code takes a relative one in the folder it starts in, and after a link `..` leads the file system to another folder than the path's spelling names, so phiward cannot tell which files it reads. With such a value every phiward command refuses (when Claude Code loads the phiward hooks, they refuse every tool call and every prompt; `launch --report` writes no report) and `doctor` reports a PROBLEM; set the absolute path of the folder you meant. An empty value counts as unset. With `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` Claude Code does not give its hooks this variable: they find the folder by the session's own transcript. `launch` and gateway commands hide the folder (only its login files when it is the home folder or above it), and `launch` refuses a project or a `[launch] write_to` folder inside it. phiward records each folder in `~/.phiward/claude-config-dirs` (the hook, `install claude --user --write` and `launch` add it; phiward never removes one), so gateway commands hide it whatever the broker's own environment (not a `--remote` request with [`[remote] use_shared_connection`](#remote) set to `false`: its ssh logs in itself and can read your credentials, so it hides nothing); `doctor` gives the number of recorded folders, and `doctor --show-paths` lists them. When `HOME` is not your account's home folder (a job that sets its own `HOME`), the hook and `install` record `$HOME/.claude` when `CLAUDE_CONFIG_DIR` is not set (when it is a link, both the link's place and its target), and they add each folder to the record in your account's home folder too, when its `~/.phiward` is there: a broker started there hides it. When that record cannot be written, the hook refuses; for `$HOME/.claude` its step is: set `HOME` to your account's home folder, or run Claude Code under `phiward launch` (install's refusal gives its own step). A session with such a `HOME` also hides the token file of your account's own `~/.claude`, and the login files of your account's home folder (`~/.ssh`, `~/.netrc` and the rest of the hidden list), in the hook, `launch`, gateway commands and install's `denyRead`; and phiward refuses your account's home folder and its dot-folders as a write place (a spool, a `write_to` folder, an `allowWrite` entry), as it does for `HOME`'s. When your account's home folder cannot be found (the password database has no entry), phiward uses `HOME` alone. Run `install claude --user --write` once with each `HOME` you use: each run adds that `HOME`'s files, and a session under a `HOME` install has not seen refuses its shell commands as not confined until it runs. A Claude Code session that is not launched hides the login files of its own folder, and the sign-in token file (`.credentials.json`) of `~/.claude` and of each recorded folder. Another profile's `.claude.json` is not counted, and it can hold an API key saved by `/login`, and MCP server env values: until `install` runs again, a session can read it. `install` denies the token file of every profile it knows, and the `.claude.json` inside each profile's folder; the `.claude.json` beside another home's `~/.claude` (that home's own) stays readable. `install claude --user --write` (and `phiward setup`, with the same yes) also writes the same wiring into the user settings of `~/.claude` and of each recorded folder that exists and that only you can write, with every profile's `settings.json`, `.claude.json`, shell snapshots and `session-env` folder in `denyWrite`. The hook refuses a file tool's write to another profile's `settings.json` and `.claude.json`, and asks before one to its skills, hooks or plugins, as for this profile's. It does not write one right inside a temporary folder (`mktemp -d`; it counts them), nor another folder named `.claude`: run install once with that `HOME`, or with `CLAUDE_CONFIG_DIR` set to that folder. For a profile in a folder named `.claude` (by its path or, for a link, by its target), the hook guards the `.claude.json` beside it too, as Claude Code keeps a home's own one there; a folder of yours that only has that name gets the same guard. It names a folder it skips (also one that became a link), and a profile's `settings.json` that is a link, not a JSON object, or has a part of another shape than Claude Code's (`"hooks": []`). After phiward records a new folder that holds a token file, run it once more (the hook's refusal names it), then start Claude Code again: until then the hook refuses the shell commands of the other profiles as not confined. It also refuses a shell command while a file install denies (a profile's `settings.json`, `.claude.json` or shell snapshots, a shell startup file) is in a folder the session may write (the project, an `allowWrite` entry, `additionalDirectories`) and `denyWrite` lacks it; run `install claude --user --write` again. `doctor` and the `[no_phi]` relaxing judge the shell the same way. A temporary folder is not counted there, though the sandbox may write it: keep no profile you use in one. With `CLAUDE_CONFIG_DIR` set to your home folder, `install --project` writes its login files as `~/.credentials.json` and `~/backups` entries, which hide the same files in each user's home. Each recorded folder adds a little to each tool call: with 256 a file write took about 0.3 s on a laptop. To stop hiding a folder you no longer use, write the record again without its line, as below: in `~/.phiward/claude-config-dirs`, and, when phiward added it there too (a job's own `HOME`), in the record in your account's home folder, which phiward reads as well. A job or app that sets a new `CLAUDE_CONFIG_DIR` or a new `HOME` for each run adds a line each time: drop those lines the same way when the runs are done, because at 256 lines phiward refuses (below) until you do. When the record changes, the wrapped MCP servers of sessions already running are not trusted until you restart Claude Code. When the record cannot be read or written (a line that is not an absolute folder or has a `..` part, more than 256 folders, a home folder without file locks, a file that is not a plain file, more than 1 MiB, a folder whose name holds a control character even through a link, a link whose target is gone, at the record, `~/.phiward` or the home folder), `launch`, gateway commands and the hook refuse, `install claude --user --write` writes no settings file when it cannot read the record (and fails after it wrote the settings when it cannot add the folder), the project scan and `doctor` report it, and a `[no_phi]` folder is not relaxed (nor one inside a recorded folder). To mend it, or to write it again: close every Claude Code session that uses this home folder (also on other machines that share it), and run no `launch` or `install` until `phiward doctor` passes, so nothing adds a folder that your new file would drop. Then, in your own terminal, write a new file next to the record with one absolute folder on each line, with no `..` part (at most 256): every Claude Code config folder you still use. Then `mv` that file over the record and run `phiward doctor`. When the record is a folder or a link to one, rename it first (`mv` onto a folder puts the file inside it): while it is renamed, gateway commands do not hide those folders, so first stop the phiward broker on every machine that shares this home folder (Ctrl-C in its terminal, or stop its login service), and start it again after `phiward doctor` passes. When `~/.phiward` or the home folder is a link whose target is gone, there is no place for a new file: bring back its target (mount the volume it is on), then run `phiward doctor`. Otherwise, do not remove the record or move it aside, and do not edit it in place: while it is missing or half written, gateway commands do not hide those folders. |

The broker does not pass the agent's environment to gateway commands. A command gets only
`PATH`, `HOME`, `USER`, `LOGNAME`, `LANG`, `LC_*`, `TZ` and `TERM` from the broker's own
environment, and `TMPDIR` set to its private scratch folder.
