# Prior art

Six open-source projects were read on 2026-10-26 (source code, not only READMEs). All are young and
have very few stars, so none is a maintained base. Decision: build from scratch and borrow selectively.

| Project | License | Verdict |
|---|---|---|
| Drzymek92/interview-copilot | MIT | Closest design. 30 s segments (about 30 s latency), CUDA and Polish tuned, heavy docs. Parts donor. |
| ukez15/interview-copilot | MIT | Best product design; C# and Electron, no Linux, Mac capture not built. Design reference. |
| RenzoBeux/murmur | MIT (fork of Meetily) | Meeting notes, no question detection. Best macOS Core Audio tap and Metal/Core ML Whisper. Capture reference. |
| jcmd13/Interview_Assistant | MIT | Mic-only ffmpeg capture, regex classifier, no Claude code, idle since May. |
| batsearchlight/ai-interview-assistant | MIT | Cloud speech and LLM via Replicate. Useful idea: new topic, follow-up, ignore. |
| mahesh-glance1993/interview-copilot | none | No license, so no reuse. |

## Tools found later (2026-10-26, README and repo metadata only, code not read)

| Tool | License | Use for secondchair |
|---|---|---|
| Vexa-ai/vexa | Apache-2.0 | Self-hosted meeting bot with speaker-attributed live transcripts. Heavy, adds hops, bot is visible in the call. Optional network source later; test if speaker labels matter. |
| QuentinFuxa/WhisperLiveKit | Apache-2.0 | Streaming speech-to-text server with an MLX backend. Strongest candidate to sit behind our speech-to-text interface; add to the benchmark. |
| pasrom/meeting-transcriber | MIT | Swift app that records system audio without joining. Reference for the Core Audio tap helper. Transcribes after the call, not live. |
| michaelwilhelmsen/humla | MIT | Rust app recording mic and system audio, notes-oriented. Possible second capture reference. |
| plateaukao/whisperASR | Apache-2.0 | Native Mac app, whisper.cpp with Metal, live captions. No stream to plug into; manual baseline in the benchmark. |
| macOS Live Captions | built in | No API to read captions. Manual baseline and fallback for reading along. |
| Transcripted | unknown | Notes-oriented, no live stream found. Not used. |

## To borrow (keep the MIT notice with any copied code)

- Drzymek92: capture interface returning fixed 16 kHz mono frames and degrading to silence, loopback-only
  bind check, heuristic-then-model question gate, cancel-on-superseded.
- ukez15: question-type taxonomy, Anthropic streaming pattern, latency benchmark method.
- batsearchlight: new-topic / follow-up / ignore classification.
- murmur: Core Audio tap approach for system audio on macOS.

## Not adopted

Always-on-top, non-focusable overlays built to sit where the user is already looking. The tool is used
only where assistance is permitted and does not try to hide itself.
