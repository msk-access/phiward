"""Names in prompts and in lists: a plain list of people or IDs in `[sanitize] names_from`, and the
names of entries under the protected roots, as salted digests in ~/.phiward/names (nameindex.py).
Made-up names only."""

import io
import json
import os
import re
import subprocess
import sys

import pytest

from phiward import config, nameindex, promptscan
from phiward.sanitize import Sanitizer, SanitizerError


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """home/ with the protected root home/my data and the folder home/repo."""
    h = tmp_path.resolve() / "home"
    (h / "my data").mkdir(parents=True)
    (h / "repo").mkdir()
    (h / ".phiward").mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("PHIWARD_CONFIG", str(h / "user.toml"))
    return h


def cfg_with(home, listed=None):
    text = f'[protected_paths]\nroots = ["{home}/my data"]\n'
    if listed is not None:
        (home / "my data" / "list.txt").write_text(listed)
        text += f'[sanitize]\nnames_from = ["{home}/my data/list.txt"]\n'
    (home / "user.toml").write_text(text)
    return config.load(str(home / "repo"))


def ask(home, text, cwd=None):
    cwd = str(cwd or home / "repo")
    return promptscan.prompt_verdict(text, config.load(cwd), cwd)


# --- a plain list ---------------------------------------------------------------------------------

TITLED = "Example, Jane\nSampleton, Omar\n"  # below a title with a comma: still one name on each line
LISTS = [*(title + "\n" + TITLED for title in (
    "Patient Name (Last, First MI)", "Name (last, first middle)", "# Patient names, 2024 cohort", "Patients, all sites")),
         # a comma in the last column, with no quotes
         "mrn,last_name,first_name,note\n99900012,Example,Jane,seen, stable\n99912345,Sampleton,Omar,ok\n",
         "last_name,first_name,note\nExample,Jane,seen, stable\nSampleton,Omar,ok\n",
         # the names of rows, as R writes them; the last list has none, but a comma in its last column
         "patient_name\tsite\nP-01\tJane Example\tNorth\nP-02\tOmar Sampleton\tNorth\n",
         '"patient_name","site"\n"P-01","Jane Example","North"\n"P-02","Omar Sampleton","North"\n',
         'patient_name,site\n"Example, Jane",North, 2\n"Sampleton, Omar",North, 2\n',
         "Jane Example\nOmar Sampleton\n", "Example, Jane Q.\nSampleton, Omar\n",
         "mrn\tpatient_name\n99900012\tJane Q. Example\n99912345\tOmar Sampleton\n",
         "Last Name\tFirst Name\nExample\tJane\nSampleton\tOmar\n",
         "mrn,patient_name\n99900012,Jane Example\n99912345,\"Sampleton, Omar\"\n",
         "mrn,last_name,first_name\n99900012,Example,Jane\n99912345,Sampleton,Omar\n",
         "99900012 Jane Example\n99912345, Omar Sampleton\n",
         "patient\tdiagnosis\nJane Example\tHas An\nOmar Sampleton\tPatient\n",
         # a `/` that is no path, a header in one word, words and panels in other columns
         "99900012,Jane Example,01/02/1950\n99912345,Omar Sampleton,N/A\n",
         "patient_name\tstage\nJane Example\tI/II\nOmar Sampleton\tII\n",
         "PatientID,PatientName,Diagnosis\n1,Jane Example,Has An\n2,Omar Sampleton,Lung Cancer\n",
         "MRN,PatientName,Site Name\n99900012,Jane Example,North Clinic\n99912345,Omar Sampleton,\n",
         "Study ID,Full Name,Cancer Type,Panel\nA1,Jane Example,Lung Cancer,IMPACT468\nA2,Omar Sampleton,,\n",
         # a middle name in a column of its own or beside the first, with a header and without
         "first_name,middle_name,last_name\nJane,Quinn,Example\nOmar,,Sampleton\n",
         "MRN\tLast Name\tFirst Name\tMiddle Initial\n99900012\tExample\tJane\tQ\n99912345\tSampleton\tOmar\t\n",
         "last_name,first_name\nExample,Jane Q\nSampleton,Omar\n", "EXAMPLE,JANE Q\nSAMPLETON,OMAR\n",
         "Jane\tQuinn\tExample\nOmar\tBo\tSampleton\n",
         # a header in one word, in capitals, shortened
         "mrn,sex,firstname,lastname,site\n99900012,F,Jane,Example,Main Campus\n99912345,M,Omar,Sampleton,Main Campus\n",
         "MRN,DX,FIRSTNAME,MIDDLENAME,LASTNAME\n99900012,Lung Cancer,Jane,Quinn,Example\n99912345,,Omar,,Sampleton\n",
         "mrn,gender,fname,mi,lname\n99900012,Alpha,Jane,Q,Example\n99912345,Alpha,Omar,,Sampleton\n",
         # `MI` in a list without a header is a state
         "99900012,Jane Example,MI\n99912345,Omar Sampleton,MI\n",
         # columns named for a person in another way, and for other things
         "mrn,person,diagnosis\n99900012,Jane Example,Lung Cancer\n99912345,Omar Sampleton,Lung Cancer\n",
         "study_name,first_name,last_name\nalpha,Jane,Example\nalpha,Omar,Sampleton\n",
         "patient_name,site_name,last_visit\nJane Example,Main Campus,Third Floor\nOmar Sampleton,Main Campus,\n"]
