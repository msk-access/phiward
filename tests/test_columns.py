"""`phiward run --table` reads CSV/TSV output by column (issue #2): a cell under an identifier
header is masked whole (`<IDCOL>`); a plain number passes only in a parsed cell of another
column; every other line is masked as text. Made-up data only (FAKE-PT-0001, numeric fake MRNs
such as 1234567 and 9990001)."""

import ast
import datetime
import io
import json
import os
import pprint
import random
import re
import stat
import sys
import time
import tracemalloc
from pathlib import Path

import pytest

from phiward import config, copying, inventory, run, sanitize
from phiward.sanitize import WITHHELD, Sanitizer
from helpers import needs_confine

PY = sys.executable
SRC = Path(__file__).resolve().parents[1] / "src"


# --- fixtures (copied from test_sanitize.py, not imported) ----------------------------------------

def names_file(tmp_path):
    p = tmp_path / "runs.tsv"
    p.write_text("\n".join(sanitize.MADE_UP_RUNS) + "\n")
    return str(p)


@pytest.fixture()
def genomics():
    return Sanitizer._build(config.Config(packs=["genomics"]), (), ())


@pytest.fixture()
def shell():
    """The rules for what a shell command prints: numbers stay."""
    return sanitize.text_sanitizer(config.Config())


@pytest.fixture()
def msk(tmp_path):
    cfg = config.Config(packs=["genomics", "msk"], names_from=[names_file(tmp_path)])
    return Sanitizer.from_config(cfg)


def read(san, lines, extra=()):
    cols = sanitize.Columns(san, list(extra))
    return [cols.line(l) for l in lines]


def text_mode(san, lines):
    return [san.clean(l) for l in lines]


# --- what a column shows ------------------------------------------------------------------------

def test_numeric_mrn_in_id_column_is_masked(genomics):
    assert read(genomics, ["sample_id\tfragment_count", "1234567\t7654321"]) == \
        ["sample_id\tfragment_count", "<IDCOL>\t7654321"]
    # today's per-line table mode shows the record number
    assert genomics.clean("1234567\t7654321", table=True) == "1234567\t7654321"


@pytest.mark.parametrize("header", ["MRN", "Patient ID", "sample-id", "#SubjectID", "Sample.ID",
                                    "patientid", "Tumor_Sample_Barcode"])
def test_header_match_is_case_and_separator_blind(genomics, header):
    assert read(genomics, [f"{header}\tn", "1234567\t12"])[1] == "<IDCOL>\t12"


def test_number_kept_in_other_columns(genomics):
    got = read(genomics, ["fragment_count\tmean\tsd\tmrn", "7654321\t12.5\t1e-05\t1",
                          "1,234,567\t-0.5\t3%\t2"])
    assert got[1:] == ["7654321\t12.5\t1e-05\t<IDCOL>", "1,234,567\t-0.5\t3%\t<IDCOL>"]


def test_non_number_cell_gets_positions(genomics):
    got = read(genomics, ["locus\tn\tmrn", "chr1:1234567\t3\t1", "near 7654321\t4\t2"])
    assert got[1:] == ["<LOCUS>\t3\t<IDCOL>", "near <NUM>\t4\t<IDCOL>"]


def test_identifier_rules_on_every_cell(msk):
    got = read(msk, ["note\tsample_id\tn", "P-9990001-T01-IM6\tP-9990002-T01-IM6\t1",
                     "ok\tP-9990001 x\t2"])
    assert got[1:] == ["<SAMPLEID>\t<SAMPLEID>\t1", "ok\t<IDCOL>\t2"]


def test_headerless_output_is_text_mode(genomics):
    lines = ["1234567\t7654321", "sample_id\tn", "7654321\t3"]
    assert read(genomics, lines) == text_mode(genomics, lines)
    assert "1234567" not in "".join(read(genomics, lines))


def test_line_before_header_means_text_mode(genomics):
    lines = ["warning: x", "sample_id\tcount", "1234567\t7654321"]
    assert read(genomics, lines) == text_mode(genomics, lines)


def test_an_empty_line_ends_column_mode(genomics):
    # one table per output: after an empty line every line is text, also a second header
    lines = ["sample_id\tn", "1234567\t7654321", "", "n\tmrn", "7654321\t1234567"]
    got = read(genomics, lines)
    assert got[:2] == ["sample_id\tn", "<IDCOL>\t7654321"]
    assert got[2:] == text_mode(genomics, lines[2:])


def test_misfit_row_is_text_mode(genomics):
    # the first misfit ends column mode for the rest of the output
    lines = ["sample_id\tn", "1234567\t7654321\t5", "1234567", "1234567\t7654321"]
    got = read(genomics, lines)
    assert got[1:] == text_mode(genomics, lines[1:])


def test_quoted_row_is_text_mode(genomics):
    lines = ["name,count", '"Doe, J",1234567']
    assert read(genomics, lines)[1] == genomics.clean(lines[1])
    assert "1234567" not in read(genomics, lines)[1]


def test_csv_comma_delimiter(genomics):
    assert read(genomics, ["sample_id,count", "1234567,7654321"])[1] == "<IDCOL>,7654321"


def test_entry_with_delimiter_falls_back(genomics):
    genomics.entries = inventory.matcher(["Doe, Jane"])
    # the rows have the header's field count until the entry name is masked
    got = read(genomics, ["name,note,count", "Doe, Jane,7654321", "x,Doe, Jane"])
    joined = "\n".join(got)
    assert "Doe" not in joined and "Jane" not in joined, got
    assert got[1:] == text_mode(genomics, ["Doe, Jane,7654321", "x,Doe, Jane"])


def test_protected_path_cell_falls_back():
    root = sanitize.SELFTEST_ROOT
    san = Sanitizer.from_config(config.Config(roots=[root]))
    row = f"{root}/Doe, Jane,7654321"
    got = read(san, ["file,note,count", row])
    assert "Doe" not in got[1] and "Jane" not in got[1] and "7654321" not in got[1], got
    assert got[1] == san.clean(row)


def test_header_with_identifier_is_not_a_header(msk):
    lines = ["gene\tP-9990001-T01-IM6", "TP53\t1234567"]
    assert read(msk, lines) == text_mode(msk, lines)


def test_fullwidth_comma_is_split_after_normalize(genomics):
    got = read(genomics, ["sample_id,n", "1234567\uff0c12"])
    assert "1234567" not in got[1] and got[1] == "<IDCOL>,12"


@pytest.mark.parametrize("row", ["\\x31234567\t12", "%31234567\t12", "a\\t1234567\t12"])
def test_escaped_row_is_text_mode(genomics, row):
    assert read(genomics, ["note\tn", row])[1] == genomics.clean(row)


def test_reset_after_too_long_line(genomics):
    cols = sanitize.Columns(genomics, [])
    assert cols.line("sample_id\tn") == "sample_id\tn"
    cols.reset()
    assert cols.line("1234567\t7654321") == genomics.clean("1234567\t7654321")
    assert cols.line("") == ""
    assert cols.line("sample_id\tn") == "sample_id\tn"
    assert cols.line("1234567\t7654321") == genomics.clean("1234567\t7654321")


def test_empty_tsv_row_does_not_reread_the_header(genomics):
    got = read(genomics, ["sample_id\tnote", "1234567\tok", "\t", "FAKE-PT-0001\tok",
                          "7654321\tok"])
    joined = "\n".join(got)
    assert "1234567" not in joined and "7654321" not in joined, got
    assert got[2] == "\t"


@pytest.mark.parametrize("first", ["FAKE-PT-0001\tok", "abc123\tok", "P-9990001-T01-IM6\tok"])
def test_data_first_line_is_not_a_header(msk, first):
    got = read(msk, [first, "7654321\tok"])
    assert "7654321" not in got[1], got
    assert got == text_mode(msk, [first, "7654321\tok"])


@pytest.mark.parametrize("lines", [
    ["gene,depth", "TP53,12", "depth,mrn", "12,9990001"],
    ["score\tn", "1\t2", "sample\tpatient_id", "x\t9990001"],
    ["a\tb\tc", "1\t2\t3", "sample_id,gene,n", "9990001\tx\t9990002"],
])
def test_second_header_without_empty_line_ends_the_table(genomics, lines):
    # `cat a.csv b.csv`: the second header is not a row of the first table
    got = read(genomics, lines)
    assert "9990001" not in got[3], got
    assert got[2:] == text_mode(genomics, lines[2:])


def test_row_without_a_number_ends_column_mode(genomics):
    lines = ["gene,n", "TP53,BRCA1", "x,9990001", "", "mrn,n", "9990002,4"]
    got = read(genomics, lines)
    assert got[1:] == text_mode(genomics, lines[1:])


def test_empty_lines_before_the_header(genomics):
    assert read(genomics, ["", "sample_id,n", "9990002,4"]) == ["", "sample_id,n", "<IDCOL>,4"]


@pytest.mark.parametrize("lines", [
    ["depth,mrn", "12,9990002", '"mrn","depth"', "9990001,12"],  # R's quoted header
    ["gene,depth,n", "TP53,12,3", ",sample,mrn", "0,x,9990001"],  # a pandas index header
    ["gene,depth", "TP53,12", "mrn_v100,depth", "9990001,12"],  # a 3-digit run
    ["gene,depth", "TP53,12", "mrn:id,depth", "9990001,12"],  # a colon
    ["gene,n", "TP53,1", "", "yes,no", "9990001,1"],  # a header after an empty line
])
def test_a_second_table_is_text(genomics, lines):
    # `cat a.csv b.csv`: one table per output; a line that does not fit, a row with no number
    # and an empty line end column mode for the rest of the output
    got = read(genomics, lines)
    assert "9990001" not in got[-1], got
    assert got[2:] == text_mode(genomics, lines[2:])


@pytest.mark.parametrize("lines", [
    ["Results, see below", "9990001,5"],
    ["Cohort summary, generated by tool, v2", "mrn,2023,2024", "9990001,5,7"],
    ["gene,depth", "TP53,9990001"],
])
def test_a_header_must_name_an_id_column(genomics, lines):
    # prose with commas, or a table with no identifier column: the whole output is text
    got = read(genomics, lines)
    assert got == text_mode(genomics, lines)
    assert "9990001" not in "\n".join(got)


