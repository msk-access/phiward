# For IRB and compliance reviewers: what phiward stops, and the evidence

- **For:** an IRB, a privacy or compliance office, or a data provider, asked to review a project
  that uses an AI coding agent beside protected data with phiward.
- **You will have:** what phiward stops, what it does not, against whom, and where the evidence
  for each claim is.

Each claim links its source, mostly [status.md](status.md) and
[threat-model.md](threat-model.md).

## What phiward is

phiward keeps protected health information (PHI) and credentials out of what an AI coding agent
sends to its model provider. The agent's tools send their output to the provider. phiward stops
the agent's tools from reading protected folders. The agent works on protected data only through
a **gateway** (`phiward run`, `phiward copy`): a **broker** runs the command outside the agent
and masks names and identifiers in the output.

It runs on the researcher's own machine, as the researcher. What has been tested is on the [status page](status.md). Its hook is
for Claude Code only. Another tool can run under `phiward launch` (Mode B,
[setup.md](setup.md#other-tools)); that is not tested.

## What it does not change

phiward is not an agreement with the model provider, and it changes no BAA, IRB protocol or data
use agreement. See [Agreements: BAA, IRB and DUA](why.md#agreements-baa-irb-and-dua).

## What leaves the machine

From the [threat model's summary](threat-model.md#for-reviewers-the-summary):

- **Leaves:** what the agent tool sends to its model provider: the prompts, the files and output
  the agent reads, and the masked output of gateway commands.
- **Protected data in the project folder** is sent in Mode A; the session note warns when it
  finds a subject ID your rules know. Under `phiward launch`, the project scan refuses to start when
  it finds one. Neither finds other protected data.
- **Kept out:** protected files, credentials and unmasked gateway output.
- **The network stays open to public hosts, in both modes, by default.** phiward does not stop
  the agent from sending what it can read. It stops the agent from reading protected data. In
  Mode A, `[network] limit` lets shell commands reach only the hosts you list.

## Against whom

From [Against whom](threat-model.md#against-whom-read-this-first):

- **Built against:** an honest user, and an agent that text it reads (prompt injection) can turn
  against the user.
- **Not built against:** a determined attacker who already runs code on the machine with the
  user's rights.
- **Trusted:** the operator, the operator's terminal, the user config, the broker, the operating
  system and its sandbox, and, in Mode A, Claude Code's own sandbox and permission rules.
- **Not trusted:** the agent, everything it writes, and the code it runs.

The two modes protect against different agents ([modes.md](modes.md)):

| Mode | What it is meant to stop |
|---|---|
| Mode A: a Claude Code session wired by phiward's hook | a careless agent. It makes a deliberate one work hard. The kernel (Claude Code's sandbox) confines shell commands. The file tools meet the hook and permission rules, not the kernel |
| Mode B: `phiward launch` | meant as a boundary against a hijacked agent, for what is on this machine: the whole tool runs in phiward's kernel profile |
| The hook alone | a careless agent only |

## What it stops, and the main limit of each

From the threat model's summary ("What stops what"):

| What the agent tries | Mode A | Mode B | The main limit |
|---|---|---|---|
| A shell command reads protected data | the kernel (Claude Code's sandbox) | the kernel (phiward's profile) | other hard links and other mounts |
| A file tool (Read, Grep, Glob, Edit) reads it | the hook and Claude Code's permission rules, not the kernel | the kernel | a spelling that both miss |
| An MCP server or a hook of the tool reads it | nothing, unless the server is wrapped in `phiward launch --` | the kernel | not wrapped, they run with the user's rights |
| A gateway command prints protected data | masking of names and identifiers | the same | other content, and a command written to leak |
| It asks the broker for more than the user config grants | the broker refuses | the same | what a grant carries away; with no program list, any program runs, with masked output |
| The user types or pastes an identifier the rules in the user config know into a prompt | the prompt scan refuses the prompt | the same | a tripwire: a file name typed alone and other tools pass, and a pasted picture or PDF passes with a warning |
| Project files with a subject ID the rules know are sent at the start | nothing: a warning | the project scan refuses to start | what the scan does not read; with no rule for subject IDs there is no scan |
| It sends out what it can read | nothing by default; `[network] limit` for shell commands only | a proxy: public addresses only | each host that can be reached is itself a way out |
| It uses credentials that are not files (the Keychain, tokens in the environment) | nothing | Linux: the kernel keyrings are blocked; macOS: the Keychain stays reachable | see the threat model |

## What it does not stop

From [What is not protected](threat-model.md#what-is-not-protected):

- **Masking hides names and identifiers, not other content.** A gateway command that prints
  records, or encodes data on purpose, leaks it. Gateway commands should print counts and
  summaries, with small counts hidden ([Small counts](daily-use.md#small-counts)).
- Data that a granted write place, the network or a copy remote carries away.
- Code the agent writes that the user later runs outside the guards (shell startup files, git
  hooks, scripts).
- Protection that comes only from a repository's config: the agent can edit its repository.
- Copies outside the protected folders: shell history, Spotlight, backups, editors' caches.
- A user who turns the guards off, and a repository that does so where the install is not
  managed.
- A deliberate commit that skips phiward's git hooks (`--no-verify`).
- Native Windows: there is no confinement.

The full list of limits is in [Known limits](threat-model.md#known-limits).

## What has been tested

All tests use made-up data. From [status.md](status.md#what-passed):

- **macOS:** the maintainer's sandbox check with the real Claude Code passed. One line did
  not: Mode B's wrapped MCP server cannot start in the check's own home folder. In a macOS
  virtual machine, with the account's own home folder, it started and could not read the
  protected file. Mode A and Mode B passed in the real Claude Code. HPC passed through the
  shared SSH connection, against a real cluster. The full test suite passes.
- **Linux:** the full sandbox check passed **only in Docker**. On a real Linux machine (a RHEL 8
  compute node), only Mode A passed, with the bubblewrap that setup installs: `install` refuses the
  node's own. The gateway cannot run on RHEL 8: it has no Landlock. The full test suite passes,
  with bubblewrap. A published MCP server, wrapped in `phiward launch`, passed.

## What has not been tested

From [status.md](status.md#not-tested-yet), among others:

- the full check, the gateway included, on a real Linux machine with Landlock;
- a protected folder on a mounted HPC volume;
- `[network] limit` in a live Claude Code session;
- the real Claude Code under `launch` with its network through phiward's proxy;
- other agent tools than Claude Code;
- Claude Code's real sandbox, in the test suite: the suite never runs the real `claude`. The
  release check does, and the operator runs it;
- in that release check: MCP tools, WebFetch, IDEs on Linux, NFS home folders and Kerberos
  tickets;
- the first check after the user's own install: that one is the user's.

## Where the evidence is

| Evidence | Where |
|---|---|
| What passed and what is not tested, by platform, with each source | [status.md](status.md) |
| What is protected, against whom, every known limit | [threat-model.md](threat-model.md), its [summary](threat-model.md#for-reviewers-the-summary) first |
| The checks run for a release, and their results | each release's notes, "Tested, on made-up data" ([v0.2.0](release-notes/v0.2.0.md#tested-on-made-up-data)) |
| What each mode confines | [modes.md](modes.md) |
| That a release on PyPI came from this repository, and what is not signed | [setup.md](setup.md#check-the-release-optional) |
| Every process phiward starts on a Mac | [for IT and security teams](endpoint-security.md) |
| What phiward refused on a machine: each refusal with its time, layer and rule, never a path or a value | [the decision log](decision-log.md), and Claude Code's own export |
| The tests themselves | the repository's `tests/` folder, run on macOS and Linux. They never run the real Claude Code |

The threat model also says that each part had adversarial reviews before the release, and that
each finding was fixed or is listed as a limit.

## What to ask the team

These questions follow from the pages above:

- Which mode do you use, and why is it enough for this data ([modes.md](modes.md))?
- Does `phiward doctor` show no `PROBLEM` or `WARNING` line in the project
  ([quick start](quickstart.md))?
- Does the agent read untrusted input (web pages, issues, other people's repositories)? Then
  the threat model says to use Mode B, or to run the agent as a separate user, or on a machine
  with no protected data ([Reduce the risk](threat-model.md#reduce-the-risk-every-mode)).
- Do gateway commands print counts and summaries, not records?
- On Linux: is it a real machine or a container? Only Docker has passed the full check.
