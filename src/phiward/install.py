"""`phiward install claude [--user|--project] [--write [--yes]]`: wire Claude Code.

It builds two things from the phiward config:
- the PreToolUse hooks (shell, file tools, MCP tools), each with `onFailure: "block"`. Each
  hook runs from a file in the package: `data/clean-exec.sh` is the command, and phiward's own
  Python with `-I -m phiward ...` are its arguments (exec form; no inline code);
- the same hook on the replies of Grep, Glob and MCP tools (PostToolUse): identifiers are masked;
- the UserPromptSubmit hook (`phiward prompt-scan claude`, `onFailure: "block"`): a prompt that
  holds an identifier or a path below a protected root is not sent;
- with --user, `env.CLAUDE_CODE_DISABLE_FILE_MENTIONS: "1"`: an `@path` mention is then a Read
  the hook sees (Claude Code v2.1.299+ reads it; it ignores it in a project's settings);
- the sandbox block: `enabled: true`, `allowUnsandboxedCommands: false`;
  `filesystem.denyRead` with every protected root (and the derived ones); `filesystem.denyWrite`
  with the same roots, the phiward config and code, and the shell startup files (also in
  `--project`'s local file); `filesystem.allowWrite` with the
  broker's spool folder (gateway calls are clients that write a request there).

Without `--write` it prints them. With `--write` it merges them into the settings file, shows the
diff, and writes only after the operator says yes (on a terminal), or with `--yes` (the agent tool
asks the operator before it runs that command). It keeps the file from before phiward as a backup
(`_keep_original`). It adds entries and turns on
what the guard needs. Of the lists it removes only what older versions wrote: gateway entries in
`excludedCommands` (any entry there now means the shell is not confined), and `denyWrite` entries
inside phiward's own places (one for a missing file can stop Claude Code's sandbox).
"""

import difflib
import json
import os
import re
import shlex
import stat
import subprocess
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

from phiward import config, pathid
# what iteration 2 wrote; removed on merge (a gateway call now runs in the sandbox). One list,
# which the refusal's step reads too.
from phiward.claude_settings import OLD_EXCLUDES, install_removes  # noqa: F401

# every tool: a tool Claude Code adds later, an MCP resource reader, a web fetch, reaches the hook
# too (the adapter routes any tool name; the tools that only carry text are not text-checked)
MATCHERS = ["*"]
# the tools whose replies the hook masks (replymask); a shell command's output goes another way
REPLIES = "Grep|Glob|ReadMcpResourceTool|ListMcpResourcesTool|mcp__.*"
# what Claude Code reads as "every tool" (its docs): an older install's four groups are not
ALL_TOOLS = ("*", "", ".*")


def _rule_path(p: str, home: str) -> str:
    """A permission rule path: `~/x` under the home folder, `//x` for any other absolute path."""
    p = os.path.normpath(p)
    if p.startswith(home.rstrip("/") + "/"):
        return "~/" + p[len(home.rstrip("/")) + 1:]
    return "/" + p


def _sandbox_paths(xs: List[str], home: str) -> List[str]:
    """`_sandbox_path` of each, and for a link also the link's own path: a deny of the target
    alone leaves the link replaceable where its folder is writable (`~/.local/bin/phiward`)."""
    out: List[str] = []
    for x in xs:
        for v in ([_home_short(os.path.normpath(x), home)] if os.path.islink(x) else []) + [
                _sandbox_path(x, home)]:
            if v not in out:
                out.append(v)
    return out


def _sandbox_denied(project: bool = False) -> List[str]:
    """`config.sandbox_denied`; for the committed project file, which is the same for every
    writer, only the entries of `HOME` (those of another account home are in the user file)."""
    return config.sandbox_denied(account_home=not project)


def _denied_paths(home: str, project: bool = False) -> List[str]:
    """`config.sandbox_denied` for denyWrite, without an entry inside another one (the launcher
    link's target, `~/.local/share/claude/versions/<version>`, is in the install folder). The
    committed project file names a link by its own path only, never where one writer's link
    points: it is the same for every writer."""
    denied = _sandbox_denied(project)
    xs = ([_home_short(os.path.normpath(x), home) if os.path.islink(x) else _sandbox_path(x, home)
           for x in denied] if project else _sandbox_paths(denied, home))
    return _outermost(xs, home)


def _outermost(items: List[str], home: str) -> List[str]:
    """`items` (denyWrite entries) without repeats and without an entry inside another one: the
    outer one already covers it, and bubblewrap cannot make the mount point of a file that is
    missing in a folder it made read-only (then every Bash call fails)."""
    items = _once(items)
    inner = _inside_any(items, items, home)
    return [x for x in items if x not in inner]


def _inside_any(items: List[str], outer: List[str], home: str) -> Set[str]:
    """The `items` that lie inside one of `outer` (denyWrite entries both), compared where they
    are on disk: a linked home folder gives one place two spellings. Never a link (its own name
    must be in the list: `claude_settings.shell_reason`) nor a wildcard entry (the hook looks for
    it as written), and a wildcard entry in `outer` holds nothing here."""
    from phiward.claude_settings import _wild

    def full(x: str) -> str:
        return os.path.join(home, x[2:]) if x.startswith("~/") else x

    def real(x: str) -> str:  # "./..." (the committed project file) stays as written
        return pathid.canon_new(full(x)) if full(x).startswith("/") else x
    tops = tuple({real(y).rstrip("/") + "/" for y in outer if not _wild(y)})
    return {x for x in items if not _wild(x) and not os.path.islink(full(x))
            and real(x).startswith(tops)}


def _sandbox_path(p: str, home: str) -> str:
    # the file system's own spelling: the kernel compares that one, not the config's letter case
    p = pathid.canon(p) if os.path.exists(p) else os.path.normpath(p)
    return _home_short(p, home)


def _home_short(p: str, home: str) -> str:
    """`~/...` for a path under the home folder: a settings file then holds no user name."""
    return "~/" + p[len(home.rstrip("/")) + 1:] if p.startswith(home.rstrip("/") + "/") else p


def pattern_sandbox(patterns: List[str], home: str) -> "tuple":
    """(denyRead, denyWrite) entries for the protected patterns (`claude_settings.pattern_entries`,
    `~/...` under the home folder). On macOS both; elsewhere only denyRead, an extra layer: the
    sandbox cannot deny writes to a wildcard path there."""
    from phiward import claude_settings
    entries = []
    for p in patterns:
        for e in (_home_short(x, home) for x in claude_settings.pattern_entries(p)):
            if e not in entries:
                entries.append(e)
    return entries, (entries if sys.platform == "darwin" else [])


def permission_rules(places: List[str], home: str = "") -> List[str]:
    """Claude Code permission deny rules for `places` (absolute paths): `Read` (which also stops
    Edit, Write, Grep and Glob) and `Edit` (NotebookEdit), for the path and below it. A second
    check inside Claude Code, beside the hook. Paths under `home` are written
    `~/...`, so a settings file holds no user name."""
    home = home or pathid.home()
    out: List[str] = []
    for p in places:
        r = _rule_path(p, home)
        for rule in (f"Read({r})", f"Read({r}/**)", f"Edit({r})", f"Edit({r}/**)"):
            if rule not in out:
                out.append(rule)
    return out


def edit_rules(places: List[str], home: str = "") -> List[str]:
    """Claude Code permission deny rules that stop its file tools from writing `places` (the
    files that control the guards): a second check inside Claude Code, beside the hook."""
    home = home or pathid.home()
    out: List[str] = []
    for p in places:
        r = _rule_path(p, home)
        for rule in (f"Edit({r})", f"Edit({r}/**)"):
            if rule not in out:
                out.append(rule)
    return out


# a project's committed hook: a clear refusal when phiward is not installed for this contributor,
# instead of a hook that cannot start (onFailure: block would then stop every tool call silently)
# `phiward` by name starts through its launcher's Python: a project's `env` must not choose the
# code it loads (the user wiring runs that Python with -I instead)
# every PYTHON*, LD_* and DYLD_* variable unset, whatever its name (PYTHONPYCACHEPREFIX too),
# __PYVENV_LAUNCHER__ (macOS framework, conda and Homebrew Pythons read it even with -I), and the
# others that make a library load code or read a file it names: OPENSSL_* (providers), MALLOC_*
# and macOS's Malloc*, and glibc's GCONV_PATH, LOCPATH, NLSPATH, GLIBC_TUNABLES, HOSTALIASES,
# LOCALDOMAIN, RES_OPTIONS, RESOLV_HOST_CONF, NIS_PATH, TZDIR and GETCONF_DIR, and a TZ that names a
# file (`/...`, `:/...`, or a path through `..`; a zone name stays). A deny list, not an
# allow list: the hook reads XDG_*, CLAUDE_CONFIG_DIR, KRB5* and the variables an SSH config names,
# listed by awk (by absolute path, so a project's PATH or an exported shell function cannot
# replace it); if awk cannot run, the hook stops with exit 2 (a refusal), never runs uncleaned
CLEAN_TOOLS = ("/usr/bin/awk",)
CLEARED_PREFIXES = ("PYTHON", "LD_", "DYLD_", "OPENSSL_", "MALLOC_", "Malloc")
CLEARED_NAMES = ("__PYVENV_LAUNCHER__", "GCONV_PATH", "LOCPATH", "NLSPATH", "GLIBC_TUNABLES",
                 "HOSTALIASES", "LOCALDOMAIN", "RES_OPTIONS", "RESOLV_HOST_CONF", "NIS_PATH",
                 "TZDIR", "GETCONF_DIR")
CLEAN_ENV = ('V=$(/usr/bin/awk "BEGIN{for(k in ENVIRON)if(k~/^(' + "|".join(CLEARED_PREFIXES) + ')'
             '[A-Za-z0-9_]*\\$/||k~/^(' + "|".join(CLEARED_NAMES) + ')\\$/||'
             '(k==\\"TZ\\"&&(ENVIRON[k]~/^:?\\//||ENVIRON[k]~/\\.\\./)))printf \\"%s \\",k}") '
             '|| { echo "phiward: /usr/bin/awk could not list the '
             'Python and loader variables to clear; every tool call is refused" >&2; exit 2; }; '
             'IFS=" "; unset $V; ')


# the hooks' start: a file in the package (`data/clean-exec.sh`, which runs awk on
# `data/clean-env.awk`, made from the two lists above) is the command of each entry the user
# wiring writes. As the command (not `/bin/sh` with the file as its argument), a Claude Code that
# ignores `args` runs it with no arguments, and it refuses instead of reading the hook's input
CLEAN_EXEC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "clean-exec.sh")
_CLEAN_EXEC_TAIL = "/phiward/data/clean-exec.sh"
HOOK_WHATS = ("hook", "session-note", "prompt-scan")


