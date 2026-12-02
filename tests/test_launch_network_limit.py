"""`[network] limit` under `phiward launch`: the session's proxy allows only the hosts of
`[network] allowed_domains`, matched as Claude Code's sandbox matches them in Mode A (an exact
name, `*.` for every subdomain below a name, an IP address only when listed, an optional
`:port`), plus the model provider's host for Claude Code. Without `limit`, nothing changes.
Made-up hosts, a made-up dial and lookup; no real network."""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import needs_confine  # noqa: E402
from test_v2_launch_network import TOKEN, Dial, Resolver, _status, ask, launch  # noqa: E402

PUBLIC = ["8.8.4.4"]


def _add(text: str) -> None:
    user = Path(os.environ["PHIWARD_CONFIG"])
    user.write_text(user.read_text() + "\n" + text)


@pytest.fixture
def make_proxy():
    """Proxies on loopback with a made-up dial and lookup; each is closed after the test."""
    from phiward import netproxy
    made = []

    def make(**kw):
        p = netproxy.Proxy(TOKEN, own_addresses=lambda: set(), **kw)
        p.listen_loopback()
        p.serve()
        made.append(p)
        return p
    yield make
    for p in made:
        p.close()


def _limited(make, hosts, table):
    dial, res = Dial(), Resolver(table)
    return make(dial=dial, resolver=res, hosts=hosts), dial, res


# --- the matcher: one reading of an allowed_domains entry ---------------------------------------

@pytest.mark.parametrize("host, port, entry, ok", [
    ("api.example.org", 443, "api.example.org", True),
    ("API.Example.ORG", 443, "api.example.org", True),            # case does not count
    ("api.example.org", 443, "API.EXAMPLE.ORG", True),
    ("other.example.org", 443, "api.example.org", False),
    ("api.example.org.evil.test", 443, "api.example.org", False),
    ("evilapi.example.org", 443, "api.example.org", False),
    ("a.example.org", 443, "*.example.org", True),                # every subdomain
    ("a.b.example.org", 443, "*.example.org", True),
    ("example.org", 443, "*.example.org", False),                 # not the name itself
    ("badexample.org", 443, "*.example.org", False),
    ("api.example.org", 443, "api.example.org:443", True),        # a port limit
    ("api.example.org", 8443, "api.example.org:443", False),
    ("a.example.org", 8443, "*.example.org:8443", True),
    ("a.example.org", 443, "*.example.org:8443", False),
    ("203.0.113.5", 443, "203.0.113.5", True),                    # an IPv4 literal, listed
    ("203.0.113.5", 443, "203.0.113.5:443", True),
    ("203.0.113.5", 22, "203.0.113.5:443", False),
    ("203.0.113.6", 443, "203.0.113.5", False),
    ("203.0.113.5", 443, "*.0.113.5", False),                     # a wildcard never takes an IP
    ("2001:db8::1", 443, "[2001:db8::1]", True),                  # bracketed IPv6, as written
    ("2001:db8:0:0::1", 443, "[2001:db8::1]:443", True),          # same address, other spelling
    ("2001:db8::2", 443, "[2001:db8::1]", False),
    ("2001:db8::1", 80, "[2001:db8::1]:443", False),
])
def test_an_entry_is_matched_as_mode_a_matches_it(host, port, entry, ok):
    from phiward import config
    assert config.domain_allows(host, port, [entry]) is ok, (host, port, entry)


def test_no_entry_allows_nothing():
    from phiward import config
    assert config.domain_allows("api.example.org", 443, []) is False


# --- the proxy under the limit --------------------------------------------------------------------

def test_a_listed_name_passes(make_proxy):
    p, dial, res = _limited(make_proxy, ["pub.example.org"], {"pub.example.org": PUBLIC})
    try:
        line, rest = ask(p, "pub.example.org:443", read_more=True)
    finally:
        dial.close()
    assert _status(line) == 200, line
    assert dial.calls == [("8.8.4.4", 443)] and b"FAKE-PT-0001" in rest


@pytest.mark.parametrize("authority", ["PUB.Example.ORG:443", "pub.example.org.:443"])
def test_a_listed_name_passes_in_any_case_and_with_its_trailing_dot(make_proxy, authority):
    p, dial, _ = _limited(make_proxy, ["pub.example.org"], {"pub.example.org": PUBLIC})
    try:
        line, _ = ask(p, authority)
    finally:
        dial.close()
    assert _status(line) == 200, line


