"""Speaker-labelling eval on a synthetic room meeting. Local only: no API, no spend, no real voices.

    python scripts/speaker_eval.py make --out /tmp/sc-speakers --voice-model en_US-libritts_r-medium.onnx --minutes 5
    python scripts/speaker_eval.py run  --out /tmp/sc-speakers --candidates onnx,onnx:other.onnx,ecapa,sherpa:seg.onnx:emb.onnx

`make` writes meeting.wav (16 kHz mono), reference.json (who speaks when) and enroll.wav (the user reading alone)
into --out, which must be outside the repository: generated audio is never committed. The voices are synthetic
(Piper, a multi-speaker LibriTTS-R model): three announced people (the user first) and a fourth, unannounced voice
that joins halfway, at a lower level as if further from the microphone, plus a few overlapping lines.

`run` cuts the meeting with the app's own endpointer (as the room-microphone mode does), labels it with each
candidate and prints, per candidate:
  time_acc   share of reference speech time labelled with the right person (the user must be recognised by the
             enrolled voice; the others are matched to their best cluster, as naming them afterwards would)
  row_acc    the same per transcript row (one endpointer utterance), the unit the user sees
  word_acc_split  share of words under the right name once rows are split at speaker turns with word timings
             (simulated timings: each reference line's words spread evenly over its time)
  unclear    share of speech time marked unclear (not counted as wrong)
  user       whether the enrolled voice was recognised without help
  found      number of speakers found (reference: 4)
  rtf        processing seconds per second of audio (lower is faster), and peak memory
"""
from __future__ import annotations

import argparse
import itertools
import json
import random
import resource
import sys
import time
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from secondchair.audio.vad import Endpointer  # noqa: E402
from secondchair.speakers import cluster as clustering  # noqa: E402
from secondchair.speakers import diarize, speakerpass, transcript  # noqa: E402
from secondchair.types import FRAME_BYTES, FRAME_MS, SAMPLE_RATE  # noqa: E402

PEOPLE = ["Alice Example", "Bruno Sample", "Carla Demo"]     # made-up names; the user is the first
LATE = "Dario Test"                                          # the unannounced fourth voice

LINES = [
    "Good morning everyone, let's start with the office move.",
    "The new desks arrive on Tuesday, so we need the network ready by Monday evening.",
    "I checked the cabling plan yesterday and two rooms still have no ports.",
    "Can we use the wireless access points as a fallback for those rooms?",
    "That works for a week, but the printers need a cable.",
    "Who owns the printer contract at the moment?",
    "Finance does, I will ask them today and come back to you.",
    "Then the next point is the backup of the old file server.",
    "The last full backup ran on Sunday and the restore test passed.",
    "Good, then we can switch it off after the move.",
    "Let's keep it running read only for one more month, just in case.",
    "Fine with me. What about the meeting room screens?",
    "Two of them are broken, I opened a ticket with the supplier.",
    "Do we have a date for the replacement?",
    "They said end of next week, but I would not count on it.",
    "Then we book the bigger room for the customer workshop.",
    "Agreed. Anything else before we close?",
    "Only that the keys for the new office are at the reception from Friday.",
    "Perfect, thanks everyone, see you on Monday.",
    "One more thing, the parking spaces need to be assigned again.",
]
ENROLL = ("The quick brown fox jumps over the lazy dog. I am reading this short text so the tool can learn my voice. "
          "It keeps only a list of numbers, never the recording. My voice is my own and I can delete it at any time. "
          "Today the weather is calm and the meeting starts at ten.")


# ------------------------------------------------------------------ synthesis

def _voice(model: str):
    from piper import PiperVoice
    return PiperVoice.load(model)


def _say(voice, text: str, speaker: int, rate: float) -> np.ndarray:
    from piper import SynthesisConfig
    config = SynthesisConfig(speaker_id=speaker, length_scale=rate)
    chunks = list(voice.synthesize(text, syn_config=config))
    audio = np.concatenate([np.frombuffer(c.audio_int16_bytes, dtype=np.int16) for c in chunks]).astype(np.float32)
    return _resample(audio / 32768.0, chunks[0].sample_rate)


