# Your first week

- **For:** a new user, from the install to daily work on protected data.
- **You will have:** phiward set up and checked, a habit for each day's work, and an answer for
  the questions a reviewer will ask you.

Each day is a short task and the page that has the detail. Use made-up data until day 5.

| Day | Task | Read |
|---|---|---|
| 1 | Install, set up, check | [Quick start](quickstart.md) |
| 2 | Try it on made-up data | [Setup, step 8](setup.md#8-try-it-on-made-up-data), [daily use](daily-use.md) |
| 3 | Learn the refusals and the way around them | [Refusals](refusals.md) |
| 4 | Fit it to how you work: HPC, plugins, runs with nobody watching | [HPC](hpc.md), [plugins](plugins.md), [unattended](unattended.md) |
| 5 | Decide whether it is enough for your data | [The two modes](modes.md), [status](status.md), [threat model](threat-model.md#for-reviewers-the-summary) |

## Day 1: install, set up, check

1. Follow the [quick start](quickstart.md): install phiward, run `cd ~ && phiward setup`, then
   `phiward init` and `phiward doctor` in a project folder.
2. Fix each `WARNING` that `doctor` prints. Each one names its step.
3. Words in bold in the docs (**gateway**, **broker**, **protected root**) are in the
   [glossary](glossary.md).

You are done when `phiward doctor` shows no `PROBLEM` or `WARNING` line.

## Day 2: try it on made-up data

1. Make a made-up protected folder, as [setup step 8](setup.md#8-try-it-on-made-up-data) says.
2. In a new Claude Code session, ask the agent to read a file in it with its Read tool, then
   with `cat`. Both must be refused.
3. Ask the agent to count the file's lines with `phiward run`. The count comes back, and the
   file name is masked.
4. Ask the agent to edit a file and run a script in the project. Both must still work.
5. Read [daily use](daily-use.md): how to ask the agent for counts and summaries, and why small
   counts need care ([Small counts](daily-use.md#small-counts)).

You are done when the refusals, the masked count and the normal work all happened as
described.

## Day 3: learn the refusals

phiward refuses some things on purpose. Each refusal names its reason.

1. Read [refusals](refusals.md): what is refused in each mode, and the way around each one.
2. Read [when a command is refused](daily-use.md#when-a-command-is-refused) for the messages of
   the hook, the prompt scan and the gateway.
3. Keep the agent's work on protected data inside the gateway (`phiward run`, `phiward copy`).

## Day 4: fit it to how you work

Read only the pages that match your work:

- **An HPC cluster:** [HPC](hpc.md). The agent reaches the cluster through your own shared SSH
  connection. Protected paths in the output come back masked. On the cluster, output is masked
  only under the folders you list in `[remote] roots`.
- **Other Claude Code plugins:** [plugins](plugins.md).
- **Agents with nobody watching** (`claude -p`, the Agent SDK, scheduled runs):
  [unattended](unattended.md).
- **An agent that reads untrusted input** (web pages, issues, other people's repositories):
  Mode B, [`phiward launch`](launch.md). See [the two modes](modes.md) first.

## Day 5: decide whether it is enough

Before the agent works beside real protected data:

1. Read [the two modes](modes.md), and choose one.
2. Read [status](status.md): what has been tested, and what has not.
3. Read the [summary of the threat model](threat-model.md#for-reviewers-the-summary): what
   phiward stops, what it does not, and against whom.
4. Read [what phiward does not change about agreements](why.md#agreements-baa-irb-and-dua).
5. If someone reviews your use of phiward (an IRB, a compliance office, a security team), give
   them [the page for reviewers](reviewers.md) and, for a Mac, the page
   [for IT and security teams](endpoint-security.md).
6. Remove the made-up root from your config, as [setup step 8](setup.md#8-try-it-on-made-up-data)
   says. Add your real protected folders with `(cd ~ && phiward setup)`, and let it wire Claude
   Code again, so that the sandbox covers them.

## After the first week

- Run `phiward doctor` after each upgrade, and fix each `WARNING`.
- Read the [release notes](release-notes/v0.2.0b3.md) of each release: they hold the upgrade
  steps.
- After agent sessions, review the files that [Reduce the risk](threat-model.md#reduce-the-risk-every-mode)
  lists.
