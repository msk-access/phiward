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
from typing import Dict, Iterable, Iterator, List, Optional, Set, Tuple

from phiward import config, inventory, pathid

NAME, ENTRY = "<NAME>", "<ENTRY>"
MRN, BIRTH = "<MRNID>", "<DATE>"  # a number and a birth date of a list
SINGLE = "single"  # a list's single word: masked in output, no reason to stop a prompt
PART = "part"  # a first or a last name: masked beside another one, or on three lines at one place
BUDGET = 3.0  # seconds for the walk of the roots at a session's start
PROMPT_BUDGET = 2.0  # and in the prompt check, when there is no index yet
WORDS = 8  # the most words of a name that count
CUT_NOTE = ("phiward: not all names under the protected folders were read at the start (a folder is "
            "not there, cannot be read or is too large), so a prompt is checked for some of them only.")
_WORD = re.compile(r"[^\W_]+")
_GAP = re.compile(r"[\-_. ,^'’]{1,3}")  # between two words of one name
_CELL = re.compile(r"(?:[^,]|,(?=\s))+")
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
# columns whose bare numbers count, those that hold no such number, and those of a birth date
_NUMBERS = {"mrn", "mrns", "id", "ids", "patient", "patients", "patientid", "subject", "participant", "person", "pt",
            "record", "case", "chart", "accession", "encounter", "csn", "empi", "ssn"}
_OTHERS = {"date", "dates", "time", "zip", "age", "count", "counts", "n", "phone", "visits", "samples"}
_BIRTHS = {"dob", "birth", "birthday", "birthdate", "dateofbirth", "born"}
_LETTERS = re.compile(r"[^\W\d_]+")
_NAMED = re.compile(r"(?:(?<![^\W_])[^\W\d_]['\u2019])?([^\W\d_]{2,})")  # of `O'Example` a list has its `Example`
# a key between the first and the last name of one person: `', last='`
_KEYED = re.compile(r"\W{0,4}[A-Za-z_]+[\"']? ?[=:]\W{0,3}")
# between two names that stand together: marks and digits, a middle initial
_BETWEEN = re.compile(r"(?:[\s'\"’,;:|()\[\]\d.\-_^/&]|(?<![^\W_])[A-Z](?![^\W_])){1,24}")
# a number as a program prints it: `99900012`, `99900012.0`, `99900012L`, `9.9900012e+07`, `999-00012`; no
# part of a decimal number or of a hash
_NUMBER = re.compile(r"(?<![^\W_])(?<!\d\.)(?:\d\.\d{4,}e\+0?\d|\d[\d\-]{3,18}\d)(?!\.\d*[1-9])(?=L\b|[\W_]|$)", re.I)
_POSITION = re.compile(r"(?<![^\W_])chr(?:\d{1,2}|[xymt]{1,2})[:\t ]+(?:\d+[\-\t ]+)?$", re.I)
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_MONTH = rf"({'|'.join(_MONTHS)})[a-z]{{0,6}}\.?"
_MIDNIGHT = r"0?0:00|12:00(?::00)? ?AM"
# a day, not the time of a log line: a birth date has no time but midnight
_DAY = re.compile(r"(?<![\d.])(?<!\d[\-/])(?:(\d{4})(?:([\-/.])(\d{1,2})\2|, (\d{1,2}), )(\d{1,2})|((?:19|20)\d\d)(\d\d)(\d\d)"
                  r"|(\d{1,2})([\-/.])(\d{1,2})\10(\d{4})|(\d{1,2})/(\d{1,2})/(\d\d)"
                  rf"|(\d{{1,2}})[ \-]?{_MONTH},?[ \-]?(\d{{4}}|(?<=-)\d\d)|{_MONTH} (\d{{1,2}}),? (\d{{4}}))"
                  rf"(?!\d|[\-/.]\d|[T ](?!{_MIDNIGHT})\d\d?:\d\d)", re.I)
