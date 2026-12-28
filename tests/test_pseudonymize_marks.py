"""`phiward pseudonymize`: an ID to code with an invisible mark the scan drops (not only a format
character) is refused in every kind of input; a code reused from the key that the sanitizer in
force now masks is kept, and the run warns with its key line only; an ID with Markdown
emphasis or an entity and its plain spelling never get two codes. Made-up IDs only."""

import os
from pathlib import Path

import pytest

from phiward import config
from test_pseudonymize import base, key_map, mrns, read_table, run, write_table
from test_pseudonymize_formats import (KEPT_META, LABS_MD, SAMPLES, _with, jdoc, jput, jrun,
                                       md_text, mput, mrun, none_written, put, vcf_run,
                                       vcf_text)


@pytest.fixture()
def ps(tree, monkeypatch):
    """As in test_pseudonymize: the scratch home as the account's home, the backups folder made,
    the working folder in the home, a table of 20 made-up MRNs."""
    from phiward import pseudonymize
    home = tree / "home"
    config.make_state_dirs(str(home))
    monkeypatch.setattr(pseudonymize, "_account_home", lambda: str(home))
    monkeypatch.chdir(home)
    write_table(tree / "data" / "labs.tsv", ["mrn", "site", "value"],
                [[m, "lab", str(i)] for i, m in enumerate(mrns(20))])
    return pseudonymize


# invisible marks that are not format characters (Cf): the sanitizer and the scan drop them
MARKS = ["️",      # variation selector 16
         "͏",      # combining grapheme joiner
         "ㅤ",      # Hangul filler
         "ᅟ",      # Hangul choseong filler
         "ﾠ",      # half-width Hangul filler
         "᠋",      # Mongolian free variation selector
         "\U000e0100"]  # variation selector 17


ENTITY = "table 1: a cell of column 1 holds emphasis or an HTML entity"


def _ids(mark):
    return [f"FAKE-PT{mark}-0001"]


@pytest.mark.parametrize("mark", MARKS)
def test_a_cell_to_code_with_an_invisible_mark_is_refused(tree, ps, mark):
    write_table(tree / "data" / "labs.tsv", ["mrn", "site"],
                [[f"FAKE-PT{mark}-0001", "lab"], ["FAKE-PT-0002", "lab"]])
    code, text = run(tree, base(tree), extra=_ids(mark))
    assert code == 2 and "column 1" in text and "invisible mark" in text, text
    none_written(tree)


@pytest.mark.parametrize("mark", MARKS)
def test_a_json_value_to_code_with_an_invisible_mark_is_refused(tree, ps, mark):
    doc = jdoc()
    doc["samples"][0]["id"] = f"FAKE-PT{mark}-0001"
    code, text = jrun(tree, jput(tree, doc), extra=_ids(mark))
    assert code == 2 and "invisible mark" in text, text
    none_written(tree, "out.json", "js")


@pytest.mark.parametrize("mark", MARKS)
def test_a_markdown_cell_to_code_with_an_invisible_mark_is_refused(tree, ps, mark):
    text_in = LABS_MD.replace("FAKE-PT-0001", f"FAKE-PT{mark}-0001")
    code, text = mrun(tree, mput(tree, md_text(text_in)), extra=_ids(mark))
    assert code == 2 and "invisible mark" in text, text
    none_written(tree, "out.md", "md")


@pytest.mark.parametrize("mark", MARKS)
def test_a_vcf_sample_name_with_an_invisible_mark_is_refused(tree, ps, mark):
    samples = [SAMPLES[0], f"P-9990002{mark}-T01"]
    p = put(tree, "calls.vcf", vcf_text(samples=samples).encode())
    code, text = vcf_run(tree, p, extra=(f"P-9990002{mark}-T01",))
    assert code == 2 and "sample 2" in text and "invisible" in text, text
    none_written(tree, "out.vcf", "vcf")