def _resample(x: np.ndarray, rate: int) -> np.ndarray:
    if rate == SAMPLE_RATE:
        return x
    from scipy.signal import resample_poly
    g = np.gcd(rate, SAMPLE_RATE)
    return resample_poly(x, SAMPLE_RATE // g, rate // g).astype(np.float32)


def _room(x: np.ndarray, gain: float, rng: random.Random) -> np.ndarray:
    """A little distance: gain, a short echo tail, and no clipping."""
    tail = np.zeros(int(0.05 * SAMPLE_RATE), dtype=np.float32)
    tail[[int(0.011 * SAMPLE_RATE), int(0.023 * SAMPLE_RATE), int(0.041 * SAMPLE_RATE)]] = [0.35, 0.2, 0.1]
    tail[0] = 1.0
    wet = np.convolve(x, tail)[: len(x)]
    return gain * wet * rng.uniform(0.85, 1.0)


def make(out: Path, model: str, minutes: float, speakers: list[int], seed: int) -> None:
    rng = random.Random(seed)
    voice = _voice(model)
    total = int(minutes * 60 * SAMPLE_RATE)
    track = np.zeros(total + 30 * SAMPLE_RATE, dtype=np.float32)
    reference = []
    cursor = int(1.0 * SAMPLE_RATE)
    names = [*PEOPLE, LATE]
    gains = [0.9, 0.7, 0.6, 0.3]               # the user nearest the microphone, the late voice furthest away
    i = 0
    while cursor < total:
        late_in = cursor > total // 2
        who = rng.choice([0, 1, 2, 3] if late_in else [0, 1, 2])
        if reference and reference[-1]["speaker"] == names[who] and rng.random() < 0.7:
            who = (who + 1) % (4 if late_in else 3)
        line = LINES[i % len(LINES)]
        i += 1
        audio = _room(_say(voice, line, speakers[who], rng.uniform(0.9, 1.15)), gains[who], rng)
        gap = rng.uniform(-0.6, 0.9) if rng.random() < 0.08 else rng.uniform(0.25, 0.9)   # now and then an overlap
        start = max(0, cursor + int(gap * SAMPLE_RATE))
        track[start:start + len(audio)] += audio
        reference.append({"speaker": names[who], "start_ms": start * 1000 // SAMPLE_RATE,
                          "end_ms": (start + len(audio)) * 1000 // SAMPLE_RATE, "text": line})
        cursor = start + len(audio)
    track = track[:cursor + SAMPLE_RATE]
    track += np.random.default_rng(seed).normal(0, 0.002, len(track)).astype(np.float32)     # room noise
    out.mkdir(parents=True, exist_ok=True)
    _write(out / "meeting.wav", track)
    _write(out / "enroll.wav", _room(_say(voice, ENROLL, speakers[0], 1.0), gains[0], rng))
    (out / "reference.json").write_text(json.dumps({"people": PEOPLE, "late": LATE, "turns": reference}, indent=1))
    print(f"wrote {len(track) / SAMPLE_RATE / 60:.1f} min, {len(reference)} lines to {out}")


def _write(path: Path, x: np.ndarray) -> None:
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm)


def _read(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        return w.readframes(w.getnframes())


# ------------------------------------------------------------------ candidates

def chunks_of(pcm: bytes, silence_ms: int = 700) -> list[tuple[int, bytes]]:
    """The utterances the room-microphone mode would cut (same endpointer and 30 s cap)."""
    ep = Endpointer(silence_ms=silence_ms, max_ms=30_000)
    out = []
    now = 0
    for at in range(0, len(pcm) - FRAME_BYTES + 1, FRAME_BYTES):
        utt = ep.feed(pcm[at:at + FRAME_BYTES], now)
        now += FRAME_MS
        if utt is not None:
            out.append(utt)
    last = ep.flush(now)
    if last is not None:
        out.append(last)
    return [(u.start_ms, u.pcm) for u in out]


def run_ours(embedder, chunks, enroll_pcm: bytes, people: list[str]):
    t0 = time.monotonic()
    result = diarize.diarize(chunks, embedder, people=len(people))
    voice = speakerpass.enroll(enroll_pcm, embedder)
    user = clustering.match_user(result.centroids, voice)
    names = clustering.names(len(result.centroids), user, people[0])
    return result.turns, names, user is not None, time.monotonic() - t0


def run_sherpa(seg: str, emb: str, pcm: bytes, enroll_pcm: bytes, people: list[str]):
    """sherpa-onnx's own pipeline (pyannote segmentation 3.0 + an embedding model + fast clustering) over the whole
    recording; the user is found by comparing the enrolled voice with each speaker's mean embedding."""
    import sherpa_onnx
    t0 = time.monotonic()
    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=seg), num_threads=4),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=emb, num_threads=4),
        clustering=sherpa_onnx.FastClusteringConfig(num_clusters=-1, threshold=0.6),
        min_duration_on=0.3, min_duration_off=0.5)
    sd = sherpa_onnx.OfflineSpeakerDiarization(config)
    wave_ = diarize.to_float(pcm)
    segs = sd.process(wave_).sort_by_start_time()
    turns = [diarize.Turn(int(s.start * 1000), int(s.end * 1000), int(s.speaker)) for s in segs]
    k = max((t.speaker for t in turns), default=-1) + 1
    embedder = diarize.OnnxEmbedder(emb)
    cents = []
    for spk in range(k):
        parts = [wave_[t.start_ms * 16:t.end_ms * 16] for t in turns if t.speaker == spk and t.end_ms - t.start_ms >= 800][:20]
        cents.append(clustering.normalize(embedder.embed(parts)).mean(axis=0) if parts else np.zeros(1))
    voice = speakerpass.enroll(enroll_pcm, embedder)
    user = clustering.match_user(clustering.normalize(np.stack(cents)), voice) if k else None
    names = clustering.names(k, user, people[0])
    return turns, names, user is not None, time.monotonic() - t0


