"""The masking check: the user's own rules still mask their made-up examples, and a made-up path
below each root still comes out masked.

What fails closed already (a pack file that does not load, a regex that does not compile) needs
no check. This one finds rules and roots that load but no longer mask: a pattern edited so that
it misses its IDs, a pack file whose rules were weakened, a root the sanitizer does not match as
written. Doctor warns, launch refuses, and the broker refuses every request while it fails.

The made-up path below each protected root and pattern must also be refused by the hook of a
Claude Code session (a Read of it), and the one below each root by the fast hook of
`phiward launch`: a hook that allows it fails the check like an unmasked path.

With `[network] limit`, the check also decides, with the decision code Mode A uses
(config.domain_allows), a made-up host of each `[network] allowed_domains` entry (allowed) and
a made-up unlisted host (refused), over the list phiward writes into Claude Code's user settings
and the one launch's proxy gets. No connection is made.

The examples come from `[sanitize] examples` in the user config, never from the regex (such an
example only proves that the regex matches itself). The built-in packs are not tested here: the
self-check covers phiward's installed files. What the check says names indexes, counts and
placeholders only, never an example, a pattern, a pack path, a root or matched text.
"""

import dataclasses
import re
import sys
from typing import List, NamedTuple, Optional, Tuple

from phiward import config, pathid, pathmatch, promptscan, sanitize
from phiward.projectscan import plural

CANARY = "FAKE-CANARY-0001.txt"
WILD = "fakecanary"
UNLISTED_HOST = "fakecanary-unlisted.invalid"  # a reserved name (RFC 2606): never a real host


class Result(NamedTuple):
    failed: List[str]  # each a reason in phiward's own words; empty when the check passes
    notes: List[str]  # rules and patterns that are not tested
    summary: str  # the ok line, or a count of the failures


def fully_masked(out: str) -> bool:
    """Whether `out`, the cleaned form of `x VALUE y`, keeps nothing of the value: it is withheld,
    or once its placeholders are taken out, no letter or digit is left between `x ` and ` y`
    (a path mask may run to the end of the line, taking ` y` with it)."""
    if out == sanitize.WITHHELD:
        return True
    rest = sanitize._PLACEHOLDER.sub("", out)
    if not rest.startswith("x "):
        return False
    rest = rest[2:]
    if rest.endswith(" y"):
        rest = rest[:-2]
    return not any(ch.isalnum() for ch in rest)


def value_masked(san: sanitize.Sanitizer, value: str, table: bool = True) -> bool:
    """Whether `san` fully masks `value` in a line of text, and also in table mode."""
    line = f"x {value} y"
    modes = (False, True) if table else (False,)
    return all(fully_masked(san.clean(line, table=t)) for t in modes)


def _user_rules(cfg: config.Config) -> List[Tuple[str, "re.Pattern[str]"]]:
    """The user's own rules, each with its label: `[sanitize] patterns`, then the paths and
    identifiers rules of each pack file, in order."""
    rules = [(f"[sanitize] patterns entry {i}",
              re.compile(sanitize.parse_rule(v, "[sanitize] patterns")[0].pattern, re.I))
             for i, v in enumerate(cfg.sanitize_patterns, 1)]
    files = [p for p in cfg.user_packs if "/" in p]
    for j, name in enumerate(files, 1):
        pack = sanitize.load_pack(name)
        rules += [(f"pack file {j}, rule {k}", rx)
                  for k, (rx, _r) in enumerate(pack.paths + pack.identifiers, 1)]
    return rules


def _listed_host(entry: str) -> Tuple[str, int]:
    """A made-up host and port that `entry` of `[network] allowed_domains` allows: the name
    itself, or one below a `*.` entry; the entry's port, else 443. ("", 0) for an entry that is
    not of that form (the config refuses one)."""
    if not config.DOMAIN.fullmatch(entry):
        return "", 0
    if entry.startswith("["):
        name, _, rest = entry[1:].partition("]")
        port = rest[1:]
    else:
        name, _, port = entry.partition(":")
    if name.startswith("*."):
        name = WILD + name[1:]
    return name, int(port) if port else 443


def _network(cfg: config.Config) -> List[str]:
    """`[network] limit`, decided as Mode A decides (config.domain_allows) over the lists phiward
    hands on: the Claude Code user settings it writes, and launch's proxy."""
    from phiward import install, wholetool
    failed: List[str] = []
    lists: List[Tuple[str, List[str]]] = []
    net = install.wiring(cfg).get("sandbox", {}).get("network") or {}
    if net.get("strictAllowlist") is not True or not isinstance(net.get("allowedDomains"), list):
        failed.append("network limit: the Claude Code settings phiward writes do not limit the "
                      "network")
    else:
        lists.append(("", [e for e in net["allowedDomains"] if isinstance(e, str)]))
    hosts = wholetool.proxy_hosts(cfg, {}, False)
    if hosts is None:
        failed.append("network limit: the proxy of `phiward launch` does not limit the network")
    else:
        lists.append((" by the proxy of `phiward launch`", hosts))
    for where, entries in lists:
        for i, e in enumerate(cfg.allowed_domains, 1):
            host, port = _listed_host(e)
            if host and not config.domain_allows(host, port, entries):
                failed.append(f"network limit: [network] allowed_domains entry {i} is not "
                              f"allowed{where}")
        if config.domain_allows(UNLISTED_HOST, 443, entries):
            failed.append("network limit: a host not in [network] allowed_domains is not "
                          f"refused{where}")
    return failed


