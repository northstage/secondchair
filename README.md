<p align="center"><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/brand/lockup-dark.svg">
  <img alt="secondchair" src="docs/brand/lockup-light.svg" height="72">
</picture></p>

# secondchair

**A second chair for any conversation where you have to answer questions live.** secondchair listens to a call or to a room on
your own computer, writes the transcript there, and when someone asks a question it shows a short answer you can say out loud.
Audio and transcripts stay on your machine. In interview mode the text of a question goes to Claude through your own login when the
built-in knowledge base has no confident answer; transcribe mode sends nothing to a model. Everything else that could leave the machine is off by default.

Status: working prototype, tested with simulated calls and real ones. Development happens on `main` through pull requests.

## Try it in 5 minutes (no Mac, no API key)

On Linux or a Mac with Python 3.12:

```bash
git clone https://github.com/northstage/secondchair && cd secondchair
python3.12 -m venv .venv && .venv/bin/pip install -e ".[stt-linux]"
.venv/bin/secondchair serve --source monitor --language en
```

Open http://127.0.0.1:8765, accept the consent dialog and type a question such as "How does a Kubernetes liveness probe differ from a
readiness probe?" into the box. About 2,700 prepared answers appear at once, without a model call or a login. Live answers for
other questions use your own Claude CLI login (run `claude`, then `/login`), never an API key.

Limits, up front:

- Apple Silicon Macs are the main target (the system-audio tap). Linux hears a call through a PipeWire or PulseAudio monitor and is less tested.
- Live answers need your own Claude CLI login. Without it, prepared answers and transcripts still work.
- English is the strongest language; German and Italian work but the speech model is weaker and fewer answers are translated.
- It is a working prototype (0.3.3). Tell everyone on a call or in a room that it is transcribed.

## Where it helps

- **Customer and sales calls.** A prospect asks about timeline, hosting, price or how a change would work. You see a short,
  spoken-style answer within seconds instead of scrambling, and the whole call is transcribed afterwards.
- **Technical interviews you take part in**, with everyone's knowledge: prepared answers for common infrastructure and
  software questions, and live answers for the rest.
- **Meetings in person.** Put the laptop on the table: the room is transcribed and, with speaker labels, every line has a name.
- **Support, consulting and recruiting calls.** A searchable record of what was asked and agreed, in English, German or Italian.

## What it improves

- Less searching for facts in the middle of a call, so you stay in the conversation.
- Nothing is lost afterwards: a transcript of every call, kept on your machine.
- Answers are short on purpose (a headline, up to three points), so they can be read in seconds while you talk.
- A record of who said what in a meeting, without sending audio to a service.

## Install with your Claude

Copy the text from [docs/INSTALL-WITH-CLAUDE.md](docs/INSTALL-WITH-CLAUDE.md) into Claude Code on the machine where your calls happen.
Claude checks the system, installs secondchair, verifies it and tells you what is left (consent, audio permission).
The install also adds a Claude Code skill (`skills/secondchair/`) so Claude can start, update and fix it later.

## Install on a Mac from GitHub

Apple Silicon, macOS 14 or newer, Xcode command line tools, Python 3.12 (or `uv`). Clone the repository with `gh` (or `git`)
and run the installer:

```bash
gh repo clone northstage/secondchair ~/secondchair && ~/secondchair/scripts/install-mac.sh
```

The script creates the virtualenv, installs the speech model dependencies, builds the audio tap, checks that Claude Code
is installed (live answers use your own Claude login, no API key) and prints the start command. Run it again to
update. `--launchagent` keeps the server running at login. Set `SECONDCHAIR_BRANCH=<branch>` to install a branch
that is not merged yet.

## What it does

- **Live answers.** Hears the other side of a call (system audio through a Core Audio tap on the Mac, a speaker monitor on
  Linux), transcribes it locally, spots a question, ignores small talk and duplicates, and shows a short structured answer:
  a headline, a few points, steps, commands, follow-ups. Text only, in a plain browser dashboard.
