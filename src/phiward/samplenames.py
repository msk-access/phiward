"""The sample names in the header of a VCF, BCF, SAM, BAM or CRAM file.

A sample is often named after its patient, and that name can stand in the header alone: no file or folder has it,
so the list of protected names does not. phiward reads the header of each such file that a command names
(`tablefiles`) and masks its names where the output has them as a word: in the header, in the list that `bcftools
query -l` or `samtools samples` prints, in the recorded command lines, in an error message. A header line is known by its
form too, for a file that phiward cannot read here (one on a cluster).

Shown: a name that is a role (`TUMOR`, `NORMAL`), and a read group's ID and unit unless a sample's name is in them."""

import re
import zlib
from typing import IO, Dict, Iterable, Iterator, List, Optional, Set, Tuple

from phiward import inventory

SAMPLE = "<SAMPLEID>"
LIMIT = 1 << 24  # bytes read of a header: one with 250,000 transcripts has 8 MiB
_STARTS = (b"##fileformat=VCF", b"#CHROM\t", b"BCF\2", b"BAM\1", b"CRAM", b"@HD\t", b"@SQ\t", b"@RG\t")
# where the header of a text file has ended
_ENDS = re.compile(rb"\n#CHROM[^\n]*\n|\n[^#@\n]")
# what a sample is, not who; and a variable or a place to fill in, in a document
_ROLE = re.compile(r"(?:tumou?r|normal|sample|control|germline|somatic|blood|plasma|test|unknown|unmatched|lib(?:rary)?|na|none|\.|\*)?"
                   r"[-_. ]?(?:\d{1,2}|[a-z])?|[$<{%].*|\W+", re.IGNORECASE)
_READ_GROUP = re.compile(r"\s*(?:@RG(?=\s)|(?=(?:SM|LB|DS):(?!i:)\S))")  # `SM:i:37` is a read's
# a field, up to the next tab or, where a program wrote spaces for tabs, the next field
_FIELD = re.compile(r"(?:^|(?<=\s))(SM|LB|DS):[^\S\t]*(\S+(?:[^\S\t]+(?![A-Za-z][A-Za-z0-9]:)\S+)*)")
# up to the last column that is no sample's; pandas breaks the line, or leaves columns out
_COLUMNS = re.compile(r"\s*(?:#?CHROM\s+(?:POS|\.{3})\s(?:.*?\s)?|(?:(?:POS|ID|REF|ALT|QUAL|FILTER|INFO|\.{3})\s+)+)FORMAT(?=\s)")
_META = re.compile(r"##(?:(?:tumor|normal)_sample=(.+)|(?:SAMPLE|PEDIGREE)=<(.*)>)")
_ITEM = re.compile(r'(?<![\w.-])([\w.-]+)= *(?:"((?:[^"\\]|\\.)*)"|([^,"<>]*))')
_WORD = re.compile(r"[^\W_]+|\S")
_PLAIN = re.compile(r"\d{1,5}|[ACGTN]+")  # what may be a count, or bases


def spans(line: str) -> Iterator[Tuple[int, int, bool]]:
    """Where a header line has names, by its form: (start, end, whether it is a sample's own name)."""
    if line[:2] == "##":
        m = _META.match(line)
        found = [] if m is None else [(*m.span(1), True)] if m[1] else [
            (*i.span(2 if i[2] is not None else 3), False) for i in _ITEM.finditer(line, *m.span(2))
            if i[1] not in ("Description", "File", "Platform", "Source", "Genomes", "Mixture")]
    elif "FORMAT" in line:
        m = _COLUMNS.match(line)
        cell = re.compile(r"[^\t]+" if m and "\t" in m[0] else r"\S+")
        found = [(*c.span(), True) for c in cell.finditer(line, m.end())] if m else []
    else:
        m = _READ_GROUP.match(line)
        found = [(*f.span(2), f[1] == "SM") for f in _FIELD.finditer(line, m.end())] if m else []
    for s, e, own in found:
        name = line[s:e].strip()
        if not _ROLE.fullmatch(name):
            s = line.index(name, s)
            yield s, s + len(name), own


class Names:
    """Names found in headers, looked for in the lines of an output."""

    def __init__(self) -> None:
        self.names: Set[str] = set()
        self._sizes: Dict[str, List[int]] = {}  # how long the names are that start with a word, the longest first

    def add(self, names: Iterable[str]) -> None:
        for name in names:
            name = inventory.fold(inventory.normalize(name)).strip()
            if name and name not in self.names:
                self.names.add(name)
                sizes = self._sizes.setdefault(_WORD.match(name)[0], [])  # type: ignore[index]
                if len(name) not in sizes:
                    sizes.append(len(name))
                    sizes.sort(reverse=True)

    def spans(self, line: str, header: bool) -> Iterator[Tuple[int, int]]:
        """Where one of the names stands in `line` as a word or words; one that may be a count or bases, only in
        a `header` line and as the first cell of another."""
        if not self.names:
            return
        # as a command line in a header has its tabs, a notebook, and `cat -A`
        line, end = line.replace("\\t", "\t\t").replace("^I", "\t\t"), 0
        first = line.split("\t")[0].strip()
        for m in _WORD.finditer(line):
            s = m.start()
            for n in self._sizes.get(m[0], ()) if s >= end else ():
                name = line[s:s + n]
                if name in self.names and not line[s + n:s + n + 1].isalnum() and (
                        header or name == first or not _PLAIN.fullmatch(name)):
                    end = s + n
                    yield s, end
                    break


def read(start: bytes, fh: "IO[bytes]") -> Optional[List[str]]:
    """The sample names in the header of a file: `start` is what was read of it, `fh` gives the rest. None when
    it is no such file."""
    if not start.startswith(_STARTS):
        return None
    data, size = start, LIMIT
    at = {b"BAM": 4, b"BCF": 5, b"CRA": 26}.get(data[:3], 0)
    if at:  # the size of the header stands there; in CRAM, that of the blocks which hold it
        size = min(LIMIT, at + 100 + int.from_bytes(data[at:at + 4], "little"))
    while len(data) < size and (at or not _ENDS.search(data, max(len(data) - (1 << 20), 0))):
        more = fh.read(min(1 << 18, size - len(data)))
        if not more:
            break
        data += more
    if data[:4] == b"CRAM":  # the first block, as it is or with gzip
        block = data.find(b"\x1f\x8b\x08", 26, 200)
        data = zlib.decompressobj(31).decompress(data[block:], LIMIT) if block > 0 else data
    names: List[str] = []
    for m in re.finditer(rb"(?:@RG\t|#CHROM\t|##(?:tumor|normal)_sample=)[^\n\0]*", data):
        line = m.group().decode("utf-8", "replace").rstrip("\r")
        names += [line[s:e].strip() for s, e, own in spans(line) if own]
    return names