def test_an_unlisted_name_is_refused_with_the_key_to_edit(make_proxy):
    p, dial, res = _limited(make_proxy, ["pub.example.org"], {"other.example.org": PUBLIC})
    line, rest = ask(p, "other.example.org:443")
    assert _status(line) == 403, line
    assert "[network] allowed_domains" in line, line          # the step, in the status line
    assert b"[network] allowed_domains" in rest
    assert dial.calls == []
    assert res.calls == [], "an unlisted name is refused before any lookup"
    refused = p.refusal_line()
    assert "other.example.org" in refused and "[network] allowed_domains" in refused, refused


@pytest.mark.parametrize("authority", ["203.0.113.5:443", "[2001:db8::5]:443"])
def test_an_ip_literal_is_refused_unless_listed(make_proxy, authority):
    p, dial, _ = _limited(make_proxy, ["pub.example.org"], {})
    line, _ = ask(p, authority)
    assert _status(line) == 403 and "[network] allowed_domains" in line, line
    assert dial.calls == []


def test_a_listed_ip_literal_passes(make_proxy):
    p, dial, _ = _limited(make_proxy, ["8.8.4.4:443", "[2001:4860:4860::8844]"], {})
    try:
        assert _status(ask(p, "8.8.4.4:443")[0]) == 200
        assert _status(ask(p, "[2001:4860:4860::8844]:443")[0]) == 200
    finally:
        dial.close()
    assert dial.calls == [("8.8.4.4", 443), ("2001:4860:4860::8844", 443)]


def test_a_port_limit_holds(make_proxy):
    p, dial, _ = _limited(make_proxy, ["pub.example.org:443"], {"pub.example.org": PUBLIC})
    try:
        assert _status(ask(p, "pub.example.org:443")[0]) == 200
        line, _ = ask(p, "pub.example.org:22")
    finally:
        dial.close()
    assert _status(line) == 403 and "[network] allowed_domains" in line, line
    assert dial.calls == [("8.8.4.4", 443)]


def test_a_listed_name_still_gets_the_address_check(make_proxy):
    # the list narrows the proxy; it never opens this machine or a private range
    p, dial, _ = _limited(make_proxy, ["in.example.org"], {"in.example.org": ["10.1.2.3"]})
    line, _ = ask(p, "in.example.org:443")
    assert _status(line) == 403 and "private" in line, line
    assert dial.calls == []


def test_without_the_limit_any_public_name_passes_as_today(make_proxy):
    p, dial, _ = _limited(make_proxy, None, {"any.example.org": PUBLIC})
    try:
        assert _status(ask(p, "any.example.org:443")[0]) == 200
    finally:
        dial.close()


# --- the config reaches the proxy; one key, one meaning ------------------------------------------

def test_one_config_gives_mode_a_and_the_proxy_the_same_list(tree):
    from phiward import config, install, wholetool
    _add('[network]\nlimit = true\nallowed_domains = ["pub.example.org", "*.mirror.example.org:443",'
         ' "203.0.113.5"]\n')
    cfg = config.load(str(tree / "repo"))
    assert not cfg.problem, cfg.problem
    mode_a = install.wiring(cfg)["sandbox"]["network"]
    assert mode_a["strictAllowlist"] is True
    assert wholetool.proxy_hosts(cfg, {}, claude=False) == mode_a["allowedDomains"]


def test_without_the_limit_neither_mode_limits(tree):
    from phiward import config, install, wholetool
    _add('[network]\nallowed_domains = ["pub.example.org"]\n')
    cfg = config.load(str(tree / "repo"))
    assert "network" not in install.wiring(cfg)["sandbox"]
    assert wholetool.proxy_hosts(cfg, {}, claude=True) is None


def test_claude_code_keeps_its_model_providers_host(tree):
    from phiward import config, wholetool
    _add('[network]\nlimit = true\nallowed_domains = []\n')
    cfg = config.load(str(tree / "repo"))
    assert wholetool.proxy_hosts(cfg, {}, claude=True) == ["api.anthropic.com:443"]
    assert wholetool.proxy_hosts(cfg, {"ANTHROPIC_BASE_URL": "https://LLM.Example.ORG:8443/v1"},
                                 claude=True) == ["llm.example.org:8443"]
    assert wholetool.proxy_hosts(cfg, {"ANTHROPIC_BASE_URL": "https://[2001:db8::9]/"},
                                 claude=True) == ["[2001:db8::9]:443"]
    assert wholetool.proxy_hosts(cfg, {}, claude=False) == []


