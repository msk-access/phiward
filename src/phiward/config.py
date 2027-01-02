"""Layered configuration: the user's file, then the repository's, combined tighten-only.

- User config (never committed): `$PHIWARD_CONFIG`, else
  `$XDG_CONFIG_HOME/phiward/config.toml`, else `~/.config/phiward/config.toml`.
- Repo config (committed): the first `.phiward.toml` found from the working folder upward.

One source of authority: the agent can write a repo file, and it
chooses the working folder of a gateway request. So a repo file may only add protection: it can
add protected roots and patterns (never writable by the gateway), built-in packs and protected
branches, make `unresolved` stricter, and lower `inventory_limit`. Everything that widens or
changes the gateway (copy remotes, sanitize rules, names files, pack files, the grants
`[broker] write_to` and `net`) comes from the user's file only. A repo file that sets such a key
is not an error; the key is ignored, and `ignored` lists it (doctor shows it).

Grants: nothing asks the operator at run time. `[broker] write_to`
lists the only folders a `--write-to` may name; each must be a real folder (an entry reached
through a link is skipped, so whoever can change the link cannot choose the place);
`[broker] net = true` lets `--net` through. A `write_to` folder that is `/`, the home folder or
above it, a dot-folder in it, above or inside a protected path, or holds or is inside an
phiward folder is a problem; one that does not exist yet is skipped (doctor counts it).

No config, no effect. A file that is present but cannot be read, does not parse, or has an unknown
key or a bad value makes `problem` non-empty; the guards then refuse what they guard (fail closed).
"""

import os
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Tuple

from phiward import _toml, pathid
from phiward.core import DOCTOR_STEP  # noqa: F401 - the step every config problem names

REPO_FILE = ".phiward.toml"
# the names before the rename (v0.2.0b1): the program is kept as an alias; the old
# config files are refused, never read and never ignored without a word (a repo config may add
# protected roots, so ignoring it would drop protection)
from phiward.names import MODULES, PROGRAMS  # noqa: E402,F401
LEGACY_REPO_FILE = ".agent-guards.toml"
LEGACY_STATE = ".agent-guards"
UNRESOLVED = ("allow", "ask", "deny")  # weakest first
PICTURES = ("ask", "warn", "block")

# section -> key -> kind ("list" of strings, or "choice" from UNRESOLVED)
SCHEMA: Dict[str, Dict[str, str]] = {
    "protected_paths": {"roots": "list", "patterns": "list", "unresolved": "choice",
                        "snapshot_names": "list"},
    "sanitize": {"packs": "list", "names_from": "list", "patterns": "list",
                 "inventory_limit": "int", "table": "bool", "subjects": "str",
                 "id_columns": "list", "examples": "list", "scan_allow": "list",
                 "mrn_digits": "int", "pictures": "str"},
    "copy": {"remotes": "list", "ssh_config": "str", "push_limit_gib": "int"},
    "git": {"protected_branches": "list"},
    "broker": {"write_to": "list", "net": "bool", "max_output_lines": "int", "commands": "list"},
    # `phiward launch`: more variables for the tool; private networks its proxy may reach;
    # whether this project's transcripts are kept for --resume (USER_ONLY)
    "launch": {"pass_env": "list", "private_networks": "list", "keep_transcripts": "bool",
               "write_to": "list"},
    # commands on HPC through the broker; every key is the operator's own (USER_ONLY)
    "remote": {"hosts": "list", "commands": "list", "roots": "list",
               "use_shared_connection": "bool"},
    # the network of shell commands in Claude Code sessions (Mode A): Claude Code's own
    # sandbox.network.strictAllowlist and allowedDomains in the user settings (USER_ONLY)
    "network": {"limit": "bool", "allowed_domains": "list"},
    # a shell that no kernel confines: best_effort keeps the hook's text check instead of
    # refusing every such call (USER_ONLY). `strict` and `commands` (strict mode, removed) still
    # load, and do nothing: unconfined calls are refused by default now. old_bubblewrap: the IPC
    # sockets leave Claude Code's sandbox lists (a bubblewrap that cannot hide a socket);
    # group_writable_ok: "<group>:<folder>" entries a group may write the sandbox's bwrap in
    # (both USER_ONLY)
    "shell": {"best_effort": "bool", "strict": "bool", "commands": "list",
              "old_bubblewrap": "bool", "group_writable_ok": "list"},
    # exact folders the operator is sure hold no PHI: in Mode A the hook acts there as with
    # best_effort (USER_ONLY; checked in the hook, `no_phi_match`)
    "no_phi": {"folders": "list"},
}
# built-in program lists for `[broker] commands` (`"@genomics"`): programs that read data and
# print results, chosen so that none runs code it is given. Each still prints what it reads,
# and some (samtools, seqkit) count or select records by a value the agent gives
# (threat-model.md).
COMMAND_PRESETS = {
    # not in them: `sort` (--compress-program runs a program), `bcftools` (+plugin loads a
    # library from a path), interpreters, shells, `awk`, `find`, `xargs`, `make`, `git`, pagers
    # also not `fastqc` (its wrapper can be told which program to start) or `multiqc` (it reads
    # settings from the working folder)
    "genomics": ("samtools", "bedtools", "tabix", "bgzip", "mosdepth", "seqkit", "wc", "uniq", "cut", "du", "md5sum", "sha256sum", "shasum", "ls",
                 "stat", "file", "head", "tail", "zcat", "gzip", "gunzip"),
    "counts": ("wc", "du", "ls", "stat", "uniq", "cut", "md5sum", "sha256sum", "shasum"),
}


# programs that run other code they are given (a script, an alias in a project's .git/config,
# -exec, a compress program): in `[broker] commands` they let agent code run again
LAUNCHERS = frozenset({
    "sh", "bash", "zsh", "dash", "ksh", "fish", "csh", "tcsh", "python", "python3", "perl", "ruby",
    "node", "Rscript", "R", "julia", "java", "awk", "gawk", "mawk", "sed", "gsed", "git", "find",
    "xargs", "parallel", "make", "env", "nice", "nohup", "timeout", "time", "sort", "tar", "rsync",
    "less", "more", "vim", "vi", "emacs", "ssh", "snakemake", "nextflow", "cromwell", "conda",
    "mamba", "pip", "uv", "npx", "docker", "apptainer", "singularity", "srun", "sbatch",
    # data tools that can be told to start a program or load a library (not in the presets)
    "fastqc", "multiqc", "bcftools",
    # more interpreters and multi-call programs
    "pypy", "php", "lua", "tclsh", "wish", "osascript", "busybox", "toybox", "pwsh", "deno",
    "bun"})


def runs_other_code(name: str) -> bool:
    """Whether a program, by its file name, runs other code it is given: LAUNCHERS, also with a
    version after the name (`python3.9`, `perl5.34`, `node18`, `pypy3`)."""
    import re as _re
    base = os.path.basename(name)
    return base in LAUNCHERS or _re.sub(r"[0-9][0-9.]*$", "", base) in LAUNCHERS


# keys of iteration 4 that are gone: a file that still sets one is a problem that says why
REMOVED = {("broker", "confirm"), ("broker", "prompt")}
# keys a repo file may not set; they are ignored there
USER_ONLY = {("copy", "remotes"), ("copy", "ssh_config"), ("sanitize", "patterns"),
             ("copy", "push_limit_gib"), ("remote", "use_shared_connection"),
             ("remote", "hosts"), ("remote", "commands"), ("remote", "roots"),
             ("sanitize", "names_from"), ("sanitize", "table"), ("sanitize", "subjects"),
             ("sanitize", "id_columns"),
             ("sanitize", "examples"), ("sanitize", "scan_allow"), ("sanitize", "mrn_digits"), ("sanitize", "pictures"),
             ("broker", "write_to"), ("broker", "net"), ("launch", "pass_env"),
             ("launch", "private_networks"), ("launch", "keep_transcripts"),
             ("launch", "write_to"),
             ("network", "limit"), ("network", "allowed_domains"), ("shell", "best_effort"),
             ("shell", "commands"), ("shell", "old_bubblewrap"), ("shell", "group_writable_ok"),
             ("no_phi", "folders")}
# an allowed_domains entry: a host name, `*.` and a host name, an IPv4 or bracketed IPv6
# address; an optional :port. Never `*` alone (that allows every host)
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
DOMAIN = re.compile(r"(?:(?:\*\.)?" + _LABEL + r"(?:\." + _LABEL + r")*|\[[0-9A-Fa-f:.]+\])"
                    r"(?::(?:[1-9][0-9]{0,3}|[1-5][0-9]{4}|6[0-4][0-9]{3}|65[0-4][0-9]{2}"
                    r"|655[0-2][0-9]|6553[0-5]))?")


_SUFFIX_SECOND = {"co", "com", "net", "org", "gov", "edu", "ac", "or", "ne", "go", "gob", "nic",
                  "me", "ltd", "plc", "sch", "nhs", "police"}
