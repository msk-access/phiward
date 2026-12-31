"""The one list of what no agent may read besides the protected data: credentials,
ticket caches and keytabs, SSH keys the ssh configs name, histories, the Trash, other tools'
logins, local IPC sockets. `launch` hides it from the whole tool, the gateway from every command,
`phiward install claude` writes it into Claude Code's sandbox and permission rules, and the hook
refuses it to the file tools. Standard library only: the hook imports it on every call."""

import os
import platform
import re
import sys
from typing import Dict, Iterator, List, Optional, Sequence

from phiward import config, pathid


def _inside(p: str, folder: str) -> bool:
    return pathid.inside(p, folder)

CREDENTIALS = (".ssh", ".aws", ".kube", ".config/gh", ".netrc", ".gnupg", ".docker/config.json",
               ".config/gcloud", ".azure", ".git-credentials", ".config/git/credentials",
               ".claude/.credentials.json", ".phiward/carryover", ".agent-guards", ".pgpass", ".npmrc", ".pypirc", ".irods",
               ".config/rclone", ".cargo/credentials", ".cargo/credentials.toml",
               ".m2/settings.xml", ".gradle/gradle.properties", ".claude", ".claude.json",
               ".vault-token", ".terraform.d", ".config/op", ".s3cfg", ".boto", ".config/hub",
               ".config/glab-cli", ".databrickscfg", ".snowsql",
               # other agent tools' logins and the Claude app
               ".codex", ".gemini", ".config/Claude", "Library/Application Support/Claude",
               # browser profiles: cookies and saved logins
               "Library/Application Support/Google/Chrome", "Library/Application Support/Firefox",
               "Library/Application Support/Microsoft Edge", "Library/Application Support/BraveSoftware",
               "Library/Safari", "Library/Cookies", ".mozilla", ".config/google-chrome",
               ".config/chromium", ".config/BraveSoftware", ".config/microsoft-edge",
               # what the operator typed and read: a history holds paths, names and tokens
               ".zsh_history", ".zsh_sessions", ".bash_history", ".bash_sessions", ".sh_history",
               ".python_history", ".Rhistory", ".julia/logs", ".ipython", ".lesshst", ".viminfo",
               ".psql_history", ".mysql_history", ".sqlite_history", ".node_repl_history",
               ".local/share/fish", ".local/state/nvim", ".Trash", ".local/share/Trash",
               # macOS QuickLook thumbnails of the operator's files
               "Library/Caches/com.apple.QuickLook.thumbnailcache",
               # Linux thumbnails and recent-file lists; R and pip settings that hold tokens
               ".cache/thumbnails", ".thumbnails", ".local/share/recently-used.xbel",
               ".Renviron", ".config/pip", ".pip", ".local/share/jupyter/runtime",
               # more tokens and histories
               ".cache/huggingface/token", ".huggingface", ".config/github-copilot",
               ".terraformrc", ".histfile", ".subversion/auth", ".config/sops", ".globus",
               "Library/Keychains",
               # research data services and container registries
               ".ncbi", ".basespace", ".synapseConfig", ".dnanexus_config", ".nextflow/secrets",
               ".apptainer", ".singularity", ".config/containers/auth.json",
               ".local/share/uv/credentials", ".kaggle",
               # copies of Claude Code's login file that `phiward mcp wrap` keeps
               ".phiward/backups",
               # more agent tools, database and service logins, and a shell history store
               ".copilot", ".cursor", ".my.cnf", ".mylogin.cnf", ".local/share/atuin",
               ".config/ngrok", ".gem/credentials", ".composer/auth.json",
               ".config/pypoetry/auth.toml", ".oci", ".pulumi", ".tsh", ".yarnrc.yml", ".jupyter",
               # more browsers and apps that keep logins and cookies
               "Library/Application Support/Chromium", "Library/Application Support/Arc",
               "Library/Application Support/Slack", "Library/Application Support/Code",
               ".config/Code", ".config/Slack")

# what a Claude Code session itself needs from its own folder (memory, plans, skills, saved tool
# output): in a session that is not launched (Mode A) only its login files and the conversations
# kept there (STORES) are hidden, not the whole folder
OWN_CONFIG = (".claude", ".claude.json")

# what Claude Code keeps of the conversations of every project, as plain text: transcripts, saved
# tool output and memory (`projects`, a folder for each project), typed prompts, pasted text, copies
# of changed files, reports. A session's file tools open its own part of `projects` (`own_folders`)
STORES = ("projects", "history.jsonl", "paste-cache", "file-history", "usage-data", "image-cache",
          "feedback-bundles")

