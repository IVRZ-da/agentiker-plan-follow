#!/usr/bin/env bash
# release_preflight.sh — Preflight VOR Tag/Push (C4, 0.8.34).
#
# Prueft: Versionskonsistenz (VERSION/plugin.yaml/pyproject/CHANGELOG/SKILL),
# README aktuell (generate_readme.py), volle Testsuite.
# Lehre aus 0.8.32: Suite-Fail wurde erst im verify_release.sh NACH dem Tag sichtbar.
#
# Usage: scripts/release_preflight.sh [--no-tests]
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1
PY="${VENV_PYTHON:-$HOME/.hermes/hermes-agent/venv/bin/python3}"
RUN_TESTS=1
WEB_DEPLOY="${1:-}"
[ "$WEB_DEPLOY" = "--no-tests" ] && RUN_TESTS=0

fail=0

echo "== 1/3 Versionskonsistenz =="
env -u PYTHONPATH "$PY" scripts/version_check.py || fail=1

echo "== 2/3 README aktuell =="
if [ -f README.md ]; then
    before="$(sha256sum README.md | cut -d' ' -f1)"
    env -u PYTHONPATH "$PY" scripts/generate_readme.py >/dev/null || fail=1
    after="$(sha256sum README.md | cut -d' ' -f1)"
    if [ "$before" != "$after" ]; then
        echo "FAIL: README.md war nicht aktuell — neu generiert, bitte committen"
        fail=1
    else
        echo "OK: README.md aktuell"
    fi
fi

if [ "$RUN_TESTS" = "1" ]; then
    echo "== 3/3 volle Suite =="
    env -u PYTHONPATH "$PY" -m pytest tests -q --no-cov -n auto -p no:cacheprovider || fail=1
else
    echo "== 3/3 Suite uebersprungen (--no-tests) =="
fi

if [ "$fail" = "0" ]; then
    echo "OK: Release-Preflight gruen — Tag/Push erst danach"
else
    echo "FAIL: Release-Preflight rot — kein Tag/Push"
fi
exit "$fail"