ZWJ, ZWNJ = "\u200d", "\u200c"
# kept free text: marks right beside an emoji or a symbol (a variation selector, ZWJ sequences, a
# skin tone, a keycap, a tag flag), line breaks and tabs
NOTES = ["fine ❤\ufe0f", f"ok \U0001f468{ZWJ}\U0001f469{ZWJ}\U0001f467",
         f"ok ❤\ufe0f{ZWJ}\U0001f525", f"ok \U0001f9d1\U0001f3fd{ZWJ}\U0001f373",
         "up 50% ❤\ufe0f", "ok 1\ufe0f\u20e3", f"ok \U0001f3f3\ufe0f{ZWJ}\U0001f308",
         "ok \U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f"]
MARK_REFUSAL = "invisible mark or a control character"


@pytest.mark.parametrize("note", NOTES)
def test_kept_text_with_a_mark_beside_an_emoji_still_codes(tree, ps, note):
    """A mark right beside an emoji or a symbol cannot move an ID's edge: the symbol is in no
    word and no decoder changes it. Such kept text codes in a body cell and a JSON value."""
    write_table(tree / "data" / "labs.tsv", ["mrn", "note"],
                [["9990001", note], ["9990002", "ok"]])
    code, text = run(tree, base(tree))
    assert code == 0, text
    md = ("| mrn | note |\n"
          "| --- | --- |\n"
          f"| FAKE-PT-0001 | {note} |\n")
    code, text = mrun(tree, mput(tree, md))
    assert code == 0, text
    code, text = jrun(tree, jput(tree, jdoc(note=note)))
    assert code == 0, text


@pytest.mark.parametrize("mark", [ZWJ, ZWNJ, "\ufe0f", "%E2%80%8D"])
def test_a_header_or_json_key_with_a_mark_is_refused(tree, ps, mark):
    """`col_key` keeps the mark, so `patient<ZWJ>_id` would miss the `patient_id` glob and
    its column would stay uncoded: a header or a key holds no mark, also behind an escape."""
    write_table(tree / "data" / "labs.tsv", ["mrn", f"patient{mark}_id"],
                [["9990001", "FAKE-PT-0002"]])
    assert run(tree, base(tree))[0] == 2
    none_written(tree)
    md = ("| mrn | " f"patient{mark}_id |\n"
          "| --- | --- |\n"
          "| FAKE-PT-0001 | FAKE-PT-0002 |\n")
    assert mrun(tree, mput(tree, md))[0] == 2
    none_written(tree, "out.md", "md")
    assert jrun(tree, jput(tree, jdoc(**{f"patient{mark}_id": "FAKE-PT-0002"})))[0] == 2
    none_written(tree, "out.json", "js")


@pytest.mark.parametrize("mark", ["%E2%80%8D", "%EF%B8%8F"])
def test_a_vcf_field_or_meta_line_with_an_escaped_mark_is_refused(tree, ps, mark):
    """A VCF holds no free text: a mark is refused in every field, also behind an escape."""
    p = put(tree, "calls.vcf", vcf_text(recs=_with(1, 7, f"DP=31;X=a{mark}b")).encode())
    code, text = vcf_run(tree, p)
    assert code == 2 and "record 2" in text and MARK_REFUSAL in text, text
    none_written(tree, "out.vcf", "vcf")
    meta = ["##fileformat=VCFv4.2",
            f'##INFO=<ID=DP,Number=1,Type=Integer,Description="a{mark}b">'] + KEPT_META[1:]
    p = put(tree, "calls.vcf", vcf_text(meta=meta).encode())
    code, text = vcf_run(tree, p)
    assert code == 2 and "## line 2" in text and MARK_REFUSAL in text, text
    none_written(tree, "out.vcf", "vcf")


# each spelling of a mark: as written, as an escape gives it (once or twice escaped), as an
# entity gives it (Markdown), a control character an escape gives
SPELLINGS = ["\ufe0f", "\u034f", "\u3164", "\U000e0100", ZWJ, "%EF%B8%8F", "%25EF%25B8%258F",
             "\\ufe0f", "%E2%80%8D", "&#xfe0f;", "%0D", "%1B", "%C2%85", "\u00ad"]