def clean_env_awk() -> str:
    """The text of `data/clean-env.awk` (a test checks the file against it): the names of the
    variables the hooks clear, on one line, each followed by a space."""
    return ("# phiward: the names of the variables its hooks clear (install.CLEARED_PREFIXES and\n"
            "# install.CLEARED_NAMES, and a TZ that names a file), on one line\n"
            "BEGIN {\n"
            "    for (k in ENVIRON)\n"
            "        if (k ~ /^(" + "|".join(CLEARED_PREFIXES) + ")[A-Za-z0-9_]*$/ ||\n"
            "            k ~ /^(" + "|".join(CLEARED_NAMES) + ")$/ ||\n"
            "            (k == \"TZ\" && (ENVIRON[k] ~ /^:?\\// || ENVIRON[k] ~ /\\.\\./)))\n"
            "            printf \"%s \", k\n"
            "}\n")


def cleared(name: str, value: str = "") -> bool:
    """Whether the hooks' CLEAN_ENV unsets the variable `name` (with `value`)."""
    tz = value[1:] if value.startswith(":") else value
    return (name in CLEARED_NAMES or (name == "TZ" and (tz.startswith("/") or ".." in value)) or
            (name.startswith(CLEARED_PREFIXES) and
             all(c.isalnum() or c == "_" for c in name) and name.isascii()))


PROJECT_HOOK = ("/bin/sh -c 'command -v phiward >/dev/null 2>&1 || { echo \"phiward is not installed or "
                "not on PATH: install it (step 1 of its quickstart), then start Claude Code again; "
                "every tool call is refused until then\" >&2; exit 2; }; " + CLEAN_ENV
                + "exec phiward hook claude'")
# the same hook as an earlier release wrote it (another message only): still phiward's own
OLD_PROJECT_HOOKS = (PROJECT_HOOK.replace(
    "install it (step 1 of its quickstart), then start Claude Code again; every tool call is "
    "refused until then", "this project needs it (see its README); every tool call is refused "
    "until it is"),)
def _prompt_block(reason: str) -> str:
    """Shell words (inside the hooks' single quotes) that refuse the prompt: the block JSON on
    stdout and the reason on stderr, exit 2. A plugin's exit 2 with an empty stdout would be no
    block."""
    reply = json.dumps({"decision": "block", "reason": reason, "hookSpecificOutput": {
        "hookEventName": "UserPromptSubmit", "suppressOriginalPrompt": True}})
    return ('{ echo "' + reply.replace('"', '\\"') + '"; echo "' + reason
            + '" >&2; exit 2; }')


_AWK_FAILS = ('{ echo "phiward: /usr/bin/awk could not list the Python and loader variables to '
              'clear; every tool call is refused" >&2; exit 2; }')
# the clean-up of the prompt entry (user and project forms): its awk failure refuses the prompt
# with the block JSON
PROMPT_CLEAN_ENV = CLEAN_ENV.replace(_AWK_FAILS, _prompt_block(
    "phiward: /usr/bin/awk could not list the Python and loader variables to clear; every "
    "prompt and tool call is refused"))
# the project form of the prompt entry: both of its failure branches refuse the prompt with
# the block JSON
PROJECT_PROMPT_HOOK = (
    "/bin/sh -c 'command -v phiward >/dev/null 2>&1 || " + _prompt_block(
        "phiward is not installed or not on PATH: install it (step 1 of its quickstart), then "
        "start Claude Code again; every prompt and tool call is refused until then") + "; "
    + PROMPT_CLEAN_ENV + "exec phiward prompt-scan claude'")
PROJECT_NOTE = ("/bin/sh -c 'command -v phiward >/dev/null 2>&1 || { echo \"phiward is not installed: "
                "its guards refuse every tool call until it is; ask the operator\"; exit 0; }; "
                + CLEAN_ENV + "exec phiward session-note claude'")


def _project_split(cfg: config.Config, project_dir: str) -> "tuple":
    """(roots of the repo config inside the project, as ./relative; every other root)."""
    rel, other = [], []
    user = set(cfg.user_roots)
    base = os.path.realpath(project_dir)
    for r in cfg.all_roots:
        rr = os.path.realpath(r)
        if r not in user and (rr == base or rr.startswith(base + "/")):
            rel.append("./" + os.path.relpath(rr, base))
        else:
            other.append(r)
    return rel, other


def wiring(cfg: config.Config, project: bool = False, project_dir: str = "",
           version: Optional[Tuple[int, int, int]] = None,
           block_reads: bool = False) -> Dict[str, Any]:
    """The hook and sandbox settings. `project=True` (the file a project commits): only what is
    the same for every contributor: the hooks (a bare `phiward`, with a clear refusal when it is
    missing), the session note, the sandbox switches, the hidden list as `~/...`, the repo
    config's roots inside the project as `./...`, the default spool. Everything personal (the
    user's roots, phiward's own files, this machine's ticket paths) goes to the local file
    (`local_wiring`: else the committed file named protected folders and the
    conda prefix)."""
    from phiward import hidden
    home = pathid.home()
    sp = (lambda xs: _sandbox_paths(list(xs), home))  # ~/... under the home folder
    # the committed project file names no account home's entries (a job's own HOME): it is the
    # same for every writer, and the account home may lie below HOME
    secret = [h for h in hidden.paths(None, cfg, session=True, account=not project)
              if h not in cfg.all_roots]
    # and the login files of every other profile: the same wiring goes into each one's settings
    secret += [h for h in hidden.profile_logins(dict(os.environ))
               if h not in secret and h not in cfg.all_roots]
    if project:
        hook_cmd, note_cmd, prompt_cmd = ({"command": c} for c in (
            PROJECT_HOOK, PROJECT_NOTE, PROJECT_PROMPT_HOOK))
        secret = [h for h in secret if h.startswith(home.rstrip("/") + "/")]
        # no profile's login files but the default ~/.claude's: this file is the same for
        # every writer; the local file names this writer's own (_own_logins)
        mine = _own_logins(home)
        # sorted: the order must not depend on which profile this writer uses
        secret = sorted(h for h in secret if h not in mine)
        rel, _other = _project_split(cfg, project_dir or os.getcwd())
        roots_sb, roots_rules = rel, [f"Read({r})" for r in rel] + [f"Read({r}/**)" for r in rel] \
            + [f"Edit({r})" for r in rel] + [f"Edit({r}/**)" for r in rel]
        guard: List[str] = []
        spool = config.spool_dir()
        allow = sp([spool]) if os.path.normpath(spool) == config.default_spool(home) else []
        ticket_globs: List[str] = []
    else:
        # phiward's own Python, isolated (-I): PYTHONPATH, PYTHONHOME and the user site folder,
        # which a project's settings could set, cannot choose the code the hook runs
        hook_cmd = hook_entry(sys.executable, "hook")
        note_cmd = hook_entry(sys.executable, "session-note")
        prompt_cmd = hook_entry(sys.executable, "prompt-scan")
        roots_sb = sp(cfg.all_roots)
        roots_rules = permission_rules(list(cfg.all_roots), home)
        guard = [g for g in config.guard_files() + config.command_paths(cfg) + config.listed_in_home(cfg) if g not in cfg.all_roots]
        # every profile's own wiring: a session in one profile must not rewrite another's
        from phiward import claude_settings as _cs
        guard += [g for g in _cs.profile_settings(home) if g not in guard]
        allow = sp([config.spool_dir()])
        # Kerberos caches made later with other names (sssd: krb5cc_<uid>_XXXX); on Linux only
        # the operator's: the sandbox mounts every match (hidden.sandbox_ticket_globs)
        ticket_globs = hidden.sandbox_ticket_globs()
    from phiward import claude_settings
    # the protected patterns, when this Claude Code reads wildcard entries as the hook does
    wild = bool(not project and version and version >= claude_settings.VERSION_PATTERNS)
    pat_read, pat_write = pattern_sandbox(list(cfg.patterns), home) if wild else ([], [])
    # git's control files at any depth below the home folder (a submodule's config, a
    # worktree's commondir, hooks): Claude Code runs git outside its sandbox, so the shell must
    # not write what git then runs. macOS only: elsewhere the sandbox has no wildcard denyWrite
    git_write = list(claude_settings.GIT_CONTROL_GLOBS) if (
        wild and sys.platform == "darwin") else []
    # what the sandbox mounts over: every hidden path, the sockets left out only where
    # `[shell] old_bubblewrap` counts (hidden.for_sandbox). The permission rules too: Claude Code merges the Read and Edit deny
    # rules into its sandbox (code.claude.com/docs/en/sandboxing); the hook still refuses a file
    # tool that names one (guards.protected_paths reads the whole hidden list)
    secret_sb = hidden.for_sandbox(secret, cfg)
    entry: Dict[str, Any] = {"type": "command", **hook_cmd}
    note: Dict[str, Any] = {"type": "command", **note_cmd}
    entry.update({"timeout": 10, "onFailure": "block"})
    # the start-of-session note: every session knows the rules before its first refusal
    note["timeout"] = 10
    # the prompt scan: a prompt that holds an identifier or a protected path is not sent
    prompt = {"type": "command", **prompt_cmd, "timeout": 10, "onFailure": "block"}
    # after a call `onFailure` stops nothing: Claude Code sends the reply as it was
    reply = {k: v for k, v in entry.items() if k != "onFailure"}
    out = {
        "hooks": {"PreToolUse": [{"matcher": m, "hooks": [dict(entry)]} for m in MATCHERS],
                  "PostToolUse": [{"matcher": REPLIES, "hooks": [reply]}],
                  "SessionStart": [{"hooks": [note]}],
                  "UserPromptSubmit": [{"hooks": [prompt]}]},
        "permissions": {"deny": _once(roots_rules + permission_rules(hidden.for_rules(secret_sb), home)
                                      + edit_rules(guard + _sandbox_denied(project), home))},
        "sandbox": {
            "enabled": True,
            # without it, Claude Code runs commands unsandboxed when the sandbox cannot start
            # (on Linux: no bubblewrap, a nested container), and the hook would trust a sandbox
            # that is not there
            "failIfUnavailable": True,
            "allowUnsandboxedCommands": False,
            "filesystem": {
                # the hidden list too: a Bash command may not read a key or ticket
                "denyRead": _once(roots_sb + pat_read + sp(secret_sb) + ticket_globs),
                # the project's own Claude Code settings: a Bash command must not rewrite them
                # (`printf ... > .claude/settings.local.json`)
                # and all of phiward's own folder (config.sandbox_denied)
                # and what a shell runs before a command (the hook's own list): Claude Code's
                # sandbox leaves some of it writable in a session opened in the home folder
                "denyWrite": _outermost(roots_sb + pat_write + git_write + sp(guard) + sp(secret_sb)
                                        + _denied_paths(home, project)
                                        + ([] if project else sp(claude_settings.shell_code_paths(home)))
                                        + ([f"./{f}" for f in claude_settings.PROJECT_FILES]
                                           if project else []), home),
                "allowWrite": allow,
            },
        },
        GIT_INFO: False, BANG_REPLY: False,
    }
    if block_reads and not project:
        # defence in depth around the project: the file tools read nothing outside the working
        # folders, and a call that would wait on a prompt is refused (each from its version on)
        out["permissions"].update(_read_blocking(version))
    if not project:
        # the shell pinned to bash (the hook reads commands as bash)
        # and `@path` mentions off: a mention would put a file's text into the prompt with no
        # tool call the hook sees; with them off it is a Read. Claude Code ignores this in a
        # project's settings, so only the user form carries it
        # and what a shell command prints is masked (shellmask)
        from phiward import shellmask
        out["env"] = {"CLAUDE_CODE_SHELL": claude_settings.BASH, MENTIONS_OFF: "1",
                      shellmask.PREFIX: shellmask.launcher_path()}
        # the settings may hide the home folder from shell commands (`block_reads`, or a deny of
        # the operator's own): what masks their output stays readable
        out["sandbox"]["filesystem"]["allowRead"] = [_home_short(p, home)
                                                     for p in shellmask.reads(cfg.packs)]
    if cfg.network_limit and not project:
        # Claude Code honours strictAllowlist only from the user (or managed) settings, and
        # then ignores a repository's allowedDomains and WebFetch allow rules
        out["sandbox"]["network"] = {"strictAllowlist": True,
                                     "allowedDomains": list(cfg.allowed_domains)}
    return out