@pytest.mark.parametrize("header", ["caseno", "ptno", "patno", "labno", "empi", "fin", "csn",
                                    "participant", "individual_id", "proband", "person",
                                    "collection_date", "date"])
def test_more_id_globs(genomics, header):
    assert read(genomics, [f"{header}\tn", "1234567\t5"])[1] == "<IDCOL>\t5"


def test_words_as_the_first_line_are_a_header(genomics):
    # documented: a first row of words that names an identifier column is read as a header
    assert read(genomics, ["NA,NA", "9990002,4"])[1] == "<NUM>,4"
    assert read(genomics, ["NA,id", "9990002,4"])[1] == "9990002,<IDCOL>"


def test_bom_header(genomics):
    assert read(genomics, ["\ufeffsample_id\tn", "1234567\t5"]) == ["sample_id\tn", "<IDCOL>\t5"]


def test_chrom_pos_cells_are_kept(genomics):
    # documented limit (R6): positions rules that span cells do not match cell by cell
    assert read(genomics, ["chrom\tpos\tmrn", "chr1\t1234567\t1"])[1] == "chr1\t1234567\t<IDCOL>"
    assert genomics.clean("chr1\t1234567") == "<LOCUS>"


@pytest.mark.parametrize("header", ["pt", "pt_no", "subj", "ids", "identifier",
                                    "medical_record_number", "record", "chart_no", "encounter",
                                    "visit", "ssn", "phone", "zip", "id", "case", "dob",
                                    "birth_date", "specimen", "accession", "donor", "MedRecNo",
                                    "PatNum", "Acct", "acct_nbr", "rec_key", "visitno"])
def test_builtin_globs_cover_common_headers(genomics, header):
    assert read(genomics, [f"{header}\tn", "1234567\t5"])[1] == "<IDCOL>\t5"


@pytest.mark.parametrize("header", ["gene", "mean", "count", "fragment_count", "depth", "note",
                                    "chrom", "pos", "locus", "gc", "HospNo", "kit", "tube"])
def test_other_headers_are_not_id_columns(genomics, header):
    # (also documented gaps: `HospNo`, `kit`, `tube`; they belong in id_columns)
    assert read(genomics, [f"{header}\tmrn", "1234567\t5"])[1] == "1234567\t<IDCOL>"


def test_comma_joined_digits_are_not_a_number(genomics):
    got = read(genomics, ["count\tn", "1234567,7654321\t5"])[1]
    assert "1234567" not in got and "7654321" not in got, got
    assert got == "<NUM>,<NUM>\t5"


def test_second_pass_misfit_is_withheld(genomics, monkeypatch):
    cols = sanitize.Columns(genomics, [])
    assert cols.line("sample_id\tn") == "sample_id\tn"
    real = cols._mask
    calls = []

    def eat_on_second(s):
        calls.append(s)
        out = real(s)
        return out.replace("\t", "", 1) if len(calls) == 2 else out

    monkeypatch.setattr(cols, "_mask", eat_on_second)
    assert cols.line("1234567\t7654321") == WITHHELD
    assert len(calls) == 2


def test_exception_in_a_row_is_withheld(genomics, monkeypatch):
    cols = sanitize.Columns(genomics, [])
    cols.line("sample_id\tn")

    def boom(s):
        raise RuntimeError("fault")

    monkeypatch.setattr(cols, "_mask", boom)
    assert cols.line("1234567\t7654321") == WITHHELD


def test_a_placeholder_like_id_cell_that_this_sanitizer_never_writes_is_masked(genomics):
    got = read(genomics, ["sample_id\tn", "<P9990001>\t1", "<NUM>\t2", " \t3"])
    assert got[1:] == ["<IDCOL>\t1", "<NUM>\t2", " \t3"]


def test_idcol_is_a_placeholder_word(tmp_path):
    p = tmp_path / "runs.tsv"
    p.write_text("1\t/x/idcol/FAKE-PT-0001.bam\n")
    san = Sanitizer.from_config(config.Config(), [str(p)])
    assert "idcol" not in {t.lower() for t in san.tokens}
    assert read(san, ["sample_id\tn", "1234567\t5"])[1] == "<IDCOL>\t5"


# --- idempotence and the property test ----------------------------------------------------------

PIECES = [  # from test_sanitize.py
    "P-9990001-T01-IM6", "C-ABC123-L001", "s_C_XYZ789_P1", "AB123456-T", "DonorFake-1", "x.bam",
    "slice.bam", "FAKE-PT-0001.fastq.gz", "A00123:45:HABCDEFXX:1:1101:12345:6789/1", "chr1:1234567",
    "7:100-200", "12,345,678", "98765", "1234", "\t", " ", "/data/fake/x", "/tmp/inputs/patient/a",
    "ZedRun_77", "alpha", "QQSAMP", "<NAME>", "<PROTECTED>", "<LOCUS>", "=", ",", ";", "(", ")",
    "1_1234_A_C", "m54012_190101_000000/12345/ccs", "name", "read", "locus", ".", "-", "_", ":", "/",
]
ID_HEADERS = ["sample_id", "MRN", "Patient ID", "#SubjectID", "Tumor_Sample_Barcode", "pt_no",
              "visit", "accession"]
OTHER_HEADERS = ["fragment_count", "mean", "locus", "note", "gene", "pos", "chrom", "depth"]
WORDS = ["NA", "TP53", "BRCA1", "ok", "yes", "no", "id", "accepted"]
WORD_IDS = {"id", "accepted"}  # identifier column names (`accepted`: acc*, a false positive)
SMALL = ["12", "12.5", "1e-05", "0", "-3", "7.25%", "1,234"]


@pytest.fixture()
def secret_san(tmp_path):
    cfg = config.Config(packs=["genomics", "msk"], names_from=[names_file(tmp_path)],
                        sanitize_patterns=[r"FAKE-PT-\d{4} => <SUBJECT>"])
    san = Sanitizer.from_config(cfg)
    san.entries = inventory.matcher(["Doe, Jane", "Zorro Quux"])
    return san


def _table(rng, counter):
    """Lines and, for each line, (secrets that may be shown, secrets that must not be)."""
    lines, allowed, banned = [], [], []

    def mrn():
        counter[0] += 1
        return str(9000000 + counter[0])  # unique 7-digit made-up record numbers

    def fake():
        counter[0] += 1
        return f"FAKE-PT-{counter[0] % 10000:04d}"

    # the model of what the docs promise, from what the generator knows it wrote (not from the
    # reader's header test): one table per output. Its header is the first non-empty line, when
    # it names an identifier column (a header, or a row of words with `id` or `accepted`);
    # from then on every line is a row that fits (the header's field count, no delimiter,
    # quote or escape inside a cell, and a number cell), or it ends the table for the rest of
    # the output: an empty line, another header, a misfit. After that every line is text:
    # nothing is allowed. Rows always take the width and delimiter of the latest header-like
    # line, whatever the model's state, so a reader that goes back into column mode is caught.
    state, is_id = "start", []
    last = None  # (width, delimiter) of the latest header-like line
    for _ in range(rng.randint(1, 14)):
        kind = rng.choice(["header", "row", "row", "row", "row", "row", "blank", "noise",
                           "quoted", "empty", "wide", "words", "badheader", "prose"])
        ok_line, bad = [], []
        fits = False
        if kind == "blank":
            line = ""
        elif kind == "header":
            d = rng.choice(["\t", ","])
            names = rng.sample(ID_HEADERS + OTHER_HEADERS, rng.randint(2, 5))
            line = d.join(names)
            last = (len(names), d)
            if state == "start" and any(n in ID_HEADERS for n in names):
                state, is_id = "table", [n in ID_HEADERS for n in names]
                fits = True
        elif kind == "words":
            width, d = last if last else (rng.randint(2, 4), rng.choice(["\t", ","]))
            words = [rng.choice(WORDS) for _ in range(width)]
            line = d.join(words)
            last = (width, d)
            if state == "start" and any(w in WORD_IDS for w in words):
                state, is_id = "table", [w in WORD_IDS for w in words]
                fits = True
        elif kind == "badheader":
            d = rng.choice(["\t", ","])
            fields = rng.choice([['"mrn"', '"depth"'], ["", "gene", "mrn"],
                                 ["mrn_v100", "depth"], ["mrn:id", "depth"]])
            line = d.join(fields)
            last = (len(fields), d)
        elif kind == "prose":
            line = rng.choice(["Results, see below", "Cohort summary, generated by tool, v2"])
            last = (line.count(",") + 1, ",")
        elif kind == "noise":
            s = mrn()
            bad.append(s)
            line = rng.choice([f"warning: record {s} skipped", f"{fake()} done {s}",
                               "progress 10%"])
        elif kind == "quoted":
            s = mrn()
            bad.append(s)
            line = f'"Doe, J",{s}'
        elif kind == "empty":
            line = "\t" if rng.random() < 0.5 else "   "
        else:
            width, d = last if last else (rng.randint(2, 4), rng.choice(["\t", ","]))
            if kind == "wide":
                width += rng.choice([-1, 1])
            cells, plain, number = [], [], False
            for _ in range(max(1, width)):
                c = rng.random()
                if c < 0.4:
                    s = mrn()
                    cell, p, number = s, s, True
                elif c < 0.55:
                    cell, p, number = rng.choice(SMALL), None, True
                elif c < 0.65:
                    s = mrn()
                    bad.append(s)
                    cell, p = f"id {s} x", None
                elif c < 0.75:
                    f = fake()
                    bad.append(f)
                    cell, p = f, None
                elif c < 0.8:
                    bad.extend(["Doe", "Jane", "Zorro", "Quux"])
                    cell, p = rng.choice(["Doe, Jane", "Zorro Quux"]), None
                else:  # never a plain number: it starts with a letter
                    cell = "t" + "".join(rng.choice(PIECES) for _ in range(rng.randint(1, 4)))
                    p = None
                cells.append(cell)
                plain.append(p)
            line = d.join(cells)
            fits = (state == "table" and len(cells) == len(is_id) and number and
                    not any(d in c for c in cells) and '"' not in line and "\\" not in line
                    and not re.search(r"%[0-9A-Fa-f]{2}", line))
            for i, p in enumerate(plain):
                if p is None:
                    continue
                if fits and not is_id[i]:
                    ok_line.append(p)
                else:
                    bad.append(p)
        if not fits and not (state == "start" and kind == "blank"):
            state = "none"
        lines.append(line)
        allowed.append(ok_line)
        banned.append(bad)
    return lines, allowed, banned


