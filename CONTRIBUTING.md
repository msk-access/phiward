# Contributing to phiward

Thank you for helping. phiward keeps protected health information (PHI) out of what an AI coding
agent sends to its model provider, so every change is held to a few firm rules.

## Set up

```bash
git clone https://github.com/msk-access/phiward
cd phiward
uv run --with pytest --with pytest-timeout python -m pytest --timeout=300
```

You need [uv](https://docs.astral.sh/uv/) and macOS or Linux (with bubblewrap for the confinement
tests on Linux). [tests/README.md](tests/README.md) says how to run parts of the suite.
[docs/developer.md](docs/developer.md) says how to run phiward from a checkout without touching
your own setup, and how a decision is made.

## Rules

- **Made-up data only.** Never use real patient data, real configs or real credentials, also not
  to show a bug. Use names such as `FAKE-PT-0001`.
- **The standard library only;** the code runs on Python 3.9 and later.
- **A fix to a guard starts with a test that fails** (red), then the fix.
- **Do not change what an existing test expects** without saying in the pull request what it
  asserted and why that is now wrong.
- **Docs change with the code**, in plain, short English.

[AGENTS.md](AGENTS.md) has the full list; it is also what AI coding agents read in this
repository.

## A pull request

- Branch from `develop` (`feature/NAME`) and open it against `develop`; `main` gets only
  releases (git-flow). On a pull request, CI runs the whole suite on Linux with Python 3.9 and
  3.14; after the merge into `develop`, with every version from 3.9 to 3.14. macOS runs in CI
  for a release or hotfix branch, a tag, and a manual run. You do not need every system
  yourself: without a Mac, ask a maintainer to start a manual run (`workflow_dispatch`).
- A maintainer tests each pull request on macOS in a VM before the merge (below), and writes
  "macOS VM: 3.9 and 3.14 passed at SHA" in the pull request.
- Some checks need a maintainer's machine (the Linux suites in Docker, the quickstart check, the
  install check on macOS); a maintainer runs them before a release.
- A change to `AGENTS.md`, `CLAUDE.md`, `.agents/` or `.claude/` changes what every agent here is
  told: say why in the pull request. A maintainer reviews these files first.

## macOS tests in a VM

The macOS suite runs in a fresh macOS VM on your Mac, with the tests that otherwise run only on
a CI runner (a real sandbox start, a launch inside a session, the mount and launchd checks).
Optional for a contributor; a maintainer runs it for each pull request.

You need a Mac with Apple silicon and about 50 GB of free disk. Once:

```bash
brew install cirruslabs/cli/tart
tart clone ghcr.io/cirruslabs/macos-tahoe-base:latest tahoe-base   # about 25 GB
uv python install 3.9 3.14
```

Then, from the repository, on a commit:

```bash
sh scripts/mac-check/vm.sh          # Python 3.9 and 3.14, about 35 minutes
sh scripts/mac-check/vm.sh --all    # every version from 3.9 to 3.14
```

It tests a `git archive` of the commit (uncommitted changes are not in it), deletes the VM at
the end, and runs one at a time. It uses uv's own Python builds: the VM's own
`/usr/bin/python3` is not used. Close other heavy work while it runs: the VM takes 6 cores and
12 GB. Tart is free on personal computers and for an organization up to 100 host CPU cores
([its licence](https://tart.run/licensing/)).

## Reporting a vulnerability

Not in an issue: see [SECURITY.md](SECURITY.md).

## Licence

phiward is licensed under the GNU Affero General Public License, version 3 only
([LICENSE](LICENSE)). By contributing, you agree that your contribution is licensed under it too.
