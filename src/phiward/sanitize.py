"""`phiward sanitize`: stdin to stdout, every line masked. The one trusted printer.

The gateway (`phiward run`, `phiward copy`) sends every line its command prints through
this masking, in process. The `sanitize` command applies the same masking to stdin, for the git
hooks and for manual use; the hook does not allow a `| phiward sanitize` pipe as a way to
touch protected data. The filter fails closed and never echoes a line that was not masked.

A line is masked in this order (a placeholder is written in angle brackets):
1. protected paths of the config (roots, patterns, and the symlink-resolved spellings): <PROTECTED>;
   then, when the inventory is on, the name of every entry under the roots, wherever it
   appears in the line (inventory.py): <ENTRY>, or the placeholder of a file or identifier
   rule whose match holds it (so it reads as a name that does not exist would);
   (before step 1, escape sequences and control characters are removed and the line is put in
   Unicode NFKC form, so a name cannot hide behind color codes or look-alike letters);
2. the `paths` rules of the packs, then the `identifiers` rules of the packs, then the rules of
   `[sanitize] patterns` in the config;
3. name tokens from the `names_from` files and `--names-from` files: <NAME>;
4. text mode only: the `positions` rules of the packs.
Then, when the line holds another dash or digit, a root or pattern holds another dash, or
(with the inventory on) the line may hold a name in another spelling (`_more`): every protected
path with every dash of its root or pattern as `-`, every entry hit with every dash as `-`,
other decimal digits as ASCII and a long name with its separators changed or left out
(inventory.py), and each rule's own matches on the line read so (also with no inventory), each
widened to the whole of a number it starts or ends inside, are masked too, in the text the steps above left as it was;
their placeholders are not changed. So a line is never masked less than by the steps alone.
Table mode skips step 4 (a table's numeric cells are program-made numbers). This command and the
git hook use it per line. `phiward run --table` reads columns instead (`Columns`): a cell under an
identifier header is masked whole, and step 4 is skipped only for a plain number in another
column.

Packs: `[sanitize] packs` in the config (default `["genomics"]`). A name without "/" is a built-in
file `packs/<name>.toml`; a name with "/" is the path of a pack file. The pack format is described
at the top of `packs/genomics.toml`. A `keep_files` regex keeps whole file names that a <BAMFILE>
rule would mask.

Fail closed: a bad config, names file, pack or pattern stops the filter (exit 3) before it reads
a line. A line that cannot be processed, or whose masked form a second pass would change again, is
replaced by a fixed notice.

usage:
  producer 2>&1 | phiward sanitize [--names-from FILE ...] [--table]
  phiward sanitize --selftest
  phiward sanitize [--names-from FILE ...] [--table] --check FILE ...
  phiward sanitize [--names-from FILE ...] --check-table FILE ...
"""

import bisect
import copy
import csv
import fnmatch
import io
import itertools
import os
import re
import sys
import time
import unicodedata
from typing import (Any, BinaryIO, Dict, Iterable, Iterator, List, NamedTuple, Optional, Pattern, Sequence,
                    Set, TextIO, Tuple, Union)

from phiward import _toml, config, inventory, nameindex, paths, pathmatch, samplenames, tablefiles

WITHHELD = "[line withheld by the sanitizer]"
KEEP_PLACEHOLDER = "<BAMFILE>"  # the placeholder whose matches `keep_files` can spare
DEFAULT_PACKS = ["genomics"]
CLINICAL = "clinical"  # the pack that is always on, whatever `[sanitize] packs` says
PROBLEM_MESSAGE = ("sanitizer: the config, a names file or a pack could not be used; "
                   "stopping before any line is read (run 'phiward doctor')")
USAGE = ("Mask protected paths and identifiers in text: stdin in, the masked text out. It does "
         "not\nmask entry names under the roots; `phiward run` does. --check reports what a file "
         "would leak.\n"
         "usage: phiward sanitize [--table] [--names-from FILE]...\n"
         "       phiward sanitize --selftest\n"
         "       phiward sanitize [--names-from FILE]... --check FILE...\n"
         "       phiward sanitize [--names-from FILE]... --check-table FILE...\n")

HELP = USAGE + """
Options:
  --names-from FILE  also mask the names in FILE, a list or an index file (as
                     `[sanitize] names_from` in docs/configuration.md); may be given again
  --table            mask each line as a table row: identifiers only, numbers and positions
                     are kept (no columns: `phiward run --table` reads columns). Only when the
                     operator turned it on ([sanitize] table = true in the user config)
  --check FILE...    read the files and report what would leak (exit 1 when something would);
                     prints no protected text
  --check-table FILE...  the same, for files read as tables
  --selftest         run the sanitizer's own made-up cases (exit 1 when one fails)
  -h, --help         show this help

The protected paths, names and identifier packs come from the config in force (`phiward
doctor` shows it). The first line says how many name tokens and rules are in force; the last
line counts the lines read and changed.
"""

PLACEHOLDER_WORDS = {"protected", "entry", "name", "sampleid", "cmoid", "bamid", "read", "locus", "num",
                     "donor", "patientpath", "clinicalpath", "bamfile", "date",
                     "idcol", "mrnid", "phoneno", "emailaddr", "accessionid", "ssnid"}
# Words that carry no identity and appear in many paths: never a name token.
STOP_WORDS = {"data1", "share", "analysis", "star", "aligned", "sortedbycoord", "bam", "bams",
              "tumour", "normal", "inputs", "patient", "runs", "test", "scratch", "home",
              "none", "true", "false"} | PLACEHOLDER_WORDS

_PACK_KEYS = ("paths", "identifiers", "positions", "keep_files")
_PLACEHOLDER = re.compile(r"<[A-Z][A-Z0-9_]*>")
_PACK_NAME = re.compile(r"[A-Za-z0-9_-]+")

Rule = Tuple["Pattern[str]", str]
PART = "masked_part"  # a rule's group of this name is replaced alone: the label before it stays


_FAR = re.compile(r"[^\x00-\xff]+")  # past the letters of Western Europe


def _latin(text: str) -> str:
    """`text` with each letter past those of Western Europe as `A` or `a`, one for one: how the CLINICAL rules read a
    name (`Kovač`, `Łukasz`). In a script with no capitals, the first letter of a word counts as one."""
    def plain(m: "re.Match[str]") -> str:
        out, within = [], text[max(m.start() - 1, 0):m.start()].isalpha()
        for c in m.group():
            letter = c.isalpha() or within and unicodedata.category(c)[0] == "M"  # a vowel sign, an accent
            out.append(c if not letter else "A" if c.isupper() or not within and not c.islower() else "a")
            within = letter
        return "".join(out)
    return text if text.isascii() else _FAR.sub(plain, text)


def _span(m: "re.Match[str]") -> Tuple[int, int]:
    """Where a rule's match is replaced: its PART group when that took part, else all of it."""
    return m.span(PART) if PART in m.re.groupindex and m.group(PART) is not None else m.span()


def _replace_part(m: "re.Match[str]", repl: str) -> str:
    """A match with what `_span` says replaced."""
    s, e = (x - m.start() for x in _span(m))
    return m.group(0)[:s] + repl + m.group(0)[e:]


class SanitizerError(Exception):
    """The sanitizer cannot be built (fail closed)."""


def fmt_n(n: int) -> str:
    """A count for a log line without a run of five digits: 1234, 12.3k, 1.2M."""
    if n < 10000:
        return str(n)
    if n < 1_000_000:
        return f"{n / 1000:.1f}k"
    return f"{n / 1_000_000:.1f}M"


# identifier placeholders of the built-in packs that name no subject or sample (files, reads,
# dates)
NOT_SUBJECTS = frozenset({"<BAMFILE>", "<READ>", "<DATE>"})
IDENTIFIER_NOTE_LINES = 20  # shown lines from which a run with no identifier placeholder says so


def placeholder_note(counts: Dict[str, int], held: int, lines: int, identifiers: "Set[str]") -> str:
    """The note at the end of a run, from the lines the agent was shown: how many placeholders
    of each kind they hold and how many were withheld lines; and, from IDENTIFIER_NOTE_LINES
    shown lines on, that none holds an identifier placeholder. "" when there is nothing to say.
    Only fixed words, counts and the config's own placeholder names."""
    kinds = [f"{fmt_n(n)} {p}" for p, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    if held:
        kinds.append(f"{fmt_n(held)} lines withheld by the sanitizer")
    warn = ""
    if lines >= IDENTIFIER_NOTE_LINES and not (set(counts) & identifiers):
        warn = (f"in the {fmt_n(lines)} lines shown: if this data names subjects or samples, tell "
                "the operator to check [sanitize] packs and patterns (phiward doctor)")
    if kinds:
        return "[placeholders in the lines shown: " + ", ".join(kinds) + \
            (f"; no identifier placeholder {warn}" if warn else "") + "]"
    return f"[no placeholder {warn}]" if warn else ""


# ---- rules and packs ---------------------------------------------------------------------------

def parse_rule(text: str, where: str) -> Rule:
    """'REGEX => <PLACEHOLDER>' as a compiled regex and its placeholder."""
    regex, sep, repl = text.rpartition(" => ")
    repl = repl.strip()
    if not sep or not regex or not _PLACEHOLDER.fullmatch(repl):
        raise SanitizerError(f"{where}: a rule must read 'REGEX => <PLACEHOLDER>'")
    rx = _compile(regex, where)
    if rx.search("") is not None:
        raise SanitizerError(f"{where}: a rule must not match the empty string")
    return rx, repl


def _compile(regex: str, where: str) -> "Pattern[str]":
    try:
        return re.compile(regex)
    except (re.error, RecursionError, OverflowError) as exc:
        raise SanitizerError(f"{where}: a regex does not compile ({type(exc).__name__})")


class Pack:
    def __init__(self, name: str):
        self.name = name
        self.paths: List[Rule] = []
        self.identifiers: List[Rule] = []
        self.positions: List[Rule] = []
        self.keep_files: List[Pattern[str]] = []
        # placeholders of this pack's paths and identifiers rules that are details, not
        # identifiers: the prompt scan leaves them out. Kept for a built-in pack only (the label
        # is trusted from the package, never from a pack file)
        self.detail: Set[str] = set()


def pack_path(name: str) -> str:
    if "/" in name:
        return os.path.expanduser(name)
    if not _PACK_NAME.fullmatch(name):
        raise SanitizerError(f"pack '{name}': not a valid built-in pack name")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "packs", name + ".toml")


def load_pack(name: str) -> Pack:
    where = f"pack '{name}'"
    path = pack_path(name)
    try:
        data, _ = _toml.load_file(path, follow=False)  # never through a link
    except (OSError, UnicodeDecodeError) as exc:
        raise SanitizerError(f"{where}: cannot be read ({type(exc).__name__})")
    except _toml.TomlError as exc:
        raise SanitizerError(f"{where}: does not parse: {exc}")
    if set(data) != {"pack"} or not isinstance(data["pack"], dict):
        raise SanitizerError(f"{where}: must hold one [pack] table")
    body: Dict[str, Any] = data["pack"]
    pack = Pack(name)
    for key, value in body.items():
        if key == "name":
            if not isinstance(value, str):
                raise SanitizerError(f"{where}: 'name' must be a string")
        elif key in _PACK_KEYS:
            if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
                raise SanitizerError(f"{where}: '{key}' must be a list of non-empty strings")
        elif key == "detail":
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise SanitizerError(f"{where}: 'detail' must be a list of placeholders")
        else:
            raise SanitizerError(f"{where}: unknown key '{key}'")
    for key in ("paths", "identifiers", "positions"):
        getattr(pack, key).extend(parse_rule(v, f"{where} {key}") for v in body.get(key, []))
    pack.keep_files = [_compile(v, f"{where} keep_files") for v in body.get("keep_files", [])]
    written = {r for _rx, r in pack.paths + pack.identifiers}
    detail = set(body.get("detail", []))
    if not detail <= written:
        raise SanitizerError(f"{where}: 'detail' names a placeholder that none of its paths or "
                             "identifiers rules writes")
    if "/" not in name:
        pack.detail = detail
    return pack


# built-in packs whose rules mask subject or sample identifiers (an example institution's forms)
SUBJECT_PACKS = ("msk",)


def masks_subjects(cfg: "config.Config") -> bool:
    """Whether the operator's own config masks subject or sample identifiers inside files: its own
    [sanitize] patterns or names_from, a built-in subject pack, or a pack file with an identifier
    rule for something other than files, reads or dates. Only the user config counts (a repo
    file, which the agent can write, may add packs too). Raises SanitizerError when a pack file
    cannot be read."""
    if cfg.sanitize_patterns or cfg.names_from:
        return True
    for name in cfg.user_packs:
        if name in SUBJECT_PACKS:
            return True
        if "/" in name and any(r not in NOT_SUBJECTS for _rx, r in load_pack(name).identifiers):
            return True
    return False


def subject_sanitizer(cfg: "config.Config") -> "Sanitizer":
    """The project scan's sanitizer: the path and identifier rules of the effective packs (a
    repo file's built-in packs too: it can only add) and of `[sanitize] patterns`, less the
    CLINICAL pack (source code is full of its forms, and `launch` stops on a finding), details
    and the placeholders that name no subject (NOT_SUBJECTS); no positions, names, entries or
    protected paths. Raises SanitizerError."""
    import dataclasses
    base = Sanitizer.from_config(dataclasses.replace(cfg, names_from=[]), identifiers_only=True,
                                 clinical=False)
    san = Sanitizer(None, [r for r in base.path_rules if r[1] not in NOT_SUBJECTS],
                    [r for r in base.id_rules if r[1] not in NOT_SUBJECTS],
                    keep_files=base.keep_files)
    san.user_rules = [r for r in base.user_rules if r[1] not in NOT_SUBJECTS]
    return san


def text_sanitizer(cfg: "config.Config") -> "Sanitizer":
    """For text of the project that Claude Code sends to the model: the project scan's rules, the
    CLINICAL ones but e-mail addresses, and the names a prompt is checked for (nameindex). Not
    positions, numbers, file or read names, or protected paths: a project holds those everywhere,
    and its scripts must stay usable. Raises SanitizerError, or what nameindex.current does."""
    base = subject_sanitizer(cfg)
    clinical = [r for r in Sanitizer.from_config(cfg, identifiers_only=True).clinical_rules
                if r[1] != "<EMAILADDR>"]
    san = Sanitizer(None, base.path_rules, base.id_rules + clinical, keep_files=base.keep_files)
    san.user_rules, san.clinical_rules = base.user_rules, clinical
    san.index = nameindex.current(cfg)
    san.index.singles = True
    return san


# ---- name tokens -------------------------------------------------------------------------------

def name_tokens(lines: Iterable[str], stop: Optional[Iterable[str]] = None) -> "set[str]":
    """The name tokens of index-TAB-path lines: each path part, its sample part (before the first
    dot), and the dash/underscore pieces of the sample part, of 4 or more characters, never a
    stop word and never a bare number. Case does not matter."""
    stops = {s.lower() for s in (STOP_WORDS if stop is None else stop)}
    toks: set[str] = set()

    def add(t: str) -> None:
        if len(t) >= 4 and not t.isdigit() and t.lower() not in stops and t.isascii():
            toks.add(t)

    for line in lines:
        for field in line.rstrip("\r\n").split("\t"):
            if "/" not in field:
                continue
            for part in (p for p in field.split("/") if p):
                for cand in {part, part.split(".")[0]}:
                    add(cand)
                    for piece in (p for p in re.split(r"[-_.]", cand) if p):
                        add(piece)
                    if cand.count("-") >= 1:
                        add("-".join(cand.split("-")[:2]))
    return toks