# names under which anyone can get a host of their own: `*.` over one of them, or over a name
# below one (`*.s3.amazonaws.com`), is every user's site (a short list, not the whole public
# suffix list)
SHARED_HOSTING = {"github.io", "gitlab.io", "githubusercontent.com", "amazonaws.com",
                  "cloudfront.net", "azurewebsites.net", "windows.net", "googleapis.com", "on.aws",
                  "amazonaws.com.cn", "trycloudflare.com",
                  "googleusercontent.com", "r2.dev", "appspot.com", "web.app", "firebaseapp.com",
                  "herokuapp.com", "netlify.app", "vercel.app", "pages.dev", "workers.dev",
                  "ngrok.io", "ngrok-free.app", "ngrok.app", "onrender.com", "fly.dev",
                  "blogspot.com", "glitch.me", "repl.co", "uk.com", "eu.org"}


def remote_root_parts(root: str) -> List[str]:
    """The folder names of a remote protected path, as its mask reads them (`//` and `/./` are
    one `/`); none for a path that names no folder. `root` is already in masking's form
    (`inventory.normalize`)."""
    return [p for p in root.split("/") if p and p != "."]


# a [remote] roots entry tied to one alias, as [copy] remotes write it: ALIAS:/path
REMOTE_ROOT = re.compile(r"([A-Za-z0-9_.@-]+):(/.*)", re.S)


def split_remote_root(entry: str) -> Tuple[str, str]:
    """(the alias, the path) of a [remote] roots entry: ("", entry) for a bare path, which
    applies to every alias."""
    m = REMOTE_ROOT.fullmatch(entry)
    return (m.group(1), m.group(2)) if m else ("", entry)


def remote_root_for(cfg: "Config", host: str, path: Optional[str] = None) -> bool:
    """Whether a [remote] root applies to `host` (bare, or tied to `host`), and, with `path`,
    whether `path` is that root or below it."""
    for h, r in cfg.remote_root_hosts:
        if h not in ("", host):
            continue
        if path is None or path == r or path.startswith(r.rstrip("/") + "/"):
            return True
    return False


def domain_problem(d: str) -> str:
    """Why `d` cannot be an allowed host, or "". A wildcard needs a name of its own below a
    public suffix: `*.example.org`, never `*.org` or `*.co.uk`."""
    if not DOMAIN.fullmatch(d):
        return ("is not a host name (for example github.com, *.example.org or github.com:443; "
                "no http://, no path, not *)")
    if d.startswith("["):
        inner = _ip(d[1:].partition("]")[0])
        if inner is None or inner.version != 6:
            return ("holds no IPv6 address in its brackets (an IPv4 address goes without them: "
                    "203.0.113.5)")
    else:
        host = d.partition(":")[0]
        if host.rsplit(".", 1)[-1].isdigit() and _ip(host) is None:
            return ("ends in a number but is not an IPv4 address (203.0.113.5); no top-level "
                    "domain is a number")
        if _ip(host) is None and _numeric(host):
            # the system reads it as an address (hex, octal, fewer parts): domain_allows then
            # never takes it as a name, so it would allow nothing
            return "is an IPv4 address in another spelling; write it as 203.0.113.5"
    if d.startswith("*."):
        labels = d[2:].split(":")[0].lower().split(".")
        name = ".".join(labels)
        if len(labels) < 2 or any(name == s or name.endswith("." + s) for s in SHARED_HOSTING) or (
                len(labels) == 2 and len(labels[1]) == 2 and labels[0] in _SUFFIX_SECOND):
            return ("is a wildcard over a whole public or shared hosting suffix; name a "
                    "domain below it")
    return ""


def _ip(text: str) -> Any:
    """The address `text` spells, or None. IPv4 only in its one dotted form: Python before
    3.9.5 reads `010.0.0.1` as 10.0.0.1, where the system's lookup reads 8.0.0.1."""
    import ipaddress
    try:
        a = ipaddress.ip_address(text)
    except ValueError:
        return None
    return a if a.version == 6 or str(a) == text else None


def _numeric(host: str) -> bool:
    """Whether the system may read `host` as an IPv4 address (inet_aton: hex, octal, fewer
    parts) or it ends in a number, as no name does."""
    import socket
    if host.rsplit(".", 1)[-1].isdigit():
        return True
    try:
        socket.inet_aton(host)
        return True
    except (OSError, ValueError):
        return False


def domain_allows(host: str, port: int, entries: List[str]) -> bool:
    """Whether an `[network] allowed_domains` entry allows a connection to `host`:`port`, read
    as Claude Code's sandbox reads it in Mode A (sandbox-runtime's matchesDomainPatternWithPort):
    an exact name, case aside; `*.name` for every name below it, never the name itself and never
    an IP address; an address only when it is listed (a bracketed IPv6 entry by its value);
    `:port` limits an entry to that port. `host` comes without brackets or a trailing dot. An
    entry that is not of that form allows nothing."""
    h = host.lower()
    h_ip = _ip(h)
    if h_ip is None and _numeric(h):
        return False  # an address in another spelling (0x7f.0.0.1, 1.2.3): never a name
    for e in entries:
        if not DOMAIN.fullmatch(e):
            continue
        if e.startswith("["):
            name, _, rest = e[1:].partition("]")
            want = rest[1:]
        else:
            name, _, want = e.partition(":")
        if want and int(want) != port:
            continue
        name = name.lower()
        if name.startswith("*."):
            if h_ip is None and h.endswith(name[1:]):
                return True
        elif _ip(name) is not None:
            if h_ip is not None and _ip(name) == h_ip:
                return True
        elif h_ip is None and h == name:
            return True
    return False


@dataclass
class Config:
    roots: List[str] = field(default_factory=list)  # absolute, normalized, ~ expanded
    patterns: List[str] = field(default_factory=list)  # absolute glob patterns
    # The roots and patterns of the user's own file. Only these are writable by the gateway: the
    # agent can edit a repo file, so a repo root must not become a place the gateway writes to.
    user_roots: List[str] = field(default_factory=list)
    user_patterns: List[str] = field(default_factory=list)
    write_to: List[str] = field(default_factory=list)  # resolved folders a grant may name
    write_to_missing: int = 0  # write_to entries that name no folder yet
    write_to_linked: int = 0  # write_to entries reached through a link (skipped)
    write_to_claude: int = 0  # write_to entries that hold a .claude folder (skipped)
    net: bool = False
    launch_pass_env: List[str] = field(default_factory=list)  # more variables for `launch`
    # [launch] private_networks (USER_ONLY): private ranges launch's proxy may reach
    launch_private_networks: List[str] = field(default_factory=list)
    # [launch] keep_transcripts (USER_ONLY): this project's transcripts kept for --resume and -c
    launch_keep_transcripts: bool = True
    # [launch] write_to (USER_ONLY): folders a launch session writes besides the project, `~/`
    # expanded; their form is checked here, everything else when launch starts
    launch_write_to: List[str] = field(default_factory=list)
    max_output_lines: int = 2000  # gateway output lines shown; a repo file may only lower it
    # the programs gateway commands may run ([broker] commands): one list per config file that
    # sets one; a program must be in every list. Empty: no list, any program
    command_lists: List[List[str]] = field(default_factory=list)
    # the user config's own list (None when it sets none): what a listed program runs as comes
    # from it only, never from a repo list, which the agent can write
    user_commands: Optional[List[str]] = None
    ignored: List[str] = field(default_factory=list)  # "section.key" a repo file may not set
    unresolved: str = "deny"
    snapshot_names: List[str] = field(default_factory=list)  # site snapshot folder names
    packs: List[str] = field(default_factory=list)
    # the packs of the user's own file: only these tell doctor that subject identifiers are
    # masked (a repo file, which the agent can write, may add packs too)
    user_packs: List[str] = field(default_factory=list)
    # "none": the operator's record that the protected data holds no subject or sample IDs
    # beyond the names under the roots ([sanitize] subjects, user config only)
    sanitize_subjects: str = ""
    # what to do with a picture or a PDF, which no rule can check: one of PICTURES (user config only)
    sanitize_pictures: str = "ask"
    names_from: List[str] = field(default_factory=list)
    sanitize_patterns: List[str] = field(default_factory=list)  # "REGEX => <PLACEHOLDER>"
    # made-up values of the user's own rules, for the masking check (phicheck; user config only)
    sanitize_examples: List[str] = field(default_factory=list)
    # files and folders the project scan does not read (projectscan; user config only, absolute)
    sanitize_scan_allow: List[str] = field(default_factory=list)
    # how many digits the site's MRNs have: the prompt scan stops such a number alone on a line
    # or in a table cell (promptscan; user config only)
    sanitize_mrn_digits: Optional[int] = None
    # table mode lets numbers through (an MRN in a column whose header is not an identifier
    # would pass): the operator's choice only
    sanitize_table: bool = False
    # `phiward run --table`: more column headers whose cells are masked whole (globs, in the
    # form of sanitize.col_key), added to the built-in list
    sanitize_id_columns: List[str] = field(default_factory=list)
    remotes: List[str] = field(default_factory=list)
    remote_hosts: List[str] = field(default_factory=list)  # hosts `run --remote` may use
    remote_commands: List[str] = field(default_factory=list)  # programs it may run there
    remote_roots: List[str] = field(default_factory=list)  # protected paths there, masked
    remote_root_entries: List[int] = field(default_factory=list)  # each one's place in the file
    # (the alias an `ALIAS:/path` entry is tied to, or "" for every alias, the path): what
    # `run --remote` and a push check; masking reads remote_roots, all of them on every host
    remote_root_hosts: List[Tuple[str, str]] = field(default_factory=list)
    ssh_config: str = ""  # the ssh config file a remote copy uses (else none: -F /dev/null)
    # HPC requests join the operator's shared SSH connection (no key, no ticket,
    # no network but its socket); false: ssh logs in itself and must read the credentials
    use_shared_connection: bool = True
    # [network]: limit the network of shell commands in Claude Code sessions to allowed_domains
    network_limit: bool = False
    # [shell] best_effort (USER_ONLY): a shell call that no kernel confines gets the text check
    # instead of a refusal
    shell_best_effort: bool = False
    # [shell] old_bubblewrap (USER_ONLY): the IPC sockets leave Claude Code's sandbox lists
    # (hidden.old_bubblewrap: Linux x86_64 and aarch64 only)
    shell_old_bubblewrap: bool = False
    # [shell] group_writable_ok (USER_ONLY): "<group>:<absolute folder>", ~ expanded; the folder
    # is compared by realpath when it is used (claude_settings._owned_safe)
    shell_group_writable_ok: List[str] = field(default_factory=list)
    # [no_phi] folders (USER_ONLY): absolute, ~ expanded, normalized; nothing is read at load
    no_phi_folders: List[str] = field(default_factory=list)
    # set by the hook only: this session's project is a listed folder that passed its check
    no_phi_here: bool = False
    allowed_domains: List[str] = field(default_factory=list)
    push_limit_gib: int = 5  # a larger push is the operator's to do
    protected_branches: List[str] = field(default_factory=list)
    inventory_limit: int = 200_000  # most entries the sanitizer lists under the roots
    # Protected without being configured: the cache folder (it holds the list of protected
    # names) and the .git folder of a work tree that holds a root (it holds copies).
    derived_roots: List[str] = field(default_factory=list)
    found_derived: List[str] = field(default_factory=list)  # derived roots found now, before pins
    cache_dir: str = ""
    files: List[str] = field(default_factory=list)  # the files that were read
    problem: str = ""  # non-empty: fail closed
    # the full text of a repo-config problem; `problem` itself quotes nothing from a repo file
    # (the agent sees it, and the file may be a link into a root)
    problem_detail: str = ""

    @property
    def has_protected_paths(self) -> bool:
        return bool(self.roots or self.patterns)

    @property
    def all_roots(self) -> List[str]:
        """The configured roots and the derived ones (empty when nothing is configured)."""
        if not self.has_protected_paths:
            return []
        return self.roots + [r for r in self.derived_roots if r not in self.roots]

    @property
    def active(self) -> bool:
        return bool(self.problem) or self.has_protected_paths


