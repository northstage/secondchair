# Architecture

Python 3.12, one process, asyncio. Minimal dependencies.

```
capture   interviewer = system audio
          macOS: Core Audio tap (small Swift helper, arm64) piping 16 kHz mono PCM
          fallback: BlackHole through sounddevice; Linux: parec or sounddevice
          optional second channel: the candidate's mic, off by default
  |
VAD       Silero; end of utterance after ~0.6-0.8 s of silence; hard cap ~12 s
  |
STT       interface with two implementations
          Apple Silicon: mlx-whisper or whisper.cpp (Metal / Core ML), chosen by calibrate
          Linux: faster-whisper
  |
queues    bounded asyncio queues, backpressure instead of unbounded growth
  |
gate      heuristics first; Claude Haiku only for ambiguous segments
          classes: new question, follow-up, ignore; duplicate suppression
  |
Claude    AsyncAnthropic, streaming, cancel when a newer question supersedes,
          JSON sections parsed incrementally, token and cost counter
  |
server    FastAPI + WebSocket + one static page, 127.0.0.1 by default
```

## Latency

Measure each stage separately: capture and VAD, transcription, question gate, Claude time to first
token, total time to a useful reference. The main design choice is short segments that end at the
speaker's pause. A prior project that cut segments at 30 s measured a median of about 30 s from
speech to final text, which is the thing to avoid.

## Near-realtime budget

Target (not yet measured): the headline is on screen about 2 seconds after the interviewer stops
speaking, the three bullets within about 4 seconds. Techniques, in order of effect:

- Short, final-only output: the word budgets keep the model's output small, and `max_tokens` is capped.
- Headline first: structured output is ordered so the headline streams before anything else.
- Speculative start: when the transcript so far already looks like a complete question, start the Claude
  call on the partial text while the interviewer finishes; cancel and restart if the text changes.
- Prepared answers: if the question matches one in the interview plan, show the prepared layered
  answer immediately and refine it with Claude in the background.
- Local knowledge-base lookup (`kb/query.py`, SQLite FTS5, about 1 ms): a clear match skips the model
  call for the first answer; otherwise the top candidates go to Claude as context.
- Prompt caching of the briefing and knowledge base, and a warm connection (HTTP keep-alive, a tiny
  request at session start), so the first token is not delayed by setup.
- Streaming transcription with partial results, short endpointing (about 0.6 to 0.8 s of silence), and
  the question gate running in parallel with the first call, not before it.
- Model choice follows the budget: the faster of Sonnet and Opus that still meets the quality bar.

Every stage is timed per question and shown in the dashboard's timing strip.

## Per-machine configuration

The repository and pinned dependencies are identical on every machine. `calibrate` benchmarks the
candidate models on the machine it runs on and writes the default model to a config file outside the
repository. Nothing may require an M5-only feature.

## Security and consent

- Session start requires explicit confirmation that recording, transcription and AI assistance are
  permitted for this conversation. Persistent active-listening indicator, visible Stop button.
- Keys from the environment or a local secure config. No recordings by default; history optional with
  automatic deletion.
- If the dashboard runs on the same Mac as the call, show a reminder to share a single window, never
  the whole screen. Preferred: open the dashboard on another device.

## UI: local web app

The UI is a local web app, not a hosted one and not a native window. The Python engine serves one static
page on 127.0.0.1 (FastAPI + WebSocket) and the user opens it in a separate browser window, ideally in
app mode (no tabs or address bar). The same page serves the opt-in authenticated LAN viewer on an iPad,
the ThinkPad or the other Mac. Only the Core Audio tap helper is native (Swift). A native shell (Tauri or
SwiftUI) can wrap the same page later if the browser window turns out to be clumsy.

## AI providers

Claude is not available as a local model, so answers come over the network. Everything before that
(capture, VAD, speech-to-text, question gate) stays local, and raw audio never leaves the machine.

- `AnswerProvider` interface with three implementations: the Anthropic API (default for the live path),
  `claude -p` / Agent SDK on the subscription login (for plan generation and debriefs, not latency
  critical), and later a local open-weight model (Ollama or MLX) as an offline fallback or for the
  question gate.
- Live path uses the Anthropic API with a key from the environment: streaming, structured response
  schema, cancel-on-superseded, prompt caching of the briefing and knowledge base, per-session cost cap.
  Quality comes first: the model is one config setting (no automatic switching). Candidates are
  `claude-sonnet-5-5` and `claude-opus-5-5`; the default is chosen by running the
  same simulated questions through each and comparing answer quality, time to first token and cost.
