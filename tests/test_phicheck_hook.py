"""The masking check asks the hooks too: a Read of the made-up path below each protected root
and pattern must be refused by the hook of a Claude Code session (Mode A), and the one below
each root by the fast hook of `phiward launch`. A hook that allows it fails the check, as an
unmasked path does: doctor warns, launch and the broker refuse."""

import time

import pytest

from phiward import adapters, config, doctor, fasthook, phicheck, wholetool
from phiward.adapters import claude
from phiward.core import ALLOWED, ASK, DENY, Decision, dispatch
from phiward.guards import protected_paths

ROOT = "a made-up path below protected root 1 is not refused by the hook"
PATTERN = "a made-up path below protected pattern 1 is not refused by the hook"
FAST = "a made-up path below protected root 1 is not refused by the hook of `phiward launch`"


def check(tree):
    repo = str(tree / "repo")
    return phicheck.check(config.load(repo), repo)


def test_the_hooks_refuse_the_made_up_paths(tree):
    r = check(tree)
    assert r.failed == [], r


def test_a_hook_that_allows_fails_the_check(tree, monkeypatch):
    monkeypatch.setitem(adapters.GUARDS, protected_paths.NAME, lambda a, c: ALLOWED)
    r = check(tree)
    assert r.failed == [ROOT, PATTERN], r
    assert r.summary == "masking check: 2 problems", r


def test_a_hook_that_asks_fails_the_check(tree, monkeypatch):
    monkeypatch.setitem(adapters.GUARDS, protected_paths.NAME,
                        lambda a, c: Decision(ASK, "fake", "fake"))
    assert check(tree).failed == [ROOT, PATTERN]


def test_a_fast_hook_that_allows_fails_the_check(tree, monkeypatch):
    monkeypatch.setattr(fasthook, "_protected", lambda *a: False)
    assert check(tree).failed == [FAST]


def test_the_words_name_no_root(tree, monkeypatch):
    monkeypatch.setitem(adapters.GUARDS, protected_paths.NAME, lambda a, c: ALLOWED)
    monkeypatch.setattr(fasthook, "_protected", lambda *a: False)
    text = " ".join(check(tree).failed)
    for w in (str(tree), "/phi", "runs", phicheck.CANARY):
        assert w not in text, (w, text)


def test_headless_lists_the_failure(tree, monkeypatch):
    monkeypatch.setitem(adapters.GUARDS, protected_paths.NAME, lambda a, c: ALLOWED)
    probs = doctor.headless_problems(str(tree / "repo"), str(tree / "home"))
    assert f"masking check: {ROOT}" in probs, probs


# --- the review round: the hook's own action, the speed with many roots -----------------------

def _load(tree, body):
    (tree / "home" / "phiward.toml").write_text(body)
    cfg = config.load(str(tree / "repo"))
    assert not cfg.problem, cfg.problem
    return cfg


@pytest.mark.parametrize("name", ["phi{a,b}", "phi\\\\x"])
def test_a_root_the_real_hook_refuses_passes_the_check(tree, name):
    cfg = _load(tree, f'[protected_paths]\nroots = ["{tree}/{name}"]\n')
    repo = str(tree / "repo")
    path = f"{cfg.roots[0]}/{phicheck.CANARY}"
    action, _ = claude.to_action({"tool_name": "Read", "tool_input": {"file_path": path},
                                  "cwd": repo})
    assert dispatch(action, cfg, adapters.GUARDS).verdict == DENY  # the real hook refuses
    assert phicheck.check(cfg, repo).failed == []


def test_a_brace_pattern_the_real_hook_refuses_passes_the_check(tree):
    cfg = _load(tree, f'[protected_paths]\nroots = ["{tree}/phi"]\n'
                      f'patterns = ["{tree}/runs/run{{1,2}}/*"]\n')
    assert phicheck.check(cfg, str(tree / "repo")).failed == []


def test_the_check_stays_quick_with_twenty_local_roots(tree):
    roots = ", ".join(f'"{tree}/phi/r{i}"' for i in range(20))
    cfg = _load(tree, f"[protected_paths]\nroots = [{roots}]\n")
    start = time.monotonic()
    r = phicheck.check(cfg, str(tree / "repo"))
    took = time.monotonic() - start
    assert r.failed == [], r
    assert took < 0.5, took


def test_the_fast_hook_gets_its_roots_as_launch_gives_them(tree, monkeypatch):
    # launch hands the fast hook its roots as JSON (wholetool.hook_roots); a value it cannot
    # read leaves the fast hook with no roots, and the check must see that
    monkeypatch.setattr(wholetool, "hook_roots", lambda cfg: "not json")
    assert check(tree).failed == [FAST]