def xdg_config_home(home: str, env: Optional[Mapping[str, str]] = None) -> str:
    """XDG_CONFIG_HOME, or `HOME/.config`: as the XDG spec says, a relative value is ignored."""
    env = os.environ if env is None else env
    v = env.get("XDG_CONFIG_HOME") or ""
    return v if v.startswith("/") else os.path.join(home, ".config")


def user_config_path(env: Optional[Dict[str, str]] = None) -> str:
    env = os.environ if env is None else env
    named = env.get("PHIWARD_CONFIG", "")
    if named:
        if named == "~" or named.startswith("~/"):
            # a `~` the shell left as it is (`env PHIWARD_CONFIG=~/...`)
            named = os.path.join(pathid.home(env), named[2:])
        return named
    # this process's home (os.environ), not `env`'s, on purpose: the user config is the one the
    # operator's process reads, whatever HOME an env built for a launched tool holds
    base = xdg_config_home(os.path.expanduser("~"), env)
    return os.path.join(base, "phiward", "config.toml")


def launch_settings_path(env: Optional[Dict[str, str]] = None) -> str:
    """The file for `claude --settings`, which `install claude --user --write` writes: with it,
    Claude Code's sandbox is admin-required, so a repository's settings cannot loosen it."""
    env = os.environ if env is None else env
    base = xdg_config_home(pathid.home(env), env)
    return os.path.join(base, "phiward", "claude-settings.json")


def legacy_user_config_path(env: Optional[Dict[str, str]] = None) -> str:
    env = os.environ if env is None else env
    base = xdg_config_home(os.path.expanduser("~"), env)  # as user_config_path
    return os.path.join(base, "agent-guards", "config.toml")


def cache_dir(env: Optional[Dict[str, str]] = None) -> str:
    env = os.environ if env is None else env
    base = env.get("XDG_CACHE_HOME") or os.path.join(
        pathid.home(env), ".cache")
    return os.path.join(base, "phiward")


def spool_dir(env: Optional[Dict[str, str]] = None) -> str:
    """The folder where agent-side clients leave requests for the broker."""
    env = os.environ if env is None else env
    named = env.get("PHIWARD_SPOOL", "")
    if named:
        return os.path.abspath(named)
    return default_spool(pathid.home(env))


def default_spool(home: str) -> str:
    """The spool when `$PHIWARD_SPOOL` is not set: outside `~/.phiward`, which the sandbox denies
    in full (`sandbox_denied`); the spool is the one folder the agent must write."""
    return os.path.join(home, ".phiward-spool")


def spool_problem(cfg: "Config", env: Optional[Dict[str, str]] = None) -> str:
    """Why the spool may not be the agent's write place, or "". It is one, so `$PHIWARD_SPOOL`
    gets the checks of a `[launch] write_to` folder, by path, also before the folder exists: an
    absolute value, not itself a link; not the home folder or above it, a startup place, a
    dot-folder of the home folder (the default spool is the one allowed), `~/Library` or a PATH
    folder; not inside or above what the sandbox denies in full, a phiward file, a gateway
    command, names or pack file, a protected path or a credential; not in, and not holding, a
    `.git` or what other tools run code from later (RUNS_LATER_DIRS, RUNS_LATER_FILES). Both the
    path as given and the path its links lead to are checked."""
    env = os.environ if env is None else env
    named = env.get("PHIWARD_SPOOL", "")
    if named and not named.startswith("/"):
        return "it is not an absolute path"
    from phiward import claude_settings, paths  # they import this module
    spool = spool_dir(env)
    if os.path.islink(spool):  # launch would not use it (write_places): name the real folder
        return "it is a link; name the real folder"
    home = pathid.home(env)
    # the default spool of each home folder (a job with its own HOME may use the one a broker
    # started in the account's home folder serves): the one dot-folder allowed
    defaults = {p for h in pathid.homes(env) for p in (default_spool(h),
                                                        os.path.realpath(default_spool(h)))}
    banned = (sandbox_denied(env) + guard_files(env) + command_paths(cfg)
              + [os.path.realpath(os.path.expanduser(f)) for f in cfg.names_from]
              + [os.path.realpath(os.path.expanduser(p)) for p in cfg.packs if "/" in p]
              + list(cfg.all_roots) + _spool_credentials(env, cfg))
    protected = paths.ProtectedSet(cfg.all_roots, cfg.patterns)  # the patterns too
    # what tools run later from a folder (a repository's hooks, an editor's tasks): launch makes
    # it read-only in the project and the write_to folders only, so the spool holds none
    later = {pathid.fold(n) for n in (".git",) + claude_settings.RUNS_LATER_DIRS
             + claude_settings.RUNS_LATER_FILES}
    for full in dict.fromkeys([os.path.normpath(spool), os.path.realpath(spool)]):
        why = claude_settings.startup_write_problem(full, home)
        if why:
            return why
        # before runs_later_problem, which names the place: install and doctor say it to an
        # agent too, and a protected path is not for its eyes
        if any(_deny_inside(full, b) or _deny_inside(b, full) for b in banned) or \
                protected.relation(full) in (paths.INSIDE, paths.ABOVE):
            return ("it is, holds or is inside a place no session may write (phiward's own "
                    "files, a protected path or a credential)")
        why = runs_later_problem(full, env) if full not in defaults else ""
        if why:
            return why
        if any(pathid.fold(part) in later for part in full.split("/")):
            return "it is in a git folder or a folder other tools run code from"
    seen = 0
    unread: List[OSError] = []
    todo = [spool]  # a list, not os.walk: before 3.12 it recursed, and deep folders raised
    while todo:
        try:
            with os.scandir(todo.pop()) as found:
                entries = list(found)
        except OSError as exc:
            unread.append(exc)
            continue
        for entry in entries:
            seen += 1
            if seen > SPOOL_WALK:
                return f"it holds more than {SPOOL_WALK} entries, too many to check"
            if pathid.fold(entry.name) in later:  # its name only, not the folders above it
                return (f"it holds a {pathid.fold(entry.name)} entry, a git folder or a file "
                        "other tools run code from")
            try:
                if entry.is_dir(follow_symlinks=False):  # links listed, not followed
                    todo.append(entry.path)
            except OSError as exc:
                unread.append(exc)
    if os.path.lexists(spool) and not os.path.isdir(spool):
        return "it is not a folder"
    if unread and os.path.lexists(spool):  # a folder that cannot be read is not known to be clean
        return "a folder in it cannot be read to check it"
    return ""


