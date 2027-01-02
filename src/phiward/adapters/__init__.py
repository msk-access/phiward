"""Adapters: translate a tool's hook payload into an Action and a Decision into the tool's reply.
No policy lives here."""

import os
import sys
from dataclasses import replace
from typing import Dict, List

from phiward import config, pathid
from phiward.core import ALLOW, ASK, SHELL, Action, Decision, Guard, dispatch
from phiward.guards import protected_paths

GUARDS: Dict[str, Guard] = {protected_paths.NAME: protected_paths.check}
# why a shell call is text-checked (`Action.text_checked`); the refusal and doctor name it
EXCLUDED_WHY = ("sandbox.excludedCommands is not empty ({file}), so any command may run outside "
                "the sandbox: the hook checks every command's text")


def decide(action: Action, claude_sandbox: bool = False, claude_code: bool = False) -> Decision:
    """`claude_sandbox`: the call may run in Claude Code's sandbox (the only thing that confines
    a shell call; phiward does not confine the shell itself). `claude_code`: the call is Claude
    Code's own (its payload), in its sandbox or not."""
    cfg = config.load(action.cwd)
    # only Claude Code's own shell tools run in its sandbox
    claude_sandbox = claude_sandbox and action.tool in ("Bash", "Monitor")
    # every entry of Claude Code's PATH (all platforms), for each of its shell calls, in its
    # sandbox or not (`dangerouslyDisableSandbox`), in the project or not: Claude Code and a
    # gateway call find programs there by name, outside the sandbox, so no shell call passes
    # while one is a folder the agent can write (the guard; it wins over best_effort too)
    unsafe = None
    if (claude_sandbox or (claude_code and action.tool in ("Bash", "Monitor"))) and \
            action.kind == SHELL and not cfg.problem:
        from phiward import claude_settings, nameindex
        nameindex.ensure(cfg)
        unsafe = claude_settings.path_reason(
            os.environ.get("CLAUDE_PROJECT_DIR") or action.cwd, pathid.home(), cfg.write_to)
    bwrap_why = False  # the bwrap and socat check refused too: both are named
    # also before protected paths exist: the hidden list is guarded the same way
    if claude_sandbox and action.kind == SHELL and not cfg.problem:
        from phiward import claude_settings
        home = pathid.home()
        from phiward import hidden
        secret = [h for h in hidden.for_sandbox(hidden.paths(None, cfg, session=True), cfg)
                  if os.path.lexists(h)]
        # the named project must hold the call (otherwise the settings Claude Code reads may be
        # in a folder that cannot be found from it), and it and every project folder in it
        # above the call must confine it (claude_settings.confining_folders)
        folders = claude_settings.confining_folders(action.cwd, home) or [None]
        listed: List[str] = []
        if not claude_settings.named_project_holds(action.cwd):
            r = (claude_settings.Reason("Claude Code did not give the hook $CLAUDE_PROJECT_DIR",
                                        claude_settings.NO_PROJECT_STEP)
                 if not os.environ.get("CLAUDE_PROJECT_DIR") else
                 claude_settings.Reason("the command runs outside the session's project "
                                        "($CLAUDE_PROJECT_DIR), whose settings phiward checks",
                                        claude_settings.OUTSIDE_PROJECT_STEP))
        else:
            r = None
            for p in folders:
                r = claude_settings.shell_reason(p, home, cfg.all_roots, cfg.patterns,
                                                 claude_settings.hook_guard(p, home, cfg),
                                                 hidden=secret)
                if r is not None:
                    break
            if r is not None and cfg.no_phi_folders:
                # a no-PHI folder (the session's project is a listed folder that passes its
                # check): the hook acts as with `[shell] best_effort`, but only when the
                # sandbox openers alone leave the shell unconfined (`no_phi_relaxed`, the test
                # the session note and doctor show)
                entry, why = claude_settings.no_phi_relaxed(
                    cfg, os.environ.get("CLAUDE_PROJECT_DIR", ""), home, folders)
                cfg.no_phi_here = bool(entry) and why is None
            # Claude Code runs a call that matches an excludedCommands entry outside its
            # sandbox, by its own matcher; phiward does not guess which calls match, so while
            # any folder's list is non-empty every call gets the text check
            listed = [p for p in folders if r is None and claude_settings.excluded_entries(p, home)]
            if listed:
                where, step = claude_settings.excluded_step(listed[0], home)
                r = claude_settings.Reason(EXCLUDED_WHY.format(file=where or "a settings file"),
                                           step or claude_settings.INSTALL_STEP)
            # the bwrap and socat the sandbox runs, found on Claude Code's PATH (Linux): a
            # planted one runs code no text check sees, so it wins over the excludedCommands
            # text check and the no-PHI relaxation
            named = os.environ.get("CLAUDE_PROJECT_DIR") or action.cwd
            bw = claude_settings.sandbox_programs_reason(named, home)
            bwrap_why = bw is not None
            if bw is None:
                bw = unsafe
            if bw is not None:
                r, listed, cfg.no_phi_here = bw, [], False
        action = replace(action, confined=r is None, unconfined_why=r.text if r else "",
                         unconfined_step=r.step if r else "", text_checked=bool(listed))
    if unsafe is not None:
        # both refusals at once, so one round of fixes clears them
        why, step = unsafe.text, unsafe.step
        if bwrap_why:
            why = f"{action.unconfined_why}; also {why}"
            step = "; then ".join(s for s in (action.unconfined_step, step) if s)
        action = replace(action, confined=False, path_unsafe=True, text_checked=False,
                         unconfined_why=why, unconfined_step=step)
    return dispatch(action, cfg, GUARDS)


