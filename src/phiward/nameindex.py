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
CUT_NOTE = ("phiward: the protected folders are too large to read all names at the start, so a "
            "prompt is checked for some of them only.")
_WORD = re.compile(r"[^\W_]+")
_GAP = re.compile(r"[\-_. ,^'’]{1,3}")  # between two words of one name
# words of a list's header line, and what stands beside a person's name: never a name
_HEADER = {"name", "names", "first", "last", "given", "family", "middle", "surname", "patient",
           "patients", "subject", "sample", "mrn", "id", "dob", "date", "birth", "sex", "gender"}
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


def of_list(lines: Iterable[str], stop: Set[str]) -> Tuple[Set[str], Set[str]]:
    """(forms, single words) of the lines of a list that hold no `/` (an index file's lines are
    `sanitize.name_tokens`'s). A line whose cells are single words is one name (`Example`, a tab,
    `Jane`); a single word alone is masked in output only, as a prompt may hold it."""
    forms: Set[str] = set()
    singles: Set[str] = set()
    for line in lines:
        line = inventory.normalize(line)
        if "/" in line:
            continue
        alone = []
        for cell in line.split("\t"):
            words = [w.casefold() for w in _WORD.findall(cell)]
            if any(w in _HEADER for w in words):
                continue
            if any(c.isdigit() for c in cell):
                forms |= _id_forms(cell.strip(), stop)
            elif len(words) > 1:
                forms |= _person_forms(cell)
            elif words:
                alone.append(words[0])
        if len(alone) > 1:
            forms |= _person_forms(" ".join(alone[:2]))
        elif alone and len(alone[0]) >= 4 and alone[0] not in stop:
            singles.add(alone[0])
    return forms, singles


class Index:
    """Digests of names, and where a line holds one."""

    def __init__(self, salt: bytes = b"", cut: bool = False):
        self.salt = salt or secrets.token_bytes(16)
        self.cut = cut  # the walk of the roots stopped at its time limit
        self.singles = False  # whether `spans` finds the single words too
        self.kinds: Dict[str, str] = {}  # digest -> placeholder

    def _digest(self, form: str) -> str:
        return hashlib.blake2b(form.encode("utf-8", "surrogatepass"), key=self.salt,
                               digest_size=8).hexdigest()

    def _kind(self, form: str) -> str:
        """The placeholder of a name written so, or ""."""
        kind = self.kinds.get(self._digest(form), "")
        return kind if kind != SINGLE else NAME if self.singles else ""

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
                if j > i and line[start].isupper():  # as `_id_forms` makes them
                    forms.add("=" + line[start:e])
                for form in forms:
                    kind = self._kind(form)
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
    try:
        for name in inventory.names(cfg.roots, cfg.patterns, cfg.inventory_limit, until):
            forms = _id_forms(name, stop)
            if forms and not any(rx.search(name) for rx, _r in known):
                index.add(forms, ENTRY)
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
    """Build the index and store it (`budget`: BUDGET when None). Raises on any error."""
    index = build(cfg, BUDGET if budget is None else budget)
    _store(_file(cfg), index)
    return index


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