def read_names_file(path: str) -> List[str]:
    """The lines of a names file. Raises SanitizerError, also when they hold no name."""
    from phiward import safeio
    try:
        # never through a link, never blocking: a `--names-from` file comes from the agent
        lines = safeio.read_text(os.path.expanduser(path)).splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise SanitizerError(f"a names file cannot be read ({type(exc).__name__})")
    if not has_names(lines):
        raise SanitizerError("a names file (names_from) gives nothing to mask: an ID in it needs 8 characters, or 6 with three "
                             "digits. For shorter ones (`PT7`), take the file out and add a rule for their form to [sanitize] patterns")
    return lines


def has_names(lines: Sequence[str]) -> bool:
    """Whether the lines of a names file give something to mask."""
    return bool(name_tokens(lines) or any(nameindex.of_list(lines, STOP_WORDS).values()))


# ---- the sanitizer -----------------------------------------------------------------------------

class Sanitizer:
    def __init__(self, protected: Optional["paths.ProtectedSet"] = None,
                 path_rules: Sequence[Rule] = (), id_rules: Sequence[Rule] = (),
                 pos_rules: Sequence[Rule] = (), keep_files: Sequence["Pattern[str]"] = (),
                 tokens: Iterable[str] = (), entries: Iterable[str] = (),
                 known: Iterable[str] = (), roots: Iterable[str] = ()):
        # the protected roots and patterns: their matches in a line (`text_spans`)
        self.protected = protected if protected else None
        # a root or pattern with another dash: the overlay looks for it written with `-` in
        # every line (`_paths`)
        self.dashed_roots = self.protected is not None and any(
            inventory.normalize(p) != p
            for p in list(self.protected.roots) + list(self.protected.patterns))
        # the folders a protected pattern matches now, as `_key`s, and their lengths as written
        # (folding can change a length: `ß`), longest first: a protected match that starts with
        # one is marked to its end (`_marked`)
        known = list(known)
        self.known = {_key(k) for k in known}
        self.known_lengths = sorted({len(k) for k in known}, reverse=True)
        self.root_keys = {_key(r) for r in roots}  # the roots' own spellings
        # rules applied before every other step: the remote roots of `run --remote`, so a local
        # entry name inside a remote path cannot break its match
        self.first_rules: List[Rule] = []
        self.user_rules: List[Rule] = []  # of `id_rules`, those of `[sanitize] patterns` (`_more`)
        self.clinical_rules: List[Rule] = []  # of `id_rules`, those of the CLINICAL pack
        self.path_rules = list(path_rules)
        self.id_rules = list(id_rules)
        self.pos_rules = list(pos_rules)
        self.keep_files = list(keep_files)
        # a long name is also matched with its separators left out, but not when that form is a
        # stop word or lies inside a placeholder's word (the second pass would withhold the line)
        words = PLACEHOLDER_WORDS | {p.strip("<>").replace("_", "") for p in self.placeholders()}
        self.entries = inventory.matcher(entries, STOP_WORDS, words)
        # the placeholders the steps write, longest first (remote roots, added later, write
        # <PROTECTED>, already one of them)
        self.holes = re.compile("|".join(re.escape(p) for p in sorted(self.placeholders(),
                                                                       key=len, reverse=True)))
        self.tokens = sorted(set(tokens), key=len, reverse=True)
        self.index = nameindex.Index()  # names of a plain list, and in the prompt check of entries
        self.cut: List[str] = []  # `cut_entries`
        self.re_names: Optional[Pattern[str]] = None
        if self.tokens:
            alt = "|".join(re.escape(t) for t in self.tokens)
            self.re_names = re.compile(rf"(?<![A-Za-z0-9])(?:{alt})(?![A-Za-z0-9])", re.I)

    @classmethod
    def from_config(cls, cfg: "config.Config", extra_names_from: Sequence[str] = (),
                    entries: bool = False, names_lines: Sequence[str] = (),
                    identifiers_only: bool = False, clinical: bool = True,
                    remote_names: Iterable[str] = ()) -> "Sanitizer":
        """Build from a loaded config (and extra names files). With `entries`, it also lists the
        protected roots and masks every entry name (the caller must be able to read the roots),
        and the `remote_names` (remotenames).
        With `identifiers_only` (the prompt scan): no detail rules of a built-in pack, no
        positions, no names, no entries, and only the configured roots and patterns.
        `clinical=False` (the project scan, the commit check) leaves the CLINICAL pack out.
        Raises SanitizerError."""
        return cls._build(cfg, list(extra_names_from), list(names_lines), entries,
                          identifiers_only, clinical, remote_names)

    @classmethod
    def _build(cls, cfg: "config.Config", names_files: Sequence[str],
               name_lines: Iterable[str], entries: bool = False,
               identifiers_only: bool = False, clinical: bool = True,
               remote_names: Iterable[str] = ()) -> "Sanitizer":
        try:
            if identifiers_only:
                names_files, name_lines, entries = [], [], False
            if cfg.problem:
                raise SanitizerError("the config has a problem")
            names = [n for n in dict.fromkeys(cfg.packs or DEFAULT_PACKS) if n != CLINICAL]
            packs = [load_pack(n) for n in names + [CLINICAL][:clinical]]
            drop = (lambda p, r: r[1] in p.detail) if identifiers_only else (lambda p, r: False)
            path_rules = [r for p in packs for r in p.paths if not drop(p, r)]
            # the clinical rules last: what a rule of the user masks shows that rule's placeholder
            id_rules = [r for p in packs[:len(names)] for r in p.identifiers if not drop(p, r)]
            own = len(id_rules)
            id_rules += [parse_rule(v, "[sanitize] patterns") for v in cfg.sanitize_patterns]
            last = len(id_rules)
            id_rules += [r for p in packs[len(names):] for r in p.identifiers]
            # identifiers in any letter case: entry names are matched in any case too
            id_rules = [(re.compile(rx.pattern, rx.flags | re.IGNORECASE), r) for rx, r in id_rules]
            pos_rules = [] if identifiers_only else [r for p in packs for r in p.positions]
            keep = [k for p in packs for k in p.keep_files]
            # Stop words come from the built-in list only: a rule's placeholder must never
            # exempt an entry name or a name token from masking.
            stop = set(STOP_WORDS)
            lists = [list(name_lines)] + [read_names_file(f) for f in (
                [] if identifiers_only else list(cfg.names_from)) + list(names_files)]
            tokens: Set[str] = set()
            index = nameindex.Index()
            for listed in lists:
                tokens |= name_tokens(listed, stop) | index.add_list(listed, stop)
            # with the inventory (a gateway run): every folder a pattern matches now, looked up
            # in a set (a regex of tens of thousands of paths takes minutes to build)
            known = {f for p in cfg.patterns for m in pathmatch.matches(p)
                     for r in (m, os.path.realpath(m)) for f in (r, normalize(r))
                     } if entries else set()
            pset = paths.ProtectedSet(cfg.roots if identifiers_only else cfg.all_roots,
                                      cfg.patterns)
            roots = {f for r in pset.roots for f in (r, normalize(r))}
            ents: set[str] = set()
            if entries:
                try:
                    ents = inventory.build(cfg.roots, cfg.patterns, cfg.inventory_limit,
                                           {w.casefold() for w in stop}, remote_names)
                except inventory.InventoryError as exc:
                    raise SanitizerError(str(exc))
            san = cls(pset, path_rules, id_rules, pos_rules, keep, tokens, ents, known,
                      roots)
            san.index = index
            san.user_rules, san.clinical_rules = id_rules[own:last], id_rules[last:]
            return san
        except SanitizerError:
            raise
        except Exception as exc:  # noqa: BLE001 - fail closed on anything
            raise SanitizerError(f"cannot build the sanitizer ({type(exc).__name__})")

    def placeholders(self) -> "Set[str]":
        """Every placeholder this sanitizer writes (computed when asked: remote roots are added
        after the build)."""
        rules = self.first_rules + self.path_rules + self.id_rules + self.pos_rules
        return {r for _rx, r in rules} | {"<PROTECTED>", "<ENTRY>", "<NAME>", samplenames.SAMPLE}

    def identifier_placeholders(self) -> "Set[str]":
        """The placeholders that stand for a subject, a sample or a protected name: identifier
        and path rules (a patient's folder), names, entries and protected paths (not files,
        reads, dates, positions or numbers). Not the CLINICAL rules: a masked e-mail address or
        MRN does not say that the site's sample IDs have a rule."""
        rules = [r for r in self.path_rules + self.id_rules if r not in self.clinical_rules]
        return {r for _rx, r in rules if r not in NOT_SUBJECTS} | \
            {"<PROTECTED>", "<ENTRY>", "<NAME>"}

    def _apply(self, rules: Sequence[Rule], line: str) -> str:
        for rx, repl in rules:
            if repl == KEEP_PLACEHOLDER and self.keep_files:
                line = rx.sub(lambda m, r=repl: m.group(0) if self._kept(m.group(0)) else r, line)
            elif PART in rx.groupindex:
                line = rx.sub(lambda m, r=repl: _replace_part(m, r), line)
            else:
                line = rx.sub(lambda _m, r=repl: r, line)
        return line

    def _kept(self, token: str) -> bool:
        base = token.rsplit("/", 1)[-1]
        return any(k.fullmatch(base) for k in self.keep_files)

    def _mask(self, line: str, table: bool, cells: Sequence[Tuple[int, int, str, int]] = ()) -> str:
        return self._more(line, self._steps(line, table), table, cells)

    def cut_entries(self, names: Iterable[str]) -> None:
        """Mask one of `names` also when a program cut its end off, to the width of a column (SLURM's `squeue`
        prints 8 characters of a job's name, `sacct` 10 with a `+`): a word of 8 characters or more that such
        a name starts with."""
        self.cut = sorted({inventory.fold(n).casefold() for n in names if len(n) > 8})

    def _cut(self, folded: str) -> Iterator[Tuple[int, int, str, int]]:
        for m in re.finditer(r"[^\s|]{8,}", folded) if self.cut else ():
            word = m.group().rstrip("+").casefold()
            i = bisect.bisect_left(self.cut, word)
            if len(word) > 7 and self.cut[i:] and self.cut[i].startswith(word):
                yield m.start(), m.start() + len(word), "<ENTRY>", -1

    def _more(self, line: str, out: str, table: bool,
              cells: Sequence[Tuple[int, int, str, int]] = ()) -> str:
        """`out`, the steps' output for `line`, with the protected paths and names in other
        spellings masked too (`_paths`, `inventory.matcher`), and each rule's own matches on the
        line read as `inventory.fold` writes it, with a line break or tab inside a quoted text (`\\n`)
        as spaces (the user's own rules also with `_` read as `-`);
        each widened to the whole of a number it starts or ends inside; `cells` are such matches
        of the caller's own (TextTable). Only where `out` still shows the line's own characters
        (`_shown`): what the steps masked stays as they wrote it."""
        folded = _BREAK.sub("  ", inventory.fold(line))
        found = self._paths(folded) if self.protected is not None and (
            folded != line or self.dashed_roots) else []
        found += cells
        found += self._cut(folded)
        found += [(s, e, r, -1 if r == nameindex.ENTRY else _LISTED)
                  for s, e, r in self.index.spans(folded)]
        dashed = folded.replace("_", "-") if self.user_rules and "_" in folded else folded
        named = _latin(folded) if self.clinical_rules else folded
        if folded == line == dashed == named and not found and (self.entries is None
                                                       or not self.entries.other(folded)):
            return out
        found += [] if self.entries is None else [(s, e, "<ENTRY>", -1)
                                                  for s, e in self.entries.spans(line)]
        rules = self.path_rules + self.id_rules + ([] if table else self.pos_rules)
        for k, (rx, repl) in enumerate(rules):
            found += [(*_span(m), repl, k) for m in rx.finditer(folded)
                      if m.end() > m.start() and not (repl == KEEP_PLACEHOLDER and self.keep_files
                                                      and self._kept(m.group(0)))]
        if dashed != folded:
            found += [(*_span(m), repl, len(rules)) for rx, repl in self.user_rules
                      for m in rx.finditer(dashed)]
        if named != folded:
            found += [(*_span(m), repl, len(rules)) for rx, repl in self.clinical_rules
                      for m in rx.finditer(named)]
        if self.re_names is not None:
            found += [(m.start(), m.end(), "<NAME>", len(rules))
                      for m in self.re_names.finditer(folded) if m.end() > m.start()]
        if not found:
            return out
        places = _shown(line, out, self.holes)
        # spans and pieces are both in line order and do not overlap among themselves: one walk
        cuts: List[Tuple[int, int, str]] = []
        j = 0
        for s, e, r in _whole_numbers(line, found, table):
            while j < len(places) and places[j][1] + places[j][2] <= s:
                j += 1
            k = j
            while k < len(places) and places[k][1] < e:
                o, a, n = places[k]
                lo, hi = max(s, a), min(e, a + n)
                if lo < hi:
                    cuts.append((o + lo - a, o + hi - a, r))
                k += 1
        parts, pos = [], 0
        for s, e, r in cuts:
            parts += [out[pos:s], r]
            pos = e
        parts.append(out[pos:])
        return "".join(parts)

    def _steps(self, line: str, table: bool) -> str:
        line = self._apply(self.first_rules, line)
        if self.protected is not None:
            # another spelling of a path (`<root>\/Zorro` from JSON, `<root>//x`, `<root>/./x`):
            # the line is read plain where that makes a protected path, so the name after it
            # is masked too
            plain = paths.plain_spelling(line)
            spans = self.protected.text_spans(plain) if plain != line else []
            if spans:
                # plain from the first protected path on; the text before it stays as written
                plain, pos = paths.plain_spelling_map(line)
                cut = spans[0][0]
                line = line[:pos[cut]] + plain[cut:]
        if self.protected is not None:
            # the root (or pattern) part first, as a mark; then the entry names, which may hold
            # spaces; then the mark with the rest of the path (names, now placeholders, and
            # path characters) becomes one placeholder: no part of `Doe Jane/x` is left
            line = self._marked(line)
        line = self._entries(line)
        if self.protected is not None:
            # a mark and the rest of its path; one whose path goes on past the root or the
            # pattern (`<root>/New Person 7`) is followed by `_GOES_ON` for `_tail`
            line = _AFTER_MARK.sub(
                lambda m: "<PROTECTED>" + (_GOES_ON if len(m.group(0)) > 1 else ""), line)
            line = _tail(line)
        line = self._apply(self.path_rules, line)
        line = self._apply(self.id_rules, line)
        if self.re_names is not None:
            line = self.re_names.sub("<NAME>", line)
        if not table:
            line = self._apply(self.pos_rules, line)
        return line

    def _entries(self, line: str) -> str:
        """Entry names as `<ENTRY>`; but where an entry name lies inside what a file or
        identifier rule matches, that whole match becomes the rule's placeholder, as it would for
        a name that does not exist. The same text is masked as before (or more): only which
        placeholder it reads as changes."""
        rx = self.entries
        if rx is None:
            return line
        hits = [(m.start(), m.end()) for m in rx.finditer(line)]
        if not hits:
            return line
        spans: List[Tuple[int, int, str]] = []
        for rule, repl in self.path_rules + self.id_rules:
            spans += [(m.start(), m.end(), repl) for m in rule.finditer(line)
                      if m.end() > m.start() and _MARK not in m.group(0)
                      and not (repl == KEEP_PLACEHOLDER and self.keep_files
                               and self._kept(m.group(0)))]
        parts: List[Tuple[int, int, str]] = []
        for a, b in hits:
            cover = next(((s, e, r) for s, e, r in spans if s <= a and b <= e), None)
            parts.append(cover or (a, b, "<ENTRY>"))
        parts.sort()
        merged: List[List] = []
        for a, b, r in parts:  # overlapping parts are joined; <ENTRY> wins a tie (more masked)
            if merged and a < merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
                if r == "<ENTRY>" or merged[-1][2] != r:
                    merged[-1][2] = "<ENTRY>"
            else:
                merged.append([a, b, r])
        out, pos = [], 0
        for a, b, r in merged:
            out += [line[pos:a], r]
            pos = b
        out.append(line[pos:])
        return "".join(out)

    def _marked(self, line: str) -> str:
        """Every protected root or pattern match as the mark. A pattern's wildcard may hold
        spaces, so its match runs to the end of the name, or past it. When the longest folder
        the pattern matches now starts at the match, that folder is marked whole (also when it
        holds characters the wildcard stops at: `phi_O'Brien Pat`), and the text after it is
        kept only when no name can go on there (`/`, a tab, the line's end, a count as in
        `: 12 reads`); otherwise the mark runs to the end of the line, so a longer name that is
        not on disk never leaks. An open match (its last wildcard met a quote or a shell
        character: `phi_New;Quux`) that no such folder covers runs to the end of the line too.
        Every match counts, also one inside or across another: overlapping matches are joined."""
        if self.protected is None:
            return line
        out: List[str] = []
        pos = 0
        for start, end in self._marks(line, self.protected.text_spans(line)):
            out += [line[pos:start], _MARK]
            pos = end
        out.append(line[pos:])
        return "".join(out)

    def _marks(self, line: str, spans: Sequence[Tuple[int, int, bool]]
               ) -> List[Tuple[int, int]]:
        """Where `_marked` puts its marks, for the protected matches `spans` in `line`."""
        marks: List[Tuple[int, int]] = []
        for start, end, open_ in spans:
            for size in self.known_lengths:
                stop = start + size
                if stop <= len(line) and _key(line[start:stop]) in self.known and \
                        (stop == len(line) or not _NAME_CHAR.match(line[stop])):
                    end = stop if _KEEP_AFTER.match(line, stop) else _line_end(line, stop)
                    break
            else:
                if open_ and _key(line[start:end]) not in self.root_keys:
                    end = _line_end(line, end)
            end = max(end, start + 1)
            if marks and start <= marks[-1][1]:
                marks[-1] = (marks[-1][0], max(marks[-1][1], end))
            else:
                marks.append((start, end))
        return marks

    def _paths(self, folded: str) -> List[Tuple[int, int, str, int]]:
        """The protected paths in `folded` (a line as `inventory.fold` writes it) where a root or
        pattern is read with every dash as `-`, as the steps would mask them: each mark with
        the rest of its path, to the next tab or the line's end when the name goes on."""
        found = []
        for start, end in self._marks(folded, self.protected.text_spans(folded, dashes=True)):
            stop = _REST_OF_PATH.match(folded, end).end()
            if stop > end and not _ENDED.match(folded, stop):
                stop = _line_end(folded, stop)
            found.append((start, stop, "<PROTECTED>", -2))
        return found

    def clean(self, line: str, table: bool = False,
              cells: Sequence[Tuple[int, int, str, int]] = ()) -> str:
        """The line with its identifiers masked (table mode: identifiers only). Never raises:
        a line it cannot process comes back as the fixed notice."""
        try:
            line = normalize(line)
            out = self._mask(line, table, cells)
            # the masks must not leave what they mask: a second pass changes nothing (a line
            # the masks left as it was is that second pass already)
            if out != line and self._mask(out, table) != out:
                return WITHHELD
            # nor a name written with escapes, as ordinary tools print one (git's octal quoting,
            # JSON's \u, Python's \x, a URL's %XX): the masked line, decoded, holds nothing
            # more to mask (the line is not rewritten: its escapes may be what its reader needs)
            if "\\" in out or "%" in out:
                plain = normalize(unescape(out))
                if plain != out and self._mask(plain, table) != plain:
                    return WITHHELD
            return out
        except Exception:  # noqa: BLE001 - fail closed on anything
            return WITHHELD


