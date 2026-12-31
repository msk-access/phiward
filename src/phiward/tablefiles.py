"""The header lines of the table files that a printed row can come from.

`tail cohort.csv`, `grep TP53 cohort.csv` and `sed -n '81,160p' cohort.csv` print rows without the line that
says which column holds an MRN, a name or a birth date. So phiward reads the first lines of each file that the
command names, also of one that the command makes, and of each file whose name stands before a printed line
(`grep -r`, the Grep tool), and reads a row below them (`sanitize.TextTable`). Nothing of these lines is shown.
Of a VCF, BCF, SAM, BAM or CRAM file it reads the sample names in the header (`samplenames`).

A command may also print the cells in another way (`awk '{print $1, $4}'`, `cut`, `echo "row: $l"`). So for a
shell command and `phiward run`, the values in the table's columns of MRNs, names and birth dates count as those of
the user's own list do (`sanitize.TextTable._values`), for this command only and in memory.

Not covered: a file that a program opens without the command naming it, and what is past `WHOLE`
(`configuration.md`, "rows-without-header")."""

import bisect
import fnmatch
import glob
import gzip
import io
import itertools
import os
import re
import shlex
import stat
import time
import urllib.parse
import zlib
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from phiward import samplenames

LINES = 10  # a header stands in the first lines of a file (a title or comments may be above it)
SIZE = 1 << 16  # bytes read of a file
WHOLE = 1 << 25  # bytes read of all files, for the values in their columns; of one, half of what is left
SECONDS = 2.0  # the longest that phiward looks for files before a command starts
PATTERNS = 1.0  # and of these, for the files that its patterns name (`*.csv`)
_FOLDERS, _AGAIN, _LATER = 20, 50, 2000  # folders that a path may start from, files looked at again, words that name none yet
_TICK = 50_000_000  # nanoseconds: a file system may give two changes in this time the same time
_NUMBER = re.compile(r"(?::\d+:|-\d+-|:)$")  # after the path, before a line that grep found
_VARIABLE = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
# these change what stands between the cells of a row
_CHANGES = {"column", "tr", "sed", "awk", "gawk", "perl", "expand"}
_ELSEWHERE = 0x40000000  # macOS, SF_DATALESS: a cloud file that is not on this machine; a read fetches it


def words(command: str) -> List[str]:
    """The words of a shell command, also those inside a quoted one (`eval '...'`, `python3 -c "..."`)."""
    out: List[str] = []
    texts = [command]
    for _ in range(3):
        new: List[str] = []
        for text in texts:
            lex = shlex.shlex(text, posix=True, punctuation_chars=True)
            lex.whitespace_split, lex.commenters = True, ""
            try:
                if len(text) > 20_000:  # shlex is slow
                    raise ValueError
                new += list(lex)
            except ValueError:
                new += re.split(r"[\s'\"();|&<>]+", text)
        out += new
        texts = [w for w in new if re.search(r"[\s'\"(]", w)]
    return out