- A remote Claude session is not used for the live loop: extra turn latency, weak cancellation and
  format control, and no fallback if it expires or hits a limit mid-session.
- API access is billed separately from a Max subscription; the monthly API credits that come with Max
  can fund it (verify on the account). Subscription login in own scripts is documented as allowed for
  ordinary individual use; products for other people should use API keys.

## Readability budget

Suggestions are read in a glance of about five seconds, not studied. At roughly 180 words per minute
that is about 15 to 20 words, so every answer comes in layers (word budgets are estimates to tune in a
mock interview):

- Layer 1, always visible: a headline of at most 12 words that states the answer, then at most 3 bullets
  of at most 8 words, key term bold and first. Large type (about 24 to 34 px), high contrast.
- Layer 2, also always visible, no click (about 60 words): approach, detail, commands. The heard question is shown
  in full above it so a misheard word is seen at once.
- Layer 3, collapsed: follow-ups and the last two or three transcript lines.

The Claude response schema carries the budget: `headline`, `bullets`, `detail`, `commands`, `followups`,
with the headline streamed first. The server truncates or rejects answers over budget. Lines already shown
never reflow or scroll, and a new question replaces the old answer in place (history in a drawer). The
dashboard sits on the screen edge nearest the webcam with layer 1 at the top, roughly 40 to 45 percent
of the screen width.

## Reasoning first

Interviewers mostly want to hear how the candidate thinks, not a perfect answer. So every answer carries
its reasoning, not only a conclusion: the headline states the call, and the layer-1 bullets or an
`approach` list give the order of thought (clarify the scope, state a hypothesis, what to check first and
why, the trade-off, the decision). The knowledge base stores this as an optional `approach` field (2 to 5
steps of at most 10 words). For open or ambiguous questions the first step is a clarifying question to ask
aloud. The prompt for live answers asks for reasoning that can be spoken in the candidate's own words, and
says when a claim is uncertain, so the candidate can reason openly rather than recite.

## Languages: English, German, Italian

Not every interview is in English. The interviewer's language can be English, German or Italian, and
technical terms are often English inside German or Italian sentences (kubectl, Karpenter, "Pod").

- **The language is known beforehand**, so it is a field of the interview plan and briefing,
  not something the assistant guesses. It fixes the speech-to-text language, the question-gate cues, the
  lookup stop words and the answer language for the whole session.
- **Speech-to-text:** only multilingual models (no `.en` variants), run with the language fixed. A fixed
  language avoids the wrong-guess failure of automatic detection; detection runs only as a cheap check
  that warns when the audio does not match the chosen language. Code-switching with English terms is a
  test case.
- **Translations are made per interview, not for the whole bank:** when a briefing names German or
  Italian, the likely questions in the plan get their translated layers and rewordings generated then
  (and cached), instead of translating thousands of entries up front.
- **Question gate:** heuristics must not assume English. Per-language question cues and stop words, and the
  small model decides the ambiguous cases.
- **Knowledge-base lookup:** entries are English. Retrieval works across languages through the English
  technical terms (kept in keywords) and per-language stop words. For reliable matching, entries get
  German and Italian rewordings (`aliases_i18n`), and a multilingual embedding model is tested if keyword
  matching is not enough.
- **Answers:** shown in the interview language, because the candidate has to say them in that language.
  Prepared answers get translated layers (`i18n`, same budgets); a live Claude answer is requested directly
  in the target language. Word budgets are checked per language, since German words are longer.
- **Terms stay in English** (kubectl, Karpenter, Terraform) in all three languages.

## Screen layout

The intended setup is the meeting (browser, Meet/Teams/Zoom) on one half of the screen and the
secondchair dashboard in its own browser window on the other half. The dashboard therefore has to be
fully usable at half-screen width: compact layout, no horizontal scrolling, a large-text option, and
the consent and listening indicators always visible. Because the whole screen includes the dashboard
half, the same-machine reminder says to share only the meeting window or tab.

## Scope

Phase 1: capture, transcription, manual question to Claude, structured answer, start/stop.
Phase 2: VAD endpointing, automatic detection, duplicate suppression, streaming, context, latency and
cost monitoring. Knowledge base and practice mode come later.
