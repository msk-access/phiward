"""Kerberos ticket globs that Linux expands name only the operator's own uid.

On a shared login node the temp folders hold every user's ticket. Claude Code expands each
sandbox glob to every match, three bubblewrap arguments each, and bubblewrap takes at most 9000:
a `krb5cc*` glob there stopped every shell command. Other accounts' caches are mode 0600 and
theirs, so a sandbox that runs as the operator cannot read them anyway.

Made-up names only: the real temp folders are never listed (glob is faked).
"""

import fnmatch
import glob
import os
import sys

import pytest

from phiward import config, confine, hidden, install, run, wholetool

UID = os.getuid()
# the operator's own caches: the default name, the sssd/pam form krb5cc_<uid>_XXXXXX, ksu's
OWN = {f"krb5cc_{UID}", f"krb5cc_{UID}_AbC123", f"krb5cc_{UID}.1"}
# 5000 other accounts, among them uids that start with the operator's digits
OTHERS = ({f"krb5cc_{UID}{k}" for k in range(10)} | {f"krb5cc_{UID}0_Xy9"}
          | {f"krb5cc_{u}" for u in range(200000, 202500)}
          | {f"krb5cc_{u}_q1w2e3" for u in range(300000, 302490)})
TEMP_DIRS = ("/tmp", "/var/tmp", "/dev/shm", "/private/tmp", "/private/var/tmp")
# what bubblewrap accepts (Claude Code's message): each path takes about three arguments
BWRAP_MAX_ARGS = 9000


def _expand(entries):
    """What Claude Code makes of the ticket entries on a node whose temp folders hold OWN and
    OTHERS: every entry in a temp folder, matched against those names."""
    out = []
    for e in entries:
        d, pat = os.path.dirname(e), os.path.basename(e)
        if d in TEMP_DIRS and "krb5cc" in pat:
            out += [os.path.join(d, n) for n in sorted(OWN | OTHERS)
                    if fnmatch.fnmatchcase(n, pat)]
    return out


def _check(entries):
    got = _expand(entries)
    names = {os.path.basename(p) for p in got}
    assert names <= OWN, sorted(names - OWN)[:5]
    # far below the limit, whatever the node holds
    assert 3 * len(got) < BWRAP_MAX_ARGS // 100, len(got)


@pytest.fixture()
def linux(monkeypatch):
    # Claude Code on Linux mounts every match (bubblewrap); on macOS it matches by name
    monkeypatch.setattr(sys, "platform", "linux")


def test_user_wiring_names_only_the_operators_tickets(tree, linux):
    w = install.wiring(config.load(str(tree / "repo")))
    fs = w["sandbox"]["filesystem"]
    _check(fs["denyRead"])
    _check(fs["denyWrite"])
    # the operator's own caches are still denied
    assert {os.path.basename(p) for p in _expand(fs["denyRead"])} == OWN


def test_local_wiring_names_only_the_operators_tickets(tree, linux):
    w = install.local_wiring(config.load(str(tree / "repo")), str(tree / "repo"))
    _check(w["sandbox"]["filesystem"]["denyRead"])
    assert {os.path.basename(p) for p in _expand(w["sandbox"]["filesystem"]["denyRead"])} == OWN


def test_macos_wiring_still_hides_every_ticket_name(tree, monkeypatch):
    # its sandbox matches a glob by name, at no cost per file: a name with no uid stays covered
    monkeypatch.setattr(sys, "platform", "darwin")
    deny = install.wiring(config.load(str(tree / "repo")))["sandbox"]["filesystem"]["denyRead"]
    assert any(fnmatch.fnmatchcase("krb5cc_Xy12Ab", os.path.basename(e))
               for e in deny if e.startswith("/private/tmp/"))


def _view_ops_in(tmp_path, monkeypatch, others):
    """launch's view of a made-up /var/tmp holding `others` other users' tickets and one of the
    operator's; only the made-up folder is ever listed."""
    d = tmp_path / "vartmp"
    d.mkdir(parents=True)
    for u in range(others):
        (d / f"krb5cc_{900000 + u}").write_text("")
    (d / f"krb5cc_{UID}_AbC123").write_text("")
    real, orig = os.path.realpath(str(d)), os.listdir

    def listdir(p="."):
        rp = os.path.realpath(p)
        if rp == real or rp.startswith(real + "/"):
            return orig(p)
        pre = rp.rstrip("/") + "/"
        return [real[len(pre):].split("/")[0]] if real.startswith(pre) else []

    monkeypatch.setattr(os, "listdir", listdir)
    lit = [x.replace("/var/tmp", str(d)) for x in hidden._kerberos_caches({})
           if x.startswith("/var/tmp/")]
    soft = [x.replace("/var/tmp", str(d)) for x in hidden.KRB5_CACHE_PATTERNS
            if x.startswith("/var/tmp/")]
    ops, _s, whole = wholetool.hidden_view(lit, [], may_skip=lit, soft_patterns=soft)
    return [o for o in ops if o[-1].startswith(real + "/")], whole


def test_launch_view_does_not_grow_with_other_users_tickets(tmp_path, monkeypatch):
    # launch's bubblewrap binds back each /var/tmp entry it does not hide: there the wide
    # pattern is the cheap one (review of this change)
    few, _ = _view_ops_in(tmp_path / "a", monkeypatch, 0)
    monkeypatch.undo()
    many, whole = _view_ops_in(tmp_path / "b", monkeypatch, 3000)
    assert len(many) - len(few) < 100 and not whole, (len(few), len(many), whole)


def _fake_temp(monkeypatch, names):
    real = glob.glob

    def fake(pattern, *a, **k):
        d, pat = os.path.dirname(pattern), os.path.basename(pattern)
        if d in TEMP_DIRS:
            return [os.path.join(d, n) for n in sorted(names) if fnmatch.fnmatchcase(n, pat)]
        return real(pattern, *a, **k)

    monkeypatch.setattr(glob, "glob", fake)
    monkeypatch.setattr(run.sys, "platform", "linux")


def test_the_gateway_hides_only_the_operators_tickets(monkeypatch):
    _fake_temp(monkeypatch, OWN | OTHERS)
    out = run.gateway_hidden(config.Config())  # before: refused, more than 2000 names
    tickets = {os.path.basename(p) for p in out if "krb5cc" in os.path.basename(p)}
    assert tickets <= OWN, sorted(tickets - OWN)[:5]
    assert {f"krb5cc_{UID}_AbC123", f"krb5cc_{UID}.1"} <= tickets


def test_the_gateway_still_refuses_past_its_bound_of_own_caches(monkeypatch):
    _fake_temp(monkeypatch, {f"krb5cc_{UID}_{k:06d}" for k in range(run.KRB5_MAX + 1)})
    with pytest.raises(confine.ConfineError):
        run.gateway_hidden(config.Config())