# ---- column mode (`phiward run --table` only) ---------------------------------------------------

IDCOL = "<IDCOL>"
# column headers that name an identifier, as `col_key` globs; `[sanitize] id_columns` (user config
# only) adds to them. Broad on purpose: a numeric column such as `n_samples` shows <IDCOL>
BUILTIN_ID_COLUMNS = (
    "id", "id*", "*id", "*_ids", "*_id_*", "pt", "pt_*", "*_pt", "subj*", "*sample*", "*patient*",
    "*subject*", "*donor*", "*mrn*", "*barcode*", "*accession*", "*specimen*", "*record*",
    "*chart*", "*encounter*", "*visit*", "*ssn*", "*phone*", "*zip*", "*_no", "*number*", "case",
    "case_*", "*_case", "*birth*", "*dob*", "*num", "*nbr", "*rec*", "acc*", "caseno", "ptno",
    "patno", "labno", "empi", "fin", "csn", "participant*", "individual*", "proband*", "person*",
    "*date*")
# an `[sanitize] id_columns` entry as written: a header or a glob
ID_COLUMN_ENTRY = re.compile(r"[A-Za-z0-9 _.#*?\[\]!-]{1,64}")
_HEADER_FIELD = re.compile(r"#?[A-Za-z_][A-Za-z0-9_ .()/%+\-]{0,63}")
_NUMBER = re.compile(r"[-+]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)(?:[eE][-+]?\d+)?%?")
_PCT_ESCAPE = re.compile(r"%[0-9A-Fa-f]{2}")
NO_HEADER_NOTE = "[--table: no header line was found; the output was masked as text]"


def col_key(name: str) -> str:
    """A column header (or an `id_columns` entry) in the form globs are matched against: spaces
    stripped, one leading `#` dropped, case folded, each run of spaces, `-` and `.` as `_`
    (`Patient ID`, `sample-id`, `#Sample.ID` become `patient_id`, `sample_id`)."""
    name = name.strip()
    if name.startswith("#"):
        name = name[1:].strip()
    return re.sub(r"[ .\-]+", "_", name.casefold())


def _words(norm: str, delim: str) -> bool:
    """Whether the line has 2 or more fields and each looks like a column name: a letter or `_`
    first (after an optional `#`), no quote, no run of 3 digits."""
    fields = norm.split(delim)
    return len(fields) >= 2 and all(
        _HEADER_FIELD.fullmatch(f.strip()) and not re.search(r"\d{3}", f) for f in fields)


def _csv_cells(line: str, sep: str = ",") -> List[str]:
    """The cells of a CSV line, one in double quotes without them (none past csv's own limit)."""
    try:
        return next(csv.reader([line], delimiter=sep, skipinitialspace=True), [])
    except csv.Error:
        return []


def _rows(lines: Iterable[str], sep: str, n: int) -> Iterator[List[str]]:
    """The cells of each row of a table with `n` columns; `sep`: what stands between them ("" for one column). A
    cell in quotes may go on over many lines; each of them is read as a row of its own as well, as a quote may
    just be left open (`5"` for inches)."""
    if not sep:
        yield from ([line.strip(' "')] for line in lines)
        return

    def fit(row: List[str]) -> List[str]:
        # one cell more: the names that R gives its rows; fewer: as `TextTable._cells`
        fits = len(row) in (n, n + 1) or sep == "\t" and 1 < len(row) < n
        return [c.strip(' "') for c in row[max(len(row) - n, 0):]] if fits else []

    def taken() -> Iterator[str]:
        for line in lines:
            read.append(line)
            yield line + "\n"

    read: List[str] = []  # the lines of this row
    rows = csv.reader(taken(), delimiter=sep, skipinitialspace=True)
    while True:
        try:
            row = next(rows, None)
        except csv.Error:  # a cell past csv's own limit: a quote left open
            row = []
        if row is None:
            return
        yield fit(row) or fit(read[0].split(sep))
        for line in read if len(read) > 1 else ():
            yield fit(_csv_cells(line, sep)) or fit(line.split(sep))
        read.clear()


# how a table's cells are told apart in text: tabs, commas, `|` (psql, Markdown; polars and
# sqlite3 draw theirs), `&` (LaTeX), and two spaces or more (`column -t`)
_TEXT_CELLS = tuple(map(re.compile, (
    r"(?:^|(?<=\t))[^\t]*", r'(?:^[+\-]?|(?<=,))(?: ?"[^"]*(?:""[^"]*)*"(?=,|$)|[^,]*)', r"(?:^|(?<=\|))[^|]*",
    r"(?:^|(?<=[^\\]&))[^&]*", r"\S+(?: \S+)*")))
_COMMAS = _TEXT_CELLS[1]
_OPEN_COMMAS = re.compile(_COMMAS.pattern.replace('"(?=,|$)', '(?:"(?=,|$)|$)'))  # a quote that goes on in the next line
# in a header's cell: LaTeX's backslashes, and the type that a notebook of R writes after a name
_MARKUP = re.compile(r"(?<!\\)\\{1,4}(?=_|$)| ?&lt;\w{1,8}&gt;")
_DRAWN = str.maketrans("\u2502\u2506\u2503\u2551", "||||")
# a header's cell: up to 64 characters with a letter or no digit (`MRN #`, `5hmC`, pandas' `...`), or a
# year, and none of code's
_HEAD_CELL = re.compile(r"(?!.{65})(?!.*[={};$\\])(?:.*[^\W\d_].*|\D*|(?:19|20)\d\d)")
_TYPES = re.compile(r"\s*(?:(?:<\w+>|-+)(?:\s+|$)){2,}")  # below a header of a tibble, of sqlite3
# above a table with a column for each record (`df.T`; in R, `t(m)`)
_NUMBERED = re.compile(r"\s+\d+(?:\s+(?:\d+|\.\.\.))*|(?:\s+\[,\d+\])+|(?:,\w+)+")
# what stands before a line: `12:`, `path:12:`, `12-`, `path.csv-12-` (`grep -n`, the Grep tool),
# `path.csv:` (`grep` over several files), a number and a tab (`cat -n`), `< ` (`diff`), the `+` of `git diff` before a
# header line of a VCF or SAM file; not a date's year, nor in such a line. A path has an ending (`.csv`), or no comma, tab,
# bar or two spaces: a row with a time in it (`2<tab>99900012,2024-01-02 10:30:00`) is not one
_PLACE = re.compile(r"(?!##|@RG\s)(?:(?:(?:[^:]*\.[A-Za-z]\w*|(?:(?!  )[^:,|\t])+):)?\d+:|\d+-(?!\d\d-\d\d)|[^:]+?\.\w+-\d+-| *\d+\t|(?=[^:\s,|./]*[./])[^:\s,|]*:"
                    r"|[^:,|\t]*/[^:,|\t/]*\.\w+:(?=\S)|[<>] |[+-](?=##|#CHROM\t|@[A-Z]{2}\t))")
# a line that is one JSON string, as a notebook file keeps the lines of a table
_QUOTED = re.compile(r'\s*"((?:[^"\\]|\\.)*?)(?:\\n)?",?\s*')
# where an HTML table or a row of it starts, or a cell: its attributes, and its text after the tags in it
_WEB = re.compile(r"<(?:(table|tr)\b|(t[hd])\b([^<>]*)>(?:\s*<(?!/|t[hdr]\b)[^<>]*>)*([^<]*))", re.I)
_SPACE = ("&quot;", "&nbsp;")
_SPAN = re.compile(r"\b(col|row)span=\W{0,2}(\d{1,3})", re.I)
# the line below a printed pandas Series, with its name; a row of it: an index and its value, two
# spaces apart or more (or no value), and the dots for the rows left out; polars writes the name first
_SERIES = re.compile(r"(?:Freq: \S+, )?Name: (.{1,64}?), (?:Length: \d+, )?dtype: .+")
_SERIES_ROW = re.compile(r"(?!.{500}) *\S.*?  .*| +\.{2,3} *")
_HEADER = re.compile(r"##[\w.-]+=|@(?:RG|PG|CO)\s")  # a line of a VCF or SAM file's header with another below it
_NO_VALUE = re.compile(r" *(?:\S+|\S.*  +\.{2,3})")
_MISSING = {"", "NaN", "NaT", "null", "NA", "<NA>", "None"}
_POLARS = re.compile(r"Series: '(.{1,64})' \[.+\]")
# a label before a list of its values: `$ mrn : int 99900012 99912345` (R's `str()`), `$ mrn <i64> ...`
# (`glimpse()`), `mrn = c(...` (`dput()`), `"mrn": [...`, `'mrn': {0: ...` (pandas); `$mrn`, alone on
# its line, above the values (an R list)
_BESIDE = re.compile(r"""\$\ `?([^:<`$]{1,64}?)`?\s*(?::|<\w+>)
    |(?:(?<![\w.])([^\W\d][\w.]{0,63})|\\?["'`]([^"'`\\]{1,64})\\?["'`])(?:\s*[:=]\s*|\ (?=\[["'\d]))
     (c\(|(?:np\.(?:u?int\d+|float\d+|str_|datetime64)|Decimal|(?:np\.)?array)\(|\[+|\{(?=\s*(?:\\?["']?\d+\\?["']?\s*:|$)))
    |^\$(?:.*\$)?`?([^`$]{1,64}?)`?\s*$""", re.X)
# a column's name at the start of a line with a list of its values: `mrn -> [99900012]`, `mrn (int64): 2 values, [...`, as a loop
# over the columns prints them; not code (`patient_name in [...]`, `patient_name: Literal[...]`). Or alone, above such a line
_EACH = re.compile(r"""[^\w$]*([^\W\d]\w{0,63})\b(?:(?!\b(?:in|for|if|and|or|not|is)\b)[^\[\]{}"'`=]|(?<=\w)=(?=\s*\d)){1,60}?(?<![\w)\]])(?=[\[{]\s*(?:["'\d]|[\w.]+\())""")
_ABOVE = re.compile(r"[=\-#:* ]*([^\W\d][\w .]{0,63}?)[=\-#:* ]*(?:<\w+>)?")
_KEYED = re.compile(r"""\s*(?:\\?["']?\d+\\?["']?\s*:|\})""")
# of such a list: a value in quotes, one that starts with a digit, a bracket
_VALUE = re.compile(r"""\\?(["'])((?:(?!\1)[^\\])*)\\?\1|(?<![\w.])((?:datetime\.)?date(?:time)?\(\d[\d, ]*\)?|\d[\d./+\-]*(?:e\+\d+)?)|([\[\](){}])""")
# what a table written as lists is made of (`_rows`): a value in quotes (`\"` in a notebook file; without its end, all of the
# line), a bracket, a comma, a word between them
_TOKEN = re.compile(r"""(?<!\w)[bru]?(?:"((?:[^"\\]|\\.)*)(?:"|\\?$)|'((?:[^'\\]|\\.)*)(?:'|\\?$))
    |\\"((?:[^"\\]|\\\\(?:\\.|[^\\])|\\[^"\\])*)(?:\\"|\\{0,3}$)|([\[({])|([\])}])|(,)|([^\s\[\](){},"'\\]+|["'\\])""", re.X)
