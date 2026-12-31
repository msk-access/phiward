"""The names a prompt is checked for, and how a name of a list is matched.

Two kinds of name: those of a plain list in `[sanitize] names_from` (a person, or an ID with a
digit, on a line or in a tab-separated cell with no `/`), and the names of entries under the
protected roots that no ordinary prompt holds: 8 characters or more (6 with three digits) with a
letter and a digit, or two or more capitalised words (`Example_Jane`). A name is found in any
letter case, with other separators or none; a person's name also in the other order
(`Example, Jane`) and with a middle initial.

A prompt check has 10 seconds and must not walk a large folder, and under `phiward launch` it
cannot read the roots at all. So the names are kept as salted digests, one file for each set of
roots and lists, in `~/.phiward/names`, which no session can write. The session-start hook and
`launch` make it anew; the prompt check makes it when there is none. A session can read the file
and so test whether one name it already has is there; a name that a rule knows is left out
(threat-model.md)."""

import fnmatch
import hashlib
import json
import os
import re
import secrets
import time
from typing import Dict, Iterable, List, Optional, Set, Tuple

from phiward import config, inventory, pathid

NAME, ENTRY = "<NAME>", "<ENTRY>"
SINGLE = "single"  # a list's single word: masked in output, no reason to stop a prompt
BUDGET = 3.0  # seconds for the walk of the roots at a session's start
PROMPT_BUDGET = 2.0  # and in the prompt check, when there is no index yet
WORDS = 8  # the most words of a name that count
CUT_NOTE = ("phiward: not all names under the protected folders were read at the start (a folder is "
            "not there, cannot be read or is too large), so a prompt is checked for some of them only.")
_WORD = re.compile(r"[^\W_]+")
_GAP = re.compile(r"[\-_. ,^'’]{1,3}")  # between two words of one name
# words of a list's header line, and what stands beside a person's name: never a name
HEADER = {"name", "names", "first", "last", "given", "family", "middle", "surname", "patient",
          "patients", "subject", "sample", "mrn", "id", "dob", "date", "birth", "sex", "gender",
          "firstname", "fname", "givenname", "middlename", "mname", "lastname", "lname", "familyname"}
# a column of a list: words for the person, for each part of a name, and for what is no person
_PERSON = {"patient", "patients", "person", "participant", "subject", "pt", "name", "names"}
_PARTS = {"given": {"first", "given", "forename", "firstname", "fname", "givenname"},
          "middle": {"middle", "initial", "middlename", "mname", "mi"},
          "family": {"last", "family", "surname", "lastname", "lname", "familyname"}}
_THINGS = {"site", "study", "sample", "file", "folder", "path", "gene", "drug", "hospital", "clinic", "center",
           "centre", "department", "facility", "institution", "protocol", "project", "trial", "cohort", "run",
           "panel", "assay", "test", "disease", "diagnosis", "cancer", "tumor", "column", "table", "city", "country"}
_NO_PATH = re.compile(r"\b(?:n/a|\d{1,4}/\d{1,2}/\d{1,4})\b", re.I)  # a cell with a `/` that is no path
_TITLES = {"dr", "mr", "mrs", "ms", "md", "phd", "jr", "sr", "ii", "iii", "iv"}


def _id_forms(name: str, stop: Set[str]) -> Set[str]:
    """What an entry's name (or an ID of a list) is looked up as, or nothing when an ordinary
    prompt may hold it. A form that starts with `=` counts only as written."""
    out: Set[str] = set()
    name = inventory.unfolded(name)
    for t in {name, name.split(".")[0]}:
        digits = sum(c.isdigit() for c in t)
        words = _WORD.findall(t)[:WORDS]
        if t.casefold() in stop or not any(c.isalpha() for c in t) or \
                len(t) < (6 if digits >= 3 else 8):
            continue
        if digits:
            out.add("".join(words).casefold())
        elif len(words) > 1 and all(w[0].isupper() and w[1:].islower() for w in words):
            spans = [m.span() for m in _WORD.finditer(t)][:WORDS]
            out.add("=" + t[spans[0][0]:spans[-1][1]])
    return out


def _person_forms(cell: str) -> Set[str]:
    """What a person's name is looked up as: its words in each order they are written in."""
    sides = [[w.casefold() for w in _WORD.findall(s)] for s in cell.split(",", 1)]
    sides = [[w for w in s if w not in _TITLES] for s in sides]
    if len(sides) == 2 and all(sides):  # `Last, First Middle`
        last, given = sides
        orders = [given + last, last + given, given[:1] + last, last + given[:1]]
    else:
        words = [w for w in sum(sides, []) if len(w) > 1]
        if len(words) < 2:
            return set()
        orders = [words[k:] + words[:k] for k in range(len(words))]
        orders += [[words[0], words[-1]], [words[-1], words[0]]]
    return {"".join(o[:WORDS]) for o in orders}