def _shown(word, text):
    if word.isdigit():
        return re.search(rf"(?<![0-9]){word}(?![0-9])", text) is not None
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(word)}(?![A-Za-z0-9])", text, re.I) is not None


def test_property_never_shows_what_text_mode_masks(secret_san):
    """The oracle does not use text mode: it knows each planted secret and where it put it. A
    secret is shown only as a whole plain-number cell of a non-ID column in a row made
    well-formed under a real header."""
    rng = random.Random(20261119)
    counter = [0]
    kept = 0
    for _ in range(500):
        lines, allowed, banned = _table(rng, counter)
        cols = sanitize.Columns(secret_san, [])
        out = [cols.line(l) for l in lines]
        for i, words in enumerate(banned):
            for w in words:
                assert not _shown(w, out[i]), (w, lines, out)
        kept += sum(_shown(w, out[i]) for i, ws in enumerate(allowed) for w in ws)
    assert kept > 10  # the test makes well-formed rows, and their numbers pass


def test_second_pass_is_idempotent(secret_san):
    rng = random.Random(20261120)
    counter = [0]
    for _ in range(300):
        lines, _a, _b = _table(rng, counter)
        cols = sanitize.Columns(secret_san, [])
        for l in lines:
            state = (cols.state, cols.delim, cols.width, list(cols.is_id))
            rows = cols.rows
            out = cols.line(l)
            if cols.rows == rows:  # not read by column (text mode, a header, a blank line)
                continue
            again = sanitize.Columns(secret_san, [])
            again.state, again.delim, again.width, again.is_id = state
            assert again.line(out) == out, (l, out)


# --- config: [sanitize] id_columns ----------------------------------------------------------------

def load(tmp_path, user, repo=None):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    cfg = tmp_path / "cfg.toml"
    cfg.write_text(user)
    rd = tmp_path / "repo"
    rd.mkdir(exist_ok=True)
    if repo is not None:
        (rd / ".phiward.toml").write_text(repo)
    return config.load(str(rd), env={"HOME": str(home), "PHIWARD_CONFIG": str(cfg),
                                     "PATH": os.environ.get("PATH", "")})


def test_user_id_column_with_space_matches(tmp_path, genomics):
    cfg = load(tmp_path, '[sanitize]\nid_columns = ["Lab Code", "Visit-Code"]\n')
    assert not cfg.problem, cfg.problem
    assert cfg.sanitize_id_columns == ["lab_code", "visit_code"]
    got = read(genomics, ["Lab Code\tvisit.code\tn", "1234567\t7654321\t5"],
               cfg.sanitize_id_columns)
    assert got[1] == "<IDCOL>\t<IDCOL>\t5"


@pytest.mark.parametrize("value", ['["a/b"]', '["a\\"b"]', "[12]", '["' + "x" * 65 + '"]',
                                   '["#"]', '[" "]', '"lab"'])
def test_id_columns_bad_value_is_a_problem(tmp_path, value):
    cfg = load(tmp_path, f"[sanitize]\nid_columns = {value}\n")
    assert cfg.problem


def test_id_columns_is_user_only(tmp_path):
    cfg = load(tmp_path, "", '[sanitize]\nid_columns = ["lab_code"]\n')
    assert not cfg.problem
    assert cfg.sanitize_id_columns == []
    assert "sanitize.id_columns" in cfg.ignored


def test_id_columns_add_to_the_built_in_list(tmp_path, genomics):
    cfg = load(tmp_path, '[sanitize]\nid_columns = ["lab_code"]\n')
    got = read(genomics, ["lab_code\tsample_id\tn", "1234567\t7654321\t5"],
               cfg.sanitize_id_columns)
    assert got[1] == "<IDCOL>\t<IDCOL>\t5"


# --- the gateway ----------------------------------------------------------------------------------

def user_cfg(extra):
    p = Path(os.environ["PHIWARD_CONFIG"])
    p.write_text(p.read_text() + extra)


NO_HEADER = "[--table: no header line was found; the output was masked as text]"


def go(tree, lines, table=True):
    code = "import sys\nsys.stdout.write(" + repr("".join(l + "\n" for l in lines)) + ")"
    out = io.StringIO()
    argv = (["--table"] if table else []) + ["--", PY, "-c", code]
    rc = run.execute(argv, str(tree / "repo"), dict(os.environ), out)
    return rc, out.getvalue()


@needs_confine
def test_run_table_masks_id_column(tree):
    user_cfg("[sanitize]\ntable = true\n")
    rc, text = go(tree, ["sample_id\tfragment_count", "1234567\t7654321"])
    assert rc == 0, text
    assert "<IDCOL>\t7654321" in text.splitlines(), text
    assert "1234567" not in text and NO_HEADER not in text


@needs_confine
def test_run_table_state_is_per_request(tree):
    user_cfg("[sanitize]\ntable = true\n")
    rc, text = go(tree, ["sample_id\tn", "1234567\t7654321"])
    assert rc == 0 and "<IDCOL>\t7654321" in text, text
    rc, text = go(tree, ["1234567\t7654321"])
    assert rc == 0, text
    assert "<NUM>\t<NUM>" in text.splitlines() and NO_HEADER in text, text
    assert "1234567" not in text and "7654321" not in text


@needs_confine
def test_run_table_rows_differing_only_in_id_collapse(tree):
    user_cfg("[sanitize]\ntable = true\n")
    rc, text = go(tree, ["sample_id\tn", "1234567\t5", "7654321\t5", "9990001\t5", "end"])
    assert rc == 0, text
    assert "<IDCOL>\t5\n[2 more identical line(s)]\nend" in text, text


@needs_confine
def test_run_table_counts_idcol_in_the_note(tree):
    user_cfg("[sanitize]\ntable = true\n")
    rc, text = go(tree, ["sample_id\tn"] + [f"{9990001 + i}\t{i}" for i in range(25)])
    assert rc == 0, text
    assert "[placeholders in the lines shown: 25 <IDCOL>]" in text, text
    assert "no identifier placeholder" not in text


@needs_confine
def test_run_without_table_reads_no_columns(tree):
    user_cfg("[sanitize]\ntable = true\n")
    rc, text = go(tree, ["sample_id\tn", "1234567\t5"], table=False)
    assert rc == 0 and "<NUM>\t5" in text and "<IDCOL>" not in text and NO_HEADER not in text


@needs_confine
def test_remote_run_table_reads_columns(tree, monkeypatch):
    user_cfg('[remote]\nhosts = ["hpc-test"]\ncommands = ["wc"]\nroots = ["/data/protected"]\n'
             'use_shared_connection = false\n[sanitize]\ntable = true\n')
    fake = tree / "pub" / "fake-ssh"
    fake.parent.mkdir(exist_ok=True)
    fake.write_text("#!/bin/sh\ncase \" $* \" in *\" -G \"*) echo hostname hpc-test; exit 0;; "
                    "*phiward-names*) echo phiward-names; echo phiward-end; exit 0;; esac\n"
                    "printf 'sample_id\\tn\\n1234567\\t7654321\\n'\n")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(copying, "system_program", lambda name: str(fake))
    out = io.StringIO()
    code = run.execute(["--remote", "hpc-test", "--table", "--", "wc", "-l", "x"],
                       str(tree / "repo"), dict(os.environ), out)
    text = out.getvalue()
    assert code == 0, text
    assert "<IDCOL>\t7654321" in text.splitlines() and "1234567" not in text, text


def test_copy_never_reads_columns():
    tree = ast.parse((SRC / "phiward" / "copying.py").read_text())
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and getattr(n.func, "attr", "") == "run_confined"]
    assert calls
    for c in calls:
        assert len(c.args) <= 6 and not any(k.arg == "table" for k in c.keywords)


def test_run_help_says_what_table_does():
    words = " ".join(run.HELP.split())
    assert "cells under an identifier header are masked whole" in words
    assert "other lines are masked as text" in words


# --- text mode: a cell under a clinical header --------------------------------------------------

def as_text(san, text):
    """`text` as the gateway shows it without `--table`."""
    out = io.StringIO()
    sanitize.filter_stream(san, io.BytesIO(text.encode()), out)
    return out.getvalue()