# before such a list, when it stands in no other bracket: nothing, or words (`first row: [...]`, `row=[...]`, `row = [...]`, which
# may be code: `code`); after some words it is no row
_BEFORE = re.compile(r"(?!.*(?:\b(?:return|yield|in|not|and|or|if|else|elif|assert)\s*|(?i:shape|size)\W*)$)"
                     r"(?:[^=(\[{\"'`]|(?<=\w)'(?=\w))*(?:(?<=[\w)\]])(?P<code>\s+)?=\s*)?")
_BARE = re.compile(r"(?![+\-]?\d{0,4}\.\d+$)[+\-]?\d.*")  # a cell not in quotes: a number with no fraction, a date; not the name of a call
_UNQUOTED = re.compile(r"-?\d{1,4}|null|None|nan|NaN")  # the name of a column, when it is not in quotes
# a cell of R's `summary()`, and its words that are no value
_STAT = re.compile(r"(\S[^:]*?) *: *([\w.+\-/]+)")
_STATS = {"Min.", "1st Qu.", "Median", "Mean", "3rd Qu.", "Max.", "Length", "Class", "Mode", "NA's", "(Other)"}
# a column's name and its type (`df.dtypes`, `df.info()`): no header
_TYPED = re.compile(r".*\s(?:u?int\d+|float\d+|bool(?:ean)?|object|category|str(?:ing)?|datetime64\[.*\])", re.I)
# the last word of another column's name (`Cancer Type`), which is no person's
_COLUMN = {"type", "code", "status", "id", "date", "age", "race", "ethnicity", "stage", "grade",
           "histology", "purity", "ploidy", "gene", "panel", "cohort", "diagnosis", "site", "score",
           "count", "number", "name", "group", "notes", "comment", "comments", "description", "table", "column"}
# what a merge or a CSV with a column twice adds to a header: `dob_x`, `dob_2`, `dob.1`
_AGAIN = re.compile(r"(?<=[^\W\d_])[_.](?:[xy]|\d{1,2})$")
# headers that are a label in a table only (`first` and `last` when both are there): in code `fname` is
# a file's name, `first` a position
_SHORT = {"fname": "first_name", "first": "first_name", "last": "last_name"}
_ROW_NO = re.compile(r"(?:\[\d+,\])?[ \t\"+\-]*")  # before the value of a column alone; a row of an R matrix
_END = 1 << 30  # past the end of any line
_WORD_START = re.compile(r"(?<![^\W_])(?=\S)")
# made-up values: a header is a clinical label when a clinical rule masks one of them after it
_PROBES = ("99900012", "Jane Example", "Example", "1950-01-02", "2125550143", "900123456", "s99-12")
# what a column holds, by the first of _PROBES that its label masks
_COLUMN_KINDS = {1: nameindex.NAME, 2: nameindex.NAME, 0: nameindex.MRN, 3: nameindex.BIRTH, 5: "<SSNID>", 4: "<PHONENO>"}
VALUES = 2.0  # seconds of the processor's time for the values of the tables that a command names
_MOST = 1000  # of what is kept of one line: labels, columns


def _label(header: str) -> str:
    """A column's header as the clinical rules read it."""
    header = _AGAIN.sub("", header)
    return _SHORT.get(header.casefold(), header)


def _found(texts: Set[str], line: str) -> Iterator[Tuple[int, int]]:
    """Where one of `texts` stands in `line` and is no part of a longer word (`_` ends one); in one
    pass, as a long line may hold thousands."""
    sizes, first = sorted(set(map(len, texts))), {t[:1] for t in texts}
    for m in _WORD_START.finditer(line):
        s = m.start()
        if line[s] in first:
            yield from ((s, s + n) for n in sizes if s + n <= len(line) and line[s:s + n] in texts and
                        not line[s + n:s + n + 1].isalnum())


class _Place(NamedTuple):
    """Where the cells of a clinical header are, in a table read by place. `how`:
    "right": a cell ends where its header ends, in a row as long as the header's line or with two
    spaces in it
    "full": so too, in a row just as wide as the header's line, which may be a sentence
    "left": a cell starts where its header starts, in a row with two spaces in it, or with a cell
    below the start of each header in `starts`
    "index": so too, in any row (below the names of a pandas index, or a line of types)
    "line": the whole line is the cell (one column alone)
    "alone": so too, in a file with one column (`TextTable._from_files`): beside it, a count at most"""
    label: str
    start: int  # of the column: up to the header before it
    head: int  # where the header ends
    end: int  # of the column: up to the next header
    how: str
    width: int = 0  # of the header's line
    inner: Tuple[int, ...] = ()  # the space before each shorter label in it: it may be two headers
    starts: Tuple[int, ...] = ()

    def cell(self, row: str, length: int, cut: bool = False) -> Tuple[int, int]:
        """Where `row` (`length` with the spaces at its end) has its cell, or (0, 0). `cut`: its end is missing."""
        start, end = self.start, min(self.end, len(row))
        if cut and start < len(row) < (self.end if self.end < _END else self.head):
            return max(row.rfind("  ", start) + 2, start), len(row)
        if self.how in ("right", "full"):
            if length < self.end or row[self.end:self.end + 1].strip() or \
                    not cut and (length < self.width and "  " not in row or
                                 self.how == "full" and not len(row) <= self.width <= length) or \
                    not all(row[i:i + 1].strip() for i in self.inner):
                return 0, 0
            gap = row.rfind("  ", start, len(row[:end].rstrip(" ")))
            if gap >= 0:
                return gap + 2, end  # no cell holds two spaces
            return (0, 0) if start and row[start:start + 1].strip() else (start, end)
        gap = row.find("  ", start, end)
        if not row[start:start + 1].strip() or start and row[start - 1].strip() or \
                gap < 0 and row[self.end - 1:self.end].strip() or \
                gap >= 0 and row[gap:self.head].strip() or \
                self.how == "left" and "  " not in row and not (len(self.starts) > 1 and all(
                    row[i - 1:i] in ("", " ") and row[i:i + 1].strip() for i in self.starts if not cut or i < len(row))):
            return 0, 0
        end = gap if gap >= 0 else end
        return (start, end) if all(row[i:i + 1].strip() for i in self.inner if i < end) else (0, 0)


class _Open:
    """A bracket in a text that is not closed yet: a list, a tuple, an object, or a call (`TextTable._rows`)."""
    __slots__ = ("kind", "row", "outer", "code", "n", "cells", "count", "words", "dots", "full", "plain", "names", "key")

    def __init__(self, kind: str, row: bool, cell: Tuple[int, int, int], outer: "Optional[_Open]", code: bool):
        self.kind, self.row = kind, row  # "" for a call or a subscript; whether it may be a row of a table
        # the outermost one, and whether that one is code (a call, or after ` = `), with no row that holds an identifier yet
        self.outer, self.code = outer or self, code
        self.n, self.cells = 0, [cell]  # its commas; its cells in this line: number, first value (in `values`), start
        # numpy puts only spaces between them: its own values, in all lines; those in this line, as `cells`; the number of the
        # cell `...`, which stands for all columns but the first and the last three (-1: none)
        self.count, self.words, self.dots = 0, [], -1  # type: int, List[Tuple[int, int, int]], int
        self.full = self.plain = False  # the last cell has something in it; a value stands in it
        self.names: Optional[List[str]] = []  # its values, while each may be the name of a column
        self.key = ""  # of an object: the last text in quotes, with a colon after it


