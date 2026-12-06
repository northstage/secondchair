# Simulation testing on the Macs

How to test and tune secondchair on the Mac mini M4 and the M5 with spoken questions, without a real interview.
This is the process we settled on in practice. Read the section "Not done yet" before assuming something exists.

Nothing here is built or tested on the shared dev box. The Macs run the app; CI runs the unit and e2e tests.

## The two Macs

| | M4 (Mac mini) | M5 (MacBook Air) |
|---|---|---|
| Reach | `user@mac-mini.local` on the LAN | `user@macbook.local` (LAN or VPN) |
| Dashboard | `http://<host>:8765/` from any device | same, once set up like the M4 |
| Started by | LaunchAgent `io.secondchair.call` running `~/bin/sc-start` | `~/bin/sc-start`, opened in iTerm |

Both Macs read their options from `~/.config/secondchair/serve.args`: `--source tap --stt mlx --language de
--mode interview --model claude-sonnet-5-5 --provider claude-cli --assume-consent --host 0.0.0.0`.
`sc-start` runs `secondchair serve $(cat serve.args)`.

### Remote access (no tunnel)

`--host 0.0.0.0` serves the whole local network and there is no login: the pages, `/api/*` and the WebSocket are open to
anyone who can reach the port, including starting and stopping listening and reading the answers. That is the choice for
a network you control (the LAN, a VPN). HTTP is unencrypted. Do not expose the port to the internet; the consent
dialog or `--assume-consent`, the explicit Start and the visible Listening indicator still apply.

### The login must come from the desktop session

Live answers use the Claude CLI on the Max login (`--provider claude-cli`), so there is no API key and no API spend.
The login sits in the macOS keychain and is not readable over SSH (`claude auth status` says "not logged in" there).
Start the server from the desktop session: `open -a iTerm ~/bin/sc-start`, or a LaunchAgent in the `gui/501` domain
(`launchctl kickstart -k gui/501/<label>`; after editing the plist use `bootout` then `bootstrap`, a kickstart does
not reread it). The login check runs when you press Start.

### Permissions

Screen and window reading needs "Screen & System Audio Recording"; the tap needs "System Audio Recording Only".
iTerm holds both, Terminal only the second, so start the server in iTerm. The tap binds to the default output device
at Start: change the output first, then Stop and Start.

## Updating a Mac and knowing what runs

`scripts/sync-mac.sh <user@host>` copies the checkout (code, KB, scripts) and stamps the commit. Restart the server
afterwards. The running version shows in the dashboard footer (`secondchair 0.2.0 · 1baf833`), in
`GET /api/version` (and `build` in `/api/state`) and as `build` on every line of the answer log. Quote that label in
any test report.

## Controlling a test from outside (HTTP API)

Every step of the loop is an API call, so a script or a session can drive it:
`POST /api/language {"language":"de"}`, `POST /api/start`, `POST /api/stop`, `GET /api/state`, `POST /api/ask`
(typed question). Start and Stop are available to a test run only on the owner's say-so for that run; consent and
the visible "Listening" indicator stay.

## The test loop

1. Make sure the server is up and **not listening** (`/api/state`: `listening: false`).
2. A person presses Start on the dashboard after choosing the language. Nobody and nothing else presses Start
   (consent and the visible "Listening" indicator are not negotiable).
3. Speak a question on the Mac with `say`, over SSH:
   - English `say -v Samantha "..."`, German `say -v Anna "..."`, Italian `say -v Alice "..."`.
   - The tap hears system output only, never the microphone.
4. Read the answer log (`~/Documents/secondchair/interviews/<ts>.jsonl`): the last row has `source` (prepared or
   live), `timings` (`stt_done`, `gate_done`, `lookup_done`, `first_token`, `headline_shown`, `answer_done`, in ms)
   and `usage` (tokens). Read timings, counts and error rows only; interview content stays on the Mac.
5. Look at the dashboard (phone, laptop or a Playwright screenshot) for readability and wrong buttons.
6. Fix the cause, add a unit test, open a PR, wait for `unit-and-kb` **and** `e2e` to run and pass, then merge on the
   owner's word.

Without Start, typed questions (`POST /api/ask`, needs consent but not Start) exercise the answer path and the UI.

### Muted speakers work

The tap reads system audio internally, so the speaker volume does not matter. With the M4 output muted
(`osascript -e "set volume with output muted"`) a spoken German question was still heard (speech to text 0.9 s) and
answered. The Macs can sit in a quiet room with the sound off.

## What we measured (Sonnet 5.5, Claude CLI, October 2026)

| Question | Speech to text | Headline | Done | Output tokens |
|---|---|---|---|---|
| English, ChatGPT as interviewer | 0.2 s | 1.4 s | 4.4 s | |
| German, `say -v Anna` | 0.8 s | 2.2 s | 6.2 s | |
| Italian code question | 0.45 s | 1.7 s | 5.8 s | |
| Italian literature, thinking on | 0.5 s | 11.1 s | 14.2 s | 1,355 |
| Italian Python, thinking off (M5) | 0.56 s | 1.7 s | 5.6 s | 569 |
| German Python, thinking off (M4) | 0.9 s | 2.3 s | 6.1 s | 607 |
| German Python, muted (M4) | 0.88 s | 4.0 s | 8.2 s | 667 |

## Lessons learned

- **Thinking costs seconds.** The CLI thought before answering (11 s to the first word). `cli_env` sets
  `CLAUDE_CODE_DISABLE_THINKING=1` and `MAX_THINKING_TOKENS=0`; the first word is now 1.7 to 4 s.
- **mlx streams belong to one thread.** All mlx Whisper work runs on one worker thread; a model loaded on another
  one failed with "no Stream(cpu, N)".
- **Stale browser files.** The dashboard files are served `no-cache`; an old `app.js` beside a new `index.html`
  broke Start. Hard-reload after a deploy.
- **A failed screen capture is not fatal.** The helper pauses and retries, and gives up after five in a row.
- **Topic buttons steer the answer.** Show them only when a topic explains at least a fifth of the question
  (`NO_MATCH` in `topics.py`); a Dante question once offered "terraform" and a Python one "kubernetes".
- **A new log file starts at the first line of a session**: a harness that counts rows in the newest file must compare the path too.
- **Merge only after both checks ran.** A wait loop that sees no checks yet returns early; require `e2e` to exist
  and neither check pending.
- **`say` voices mishear differently from people.** Italian "fiorentino" was heard as "fiorello"; the dashboard's
  Correct button fixes one question, and a vocabulary hint helps names.
- **Never assume the speaker is audible.** "Listening, no sound" just means nothing is playing right now.

## Unattended runs: `scripts/overnight.py`

Runs on the Mac against its own server. `run` speaks the questions of `tests/overnight/questions.json` (150 taken from
the knowledge base: English and German first, Italian last; varied voices and speeds), starts and stops listening
through the API, and writes one result per question. `grade` scores the answers with Claude on the Max login
(`claude -p`, no API key). `report` writes the table and adds the run to the history; `trend` prints the history.
The cap per run is `--limit` (default 150) so the Max usage stays bounded. Keep the Mac awake with
`caffeinate -i .venv/bin/python scripts/overnight.py run`. It refuses to start when the server is already listening.
What it measures, and the cycle that turns the numbers into improvements, is in `docs/LEARNING-LOG.md`.

Not in the first version: background noise mixed into the speech, recorded human voices, and a caller that tries
changes by itself. Changes stay a decision of the owner, made from the report.

## Not done yet
- Own-voice microphone capture, notes after a call and optional audio keep (follow-ups).
- Italian speech-to-text quality.