- **Prepared answers first.** A knowledge base of about 2,700 reviewed technical entries (networking, security, observability,
  AWS, Linux, CI/CD, Terraform, Kubernetes, Git and more) answers common questions at once; Claude answers the rest, through your
  own Claude login, no API key needed.
- **Call transcripts.** A transcribe mode for normal calls: the larger speech model, the names and terms of the call as
  vocabulary, nothing sent to a model.
- **Meetings in person.** The room microphone, a list of who is there (filled from the calendar invite), and optional speaker
  labels that name each line, recognise you from an opt-in voice profile and call unknown voices "Speaker 4".
- **Your calls in one place.** Upcoming calls from calendar feeds, a pipeline system or your own list, company logos you choose,
  and past sessions with their transcripts, speakers and a debrief.
- **English, German and Italian**, switchable while running.
- **Private by design.** Consent and an explicit Start first, a "Listening" indicator that stays visible, audio and keys stay on
  your machine, and it never hides from the people on the call or from screen sharing.

## Quick start (Mac)

```bash
python3.12 -m venv .venv && .venv/bin/pip install -e ".[stt-mac]"
(cd native/tap && swift build -c release)            # the Core Audio tap helper
mkdir -p ~/.config/secondchair && chmod 700 ~/.config/secondchair
# live answers use your own Claude login: run `claude`, then /login (no API key needed)
.venv/bin/secondchair serve --source tap --stt mlx --language en --model claude-sonnet-5-5
# open http://127.0.0.1:8765, accept the consent dialog, press Start
```

The first time the tap runs, macOS asks for audio-capture permission. The permission belongs to the app that
started the process (see "Known issues"). On your own machines start with `--assume-consent` to skip the dialog (the Mac mini and the MacBook Air do); Start and
the listening indicator stay.

Modes (`--mode`):
- `interview` (default): detects questions and shows a spoken-style answer. Every answer and your ratings (1-5 and
  problem tags) are logged as JSONL in `~/Documents/secondchair/interviews/` for tuning.
- `transcribe`: transcript only, for normal calls. Nothing goes to the API. Saved in
  `~/Documents/secondchair/transcripts/`. Uses the larger Whisper model and the vocabulary of the call that is on now.

Meetings in person: choose "Audio: room microphone (in person)" next to the mode when you start (Home or a call's page),
or start the server with `--source mic`. It records the computer's default microphone instead of the call audio (macOS asks
once for microphone permission for the app that started the server; a MacBook has one, a Mac mini does not, so plug in a USB
microphone or use a phone near the table). Everyone in the room must know it is being transcribed. A phone-in participant is only
heard if the speakers play them.

Speaker labels (optional): `pip install -e ".[speakers]"`, then turn on "Speaker labels (room meetings)" in Settings and type who
is in the room before Start. At Stop the transcript gets a name per row; see `docs/DIARIZATION.md`.

Click the language badge (EN, DE, IT) in the dashboard to switch the interview language while running.

Practice with an AI interviewer: open ChatGPT or Claude voice mode in a browser or app on the same Mac, set the
output to the speakers or a monitor, and let it interview you. The tap hears only what the Mac plays, never your
microphone. Rate each answer, then read the log file.

## Layout

- `secondchair/`: pipeline (`pipeline.py`), gate (`gate.py`), speech (`stt/`), answer provider and budgets (`answer/`),
  server and dashboard (`server.py`, `static/`).
- `kb/`: the interview question bank (`entries/*.jsonl`, validated by `kb/validate.py`).
- `native/tap/`: Swift Core Audio tap. `scripts/`: evals (`quality_eval.py`, latency) and tools.
- `tests/unit`, `tests/e2e`, `tests/live`: unit tests run in CI; live tests call the real API (manual job, capped).

## Working on it

- Open a branch from `feat/scaffold`, keep changes small, add a line to `CHANGELOG.md` under "Unreleased".
- CI (`.github/workflows/ci.yml`) runs unit tests and the KB check on every push. Manual dispatch inputs: `live`
  (API smoke), `quality` (model quality eval, capped at 1.5 USD), `mac` (Mac tests), `serve` (start the app on the Mac runner).