def credentials(env: Dict[str, str], cfg: Optional[config.Config] = None,
                write_to: bool = True, own_config: bool = True,
                account: bool = True) -> List[str]:
    """What no session may read, besides the protected paths: credentials, histories, the
    Trash, Kerberos caches and keytabs, SSH keys named outside ~/.ssh, and the gateway's
    write_to folders (what the gateway writes there is unmasked).
    Claude Code's own folder is `$CLAUDE_CONFIG_DIR` when that is set, else `~/.claude`, and
    each folder in phiward's record of them (`recorded`): hidden whole, or only its login files
    when it is the home folder or above it. `own_config=False` (Mode A): of Claude Code's own
    folder, only its login files and `STORES`; of each recorded folder, only its sign-in token file (a
    temporary or a job's profile that signs in by a variable has none, so no session is refused
    for it); none when the record cannot be read (the hook refuses then, before any guard).
    Under each home folder (`pathid.homes`): `HOME`, and the account's own when `HOME` is another
    folder (a job's own HOME runs as the account, which can read the account's credentials);
    `account=False` leaves the account's out (the committed project file, the same for every
    writer). Mode A leaves the account's `.claude.json` readable as another profile's."""
    home = pathid.home(env)
    homes = pathid.homes(env) if account else [home]
    names = [c for c in CREDENTIALS if own_config or c not in OWN_CONFIG]
    out = [os.path.join(h, c) for h in homes for c in names]
    conf = pathid.claude_config_dir(env) or os.path.join(home, ".claude")
    if not own_config:
        out += _logins(conf, home)
        try:
            others = recorded(env)
        except RecordError:
            others = []
        others += account_claude(env)
        out += [t for t in dict.fromkeys(os.path.join(c, ".credentials.json") for c in others)
                if t not in out]
    else:
        # the copy Claude Code keeps of ~/.claude.json, which is not in a config folder
        out += [os.path.join(h, ".claude.json.backup") for h in homes]
        for c in [conf] + recorded(env) + account_claude(env):
            whole = _whole(c, home)
            # Claude Code's own folder as a whole, wherever CLAUDE_CONFIG_DIR puts it; the home
            # folder or above it: hidden whole, it would hide everything; its login files
            more = [os.path.normpath(c), whole] if whole else _logins(c, home)
            out += [p for p in dict.fromkeys(more) if p not in out]
    # the broker's log holds the real exit status of gateway commands
    from phiward import service
    out += [service.log_folder(h) for h in homes]
    out += _kerberos_caches(env)
    for h in homes:  # what each home's ssh config names (the account's own ssh reads its own)
        out += [p for p in _ssh_identity_files(dict(env, HOME=h), cfg) if p not in out]
    if cfg is not None and write_to:
        out += [w for w in cfg.write_to if w not in out]
    return out


def profile_logins(env: Dict[str, str]) -> List[str]:
    """The login files and `STORES` of every Claude Code profile phiward knows (~/.claude and each
    recorded folder; none recorded when the record cannot be read): `install` writes the same wiring
    into each profile's settings, so each profile's own session finds its own login files denied."""
    home = pathid.home(env)
    try:
        confs = [os.path.join(home, ".claude")] + recorded(env)
    except RecordError:
        confs = [os.path.join(home, ".claude")]
    confs += account_claude(env)
    return list(dict.fromkeys(p for c in confs for p in _logins(c, home)))


def account_claude(env: Dict[str, str]) -> List[str]:
    """`~/.claude` of the account's home folder when `HOME` is another folder (a job's own
    HOME): Claude Code's default profile, which no record names. Else none."""
    acct = _other_account_home(env)
    return [os.path.join(acct, ".claude")] if acct else []


def _logins(conf: str, home: str) -> List[str]:
    """The login files of a Claude Code config folder, the copies Claude Code keeps, and its
    `STORES` (without `projects` when it is the home folder or above it: `~/projects` is a common
    place for code)."""
    return [os.path.join(conf, ".credentials.json"), os.path.join(conf, ".claude.json"),
            os.path.join(home, ".claude.json"), os.path.join(conf, "backups"),
            os.path.join(home, ".claude.json.backup"), os.path.join(conf, ".claude.json.backup")
            ] + [os.path.join(conf, n) for n in STORES if n != "projects" or _whole(conf, home)]


def stores(env: Optional[Dict[str, str]] = None) -> List[str]:
    """The `STORES` of every Claude Code profile phiward knows, this session's first. The hook refuses
    them all; the confinement check asks only for this session's (`credentials`), so a profile that is
    new since the last `install` stops no other profile's shell."""
    env = dict(os.environ) if env is None else env
    home = pathid.home(env)
    conf = pathid.claude_config_dir(env) or os.path.join(home, ".claude")
    return [p for p in dict.fromkeys(_logins(conf, home) + profile_logins(env))
            if os.path.basename(p) in STORES]


def for_rules(hidden_paths: List[str]) -> List[str]:
    """`hidden_paths` for Claude Code's Read and Edit deny rules: without the `projects` folders,
    where the file tools open the session's own memory and saved output (the hook refuses the rest)."""
    folders = [p for p in stores() if os.path.basename(p) == "projects"]
    return [p for p in hidden_paths if p not in folders]


