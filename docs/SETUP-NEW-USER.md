# Setting secondchair up for one person (written so your Claude can follow it)

Shortcut: paste the ready-made text from `docs/INSTALL-WITH-CLAUDE.md` into Claude Code and it does the steps below for you.

This is for someone who wants secondchair on their own machine. It does not need anything from the person who
wrote it: no pipeline system, no shared server, no API key. Everything optional is off until you switch it on.

## 1. Get the code and keep it current

```bash
git clone https://github.com/northstage/secondchair ~/secondchair
cd ~/secondchair && git checkout main && git pull
```

To update later: `git pull`, then rerun the install script (Mac) or `pip install -e ".[stt-linux,test]"` (Linux),
and restart the server. The header of the dashboard shows the build (`<version>+<commit>`): it must match `git rev-parse --short HEAD`.

## 2. Install

- **Mac (Apple Silicon, macOS 14+)**: `scripts/install-mac.sh` (add `--launchagent` to keep it running at login). It builds the
  audio tap that hears the call.
- **Linux**: `python3.12 -m venv .venv && .venv/bin/pip install -e ".[stt-linux,test]"`. There is no system-audio tap on Linux; use
  `--source monitor` (PipeWire/PulseAudio monitor, needs `parec`) or `--source file --audio clip.wav`, or type questions into the dashboard.

## 3. Live answers: your own Claude login

Live answers run through the Claude CLI on your subscription. There is no API key to set up.

1. Install Claude Code, run `claude` once and type `/login`.
2. Start the server from your own desktop session. On a Mac the login sits in the keychain and cannot be read over SSH.
3. If answers fail with "Failed to authenticate", the login expired: run `claude` and `/login` again on that machine.

Transcribe mode and answers from the built-in knowledge base work without a login. The API provider (`--provider api`,
your own key from `SECONDCHAIR_API_KEY` or `~/.config/secondchair/api_key`) exists but is not used by default and
never needed.

## 4. Start

```bash
.venv/bin/secondchair serve --source tap --stt mlx --provider claude-cli --language en --model claude-sonnet-5-5
```

Open http://127.0.0.1:8765, accept the consent dialog, press Start. Mac: the first run asks for the audio-capture permission
(System Settings, Privacy & Security, Screen & System Audio Recording, System Audio Recording Only), for the app that starts the server.
Tell the people on a call that you transcribe it; recording others without consent can be a criminal offence in some countries.

## 4b. Meetings in person (no call on the computer)

On Home or a call's page, set "Audio" to "room microphone (in person)" before Start, with mode Transcribe. The default microphone of the
machine is recorded instead of the call audio. macOS asks once for microphone permission (for the app that started the server).
Put the microphone close to the speakers. Tell everyone in the room first.

Speaker names are optional: install the extra (`pip install -e ".[speakers]"`), turn on "Speaker labels (room meetings)" in
Settings (the model, about 40 MB, downloads once), enter your name there and, if you like, record your voice so you are named
automatically. Type who is in the room before Start. Details: `docs/DIARIZATION.md`.

## 5. Settings you decide for yourself (Settings page, all off until you switch them on)

| Setting | What it does | Needs |
|---|---|---|
| Send the transcript when a call ends (`upload_transcripts`) | uploads the whole-call transcript of a call linked to a pipeline interview when you press Stop | a pipeline system, see 6 |
| Company logos (`company_logos`) | shows each call's company icon, fetched once from the company's own website | nothing |
| Company websites (`company_domains`) | tells secondchair the real website of a company so the right icon is used (a guessed domain is never used) | nothing |
| Calendars | add an iCal feed to list its calls under Upcoming | a calendar's secret iCal URL |

Without a pipeline system, none of the upload and shared-list features show up. Everything else works: add a call by hand on Home
("Add a call"), start it, and the session is named after the call. Manual calls and calendar feeds are stored only on this device
(`~/.config/secondchair/calls.json`, `settings.json`), so they are lost if you change machine unless you have a pipeline system.

## 6. Optional: a pipeline system

Only if you have one. Put `{"url": "https://..."}` in `~/.config/secondchair/pipeline.json` and the token in
`~/.config/secondchair/pipeline_token` (mode 600). Then Upcoming also lists its interviews and its shared calls, past sessions link to their
interview, and the upload setting above works. Details in the README, "Optional pipeline system". Without these two files nothing
is ever read or sent.

## 7. Where things are kept (all local)

- Transcripts: `~/Documents/secondchair/transcripts/`; interview answer logs: `~/Documents/secondchair/interviews/`.
- Settings and caches: `~/.config/secondchair/` (`settings.json`, `calls.json`, `session_titles.json`, `session_links.json`, `logos/`).
- A start more than 10 minutes after the last stop is a new session with its own files.
- Never commit transcripts, `calls.json`, keys or logs, and do not paste real call content into issues.

## 8. Quick checks when something is wrong

- `curl -s http://127.0.0.1:8765/api/state` shows the build, whether it is listening and where the key (if any) came from.
- Listening, but no sound: the audio-capture permission belongs to a different app, or the output device changed after Start (Stop, change output, Start).
- English-looking garbage: the language badge does not match the speaker; switch it first.
- Tests: `.venv/bin/pytest tests/unit -q` (fast, no network). Do not run the live or quality evals: they cost money.