SPELLED = ["Jane Example", "Example, Jane", "EXAMPLE^JANE", "jane_example", "JaneExample",
           "Jane Q. Example", "example.jane"]


@pytest.mark.parametrize("listed", LISTS)
def test_a_plain_list_of_people_masks_output_and_stops_prompts(home, listed):
    san = Sanitizer.from_config(cfg_with(home, listed))
    for name in SPELLED:
        assert san.clean(f"saw {name} today") == "saw <NAME> today", name
        assert san.clean(f"{name} 5 times, {name},0.31") == "<NAME> 5 times, <NAME>,0.31", name  # the number stays
        v = ask(home, f"is {name} in the table?")
        assert v.blocked and v.kinds == ("<NAME>",) and "xample" not in v.why, (name, v)
    assert san.clean('{"text": "seen\\nJane Example\\n"}') == '{"text": "seen\\n<NAME>\\n"}'
    for text in ("Jane has an example", "the patient name, the first and last name", "Omar",
                 "a lung cancer cohort", "the cancer type column", "run on IMPACT468 today",
                 "samples from the main campus", "the third floor", "alpha"):
        assert san.clean(text) == text and not ask(home, text).blocked, text


@pytest.mark.parametrize("line,out", [
    ("12,Jane,Example,F,0.31", "12,<NAME>,<NAME>,F,0.31"), ("Example,Jane,1,F", "<NAME>,<NAME>,1,F"),
    ("Jane Example  F  62", "<NAME>  F  62"), ("Example, Jane Q, F, 62", "<NAME>, F, 62"), ("Jane Q. Example 7", "<NAME> 7")])
def test_the_cells_beside_a_listed_name_stay_in_their_columns(home, line, out):
    assert Sanitizer.from_config(cfg_with(home, LISTS[0])).clean(line) == out


def test_a_short_name_is_found_in_one_word_only_in_mixed_case(home):
    san = Sanitizer.from_config(cfg_with(home, "Ma Le\nKe Li\nJane Roe\n"))
    for text in ("sex is male", "Male", "files like this"):
        assert san.clean(text) == text and not ask(home, text).blocked, text
    assert san.clean("MaLe.pdf Li_Ke janeroe") == "<NAME>.pdf <NAME> <NAME>"


def test_a_plain_list_of_ids_masks_output_and_stops_prompts(home):
    san = Sanitizer.from_config(cfg_with(home, "specimen,panel,name\nKAPPA-77X1,HEME400,\n"))
    assert san.clean("see kappa_77x1, HEME400") == "see <NAME>, HEME400"
    san = Sanitizer.from_config(cfg_with(home, "KAPPA-77X1\nPATIENT-0001\n"))
    assert ask(home, "see PATIENT-0001 now").kinds == ("<NAME>",)
    assert san.clean("see kappa_77x1 now") == "see <NAME> now"
    assert ask(home, "see kappa_77x1 now").kinds == ("<NAME>",)


@pytest.mark.parametrize("header,line", [
    ("sample\tpath", "no such file or path"), ("id\tfile", "cannot open file x.txt"),
    ("Sample ID\tFile Path", "the file path is wrong")])
def test_the_header_of_an_index_file_is_no_name(home, header, line):
    san = Sanitizer.from_config(cfg_with(home, f"{header}\n1\t/tmp/ZedStudy9/ZedRun_77/x.bam\n"))
    assert san.clean(line) == line and not ask(home, line).blocked


