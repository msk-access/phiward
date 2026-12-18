"""`phiward pin`: approve the listed programs, and record the derived protected folders, as the
operator sees them now.

Derived roots (the git folders around a root, snapshot folders, other mounts of the same data)
are worked out from paths the agent may be able to write: a `.git` file planted closer to a root
would otherwise make the real git folder stop being protected on the next load. `pin` writes the
derived roots found from the operator's view to `pinned.toml` next to the user config (a guard
file: the agent cannot write it). Every later load uses the pinned folders and the folders it
finds, so a planted file can add protection but never remove a pinned folder. `doctor` warns
when the two differ.

It also approves the programs of `[broker] commands`: it lists each one with its path and a mark
(new, changed, not installed, a link that never runs, cannot be read), and after a yes records
the content of each. The broker runs only programs whose content is approved, and refuses every
request while one differs. Approval is per node (`node_name`: on macOS the computer's local
host name, elsewhere the host name): login nodes that share a home folder share the pins file,
and a pin on one node keeps the other nodes' approvals.

It runs only on a terminal (the operator's), shows the list, and writes after a yes. `setup`
pins after it writes the config.
"""

import functools
import os
import sys
from typing import Any, List, Optional, Sequence, TextIO

from phiward import config

USAGE = ("Approve the programs of [broker] commands as this node finds them now (the broker\n"
         "runs only approved ones), and pin the folders phiward found that hold copies of\n"
         "protected data; then restart the broker. Run it in your own terminal on each node\n"
         "that runs a broker, after you change a listed program or add a script to your\n"
         "scripts folder.\nusage: phiward pin\n\n"
         "Options:\n  -h, --help   show this help\n")


def pins_path(env: Optional[dict] = None) -> str:
    return os.path.join(os.path.dirname(config.user_config_path(env)), "pinned.toml")


def pinnable(cfg: config.Config) -> List[str]:
    """The derived roots worth pinning: all but the cache folder (always derived)."""
    return [d for d in (cfg.found_derived or cfg.derived_roots) if d != cfg.cache_dir]


def read_pins(env: Optional[dict] = None) -> List[str]:
    from phiward import _toml
    path = pins_path(env)
    if not os.path.isfile(path):
        return []
    try:
        raw, _ = _toml.load_file(path)
    except Exception:  # noqa: BLE001 - a bad file pins nothing; doctor reports it
        return []
    v = raw.get("pinned", {}).get("derived", []) if isinstance(raw, dict) else []
    return [x for x in v if isinstance(x, str) and x.startswith("/")]


def program_record(cfg: config.Config, path: Optional[str] = None) -> List[str]:
    """The programs `[broker] commands` allows, as the broker finds them now, each as
    "sha256  path" (content, not just the name): what the operator approves with `pin`. `path`:
    the PATH to find bare names on (the broker passes its own); else the running broker's."""
    import hashlib
    from phiward import broker
    out: List[str] = []
    for prog in broker.listed_programs(cfg, broker.program_path() if path is None else path):
        if prog.startswith(("too-many:", "missing:", "linked:")):
            out.append(f"{prog.split(':', 1)[0]}  {prog.split(':', 1)[1]}")
            continue
        try:
            with open(prog, "rb") as fh:
                h = hashlib.sha256()
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            out.append(f"{h.hexdigest()}  {prog}")
        except OSError:
            # there but not readable (mode 0111): its content cannot be approved, so it never
            # is (a "missing" line would equal itself whatever the file holds)
            out.append(f"{'unreadable' if os.path.lexists(prog) else 'missing'}  {prog}")
    return sorted(set(out))


@functools.lru_cache(maxsize=None)
def node_name() -> str:
    """This node's name, which keys its approvals: on macOS the computer's local host name
    (Sharing; it does not follow the network, as the host name can with Wi-Fi or a VPN), else
    the host name. Empty when there is none: nothing is then approved. Asked once: a broker
    keeps its node's name while it runs."""
    import socket
    if sys.platform == "darwin":
        import subprocess
        try:
            r = subprocess.run(["/usr/sbin/scutil", "--get", "LocalHostName"],
                               stdin=subprocess.DEVNULL, capture_output=True, text=True,
                               timeout=10)
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.strip()
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    try:
        return socket.gethostname()
    except OSError:
        return ""


