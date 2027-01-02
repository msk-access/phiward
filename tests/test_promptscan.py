"""The prompt scan (promptscan.py): would the sanitizer change the prompt? Every value here is
made up (FAKE-PT-0001, P-9990001-T01-IM6); the user config is a tmp file named by
PHIWARD_CONFIG, with HOME in a tmp folder."""

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from helpers import needs_confine
from phiward import config, inventory, promptscan, sanitize

MSK = '[sanitize]\npacks = ["genomics", "msk"]\n'


@pytest.fixture()
def place(tmp_path, monkeypatch):
    """home/ with the root home/data (FAKE-PT-0001.txt in it), and home/repo, the working
    folder, with src/main.py and a link `leak` to the file in the root."""
    t = tmp_path.resolve()
    home = t / "home"
    data = home / "data"
    (data / "FAKE-PT-0001").mkdir(parents=True)
    (data / "FAKE-PT-0001.txt").write_text("SECRET-CONTENT-0001\n")
    repo = home / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "main.py").write_text("print('hi')\n")
    os.symlink(data / "FAKE-PT-0001.txt", repo / "leak")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)

    def verdict(text, user="", cwd=repo, repo_cfg=None, roots=(data,)):
        cfg_file = t / "user.toml"
        listed = ", ".join(f'"{r}"' for r in roots)
        cfg_file.write_text(f"[protected_paths]\nroots = [{listed}]\n" + user)
        monkeypatch.setenv("PHIWARD_CONFIG", str(cfg_file))
        if repo_cfg is not None:
            (repo / ".phiward.toml").write_text(repo_cfg)
        cfg = config.load(str(cwd))
        return promptscan.prompt_verdict(text, cfg, str(cwd))

    verdict.home, verdict.data, verdict.repo = home, data, repo
    return verdict


ORDINARY = [
    "Add a --verbose flag to the CLI and update the tests",
    "why does pytest fail on test_parse with a KeyError?",
    "see pages 2–3 of the design doc",                      # an en dash (Review 3 H1)
    "why does Sample7.sorted.bam fail at chr1:1234567",     # details, positions (default packs)
    "the run printed 12345678 reads",
    "FAKE-PT-0007",                                         # looks like one, but names no entry
    "rename @src/main.py and fix @pytest.fixture usage; bump @types/node",
    "push to git@x.org:a/b.git, see https://x.org/a/b",
    "git status shows src/main.py modified",
    "use hg19-1000g and py39-2023 on node c01-1234", "the tensor is 512 512 1024",
    "how many MRN in 100000 rows?", "last_name: VARCHAR", "patient: Patient = PATIENT_ONE",
    "PATIENT: see the README", "df[df.dob < '1950-01-02']",
    "review MR #12345 and MR# 1234", "clone mail:git@host.org:a/b.git", "ssn = row[3]", "pt_name: str",
    "accession NM_000546.6 and GSE99-hg38", "TCGA-02-0001 is public", "CVE-2021-44228",
    '{"full_name": "FAKEORG/made-up-repo", "private": false}',  # of a GitHub repository
    '{"first": 1, "last": "10"}', '{"first": "step one"}', "first: Monday", 'fname = "Data"', "fname: Path",
]


@pytest.mark.parametrize("text", ORDINARY)
def test_ordinary_prompts_clear(place, text):
    v = place(text)
    assert not v.blocked and v.kinds == () and v.why == ""


def test_pack_ids_and_user_patterns_block(place):
    v = place("check P-9990001-T01-IM6 please", MSK)
    assert v.blocked and v.kinds == ("<SAMPLEID>",)
    assert not place("check P-9990001-T01-IM6 please").blocked  # msk is not a default
    user = "[sanitize]\npatterns = ['ZQX-FAKE\\d+ => <CODE>']\n"
    assert place("see ZQX-FAKE42", user).kinds == ("<CODE>",)
    # a user rule is an identifier whatever its placeholder (Review 3 H2)
    v = place("see ZQX123", "[sanitize]\npatterns = ['ZQX\\d+ => <BAMFILE>']\n")
    assert v.blocked and v.kinds == ("<BAMFILE>",)


@pytest.mark.parametrize("text,kind", [
    ("is MRN 99900012 in the table?", "<MRNID>"), ("Patient: Jane Example was seen", "<NAME>"),
    ("DOB: 1950-01-02", "<DATE>"), ("call (212) 555-0143", "<PHONENO>"),
    ("mail jane@example.org about it", "<EMAILADDR>"), ("block S99-00012", "<ACCESSIONID>"),
    ("ssn 123-45-6789", "<SSNID>"),
    *[(t, "<SSNID>") for t in ("SSN: 123 45 6789", "ssn=123456789", "Social Security Number 123 45 6789",
                               '{"ssn": "123456789"}')],
    *[(t, "<EMAILADDR>") for t in ("mailto:jane@example.org", "email:o.sampleton+x@example.org")],
    *[(t, "<ACCESSIONID>") for t in ("Accession: S 98-54321", "acc# mfa98-12", "accession_number=S98-543",
                                     "see SP-98-54321")],
    # a label as code, notes and exports write it
    *[(t, "<MRNID>") for t in (
        'df[df["mrn"] == "99900012"]', "df.query('mrn == 99900012')", "WHERE mrn IN (99900012, 99900013)",
        "**MRN:** 99900012", "MRN number: 99900012", "Medical Record Number (MRN): 99900012",
        "patientMRN: 99900012", '{\\"mrn\\": \\"99900012\\"}', "<mrn>99900012</mrn>", "MRN: 12345",
        "MRN: 999000123456", "MR# 99912345 was seen", "MR #: 99912345")],
    *[(t, "<DATE>") for t in ("**DOB:** 1950-01-02", '{"dateOfBirth": "1950-01-02"}', "DOB: 02-JAN-50",
                              'df["dob"] == "1950-01-02"')],
    *[(t, "<PHONENO>") for t in ("phone_number: 2125550143", "phone: +12125550143", "tel 212 555 0143", "Tel. 2125550143", "Ph.: 2125550143",
                                 "call +1 212 555 0143")],
    *[(t, "<NAME>") for t in ("Patient: JANE EXAMPLE", "Patient Name: EXAMPLE, JANE", '{"last_name": "EXAMPLE"}',
                              'df["last_name"] == "Example"', "**Patient:** Jane Example", "lastName: Example",
                              "pt name: Omar Sampleton", "pt_name=SAMPLETON", '{"first": "Jane"}', '{\n  "last": "EXAMPLE"\n}',
                              "{'fname': 'Jane'}", '{\\"first\\":\\"Jane\\"}')],
    # a cell under a header that is such a label
    ("why does this fail?\nmrn,assay\n99900012,IM6", "<MRNID>"),
    ("n\tlast_name\n2\tExample", "<NAME>"),
    ("why?\n0    99900012\nName: mrn, dtype: object", "<MRNID>"), ("| dob | n |\n|---|---|\n| 1/2/50 | 2 |", "<DATE>")])