def test_a_project_file_cannot_add_a_host_for_the_proxy(tree):
    from phiward import config, wholetool
    _add('[network]\nlimit = true\nallowed_domains = ["pub.example.org"]\n')
    (tree / "repo" / ".phiward.toml").write_text(
        '[network]\nlimit = false\nallowed_domains = ["evil.example.org"]\n')
    cfg = config.load(str(tree / "repo"))
    assert wholetool.proxy_hosts(cfg, {}, claude=False) == ["pub.example.org"]


PROBE = """
import os, socket, urllib.parse
u = urllib.parse.urlsplit(os.environ['HTTPS_PROXY'])
import base64
auth = base64.b64encode(f'{u.username}:{u.password}'.encode()).decode()
s = socket.create_connection((u.hostname, u.port), timeout=10)
s.sendall(f'CONNECT unlisted.example.org:443 HTTP/1.1\\r\\nProxy-Authorization: Basic {auth}\\r\\n\\r\\n'.encode())
print('STATUS', s.recv(4096).split(b'\\r\\n')[0].decode())
"""


@needs_confine
def test_launch_hands_the_limit_to_its_proxy(tree):
    _add('[network]\nlimit = true\nallowed_domains = ["pub.example.org"]\n')
    code, out = launch(tree, PROBE)
    line = [ln for ln in out.splitlines() if ln.startswith("STATUS ")]
    assert line, out
    assert " 403 " in line[0] and "[network] allowed_domains" in line[0], line[0]


# --- review round: numeric spellings, empty labels, bracketed IPv4, the model host ---------------

@pytest.mark.parametrize("host, entry", [
    ("8.0x8.4.4", "*.4.4"),          # the system reads it as 8.8.4.4
    ("0x7f.0.0.1", "*.0.0.1"),
    ("1.2.3", "*.2.3"),              # inet_aton: 1.2.0.3
    ("0127.0.0.1", "*.0.0.1"),
    ("2130706433", "2130706433"),    # one number: an address, never a name
])
def test_a_number_spelled_as_a_name_never_matches(host, entry):
    from phiward import config
    assert config.domain_allows(host, 443, [entry]) is False


@pytest.mark.parametrize("entry", ["*.4.4", "*.0.0.1", "example.123", "[203.0.113.5]",
                                   "[203.0.113.5]:443"])
def test_an_entry_over_numbers_or_a_bracketed_ipv4_is_a_config_problem(entry):
    from phiward import config
    assert config.domain_problem(entry), entry


@pytest.mark.parametrize("entry", ["203.0.113.5", "203.0.113.5:443", "[2001:db8::1]",
                                   "pub.example.org", "*.example.org"])
def test_the_usual_entries_stay_valid(entry):
    from phiward import config
    assert config.domain_problem(entry) == "", entry


@pytest.mark.parametrize("authority", [".example.org:443", "a..example.org:443"])
def test_a_target_with_an_empty_label_is_refused(make_proxy, authority):
    p, dial, res = _limited(make_proxy, ["*.example.org"], {})
    line, _ = ask(p, authority)
    assert _status(line) == 400, line
    assert dial.calls == [] and res.calls == []


def test_a_model_host_the_list_cannot_hold_stops_the_start(tree):
    from phiward import config, wholetool
    _add('[network]\nlimit = true\nallowed_domains = []\n')
    cfg = config.load(str(tree / "repo"))
    with pytest.raises(wholetool.LaunchError, match="ANTHROPIC_BASE_URL"):
        wholetool.proxy_hosts(cfg, {"ANTHROPIC_BASE_URL": "https://llm_gw.example.org/"},
                              claude=True)


def test_start_proxy_hands_the_list_to_the_proxy(tree, monkeypatch):
    from phiward import config, netproxy, wholetool
    _add('[network]\nlimit = true\nallowed_domains = ["pub.example.org"]\n')
    cfg = config.load(str(tree / "repo"))
    got = []
    monkeypatch.setattr(netproxy, "start", lambda env, allow, pair, hosts: got.append(hosts))
    wholetool._start_proxy(cfg, {}, True)
    wholetool._start_proxy(cfg, {}, False, pair=True)
    assert got == [["pub.example.org", "api.anthropic.com:443"], ["pub.example.org"]]
