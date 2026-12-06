# System check plan

How every part of secondchair is checked, where each check runs, and what "passing" means. Nothing is
built or tested on the shared dev box; checks run on self-hosted GitHub runners (see Runners).

## Runners

CI runs on self-hosted runners (Linux jobs on any Linux X64 host, the macOS job on an Apple Silicon Mac), selected by label.
For an open repository the Linux jobs can use GitHub-hosted runners; only the macOS job needs a Mac of your own.

| Runner label | Where | Runs |
|---|---|---|
| `secondchair-linux` | Linux X64 (the existing VM or another) | unit, KB, pipeline E2E, browser E2E, fake-model checks |
| `secondchair-macos` | an Apple Silicon Mac | Swift tap helper, mlx-whisper, calibrate, live-audio checks |

To run the same jobs yourself, register runners with these labels, or change `runs-on` in `.github/workflows/ci.yml`.

## Layers

1. **Unit** (Linux, seconds): every module on its own, with fakes. No network, no model files.
2. **Knowledge base** (Linux, seconds): schema and budgets, index build, lookup quality on reworded
   questions in English, German and Italian.
3. **Pipeline E2E** (Linux, about a minute): generated speech audio -> source -> VAD -> speech-to-text ->
   gate -> lookup -> answer provider (local fake Anthropic server) -> WebSocket events, with stage timings.
4. **Browser E2E** (Linux, Playwright Chromium): the dashboard at 390 px, half screen and full width, light
   and dark, keyboard, layered answer, no horizontal scroll, no layout shift.
5. **Real model checks** (Linux, nightly, `slow`): faster-whisper `small` on generated English, German and
   Italian clips: WER and term accuracy against references.
6. **Mac checks** (macOS runners, `mac`): Swift helper builds for arm64, the tap captures a played tone
   (non-silent PCM at 16 kHz mono), mlx-whisper transcribes the same clips, `calibrate` writes its config.
7. **Live API smoke** (manual or nightly, `live`, needs a key as a runner secret): one real streamed
   answer, headline first, within budget.
8. **Simulated interview acceptance** (manual, on the Macs): the real Meet/Zoom/Teams setup;
   results recorded in the issue.

## Test matrix

| Area | Unit | KB | Pipeline E2E | Browser E2E | Mac |
|---|---|---|---|---|---|
| Audio source interface, file source, frame size | x | | x | | |
| VAD endpointing (0.7 s silence, 12 s cap, split questions) | x | | x | | |
| Speech-to-text interface, fake and faster-whisper | x | | x | | x (mlx) |
| Question gate (en/de/it cues, follow-up, ignore, duplicates, cancel) | x | | x | | |
| Knowledge-base lookup (prepared vs live, thresholds) | x | x | x | | |
| Answer provider: streaming order, headline first, cancel, retry, timeout | x | | x | | |
| Cost counter and per-session cap | x | | x | | |
| Readability budget enforcement (truncate or reject) | x | | x | x | |
| Language fixed per session (en/de/it), terms stay English | x | x | x | | |
| Server: localhost bind, WebSocket events, manual question, healthz | x | | x | x | |
| Consent gate and listening indicator | x | | | x | |
| Timing strip values and the 2 s / 4 s targets | x | | x | | x |
| Tap helper capture, own-process exclusion | | | | | x |
| calibrate output | | | | | x |

## Pass criteria

- Unit and KB: all green; KB budgets hold for every entry (`kb/validate.py`); the lookup regression set
  reaches at least 90% top-1 on reworded questions in English and 80% in German and Italian (first
  thresholds, tuned later), and zero `prepared` matches on the off-topic set.
- Pipeline E2E: with the fake provider, headline event arrives before bullets; every answer within the
  budget; timings recorded for all stages; a superseded question cancels the older answer; a provider
  failure shows an error event and the next question still works.
- Browser E2E: no horizontal scroll at 390 px and 960 px; layer 1 and layer 2 visible without interaction
  (no "Show more"), the whole question shown; light and dark both readable (contrast check); no shift of already shown lines when a
  new answer streams in.
- Real model checks: report WER and term accuracy per language; a failing threshold only warns until
  baselines exist.
- Mac checks: helper captures non-silence; STT within the 1.5 s median rule of `docs/BENCHMARK.md`.

## Fixtures

Speech clips are generated on the runner with a local text-to-speech tool (`espeak-ng`; piper if
available), from `tests/fixtures/scripts.json` (question texts in en/de/it with expected gate result and
expected knowledge-base entry id). Generated audio is not committed. A small set of hand-recorded clips for
the Mac benchmark is kept outside the repo.

## Fake services

- Fake Anthropic server (`tests/fakes/anthropic_server.py`): a local HTTP server that speaks the streaming
  messages protocol closely enough for the SDK, with controllable delays, failures and usage numbers.
- Fake speech-to-text: returns scripted text per clip, with a configurable delay.

## Reporting

Each CI run uploads `timings.json` (stage timings per question), `lookup-report.json` (precision and recall)
and screenshots from the browser tests. Trends are tracked in the project tracker.

## Order of work

1. Interfaces and fakes (done in the scaffold branch).
2. Unit tests with each module; KB tests; workflows.
3. Pipeline and browser E2E against the fakes.
4. Real-model and Mac checks once the runners exist.
5. Simulated interviews.
