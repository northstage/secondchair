"""Speaker labels for room meetings: roster, voice profile, clustering, transcript labels, the pass at Stop.

No model and no audio: a fake embedder turns a constant-level waveform into one made-up voice per level, so every
rule (clustering, unclear, user recognition, row splitting, renaming) is checked with numbers only."""
import json
import stat
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from secondchair.speakers import cluster, roster  # noqa: E402
from secondchair.speakers.turns import UNCLEAR  # noqa: E402

DIM = 96
RNG = np.random.default_rng(3)
VOICES = cluster.normalize(RNG.normal(size=(5, DIM)))      # five made-up voices, far apart in 96 dimensions

# ------------------------------------------------------------------ roster

def test_roster_puts_the_user_first_and_drops_duplicates():
    assert roster.build(["Bruno Sample", "alice example", "Carla Demo", ""], "Alice Example") == \
        ["Alice Example", "Bruno Sample", "Carla Demo"]


def test_roster_without_a_name_uses_me_and_caps_the_list():
    people = roster.build([f"Person {i}" for i in range(40)], None)
    assert people[0] == roster.DEFAULT_SELF and len(people) == roster.ROSTER_MAX


def test_roster_parse_accepts_commas_semicolons_and_lines():
    assert roster.parse("Anna Muster, Ben;\nCarla  Demo ,") == ["Anna Muster", "Ben", "Carla Demo"]


def test_roster_names_go_first_into_the_vocabulary_without_the_placeholder():
    assert roster.vocabulary(["Me", "Bruno Sample"], "Kubernetes, bruno sample") == "Bruno Sample, Kubernetes"
    assert roster.vocabulary(["Me"], None) is None


def test_clean_name_refuses_control_characters():
    assert roster.clean_name("Bad\x00Name") == ""
    assert roster.clean_name("  Dario   Test ") == "Dario Test"


# ------------------------------------------------------------------ clustering

def windows_of(voices: list[int], each: int = 12, noise: float = 0.05) -> np.ndarray:
    rng = np.random.default_rng(1)
    return np.concatenate([VOICES[v] + rng.normal(scale=noise, size=(each, DIM)) for v in voices])


def test_cluster_count_finds_an_unannounced_fourth_voice():
    labels, cents = cluster.cluster_count(windows_of([0, 1, 2, 0, 3, 1]), 3, 6)
    assert len(cents) == 4
    assert list(labels[:12]) == [0] * 12 and set(labels[48:60]) == {3}    # order of first speech


def test_cluster_without_roster_uses_the_threshold_method():
    labels, cents = cluster.cluster(windows_of([0, 1, 2]))
    assert len(cents) == 3 and list(np.unique(labels)) == [0, 1, 2]


def test_a_window_between_two_voices_is_unclear_not_guessed():
    x = windows_of([0, 1], noise=0.01)
    mixed = cluster.normalize(VOICES[0] + VOICES[1])          # two people at once: equally close to both
    labels, _ = cluster.cluster_count(np.vstack([x, mixed]), 2, 4)
    assert labels[-1] == UNCLEAR


def test_tiny_clusters_are_folded_away():
    x = np.vstack([windows_of([0, 1]), VOICES[4][None] + 0.01])     # one stray window of a fifth voice
    _, cents = cluster.cluster(x)
    assert len(cents) == 2


def test_the_enrolled_voice_names_its_speaker_and_others_are_numbered():
    _, cents = cluster.cluster_count(windows_of([1, 0, 2]), 3, 5)
    user = cluster.match_user(cents, VOICES[0])
    assert user == 1
    assert cluster.names(len(cents), user, "Alice Example") == ["Speaker 2", "Alice Example", "Speaker 3"]
    assert cluster.match_user(cents, VOICES[4]) is None            # the user did not speak
    assert cluster.names(2, None, "Alice Example") == ["Speaker 2", "Speaker 3"]


def test_long_meetings_are_pooled_before_spectral(monkeypatch):
    monkeypatch.setattr(cluster, "SPECTRAL_MAX", 20)
    labels, cents = cluster.cluster_count(windows_of([0, 1, 2], each=20), 3, 5)
    assert len(cents) == 3 and len(labels) == 60


