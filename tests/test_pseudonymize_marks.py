"""`phiward pseudonymize`: an ID to code with an invisible mark the scan drops (not only a format
character) is refused in every kind of input; a code reused from the key that the sanitizer in
force now masks is kept, and the run warns with its key line only; an ID with Markdown
emphasis or an entity and its plain spelling never get two codes. Made-up IDs only."""

import os
from pathlib import Path

import pytest

from phiward import config
from test_pseudonymize import base, key_map, mrns, read_table, run, write_table
from test_pseudonymize_formats import (LABS_MD, SAMPLES, jdoc, jput, jrun, md_text, mput, mrun,
                                       none_written, put, vcf_run, vcf_text)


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
# kept free text: an emoji with a variation selector, and ZWJ emoji sequences (a family, a heart
# on fire after a variation selector, a cook after a skin tone)
NOTES = ["fine \u2764\ufe0f", f"ok \U0001f468{ZWJ}\U0001f469{ZWJ}\U0001f467",
         f"ok \u2764\ufe0f{ZWJ}\U0001f525", f"ok \U0001f9d1\U0001f3fd{ZWJ}\U0001f373"]


@pytest.mark.parametrize("note", NOTES)
def test_kept_text_with_a_joiner_or_a_variation_selector_still_codes(tree, ps, note):
    """Kept text is scanned through its marks, not refused for them: a note with an emoji
    sequence holds no ID. Only a ZWJ between two emoji or a mark that is not a format character
    passes, and only in a body cell or a JSON value."""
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


@pytest.mark.parametrize("mark", [ZWJ, ZWNJ])
def test_a_header_or_json_key_with_a_joiner_is_refused(tree, ps, mark):
    """`col_key` keeps the joiner, so `patient<ZWJ>_id` would miss the `patient_id` glob and
    its column would stay uncoded: a header or key keeps the full refusal."""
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


# a mark as written, and as an escape gives it (`%E2%80%8D`, `%25E2%2580%258D`, `\u200c`)
@pytest.mark.parametrize("mark", ["\ufe0f", "%E2%80%8D", "%25E2%2580%258D", "\\u200c"])
@pytest.mark.parametrize("cell", ["ref 9990002{}7", "ref 999%30002{}7", "ab12{}x",
                                  "FAKE{}-PT-0001", "ref 999%2530002{}7",
                                  "ref 999{0}0002{0}7", "a{0}b12{0}x"])
def test_an_id_beside_a_mark_in_a_kept_cell_is_refused(tree, ps, mark, cell):
    """The scan drops a mark, which joins its neighbours: `999%30002<mark>7` decodes to
    `99900027`, not the ID. Each mark, also one an escape gives, may also be a boundary, so
    the ID is found: also with one mark inside it and one beside it (`999<m>0002<m>7`), where
    dropping both joins its neighbours and reading both as spaces splits it. (Markdown and
    JSON give one message for an ID and a format character; kept joiners pass above. A
    Markdown line with a backslash is refused before the scan.)"""
    cell = cell.format(mark)
    write_table(tree / "data" / "labs.tsv", ["mrn", "note"],
                [["9990002", cell], ["ab12", "ok"], ["FAKE-PT-0001", "ok"]])
    code, text = run(tree, base(tree), extra=["ab12", "9990002"])
    assert code == 2 and "column 2 holds an ID" in text, text
    none_written(tree)
    md = ("| mrn | note |\n"
          "| --- | --- |\n"
          f"| 9990002 | {cell} |\n"
          "| ab12 | ok |\n"
          "| FAKE-PT-0001 | ok |\n")
    if "\\" not in cell:
        code, text = mrun(tree, mput(tree, md), extra=["ab12"])
        assert code == 2 and "holds an ID" in text, text
        none_written(tree, "out.md", "md")
    if "b12" not in cell:  # the JSON document's IDs: FAKE-PT-000N, 999000N (no ab12)
        code, text = jrun(tree, jput(tree, jdoc(note=cell)))
        assert code == 2 and "holds an ID" in text, text
        none_written(tree, "out.json", "js")


# a joiner beside a letter, a digit, an accent, a `%` or a private-use character
@pytest.mark.parametrize("mark", [ZWJ, ZWNJ])
@pytest.mark.parametrize("cell", ["ref 9990002{}7", "ab12{}x", "ref 999{0}0002{0}7",
                                  "a{0}b12{0}x", "e{0}\u03011{0}x", "%{0}39990002{0}7",
                                  "ab{0}\ue0001{0}x", "\u0645\u06cc{0}\u062e\u0648",
                                  "\u24d0{0}\u24d1"])
def test_a_joiner_outside_an_emoji_sequence_in_a_kept_cell_is_refused(tree, ps, mark, cell):
    """A joiner passes only between two emoji. Beside a letter (also a circled one, which NFKC
    makes a letter), a digit, an accent or an escape it can hide an ID from every reading the
    scan has (`e<ZWJ><acute>1<ZWJ>x` holds `\u00e91`, `%<ZWJ>39990002<ZWJ>7` holds
    `9990002`), so the cell is refused for it."""
    cell = cell.format(mark)
    write_table(tree / "data" / "labs.tsv", ["mrn", "note"],
                [["9990002", cell], ["ab12", "ok"], ["\u00e91", "ok"], ["ab\ue0001", "ok"]])
    code, text = run(tree, base(tree), extra=["ab12", "9990002", "\u00e91", "ab\ue0001"])
    assert code == 2 and "column 2 holds an invisible format character" in text, text
    none_written(tree)
    md = ("| mrn | note |\n"
          "| --- | --- |\n"
          f"| 9990002 | {cell} |\n"
          "| ab12 | ok |\n")
    code, text = mrun(tree, mput(tree, md), extra=["ab12"])
    assert code == 2 and "invisible format character" in text, text
    none_written(tree, "out.md", "md")
    code, text = jrun(tree, jput(tree, jdoc(note=cell)))
    assert code == 2 and "invisible format character" in text, text
    none_written(tree, "out.json", "js")


def test_a_new_code_is_never_a_kept_value_with_a_mark(tree, ps, monkeypatch):
    """The draw skips a code that is a value of the input; a kept `S9999<VS16>` reads as
    `S9999` to the scan and the sanitizer, so it is skipped too."""
    monkeypatch.setattr(ps.secrets, "randbelow", lambda n: n - 1)  # the last free: S9999
    write_table(tree / "data" / "labs.tsv", ["mrn", "note"], [["9990001", "S9999\ufe0f"]])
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
                                         ("*1234*", "1234"), ("999\uff0a\uff0a0005", "9990005")])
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
                                       ("FAKE\u00e9_1x", "ok")])
def test_a_markdown_id_with_an_underscore_inside_a_word_codes(tree, ps, ident, kept):
    """An underscore inside a word is not emphasis: the ID codes as written, and a kept cell
    that reads like it without the underscore is not taken for it."""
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
                [["999**0005**", "a"], ["A_1", "b"], ["A1", "c"]])
    assert run(tree, base(tree))[0] == 0
    assert set(key_map(tree / "home", "labs")) == {"999**0005**", "A_1", "A1"}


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
