# Where the work stands

Updated at each milestone, not each session. Details are in the pull requests and issues.

## Goal

v0.2.0 stable, "trust and evidence" ([docs/roadmap.md](docs/roadmap.md)). v0.2.0b2, the second
beta, is on PyPI since 2026-11-25 (v0.2.0b1 since 2026-11-18). The next beta is 0.2.0b3, "easy
to adopt".

## Just finished (on `develop`, 2026-11-26 to 2026-12-01)

- Shell-code paths: the session env file (#93) and the sandbox's denyWrite (#94).
- One check of what a machine can do: the probe of the judged bwrap (#101), the broker refuses
  at once where the gateway cannot run (#102), phiward's own bwrap is the system one only
  (#97), the sandbox check judges the bwrap and socat runs (#98).
- Every refusal names a step its reader can take (#96).
- setup: an offer to make `~/claude-env` when Mode A cannot work (#104), the Mode B and
  launchers rows (#105), a socat row (#106), a fix-only path for an existing config (#107).
- Old bubblewrap builds (#108): the version gate is gone. The sandbox lists keep the IPC
  sockets, and a probe on phiward's own socket says whether this bubblewrap can hide them.
  `install` checks the machine on Linux before it writes. New settings: `[shell] old_bubblewrap`
  and `[shell] group_writable_ok`.
- Test timing: broker tests wait for what they check (#100), the FIFO test reads once per try
  (#95). A macOS sandbox check before an `already_confined` change merges (#103).
- Checks for #108: the suite on Linux in Docker (3.12 and 3.9), PR CI on macOS and Ubuntu, and
  the sandbox check's stub run (plumbing only). The sandbox check with the real Claude Code has
  not run on this work: it waits for the release.

## Next

1. The rest of 0.2.0b3: the plugin says when setup has not run, `doctor --json`, a warning when
   the plugin and the package versions differ.
2. The release checks for 0.2.0b3, run by the maintainer: the sandbox check with the real Claude
   Code (Linux and macOS), the quick start's runs, Mode A on a RHEL 8 node.
3. Not measured yet: a home folder on NFS, an x86_64 cluster node, the bubblewrap of RHEL 9.0
   to 9.6.
4. Then on GitHub: rulesets on `main`, `develop` and `v*` tags, private vulnerability reporting.

## Waiting on the maintainer

- The go-ahead for each publishing step, and the release checks above.
- A CI path for docs-only changes (a `.github/workflows` change: asked first).