def own_folder(project: str, conf: str) -> str:
    """Where Claude Code, with the config folder `conf`, keeps the conversations of `project`."""
    return os.path.join(conf, "projects", re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(project)))


def main_work_trees(project: str) -> List[str]:
    """`project`, and the folder that names the memory its work trees share: the main work tree of the
    nearest repository, or a bare repository itself (measured with Claude Code 2.1.327). A `.git` file
    counts only as git counts it, since a session can write one."""
    from phiward import claude_settings
    top = os.path.realpath(project)
    for dot in config.enclosing_git_dirs(project):
        if not os.path.isdir(dot) or claude_settings._is_repository(dot):
            return list(dict.fromkeys([top, claude_settings._repo_root(dot, pathid.home(), bare=True) or top]))
    return [top]


def own_folders(project: str, transcript: str = "") -> "re.Pattern[str]":
    """Finds a path in this session's own part of `projects`: the folder of its transcript (else the
    project's), the folder beside it for connector downloads (`<name>.<hash>`), and its memory. A path
    in a text with a `..` after it is not found: it may lead out. Nor is one with a wildcard right after
    the name: `<own>*` also names `<own>-2`."""
    conf = pathid.claude_config_dir() or os.path.join(pathid.home(), ".claude")
    folder = os.path.join(conf, "projects")
    mine = own_folder(project, conf)
    at = os.path.dirname(transcript)
    if transcript and os.path.realpath(os.path.dirname(at)) == os.path.realpath(folder):
        mine = at
    names = [re.escape(os.path.basename(mine)) + r"(?:\.[A-Za-z0-9]+)?"]
    names += [re.escape(os.path.basename(own_folder(t, conf))) + "/memory" for t in main_work_trees(project)]
    places = "|".join(re.escape(p) for p in dict.fromkeys((folder, os.path.realpath(folder))))
    return re.compile(rf"(?:{places})/(?:{'|'.join(names)})(?![\w*?\[{{-]|[@!+]\(|\.\w)(?![^\n]*/\.\.(?:\W|$))")


def temp_roots(env: Optional[Dict[str, str]] = None) -> List[str]:
    """Claude Code's temp folders, there or not: `claude-<uid>` in `$CLAUDE_CODE_TMPDIR`, else in `/tmp` (on
    Linux in `$TMPDIR` when that is set). A program Claude Code starts may have that folder as `TMPDIR`. As
    written (`/tmp/...`): a text names them so, and `paths.ProtectedSet` adds where a link leads."""
    env = dict(os.environ) if env is None else env
    name = f"claude-{os.getuid()}"
    bases = [os.path.normpath(b) for b in (env.get("CLAUDE_CODE_TMPDIR", ""), env.get("TMPDIR", ""), "/tmp") if b.startswith("/")]
    found = [b if os.path.basename(b) == name else os.path.join(b, name) for b in bases]
    return list({os.path.realpath(p): p for p in found}.values())


def others_temp(project: str, transcript: str = "", scratchpad: str = "") -> List[str]:
    """What is there now, in Claude Code's temp folders, of other projects and sessions. A project's folder
    (`<name>/<session>/`: output of background commands, scratch files) has the name it has in `projects`;
    the desktop app's scratch folders (`s/<number>/`) name no project; `bash-edit-diff` holds copies of the
    files that commands changed. A session keeps the folder it started in when it moves to another project,
    and works in a project that lies in one of these."""
    own = (os.path.basename(own_folder(project, "")), os.path.basename(os.path.dirname(transcript)))
    session = (os.path.splitext(os.path.basename(transcript))[0], os.path.basename(os.path.dirname(scratchpad)))

    def entries(folder: str) -> List[str]:
        try:
            return [os.path.join(folder, n) for n in os.listdir(folder)]
        except OSError:
            return []
    out: List[str] = []
    for root in temp_roots():
        here, real = os.path.realpath(project), os.path.realpath(root)
        if pathid.inside(here, real):  # the project lies in it: spelled as `root` is
            here = root + here[len(real):]
        for at in entries(root):
            name = os.path.basename(at)
            if name == "bash-edit-diff":
                out.append(at)
            elif name == "s" or name.startswith("-") and name not in own:
                inside = entries(at)
                others = [p for p in inside if os.path.basename(p) not in session and not pathid.inside(here, p)]
                out += others if name == "s" or others != inside else [at]
    return out


def _whole(conf: str, home: str) -> str:
    """`conf` in its canonical spelling when it is hidden whole; "" when it is the home folder
    or above it (only its login files are hidden then)."""
    if not home.startswith("/"):
        return ""
    real = pathid.canon_new(os.path.normpath(conf))
    if _inside(pathid.fold(pathid.canon(home)), pathid.fold(real)):
        return ""
    return real


