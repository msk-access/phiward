"""The prompt scan: would the sanitizer change this prompt? If so, the prompt is not sent.

Agent-neutral: text and a config in, a verdict out (the adapters are in adapters/). It is a
tripwire for honest pasting, not a boundary (docs/threat-model.md).

The sanitizer is built as the gateway builds it, less what is not an identifier
(`Sanitizer.from_config(identifiers_only=True)`): no detail rules of a built-in pack (genomics:
file and read names), no positions or numbers, no inventory and no derived roots. The names of
`names_from` and of entries under the roots come from the stored index (nameindex), so that no
prompt waits for a walk of the roots. Packs come from the user config only (`[sanitize] patterns` is the user's already); the
roots and patterns, and the remote roots, from the full config. Each line is compared in the
sanitizer's own form; the absolute forms of path-like words (`~/`, `$HOME/`, relative words with
a `/`, their link targets) are checked too, as extra lines nobody sees. A number of
`[sanitize] mrn_digits` digits, alone on a line or in a table cell, counts too (`_bare_mrn`).

It fails closed: a config or pack that cannot be used, a prompt over MAX_BYTES, or any error
blocks, with a reason. The kinds and the reason are phiward's own words and placeholders, never
prompt text.
"""

import dataclasses
import json
import os
import re
import sys
from collections import Counter
from typing import Any, List, NamedTuple, Optional, Tuple

from phiward import config, decisionlog, inventory, nameindex, pathid, sanitize

MAX_BYTES = 1 << 20
PROTECTED = "<PROTECTED>"
WITHHELD_KIND = "text the sanitizer withholds"
PICTURE = "a picture or a PDF"
DOCTOR = config.DOCTOR_STEP + "."
_WORD = re.compile(r"\"[^\"\n]*\"|'[^'\n]*'|\S+")
_HOME = re.compile(r"(?:~|\$HOME|\$\{HOME\})(?=/)")
MRN = "<MRNID>"  # as packs/clinical.toml names a labelled one
# a chromosome cell, and what follows its position in a VCF, BED or MAF row
_CHROM = re.compile(r"(chr)?(?:[1-9]|1\d|2[0-2]|X|Y|MT?)", re.IGNORECASE)
_AFTER_POSITION = re.compile(r"[.\-*]|[ACGTN]+|rs\d+|\d{5,}", re.IGNORECASE)
_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*:")


class Verdict(NamedTuple):
    blocked: bool
    kinds: Tuple[str, ...]  # placeholders ("<SAMPLEID>", "<PROTECTED>"), or WITHHELD_KIND
    why: str  # a sentence written by phiward; "" when clear; a warning when it is not blocked


def reason(kinds: Tuple[str, ...]) -> str:
    """The message for a prompt that holds `kinds`."""
    parts = []
    if PROTECTED in kinds:
        parts.append("a path below a protected root (ask for it through the gateway: "
                     "`phiward run -- CMD`)")
    if nameindex.ENTRY in kinds:
        parts.append(f"{nameindex.ENTRY} (the name of a file or folder under a protected path)")
    ids = [k for k in kinds if k not in (PROTECTED, nameindex.ENTRY, WITHHELD_KIND)]
    if ids:
        parts.append(", ".join(ids) + " (masked by the built-in rules, "
                     "your packs or your [sanitize] keys)")
    if WITHHELD_KIND in kinds or not parts:
        parts.append(WITHHELD_KIND)
    return ("phiward: this prompt was not sent: it holds " + "; ".join(parts) + ". Remove it, "
            "or use its masked form or a pseudonymized ID (`phiward pseudonymize`), then send "
            "it again.")


def _fail(what: str) -> Verdict:
    return Verdict(True, (), f"phiward: this prompt was not sent: {what}; {DOCTOR}")


def path_forms(text: str, cwd: str) -> List[str]:
    """The absolute forms of the path-like words in `text`: a word that starts with `~/`,
    `$HOME/` or `${HOME}/`, a relative word with a `/` joined to `cwd`, and the link target of
    each (and of an absolute word). A leading `@`, quotes, brackets, a trailing `.,:;)` and a
    `#L…` suffix are taken off first. Only adds forms to check, never removes one."""
    home = pathid.home()
    out: List[str] = []
    for m in _WORD.finditer(text):
        w = m.group(0).lstrip("@").strip("\"'`()[]{}<>")
        w = re.sub(r"#L[\d\-:,L]*$", "", w).rstrip(".,:;)")
        if "/" not in w or len(w) > 4096 or "\0" in w:
            continue
        h = _HOME.match(w)
        if h:
            p = home + w[h.end():]
        elif w.startswith("/"):
            p = w
        elif _URL.match(w) or w.startswith("//"):
            continue
        else:
            p = os.path.join(cwd, w)
        p = os.path.normpath(p)
        for f in (p, os.path.realpath(p)):
            if f not in out:
                out.append(f)
    return out