def test_a_labelled_identifier_blocks_whatever_the_packs(place, text, kind):
    for user in ("", '[sanitize]\npacks = ["msk"]\n'):
        v = place(text, user)
        assert v.blocked and v.kinds == (kind,) and "99900012" not in v.why, v


@pytest.mark.parametrize("mark", ["​", "⁠", "­", "\U000E0041", "️",
                                  "\U000E0100", "͏", "ㅤ", "ﾠ", "ᅟ"],
                         ids=lambda m: f"U+{ord(m):04X}")
def test_a_pack_id_with_an_invisible_mark_blocks(place, mark):
    v = place(f"check P-999{mark}0001-T01-IM6 please", MSK)
    assert v.blocked and v.kinds == ("<SAMPLEID>",)


MRN8 = "[sanitize]\nmrn_digits = 8\n"


@pytest.mark.parametrize("text", [
    "99900012", "check these:\n  00099917\n", "'99900012'", "99917.0",  # pandas drops the zeros
    "rowA\t99900012\tIM6\t0.31", "12\t99900012\tIM6", "chr7\t55249071\tC\tT\t99900012",
    "chr7\t55249071\t55249072\t99900012", "chr7\t99912345\t99900012"])
def test_a_number_of_the_sites_mrn_length_alone_or_in_a_cell_blocks(place, text):
    assert not place(text).blocked  # only with the setting
    v = place(text, MRN8)
    assert v.blocked and v.kinds == ("<MRNID>",) and "999" not in v.why


@pytest.mark.parametrize("text", [
    "chr7:55249071", "chr7\t55249071\tC\tT", "7\t55249071\t.\tC\tT", "X\t10000001\t10000301\tpeak",
    "EGFR\t1956\tGRCh37\t7\t55249071\t55249071\t+", "the run printed 12345678 reads",
    "KeyError: '99900012'", "9990001", "999000123", "rowA\t12345678.5"])
def test_a_position_or_another_number_does_not_block(place, text):
    assert not place(text, MRN8).blocked


def test_dates_block_when_the_dates_pack_is_on(place):
    assert not place("the 2026-11-22 release").blocked
    on = '[sanitize]\npacks = ["genomics", "dates"]\n'
    assert place("the 2026-11-22 release", on).kinds == ("<DATE>",)


def test_a_repo_pattern_does_not_block_and_a_repo_root_does(place):
    pat = "[sanitize]\npatterns = ['ZQX-FAKE\\d+ => <CODE>']\n"
    # [sanitize] patterns are USER_ONLY: a repo file's are ignored
    assert not place("see ZQX-FAKE42", repo_cfg=pat).blocked
    assert place("see ZQX-FAKE42", pat).blocked
    other = place.home / "other"
    other.mkdir()
    v = place(f"open {other}/FAKE-PT-0009/x",
              repo_cfg=f'[protected_paths]\nroots = ["{other}"]\n')
    assert v.blocked and v.kinds == ("<ENTRY>",)


REMOTE = '[remote]\nroots = ["/fake/hpc/phi"]\n'


@pytest.mark.parametrize("text", [
    "Our tables are in ~/data. Say hello.", "what is in {d}", "wc -l ~/data/cohort.maf", "Run this: phiward run -- wc -l {d}/cohort.maf",
    "open $HOME/data/run/raw_data.tsv", "../data/2024/README.md", "diff {d}/a {d}/b", "why is '{d}/my table.csv' empty",
    "tail /fake/hpc/phi/logs/count.err on the cluster", "load ~/data/counts.h5ad", 'pd.read_csv("../data/cohort.maf", skiprows=12)',
    "see ~/data/cohort.maf:12 and ../data/cohort.maf:120:4, or {d}/cohort.maf#L10", "cp ~/data/cohort.maf out/run1234.csv", "wc -l ~/data/cohort.maf 2>/dev/null",
    "copy ~/data/cohort to results/run12.csv", "~/data/cohort 2.5 GB, 12 files", "ls ~/data out/run12", "`~/data/cohort.maf | head -12`",
    "https://example.org/data/x1 and ../src/a1.py", "'@{d}/cohort.maf' and see:@{d}/cohort.maf"])
def test_a_protected_path_with_everyday_names_is_sent(place, text):
    v = place(text.replace("{d}", str(place.data)), REMOTE)
    assert not v.blocked and v.why == "", v


@pytest.mark.parametrize("path", [
    "{d}/%s/x", "~/data/%s/x", "$HOME/data/sub/%s", "${HOME}/data/%s.txt", "../data/%s", "'{d}/%s'", "--in=~/data/%s.maf", "(see {d}/%s).",
    "/fake/hpc/phi/%s.bam", "hpc:/fake/hpc/phi/%s", 'pd.read_csv("../data/%s.csv")', "--in=../data/%s/x", "[t](../data/%s/x)", "../data/part=%s/x",
    "{d}/New Folder/%s/x.csv", 'read("{d}/new folder/%s.csv")', "../data/New\\ Folder/%s/x", 'read("../data/new folder/%s/x")', "~/data/a/%s/../b",
    '"wc -l ../data/%s/x" for me'])
