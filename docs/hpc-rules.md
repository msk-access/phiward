# Your HPC centre's rules for AI agents

- **For:** people who want to use an AI coding agent on, or with, a shared cluster.
- **You will have:** the questions to ask your centre, and what phiward does and does not do for
  each usual rule.

phiward does not know your centre's rules and does not enforce them. Read them before you start.
When you find none, ask your centre's support.

## Ask these five questions

1. May an agent run on a **login node**, or only on a compute node, inside a job?
2. Do the rules also hold for an agent on **your own computer** that reaches the cluster over ssh?
3. Which **data** may an AI tool work near? Does masked output of protected data count as that data?
4. Is there a **setup of the centre's own** to use (a module, a skill, managed settings)?
5. What may the agent do **with jobs**: submit them, or only write the script for you?

## What centres ask for

Examples from public pages, read on 2026-12-24. They differ, and they change: yours decides.

| Rule | Who says so |
|---|---|
| No agent on a login node: use a compute node | [Texas Tech](https://www.depts.ttu.edu/hpcc/userguides/hpcc_ai_code_agents.php), [Yale](https://docs.ycrc.yale.edu/ai/aicodingtools/), [USC](https://www.carc.usc.edu/user-guides/ai-computing/ai-coding-agents) |
| An agent on a login node is fine; heavy work goes through the scheduler | [Purdue](https://docs.rcac.purdue.edu/agentic-ai/running_agents/on_cluster/) |
| The rules also hold for an agent that reaches the cluster over ssh | [UC Davis](https://docs.hpc.ucdavis.edu/policies/agentic-ai/) |
| No search through whole file systems (`find /`, a recursive `grep`) | [UC Davis](https://docs.hpc.ucdavis.edu/policies/agentic-ai/) |
| No confidential or regulated data with any AI tool, health data included | [Texas Tech](https://www.depts.ttu.edu/hpcc/userguides/hpcc_ai_code_agents.php) |
| You answer for what the agent does under your account | Texas Tech, USC, Purdue and UC Davis (the pages above) |

## What phiward does for each rule

| Rule | What phiward does | What is left to you |
|---|---|---|
| Where the agent runs | nothing: it runs where you start it | start it where your centre allows ([below](#where-to-run-the-agent)) |
| Load on shared nodes | nothing: it sets no limit on processors, memory, processes or searches | tell the agent in the project's `AGENTS.md`, and run heavy work as jobs |
| Protected data | keeps it from the agent, and masks gateway output | masking hides names and identifiers, not other content. From a remote run, a file name printed without its path can pass too ([remote runs](hpc.md#remote-run)). A rule against AI tools near such data still holds with phiward ([agreements](why.md#agreements-baa-irb-and-dua)) |
| Commands over ssh | in the sandbox the agent's own `ssh` fails; `phiward run --remote` runs only the programs you list | list few: `squeue` and `sacct`, not `find` or `sbatch` ([remote runs](hpc.md#remote-run)) |
| Jobs | does not confine a job: it runs as you, outside every sandbox ([gap 16](threat-model.md#gap-16)) | read a job script before it is submitted |
| The centre's own settings | `phiward install claude --user --write` writes your user settings; the centre's managed settings stay in force | run `phiward doctor` in the project: it checks the settings files it can read. Ask your centre about settings it manages in another way, such as from a server ([what phiward cannot see](threat-model.md#known-excluded-commands)) |

## Where to run the agent

- **On your own computer, with the cluster through the gateway.** The agent runs on no shared
  node. The programs you list run on the host you name, often a login node: keep them light
  ([hpc.md](hpc.md)).
- **On a compute node, in an interactive job.** Setup's config and wiring are in your home folder,
  so they are there on each node that shares it. The broker is not: start one on the node, in the
  same job. `phiward pin` writes one file for each node name, and a job with a private `/tmp` has a
  limit there ([hpc.md](hpc.md#claude-code-on-the-login-node)).
- **On the login node,** only where your centre allows it, and not where the agent can submit jobs
  against protected data: a job runs outside every sandbox ([gap 16](threat-model.md#gap-16)).
  What the node needs is the same ([hpc.md](hpc.md#claude-code-on-the-login-node)).

Next: [HPC](hpc.md).
