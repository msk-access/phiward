"""The masking check tests `[network] limit` too: with the list phiward writes into Claude Code's
user settings (Mode A) and the one launch's proxy gets, a made-up host of each
`allowed_domains` entry is allowed and a made-up unlisted host is refused, by the decision code
Mode A uses (config.domain_allows). No real network. A failure is like the others: doctor
warns, launch and the broker refuse. The words name entry numbers only, never a host."""

import pytest

from phiward import config, install, phicheck, wholetool

LISTED = "network limit: [network] allowed_domains entry 1 is not allowed"
UNLISTED = "network limit: a host not in [network] allowed_domains is not refused"
PROXY = " by the proxy of `phiward launch`"
SETTINGS = ("network limit: the Claude Code settings phiward writes do not limit the network")


def net_cfg(tree, hosts, limit="true"):
    p = tree / "home" / "phiward.toml"
    p.write_text(p.read_text() + f"[network]\nlimit = {limit}\nallowed_domains = ["
                 + ", ".join(f'"{h}"' for h in hosts) + "]\n")
    cfg = config.load(str(tree / "repo"))
    assert not cfg.problem, cfg.problem
    return cfg


def check(cfg, tree):
    return phicheck.check(cfg, str(tree / "repo"))


@pytest.mark.parametrize("hosts", [
    ["fake-host-0001.example.org"], ["*.fake-lab.example.org"], ["fake-host-0002.example.org:8443"],
    ["192.0.2.7"], ["[2001:db8::7]:443"], [], ["fake-a.example.org", "*.fake-b.example.org"]])
def test_a_working_limit_passes(tree, hosts):
    r = check(net_cfg(tree, hosts), tree)
    assert r.failed == [], r


def test_the_ok_line_says_what_was_tested(tree):
    r = check(net_cfg(tree, ["fake-a.example.org", "*.fake-b.example.org"]), tree)
    assert "the network limit: 2 hosts allowed, 1 refused" in r.summary, r


def test_without_the_limit_nothing_is_decided(tree, monkeypatch):
    def boom(*_a):
        raise AssertionError("decided without [network] limit")
    monkeypatch.setattr(config, "domain_allows", boom)
    assert check(net_cfg(tree, ["fake-host-0001.example.org"], limit="false"), tree).failed == []


def test_a_decision_that_allows_every_host_fails(tree, monkeypatch):
    cfg = net_cfg(tree, ["fake-host-0001.example.org"])
    monkeypatch.setattr(config, "domain_allows", lambda h, p, e: True)
    assert check(cfg, tree).failed == [UNLISTED, UNLISTED + PROXY]


def test_a_decision_that_refuses_every_host_fails(tree, monkeypatch):
    cfg = net_cfg(tree, ["fake-host-0001.example.org"])
    monkeypatch.setattr(config, "domain_allows", lambda h, p, e: False)
    assert check(cfg, tree).failed == [LISTED, LISTED + PROXY]


def test_settings_without_the_strict_allowlist_fail(tree, monkeypatch):
    cfg = net_cfg(tree, ["fake-host-0001.example.org"])
    real = install.wiring

    def loose(*a, **k):
        out = real(*a, **k)
        out["sandbox"]["network"].pop("strictAllowlist")
        return out
    monkeypatch.setattr(install, "wiring", loose)
    assert check(cfg, tree).failed == [SETTINGS]


def test_settings_that_list_another_host_fail(tree, monkeypatch):
    cfg = net_cfg(tree, ["fake-host-0001.example.org"])
    real = install.wiring

    def other(*a, **k):
        out = real(*a, **k)
        out["sandbox"]["network"]["allowedDomains"] = ["fake-other.example.org"]
        return out
    monkeypatch.setattr(install, "wiring", other)
    assert check(cfg, tree).failed == [LISTED]


def test_a_proxy_without_a_list_fails(tree, monkeypatch):
    cfg = net_cfg(tree, ["fake-host-0001.example.org"])
    monkeypatch.setattr(wholetool, "proxy_hosts", lambda *a, **k: None)
    assert check(cfg, tree).failed == [
        "network limit: the proxy of `phiward launch` does not limit the network"]


def test_the_words_name_no_host(tree, monkeypatch):
    cfg = net_cfg(tree, ["fake-host-0001.example.org"])
    monkeypatch.setattr(config, "domain_allows", lambda h, p, e: not h.startswith("fake-host"))
    text = " ".join(check(cfg, tree).failed)
    assert text and "fake" not in text and "example" not in text, text


# --- the review round ---------------------------------------------------------------------------

@pytest.mark.parametrize("entry", ["0x7f000001", "0x7f", "0x7f.1"])
def test_an_address_in_another_spelling_is_a_config_problem(tree, entry):
    # the matcher reads it as an address (never a name) and so allows nothing with it: the
    # loader names it, rather than the check failing on a config that loaded
    p = tree / "home" / "phiward.toml"
    p.write_text(p.read_text() + f'[network]\nlimit = true\nallowed_domains = ["{entry}"]\n')
    cfg = config.load(str(tree / "repo"))
    assert "[network] allowed_domains entry" in cfg.problem, cfg.problem