SPOOL_WALK = 10000  # a spool holds a few requests; more than this is not one


def _spool_credentials(env: Dict[str, str], cfg: "Config") -> List[str]:
    """hidden.credentials, also when phiward's record of Claude Code folders cannot be read:
    then without them (launch and install --write refuse on that record, doctor reports it)."""
    from phiward import hidden  # it imports this module
    try:
        return hidden.credentials(env, cfg)
    except hidden.RecordError:
        return hidden.credentials(env, cfg, own_config=False)


def sandbox_denied(env: Optional[Dict[str, str]] = None, account_home: bool = True) -> List[str]:
    """Folders Claude Code's sandbox denies in full (not guard files: `phiward launch`'s own
    profile writes in them): `~/.phiward`, phiward's own state (the launch records, wrap's
    backups, the broker's status). Denied as a whole, nothing in a session can write, rename or
    replace them, wherever the session was opened (`denyWrite` holds inside writable folders,
    `--add-dir` and `allowWrite` ones too). Also `~/claude-env`, the bubblewrap and socat that
    `phiward setup` makes for Claude Code's sandbox, whether or not it is there yet: only setup
    makes it. And Claude Code's own native install, its versions and the launcher link to one,
    whether or not it is there: its updater runs in Claude Code itself, outside the sandbox. A
    `claude` installed elsewhere (npm, Homebrew) is not named here: the wiring is the same for
    every writer, so it names no folder found on one machine's PATH. When `HOME` is not the
    account's home folder (the password database), the same four under that one too: setup makes
    claude-env there, and launch's start check reads `.phiward` there. `account_home=False`: those
    under `HOME` only (the committed project file, the same for every writer)."""
    env = os.environ if env is None else env
    homes = pathid.homes(env) if account_home else [pathid.home(env)]
    return [p for h in homes for p in (
        os.path.join(h, ".phiward"), os.path.join(h, "claude-env"),  # claude_env.env_dir
        os.path.join(h, ".local", "share", "claude"), os.path.join(h, ".local", "bin", "claude"))]


def host_word(host: Optional[str] = None) -> str:
    """This host's name (or `host`) as one word for a file name: the name itself when it has
    only letters, digits, `.`, `_` and `-` and at most 64 of them; else those characters kept,
    any other `_`, cut to 48, then `~` and 8 hex digits of the name's hash."""
    if host is None:
        import socket
        host = socket.gethostname()
    word = re.sub(r"[^A-Za-z0-9._-]", "_", host)
    if word != host or len(word) > 64 or not word:
        # two names never meet in one word: a rewritten one ends in `~` and a hash of the name
        import hashlib
        h = hashlib.sha256(host.encode("utf-8", "surrogateescape")).hexdigest()[:8]
        word = f"{word[:48]}~{h}"
    return word


def status_dir(env: Optional[Dict[str, str]] = None) -> str:
    """The brokers' status files: in `~/.phiward`, never inside a spool (the agent can write a
    spool)."""
    env = os.environ if env is None else env
    return os.path.join(pathid.home(env), ".phiward", "status")


def spool_key(env: Optional[Dict[str, str]] = None) -> str:
    """The spool of `env` as 16 hex digits: its path as `spool_dir` gives it (no look at the
    disk: doctor on another host of a cluster finds the same key)."""
    import hashlib
    raw = spool_dir(env).encode("utf-8", "surrogateescape")
    return hashlib.sha256(raw).hexdigest()[:16]


def status_word(host: Optional[str] = None) -> str:
    """This host (or `host`) in a status file name: `host_word`, and for this host, on Linux,
    `+` and the number of this process's PID namespace. Two containers with one host name and
    one home folder then keep a status file each, and a reader finds its own container's (a
    pid in another namespace is not a process it can check)."""
    word = host_word(host)
    if host is None:
        try:
            m = re.fullmatch(r"pid:\[(\d+)\]", os.readlink("/proc/self/ns/pid"))
        except OSError:
            m = None  # not Linux, or no /proc: one status file per host, as before
        if m:
            word += "+" + m.group(1)
    return word


def status_path(env: Optional[Dict[str, str]] = None, host: Optional[str] = None) -> str:
    """The status file of the broker of this host (or `host`) that serves the spool of `env`:
    one per spool and host (and PID namespace: `status_word`), so a broker writes and removes
    only its own."""
    return os.path.join(status_dir(env), f"broker-{status_word(host)}-{spool_key(env)}.json")


def legacy_status_path(env: Optional[Dict[str, str]] = None) -> str:
    """The one status file of a broker before 0.2.0: read only, while such a broker runs."""
    env = os.environ if env is None else env
    return os.path.join(pathid.home(env), ".phiward", "broker.json")


def command_paths(cfg: "Config") -> List[str]:
    """The files and folders that `[broker] commands` names by path: the operator's own
    scripts. They are guard places: the agent may not write them, or it could change the code
    that the gateway is allowed to run."""
    out: List[str] = []
    for lst in cfg.command_lists:
        for e in lst:
            if "/" in e and not e.startswith("@"):
                p = os.path.realpath(os.path.expanduser(e))
                if p not in out and p != "/":
                    out.append(p)
    return out


def listed_in_home(cfg: "Config") -> List[str]:
    """The programs `[broker] commands` allows that the operator owns (conda, ~/.local/bin,
    Homebrew): protected from agent writes, like the operator's own scripts."""
    if not cfg.command_lists:
        return []
    from phiward import broker
    out = []
    for p in broker.listed_programs(cfg, broker.broker_path()[0]):
        try:
            if os.stat(p).st_uid == os.getuid():
                out.append(p)
        except OSError:
            continue
    return out


def shell_prefix_path(env: Optional[Dict[str, str]] = None) -> str:
    """Where an older phiward (`install claude --user --shell-prefix`, removed) wrote the
    launcher that Claude Code's CLAUDE_CODE_SHELL_PREFIX named: kept guarded while it exists,
    and a reinstall removes the setting that names it."""
    env = os.environ if env is None else env
    return os.path.join(pathid.home(env), ".phiward", "bin",
                        "shell-prefix")


def make_state_dirs(home: str) -> None:
    """phiward's own folders that the sandbox must protect from the first session on (bubblewrap
    covers only paths that exist): `~/.phiward/launched`, `~/.phiward/backups` and
    `~/.phiward/status`, private."""
    base = os.path.join(home, ".phiward")
    for d in (base, os.path.join(base, "launched"), os.path.join(base, "backups"),
              os.path.join(base, "status")):
        try:
            os.mkdir(d, 0o700)
        except FileExistsError:
            pass
        if d != base and os.path.isdir(d) and not os.path.islink(d):
            os.chmod(d, 0o700)