# where a mark can hide an ID from one reading: beside a digit, a letter, an accent or an
# escape; full-width digits that NFKC makes plain
SHAPES = ["ref 9990002{0}7", "ref 999{0}0002{0}7", "ref 999%30002{0}7", "%{0}39990002{0}7",
          "%3{0}9990002{0}7", "ref ９９９０００２{0}７",
          "ab12{0}x", "a{0}b12{0}x", "e{0}́1{0}x", "FAKE{0}-PT-0001", "ok{0}",
          "x{0}e{0}\u03011", "x{0}a{0}b12"]


@pytest.mark.parametrize("mark", SPELLINGS)
@pytest.mark.parametrize("shape", SHAPES)
def test_a_mark_not_beside_an_emoji_in_kept_text_is_refused(tree, ps, mark, shape):
    """The scan reads a mark as nothing. A reader may read it as an edge, and a decoder may join
    what is around it (`%<m>39990002<m>7` holds 9990002 once the marks go). So kept text may
    hold a mark only right beside an emoji or a symbol, in each round of decoding; a control
    character other than a tab or a line break never: else the cell is refused, whatever the
    spelling of the mark."""
    cell = shape.format(mark)
    entity = mark.startswith("&")  # an entity is decoded in Markdown only
    if not entity:
        write_table(tree / "data" / "labs.tsv", ["mrn", "note"],
                    [["9990002", cell], ["ab12", "ok"], ["é1", "ok"]])
        code, text = run(tree, base(tree), extra=["ab12", "9990002", "é1"])
        assert code == 2 and f"column 2 holds an {MARK_REFUSAL}" in text, text
        none_written(tree)
    if "\\" not in cell:  # a Markdown line with a backslash is refused before the scan
        md = ("| mrn | note |\n"
              "| --- | --- |\n"
              f"| 9990002 | {cell} |\n"
              "| ab12 | ok |\n")
        code, text = mrun(tree, mput(tree, md), extra=["ab12"])
        assert code == 2 and MARK_REFUSAL in text, text
        none_written(tree, "out.md", "md")
    if not entity:
        code, text = jrun(tree, jput(tree, jdoc(note=cell)))
        assert code == 2 and MARK_REFUSAL in text, text
        none_written(tree, "out.json", "js")


@pytest.mark.parametrize("cell", [
    "❤%1B[%39990002m",  # an ESC sequence the scan drops whole, after an emoji
    "❤%1BAb12", "❤%1B]FAKE%2DPT%2D0001", "❤%C2%9B%39990002m",
    "™\ufe0f",  # NFKC makes the trade mark sign letters: no symbol
    "葛\U000e0100",  # an ideographic variation selector after a letter
    "%25252525253999000%32",  # escapes still changing after the last round
])
def test_kept_text_the_scan_cannot_read_safely_is_refused(tree, ps, cell):
    write_table(tree / "data" / "labs.tsv", ["mrn", "note"],
                [["9990002", cell], ["ab12", "ok"], ["FAKE-PT-0001", "ok"]])
    code, text = run(tree, base(tree), extra=["ab12", "9990002"])
    assert code == 2 and f"column 2 holds an {MARK_REFUSAL}" in text, text
    none_written(tree)


def test_an_emoji_an_id_holds_is_no_anchor_for_a_mark(tree, ps):
    """The ID `a%E2%9D%A4 b` reads `a❤ b`: beside its heart a mark could still split it."""
    write_table(tree / "data" / "labs.tsv", ["mrn", "note"],
                [["a%E2%9D%A4 b", "see a❤\ufe0fb"], ["9990002", "ok"]])
    code, text = run(tree, base(tree), extra=["a%E2%9D%A4 b"])
    assert code == 2 and f"column 2 holds an {MARK_REFUSAL}" in text, text
    none_written(tree)


@pytest.mark.parametrize("value,ok", [
    ("rate 50%\nAdded 3", True), ("999\n0002", True), ("line one\r\nline two", True),
    ("C:\\data\\\n123 rows", True), ("C:\\data\\\r\n123 rows", True),
    ("a\tb", True), ("up 50% next", True),
    ("lone\rbreak", False), ("bell\x01", False), ("colour \x1b[31mred\x1b[0m", False),
    ("rate%0Dnext", False)])
