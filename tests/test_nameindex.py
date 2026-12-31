"""Names in prompts and in lists: a plain list of people or IDs in `[sanitize] names_from`, and the
names of entries under the protected roots, as salted digests in ~/.phiward/names (nameindex.py).
Made-up names only."""

import io
import json
import os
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

LISTS = ["Jane Example\nOmar Sampleton\n", "Example, Jane Q.\nSampleton, Omar\n",
         "mrn\tpatient_name\n99900012\tJane Q. Example\n99912345\tOmar Sampleton\n",
         "Last Name\tFirst Name\nExample\tJane\nSampleton\tOmar\n"]
SPELLED = ["Jane Example", "Example, Jane", "EXAMPLE^JANE", "jane_example", "JaneExample",
           "Jane Q. Example", "example.jane"]


@pytest.mark.parametrize("listed", LISTS)
def test_a_plain_list_of_people_masks_output_and_stops_prompts(home, listed):
    san = Sanitizer.from_config(cfg_with(home, listed))
    for name in SPELLED:
        assert san.clean(f"saw {name} today") == "saw <NAME> today", name
        v = ask(home, f"is {name} in the table?")
        assert v.blocked and v.kinds == ("<NAME>",) and "xample" not in v.why, (name, v)
    for text in ("Jane has an example", "the patient name, the first and last name", "Omar"):
        assert san.clean(text) == text and not ask(home, text).blocked, text


def test_a_plain_list_of_ids_masks_output_and_stops_prompts(home):
    san = Sanitizer.from_config(cfg_with(home, "KAPPA-77X1\nKAPPA-88X2\n"))
    assert san.clean("see kappa_77x1 now") == "see <NAME> now"
    assert ask(home, "see kappa_77x1 now").kinds == ("<NAME>",)


def test_a_list_with_nothing_to_mask_is_still_refused(home):
    with pytest.raises(SanitizerError, match="no token"):
        Sanitizer.from_config(cfg_with(home, "12\n--\n"))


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
                "hg19.fa", "2024", "20240115", "lymphoma_kappa", "PT7"]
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


def test_a_list_cut_at_the_time_limit_is_said_at_the_start(home, monkeypatch):
    (home / "my data" / "PT99A0012").mkdir()
    cfg = cfg_with(home)
    index = nameindex.build(cfg, budget=0)
    assert index.cut
    monkeypatch.setattr(nameindex, "BUDGET", 0)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cwd": str(home / "repo")})))
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    from phiward import session_note
    session_note.main(["claude"])
    assert nameindex.CUT_NOTE in json.loads(out.getvalue())["systemMessage"]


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

@pytest.mark.parametrize("text,cwd", [
    ("open ~/my data/a.csv please", "repo"), ("open ~/my\\ data/a.csv please", "repo"),
    ("open $HOME/my data please", "repo"), ("open ../my data/a.csv please", "repo"),
    ("open ../my\\ data", "repo"), ("open my data/a.csv please", "."),
    ("open ./my data/a.csv please", ".")])
def test_a_protected_path_with_a_space_is_stopped_in_each_spelling(home, text, cwd):
    cfg_with(home)
    v = ask(home, text, home / cwd)
    assert v.blocked and v.kinds == ("<PROTECTED>",), v


@pytest.mark.parametrize("text", ["load my data and plot it", "my data/plot ratio", "~/my dataset"])
def test_words_like_the_folder_are_no_reason_to_stop(home, text):
    cfg_with(home)
    assert not ask(home, text).blocked
