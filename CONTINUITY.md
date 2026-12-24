# Where the work stands

Updated at each milestone, not each session. Details are in the pull requests and issues.

## Goal

v0.2.0 stable, "trust and evidence" ([docs/roadmap.md](docs/roadmap.md), with the four points that
say when it is done). There is no fourth beta: 0.2.0 is the first release for people who do not
test it. On PyPI today: v0.2.0b3 (2026-12-01).

## Just finished (on `develop`, 2026-12-02 to 2026-12-24)

- Setup: five fixed steps, the wiring shown before it is written, `~/claude-env` placed with one
  rename, an offline bundle, and a one-line installer (`install.sh`, not in a release yet).
- Evidence: the decision log, `doctor --json` as the configuration report, pages for reviewers and
  for the first week.
- Mode A: every Claude Code profile's token file is hidden, and Claude Code's `PATH` is judged as a
  whole.
- `launch`: `[network] limit` holds for its proxy, trusted settings are read and never written,
  git control files stay read-only through links, and a start says when an earlier session's
  changes were lost.
- The broker, copies and pins: each broker owns its own files, a pulled file gets its name only once
  it is whole, and each node has its own pins file.
- Upgrades and removal: an old broker names the restart step, the first settings backup is kept, and
  a git hook that finds no phiward says what to do.
- A walk of the normal path as a new user, with made-up data: Linux (a container), macOS (a virtual
  machine) and a RHEL 8 cluster (a stand-in for Claude Code). What it found is fixed.

The full list: [CHANGELOG.md](CHANGELOG.md), "Unreleased".

## Next

1. The walk on the cluster once more, with the final build.
2. The release checks ([docs/releasing.md](docs/releasing.md)), then the release.
3. 0.2.1: the small fixes the roadmap lists.

The list of fixes for 0.2.0 is closed. Only a failed release check adds to it.

## Waiting on the maintainer

- The sandbox check with the real Claude Code: macOS, Linux in Docker (once more with
  `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1`), and RHEL 8 with `SBX_TOOLS=$HOME/claude-env/sandbox-bin`
  ([docs/hpc.md](docs/hpc.md)).
- The go-ahead for each publishing step.
- A CI path for docs-only changes (a `.github/workflows` change: asked first).