def test_a_line_break_in_a_json_value_is_an_edge_and_other_controls_are_refused(tree, ps, value,
                                                                                ok):
    """A line break, a CRLF or a tab is whitespace a reader sees: an edge, as a space is
    (`999\\n0002` holds no 9990002, as `999 0002` does not). A lone CR, another control
    character or an ANSI colour code may be read as nothing: refused."""
    code, text = jrun(tree, jput(tree, jdoc(note=value)))
    if ok:
        assert code == 0, text
    else:
        assert code == 2 and MARK_REFUSAL in text, text
        none_written(tree, "out.json", "js")


def test_a_new_code_is_never_a_kept_value_as_the_scan_reads_it(tree, ps, monkeypatch):
    """The draw skips a code that is a value of the input; a kept `S%39999` reads as `S9999`
    to the scan, so it is skipped too."""
    monkeypatch.setattr(ps.secrets, "randbelow", lambda n: n - 1)  # the last free: S9999
    write_table(tree / "data" / "labs.tsv", ["mrn", "note"], [["9990001", "S%39999"]])
    code, text = run(tree, base(tree))
    assert code == 0, text
    assert key_map(tree / "home", "labs") == {"9990001": "S9998"}


# --- a reused code the sanitizer in force now masks ----------------------------------------

def _mask(codes):
    cfg = Path(os.environ["PHIWARD_CONFIG"])
    rules = ", ".join(f"'{c} => <SUBJ>'" for c in codes)
    cfg.write_text(cfg.read_text() + f"[sanitize]\npatterns = [{rules}]\n")


def _warnings(text):
    return [ln for ln in text.splitlines() if "warning" in ln]


def test_a_reused_code_the_sanitizer_now_masks_is_kept_and_its_key_line_named(tree, ps,
                                                                             monkeypatch):
    monkeypatch.setattr(ps.secrets, "randbelow", lambda n: n - 1)
    write_table(tree / "data" / "labs.tsv", ["mrn", "site"], [["9990001", "a"], ["9990002", "b"]])
    code, text = run(tree, base(tree, more=["--keep-order"]))
    assert code == 0 and not _warnings(text), text
    assert key_map(tree / "home", "labs") == {"9990001": "S9999", "9990002": "S9998"}
    _mask(["S9999"])
    write_table(tree / "data" / "more.tsv", ["mrn", "site"], [["9990001", "c"], ["9990003", "d"]])
    code, text = run(tree, base(tree, new=False, inp=tree / "data" / "more.tsv",
                                out=tree / "phi" / "more.tsv", more=["--keep-order"]),
                     extra=["9990003"])
    assert code == 0, text
    assert [r[0] for r in read_table(tree / "phi" / "more.tsv")[1:]] == ["S9999", "S9997"]
    assert key_map(tree / "home", "labs") == {"9990001": "S9999", "9990002": "S9998",
                                              "9990003": "S9997"}
    lines = _warnings(text)
    # the line of the key, never the code: a code the sanitizer masks is text it protects
    assert len(lines) == 1 and "on key lines 2." in lines[0], text
    assert "S99" not in text, text


def test_no_warning_when_no_reused_code_is_masked(tree, ps, monkeypatch):
    monkeypatch.setattr(ps.secrets, "randbelow", lambda n: n - 1)
    write_table(tree / "data" / "labs.tsv", ["mrn", "site"], [["9990001", "a"], ["9990002", "b"]])
    assert run(tree, base(tree))[0] == 0
    _mask(["S9998"])  # a code of the key this run does not reuse
    write_table(tree / "data" / "more.tsv", ["mrn", "site"], [["9990001", "c"]])
    code, text = run(tree, base(tree, new=False, inp=tree / "data" / "more.tsv",
                                out=tree / "phi" / "more.tsv"))
    assert code == 0 and not _warnings(text), text