class TextTable:
    """`Sanitizer.clean` over the lines of one text, which also reads a table's cell with its
    column header as the label before it: `1950-01-02` under `dob` is masked as `dob: 1950-01-02`
    is, by the CLINICAL rules (so a column counts only when its header is such a label, and a
    cell only when it looks like its value). A line of words with such a header starts a table;
    an empty line ends it, and so does a header with another number of cells. A line of words
    with as many cells adds its labels to the table: it is another header, or a row with a word
    such as `Deceased`. pandas and R set columns one space apart: there a cell is found by its
    place (`places`). A line of two cells is a label and its value (one record, as `df.iloc[0]`
    prints it), or a label and the list of its values (`_beside`). A cell of an HTML table goes by
    its column too (`_web`): a notebook file holds each table it shows as text and as HTML. A row
    printed without its header (`tail`, `grep`) is read below the one of its file (`files`). Made
    fresh for each text."""

    def __init__(self, san: Sanitizer, table: bool = False, files: "Optional[tablefiles.Files]" = None):
        self.san = san
        self.table = table  # as `clean`'s
        self.cells = _TEXT_CELLS[0]
        # for each column its labels, one for each of _PROBES it masks (none: no clinical label)
        self.names: List[Dict[int, str]] = []
        self.places: Dict[_Place, None] = {}  # the labels of a table read by place
        self.inner = False  # the header stood after a line number, a path or a quote
        # the line before, its length with the spaces at its end, and where it starts (`parts`)
        self.last, self.width, self.at = "", 0, 0
        self.records = False  # each line is a label and a value for each record
        self.series = ""  # the name of the pandas Series the line is a row of (`Lines`)
        self.named: List[Tuple[int, int]] = []  # names of a list in the line (`Lines`)
        self.cut = False  # the line has no end: it may be the start of a row
        # the list whose values the line goes on with: its label, its brackets ("": it ends with
        # the line; a line break: with an empty line), and how many are open
        self.open = ("", "", 0)
        self.quoted = False  # its first line stood in a notebook's quotes
        # tables written as lists (`_rows`): their labels by column, for each number of columns; the open brackets, of the
        # text and of a notebook's lines in it, and the last character of the line before
        self.listed: Dict[int, List[Dict[int, str]]] = {}
        self.brackets: Dict[bool, Tuple[List[_Open], str]] = {}
        # how many cells the rows had that came before such names; whether names came for one of them
        self.unread: Set[int] = set()
        self.late = False
        # an HTML table: its labels by column, the next cell's column, the columns that a cell
        # above still spans (for how many rows), and the last label of the row
        self.web: Dict[int, Dict[int, str]] = {}
        self.column, self.spanned, self.beside = 0, {}, ("", -1)  # type: int, Dict[int, int], Tuple[str, int]
        self.labels: Dict[str, List[int]] = {}  # header cells looked at before
        self.told: Dict[Tuple[str, str], List[Tuple[int, int, str, int]]] = {}  # cells looked at before, with their label
        self.people = False  # the last header has the columns `first` and `last`
        self.files = files
        self.samples = files.samples if files else samplenames.Names()
        self.heads = [re.compile(rx.pattern.split(f"(?P<{PART}>")[0], rx.flags)
                      for rx, _r in san.clinical_rules if PART in rx.groupindex]

    def __copy__(self) -> "TextTable":
        """Another one at this line, to read a line with and forget it: this one does not change."""
        new = TextTable.__new__(TextTable)
        new.__dict__.update(self.__dict__)
        new.listed, new.web, new.spanned = dict(self.listed), dict(self.web), dict(self.spanned)
        new.brackets = copy.deepcopy(self.brackets)
        return new

    def line(self, text: str) -> str:
        """The line as shown. Never raises."""
        try:
            whole, at, norm = self.parts(text)
            if self.files:
                self._from_files(self.files, whole[:at])
            moved = self.width - len(norm)
            if moved > 0 and at <= self.at and "\t" not in norm and \
                    self.last[moved:moved + 2] == "  " and norm[:1].strip():
                # pandas writes a header as long as its rows: this one stood after other text
                # (`print("df:", df)`, `f"{df=}"`, `logging.info(df)`)
                self._by_place(self.last[moved:], "left")
                self.inner = at > 0
            # a row has the same before it as its header
            cells = self._spans(whole, self._labelled(whole, not (at and self.inner)))
            if at:
                cells += [(s + at, e + at, r, k)
                          for s, e, r, k in self._spans(norm, self._labelled(norm, self.inner))]
            if "<t" in whole:
                cells += self._spans(whole, self._web(whole))
            quoted = whole[at - 1:at] == '"'
            self.quoted = quoted and (self.quoted or not self.open[0])
            begins = at if not re.search(r"[\[({]", whole[:at]) else 0  # else that was no `file:` before the line
            start, part = (at, whole[at:at + len(norm)]) if self.quoted else (0, whole)
            cells += [(s + start, e + start, r, k)
                      for s, e, r, k in self._spans(part, self._beside(part, max(begins - start, 0)))]
            if quoted:
                part = whole[at:at + len(norm)]
                cells += [(s + at, e + at, r, k) for s, e, r, k in self._spans(part, self._rows(part, True))]
            else:
                self.brackets.pop(True, None)
            start = at - 1 if quoted else begins
            cells += [(s + start, e + start, r, k)
                      for s, e, r, k in self._spans(whole[start:], self._rows(whole[start:], False))]
            width, norm = len(norm), norm.rstrip(" ")
            if norm:
                had = self.names, self.places
                self._header(norm)
                if not cells and width == self.width:
                    self._second(norm)
                if had != (self.names, self.places):
                    self.inner = at > 0
            elif self.inner or not whole.strip(" "):
                self.names, self.places, self.records, self.listed, self.brackets = [], {}, False, {}, {}
            self.last, self.width, self.at = norm, width, at
            samples = self._samples(whole, at, norm)
        except Exception:  # noqa: BLE001 - fail closed on anything
            return WITHHELD
        named = [(s, e, nameindex.NAME, _LISTED) for s, e in self.named]
        named += [(s, e, samplenames.SAMPLE, _LISTED) for s, e in samples]
        out = self.san.clean(text, self.table, cells + named)
        shown = self.san.holes.sub("<>", inventory.fold(out).translate(_DRAWN)) if cells else ""
        return WITHHELD if any(_found({whole[s:e] for s, e, _r, _k in cells}, shown)) else out

    def _samples(self, whole: str, at: int, norm: str) -> List[Tuple[int, int]]:
        """Where the line has a sample's name: by the form of a header line, or one found before."""
        found = list(samplenames.spans(norm))
        self.samples.add(norm[s:e] for s, e, own in found if own)
        first = whole.split("\t")[0]
        if self.files and self.files.lists and first[:1] != "#" and 0 < len(first.split()) < 4:  # more: an error's text
            return [(0, len(first))]
        return [(s + at, e + at) for s, e, _own in found] + [*self.samples.spans(whole, whole.startswith(("#", "@"), at))]

    def _from_files(self, files: "tablefiles.Files", prefix: str) -> None:
        """Take in the headers of the files looked at since the last line, also of the one in `prefix`."""
        if prefix:
            files.before(prefix)
        if files.failed:
            raise ValueError("a table that the command names was not read to its end")
        if not files.heads and not files.texts:
            return
        files.failed = True  # until all is taken in
        heads, files.heads = files.heads, []
        texts, files.texts = files.texts, []
        until = time.monotonic() + 0.5
        for found in heads:
            if len(files.known) >= 200 or time.monotonic() > until:
                break
            if not files.told.isdisjoint(found):
                continue  # one more file with a header that is known
            lines = [self.parts(x)[2].rstrip(" ") for x in found]
            first = next((i for i, x in enumerate(lines) if x and not x.startswith("#")), len(lines))
            head = TextTable(self.san)
            head._header("".join(lines[first:first + 1]))
            for place in head.places if not head.names else ():  # one column
                if place.how == "line" and any(
                        x not in _MISSING and self._whole(place.label, x) for x in lines[first + 1:]):
                    files.alone[place._replace(how="alone")] = None
                    files.told.add(found[first])
                    files.columns[found[first]] = "", [dict.fromkeys(self._kinds(place.label), place.label)]
            if first < len(lines) - 1 and found[first] not in files.columns:
                # spaces between the cells, as R's write.table has it: its first row has a value below each label
                names, row = (_csv_cells(x, " ") for x in found[first:first + 2])
                kinds = [dict.fromkeys(self._kinds(n), n) for n in names]
                if any(kinds) and len(row) - len(names) in (0, 1) and all(
                        self._whole(n, c) for n, k, c in zip(names, kinds, row[len(row) - len(names):]) if k):
                    files.told.add(found[first])
                    files.columns[found[first]] = " ", kinds
            if not any(re.search(r"[\t,|&]|  ", x) for x in found):
                continue  # no table
            for i, line in enumerate(lines[:-1]):
                head = TextTable(self.san)
                head.labels = self.labels
                head._header(line)
                n = len(head.names)
                # its first row may have a line break in a cell, or stand below a comment
                if n and (self._cells(head.cells, n, lines[i + 1]) or lines[i + 1].count('"') % 2 or any(
                        len(head.cells.findall(x)) == n for x in lines[i + 2:])):
                    files.told.add(found[i])
                    files.columns[found[i]] = "\t,|&"[_TEXT_CELLS.index(head.cells)], head.names
                    for cells in _TEXT_CELLS if files.changed else (head.cells,):
                        same = files.known.setdefault((cells, n, cells is not head.cells), [])
                        if head.names not in same and len(same) < 20:
                            same.append(head.names)

        until = time.thread_time() + VALUES
        for data in sorted(texts, key=len) if files.columns else ():
            self._values(files, data, until)
        files.failed = False

    def _values(self, files: "tablefiles.Files", data: bytes, until: float) -> None:
        """Take in what stands in the clinical columns of a table: the rules of the user's own list
        (`nameindex`) then find it wherever the command prints it. `until`: of this thread's processor time."""
        lines = (x.rstrip("\n") for x in io.TextIOWrapper(io.BytesIO(data), "utf-8-sig", "replace"))
        top = list(itertools.islice(lines, tablefiles.LINES))
        first = next((i for i, x in enumerate(top) if x in files.columns), None)
        if first is None:
            return
        heads = [files.columns[x] for x in top if x in files.columns]
        sep, labels = max(heads, key=lambda h: len(h[1]))
        told: List[Dict[str, str]] = [{} for _ in labels]  # of each column: what it holds, and the label that says so
        for _sep, names in heads:  # there may be two header lines
            for has, kinds in zip(told, names if len(names) == len(labels) else ()):
                has.update([(what, kinds[p]) for p, what in _COLUMN_KINDS.items() if p in kinds][:1])
        index, seen = self.san.index, [set() for _ in labels]  # type: Tuple[nameindex.Index, List[Set[str]]]
        for i, row in enumerate(_rows(itertools.chain(top[first + 1:], lines), sep, len(labels))):
            if not i % 100 and time.thread_time() > until:
                break
            for cell, has, had in zip(row, told, seen):
                if cell in had:
                    continue
                if len(had) < 50_000:
                    had.add(cell)
                for what, name in has.items():
                    if what != nameindex.NAME:
                        index.add_bare(cell, what)
                    elif any(self._told(name, cell)):  # not `Deceased`
                        index.add_name(cell)
                if not has:
                    index.add_other(cell)

    @staticmethod
    def parts(text: str) -> Tuple[str, int, str]:
        """The line as the rules read it, and in it the start and the text of the line of the
        file or the program: after a line number, a path or a notebook's quote."""
        whole = norm = inventory.fold(normalize(text)).translate(_DRAWN)
        at, quoted = 0, _QUOTED.fullmatch(norm)
        place = None if quoted else _PLACE.match(norm)
        if place:
            at = place.end()
            norm = norm[at:]
            quoted = _QUOTED.fullmatch(norm)
        if quoted:
            at += quoted.start(1)
            norm = quoted.group(1).replace("\\t", " \t").replace('\\"', ' "')
        return whole, at, norm

    def _kinds(self, name: str) -> List[int]:
        """Which of _PROBES the clinical rules mask after the label `name` (none when it is long,
        or holds a value itself)."""
        if len(name) > 64 or not self.people and name.casefold() in ("first", "last"):
            return []
        got = self.labels.get(name)
        if got is None:
            if len(self.labels) > 10_000:
                self.labels.clear()
            got = self.labels[name] = [
                i for i, p in enumerate(_PROBES) if any(self._told(name, p))] if any(
                    rx.search(_label(name) + ": ") for rx in self.heads) and \
                self.san._apply(self.san.clinical_rules, name) == name else []
        return got

    def _header(self, norm: str) -> None:
        words = re.findall(r"[a-z]+", norm.casefold())  # not in a long sentence
        self.people = {"first", "last"} <= set(words) and (
            len(words) <= 12 or re.search(r"[\t|]|,\S|  ", norm.strip()) is not None)
        if _TYPED.fullmatch(norm):
            return
        polars = _POLARS.fullmatch(norm)
        if polars or norm == "]":  # its values are between brackets, each on its line
            self.places = {_Place(polars.group(1), 0, 0, _END, "line"): None} if polars else {}
            return
        for cells in _TEXT_CELLS[:-1]:  # one with spaces is read by place
            names = [_MARKUP.sub("", c).strip(" \"'*`#?:+-") for c in cells.findall(norm)]
            if len(names) < 2 or not all(map(_HEAD_CELL.fullmatch, names)):
                continue
            new = [dict.fromkeys(self._kinds(n), n) for n in names]
            if any(new):
                if self.cells is cells and len(self.names) == len(new):
                    new = [{**more, **had} for more, had in zip(new, self.names)]
                self.cells, self.names = cells, new
                break
        numbered = _NUMBERED.fullmatch(norm) is not None
        self.records = self.records or numbered
        if numbered or re.search(r"[\t|,]", norm):
            return
        above = self.last
        if _TYPES.fullmatch(norm):
            self._by_place(above, "index")
        elif len(above) > len(norm) and above[:len(norm)].isspace() and \
                all(map(_HEAD_CELL.fullmatch, above.split())):
            self._by_place(norm, "index")  # below the header's own line
        else:
            self._by_place(norm, "left")

    @staticmethod
    def _cells(cells: "re.Pattern[str]", n: int, norm: str, cut: bool = False) -> List[Tuple[int, int]]:
        """Where the cells of the row `norm` stand, below a header of `n` cells; none: it is no such row. `cut`: it
        has no line end, so the rest of it may be missing."""
        row = [m.span() for m in cells.finditer(norm)]
        if cells is _COMMAS and len(row) > n and norm.count('"') % 2:
            going_on = [m.span() for m in _OPEN_COMMAS.finditer(norm)]
            row = going_on if len(going_on) == n else row
        if len(row) == n + 1:
            return row[1:]  # row numbers, with no header
        # a row with tabs may lack the empty cells at its end
        return row if len(row) == n or len(row) < n and (cut or "\t" in norm and len(row) > 1) else []

    def _by_place(self, norm: str, left: str) -> None:
        """Read the header `norm` by place; `left`: how its cells count that start with it. Those
        that end with it count too, but not for "index"."""
        norm = norm.rstrip("\\ ")  # it ends the row in LaTeX, and says that the table goes on below
        words = [m.span() for m in re.finditer(r"\S+", norm)]
        # a line that ends with an open bracket is a key and its values (JSON), no header
        if not words or norm[-1] in "[(" or not all(_HEAD_CELL.fullmatch(norm, s, e) for s, e in words):
            return
        before = {s: b for (_a, b), (s, _e) in zip(words, words[1:])}  # the end of the word before
        after = {b: s for (_a, b), (s, _e) in zip(words, words[1:])}  # the start of the next word
        wide = norm[0] == " " or "  " in norm
        right, new = "right" if wide else "full", {}
        apart = [s for s, _e in words if norm[max(s - 2, 0):s].isspace()]
        starts = tuple((apart if len(apart) > 1 else [s for s, _e in words])[:100])
        # a label is up to four words with one space between; in a long sentence, one word
        for i, (s, _e) in enumerate(words):
            for j, (a, e) in enumerate(words[i:i + 4]):
                if j and a != words[i + j - 1][1] + 1:
                    break
                alone = j + 1 == len(words)
                # `KeyError: 'last_name'` is no label
                if j and (":" in norm[s:e - 1] or not (wide or len(words) <= 12)) or not self._kinds(norm[s:e]):
                    continue
                inner = tuple(a - 1 for a, _b in words[i + 1:i + j + 1] if self._kinds(norm[a:e]))
                new[_Place(norm[s:e], s, e, after.get(e, _END), left, 0, inner, starts)] = None
                if left != "index":
                    new[_Place(norm[s:e], before.get(s, 0), e, e, right, len(norm), inner)] = None
                    if alone:
                        new[_Place(norm[s:e], 0, e, _END, "line")] = None
            if len(new) > _MOST:
                break
        if new:
            self.places = {**self.places, **new} if len(self.places) < 200 else new

    def _second(self, norm: str) -> None:
        """pandas writes the label of several columns (`agg({"dob": ["min", "max"]})`) above the first
        of them; `norm`, the line below, has a name for each: the others are its columns too."""
        above, new = self.last, {}
        for p in self.places if above[:1] == " " and len(norm) < 10_000 else ():
            if p.how == "right" and above[p.head - len(p.label):p.head] == p.label:
                start = p.end
                for m in re.finditer(r"\S+", norm[p.end:]):
                    end = p.end + m.end()
                    if above[p.end:end].strip():
                        break
                    if m.start():
                        new[_Place(p.label, start, end, end, "right", len(norm))] = None
                    start = end
        self.places = {**self.places, **new}

    def _whole(self, name: str, cell: str) -> bool:
        """Whether all of `cell` is what the clinical rules mask after the label `name`."""
        cell = cell.strip('"\\ \t')
        return cell in _MISSING or cell.casefold().split()[-1] not in _COLUMN and any(
            not s and e == len(cell) for s, e, _r, _k in self._told(name, cell))

    def _told(self, name: str, cell: str) -> List[Tuple[int, int, str, int]]:
        """What the clinical rules mask in `cell` after the label `name`."""
        told = self.told.get((name, cell))
        if told is None:
            if len(self.told) > 10_000:
                self.told.clear()
            label = _label(name)
            at, text = len(label) + 2, f"{label}: {_latin(cell)}"
            told = [(max(s - at, 0), e - at, repl, _LISTED + 1 + k) for k, (rx, repl) in enumerate(self.san.clinical_rules)
                    for s, e in map(_span, rx.finditer(text)) if e > at]
            if len(cell) < 100:  # several readers ask for it, and a column often holds it again
                self.told[name, cell] = told
        return told

    def _labelled(self, norm: str, table: bool) -> Iterator[Tuple[str, int, int]]:
        """(label, start, end) for each cell of the row `norm` under a clinical label. `table`:
        it may be a row of the table the last header started."""
        line = norm.rstrip(" ")
        stats = list(_STAT.finditer(line)) if self.places and table and ":" in line else []
        stats = stats if any(m.group(1) in _STATS for m in stats) else []
        above = [((self.cells, len(self.names), False), [self.names])] if self.names and table and not stats else []
        for (cells, n, exact), headers in itertools.chain(above, self.files.known.items() if self.files else ()):
            commas = headers[0] is self.names and cells is _COMMAS and not self.cut and 0 < norm.count(",") < n - 1
            row = self._cells(cells, n, norm, self.cut or commas)
            for names in headers if row and not (exact and len(cells.findall(norm)) != n) else ():
                # words with a comma, or a row that `head -c` cut: that has a number or a date in its column
                if commas and not any(re.search(r"\d", norm[s:e]) and self._whole(name, norm[s:e])
                                      for labels, (s, e) in zip(names, row) for name in labels.values()):
                    continue
                for labels, (s, e) in zip(names, row):
                    yield from ((name, s, e) for name in labels.values())
        for cells in _TEXT_CELLS:
            row = [(m.group().strip(' "'), *m.span()) for m in cells.finditer(norm)]
            (label, *_at), *rest = [c for c in row if c[0]] or [("", 0, 0)]
            label = _MARKUP.sub("", label)
            if not rest or not self._kinds(label):
                continue
            # a table on its side: below a line with as many cells (or one less, when no header is
            # above the labels), each is a value of the label
            if not self.records and len(rest) > 1 and len(row) - len(cells.findall(self.last)) in (0, 1):
                self.records = all(self._whole(label, c) for c, _s, _e in rest)
            if self.records or len(rest) == 1 and cells is not _COMMAS:  # prose has a comma
                yield from ((label, s, e) for c, s, e in rest if not self._kinds(c))  # not another label
        if self.series:
            yield self.series, line.rfind("  ") + 2, len(line)
        for place in itertools.chain(self.places if table else (), self.files.alone if self.files else ()):
            if stats:
                for m in stats:
                    if m.start() < place.head and place.start < m.end():  # its header is centred above it
                        yield place.label, *m.span(2)
                        if m.group(1) not in _STATS:  # a value, and how often it is there
                            yield place.label, *m.span(1)
                continue
            if place.how in ("line", "alone"):
                s = _ROW_NO.match(line).end()
                told = {i for a, b, _r, _k in self._told(place.label, line[s:]) for i in range(a, b)}
                rest = "".join(c for i, c in enumerate(line[s:]) if i not in told)
                if told and not re.search(r"[^\W\d_]|:$" if place.how == "line" else r"[^\s\d\",;]", rest):
                    yield place.label, s, len(line)
                continue
            s, e = place.cell(line, len(norm), self.cut)
            if s < e:
                yield place.label, s, e
                # the first column, after the row number, or a row name of up to four words
                for m in () if place.start else list(re.finditer(r"(?<= )(?=\S)", line[s:e]))[:5]:
                    yield place.label, s + m.end(), e

    def _beside(self, line: str, text: int) -> Iterator[Tuple[str, int, int]]:
        """(label, start, end) for each value of a list in `line` with its label before it, there or
        in a line above. `text`: where the line begins after what `grep -n` or a diff puts before it."""
        if not line.strip() or self.open[1] == "{}" and not _KEYED.match(line):
            self.open = ("", "", 0)
        at = 0
        side = re.match(r'([^"\\]{1,64}?)\s+(?=(?:NA\s+)*\\?")', line)
        # a row of a matrix on its side: its header leaves the place above the labels empty
        if side and (self.records or self.last[:side.end(1)].isspace()) and self._kinds(side.group(1).strip()):
            self.open, at, self.records = (side.group(1).strip(), "", 0), side.end(), True
        first = len(line) - len(line[text:].lstrip())
        each = _EACH.match(line, text) or line[first:first + 1] in ("[", "{") and _ABOVE.fullmatch(self.last)
        if each and not self.open[0] and self._kinds(each.group(1)):
            at = each.end() if each.string is line else first
            self.open = each.group(1), "[]" if line[at] == "[" else "{}", 0
        while True:
            label, pair, depth = self.open
            if not label:
                m = _BESIDE.search(line, at)
                if not m:
                    return
                at = m.end()
                label, bracket = (m.group(1) or m.group(2) or m.group(3) or m.group(5)).strip(), m.group(4) or ""
                if not self._kinds(label):
                    continue
                pair = {"(": "()", "[": "[]", "{": "{}"}.get(bracket[-1:], "\n" if m.group(5) else "")
                self.open = label, pair, depth = label, pair, bracket.count("[") or 1
            for m in _VALUE.finditer(line, at):
                at = m.end()
                if not m.group(4):
                    yield label, *(m.span(2) if m.group(1) else m.span(3))
                elif m.group(4) in pair:
                    depth += 1 if m.group(4) == pair[0] else -1
                    self.open = label, pair, depth
                elif m.group(4) == "{" and pair == "[]":  # a list of records
                    depth = 0
                if pair and not depth:
                    break
            else:
                if not pair:
                    self.open = ("", "", 0)
                return
            self.open = ("", "", 0)

    def _rows(self, line: str, quoted: bool) -> Iterator[Tuple[str, int, int]]:
        """(label, start, end) for each value of a table written as lists, one for the names of its columns and one for
        each row: `{"columns": ["mrn", "dob"], "rows": [[99900012, "1950-01-02"]]}`, `[["mrn", "dob"], ["99900012", ...`,
        numpy's `[[99900012 '1950-01-02']`; and of a pair, `('mrn', 99900012)`. They may go on over many lines. A list is a
        row inside another list, or outside all brackets. Code has lists of words too: there (in a call, or after ` = `) the
        rows count once one holds a number or a date that is an identifier. `quoted`: the line is one of a notebook's text."""
        stack, before = self.brackets.get(quoted, ([], ""))
        if before not in tuple("[({,:") and line[:1] not in tuple(" \t])}\"'\\"):
            stack = []  # the line before did not go on here
        self.brackets[quoted] = stack, line.rstrip()[-1:]
        if not stack and not re.search(r"[\[({]", line):
            return
        for f in stack:
            f.cells, f.words = [(f.n, 0, 0)], []
        values: List[Tuple[int, int]] = []
        rows: List[Tuple[int, _Open, int, int]] = []  # how many cells (0: not known yet), and where the last one ends
        free, code = 0, False  # where the last list outside all brackets ends; whether this line is code
        for m in _TOKEN.finditer(line):
            kind = m.lastindex or 0
            s, e = m.span(kind)
            top = stack[-1] if stack else None
            if kind == 4:
                called = s > 0 and (line[s - 1].isalnum() or line[s - 1] in "_])") and m.group() != "{"
                if top:
                    row = top.kind in ("[", "(")
                    if len(stack) > 99:  # no table: to read on with each of them would take long
                        del stack[:]
                else:
                    words = _BEFORE.fullmatch(line, free, s)
                    row, code = words is not None, code or not words or bool(words["code"])
                stack.append(_Open("" if called else m.group(), row and not called and m.group() != "{", (0, len(values), e),
                                   top and top.outer, code or called))
            elif not top:
                continue
            elif kind == 5:
                f = stack.pop()
                n = f.n + f.full if f.n or f.count < 2 or f.kind != "[" else f.count
                if f.kind in ("[", "(") and f.names and len(f.names) == n:
                    self._listed(f.names)
                if f.row and f.plain:
                    rows.append((n, f, len(values), s))
                if not stack:
                    free = e
                    continue
                top = stack[-1]
                if top.kind != "{" and top.names is not None:
                    if f.kind == "{" and f.names and len(top.names) == top.n:
                        top.names += f.names
                    else:
                        top.names = None
                top.full = True
            elif kind == 6:
                top.n, top.full = top.n + 1, False
                top.cells.append((top.n, len(values), e))
            else:
                text = m.group(kind)
                if text in ("+", "-") and not line[:s].strip():
                    continue  # of a diff
                if top.kind == "{":
                    if kind == 7 and text[0] == ":":
                        top.key, text, s = top.key + ":", text[1:], s + 1
                    if text and top.key.casefold() == "name:":
                        top.names = [text]
                    top.key = text if text else top.key
                elif top.names is not None:
                    if len(top.names) == (top.n or top.count) and (kind < 4 or _UNQUOTED.fullmatch(text)):
                        top.names.append(text if kind < 4 else "")
                    else:
                        top.names = None
                if text or kind < 4:
                    if kind == 7 and text == "...":
                        top.dots = top.n or top.count
                    top.words.append((top.count, len(values), s))
                    top.count += 1
                    values.append((s, e))
                    top.full = top.plain = True
        rows += [(0, f, len(values), len(line)) for f in stack if f.row and f.plain]
        found = [(f.outer, list(self._row(line, values, n, f, stop, end))) for n, f, stop, end in rows]
        for outer, cells in found:
            outer.code = outer.code and not any(sum(map(str.isdigit, line[s:e])) > 5 and any(
                sum(map(str.isdigit, line[s + a:s + b])) > 5 for a, b, _r, _k in self._told(name, line[s:e])) for name, s, e in cells)
        for outer, cells in found:
            if not outer.code:
                yield from cells

    def _row(self, line: str, values: List[Tuple[int, int]], n: int, f: _Open, stop: int, end: int) -> Iterator[Tuple[str, int, int]]:
        """(label, start, end) for each value of the row `f` in `line`: it has `n` cells (0: it goes on in the next line), and
        what is there of it ends at `end`, its values before the number `stop` of `values`."""
        cells = f.cells if f.n or f.count < 2 or f.kind != "[" else f.words
        if n and f.dots < 0:
            tables = [self.listed.get(n, [])]
            if not tables[0]:
                self.unread.add(n)
        else:
            tables = [v for k, v in self.listed.items() if cells and k > cells[0][0]]
        if n == 2 and len(cells) == 2 and cells[1][1] - cells[0][1] == 1:
            name = line[slice(*values[cells[0][1]])]
            if self._kinds(name) and not self._kinds(line[cells[1][2]:end].strip(" \"'\\")):
                tables = [*tables, [{}, {0: name}]]
        for names in filter(None, tables):
            for (i, a, s), (_j, b, e) in zip(cells, [*cells[1:], (0, stop, end + 1)]):
                i += len(names) - 4 - f.dots if 0 <= f.dots < i else 0
                for name in names[i].values() if 0 <= i < len(names) else ():
                    yield from ((name, *v) for v in values[a:min(b, a + 100)]
                                if line[v[0] - 1] in "\"'" or _BARE.fullmatch(line, *v))
                    if b - a > 1 and "date" in line[s:min(e - 1, s + 200)]:  # `datetime.date(1950, 1, 2)`
                        yield name, s, min(e - 1, s + 200)

    def _listed(self, names: List[str]) -> None:
        """Take in the names of the columns of a table written as lists."""
        names = [re.sub(r"^(?:\ufeff|\\{1,2}ufeff)", "", n) for n in names]  # of a file that Excel wrote
        if all(not n or _HEAD_CELL.fullmatch(n) for n in names):
            people, self.people = self.people, {"first", "last"} <= {n.casefold() for n in names}
            new = [dict.fromkeys(self._kinds(n), n) for n in names]
            self.people = people
            if any(new):  # another table with as many columns, or a row with a word such as `Deceased`
                self.late = self.late or len(new) in self.unread
                self.listed[len(new)] = [{**more, **had} for more, had in zip(new, self.listed.get(len(new), new))]

    def _web(self, line: str) -> Iterator[Tuple[str, int, int]]:
        """(label, start, end) for each cell in `line` of an HTML table, with the label of its
        column (from any row above) and, for a <td>, the label before it in its row."""
        for m in _WEB.finditer(line):
            if m.group(1):
                self.column, self.beside = 0, ("", -1)
                self.spanned = {c: n - 1 for c, n in self.spanned.items() if n > 1}
                if m.group(1).lower() == "table":
                    self.web, self.spanned = {}, {}
                continue
            while self.column in self.spanned:
                self.column += 1
            at, spans = self.column, {k.lower(): int(n) for k, n in _SPAN.findall(m.group(3))}
            self.column += spans.get("col", 1) or 1
            if spans.get("row", 1) > 1:
                self.spanned.update(dict.fromkeys(range(at, min(self.column, _MOST)), spans["row"]))
            (s, e), (label, column) = m.span(4), self.beside
            while line.startswith(_SPACE, s, e):  # polars writes the quotes of a text
                s += 6
            while line.endswith(_SPACE, s, e):
                e -= 6
            name = line[s:e].strip()
            kinds = self._kinds(name)
            if kinds:
                for c in range(at, min(self.column, _MOST)):
                    self.web[c] = {**dict.fromkeys(kinds, name), **self.web.get(c, {})}
                self.beside = name, at if m.group(2).lower() == "th" else -1
                continue
            for told in self.web.get(at, {}).values():
                yield told, s, e
            if label and m.group(2).lower() == "td":
                self.web.pop(column, None)  # a <th> beside a value heads its row, no column
                yield label, s, e

    def _spans(self, norm: str, labelled: Iterable[Tuple[str, int, int]]) -> List[Tuple[int, int, str, int]]:
        """What the clinical rules mask in the cells of the row `norm`, each after its label, and
        the same text elsewhere in the row (`Example`, `reports/Example.pdf`)."""
        found = {}
        for name, start, end in labelled:
            cell = norm[start:end]
            start += len(cell) - len(cell.lstrip(" \"+-"))  # a diff's row starts with `+` or `-`
            cell = cell.lstrip(" \"+-").rstrip(" \"")
            words = cell.casefold().replace(" of ", " ").split()
            # not words about a label, as in a data dictionary (`Given name`), nor another label
            if words and not nameindex.HEADER.issuperset(words):
                for s, e, r, k in self._told(name, cell):
                    if (cell[s:e].casefold().split() or [""])[-1] not in _COLUMN:
                        found[start + s, start + e] = (r, k)
        texts = {norm[s:e]: what for (s, e), what in found.items()}
        for s, e in _found(set(texts), norm) if texts else ():
            found.setdefault((s, e), texts[norm[s:e]])
        return [(s, e, r, k) for (s, e), (r, k) in found.items()]