def _check(cfg: config.Config, cwd: str) -> Result:
    from phiward.run import add_remote_roots
    try:
        # the gateway's form, less the names files (they would hide a rule that misses)
        gate = sanitize.Sanitizer.from_config(dataclasses.replace(cfg, names_from=[]))
        add_remote_roots(gate, cfg)
        prompt = promptscan.prompt_sanitizer(cfg)
        rules = _user_rules(cfg)
    except sanitize.SanitizerError:
        return Result(["the check could not run (the sanitizer cannot be built)"], [],
                      "masking check: 1 problem")
    failed: List[str] = []
    notes: List[str] = []

    def blocked(text: str) -> bool:
        return promptscan.verdict_with(prompt, cfg, text, cwd).blocked

    for i, v in enumerate(cfg.sanitize_examples, 1):
        if not value_masked(gate, v):
            hits = [label for label, rx in rules if rx.search(v)]
            failed.append(f"[sanitize] examples entry {i} is not fully masked " + (
                f"(it is matched by {', '.join(hits)}: widen that rule)" if hits else
                "(no rule of yours matches it: an edit may have broken a [sanitize] patterns "
                "rule or a pack file)"))
        elif not blocked(f"x {v} y"):
            failed.append(f"[sanitize] examples entry {i} is not blocked by the prompt scan")
    tested = 0
    for label, rx in rules:
        if any(rx.search(v) for v in cfg.sanitize_examples):
            tested += 1
        else:
            notes.append(f"{label} matches no entry of [sanitize] examples, so it is not tested")
    # each place: its label, the folder, and the root or pattern alone (for the hook; None for
    # a remote root: a path on another host, which no hook of this machine reads)
    places: List[Tuple[str, str, Optional[Tuple[List[str], List[str]]]]] = [
        (f"protected root {i}", r, ([r], [])) for i, r in enumerate(cfg.roots, 1)]
    for i, p in enumerate(cfg.patterns, 1):
        folder = p.replace("*", WILD)
        if pathmatch.match_path(p, folder):
            places.append((f"protected pattern {i}", folder, ([], [p])))
        else:
            notes.append(f"protected pattern {i} is not tested")
    places += [(f"remote root {i}", r, None) for i, r in enumerate(cfg.remote_roots, 1)]
    from phiward import fasthook, wholetool
    from phiward.adapters import GUARDS, claude
    from phiward.core import DENY, dispatch
    fold = sys.platform == "darwin"
    try:  # the roots `launch` gives the fast hook, in the form it gives them
        fast_keys = fasthook.keys_of(fasthook.roots_of(wholetool.hook_roots(cfg)), fold)
    except (TypeError, ValueError):
        fast_keys = []
    with pathid.memo():  # the hook canonicalises the same credential list on each call
        for label, folder, alone in places:
            path = f"{folder}/{CANARY}"
            # positions are text mode only, so a path is checked in text mode only
            if not value_masked(gate, path, table=False) or not blocked(path):
                hint = (" (write the remote's absolute path)"
                        if label.startswith("remote") and not folder.startswith("/") else "")
                failed.append(f"a made-up path below {label} came out unmasked{hint}")
            if alone is None:
                continue
            # the hook's answer to a Read of it, the action built as the hook builds it, in a
            # session that can ask: a refusal, never an allow or an ask. With only this root or
            # pattern in the config: more roots only add refusals, and each answer would
            # canonicalise every root
            read, _camel = claude.to_action({"tool_name": "Read", "tool_input": {
                "file_path": path}, "cwd": cwd, "permission_mode": "default"})
            one = dataclasses.replace(cfg, roots=alone[0], patterns=alone[1], derived_roots=[])
            if dispatch(read, one, GUARDS).verdict != DENY:
                failed.append(f"a made-up path below {label} is not refused by the hook")
            if alone[0] and not fasthook._protected(path, fast_keys, cwd, fold):
                failed.append(f"a made-up path below {label} is not refused by the hook of "
                              "`phiward launch`")
    if cfg.network_limit:
        failed += _network(cfg)
    if failed:
        return Result(failed, notes, f"masking check: {plural(len(failed), 'problem')}")
    what = ([plural(len(cfg.sanitize_examples), "example")] if cfg.sanitize_examples else []) \
        + [plural(len(places), "root")] \
        + ([f"the network limit: {plural(len(cfg.allowed_domains), 'host')} allowed, 1 refused"]
           if cfg.network_limit else [])
    mine = f"{tested} of {len(rules)} rules tested" if rules else "no rules of your own"
    return Result([], notes, f"masking check: ok ({', '.join(what)}; {mine})")


def check(cfg: config.Config, cwd: str) -> Result:
    """The masking check of `cfg` (the effective config), from the folder `cwd`. Never raises:
    anything it cannot decide is a failure."""
    try:
        return _check(cfg, cwd)
    except Exception:  # noqa: BLE001 - fail closed on anything
        return Result(["the check could not run"], [], "masking check: 1 problem")
