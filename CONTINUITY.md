# Where the work stands

Updated at each milestone, not each session. Details are in the pull requests and issues.

## Goal

v0.2.0 stable, "trust and evidence" ([docs/roadmap.md](docs/roadmap.md)). v0.2.0b3, the third
beta, "easy to adopt", is on PyPI since 2026-12-01 (v0.2.0b2 since 2026-11-25, v0.2.0b1 since
2026-11-18).

## Just finished (on `develop`, 2026-11-26 to 2026-12-01)

- 0.2.0b3 (#110 to #116): `doctor --json`, a warning when the plugin and the package are
  different releases, the plugin's note when nothing is set up, setup keeps the programs it
  finds, and fixes to the project scan, the sandbox's refused programs and `doctor --json`.
  Upgrade steps and the full list: [CHANGELOG.md](CHANGELOG.md).
- The release checks for 0.2.0b3: the quick start on Linux and macOS, the sandbox check with
  the real Claude Code on Linux (every line passed) and macOS (every line except Mode B's
  wrapped MCP server, as in 0.2.0b2). On RHEL 8 with bubblewrap 0.4.0, `install` refused, as
  intended: [docs/release-notes/v0.2.0b3.md](docs/release-notes/v0.2.0b3.md).
- After the release: two timing tests now count work instead of seconds (#118). The sandbox
  check may take bwrap from `SBX_TOOLS`, so it can run with the bubblewrap of `~/claude-env`
  (#119).

## Next

1. The sandbox check on a RHEL 8 node with `SBX_TOOLS=$HOME/claude-env/sandbox-bin`, run by the
   maintainer ([docs/hpc.md](docs/hpc.md)).
2. Follow-ups from the 0.2.0b3 review that touch fail-closed behaviour, then the small ones.
3. Installs that work without extra steps, and an offline bundle.
4. Not measured yet: a home folder on NFS, an x86_64 cluster node, the bubblewrap of RHEL 9.0
   to 9.6.
5. A review of the threat model before 0.2.0 stable.

## Waiting on the maintainer

- The go-ahead for each publishing step, and the RHEL 8 run above.
- A CI path for docs-only changes (a `.github/workflows` change: asked first).