def config_folders(env: Dict[str, str]) -> List[str]:
    """Claude Code's config folders that `launch` and the gateway hide whole, in their canonical
    spelling: `$CLAUDE_CONFIG_DIR` (else `~/.claude`) and each recorded one, unless it is the
    home folder or above it. A relative value raises (pathid.RelativeConfigDir), a record that
    cannot be read RecordError. `launch` refuses a project or a `[launch] write_to` folder
    inside one: a session could not read what it writes there."""
    home = pathid.home(env)
    conf = pathid.claude_config_dir(env) or os.path.join(home, ".claude")
    out = [_whole(c, home) for c in [conf] + recorded(env)]
    return [c for c in dict.fromkeys(out) if c]


_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

# phiward's record of Claude Code's config folders: a broker started from an older login service
# has an older CLAUDE_CONFIG_DIR, or none; the record names each folder Claude Code was seen with.
# In ~/.phiward, which no session can write (config.sandbox_denied)
RECORD = os.path.join(".phiward", "claude-config-dirs")
RECORD_CAP = 256


class RecordError(OSError):
    """The record of Claude Code's config folders cannot be read or written: what reads it
    refuses (launch and the gateway hide what it names). `account_home`: set when the error is
    the write of a job's `$HOME/.claude` to the account's record (the hook's step names it)."""
    account_home = ""


def record_file(env: Dict[str, str]) -> str:
    return os.path.join(pathid.home(env), RECORD)


def _other_account_home(env: Dict[str, str]) -> str:
    """The account's home folder (the password database) when `HOME` is another folder (a job
    that sets its own HOME), else "" (also when it cannot be found): `pathid.other_home`."""
    return pathid.other_home(env)


def _account_record(env: Dict[str, str]) -> str:
    """The record in the account's home folder, when `HOME` is another folder and phiward's
    folder is there (a broker, setup or install ran there; nothing reads a record that is not
    there), else "". The empty file Claude Code's sandbox holds at a missing `.phiward` is no
    folder of phiward's (`pathid.sandbox_placeholder`)."""
    acct = _other_account_home(env)
    if not acct:
        return ""
    try:
        if pathid.sandbox_placeholder(os.lstat(os.path.join(acct, ".phiward"))):
            return ""
    except OSError:
        return ""
    return os.path.join(acct, RECORD)


def _record_step(path: str) -> str:
    # never "remove it" or "move it aside": while it is missing, gateway commands would not
    # hide the folders still in use. A new file moved over it is never missing or half written.
    # Nothing may add a folder between the new file and the `mv`: it would be dropped
    # `mv` onto a folder, or a link to one, puts the file inside the folder: it is renamed
    # first, and no gateway command may run until the new file is in place
    import shlex
    is_dir = os.path.isdir(path)
    folder = (f"{path} is a folder or a link to one, so it must be renamed, and while it is "
              "gone gateway commands do not hide the recorded folders: stop the phiward broker "
              "on every machine that shares this home folder (Ctrl-C in its terminal, or stop "
              f"its login service), then rename it (`mv {shlex.quote(path)} "
              f"{shlex.quote(path + '.old')}`), then " if is_dir else "")
    again = ". Start the broker again after `phiward doctor` passes" if is_dir else ""
    return (f"close every Claude Code session that uses this home folder (also on other "
            f"machines that share it), and run no launch or install until `phiward doctor` "
            f"passes. Then, in your own terminal, {folder}write a new file next to {path} with "
            f"one absolute folder on each line, with no `..` part (at most {RECORD_CAP}): "
            f"every Claude Code "
            f"config folder you still use. Then `mv` that file over {path} and run "
            f"`phiward doctor`{again}")


def _read(path: str) -> str:
    """The record's text; FileNotFoundError when it is not there, RecordError when it cannot
    be read."""
    from phiward import safeio
    try:  # a plain file only, read without waiting (a FIFO would block)
        return safeio.read_text(path, 1 << 20, follow=True)
    except FileNotFoundError:
        raise
    except (OSError, UnicodeDecodeError) as exc:
        why = exc if isinstance(exc, safeio.UnsafeFile) else type(exc).__name__
        raise RecordError(f"{path} cannot be read ({why}); {_record_step(path)}") from None


def recorded(env: Dict[str, str]) -> List[str]:
    """The folders in the record (none when it is not there), and in the account's home folder's
    record when `HOME` is another folder (`_account_record`): a broker started in the account's
    home folder hides a job's folder. Raises RecordError when one cannot be read or a line is
    not an absolute folder."""
    out = _recorded_at(record_file(env))
    acct = _account_record(env)
    if acct:
        out += [c for c in _recorded_at(acct) if c not in out]
    return out