CLINICAL_TABLES = [  # (as printed, as shown)
    ("mrn,assay,vaf\n999-00012,IM6,0.31\n", "mrn,assay,vaf\n<NUM>,IM6,0.31\n"),
    ("assay\tlast_name\tvaf\nIM6\tExample\t0.31\n", "assay\tlast_name\tvaf\nIM6\t<NAME>\t0.31\n"),
    ("Patient Name,DOB\nJane Example,1950-01-02\n", "Patient Name,DOB\n<NAME>,<DATE>\n"),
    ("phone,n\n2125550143,2\n", "phone,n\n<NUM>,2\n"),
    # short headers of names: `first` and `last` when both are there
    ("id,first,last,n\n7,Jane,Example,2\n", "id,first,last,n\n7,<NAME>,<NAME>,2\n"),
    ("   first       last  n\n0   Jane    Example  2\n1   Omar  Sampleton  1\n",
     "   first       last  n\n0   <NAME>    <NAME>  2\n1   <NAME>  <NAME>  1\n"),
    ("fname\tn\nJane\t2\nreports/a.pdf\t3\n", "fname\tn\n<NAME>\t2\nreports/a.pdf\t3\n"),
    ("first,n\nExample,2\n", "first,n\nExample,2\n"),
    # as `df.to_csv()` writes it: a first column with no header, and a cell with a comma in quotes
    (',patient_name,n\n0,"Example, Jane",2\n', ',patient_name,n\n0,"<NAME>",2\n'),
    # as pandas prints it: an index before the first column, cells apart by two spaces or more
    ("    patient_name         dob   vaf\n0   Jane Example  1950-01-02  0.31\n",
     "    patient_name         dob   vaf\n0   <NAME>  <DATE>  0.31\n"),
    # as psql prints it, and as Markdown
    (" patient_name | n\n--------------+---\n Jane Example | 2\n",
     " patient_name | n\n--------------+---\n <NAME> | 2\n"),
    ("| last_name | n |\n|---|---|\n| Example | 2 |\n", "| last_name | n |\n|---|---|\n| <NAME> | 2 |\n"),
    # a line that does not fit the header does not end the table; a cell another rule masks in
    # part; a rule that takes a delimiter in
    ("last_name,n\n# a note\nExample,2\n", "last_name,n\n# a note\n<NAME>,2\n"),
    ("patient_name,n\nJane Example 9990001,2\n", "patient_name,n\n<NAME> <NUM>,2\n"),
    ("chrom\tpos\tlast_name\n7\t55249071\tExample\n", "chrom\tpos\tlast_name\n<LOCUS>\t<NAME>\n"),
    # pandas with a column of dates: one space before it
    ("        mrn    patient_name        dob  n\n0  99900012    Jane Example 1950-01-02  3\n"
     "1  99900013  Omar Sampleton 1951-02-03  4\n",
     "        mrn    patient_name        dob  n\n0  <NUM>    <NAME> <DATE>  3\n"
     "1  <NUM>  <NAME> <DATE>  4\n"),
    ("        mrn date_of_birth\n0  99900012    1950-01-02\n", "        mrn date_of_birth\n0  <NUM>    <DATE>\n"),
    # pandas over 20 columns, and over the width of a terminal
    ("     patient_name         dob  ...  gene_23\n0    Jane Example  1950-01-02  ...       23\n",
     "     patient_name         dob  ...  gene_23\n0    <NAME>  <DATE>  ...       23\n"),
    ("     patient_name         dob  \\\n0    Jane Example  1950-01-02   \n",
     "     patient_name         dob  \\\n0    <NAME>  <DATE>   \n"),
    # R: a data frame, `write.table` (quoted, no header over the row names), a tibble
    ("    patient_name        dob n\n1   Jane Example 1950-01-02 3\n2 Omar Sampleton 1951-02-03 4\n",
     "    patient_name        dob n\n1   <NAME> <DATE> 3\n2 <NAME> <DATE> 4\n"),
    ('"n"\t"patient_name"\t"dob"\n"1"\t3\t"Jane Example"\t"1950-01-02"\n',
     '"n"\t"patient_name"\t"dob"\n"1"\t3\t"<NAME>"\t"<DATE>"\n'),
    ("  patient_name   dob            n\n  <chr>          <date>     <dbl>\n"
     "1 Jane Example   1950-01-02     3\n2 Omar Sampleton 1951-02-03     4\n",
     "  patient_name   dob            n\n  <chr>          <date>     <dbl>\n"
     "1 <NAME>   <DATE>     3\n2 <NAME> <DATE>     4\n"),
    # polars and `sqlite3 -box`
    ("│ n   ┆ patient_name ┆ dob        │\n│ i64 ┆ str          ┆ str        │\n"
     "│ 3   ┆ Jane Example ┆ 1950-01-02 │\n",
     "│ n   ┆ patient_name ┆ dob        │\n│ i64 ┆ str          ┆ str        │\n"
     "│ 3   ┆ <NAME> ┆ <DATE> │\n"),
    ("Age?\tPatient Name\tDOB #\n70\tJane Example\t1950-01-02\n",
     "Age?\tPatient Name\tDOB #\n70\t<NAME>\t<DATE>\n"),
    # one record, a line for each column: `df.iloc[0]`, psql's `\\x`, Markdown
    ("mrn                    99900012\npatient_name       Jane Example\ndob                  1950-01-02\n",
     "mrn                    <NUM>\npatient_name       <NAME>\ndob                  <DATE>\n"),
    ("patient_name | Jane Example\ndob          | 1950-01-02\n", "patient_name | <NAME>\ndob          | <DATE>\n"),
    ("| Patient | Jane Example |\n|---|---|\n| DOB | 1950-01-02 |\n",
     "| Patient | <NAME> |\n|---|---|\n| DOB | <DATE> |\n"),
    # a row of words with a label among them is a row, also where no table is open for its width
    ("site\tlast_name\tfirst_name\tstatus\nNY\tExample\tJane\tDeceased\nLA\tSampleton\tOmar\tAlive\n",
     "site\tlast_name\tfirst_name\tstatus\nNY\t<NAME>\t<NAME>\tDeceased\nLA\t<NAME>\t<NAME>\tAlive\n"),
    ("last_name,n\nExample,2\ndob,n\n1950-01-02,3\nlast_name,n\n",
     "last_name,n\n<NAME>,2\ndob,n\n<DATE>,3\nlast_name,n\n"),
    # a cell that another rule masks too, beside other clinical columns
    ("        mrn  patient_name         dob visit_date       phone  n\n"
     "0  99900012  Jane Example  1950-01-02 2024-01-02  2125550143  3\n",
     "        mrn  patient_name         dob visit_date       phone  n\n"
     "0  <NUM>  <NAME>  <DATE> <DATE>  <NUM>  3\n"),
    ("mrn      99900012\ndob    1950-01-02\n", "mrn      <MRNID>\ndob    <DATE>\n"),
    ("DOB\t1950-01-02\n", "DOB\t<DATE>\n"),
    # the value again in the row, in a file name
    ("last_name\tfile\nExample\treports/Example_1.pdf\n", "last_name\tfile\n<NAME>\treports/<NAME>_1.pdf\n"),
    # pandas with `index=False`, a last cell that is empty, sqlite3 with a NULL
    ("patient_name        dob  n\n    Jane Doe 1950-01-02  3\n    Omar Roe 1951-02-03  4\n",
     "patient_name        dob  n\n    <NAME> <DATE>  3\n    <NAME> <DATE>  4\n"),
    ("  n patient_name        dob comment\n0 3 Jane Example 1950-01-02        \n"
     "1 4     Omar Zoe 1951-02-03      ok\n",
     "  n patient_name        dob comment\n0 3 <NAME> <DATE>        \n1 4     <NAME> <DATE>      ok\n"),
    ("mrn       patient_name  dob         n\n--------  ------------  ----------  -\n"
     "99900012                1950-01-02  3\n99912345  Omar Example              4\n",
     "mrn       patient_name  dob         n\n--------  ------------  ----------  -\n"
     "<NUM>                <DATE>  3\n<NUM>  <NAME>              4\n"),
    # after a merge, and a column that a CSV holds twice
    ("  gene_x dob_x      dob_y last_name.1\n0   TP53   n/a 1950-01-02     Example\n",
     "  gene_x dob_x      dob_y last_name.1\n0   TP53   n/a <DATE>     <NAME>\n"),
    ("mrn_x,gene_y,patient_name_y\n12345,TP53,Jane Example\n", "mrn_x,gene_y,patient_name_y\n<NUM>,TP53,<NAME>\n"),
    # pandas: a named index (`groupby`, `value_counts`), and `df.T`
    ("patient_name\nJane Example      2\nOmar Sampleton    1\nName: n, dtype: int64\n",
     "patient_name\n<NAME>      2\n<NAME>    1\nName: n, dtype: int64\n"),
    ("                         0               1\npatient_name  Jane Example  Omar Sampleton\n"
     "dob             1950-01-02      1951-02-03\n",
     "                         0               1\npatient_name  <NAME>  <NAME>\n"
     "dob             <DATE>      <DATE>\n"),
    # headers of two words one space apart, also where a part of one is a label itself
    ("  Patient MRN    Patient Name Date of Birth\n0    99900012    Jane Example    1950-01-02\n"
     "1    99912345  Omar Sampleton    1951-02-03\n",
     "  Patient MRN    Patient Name Date of Birth\n0    <NUM>    <NAME>    <DATE>\n"
     "1    <NUM>  <NAME>    <DATE>\n"),
    ("  gene First Name  Last Name\n0 TP53       Jane    Example\n1 EGFR       Omar  Sampleton\n",
     "  gene First Name  Last Name\n0 TP53       <NAME>    <NAME>\n1 EGFR       <NAME>  <NAME>\n"),
    # the names of an index stand below the header, and both count
    ("            patient_name        dob  n\nmrn                                   \n"
     "99900012    Jane Example 1950-01-02  3\n99912345  Omar Sampleton 1951-02-03  4\n",
     "            patient_name        dob  n\nmrn                                   \n"
     "<NUM>    <NAME> <DATE>  3\n<NUM>  <NAME> <DATE>  4\n"),
    ("                        n\nlast_name first_name   \nExample   Jane        2\nSampleton Omar        1\n",
     "                        n\nlast_name first_name   \n<NAME>   <NAME>        2\n<NAME> <NAME>        1\n"),
    # every header a label (`index=False`); one column alone
    ("first_name last_name        dob\n      Jane   Example 1950-01-02\n      Omar Sampleton 1951-02-03\n",
     "first_name last_name        dob\n      <NAME>   <NAME> <DATE>\n      <NAME> <NAME> <DATE>\n"),
    ("last_name\nExample\nSampleton\n", "last_name\n<NAME>\n<NAME>\n"),
    # a row shorter than its header: the spaces, or the tabs, at its end are cut
    ("        mrn  last_name        dob comment\n0  99900012    Example 1950-01-02\n"
     "1  99912345  Sampleton 1951-02-03      ok\n",
     "        mrn  last_name        dob comment\n0  <NUM>    <NAME> <DATE>\n"
     "1  <NUM>  <NAME> <DATE>      ok\n"),
    ("last_name\tdob\tnote\nExample\t1950-01-02\n", "last_name\tdob\tnote\n<NAME>\t<DATE>\n"),
    # `df.T` of a wide frame
    ("                       0   ...               3\nmrn             99900012   ...        99912345\n"
     "last_name        Example   ...       Sampleton\n",
     "                       0   ...               3\nmrn             <MRNID>   ...        <NUM>\n"
     "last_name        <NAME>   ...       <NAME>\n"),
    # a column set left whose cells are wider than its header, beside one set right
    ("surname       n  dob\nLi         4567  1950-01-02\nTesterson     3  1951-02-03\n",
     "surname       n  dob\n<NAME>         4567  <DATE>\n<NAME>     3  <DATE>\n"),
    # as a notebook file keeps it, and with what `cat -n`, `grep` over two files and `git diff` write before it
    ('   "        mrn  last_name        dob\\n",\n   "0  99900012    Example 1950-01-02\\n",\n',
     '   "        mrn  last_name        dob\\n",\n   "0  <NUM>    <NAME> <DATE>\\n",\n'),
    ("     1\tlast_name\tn\n     2\tExample\t3\n", "     1\tlast_name\tn\n     2\t<NAME>\t3\n"),
    ("     1\tlast_name,n\n     2\tExample,3\n", "     1\tlast_name,n\n     2\t<NAME>,3\n"),
    ("a/v.csv:last_name,n\na/v.csv:Example,3\n", "a/v.csv:last_name,n\na/v.csv:<NAME>,3\n"),
    ('+patient_name,n\n+"Example, Jane",3\n', '+patient_name,n\n+"<NAME>",3\n'),
    # as `grep -n`, `grep -rn` and the Grep tool print a table
    ("1:last_name,n\n2:Example,3\n3-Sampleton,4\n", "1:last_name,n\n2:<NAME>,3\n3-<NAME>,4\n"),
    ("a/v.csv:1:last_name,dob\na/v.csv:2:Example,1950-01-02\na/v.csv-3-Sampleton,1951-02-03\n",
     "a/v.csv:1:last_name,dob\na/v.csv:2:<NAME>,<DATE>\na/v.csv-3-<NAME>,<DATE>\n"),
    ("dob,n\n1950-01-02,3\n", "dob,n\n<DATE>,3\n"),  # no line number is taken from a date
    # nor is a file's name from a row that holds a time or a variant
    ("     1\tlast_name,seen,n\n     2\tExample,2024-01-02 10:30:00,3\n", "     1\tlast_name,seen,n\n     2\t<NAME>,2024-01-02 10:30:00,3\n"),
    ("> last_name\tvariant\n> Example\t7:55249071:T:G\n", "> last_name\tvariant\n> <NAME>\t<LOCUS>:T:G\n"),
    ("1:last_name,seen\n2-Example,2024-01-02 10:30:00\n", "1:last_name,seen\n2-<NAME>,2024-01-02 10:30:00\n"),
    ("     1\t   last_name                seen\n     2\t0    Example 2024-01-02 10:30:00\n",
     "     1\t   last_name                seen\n     2\t0    <NAME> 2024-01-02 10:30:00\n"),
    ("a, b.csv:1:last_name,n\na, b.csv:2:Example,3\n", "a, b.csv:1:last_name,n\na, b.csv:2:<NAME>,3\n"),
    # an age or a count beside a date, and one date twice, withhold nothing
    ("mrn\tage\tdob\n99900012\t70\t1950-01-02\n", "mrn\tage\tdob\n<NUM>\t70\t<DATE>\n"),
    ("gene\tn\tvisit_date\nEGFR\t12\t2024-01-02\n", "gene\tn\tvisit_date\nEGFR\t12\t<DATE>\n"),
    ("admission_date\tdischarge_date\n2024-01-02\t2024-01-02\n",
     "admission_date\tdischarge_date\n<DATE>\t<DATE>\n"),
]


