"""Sample names that stand only in the header of a VCF, BAM, BCF, CRAM or SAM file are masked in what a command
prints (samplenames.py). Made-up names only."""

import gzip
import io
import json
import os
import re
import struct
import sys
import time
from pathlib import Path

import pytest

from phiward import config, promptscan, run, sanitize, startfiles, tablefiles
from helpers import needs_confine, protect
from test_shellmask import shell  # noqa: F401 - a fixture
from test_v2_remote import SQUEUE, _fake_sshd, cluster  # noqa: F401 - a fixture

NAMES = ["Example_Jane", "lymphoma_kappa", "FAKE-PT-0001", "Zorro", "P001", "JD"]
LEAK = re.compile("Example|Jane|lymphoma|kappa|FAKE|0001|P001|Zorro|(?<![A-Z])JD(?![A-Z])")
FIXED = "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t"
VCF = ["##fileformat=VCFv4.2", '##FILTER=<ID=PASS,Description="All filters passed">', "##contig=<ID=chr1,length=248956422>",
       "##bcftools_viewCommand=view -s Example_Jane,Zorro -o Example_Jane.vcf in.vcf; Date=made up",
       "##tumor_sample=Example_Jane", "##normal_sample=lymphoma_kappa",
       '##GATKCommandLine=<ID=HaplotypeCaller,CommandLine="HaplotypeCaller --output P001.g.vcf.gz --input /data/Zorro/JD.bam">',
       '##SAMPLE=<ID=TUMOR,Individual=FAKE-PT-0001,SampleName="Example_Jane",Description="Tumor">',
       "##PEDIGREE=<ID=Zorro,Father=lymphoma_kappa,Mother=FAKE-PT-0001>",
       FIXED + "\t".join([*NAMES, "TUMOR"]), "chr1\t55249071\trs99\tA\tG\t50\tPASS\tDP=30\tGT:DP\t0/1:30\t0/0:12\t0/1:9\t1/1:7\t0/0:5\t0/0:6\t0/1:8"]
SAM = ["@HD\tVN:1.6\tSO:coordinate", "@SQ\tSN:chr1\tLN:248956422",
       "@RG\tID:HJYFJ.4\tSM:Example_Jane\tLB:Example_Jane-lib\tPL:ILLUMINA\tPU:HJYFJ.4.ACGT",
       "@RG\tID:lymphoma_kappa.1\tSM:lymphoma_kappa\tLB:lib2\tDS:of Zorro, second", "@RG\tID:3\tSM:FAKE-PT-0001", "@RG\tID:Zorro.1\tSM:Zorro",
       "@RG\tID:P001_L001\tSM:P001\tPU:HJYFJ.4.P001", "@RG\tID:7:1:JD\tSM:JD",
       "@PG\tID:bwa\tPN:bwa\tVN:0.7.17\tCL:bwa mem -R @RG\\tID:HJYFJ.4\\tSM:Example_Jane ref.fa /data/Zorro/Zorro_R1.fastq.gz"]


def _bam(text):
    return gzip.compress(b"BAM\1" + struct.pack("<i", len(text)) + text + struct.pack("<i", 0))


def _cram(text):  # a raw header block; samtools writes a gzip one
    return b"CRAM\3\1" + b"\0" * 46 + gzip.compress(struct.pack("<i", len(text)) + text) + b"\0" * 40


@pytest.fixture()
def calls(tree):
    """Each format with the same names, and `show.py`: what a program prints that reads one."""
    repo, vcf, sam = tree / "repo", ("\n".join(VCF) + "\n").encode(), ("\n".join(SAM) + "\n").encode()
    for name, data in {"c.vcf": vcf, "d.vcf": vcf[vcf.index(b"#CHROM"):], "c.vcf.gz": gzip.compress(vcf), "c.vcf.bgz": gzip.compress(vcf), "a.sam": sam, "a.bam": _bam(sam),
                       "a.cram": _cram(sam), "c.bcf": gzip.compress(b"BCF\2\2" + struct.pack("<I", len(vcf) + 1) + vcf + b"\0")}.items():
        (repo / name).write_bytes(data)
    (repo / "show.py").write_text(
        f"import sys\nfile, what = sys.argv[1], sys.argv[2:]\nif what == ['names']:\n    print(*{NAMES}, sep='\\n')\n"
        f"elif what == ['cells']:\n    print(*[f'chr1\\t99\\t{{n}}\\t0/1' for n in {NAMES}], sep='\\n')\n"
        f"elif what == ['pairs']:\n    print(*[f'{{n}}=0/1' for n in {NAMES}], sep='\\t')\n"
        f"elif what == ['error']:\n    sys.stderr.write('[E::made_up] sample Example_Jane (lymphoma_kappa, FAKE-PT-0001) has no reads\\n')\n"
        f"else:\n    print(*({VCF} if 'cf' in file else {SAM}), sep='\\n')\n")
    return repo