def test_a_name_that_may_be_an_id_blocks_in_a_protected_path(place, path):
    """Also one that is not among the names listed at the session's start: only FAKE-PT-0001 is there."""
    for name in ("FAKE-PT-0001", "FAKE-PT-0099", "99900012", "p001", "PT7", "P1", "sub-01", "1950-01-02", "20011234", "Example_Jane", "EXAMPLE_JANE",
                 "Example_Jane_notes", "McExample-Jane", "Example_J", "O'Example_Jane"):
        v = place(f"open {path % name} please".replace("{d}", str(place.data)), REMOTE)
        assert v.blocked and v.kinds == ("<ENTRY>",) and name not in v.why, (name, v)


@pytest.mark.parametrize("path", ["{d}/%s/x", "~/data/%s.csv", "'{d}/%s'", 'pd.read_csv("../data/%s")', 'open("{d}/new folder/%s")', "/fake/hpc/phi/New Folder/%s.bam"])
@pytest.mark.parametrize("name", ["Example Jane", "PT 7"])
def test_a_name_with_a_space_blocks_in_a_protected_path(place, path, name):
    v = place(f"open {path % name} please".replace("{d}", str(place.data)), REMOTE)
    assert v.blocked and v.kinds == ("<ENTRY>",) and name not in v.why, v


def test_a_relative_path_and_one_through_a_link_count(place):
    os.symlink(place.data, place.repo / "tables")
    for text, cwd in (("open data/FAKE-PT-0001/x", place.home), ("see `data/FAKE-PT-0099/x`:", place.home),
                      ("open tables/99900012/x.csv", place.repo)):
        assert place(text, cwd=cwd).kinds == ("<ENTRY>",), text
    assert not place("look at ./leak, and at (./tables).").blocked  # the ID in the link's target is not in the prompt


@pytest.mark.parametrize("text", [
    "@{d}/cohort.maf", "@~/data/cohort.maf", "sum up @../data/cohort.maf, please", 'look at @"{d}/x y"', "@{d}/cohort.maf#L1-5", "look at\n@{d}\n",
    "@{d}/", "look\u00a0@{d}/./cohort.maf", "@~/repo/../data/cohort.maf", "@./leak", "@leak", "what is in @leak?", "read @leak!", "(see @leak)", "@leak; go",
    'explain "please check @~/data/cohort.maf and reply"', 'say "look at @leak"', "run `wc @../data/cohort.maf x`"])
def test_an_at_sign_before_a_protected_path_blocks(place, text):
    """Claude Code sends what such a file holds, or a folder's list, by itself (measured with 2.1.327)."""
    v = place(text.replace("{d}", str(place.data)))
    assert v.blocked and "<PROTECTED>" in v.kinds and "@" in v.why, v


def test_derived_roots_do_not_count(place):
    """A root inside a git work tree makes its .git protected; the scan uses the configured
    roots and patterns only (Review 3 M2, D3)."""
    (place.repo / ".git").mkdir()
    inner = place.repo / "data"
    inner.mkdir()
    v = place("why is .git/index.lock there", roots=(place.data, inner))
    assert not v.blocked
    # the .git is a derived root, which output masking protects
    assert str(place.repo / ".git") in config.load(str(place.repo)).all_roots
    assert place("see data/FAKE-PT-0001/x", roots=(place.data, inner)).blocked


def test_names_of_a_list_and_of_entries_block(place, tmp_path):
    names = tmp_path / "names.tsv"
    names.write_text("1\t/x/FAKE-PT-0007/y\n")
    user = f'[sanitize]\nnames_from = ["{names}"]\n'
    assert place("see FAKE-PT-0007", user).kinds == ("<NAME>",)
    assert place("see FAKE-PT-0001", user).kinds == ("<ENTRY>",)


def test_fails_closed_with_a_reason(place, monkeypatch, tmp_path):
    missing = tmp_path / "gone.toml"
    v = place("hello", f'[sanitize]\npacks = ["{missing}"]\n')
    assert v.blocked and "gone.toml" in v.why and v.why.endswith(config.DOCTOR_STEP + ".")
    v = place("hello", "[sanitize\n")
    assert v.blocked and "config" in v.why and v.why.endswith(config.DOCTOR_STEP + ".")
    v = place("hello", repo_cfg="[sanitize\n")
    assert v.blocked and "repo config" in v.why and v.why.endswith(config.DOCTOR_STEP + ".")
    (place.repo / ".phiward.toml").unlink()
    v = place("x" * (promptscan.MAX_BYTES + 1))
    assert v.blocked and "too long" in v.why
    monkeypatch.setattr(sanitize.Sanitizer, "clean", lambda *a, **k: 1 / 0)
    v = place("hello")
    assert v.blocked and "could not run" in v.why


def test_withheld_text_blocks(place):
    v = place("see P%2D9990001%2DT01%2DIM6", MSK)
    assert v.blocked and v.kinds


SECRETS = ("FAKE-PT", "9990001", "ZQX", "x y", "2026-11-22", "leak", "fake/hpc")