def _texts(v: Any) -> Optional[List[str]]:
    return v if isinstance(v, list) and all(isinstance(x, str) for x in v) else None


def node_approvals(raw: Any) -> Optional[List[str]]:
    """This node's approvals in a parsed pins file, or None when they cannot be read (nothing
    is then approved). Nodes that share a home folder share the file: each node's `pin` writes
    its own list under `[approved_on]`, by `node_name`. A node with no list of its own uses the
    one list of a file from before 0.2.0 (`[programs] approved`), which no pin rewrites. Never
    another node's list: an unusable list of this node's, or no node name, approves nothing."""
    host = node_name()
    if not isinstance(raw, dict) or not host:
        return None
    on = raw.get("approved_on", {})
    if not isinstance(on, dict):
        return None
    if host in on:
        return _texts(on[host])
    progs = raw.get("programs", {})
    return _texts(progs.get("approved", [])) if isinstance(progs, dict) else None


def read_approved(env: Optional[dict] = None) -> List[str]:
    """This node's approvals (`node_approvals`); none when the file cannot be read."""
    from phiward import _toml
    try:
        raw, _ = _toml.load_file(pins_path(env))
    except Exception:  # noqa: BLE001 - nothing approved
        return []
    return node_approvals(raw) or []


def unapproved(cfg: config.Config, env: Optional[dict] = None,
               path: Optional[str] = None) -> List[str]:
    """The listed programs that differ from what the operator approved (empty without a list).
    A program too large to check, or one that cannot be read, is never approved."""
    if not cfg.command_lists:
        return []
    have = set(read_approved(env))
    return [r.split("  ", 1)[1] for r in program_record(cfg, path)
            if r not in have or r.startswith(("too-many  ", "unreadable  ", "linked  "))]


def describe(cfg: config.Config, env: Optional[dict] = None,
             records: Optional[Sequence[str]] = None) -> List[str]:
    """The listed programs as `pin` and `doctor` show them: each marked (new), (changed),
    (not installed) or (folder too large to check). `records`: a scan already made
    (`program_record`), so what is shown is what is then approved."""
    have = read_approved(env)
    by_path = {r.split("  ", 1)[1]: r for r in have}
    out = []
    for r in (program_record(cfg) if records is None else records):
        kind, path = r.split("  ", 1)
        if kind == "too-many":
            mark = "  (folder too large to check: list fewer files)"
        elif kind == "missing":
            mark = "  (not installed)"
        elif kind == "linked":
            mark = "  (a link: never runs; list it by its name, or list its folder)"
        elif kind == "unreadable":
            mark = "  (cannot be read: never approved)"
        elif r in have:
            mark = ""
        elif path in by_path:
            mark = "  (changed)"
        else:
            mark = "  (new)"
        out.append(_shown_path(path) + mark)
    return out


def _shown_path(path: str) -> str:
    """A path as `pin`, `setup` and `doctor` print it: control characters written as `\\xNN`, so
    a file name cannot steer the terminal or look like another path."""
    import re
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", lambda m: "\\x%02x" % ord(m.group()), path)


def node_view(env: Optional[dict] = None) -> Optional[bytes]:
    """What the pins file decides on this node (the pinned folders and this node's approvals),
    for the broker's config fingerprint: a pin on another node that shares the file changes
    neither. None when the file cannot be parsed (the broker then takes its bytes)."""
    import json
    from phiward import _toml
    try:
        raw, _ = _toml.load_file(pins_path(env))
    except Exception:  # noqa: BLE001
        return None
    pinned = raw.get("pinned") if isinstance(raw, dict) else None
    return json.dumps([pinned, node_approvals(raw)], sort_keys=True).encode()