@pytest.mark.parametrize("listed", ["12\n--\n", "PT8\nPT9\n"])
def test_a_list_with_nothing_to_mask_is_refused_with_what_to_do(home, listed):
    with pytest.raises(SanitizerError, match=r"nothing to mask.*8 characters, or 6 with three digits.*\[sanitize\] patterns"):
        Sanitizer.from_config(cfg_with(home, listed))


# --- entry names in prompts ----------------------------------------------------------------------

def test_a_long_entry_name_in_a_prompt_is_stopped(home):
    for n in ("PT99A0012", "cohort27-B", "Example_Jane"):
        (home / "my data" / "deep" / n).mkdir(parents=True)
    (home / "my data" / "visit3_kappa.csv").write_text("x\n")
    cfg_with(home)
    for text in ("why does PT99A0012 fail?", "open cohort27_b", "read visit3_kappa.csv",
                 "compare visit3-kappa", "is Example_Jane done?"):
        v = ask(home, text)
        assert v.blocked and v.kinds == ("<ENTRY>",), (text, v)


def test_an_everyday_entry_name_is_no_reason_to_stop(home):
    everyday = ["README.md", "Makefile", "read_counts.txt", "SampleSheet.csv", "raw_data", "run2",
                "hg19.fa", "2024", "20240115", "lymphoma_kappa", "PT7", "counts.h5ad", "genes.gff3", "tables.csv.bz2"]
    for n in everyday:
        (home / "my data" / n).write_text("x\n")
    cfg_with(home)
    for n in everyday:
        assert not ask(home, f"please look at {n} next").blocked, n


# --- the stored index ----------------------------------------------------------------------------

def test_the_index_holds_digests_and_no_name(home):
    (home / "my data" / "PT99A0012").mkdir()
    cfg = cfg_with(home, "Jane Example\nFAKE-PT-0001\n")
    assert nameindex.refresh(cfg)
    folder = home / ".phiward" / "names"
    files = list(folder.iterdir())
    assert len(files) == 1 and oct(files[0].stat().st_mode & 0o777) == "0o600"
    text = files[0].read_text().lower()
    assert not [w for w in ("jane", "example", "pt99a0012", "fake", "my data") if w in text]


def test_a_name_that_a_rule_knows_is_left_out_of_the_index(home):
    """The gateway shows such a name as the rule's placeholder whether it exists or not; the
    index must not tell more."""
    (home / "my data" / "P-9990001-T01-IM6").mkdir()
    (home / "user.toml").write_text(f'[protected_paths]\nroots = ["{home}/my data"]\n'
                                    '[sanitize]\npacks = ["genomics", "msk"]\n')
    cfg = config.load(str(home / "repo"))
    assert not nameindex.build(cfg).spans("see P-9990001-T01-IM6")


def test_a_session_can_read_the_index_and_not_write_it(home):
    """The masks of its shell output run inside the sandbox (shellmask)."""
    from phiward import hidden, install
    cfg, names = cfg_with(home), str(home / ".phiward" / "names")
    assert names not in hidden.paths(None, cfg, session=True)
    fs = install.wiring(cfg)["sandbox"]["filesystem"]
    assert "~/.phiward" in fs["denyWrite"] and "~/.phiward" not in fs["denyRead"]


