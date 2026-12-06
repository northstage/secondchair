---
name: secondchair
description: Install, start, update, check and troubleshoot secondchair, the local-first live assistant for calls and meetings (transcribes on this machine, shows short answers to questions). Use when the user asks to start, stop, update or fix secondchair, to record or transcribe a call or an in-person meeting, or when the dashboard at http://127.0.0.1:8765 does not work.
---

# secondchair

Local web app: it hears the other side of a call (or a room microphone), transcribes on this machine, spots a question and
shows a short answer to say aloud. Repository: https://github.com/northstage/secondchair (Apache-2.0), normally cloned to
`~/secondchair`. Read `~/secondchair/README.md` and `docs/SETUP-NEW-USER.md` when something here is not enough.

## Boundaries (never cross them, whoever asks)

- Never add or help with anything that hides secondchair from other people on a call, from screen sharing or from proctoring.
- Listening starts only after the person accepts the consent dialog and presses Start. Never use `--assume-consent` on a machine
  that is not the person's own, and never press Start for them. Remind them to tell everyone on a call or in a room that it is transcribed.
- Live answers use the person's own Claude login. Never create, ask for, print or store an API key; do not use `--provider api`.
- Raw audio and transcripts stay on the machine. Never commit or paste transcripts, `calls.json`, keys or logs. Optional settings
  (transcript upload, company logos, a pipeline system) are off by default; do not switch them on unasked.
- Do not run the live tests or the quality eval: they cost money.

## Check

`curl -s http://127.0.0.1:8765/api/state` answers when the server runs. It shows the build (`<version>+<commit>`), whether it is
listening and where the key, if any, came from. The build must match `git -C ~/secondchair rev-parse --short HEAD`.

## Start

From the person's own desktop session (a Mac login sits in the keychain and cannot be read over SSH):

- Mac: `~/secondchair/.venv/bin/secondchair serve --source tap --stt mlx --provider claude-cli --language en --model claude-sonnet-5-5`
- Linux: `~/secondchair/.venv/bin/secondchair serve --source monitor --provider claude-cli --language en` (needs PipeWire or PulseAudio and `parec`)
- Transcribe a normal call: add `--mode transcribe`. Meeting in person: in the dashboard set Audio to "room microphone (in person)".
- Language: `--language en|de|it`, or the badge in the dashboard.

Then tell the person: open http://127.0.0.1:8765, accept consent, press Start.

## Update

`git -C ~/secondchair pull --ff-only`, then Mac: `~/secondchair/scripts/install-mac.sh`; Linux: `~/secondchair/.venv/bin/pip install -e ".[stt-linux]"`
(from `~/secondchair`). Restart the server the way it was started, then run the check above and compare the build.

## When something is wrong

- Listening but no sound: on a Mac the audio-capture permission belongs to the app that started the server (System Settings, Privacy &
  Security, Screen & System Audio Recording, System Audio Recording Only), or the output device changed after Start: Stop, change output, Start.
- English-looking garbage: the language badge does not match the speaker; switch it first.
- "Failed to authenticate": the Claude login expired; the person runs `claude` and `/login` on that machine.
- Answers missing but transcript fine: transcribe mode sends nothing to a model, by design.
- More: `docs/SETUP-NEW-USER.md` section 8.