@pytest.mark.parametrize("text,user", [
    ("check P-9990001-T01-IM6", MSK), ("see ZQX-FAKE42", "[sanitize]\npatterns = ['ZQX-FAKE\\d+ => <CODE>']\n"),
    ("open ~/data/FAKE-PT-0001/x", ""), ('@"{d}/x y"', ""), ("look at @./leak", ""),
    ("the 2026-11-22 release", '[sanitize]\npacks = ["dates"]\n'),
    ("cat /fake/hpc/phi/FAKE-PT-0001.bam", '[remote]\nroots = ["/fake/hpc/phi"]\n'),
    ("see P%2D9990001%2DT01%2DIM6", MSK),
])
def test_kinds_and_why_never_hold_input_text(place, text, user):
    v = place(text.replace("{d}", str(place.data)), user)
    assert v.blocked
    said = v.why + " ".join(v.kinds)
    assert not any(s in said for s in SECRETS) and str(place.data) not in said


# --- the corpus: ordinary prompts clear, made-up identifiers and paths block ---------------------

DATA = Path(__file__).with_name("data")
CORPUS = [ln for f in ("prompt_corpus.txt", "prompt_corpus_second.txt")
          for ln in (DATA / f).read_text(encoding="utf-8").splitlines()
          if ln.strip() and not ln.startswith("#")]
# Pack rules that hit ordinary prompts: each is a pack follow-up (it over-masks output too),
# never a filter in the scan. <DATE> blocks by design when the dates pack is on.
KNOWN_PACK_FOLLOW_UPS: set = set()
BY_DESIGN = {"<DATE>"}


def test_the_corpus_is_big_enough():
    assert len(CORPUS) >= 350 and len(set(CORPUS)) == len(CORPUS)


def test_no_ordinary_prompt_blocks_with_the_default_packs(place):
    hits = [(t, place(t).kinds) for t in CORPUS if place(t).blocked]
    assert hits == []


def test_no_ordinary_prompt_blocks_with_the_msk_pack(place):
    hits = [(t, place(t, MSK).kinds) for t in CORPUS if place(t, MSK).blocked]
    assert hits == []


def test_ordinary_prompts_hit_only_the_known_rules_with_every_pack(place):
    every = '[sanitize]\npacks = ["genomics", "msk", "dates"]\n'
    hits = {t: place(t, every).kinds for t in CORPUS}
    unknown = {t: k for t, k in hits.items()
               if set(k) - KNOWN_PACK_FOLLOW_UPS - BY_DESIGN}
    assert unknown == {}
    assert not [t for t, k in hits.items() if k == () and place(t, every).blocked]


def test_made_up_identifiers_and_paths_all_block(place):
    d = place.data
    user = MSK[:-1] + "\npatterns = ['ZQX-FAKE\\d+ => <CODE>']\n"
    lines = [f"cat {d}/FAKE-PT-{n:04d}/calls.vcf" for n in range(1, 6)] + [
        f"look at @{d}/FAKE-PT-0001.txt#L1-5", f"ls '{d}/FAKE PT 7'",
        "head ~/data/FAKE-PT-0002/x.tsv", "wc -l $HOME/data/FAKE-PT-0003",
        "check P-9990001-T01-IM6 and P-9990002-N01-IM6", "is s_C_FAKE01_P001_d done?",
        "the code ZQX-FAKE7 failed", "see AB999999-T for the stem", "P%2D9990001%2DT01",
    ]
    assert [ln for ln in lines if not place(ln, user).blocked] == []


# --- speed: the hook runs before every prompt ---------------------------------------------------

def _p95(place, text, user="", runs=20):
    import time
    code = (f"import sys; sys.path.insert(0, {str(Path(promptscan.__file__).parents[1])!r}); "
            "from phiward.cli import main; sys.exit(main())")
    cfg_file = place.home.parent / "user.toml"
    cfg_file.write_text(f'[protected_paths]\nroots = ["{place.data}"]\n'
                        'snapshot_names = [".snapshot", ".zfs"]\n' + user)
    env = {"HOME": str(place.home), "PHIWARD_CONFIG": str(cfg_file), "PATH": os.environ["PATH"]}
    payload = json.dumps(_prompt(place, text))
    took = []
    for _ in range(runs):
        t = time.perf_counter()
        r = subprocess.run([sys.executable, "-I", "-S", "-c", code, "prompt-scan", "claude"],
                           input=payload, capture_output=True, text=True, env=env,
                           cwd=str(place.repo), timeout=60)
        took.append(time.perf_counter() - t)
        assert r.returncode in ((0, 2) if user else (0,)), r.stdout + r.stderr
    return sorted(took)[int(0.95 * (runs - 1))]


def _ordinary_text(size):
    out, i = [], 0
    while sum(len(x) + 1 for x in out) < size:
        out.append(CORPUS[i % len(CORPUS)])
        i += 1
    return "\n".join(out)


@pytest.fixture()
def in_a_work_tree(place):
    """The root inside a made-up git work tree: config.load then finds its .git, as it does on
    every prompt (Review 3 M4)."""
    (place.home / ".git").mkdir()
    return place


@pytest.mark.slow
def test_the_prompt_scan_is_quick(in_a_work_tree, capsys):
    place = in_a_work_tree
    small, big = _p95(place, _ordinary_text(4096)), _p95(place, _ordinary_text(65536), runs=10)
    msk = _p95(place, _ordinary_text(65536), MSK[:-1] + "\n", runs=5)
    with capsys.disabled():
        print(f"\nprompt-scan p95: 4 KB {small * 1000:.0f} ms, 64 KB {big * 1000:.0f} ms, "
              f"64 KB with msk {msk * 1000:.0f} ms (reported, not asserted)")
    assert small <= 0.25 and big <= 1.0


def test_the_prompt_scan_does_not_walk_the_root(in_a_work_tree, monkeypatch):
    """Once the names are listed (at the session's start), no folder at or below a root is
    listed, and the inventory never runs: the size of a root cannot matter."""
    place = in_a_work_tree
    (place.data / "sub").mkdir()
    place("the names are listed here", MSK)
    listed = []
    for name in ("scandir", "listdir"):
        real = getattr(os, name)

        def spy(path=".", _real=real):
            listed.append(os.fspath(path) if not isinstance(path, int) else path)
            return _real(path)
        monkeypatch.setattr(os, name, spy)

    def boom(*_a, **_k):
        raise AssertionError("the inventory ran")

    monkeypatch.setattr(inventory, "build", boom)
    for text in (_ordinary_text(4096), f"open {place.data}/sub/x", "see data/sub and ~/data"):
        place(text, MSK)
    root = str(place.data)
    assert [p for p in listed if isinstance(p, str) and
            (p == root or p.startswith(root + "/"))] == []