def pins_readable(env: Optional[dict] = None) -> bool:
    from phiward import _toml
    try:
        _toml.load_file(pins_path(env))
        return True
    except Exception:  # noqa: BLE001
        return False


# why a node approves nothing (node_name is empty)
NAMELESS = "this node has no name (its host name is empty), so no program can be approved on it"

# write_pins' `seen` when no list was shown first: the pins file is read at the write
READ_NOW = object()


def _read_for_write(path: str) -> Any:
    """The pins file, parsed for a rewrite: {} when there is none. One that is there and cannot
    be read refuses (safeio.CheckFailed): a rewrite would drop every node's approvals and the
    pinned folders."""
    from phiward import _toml, safeio
    try:
        return _toml.load_file(path)[0]
    except FileNotFoundError:
        return {}
    except Exception as exc:  # noqa: BLE001 - refused, never taken for an empty file
        raise safeio.CheckFailed(
            f"{path} cannot be read ({exc}). Fix it, or remove it (that removes every node's "
            "approvals and the pinned folders), then run `phiward pin` again") from None


def _readable(path: str) -> str:
    """replace_checked's check of a new pins file: its readers read it (the same parse and size
    limit), or why not."""
    from phiward import _toml
    try:
        _toml.load_file(path, follow=False)
    except Exception as exc:  # noqa: BLE001
        return (f"the new pins file would not be readable ({exc}). Remove from it the lists of "
                "nodes that no longer run a broker, then run `phiward pin` again")
    return ""


def write_pins(cfg: config.Config, env: Optional[dict] = None, add: Sequence[str] = (),
               drop: Sequence[str] = (), approve: bool = True,
               programs: Optional[Sequence[str]] = None, seen: Any = READ_NOW) -> int:
    """Pin what is found now, keep what was pinned, plus `add`, minus `drop`. `programs`: the
    scan the operator was shown, approved as it is (no new scan); without it, a scan now.
    `seen`: the pins file as it was when its list was shown (`safeio.snapshot`; READ_NOW: read
    it here); a file that changed since (another `pin` or setup wrote it) is not replaced
    (safeio.Changed). A pins file that cannot be read, or a new one its readers would not read
    (past their size limit), is not written (safeio.CheckFailed)."""
    from phiward.setup_cmd import _quote, _value
    path = pins_path(env)
    items = sorted((set(pinnable(cfg)) | set(read_pins(env)) | set(add)) - set(drop))
    text = ("# Derived protected folders pinned by `phiward pin` (the agent cannot write\n"
            "# this file). Every load protects these, as well as what it finds itself.\n\n"
            f"[pinned]\nderived = {_value(items)}\n")
    raw = _read_for_write(path)
    table = raw.get("programs", {}) if isinstance(raw, dict) else {}
    on = raw.get("approved_on", {}) if isinstance(raw, dict) else {}
    # an [approved_on] that is not a table approves nothing on any node: the list from before
    # stays unused (dropped), so no node falls back to it
    old = (_texts(table.get("approved")) if isinstance(table, dict) and isinstance(on, dict)
           else None)
    if old:  # the one list of a file from before 0.2.0: kept as it is, for nodes without theirs
        text += ("\n# Approvals from before 0.2.0: used by a node with no list of its own "
                 "below.\n"
                 f"[programs]\napproved = {_value(old)}\n")
    # another node's list that cannot be read is kept as an empty one: that node approves
    # nothing, as before this write, and never falls back to the list from before
    on = ({h: v if _texts(v) is not None else [] for h, v in on.items()}
          if isinstance(on, dict) else {})
    host = node_name()  # none: nothing new is approved (node_approvals)
    # this node's listed programs as they are now, or (approve=False) its approvals made before
    if host and approve:
        on[host] = program_record(cfg) if programs is None else list(programs)
    text += ("\n# The programs [broker] commands allows, as approved on each node (by node "
             "name;\n# nodes may share this file): the broker runs no listed program whose "
             "content differs.\n[approved_on]\n"
             + "".join(f"{_quote(h)} = {_value(on[h])}\n" for h in sorted(on)))
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    from phiward import safeio
    safeio.replace_checked(path, safeio.snapshot(path) if seen is READ_NOW else seen, text,
                           check=_readable)
    return 0


