#!/bin/bash
# Install or update secondchair on Linux, straight from GitHub. Safe to run again.
#
#   git clone https://github.com/northstage/secondchair ~/secondchair && ~/secondchair/scripts/install-linux.sh
#
# Options:  --systemd   also install a systemd user unit that keeps the server running (interview mode, English)
# Needs: git, Python 3.12 (python3.12 on the PATH, or uv) and, to hear a call, PipeWire or PulseAudio with the parec command.
set -euo pipefail

DIR="${SECONDCHAIR_DIR:-$HOME/secondchair}"
REPO="${SECONDCHAIR_REPO:-northstage/secondchair}"
BRANCH="${SECONDCHAIR_BRANCH:-main}"
SYSTEMD=0
for arg in "$@"; do [ "$arg" = "--systemd" ] && SYSTEMD=1; done

say() { printf '\n==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

[ "$(uname -s)" = "Linux" ] || die "this installer is for Linux; on a Mac use scripts/install-mac.sh"
command -v git >/dev/null || die "git is missing"

say "Source"
if [ -n "${SECONDCHAIR_NO_PULL:-}" ]; then
  echo "using the files already in $DIR (SECONDCHAIR_NO_PULL)"
elif [ -d "$DIR/.git" ]; then
  git -C "$DIR" fetch --quiet origin "$BRANCH"
  git -C "$DIR" checkout --quiet "$BRANCH"
  git -C "$DIR" pull --ff-only --quiet origin "$BRANCH"
else
  git clone --quiet --branch "$BRANCH" "https://github.com/$REPO.git" "$DIR"
fi
cd "$DIR"
[ -d .git ] && echo "at $(git rev-parse --short HEAD)"

say "Python environment"
if command -v python3.12 >/dev/null; then PY="$(command -v python3.12)"
elif command -v uv >/dev/null; then uv python install 3.12 >/dev/null; PY="$(uv python find 3.12)"
else die "Python 3.12 is missing: install python3.12 with your package manager, or install uv (https://docs.astral.sh/uv/), then run again"; fi
[ -x .venv/bin/python ] || "$PY" -m venv .venv
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -e ".[stt-linux]"

say "Audio (hearing a call)"
if command -v parec >/dev/null; then echo "parec found: --source monitor can hear the speakers"
else echo "note: parec is missing, so --source monitor cannot hear a call; install pulseaudio-utils (Debian, Ubuntu) or libpulse (Arch). Typing questions and --source file still work"; fi

say "Claude Code skill (so Claude knows how to start and fix secondchair)"
mkdir -p "$HOME/.claude/skills/secondchair" && cp "$DIR/skills/secondchair/SKILL.md" "$HOME/.claude/skills/secondchair/SKILL.md" && echo "installed ~/.claude/skills/secondchair"

say "Live answers (your own Claude login, no API key)"
if command -v claude >/dev/null 2>&1; then echo "Claude Code found: run 'claude' once and type /login if you have not yet (needed for live answers)"
else echo "Claude Code is not installed: install it, run 'claude' and type /login (needed for live answers; transcribe mode and prepared answers work without it)"; fi

ARGS="serve --source monitor --provider claude-cli --language en"
if [ "$SYSTEMD" = 1 ]; then
  say "systemd user unit"
  UNIT_DIR="$HOME/.config/systemd/user"; mkdir -p "$UNIT_DIR"
  cat > "$UNIT_DIR/secondchair.service" <<UNIT
[Unit]
Description=secondchair (local assistant for calls and meetings)

[Service]
ExecStart=$DIR/.venv/bin/secondchair $ARGS
Restart=on-failure

[Install]
WantedBy=default.target
UNIT
  systemctl --user daemon-reload
  systemctl --user enable --now secondchair.service
  echo "started: systemctl --user status secondchair"
fi

say "Done"
echo "Start:  $DIR/.venv/bin/secondchair $ARGS"
echo "Then open http://127.0.0.1:8765, accept the consent dialog and press Start."
echo "Tell everyone on a call or in a room that it is transcribed."