WEB_TABLES = [  # as printed; the values that must go; the words that must stay
    # pandas (`df.to_html()`): each cell on a line of its own, the row number in a <th>
    ('<table border="1" class="dataframe">\n  <thead>\n    <tr style="text-align: right;">\n      <th></th>\n'
     "      <th>mrn</th>\n      <th>gene</th>\n      <th>patient_name</th>\n      <th>dob</th>\n    </tr>\n"
     "  </thead>\n  <tbody>\n    <tr>\n      <th>0</th>\n      <td>99900012</td>\n      <td>EGFR</td>\n"
     "      <td>Jane Example</td>\n      <td>1950-01-02</td>\n    </tr>\n  </tbody>\n</table>\n",
     ["99900012", "Jane", "Example", "1950"], ["EGFR", "<th>0</th>"]),
    # R's kable: a style and spaces around each cell
    ('<table>\n <thead>\n  <tr>\n   <th style="text-align:left;"> n </th>\n   <th style="text-align:left;"> last_name'
     ' </th>\n  </tr>\n </thead>\n<tbody>\n  <tr>\n   <td style="text-align:left;"> 12 </td>\n'
     '   <td style="text-align:left;"> Example </td>\n  </tr>\n</tbody>\n</table>\n', ["Example"], ["12"]),
    # all on one line, bold cells, and no <th>
    ("<table><tr><td><b>Last Name</b></td><td>Stage</td></tr><tr><td><b>Example</b></td><td>Late</td></tr></table>\n",
     ["Example"], ["Stage", "Late"]),
    # a named index (its names in a second row of <th>), whose cell spans two rows
    ("<table>\n<tr><th></th><th></th><th>dob</th></tr>\n<tr><th>patient_name</th><th>visit</th><th></th></tr>\n"
     '<tr><th rowspan="2" valign="top">Jane Example</th><th>First</th><td>1950-01-02</td></tr>\n'
     "<tr><th>Second</th><td>1950-01-03</td></tr>\n"
     "<tr><th>Omar Sampleton</th><th>Third</th><td>1951-02-03</td></tr>\n</table>\n",
     ["Jane", "Example", "Omar", "Sampleton", "1950", "1951"], ["First", "Second", "Third"]),
    # columns in two levels
    ('<table>\n<tr><th colspan="2">panel</th><th>person</th></tr>\n<tr><th>gene</th><th>n</th><th>last_name</th></tr>\n'
     "<tr><td>Kras</td><td>3</td><td>Example</td></tr>\n</table>\n", ["Example"], ["Kras"]),
    # a record: a label and its value in each row
    ("<table>\n<tr><th>patient_name</th><td>Jane Example</td></tr>\n<tr><td>DOB</td>\n<td>1950-01-02</td></tr>\n"
     "<tr><th>gene</th><td>Kras</td></tr>\n</table>\n", ["Jane", "Example", "1950"], ["Kras"]),
    # the next table has columns of its own
    ("<table><tr><th>last_name</th></tr><tr><td>Example</td></tr></table>\n"
     "<table><tr><th>gene</th></tr><tr><td>Kras</td></tr></table>\n", ["Example"], ["Kras"]),
    # polars writes the quotes of a text; two columns below one label
    ("<table><thead><tr><th>patient_name</th><th>gene</th></tr></thead>\n<tbody><tr><td>&quot;Jane Example&quot;</td>"
     "<td>&quot;Kras&quot;</td></tr></tbody></table>\n", ["Jane", "Example"], ["Kras"]),
    ('<table>\n<tr><th></th><th colspan="2" halign="left">dob</th></tr>\n<tr><th></th><th>min</th><th>max</th></tr>\n'
     "<tr><th>Kras</th><td>1950-01-02</td><td>1951-02-03</td></tr>\n</table>\n", ["1950", "1951"], ["Kras"]),
]