class _Near:
    """A line that `Lines` got: where names of a list stand in it, and those that are names by the
    lines around it."""

    def __init__(self, tag: Any, text: str, whole: str, places: Dict[Tuple[str, int], Tuple[int, int]]):
        self.tag, self.text, self.whole, self.places = tag, text, whole, places
        self.names: List[Tuple[int, int]] = []
        self.sent = False


class Lines:
    """The lines of one text in turn, each as `table` (a TextTable, a Columns) shows it. pandas
    prints the name of a Series below its values: a line that may be a row of one waits here for
    the line after the rows. A line with a first or a last name of a list waits for the two lines
    after it: three with such a name at one place are a column of names. A line of a VCF or SAM
    file's header waits for the lines of the header after it: they may give the sample's name that
    a command line in it holds. Who reads a program that runs asks for the lines that wait (`rest`)
    when nothing more is there to read and the first waits WAIT seconds (`left`)."""
    WAIT = 1.0

    def __init__(self, table: "Union[TextTable, Columns]"):
        self.table = table
        self.text = table.text if isinstance(table, Columns) else table
        # what `_feed` got, and the row in the text
        self.held: List[Tuple[Any, str, str, List[Tuple[int, int]]]] = []
        self.near: List[_Near] = []  # the lines before with a name of a list (at most two)
        self.since = 0.0  # when the first of those that wait came

    def __copy__(self) -> "Lines":
        """Another one at this line, to read a line with and forget it (see `TextTable`)."""
        new = Lines(copy.copy(self.table))
        new.held, new.near, new.since = list(self.held), [copy.copy(n) for n in self.near], self.since
        return new

    def feed(self, text: str, tag: Any = None) -> List[Tuple[Any, str, str]]:
        """(tag, line, line as shown) of each line that need not wait any more."""
        try:
            if self.text.files:
                self.text._from_files(self.text.files, "")
            whole, at, _norm = self.text.parts(text)
            places = self.text.san.index.places(whole, at)
        except Exception:  # noqa: BLE001 - `line` withholds what cannot be read
            whole, places = "", {}
        if self.left() is None:
            self.since = time.monotonic()
        self.near.append(_Near(tag, text, whole, places))
        if len(self.near) == 3 and places:
            for place in self.text.san.index.column([(n.whole, n.places) for n in self.near]):
                for n in self.near:
                    n.names.append(n.places[place])
        if len(self.near) > 1 and places:  # the first and the last name of one person, on two lines
            a, b = self.near[-2:]
            for p, q in itertools.product(set(a.places.values()), set(places.values())) if len(a.places) < 100 else ():
                if self.text.san.index.one(a.whole[slice(*p)], whole[slice(*q)]):
                    a.names.append(p)
                    b.names.append(q)
        ready = self._passed(1 if len(self.near) == 3 else 0) if places else self._passed(len(self.near))
        self.near = self.near[-2:] if places else []
        return ready

    def _passed(self, n: int) -> List[Tuple[Any, str, str]]:
        """The first `n` lines of `near`, passed on unless they were before."""
        out = []
        for line in self.near[:n]:
            if not line.sent:
                line.sent = True
                out += self._feed(line.text, line.tag, line.names)
        return out

    def _feed(self, text: str, tag: Any, names: List[Tuple[int, int]]) -> List[Tuple[Any, str, str]]:
        try:
            row = self.text.parts(text)[2] if "  " in text or "dtype:" in text or "#" in text or "@" in text else ""
        except Exception:  # noqa: BLE001 - `line` withholds what cannot be read
            row = ""
        self.text.samples.add(row[s:e] for s, e, own in samplenames.spans(row) if own)
        if _HEADER.match(row):  # a command line in it may hold a name that a later line gives
            self.held.append((tag, text, "", names))
            return self._rest(len(self.held) - 10_000)
        if _SERIES_ROW.fullmatch(row):
            self.held.append((tag, text, row.rstrip(" "), names))
            return self._rest(len(self.held) - 10_000)
        named, k, out = _SERIES.fullmatch(row.rstrip(" ")), len(self.held), []
        if named and k:
            # the rows of the Series end at one place, but for one with no value; above them there may
            # be another table's, and the first may stand after a word (`print("dob:", df["dob"])`)
            width = next((len(r) for _t, _l, r, _n in reversed(self.held) if not _NO_VALUE.fullmatch(r)), 0)
            while k and (len(self.held[k - 1][2]) == width or _NO_VALUE.fullmatch(self.held[k - 1][2])):
                k -= 1
            first = self.held[k - 1][2] if k and width else ""
            if first[-width - 1:-width] in (" ", ":", "=") and _SERIES_ROW.fullmatch(first[-width:]):
                k -= 1
            out = self._rest(k)
            self.text.series = named.group(1)
        out += self._rest(_END)
        self.text.series = ""
        return out + [(tag, text, self._shown(text, names))]

    def left(self) -> Optional[float]:
        """The seconds until the lines that wait are due, or None when none waits."""
        waits = self.held or any(not n.sent for n in self.near)
        return max(self.since + self.WAIT - time.monotonic(), 0.0) if waits else None

    def rest(self) -> List[Tuple[Any, str, str]]:
        """The lines that wait, as `feed` gives them."""
        return self._passed(len(self.near)) + self._rest(_END)

    def _rest(self, n: int) -> List[Tuple[Any, str, str]]:
        ready, self.held = self.held[:max(n, 0)], self.held[max(n, 0):]
        return [(tag, text, self._shown(text, names)) for tag, text, _row, names in ready]

    def _shown(self, text: str, names: List[Tuple[int, int]]) -> str:
        self.text.named = names
        out = self.table.line(text)
        self.text.named = []
        return out

    def read(self, lines: Iterable[str]) -> Iterator[Tuple[str, str]]:
        """(line, line as shown) for a text that is all there."""
        for line in lines:
            yield from ((text, out) for _t, text, out in self.feed(line))
        yield from ((text, out) for _t, text, out in self.rest())


