"""Who spoke when: cut the meeting's speech into short windows, embed each with a local speaker model, cluster.

The speech arrives as the utterances the endpointer already cut (16 kHz mono PCM with their stream times), so
silence is never embedded. Windows are 1.5 s with a 0.75 s hop; an utterance shorter than a window but longer than
0.5 s gets one window of its own, shorter ones stay unlabelled.

The embedding model is an `Embedder`. The default is NVIDIA's TitaNet-small exported to ONNX and run by sherpa-onnx
(onnxruntime, no torch): about 40 MB, fetched once into ~/.cache/secondchair/models, then used offline; audio never
leaves the machine. SpeechBrain's ECAPA-TDNN is kept as an alternative (`EcapaEmbedder`, needs torch). The
comparison and the numbers are in docs/DIARIZATION.md.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from secondchair.speakers import cluster as clustering
from secondchair.speakers.turns import Turn
from secondchair.types import SAMPLE_RATE

WINDOW_MS = 1500
HOP_MS = 750
MIN_MS = 500
BATCH = 32
EXTRA = 3            # voices beyond the roster the spectral search allows (someone joins unannounced)


class Embedder(Protocol):
    name: str

    def embed(self, batch: list[np.ndarray]) -> np.ndarray:
        """One embedding row per float32 waveform (16 kHz, -1..1)."""
        ...


@dataclass(frozen=True)
class Result:
    turns: list[Turn]
    centroids: np.ndarray   # one unit vector per speaker, for matching the enrolled voice
    windows: int


def to_float(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0


def windows(chunks: list[tuple[int, bytes]]) -> list[tuple[int, int, int, int]]:
    """(chunk index, first sample, last sample, stream start ms) of every window over the speech chunks."""
    per_ms = SAMPLE_RATE // 1000
    out = []
    for i, (start_ms, pcm) in enumerate(chunks):
        length_ms = len(pcm) // 2 // per_ms
        if length_ms < MIN_MS:
            continue
        if length_ms <= WINDOW_MS:
            out.append((i, 0, length_ms * per_ms, start_ms))
            continue
        offset = 0
        while offset + WINDOW_MS <= length_ms:
            out.append((i, offset * per_ms, (offset + WINDOW_MS) * per_ms, start_ms + offset))
            offset += HOP_MS
        if length_ms - offset > HOP_MS:          # the tail: one more window flush with the end
            tail = length_ms - WINDOW_MS
            out.append((i, tail * per_ms, length_ms * per_ms, start_ms + tail))
    return out


def turns_from(spans: list[tuple[int, int]], labels: np.ndarray) -> list[Turn]:
    """Merge the labelled windows into turns. Overlapping windows split their overlap at its middle."""
    out: list[Turn] = []
    for idx, ((start, end), lab) in enumerate(zip(spans, labels)):
        if idx + 1 < len(spans) and spans[idx + 1][0] < end:
            end = (spans[idx + 1][0] + end) // 2
        if idx > 0 and spans[idx - 1][1] > start:
            start = (spans[idx - 1][1] + start) // 2
        if out and out[-1].speaker == int(lab) and out[-1].end_ms >= start - 10:
            out[-1] = Turn(out[-1].start_ms, end, out[-1].speaker)
        else:
            out.append(Turn(start, end, int(lab)))
    return out


def diarize(chunks: list[tuple[int, bytes]], embedder: Embedder,
            params: clustering.Params = clustering.Params(), people: int = 0) -> Result:
    """Speaker turns over the meeting's speech chunks (stream start ms, PCM). `people` is the size of the roster:
    with two or more, the number of speakers is searched between that and EXTRA more (spectral clustering), which
    is much steadier than a fixed similarity threshold; without a roster the threshold method is used."""
    wins = windows(chunks)
    if not wins:
        return Result([], np.zeros((0, 1), dtype=np.float32), 0)
    waves = {i: to_float(pcm) for i, (_, pcm) in enumerate(chunks)}
    rows = []
    for at in range(0, len(wins), BATCH):
        batch = [waves[i][a:b] for i, a, b, _ in wins[at:at + BATCH]]
        rows.append(np.asarray(embedder.embed(batch), dtype=np.float32))
    vectors = np.concatenate(rows)
    if people >= 2:
        labels, centroids = clustering.cluster_count(vectors, people, people + EXTRA, params)
    else:
        labels, centroids = clustering.cluster(vectors, params)
    per_ms = SAMPLE_RATE // 1000
    spans = [(start, start + (b - a) // per_ms) for _, a, b, start in wins]
    return Result(turns_from(spans, labels), centroids, len(wins))


MODEL_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/{name}"
DEFAULT_MODEL = "nemo_en_titanet_small.onnx"


def model_dir() -> Path:
    return Path.home() / ".cache" / "secondchair" / "models"


def fetch_model(name: str = DEFAULT_MODEL, folder: Path | None = None) -> Path:
    """The ONNX speaker model, downloaded once (only the model comes in; nothing goes out)."""
    folder = folder or model_dir()
    path = folder / name
    if not path.is_file():
        import urllib.request
        folder.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        urllib.request.urlretrieve(MODEL_URL.format(name=name), tmp)     # noqa: S310  (fixed https URL)
        tmp.replace(path)
    return path


class OnnxEmbedder:
    """A sherpa-onnx speaker-embedding model (TitaNet, 3D-Speaker ERes2Net, WeSpeaker). Loaded lazily."""

    def __init__(self, model: str | Path | None = None, threads: int = 4) -> None:
        self._path = Path(model) if model else None
        self.name = (self._path.name if self._path else DEFAULT_MODEL)
        self._threads = threads
        self._x: Any = None

    def _load(self) -> Any:
        if self._x is None:
            import sherpa_onnx
            path = self._path or fetch_model(self.name)
            self._x = sherpa_onnx.SpeakerEmbeddingExtractor(
                sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(path), num_threads=self._threads))
        return self._x

    def embed(self, batch: list[np.ndarray]) -> np.ndarray:
        x = self._load()
        rows = []
        for wave in batch:
            stream = x.create_stream()
            stream.accept_waveform(SAMPLE_RATE, wave)
            stream.input_finished()
            rows.append(np.asarray(x.compute(stream), dtype=np.float32))
        return np.stack(rows)


class EcapaEmbedder:
    """SpeechBrain ECAPA-TDNN trained on VoxCeleb (192 numbers per window). Loaded lazily: importing this module needs
    only numpy, and the model is fetched once into the Hugging Face cache, then used offline."""

    name = "speechbrain/spkrec-ecapa-voxceleb"

    def __init__(self, cache_dir: str | None = None) -> None:
        self._cache_dir = cache_dir
        self._model: Any = None

    def _load(self) -> Any:
        if self._model is None:
            import torch                                          # noqa: F401  (speechbrain needs it loaded first)
            from speechbrain.inference.speaker import EncoderClassifier
            kwargs = {"savedir": self._cache_dir} if self._cache_dir else {}
            self._model = EncoderClassifier.from_hparams(source=self.name, run_opts={"device": "cpu"}, **kwargs)
        return self._model

    def embed(self, batch: list[np.ndarray]) -> np.ndarray:
        import torch
        model = self._load()
        longest = max(len(w) for w in batch)
        padded = np.zeros((len(batch), longest), dtype=np.float32)
        for i, w in enumerate(batch):
            padded[i, :len(w)] = w
        lengths = torch.tensor([len(w) / longest for w in batch])
        with torch.inference_mode():
            out = model.encode_batch(torch.from_numpy(padded), wav_lens=lengths)
        return out.squeeze(1).cpu().numpy()


from secondchair.speakers import available  # noqa: E402,F401  (kept here for callers that already hold this module)