def test_markdown_tables_give_one_warning_for_the_masked_reused_codes(tree, ps, monkeypatch):
    monkeypatch.setattr(ps.secrets, "randbelow", lambda n: n - 1)
    code, text = mrun(tree, mput(tree, md_text(LABS_MD)), more=("--keep-order",))
    assert code == 0, text
    got = key_map(tree / "home", "md")
    assert got == {"FAKE-PT-0001": "S9999", "9990002": "S9998", "FAKE-PT-0003": "S9997"}
    _mask(["S9999", "S9997"])
    second = ("| mrn | n |\n"
              "| --- | --- |\n"
              "| FAKE-PT-0001 | 4 |\n"
              "| FAKE-PT-0003 | 5 |\n")
    code, text = mrun(tree, mput(tree, md_text(LABS_MD, second), name="b.md"), out="b.md",
                      new=False)
    assert code == 0, text
    lines = _warnings(text)
    assert len(lines) == 1 and "on key lines 2, 4." in lines[0] and "S99" not in text, text


@pytest.mark.parametrize("ctl", ["\x07", "\x1b[0m", "\x7f", "\x85", "\u2028", "\u2029"])
def test_a_value_to_code_with_a_control_character_is_refused(tree, ps, ctl):
    """The scan drops control characters and escape sequences too (`inventory.normalize`)."""
    write_table(tree / "data" / "labs.tsv", ["mrn", "site"],
                [[f"FAKE-PT{ctl}-0001", "lab"], ["FAKE-PT-0002", "lab"]])
    code, text = run(tree, base(tree), extra=[f"FAKE-PT{ctl}-0001"])
    assert code == 2 and "column 1" in text and "control character" in text, text
    none_written(tree)
    doc = jdoc()
    doc["samples"][0]["id"] = f"FAKE-PT{ctl}-0001"
    code, text = jrun(tree, jput(tree, doc), extra=[f"FAKE-PT{ctl}-0001"])
    assert code == 2 and "control character" in text, text
    none_written(tree, "out.json", "js")
    text_in = LABS_MD.replace("FAKE-PT-0001", f"FAKE-PT{ctl}-0001")
    code, text = mrun(tree, mput(tree, md_text(text_in)), extra=[f"FAKE-PT{ctl}-0001"])
    # `\x1b[0m`: the Markdown reader refuses its `[` first
    assert code == 2 and ("control character" in text or "[" in ctl), text
    none_written(tree, "out.md", "md")
    p = put(tree, "calls.vcf", vcf_text(samples=[SAMPLES[0], f"P-9990002{ctl}-T01"]).encode())
    code, text = vcf_run(tree, p, extra=(f"P-9990002{ctl}-T01",))
    assert code == 2 and "sample 2" in text and "control character" in text, text
    none_written(tree, "out.vcf", "vcf")


@pytest.mark.parametrize("entity", ["&#x200B;", "&#xFE0F;", "&#x3164;", "&amp;#x200B;",
                                    "&#7;", "&#x7f;", "&#45;", "&hyphen;", "&#45"])
def test_a_markdown_cell_to_code_with_an_entity_is_refused(tree, ps, entity):
    """The key would keep the entity, the scan reads the cell decoded (`&#7;` reads as
    nothing, `&#45;` as `-`): the plain ID in a kept cell would not be matched."""
    md = ("| mrn | note |\n"
          "| --- | --- |\n"
          f"| FAKE-PT{entity}-0001 | FAKE-PT-0001 |\n"
          "| FAKE-PT-0002 | ok |\n")
    code, text = mrun(tree, mput(tree, md), extra=[f"FAKE-PT{entity}-0001"])
    assert code == 2 and ENTITY in text, text
    none_written(tree, "out.md", "md")


def test_a_new_id_in_two_markdown_tables_gives_no_warning(tree, ps, monkeypatch):
    """The second table reuses a code the first one drew in this run: not a code of the key."""
    _mask(["S9999"])  # the draw skips S9999; no code of the key exists yet
    monkeypatch.setattr(ps.secrets, "randbelow", lambda n: n - 1)
    second = ("| mrn | n |\n"
              "| --- | --- |\n"
              "| FAKE-PT-0001 | 4 |\n")
    code, text = mrun(tree, mput(tree, md_text(LABS_MD, second)))
    assert code == 0 and not _warnings(text), text
    assert "S9999" not in key_map(tree / "home", "md").values()