def test_the_session_start_hook_makes_the_index_anew(home):
    cfg_with(home)
    assert not ask(home, "see PT99A0012").blocked  # made here, before the entry exists
    (home / "my data" / "PT99A0012").mkdir()
    r = subprocess.run([sys.executable, "-m", "phiward", "session-note", "claude"],
                       input=json.dumps({"hook_event_name": "SessionStart", "source": "startup",
                                         "cwd": str(home / "repo")}),
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert ask(home, "see PT99A0012").kinds == ("<ENTRY>",)


def start(home, monkeypatch):
    """What the session-start hook says to the person."""
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cwd": str(home / "repo")})))
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    from phiward import session_note
    session_note.main(["claude"])
    return json.loads(out.getvalue()).get("systemMessage", "")


def test_a_list_cut_at_the_time_limit_is_said_at_the_start(home, monkeypatch):
    for i in range(3000):  # the limit also holds inside one folder
        (home / "my data" / f"FAKE-PT-{i:04}").touch()
    cfg = cfg_with(home)
    assert nameindex.CUT_NOTE not in start(home, monkeypatch)
    assert nameindex.build(cfg, budget=0.003).cut
    monkeypatch.setattr(nameindex, "BUDGET", 0)
    assert nameindex.CUT_NOTE in start(home, monkeypatch)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every folder")
@pytest.mark.parametrize("gone", [False, True])
def test_a_root_that_cannot_be_listed_is_said_at_the_start(home, monkeypatch, gone):
    cfg_with(home)
    root = home / "my data"
    root.rmdir() if gone else root.chmod(0)
    try:
        assert nameindex.CUT_NOTE in start(home, monkeypatch)
    finally:
        gone or root.chmod(0o700)


def test_an_index_that_cannot_be_made_anew_is_not_used(home, monkeypatch):
    cfg_with(home, "Jane Example\n")
    start(home, monkeypatch)
    (home / "my data" / "list.txt").write_bytes("Omar Sampleton\nJosé Example\n".encode("latin-1"))
    start(home, monkeypatch)
    v = ask(home, "hello")
    assert v.blocked and "a names file cannot be read" in v.why


def test_an_unreadable_index_stops_the_prompt(home):
    cfg = cfg_with(home)
    nameindex.refresh(cfg)
    f = next((home / ".phiward" / "names").iterdir())
    f.write_text("{")
    os.chmod(home / ".phiward" / "names", 0o500)  # and it cannot be made anew
    try:
        assert ask(home, "hello").blocked
    finally:
        os.chmod(home / ".phiward" / "names", 0o700)


# --- a protected path in other spellings -----------------------------------------------------------

@pytest.mark.parametrize("text", [
    "open ~/my data/FAKE-PT-0099/a.csv please", "open ~/my\\ data/FAKE-PT-0099 please", "open '../my data/FAKE-PT-0099/a.csv' please",
    "open $HOME/my data/FAKE-PT-0099.csv", "open HOME/my data/FAKE-PT-0099.csv"])
def test_a_new_name_below_a_folder_with_a_space_is_stopped_in_each_spelling(home, text):
    cfg_with(home)
    v = ask(home, text.replace("HOME/my", f"{home}/my") if "$" not in text else text)
    assert v.blocked and v.kinds == ("<ENTRY>",), v


@pytest.mark.parametrize("text", ["load my data and plot it", "my data/plot ratio", "~/my dataset", "~/my dataset/FAKE-PT-0099",
                                  "open ~/my data/a.csv please", "open ../my data/a.csv please"])
def test_words_like_the_folder_are_no_reason_to_stop(home, text):
    cfg_with(home)
    assert not ask(home, text).blocked


# --- values of a list's table that stand without a label ------------------------------------------

# made up, and most of the names are ordinary words too
OWN = [("99900012", "Grace", "Hill", "1950-01-02"), ("00912345", "Mark", "Young", "1961-11-30"),
       ("99967890", "Omar", "Sampleton", "1948-07-04"), ("99954321", "Li", "Page", "1972-02-28")]
MRN, FIRST, LAST, DOB = (list(c) for c in zip(*OWN))
TABLES = {"csv": "mrn,first_name,last_name,dob\n" + "".join(",".join(r) + "\n" for r in OWN),
          "whole names": "MRN\tPatient Name\tDate of Birth\n" + "".join(
              f"{m}\t{la}, {f}\t{int(d[5:7])}/{int(d[8:])}/{d[:4]}\n" for m, f, la, d in OWN)}
BARE = [  # (what a program prints, the values in it)
    (str(MRN), MRN), (str([int(m) for m in MRN]), [m.lstrip("0") for m in MRN]),
    ("99900012.0 9.9967890e+07", ["99900012", "9.9967890e+07"]), ("c(99900012L, 99954321L)", MRN[::3]),
    ("reports/99900012_scan.pdf", MRN[:1]),
    (str(DOB), DOB), ("[Timestamp('1950-01-02 00:00:00'), datetime.date(1961, 11, 30)]", ["1950-01-02", "1961, 11, 30"]),
    ("01/02/1950 7/4/48 19610930 19611130", ["01/02/1950", "7/4/48", "19611130"]),
    ("28 Feb 1972; January 2, 1950", ["28 Feb 1972", "January 2, 1950"]),
    (str(LAST), LAST), (str(FIRST), FIRST), ('[1] "Hill"  "Young"', LAST[:2]), ("Hill   Young   Page\n   3       1      9", LAST[:2]),
    (str([r[:3] for r in OWN]), [v for r in OWN for v in r[:3]]), ("HILL_GRACE.txt", ["HILL", "GRACE"]),
    ("Grace B. Hill", ["Grace", "Hill"]),
    ("\n".join(LAST), LAST), ("\n".join(f"  {n:<12} 0.31  TP53" for n in LAST), LAST),
    ('[\n' + "\n".join(f'  "{n}",' for n in FIRST) + "\n]", FIRST),
    ("\n".join(f"{7 ** i},{n},EGFR" for i, n in enumerate(LAST)), LAST),
    ("\n".join(f"{7 ** i}\t{n}" for i, n in enumerate(FIRST)), FIRST),
    ("\n".join(f"{i} {n:>12}" for i, n in enumerate(LAST)), LAST), ("\n".join(["3,Hill"] * 3), ["Hill"]),
    ("\n".join(["Hill"] * 3), ["Hill"]),
    # a midnight as Excel, .NET and Oracle write it
    ("1/2/1950 0:00, 1/2/1950 12:00:00 AM, 02-JAN-50", ["1/2/1950", "02-JAN-50"]),
    # the first and the last name of one person, on two lines and with a key between them
    ('[\n  [\n    99900012,\n    "Grace",\n    "Hill",\n    "1950-01-02"\n  ]\n]', ["Grace", "Hill"]),
    ("- fn: Grace\n  ln: Hill", ["Grace", "Hill"]), ("-[ RECORD 1 ]\nfn | Grace\nln | Hill", ["Grace", "Hill"]),
    ("<TD>Grace</TD>\n<TD>Hill</TD>", ["Grace", "Hill"]), ("INFO given=Grace family=Hill gene=EGFR", ["Grace", "Hill"]),
    ("Patient(mrn=99900012, first='Grace', last='Hill')", ["Grace", "Hill"]),
]
FINE = ["Grace period: 3 days", "Mark each file as Young or old", "chr7:99900012-99900112", "chr7\t99900012\t99900112",
        "0.99900012", "commit a99900012f", "1950-01-02 13:45:10 INFO started", "199900012", "young hill page",
        "Page 1\nSummary\nPage 2", "Hill\nplot\nYoung\nscore", "[30, 41, 1950]", "\n".join(f"LATIN PAGE LETTER {c}" for c in "ABCD"),
        "Mark = 1\nGrace(2)\n", "Mark\nHill", "Grace, status=Young"]


def shown(home, text, make=None):
    from phiward import sanitize
    cfg = config.load(str(home / "repo"))
    lines = sanitize.Lines(sanitize.TextTable((make or sanitize.text_sanitizer)(cfg)))
    return "\n".join(out for _line, out in lines.read(text.split("\n")))


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize("text,values", BARE)
def test_a_value_of_the_table_is_masked_without_a_label(home, table, text, values):
    cfg_with(home, TABLES[table])
    for make in (None, Sanitizer.from_config):  # a session's output, the gateway's
        out = shown(home, text, make)
        assert not [v for v in values if v in out], out
    assert ask(home, text).blocked


@pytest.mark.parametrize("text", FINE)
def test_a_value_that_is_also_an_ordinary_word_or_number_stays(home, text):
    cfg_with(home, TABLES["csv"])
    assert shown(home, text) == text and not ask(home, text).blocked


def test_a_name_printed_slowly_is_masked_from_the_third_line(home):
    from phiward import sanitize
    cfg_with(home, TABLES["csv"])
    lines = sanitize.Lines(sanitize.TextTable(sanitize.text_sanitizer(config.load(str(home / "repo")))))
    out = [o for name in LAST for ready in (lines.feed(name), lines.rest()) for _t, _l, o in ready]
    assert out == LAST[:2] + ["<NAME>"] * 2


def table(sep, quote="", numbered=False, short=False, day=lambda d: d):
    """OWN as a program writes it; `numbered`: with R's row names, `short`: the header has no cell for them."""
    rows = [("mrn", "first_name", "last_name", "dob")] + [(*r[:3], day(r[3])) for r in OWN]
    return "".join(sep.join(quote + c + quote for c in (([] if short and not i else [str(i or "")]) if numbered else []) + list(r))
                   + "\n" for i, r in enumerate(rows))


FORMS = {"R, tab": table("\t", '"'), "R, tab, row names": table("\t", '"', True, True), "R, tab, bare": table("\t", "", True, True),
         "R, csv": table(",", '"', True), "psql -A": table("|"), "semicolon": table(";", '"'), "comma and space": table(", "),
         "a comma at each end": table(",").replace("\n", ",\n").replace("dob,\n", "dob\n"),
         "Excel": table(",", day=lambda d: f"{int(d[5:7])}/{int(d[8:])}/{d[:4]} 0:00"), "UTC": table(",", day=lambda d: d + "T05:00:00Z"),
         ".NET": table(",", day=lambda d: f"{int(d[5:7])}/{int(d[8:])}/{d[:4]} 12:00:00 AM")}


@pytest.mark.parametrize("form", FORMS)
def test_the_table_is_read_in_each_common_form(home, form):
    cfg_with(home, FORMS[form])
    assert shown(home, "[99900012, 912345]\nx 1950-01-02 y 1961-11-30\nHill, Grace\nYoung, Mark") == \
        "[<MRNID>, <MRNID>]\nx <DATE> y <DATE>\n<NAME>\n<NAME>"


@pytest.mark.parametrize("name", ["O'Brien", "Garcia-Lopez", "De La Cruz"])
@pytest.mark.parametrize("text", ["{}\nHill\nYoung", "Hill\n{}\nYoung\nPage", "1,{}\n17,Hill\n170,Young", "{}, Sean"])
def test_a_last_name_in_parts_is_found_in_a_column(home, name, text):
    cfg_with(home, TABLES["csv"] + f"99944444,Sean,{name},1939-09-09\n")
    out = shown(home, text.format(name))
    assert not re.search(r"[A-Z][a-z]", out) and "<NAME>" in out, out


@pytest.mark.parametrize("listed,said", [
    ("mrn,first_name,last_name,dob\n99900012,Grace,Hill,1950\n", ["dob"]),
    ("mrn;birth date\nM-9990;Jan 1950\nM-9991;Nov 1961\n", ["mrn", "birth date"]),
    ("mrn,last_name,dob\n,Hill,\n,Young,\n", []), (TABLES["csv"], []), ("Jane Example\nOmar Sampleton\n", [])])
def test_doctor_names_a_column_of_the_table_that_is_not_read(home, capsys, listed, said):
    from phiward import doctor
    cfg_with(home, listed)
    doctor.main([])
    out = capsys.readouterr().out
    assert re.findall(r"no value of its column `([^`]*)`", out) == said and "M-9990" not in out and "Hill" not in out


@pytest.mark.parametrize("entries, listed, extra, said", [
    (["PT7", "AB12.bam", "HN_07", "1234"], None, "", ["4 under the protected paths"]),
    ([], "patient_id,site\nPT7,North\nJD1,North\nFAKE-PT-0001,North\n", "", ["2 in [sanitize] names_from entry 1"]),
    (["PT7"], "PT8\nPT9\nFAKE-PT-0001\n", "", ["1 under the protected paths", "2 in [sanitize] names_from entry 1"]),
    # found already, or no ID by its form: a year, a date, a run, a genome, a word
    (["FAKE-PT-0001", "2026", "202612", "20261229", "run1", "hg19", "chr7", "S1", "relapse"], None, "", []),
    # a rule finds them, or the user recorded that the data has none
    (["PT7", "HN_07"], "PT8\nFAKE-PT-0001\n", "patterns = ['\\b(?:PT|HN-)[0-9]+\\b => <SUBJECTID>']\n", []),
    (["PT7"], "PT8\nFAKE-PT-0001\n", 'subjects = "none"\n', []),
])
def test_doctor_warns_of_short_ids_that_output_shows(home, capsys, entries, listed, extra, said):
    from phiward import doctor
    for n in entries:
        (home / "my data" / n).mkdir()
    cfg_with(home, listed)
    with open(home / "user.toml", "a") as fh:
        fh.write(("" if listed else "[sanitize]\n") + extra)
    doctor.main([])
    out = capsys.readouterr().out
    assert re.findall(r"WARNING: short IDs .*?: (\d+ .*?)\. ", out) == said and out.count("short IDs") == len(said)
    assert not re.search(r"PT[89]|HN_07|JD1", out)  # a count, never a name