- Never commit keys, calls lists (`calls.json` holds meeting links) or transcripts and answer logs.
- Nothing may hide the tool from interviewers or proctoring software. Do not add such features.

## Hold and the transcription queue

Press P (or the badge) to hold the current answer: it stays on screen while listening continues, and each new question
you hear appears as a chip under "Heard meanwhile". Click one to answer it (the hold moves to it), "Answer latest", or
"Dismiss all". Clarifications of the held question still land next to it, and typed questions work as usual. Release
with P. Speech-to-text runs on a short queue behind the capture, so a slow transcription no longer swallows the next
question; if a live call falls more than four segments behind, the oldest is skipped, you are told, and the log keeps it.

## Typed questions and screenshots

Press `/` (or Ctrl/Cmd+K) to type a question. Enter sends, Shift+Enter adds a line; the selector next to the box says
whether it refines the current question (Follow-up), starts a new one (New question) or is decided by the words (Auto).
"Correct" replaces a misheard question in place. Paste a screenshot, drop an image or press Picture to attach up to
three; they are shrunk in the page, sent to the Anthropic API only when you press Ask, never stored, and counted
against the five pictures per session. While you type, new spoken questions wait as chips (see Hold).

## Keeping the whole call

Interview mode answers questions, but it also saves every line it hears, questions or not, as a call transcript next to
the answer log (`~/Documents/secondchair/transcripts/`, the same name and time as the interview log; it is listed under
Past sessions as "Call transcript"). Nothing is lost when the answers fail, for example when the API credit runs out:
the transcript keeps going, and the failed answer is written to the log with its reason. Only the other side is heard
(the system audio), not your microphone. Long speech is cut at a breath, not in the middle of a word, and the names of
the call (interviewers, company) go to the speech model in interview mode as well. `--no-log` switches all of this off.

For a call where the notes matter more than live answers, use Transcribe mode (larger speech model, stricter filtering)
and tell the participants.

## Audio meter

Next to Idle or Listening, seven bars follow the sound arriving from the call, and the dot pulses when someone speaks.
After 8 seconds without sound it says "Listening, no sound": check the output device and the audio permission.

## Optional pipeline system

With `~/.config/secondchair/pipeline.json` (`{"url": "https://..."}`) and a token in `~/.config/secondchair/pipeline_token`
(mode 600), Home also lists the pipeline's scheduled interviews, a past session can be linked to its interview, and the
went-well and went-wrong text you write is saved back on request. Nothing is read or sent without these two files, and
transcripts, questions and answers never leave the machine. One opt-in exception: with "Send the transcript to the pipeline system when a call ends" switched on in Settings, the whole-call transcript of a call linked to a pipeline interview is uploaded when you press Stop (questions and answers are not).

What the pipeline adds when it is defined (without it nothing below shows, and everything else works the same):

- A call in the pipeline brings its interviewers, company and prep notes. Interviewer and company names go to the
  speech model as vocabulary, and a call whose notes say "not technical" is marked so on the call page.
- A call started from a pipeline entry ("Join & start") is tied to that interview. When the session ends, one line goes
  to the process timeline: the number of answers (live and prepared), the minutes and the slow or unclear ones. The
  session is linked to the interview, so its assessment, outcome (next round, waiting, rejected, withdrawn) and next
  step can be saved from the session page. Questions, answers and transcripts never go out.
- Writing needs an admin token in `pipeline_token`; with a read-only token the numbers are not saved and the dashboard says so.

Without a pipeline system, add a call by hand on Home ("Add a call": title, start, language, who is on it, whether it is
technical) or through a calendar link in Settings. Names you enter go to the speech model in the same way.

## Coding and whiteboard interviews