@pytest.mark.parametrize("command", [
    *(f"PY show.py {f}{what}" for f in ("c.vcf", "c.vcf.gz", "c.vcf.bgz", "c.bcf", "a.sam", "a.bam", "a.cram") for what in ("", " names")),
    "PY show.py c.bcf cells", "echo '  Zorro = 12'; : c.vcf", "PY show.py a.bam pairs", "PY show.py a.bam error", "cat c.vcf", "cat a.sam",
    "PY show.py d.vcf names", "PY show.py d.vcf names | tr '\\n' ' '", "PY show.py a.bam names | sort | uniq -c", "PY show.py a.bam cells | awk '{print $3 \"   \" $4}'",
    "PY show.py a.bam names | sed 's/$/@a.bam/' | tr @ '\\t'", "awk '/^#CHROM/{print $10, $11, $13, $14, $15}' c.vcf", "head -n 9 c.vcf | cat -vet",
    "PY show.py a.bam names | sed 's/.*/[3]&:GT/'",
    "grep '^#CHROM' c.vcf | tr '\\t' '\\n'", "gzip -dc c.vcf.gz | grep -m1 '^#CHROM' | cut -f10-", "head -n 4 c.vcf | tail -n 1",
    "grep '^@PG' a.sam", "PY show.py a.bam | grep '^@RG' | sed 's/.*SM:\\([^[:blank:]]*\\).*/\\1/'", "PY show.py a.cram | tr '\\t' '\\n'",
    "PY show.py *.bam names", "F=c.vcf.gz; PY show.py $F names", "cp c.vcf.gz new.vcf.gz; rm c.vcf.gz; PY show.py new.vcf.gz names"])
def test_a_name_from_the_header_of_a_file_is_masked(calls, shell, command):  # noqa: F811
    command = command.replace("PY", sys.executable)
    plain, got = shell.plain(command), shell(command)
    said = got.stdout + got.stderr
    assert LEAK.search(plain.stdout + plain.stderr) and not LEAK.search(said), said
    assert "<SAMPLEID>" in said and len(got.stdout.splitlines()) == len(plain.stdout.splitlines())
    assert command[:4] != "echo" or said == "  <SAMPLEID> = 12\n"


def test_the_rest_of_a_header_is_shown(calls, shell):  # noqa: F811
    said = shell("cat c.vcf a.sam").stdout
    for part in (*VCF[:3], "bcftools_viewCommand=view -s ", '<ID=TUMOR,Individual=', 'Description="Tumor">', FIXED + "<SAMPLEID>\t",
                 "\tTUMOR\n", VCF[-1], *SAM[:2], "@RG\tID:HJYFJ.4\tSM:<SAMPLEID>\tLB:<SAMPLEID>\tPL:ILLUMINA\tPU:HJYFJ.4.ACGT", "CL:bwa mem -R "):
        assert part in said, part


@pytest.mark.parametrize("lines", [
    VCF, SAM, ["c.vcf:" + x for x in VCF], [re.sub("\t", "  ", x) for x in SAM], [re.sub("\t", "  ", x) for x in VCF], ["+" + x for x in VCF + SAM],
    ["   " + json.dumps(x + "\n") + "," for x in VCF], ["   " + json.dumps(x + "\n") + "," for x in SAM],
    [*SAM[:2], SAM[-1], *SAM[2:-1]],  # as `samtools addreplacerg` writes it: the command lines first
    # pandas: one line, and one that it breaks to the width of a terminal
    ["  #CHROM  POS ID REF ALT  QUAL FILTER INFO FORMAT Example_Jane", "0   chr1    1  .   A   G    50   PASS DP=1     GT          0/1"],
    ["  #CHROM  POS ID REF ALT  QUAL FILTER  \\", "0   chr1    1  .   A   G    50   PASS   ", "", "   INFO FORMAT Example_Jane  JD  \\", "0  DP=1     GT          0/1 0/0   "],
    ["  #CHROM  POS  ... FORMAT Example_Jane", "0   chr1    1  ...     GT          0/1"]],
    ids=["vcf", "sam", "grep", "sam, spaces", "vcf, spaces", "diff", "vcf in a notebook", "sam in a notebook", "command first", "pandas", "pandas, broken", "pandas, short"])
