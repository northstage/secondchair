# CLAUDE.md: working on secondchair

secondchair is a local-first live assistant for calls and meetings. It listens to the other side of a call (system audio),
transcribes it on the machine, detects a question, and shows a short answer the user can say aloud (customer calls, technical
interviews and similar). A second mode transcribes normal calls, and a room-microphone option transcribes meetings in person,
with optional speaker labels.
Read `README.md` for the overview and `docs/ARCHITECTURE.md` for the design before changing the pipeline.

If a file `CLAUDE.internal.md` exists next to this one, read it too. It holds one maintainer's private notes, it is
listed in `.gitignore` and is never part of the repository. Nothing in this file depends on it.

## Non-negotiable boundaries

- **No evasion features.** Nothing that hides the tool from interviewers, screen sharing or proctoring software
  (no stealth window, no capture exclusion tricks, no process disguise). The app is a visible local web page.
  Decline and say why if asked to add one.
- **Consent.** Listening starts only after consent and an explicit Start; the "Listening" indicator stays visible.
  Tell the user to inform everyone on a call or in a room that they are transcribed (recording others without
  consent can be a criminal offence in some countries, for example Switzerland).
- **Keys are personal.** Live answers run through the user's own Claude CLI login (`--provider claude-cli`, the
  default). The API provider (`--provider api`) is opt-in and uses the user's own key from `SECONDCHAIR_API_KEY`,
  `ANTHROPIC_API_KEY` or the file `~/.config/secondchair/api_key` (mode 600). Never hardcode a key, never print it,
  never put it in argv, a commit, a log, an issue or a chat. `/api/state` reports only where the key came from.
- **Data stays local.** Raw audio never leaves the machine. Optional, off by default: `upload_transcripts` (the
  whole-call transcript of a call linked to an interview in a pipeline system goes to that system when the call ends),
  `company_logos` (the logo of a call's company is fetched once from that company's own website), and a shared calls
  list in a pipeline system. In interview mode only the question text goes to the model; in transcribe mode nothing
  does. Transcripts, answer logs and `~/.config/secondchair/calls.json` (meeting links with passcodes) must never be
  committed. Do not paste real customer or interview content into issues.
- **No personal data in the repository.** No names of real people or companies from real calls, no addresses of
  private machines, no keys, no recordings. Test data uses made-up names (Acme, Example Corp). A unit test
  (`tests/unit/test_public_repo.py`) fails when such strings appear.

## Where the API key may be spent

Live interview questions and live sessions only. Preparation work (KB rewrites, research, drafting entries, evals,
grading) should run through a Claude Code subscription with subagents, not API scripts.
`scripts/quality_eval.py` and `scripts/kb_rewrite_pilot.py` call the API; run them only with the owner's approval.
Both scripts, and `tests/live`, refuse to run unless `SECONDCHAIR_ALLOW_SPEND=1` is set for that run.

## Setup

Setting it up for one person on their own machine (no pipeline system, no API key): follow `docs/SETUP-NEW-USER.md`.

Mac (Apple Silicon, the main target):

```bash
python3.12 -m venv .venv && .venv/bin/pip install -e ".[stt-mac,test]"
(cd native/tap && swift build -c release)          # builds secondchair-tap, the Core Audio tap helper
.venv/bin/secondchair serve --source tap --stt mlx --language en --model claude-sonnet-5-5
```

Linux (no system-audio tap): `pip install -e ".[stt-linux,test]"`, then `--source monitor` (PipeWire or PulseAudio,
needs `parec`), `--source file --audio clip.wav`, or type questions into the dashboard box. Open
http://127.0.0.1:8765, accept consent, press Start.

Useful `serve` flags: `--mode interview|transcribe`, `--source tap|monitor|mic|file`, `--language en|de|it`, `--model`,
`--provider claude-cli|api`, `--stt mlx|faster-whisper`, `--stt-model`, `--vocab "Name, Term"`, `--assume-consent`
(own machine only), `--log-dir`, `--no-log`. The language can also be switched live from the badge in the dashboard.

## Architecture in one paragraph

audio source (`audio/`: file, device, Mac tap, Linux monitor, microphone) → endpointer (700 ms silence, 20 s cap in
interview mode, 30 s in transcribe mode) → speech to text (`stt/base.py`, Whisper via mlx or faster-whisper, with
phantom and prompt-echo filters) → question gate (`gate.py`, heuristics per language) → knowledge base lookup
(`answer/kbindex.py`, SQLite FTS) → either a prepared KB answer or the live provider (`answer/provider.py`, streaming
JSON parsed incrementally, headline first) → hub (`hub.py`) → WebSocket → dashboard (`server.py`, `static/`).
`pipeline.py` wires it together and also writes the answer log and ratings.

## Answer style and budgets (readability is a feature)

Answers are read in seconds while talking. Budgets in `answer/budget.py`: headline ≤12 words, ≤3 bullets of ≤12
words, approach ≤5 steps, detail ≤60 words (German and Italian get ×1.3). The live prompt
(`SYSTEM_PROMPT` in `answer/provider.py`) asks for spoken first-person complete sentences, no labels, no fragments.
If you change the prompt or budgets, run the quality eval (below) and compare, do not judge by one example.