NAMES = ["mrn", "patient_name", "dob", "gene"]
TWO = [[99900012, "Jane Example", "1950-01-02", "TP53"], [99912345, "Omar Sampleton", "1951-02-03", "TP53"]]
LISTED = [  # a label and the values of its column beside it: as printed; the values that must go
    # R's `str()`, of a data frame, of factors and dates, of a tibble
    (" $ mrn         : int  99900012 99912345\n $ patient_name: chr  \"Jane Example\" \"Omar Sampleton\"\n"
     " $ dob         : chr  \"1950-01-02\" \"1951-02-03\" ...\n $ gene        : chr  \"EGFR\" \"TP53\"",
     ["99900012", "99912345", "Jane", "Omar", "1950", "1951"]),
    (" $ mrn         : int [1:2] 99900012 99912345\n $ patient_name: Factor w/ 2 levels \"Jane Example\",..: 1 2\n"
     " $ dob         : Date, format: \"1950-01-02\" \"1951-02-03\" ...", ["99900012", "99912345", "Jane", "1950", "1951"]),
    # `glimpse()` of dplyr and of polars
    ("$ mrn            <dbl> 99900012, 99912345\n$ `Patient Name` <chr> \"Jane Example\", \"Omar Sampleton\"\n"
     "$ dob            <date> 1950-01-02, 1951-02-03\n$ gene           <chr> \"EGFR\", \"TP53\"",
     ["99900012", "99912345", "Jane", "Omar", "1950", "1951"]),
    # R: a list, `dput()`
    ("$mrn\n[1] 99900012 99912345\n\n$patient_name\n[1] \"Jane Example\"   \"Omar Sampleton\"\n\n$gene\n[1] \"EGFR\"",
     ["99900012", "99912345", "Jane", "Omar"]),
    ("structure(list(mrn = c(99900012L, 99912345L), patient_name = c(\"Jane Example\", \n\"Omar Sampleton\"), "
     "dob = c(\"1950-01-02\", \n\"1951-02-03\"), gene = c(\"EGFR\", \"TP53\")), class = \"data.frame\")",
     ["99900012", "99912345", "Jane", "Omar", "1950", "1951"]),
    # pandas: `to_dict("list")`, `to_dict()`, `to_json()`, on one line and on many
    ("{'mrn': [99900012, 99912345], 'patient_name': ['Jane Example', 'Omar Sampleton'], "
     "'dob': [Timestamp('1950-01-02 00:00:00'), Timestamp('1951-02-03 00:00:00')], 'gene': ['EGFR', 'TP53']}",
     ["99900012", "99912345", "Jane", "Omar", "1950", "1951"]),
    ("{'mrn': {0: 99900012, 1: 99912345}, 'patient_name': {0: 'Jane Example', 1: 'Omar Sampleton'}, 'gene': {0: 'EGFR'}}",
     ["99900012", "99912345", "Jane", "Omar"]),
    ('{"mrn":{"0":99900012,"1":99912345},"patient_name":{"0":"Jane Example","1":"Omar Sampleton"},"gene":{"0":"EGFR"}}',
     ["99900012", "99912345", "Jane", "Omar"]),
    ('{\n  "mrn":{\n    "0":99900012,\n    "1":99912345\n  },\n  "last_name":{\n    "0":"Example",\n    "1":"Sampleton"\n  },\n'
     '  "gene":{\n    "0":"EGFR"\n  }\n}', ["99900012", "99912345", "Example", "Sampleton"]),
    ('{\n  "mrn": [\n    99900012,\n    99912345\n  ],\n  "last_name": [\n    "Example",\n    "Sampleton"\n  ],\n  "gene": [\n    "EGFR"\n  ]\n}',
     ["99900012", "99912345", "Example", "Sampleton"]),
    ("dob = [\n    '1950-01-02',\n    '1951-02-03']\ngene = ['EGFR']\nseen 1960-05-06", ["1950", "1951"]),
    # a table as lists: `to_json(orient="split")`, `to_dict("split")`, a database server's answer (its columns as names,
    # as objects, after the rows), the rows of `csv.reader`, a row on a line, one column
    *((text, ["99900012", "99912345", "Jane", "Omar", "1950", "1951"]) for text in (
        '{"columns":["mrn","patient_name","dob","gene"],"index":[0,1],"data":[[99900012,"Jane Example","1950-01-02","EGFR"],'
        '[99912345,"Omar Sampleton","1951-02-03",null]]}',
        "{'index': [0, 1], 'columns': ['mrn', 'patient_name', 'dob', 'gene'], 'data': [[99900012, 'Jane Example', "
        "Timestamp('1950-01-02 00:00:00'), 'EGFR'], [99912345, 'Omar Sampleton', datetime.date(1951, 2, 3), 'TP53']]}",
        '{"columns": [{"name": "mrn", "type": "text"}, {"name": "patient_name", "type": "text"}, {"name": "dob", "type": "date"}], '
        '"rows": [["99900012", "Jane \\"JJ\\" Example", "1950-01-02"], ["99912345", "Omar Sampleton", "1951-02-03"]]}',
        '{"rows": [[99900012, "Jane Example", "1950-01-02"], [99912345, "Omar Sampleton", "1951-02-03"]], "columns": ["mrn", "patient_name", "dob"]}',
        "[['mrn', 'patient_name', 'dob', 'gene'], ['99900012', 'Jane Example', '1950-01-02', 'EGFR'], ['99912345', 'Omar Sampleton', '1951-02-03', '']]",
        "cols = ('mrn', 'patient_name', 'dob')\nrows = [(99900012, 'Jane Example', datetime.date(1950, 1, 2)), (99912345, 'Omar Sampleton', None), (1, 'x', datetime.date(1951, 2, 3))]",
        '{\n  "columns": ["mrn", "patient_name", "dob", "gene"],\n  "rows": [\n    [99900012, "Jane Example", "1950-01-02", "EGFR"],\n'
        '    [99912345, "Omar Sampleton", "1951-02-03", "TP53"]\n  ]\n}')),
    ('{"columns": ["patient_name"], "rows": [["Jane Example"], ["Omar Sampleton"]]}', ["Jane", "Omar"]),
    *((text, ["99900012", "99912345", "Jane", "Omar", "1950", "1951"]) for text in (  # its names, its rows over more lines
        *(json.dumps({"index": [0, 1], "columns": c, "other": ["x"], "data": TWO}, indent=n, sort_keys=s) for n in (None, 4) for s in (False, True) for c in (
            NAMES, [{"type": "text", "name": c} for c in NAMES])),
        pprint.pformat({"columns": [*NAMES, "phone"], "data": [[*r, "(no number given)"] for r in TWO]}, width=60),
        f"INFO:root:cols {NAMES}\nINFO:root:0 {TWO[0]}\nINFO:root:1 {TWO[1]}",
        f"Index({NAMES}, dtype='object')\n[[99900012 'Jane Example' '1950-01-02' 'EGFR']\n [99912345 'Omar Sampleton' '1951-02-03' 'TP53']]",
        f"{NAMES}\n(Decimal('99900012'), 'Jane Example', datetime.date(1950, 1, 2), 'EGFR')\n[np.int64(99912345), 'Omar Sampleton', "
        "datetime.datetime(1951, 2, 3, 10, 0, tzinfo=datetime.timezone(datetime.timedelta(days=-1, seconds=68400))), 'TP53']",
        # numpy: with dates, rows over two lines, `...` for the columns in the middle, the names with no commas
        f"{NAMES}\n[[99900012 'Jane Example' Timestamp('1950-01-02 00:00:00') 'EGFR']\n [99912345 'Omar Sampleton' datetime.date(1951, 2, 3) 'TP53']]",
        "['sample_id' 'site' 'stage' 'histology' 'mrn' 'patient_name' 'dob'\n 'purity']\n[['s_0001-T' 'Memorial West' 'Stage IIIB' 'Adenocarcinoma, mixed'\n"
        "  99900012 'Jane Example' '1950-01-02' 0.4]\n ['s_0002-T' 'Memorial West' 'Stage IIIB' 'Adenocarcinoma, mixed'\n  99912345 'Omar Sampleton' '1951-02-03' 0.5]]",
        *(f"{n}\n[[{a} ... {b}]\n ...\n [{a.replace('99900012', '99912345').replace('Jane Example', 'Omar Sampleton').replace('1950-01-02', '1951-02-03')} ... {b}]]" for n, a, b in (
            ([*NAMES, *"abcef"], "99900012 'Jane Example' '1950-01-02'", "'z' 'w' 0.5"),)),
        "['gene', 'a', 'b', 'c', 'mrn', 'patient_name', 'dob']\n[['EGFR' 'x' 'y' ... 99900012 'Jane Example' '1950-01-02']\n ['TP53' 'x' 'y' ... 99912345 'Omar Sampleton' '1951-02-03']]",
        "[['mrn' 'patient_name' 'dob' 'gene']\n ['99900012' 'Jane Example' '1950-01-02' 'EGFR']\n ['99912345' 'Omar Sampleton' '1951-02-03' 'TP53']]",
        # a row in a log line, after a word with an apostrophe, after ` = `, after f"{rows[0]=}"
        *(f"{w}{NAMES}\n{w}{TWO[0]}\n{w}{TWO[1]}" for w in ("[2026-01-01 10:00:00] INFO ", "INFO [1234] (MainThread) row ", "Here's the row: ", "x = ", "df.values[0].tolist()=")),
        # `csv.reader` on a file that Excel wrote; `git diff` of a table in a JSON file
        "['\\ufeffmrn', 'patient_name', 'dob']\n['99900012', 'Jane Example', '1950-01-02']\n['99912345', 'Omar Sampleton', '1951-02-03']",
        "\n".join("+" + line for line in json.dumps({"columns": NAMES, "data": TWO}, indent=2).split("\n")),
        # numpy's and a database's types beside their labels: `dict(df.iloc[0])`; `print(c, df[c].unique())`
        "{'mrn': np.int64(99900012), 'patient_name': np.str_('Jane Example'), 'dob': np.datetime64('1950-01-02')}\n"
        "{'mrn': Decimal('99912345'), 'patient_name': array(['Omar Sampleton'], dtype=object), 'dob': datetime.date(1951, 2, 3)}",
        "mrn=np.int64(99900012)\nmrn [99900012 99912345]\npatient_name ['Jane Example' 'Omar Sampleton']\ndob ['1950-01-02', '1951-02-03']\ngene ['EGFR' 'TP53']",
        # a line, or two, for each column
        *("\n".join(how.format(c=c, v=v) for c, v in (("mrn", "[99900012, 99912345]"), ("patient_name", "{'Jane Example', 'Omar Sampleton'}"), (
            "dob", "[Timestamp('1950-01-02 00:00:00'), Timestamp('1951-02-03 00:00:00')]"), ("gene", "{'EGFR': 1, 'TP53': 1}"))) for how in (
                "{c} {v}", "{c} -> {v}", "  {c:<15} n=    2  e.g. {v}", "{c} (object): 2 values, {v}", "== {c} ==\n{v}", "{c} <StringArray>\n{v}\nLength: 2, dtype: str",
                "run.log:12:{c} -> {v}", "    12\t{c}\n    13\t{v}")),
        "RealDictRow([('patient_name', 'Jane Example'), ('mrn', 99900012), ('dob', datetime.date(1950, 1, 2))])\n"
        "OrderedDict([('patient_name', 'Omar Sampleton'), ('mrn', 99912345), ('dob', datetime.date(1951, 2, 3))])",
        # two tables with their names last; a cell that is a list, or an object
        '{"rows":[["Jane Example",3]],"columns":["patient_name","n"]}\n{"rows":[[99900012,"1950-01-02","Omar Sampleton"]],"columns":["mrn","dob","patient_name"]}',
        *(json.dumps({"columns": [*NAMES, None, 2024], "rows": [[*r, cell, 3] for r in TWO]}) for cell in (["a", "b"], {"a": 1}, [], "")))),
    # a row with a word such as `Deceased` is no header; `first` and `last` beside each other; pairs
    *((text, ["Jane", "Omar"]) for text in (
        '[["patient_name","gene","status"],["Jane Example","EGFR","Deceased"],["Omar Sampleton","TP53","Admitted"]]',
        '{"columns":["first","last","n"],"rows":[["Jane","Example",1],["Omar","Sampleton",2]]}',
        "[('patient_name', 'Jane Example'), ('gene', 'EGFR'), ('last_name', 'Omar')]")),
    ("{'dob': [datetime.date(1950, 1, 2), datetime.date(1951, 2, 3)], 'gene': ['EGFR']}", ["1950", "1951"]),
    # pyarrow
    ("mrn: string\nlast_name: string\n----\nmrn: [[\"99900012\",\"99912345\"]]\nlast_name: [[\"Example\",\"Sampleton\"]]\ngene: [[\"EGFR\"]]",
     ["99900012", "99912345", "Example", "Sampleton"]),
    # R's `read.csv()` writes `Last Name` as `Last.Name`, and `dput()` keeps such a name in backticks
    ("  Last.Name Date.of.Birth gene\n1   Example    1950-01-02 EGFR\n2 Sampleton    1951-02-03 TP53",
     ["Example", "Sampleton", "1950", "1951"]),
    ('list(`Last Name` = c("Example", "Sampleton"), gene = c("EGFR", "TP53"))', ["Example", "Sampleton"]),
    # R's `summary()`: the smallest and the largest value are a patient's
    ("      mrn                   patient_name      dob               gene          \n"
     " Min.   :99900012   Jane Example  :1     Min.   :1950-01-02   Length:3          \n"
     " Median :99900077   Omar Sampleton:1     Median :1951-02-03   Class :character  \n"
     " Max.   :99912345                        Max.   :1960-05-06                     ",
     ["99900012", "99900077", "99912345", "Jane", "Omar", "1950", "1951", "1960"]),
    (" n            last_name mrn_number      \n Min.   :1e+09 Example:1 Min.   :99900012  \n Median :2e+09           Median :99900077  ",
     ["Example", "99900012", "99900077"]),
    # R: set left, a matrix, a matrix on its side, row names of two words; with one column, with one record
    ("  Last.Name MRN     \n1 Example   99900012\n2 Sampleton 99912345", ["Example", "Sampleton", "99900012", "99912345"]),
    ("     DOB         \n[1,] \"1950-01-02\"\n[2,] \"1951-02-03\"", ["1950", "1951"]),
    ("             [,1]          \npatient_name \"Jane Example\"\nmrn          \"99900012\"    ", ["Jane", "99900012"]),
    ("          [,1]      [,2]       \nlast_name NA        \"Example\"  \nmrn       NA        \"99900012\" ", ["Example", "99900012"]),
    ("  mrn      patient_name   dob        gene\n1 99900012 Jane Example   1950-01-02 EGFR\n2 99912345 Omar Sampleton 1951-02-03 TP53",
     ["99900012", "99912345", "Jane", "Omar", "1950", "1951"]),
    ("     mrn        patient_name     dob          gene  \n[1,] \"99900012\" \"Jane Example\"   \"1950-01-02\" \"EGFR\"\n"
     "[2,] \"99912345\" \"Omar Sampleton\" \"1951-02-03\" \"TP53\"", ["99900012", "99912345", "Jane", "Omar", "1950", "1951"]),
    ("             [,1]           [,2]            \nmrn          \"99900012\"     \"99912345\"      \n"
     "patient_name \"Jane Example\" \"Omar Sampleton\"\ndob          \"1950-01-02\"   \"1951-02-03\"    \ngene         \"EGFR\"         \"TP53\"          ",
     ["99900012", "99912345", "Jane", "Omar", "1950", "1951"]),
    ("                      dob gene\nIle Kappa      1950-01-02 EGFR\nTheta Omicron  1951-02-03 TP53\nSigma Upsilons 1960-05-06 <NA>",
     ["1950", "1951", "1960"]),
    # a table after R's `summary()`, whose lines start with blanks as those above the names of an index do
    (" patient_name           gene                vaf       \n Length:3           Length:3           Min.   :0.100  \n"
     "                                       Max.   :0.330  \n  patient_name        dob gene vaf\n"
     "1 Jane Example 1950-01-02 EGFR 0.1", ["Jane", "1950"]),
    # a table and a Series after other text: `print("df:", df)`, `f"{df=}"`, `logging.info(df)`; a last value that is empty
    *((before + "     patient_name  gene         dob\n0    Jane Example  EGFR  1950-01-02\n1  Omar Sampleton  TP53  1951-02-03",
       ["Jane", "Omar", "1950", "1951"]) for before in ("df: ", "df=", "INFO:root:", "2026-12-29 10:00:00 INFO  ")),
    ("MRNs:\n 0    99900012\n1    99912345\nName: mrn, dtype: int64", ["99900012", "99912345"]),
    ("dob: 0    1950-01-02\n1    1951-02-03\nName: dob, dtype: object", ["1950", "1951"]),
    ("0      Example\n1    Sampleton\n2             \nName: last_name, dtype: object", ["Example", "Sampleton"]),
    # nine digits, as pandas reads an SSN; an accession number in small letters; other names for a column
    ("ssn,gene\n900123456,EGFR", ["900123456"]), ("         ssn  gene\n0  900123456  EGFR", ["900123456"]),
    ('{"ssn": [900123456, 900123457]}', ["900123456", "900123457"]),
    ("ssn                 900123456\npatient_name     Jane Example\nName: 0, dtype: object", ["900123456", "Jane"]),
    ("accession,gene\ns99-12,EGFR", ["s99-12"]),
    ("medical_record_number,full_name,middle_name\n99900012,Jane Example,Quill", ["99900012", "Jane", "Quill"]),
    # cells in quotes, one with a comma; LaTeX and Markdown, as a notebook of R keeps each table too
    ('"mrn","patient_name","dob"\n"99900012","Example, Jane","1950-01-02"', ["99900012", "Jane", "Example", "1950"]),
    ("\\begin{tabular}{lll}\n mrn & patient\\_name & dob\\\\\n <int> & <chr> & <chr>\\\\\n\\hline\n"
     "\t 99900012 & Jane Example & 1950-01-02\\\\\n", ["99900012", "Jane", "1950"]),
    ("| mrn &lt;int&gt; | patient_name &lt;chr&gt; | dob &lt;chr&gt; |\n|---|---|---|\n| 99900012 | Jane Example | 1950-01-02 |",
     ["99900012", "Jane", "1950"]),
    # on its side, its columns with names: pandas (`df.set_index("sample").T`), as TSV and CSV; R, and one record
    *((head + "\n" + "\n".join(sep.join(r) for r in (("patient_name", "Jane Example", "Omar Sampleton"), ("dob", "1950-01-02", "1951-02-03"),
                                                    ("mrn", "99900012", "99912345"), ("gene", "EGFR", "TP53"))),
       ["99900012", "99912345", "Jane", "Omar", "1950", "1951"])
      for sep, head in (("  ", "sample        S1            S2"), ("\t", "sample\tS1\tS2"), (",", "sample,S1,S2"))),
    (",0\ngene,EGFR\npatient_name,Jane Example\ndob,1950-01-02\nmrn,99900012\n", ["99900012", "Jane", "1950"]),
    # a missing value in the last cell of a LaTeX row
    ("\\begin{tabular}{lll}\n & S1 & S2 \\\\\ngene & EGFR & \\\\\ndob & 1950-01-02 & \\\\\nmrn & 99900012 & \\\\\n\\end{tabular}",
     ["1950", "99900012"]),
    ("\\begin{tabular}{l}\n\\hline\n First Name   \\\\\n\\hline\n Omar         \\\\\n\\end{tabular}", ["Omar"]),
    ('             S1             S2              \npatient_name "Jane Example" "Omar Sampleton"\ndob          "1950-01-02"   "1951-02-03"    ',
     ["Jane", "Omar", "1950", "1951"]),
    ('             1             \nmrn          "99900012"    \npatient_name "Jane Example"\ndob          "1950-01-02"  ',
     ["99900012", "Jane", "1950"]),
    # two columns below one label: `groupby("gene").agg({"dob": ["min", "max"], "vaf": ["mean"]})`, `pivot()`
    ("             dob              vaf\n             min         max mean\ngene                             \n"
     "EGFR  1950-01-02  1951-02-03  0.2\nTP53  1952-03-04  1953-04-05  0.3", ["1950", "1951", "1952", "1953"]),
    ("        patient_name                      dob            \narm                A            B           A           B\n"
     "gene                                                     \nEGFR    Jane Example  Amira Quill  1950-01-02  1951-02-03\n"
     "TP53  Omar Sampleton        Bo Li  1952-03-04  1953-04-05", ["Jane", "Amira", "Omar", "Bo Li", "1950", "1951", "1952", "1953"]),
]