def test_the_success_line_goes_to_stdout_and_the_warning_to_stderr(tree, ps, monkeypatch):
    import io

    from helpers import Tty
    from test_pseudonymize import TtyOut
    monkeypatch.setattr(ps.secrets, "randbelow", lambda n: n - 1)
    write_table(tree / "data" / "labs.tsv", ["mrn", "site"], [["9990001", "a"]])
    assert run(tree, base(tree))[0] == 0
    _mask(["S9999"])
    write_table(tree / "data" / "more.tsv", ["mrn", "site"], [["9990001", "c"]])
    fout, ferr = TtyOut(), io.StringIO()
    args = base(tree, new=False, inp=tree / "data" / "more.tsv", out=tree / "phi" / "more.tsv")
    assert ps.main([str(a) for a in args], fin=Tty(), fout=fout, ferr=ferr) == 0
    assert fout.getvalue().startswith("phiward pseudonymize: wrote the coded table, 1 row(s).")
    assert "warning" not in fout.getvalue()
    assert ferr.getvalue().count("\n") == 1 and "on key lines 2." in ferr.getvalue()
    assert "S9999" not in ferr.getvalue()
    assert "9990001" not in fout.getvalue() + ferr.getvalue()


@pytest.mark.parametrize("ident", ["FAKE＆#45;PT-0005", "FAKE%26%2345%3BPT-0005",
                                   "999＆#48;0005", "999%26%2348%3B0005",
                                   "FAKE-PT＆#7;-0005"])
def test_a_markdown_cell_to_code_with_an_entity_behind_nfkc_or_an_escape_is_refused(tree, ps,
                                                                                   ident):
    md = ("| mrn | note |\n"
          "| --- | --- |\n"
          f"| {ident} | x |\n"
          "| FAKE-PT-0002 | ok |\n")
    code, text = mrun(tree, mput(tree, md), extra=[ident])
    assert code == 2 and ENTITY in text, text
    none_written(tree, "out.md", "md")


@pytest.mark.parametrize("ident,plain", [("999**0005**", "9990005"), ("**9990005**", "9990005"),
                                         ("~~9990005~~", "9990005"), ("_9990005_", "9990005"),
                                         ("*ab12*", "ab12"), ("**ab12**", "ab12"),
                                         ("*1234*", "1234"), ("999\uff0a\uff0a0005", "9990005"),
                                         ("e\u0301_1_", "\u00e91"), (".\u0301_a", "ok"),
                                         ("a_\u0301.", "ok"), ("x_\u0301", "ok"),
                                         ("a\u20e3_", "ok"),
                                         ("9\u0301_999_\u03012", "9\u0301999\u03012"),
                                         ("1\u20e3_999_\u20e32", "1\u20e3999\u20e32"),
                                         ("x\u093f_ab_\u093fy", "ok")])
def test_a_markdown_cell_to_code_with_emphasis_is_refused(tree, ps, ident, plain):
    """The scan reads a cell with its emphasis removed (`999**0005**` as `9990005`): the key
    would keep the marks, and the plain ID in a kept cell, or in a later table, would not be
    matched."""
    md = ("| mrn | note |\n"
          "| --- | --- |\n"
          f"| {ident} | {plain} |\n"
          "| FAKE-PT-0002 | ok |\n")
    code, text = mrun(tree, mput(tree, md), extra=[ident, plain])
    assert code == 2 and ENTITY in text, text
    none_written(tree, "out.md", "md")


@pytest.mark.parametrize("ident,kept", [("A_1", "A1"), ("S_01", "S01"), ("999_0001", "9990001"),
                                       ("FAKE\u00e9_1x", "ok"), ("FAKEe\u0301_1x", "ok"),
                                       ("\u0915\u093f_1", "ok")])