def _holds(words: Set[str]) -> str:
    """What a column with these words in its header holds: a part of a person's name (`_PARTS`),
    a "whole" one, or ""."""
    for part, said in _PARTS.items():
        if words & said and words <= said | _PERSON:
            return part
    name = words & {"name", "names"} and not words & _THINGS
    return "whole" if name or words and words <= _PERSON else ""


def _header(cells: List[str]) -> Optional[List[Tuple[str, bool]]]:
    """For a list's header line, what each column holds (`_holds`) and whether it holds IDs (all
    both, when no column is named for people); None for a line of data."""
    from phiward.sanitize import BUILTIN_ID_COLUMNS, col_key
    words = [{w.casefold() for w in _WORD.findall(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", c))}
             for c in cells]
    if len(cells) < 2 or not any(w and w <= HEADER or w & {"name", "names"} for w in words):
        return None
    holds = [_holds(w) for w in words]
    if not any(holds):
        return [("whole", True)] * len(cells)
    return [(h, bool(h) or any(fnmatch.fnmatchcase(col_key(c), g) for g in BUILTIN_ID_COLUMNS))
            for h, c in zip(holds, cells)]


def of_list(lines: Iterable[str], stop: Set[str]) -> Tuple[Set[str], Set[str]]:
    """(forms, single words) of the lines of one list that hold no path (an index file's lines are
    `sanitize.name_tokens`'s), in cells split by tabs or, as CSV, by commas. A line whose cells are
    single words is one name (`Example`, a tab, `Jane`); a single word alone is masked in output
    only, as a prompt may hold it. Below a header that names a column of people, only that column
    and those of IDs count, and the columns for a first and a last name make one name."""
    from phiward.sanitize import _csv_cells
    forms: Set[str] = set()
    singles: Set[str] = set()
    head: Optional[List[Tuple[str, bool]]] = None
    first = True
    for line in lines:
        line = _NO_PATH.sub(" ", inventory.normalize(line))
        if not line.strip() or "/" in line and (head is None or all(h for h, _i in head)):
            continue
        # `Example, Jane` is one name: CSV has no space after a comma
        cells = _csv_cells(line) if "\t" not in line and re.search(r",\S", line) else line.split("\t")
        if first:
            first, head = False, _header(cells)
            if head:
                continue
        alone: List[str] = []
        parts: Dict[str, str] = {}
        for i, cell in enumerate(cells):
            holds, is_id = head[i] if head and i < len(head) else ("whole", True)
            if "/" in cell or not is_id:
                continue
            if any(c.isdigit() for c in cell):  # an ID, or a person beside a number
                numbers = [p for p in cell.split() if any(c.isdigit() for c in p)]
                for p in {cell.strip(), *numbers}:
                    forms |= _id_forms(p, stop)
                cell = " ".join(p for p in cell.split() if p not in numbers)
                if holds and len(_WORD.findall(cell)) > 1:
                    forms |= _person_forms(cell)
                continue
            words = [w.casefold() for w in _WORD.findall(cell)]
            if not words or not holds or any(w in HEADER for w in words):
                continue
            if holds != "whole":
                parts.setdefault(holds, cell)
            if sum(len(w) > 1 for w in words) > 1:
                forms |= _person_forms(cell)
            else:  # with a middle initial or without
                alone.append(max(words, key=len))
        if "given" in parts and "family" in parts:
            forms |= _person_forms(f"{parts['family']}, {parts['given']} {parts.get('middle', '')}")
        elif len(alone) > 1:
            forms |= _person_forms(" ".join(alone[:2])) | _person_forms(" ".join(alone[:3]))
        elif alone and len(alone[0]) >= 4 and alone[0] not in stop:
            singles.add(alone[0])
    return forms, singles


class Index:
    """Digests of names, and where a line holds one."""

    def __init__(self, salt: bytes = b"", cut: bool = False):
        self.salt = salt or secrets.token_bytes(16)
        self.cut = cut  # not all names under the roots were read
        self.singles = False  # whether `spans` finds the single words too
        self.kinds: Dict[str, str] = {}  # digest -> placeholder

    def _digest(self, form: str) -> str:
        return hashlib.blake2b(form.encode("utf-8", "surrogatepass"), key=self.salt,
                               digest_size=8).hexdigest()

    def _kind(self, form: str, word: bool) -> str:
        """The placeholder of a name written so, or "". `word`: written as one short word, which is
        no person's name (`male` is not `Ma Le`)."""
        kind = self.kinds.get(self._digest(form), "")
        if kind == SINGLE:
            return NAME if self.singles else ""
        return "" if word and kind == NAME else kind

    def add(self, forms: Iterable[str], kind: str) -> None:
        for f in forms:
            self.kinds.setdefault(self._digest(f), kind)

    def spans(self, line: str) -> List[Tuple[int, int, str]]:
        """(start, end, placeholder) of each name in `line`, the longest at each word."""
        if not self.kinds:
            return []
        words = [m.span() for m in _WORD.finditer(line)]
        out: List[Tuple[int, int, str]] = []
        i = 0
        while i < len(words):
            start, joined, short, hit = words[i][0], "", "", None
            for j in range(i, min(i + WORDS, len(words))):
                s, e = words[j]
                if j > i and not _GAP.fullmatch(line, words[j - 1][1], s):
                    break
                w = line[s:e].casefold()
                joined += w
                short += w if len(w) > 1 or j == i else ""  # without a middle initial
                forms = set() if joined.isdigit() else {joined, short}  # a name has a letter
                rest = line[s + 1:e]
                word = j == i and len(w) < 7 and w.isalpha() and (rest.islower() or rest.isupper())
                if j > i and line[start].isupper():  # as `_id_forms` makes them
                    forms.add("=" + line[start:e])
                for form in forms:
                    kind = self._kind(form, word)
                    if kind:
                        hit = (j, (start, e, kind))
            if hit:
                out.append(hit[1])
                i = hit[0]
            i += 1
        return out


def build(cfg: config.Config, budget: float = BUDGET) -> Index:
    """The index of `cfg`'s lists and roots, read now. Raises SanitizerError when a list cannot be
    read."""
    from phiward import sanitize
    until = time.monotonic() + budget
    index = Index()
    stop = {w.casefold() for w in sanitize.STOP_WORDS}
    for f in cfg.names_from:
        lines = sanitize.read_names_file(f)
        forms, singles = of_list(lines, stop)
        index.add(forms, NAME)
        index.add(singles, SINGLE)
        for token in sanitize.name_tokens(lines, stop):
            index.add(_id_forms(token, stop), NAME)
    from phiward.promptscan import prompt_sanitizer
    known = prompt_sanitizer(cfg).id_rules
    missed: List[str] = []
    try:
        for name in inventory.names(cfg.roots, cfg.patterns, cfg.inventory_limit, until, missed):
            forms = _id_forms(name, stop)
            if forms and not any(rx.search(name) for rx, _r in known):
                index.add(forms, ENTRY)
        index.cut = bool(missed)
    except (inventory.InventoryError, TimeoutError):
        index.cut = True
    return index


def _file(cfg: config.Config) -> str:
    """The index file of this set of roots and lists."""
    what = json.dumps([sorted(cfg.roots), sorted(cfg.patterns), sorted(cfg.names_from)])
    name = hashlib.sha256(what.encode("utf-8", "surrogatepass")).hexdigest()[:16]
    return os.path.join(pathid.home(), ".phiward", "names", name + ".json")


def _store(path: str, index: Index) -> None:
    from phiward import safeio
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    new = f"{path}.{secrets.token_hex(8)}"  # two sessions may start at once: the last one stays
    safeio.write_new(new, json.dumps({"salt": index.salt.hex(), "cut": index.cut,
                                      "kinds": index.kinds}))
    os.replace(new, path)


def refresh(cfg: config.Config, budget: Optional[float] = None) -> Index:
    """Build the index and store it (`budget`: BUDGET when None). Raises on any error, and then
    leaves no older index: the prompt check, which makes its own, says what is wrong."""
    try:
        index = build(cfg, BUDGET if budget is None else budget)
        _store(_file(cfg), index)
        return index
    except Exception:
        if os.path.lexists(_file(cfg)):
            os.unlink(_file(cfg))
        raise


def ensure(cfg: config.Config) -> None:
    """Make the index of `cfg` when there is none: a command in Claude Code's sandbox reads it
    (shellmask) and cannot read the roots. The hook calls this before a shell call, for a folder
    whose repo config names roots of its own. An error is the command's to report."""
    try:
        if (cfg.roots or cfg.patterns or cfg.names_from) and not os.path.lexists(_file(cfg)):
            refresh(cfg, PROMPT_BUDGET)
    except Exception:  # noqa: BLE001 - shellmask then runs nothing and says why
        pass


def current(cfg: config.Config) -> Index:
    """The stored index of `cfg`, made now when there is none. Raises when it cannot be read or
    made (the prompt check then refuses)."""
    if not cfg.roots and not cfg.patterns and not cfg.names_from:
        return Index()
    path = _file(cfg)
    if not os.path.lexists(path):
        return refresh(cfg, PROMPT_BUDGET)
    from phiward import safeio
    data = json.loads(safeio.read_text(path, limit=64 << 20))
    index = Index(bytes.fromhex(data["salt"]), data["cut"])
    index.kinds = data["kinds"]
    return index