def guard_files(env: Optional[Dict[str, str]] = None) -> List[str]:
    """Files and folders that the agent must not change, or the guard turns itself off: the user
    config (its folder too, when it is the default place), the phiward code and the
    brokers' status files."""
    env = os.environ if env is None else env
    out = []
    user = user_config_path(env)
    out.append(user)
    if os.path.realpath(user) != os.path.normpath(user):
        out.append(os.path.realpath(user))  # a linked config: its target is the config too
    if not env.get("PHIWARD_CONFIG"):
        out.append(os.path.dirname(user))
    out.append(os.path.dirname(os.path.abspath(__file__)))
    # the brokers' status files, whatever spool a session names, and an older broker's file
    out.append(status_dir(env))
    out.append(legacy_status_path(env))
    # what runs phiward: its interpreter's prefix (the venv or tool folder), the launcher,
    # and the user site folder, which Python reads at start
    import sys
    import shutil
    launchers = [shutil.which(n, path=env.get("PATH")) or "" for n in PROGRAMS]
    launcher = launchers[0]
    for p in (sys.prefix, os.path.dirname(os.path.realpath(sys.argv[0] or "")) if
              os.path.basename(sys.argv[0] or "") in PROGRAMS else "",
              _user_site(env), os.path.realpath(launcher) if launcher else ""):
        if p and os.path.normpath(p) != "/" and os.path.realpath(p) not in out:
            out.append(os.path.realpath(p))
    # the launcher as the hook and the operator call it: a link on PATH (uv tool, pipx) is
    # guarded itself, so it cannot be pointed at other code
    for la in launchers:
        if la and os.path.abspath(la) not in out:
            out.append(os.path.abspath(la))
        if la and os.path.realpath(la) not in out:
            out.append(os.path.realpath(la))
    # the launchers phiward's install record lists: the file a wrapped MCP server's entry names
    # (mcp_config.installed_launcher), wherever PATH leads
    from phiward import selfcheck
    try:
        recorded = selfcheck.launcher_scripts() or ()
    except Exception:  # noqa: BLE001 - the record is read again where it is used
        recorded = ()
    for la in sorted(recorded):
        if la not in out:
            out.append(la)
    from phiward import service
    # the interpreter's own standard library: on uv, pyenv or Homebrew Pythons it is the user's,
    # and the launcher imports from it before any check
    base = os.path.realpath(sys.base_prefix)
    if base != "/" and base not in out and base != os.path.realpath(sys.prefix):
        out.append(base)
    sf = service.service_file(pathid.home(env))
    out.append(sf)
    if sf.endswith(".service"):
        out.append(sf + ".d")  # systemd drop-ins can override ExecStart
    ssh = _user_ssh_config(env)
    if ssh:
        out.append(ssh)
    prefix = shell_prefix_path(env)  # the shell prefix's launcher, once written
    if os.path.lexists(prefix):
        out.append(prefix)
    # the folder of the `claude --settings` file, at both places it can be (the hook may see
    # another XDG_CONFIG_HOME than install did): the agent must not loosen the file, nor put a
    # file where its folder goes
    home = pathid.home(env)
    for base in (xdg_config_home(home, env), os.path.join(home, ".config")):
        if base:
            folder = os.path.join(base, "phiward")
            for f in (folder, os.path.realpath(folder)):  # a linked folder: both names
                if f not in out:
                    out.append(f)
    # the records of the running `phiward launch` processes (mcp_config.launched_dir): the hook
    # trusts a wrapped MCP server by them
    out.append(os.path.join(home, ".phiward", "launched"))
    # the backups `phiward mcp wrap` keeps (mcp_config.backups_root): shown as the operator's
    # original config, so only phiward writes them
    out.append(os.path.join(home, ".phiward", "backups"))
    # the pinned derived roots (phiward pin): the agent must not unpin them
    out.append(os.path.join(os.path.dirname(user), "pinned.toml"))
    out.append(os.path.join(os.path.dirname(user), "pinned"))  # each node's (pin.pins_folder)
    return out


def _user_site(env: Dict[str, str]) -> str:
    """The user site-packages folder for this Python and this environment's HOME (Python's own
    value is fixed when it starts, so it can differ between two processes)."""
    import site
    import sys
    if not site.ENABLE_USER_SITE:
        return ""
    home = pathid.home(env)
    ver = f"{sys.version_info[0]}.{sys.version_info[1]}"
    framework = getattr(sys, "_framework", "")
    base = env.get("PYTHONUSERBASE") or (
        os.path.join(home, "Library", framework, ver) if sys.platform == "darwin" and framework
        else os.path.join(home, ".local"))
    if sys.platform == "darwin" and framework:
        return os.path.join(base, "lib", "python", "site-packages")
    return os.path.join(base, "lib", f"python{ver}", "site-packages")


def _user_ssh_config(env: Dict[str, str]) -> str:
    """`[copy] ssh_config` of the user file, read without the rest of the loader."""
    path = user_config_path(env)
    try:
        raw, _ = _toml.load_file(path)
        v = raw.get("copy", {}).get("ssh_config", "")
    except Exception:  # noqa: BLE001 - a bad file is reported by load()
        return ""
    if not isinstance(v, str) or not v:
        return ""
    home = pathid.home(env)
    p = os.path.normpath(_expand_root(v, home))
    return p if p.startswith("/") else ""


def git_dirs(dot_git: str) -> List[str]:
    """The folders that hold the copies of a work tree's files: its `.git` folder, or for a `.git`
    file (a linked worktree or a submodule) the file, the folder it names, and the main
    repository's `.git`. The `.git` file is a derived root, so the agent cannot
    change where it points."""
    if not os.path.isfile(dot_git):
        return [dot_git]
    out = [dot_git]
    from phiward import safeio
    try:
        text = safeio.read_text(dot_git, limit=4096)
    except (OSError, UnicodeDecodeError, ValueError):
        return out
    line = text.strip().splitlines()[0] if text.strip() else ""
    if not line.startswith("gitdir:"):
        return out
    target = os.path.normpath(os.path.join(os.path.dirname(dot_git), line[len("gitdir:"):].strip()))
    out.append(target)
    common = os.path.join(target, "commondir")
    try:
        c = os.path.normpath(os.path.join(target, safeio.read_text(common, limit=4096).strip()))
    except (OSError, UnicodeDecodeError, ValueError):
        c = target
    if c != target:
        out.append(c)
    else:
        # no commondir, launch's placeholder (`.`, or longer than the limit), or the `.` of
        # Claude Code's env scrub: a submodule
        # (.git/modules/X) or an old worktree: the main .git is above "modules" or "worktrees"
        parts = target.split("/")
        for marker in ("modules", "worktrees"):
            if marker in parts:
                i = len(parts) - 1 - parts[::-1].index(marker)
                out.append("/".join(parts[:i]) or "/")
                break
    return out


# never a derived git folder (a planted name must not block the system); /var is not here:
# temp and user data live under it (/var/folders, /var/tmp, /var/lib)
_SYSTEM_FOLDERS = ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/opt", "/etc", "/System",
                   "/Library", "/Applications", "/private/etc", "/dev", "/proc", "/sys", "/boot",
                   "/nix", "/snap")


def _looks_like_git_dir(d: str) -> bool:
    """A folder git itself would use: a repository (HEAD and objects/), or a worktree or
    submodule entry (HEAD and commondir or gitdir)."""
    if not os.path.isfile(os.path.join(d, "HEAD")):
        return False
    return any(os.path.lexists(os.path.join(d, x)) for x in ("objects", "commondir", "gitdir"))


def _sane_git_dir(d: str, home: str) -> bool:
    """A git folder named by an agent-writable `.git` file is used only when it is a real folder
    that is not `/`, the home folder or above it: a planted name cannot turn
    the guard into a refusal of everything."""
    if "\0" in d or not d.startswith("/") or not os.path.isdir(d):
        return False
    real = os.path.realpath(d)
    if real == "/" or inside(os.path.realpath(home), real):
        return False
    if any(inside(real, s) or inside(real, os.path.realpath(s)) for s in _SYSTEM_FOLDERS):
        return False
    return _looks_like_git_dir(real)


def enclosing_git_dirs(path: str) -> List[str]:
    """Every `.git` (folder or file) from `path` up to `/`, nearest first: a `.git` planted
    closer to a root cannot hide the real one above it."""
    out: List[str] = []
    here = os.path.realpath(path)
    while True:
        candidate = os.path.join(here, ".git")
        if os.path.lexists(candidate):
            out.append(candidate)
        parent = os.path.dirname(here)
        if parent == here:
            return out
        here = parent


def find_repo_config(cwd: str) -> Optional[str]:
    here = os.path.abspath(cwd or ".")
    while True:
        for name in (REPO_FILE, LEGACY_REPO_FILE):
            candidate = os.path.join(here, name)
            if os.path.lexists(candidate):  # a link or a FIFO is found, then refused by load()
                return candidate
        parent = os.path.dirname(here)
        if parent == here:
            return None
        here = parent


def _expand_root(value: str, home: str) -> str:
    if value == "~" or value.startswith("~/"):
        value = home + value[1:]
    value = value.replace("${HOME}", home).replace("$HOME", home)
    return value


def _check(data: Dict[str, Any], where: str) -> Tuple[Dict[str, Dict[str, Any]], str]:
    if not isinstance(data, dict):
        return {}, f"{where}: not a table"
    for section, body in data.items():
        if section not in SCHEMA:
            return {}, f"{where}: unknown section [{section}]"
        if not isinstance(body, dict):
            return {}, f"{where}: [{section}] is not a table"
        for key, value in body.items():
            if (section, key) in REMOVED:
                return {}, (f"{where}: '{section}.{key}' was removed: nothing asks at run time "
                            "now; grants come from [broker] write_to and net in the user config "
                            "(see docs/configuration.md)")
            kind = SCHEMA[section].get(key)
            if kind is None:
                return {}, f"{where}: unknown key '{key}' in [{section}]"
            if kind == "list":
                if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
                    return {}, f"{where}: '{section}.{key}' must be a list of non-empty strings"
            elif kind == "int" and (type(value) is not int or value < 1):
                return {}, f"{where}: '{section}.{key}' must be a whole number of 1 or more"
            elif kind == "choice" and value not in UNRESOLVED:
                return {}, f"{where}: '{section}.{key}' must be one of {', '.join(UNRESOLVED)}"
            elif kind == "str" and (not isinstance(value, str) or not value):
                return {}, f"{where}: '{section}.{key}' must be a non-empty string"
            elif kind == "bool" and type(value) is not bool:
                return {}, f"{where}: '{section}.{key}' must be true or false"
            if (section, key) == ("sanitize", "subjects") and value != "none":
                return {}, (f"{where}: 'sanitize.subjects' can only be \"none\" (your record "
                            "that the protected data holds no subject or sample identifiers "
                            "beyond the names under the roots)")
            if (section, key) == ("sanitize", "pictures") and value not in PICTURES:
                return {}, f"{where}: 'sanitize.pictures' must be one of {', '.join(PICTURES)}"
            if (section, key) == ("sanitize", "mrn_digits") and not 5 <= value <= 12:
                return {}, f"{where}: 'sanitize.mrn_digits' must be a whole number from 5 to 12"
            if (section, key) == ("sanitize", "id_columns"):
                from phiward.sanitize import ID_COLUMN_ENTRY, col_key
                for v in value:
                    if not ID_COLUMN_ENTRY.fullmatch(v) or not col_key(v):
                        return {}, (f"{where}: a 'sanitize.id_columns' entry must be a column "
                                    "header or a glob of at most 64 letters, digits, spaces and "
                                    "_ - . # * ? [ ] !")
            if section == "protected_paths" and key in ("roots", "patterns"):
                for v in value:
                    if ".." in v.split("/"):
                        return {}, f"{where}: protected path '{v}' must have no '..'"
    return data, ""