def main(argv: List[str], fin: Optional[TextIO] = None, fout: Optional[TextIO] = None) -> int:
    fin = sys.stdin if fin is None else fin
    fout = sys.stdout if fout is None else fout
    if argv[:1] in (["-h"], ["--help"]):
        fout.write(USAGE + "\n" + (__doc__ or ""))
        return 0
    if argv:
        sys.stderr.write(USAGE)
        return 2
    try:
        tty = fin.isatty() and fout.isatty()
    except (AttributeError, ValueError):
        tty = False
    if not tty:
        sys.stderr.write("phiward pin asks for a yes: run it in your own terminal, not "
                         "through an agent tool. Nothing was written.\n")
        return 2
    cfg = config.load(os.getcwd())
    if cfg.problem:
        fout.write(f"pin refused: the config cannot be used: {cfg.problem}\n")
        return 3
    from phiward import safeio
    try:  # what is shown is what the write replaces
        seen = safeio.snapshot(pins_path())
    except OSError as exc:
        fout.write(f"pin refused: {pins_path()} is not a plain file of yours ({exc}); remove it, "
                   "then run `phiward pin` again\n")
        return 3
    try:  # a file there that cannot be read: never shown, nor rewritten, as an empty one
        _read_for_write(pins_path())
    except safeio.CheckFailed as exc:
        fout.write(f"pin refused: {exc}. Nothing was written.\n")
        return 3
    found = set(pinnable(cfg))
    items = sorted(found | set(read_pins()))
    fout.write(f"Derived protected folders to pin ({len(items)}):\n")
    for k, d in enumerate(items, 1):
        mark = "" if d in found else "   (pinned before, not found now)"
        fout.write(f"  {k}. {d}{mark}\n")
    fout.write("Numbers to drop (for example 2 5), or an empty line to keep all: ")
    fout.flush()
    drop: List[str] = []
    for w in fin.readline().split():
        if w.isdigit() and 1 <= int(w) <= len(items):
            drop.append(items[int(w) - 1])
    progs = program_record(cfg)  # one scan: what is shown is what is approved
    if progs:
        lines = describe(cfg, records=progs)
        missing = sum(1 for x in lines if x.endswith("(not installed)"))
        fout.write("Programs of [broker] commands to approve as they are now "
                   f"({len(lines) - missing} found, {missing} not installed here):\n")
        for line in lines:
            if not line.endswith("(not installed)"):
                fout.write(f"  {line}\n")
    nameless = bool(progs) and not node_name()  # approvals are kept by node name
    if nameless:
        fout.write(f"{NAMELESS}; only the folders are written.\n")
    fout.write(f"Write {len(items) - len(drop)} pin(s)"
               + (" and the programs" if progs and not nameless else "")
               + f" to {pins_path()}? [y/N] ")
    fout.flush()
    if fin.readline().strip().lower() not in ("y", "yes"):
        fout.write("Nothing was written.\n")
        return 1
    try:
        write_pins(cfg, drop=drop, programs=progs, seen=seen)
    except safeio.NoHardLinks as exc:
        fout.write(f"pin refused: {exc} Then run `phiward pin` again.\n")
        return 3
    except safeio.CheckFailed as exc:
        fout.write(f"pin refused: {exc}. Nothing was written.\n")
        return 3
    except safeio.Changed:
        fout.write(f"pin refused: {pins_path()} changed since it was shown (another `phiward pin` "
                   "or setup wrote it). Nothing was written; run `phiward pin` again.\n")
        return 3
    if nameless:
        fout.write(f"Pinned the folders, but approved no program: {NAMELESS}. Set it, then run "
                   "`phiward pin` again.\n")
        return 3
    from phiward import broker
    fout.write(f"Pinned. Restart the broker so it uses them: {broker.restart_hint()}.\n")
    return 0
