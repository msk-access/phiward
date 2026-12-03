"""Kerberos ticket globs name only the operator's own uid.

On a shared login node the temp folders hold every user's ticket. Claude Code expands each
sandbox glob to every match, three bubblewrap arguments each, and bubblewrap takes at most 9000:
a `krb5cc*` glob there stopped every shell command. Other accounts' caches are mode 0600 and
theirs, so a sandbox that runs as the operator cannot read them anyway.

Made-up names only: the real temp folders are never listed (glob is faked).
"""

import fnmatch
import glob
import os

from phiward import config, hidden, install, run

UID = os.getuid()
# the operator's own caches: the default name and the sssd/pam form krb5cc_<uid>_XXXXXX
OWN = {f"krb5cc_{UID}", f"krb5cc_{UID}_AbC123"}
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


def test_user_wiring_names_only_the_operators_tickets(tree):
    w = install.wiring(config.load(str(tree / "repo")))
    fs = w["sandbox"]["filesystem"]
    _check(fs["denyRead"])
    _check(fs["denyWrite"])
    # the operator's own default cache is still denied
    assert f"/tmp/krb5cc_{UID}" in fs["denyRead"]


def test_local_wiring_names_only_the_operators_tickets(tree):
    w = install.local_wiring(config.load(str(tree / "repo")), str(tree / "repo"))
    _check(w["sandbox"]["filesystem"]["denyRead"])
    assert any(fnmatch.fnmatchcase(f"krb5cc_{UID}_AbC123", os.path.basename(e))
               for e in w["sandbox"]["filesystem"]["denyRead"] if "krb5cc" in e)


def test_launch_soft_patterns_name_only_the_operators_tickets():
    # launch's own bubblewrap mounts over every match of these (wholetool.hidden_view)
    _check(hidden.KRB5_CACHE_PATTERNS)


def test_the_gateway_hides_only_the_operators_tickets(monkeypatch):
    real = glob.glob

    def fake(pattern, *a, **k):
        d, pat = os.path.dirname(pattern), os.path.basename(pattern)
        if d in TEMP_DIRS:
            return [os.path.join(d, n) for n in sorted(OWN | OTHERS)
                    if fnmatch.fnmatchcase(n, pat)]
        return real(pattern, *a, **k)

    monkeypatch.setattr(glob, "glob", fake)
    monkeypatch.setattr(run.sys, "platform", "linux")
    out = run.gateway_hidden(config.Config())  # before: refused, more than 2000 names
    tickets = {os.path.basename(p) for p in out if "krb5cc" in os.path.basename(p)}
    assert tickets <= OWN, sorted(tickets - OWN)[:5]
    assert f"krb5cc_{UID}_AbC123" in tickets