def test_a_header_printed_without_its_file_is_masked_by_its_form(tree, lines):
    """As the output of a command on a cluster, or a header that the user pastes."""
    protect(tree, [])
    san = sanitize.text_sanitizer(config.load(str(tree / "repo")))
    out = [o for _line, o in sanitize.Lines(sanitize.TextTable(san)).read(lines)]
    assert len(out) == len(lines) and not LEAK.search("\n".join(out)), out


ORDINARY = [
    "bwa mem -t 8 -R '@RG\\tID:run1\\tSM:sample7\\tPL:ILLUMINA' ref.fa r1.fq r2.fq", "Set SM: to the name of the sample", "## Samples", "##",
    "#CHROM POS ID REF ALT are the first columns", "@RG lines hold the sample name (SM) and the library (LB)", "@SQ\tSN:chr1\tLN:248956422",
    FIXED + "TUMOR\tNORMAL", FIXED.rstrip("\t"), "@RG\tID:1\tSM:tumor\tLB:lib1\tPL:ILLUMINA", "##tumor_sample=TUMOR", "SM:i:37", "INFO FORMAT", "  #CHROM  POS ID REF ALT  QUAL FILTER INFO FORMAT  \\", "@RG\tID:{id}\tSM:{sample}",
    "@RG\tID:$ID\tSM:${SAMPLE}\tLB:$LB", "chr1\t100\t.\tA\tG\t50\tPASS\tDP=12\tGT\t0/1"]


def test_an_ordinary_line_a_role_and_a_variable_are_no_name(tree):
    protect(tree, [])
    san = sanitize.text_sanitizer(config.load(str(tree / "repo")))
    assert [o for _line, o in sanitize.Lines(sanitize.TextTable(san)).read(ORDINARY)] == ORDINARY


def test_a_number_and_a_name_of_bases_are_masked_in_a_header_and_at_the_start_of_a_line_only(tree, shell):  # noqa: F811
    """`GATA` and `2024` could be an allele and a count elsewhere; `A` and `12` say nothing."""
    (tree / "repo" / "n.vcf").write_text("##fileformat=VCFv4.2\n" + FIXED + "1\t12\tA\tGATA\t2024\nchr1\t2024\t.\tA\tGATA\t50\tPASS\tDP=12\tGT\t0/1\n")
    said = shell("cat n.vcf; echo 12; echo 'A GATA of 2024 bases in 12 reads, sample 1'; printf '2024\\nGATA\\tn.bam\\n'; echo '##x=view -s 2024'").stdout.splitlines()
    assert said[1] == FIXED + "1\t12\tA\t<SAMPLEID>\t<SAMPLEID>"
    assert said[2:5] == ["chr1\t2024\t.\tA\tGATA\t50\tPASS\tDP=12\tGT\t0/1", "12", "A GATA of 2024 bases in 12 reads, sample 1"]
    assert said[5:] == ["<SAMPLEID>", "<SAMPLEID>\tn.bam", "##x=view -s <SAMPLEID>"]


def test_many_files_and_a_long_header_do_not_hold_a_command_up(calls, shell):  # noqa: F811
    contigs = "".join(f"@SQ\tSN:made_up_contig_{i}\tLN:{i + 1000}\n" for i in range(250_000))  # as a file aligned to transcripts
    (calls / "long.bam").write_bytes(_bam((contigs + "@RG\tID:1\tSM:Example_Jane\n").encode()))
    many = "".join(f"FAKE-PT-{i:06}\t" for i in range(20_000))
    (calls / "many.vcf").write_text("##fileformat=VCFv4.2\n" + FIXED + many + "\n")
    for i in range(300):
        (calls / f"s{i}.bam").write_bytes((calls / "a.bam").read_bytes())
    began = time.monotonic()
    got = shell(f"{sys.executable} show.py long.bam names | head -n 1; cat many.vcf | tr '\\t' '\\n' | tail -n 3000; ls *.bam | wc -l")
    assert not LEAK.search(got.stdout) and got.stdout.count("<SAMPLEID>") == 3000 and time.monotonic() - began < 6


@pytest.mark.parametrize("text", ["@RG\tSM:x" + " " * 60_000 + "y", "@RG\tSM:Zorro\n" + " " * 60_000, "##SAMPLE=<" + "a" * 60_000 + ">",
                                  "\n".join(f"@RG\tID:{i:x}\tSM:FAKE-PT-{i:06}" for i in range(12_000))],
                         ids=["a name with spaces", "spaces", "a long word", "many read groups"])
def test_an_odd_line_takes_no_long_time(tree, text):
    lines = sanitize.Lines(sanitize.TextTable(sanitize.text_sanitizer(config.load(str(tree / "repo")))))
    began = time.monotonic()
    shown = [out for _line, out in lines.read(text.split("\n"))]
    assert time.monotonic() - began < 8 and len(shown) == text.count("\n") + 1 and not LEAK.search("".join(shown))