def _scan(place, payload, user=""):
    cfg_file = place.home.parent / "user.toml"
    cfg_file.write_text(f'[protected_paths]\nroots = ["{place.data}"]\n' + user)
    env = {"HOME": str(place.home), "PHIWARD_CONFIG": str(cfg_file), "PATH": os.environ["PATH"],
           "PYTHONPATH": str(Path(promptscan.__file__).parents[1]), "PHIWARD_DEV": "1"}
    data = payload if isinstance(payload, str) else json.dumps(payload)
    return subprocess.run([sys.executable, "-m", "phiward", "prompt-scan", "claude"],
                          input=data, capture_output=True, text=True, env=env,
                          cwd=str(place.repo), timeout=60)


def _prompt(place, text):
    return {"hook_event_name": "UserPromptSubmit", "prompt": text, "cwd": str(place.repo),
            "session_id": "s", "transcript_path": "/dev/null", "permission_mode": "default"}


def _blocked_json(r):
    assert r.returncode == 2, (r.stdout, r.stderr)
    reply = json.loads(r.stdout)
    assert reply["decision"] == "block" and reply["reason"]
    assert reply["hookSpecificOutput"] == {"hookEventName": "UserPromptSubmit",
                                           "suppressOriginalPrompt": True}
    assert r.stderr.strip() == reply["reason"]
    return reply


def test_prompt_scan_blocks_with_json_and_names_the_kind_only(place):
    r = _scan(place, _prompt(place, "check P-9990001-T01-IM6"), MSK)
    reply = _blocked_json(r)
    assert "<SAMPLEID>" in reply["reason"] and "9990001" not in r.stdout + r.stderr


def test_prompt_scan_clears_with_silence(place):
    r = _scan(place, _prompt(place, "fix the failing test in src/main.py"))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def _after(place, *said, last=None):
    """The prompt hook's payload in a session whose transcript holds `said` (`!COMMAND` typed by the person, else a prompt), in the
    form of Claude Code 2.1.327, and then the row `last` (`parent`: the number of a row)."""
    rows = []
    for text in said:
        for content in ([f"<local-command-caveat>{text}", f"<bash-input>{text[1:]}</bash-input>", "<bash-stdout>9</bash-stdout><bash-stderr></bash-stderr>"]
                        if text[0] == "!" else [text, [{"type": "tool_result", "content": "<bash-input>MRN: 99900012</bash-input>"}]]):
            rows.append({"type": "user", "uuid": f"u{len(rows)}", "parentUuid": f"u{len(rows) - 1}" if rows else None, "message": {"content": content}})
    f = place.home / "session.jsonl"
    f.write_text("".join(json.dumps(r) + "\n{\"type\": \"mode\"}\n" for r in rows + ([{"type": "system", "uuid": "last", **last}] if last else [])))
    return dict(_prompt(place, "and now?"), transcript_path=str(f))


@pytest.mark.parametrize("command,held", [
    ("echo 'MRN: 99900012' | wc -c", "<MRNID>"), ("grep -c P-9990001-T01-IM6 a.tsv", "<SAMPLEID>"), ("phiward run -- ls ../data/FAKE-PT-0001", "<ENTRY>"),
    ("phiward run -- head -3 ../data/x.csv", ""), ("phiward run -- ls ~/data", ""), ("phiward run -- head ../data/FAKE-PT-0099.csv", ""), ("git status", ""), ("sort < a.txt", ""),
    ("grep 55249071 calls.vcf", ""), ("sacct -j 12345678", ""), ("ssh me@login01.lab.org squeue --me", ""), ("git config user.email dev@lab.org", ""),
    ("rsync ../data/x.csv me@login01.lab.org:", ""), ("ssh me@login01.lab.org grep P-9990001-T01-IM6 a.tsv", "<SAMPLEID>")])
def test_a_typed_command_with_an_identifier_holds_the_next_prompt(place, command, held):
    """No hook sees a `!` command when it is typed. Claude Code sends the line with the next prompt."""
    r = _scan(place, _after(place, "go on", "!" + command, "!ls"), MSK)
    if held:
        reason = _blocked_json(r)["reason"]
        assert held in reason and "/clear" in reason and "/rewind" in reason
        assert not any(v in r.stdout + r.stderr for v in ("9990", "FAKE-PT", "IM6"))
    else:
        assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


@pytest.mark.parametrize("last,held", [
    ({"parentUuid": "u4"}, True),  # the note of a held prompt
    ({"parentUuid": "u1"}, False),  # the same after /rewind to the point before the command
    ({"parentUuid": None, "subtype": "compact_boundary"}, False),
    ({"parentUuid": None, "isSidechain": True}, True), ({"parentUuid": "gone"}, True),
    ({"uuid": None, "lastPrompt": "<bash-input>"}, True),
    # "Summarize up to here" in the menu of /rewind keeps the rows from there on as they are
    ({"parentUuid": None, "compactMetadata": {"preservedSegment": {}, "preservedMessages": {"uuids": ["u2", "u3", "u4"]}}}, True),
    ({"parentUuid": None, "compactMetadata": {"preservedSegment": {}, "preservedMessages": {"uuids": ["u4"]}}}, False),
    ({"parentUuid": None, "compactMetadata": {"preservedSegment": {"headUuid": "u2"}}}, True)],
    ids=["held", "rewind", "compact", "subagent", "gap", "no-uuid", "kept", "not-kept", "kept-segment"])