def test_a_markdown_id_with_an_underscore_inside_a_word_codes(tree, ps, ident, kept):
    """An underscore inside a word is not emphasis, also after an accent written as a second
    character (`e` and U+0301) or a vowel sign: the ID codes as written, and a kept cell that
    reads like it without the underscore is not taken for it."""
    md = ("| mrn | well |\n"
          "| --- | --- |\n"
          f"| {ident} | {kept} |\n"
          "| FAKE-PT-0002 | ok |\n")
    code, text = mrun(tree, mput(tree, md), extra=[ident])
    assert code == 0, text


def test_an_id_with_emphasis_in_the_key_and_its_plain_spelling_get_no_second_code(tree, ps):
    # a table (not Markdown) may code `999**0005**`; the scan of a Markdown copy reads it as
    # `9990005`, so the plain spelling later is the same subject, never a second code
    write_table(tree / "data" / "labs.tsv", ["mrn", "site"], [["999**0005**", "a"]])
    assert run(tree, base(tree))[0] == 0
    before = key_map(tree / "home", "labs")
    for i, spelling in enumerate(["9990005", "999_0005_", "999&#48;005"]):
        write_table(tree / "data" / f"p{i}.tsv", ["mrn", "site"], [[spelling, "b"]])
        code, text = run(tree, base(tree, new=False, inp=tree / "data" / f"p{i}.tsv",
                                    out=tree / "phi" / f"p{i}.tsv"))
        assert code == 2 and "Markdown emphasis or an HTML entity" in text, (spelling, text)
        assert key_map(tree / "home", "labs") == before


def test_a_plain_id_in_the_key_and_its_spelling_with_emphasis_get_no_second_code(tree, ps):
    write_table(tree / "data" / "labs.tsv", ["mrn", "site"], [["9990005", "a"]])
    assert run(tree, base(tree))[0] == 0
    write_table(tree / "data" / "more.tsv", ["mrn", "site"], [["999**0005**", "b"]])
    code, text = run(tree, base(tree, new=False, inp=tree / "data" / "more.tsv",
                                out=tree / "phi" / "more.tsv"))
    assert code == 2 and "Markdown emphasis or an HTML entity" in text, text
    assert list(key_map(tree / "home", "labs")) == ["9990005"]


def test_an_id_with_emphasis_alone_still_codes_and_an_underscore_in_a_word_twins_nothing(tree,
                                                                                       ps):
    write_table(tree / "data" / "labs.tsv", ["mrn", "site"],
                [["999**0005**", "a"], ["A_1", "b"], ["A1", "c"], ["e\u0301_1", "d"],
                 ["\u00e91", "e"], ["\u0915\u093f_1", "f"], ["\u0915\u093f1", "g"]])
    assert run(tree, base(tree))[0] == 0
    assert set(key_map(tree / "home", "labs")) == {"999**0005**", "A_1", "A1", "e\u0301_1",
                                                   "\u00e91", "\u0915\u093f_1",
                                                   "\u0915\u093f1"}


def test_a_key_id_nested_past_the_rounds_names_its_key_line(tree, ps):
    """A key ID whose entities or escapes are still changing after ROUNDS rounds cannot be read
    as a Markdown copy reads it: the run names its key line, not the input."""
    write_table(tree / "data" / "a.tsv", ["mrn", "site"], [["9990001", "lab"]])
    assert run(tree, base(tree, inp=tree / "data" / "a.tsv"))[0] == 0
    keyfile = tree / "home" / ".phiward" / "backups" / "keys" / "labs.tsv"
    code = next(f"S{n:04d}" for n in range(1, 10000)
                if f"S{n:04d}" not in key_map(tree / "home", "labs").values())
    with open(keyfile, "a") as f:
        f.write(f"FAKE&{'amp;' * 8}#45;PT\t{code}\n")
    write_table(tree / "data" / "b.tsv", ["mrn", "site"], [["9990002", "lab"]])
    code, text = run(tree, base(tree, new=False, inp=tree / "data" / "b.tsv",
                                out=tree / "phi" / "b.tsv"), extra=["amp;", "FAKE&"])
    assert code == 2 and "line 3 of the key" in text, text
    assert not (tree / "phi" / "b.tsv").exists()