def _recorded_at(path: str) -> List[str]:
    """The folders in the record at `path` (none when it is not there)."""
    try:
        text = _read(path)
    except FileNotFoundError:
        # none only when the record is not there and the first part of its path that is
        # there is a folder: a link whose target is gone (an unmounted volume), at the record,
        # ~/.phiward or the home folder, may lead to folders still in use
        there = path
        while not os.path.lexists(there) and os.path.dirname(there) != there:
            there = os.path.dirname(there)
        if there == path or not os.path.isdir(there):
            if os.path.islink(there) and there != path:  # no place for a new file there
                raise RecordError(f"{path} cannot be read ({there} is a link whose target is "
                                  f"gone): bring back the target of {there} (mount the volume "
                                  "it is on), then run `phiward doctor`") from None
            why = "is a link whose target is gone" if os.path.islink(there) else "changed"
            raise RecordError(f"{path} cannot be read ({there} {why}); "
                              f"{_record_step(path)}") from None
        try:  # read again: a link the walk went through may have come back meanwhile
            text = _read(path)
        except FileNotFoundError:
            if not os.path.isdir(there):  # and gone again
                raise RecordError(f"{path} cannot be read ({there} changed); "
                                  f"{_record_step(path)}") from None
            return []
    lines = [ln for ln in text.split("\n") if ln]
    if len(text) > 1 << 20 or len(lines) > RECORD_CAP or any(
            not ln.startswith("/") or _CONTROL.search(ln) or ".." in ln.split("/")
            for ln in lines):
        # after a link, `..` leads the file system to another folder than the spelling names
        raise RecordError(f"{path} holds a line that is not an absolute folder (or has a `..` "
                          f"part), or more than {RECORD_CAP} lines; {_record_step(path)}")
    return [os.path.normpath(ln) for ln in lines]


def record_config_dir(env: Dict[str, str], own_home: bool = True) -> None:
    """Add Claude Code's config folder of `env` to the record when it is not there yet:
    `$CLAUDE_CONFIG_DIR`, else `$HOME/.claude` when `HOME` is not the account's home folder (a
    job that sets its own HOME; not with `own_home=False`: under `launch` the tool's folder is
    launch's own). Also to the account's home folder's record (`_account_record`), which a broker
    started there reads. Either way it reads the record, so one that cannot be read refuses. A
    folder is never dropped: one that seems gone may be an unmounted volume, another node's
    local folder or an error, and may hold a login again later. Called by phiward's hook
    (outside `launch`), `install claude --user --write` and `launch` (not for a wrapped MCP
    server). It only ever adds a folder to hide. Raises RecordError when it cannot be written, or is not there after
    the write (fail closed: the caller refuses)."""
    conf = pathid.claude_config_dir(env)
    what = "CLAUDE_CONFIG_DIR"
    if not conf:
        recorded(env)  # also for the default folder: a record that cannot be read refuses
        if not own_home or not _other_account_home(env):
            return
        conf, what = os.path.join(pathid.home(env), ".claude"), "HOME"
    path = record_file(env)
    if _CONTROL.search(conf):
        raise RecordError(f"{what} holds a control character, so {path} cannot name "
                          "it; set the folder's path without one")
    lines = [pathid.canon_new(os.path.normpath(conf))]
    if what == "HOME":
        # a $HOME/.claude that is a link: Claude Code keeps that profile's .claude.json beside
        # the link, not beside its target, so the record names the link's own place too
        here = os.path.join(pathid.canon_new(os.path.dirname(os.path.normpath(conf))), ".claude")
        lines = list(dict.fromkeys([here] + lines))
    for line in lines:
        if _CONTROL.search(line):  # a link to a folder whose name has one
            raise RecordError(f"{what} leads (through a link) to a folder whose name "
                              f"holds a control character, so {path} cannot name it; use a "
                              "folder without one")
        if len(line.encode("utf-8")) >= 1 << 20:  # the folder's path alone is too long
            raise RecordError(f"{what} is too long for {path} to name it; set a shorter path")
    acct = _account_record(env)
    for p in [path] + ([acct] if acct else []):
        for line in lines:
            try:
                _add(p, line)
            except RecordError as exc:
                # $HOME/.claude in the account's record: a session with HOME set to the
                # account's home folder, or under launch, writes nothing there (the hook says so)
                if p != path and what == "HOME":
                    exc.account_home = _other_account_home(env)
                raise


