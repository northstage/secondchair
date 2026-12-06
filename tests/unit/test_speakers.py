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

from secondchair.speakers import cluster, diarize, roster, transcript, voiceprint  # noqa: E402
from secondchair.speakers.speakerpass import SpeakerPass, enroll  # noqa: E402
from secondchair.speakers.turns import UNCLEAR, Turn  # noqa: E402
from secondchair.stt.base import words_of  # noqa: E402
from secondchair.types import Utterance  # noqa: E402

DIM = 96
RNG = np.random.default_rng(3)
VOICES = cluster.normalize(RNG.normal(size=(5, DIM)))      # five made-up voices, far apart in 96 dimensions


def level_pcm(level: int, ms: int) -> bytes:
    """A waveform whose constant level names the voice (level 1 = voice 0, ...)."""
    return (np.full(ms * 16, level * 1000, dtype="<i2")).tobytes()


class FakeEmbedder:
    name = "fake-voices"

    def __init__(self, noise: float = 0.05) -> None:
        self.noise = noise
        self.rng = np.random.default_rng(0)

    def embed(self, batch):
        rows = []
        for wave in batch:
            voice = int(round(float(np.max(np.abs(wave))) * 32.768)) - 1     # the loudest sample names the voice (silence around speech does not count)
            rows.append(VOICES[voice] + self.rng.normal(scale=self.noise, size=DIM))
        return np.stack(rows)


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


# ------------------------------------------------------------------ voice profile

def test_voiceprint_is_private_and_deletable(tmp_path):
    path = tmp_path / "cfg" / "voiceprint.json"
    shown = voiceprint.save(path, [0.1] * DIM, "model-a", 19.84)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert shown == {"enrolled": True, "model": "model-a", "seconds": 19.8, "at": shown["at"]}
    assert "vector" not in voiceprint.status(path)               # the numbers are never shown
    assert voiceprint.load(path, "model-a") == pytest.approx([0.1] * DIM)
    assert voiceprint.load(path, "model-b") is None              # another model's numbers cannot be compared
    assert voiceprint.delete(path) is True and not path.exists()
    assert voiceprint.delete(path) is False
    assert voiceprint.status(path) == {"enrolled": False}


def test_voiceprint_refuses_what_is_not_an_embedding(tmp_path):
    with pytest.raises(ValueError):
        voiceprint.save(tmp_path / "v.json", [1.0, 2.0], "m", 10)
    with pytest.raises(ValueError):
        voiceprint.save(tmp_path / "v.json", [float("nan")] * DIM, "m", 10)
    (tmp_path / "broken.json").write_text("{not json")
    assert voiceprint.load(tmp_path / "broken.json") is None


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


# ------------------------------------------------------------------ windows and turns

def test_windows_cover_long_speech_and_skip_short_bits():
    chunks = [(0, level_pcm(1, 4000)), (5000, level_pcm(1, 300)), (6000, level_pcm(1, 900))]
    wins = diarize.windows(chunks)
    starts = [w[3] for w in wins]
    assert starts == [0, 750, 1500, 2250, 2500, 6000]    # hop 750 ms, a tail window flush with the end, 300 ms skipped
    assert wins[-1][2] - wins[-1][1] == 900 * 16


def test_turns_merge_neighbours_and_split_overlaps_in_the_middle():
    spans = [(0, 1500), (750, 2250), (1500, 3000)]
    turns = diarize.turns_from(spans, np.array([0, 0, 1]))
    assert turns == [Turn(0, 1875, 0), Turn(1875, 3000, 1)]


def test_diarize_labels_three_people_with_a_roster():
    chunks = [(0, level_pcm(1, 3000)), (3500, level_pcm(2, 3000)), (7000, level_pcm(3, 3000)), (10500, level_pcm(1, 3000))]
    result = diarize.diarize(chunks, FakeEmbedder(), people=3)
    assert len(result.centroids) == 3
    speakers = [t.speaker for t in result.turns]
    assert speakers == [0, 1, 2, 0]


# ------------------------------------------------------------------ transcript rows