def _spaced_root(cfg: config.Config, cwd: str) -> Optional["re.Pattern[str]"]:
    """What finds a protected root with a space in its path where `_WORD` cuts it: written from
    the home folder (`~/my data`) or from `cwd` (`../my data`, and `my data/` with its `/`)."""
    home, forms = pathid.home(), set()
    for r in (f for root in cfg.roots for f in (root, os.path.realpath(root)) if " " in f):
        if pathid.inside(r, home):
            forms |= {h + r[len(home):] for h in ("~", "$HOME", "${HOME}")}
        for c in (cwd, os.path.realpath(cwd)):
            rel = os.path.relpath(r, c)
            forms.add(rel if "/" in rel else rel + "/")
    if not forms:
        return None
    alt = "|".join(re.escape(sanitize.normalize(f)) for f in sorted(forms))
    return re.compile(rf"(?<![\w~}}$/\-])(?:\./)?(?:{alt})(?:(?<=/)|(?![\w\-]))", re.IGNORECASE)


def _kinds(clean: str, plain: str) -> List[str]:
    if clean == sanitize.WITHHELD:
        return [WITHHELD_KIND]
    before = Counter(sanitize._PLACEHOLDER.findall(plain))
    after = Counter(sanitize._PLACEHOLDER.findall(clean))
    return [k for k in after if after[k] > before[k]]


def prompt_sanitizer(cfg: config.Config) -> sanitize.Sanitizer:
    """The sanitizer the prompt scan uses under `cfg` (built once; `verdict_with` checks text
    with it). Raises SanitizerError."""
    scan_cfg = dataclasses.replace(cfg, names_from=[], packs=list(cfg.user_packs),
                                   sanitize_patterns=list(cfg.sanitize_patterns))
    san = sanitize.Sanitizer.from_config(scan_cfg, identifiers_only=True)
    if cfg.remote_roots:
        from phiward.run import add_remote_roots
        add_remote_roots(san, cfg)
    return san


def _bare_mrn(line: str, digits: int) -> bool:
    """Whether a number of `digits` digits (or a shorter one ending in `.0`: a table library
    drops the leading zeros) is alone on `line` or in one of its tab-separated cells, and is no
    position: the cell after a chromosome (`chr7`; a bare `7` only when what follows is as in a
    VCF, BED or MAF row, else it may be a row's index), or the one end after such a start."""
    number = re.compile(rf"[0-9]{{{digits}}}|[0-9]{{5,{digits}}}\.0+")
    cells = [c.strip().strip("\"'") for c in line.split("\t")]
    start = ""  # the cell before, when it is a position after a chromosome
    for before, cell, after in zip([""] + cells, cells, cells[1:] + [""]):
        chrom = _CHROM.fullmatch(before)
        begins = chrom is not None and cell.isdigit() and (
            bool(chrom.group(1)) or _AFTER_POSITION.fullmatch(after) is not None)
        ends = bool(start) and cell.isdigit() and int(cell) >= int(start)
        if not begins and not ends and number.fullmatch(cell):
            return True
        start = cell if begins else ""
    return False


def verdict_with(san: sanitize.Sanitizer, cfg: config.Config, text: str, cwd: str) -> Verdict:
    """Block or clear `text` with `san`, the prompt sanitizer of `cfg` (`prompt_sanitizer`)."""
    try:
        found: List[str] = []
        changed = False
        shown_as = sanitize.Lines(sanitize.TextTable(san)).read(text.splitlines() + [""] + path_forms(text, cwd))
        for line, out in shown_as:
            plain = sanitize.normalize(line)
            if out != plain:
                changed = True
                found += [k for k in _kinds(out, plain) if k not in found]
        spaced = _spaced_root(cfg, cwd)
        if spaced and any(spaced.search(sanitize.normalize(ln)) for ln in text.splitlines()):
            changed = True
            found += [PROTECTED] if PROTECTED not in found else []
        if cfg.sanitize_mrn_digits and MRN not in found and any(
                _bare_mrn(inventory.fold(sanitize.normalize(line)), cfg.sanitize_mrn_digits)
                for line in text.splitlines()):
            changed = True
            found.append(MRN)
        if not changed:
            return Verdict(False, (), "")
        kinds = tuple(sorted(found))
        return Verdict(True, kinds, reason(kinds))
    except Exception:  # noqa: BLE001 - fail closed on anything
        return _UNCHECKED