def _add(path: str, line: str) -> None:
    """Add `line` to the record at `path`, under its lock, unless that record holds it already."""
    if line in _recorded_at(path):
        return
    import fcntl
    import tempfile
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        lock = os.open(path + ".lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                       0o600)
        try:
            import stat
            if not stat.S_ISREG(os.fstat(lock).st_mode):
                raise OSError("the lock is not a plain file")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX)
            except OSError:
                # without a lock, two writers could each drop the other's folder
                raise RecordError(f"{path}.lock cannot be locked (the file system of the home "
                                  "folder has no file locks): ask your admin for a home folder "
                                  "with file locks") from None
            have = _recorded_at(path)
            if line not in have:
                have.append(line)
            text = "".join(c + "\n" for c in have)
            if len(have) > RECORD_CAP or len(text.encode("utf-8")) > 1 << 20:
                raise RecordError(f"{path} would hold more than {RECORD_CAP} folders or 1 MiB; "
                                  f"{_record_step(path)}")
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".claude-config-dirs.")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(text)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        finally:
            os.close(lock)
    except RecordError:
        raise
    except (OSError, UnicodeError) as exc:
        raise RecordError(f"{path} cannot be written ({type(exc).__name__}): check that you "
                          f"can write {os.path.dirname(path)} and that it has space (the record "
                          f"and its `.lock` must be plain files), then run `phiward doctor`") from None
    if line not in _recorded_at(path):
        raise RecordError(f"{path} does not hold {line} after it was written; "
                          f"{_record_step(path)}")


_SSH_LINE = re.compile(r"^\s*(IdentityFile|CertificateFile|Include)\s*(?:=\s*|\s+)(.*?)\s*$", re.I | re.M)


def _token_paths(v: str, home: str) -> List[str]:
    """What to hide for a configured path that may hold `%` or `${...}` tokens: the path whole
    when it has none; else the files that match it with each token as `*`, and the folder
    before the first token unless that is the home folder or above it (for example `~/%h`)."""
    cut = min([i for i in (v.find("%"), v.find("${")) if i >= 0] or [-1])
    if cut < 0:
        return [v]
    import glob
    pat = re.sub(r"%[A-Za-z%]|\$\{[^}]*\}", "*", v)
    out = glob.glob(pat)[:256]
    head = os.path.dirname(v[:cut]) if "/" in v[:cut] else ""
    if head.startswith("/") and not _inside(os.path.normpath(home), os.path.normpath(head)):
        out.append(head)
    return out


def _ssh_words(rest: str) -> List[str]:
    try:
        import shlex
        return shlex.split(rest, comments=True)
    except ValueError:
        return rest.split()


def _ssh_identity_files(env: Dict[str, str], cfg: Optional[config.Config]) -> List[str]:
    """Keys and certificates that the operator's SSH configs name outside ~/.ssh: the
    user's config, the system's, and the [copy] one, with their Include files."""
    home = pathid.home(env)
    todo = [(os.path.join(home, ".ssh", "config"), os.path.join(home, ".ssh")),
            ("/etc/ssh/ssh_config", "/etc/ssh")]
    if cfg is not None and cfg.ssh_config:
        todo.append((os.path.expanduser(cfg.ssh_config), os.path.join(home, ".ssh")))
    out: List[str] = []
    seen: set = set()

    def expand(v: str) -> str:
        v = v.replace("%d", home).replace("${HOME}", home)
        v = re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: env.get(m.group(1), m.group(0)), v)
        return os.path.join(home, v[2:]) if v.startswith("~/") else v

    depth = 0
    while todo and depth < 64:
        depth += 1
        f, base = todo.pop(0)
        if f in seen:
            continue
        seen.add(f)
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                text = fh.read(1 << 20)
        except OSError:
            continue
        for key, rest in _SSH_LINE.findall(text):
            for v in _ssh_words(rest):
                v = expand(v)
                if key.lower() == "include":
                    import glob
                    pat = v if v.startswith("/") else os.path.join(base, v)
                    todo += [(g, base) for g in sorted(glob.glob(pat))[:64]]
                    continue
                out += [os.path.normpath(x) for x in _token_paths(v, home) if x.startswith("/")]
    return out


def _kerberos_caches(env: Dict[str, str]) -> List[str]:
    """Kerberos ticket caches the operator's tools use: a session that could read one could log
    in to HPC with the operator's ticket over the open network and read protected data there
    unmasked (operator's HPC setup). The cache KRB5CCNAME names (FILE: or DIR:), read
    from the operator's environment before it is cleared, and the default file caches."""
    out: List[str] = []
    cc = env.get("KRB5CCNAME", "")
    kind, _, rest = cc.partition(":")
    path = rest if kind in ("FILE", "DIR") else (cc if cc.startswith("/") else "")
    if path.startswith("/"):
        out.append(os.path.normpath(path))
    uid = os.getuid()
    out += [f"/tmp/krb5cc_{uid}", f"/var/tmp/krb5cc_{uid}", f"/var/kerberos/krb5/user/{uid}"]
    # keytabs the environment names, and the caches and keytabs krb5.conf names
    for k in ("KRB5_KTNAME", "KRB5_CLIENT_KTNAME"):
        v = env.get(k, "")
        v = v.split(":", 1)[1] if v.split(":", 1)[0] in ("FILE", "WRFILE") else v
        if v.startswith("/"):
            out.append(os.path.normpath(v))
    subst = {"%{uid}": str(uid), "%{euid}": str(os.geteuid()), "%{USERID}": str(uid),
             "%{EUID}": str(os.geteuid()), "%{TEMP}": "/tmp",
             "%{username}": env.get("USER", ""), "%{LOCALSTATEDIR}": "/var",
             "%{LIBDIR}": "/usr/lib"}
    for text in _krb5_confs(env):
        for v in _KRB5_NAMES.findall(text):
            for k, w in subst.items():
                if w:
                    v = v.replace(k, w)
            kind, _, rest = v.partition(":")
            v = rest if kind in ("FILE", "DIR", "WRFILE") else v
            home = pathid.home(env)
            out += [os.path.normpath(x) for x in _token_paths(v, home) if x.startswith("/")]
    return out


