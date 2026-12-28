# Review rounds

How a change to a guard is planned, checked and reviewed. A review round finds what the author
did not see; it is not a formality.

## The round

1. **Plan at the source.** Name the mechanism that produces this kind of bug, and replace it.
   Prefer removing a mechanism to adding a check. Three patterns help:
   - Ask the real tool instead of copying its rules (`ssh -G <alias>`, not a parser of our own).
   - One helper for one job (one atomic write: temp file, fsync, `os.replace`), used at every site.
   - Keep state in one record that a retry reads back, not in flags that a retry can drop.

   Usability is part of the plan. Say what the user sees and types before and after the change.
   Add no step for the user. Each refusal says what to do next. A config that works today does
   not start to fail without the user's yes.
2. **Review the plan** (a fresh reviewer, adversarial). It asks: is any part of the plan a patch
   on a mechanism that should go? Revise the plan before any code.
3. **Red tests, then the fix.** Each test fails before the fix and passes after it (rule 1 below).
4. **All checks** (the `qa-check` skill). Read every exit code.
5. **A fresh review of the diff:** the diff pass below, until it is clean. Fix what it finds, at
   the source.
6. **Before a merge,** read the PR bot's review body (CodeRabbit's summary), not only its inline
   comments: findings about the design are there.
7. **Report:** what changed, what was checked and how, what is left, and every existing test whose
   expectation changed (what it asserted, why that is now wrong).

## The diff pass

A fresh reviewer (Opus or Fable) runs it before every push.

- **Scope:** the whole diff, not only the last commit. Commit the fixes before each pass: the
  diff does not show uncommitted changes. In the checkout, fetch the base into its ref first
  (`git fetch origin +develop:refs/remotes/origin/develop`), so a stale base adds no unrelated
  changes; a plain `git fetch origin develop` can leave `origin/develop` old or missing. Then take
  `BASE=$(git merge-base origin/develop HEAD)` and `HEAD_SHA=$(git rev-parse HEAD)`. If either
  is empty, stop: an empty base makes `git diff` compare HEAD with itself and show nothing. Put
  both shas in the reviewer's brief. The reviewer makes its copy with
  `git clone <checkout> <copy>` and `git -C <copy> checkout --detach <HEAD_SHA>`, and reviews
  `git diff <BASE>..<HEAD_SHA>` in it. It does not compute the shas again: in the copy,
  `origin` is the checkout, not the project.
- Write a one-line walkthrough for each changed file.
- For each changed hunk, read the callers and callees of every changed function (`grep -rn` the
  name in `src/` and `tests/`). Then answer each question:
  - **Failure:** what happens on an exception, a partial write, a full disk, a missing file or a
    denied permission? Does the code fail closed?
  - **Twice:** what happens if this runs twice, is retried, or resumes after a crash? Does state
    survive the retry?
  - **Races:** can another process, another run or the user change the file or the state between
    the check and the use?
  - **The real tool:** does the code match what ssh, git, the shell, launchd, systemd or Claude
    Code really do? Check the docs, or run the tool in a container. Do not assume.
  - **The user:** what does the user see? Does the message give the cause and the next step? Do
    the docs and `--help` agree?
  - **Tests:** does a test cover each branch, the failure branch too?
- Run `uvx ruff check --select B,BLE,S,SIM,TRY,PERF,PL src/phiward` and read the hits on the
  changed lines only. For a changed shell script, run shellcheck in a container:
  `docker run --rm --network none -v "$PWD":/w:ro koalaman/shellcheck /w/<script>`.
- Check each finding before it is reported: a test, a run, or the cited docs or source shows
  it. Drop what cannot be shown. When the tool cannot run here, report the finding with the
  check that is still to run.

After the fixes, commit them and run the pass again on the whole diff. Repeat until a pass
finds no major or minor finding, at most 3 passes. Code that changed after the last pass gets a
pass. When the same mechanism gets a finding twice, redesign it (step 1); do not patch it a
third time. When 3 passes still leave findings, do not push: redesign, or ask the user.
A finding in class 2 or 3 ([.agents/decisions.md](../decisions.md), "Each finding gets a class")
does not count against a clean pass once it is written as its docs sentence or follow-up entry.

## Review rules