# (in a notebook file the escaped quotes move a matrix's columns; a notebook of R shows one as HTML. What `grep` and
# `cat -n` write before a line stands before the quote there)
@pytest.mark.parametrize("text,gone,printed", [
    (*case, how) for case in LISTED for how in ("text", "a notebook file") if how == "text" or not re.search(r"\n\[1,\]|^run\.log:|^ +12\t", case[0])])
def test_each_value_beside_its_label_is_masked_in_text(shell, text, gone, printed):
    kept = [w for w in ("EGFR", "TP53", "1960-05-06") if w in text and w[:4] not in gone]
    if printed == "a notebook file":
        text = json.dumps({"text": text.splitlines(True)}, indent=1)
    shown = as_text(shell, text)
    assert not [v for v in gone if v in shown]
    assert all(w in shown for w in kept) and WITHHELD not in shown
    assert printed == "text" or json.loads(shown)  # the file can still be read


SERIES = [  # one column as pandas prints it, its name below; as shown in the gateway
    ("0      Jane Example\n1    Omar Sampleton\nName: patient_name, dtype: object\n",
     "0      <NAME>\n1    <NAME>\nName: patient_name, dtype: object\n"),
    # with the name of its index, a missing value, and only its first and last rows
    ("id\nS1   1950-01-02\nS2          NaT\n        ...    \nS9   1951-02-03\n"
     "Name: dob, Length: 100, dtype: datetime64[ns]\n",
     "id\nS1   <DATE>\nS2          NaT\n        ...    \nS9   <DATE>\n"
     "Name: dob, Length: 100, dtype: datetime64[ns]\n"),
    # an index of two columns, and as a notebook file keeps it
    ("run         gene\n2024-01-02  EGFR      Example\n            KRAS    Sampleton\nName: last_name, dtype: object\n",
     "run         gene\n2024-01-02  EGFR      <NAME>\n            KRAS    <NAME>\nName: last_name, dtype: object\n"),
    ("gene  n\nEGFR  3      Example\n      4    Roe-Smith\nName: last_name, dtype: object\n",
     "gene  n\nEGFR  3      <NAME>\n      4    <NAME>\nName: last_name, dtype: object\n"),
    ('  "0      Example\\n",\n  "1    Sampleton\\n",\n  "Name: last_name, dtype: object"\n',
     '  "0      <NAME>\\n",\n  "1    <NAME>\\n",\n  "Name: last_name, dtype: object"\n'),
    # the table printed above it has columns of its own
    ("                   dx\n0  Lung Adenocarcinoma\n0    Example\nName: last_name, dtype: object\n",
     "                   dx\n0  Lung Adenocarcinoma\n0    <NAME>\nName: last_name, dtype: object\n"),
    ("".join(f"{i:<4}    Example\n" for i in range(5000)) + "Name: last_name, Length: 5000, dtype: object\n",
     "".join(f"{i:<4}    <NAME>\n" for i in range(5000)) + "Name: last_name, Length: 5000, dtype: object\n"),
    # a column of another kind, and lines that wait for a name that never comes
    ("0    Kras\n1    Tert\nName: gene, dtype: object\n", "0    Kras\n1    Tert\nName: gene, dtype: object\n"),
    ("epoch 1  Loss Down\nepoch 2  Loss Down\n", "epoch 1  Loss Down\nepoch 2  Loss Down\n"),
    # polars writes the name first
    ("shape: (2,)\nSeries: 'last_name' [str]\n[\n\t\"Example\"\n\t\"Sampleton\"\n]\nAll Done\n",
     "shape: (2,)\nSeries: 'last_name' [str]\n[\n\t\"<NAME>\"\n\t\"<NAME>\"\n]\nAll Done\n"),
]