@pytest.mark.parametrize("data", [b"BAM\1", _bam(b"@RG\tID:1\tSM:Zorro\n")[:30], b"CRAM\3\1" + b"\x1f\x8b\x08" * 9, b"BCF\2\2\xff\xff\xff\xff",
                                  b"\x1f\x8b", b"##fileformat=VCFv4.2\n#CHROM"])
def test_a_damaged_file_stops_no_command(tree, shell, data):  # noqa: F811
    (tree / "repo" / "x.bam").write_bytes(data)
    got = shell("wc -c x.bam")
    assert got.returncode == 0 and str(len(data)) in got.stdout and not got.stderr


@needs_confine
def test_the_names_of_a_file_on_a_host_are_masked(cluster, tree, monkeypatch):  # noqa: F811
    """There by the form of the header, and what two commands print, as a list of names."""
    _root, ask = cluster
    cfg = Path(os.environ["PHIWARD_CONFIG"])
    cfg.write_text(cfg.read_text().replace('commands = ["ls"', 'commands = ["bcftools", "samtools", "cat", "ls"'))
    work = tree / "cluster" / "work"
    work.mkdir()
    (work / "c.vcf").write_text("\n".join(VCF) + "\n")
    tool = "bcftools() { printf '%s\\n' " + " ".join(NAMES) + " 1234; echo 'Failed to read from made_up: could not load index' >&2; }; " \
           "samtools() { printf 'JD\\t%s\\n' b.bam; }; "
    _fake_sshd(tree, monkeypatch, ["/bin/bash", "-c", SQUEUE + tool + 'eval "$0"'])
    for words in (["cat"], ["bcftools", "query", "-l"], ["bcftools", "query", "--list-samples"], ["samtools", "samples"]):
        _code, said = ask(*words, str(work / "c.vcf"))
        assert "<SAMPLEID>" in said and not LEAK.search(said) and not re.search("^1234", said, re.MULTILINE), said
        assert words[0] != "bcftools" or "could not load index" in said, said


@needs_confine
def test_the_gateway_knows_the_names_in_a_protected_file(calls, tree):
    (tree / "phi" / "c.vcf").write_bytes((calls / "c.vcf").read_bytes())
    out = io.StringIO()
    assert run.execute(["--", "grep", "-o", "lymphoma_kappa", str(tree / "phi" / "c.vcf")], str(calls), dict(os.environ), out) == 0
    assert "<SAMPLEID>" in out.getvalue() and not LEAK.search(out.getvalue()), out.getvalue()


@needs_confine
def test_a_vcf_file_is_read_by_column_in_table_mode(calls, tree):
    """The names in its header are masked, and it is a table as before; a name in another column too."""
    # names that a table's header may have: none with three digits in a row, none that a folder there has
    vcf = (calls / "c.vcf").read_text().replace("DP=30", "DP=30;BY=Zorro").replace("FAKE-PT-0001", "Kim").replace("P001", "P01")
    (tree / "phi" / "c.vcf").write_text(vcf)
    cfg, out = Path(os.environ["PHIWARD_CONFIG"]), io.StringIO()
    cfg.write_text(cfg.read_text() + "[sanitize]\ntable = true\n")
    assert run.execute(["--table", "--", "grep", "-v", "^##", str(tree / "phi" / "c.vcf")], str(calls), dict(os.environ), out) == 0
    said = out.getvalue()
    assert "chr1\t55249071\t<IDCOL>" in said and "BY=<SAMPLEID>" in said and not re.search("Kim|P01|" + LEAK.pattern, said), said


def test_a_pasted_header_is_not_sent_and_an_instruction_file_may_show_one(tree):
    protect(tree, [])
    cfg = config.load(str(tree / "repo"))
    for text, sent in ((SAM[2], False), (VCF[9], False), (ORDINARY[0], True)):
        assert promptscan.prompt_verdict(text, cfg, str(tree / "repo")).blocked != sent, text
    (tree / "repo" / "CLAUDE.md").write_text("\n".join(ORDINARY) + "\n")
    assert not startfiles.check(cfg, str(tree / "repo"), str(tree / "home" / ".claude"))


def test_a_file_is_read_no_further_than_its_header(tree):
    f = tree / "big.vcf"
    f.write_text("\n".join(VCF) + "\n" + "chr1\t1\t.\tA\tG\t50\tPASS\tDP=1\tGT\t0/1\n" * 400_000)
    began = time.monotonic()
    files = tablefiles.Files([str(f)], "/")
    assert time.monotonic() - began < 0.2 and {"Example_Jane", "Zorro"} <= set(files.samples.names) and "TUMOR" not in files.samples.names