_NO_PATH = re.compile(r"\b(?:n/a|\d{1,4}/\d{1,2}/\d{1,4})\b", re.I)  # a cell with a `/` that is no path
_TITLES = {"dr", "mr", "mrs", "ms", "md", "phd", "jr", "sr", "ii", "iii", "iv"}


# file types with a digit in them: it is no digit of the name
_TYPE = re.compile(r"(?<=[^.])\.(?:h5|h5ad|h5mu|gff3|bed\d\d?|7z|bz2|mp[34]|md5|sha\d+)(?=\.|$)", re.I)


def _id_forms(name: str, stop: Set[str]) -> Set[str]:
    """What an entry's name (or an ID of a list) is looked up as, or nothing when an ordinary
    prompt may hold it. A form that starts with `=` counts only as written."""
    out: Set[str] = set()
    name = _TYPE.sub("", inventory.unfolded(name))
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


def may_be_id(name: str) -> bool:
    """Whether a name written in a path below a root may be an ID: it holds a digit (not only a year, and not only in its file
    type), or two words that start with a capital letter (`EXAMPLE_JANE`)."""
    t = re.sub(r"(?<=.)\.[A-Za-z]+$", "", _TYPE.sub("", inventory.unfolded(name)))
    if any(c.isdigit() for c in t):
        return re.fullmatch(r"(?:19|20)\d\d", t) is None
    return sum(not w[0].islower() for w in _WORD.findall(t)) > 1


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


def _days(text: str) -> Iterator[Tuple[int, int, Set[str]]]:
    """(start, end, the days it may be, as `19500102`) of each full date in `text`. `01/02/1950` may
    be in January or in February."""
    for m in _DAY.finditer(text):
        g = m.groups()
        if g[0]:
            days = {(g[0], g[2] or g[3], g[4])}
        elif g[5]:
            days = {g[5:8]}
        elif g[8]:
            days = {(g[11], g[8], g[10]), (g[11], g[10], g[8])}
        elif g[12]:
            days = {(c + g[14], *md) for c in ("19", "20") for md in (g[12:14], g[13:11:-1])}
        else:
            day, month, year = g[15:18] if g[15] else (g[19], g[18], g[20])
            days = {(c + year, str(_MONTHS.index(month.lower()) + 1), day)
                    for c in (("19", "20") if len(year) == 2 else ("",))}
        yield m.start(), m.end(), {f"{y}{int(mo):02}{int(d):02}" for y, mo, d in days
                                   if 0 < int(mo) < 13 and 0 < int(d) < 32}


def _holds(words: Set[str]) -> str:
    """What a column with these words in its header holds: a part of a person's name (`_PARTS`),
    a "whole" one, or ""."""
    for part, said in _PARTS.items():
        if words & said and words <= said | _PERSON:
            return part
    name = words & {"name", "names"} and not words & _THINGS
    return "whole" if name or words and words <= _PERSON else ""


