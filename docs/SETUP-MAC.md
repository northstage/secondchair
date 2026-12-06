# Setting up secondchair on a Mac (for a person and for their Claude Code)

Written so that Claude Code can follow it step by step on the Mac that will run the interview. Run the commands from
the desktop session (Terminal or iTerm on the Mac itself), not over SSH: the Claude login and the audio permission
belong to the desktop app.

## 1. Requirements

Apple Silicon Mac, macOS 14.2 or newer, 16 GB RAM, Xcode command line tools (`xcode-select --install`), Python 3.12
(`brew install python@3.12`), git with access to `northstage/secondchair` (private; accept the invitation first).

## 2. Install

```bash
git clone git@github.com:northstage/secondchair.git ~/secondchair && cd ~/secondchair
python3.12 -m venv .venv && .venv/bin/pip install -e ".[stt-mac]"
(cd native/tap && swift build -c release)          # builds secondchair-tap, the system-audio helper
```

The first start downloads the speech models (about 1.5 GB for German and Italian) and builds the knowledge-base
index. Let it finish once before a real call.

## 3. Your own answer engine (never someone else's)

Pick one. Each person uses their own.
- **Claude subscription (no API credit):** install Claude Code, run `claude`, then `/login`. Start the server with
  `--provider claude-cli`.
- **Own Anthropic API key:** put it in `~/.config/secondchair/api_key` (`chmod 600`) or in `ANTHROPIC_API_KEY`.
  Never paste it into a chat, a commit or a command line.

## 4. Start

```bash
cd ~/secondchair
.venv/bin/secondchair serve --source tap --stt mlx --language it --mode interview \
  --model claude-sonnet-5-5 --provider claude-cli
```

Use `--language en|de|it` to match the speaker; switching later is possible with the badge in the page. Open
`http://127.0.0.1:8765`, read the consent text, accept, press **Start**. The "Listening" indicator stays visible.

Screenshots during a call are off. If you want them, tick the box on the call page (or start with `--screenshots`) and
also allow the same app under Screen & System Audio Recording, "Screen Recording". At most five pictures of the whole
screen are kept on this computer. Tell the other side, since they show the call.

## 5. Audio permission (the usual reason for "hears nothing")

macOS lets only an approved app record system audio. Open System Settings, Privacy & Security, Screen & System Audio
Recording, "System Audio Recording Only", and allow the app you start the server from (Terminal or iTerm). Quit and
reopen that app, then start the server again from it. Check with `native/tap/.build/release/secondchair-tap --list-devices`.

The tap binds to the default output device at Start. Choose the output you will use for the call (speakers or
headphones) first, then press Stop and Start.

## 6. Test before the real call (five minutes)

1. Start a call app or play a video that asks a technical question, with sound through the chosen output.
2. Or ask the Mac itself: `say -v Samantha "What is a Kubernetes pod and how does it differ from a container"`.
3. The question must appear within about a second and an answer within 1 to 9 seconds. If nothing appears, read
   section 5. If the page says "not sure I heard it right", the speech model was unsure; the larger model listens again.
4. Type a question into the box to check the answer engine alone.

## 7. Rules

- Tell the participants that you use a transcription tool. Recording others without consent can be a criminal offence,
  for example in Switzerland.
- Check whether the interview allows AI tools. Some employers forbid them unless the interviewer agrees.
- The page is a normal visible window. Nothing here hides it from screen sharing, and nothing may be added that does.
- Raw audio stays on the Mac; only the question text goes to the answer engine. Do not commit logs or transcripts.
- Update with `git pull && .venv/bin/pip install -e ".[stt-mac]"`, then restart the server.
