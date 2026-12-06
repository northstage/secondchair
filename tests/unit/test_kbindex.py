import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

from secondchair.answer.budget import word_count
from secondchair.answer.kbindex import KnowledgeBase, entry_to_answer


@pytest.fixture(scope="module")
def kb() -> KnowledgeBase:
    return KnowledgeBase()


def test_reworded_pending_question_puts_pod_pending_entry_in_candidates(kb):
    lookup = kb.lookup("how do I see why a pod is stuck in pending")
    assert lookup.candidates, "expected candidates"
    assert len(lookup.candidates) <= 5
    assert any("pod" in c["entry"]["question"].lower() and "pending" in c["entry"]["question"].lower()
               for c in lookup.candidates)
    assert lookup.ms >= 0


def test_clear_match_is_prepared_and_carries_the_entry(kb):
    lookup = kb.lookup("why does my pod show ImagePullBackOff")
    assert lookup.kind == "prepared"
    assert lookup.entry is not None
    assert lookup.entry["id"] == "k8s-imagepullbackoff"
    answer = entry_to_answer(lookup.entry)
    assert answer.source == "prepared"
    assert answer.entry_id == "k8s-imagepullbackoff"


def test_gibberish_question_is_live_and_not_prepared(kb):
    lookup = kb.lookup("xqzv blorp frumious wabe gribble")
    assert lookup.kind == "live"
    assert lookup.entry is None


def test_german_question_puts_imagepullbackoff_entry_in_candidates(kb):
    lookup = kb.lookup("Wie debugge ich einen Pod mit ImagePullBackOff", "de")
    assert any(c["entry"]["id"] == "k8s-imagepullbackoff" for c in lookup.candidates)
    # entries have no German layer yet, so a German question is never answered with an English entry
    assert lookup.kind == "live"
    assert lookup.entry is None


def test_candidates_are_sorted_best_first(kb):
    lookup = kb.lookup("why does my pod show ImagePullBackOff")
    scores = [c["score"] for c in lookup.candidates]
    assert scores == sorted(scores, reverse=True)
    assert lookup.score == pytest.approx(scores[0])


def test_entry_to_answer_maps_fields_and_fits_the_budget(kb):
    entry = kb.lookup("why does my pod show ImagePullBackOff").candidates[0]["entry"]
    answer = entry_to_answer(entry)
    assert answer.headline == entry["headline"]
    assert answer.bullets == entry["bullets"][:3]
    assert answer.approach == list(entry.get("approach") or [])
    assert answer.commands == list(entry["commands"])
    assert answer.followups == list(entry["followups"])
    assert word_count(answer.headline) <= 12


def test_entry_to_answer_falls_back_to_english_without_a_layer(kb):
    entry = kb.lookup("why does my pod show ImagePullBackOff").candidates[0]["entry"]
    assert entry_to_answer(entry, "de").headline == entry["headline"]


def test_an_index_older_than_the_knowledge_base_is_rebuilt(tmp_path, monkeypatch):
    import os
    from secondchair.answer import kbindex

    entries = tmp_path / "entries"
    entries.mkdir()
    (entries / "a.jsonl").write_text("{}\n")
    monkeypatch.setattr(kbindex, "KB_DIR", tmp_path)
    db = tmp_path / "build" / "kb.sqlite"
    db.parent.mkdir()
    db.write_text("old")
    os.utime(db, (1, 1))
    assert kbindex._stale(db)
    os.utime(db, None)
    assert not kbindex._stale(db)