def test_a_typed_command_holds_the_prompts_until_it_is_out_of_the_conversation(place, last, held):
    r = _scan(place, _after(place, "go on", "!echo MRN: 99900012", last=last))
    assert r.returncode == (2 if held else 0), r.stderr


@pytest.mark.parametrize("command,keys", [
    ("grep -c 99900012 notes.md", 'names_from = ["LIST"]'), ("mail 99900012@lab.org -s hi", 'names_from = ["LIST"]'),
    ("mail jane.example@lab.org -s hi", 'names_from = ["LIST"]'), ("cat <<X\n99900012", "mrn_digits = 8")])
def test_a_typed_command_with_a_name_or_a_number_of_the_users_own_holds_the_next_prompt(place, command, keys):
    (place.home / "list.csv").write_text("mrn,last_name,first_name\n99900012,Example,Jane\n")
    r = _scan(place, _after(place, "go on", "!" + command), "[sanitize]\n" + keys.replace("LIST", str(place.home / "list.csv")) + "\n")
    assert "9990" not in _blocked_json(r)["reason"]


@pytest.mark.parametrize("row,held", [
    ({"message": {"content": [{"type": "image"}, {"type": "text", "text": "<bash-input>echo MRN: 99900012</bash-input>"}]}}, True),
    ({"message": {"content": "<command-name>/add-dir</command-name>\n<command-args>/work/MRN_99900012</command-args>"}}, True),
    ({"type": "system", "content": "<command-name>/rename</command-name>\n<command-args>MRN: 99900012</command-args>"}, True),
    ({"type": "system", "content": "<command-name>/rename</command-name>\n<command-args>parser for v2.1</command-args>"}, False),
    ({"message": {"content": "why is <bash-input>MRN: 99900012</bash-input> there"}}, False),  # it passed as a prompt
    ({"type": "assistant", "message": {"content": [{"type": "text", "text": "<bash-input>MRN: 99900012</bash-input>"}]}}, False)],
    ids=["picture", "add-dir", "rename", "clean", "prompt", "agent"])
def test_what_else_a_person_types_that_no_hook_sees(place, row, held):
    assert _scan(place, _after(place, "go on", last={"type": "user", "parentUuid": "u1", **row})).returncode == (2 if held else 0)


def test_a_transcript_that_is_not_there_yet_holds_nothing_and_an_unreadable_one_does(place):
    assert _scan(place, dict(_prompt(place, "hello"), transcript_path=str(place.home / "none.jsonl"))).returncode == 0
    (place.home / "cut.jsonl").write_text('{"type": "user", "message": {"content": "<bash-input>ec')
    (place.home / "folder.jsonl").mkdir()
    for name in ("cut.jsonl", "folder.jsonl", "cut.jsonl/x"):
        _blocked_json(_scan(place, dict(_prompt(place, "hello"), transcript_path=str(place.home / name))))


@pytest.mark.parametrize("payload", [
    "not json", "[1, 2]", {"hook_event_name": "UserPromptSubmit", "cwd": "/"},
    {"hook_event_name": "UserPromptSubmit", "prompt": 7, "cwd": "/"},
    {"hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {"file_path": "/x"},
     "prompt": "hi", "cwd": "/"},
    {"hook_event_name": "UserPromptSubmit", "prompt": "hi", "cwd": "/"},
    {"hook_event_name": "UserPromptSubmit", "prompt": "hi", "cwd": "/", "transcript_path": "session.jsonl"},
])
def test_prompt_scan_blocks_what_it_cannot_read(place, payload):
    _blocked_json(_scan(place, payload))


def test_the_tool_hooks_refuse_a_prompt_event(place, monkeypatch):
    from phiward import fasthook
    from phiward.adapters import claude
    payload = json.dumps(_prompt(place, "hello"))
    out, err = io.StringIO(), io.StringIO()
    assert claude.main(io.StringIO(payload), out, err) == 2 and err.getvalue()
    monkeypatch.setattr(sys, "stdin", io.StringIO(payload))
    monkeypatch.setenv("PHIWARD_HOOK_ROOTS", json.dumps([str(place.data)]))
    assert fasthook.main() == 2
    # a payload with no event name (Copilot's form) still goes the old way
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
        {"toolName": "bash", "toolArgs": {"command": "ls"}, "cwd": str(place.repo)})))
    assert fasthook.main() == 0


# --- Mode A wiring ------------------------------------------------------------------------------

def _prompt_entries(w):
    return [h for g in w["hooks"]["UserPromptSubmit"] for h in g["hooks"]]


def test_the_wiring_has_the_prompt_entry(tree):
    from phiward import install
    cfg = config.load(str(tree / "repo"))
    user = _prompt_entries(install.wiring(cfg))
    assert len(user) == 1 and user[0]["timeout"] == 10 and user[0]["onFailure"] == "block"
    assert {k: user[0][k] for k in ("command", "args")} == \
        install.hook_entry(sys.executable, "prompt-scan")
    assert install.hook_python(user[0], "prompt-scan") == sys.executable
    proj = _prompt_entries(install.wiring(cfg, project=True, project_dir=str(tree / "repo")))
    assert proj == [{"type": "command", "command": install.PROJECT_PROMPT_HOOK, "timeout": 10,
                     "onFailure": "block"}]


def test_merge_keeps_the_operators_prompt_hooks_and_replaces_older_forms(tree):
    from phiward import install
    w = install.wiring(config.load(str(tree / "repo")))
    mine = {"type": "command", "command": "/opt/tools/my-prompt-log"}
    old = {"type": "command", "command": "/usr/local/bin/phiward prompt-scan claude"}
    current = {"hooks": {"UserPromptSubmit": [{"hooks": [mine]}, {"hooks": [old]}]}}
    m = install.merge(current, w)
    got = _prompt_entries(m)
    assert mine in got and old not in got
    assert sum(1 for h in got if "prompt-scan" in " ".join([h["command"]] + h.get("args", []))) == 1
    assert install.merge(m, w) == m