NAMES = ["Alice Example", "Speaker 2"]
TURNS = [Turn(0, 4000, 0), Turn(4000, 8000, 1), Turn(8000, 9000, UNCLEAR)]


def test_a_row_gets_its_majority_speaker():
    assert transcript.label_row(0, 3000, TURNS, NAMES) == "Alice Example"
    assert transcript.label_row(3500, 8000, TURNS, NAMES) == "Speaker 2"


def test_a_row_without_a_clear_majority_or_mostly_overlap_is_unclear():
    assert transcript.label_row(2000, 6000, TURNS, NAMES) == "unclear"     # 50 / 50
    assert transcript.label_row(7500, 9000, TURNS, NAMES) == "unclear"     # two thirds overlap
    assert transcript.label_row(20000, 21000, TURNS, NAMES) == "unclear"   # no speech found


def test_a_row_is_split_where_the_speaker_changes():
    row = {"start_ms": 2000, "end_ms": 6000, "text": "so we agree yes we do", "language": "en",
           "words": [[2000, 2600, "so"], [2600, 3200, "we"], [3200, 3900, "agree"],
                     [4100, 4700, "yes"], [4700, 5300, "we"], [5300, 6000, "do"]]}
    parts = transcript.split_row(row, TURNS, NAMES)
    assert [(p["speaker"], p["text"], p["start_ms"], p["end_ms"]) for p in parts] == [
        ("Alice Example", "so we agree", 2000, 3900), ("Speaker 2", "yes we do", 4100, 6000)]


def test_a_short_blip_inside_a_row_is_not_a_turn():
    turns = [Turn(0, 2000, 0), Turn(2000, 2300, 1), Turn(2300, 6000, 0)]
    row = {"start_ms": 0, "end_ms": 6000, "text": "one two three four",
           "words": [[0, 1000, "one"], [1000, 2000, "two"], [2050, 2250, "uh"], [2300, 6000, "four"]]}
    parts = transcript.split_row(row, turns, NAMES)
    assert len(parts) == 1 and parts[0]["speaker"] == "Alice Example" and parts[0]["text"] == "one two uh four"


def test_without_word_timings_the_row_text_stays_whole():
    row = {"start_ms": 2000, "end_ms": 6000, "text": "Original text, kept."}
    assert transcript.split_row(row, TURNS, NAMES) == [{**row, "speaker": "unclear"}]