_KRB5_INCLUDE = re.compile(r"^\s*(include|includedir)\s+(\S+)", re.M)
_KRB5_NAMES = re.compile(r"^\s*default_(?:ccache|keytab|client_keytab)_name\s*=\s*(\S+)", re.M)


# any file named like a Kerberos cache in the shared temp folders (macOS: /tmp is readable).
# A Seatbelt regex matches by name and costs nothing per file, so it keeps every name.
KRB5_CACHE_NAMES = r"krb5cc[^/]*"

# the same on Linux, as patterns of the session's view (/tmp is the session's own there). Wide
# on purpose: launch's view binds back each entry of /var/tmp it does not hide, so a narrow
# pattern there would cost a mount per other user's ticket instead
KRB5_CACHE_PATTERNS = ("/var/tmp/krb5cc*", "/dev/shm/krb5cc*")

# the shared temp folders where file caches are made (macOS spells /tmp as /private/tmp too)
KRB5_TEMP_DIRS = ("/tmp", "/private/tmp", "/var/tmp", "/private/var/tmp", "/dev/shm")


def own_ticket_globs(dirs: Sequence[str] = KRB5_TEMP_DIRS) -> List[str]:
    """The operator's own file caches in the temp folders, for a list that Linux expands to one
    mount per match (Claude Code's denyRead through bubblewrap, the gateway): `krb5cc_<uid>`,
    `krb5cc_<uid>_*` (sssd, pam_krb5) and `krb5cc_<uid>.*` (ksu). Never `krb5cc*` there: on a
    shared login node that matched every user's ticket, thousands of paths, more than
    bubblewrap's 9000 arguments, so no shell command ran. Other accounts' caches are mode 0600
    and theirs: a sandbox that runs as the operator cannot read them anyway."""
    uid = os.getuid()
    names = (f"krb5cc_{uid}", f"krb5cc_{uid}_*", f"krb5cc_{uid}.*")
    return [f"{d}/{n}" for d in dirs for n in names]


def sandbox_ticket_globs() -> List[str]:
    """The ticket globs of Claude Code's sandbox lists. macOS: every name (`KRB5_NAME_PATTERNS`):
    its sandbox matches a glob by name, at no cost per file, and so still covers a cache whose
    name holds no uid. Elsewhere the sandbox mounts every match: only the operator's
    (`own_ticket_globs`)."""
    return list(KRB5_NAME_PATTERNS) if sys.platform == "darwin" else own_ticket_globs()


# the sockets of the IPC list, by name (the same list on every node that shares the home folder)
IPC_SOCKETS = ("/var/run/docker.sock", "/run/docker.sock",
               # Kerberos tickets kept by KCM (sssd-kcm, Heimdal): a socket, not a file
               "/run/.heim_org.h5l.kcm-socket", "/var/run/.heim_org.h5l.kcm-socket")
IPC_PATHS = (f"/run/user/{os.getuid()}", "/run/munge", "/run/dbus") + IPC_SOCKETS


def _platform():
    return sys.platform, platform.machine()


def present_sockets() -> List[str]:
    """The sockets of `IPC_SOCKETS` that exist on this machine."""
    return [p for p in IPC_SOCKETS if os.path.lexists(p)]


def arch() -> str:
    """This machine's architecture (`platform.machine()`): the one helper every arch choice
    reads (setup's ~/claude-env, the steps of a bubblewrap that cannot hide a socket)."""
    return _platform()[1]


def sockets_blocked(plat: Optional[str] = None, machine: Optional[str] = None) -> bool:
    """Whether Claude Code's sandbox has a filter for new Unix sockets here: on Linux x86_64 and
    aarch64 its seccomp filter refuses socket(AF_UNIX) (sandbox-runtime's README, "Unix Socket
    Restrictions"); elsewhere it has none, or (macOS) denies by path."""
    if plat is None or machine is None:
        plat, machine = _platform()
    return plat.startswith("linux") and machine in ("x86_64", "aarch64")


def old_bubblewrap(cfg: Optional[config.Config]) -> bool:
    """Whether `[shell] old_bubblewrap` counts here: the operator set it in the user config (a
    repo config cannot), and Claude Code's sandbox has its seccomp filter for new Unix sockets
    (`sockets_blocked`). Elsewhere it is ignored (doctor says so)."""
    return bool(cfg is not None and cfg.shell_old_bubblewrap and sockets_blocked())