def _check_paths(cfg: Config) -> str:
    for lst in cfg.command_lists:
        for e in lst:
            if "\0" in e:  # before any path call
                return f"[broker] commands entry {e!r} holds a NUL character"
            if "/" in e and not e.startswith("@") and not os.path.expanduser(e).startswith("/"):
                return (f"[broker] commands entry '{e}' must be absolute (or start with ~/): "
                        "a relative one would be read against the broker's own folder")
    for p in cfg.roots + cfg.patterns:
        if not p.startswith("/"):
            return f"protected path '{p}' must be absolute (or start with ~/)"
        parts = p.split("/")
        if ".." in parts or os.path.normpath(p) == "/":
            return f"protected path '{p}' must be below / and have no '..'"
        if "$" in p:
            return f"protected path '{p}' may use only $HOME as a variable"
    for p in cfg.roots:
        if any(ch in p for ch in "*?["):
            return f"root '{p}' has a wildcard; put it under 'patterns'"
    from phiward.inventory import normalize
    # numbered by the place in the user file (`remote_roots` drops a repeated entry), so the
    # step never points at a good root
    places = (cfg.remote_root_entries if len(cfg.remote_root_entries) == len(cfg.remote_roots)
              else range(1, len(cfg.remote_roots) + 1))
    for i, p in zip(places, cfg.remote_roots):
        if not p.startswith("/"):  # a path on the remote host: no ~ or $HOME to expand here
            return (f"[remote] roots entry {i} must be an absolute path on the remote host: "
                    "write the remote's absolute path (or ALIAS:/path for one alias)")
        if not remote_root_parts(normalize(p)):  # its mask would never match
            return (f"[remote] roots entry {i} names no folder (such as `/`), so it would mask "
                    "nothing: remove that entry from [remote] roots of your user config, or "
                    "write a protected folder on the remote host in its place")
    for d in cfg.allowed_domains:
        why = domain_problem(d)
        if why:
            return f"[network] allowed_domains entry '{d}' {why}"
    for n in cfg.launch_private_networks:
        from phiward import netproxy
        why = netproxy.private_network_problem(n)
        if why:
            return f"[launch] private_networks entry '{n}' {why}"
    for p in cfg.launch_write_to:
        if not p.startswith("/") or ".." in p.split("/"):
            return f"[launch] write_to entry '{p}' must be absolute (or start with ~/) and have no '..'"
    for p in cfg.sanitize_scan_allow:
        if not p.startswith("/"):
            return f"[sanitize] scan_allow entry '{p}' must be absolute (or start with ~/)"
    for p in cfg.no_phi_folders:  # text only: the hook checks the one entry that matches
        if not p.startswith("/"):
            return f"[no_phi] folders entry '{p}' must be absolute (or start with ~/)"
    for e in cfg.shell_group_writable_ok:
        g, _sep, folder = e.partition(":")
        if not g or not folder.startswith("/"):
            return (f"[shell] group_writable_ok entry '{e}' must be a group, a `:` and an "
                    "absolute folder (or one that starts with ~/)")
    if cfg.ssh_config and not cfg.ssh_config.startswith("/"):
        return "[copy] ssh_config must be absolute (or start with ~/)"  # else the agent's folder
    from phiward import pathmatch
    for p in cfg.patterns:
        why = pathmatch.problem(p)
        if why:
            return f"pattern '{p}' cannot be used: {why}"
    return ""


def inside(path: str, folder: str) -> bool:
    return pathid.inside(path, folder)


def _folded(path: str) -> List[str]:
    return list({pathid.fold(v) for v in pathid.spellings(path)})


def _deny_inside(a: str, b: str) -> bool:
    """Whether `a` is `b` or inside it, in any spelling the file system treats as equal (a deny
    decision folds broadly: case and Unicode form on macOS)."""
    return any(inside(x, y) for x in _folded(a) for y in _folded(b))


def grant_problem(full: str, cfg: "Config", env: Optional[Dict[str, str]] = None) -> str:
    """Why the resolved folder `full` may not be a write place, or ""."""
    env = os.environ if env is None else env
    if os.path.normpath(full) == "/":
        return "it is /"
    later = runs_later_problem(full, env)
    if later:
        return later
    # a grant may sit inside a protected root (what is written there stays protected), never
    # above one, and never in a derived protected folder (a `.git`) or a pattern match
    for r in cfg.roots:
        if _deny_inside(r, full):
            return "it holds a protected path; grant a folder inside it instead"
    for r in cfg.derived_roots + [_pattern_prefix(p) for p in cfg.patterns]:
        if _deny_inside(full, r) or _deny_inside(r, full):
            return "it is above or inside a derived protected folder or a pattern match"
    # the files that decide what is masked: a gateway command must not rewrite them
    for f in list(cfg.names_from) + [p for p in cfg.packs if "/" in p]:
        if _deny_inside(os.path.realpath(os.path.expanduser(f)), full):
            return "it holds a names or pack file of the config"
    for g in guard_files(env) + [spool_dir(env)]:
        if _deny_inside(full, g) or _deny_inside(g, full):
            return "it holds, or is inside, a phiward file or folder"
    return ""


def runs_later_problem(full: str, env: Optional[Dict[str, str]] = None) -> str:
    """Why the folder `full` is a place where your own tools load code or settings later, so
    the gateway may not write there, or "". A protected root here stays protected; gateway
    commands just cannot write in it."""
    env = os.environ if env is None else env
    home = pathid.home(env)
    # HOME, and the account's home folder when HOME is another one (a job's own HOME): the
    # account's own tools load code from its dot-folders, whatever HOME a job set
    for h in pathid.homes(env):
        if _deny_inside(h, full):
            return "it is the home folder or above it (startup and settings files live there)"
        if _deny_inside(full, h):
            rel = os.path.relpath(pathid.canon(full), pathid.canon(h))
            top = rel.split("/")[0]
            if top.startswith("."):
                return ("it is in a dot-folder of the home folder (startup and settings files "
                        "live there)")
            if pathid.fold(top) == pathid.fold("Library"):
                return "it is in ~/Library (settings and login items live there)"
    # and phiward's state and record, setup's claude-env, Claude Code's own install, in both
    for d in sandbox_denied(env):
        if _deny_inside(full, d) or _deny_inside(d, full):
            return f"it holds, or is inside, {d} (phiward's state or the programs it runs)"
    path = env.get("PATH")
    for entry in [] if path is None else path.split(":"):
        if path_entry_unknown(entry):
            return PATH_UNKNOWN
        if _deny_inside(full, entry) or _deny_inside(entry, full):
            if _deny_inside(home, entry):
                return PATH_HOME
            return "it is a PATH folder, or holds or is inside one (programs you run live there)"
    return ""


def path_entry_unknown(entry: str) -> bool:
    """Whether the PATH entry names a folder that cannot be known here, so it fails closed: an
    empty or relative entry names the folder the shell stands in (the operator may stand in the
    project or a write place later), and a `..` part leads wherever a link on the way leads (one
    the session can make). runs_later_problem and launch's project check
    (wholetool._path_entry_inside) both use it."""
    return not entry.startswith("/") or ".." in entry.split("/")


# runs_later_problem's PATH refusals that name the step (an unset PATH checks nothing); launch
# says PATH_UNKNOWN too (wholetool.PATH_RELATIVE)
PATH_UNKNOWN = ("PATH holds an empty or relative entry, or one with `..` (a leading or trailing "
                "`:`, `::`, `.`, a name without a leading `/`, a `..` part): it names a folder by "
                "where your shell stands or by a link on the way, so programs there could run "
                "later; remove it from PATH, then start Claude Code or your terminal again")
PATH_HOME = ("PATH holds your home folder or a folder above it, so every folder below that "
             "entry counts as inside a PATH folder (programs there load code from their "
             "subfolders); take that entry off PATH and keep programs in ~/bin")


