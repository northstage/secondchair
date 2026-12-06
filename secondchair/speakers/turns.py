"""The one shape every speaker module shares. No numpy here, so the transcript and settings code works on the base
install, without the optional `speakers` extra."""
from __future__ import annotations

from dataclasses import dataclass

UNCLEAR = -1


@dataclass(frozen=True)
class Turn:
    start_ms: int
    end_ms: int
    speaker: int            # 0.. in order of first speech, or UNCLEAR