class _Misfit(Exception):
    """A row that cannot be read by column (it is masked as text)."""


class Columns:
    """Masks the lines of one `phiward run --table` output by column. One table per output:
    its header is the first non-empty line, when it looks like one and names an identifier
    column (`_header`). Each row under
    it is masked as in table mode on the whole line; then each cell under an identifier header
    becomes <IDCOL>, and the positions rules run on each other cell that is not a plain number.
    The first line that is not such a row (an empty line, another field count, a quote or an
    escape, a mask that eats a delimiter, no plain-number cell, as in another header) ends
    column mode: it and every later line are masked as text (`TextTable`). Made fresh for
    each run."""

    def __init__(self, san: Sanitizer, extra_globs: Iterable[str] = (),
                 files: Optional[tablefiles.Files] = None):
        self.san = san
        self.globs = list(BUILTIN_ID_COLUMNS) + [col_key(g) for g in extra_globs]
        # an ID cell that is exactly one of these is kept (the masks of the line already
        # replaced it)
        self.known = san.placeholders() | {IDCOL}
        self.state = "start"  # "start": no non-empty line yet; "table"; "none": text to the end
        self.delim = "\t"
        self.width = 0
        self.is_id: List[bool] = []
        self.headers = 0  # header lines found (0 or 1)
        self.rows = 0  # rows read by column
        self._plain = ""  # the last row as the steps alone show it (`_row`)
        self.text = TextTable(san, files=files)  # for the lines masked as text

    def reset(self) -> None:
        """Text mode to the end (after a line too long to read)."""
        self.state = "none"

    def line(self, text: str) -> str:
        """The line as shown. Never raises."""
        try:
            norm = normalize(text)
            if self.state == "start":
                shown = self.text.line(text)
                if norm != "":
                    self.state = "none"
                    if self._header(norm, shown):
                        self.state = "table"
                        self.headers += 1
                return shown
            if self.state == "table":
                for s, e in reversed([*self.text.samples.spans(inventory.fold(norm), False)]):
                    norm = norm[:s] + samplenames.SAMPLE + norm[e:]
                try:
                    out = self._row(norm)
                except _Misfit:
                    self.state = "none"
                    return self.text.line(text)
                # the second pass: the shown row read again gives itself, else it is withheld.
                # The table ends where it ended before: when the row as the steps alone show it
                # (`_plain`) fails its own second pass. A row that fails only by a mask in
                # another spelling (it can leave a root right before a placeholder) is
                # withheld, and the table goes on
                plain = self._plain
                why = self._check(out)
                if plain != out:
                    before = self._check(plain, plain=True)
                else:
                    before = None if why in (None, "more") else why
                if before is not None:
                    self.state = "none"
                    return WITHHELD
                if why is not None:
                    return WITHHELD
                self.rows += 1
                return out
            return self.text.line(text)
        except Exception:  # noqa: BLE001 - fail closed on anything
            self.state = "none"
            return WITHHELD

    def _header(self, norm: str, shown: str) -> bool:
        delim = "\t" if "\t" in norm else "," if "," in norm else ""
        # a field holds an identifier, a protected path or a name, but for the names of a VCF file's samples
        if shown != norm and any(a != b != samplenames.SAMPLE for a, b in itertools.zip_longest(
                norm.split(delim or None), shown.split(delim or None))):
            return False
        # every field looks like a column name, and nothing a path or identifier rule matches
        # is in it: a first line of data is not a header
        if not delim or not _words(norm, delim):
            return False
        fields = norm.split(delim)
        rules = self.san.first_rules + self.san.path_rules + self.san.id_rules
        if any(rx.search(f) for f in fields for rx, _r in rules):
            return False
        is_id = [any(fnmatch.fnmatchcase(col_key(f), g) for g in self.globs) for f in fields]
        # a header names an identifier column: a first line of prose with commas (`Results,
        # see below`) or a table without one is text
        if not any(is_id):
            return False
        self.delim, self.width, self.is_id = delim, len(fields), is_id
        return True

    def _mask(self, line: str) -> str:
        """The line as the steps mask it in table mode (`_row` reads the columns in it)."""
        return self.san._steps(line, True)

    def _check(self, out: str, plain: bool = False) -> Optional[str]:
        """None when the shown row `out`, read again, gives itself; else "more" when only a mask
        in another spelling changed it, or "steps"."""
        try:
            if normalize(out) == out and self._row(out, again=True, plain=plain) == out:
                return None
            return "steps"
        except _Misfit as exc:
            return exc.args[0] if exc.args else "steps"

    def _row(self, norm: str, again: bool = False, plain: bool = False) -> str:
        """The row masked by column; `_Misfit` when it cannot be read so. `again`: the second
        pass, where the masks of the whole line must change nothing. `plain`: the row as it was
        read before the masks in other spellings. The first pass also keeps that row in
        `_plain`."""
        d, n = self.delim, self.width - 1
        # a quoted CSV row is not parsed; and an escape has no form by column
        if '"' in norm or "\\" in norm or _PCT_ESCAPE.search(norm) or norm.count(d) != n:
            raise _Misfit()
        # the masks of today's table mode, on the whole line (an entry name may hold the
        # delimiter); a mask that ate a delimiter makes a misfit
        m = self._mask(norm)
        if m.count(d) != n or (again and m != norm):
            raise _Misfit()
        cells = m.split(d)
        # a row with no plain-number cell (another header, as from `cat a.csv b.csv`, or a row
        # of words) is not read: it may start other columns (on the second pass, an ID cell
        # that was a number is <IDCOL>)
        if not again and not any(_NUMBER.fullmatch(c.strip()) for c in cells):
            raise _Misfit()
        for i, c in enumerate(cells):
            core = c.strip()
            if self.is_id[i]:
                if core and core not in self.known:
                    cells[i] = IDCOL
            elif not _NUMBER.fullmatch(core):
                cells[i] = self.san._apply(self.san.pos_rules, c)
        if not plain:
            # then the masks in other spellings, in each cell but an ID cell on its own (`_more`,
            # on the cell as just masked): they never cross a delimiter, nor change a mask
            if not again:
                self._plain = d.join(cells)
            more = [c if self.is_id[i] else self.san._more(a, c, True)
                    for i, (a, c) in enumerate(zip(norm.split(d), cells))]
            if again and more != cells:
                raise _Misfit("more")
            cells = more
        return d.join(cells)


_LISTED = 1 << 20  # the rank of a name of a list: after every rule's (`_whole_numbers`)
_MARK = "\x00"  # never in a line: normalize removes control characters
# a number: digits joined by `:` (`12:00`, `1:2345`); in text mode also a number of a million or
# more in groups of thousands (`1,234,567`), as the `genomics` number rule reads one. Otherwise a
# comma is a separator (a CSV row: `0001,123` is two cells), so a mask never takes one in
_NUMBER_RUN = re.compile(r"\d+(?::\d+)*")
_NUMBER_RUN_TEXT = re.compile(r"(?<![\d,])\d{1,3}(?:,\d{3}){2,}(?![\d,])|\d+(?::\d+)*")


def _whole_numbers(line: str, found: Sequence[Tuple[int, int, str, int]], table: bool
                   ) -> List[Tuple[int, int, str]]:
    """Each (start, end, placeholder, rank) of `found` widened to the whole of a number
    (`_NUMBER_RUN`; in text mode `_NUMBER_RUN_TEXT`) it starts or ends inside, so no part of a
    number is left bare; overlapping ones joined, with one placeholder: `<PROTECTED>` when a protected path (rank -2) is in it,
    else a rule's match that covers the joined span (the first rule), else `<ENTRY>` when a
    name (rank -1) is in it, else that of the span that starts first."""
    runs = [(n.start(), n.end())
            for n in (_NUMBER_RUN if table else _NUMBER_RUN_TEXT).finditer(line)]
    starts = [ns for ns, _ne in runs]

    def run_at(i: int) -> Optional[Tuple[int, int]]:
        k = bisect.bisect_right(starts, i) - 1
        return runs[k] if k >= 0 and runs[k][0] < i < runs[k][1] else None
    wide = sorted(((run_at(s) or (s, s))[0], (run_at(e) or (e, e))[1], r, k)
                  for s, e, r, k in found)
    groups: List[List[Tuple[int, int, str, int]]] = []
    end = -1  # the furthest end in the last group
    for f in wide:
        if groups and f[0] < end:
            groups[-1].append(f)
            end = max(end, f[1])
        else:
            groups.append([f])
            end = f[1]
    out: List[Tuple[int, int, str]] = []
    for g in groups:
        s, e = g[0][0], max(f[1] for f in g)
        whole = [f for f in g if f[0] == s and f[1] == e and f[3] >= 0]
        names = [f for f in g if f[3] == -1]
        r = "<PROTECTED>" if any(f[3] == -2 for f in g) else \
            min(whole, key=lambda f: f[3])[2] if whole else "<ENTRY>" if names else g[0][2]
        out.append((s, e, r))
    return out


def _shown(line: str, out: str, holes: "Pattern[str]") -> List[Tuple[int, int, int]]:
    """Where `out` (the steps' output for `line`) still shows `line`'s own text: (place in
    `out`, place in `line`, length) of each piece between two placeholders, found in `line`
    in order (the first at the start, the last at the end when it fits; after a placeholder, at
    least one character on). A piece not found is left out: nothing is masked in it, and the
    second pass withholds the line if it still shows a name."""
    places: List[Tuple[int, int, int]] = []
    pieces = []
    pos = 0
    for m in holes.finditer(out):
        pieces.append((pos, out[pos:m.start()]))
        pos = m.end()
    pieces.append((pos, out[pos:]))
    at = 0
    for k, (o, text) in enumerate(pieces):
        if not text:
            at += k > 0
            continue
        if k == 0:
            a = 0 if line.startswith(text) else -1
        elif k == len(pieces) - 1 and line.endswith(text) and len(line) - len(text) >= at + 1:
            a = len(line) - len(text)
        else:
            a = line.find(text, at + 1)
        if a >= 0:
            places.append((o, a, len(text)))
            at = a + len(text)
    return places


_BREAK = re.compile(r"\\[nrt]")  # a line break or a tab as JSON and Python write it: two characters
_NAME_CHAR = re.compile(r"[\w.\-]")  # a character that would go on with a name
# after a folder on disk: text that cannot be more of a name (a path goes on, a tab, the end,
# or after `: ` counts, each with at most one plain unit, to a tab or the end: `: 12 reads, 3
# errors`). Numbers after a space are not kept: `phi_Ann 4471` may be a longer name
_COUNT = r"\d[\d.,]*(?: (?:" + "|".join([
    "reads?", "lines?", "files?", "folders?", "bytes?", "matches?", "errors?", "warnings?",
    "entries", "entry", "records?", "rows?", "items?", "samples?", "variants?", "calls?",
    "[KMGT]i?B", "kB", "%"]) + "))?"
_KEEP_AFTER = re.compile(r"$|/|\t|:$|[^\S\t]+(?=/)|: " + _COUNT + r"(?:, " + _COUNT +
                         r")*(?=\t|$)")
_GOES_ON = "\x01"  # after a mask whose path went on inside a root or a match (never in a line)
# where a name inside a protected path has clearly ended: the line's end, a tab, or spaces and
# another path (`cp <root>/a /tmp/b`). Anything else may be more of a name that is not on disk
# (`<root>/New Person 7`, `<root>/O'Brien`, `'<root>/O' Brien'`, `<root>/Doe; Jane`), so the
# mask runs to the next tab or the line's end: P5 holds by construction, and ordinary text
# after such a path (`cat '<root>/x' done`) is lost
_ENDED = re.compile(r"[^\S\t]*(?:$|(?=\t)|(?<=[^\S\t])(?=/)|(?=<PROTECTED>))")


def _tail(line: str) -> str:
    """The line with the text after each mask whose name has not clearly ended (`_ENDED`)
    masked to the next tab or the line's end."""
    out: List[str] = []
    pos = 0
    while True:
        i = line.find(_GOES_ON, pos)
        if i < 0:
            out.append(line[pos:])
            return "".join(out)
        out.append(line[pos:i])
        pos = i + 1 if _ENDED.match(line, i + 1) else _line_end(line, i + 1)


def _line_end(line: str, start: int) -> int:
    """Where the text from `start` ends: the next tab or the line's end."""
    tab = line.find("\t", start)
    return len(line) if tab < 0 else tab


def _key(path: str) -> str:
    """A path as the known-folder set holds it: case folded where the volume ignores case."""
    return path.casefold() if paths.FOLD_CASE else path
_REST_OF_PATH = re.compile(rf"(?:/{paths._PATH_CHAR}*)*")
_AFTER_MARK = re.compile("\x00" + rf"(?:/(?:<[A-Z][A-Z0-9_]*>|{paths._PATH_CHAR})*)*")
normalize = inventory.unfolded  # the form masking sees (escapes removed, NFKC)

# the escapes ordinary tools write a name with: a run of bytes (git's `\303\274`, Python's
# `\xc3\xbc`, a URL's `%C3%BC`), read as UTF-8 (else one character each: Python's `'\xfc'`),
# and JSON's or Python's `\u00fc` / `\U0001F600` (a surrogate pair joined)
_BYTES = re.compile(r"(?:\\[0-3][0-7]{2}|\\x[0-9A-Fa-f]{2}|%[0-9A-Fa-f]{2})+")
_UNI = re.compile(r"\\u[0-9A-Fa-f]{4}|\\U[0-9A-Fa-f]{8}")


def _bytes_of(run: str) -> bytes:
    out = bytearray()
    i = 0
    while i < len(run):
        if run[i] == "%":
            out.append(int(run[i + 1:i + 3], 16))
            i += 3
        elif run[i + 1] == "x":
            out.append(int(run[i + 2:i + 4], 16))
            i += 4
        else:
            out.append(int(run[i + 1:i + 4], 8))
            i += 4
    return bytes(out)


def _decode_run(m: "re.Match[str]") -> str:
    raw = _bytes_of(m.group(0))
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def unescape(text: str) -> str:
    """`text` with the escapes above decoded, for a second look only (never printed)."""
    text = _BYTES.sub(_decode_run, text)
    text = _UNI.sub(lambda m: chr(int(m.group(0)[2:], 16)) if int(m.group(0)[2:], 16) <= 0x10FFFF
                    else m.group(0), text)
    # a surrogate pair from JSON (`\ud83d\ude00`) is one character
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def filter_stream(san: Sanitizer, fin: BinaryIO, fout: TextIO, table: bool = False) -> Tuple[int, int]:
    """Mask every line of `fin` onto `fout`. Returns (lines, changed)."""
    lines = changed = 0

    def parts() -> Iterator[str]:
        for raw in fin:
            text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
            text = text.replace("\r\n", "\n").replace("\r", "\n")
            yield from (text[:-1] if text.endswith("\n") else text).split("\n")
            fout.flush()
    for part, out in Lines(TextTable(san, table)).read(parts()):
        lines += 1
        changed += out != part
        fout.write(out + "\n")
    fout.flush()
    return lines, changed


