"""The pass at Stop: label the meeting's transcript with speakers.

During the meeting only the speech the endpointer cut is kept, in memory, next to its stream time (about 115 MB
per hour of speech). Nothing is written to disk. At Stop the speech model is idle (the backlog is drained first),
so the small speaker model runs alone: never two large models at once. The audio goes with the pipeline, when the
next meeting starts or the server stops.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from secondchair.speakers import cluster as clustering
from secondchair.speakers import diarize, transcript, voiceprint
from secondchair.types import SAMPLE_RATE, Utterance

MAX_SPEECH_S = 3 * 3600      # beyond three hours of speech the oldest is not kept (memory on a 16 GB machine)


class SpeakerPass:
    def __init__(self, roster: list[str], embedder: Callable[[], diarize.Embedder],
                 voice_path: Path | None, params: clustering.Params = clustering.Params()) -> None:
        self.roster = roster
        self._factory = embedder              # built only at Stop: the model is not loaded during the meeting
        self._model: diarize.Embedder | None = None
        self.voice_path = voice_path
        self.params = params
        self._chunks: list[tuple[int, bytes]] = []
        self._bytes = 0

    def add(self, utt: Utterance) -> None:
        self._chunks.append((utt.start_ms, utt.pcm))
        self._bytes += len(utt.pcm)
        while self._bytes > MAX_SPEECH_S * SAMPLE_RATE * 2 and len(self._chunks) > 1:
            self._bytes -= len(self._chunks.pop(0)[1])

    @property
    def seconds(self) -> float:
        return self._bytes / 2 / SAMPLE_RATE

    def embedder(self) -> diarize.Embedder:
        if self._model is None:
            self._model = self._factory()
        return self._model

    def run(self, path: Path) -> dict[str, Any]:
        """Diarize, recognise the user, write the labels into the transcript at `path`. Blocking: call it in a thread."""
        t0 = time.monotonic()
        chunks = list(self._chunks)     # kept until the meeting ends: a Start after a short pause appends to the same file
        model = self.embedder()
        result = diarize.diarize(chunks, model, self.params, people=len(self.roster))
        stored = voiceprint.load(self.voice_path, model.name) if self.voice_path else None
        voice = np.asarray(stored, dtype=np.float32) if stored is not None else None
        user = clustering.match_user(result.centroids, voice, self.params)
        names = clustering.names(len(result.centroids), user, self.roster[0] if self.roster else "Me")
        rows = transcript.apply(path, result.turns, names)
        transcript.save_meta(path, self.roster, model.name)
        return {"speakers": transcript.who(rows, self.roster), "user_recognised": user is not None,
                "unclear_s": transcript.unclear_seconds(rows), "windows": result.windows,
                "speech_s": round(sum(len(p) for _, p in chunks) / 2 / SAMPLE_RATE, 1),
                "seconds": round(time.monotonic() - t0, 2)}


def enroll(pcm: bytes, embedder: diarize.Embedder) -> np.ndarray:
    """The user's voice from a short reading (10-30 s of speech): the mean of its window embeddings."""
    wins = diarize.windows([(0, pcm)])
    if len(wins) < 4:
        raise ValueError("too little speech: read the text aloud for at least 10 seconds")
    wave = diarize.to_float(pcm)
    vectors = clustering.normalize(np.asarray(embedder.embed([wave[a:b] for _, a, b, _ in wins]), dtype=np.float32))
    return clustering.normalize(vectors.mean(axis=0))[0]