Every plan, test, fix and review checks these.

1. **A test fails at the base.** Run each new or changed test against `origin/develop`, or with
   the fix reverted, and see it fail for the reason it names. A test goes through the public
   entry point (the command, `setup`, `run --remote`, the broker's `claim()`), not an inner
   helper. A test that says something happened observes it (a process, a file, a line). New
   parametrized cases get their expected-skip entries and markers (`@needs_confine`) in the same
   commit.
2. **A failure branch gives the correct cause and next step.** For each branch a fix adds (a
   timeout, an error, a refusal): the user is told the true cause and a complete next step, and
   the branch cleans up what it started (child processes, temp files, sockets).
3. **Docs follow the code.** For each behaviour that changed, `grep -rn` the old wording in
   `docs/`, the `--help` text and CHANGELOG, and fix every hit in the same commit.
4. **linux-check runs before a push** when the change touches ssh, confinement, the gateway, the
   skip lists or platform code. Commit first (it tests HEAD), run one at a time, and push only
   after it passes on that commit. A test does not depend on whether the machine has a tool
   (ssh, socat, bwrap): stub it on `PATH`, or test its absence on purpose.
5. **One mechanism per PR.** A PR bot stops reviewing after a number of commits. When a fix grows
   into a second mechanism, stop and ask the user whether it becomes its own PR.
6. **Unknown never equals unknown.** When a stored value (an account, a fingerprint, a socket) is
   compared with a fresh one, a value that could not be found is a refusal, on either side.
   `None == None` is not a match. Grep each comparison of this kind the change adds.

## Done means done

- A gap in the same mechanism, in code the change touches, is fixed in the same PR, unless it is
  class 2 or 3 ([.agents/decisions.md](../decisions.md), "Each finding gets a class"): those
  move as that entry says, with the user's agreement.
- A PR leaves an item open, or splits it into a follow-up, only when the user agreed to it. An
  item that needs the user's decision is asked, not logged.
- A report's "not done" lists only checks that are another person's or session's to run
  (linux-check, mac-check, the sandbox check), each by name.

A change to how a launch inside a session decides on macOS (`already_confined`, the canary,
`PHIWARD_RUN`) gets the macOS sandbox check before it merges, not only before a release. CI's
tests do not show this: they run with `HOME` set to the account's home, and the check runs with a
home of its own. The operator runs `sh scripts/sandbox-check/check.sh`; an agent never does. Say
in the PR that the check is still to run. In Mode B the nested launch is INCONCLUSIVE; every
other line must pass (docs/releasing.md).

A new check may only add refusals: it never changes what kind of action a tool is, and never
turns a refusal into an ask.

## Briefing a reviewer

A brief is the reviewer's only context. It states:
- the scope (a commit range, the files, the earlier findings it answers);
- the invariants to check, each one plainly ("the file that starts is the file the operator
  approved"), and asks for a test per invariant that does not hold;
- the rules of work below.

Brief by the invariants to check, not by "find a bypass": the reviewer does the same work, and the
brief says what correct means.

## Rules of work for every reviewer and every experiment

- Made-up data only (`FAKE-PT-0001`). Never read real data, real configs, `~/.claude*`, the
  operator's `~/.phiward` or any credential.
- Work on a copy made with `git clone`, never in the repository; never `git worktree add` on
  it. A `cp -R` of a worktree is no copy: its git commands still change the original.
- A scratch `HOME` for anything that runs phiward. Never run `setup`, `broker --service`, `pin`,
  `carryover` or `install` against the real home folder, and never start a login service.
- Never run the real `claude`; use a stub on `PATH`. Of the sandbox check, run only
  `sh scripts/sandbox-check/linux.sh --stub` (in its container); the operator runs the rest.
- Experiments that plant git commands or hooks, or files that run later, run inside a Linux
  container (`--network none`), not on the maintainer's machine, where they look like an attack
  to the machine's own monitoring.
- Kill only processes you started. Remove what you planted when you are done.

## After the round

- A reviewer's repro tests become regression tests: keep the scenario, assert the fixed
  behaviour, put them in the suite.
- A finding that is not fixed is stated in docs/threat-model.md, or reported privately
  ([SECURITY.md](../../SECURITY.md)) until it is fixed.