# ------------------------------------------------------------------ scoring

def _frames(turns, names, length_ms: int, step: int = 10) -> np.ndarray:
    lab = np.full(length_ms // step + 1, "", dtype=object)
    for t in turns:
        lab[t.start_ms // step:t.end_ms // step] = names[t.speaker] if t.speaker >= 0 else "unclear"
    return lab


def score(ref: dict, turns, names, chunks, length_ms: int) -> dict:
    step = 10
    truth = np.full(length_ms // step + 1, "", dtype=object)
    overlap = np.zeros(len(truth), dtype=bool)
    for r in ref["turns"]:
        a, b = r["start_ms"] // step, r["end_ms"] // step
        overlap[a:b] |= truth[a:b] != ""
        truth[a:b] = r["speaker"]
    hyp = _frames(turns, names, length_ms, step)
    speech = (truth != "") & ~overlap
    user = ref["people"][0]
    others = sorted({n for n in names if n != user})
    refs = sorted({r["speaker"] for r in ref["turns"]} - {user})
    best = {}
    best_hits = -1
    for perm in itertools.permutations(refs, min(len(refs), len(others))):     # naming afterwards = best matching
        mapping = dict(zip(others, perm))
        hits = sum(int(((hyp == o) & (truth == p) & speech).sum()) for o, p in mapping.items())
        if hits > best_hits:
            best, best_hits = mapping, hits
    mapped = np.array([best.get(h, h) for h in hyp], dtype=object)
    correct = int(((mapped == truth) & speech).sum())
    unclear = int(((mapped == "unclear") & speech).sum())
    rows_ok = rows = 0
    for start, pcm in chunks:
        end = start + len(pcm) // 32
        seg = truth[start // step:end // step]
        voiced = seg[seg != ""]
        if not len(voiced):
            continue
        values, counts = np.unique(voiced, return_counts=True)
        want = values[np.argmax(counts)]
        got = transcript.label_row(start, end, turns, names)
        rows += 1
        rows_ok += best.get(got, got) == want
    split_ok = split_n = 0
    for start, pcm in chunks:                    # rows split at speaker turns with word timings (simulated: each
        end = start + len(pcm) // 32             # reference line's words spread evenly over its time)
        words, owner = [], []
        for r in ref["turns"]:
            if r["end_ms"] <= start or r["start_ms"] >= end:
                continue
            parts = r["text"].split()
            step_ms = (r["end_ms"] - r["start_ms"]) / len(parts)
            for k, w in enumerate(parts):
                a, b = int(r["start_ms"] + k * step_ms), int(r["start_ms"] + (k + 1) * step_ms)
                if start <= (a + b) // 2 < end:
                    words.append([a, b, w])
                    owner.append(r["speaker"])
        if not words:
            continue
        row = {"start_ms": start, "end_ms": end, "text": "", "words": words}
        for part in transcript.split_row(row, turns, names):
            mine = [owner[i] for i, w in enumerate(words) if w in part["words"]]
            values, counts = np.unique(mine, return_counts=True)
            split_n += len(mine)
            split_ok += int(counts[list(values).index(best.get(part["speaker"], part["speaker"]))]) if best.get(part["speaker"], part["speaker"]) in values else 0
    total = int(speech.sum())
    return {"time_acc": round(correct / total, 3), "unclear": round(unclear / total, 3),
            "row_acc": round(rows_ok / max(rows, 1), 3), "rows": rows,
            "word_acc_split": round(split_ok / max(split_n, 1), 3), "found": len(set(names))}


def run(out: Path, candidates: list[str], silence_ms: int = 700) -> None:
    pcm = _read(out / "meeting.wav")
    enroll_pcm = _read(out / "enroll.wav")
    ref = json.loads((out / "reference.json").read_text())
    length_ms = len(pcm) // 32
    t0 = time.monotonic()
    chunks = chunks_of(pcm, silence_ms)
    print(f"audio {length_ms / 60000:.1f} min, {len(chunks)} endpointer utterances ({time.monotonic() - t0:.1f} s to cut)")
    for spec in candidates:
        kind, _, arg = spec.partition(":")
        if kind == "ecapa":
            turns, names, user, secs = run_ours(diarize.EcapaEmbedder(), chunks, enroll_pcm, ref["people"])
        elif kind == "onnx":
            turns, names, user, secs = run_ours(diarize.OnnxEmbedder(arg or None), chunks, enroll_pcm, ref["people"])
        elif kind == "sherpa":
            seg, _, emb = arg.partition(":")
            turns, names, user, secs = run_sherpa(seg, emb, pcm, enroll_pcm, ref["people"])
        else:
            raise SystemExit(f"unknown candidate {spec}")
        result = score(ref, turns, names, chunks, length_ms)
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
        print(json.dumps({"candidate": spec, **result, "user": user, "seconds": round(secs, 1),
                          "rtf": round(secs / (length_ms / 1000), 4), "peak_mb": peak}))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("--out", type=Path, required=True)
    m.add_argument("--voice-model", required=True)
    m.add_argument("--minutes", type=float, default=5)
    m.add_argument("--speakers", default="12,140,330,560", help="four Piper speaker ids: user, two others, the late voice")
    m.add_argument("--seed", type=int, default=7)
    r = sub.add_parser("run")
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--candidates", default="onnx")
    r.add_argument("--silence-ms", type=int, default=700, help="the endpointer pause that ends a row (app default 700)")
    a = p.parse_args()
    if a.out.resolve().is_relative_to(ROOT):
        raise SystemExit("--out must be outside the repository: generated audio is never committed")
    if a.cmd == "make":
        make(a.out, a.voice_model, a.minutes, [int(s) for s in a.speakers.split(",")], a.seed)
    else:
        run(a.out, a.candidates.split(","), a.silence_ms)


if __name__ == "__main__":
    main()