# the git status (names of files) and the last commit subjects, which Claude Code sends at the start
# of a session before any hook; its built-in commit instructions go with them
GIT_INFO = "includeGitInstructions"

# after a `!` command that you type, Claude Code makes a request at once, with the instruction files in it,
# and no prompt hook sees it: not while phiward holds the prompts for what is in those files (startfiles.py)
BANG_REPLY = "respondToBashCommands"

# `@path` mentions off (Claude Code v2.1.299+; unknown before it, and ignored in project settings)
MENTIONS_OFF = "CLAUDE_CODE_DISABLE_FILE_MENTIONS"

# the file `claude --settings` reads (config.launch_settings_path): `allowUnsandboxedCommands:
# false` from `--settings` makes the sandbox admin-required (no admin rights needed), so a
# repository's settings cannot turn it off, exclude commands or add writable paths. Source:
# code.claude.com/docs/en/sandboxing, "Repository settings under an admin-required sandbox".
# The hook cannot see this file: it still checks the user and project settings itself
LAUNCH_SETTINGS: Dict[str, Any] = {"sandbox": {
    "enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False},
    "env": {MENTIONS_OFF: "1"}, GIT_INFO: False, BANG_REPLY: False}


def _write_launch_settings() -> int:
    """Write the `--settings` file (replacing a different one, never through a link) and say
    how to start Claude Code with it."""
    from phiward import safeio
    path = config.launch_settings_path()
    folder = os.path.dirname(path)
    text = json.dumps(LAUNCH_SETTINGS, indent=2) + "\n"
    try:
        if os.path.islink(folder):
            # a dotfiles setup: allowed when it leads to a folder of the operator's that no one
            # else can write (config.guard_files guards both names)
            st = os.stat(folder)
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o022:
                raise OSError(f"{folder} is a link to a place that is not a folder only you "
                              "can write")
        elif os.path.lexists(folder) and not os.path.isdir(folder):
            raise OSError(f"{folder} is not a plain folder")
        if os.path.islink(path) or (os.path.lexists(path) and not os.path.isfile(path)):
            raise OSError(f"{path} is a link or not a plain file")
        try:
            same = safeio.read_text(path) == text
        except FileNotFoundError:
            same = False
        if not same:
            os.makedirs(folder, mode=0o700, exist_ok=True)
            safeio.write_new(path, text, mode=0o644)
            print(f"install: wrote {path}")
    except (OSError, safeio.UnsafeFile) as exc:
        print(f"install refused: the file for `claude --settings` cannot be written: {exc}",
              file=sys.stderr)
        return 3
    print(f"Start Claude Code with `claude --settings {path}` so that a repository's settings "
          "cannot turn its sandbox off or loosen it. For example, add this line to your shell "
          f"startup file yourself:\n  alias claude='claude --settings {path}'")
    return 0


def _once(items: List[str]) -> List[str]:
    """`items` without repeats, in order (a path can be both a guard file and hidden)."""
    return list(dict.fromkeys(items))


def _entry_key(h: Any) -> "tuple":
    """A hook entry's command line and whether it is in exec form: the same line in the two
    forms is two entries."""
    return (_entry_text(h), "args" in h) if isinstance(h, dict) else ("", False)


def _entry_text(h: Dict[str, Any]) -> str:
    """A hook entry as one command line, in shell form or exec form (the command and its
    arguments, each quoted)."""
    args = h.get("args")
    if isinstance(args, list) and all(isinstance(a, str) for a in args):
        return shlex.join([str(h.get("command", ""))] + args)
    return str(h.get("command", ""))


def hook_entry(python: str, what: str) -> Dict[str, Any]:
    """The user wiring's command for `phiward <what> claude`, in exec form: the package's
    `clean-exec.sh` unsets every Python and loader variable (-I does not cover the loader's),
    then runs phiward's own Python, isolated (-I: no PYTHON* variable, no user site folder)."""
    return {"command": CLEAN_EXEC, "args": [python, "-I", "-m", "phiward", what, "claude"]}


def hook_python(h: Any, what: str = "hook") -> str:
    """The Python of a `hook_entry`, or "" when `h` is not exactly one. Its script may be where
    another phiward package put it: after a move it is still phiward's, and install replaces it."""
    if not isinstance(h, dict):
        return ""
    command, args = h.get("command"), h.get("args")
    if isinstance(command, str) and command.startswith("/") and command.endswith(
            _CLEAN_EXEC_TAIL) and isinstance(args, list) and len(args) == 6 and \
            all(isinstance(a, str) for a in args) and args[0].startswith("/") and \
            args[1:] == ["-I", "-m", "phiward", what, "claude"]:
        return args[0]
    return ""


def _clean_env(what: str) -> str:
    return PROMPT_CLEAN_ENV if what == "prompt-scan" else CLEAN_ENV


def shell_form_python(command: str, what: str = "hook") -> str:
    """The Python of the user wiring as an earlier phiward wrote it (one `/bin/sh` line: the
    clean-up, then `exec PYTHON -I -m phiward WHAT claude`), or "" when `command` is not exactly
    one. Only recognised, so that install replaces it; never written."""
    try:
        words = shlex.split(command)
    except ValueError:
        return ""
    clean = _clean_env(what)
    if len(words) != 3 or words[:2] != ["/bin/sh", "-c"] or not words[2].startswith(
            clean + "exec "):
        return ""
    try:
        rest = shlex.split(words[2][len(clean) + len("exec "):])
    except ValueError:
        return ""
    if len(rest) == 6 and rest[0].startswith("/") and rest[1:] == ["-I", "-m", "phiward",
                                                                  what, "claude"]:
        return rest[0]
    return ""


# a user-wiring entry phiward wrote, in any of its forms (the launcher by path, an earlier
# `<python> -I -m phiward`, the shell form, the exec form): `merge` replaces those it is not
# writing, so the hook does not run twice
_LAUNCHER_FORMS = re.compile(r"^(?:(?:\S*/)?(?:phiward|agent-guards)|(?:'[^']*'|\S+) -I -m phiward) "
                             r"(?:hook|session-note|prompt-scan) claude$")


def _is_phiward_user_entry(h: Any) -> bool:
    if not isinstance(h, dict):
        return False
    text = _entry_text(h)
    return bool(_LAUNCHER_FORMS.match(text)) or any(
        shell_form_python(text, w) or hook_python(h, w) for w in HOOK_WHATS)


def is_old_form(h: Any) -> bool:
    """Whether `h` is a user-wiring entry an earlier phiward wrote, in a form `install` no
    longer writes (it replaces it)."""
    return _is_phiward_user_entry(h) and not any(hook_python(h, w) for w in HOOK_WHATS)


def _replace_old(groups: List[Any], keep: Set["tuple"], new: Dict[Any, Dict[str, Any]]) -> None:
    """Each phiward entry in `groups` (one event) that is not in `keep`: the first one in a
    group whose matcher gets the entry `new[matcher]` becomes that entry, in its place; every
    other one is dropped. So the order stays, and the hook never runs twice."""
    present = {_entry_key(h) for g in groups if isinstance(g, dict)
               and isinstance(g.get("hooks"), list) for h in g["hooks"] if isinstance(h, dict)}
    for g in groups:
        if not (isinstance(g, dict) and isinstance(g.get("hooks"), list)):
            continue
        out = []
        for h in g["hooks"]:
            if not (_is_phiward_user_entry(h) and _entry_key(h) not in keep):
                out.append(h)
                continue
            want = new.get(g.get("matcher"))
            if want is not None and _entry_key(want) not in present:
                out.append(dict(want))
                present.add(_entry_key(want))
        g["hooks"] = out
    groups[:] = [g for g in groups if not (isinstance(g, dict) and g.get("hooks") == [])]


def _isolated_import_problem() -> str:
    """Why the hook as written (this Python, -I) would not start, or "": an install in the user
    site folder is not seen with -I, and then every tool call would be refused without a word."""
    try:
        r = subprocess.run([sys.executable, "-I", "-m", "phiward", "--version"], cwd="/",
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"{sys.executable} cannot import phiward with -I ({type(exc).__name__})"
    if r.returncode != 0:
        return (f"{sys.executable} cannot import phiward with -I (an install in the user site "
                "folder is not seen there, and the hook would refuse every tool call). Install "
                "phiward with `uv tool install` or `pipx`, then run this again.")
    return ""


def _claude_folder() -> str:
    """The PATH folder of the first `claude` on PATH as the broker filters it, without the rule
    that no other account may write it (that is what is to be fixed): never a relative entry,
    the project's, one the agent's sandbox may write or a temp folder, so a `claude` the agent
    planted cannot aim the change. "" when there is none."""
    import shutil
    from phiward import service
    for e in service.path_entries(os.environ.get("PATH", ""), service.path_inputs(),
                                  work_trees=False, judged=False):
        if shutil.which("claude", path=e):
            return e
    return ""


def claude_folder_lines() -> List[str]:
    """The folder of `claude` on PATH and the folders above it inside the home folder, made
    writable by the operator alone (`selfcheck.clear_down`): with umask 002 the installer left
    `~/.local/bin` group-writable, so `claude --version` was not read there and the wiring left
    out the protected patterns. What it says: one line when it changed something, one that names
    what is still in the way."""
    from phiward import selfcheck
    try:
        entry = _claude_folder()
        if not entry:
            return []
        changed = selfcheck.clear_down(entry)
        left = selfcheck._faults(entry)
    except (OSError, ValueError):
        return []
    home = selfcheck._home()
    out: List[str] = []
    if changed:
        shown = [selfcheck._shown(c, home) for c in reversed(changed)]
        group = "your group"
        try:
            import grp
            group = "group " + grp.getgrgid(os.stat(changed[-1]).st_gid).gr_name
        except (ImportError, KeyError, OSError):
            pass
        listed = " and ".join([", ".join(shown[:-1]), shown[-1]] if len(shown) > 1 else shown)
        out.append(f"made {listed} writable by you alone (others in {group} could change "
                   "claude)")
    if left:
        why, place = left[-1]
        at_home = bool(place) and os.path.realpath(place) == os.path.realpath(home or "/")
        step = ("run `chmod go-w ~`" if at_home else
                f"make {selfcheck._shown(place or entry, home)} writable by you alone, or "
                "install claude in a folder only you can write")
        out.append(f"the folder of claude ({selfcheck._shown(entry, home)}) is still in the way "
                   f"({why}): phiward does not read `claude --version` there, so the protected "
                   f"patterns stay out of the wiring. Next: {step}.")
    return out


# set while `phiward setup` runs the wiring: its config step said the no-paths note, and a chmod
# is said in one short line (`phiward install` by hand keeps the list)
UNDER_SETUP: List[bool] = []


def fix_own_modes() -> None:
    """phiward's own Python, writable by the operator alone (`selfcheck.fix_modes`): with a
    shared group and umask 002 the installer left it group-writable, and the self-check (before
    `launch` and every wrapped MCP server) and doctor's full check would refuse it. What it
    cannot change (the home folder, a folder outside it) gets the one step."""
    from phiward import selfcheck
    try:
        if selfcheck.launcher_scripts() is None:
            return  # a source checkout or an editable install: not phiward's own copy to change
        places = selfcheck.python_places()
        changed = selfcheck.fix_modes(places)
        left = selfcheck.check_python(places)
    except OSError:
        return
    if changed:
        if UNDER_SETUP:
            print(f"install: made phiward's own Python writable by you alone in {len(changed)} "
                  "place(s) (a group others share could write it).")
        else:
            home = selfcheck._home()
            shown = [selfcheck._shown(c, home) for c in changed]
            more = f" and {len(shown) - 10} more" if len(shown) > 10 else ""
            print("install: made phiward's own Python writable by you alone (a group others "
                  f"share could write it), in: {', '.join(shown[:10])}{more}")
    if left:
        print(f"install: phiward's own Python still fails its check ({left[0]}): "
              + selfcheck.fix_text(left, selfcheck._running_package()))


def merge(current: Dict[str, Any], want: Dict[str, Any]) -> Dict[str, Any]:
    out = json.loads(json.dumps(current))
    hooks = out.setdefault("hooks", {}).setdefault("PreToolUse", [])
    events = ("PreToolUse", "PostToolUse", "SessionStart", "UserPromptSubmit")
    want_entries = [h for k in events for g in want["hooks"].get(k, []) for h in g["hooks"]]
    wanted = {_entry_key(h) for h in want_entries}
    if any(_is_phiward_user_entry(h) for h in want_entries):
        # the user wiring: its older forms replaced in place
        for k in events:
            if isinstance(out["hooks"].get(k), list):
                _replace_old(out["hooks"][k], wanted, {g.get("matcher"): g["hooks"][0]
                                                       for g in want["hooks"].get(k, [])})
    # phiward's own entries under other matchers (an older install's four groups): dropped, so
    # one tool call never runs the hook twice
    mine = {_entry_key(h) for g in want["hooks"]["PreToolUse"] for h in g["hooks"]}
    matchers = {g["matcher"] for g in want["hooks"]["PreToolUse"]}
    for g in hooks:
        if isinstance(g, dict) and g.get("matcher") not in matchers and \
                isinstance(g.get("hooks"), list):
            g["hooks"] = [h for h in g["hooks"] if not (isinstance(h, dict)
                                                         and _entry_key(h) in mine)]
    for g in hooks if any(k[0] == PROJECT_HOOK for k in mine) else []:
        # a project hook as an earlier release wrote it (another message only): replaced, only
        # when this wiring writes the project hook (init's `--no-hooks` keeps it)
        if isinstance(g, dict) and isinstance(g.get("hooks"), list):
            g["hooks"] = [h for h in g["hooks"] if not (isinstance(h, dict)
                                                         and h.get("command") in OLD_PROJECT_HOOKS)]
    hooks[:] = [g for g in hooks if not (isinstance(g, dict) and g.get("hooks") == [])]
    have = {(g.get("matcher"), _entry_key(h)) for g in hooks if isinstance(g, dict)
            for h in g.get("hooks", []) if isinstance(h, dict)}
    for g in want["hooks"]["PreToolUse"]:
        if (g["matcher"], _entry_key(g["hooks"][0])) not in have:
            hooks.append(g)
    for event in ("PostToolUse", "SessionStart", "UserPromptSubmit"):
        starts = want["hooks"].get(event, [])
        if starts:
            have_start = out["hooks"].setdefault(event, [])
            cmds = {_entry_key(h) for g in have_start if isinstance(g, dict)
                    for h in g.get("hooks", []) if isinstance(h, dict)}
            for g in starts:
                if _entry_key(g["hooks"][0]) not in cmds:
                    have_start.append(g)
    sb = out.setdefault("sandbox", {})
    sb["enabled"] = True
    if "failIfUnavailable" in want["sandbox"]:
        sb["failIfUnavailable"] = True
    sb["allowUnsandboxedCommands"] = False
    if isinstance(sb.get("excludedCommands"), list):
        sb["excludedCommands"] = [c for c in sb["excludedCommands"] if not install_removes(c)]
        if not sb["excludedCommands"]:
            del sb["excludedCommands"]
    fs = sb.setdefault("filesystem", {})
    for key, values in want["sandbox"]["filesystem"].items():
        have = fs.setdefault(key, [])
        if key == "denyWrite":
            # what an older phiward wrote inside phiward's own places (`_outermost`): only
            # there, so an entry of the operator's elsewhere stays
            home = pathid.home()
            own = _sandbox_paths(config.guard_files() + _sandbox_denied(), home)
            old = _inside_any([v for v in have if isinstance(v, str)],
                              [v for v in values if v in own], home)
            have[:] = [v for v in have if not (isinstance(v, str) and v in old)]
        for v in values:
            if v not in have:
                have.append(v)
    if "network" in want["sandbox"]:
        # exactly the configured hosts: a host kept from before would be open while the config
        # lists none (`_network_notes` names each one removed)
        net = sb.setdefault("network", {})
        net["strictAllowlist"] = True
        net["allowedDomains"] = list(want["sandbox"]["network"]["allowedDomains"])
    out.update({k: want[k] for k in (GIT_INFO, BANG_REPLY) if k in want})
    if want.get("env"):
        env = out.get("env") if isinstance(out.get("env"), dict) else {}
        # a shell prefix the operator set is theirs and stays (doctor warns); an older phiward's goes
        from phiward import shellmask
        own = env.get(shellmask.PREFIX)
        env.update(want["env"])
        if own and own != config.shell_prefix_path():
            env[shellmask.PREFIX] = own
        out["env"] = env
    perms = out.setdefault("permissions", {})
    for key, value in want.get("permissions", {}).items():
        if key != "deny" and value is True:
            perms[key] = True
    deny = perms.setdefault("deny", [])
    for rule in want.get("permissions", {}).get("deny", []):
        if rule not in deny:
            deny.append(rule)
    return out


def user_wiring_current(cfg: config.Config, home: str) -> bool:
    """Whether the user settings hold what `install claude --user --write` would write for
    `cfg` now: `_write`'s own test (the merge changes nothing). The Claude Code version is asked
    only where the wiring reads it (protected patterns). A missing file is out of date; a file
    that cannot be read (which `_write` refuses) raises ValueError."""
    from phiward import claude_settings
    version = claude_settings.claude_version() if cfg.patterns else None
    target = os.path.join(claude_settings.user_dir(home), "settings.json")
    current: Optional[Dict[str, Any]] = {}
    if os.path.lexists(target):
        current, why = claude_settings.read_settings(target)
        if current is None:
            raise ValueError(f"{target}: {why or 'cannot be read'}")
    return merge(current, wiring(cfg, version=version)) == current


def _own_profiles(home: str) -> List[str]:
    """This writer's Claude Code profile folders other than the default `~/.claude`, in each
    spelling (as named, and where it leads): its CLAUDE_CONFIG_DIR, its recorded folders, the
    account home's. Not one that is the home folder or above it (only its login files are
    hidden then, and they are the default's)."""
    from phiward import claude_settings
    default = os.path.normpath(os.path.join(home, ".claude"))
    default_real = os.path.realpath(default)
    out: List[str] = []
    for c in claude_settings.profile_dirs(home):
        n, r = os.path.normpath(c), os.path.realpath(c)
        if pathid.inside(os.path.realpath(home), r):
            continue
        out += [x for x in (n, r) if x not in (default, default_real) and x not in out]
    return out


def _own_logins(home: str) -> Set[str]:
    """What the hidden list names only for this writer's own profiles (`_own_profiles`): each
    folder, and the login files and stored conversations inside it. Not the standard entries that happen to be inside
    one (a CLAUDE_CONFIG_DIR of ~/.config holds ~/.config/gh): every writer has those."""
    from phiward import hidden
    out: Set[str] = set()
    for m in _own_profiles(home):
        out.add(m)
        out.update(x for x in hidden._logins(m, home) if pathid.inside(x, m))
    return out


def local_wiring(cfg: config.Config, project_dir: str = "") -> Dict[str, Any]:
    """What `--project` writes into `.claude/settings.local.json` (personal, not committed):
    everything the committed file leaves out: the user's own protected roots (and repo roots
    outside the project), phiward's own files (config, code, launcher), the hidden list entries
    of this machine outside the home folder, the ticket name globs, a spool that is not the
    default, the file that masks what shell commands print."""
    from phiward import claude_settings, hidden, shellmask
    home = pathid.home()
    sp = (lambda xs: _sandbox_paths(list(xs), home))
    _rel, roots = _project_split(cfg, project_dir or os.getcwd())
    # and this writer's own profiles under the home folder, which the committed file leaves out
    mine = _own_logins(home)
    # and the account home's entries (a job's own HOME), which the committed file leaves out even
    # when that home lies below HOME
    every = hidden.paths(None, cfg, session=True)
    mine |= set(every) - set(hidden.paths(None, cfg, session=True, account=False))
    machine = [h for h in dict.fromkeys(every + hidden.profile_logins(dict(os.environ)))
               if h not in cfg.all_roots and (not h.startswith(home.rstrip("/") + "/")
                                              or h in mine)]
    guard = [g for g in config.guard_files() + config.command_paths(cfg) + config.listed_in_home(cfg) if g not in cfg.all_roots]
    globs = hidden.sandbox_ticket_globs()
    spool = config.spool_dir()
    allow = [] if os.path.normpath(spool) == config.default_spool(home) else sp([spool])
    return {
        "hooks": {"PreToolUse": []},
        "permissions": {"deny": permission_rules(
            roots + hidden.for_rules(hidden.for_sandbox(machine, cfg)), home)},
        "sandbox": {"filesystem": {"denyRead": sp(roots) + sp(hidden.for_sandbox(machine, cfg)) + globs,
                                   "denyWrite": _outermost(sp(roots) + sp(guard) + sp(hidden.for_sandbox(machine, cfg))
                                                           + _denied_paths(home)
                                                           + sp(claude_settings.shell_code_paths(home)), home),
                                   "allowWrite": allow}},
        "env": {shellmask.PREFIX: shellmask.launcher_path()},  # a path of this home folder
    }


# variables that choose what the guards read: from an agent tool (no terminal) they are refused,
# since the agent would choose them. The Kerberos variables are not here: a session usually has
# them, and the default ticket places are hidden whatever they say (docs/setup.md, the
# agent-run first setup)
OVERRIDES = ("PHIWARD_CONFIG", "PHIWARD_SPOOL", "XDG_CONFIG_HOME", "XDG_CACHE_HOME")


def agent_override_problem() -> str:
    """Without a terminal (an agent tool runs it), the settings must come from the default
    places: a spool or config the agent names would end up in the sandbox's write places, or
    as the config the guards read. "" when there is nothing to refuse."""
    over = [k for k in OVERRIDES if os.environ.get(k)]
    try:
        tty = sys.stdin.isatty()
    except (AttributeError, ValueError):
        tty = False
    if over and not tty:
        return (f"{', '.join(over)} is set and this is not a terminal; run it in your own "
                "terminal, or without those variables")
    return ""


def _claude_folder_problem(project: str) -> str:
    """The project's `.claude` folder and its settings files must be real, inside the project."""
    base = os.path.realpath(project)
    d = os.path.join(project, ".claude")
    if os.path.islink(d) or (os.path.exists(d) and not os.path.realpath(d).startswith(base + "/")):
        return "the project's .claude folder is a link or leads outside the project"
    for n in ("settings.json", "settings.local.json"):
        if os.path.islink(os.path.join(d, n)):
            return f".claude/{n} is a link"
    return ""


def plugin_state(project: str, home: str) -> "tuple":
    """(effective, level, project_off, project_path): whether the phiward plugin is on, as Claude
    Code reads `enabledPlugins` (the highest level that names it wins), the level that decides,
    whether a project level turns it off, and whether a project level sets `env.PATH` (the
    plugin's hooks run `phiward` by name)."""
    from phiward import claude_settings
    effective, level, off, path = None, "", False, False
    for lvl, _p, data in claude_settings.levels(project, home):
        if not isinstance(data, dict):
            continue
        if lvl.startswith("project") and isinstance(data.get("env"), dict) and "PATH" in data["env"]:
            path = True
        plugins = data.get("enabledPlugins")
        if not isinstance(plugins, dict):
            continue
        for k, v in plugins.items():
            if isinstance(k, str) and k == "phiward@phiward":
                if lvl.startswith("project") and v is False:
                    off = True
                if effective is None:
                    effective, level = v is True, lvl
    return bool(effective), level, off, path


def _env_notes(current: Dict[str, Any], after: Dict[str, Any]) -> List[str]:
    """What the merge changes in the settings' `env` that the operator set."""
    before = current.get("env") if isinstance(current.get("env"), dict) else {}
    why = {"CLAUDE_CODE_SHELL": "the hook reads commands as bash",
           MENTIONS_OFF: "an @-mention becomes a Read the hook sees"}
    return [f"env.{k} was {before[k]!r}; it becomes {after['env'][k]!r} ({why[k]})"
            for k in why if k in before and before[k] != after.get("env", {}).get(k)]


def _network_notes(current: Dict[str, Any], after: Dict[str, Any]) -> List[str]:
    """Each host the merge removes from `sandbox.network.allowedDomains` (the network limit
    keeps exactly the configured ones)."""
    def hosts(data: Dict[str, Any]) -> List[str]:
        sb = data.get("sandbox") if isinstance(data.get("sandbox"), dict) else {}
        net = sb.get("network") if isinstance(sb.get("network"), dict) else {}
        got = net.get("allowedDomains")
        return [h for h in got if isinstance(h, str)] if isinstance(got, list) else []
    keep = set(hosts(after))
    return [f"[network] removed {h} from sandbox.network.allowedDomains (not in [network] "
            "allowed_domains)" for h in dict.fromkeys(hosts(current)) if h not in keep]


# `_write_shown`'s answer when the file is no longer the one the operator was shown: nothing written
CHANGED = 4


class _Dup(ValueError):
    """A JSON object names a key twice: what Claude Code keeps of it is not sure."""


def _no_dup(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise _Dup(k)
        out[k] = v
    return out


def _read(target: str) -> "Tuple[int, str, Dict[str, Any], bool]":
    """(0, the text, the object, a key named twice) of the settings file; a missing file is
    empty. (3, ...) after the refusal is printed: a link, or not a JSON object. A key named twice
    is read as `json` reads it (the last one wins)."""
    from phiward import safeio
    try:
        text = safeio.read_text(target)
        current = json.loads(text) if text.strip() else {}
        if not isinstance(current, dict):
            raise ValueError("not an object")
    except FileNotFoundError:
        return 0, "", {}, False
    except safeio.UnsafeFile as exc:
        print(f"install refused: {target}: {exc}; make it a plain file, then run install again",
              file=sys.stderr)
        return 3, "", {}, False
    except (OSError, ValueError) as exc:
        print(f"install refused: {target} cannot be read as JSON ({type(exc).__name__})",
              file=sys.stderr)
        return 3, "", {}, False
    try:
        json.loads(text, object_pairs_hook=_no_dup) if text.strip() else None
        dup = False
    except _Dup:
        dup = True
    return 0, text, current, dup


def _other_problem(target: str) -> str:
    """Why another profile's settings file cannot be merged (as `_read` refuses it: a link, not
    a plain file, not a JSON object); "" when it can, or is missing."""
    from phiward import safeio
    try:
        text = safeio.read_text(target)
        if text.strip() and not isinstance(json.loads(text), dict):
            return "it is not a JSON object"
    except FileNotFoundError:
        return ""
    except safeio.UnsafeFile as exc:
        return f"{exc}; make it a plain file"
    except (OSError, ValueError) as exc:
        return f"it cannot be read as JSON ({type(exc).__name__})"
    return ""


def _temporary(folder: str) -> bool:
    """Whether `folder` is right inside a temporary folder (`mktemp -d`): a profile a script
    makes for one run, whose settings are not written."""
    import tempfile
    temps = {os.path.realpath(t) for t in (tempfile.gettempdir(), "/tmp", "/var/tmp",
                                          os.environ.get("TMPDIR", "")) if t.startswith("/")}
    return any(os.path.realpath(os.path.dirname(f)) in temps
               for f in (os.path.normpath(folder), os.path.realpath(folder)))


def _other_targets(target: str, confs: List[str]) -> List[str]:
    """The settings files of the other Claude Code profiles (`confs`: ~/.claude, then each
    recorded folder) that get the same wiring: each folder that exists and that only you can
    write, not one right inside a temporary folder. A skipped folder, or a settings file that
    is a link or not JSON, is named."""
    out: List[str] = []
    seen = {os.path.realpath(target)}
    temporary = 0
    for c in confs:
        t = os.path.join(c, "settings.json")
        try:
            if not os.path.isdir(c) or os.path.realpath(t) in seen:
                continue
            seen.add(os.path.realpath(t))
            if c != confs[0] and _temporary(c):
                temporary += 1
                continue
            st = os.stat(c)
        except OSError:
            continue  # gone meanwhile
        why = ("the folder is not one only you can write"
               if st.st_uid != os.getuid() or st.st_mode & 0o022 else
               # recorded by its real path: one that became a link is not written through
               "the folder is a link now" if os.path.islink(c) and c != confs[0] else
               # the default folder of another HOME (a job's own): its wiring names that
               # HOME's files, which only an install with that HOME knows
               f"it may be the ~/.claude of another HOME: run install with HOME="
               f"{os.path.dirname(c)}, or with CLAUDE_CONFIG_DIR={c} if you use it so"
               if c != confs[0] and os.path.basename(c) == ".claude" else
               _other_problem(t))
        if why:
            # the wiring names every protected path: never into a folder another can write;
            # and a profile's own file problem does not stop this one's install
            print(f"install: not written: {t}: {why}. Fix it, or if you no longer use that "
                  "profile, remove its line from ~/.phiward/claude-config-dirs; then run "
                  "install again.", file=sys.stderr)
            continue
        out.append(t)
    if temporary:
        print(f"install: not written: the settings of {temporary} profile(s) right inside a "
              "temporary folder (a script's one run).", file=sys.stderr)
    return out


def _diff(target: str, before_text: str, after_text: str) -> List[str]:
    return list(difflib.unified_diff(before_text.splitlines(True), after_text.splitlines(True),
                                     fromfile=f"{target} (now)", tofile=f"{target} (new)"))


def _text(data: Dict[str, Any]) -> str:
    return json.dumps(data, indent=2) + "\n"


_MISSING = object()


def _canon(x: Any) -> str:
    return json.dumps(x, sort_keys=True)


def changes(current: Any, after: Any, path: Tuple[str, ...] = ()) -> List[Tuple[Tuple[str, ...], str, Any]]:
    """Every change from `current` to `after`, walked generically: (path, op, value). An object
    is walked key by key; a list item added ("+") or removed ("-") is one change, matched by its
    canonical JSON (a count: the same item twice is two); any other difference is one "~" (the
    new value, or `_MISSING` when the key goes)."""
    a_obj = isinstance(current, dict) or current is _MISSING
    b_obj = isinstance(after, dict) or after is _MISSING
    if (isinstance(current, dict) or isinstance(after, dict)) and a_obj and b_obj:
        a = current if isinstance(current, dict) else {}
        b = after if isinstance(after, dict) else {}
        out: List[Tuple[Tuple[str, ...], str, Any]] = []
        for k in dict.fromkeys(list(a) + list(b)):
            x, y = a.get(k, _MISSING), b.get(k, _MISSING)
            out += ([(path + (k,), "~", y)] if _empty_gone(x, y) else
                    changes(x, y, path + (k,)))
        return out
    a_list = isinstance(current, list) or current is _MISSING
    b_list = isinstance(after, list) or after is _MISSING
    if (isinstance(current, list) or isinstance(after, list)) and a_list and b_list:
        a_items = current if isinstance(current, list) else []
        b_items = after if isinstance(after, list) else []
        left = [_canon(x) for x in a_items]
        out = []
        for x in b_items:
            c = _canon(x)
            if c in left:
                left.remove(c)
            else:
                out.append((path, "+", x))
        out += [(path, "-", json.loads(c)) for c in left]
        if not out and [_canon(x) for x in a_items] != [_canon(x) for x in b_items]:
            out.append((path, "~", after))  # the same items in another order
        return out
    if current is _MISSING and after is _MISSING:
        return []
    if current is not _MISSING and after is not _MISSING and _canon(current) == _canon(after):
        return []
    return [(path, "~", after)]


def _empty_gone(current: Any, after: Any) -> bool:
    """A key whose value is an empty list or object, added or removed: the walk above sees no
    item in it, so it is one "~" change of its own."""
    one = current if after is _MISSING else after if current is _MISSING else None
    return isinstance(one, (list, dict)) and not one


# the sandbox switches the wiring sets, as the screen names them
_SWITCHES = {("sandbox", "enabled"), ("sandbox", "failIfUnavailable"),
             ("sandbox", "allowUnsandboxedCommands"), ("sandbox", "network", "strictAllowlist")}


def _list_kind(path: Tuple[str, ...]) -> str:
    """The screen line of a list the wiring adds to or removes from; "" for any other path."""
    if len(path) == 2 and path[0] == "hooks":
        return "hooks"
    if path == ("permissions", "deny"):
        return "deny"
    if len(path) == 3 and path[:2] == ("sandbox", "filesystem"):
        return "paths"
    if path == ("sandbox", "excludedCommands"):
        return "excluded"
    if path == ("sandbox", "network", "allowedDomains"):
        return "hosts"
    return ""


def claim(change: Tuple[Tuple[str, ...], str, Any]) -> str:
    """The line of the screen that names `change`; "" when no line does (the screen then shows
    the full diff: fail-closed)."""
    path, op, v = change
    kind = _list_kind(path)
    # an item added or removed; or the list itself, empty, added or removed (`_empty_gone`).
    # Excluded commands only go: the wiring never adds one
    if kind and (op in "+-" or (op == "~" and (v == [] or v is _MISSING))):
        return "" if kind == "excluded" and (op == "+" or v == []) else kind
    if len(path) == 2 and path[0] == "permissions" and path[1] != "deny" and op == "~":
        return "permissions"
    if path in _SWITCHES and op == "~":
        return "sandbox"
    if len(path) == 2 and path[0] == "env" and op == "~":
        return "env"
    return {(GIT_INFO,): "git", (BANG_REPLY,): "bang"}.get(path, "") if op == "~" else ""


def _on(v: Any) -> str:
    return "gone" if v is _MISSING else "on" if v is True else "off" if v is False else repr(v)


def summary(current: Dict[str, Any], after: Dict[str, Any]) -> Optional[List[str]]:
    """What the merge changes, in a few lines ("+" added, "-" removed, "~" changed). None when a
    change is one no line names: the caller shows the full diff."""
    got: Dict[str, List[Tuple[Tuple[str, ...], str, Any]]] = {}
    for c in changes(current, after):
        key = claim(c)
        if not key:
            return None
        got.setdefault(key, []).append(c)
    lines: List[str] = []

    def counted(key: str, one: str, many: str, by: int = 0) -> None:
        for op in "+-":
            cs = [c for c in got.get(key, []) if c[1] == op]
            if cs:
                names = list(dict.fromkeys(c[0][by] for c in cs)) if by else []
                lines.append(f"{op} {len(cs)} {one if len(cs) == 1 else many}"
                             + (f" ({', '.join(names)})" if names else ""))
    counted("hooks", "hook", "hooks", by=1)
    counted("deny", "deny rule", "deny rules")
    counted("paths", "sandbox path", "sandbox paths", by=2)
    counted("excluded", "sandbox.excludedCommands entry", "sandbox.excludedCommands entries")
    counted("hosts", "network host", "network hosts")
    for key in ("hooks", "deny", "paths", "excluded", "hosts"):
        for c in got.get(key, []):
            if c[1] != "~":
                continue
            if key == "hosts" and c[2] == []:
                lines.append("~ network: no host allowed (sandbox.network.allowedDomains is empty)")
            else:
                lines.append(("+ " if c[2] == [] else "- ") + ".".join(c[0]) + " (an empty list)")
    if got.get("sandbox"):
        lines.append("~ sandbox: " + ", ".join(f"{'.'.join(c[0][1:])} {_on(c[2])}"
                                               for c in got["sandbox"]))
    if got.get("permissions"):
        lines.append("~ permissions: " + ", ".join(f"{c[0][1]} {_on(c[2])}"
                                                   for c in got["permissions"]))
    if got.get("git"):
        lines.append(f"~ {GIT_INFO} off: Claude Code sends no git status at the start")
    if got.get("bang"):
        lines.append(f"~ {BANG_REPLY} off: after a `!` command of yours, Claude waits for your prompt")
    if got.get("env"):
        lines.append("~ env: " + ", ".join(c[0][1] + (" removed" if c[2] is _MISSING else " set")
                                           for c in got["env"]))
    return lines


def _at(data: Any, path: Tuple[str, ...]) -> Any:
    for k in path:
        if not isinstance(data, dict) or k not in data:
            return _MISSING
        data = data[k]
    return data


def _own_notes(current: Dict[str, Any], after: Dict[str, Any]) -> List[str]:
    """Each value the operator set that the merge replaces or removes (a "~" change of a key the
    file had), but those `_env_notes` names with its reason."""
    told = {("env", "CLAUDE_CODE_SHELL"), ("env", MENTIONS_OFF)}
    out = []
    for path, op, new in changes(current, after):
        old = _at(current, path)
        if op != "~" or old is _MISSING or path in told:
            continue
        name = ".".join(path)
        out.append(f"your {name} was {json.dumps(old)}; it is removed" if new is _MISSING else
                   f"your {name} was {json.dumps(old)}; it becomes {json.dumps(new)}")
    return out


class Prepared:
    """What `--write` would write, after every check: the targets (path, want), the notes, and
    the notes the screen keeps (the protected patterns left out). Nothing is written yet."""

    def __init__(self, targets: List[Tuple[str, Dict[str, Any]]], notes: List[str],
                 project: bool, kept: List[str]):
        self.targets, self.notes, self.project, self.kept = targets, notes, project, kept


class Preview:
    """The user target as the wiring would change it: the text it was read with (`_write_shown`
    writes only while the file still holds it), the summary lines (None: the full diff is shown
    instead), the notes of the operator's own values it overwrites, and the full diff."""

    def __init__(self, target: str, want: Dict[str, Any], before_text: str,
                 lines: Optional[List[str]], warn: List[str], diff: List[str], notes: List[str],
                 others: Optional[List[str]] = None):
        self.target, self.want, self.before_text = target, want, before_text
        self.lines, self.warn, self.diff, self.notes = lines, warn, diff, notes
        self.unchanged = not diff
        # the settings of the other Claude Code profiles: the same wiring, with the same yes
        self.others = others or []
        self.others_text: Dict[str, str] = {}  # what each of them held when it was shown


def preview(p: Prepared) -> "Preview | int":
    """The first target of `p` as it would change; the refusal's code when it cannot be read."""
    target, want = p.targets[0]
    code, before_text, current, dup = _read(target)
    if code:
        return code
    after = merge(current, want)
    after_text = _text(after)
    same = after_text == before_text or after == current
    warn = _env_notes(current, after) + _own_notes(current, after) + _network_notes(current, after)
    diff = [] if same else _diff(target, before_text, after_text)
    lines = None if dup else summary(current, after)
    if diff and not lines:
        lines = None  # a change with no line: the full diff (fail-closed)
    # the other profiles' files: their notes on the screen, their diffs in the full diff, so
    # the yes covers what is written there too
    others: List[str] = []
    shown: Dict[str, str] = {}
    for t, w in ([] if p.project else p.targets[1:]):
        c, bt, cur, _d = _read(t)
        aft = None if c else _merged(t, cur, w)
        if aft is None:  # changed since prepare looked, or cannot be merged: named, skipped
            continue
        warn += [f"{t}: {n}" for n in _env_notes(cur, aft) + _own_notes(cur, aft)
                 + _network_notes(cur, aft)]
        if aft != cur:
            diff += _diff(t, bt, _text(aft))
        others.append(t)
        shown[t] = bt
    pv = Preview(target, want, before_text, lines, warn + p.kept, diff,
                 [n for n in p.notes if n not in p.kept], others)
    pv.unchanged = same  # of the first file: the others are written by write_others
    pv.others_text = shown
    return pv


def write_others(pv: Preview) -> int:
    """setup, after the yes for `pv`: merge the same wiring into the other profiles' settings
    (`Preview.others`), each only while it holds what was shown."""
    code = 0
    for t in pv.others:
        c, before_text, current, _dup = _read(t)
        if not c and before_text != pv.others_text.get(t):
            print(f"install: {t} changed after it was shown; not written. Run "
                  "`(cd ~ && phiward install claude --user --write)` for that profile.")
            continue
        after = (_merged(t, current, pv.want) if not c else current)
        if after is None:
            c = 3
        elif not c and after != current:
            c = _put(t, before_text, _text(after))
        elif not c:
            _write_files(t, after)
        if c:
            print(f"install: {t} was not written; run "
                  "`(cd ~ && phiward install claude --user --write)` to write it.")
        code = code or c
    return code


def _merged(target: str, current: Dict[str, Any],
            want: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """`merge(current, want)`, or None after the refusal is printed: a settings object whose
    parts have another shape than Claude Code's (`"hooks": []`) cannot take the wiring."""
    try:
        return merge(current, want)
    except (AttributeError, TypeError, KeyError, IndexError) as exc:
        print(f"install: not written: {target}: its settings have a part of another shape than "
              f"Claude Code's ({type(exc).__name__}). Fix it, then run install again.",
              file=sys.stderr)
        return None


def _write_shown(target: str, want: Dict[str, Any], before_text: str) -> int:
    """Merge `want` into `target`, only while the file still holds `before_text`, the text the
    operator was shown (else CHANGED, nothing written). Read and written never through a link (a
    project's `.claude` folder is one the agent can write): the target is read only as a regular
    file, and the backup and the target are written through fresh names (`safeio.write_new`)."""
    code, now_text, current, _dup = _read(target)
    if code:
        return code
    if now_text != before_text:
        print(f"install: {target} changed after it was shown; nothing was written.")
        return CHANGED
    after = _merged(target, current, want)
    return 3 if after is None else _put(target, before_text, _text(after))


# what only phiward's wiring holds, in any release's form: a hook that runs phiward, and its own
# folders in the sandbox's lists and the deny rules
_OWN_HOOK = re.compile(r"(?:phiward|agent-guards) (?:hook|session-note|prompt-scan) claude")
_OWN_PLACE = re.compile(r"/\.(?:phiward|phiward-spool|agent-guards)(?:[/)]|$)")


def _holds_wiring(data: Dict[str, Any]) -> bool:
    """Whether a settings object holds any part of phiward's wiring. An allow rule or a plugin
    that names phiward is the user's own, and does not count."""
    def items(x: Any) -> List[Any]:
        return x if isinstance(x, list) else []

    def part(x: Any, key: str) -> Any:
        return x.get(key) if isinstance(x, dict) else None
    hooks, fs = data.get("hooks"), part(data.get("sandbox"), "filesystem")
    places = [p for v in (fs.values() if isinstance(fs, dict) else []) for p in items(v)]
    places += items(part(data.get("permissions"), "deny"))
    return any(isinstance(h, dict) and _OWN_HOOK.search(_entry_text(h))
               for groups in (hooks.values() if isinstance(hooks, dict) else [])
               for g in items(groups) for h in items(part(g, "hooks"))) or \
        any(isinstance(p, str) and _OWN_PLACE.search(p) for p in places)


def _keep_original(target: str, before_text: str) -> str:
    """Keep the user's settings from before phiward in `<target>.phiward.bak`: `before_text`
    when it holds no phiward entries, never a file phiward already wrote. An older backup that
    may be the user's too moves to `.phiward.bak.1` (or the next free number). What to say."""
    from phiward import safeio
    bak = target + ".phiward.bak"
    name = os.path.basename(bak)
    there = os.path.lexists(bak)
    text, wired = "", None  # None: cannot be read as settings
    if there:
        try:
            text = safeio.read_text(bak)
            data = json.loads(text)
            wired = _holds_wiring(data) if isinstance(data, dict) else None
        except (safeio.UnsafeFile, OSError, ValueError, RecursionError):
            pass
    if before_text and not _holds_wiring(json.loads(before_text) if before_text.strip() else {}):
        moved = ""
        if there and not wired and text != before_text:
            n = 1
            while os.path.lexists(f"{bak}.{n}"):
                n += 1
            os.rename(bak, f"{bak}.{n}")
            moved = f"; the older backup is now {name}.{n}"
        safeio.write_new(bak, before_text, mode=0o600)
        return f" (backup: {name}, the file from before phiward{moved})"
    if not there:
        return " (no backup: the file already held phiward entries)" if before_text else ""
    if wired is None:
        return f" (the existing backup, {name}, was left as it is; it cannot be read as settings)"
    if wired:
        return (f" (the existing backup, {name}, was left as it is; it holds phiward entries, so "
                "it is not the file from before phiward)")
    return f" (kept the existing backup, {name}, which holds no phiward entries)"


def _put(target: str, before_text: str, after_text: str) -> int:
    """Write `after_text` to `target`, only while it still holds `before_text`, the text it was
    read with (else CHANGED: another program's edit since is kept); the user's file from before
    phiward stays as its backup (`_keep_original`)."""
    from phiward import safeio
    os.makedirs(os.path.dirname(target), exist_ok=True)
    try:
        seen = before_text.encode("utf-8") if before_text else safeio.snapshot(target)
        # read as empty or missing: still so, else another program wrote it; a stale read
        # leaves the backup as it is
        if seen and (not before_text or safeio.snapshot(target) != seen):
            raise safeio.Changed(f"{target} changed since it was read")
        _write_files(target, json.loads(after_text))  # first: a setting that names a missing file stops the shell
        said = _keep_original(target, before_text)
        # a private file stays private: its own bits, never more than 0644
        mode = stat.S_IMODE(os.lstat(target).st_mode) & 0o644 if seen is not None else 0o644
        safeio.replace_checked(target, seen, after_text, mode=mode)
    except safeio.Changed:
        print(f"install: {target} changed after it was read; nothing was written. Run install "
              "again to see its changes.", file=sys.stderr)
        return CHANGED
    except OSError as exc:
        print(f"install refused: {target} cannot be written ({exc})", file=sys.stderr)
        return 3
    print(f"install: wrote {target}{said}")
    return 0


def _write_files(target: str, settings: Dict[str, Any]) -> None:
    """Write what these settings (the file `target`) need beside them: the file that masks what
    shell commands print, when they name it, and the plugin that masks error replies. Without the
    plugin all else works, so one that cannot be written is said and stops nothing."""
    from phiward import replymod, shellmask
    if (settings.get("env") or {}).get(shellmask.PREFIX) == shellmask.launcher_path():
        shellmask.write_launcher()
    try:
        replymod.write(os.path.dirname(target), settings)
    except OSError as exc:
        print(f"install: the error replies of MCP servers are not masked: phiward's small plugin "
              f"cannot be written ({exc})", file=sys.stderr)


def _write(target: str, want: Dict[str, Any], notes: List[str], argv: List[str]) -> int:
    """`install --write` by hand: the full diff and the notes, then the question (or --yes)."""
    code, before_text, current, _dup = _read(target)
    if code:
        return code
    after = _merged(target, current, want)
    if after is None:
        return 3
    after_text = _text(after)
    if after_text == before_text or after == current:
        _write_files(target, after)
        print(f"{target} already has the phiward wiring.")
        return 0
    notes = notes + _env_notes(current, after) + _network_notes(current, after)
    sys.stdout.writelines(_diff(target, before_text, after_text))
    for n in notes:
        print(f"Note: {n}")
    if "--yes" not in argv:
        if not sys.stdin.isatty():
            print("install: not written. Run it on a terminal to answer, or add --yes.")
            return 1
        answer = input(f"Write these changes to {target}? [y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            print("install: not written.")
            return 1
    return _put(target, before_text, after_text)


def after_write(project: bool) -> int:
    """What a user wiring's write does next: the `--settings` file, phiward's own files made
    writable by you alone, and the folders the sandbox now protects (made now, so bubblewrap
    covers them from the first session on: it protects only paths that exist)."""
    if project:
        return 0
    code = _write_launch_settings()
    if code == 0:
        fix_own_modes()
        config.make_state_dirs(pathid.home())
        from phiward import hidden
        try:
            # the folder this wiring went to, for the gateway (hidden.recorded)
            hidden.record_config_dir(dict(os.environ))
        except hidden.RecordError as exc:
            print(f"install: {exc}", file=sys.stderr)
            return 1
    return code


# the one patterns note that leaves nothing out of the sandbox (setup's screen keeps the others)
PATTERNS_IN_FULL = ("Protected patterns are added to denyRead and denyWrite (with /** for what is "
                    "inside).")


def _patterns_note(project: bool, version: Optional[Tuple[int, int, int]]) -> str:
    """What the wiring does with the protected patterns, and why."""
    from phiward import claude_settings
    need = claude_settings.version_text(claude_settings.VERSION_PATTERNS)
    if project:
        return ("Protected patterns go to the sandbox only from `install claude --user`; until "
                "then the hook's text check for shell commands is best effort for them.")
    if not version or version < claude_settings.VERSION_PATTERNS:
        return (f"Protected patterns are not added to the sandbox: that needs Claude Code {need} "
                "or newer (`claude --version` gave none or older). Until then the hook's text "
                "check for shell commands is best effort for them.")
    if sys.platform != "darwin":
        return ("Protected patterns are added to denyRead only: on this system the sandbox cannot "
                "deny writes to a wildcard path, and a match made while a command runs is "
                "readable in it, so the shell does not count as confined and the hook refuses "
                "shell commands; protect plain folders (roots) instead, or use `phiward run`.")
    return PATTERNS_IN_FULL


def _read_blocking(version: Optional[Tuple[int, int, int]]) -> Dict[str, bool]:
    """The read-blocking permission settings this Claude Code knows."""
    from phiward import claude_settings
    out: Dict[str, bool] = {}
    if version and version >= claude_settings.VERSION_BLOCK_READS:
        out["blockReadsOutsideWorkingDirectories"] = True
    if version and version >= claude_settings.VERSION_DENY_PROMPTS:
        out["denyInsteadOfPrompting"] = True
    return out


USAGE = ("usage: phiward install claude [--user|--project] [--no-hooks] "
         "[--block-outside-reads] [--write [--yes]]\n"
         "       phiward install claude --json")
HELP = USAGE + """

Options:
  --user       the user settings, ~/.claude/settings.json (the default), or the one in
               $CLAUDE_CONFIG_DIR; also those of each Claude Code config folder phiward
               recorded (~/.phiward/claude-config-dirs) and of ~/.claude, when they exist
               and only you can write them (not one right inside a temporary folder, which
               it counts, nor another folder named .claude: run install with that HOME,
               or with CLAUDE_CONFIG_DIR set to it); it names a folder it skips, and a
               settings file that is a link or not JSON
  --project    the project settings: .claude/settings.json for what every contributor
               shares, and .claude/settings.local.json for this machine's own entries
  --no-hooks   write only the sandbox and permission settings, not the hooks (the hooks
               then come from your user wiring or the plugin)
  --block-outside-reads
               with --user: set permissions.blockReadsOutsideWorkingDirectories (Claude Code
               2.1.257 or newer: Read, Grep and Glob refuse paths outside the working folders)
               and permissions.denyInsteadOfPrompting (2.1.319 or newer: a call that would
               wait on a prompt is refused). Defence in depth around the project
  --write      merge the wiring into the settings file, show the difference, and write it
               after a yes on a terminal. The file from before phiward is kept as
               .phiward.bak; a later install does not replace it with a wired file. It also
               writes a small Claude Code plugin beside the settings file
               (skills/phiward-errors), which masks the error replies of MCP servers
  --yes        with --write: write without the question
  --json       print the user wiring as one JSON object and change nothing: for an Agent SDK
               app (its `settings` option) or `claude -p --settings FILE`, so the session is
               guarded even when it loads no settings file (docs/unattended.md)
  -h, --help   show this help

Build the Claude Code wiring from the phiward config: the hooks that run before each tool
call and before each prompt is sent, and the sandbox and permission settings that keep protected data out of the shell.
Without --write it prints the wiring and changes nothing; printing (and --json) runs only in
your own terminal, because the wiring names every protected path. It adds entries and turns on what
the guard needs. It removes only old entries that phiward itself wrote. Without a terminal, --write refuses when PHIWARD_CONFIG, PHIWARD_SPOOL,
XDG_CONFIG_HOME or XDG_CACHE_HOME is set.

On Linux, --write first checks this machine: can the bubblewrap Claude Code's sandbox runs hide
a socket? When it cannot, every shell command of a session would fail, so install writes
nothing and names the step for this machine: on x86_64, `phiward setup` (it offers
~/claude-env, a minute or two); on aarch64, and where Claude Code 2.1.346 or newer finds an old
system bubblewrap (it runs that one, whatever is on PATH), `phiward setup` (it offers `[shell] old_bubblewrap`),
`phiward run --remote` from your laptop, or the admins' `dnf update bubblewrap`; elsewhere
`phiward run --remote` or the admins' update. With `[shell] old_bubblewrap` in your user config
(x86_64 and aarch64) it writes anyway. When the check cannot tell, it writes and
says what to do.
"""

# install's refusal where the bubblewrap cannot hide a socket; and where ~/claude-env is made but
# this shell's PATH does not have it yet
SETUP_STEP = ("run `phiward setup` in your own terminal: it offers ~/claude-env with a "
              "bubblewrap that hides a socket (a minute or two)")
# aarch64: setup makes no ~/claude-env there (x86_64 only), and old_bubblewrap counts there (it
# counts on x86_64 and aarch64: hidden.sockets_blocked). Also where Claude Code runs the system's
# bubblewrap, which ~/claude-env does not change (machine.NO_STEP_ARM)
ARM_STEP = ("run `phiward setup` in your own terminal: it offers [shell] old_bubblewrap, the last "
            "resort. Or run the agent on your laptop and use `phiward run --remote`, or ask the "
            "admins to run `dnf update bubblewrap`")
OTHER_STEP = ("run the agent on your laptop and use `phiward run --remote`, or ask the admins to "
              "run `dnf update bubblewrap`")


def _refusal_step() -> str:
    """The step of install's refusal on this machine's arch (`hidden._platform`)."""
    from phiward import hidden
    arch = hidden.arch()
    return SETUP_STEP if arch == "x86_64" else ARM_STEP if arch == "aarch64" else OTHER_STEP
NEW_SHELL_STEP = ("~/claude-env is made, but this shell's PATH does not have "
                  "~/claude-env/sandbox-bin: run `exec $SHELL -l`, then this install again")


def machine_check(cfg: config.Config, project: str, home: str) -> int:
    """Linux, before `--write`: 2 (said why, with its step) when Mode A's probe says the
    bubblewrap here cannot hide a socket and `[shell] old_bubblewrap` does not count; else 0,
    with a note when the probe has no yes. The answer decides only this refusal: no list reads
    it (`wiring` is the same whatever it says)."""
    from phiward import hidden, machine
    row = machine.mode_a(project, home)
    if row is None or row.answer == "yes":
        return 0
    if row.answer == "no" and machine.is_no_step(row.step):
        if hidden.old_bubblewrap(cfg):
            print("Note: the bubblewrap here cannot hide a socket; [shell] old_bubblewrap is on, "
                  "so the sockets are not in the sandbox's lists (phiward doctor says what that "
                  "means)", file=sys.stderr)
            return 0
        sb = os.path.join(home, "claude-env", "sandbox-bin")
        on_path = [os.path.normpath(d) for d in os.environ.get("PATH", "").split(":") if d]
        step = NEW_SHELL_STEP if (os.path.isfile(os.path.join(sb, "bwrap"))
                                  and os.path.normpath(sb) not in on_path) else _refusal_step()
        if row.step == machine.NO_STEP_ARM:  # the bwrap in ~/claude-env would not run
            step = ARM_STEP
        print(f"install refused: {row.text}: wired, every shell command of a Claude Code session "
              f"would fail. Next: {step}. Nothing was written.", file=sys.stderr)
        return 2
    print(f"Note: {machine.line(row)}.", file=sys.stderr)
    return 0


def main(argv: List[str]) -> int:
    if "-h" in argv or "--help" in argv:  # also after `claude`: help prints no wiring
        print(HELP, end="")
        return 0
    p = prepare(argv)
    if not isinstance(p, Prepared):
        return p
    if "--write" not in argv:
        for t, w in p.targets:
            print(f"// Merge this into {t}")
            for n in p.notes:
                print(f"// {n}")
            print(json.dumps(w, indent=2))
        return 0
    (t0, w0), others = p.targets[0], p.targets[1:]
    code = _write(t0, w0, p.notes, argv)
    for t, w in ([] if code else others):
        # another profile's file: declined or not writable, it does not stop this one's install
        code_other = _write(t, w, p.notes, argv)
        if code_other and not p.project:
            print(f"install: {t} was not written; run install again to write it.")
        if p.project:
            code = code or code_other
    return code or after_write(p.project)


def prepare(argv: List[str]) -> "Prepared | int":
    """Every check and the wiring `argv` asks for, with nothing written to a settings file (with
    --write, the folder of `claude` is fixed first: `claude_folder_lines`). The code to exit with
    when it stops (a refusal, printed; --json printed), else what to write."""
    if argv[:1] != ["claude"]:
        print(f"install: phiward wires Claude Code only (`claude`), not {argv[0]!r}: "
              "`(cd ~ && phiward install claude --user --write)`" if argv else
              "install: name the tool: `(cd ~ && phiward install claude --user --write)`",
              file=sys.stderr)
        print(USAGE, file=sys.stderr)
        return 2
    cwd = os.getcwd()
    why = agent_override_problem() if "--write" in argv else ""  # printing changes nothing
    if why:
        print(f"install refused: {why}", file=sys.stderr)
        return 2
    # the user wiring is for every session: from the user config only, never from the repo
    # config of the folder it happens to run in (its roots would land in the user settings)
    cfg = config.load(cwd if "--project" in argv else "/")
    if cfg.problem:
        print(f"install refused: the phiward config cannot be used: {cfg.problem}",
              file=sys.stderr)
        return 3
    why = config.spool_problem(cfg)  # the sandbox's allowWrite would hold it: as launch checks it
    if why:
        from phiward import wholetool  # it imports this module
        print("install refused: " + wholetool.SPOOL_STEP.format(config.spool_dir(), why),
              file=sys.stderr)
        return 2
    if "--write" not in argv and not sys.stdin.isatty():
        # the wiring names every protected root: printed, it is for the operator's own eyes
        print("install refused: printing the wiring shows your protected paths, so it runs "
              "only in your own terminal (or use --write, which writes it without printing it "
              "here)", file=sys.stderr)
        return 2
    if not cfg.has_protected_paths and not UNDER_SETUP:  # setup says it in its config step
        print("Note: no protected paths are configured; the guards will do nothing yet.",
              file=sys.stderr)
    home = pathid.home()
    project = "--project" in argv
    from phiward import claude_settings
    # the user settings where Claude Code reads them (CLAUDE_CONFIG_DIR too), as doctor does
    target = (os.path.join(cwd, ".claude", "settings.json") if project else
              os.path.join(claude_settings.user_dir(home), "settings.json"))
    if "--write" in argv and not project:
        # before the version is read: the fix may make the folder of `claude` one phiward reads
        for line in claude_folder_lines():
            print(f"install: {line}")
    version = claude_settings.claude_version()
    block_reads = "--block-outside-reads" in argv
    if block_reads and (project or not _read_blocking(version)):
        print("install refused: --block-outside-reads is for the user wiring, with Claude Code "
              f"{claude_settings.version_text(claude_settings.VERSION_BLOCK_READS)} or newer "
              "(`claude --version` gave none or older)", file=sys.stderr)
        return 2
    from phiward import replymod
    want = wiring(cfg, project, cwd, version, block_reads)
    if block_reads and "denyInsteadOfPrompting" not in want["permissions"]:
        print("Note: permissions.denyInsteadOfPrompting needs Claude Code "
              f"{claude_settings.version_text(claude_settings.VERSION_DENY_PROMPTS)}; run this again "
              "after you update it.", file=sys.stderr)
    notes = [
        "Claude Code 2.1.295 or newer is needed for onFailure.",
        "The UserPromptSubmit entry checks each prompt before it is sent: a prompt that holds a "
        "match of your packs or [sanitize] patterns, or a path below a protected root, is not "
        "sent. Other prompt hooks run beside it (doctor warns).",
        "Strong form: put the same settings in managed settings. A repository can set "
        "\"disableAllHooks\": true, or add sandbox.excludedCommands, unless managed settings "
        "set allowUnsandboxedCommands to false.",
        f"--write also puts a small plugin beside the settings file, skills/{replymod.NAME}: it masks the "
        "error replies of MCP servers, which no hook of a settings file can change.",
    ]
    notes.append("sandbox.excludedCommands must be empty, and sandbox.network.allowAllUnixSockets "
                 "off and allowUnixSockets empty, for the shell to count as confined (with an "
                 "excludedCommands entry, the hook checks the text of every shell command).")
    notes.append("Start the broker outside the agent (`phiward broker` in a terminal, or once "
                 "`(cd ~ && phiward broker --service --write)` for every login): it runs the "
                 "gateway commands, with the grants of your user config.")
    if "network" in want["sandbox"]:
        n = len(cfg.allowed_domains)
        notes.append(f"[network] limit: shell commands reach only the {n} host(s) of [network] "
                     "allowed_domains (sandbox.network.strictAllowlist; no host when the list is "
                     "empty): install replaces sandbox.network.allowedDomains with that list. "
                     "WebFetch(domain:...) allow rules at any level add hosts (doctor warns). "
                     "WebFetch and MCP servers are not limited by it.")
    elif cfg.network_limit and project:
        notes.append("[network] limit is written only by `install claude --user`: Claude Code "
                     "ignores it in a project's settings.")
    kept: List[str] = []
    if cfg.patterns:
        notes.append(_patterns_note(project, version))
        if notes[-1] != PATTERNS_IN_FULL:
            kept.append(notes[-1])  # left out of the sandbox, in part or in full
    if "--no-hooks" in argv:
        # only when the operator says so: a project file can turn a plugin off, so the user
        # wiring keeps its own full-path hooks unless told otherwise
        want["hooks"] = {"PreToolUse": []}
        notes.append("--no-hooks: only the sandbox and permission settings are written here; "
                     "the hooks (also the prompt check) must come from your user wiring or the "
                     "plugin.")
    if project:
        why = _claude_folder_problem(cwd)
        if why:
            print(f"install refused: {why}", file=sys.stderr)
            return 2
    missing = [t for t in CLEAN_TOOLS if not os.access(t, os.X_OK)]
    if missing and ("--json" in argv or "--write" in argv):
        print("install refused: the hooks clear the Python and loader variables with "
              + " and ".join(missing) + ", which this system does not have", file=sys.stderr)
        return 2
    if "--json" in argv:
        if project or "--write" in argv or "--no-hooks" in argv:
            print("install refused: --json prints the user wiring only (no --project, --write "
                  "or --no-hooks)", file=sys.stderr)
            return 2
        print(json.dumps(want, indent=2))
        return 0
    if "--write" in argv and not project and os.environ.get("PHIWARD_DEV") != "1":
        why = _isolated_import_problem()
        if why:
            print(f"install refused: {why}", file=sys.stderr)
            return 2
    if "--write" in argv and sys.platform.startswith("linux"):
        code = machine_check(cfg, cwd if project else "", home)
        if code:
            return code
    targets = [(target, want)]
    if not project:
        # every Claude Code profile phiward knows gets the same wiring: each session hides the
        # token file of every recorded folder (hidden.credentials), so a profile whose settings
        # lack one would have its shell refused as not confined. The record after_write adds
        # this folder to: one that cannot be read refuses now, before a settings file is
        # written (also with no CLAUDE_CONFIG_DIR set); printing writes nothing, so it prints
        # this profile's wiring
        from phiward import hidden
        try:
            confs = [os.path.join(home, ".claude")] + hidden.recorded(dict(os.environ))
        except hidden.RecordError as exc:
            if "--write" in argv:
                print(f"install refused: {exc}. No settings file was written.", file=sys.stderr)
                return 3
            confs = []
        targets += [(t, want) for t in _other_targets(target, confs)]
    if project:
        # this machine's entries go to the personal file, which is not committed
        targets.append((os.path.join(cwd, ".claude", "settings.local.json"), local_wiring(cfg, cwd)))
    return Prepared(targets, notes, project, kept)
