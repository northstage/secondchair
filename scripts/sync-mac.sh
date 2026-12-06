#!/bin/bash
# Copy this checkout to a Mac and stamp the commit it came from, so the dashboard footer and /api/version tell which
# code runs there. Only files are copied: nothing is built or started, and a running server must be restarted.
#
#   scripts/sync-mac.sh user@mac-mini.local         # the call machine
#   scripts/sync-mac.sh user@macbook.local          # a second Mac
set -euo pipefail

HOST="${1:?usage: sync-mac.sh user@host}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
REMOTE_DIR="${SECONDCHAIR_REMOTE_DIR:-secondchair}"

cd "$HERE"
commit="$(git rev-parse --short HEAD)"
[ -z "$(git status --porcelain secondchair kb)" ] || echo "warning: uncommitted changes in secondchair/ or kb/; the stamp says $commit anyway" >&2
printf '{"commit": "%s", "built": "%s"}\n' "$commit" "$(git log -1 --format=%cI)" > secondchair/build.json
trap 'rm -f "$HERE/secondchair/build.json"' EXIT

rsync -a --delete --exclude __pycache__ secondchair/ "$HOST:$REMOTE_DIR/secondchair/"
rsync -a --exclude build kb/ "$HOST:$REMOTE_DIR/kb/"
rsync -a scripts/ "$HOST:$REMOTE_DIR/scripts/"
rsync -a tests/overnight/ "$HOST:$REMOTE_DIR/tests/overnight/"
rsync -a README.md CHANGELOG.md CLAUDE.md pyproject.toml "$HOST:$REMOTE_DIR/"
echo "synced $commit to $HOST:$REMOTE_DIR (restart the server to run it)"
