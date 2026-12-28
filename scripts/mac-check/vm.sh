#!/bin/sh
# The test suite on macOS, as CI runs it but in a fresh Tart macOS VM on this Mac: one clone of
# the base image per run, Python 3.9 then 3.14 in it (--all: 3.9 to 3.14), one after the other,
# with GITHUB_ACTIONS=1, CI=true, PHIWARD_REQUIRE_CONFINE=1 and PHIWARD_CHECK_SKIPS=1, so the
# tests that run only on a CI runner (a real sandbox start, a launch inside a session, the
# mount and launchd checks) run too. It tests a `git archive` of COMMIT (default HEAD), so
# uncommitted changes are not in it. Made-up data only. The VM is deleted at the end, also on
# a failure or Ctrl-C; one run at a time. It copies the test job of .github/workflows/ci.yml
# (its variables, the selftest, --basetemp): change both together. Not act: act runs a macOS
# job on this Mac itself, where the CI-only tests must not run.
# Needs (the contributing guide, "macOS tests in a VM"): Tart, the image (PHIWARD_MAC_IMAGE, default
# tahoe-base), and uv's own Python builds (`uv python install 3.9 3.14`): the VM's own
# /usr/bin/python3 is not used.
# Usage, from the repository: sh scripts/mac-check/vm.sh [--all] [COMMIT]
# Logs, skip lists and junit files are left in the folder it prints; exit 0 when all passed.
set -eu
# all of it in main: sh reads the whole function before it runs, so a change to this file
# during a run does not change that run
main() {
  versions="3.9 3.14"
  if [ "${1:-}" = "--all" ]; then versions="3.9 3.10 3.11 3.12 3.13 3.14"; shift; fi
  here=$(cd "$(dirname "$0")" && pwd)
  repo=$(cd "$here/../.." && pwd)
  image=${PHIWARD_MAC_IMAGE:-tahoe-base}
  fail() { echo "mac-check: $*" >&2; exit 2; }
  [ "$(uname -s)-$(uname -m)" = "Darwin-arm64" ] || fail "needs a Mac with Apple silicon"
  for t in tart uv git; do
    command -v "$t" >/dev/null || fail "$t not found. Next: see the contributing guide, macOS tests in a VM"
  done
  commit=$(git -C "$repo" rev-parse --verify "${1:-HEAD}^{commit}")
  tart list --quiet 2>/dev/null | grep -qx "$image" || \
    fail "no Tart image $image. Next: tart clone ghcr.io/cirruslabs/macos-tahoe-base:latest $image"

  # uv's own build of each version (self-contained, so it can be copied into the VM)
  pydir=$(uv python dir)
  pys=""
  for v in $versions; do
    p=$(cd "$pydir" && ls -d "cpython-$v".[0-9]*-macos-aarch64-none 2>/dev/null | grep -v '+' |
      grep -Ev '[0-9](a|b|rc)[0-9]' | sort -t. -k3,3n | tail -1 || true)
    [ -n "$p" ] || fail "no uv Python $v (a release, not a pre-release). Next: uv python install $v"
    pys="$pys $p"
  done

  # one run at a time: an atomic lock, never taken over (a killed run leaves it: remove it by hand)
  lock="${TMPDIR:-/tmp}/phiward-mac-check.lock"
  mkdir "$lock" 2>/dev/null || fail "another run holds $lock (pid $(cat "$lock/pid" 2>/dev/null || echo unknown)). If no run is going: rm -r $lock"
  echo $$ > "$lock/pid"
  vm=""
  cleanup() {
    [ -z "$vm" ] || { tart stop "$vm" >/dev/null 2>&1 || true; tart delete "$vm" >/dev/null 2>&1 || true; }
    rm -rf "$lock"
  }
  trap cleanup EXIT
  trap 'exit 2' INT TERM HUP
  # a VM that a killed run left behind (this lock is held, so no other run owns one)
  for old in $(tart list --quiet 2>/dev/null | grep '^phiward-mac-' || true); do
    echo "removing the VM $old that an earlier run left"
    tart stop "$old" >/dev/null 2>&1 || true
    tart delete "$old"
  done

  work=$(mktemp -d)
  mkdir "$work/src"
  git -C "$repo" archive "$commit" | tar -x -C "$work/src"
  [ -z "$(git -C "$repo" status --porcelain)" ] || echo "note: uncommitted changes are not tested"
  echo "testing $(git -C "$repo" log --oneline -1 "$commit") on Python $versions; output in $work"
  uv build -q --wheel -o "$work/dist" "$work/src"
  for p in $pys; do
    v=$(basename "$p" | cut -d- -f2 | cut -d. -f1,2)
    uv pip install -q --python "$pydir/$p/bin/python$v" --target "$work/deps-$v" \
      -c "$work/src/tests/constraints.txt" pytest pytest-timeout
  done

  vm="phiward-mac-$(date +%Y%m%d-%H%M%S)"
  tart clone "$image" "$vm"
  tart set "$vm" --memory 12288 --cpu 6
  tart run --no-graphics "$vm" > "$work/vm.log" 2>&1 &
  i=0
  until tart exec "$vm" true 2>/dev/null; do
    i=$((i + 1)); [ "$i" -le 100 ] || fail "the VM did not start (log: $work/vm.log)"; sleep 3
  done
  (cd "$work" && tar -cf - src dist deps-*) | tart exec -i "$vm" sh -c 'mkdir ~/w && tar -xf - -C ~/w'
  tar -C "$pydir" -cf - $pys | tart exec -i "$vm" sh -c 'mkdir ~/py && tar -xf - -C ~/py'

  status=0
  for p in $pys; do
    v=$(basename "$p" | cut -d- -f2 | cut -d. -f1,2)
    # the last line of the log is the exit code: a VM that stops early leaves none
    tart exec "$vm" sh -c "
      py=\$(ls -d ~/py/cpython-$v.*)/bin/python$v; cd ~/w/src
      { \$py -m venv ~/venv-$v && ~/venv-$v/bin/pip -q install --no-index --no-deps ~/w/dist/*.whl &&
        cp -R ~/w/deps-$v/. \$(~/venv-$v/bin/python -c 'import site; print(site.getsitepackages()[0])')/ &&
        export PATH=~/venv-$v/bin:\$PATH GITHUB_ACTIONS=1 CI=true PHIWARD_REQUIRE_CONFINE=1 \
          PHIWARD_CHECK_SKIPS=1 PHIWARD_WRITE_SKIPS=\$HOME/skips-$v.txt &&
        python -m phiward sanitize --selftest &&
        python -m pytest -p no:cacheprovider -rfE --timeout=300 --basetemp=\$HOME/pt-$v \
          --junitxml=\$HOME/junit-$v.xml; } > ~/log-$v.txt 2>&1
      echo \"exit \$?\" >> ~/log-$v.txt" || true
    for f in "log-$v.txt" "junit-$v.xml" "skips-$v.txt"; do
      tart exec "$vm" sh -c "cat ~/$f" > "$work/$f" 2>/dev/null || true
    done
    summary=$(grep -E '[0-9]+ (passed|failed)' "$work/log-$v.txt" | tail -1 || true)  # shown only
    # pass: the guest's last line says exit 0 (a VM that stopped early leaves none), and a whole
    # junit file shows no skip naming GITHUB_ACTIONS (a test that runs only where it is set)
    last=$(tail -1 "$work/log-$v.txt" 2>/dev/null || true)
    if ! grep -q '</testsuites>' "$work/junit-$v.xml" 2>/dev/null; then
      why="no whole junit file"
    elif grep -q 'GITHUB_ACTIONS' "$work/junit-$v.xml"; then
      why="a test that needs GITHUB_ACTIONS skipped"
    elif [ "$last" != "exit 0" ]; then
      why="${last:-no exit line}"
    else
      why=""
    fi
    if [ -z "$why" ]; then
      echo "== $v: $summary"
    else
      echo "== $v: FAILED ($why): ${summary:-no summary}"
      status=1
    fi
  done
  [ "$status" -eq 0 ] && echo "PASS macOS suites at $(git -C "$repo" rev-parse --short "$commit")" ||
    echo "FAIL macOS suites (logs in $work)"
  return $status
}
main "$@"
exit $?
