"""Who said what in a meeting recorded with the room microphone.

roster       the people present, typed in before Start (the user is always in it)
voiceprint   the user's own voice as an embedding, opt-in, stored under ~/.config/secondchair/, one call deletes it
cluster      numbers only: group window embeddings into speakers, recognise the user, mark unclear windows
diarize      cut the meeting's speech into windows and embed them with a local model (no network)
transcript   put the labels on the stored transcript rows, rename a speaker, list who was there

Everything runs on the machine. No audio is stored: the meeting's speech is held in memory until the pass at Stop.
cluster, diarize and speakerpass need numpy and the optional `speakers` extra; import them only after `available()`.
"""
from __future__ import annotations

import importlib.util


def available() -> str | None:
    """Why speaker labels cannot run here, or None when they can (the optional `speakers` extra is installed)."""
    if importlib.util.find_spec("numpy") is None or importlib.util.find_spec("sherpa_onnx") is None:
        return 'speaker labels need the optional extra: pip install -e ".[speakers]"'
    return None
