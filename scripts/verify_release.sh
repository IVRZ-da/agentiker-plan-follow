#!/usr/bin/env bash
# verify_release.sh — Release-Verifikation fuer agentiker-plan-follow (0.6.13).
#
# Prueft der Reihe nach:
#   1. volle Suite mit Coverage (fail_under aus .coveragerc, Default 90)
#   2. Versionskonsistenz (VERSION == plugin.yaml == pyproject.toml == CHANGELOG)
#   3. Live-VERSION == Repo-VERSION und .deploy.json (Commit == HEAD)
#   4. Tag v<VERSION> zeigt auf HEAD (lokal und auf github)
#   5. HEAD == github/main
#   6. GitHub-Release v<VERSION> existiert
#
# Aufruf: bash scripts/verify_release.sh
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PLAN_FOLLOW_PYTHON:-$HOME/.hermes/hermes-agent/venv/bin/python3}"
LIVE="${PLAN_FOLLOW_LIVE_DIR:-$HOME/.hermes/plugins/plan_follow}"
GH_REPO="IVRZ-da/agentiker-plan-follow"
cd "$REPO"

VERSION="$(tr -d '[:space:]' < VERSION)"
TAG="v$VERSION"
HEAD_SHA="$(git rev-parse HEAD)"
LOG="${TMPDIR:-/tmp}/plan_follow_verify_release.log"

fail() { echo "FAIL: $*" >&2; exit 1; }

echo "== 1/6 volle Suite mit Coverage =="
if ! env -u PYTHONPATH "$PY" -m pytest tests -q --cov --cov-config=.coveragerc \
        --cov-report=term --no-header > "$LOG" 2>&1; then
    tail -30 "$LOG"
    fail "pytest rot (Log: $LOG)"
fi
TAIL_LINE="$(tail -3 "$LOG" | tr -d '\r' | tail -1)"
echo "   $TAIL_LINE"
if ! grep -q '^TOTAL' "$LOG"; then
    tail -5 "$LOG"
    fail "Coverage nicht gemessen (keine TOTAL-Zeile)"
fi
echo "   $(grep '^TOTAL' "$LOG" | tail -1)"

echo "== 2/6 Versionskonsistenz =="
env -u PYTHONPATH "$PY" scripts/version_check.py > "$LOG" 2>&1 || { cat "$LOG"; fail "version_check rot"; }
tail -1 "$LOG"

echo "== 3/6 Live-VERSION + .deploy.json =="
LIVE_VERSION="$(tr -d '[:space:]' < "$LIVE/VERSION" 2>/dev/null || true)"
if [ "$LIVE_VERSION" != "$VERSION" ]; then
    fail "Live-VERSION '$LIVE_VERSION' != Repo-VERSION '$VERSION' ($LIVE)"
fi
[ -f "$LIVE/.deploy.json" ] || fail "kein .deploy.json in $LIVE"
env -u PYTHONPATH "$PY" - "$LIVE/.deploy.json" "$HEAD_SHA" <<'PYEOF'
import json, sys
meta = json.load(open(sys.argv[1], encoding="utf-8"))
if meta.get("commit") != sys.argv[2]:
    raise SystemExit(f"FAIL: .deploy.json commit {meta.get('commit')} != HEAD {sys.argv[2]}")
PYEOF
echo "   Live $LIVE_VERSION, deployed commit == HEAD ${HEAD_SHA:0:7}"

echo "== 4/6 Tag $TAG =="
LOCAL_TAG="$(git rev-list -n 1 "$TAG" 2>/dev/null || true)"
[ "$LOCAL_TAG" = "$HEAD_SHA" ] || fail "lokal: Tag $TAG zeigt nicht auf HEAD ($LOCAL_TAG)"
# annotierte Tags: ls-remote zeigt Tag-Objekt und (^{}) den Commit
REMOTE_TAG="$(git ls-remote --tags github "refs/tags/$TAG^{}" | cut -f1 | head -1)"
if [ -z "$REMOTE_TAG" ]; then
    REMOTE_TAG="$(git ls-remote --tags github "refs/tags/$TAG" | cut -f1 | head -1)"
fi
[ "$REMOTE_TAG" = "$HEAD_SHA" ] || fail "github: Tag $TAG fehlt oder zeigt nicht auf HEAD ($REMOTE_TAG)"

echo "== 5/6 HEAD == github/main =="
REMOTE_MAIN="$(git ls-remote github refs/heads/main | cut -f1 | head -1)"
[ "$REMOTE_MAIN" = "$HEAD_SHA" ] || fail "github/main $REMOTE_MAIN != HEAD $HEAD_SHA"

echo "== 6/6 GitHub-Release $TAG =="
gh release view "$TAG" -R "$GH_REPO" --json tagName,isPrerelease,url \
    -q '(.tagName + " prerelease=" + (.isPrerelease|tostring) + " " + .url)' > "$LOG" 2>&1 \
    || { cat "$LOG"; fail "kein GitHub-Release $TAG"; }
echo "   $(cat "$LOG")"

echo "OK: Release $VERSION verifiziert (Suite, Version, Live, Tag, GitHub, Release)"