def _header(cells: List[str]) -> Optional[List[Tuple[str, bool, str]]]:
    """For a list's header line, what each column holds (`_holds`), whether it holds IDs (all
    both, when no column is named for people), and what its bare numbers and dates are (MRN,
    BIRTH or ""); None for a line of data."""
    from phiward.sanitize import BUILTIN_ID_COLUMNS, col_key
    words = [{w.casefold() for w in _WORD.findall(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", c))}
             for c in cells]
    if len(cells) < 2 or not any(w and w <= HEADER or w & {"name", "names"} for w in words):
        return None
    holds = [_holds(w) for w in words]
    bare = [BIRTH if w & _BIRTHS else MRN if w & _NUMBERS and not w & _OTHERS else "" for w in words]
    if not any(holds):
        return [("whole", True, b) for b in bare]
    return [(h, bool(h) or any(fnmatch.fnmatchcase(col_key(c), g) for g in BUILTIN_ID_COLUMNS), b)
            for h, c, b in zip(holds, cells, bare)]


def _bare(cell: str, kind: Optional[str], least: int = 6) -> Tuple[str, Set[str]]:
    """What a cell that is one number or one full date is looked up as: (MRN or BIRTH, forms).
    `kind`: what its column holds, None when no header says it; `least`: the digits a number has at least."""
    if kind == BIRTH:  # with any time: `1950-01-02T05:00:00Z` is a midnight elsewhere
        cell = re.sub(r"(?<=\d)[T ]\d\d?:\d\d.*", "", cell)
    day = next(_days(cell) if kind != MRN else iter(()), (0, 0, set()))
    if day[2] and not re.sub(rf"[T ](?:{_MIDNIGHT}).*", "", cell[:day[0]] + cell[day[1]:],
                                             flags=re.I).strip():
        return (BIRTH, {"@" + d for d in day[2]}) if kind != "" else ("", set())
    digits = re.sub(r"\.0+$|-", "", cell)
    if kind in (MRN, None) and digits.isascii() and digits.isdigit() and least <= len(digits) <= 12:
        # a table library drops the leading zeros
        return MRN, {"#" + d for d in (digits, digits.lstrip("0")) if len(d) >= least}
    return "", set()


def _single(text: str, stop: Set[str]) -> Set[str]:
    """Each word of a person's name, as a first or a last name alone is looked up."""
    words = {w.casefold() for w in _LETTERS.findall(text) if len(w) > 1}
    return {"+" + w for w in words if w not in stop and w not in HEADER and w not in _TITLES}


def _split(line: str, sep: str) -> List[str]:
    """The cells of a list's line, without their quotes. `sep`: what stands between them ("": what the
    line says; `Example, Jane` is one name, as CSV has no space after a comma)."""
    from phiward.sanitize import _csv_cells
    if sep == "" and "\t" in line:
        return [c.strip(' "') for c in line.split("\t")]
    return _csv_cells(line, sep or ",") if sep or re.search(r",\S", line) else [line]


_Head = Optional[List[Tuple[str, bool, str]]]  # `_header`


def _rows(lines: Iterable[str]) -> Iterator[Tuple[List[str], _Head, List[str]]]:
    """(the header's cells, what each column holds, the cells) of each line of a list that holds no path;
    without a header, the first two are empty. A header may be split by `|`, `;` or a comma and a space."""
    titles: List[str] = []
    head: _Head = None
    first, sep = True, ""
    for line in lines:
        line = inventory.normalize(line)
        plain = _NO_PATH.sub(" ", line)
        if not plain.strip() or "/" in plain and (head is None or all(h for h, _i, _b in head)):
            continue
        if first:
            first = False
            # a comma and a space may be in a title (`Name (Last, First)`): only with a column of IDs or dates
            split = next((x for x in ("", "|", ";", ",") for h in [_header(_split(line, x))] if h and (
                x != "," or any(kind and not holds for holds, _i, kind in h))), None)
            if split is not None:
                sep, titles = split, _split(line, split)
                head = _header(titles)
                continue
        cells = _split(line, sep)
        if head and len(cells) == len(head) + 1 and cells[-1].strip():
            # R's row names have no header; a comma in the last cell makes one more too
            as_is, moved = (sum(bool(kind and _bare(c.strip(), kind)[0]) for (_h, _i, kind), c in zip(head, row))
                            for row in (cells, cells[1:]))
            named = cells[0].strip().isdigit() or "\t" in line or line[:1] == '"' and "," not in cells[0]
            if moved > as_is or moved == as_is and named:
                del cells[0]
        yield titles, head, cells


def unread(lines: Iterable[str]) -> List[str]:
    """The headers of the columns of a list for MRNs and birth dates of which no value is read (it stands
    there in another form), for `doctor`."""
    read: Dict[str, bool] = {}
    for titles, head, cells in _rows(lines):
        for title, (_holds, _id, kind), cell in zip(titles, head or (), cells):
            if any(c.isdigit() for c in cell) and (kind == BIRTH or kind == MRN and "mrn" in title.casefold()):
                read[title] = read.get(title, False) or bool(_bare(cell.strip(), kind)[0])
    return [title for title, some in read.items() if not some]


def of_list(lines: Iterable[str], stop: Set[str]) -> Dict[str, Set[str]]:
    """The forms of each kind (NAME, SINGLE, PART, MRN, BIRTH) that the lines of one list give which
    hold no path (an index file's lines are `sanitize.name_tokens`'s), in cells split by tabs or, as
    CSV, by commas, and below a header as that is split (`_rows`). A line whose cells are single words is
    one name (`Example`, a tab, `Jane`); a single word alone is masked in output only, as a prompt may
    hold it. Below a header that names a column of people, only that column and those of IDs count, and the columns for a first and a last
    name make one name. A bare number counts as an MRN and a full date as a birth date, by the
    column's header if there is one."""
    found: Dict[str, Set[str]] = {k: set() for k in (NAME, SINGLE, PART, MRN, BIRTH)}
    forms, singles, people = found[NAME], found[SINGLE], found[PART]
    for _titles, head, cells in _rows(lines):
        alone: List[str] = []
        parts: Dict[str, str] = {}
        for i, cell in enumerate(cells):
            holds, is_id, kind = head[i] if head and i < len(head) else ("whole", True, None)
            bare, values = _bare(cell.strip(), kind)
            if bare:
                found[bare] |= values
                continue
            cell = _NO_PATH.sub(" ", cell)
            if "/" in cell or not is_id:
                continue
            if any(c.isdigit() for c in cell):  # an ID, or a person beside a number
                numbers = [p for p in cell.split() if any(c.isdigit() for c in p)]
                for p in {cell.strip(), *numbers}:
                    forms |= _id_forms(p, stop)
                cell = " ".join(p for p in cell.split() if p not in numbers)
                if holds and len(_WORD.findall(cell)) > 1:
                    forms |= _person_forms(cell)
                    people |= _single(cell, stop)
                continue
            words = [w.casefold() for w in _WORD.findall(cell)]
            if not words or not holds or any(w in HEADER for w in words):
                continue
            people |= _single(cell, stop)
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
    return found


class Index:
    """Digests of names, and where a line holds one."""

    def __init__(self, salt: bytes = b"", cut: bool = False):
        self.salt = salt or secrets.token_bytes(16)
        self.cut = cut  # not all names under the roots were read
        self.singles = False  # whether `spans` finds the single words too
        self.words: Set[str] = set()  # those in the columns of the tables that a command names (`add_name`),
        self.other: Set[str] = set()  # and those in their other columns
        self.alone: Set[str] = set()  # of `other`, each that is all of a cell (`White`, a race)
        self.kinds: Dict[str, str] = {}  # digest -> placeholder
        self.held: Tuple[int, Set[str]] = (0, set())  # how many digests, and their kinds (`_has`)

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

    def add_list(self, lines: Iterable[str], stop: Set[str]) -> Set[str]:
        """Add what the lines of one list give; its single words."""
        found = of_list(lines, stop)
        for kind, forms in found.items():
            self.add(forms, kind)
        return found[SINGLE]

    def add_name(self, cell: str) -> None:
        """Add the names in a cell of a table that a command names."""
        parts = _single(cell, set())
        self.add(parts, PART)
        self.words.update(p[1:] for p in parts)

    def add_bare(self, cell: str, kind: str) -> None:
        """Add the number or the date (BIRTH) that such a cell is; `kind`: its placeholder."""
        self.add(_bare(cell, BIRTH if kind == BIRTH else MRN, 5)[1], kind)

    def add_other(self, cell: str) -> None:
        """Take in the words of a cell that holds no name."""
        words = [w.casefold() for w in _LETTERS.findall(cell)]
        self.other.update(words)
        self.alone.update(words if len(words) == 1 else ())

    def _has(self, kind: str) -> bool:
        if self.held[0] != len(self.kinds):
            self.held = len(self.kinds), set(self.kinds.values())
        return kind in self.held[1]

    def _bare(self, line: str) -> Iterator[Tuple[int, int, str]]:
        """The numbers and the birth dates of a list in `line`; no position (`chr7:55249071`)."""
        for m in _NUMBER.finditer(line) if any(map(self._has, (MRN, "<PHONENO>", "<SSNID>"))) else ():
            if _POSITION.search(line, max(0, m.start() - 40), m.start()):
                continue
            text, s = m.group(), m.start()
            if "." in text:
                whole = str(round(float(text)))
            else:
                whole = text.replace("-", "")
            kind = self.kinds.get(self._digest("#" + whole))
            if kind:
                yield s, m.end(), kind
            elif "-" in text:
                yield from ((s + n.start(), s + n.end(), self.kinds[self._digest("#" + n.group())])
                            for n in re.finditer(r"\d+", text) if self._digest("#" + n.group()) in self.kinds)
        for s, e, days in _days(line) if self._has(BIRTH) else ():
            if any(self._digest("@" + d) in self.kinds for d in days):
                yield s, e, BIRTH

    def _people(self, line: str) -> List[Tuple[int, int]]:
        """Where a first or a last name of a list stands in `line`, with a capital letter (or in a script without)."""
        return [m.span() for m in _NAMED.finditer(line) if not m.group()[0].islower()
                and self._digest("+" + m.group(1).casefold()) in self.kinds] if self._has(PART) else []

    def one(self, a: str, b: str) -> bool:
        """Whether `a` and `b` are the first and the last name of one person of a list."""
        return self.kinds.get(self._digest("".join(_WORD.findall(a + " " + b)).casefold())) == NAME

    def places(self, line: str, at: int = 0) -> Dict[Tuple[str, int], Tuple[int, int]]:
        """Where each first or last name stands in `line`: at which character after `at` it starts
        and ends, and which cell it is all of (`column`)."""
        out: Dict[Tuple[str, int], Tuple[int, int]] = {}
        people = self._people(line) if len(line) < 10_000 else []
        for i, (s, e) in enumerate(people):
            out["start", s - at] = out["end", e - at] = s, e
            for sep in "\t,|":
                a, b = line.rfind(sep, 0, s) + 1, line.find(sep, e)
                # of JSON's `"last": "Example"`, the value
                cell = re.sub(r"""^\W*["'][^"']*["']\s*:""", "", line[a:b if b >= 0 else None]).strip(" \"'[](){}")
                for _s, end in people[i:i + 4]:  # `De La Example` is one cell
                    if cell == line[s:end]:
                        out[sep, line.count(sep, 0, s)] = s, end
        return out

    @staticmethod
    def column(near: List[Tuple[str, Dict[Tuple[str, int], Tuple[int, int]]]]) -> List[Tuple[str, int]]:
        """Of lines in a row, each with its `places`: the places where every one has a name. One word on
        all of them (`LATIN SMALL LETTER`) is a name only as a whole cell."""
        return [p for p in set.intersection(*(set(places) for _line, places in near))
                if p[0] in "\t,|" or len({line[slice(*places[p])] for line, places in near}) > 1]

    def _together(self, line: str, bare: List[Tuple[int, int, str]]) -> Iterator[Tuple[int, int, str]]:
        """The first and last names of a list that stand side by side: two or more, with marks only
        between them, or those of one person with a key between them; and one beside a number or a date of the
        list (`bare`). One alone may be an ordinary word (`Grace period`), but not on a line that holds only
        words of a table that the command names, when it is no cell of another column (`alone`)."""
        people = self._people(line)
        if not people:
            return
        # a letter alone is an initial, or the start of `O'Example`
        said = {w.casefold() for w in _LETTERS.findall(line) if len(w) > 1} if self.words else set()
        row = bool(said) and all(w in self.words or w in self.other for w in said)
        names = sorted({*people, *((s, e) for s, e, _r in bare)})
        pairs = [a[1] == b[0] or _BETWEEN.fullmatch(line, a[1], b[0]) or _KEYED.fullmatch(line, a[1], b[0])
                 and self.one(line[slice(*a)], line[slice(*b)]) for a, b in zip(names, names[1:])]
        for (s, e), before, after in zip(names, [None, *pairs], [*pairs, None]):
            if (s, e) in people and (before or after or row and self.alone.isdisjoint(
                    w.casefold() for w in _LETTERS.findall(line[s:e]))):
                yield s, e, NAME

    def spans(self, line: str) -> List[Tuple[int, int, str]]:
        """(start, end, placeholder) of what a list or a root names in `line`."""
        bare = [*self._bare(line)] if self.kinds else []
        return self._names(line) + bare + [*self._together(line, bare)] if self.kinds else []

    def _names(self, line: str) -> List[Tuple[int, int, str]]:
        """(start, end, placeholder) of each name in `line`, the longest at each word."""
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
                # a name has a letter; an initial after it is one, too, and stands one space or mark after it:
                # not the next value of a line (`Jane Example 5`, `Jane,Example,F`)
                own = j == i or len(w) > 1 or w.isalpha() and s - words[j - 1][1] == 1 and line[s - 1] != ","
                forms = set() if joined.isdigit() else {joined, short} if own else {joined}
                rest = line[s + 1:e]
                word = j == i and len(w) < 7 and w.isalpha() and (rest.islower() or rest.isupper())
                if j > i and line[start].isupper():  # as `_id_forms` makes them
                    forms.add("=" + line[start:e])
                for form in forms:
                    kind = self._kind(form, word)
                    if kind:
                        hit = (j, (start, e, kind))
            if hit:
                start, end, kind = hit[1]
                # a comma with no space after it is between two cells: `Example,Jane`
                out += [(start + m.start(), start + m.end(), kind) for m in _CELL.finditer(line[start:end])]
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
        index.add_list(lines, stop)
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


# a short ID (`PT7`, `HN_07`, `1234`): no year or date (`2026`, `20261229`), and with letters only
# beside a capital one (not `run1`, `hg19`)
_SHORT = re.compile(r"(?!(?:19|20)\d\d(?:[01]\d(?:[0-3]\d)?)?$)\d{3,}|(?=.*[A-Z])(?=.*\d).{3,7}")


def short_ids(cfg: config.Config, budget: float = BUDGET) -> List[Tuple[int, int]]:
    """For `doctor`: how many short IDs the index leaves out and no rule of the config finds, so that
    a session's output shows them: (0, how many) for the names under the roots, (i, how many) for
    entry i of `names_from`. Of roots that cannot be read, or not in time, what was seen counts."""
    from phiward import sanitize
    from phiward.promptscan import prompt_sanitizer
    stop = {w.casefold() for w in sanitize.STOP_WORDS}
    known = prompt_sanitizer(cfg).id_rules

    def is_short(name: str) -> bool:
        t = inventory.unfolded(name).split(".")[0]
        return bool(_SHORT.fullmatch(t)) and t.casefold() not in stop and not _id_forms(t, stop) and \
            not any(rx.search(x) for rx, _r in known for x in (t, t.replace("_", "-")))

    found = [(i, {p for _titles, head, cells in _rows(sanitize.read_names_file(f)) for n, cell in enumerate(cells)
                  if "/" not in cell and (not head or n < len(head) and head[n][1]) for p in cell.split()
                  if not _bare(p, None)[0] and is_short(p)}) for i, f in enumerate(cfg.names_from, 1)]
    under: Set[str] = set()
    try:
        for name in inventory.names(cfg.roots, cfg.patterns, cfg.inventory_limit, time.monotonic() + budget):
            if is_short(name):
                under.add(name.split(".")[0])
    except (inventory.InventoryError, TimeoutError):
        pass
    return [(i, len(ids)) for i, ids in [(0, under), *found] if ids]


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