def write_transcript(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def test_apply_labels_the_file_and_keeps_odd_rows(tmp_path):
    path = tmp_path / "2026-11-02_10-00-00.jsonl"
    write_transcript(path, [{"start_ms": 0, "end_ms": 3000, "text": "Hello"}, {"type": "note"},
                            {"start_ms": 4500, "end_ms": 7000, "text": "Hi"}])
    rows = transcript.apply(path, TURNS, NAMES)
    assert [r.get("speaker") for r in rows] == ["Alice Example", None, "Speaker 2"]
    assert transcript.read_rows(path) == rows
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not list(tmp_path.glob(".*.tmp"))


def test_renaming_rewrites_the_labels_and_can_merge(tmp_path):
    path = tmp_path / "2026-11-02_10-00-00.jsonl"
    write_transcript(path, [{"start_ms": 0, "end_ms": 1000, "text": "a", "speaker": "Speaker 2"},
                            {"start_ms": 1000, "end_ms": 2000, "text": "b", "speaker": "Speaker 3"},
                            {"start_ms": 2000, "end_ms": 3000, "text": "c", "speaker": "Speaker 2"}])
    assert transcript.relabel(path, "Speaker 2", "Bruno Sample") == 2
    assert transcript.relabel(path, "Speaker 3", "Bruno Sample") == 1          # the same person split in two
    assert {r["speaker"] for r in transcript.read_rows(path)} == {"Bruno Sample"}
    with pytest.raises(ValueError):
        transcript.relabel(path, "Speaker 9", "Carla Demo")
    with pytest.raises(ValueError):
        transcript.relabel(path, "Bruno Sample", "  ")


def test_who_lists_speaking_time_colours_and_who_was_not_heard():
    rows = [{"start_ms": 0, "end_ms": 4000, "speaker": "Alice Example"},
            {"start_ms": 4000, "end_ms": 5000, "speaker": "unclear"},
            {"start_ms": 5000, "end_ms": 7000, "speaker": "Speaker 2"},
            {"start_ms": 7000, "end_ms": 9000, "speaker": "Alice Example"}]
    people = transcript.who(rows, ["Alice Example", "Carla Demo"])
    assert people == [{"name": "Alice Example", "seconds": 6.0, "colour": 0, "heard": True},
                      {"name": "Speaker 2", "seconds": 2.0, "colour": 1, "heard": True},
                      {"name": "Carla Demo", "seconds": 0.0, "colour": None, "heard": False}]
    assert transcript.unclear_seconds(rows) == 1.0


def test_samples_are_the_longest_distinct_sentences_as_text():
    rows = [{"speaker": "Speaker 2", "text": "Yes."}, {"speaker": "Speaker 2", "text": "The printers need a cable."},
            {"speaker": "Speaker 2", "text": "Yes."}, {"speaker": "Speaker 3", "text": "Other person."},
            {"speaker": "Speaker 2", "text": "x " * 150}]
    got = transcript.samples(rows, "Speaker 2")
    assert len(got) == 3 and got[1] == "The printers need a cable." and got[0].endswith("…")


def test_meta_keeps_the_roster_beside_the_transcript(tmp_path):
    path = tmp_path / "2026-11-02_10-00-00.jsonl"
    transcript.save_meta(path, ["Alice Example", "Bruno Sample"], "fake-voices")
    assert transcript.load_meta(path) == {"roster": ["Alice Example", "Bruno Sample"], "model": "fake-voices"}
    assert transcript.load_meta(tmp_path / "none.jsonl") == {"roster": [], "model": None}


# ------------------------------------------------------------------ the pass at Stop

def test_the_pass_recognises_the_user_and_numbers_a_late_voice(tmp_path):
    voice_file = tmp_path / "voiceprint.json"
    voiceprint.save(voice_file, [float(x) for x in enroll(level_pcm(1, 12000), FakeEmbedder())], "fake-voices", 12)
    path = tmp_path / "2026-11-02_10-00-00.jsonl"
    plan = [(1, 0), (2, 3500), (3, 7000), (1, 10500), (4, 14000), (2, 17500)]     # voice 4 nobody announced
    write_transcript(path, [{"start_ms": s, "end_ms": s + 3000, "text": f"line {i}"} for i, (_, s) in enumerate(plan)])
    sp = SpeakerPass(["Alice Example", "Bruno Sample", "Carla Demo"], FakeEmbedder, voice_file)
    for level, start in plan:
        sp.add(Utterance(pcm=level_pcm(level, 3000), start_ms=start, end_ms=start + 3000))
    result = sp.run(path)
    labels = [r["speaker"] for r in transcript.read_rows(path)]
    assert labels == ["Alice Example", "Speaker 2", "Speaker 3", "Alice Example", "Speaker 4", "Speaker 2"]
    assert result["user_recognised"] is True and result["speech_s"] == 18.0
    assert transcript.load_meta(path)["roster"] == ["Alice Example", "Bruno Sample", "Carla Demo"]


def test_enrolment_needs_enough_speech():
    with pytest.raises(ValueError):
        enroll(level_pcm(1, 2000), FakeEmbedder())


def test_word_timings_from_both_whisper_backends():
    class W:
        def __init__(self, word, start, end):
            self.word, self.start, self.end = word, start, end

    class Seg:
        words = [W(" hello", 0.0, 0.42), W(" ", 0.42, 0.5), W(" there", 0.5, 0.9)]

    assert words_of([Seg()]) == ((0, 420, "hello"), (500, 900, "there"))
    assert words_of([{"words": [{"word": " ok", "start": 1.0, "end": 1.25}]}, {"text": "no words"}]) == ((1000, 1250, "ok"),)