def check_files(san: Sanitizer, files: Sequence[str], table: bool, fout: TextIO) -> bool:
    """Count the lines of each file that the sanitizer changes. False if a file cannot be read."""
    ok = True
    for k, p in enumerate(files, 1):
        n = ch = 0
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                for line, out in Lines(TextTable(san, table)).read(line.rstrip("\r\n") for line in fh):
                    n += 1
                    ch += out != line
        except OSError:
            fout.write(f"check file {k}: cannot be read\n")
            ok = False
            continue
        fout.write(f"check file {k}: lines={fmt_n(n)} changed={fmt_n(ch)}\n")
    return ok


# ---- the self-test: made-up lines and the masked lines they must become ------------------------

SELFTEST_ROOT = "/tmp/phiward-selftest/protected"
MADE_UP_RUNS = [  # index TAB path, all made up
    "1\t/tmp/ZedStudy9/analysis/ZedRun_77/STAR/P-9990001-T01-IM6.Aligned.sortedByCoord.out.bam",
    "2\t/tmp/Quux_Case_B/STAR/QQSAMP-ALPHA-12.Aligned.sortedByCoord.out.bam",
]
PROTECTED_CASES = [  # with SELFTEST_ROOT protected; any pack
    (f"see {SELFTEST_ROOT}/a/FAKE-PT-0001.txt", "see <PROTECTED>"),
    (f"see {SELFTEST_ROOT}/a/New Person 7", "see <PROTECTED>"),
    (f"at {SELFTEST_ROOT}, then", "at <PROTECTED>, then"),
    ("elsewhere /tmp/phiward-selftest/other/x stays", "elsewhere /tmp/phiward-selftest/other/x stays"),
]
GENOMICS_CASES = [  # pack "genomics" alone, no names: (made-up input, masked output in text mode)
    ("file Sample7.sorted.bam and Sample7.sorted.bam.bai", "file <BAMFILE> and <BAMFILE>"),
    ("path /tmp/x/ZedRun_77/y.Aligned.bam ok", "path <BAMFILE> ok"),
    ("neutral slice.bam and b01.bam and rows.vcf stay", "neutral slice.bam and b01.bam and rows.vcf stay"),
    ("reads fq lane_1.fastq.gz here", "reads fq <BAMFILE> here"),
    ("calls CALLS.VCF.GZ and idx x.csi", "calls <BAMFILE> and idx <BAMFILE>"),
    ("read A00123:45:HABCDEFXX:1:1101:12345:6789 and the mate", "read <READ> and the mate"),
    ("read A00123:45:HABCDEFXX:1:1101:12345:6789/1 x", "read <READ> x"),
    ("umi A00123:45:HABCDEFXX:2:2201:100:200_ACGTACGT.", "umi <READ>."),
    ("old HWUSI-EAS100R:6:73:941:1973#0/1 x", "old <READ> x"),
    ("pacbio m54012_190101_000000/12345/ccs z", "pacbio <READ> z"),
    ("pos chr1:1234567 and 12:5678901 and chrX:123", "pos <LOCUS> and <LOCUS> and <LOCUS>"),
    ("range 7:100-200 and chr2:1,234,567-1,300,000", "range <LOCUS> and <LOCUS>"),
    # an exit code and a time of Slurm are no position
    ("4021 count COMPLETED 1:0 0:15 137:0", "4021 count COMPLETED 1:0 0:15 137:0"),
    ("start 12:46 took 00:12:31 or 1-02:03:04", "start 12:46 took 00:12:31 or 1-02:03:04"),
    ("at 12:46, it ended: 1:0,0:15 took 3:45, exit 0", "at 12:46, it ended: 1:0,0:15 took 3:45, exit 0"),
    ("7:1,234,567 and 12:46,100 and 9:12345", "<LOCUS> and <LOCUS> and <LOCUS>"),
    ("2026-11-22 00:12:31,250 INFO done", "2026-11-22 00:12:31,250 INFO done"),
    ("chr7:55 and X:9 and 7:123,456", "<LOCUS> and <LOCUS> and <LOCUS>"),
    ("1\t1234567\t.\tA\tC", "<LOCUS>\t.\tA\tC"),
    ("row x\t12\t7654321\t.\tG", "row x\t<LOCUS>\t.\tG"),
    ("space chrX 12345 end", "space <LOCUS> end"),
    ("id 1_1234_A_C and chr7-55249071-C-T", "id <LOCUS> and <LOCUS>"),
    ("bare 1234567 and 98765. and (4567890)", "bare <NUM> and <NUM>. and (<NUM>)"),
    ("grouped 12,345,678 reads", "grouped <NUM> reads"),
    ("csv 1234567,7654321,12", "csv <NUM>,<NUM>,12"),
    ("tail position:48999 here", "tail position:<NUM> here"),
    # genomics alone does not know institution IDs; only the digit run goes
    ("sample P-9990001-T01-IM6 failed", "sample P-<NUM>-T01-IM6 failed"),
    # lines that must pass unchanged
    ("task 12 q20 state=complete runs=18", "task 12 q20 state=complete runs=18"),
    ("rows=1234 ad=56 rdad=9876 total=12.3k", "rows=1234 ad=56 rdad=9876 total=12.3k"),
    ("mean=12345.678 and v6.7.0 and 0.0123 and 1e-05", "mean=12345.678 and v6.7.0 and 0.0123 and 1e-05"),
]
CLINICAL_CASES = [  # the always-on "clinical" rules, with pack "genomics": a label is kept
    ("see MRN: 99900012, mrn 999-00012 and MRN#99900012.0", "see MRN: <MRNID>, mrn <MRNID> and MRN#<MRNID>"),
    ("mrn 9990 0012 or 99.900.012", "mrn <MRNID> or <NUM>"),
    ('"mrn": 9.9900012e+07', '"mrn": <MRNID>'),
    ('{"mrn": "99900012", "n": 3}', '{"mrn": "<MRNID>", "n": 3}'),
    ("medical record number is 99900012", "medical record number is <MRNID>"),
    ("Patient: Jane Example came", "Patient: <NAME> came"),
    ("Patient: Example, Jane Q. came", "Patient: <NAME> came"),
    ('patient_name = "Jane Q. O\'Example"', 'patient_name = "<NAME>"'),
    ("last_name=McExample first_name=Jane", "last_name=<NAME> first_name=<NAME>"),
    ("PatientName: EXAMPLE^JANE", "PatientName: <NAME>"),
    # letters of other languages, and scripts with no capitals
    ("last_name=Exampleč first_name=Łukasz", "last_name=<NAME> first_name=<NAME>"),
    ("Patient: Jane Nguyễn-Šamplé came", "Patient: <NAME> came"),
    ("Patient: Иванов Пётр. last_name: 李伟", "Patient: <NAME>. last_name: <NAME>"),
    ("last_name=सुनीता first_name=สมชาย", "last_name=<NAME> first_name=<NAME>"),
    ("last_name: štring, gene = ΔF508", "last_name: štring, gene = ΔF508"),
    ("DOB: 1950-01-02, died 1/2/50", "DOB: <DATE>, died <DATE>"),
    ("visit_date=19500102 admitted on 2 Jan 1950", "visit_date=<DATE> admitted on <DATE>"),
    ('"birth_date": "January 2, 1950"', '"birth_date": "<DATE>"'),
    ("call (212) 555-0143 or +1 212 555 0143 or 212.555.0143", "call <PHONENO> or <PHONENO> or <PHONENO>"),
    ("phone: 2125550143", "phone: <PHONENO>"),
    ("from jane.example@mail.example.org today", "from <EMAILADDR> today"),
    ("block S99-00012 and MFA99-1234", "block <ACCESSIONID> and <ACCESSIONID>"),
    ("ssn 123-45-6789", "ssn <SSNID>"),
    # an MRN as pandas prints it, or in groups, with no label
    ("12  99900012.0  9.9900012e+07", "12  <NUM>  <NUM>"),
    ("999-00012 and 9990 0012 and 99.900.012", "<NUM> and <NUM> and <NUM>"),
    # lines that must pass unchanged
    ("last_name=args.name first_name: String", "last_name=args.name first_name: String"),
    ("patient = Patient(name) and mrn = row[0]", "patient = Patient(name) and mrn = row[0]"),
    ("born in 1950, visit 3 of 12, released 2024-01-02", "born in 1950, visit 3 of 12, released 2024-01-02"),
    ("git clone git@example.org:lab/tool.git", "git clone git@example.org:lab/tool.git"),
    ("mean=12345.678, 2024-2025, 10.1.2.3 and build 12.3.4", "mean=12345.678, 2024-2025, 10.1.2.3 and build 12.3.4"),
]
GENOMICS_TABLE_CASES = [  # pack "genomics" alone: identifiers masked, numbers kept
    ("q20\tpenalty\ton\tclean\t0-4\t12345\t6\t1234567", "q20\tpenalty\ton\tclean\t0-4\t12345\t6\t1234567"),
    ("x\tlane_1.fastq.gz\t77777", "x\t<BAMFILE>\t77777"),
    ("1\t1234567\tA00123:45:HABCDEFXX:1:1101:12345:6789", "1\t1234567\t<READ>"),
]
MSK_CASES = [  # packs "genomics" + "msk" with the names of MADE_UP_RUNS
    ("sample P-9990001-T01-IM6 failed", "sample <SAMPLEID> failed"),
    ("normal P-9990001-N01-IM6_extra and P-9990002", "normal <SAMPLEID> and <SAMPLEID>"),
    ("cmo C-ABC123-L001-d seen; also s_C_XYZ789_P001_d", "cmo <CMOID> seen; also <CMOID>"),
    ("stem AB123456-T opened", "stem <BAMID> opened"),
    ("donor DonorFake-7 and DONOR_X1", "donor <DONOR> and <DONOR>"),
    ("P_9990001_T01_IM6 and align_P_9990001 and xP-9990001-T01", "<SAMPLEID> and align_<SAMPLEID> and x<SAMPLEID>"),
    ("C_FAKE01_L001_d and xC-FAKE01-P001-d", "<CMOID> and x<CMOID>"),
    ("the C_HEADER_FILE, C_string and P_1 stay", "the C_HEADER_FILE, C_string and P_1 stay"),
    ("file Sample7.sorted.bam and neutral slice.bam", "file <BAMFILE> and neutral slice.bam"),
    ("pos chr1:1234567 and bare 7654321", "pos <LOCUS> and bare <NUM>"),
    ("sample tokens ZedRun_77 and zedstudy9 and QQSAMP-ALPHA-12 and Quux_Case_B",
     "sample tokens <NAME> and <NAME> and <NAME> and <NAME>"),
    ("pieces QQSAMP and alpha mask; the number 12 and out and bam stay",
     "pieces <NAME> and <NAME> mask; the number 12 and out and bam stay"),
    ("task 12 q20 state=complete runs=18", "task 12 q20 state=complete runs=18"),
    ("rows=1234 ad=56 rdad=9876 total=12.3k", "rows=1234 ad=56 rdad=9876 total=12.3k"),
]
MSK_TABLE_CASES = [  # packs "genomics" + "msk" with the names of MADE_UP_RUNS
    ("q20\tpenalty\tgtf\ton\tclean\t0-4\t12345\t6\t1234567", "q20\tpenalty\tgtf\ton\tclean\t0-4\t12345\t6\t1234567"),
    ("q20\tP-9990001-T01-IM6\t3\t1234567", "q20\t<SAMPLEID>\t3\t1234567"),
    ("12\t3456\tZedRun_77\t7", "12\t3456\t<NAME>\t7"),
]


def selftest(fout: Optional[TextIO] = None) -> bool:
    """Run the built-in made-up cases for the built-in packs. True if all pass."""
    out = fout or sys.stdout
    bad = total_text = total_table = 0
    groups = [
        (["genomics"], False, GENOMICS_CASES + CLINICAL_CASES, GENOMICS_TABLE_CASES),
        (["genomics", "msk"], True, MSK_CASES, MSK_TABLE_CASES),
    ]
    ntokens = 0
    try:
        for packs, with_names, cases, table_cases in groups:
            cfg = config.Config(roots=[SELFTEST_ROOT], packs=packs)
            san = Sanitizer._build(cfg, (), MADE_UP_RUNS if with_names else ())
            ntokens = max(ntokens, len(san.tokens))
            for src, want in cases + PROTECTED_CASES:
                total_text += 1
                got = san.clean(src)
                if got != want or san.clean(got) != got:
                    bad += 1
                    out.write("SELFTEST FAIL: a made-up case gave another output\n")
            for src, want in table_cases:
                total_table += 1
                if san.clean(src, table=True) != want:
                    bad += 1
                    out.write("SELFTEST FAIL: a made-up table case gave another output\n")
    except SanitizerError:
        out.write("SELFTEST FAIL: the built-in packs could not be loaded\n")
        return False
    out.write(f"selftest: {total_text} text cases and {total_table} table cases, {bad} failed; "
              f"up to {ntokens} name tokens from {len(MADE_UP_RUNS)} made-up run lines\n")
    return bad == 0


# ---- the command -------------------------------------------------------------------------------

def _parse_args(argv: Sequence[str]) -> Optional[Dict[str, Any]]:
    opts: Dict[str, Any] = {"names": [], "files": [], "table": False, "mode": "filter"}
    it = iter(argv)
    for a in it:
        if a == "--names-from":
            value = next(it, "")
            if not value:
                return None
            opts["names"].append(value)
        elif a == "--table":
            opts["table"] = True
        elif a == "--selftest":
            opts["mode"] = "selftest"
        elif a in ("--check", "--check-table"):
            opts["mode"] = "check"
            opts["table"] = a == "--check-table"
        elif opts["mode"] == "check" and not a.startswith("-"):
            opts["files"].append(a)
        else:
            return None
    if opts["mode"] == "check" and not opts["files"]:
        return None
    if opts["mode"] == "selftest" and (opts["names"] or opts["table"]):
        return None
    return opts


def main(argv: List[str]) -> int:
    if any(a in ("-h", "--help") for a in argv):
        print(HELP, end="")
        return 0
    opts = _parse_args(argv)
    if opts is None:
        print(USAGE, end="", file=sys.stderr)
        return 2
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        pass
    if opts["mode"] == "selftest":
        return 0 if selftest() else 1
    try:
        cfg = config.load(os.getcwd())
        if cfg.problem:
            raise SanitizerError("the config has a problem")
        if opts["table"] and not cfg.sanitize_table:
            from phiward.run import TABLE_OFF
            print(TABLE_OFF, file=sys.stderr)
            return 2
        san = Sanitizer.from_config(cfg, [os.path.expanduser(n) for n in opts["names"]])
    except Exception:  # noqa: BLE001 - fail closed on anything
        print(PROBLEM_MESSAGE)
        return 3
    if opts["mode"] == "check":
        return 0 if check_files(san, opts["files"], opts["table"], sys.stdout) else 1
    mode = "table" if opts["table"] else "text"
    try:
        sys.stdout.write(f"sanitizer on: name tokens={fmt_n(len(san.tokens))} "
                         f"rules={fmt_n(len(san.path_rules) + len(san.id_rules) + len(san.pos_rules))} "
                         f"mode={mode}\n")
        sys.stdout.flush()
        lines, changed = filter_stream(san, sys.stdin.buffer, sys.stdout, table=opts["table"])
        sys.stdout.write(f"sanitizer done: lines={fmt_n(lines)} changed={fmt_n(changed)}\n")
        sys.stdout.flush()
    except BrokenPipeError:
        try:
            sys.stdout = open(os.devnull, "w")  # no error message from the flush at exit
        except OSError:
            pass
        return 0
    except Exception:  # noqa: BLE001 - never leave a half-masked state; stop
        print("sanitizer: stopped on an error")
        return 1
    return 0