class Files:
    """The first lines of the files that `words`, each a path as `cwd` sees it, name. `env`: the variables of
    the command; `hidden`: folders that the command cannot read, so nothing in them is looked at; `values`:
    whether the values in the files' columns count as well."""

    failed = False  # `TextTable._from_files` ended with an error: no line is shown any more
    lists = False  # each line of the output starts with a sample's name (`Read`)

    def __init__(self, words: Iterable[str], cwd: str, env: Optional[Dict[str, str]] = None,
                 hidden: Sequence[str] = (), values: bool = False):
        self.texts: List[bytes] = []  # with `values`: all of each file, for `TextTable` to take
        self.columns: Dict[str, Tuple[str, List[Dict[int, str]]]] = {}  # of a header line: what splits it, its labels
        self.left = WHOLE if values else 0  # bytes to read still
        self.heads: List[List[str]] = []  # of each file read since `TextTable` last took them
        self.known: Dict[Any, List[Any]] = {}  # the headers found in them (`TextTable._from_files`),
        self.alone: Dict[Any, None] = {}  # those of files with one column,
        self.told: Set[str] = set()  # and the lines that they stand in
        self.samples = samplenames.Names()  # in the headers of the VCF, BAM and CRAM files
        self._hidden = tuple(os.path.realpath(h) for h in hidden)
        self._folders = [cwd]
        self._seen: Dict[str, Optional[Tuple[int, ...]]] = {}  # each path, and the state its file was read in
        self._had: Set[int] = set()
        self._again: List[str] = []  # files that are there
        self._later: Dict[str, None] = {}  # words that named none: the command may make one
        self._globs: List[str] = []
        self._watched: Dict[str, int] = {}  # the folders where it would be, and when each last changed
        self._listed: Dict[str, List[str]] = {}
        self._began, self._spent = time.monotonic(), 0.0
        self._until = self._began + SECONDS
        env = dict(os.environ if env is None else env, PWD=cwd)
        said = list(dict.fromkeys(words))
        self.changed = not _CHANGES.isdisjoint(said)
        for word in said:
            if word.startswith("file://"):
                word = urllib.parse.unquote(word[7:])
            word = _VARIABLE.sub(lambda m: env.get(m[1] or m[2], m[0]), word)
            name, is_set, value = word.partition("=")  # `F=cohort.csv`, `--input=cohort.csv`
            if is_set:
                env[name] = value
            for path in (word, value) if is_set else (word,):
                self._name(path)
                if 0 < sum(map(glob.has_magic, path.split("/"))) < 3:  # `*/*/*` of a pattern is no file
                    self._globs.append(path)
        self._until = min(self._until, time.monotonic() + PATTERNS)
        self._patterns()  # after the files named in full: there may be many
        self._watch()

    def before(self, prefix: str) -> None:
        """Look at the file whose path stands in `prefix`, the text before a printed line."""
        path = _NUMBER.sub("", prefix)
        for folder in self._folders if len(self._seen) < 50_000 else ():
            self._read(os.path.join(folder, path))

    def again(self) -> None:
        """Look again, when the command has written output: it may have made one of the files since, or
        written another over it. This takes a tenth of the command's time at most, and half a second."""
        now = time.monotonic()
        if self._spent > 0.5 + (now - self._began) / 10:
            return
        for path in self._again:
            if self._state(path) != self._seen[path]:
                del self._seen[path]
                self._read(path)
        if any(at != self._changed(folder) or at == -1 for folder, at in self._watched.items()):
            self._until = now + 0.5
            for word in list(self._later):
                for folder in self._folders:
                    path = os.path.join(folder, os.path.expanduser(word))
                    if self._seen.get(path, 0) is None:
                        del self._seen[path]
                self._name(word)
            self._patterns()
            self._watch()
        self._spent += time.monotonic() - now

    def _watch(self) -> None:
        """Keep when each folder where a file of `_later` or `_globs` would be last changed."""
        self._watched = {}
        for word in (*self._later, *self._globs):
            for folder in self._folders:
                path = os.path.dirname(os.path.join(folder, os.path.expanduser(word)))
                while path not in self._watched:
                    at = self._changed(path)
                    if at:
                        self._watched[path] = at
                    elif path != os.path.dirname(path):  # it is not there yet itself
                        path = os.path.dirname(path)
                    else:
                        break

    @staticmethod
    def _changed(folder: str) -> int:
        """When a file was last made in `folder`; -1 when this is so recent that one more may have the
        same time, 0 when it is no folder."""
        try:
            at = os.stat(folder)
        except (OSError, ValueError):
            return 0
        if not stat.S_ISDIR(at.st_mode):
            return 0
        return at.st_mtime_ns if abs(time.time_ns() - at.st_mtime_ns) > _TICK else -1

    def _name(self, word: str) -> None:
        there = False
        for folder in list(self._folders):
            path = os.path.join(folder, os.path.expanduser(word))
            if path in self._seen or time.monotonic() > self._until:
                there = there or self._seen.get(path) is not None
                continue
            self._read(path)
            if self._seen[path]:
                there = True
                if len(self._again) < _AGAIN:
                    self._again.append(path)
            elif os.path.exists(path):  # a folder, or `/dev/null`
                there = True
                if len(self._folders) < _FOLDERS and path not in self._folders and os.path.isdir(path):
                    self._folders.append(path)
        if there:
            self._later.pop(word, None)
        elif len(self._later) < _LATER:
            self._later[word] = None

    def _patterns(self) -> None:
        for word in self._globs:
            for folder in self._folders:
                self._match(os.path.join(folder, os.path.expanduser(word)))
        self._listed.clear()

    def _match(self, path: str) -> None:
        """Look at the files that the pattern `path` names; a folder is listed once."""
        found = ["/"]
        for part in path.split("/")[1:]:
            if not glob.has_magic(part):
                found = [os.path.join(f, part) for f in found]
                continue
            start = re.split(r"[*?[]", part)[0]
            try:
                fits = re.compile(fnmatch.translate(part)).match
            except re.error:  # `[\w\-.]`, before Python 3.11
                return
            new = []
            for f in found:
                names = self._names(f)
                for name in itertools.islice(names, bisect.bisect_left(names, start), None):
                    if not name.startswith(start) or time.monotonic() > self._until:
                        break
                    if fits(name) and (name[0] != "." or start):
                        new.append(os.path.join(f, name))
            found = new
        for f in found:
            if time.monotonic() > self._until:
                break
            self._read(f)

    def _names(self, folder: str) -> List[str]:
        if folder not in self._listed:
            names: List[str] = []
            try:
                with os.scandir(folder) as entries:
                    for e in entries:
                        names.append(e.name)
                        if time.monotonic() > self._until:
                            break
            except (OSError, ValueError):
                pass
            self._listed[folder] = sorted(names)
        return self._listed[folder]

    @staticmethod
    def _state(path: str) -> Optional[Tuple[int, ...]]:
        """What tells a file from itself after a change; None when `path` is no file, or not on this machine."""
        try:
            st = os.stat(path)
        except (OSError, ValueError):
            return None
        there = stat.S_ISREG(st.st_mode) and not getattr(st, "st_flags", 0) & _ELSEWHERE
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns) if there else None

    @staticmethod
    def _some(src: Any, most: int) -> bytes:
        """The next `most` bytes; of a damaged compressed file, those before the damage."""
        out, left = [], most
        try:
            while left and (part := src.read1(left)):
                out.append(part)
                left -= len(part)
        except (OSError, EOFError, zlib.error):
            pass
        return b"".join(out)

    def _read(self, path: str) -> None:
        if path in self._seen:
            return
        self._seen[path] = state = self._state(path)
        if state is None or self._hidden and any(
                (os.path.realpath(path) + "/").startswith(h.rstrip("/") + "/") for h in self._hidden):
            return
        try:
            with open(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC), "rb") as fh:
                zipped = fh.read(2) == b"\x1f\x8b"  # a BAM file too
                fh.seek(0)
                src: Any = gzip.GzipFile(fileobj=fh) if zipped else fh
                data = self._some(src, SIZE)
                samples = samplenames.read(data, src)
                if samples is None and self.left > 0 and b"\0" not in data:
                    # half of what is left at most: a large file leaves some for the next ones
                    self.texts.append(data + self._some(src, self.left // 2 if len(data) == SIZE else 0))
                    self.left -= len(self.texts[-1])
        except (OSError, EOFError, ValueError, zlib.error):
            return  # what cannot be read here has no header to add
        if samples is not None:
            self.samples.add(samples)
            return
        text = io.StringIO(data.decode("utf-8-sig", "replace"), newline=None)
        lines = [line.rstrip("\n") for line in itertools.islice(text, LINES)]
        if hash(tuple(lines)) not in self._had:  # a log that grows, or many files with one header
            self._had.add(hash(tuple(lines)))
            self.heads.append(lines)


class Read(Files):
    """The first lines of files that were read before (on another host: `remotenames.heads`), for a command of
    `words`."""

    def __init__(self, heads: List[List[str]], words: Iterable[str] = ()):
        self.heads, self.known, self.alone, self.told = heads, {}, {}, set()
        self.texts, self.columns = [], {}
        said = list(words)
        self.changed = not _CHANGES.isdisjoint(said)
        self.samples = samplenames.Names()
        tool = [os.path.basename(w) for w in said[:2]]
        self.lists = tool == ["samtools", "samples"] or tool == ["bcftools", "query"] and any(
            w == "--list-samples" or re.fullmatch(r"-[A-Za-z]*l", w) for w in said[2:])

    def before(self, prefix: str) -> None:
        """No file of this machine."""

    def again(self) -> None:
        """No file of this machine."""
