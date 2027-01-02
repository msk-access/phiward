"""Claude Code's Read and Edit do not open a project file that holds an identifier (filecheck.py, in the
PreToolUse hook): they would send it as it is. The shell shows it masked. Made-up values only."""

import io
import json
import os
import sys
import time

import pytest

from phiward import cli, filecheck, replymask, shellmask
from helpers import protect

MRN = "First case\nMRN: 99900012, seen\n"


@pytest.fixture(params=[["hook", "claude"], ["hook", "claude", "--launched"]], ids=["hook", "launched"])
def opens(request, tree, monkeypatch, capsys):
    """opens(tool, path, **input): "" when the hook lets the call go on, or the reason it refuses with."""
    protect(tree, [])
    (tree / "phi" / "names.txt").write_text("José Muñoz\n", encoding="utf-8")
    with open(os.environ["PHIWARD_CONFIG"], "a") as fh:
        fh.write(f'[sanitize]\nnames_from = ["{tree}/phi/names.txt"]\nscan_allow = ["{tree}/repo/made_up"]\n')
    monkeypatch.setenv(shellmask.PREFIX, shellmask.launcher_path())
    if "--launched" in request.param:  # as `launch` sets it: the fast hook answers
        monkeypatch.setenv("PHIWARD_HOOK_ROOTS", json.dumps([str(tree / "phi")]))

    def call(tool, path="", **inp):
        key = "command" if tool == "Bash" else "notebook_path" if tool == "NotebookEdit" else "file_path"
        payload = {"hook_event_name": "PreToolUse", "cwd": str(tree / "repo"), "permission_mode": "default",
                   "tool_name": tool, "tool_input": {key: str(path), **inp}}
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
        code = cli.main(request.param)
        out, err = capsys.readouterr()
        assert (code, out) == ((2, "") if err else (0, ""))
        return err
    return call


@pytest.mark.parametrize("text,line,kind", [
    (MRN, 2, "<MRNID>"), ("id,last_name\n7,Example\n", 2, "<NAME>"), ("x\r\ny\r\nseen by José Muñoz\r\n", 3, "<NAME>"),
    ("DOB: 1961-02-03", 1, "<DATE>"), (MRN.encode("utf-16"), 2, "<MRNID>"),
    ("0      Example\n1    Sampleton\nName: last_name, dtype: object\n", 1, "<NAME>"),
    ("##fileformat=VCFv4.2\n##source=Example -t 2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tExample\n", 2, "<SAMPLEID>")])
def test_a_file_with_an_identifier_is_not_opened(opens, tree, text, line, kind):
    f = tree / "repo" / "notes.md"
    f.write_bytes(text if isinstance(text, bytes) else text.encode())
    for tool in ("Read", "Edit", "MultiEdit", "Write", "NotebookEdit"):
        why = opens(tool, f)
        assert f"line {line} " in why and kind in why and "cat -n" in why
        assert not any(v in why for v in ("99900012", "Example", "Muñoz", "1961"))


# lists of words in a script that names the columns of a table
CODE = '''sub = df[["patient_name", "arm"]]
KEEP, DROP = ["patient_name", "gene"], ["Center", "Build"]
ORDER = [
    "Primary",
    "Metastasis",
]
sub = sub[sub["arm"].isin(["Primary", "Metastasis"])]
ax.legend(
    ["Treatment", "Control"],
    loc="best",
)
sns.boxplot(x="arm", data=df[["patient_name", "arm"]], order=["Primary", "Metastasis"])
on = ["mrn", "sample"]
assert df.shape == (48213, 12)
def arms():
    return ["Primary", "Metastasis"]
for arm in ["Primary", "Metastasis"]:
    print("cols ['mrn', 'gene'] shape (150234, 2)")
KEYS = ["patient_name", "gene"]
PALETTE = [("Primary", "red"), ("Metastasis", "blue")]
for arm, color in [("Primary", "red"), ("Metastasis", "blue")]:
    ax.scatter(x, y, c=color, label=arm)
pipe = Pipeline([
    ("Scaler", StandardScaler()),  # first
    # then
    ("Model", LogisticRegression()),
])
annotate(ax, pairs=[("Primary", "Metastasis"), ("Primary", "Recurrence")])
CONFIG = {
    "pairs": [["Treatment", "Control"]],
    "titles": [("patient_name", "Full Title"), ("gene", "Gene")],
}
const tabs = [["Primary", "Overview"], ["Metastasis", "Details"]];
mask = (df.
    patient_name in ["Primary", "Metastasis"] and
    patient_name: Literal["Primary", "Metastasis"])
ID = ["mrn", "gene"]
BINS = [(10000, 20000), (20000, 50000)]
SHAPE = (150234, 2)
'''