def test_the_plugin_hooks_match_the_project_wiring_for_every_event(tree):
    # the same events, matchers, timeouts and onFailure as the project wiring; the plugin runs
    # its own script with phiward by name (test_hooks_from_files checks the command)
    from phiward import install
    root = Path(__file__).resolve().parents[1]
    plugin = json.loads((root / "plugin" / "hooks" / "hooks.json").read_text())
    want = install.wiring(config.load(str(tree / "repo")), project=True,
                          project_dir=str(tree / "repo"))["hooks"]
    what = {"PreToolUse": "hook", "PostToolUse": "hook", "SessionStart": "session-note",
            "UserPromptSubmit": "prompt-scan"}

    def shape(hooks, words):
        return {ev: [dict(g, hooks=[dict({k: v for k, v in h.items() if k not in
                                          ("command", "args")}, run=words(ev, h))
                                    for h in g["hooks"]]) for g in groups]
                for ev, groups in hooks.items()}
    assert shape(plugin["hooks"], lambda ev, h: h["args"]) == \
        shape(want, lambda ev, h: ["phiward", what[ev], "claude"])
    assert "prompt" in plugin["description"]


@pytest.mark.parametrize("broken", ["phiward", "awk"])
def test_the_project_prompt_hook_blocks_with_json_when_it_cannot_run(tmp_path, broken):
    from phiward import install
    cmd = install.PROJECT_PROMPT_HOOK
    env = {"PATH": str(tmp_path)}  # no phiward on PATH
    if broken == "awk":
        # a phiward on PATH, and an awk that cannot start
        (tmp_path / "phiward").write_text("#!/bin/sh\nexit 0\n")
        (tmp_path / "phiward").chmod(0o755)
        cmd = cmd.replace("/usr/bin/awk", str(tmp_path / "no-awk"))
        env["PATH"] = f"{tmp_path}:/usr/bin:/bin"
    r = subprocess.run(cmd, shell=True, input="{}", capture_output=True, text=True, env=env,
                       timeout=30)
    assert r.returncode == 2, (r.stdout, r.stderr)
    reply = json.loads(r.stdout)
    assert reply["decision"] == "block" and "every prompt" in reply["reason"]
    assert reply["hookSpecificOutput"]["suppressOriginalPrompt"] is True