def for_sandbox(hidden_paths: List[str], cfg: Optional[config.Config]) -> List[str]:
    """The hidden paths for Claude Code's settings that reach its sandbox: denyRead, denyWrite,
    and the Read and Edit deny rules (Claude Code merges those into the sandbox too). All of
    them, except the sockets of the IPC list where `old_bubblewrap(cfg)` counts: a bubblewrap
    that cannot hide a socket fails every Bash call while a list names one. Decided by the
    config and the platform only; nothing is run. `cfg=None` keeps them all. phiward's hook
    refuses a file tool on every hidden path (guards.protected_paths reads `paths`)."""
    if not old_bubblewrap(cfg):
        return list(hidden_paths)
    return [p for p in hidden_paths if p not in IPC_SOCKETS]

# Kerberos caches by name, as path patterns (pathmatch: `*` within one part): new caches are
# made with new names, so the hook matches the name, not a list taken at a start. The hook only
# compares names, so it keeps every user's; Claude Code's lists take `sandbox_ticket_globs`
KRB5_NAME_PATTERNS = ("/tmp/krb5cc*", "/private/tmp/krb5cc*", "/var/tmp/krb5cc*",
                      "/private/var/tmp/krb5cc*", "/dev/shm/krb5cc*")


def paths(env: Optional[Dict[str, str]] = None, cfg: Optional[config.Config] = None,
          session: bool = False, account: bool = True) -> List[str]:
    """The hidden list as absolute paths: credentials (from the operator's environment, never a
    request's), SSH keys and certificates the ssh configs name, local IPC sockets. Not the
    write_to folders (the gateway writes there). `session=True` is the list for a Claude Code
    session that is not launched (Mode A): its own folder stays usable, its login files not.
    `account=False`: not the account's home folder's entries (`credentials`)."""
    env = dict(os.environ) if env is None else env
    # write_to folders hold unmasked gateway output: hidden from a session, never from the
    # gateway itself, which writes there
    out = credentials(env, cfg, write_to=session, own_config=not session, account=account)
    out += [p for p in IPC_PATHS if p not in out]
    # the folders of `launch` sessions (their config folders hold a login and transcripts): a
    # launch session hides the others from itself; the gateway and a Mode A session must not
    # read them either. Not in CREDENTIALS, which `launch` uses for its own view.
    home = pathid.home(env)
    tools = os.path.join(home, ".phiward", "tools")
    if tools not in out:
        out.append(tools)
    # the gateway's and launch's profile files (confine.write_profile): no session or gateway
    # command reads them, and no file tool writes them (the sandbox already denies writes to
    # ~/.phiward)
    profiles = os.path.join(home, ".phiward", "profiles")
    if profiles not in out:
        out.append(profiles)
    return out


def non_file_tickets(env: Optional[Dict[str, str]] = None) -> str:
    """The Kerberos cache type when it is not a file (KEYRING, KCM, API, MEMORY), else "": a
    file list cannot hide those."""
    import sys
    env = dict(os.environ) if env is None else env
    cc = env.get("KRB5CCNAME", "")
    if not cc:
        # unset is the usual case: the configured default (krb5.conf), else the system's
        cc = _default_ccache(env) or ("API:" if sys.platform == "darwin" else "FILE:")
    kind = cc.partition(":")[0] if ":" in cc else "FILE"
    return kind if kind in ("KEYRING", "KCM", "API", "MEMORY") else ""


def _default_ccache(env: Dict[str, str]) -> str:
    """`default_ccache_name` from the krb5.conf files (with include and includedir), or ""."""
    for text in _krb5_confs(env):
        m = re.search(r"^\s*default_ccache_name\s*=\s*(\S+)", text, re.M)
        if m:
            return m.group(1)
    return ""


def _krb5_confs(env: Dict[str, str]) -> Iterator[str]:
    """The text of each krb5.conf file (KRB5_CONFIG, else /etc/krb5.conf), then of the files it
    includes (include, includedir), each once, at most 64."""
    confs = [c for c in env.get("KRB5_CONFIG", "").split(":") if c] or ["/etc/krb5.conf"]
    seen: set = set()
    while confs and len(seen) < 64:
        c = confs.pop(0)
        if c in seen:
            continue
        seen.add(c)
        try:
            with open(c, encoding="utf-8", errors="replace") as fh:
                text = fh.read(1 << 20)
        except OSError:
            continue
        yield text
        for kind, inc in _KRB5_INCLUDE.findall(text):
            if kind == "includedir":
                try:
                    confs += [os.path.join(inc, n) for n in sorted(os.listdir(inc))
                              if re.fullmatch(r"[A-Za-z0-9_-]+|.+\.conf", n)]
                except OSError:
                    pass
            else:
                confs.append(inc)
