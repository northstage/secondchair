#!/bin/bash
# Install or update secondchair on an Apple Silicon Mac, straight from GitHub. Safe to run again.
#
#   gh repo clone northstage/secondchair ~/secondchair && ~/secondchair/scripts/install-mac.sh
#
# Options:  --launchagent   also keep the server running at login (interview mode, English, Sonnet)
# Needs: git, the Xcode command line tools (swift) and Python 3.12 (python3.12 on the PATH, or uv).
set -euo pipefail

DIR="${SECONDCHAIR_DIR:-$HOME/secondchair}"
REPO="${SECONDCHAIR_REPO:-northstage/secondchair}"
BRANCH="${SECONDCHAIR_BRANCH:-main}"
KEY_FILE="$HOME/.config/secondchair/api_key"
LAUNCHAGENT=0
for arg in "$@"; do [ "$arg" = "--launchagent" ] && LAUNCHAGENT=1; done

say() { printf '\n==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

[ "$(uname -s)" = "Darwin" ] || die "this installer is for macOS; on Linux use: pip install -e '.[stt-linux]'"
[ "$(uname -m)" = "arm64" ] || die "Apple Silicon is required (mlx-whisper)"
command -v git >/dev/null || die "git is missing"
xcode-select -p >/dev/null 2>&1 || die "run 'xcode-select --install' first (it provides swift), then run this again"

say "Source"
if [ -n "${SECONDCHAIR_NO_PULL:-}" ]; then
  echo "using the files already in $DIR (SECONDCHAIR_NO_PULL)"
elif [ -d "$DIR/.git" ]; then
  git -C "$DIR" fetch --quiet origin "$BRANCH"
  git -C "$DIR" checkout --quiet "$BRANCH"
  git -C "$DIR" pull --ff-only --quiet origin "$BRANCH"
else
  if command -v gh >/dev/null; then gh repo clone "$REPO" "$DIR" -- --branch "$BRANCH" --quiet
  else git clone --quiet --branch "$BRANCH" "https://github.com/$REPO.git" "$DIR"; fi
fi
cd "$DIR"
[ -d .git ] && echo "at $(git rev-parse --short HEAD)"

say "Python environment"
if command -v python3.12 >/dev/null; then PY="$(command -v python3.12)"
elif command -v uv >/dev/null; then uv python install 3.12 >/dev/null; PY="$(uv python find 3.12)"
else die "Python 3.12 is missing: 'brew install python@3.12' or install uv (https://docs.astral.sh/uv/), then run again"; fi
[ -x .venv/bin/python ] || "$PY" -m venv .venv
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -e ".[stt-mac]"

say "Audio tap (Swift)"
(cd native/tap && swift build -c release 2>&1 | tail -2)
TAP="$DIR/native/tap/.build/release/secondchair-tap"
[ -x "$TAP" ] || die "the audio tap did not build"

say "Screen reader (Swift, for coding and whiteboard interviews)"
(cd native/screen && swift build -c release 2>&1 | tail -2)
[ -x "$DIR/native/screen/.build/release/secondchair-screen" ] || echo "note: the screen reader did not build; coding mode still works with the paste box"

say "Claude Code skill (so Claude knows how to start and fix secondchair)"
mkdir -p "$HOME/.claude/skills/secondchair" && cp "$DIR/skills/secondchair/SKILL.md" "$HOME/.claude/skills/secondchair/SKILL.md" && echo "installed ~/.claude/skills/secondchair"

say "Live answers (your own Claude login, no API key)"
if command -v claude >/dev/null 2>&1; then echo "Claude Code found: run 'claude' once and type /login if you have not yet (needed for live answers)"
else echo "Claude Code is not installed: install it, run 'claude' and type /login (needed for live answers; transcribe mode works without it)"; fi

ARGS="serve --source tap --stt mlx --language en --mode interview --provider claude-cli --model claude-sonnet-5-5"
if [ "$LAUNCHAGENT" = 1 ]; then
  say "LaunchAgent"
  PLIST="$HOME/Library/LaunchAgents/io.secondchair.serve.plist"
  mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs/secondchair"
  {
    echo '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict>'
    echo '<key>Label</key><string>io.secondchair.serve</string><key>RunAtLoad</key><true/><key>KeepAlive</key><true/>'
    echo "<key>WorkingDirectory</key><string>$DIR</string><key>ProgramArguments</key><array><string>$DIR/.venv/bin/secondchair</string>"
    for a in $ARGS; do echo "<string>$a</string>"; done
    echo '</array>'
    echo "<key>StandardOutPath</key><string>$HOME/Library/Logs/secondchair/serve.log</string><key>StandardErrorPath</key><string>$HOME/Library/Logs/secondchair/serve.log</string></dict></plist>"
  } > "$PLIST"
  launchctl bootout "gui/$(id -u)/io.secondchair.serve" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$PLIST"
  echo "running at http://127.0.0.1:8765/"
fi

say "Done"
cat <<EOF
Start it:   cd "$DIR" && .venv/bin/secondchair $ARGS
Then open:  http://127.0.0.1:8765/   (accept the consent dialog, press Start)

The first time the audio tap runs, macOS asks to allow system audio recording. If the dashboard stays silent while
audio plays, open System Settings > Privacy & Security > Screen & System Audio Recording and allow the app you
started it from (Terminal, or the app running the LaunchAgent), then restart that app. See README, "Known issues".
Update later by running this script again.
EOF