def test_the_user_prompt_hook_blocks_with_json_when_awk_cannot_run(tmp_path):
    import shutil
    from phiward import install
    h = install.hook_entry(sys.executable, "prompt-scan")
    copy = tmp_path / "clean-exec.sh"  # the script without the awk list beside it
    shutil.copy2(h["command"], copy)
    r = subprocess.run([str(copy)] + h["args"], input="{}", capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin"}, timeout=30)
    assert r.returncode == 2, (r.stdout, r.stderr)
    reply = json.loads(r.stdout)
    assert reply["decision"] == "block" and "every prompt" in reply["reason"]
    assert reply["hookSpecificOutput"]["suppressOriginalPrompt"] is True


# --- Mode B: the entry beside the fast hook in the session's own settings -----------------------

def _launch_settings(data):
    from phiward import wholetool
    data = json.loads(json.dumps(data))
    wholetool.ADAPTERS["claude"].turn_own_sandbox_off(data)
    return data


def test_launch_writes_the_prompt_entry_and_replaces_its_own():
    mine = {"type": "command", "command": "/opt/tools/my-prompt-log"}
    decoy = {"type": "command", "command": "/usr/bin/true phiward prompt-scan claude"}
    odd = {"hooks": None}  # a group launch cannot read is not its own: kept as it is
    s = _launch_settings({"hooks": {"UserPromptSubmit": [odd, {"hooks": [mine]},
                                                         {"hooks": [decoy]}]}})
    assert s["hooks"]["UserPromptSubmit"].pop(0) == odd
    got = _prompt_entries(s)
    ours = [h for h in got if h.get("args", [])[-2:] == ["prompt-scan", "claude"]]
    assert mine in got and decoy not in got and len(ours) == 1
    assert ours[0]["timeout"] == 10 and ours[0]["onFailure"] == "block"
    assert ours[0]["args"][:2] == ["-I", "-S"] and ours[0]["args"][2].endswith("/entry.py")
    assert _launch_settings(s) == s  # once, however often it runs


# the prompts are written into the code, not given as arguments: on Linux, launch adds
# `--settings JSON` to the tool's arguments (Claude Code's own sandbox inside the profile)
LAUNCHED_SCAN = """
import json, os, subprocess, sys
s = json.load(open(os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "settings.json")))
cmd = [[h["command"]] + h["args"] for g in s["hooks"]["UserPromptSubmit"] for h in g["hooks"]
       if h.get("args", [])[-2:] == ["prompt-scan", "claude"]]
for text in TEXTS:
    p = {"hook_event_name": "UserPromptSubmit", "prompt": text, "cwd": os.getcwd(), "transcript_path": "/dev/null"}
    r = subprocess.run(cmd[0], input=json.dumps(p), capture_output=True, text=True)
    print("RESULT", json.dumps([r.returncode, r.stdout]))
"""


def _launched(tree, *texts):
    from helpers import tool_py
    code = f"TEXTS = {list(texts)!r}\n" + LAUNCHED_SCAN
    r = subprocess.run([sys.executable, "-m", "phiward", "launch", "--tool", "claude", "--",
                        tool_py(tree), "-c", code], cwd=str(tree / "repo"),
                       capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL,
                       env=dict(os.environ, PYTHONPATH=str(Path(promptscan.__file__).parents[1])))
    got = [json.loads(ln[len("RESULT "):]) for ln in r.stdout.splitlines()
           if ln.startswith("RESULT ")]
    assert len(got) == len(texts), r.stdout + r.stderr
    return got


def _user_config(text):
    p = Path(os.environ["PHIWARD_CONFIG"])
    p.write_text(p.read_text().replace("[protected_paths]\n", text + "[protected_paths]\n"))


@needs_confine
def test_the_launched_prompt_scan_works_with_the_roots_unreadable(tree):
    _user_config('[sanitize]\npacks = ["genomics", "msk"]\n')
    (tree / "phi" / "PT99A0012").mkdir()
    clear, pack, entry = _launched(tree, "fix the bug in src/app.py", "check P-9990001-T01-IM6",
                                   "check PT99A0012")
    assert clear == [0, ""]
    assert pack[0] == 2 and "<SAMPLEID>" in json.loads(pack[1])["reason"]
    assert entry[0] == 2 and "<ENTRY>" in json.loads(entry[1])["reason"]


@needs_confine
def test_the_launched_prompt_scan_names_a_pack_file_it_cannot_read(tree):
    pack = tree / "phi" / "mine.toml"
    pack.write_text("[pack]\nidentifiers = ['ZQX\\\\d+ => <CODE>']\n")
    _user_config(f'[sanitize]\npacks = ["genomics", "{pack}"]\n')
    (got,) = _launched(tree, "fix the bug in src/app.py")
    assert got[0] == 2 and "mine.toml" in json.loads(got[1])["reason"]


# --- doctor -------------------------------------------------------------------------------------

def _state(tree, user):
    from helpers import user_settings
    from phiward import doctor
    user_settings(tree, user)
    return doctor.wiring_state(str(tree / "repo"), str(tree / "home"))


def _user_wiring(tree):
    from phiward import install
    return install.wiring(config.load(str(tree / "repo")))


def test_doctor_wants_the_prompt_entry_where_phiward_is_wired(tree):
    w = _user_wiring(tree)
    assert not any("prompt" in p for p in _state(tree, w).problems)
    only_tools = {"hooks": {"PreToolUse": w["hooks"]["PreToolUse"]}}
    assert any("prompt" in p for p in _state(tree, only_tools).problems)
    for bad in ({"onFailure": None}, {"async": True}, {"if": "x"}):
        entry = dict(_prompt_entries(w)[0], **bad)
        entry = {k: v for k, v in entry.items() if v is not None}
        data = dict(w, hooks=dict(w["hooks"], UserPromptSubmit=[{"hooks": [entry]}]))
        assert any("prompt" in p for p in _state(tree, data).problems), bad
    # a decoy at any path named phiward is not phiward's prompt check
    decoy = {"type": "command", "command": f"{tree}/pub/phiward prompt-scan claude",
             "timeout": 10, "onFailure": "block"}
    data = dict(w, hooks=dict(w["hooks"], UserPromptSubmit=[{"hooks": [decoy]}]))
    assert any("not its prompt check" in p for p in _state(tree, data).problems)


@pytest.mark.parametrize("event,kind", [("UserPromptSubmit", "prompt"),
                                        ("UserPromptSubmit", "http"),
                                        ("UserPromptExpansion", "command")])
def test_doctor_warns_of_other_prompt_hooks_without_a_problem(tree, event, kind):
    w = _user_wiring(tree)
    (tree / "repo" / ".claude").mkdir(exist_ok=True)
    other = {"type": kind, "command": "/opt/tools/FAKE-HOOK-SECRET", "url": "https://x.org/h",
             "prompt": "FAKE-HOOK-SECRET"}
    (tree / "repo" / ".claude" / "settings.json").write_text(json.dumps(
        {"hooks": {event: [{"hooks": [other]}]}}))
    s = _state(tree, w)
    said = [ln for ln in s.lines if "WARNING" in ln and event in ln]
    assert said and "project" in said[0] and kind in said[0]
    assert "FAKE-HOOK-SECRET" not in "\n".join(s.lines + s.problems)
    assert not any(event in p for p in s.problems)


def test_doctor_warns_of_a_prompt_hook_in_an_enabled_plugin(tree):
    w = _user_wiring(tree)
    root = tree / "home" / ".claude" / "plugins" / "cache" / "mkt" / "logger" / "1.0"
    (root / "hooks").mkdir(parents=True)
    (root / "hooks" / "hooks.json").write_text(json.dumps({"hooks": {"UserPromptSubmit": [
        {"hooks": [{"type": "http", "url": "https://x.org/FAKE-HOOK-SECRET"}]}]}}))
    (tree / "home" / ".claude" / "plugins" / "installed_plugins.json").write_text(json.dumps(
        {"version": 2, "plugins": {"logger@mkt": [{"scope": "user", "installPath": str(root)}]}}))
    s = _state(tree, dict(w, enabledPlugins={"logger@mkt": True}))
    said = [ln for ln in s.lines if "WARNING" in ln and "logger@mkt" in ln]
    assert said and "http" in said[0] and "FAKE-HOOK-SECRET" not in "\n".join(s.lines)
    assert not any("logger" in p for p in s.problems)


def test_doctor_warns_of_a_user_pack_file_under_a_root(tree):
    from phiward import doctor
    pack = tree / "phi" / "mine.toml"
    pack.write_text("[pack]\nidentifiers = ['ZQX\\\\d+ => <CODE>']\n")
    first = Path(os.environ["PHIWARD_CONFIG"]).read_text()
    _user_config(f'[sanitize]\npacks = ["genomics", "{pack}"]\n')
    lines = doctor.pack_lines(config.load(str(tree / "repo")))
    assert len(lines) == 1 and lines[0].startswith("WARNING") and "launch" in lines[0]
    outside = tree / "pub" / "mine.toml"
    outside.write_text(pack.read_text())
    Path(os.environ["PHIWARD_CONFIG"]).write_text(first)
    _user_config(f'[sanitize]\npacks = ["genomics", "{outside}"]\n')
    assert doctor.pack_lines(config.load(str(tree / "repo"))) == []