def no_phi_match(cfg: "Config", project: str,
                 env: Optional[Dict[str, str]] = None) -> Tuple[str, str]:
    """(the `[no_phi] folders` entry that is the folder `project`, why it is not relaxed or
    ""), or ("", "") when no entry is it. Entries are exact: a subfolder is no match. Only the
    matching entry is checked, so a missing or moved entry relaxes nothing and costs nothing.
    It fails closed: a link on the entry's path, a place `launch` would refuse as a project
    (`wholetool._project_problem`, which has no PATH test), or a folder inside or above a
    protected path is not relaxed."""
    env = dict(os.environ if env is None else env)
    if not cfg.no_phi_folders or not project or not project.startswith("/"):
        return "", ""
    names = (os.path.normpath(project), os.path.realpath(project))
    entry = next((e for e in cfg.no_phi_folders if e in names), "")
    if not entry:
        return "", ""
    if os.path.realpath(entry) != entry:
        return entry, "it has a link on its path"
    if not os.path.isdir(entry):
        return entry, "it is not a folder"
    from phiward import paths, wholetool
    why = wholetool._project_problem(entry, env)  # PATH-free: PATH concerns launch only
    if why:
        return entry, why
    rel = paths.ProtectedSet(cfg.all_roots, cfg.patterns).relation(entry)
    return entry, f"it is {rel} a protected path" if rel else ""


def _pattern_prefix(pattern: str) -> str:
    cut = min([i for i in (pattern.find("*"), pattern.find("?"), pattern.find("[")) if i >= 0]
              or [len(pattern)])
    return os.path.dirname(pattern[:cut]) if cut < len(pattern) else pattern


def _resolve_write_to(cfg: "Config", env: Dict[str, str]) -> str:
    named, cfg.write_to = cfg.write_to, []
    for w in named:
        if not w.startswith("/"):
            return f"[broker] write_to '{w}' must be absolute (or start with ~/)"
        full = os.path.realpath(w)
        if not os.path.isdir(full):
            cfg.write_to_missing += 1
            continue
        written = os.path.normpath(w)
        # an allow decision: exact on a case-sensitive volume, folded only where the volume
        # folds
        same = (full == written) if pathid.case_sensitive(full) else \
            pathid.fold(full) == pathid.fold(written)
        if not same:
            # a link on the way: whoever can change the link would choose the place
            cfg.write_to_linked += 1
            continue
        why = grant_problem(full, cfg, env)
        if not why and os.path.isdir(os.path.join(full, ".claude")):
            # skipped, not a problem: anyone who can make the folder could otherwise stop every
            # guarded action; doctor counts it
            cfg.write_to_claude += 1
            continue
        if why:
            return f"[broker] write_to '{w}' may not be granted: {why}"
        full = pathid.canon(full)  # stored in the file system's own spelling (step 3)
        if full not in cfg.write_to:
            cfg.write_to.append(full)
    return ""


def launch_write_to_entries(env: Optional[Dict[str, str]] = None) -> List[str]:
    """The `[launch] write_to` folders of the user file alone (realpath'd, missing ones too),
    for what treats them as agent-writable in every project (the broker's PATH filter,
    `pseudonymize`). Read with `load`'s own reader and checks. A user file that cannot be read
    or checked gives `["/"]`: every folder counts as agent-writable (fail closed)."""
    env = os.environ if env is None else env
    user = user_config_path(env)
    if not os.path.lexists(user):
        return []  # not written yet (setup names it first): it lists nothing
    try:
        raw, _ = _toml.load_file(user, follow=True)
    except (OSError, UnicodeDecodeError, _toml.TomlError):
        return ["/"]
    data, why = _check(raw, user)
    if why:
        return ["/"]
    out: List[str] = []
    for v in data.get("launch", {}).get("write_to", []):
        v = _expand_root(v, pathid.home(env))
        if not v.startswith("/") or ".." in v.split("/"):
            return ["/"]
        real = os.path.realpath(v)
        if real not in out:
            out.append(real)
    return out


def stricter(a: str, b: str) -> str:
    return a if UNRESOLVED.index(a) >= UNRESOLVED.index(b) else b


def _merge(cfg: Config, data: Dict[str, Dict[str, Any]], home: str, repo: bool) -> None:
    if repo:
        data = {sec: dict(keys) for sec, keys in data.items()}
        for sec, key in sorted(USER_ONLY):
            if key in data.get(sec, {}):
                del data[sec][key]
                if f"{sec}.{key}" not in cfg.ignored:
                    cfg.ignored.append(f"{sec}.{key}")
        packs = data.get("sanitize", {}).get("packs", [])
        if any("/" in p for p in packs):  # a pack file is code the agent could write
            data["sanitize"]["packs"] = [p for p in packs if "/" not in p]
            if "sanitize.packs (files)" not in cfg.ignored:
                cfg.ignored.append("sanitize.packs (files)")
    pp = data.get("protected_paths", {})
    for key, target, mine in (("roots", cfg.roots, cfg.user_roots),
                              ("patterns", cfg.patterns, cfg.user_patterns)):
        for r in pp.get(key, []):
            r = os.path.normpath(_expand_root(r, home))
            if r not in target:
                target.append(r)
            if not repo and r not in mine:
                mine.append(r)
    for v in pp.get("snapshot_names", []):  # adds protection: allowed in a repo file too
        if "/" not in v and v not in cfg.snapshot_names:
            cfg.snapshot_names.append(v)
    if "unresolved" in pp:
        cfg.unresolved = stricter(cfg.unresolved, pp["unresolved"]) if repo else pp["unresolved"]
    san = data.get("sanitize", {})
    if repo and san.get("packs") and not cfg.packs:
        # a repo file adds packs to the user's (or to the default), never replaces them: an
        # empty list means the default, and a repo list would otherwise turn it off
        from phiward.sanitize import DEFAULT_PACKS
        cfg.packs.extend(DEFAULT_PACKS)
    for key, target in (("packs", cfg.packs), ("names_from", cfg.names_from),
                        ("patterns", cfg.sanitize_patterns)):
        for v in san.get(key, []):
            if key == "names_from":
                v = _expand_root(v, home)
            if v not in target:
                target.append(v)
            if key == "packs" and not repo and v not in cfg.user_packs:
                cfg.user_packs.append(v)
    if "subjects" in san:  # USER_ONLY: a repo file's value is ignored (listed in cfg.ignored)
        cfg.sanitize_subjects = san["subjects"]
    if "table" in san:  # USER_ONLY: a repo file's value is ignored (listed in cfg.ignored)
        cfg.sanitize_table = bool(san["table"])
    if san.get("id_columns"):  # USER_ONLY; checked in _check
        from phiward.sanitize import col_key
        for v in san["id_columns"]:
            if col_key(v) not in cfg.sanitize_id_columns:
                cfg.sanitize_id_columns.append(col_key(v))
    cfg.sanitize_mrn_digits = san.get("mrn_digits", cfg.sanitize_mrn_digits)  # USER_ONLY
    cfg.sanitize_pictures = san.get("pictures", cfg.sanitize_pictures)  # USER_ONLY
    cfg.sanitize_examples.extend(san.get("examples", []))  # USER_ONLY: made-up values
    for v in san.get("scan_allow", []):  # USER_ONLY; absolute (checked in _check_paths)
        v = _expand_root(v, home)
        v = os.path.normpath(v) if v.startswith("/") else v
        if v not in cfg.sanitize_scan_allow:
            cfg.sanitize_scan_allow.append(v)
    if "inventory_limit" in san:
        # tighten only: a repo file can lower the limit, never raise it
        lim = san["inventory_limit"]
        cfg.inventory_limit = min(cfg.inventory_limit, lim) if repo else lim
    rm = data.get("remote", {})
    if "use_shared_connection" in rm:  # USER_ONLY
        cfg.use_shared_connection = bool(rm["use_shared_connection"])
    if "push_limit_gib" in data.get("copy", {}):  # USER_ONLY
        cfg.push_limit_gib = max(0, int(data["copy"]["push_limit_gib"]))
    for key, target in (("hosts", cfg.remote_hosts), ("commands", cfg.remote_commands),
                        ("roots", cfg.remote_roots)):
        for n, v in enumerate(rm.get(key, []), 1):
            if key == "roots":
                host, v = split_remote_root(v)
                v = os.path.normpath(v)
                if (host, v) not in cfg.remote_root_hosts:
                    cfg.remote_root_hosts.append((host, v))
            if v not in target:
                target.append(v)
                if key == "roots":
                    cfg.remote_root_entries.append(n)
    br = data.get("broker", {})
    for v in br.get("write_to", []):  # only from the user file (USER_ONLY); checked in load()
        v = os.path.normpath(_expand_root(v, home))
        if v not in cfg.write_to:
            cfg.write_to.append(v)
    if "net" in br:
        cfg.net = br["net"]
    if "max_output_lines" in br:
        m = br["max_output_lines"]
        cfg.max_output_lines = min(cfg.max_output_lines, m) if repo else m
    if "commands" in br:
        # a repo list can only narrow: a program must be in every list that is set
        cfg.command_lists.append([str(v) for v in br["commands"]])
        if not repo:
            cfg.user_commands = cfg.command_lists[-1]
    for v in data.get("launch", {}).get("pass_env", []):
        if v not in cfg.launch_pass_env:
            cfg.launch_pass_env.append(v)
    for v in data.get("launch", {}).get("private_networks", []):  # USER_ONLY
        if v not in cfg.launch_private_networks:
            cfg.launch_private_networks.append(v)
    if "keep_transcripts" in data.get("launch", {}):  # USER_ONLY
        cfg.launch_keep_transcripts = bool(data["launch"]["keep_transcripts"])
    for v in data.get("launch", {}).get("write_to", []):  # USER_ONLY; form: _check_paths
        v = _expand_root(v, home)
        v = v if ".." in v.split("/") else os.path.normpath(v)  # `..` stays for the check
        if v not in cfg.launch_write_to:
            cfg.launch_write_to.append(v)
    if "best_effort" in data.get("shell", {}):  # USER_ONLY
        cfg.shell_best_effort = bool(data["shell"]["best_effort"])
    if "old_bubblewrap" in data.get("shell", {}):  # USER_ONLY
        cfg.shell_old_bubblewrap = bool(data["shell"]["old_bubblewrap"])
    for v in data.get("shell", {}).get("group_writable_ok", []):  # USER_ONLY; form: _check_paths
        g, sep, folder = v.partition(":")
        v = f"{g}{sep}{_expand_root(folder, home)}" if sep else v
        if v not in cfg.shell_group_writable_ok:
            cfg.shell_group_writable_ok.append(v)
    for v in data.get("no_phi", {}).get("folders", []):  # USER_ONLY; absolute (_check_paths)
        v = _expand_root(v, home)
        v = os.path.normpath(v) if v.startswith("/") else v
        if v not in cfg.no_phi_folders:
            cfg.no_phi_folders.append(v)
    nw = data.get("network", {})
    if "limit" in nw:  # USER_ONLY
        cfg.network_limit = bool(nw["limit"])
    for v in nw.get("allowed_domains", []):  # USER_ONLY
        if v not in cfg.allowed_domains:
            cfg.allowed_domains.append(v)
    if "ssh_config" in data.get("copy", {}):
        cfg.ssh_config = os.path.normpath(_expand_root(data["copy"]["ssh_config"], home))

    for v in data.get("copy", {}).get("remotes", []):
        if v not in cfg.remotes:
            cfg.remotes.append(v)
    for v in data.get("git", {}).get("protected_branches", []):
        if v not in cfg.protected_branches:
            cfg.protected_branches.append(v)