def prompt_verdict(text: str, cfg: config.Config, cwd: str) -> Verdict:
    """Block or clear `text` (a prompt), under the config `cfg`, from the folder `cwd`."""
    try:
        if len(text.encode("utf-8", "surrogatepass")) > MAX_BYTES:
            return Verdict(True, (), "phiward: this prompt was not sent: it is too long to "
                           f"check (over {MAX_BYTES // (1 << 20)} MiB); send it in parts.")
        if cfg.problem:
            return _fail("the repo config (.phiward.toml) has a problem" if cfg.problem_detail
                         else "the phiward config has a problem")
        try:
            san = prompt_sanitizer(cfg)
            san.index = nameindex.current(cfg)
        except sanitize.SanitizerError as exc:
            return _fail(f"the prompt check cannot be built: {exc}")
        return verdict_with(san, cfg, text, cwd)
    except Exception:  # noqa: BLE001 - fail closed on anything
        return _UNCHECKED


def log_rule(kinds: Tuple[str, ...]) -> str:
    """The decision log's rule for a block: the kinds by class, never a placeholder's name (a
    user pattern's placeholder is the user's own text); `unchecked` when no kind was found."""
    found = {"protected" if k == PROTECTED else "withheld" if k == WITHHELD_KIND
             else "picture" if k == PICTURE else "identifier" for k in kinds}
    return "+".join(sorted(found)) or "unchecked"


_UNCHECKED = Verdict(True, (), "phiward: this prompt was not sent: the check could not run; "
                     + DOCTOR)


# ---- the Claude Code adapter: `phiward prompt-scan claude` -------------------------------------

HELP = """usage: phiward prompt-scan claude   (reads the hook payload on stdin)

Options:
  -h, --help   show this help

Claude Code runs it as a UserPromptSubmit hook, before each prompt is sent; `phiward install
claude` writes the wiring. A prompt the sanitizer would change (a match of the built-in rules
for MRNs, names, dates, phone numbers and the like, of a pack or of a [sanitize] key of the
user config, a path below a protected root, or the name of a file there) is not sent: the reply names the kind, never the
value. A prompt with a picture or a PDF, which no rule can check, is sent with a warning, or not at all
with `[sanitize] pictures = "block"`. A clear prompt gets no output. Anything it cannot read is blocked.
"""
_UNREAD = ("phiward: this prompt was not sent: the hook payload could not be read; " + DOCTOR)


def _claude_verdict(raw: str) -> Verdict:
    payload = json.loads(raw)
    if not isinstance(payload, dict) or payload.get("hook_event_name") != "UserPromptSubmit" \
            or not isinstance(payload.get("prompt"), str) \
            or not isinstance(payload.get("cwd"), str) or not payload["cwd"].startswith("/"):
        return Verdict(True, (), _UNREAD)
    cwd = payload["cwd"]
    cfg = config.load(cwd)
    v = prompt_verdict(payload["prompt"], cfg, cwd)
    if v.blocked:
        return v
    from phiward import startfiles
    try:
        why = startfiles.held(cfg, payload)
    except Exception:  # noqa: BLE001 - fail closed on anything
        return _UNCHECKED
    if why:
        return Verdict(True, (), "phiward: this prompt was not sent: " + why)
    return _pasted(payload.get("attachments"), cfg)


def _pasted(attachments: Any, cfg: config.Config) -> Verdict:
    """The pictures and PDFs sent with the prompt (`attachments`, from Claude Code 2.1.348 on), which no rule can
    check: stopped with `[sanitize] pictures = "block"`, else sent with a warning (a prompt hook cannot ask)."""
    from phiward.filecheck import CHOOSE, UNSEEN
    if not attachments:
        return Verdict(False, (), "")
    if cfg.sanitize_pictures == "block":
        return Verdict(True, (PICTURE,), "phiward: this prompt was not sent: it has a picture or a PDF. " + UNSEEN +
                       "You chose that none is sent ([sanitize] pictures).")
    return Verdict(False, (), UNSEEN + "The one in this prompt is sent as it is. To stop them next time, run "
                   + CHOOSE["block"] + " in your own terminal.")


def main(argv: List[str]) -> int:
    if argv[:1] in (["-h"], ["--help"]):
        sys.stdout.write(HELP)
        return 0
    try:
        if argv != ["claude"]:
            v = Verdict(True, (), "phiward: usage: phiward prompt-scan claude; every prompt is "
                        "refused until the wiring is fixed (`phiward install claude`).")
        else:
            v = _claude_verdict(sys.stdin.read())
    except Exception:  # noqa: BLE001 - fail closed on anything
        v = Verdict(True, (), _UNREAD)
    if not v.blocked:
        if v.why:
            sys.stdout.write(json.dumps({"systemMessage": v.why}) + "\n")
        return 0
    # stdout is never empty on a block: an exit 2 with an empty stdout from a plugin is no block
    sys.stdout.write(json.dumps({"decision": "block", "reason": v.why, "hookSpecificOutput": {
        "hookEventName": "UserPromptSubmit", "suppressOriginalPrompt": True}}) + "\n")
    sys.stderr.write(v.why + "\n")
    decisionlog.record("prompt_scan", "block", log_rule(v.kinds))
    return 2