def test_other_files_open_as_before(opens, tree):
    repo = tree / "repo"
    (repo / "made_up").mkdir()
    for name, text in {"a.py": "last_name = args.name\nprint(1)\n", "plot.py": CODE, "counts.json": '{"deceased": [1204, 33, 12]}\n', "made_up/b.csv": MRN, "made_up/plot.png": "\x89PNG " + MRN,
                       "calls.vcf": "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tTUMOR\tNORMAL\n"}.items():
        (repo / name).write_text(text)
        os.symlink(repo / name, repo / ("link_" + os.path.basename(name)))
        assert not opens("Read", repo / name) and not opens("Edit", repo / name)
        assert not opens("Read", repo / ("link_" + os.path.basename(name)))
    assert not opens("Write", repo / "new.md", content=MRN) and not opens("Read", repo) and not opens("Read", "none.md")
    (repo / "notes.md").write_text(MRN)
    os.symlink(repo / "notes.md", repo / "link.md")
    assert opens("Read", repo / "link.md") and opens("Read", "notes.md")


@pytest.mark.parametrize("command,refused", [
    # Claude Code keeps the file that a plain command reads when it finds its own lines in the output, or does not
    # look (a grep, an output of over 30,000 characters), and can send it again as it is: measured with 2.1.327
    ("grep -n case notes.md", True), ("rg case ./notes.md", True), ("\\grep 'a|case' notes.md", True), ("X=1 egrep -i case 'notes.md'", True),
    ("# where's it\ngrep -n case notes.md", True), ("grep -n case notes.md;", True), ("grep -n '# case' notes.md  # it\n", True),
    ("sed -n '1,20p' late.md", True), ("sed -n 4p late.md", True), ("head -20 late.md", True), ("head late.md", True), ("tail -n 3 late.md", True),
    ("echo part; sed -n '1,9p' late.md", True), ("head -3 clean.md && head --lines=9 late.md", True), ("cat run.log", True), ("cat -n run.log", True),
    ("grep -n case notes.md | cat", False), ("grep -n case clean.md", False), ("cat -n notes.md", False),
    ("cd src && grep -n case ../notes.md", False), ("grep -rn case .", False), ("head -50 late.md", False), ("tail -7 late.md", False),
    ("sed -n '1,80p' late.md", False), ("head -20 late.md | cat", False), ("cat late.md", False), ("cat run.log | cat", False),
    ("ls; sed -n '1,20p' late.md", False), ("cd . && head late.md", False), ("sed -i 's/a/b/' late.md", False), ("head big.log", False),
    ("tail -n 1 rows.csv", False), ("grep -n Sampleton rows.csv", True)])  # a row without its header is masked too
def test_a_plain_command_that_makes_claude_code_keep_such_a_file_needs_a_pipe(opens, tree, command, refused):
    long = "step 1 done\n" * 3000
    for name, text in {"notes.md": MRN, "clean.md": "a case\n" + long, "late.md": "a note\n" * 40 + MRN + "end\n" * 5, "run.log": long + MRN,
                       "big.log": "a note\n" * 40 + MRN, "rows.csv": "last_name,n\nExample,1\nSampleton,2\n"}.items():
        (tree / "repo" / name).write_text(text)
    os.truncate(tree / "repo" / "big.log", 11 << 20)  # Claude Code keeps no file of over 10 MiB
    why = opens("Bash", command)
    assert bool(why) == refused and ("| cat" in why) == refused


def test_a_notebook_with_a_large_figure_opens(opens, tree):
    f = tree / "repo" / "plot.ipynb"
    out = {"data": {"image/png": "iVBORw0KGgo" * 120_000 + "=\n", "text/plain": ["<Figure>"]}, "output_type": "display_data"}
    cell = {"cell_type": "code", "outputs": [out], "source": ["plt.plot(x)"]}
    f.write_text(json.dumps({"cells": [cell]}, indent=1))
    assert not opens("Read", f) and not opens("NotebookEdit", f)
    f.write_text(json.dumps({"cells": [cell, {"source": ["# MRN: 99900012"]}]}, indent=1))
    assert "<MRNID>" in opens("Read", f)
    f.write_text(json.dumps({"a": "x y " * 300_000}))
    assert "longer than 1 MiB" in opens("Read", f)


@pytest.mark.parametrize("why", ["config", "time", "size"])
def test_a_file_that_cannot_be_checked_is_not_opened(opens, tree, monkeypatch, why):
    f = tree / "repo" / "notes.md"
    f.write_text("nothing here\n" * 200_000)
    assert not opens("Read", tree / "repo" / "README.md")
    if why == "config":
        with open(os.environ["PHIWARD_CONFIG"], "a") as fh:
            fh.write("[sanitize\n")
    elif why == "time":
        monkeypatch.setattr(replymask, "SECONDS", 0.2)
    else:
        monkeypatch.setattr(filecheck, "LIMIT", 1000)
    start = time.monotonic()
    assert opens("Read", f)
    assert time.monotonic() - start < 1.5


def test_the_reason_names_the_shell_only_where_it_is_masked(opens, tree, monkeypatch):
    (tree / "repo" / "notes.md").write_text(MRN)
    monkeypatch.delenv(shellmask.PREFIX)
    for why in (opens("Read", tree / "repo" / "notes.md"), opens("Bash", "grep case notes.md")):
        assert "cat" not in why and "phiward install claude" in why
