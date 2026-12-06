# Benchmark brief: speech models on the Macs

Goal: pick the default transcription backend and model for each Mac (Mac mini M4, M5 Mac) from
measurements, not from web claims. Run on the Macs themselves.

## What to compare

- Backends: mlx-whisper; whisper.cpp with Metal; whisper.cpp with Core ML encoder.
- Streaming server: WhisperLiveKit (Apache-2.0) with its MLX Whisper backend, fed by our own audio frames
  over its WebSocket, to test partial results. Its README claims large gains over standard Whisper on an
  M4 (for example about 0.07 s for base.en); treat that as unverified until measured here. Also try its
  other backends if they run on the Mac (faster-whisper; any newer ones it lists).
- Models: small, medium, large-v3-turbo (add others if time allows). Quantized variants where the
  backend offers them.

### Reference runs (manual, not part of the automated table)

Same clips played through the real call path, observed by hand, to see whether the automated candidates
beat what a ready-made tool already does:

- WhisperASR (whisper.cpp with Metal, live system-audio captions): note perceived delay and term accuracy.
- macOS Live Captions (built in): note delay and how it handles technical terms and accents.

Neither exposes a stream we can use, so they are baselines only.

### Capture comparison (before writing the Swift tap helper)

Read and, where useful, run the system-audio capture code of three open-source Mac apps and compare:
permission prompt and what it needs, whether our own process can be excluded, behaviour when the output
device changes or the call app restarts, and CPU use. Candidates: murmur (already read), meeting-transcriber
(pasrom, MIT, Swift), Humla (MIT, Rust).

### Remote transcript source (optional, second machine)

Vexa (Apache-2.0, self-hosted meeting bot that streams speaker-attributed transcripts) as a possible
network source for practice sessions. Test only if speaker labels or a no-audio-capture setup turn out to
matter: measure end-of-utterance-to-text and the extra delay from the bot and server hops, and note that
the bot shows up as a participant in the call.

## Test audio

- 10 to 15 clips of 5 to 30 s. Mix: clearly spoken technical questions (Kubernetes, AWS, Terraform,
  Linux, incident handling), accented English, fast speech, a question split across two pauses,
  small talk.
- Record the clips through the real path (system audio loopback of a call or a video) so the audio
  matches what the tool will see. Keep the clips on the machine. Do not include real people's
  confidential conversations.
- Write the reference transcript for each clip by hand.
- Languages: repeat the set in German and Italian (about 10 clips each), including sentences that mix
  English technical terms into German or Italian speech. Multilingual models only; report WER per
  language, term accuracy, how often the language is detected wrongly, and whether a fixed language
  setting beats automatic detection.

## Metrics, per backend and model

1. Real-time factor: processing time divided by audio duration.
2. Time from end of utterance to final text, with the model already loaded.
3. Word error rate against the hand-written reference, and whether technical terms survive
   (kubectl, EKS, Karpenter, etcd, ArgoCD, Terraform).
4. Model load time and memory use.
4a. Streaming candidates only: delay to the first partial result, how often already shown words change
    (stability), and delay to the final text.
5. CPU and GPU load while a Meet, Zoom or Teams call runs at the same time. The call quality must not
   suffer; note any dropped frames or audio glitches.

## Result format

One table per machine: backend, model, RTF, end-of-utterance-to-text (median and worst), WER, term
accuracy, memory, load during a call. Add the macOS version, chip, memory size and power mode.

## Decision rule

Pick the most accurate configuration whose median end-of-utterance-to-text stays within about 1.5 s
and whose call-time load does not affect the call. Record the choice per machine; `calibrate` should
reproduce it automatically once it exists.

## Notes

- Nothing here is run on the shared development box. Results are recorded in the project tracker.
- Web sources gave no trustworthy large-v3-turbo figures for the M4, so no assumed numbers are used.