@pytest.mark.parametrize("text,shown", SERIES)
def test_a_printed_series_is_masked_by_the_name_below_it(genomics, text, shown):
    assert as_text(genomics, text) == shown
    assert as_text(genomics, shown) == shown


@needs_confine
@pytest.mark.parametrize("table", [False, True])
def test_the_gateway_reads_a_series_and_holds_no_line_long(tree, table):
    user_cfg("[sanitize]\ntable = true\n")
    rc, text = go(tree, SERIES[0][0].splitlines(), table=table)
    assert rc == 0 and SERIES[0][1] in text, text

    class Timed(io.StringIO):
        seen: "float" = 0.0

        def write(self, s):
            if "step" in s and not Timed.seen:
                Timed.seen = time.monotonic()
            return super().write(s)
    # a line that no other follows, and lines that keep coming
    for code in ("print('step 1  Loss Down', flush=True); time.sleep(4)",
                 "[(print('step 1  Loss Down', flush=True), time.sleep(0.1)) for i in range(40)]"):
        Timed.seen = 0.0
        rc = run.execute(["--", PY, "-c", "import time; " + code], str(tree / "repo"), dict(os.environ), Timed())
        assert rc == 0 and time.monotonic() - Timed.seen > 1.5


@pytest.mark.parametrize("printed", ["html", "a notebook file", "grep -n"])
@pytest.mark.parametrize("text,gone,kept", WEB_TABLES)
def test_a_cell_of_an_html_table_is_masked_in_text(shell, text, gone, kept, printed):
    """A notebook keeps each table it shows as text and as HTML: `cat` prints both."""
    if printed == "a notebook file":
        text = json.dumps({"data": {"text/html": text.splitlines(True)}}, indent=1)
    elif printed == "grep -n":
        text = "".join(f"{i}:{line}" for i, line in enumerate(text.splitlines(True), 1))
    shown = as_text(shell, text)
    assert not [v for v in gone if v in shown] and not [v for v in kept if v not in shown]
    assert WITHHELD not in shown and shown.count("<t") + shown.count("</t") == text.count("<t") + text.count("</t")
    assert as_text(shell, shown) == shown


@pytest.mark.parametrize("text,shown", CLINICAL_TABLES)
def test_a_cell_under_a_clinical_header_is_masked_in_text(genomics, text, shown):
    assert as_text(genomics, text) == shown
    assert as_text(genomics, shown) == shown  # read again, it gives itself


@pytest.mark.parametrize("text", [
    "gene\tn_patients\tn_samples\nTP53\t41\t57\n",  # counts
    "arm,num_patients,median_age\nA,41,57\n",
    "patient,sample,vaf\nP1,Tumor,0.31\n",
    "sample_name,last_name_length\nLung Tumor,7\n",
    "last_name,n\n\nExample,2\n",  # an empty line ends the table
    "First, load the patient\nThen, Run it\n",
    # indented text is no table, though a word of it is a label
    "    the patient was seen by the team\n    and Random Forest gave the rest\n",
    "Last Name\tFirst Name\nLast Name\tFirst Name\n",
    # a data dictionary
    "last_name\tSurname\nfirst_name\tGiven name\ndob\tDate of birth\n",
    "column\tdescription\npatient_name\tFull Name\nct\tCancer Type\n",
    # the names of columns, alone on a line, with their types, or as keys of YAML
    "patient_name\nmrn\nCancer Type\nOncotree Code\n", "1:patient_name\n2:Cancer Type\n",
    "patient_name:\n  type: string\nCancer Type:\n  type: string\n",
    "patient_name     object\nAge               int64\nCancer Type      object\ndtype: object\n",
    '    "Patient Name": "patient_name",\n    "Cancer Type": "cancer_type",\n',
    # code
    "  last_name VARCHAR(50),\n  dob DATE,\n  Status VARCHAR(10)\n",
    "    last_name: str\n    status: Status = Status.ACTIVE\n    History: List[Visit]\n",
    # a list of records, a record with parts, a list of no values; what comes after a list
    '"patient": [\n  {"status": "Not Seen", "city": "New York"}\n]\n',
    '"patient": {\n  "status": "Not Seen",\n  "city": "New York"\n}\n',
    'last_name = [r.last for r in rows]\nmrn = c(x, y)\n',
    "patient = []\n\"New York\", \"Lung Adenocarcinoma\"\n",
    "dob = [\n\n1950-01-02 the first run\n",
    "$ patient_name <chr>\n$ gene <chr> \"Big Gene\"\n", "$patient_name\nNULL\n\n[1] \"New York\"\n",
    # R's `summary()` of columns of text
    " patient_name            gene          \n Length:3           Length:3          \n Class :character   Class :character  \n",
    # the headers of a table, and a list of its columns, are no names
    "Patient Name\tHospital\tPhysician\n", "Patient,Tumor,Normal\n", "field,label,rule\npatient_name,Legal Name,Not Null\n",
    "KeyError: 'patient_name'\nThanks\n",
    # a label in a sentence heads no column
    "read patient_name for all the rows\ntook FAKE-PT-0001 of the rows\n",
])
def test_a_count_or_a_word_under_a_header_stays_in_text(genomics, text):
    assert as_text(genomics, text) == text


@pytest.mark.parametrize("line", ["Done", "All Done", "Saved to out.csv", "Lung Cancer", "Stage IV", "Epoch 1: Loss 0.5"])
def test_the_line_after_a_table_stays_in_text(shell, line):
    table = "     patient_name  n\n0    <NAME>  1\n1  <NAME>  2\n"
    assert as_text(shell, table + line + "\n") == table + line + "\n"


@pytest.mark.parametrize("text,kept", [
    ("INFO  loaded MRN 99900012\nINFO  wrote 1234 rows\nINFO  done\n", "INFO  wrote 1234 rows\nINFO  done\n"),
    ('  "mrn": "99900012",\n  "gene": "EGFR",\n  "depth": 1234,\n}\n', '  "gene": "EGFR",\n  "depth": 1234,\n}\n'),
    ("sample  DOB: 1950-01-02  x\nEGFR  1234  88\n", "EGFR  1234  88\n"),
])
def test_a_line_with_an_identifier_is_no_header(genomics, text, kept):
    assert as_text(genomics, text).endswith(kept)


def test_a_cell_that_stays_after_the_masks_withholds_its_line(genomics, monkeypatch):
    clean = Sanitizer.clean
    monkeypatch.setattr(Sanitizer, "clean", lambda self, line, table=False, cells=(): clean(self, line, table))
    assert as_text(genomics, "last_name,n\nExample,2\n") == f"last_name,n\n{WITHHELD}\n"


def test_a_row_of_many_clinical_cells_is_read_in_time(genomics):
    day = datetime.date(1900, 1, 1)
    row = "\t".join((day + datetime.timedelta(days=i)).isoformat() for i in range(5000))
    start = time.monotonic()
    shown = as_text(genomics, "\t".join(["dob"] * 5000) + "\n" + row + "\n")
    assert set(shown.splitlines()[1].split("\t")) == {"<DATE>"} and time.monotonic() - start < 3


@pytest.mark.parametrize("head,cell,tail", [
    ('{"mrn":{', '"0":%s,', '"1":0}}'), ("<table><tr><th>mrn</th></tr>", "<tr><td>%s</td></tr>", "</table>")])
def test_a_table_on_one_long_line_is_read_in_time(genomics, head, cell, tail):
    start = time.monotonic()
    shown = as_text(genomics, head + "".join(cell % (99900000 + i) for i in range(10_000)) + tail)
    assert "999" not in shown and time.monotonic() - start < 5


@pytest.mark.parametrize("line", [
    "Patient: Jane Example " * 47_000, "mrn " * 250_000, '{"gene": "β-globin", "seq": "' + "ACGT" * 250_000 + '"}', "李伟" * 300_000,
    "<table><tr>" + '<td rowspan="999" colspan="999">x</td>' * 1700 + "<tr>" * 16_000,
    '[ \\"' + "\\" * 1_000_000 + ' "x]', "['mrn', 'dob']\n" + "x = [" + "[1,2]," * 170_000])
def test_one_long_line_of_labels_or_of_wide_cells_is_read_in_time(shell, line):
    start = time.monotonic()
    as_text(shell, line + "\nEGFR  12\n" * 20)
    assert time.monotonic() - start < 8


def test_what_a_text_table_keeps_has_a_limit(genomics):
    def size(n):
        lined = sanitize.TextTable(genomics)
        tracemalloc.start()
        for i in range(n):
            lined.line(f"cellbarcode{i}\tcell{i} born")
        got = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        return got
    assert size(24_000) < 1.5 * size(12_000)


def test_a_header_above_a_very_wide_cell_is_read_in_time(genomics):
    start = time.monotonic()  # as pandas prints it above a long sequence
    sanitize.TextTable(genomics).line(" " * 60_000 + "sequence")
    assert time.monotonic() - start < 0.5


def test_the_table_flag_falls_back_to_the_text_table(genomics):
    """A quoted row ends `--table`'s column mode; its name is still under `patient_name`."""
    cols = sanitize.Columns(genomics)
    rows = ["patient_id,patient_name,n", 'A1,"Example, Jane",2']
    assert [cols.line(r) for r in rows] == ["patient_id,patient_name,n", 'A1,"<NAME>",2']