Open "Coding or whiteboard screen" on the Live page. Paste the problem, your code or the last output, or let secondchair
read a window: build the helper once (`cd native/screen && swift build -c release`; the installer does it), press
"Watch window" (it picks the one window that matches CoderPad, HackerRank, Excalidraw and so on, or lets you choose),
and each time the window changes and then stays still for about 2 s, the new problem, code or error gets an answer.
Key R (or "Read now") reads at once. Video calls and secondchair itself are never read, and only recognized text leaves
the helper, with one exception you trigger yourself: "Send picture" (shown while a window is watched) sends one
downscaled JPEG of that window to the Anthropic API so a diagram or whiteboard can be described. It is never automatic,
limited to 5 pictures per session, never written to disk, and later spoken follow-ups reuse the latest picture until
you clear the screen. macOS asks once for Screen Recording; allow the app you start secondchair from (Terminal, or the CI runner on
the Mac mini), then start again. Most coding platforms forbid AI help and some detect screen reading: use it only where it
is allowed.

## Known issues

- macOS audio-capture permission is per responsible app: a tap started from SSH or Terminal.app read silence on the
  Mac mini, while one started by the GitHub Actions runner or a LaunchAgent works.
- Whisper small makes mistakes in German and Italian and invents text on silence (filtered, not perfect).
- The knowledge-base answers are still written as fragments; live answers use the spoken style.
- Your own voice is not captured yet (no microphone channel).

## Ground rules

- Use only where AI assistance and audio processing are explicitly permitted. The session start asks
  for that confirmation and the active-listening indicator stays visible.
- Raw audio never leaves the machine. Only the necessary transcript text goes to Claude.
- The backend binds to 127.0.0.1. LAN access is opt-in and authenticated.
- No recordings are saved by default. API keys come from the environment, never from the frontend.

## Targets

- Mac mini M4 and an M5 Mac: one code base, one install, per-machine config chosen by a `calibrate` run.
- Linux ThinkPad: supported through the same capture and speech interfaces (viewer or fallback engine).

## Documents

- [docs/SETUP-MAC.md](docs/SETUP-MAC.md): install and first call on a Mac, step by step (also for Claude Code to follow)
- [docs/SETUP-NEW-USER.md](docs/SETUP-NEW-USER.md): set up, update and tune for one person on their own machine (written so their Claude can do it)
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): pipeline, components, latency choices
- [docs/BENCHMARK.md](docs/BENCHMARK.md): how to benchmark the speech models on each Mac
- [docs/MAC-SIMULATION-TESTING.md](docs/MAC-SIMULATION-TESTING.md): testing and tuning on the two Macs with spoken questions, remote access, measured timings, lessons
- [docs/LEARNING-LOG.md](docs/LEARNING-LOG.md): the cycle that improves understanding and speed, and the log of what each change did
- [docs/SELF-TRAINING-RESEARCH.md](docs/SELF-TRAINING-RESEARCH.md): research on evaluating and tuning speech and answer quality, and what to change in the harness
- [docs/PRIOR-ART.md](docs/PRIOR-ART.md): six open-source projects evaluated, what to borrow

## Live answers on your Claude subscription (no API key)

`secondchair serve` answers through the Claude CLI by default (`--provider claude-cli`); `--provider api` is the opt-in alternative that needs a key (faster first words, billed). To make the API your own default, put `"provider": "api"` in `~/.config/secondchair/settings.json`; the flag still wins and training always uses the CLI. Install Claude Code, log in
once with `claude` and `/login` on the Mac that runs the interview, and start the server from your desktop session (the
login lives in the macOS keychain; over SSH it is not readable. As an alternative, `claude setup-token` makes a token
for `CLAUDE_CODE_OAUTH_TOKEN`). The answers count against your subscription's usage limits, not against API credit; the
API key variables are removed from the CLI's environment so it can never fall back to billing a key. Check that your
plan's terms allow this use. Each person needs their own login.

## Licence and contributing

secondchair is open source under the Apache License 2.0 (`LICENSE`, `NOTICE`). See `CONTRIBUTING.md` for how to contribute, including with an
AI coding assistant (`CLAUDE.md`), `SECURITY.md` for reporting a vulnerability and `CODE_OF_CONDUCT.md`. The tool never hides from the other
people on a call, and contributions that try to make it do so are not accepted.
