# Roadmap

This page says where phiward is going. The goal stays the same: keep protected health information
(PHI) and other protected data out of what an AI coding agent sends to its model provider, and keep
the agent useful for real research work.

The plan can change. What is built is in the CHANGELOG. What is not protected is in the
[threat model](threat-model.md).

## How we choose

1. Protect first what typical use reaches.
2. Remove the friction that makes someone turn a guard off.
3. Give an institution the evidence it needs to approve agent use.
4. Keep it small: take a mechanism away before you add one. Use the Python standard library only.
   When a check cannot decide, refuse.

## Now: 0.2.0, trust and evidence

0.2.0 is the first stable release. It is done when:

1. the normal path works end to end on macOS, Linux and a cluster: install, setup, daily sessions,
   copies, an upgrade and removal;
2. no known problem in a normal setup shows protected data to the agent, loses work without a
   message, or stops a start without a next step;
3. the docs say what the code does;
4. the [release checks](releasing.md#each-release) pass, with the real Claude Code.

What it brings:

- **Easy to adopt:**
  - setup and `phiward doctor` say first what this machine can run (Mode A, socat, the
    gateway, Mode B), and give one step for each part that cannot;
  - setup keeps only the programs it finds, and makes the folders of `claude` and phiward in your
    home folder writable by you alone, and says so (phiward's own only when it wires Claude Code);
  - with the plugin and no config, a session says to type `/phiward:setup`;
  - `phiward doctor --json`, so an agent can read the state and the next step;
  - doctor warns when the plugin and the package have different versions.
- **A reviewed threat model.** Each limit is stated with what you can do about it, and
  [one table](threat-model.md#for-reviewers-the-summary) says what holds on each path the agent has.
- **[A local decision log](decision-log.md), on by default.** It records phiward's
  refusals and each gateway run ([what is not in it](decision-log.md#what-is-not-in-it)), never a
  path or a value, and the agent cannot reach it.
- **A configuration report** for an IRB or a security review: `phiward doctor --json`
  ([cli.md](cli.md)).
- **Check results with each release.** The release notes say which sandbox checks passed, and on
  which platform.
- **[Check a release](setup.md#check-the-release-optional)** by its PyPI attestation, and what is not
  signed.
- **Pages for reviewers and new users:** [IRB and compliance](reviewers.md), what phiward is not
  ([agreements](why.md#agreements-baa-irb-and-dua)), [your HPC centre's rules](hpc-rules.md) and
  [your first week](first-week.md).
- **The last typical refusals,** each with a clear next step ([refusals.md](refusals.md)):
  - a write to a file that runs later gets a one-line answer;
  - "don't ask again" under launch: the limit is stated, with the step to keep an answer
    yourself (keeping it for you is planned for 0.3);
  - a linked settings file or folder works, or is refused with a step.

## Next: 0.2.1, small fixes

These were planned for 0.2.0. None is needed for a normal setup:

- tokens in the environment kept from the sandboxed shell, where Claude Code supports it;
- the open [gaps of the hook alone](threat-model.md#gaps-of-the-hook-alone) that have small fixes;
- `MODULEPATH` and `PYTHONPATH` under `launch`: today a
  [stated limit](threat-model.md#open-launch-write-to);
- a warning for Claude Code versions that do not protect project settings themselves;
- the full check on a real Linux machine with a recent kernel. Until then,
  [the status page](status.md) says that it has passed only in Docker.

## Then: 0.3, research workflows

- **A shorter loop for reviewed scripts.** Today, each edit of an analysis script that runs on
  protected data takes four steps: read, move, pin and restart the broker. The goal is one reviewed
  step, with no restart. The review stays: the approval holds for the script's exact content, once,
  and any change needs a new one.
- **Pipelines and notebooks.** phiward names the places where Nextflow and Snakemake write their
  logs, and the notebooks that keep saved outputs. The git hook checks notebook outputs. One page
  covers both workflows.
- **Output control:**
  - small-count suppression in `run --table`, opt-in, with a threshold you choose;
  - a Safe Harbor pack, off by default;
  - a starter pack for common ID shapes;
  - flowcell and instrument IDs;
  - a measure of recall on a made-up corpus.
- **A leak test with a live model.** The real Claude Code works on typical tasks over a made-up
  project. Every model request is recorded outside the agent's reach and searched for the planted
  values. Each run reports, apart, what the agent tried, what phiward blocked, what leaked, whether
  the task got done, and the refusals it should not have had. One protection changes at a time, so
  the results show what each one does.
- **Lab rollout:** one config for the whole lab, from a managed place, that can only tighten
  protection; a page for organizations (managed Claude Code settings, a plugin turned on for
  everyone); a Linux dev container for a first trial.
- **Claude Code's answers and worktrees under launch:**
  - on Linux, a "don't ask again" answer given in a `launch` session is kept for later `launch`
    sessions once you confirm it at the end of the session. Only permission rules are kept, never
    other settings, and nothing is written into the project;
  - Claude Code's `--worktree` and agent worktrees work under `launch`, with each worktree's own
    settings and git files read-only, as in the project.
- **macOS profiles tested on a set of real research workloads.**

## Later, or when asked

- other agent tools: Cursor first, then Codex and Gemini CLI;
- masking the results of wrapped MCP servers, and a mode that keeps gateway output smaller;
- an optional local detector that can only mask more, and is never a dependency;
- network limits beyond the shell in Mode A (WebFetch, MCP servers);
- a page on using WSL2 on Windows;
- a new docs theme before MkDocs Material reaches its end of life.