## Models

Sonnet 5.5 is the default for interviews (best answers; Haiku 5.5 is the cheaper, faster option), and also the
default judge and rewriter in the evals; Opus costs about twice as much, so use it only on request. The model ids are
`claude-haiku-5-5`, `claude-sonnet-5-5`, `claude-opus-5-5`. Thinking is switched off per family in
`thinking_params` (Haiku disabled, Sonnet between_tools, Opus adaptive with low effort). Do not enable extended
thinking on the live path: it adds seconds. Measured (headline / full answer): Haiku 0.8-1.0 s / 3.4-3.7 s, Sonnet
1.3-1.7 s / 5-7 s, Opus 1.6-2.0 s / 6-8 s.

## Knowledge base (`kb/`)

JSONL entries in `kb/entries/*.jsonl` are the source of truth (one object per line). `kb/validate.py` checks the
schema and budgets: run `python3 kb/validate.py` before committing KB changes. The search index `kb/build/` is
generated automatically on first start and is not committed. Each entry has a `question`, spoken `aliases`,
`approach` (reasoning first: the steps to say aloud), `headline`, `bullets`, `detail`, optional `commands`. Mark
entries that depend on personal experience with `needs_experience` so they are never read out as facts. Add study
notes under `kb/research/`, record the source and its licence in `kb/sources.json`; do not copy text from sources
whose licence does not allow it.

## Tests and evals

- Unit tests (fast, no network, no audio): `.venv/bin/pytest tests/unit -q`. CI runs them on every push with
  `kb/validate.py`.
- e2e (`tests/e2e`, Playwright dashboard and pipeline) and `tests/mac` (tap, only on a Mac runner).
- Live tests (`tests/live`) call the real API and cost money. They run only from a manual CI dispatch and are capped.
- Answer quality eval: `python scripts/quality_eval.py` (candidates answer through the production provider, a Sonnet
  judge scores correctness, usefulness and honesty). Env: `SECONDCHAIR_EVAL_MODELS`, `SECONDCHAIR_JUDGE_MODEL`,
  `SECONDCHAIR_COST_CAP_USD` (default 1.5). It spends real money: tell the owner the cap before running it.
- Add a unit test for every gate, parser, budget or filter change. Gate cases live in `tests/unit/test_gate.py`.

## Practice and tuning loop

The process for testing on two Macs (start, `say` questions, remote dashboard, muted speakers, measured timings,
lessons) is in `docs/MAC-SIMULATION-TESTING.md`, and the measure-change-measure cycle with its log in
`docs/LEARNING-LOG.md`. Read them before testing on a Mac.

1. Start `serve` in interview mode (answers and ratings are logged to `~/Documents/secondchair/interviews/<ts>.jsonl`).
2. Let an AI interviewer (a voice assistant) ask questions through the speakers; the tap hears only system output,
   not the microphone. Keep the volume moderate so the interviewer's microphone does not hear itself.
3. Rate each answer in the dashboard (1-5 and the tags wrong, too long, too slow, missed the question, vague).
4. Read the log: for each answer there are the heard question, `source` (prepared or live), the answer parts and the
   timings (`stt_done`, `headline_shown`, `answer_done`) plus token usage. Look for misheard questions (speech model),
   ignored questions (gate), slow headlines (model, lookup) and clipped sentences (budgets).
5. Fix the cause, add a test, commit.

## Known pitfalls

- **Audio-capture permission on macOS is per responsible app.** A tap started from SSH or Terminal.app may read
  silence (rms 0). Start the server from a context that holds the permission (System Settings → Privacy & Security →
  Screen & System Audio Recording → System Audio Recording Only), for example a LaunchAgent. Check
  `secondchair-tap --list-devices`; the tap binds to the default output device at Start, so change the output first,
  then Stop and Start. The room microphone needs the microphone permission instead.
- **Whisper invents text on silence** (subtitle credits, its own vocabulary hint). Filters exist in `stt/base.py`
  (`is_phantom`, `echoes_prompt`); extend them with a test when you find a new phantom.
- **Language must match the speaker.** Whisper is told the language per call; the wrong language gives English-looking
  garbage. Switch the badge first, then ask the question. Only en, de and it are supported.
- Whisper small is weak in German and Italian; transcribe mode uses `mlx-community/whisper-large-v3-turbo`.
- The Mac is often memory-tight (16 GB). Do not run several large models at once.
- `display:flex` overrides the `hidden` attribute: keep `.x[hidden]{display:none}` rules when styling hidden elements.
- The Home page redraws itself every minute: keep user choices in `data`, not in the DOM.

## Conventions

- Match the surrounding code: small functions, type hints, short docstrings for the why, no dead code.
- Branch from `main`, open a pull request, add a line under "Unreleased" in `CHANGELOG.md` in the same PR.
- Commit messages: a short imperative subject, a body that says why. Do not commit `.venv`, `kb/build`, `reports/`,
  logs, transcripts, keys, or `CLAUDE.internal.md`.
- Ask before spending money (live evals, large KB rewrites) and before anything that touches shared resources
  (CI secrets, runners, a shared API key).