HOOK_HELP = """usage: phiward hook claude

Options:
  -h, --help   show this help

Read a Claude Code hook payload on stdin and reply as Claude Code expects. Claude Code runs it
before each tool call; `phiward install claude` writes the wiring. It refuses a tool call that
would read protected data, and a Read or an Edit of a file that holds an identifier. It has Claude
Code ask you before a Read of a picture or a PDF ([sanitize] pictures changes that). After a
Grep, Glob or MCP call it masks identifiers in the reply.
claude is the only tool for now.
"""

CHECK_HELP = """usage: phiward check [--cwd DIR] -- COMMAND...

Options:
  --cwd DIR    decide as if the command ran in DIR (default: the current folder)
  -h, --help   show this help

Show what the guard decides for a shell command, and why, as if it ran in Claude Code's
sandbox (outside it, only gateway calls run). Nothing runs. The exit status is 0 when the
command is allowed, 1 when it would ask, and 2 when it is refused.
"""


def run_hook(argv: List[str]) -> int:
    if argv[:1] in (["-h"], ["--help"]):
        sys.stdout.write(HOOK_HELP)
        return 0
    if argv[:1] != ["claude"]:
        print("usage: phiward hook claude   (claude is the only tool for now)", file=sys.stderr)
        return 2
    from phiward.adapters import claude
    return claude.main(sys.stdin, sys.stdout, sys.stderr)


def run_check(argv: List[str]) -> int:
    """`phiward check [--cwd DIR] -- COMMAND...`: the decision for a shell command."""
    if argv[:1] in (["-h"], ["--help"]):
        sys.stdout.write(CHECK_HELP)
        return 0
    cwd = os.getcwd()
    args = list(argv)
    if args[:1] == ["--cwd"] and len(args) > 1:
        cwd, args = os.path.abspath(args[1]), args[2:]
    if args[:1] == ["--"]:
        args = args[1:]
    if not args:
        print("usage: phiward check [--cwd DIR] -- COMMAND", file=sys.stderr)
        return 2
    # as under Claude Code's sandbox: without it every shell call but the gateway is refused,
    # and that answer would say nothing about the command
    d = decide(Action(SHELL, cwd, command=" ".join(args), confined=True))
    print(d.verdict + (f": {d.reason}" if d.reason else "") +
          " (as in Claude Code's sandbox)")
    return {ALLOW: 0, ASK: 1}.get(d.verdict, 2)


def run_install(argv: List[str]) -> int:
    from phiward import install
    return install.main(argv)