def load(cwd: str, env: Optional[Dict[str, str]] = None) -> Config:
    """The combined config for a tool call whose working folder is `cwd`."""
    env = os.environ if env is None else env
    home = pathid.home(env)
    cfg = Config()
    places = []
    user = user_config_path(env)
    if env.get("PHIWARD_CONFIG") and not os.path.isabs(user):
        cfg.problem = f"$PHIWARD_CONFIG must be an absolute path: {user}"
        return cfg
    if env.get("PHIWARD_CONFIG") and not os.path.isfile(user):
        cfg.problem = f"$PHIWARD_CONFIG names no file: {user}"
        return cfg
    if not env.get("PHIWARD_CONFIG") and not os.path.lexists(user) and \
            os.path.lexists(legacy_user_config_path(env)):
        cfg.problem = ("the user config is still at ~/.config/agent-guards/config.toml (the name "
                       "before phiward); move that folder to ~/.config/phiward")
        return cfg
    if os.path.isfile(user):
        places.append(user)
    repo = find_repo_config(cwd)
    if repo and os.path.basename(repo) == LEGACY_REPO_FILE:
        cfg.problem = (f"a repo config has the name before phiward ({LEGACY_REPO_FILE}); rename "
                       f"it to {REPO_FILE}")
        return cfg
    if repo and repo not in places:
        places.append(repo)
    for place in places:
        is_repo = place != user
        detail = ""
        try:
            if is_repo:
                from phiward import paths
                pset = paths.ProtectedSet(cfg.roots, cfg.patterns)
                if pset.relation(place) == paths.INSIDE or \
                        pset.relation(os.path.dirname(place)) == paths.INSIDE:
                    raise OSError("it is inside a protected path")
            raw, _ = _toml.load_file(place, follow=not is_repo)
        except (OSError, UnicodeDecodeError) as exc:
            detail = f"{place} cannot be read ({type(exc).__name__}: {exc})"
        except _toml.TomlError as exc:
            detail = f"{place} does not parse: {exc}"
        else:
            data, detail = _check(raw, place)
        if detail:
            if is_repo:
                cfg.problem = (f"{place}: the repo config cannot be used (it is not a plain "
                               "file, it is in a protected place, or it has an error); the "
                               "operator sees why with `phiward doctor --show-paths`")
                cfg.problem_detail = detail
            else:
                cfg.problem = detail
            return cfg
        # The user's value (default deny) is the floor; a repo file can only make it stricter.
        _merge(cfg, data, home, repo=place != user)
        cfg.files.append(place)
    cfg.problem = _check_paths(cfg)
    cfg.cache_dir = cache_dir(env)
    if cfg.has_protected_paths and not cfg.problem:
        cfg.derived_roots.append(cfg.cache_dir)
        spool = os.path.realpath(spool_dir(env))

        def sane(d: str) -> bool:
            if "\0" in d or not _sane_git_dir(d, home):  # the NUL check before any path call
                return False
            real = os.path.realpath(d)
            return (not inside(spool, real) and
                    not inside(real, spool) and not any(inside(r2, d) for r2 in cfg.roots))

        for r in cfg.roots:
            for g in enclosing_git_dirs(r):
                found = git_dirs(g)
                # the .git itself when it is a folder or file in place; a .git that is a link,
                # and folders read out of a .git file, only when they look like git folders and
                # are not system, home, spool or root folders. No
                # dependence on the caller's working folder (finding 11).
                first = [found[0]] if not os.path.islink(found[0]) or sane(found[0]) else []
                keep = first + [d for d in found[1:] if sane(d)]
                for d in keep:
                    if d not in cfg.derived_roots:
                        cfg.derived_roots.append(d)
        # old copies (snapshot folders) and other mounts of the same data
        from phiward import fsinfo
        prefixes = [_pattern_prefix(p) for p in cfg.patterns]
        linux = sys.platform.startswith("linux")
        if linux:
            # an overlay whose folders cannot be read may show protected data: its own mount
            # point is protected, nothing else stops
            for d in fsinfo.unknown_overlays():
                if d not in cfg.derived_roots:
                    cfg.derived_roots.append(d)
        # repeat until nothing new is found: an alias of an alias, a snapshot above an alias
        todo = cfg.roots + prefixes + list(cfg.derived_roots)
        done: List[str] = []
        while todo and len(done) < 1000:
            r = todo.pop(0)
            if r in done:
                continue
            done.append(r)
            extra = fsinfo.snapshot_dirs(r, cfg.snapshot_names)
            if linux:
                extra += [a for a in fsinfo.alias_paths(r) if os.path.lexists(a)]
            for d in extra:
                if d not in cfg.roots and d not in cfg.derived_roots:
                    cfg.derived_roots.append(d)
                    todo.append(d)
        cfg.found_derived = list(cfg.derived_roots)
        # pinned by the operator (phiward pin): never removed by what is found now
        from phiward import pin
        pinned, bad = pin.pins_view(env)  # one read of each pins file
        for d in pinned:
            if d not in cfg.roots and d not in cfg.derived_roots and os.path.lexists(d):
                cfg.derived_roots.append(d)
        # fail closed: the folders a pins file that cannot be read pins would not be
        # protected. No problem_detail: that names a repo config's problem (promptscan);
        # `doctor --show-paths` names these files itself.
        if pin.pins_folder(env) in bad:
            cfg.problem = ("the pins folder (pinned/ next to the user config) cannot be listed, "
                           "or its files kept changing while they were read, so the folders "
                           "pinned there would not be protected: the operator "
                           "runs `phiward doctor --show-paths` in their own terminal, which "
                           "names it, and makes it a folder of theirs that they can read, "
                           "holding the nodes' pins files")
        elif bad:
            cfg.problem = (f"{len(bad)} pins file(s) cannot be read, so the folders they pin "
                           "would not be protected: the operator runs `phiward doctor "
                           "--show-paths` in their own terminal, which names them and says "
                           "why (a node's file that is a link, or a `[pinned] derived` that "
                           "is not a list of folders, each starting with /, counts as one "
                           "that cannot be read), and repairs each one (an editor shows "
                           "what it holds). Only one that cannot be repaired is replaced with "
                           "an empty file; the operator "
                           "adds the folders they know it pinned to a `[pinned] derived` list "
                           "there by hand (`phiward pin` adds back only the folders it finds), "
                           "then runs `phiward pin` on its node at once: until then its node "
                           "approves nothing" + (
                               ". pinned.toml (the file from before) belongs to no node: after "
                               "an empty file there, `phiward pin` runs on each node that has no "
                               "file of its own in pinned/" if pin.pins_path(env) in bad else ""))
    if not cfg.problem:
        cfg.problem = _resolve_write_to(cfg, env)
    return cfg
