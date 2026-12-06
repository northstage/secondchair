"""Scoring of the simulation runs: recognition accuracy, key terms, speed, and the history that shows improvement."""
from secondchair.simtest import calibration, history_line, keyword_hits, normalize, parse_voices, percentile, report, summarize, trend, wer


def row(lang, heard, w=0.0, hits=1.0, kb=True, headline=1500, done=5000, grade=None, id="x"):
    return {"id": id, "lang": lang, "heard": heard, "wer": w, "key_hits": hits, "kb_hit": kb, "source": "live",
            "timings": {"stt_done": 600, "headline_shown": headline, "answer_done": done} if heard else {},
            "grade": {"score": grade} if grade else None}


def test_word_error_rate_counts_substitutions_insertions_and_deletions():
    assert wer("What is etcd", "what is etcd?") == 0.0
    assert wer("what is etcd", "what is at see d") > 0.5
    assert wer("one two three four", "one three four") == 0.25
    assert wer("", "") == 0.0 and wer("", "noise") == 1.0
    assert normalize("Karpenter-Scheduler, C++!") == ["karpenter", "scheduler", "c++"]


def test_key_terms_must_survive_recognition():
    assert keyword_hits(["etcd", "Raft"], "how does etcd use raft", "How does etcd use Raft?") == 1.0
    assert keyword_hits(["etcd", "Karpenter"], "how does at cd scale nodes", "How does etcd scale nodes?") == 0.0
    assert keyword_hits([], "anything", "anything") is None
    assert keyword_hits(["rollback"], "what is a strategy", "What is a strategy?") is None   # a term of the answer, not said


def test_summary_is_per_language_and_ignores_unanswered_rows_in_the_speed():
    rows = [row("en", "a", headline=1000, done=4000), row("en", "b", headline=3000, done=8000),
            row("de", None, w=None, hits=None), row("de", "c", w=0.2, kb=False, grade=4)]
    s = summarize(rows)
    assert s["en"]["asked"] == 2 and s["en"]["heard_rate"] == 1.0 and s["en"]["headline_shown_median"] == 2000
    assert s["de"]["asked"] == 2 and s["de"]["heard_rate"] == 0.5 and s["de"]["kb_hit_rate"] == 0.0
    assert s["de"]["grade_mean"] == 4 and s["all"]["asked"] == 4
    assert percentile([], 0.9) is None and percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 0.9) == 10


def test_report_names_rows_by_id_and_never_prints_the_questions():
    rows = [row("en", "secret heard text", w=0.3, id="k8s-a"), row("de", None, w=None, id="net-b")]
    text = report(summarize(rows), rows, "0.2.0+abc1234")
    assert "0.2.0+abc1234" in text and "net-b" in text and "k8s-a" in text
    assert "secret heard text" not in text


def test_the_history_shows_the_change_between_runs():
    first = summarize([row("en", "a", w=0.2, headline=3000)])
    second = summarize([row("en", "a", w=0.1, headline=1800)])
    table = trend([history_line(first, "0.2.0+aaa", "2026-10-29", "baseline"),
                   history_line(second, "0.2.1+bbb", "2026-10-30", "bigger vocabulary hint")])
    assert "baseline" in table and "bigger vocabulary hint" in table
    assert "20%" in table and "10%" in table and "3.0s" in table and "1.8s" in table
    assert "Against the previous run" in report(second, [], "b", first)


def test_the_question_set_comes_from_the_kb_and_favours_english_and_german():
    import json
    from collections import Counter
    from pathlib import Path

    root = Path(__file__).parents[2]
    items = json.loads((root / "tests/overnight/questions.json").read_text(encoding="utf-8"))
    ids = {json.loads(line)["id"] for f in (root / "kb/entries").glob("*.jsonl") for line in f.read_text(encoding="utf-8").splitlines()}
    counts = Counter(i["lang"] for i in items)
    assert counts["en"] >= counts["it"] and counts["de"] >= counts["it"] and set(counts) == {"en", "de", "it"}
    assert len({i["id"] for i in items}) == len(items) and all(i["id"] in ids for i in items)
    assert all(i["text"].strip() and 2 <= len(i["keywords"]) <= 4 for i in items)


def test_voices_are_found_when_the_name_has_brackets():
    listing = ("Anna (German (Germany)) de_DE    # Hallo!\nFred                en_US    # Hello!\n"
               "Zed (German (Germany)) de_DE    # Hallo!\nAlice (Italian (Italy)) it_IT    # Ciao!\n")
    found = parse_voices(listing, {"en": ["Samantha"], "de": ["Zed", "Anna"], "it": []})
    assert found == {"en": ["Fred"], "de": ["Anna (German (Germany))", "Zed (German (Germany))"], "it": ["Alice (Italian (Italy))"]}


def test_a_voice_that_speaks_every_language_comes_first():
    listing = ("Anna (German (Germany)) de_DE   # a\nReed (German (Germany)) de_DE   # a\nReed (English (US)) en_US   # a\n"
               "Samantha (English (US)) en_US   # a\nReed (Italian (Italy)) it_IT   # a\nAlice (Italian (Italy)) it_IT   # a\n")
    found = parse_voices(listing, {"en": ["Samantha"], "de": ["Anna"], "it": ["Alice"]})
    assert [names[0] for names in found.values()] == ["Reed (English (US))", "Reed (German (Germany))", "Reed (Italian (Italy))"]


def test_training_keeps_technical_questions_only():
    from secondchair.simtest import technical_only
    items = [
        {"id": "a", "kind": "definition", "topic": "kubernetes"},
        {"id": "b", "kind": "behavioural", "topic": "conflict"},
        {"id": "c", "kind": "follow-up", "topic": "conflict", "follows": "b"},
        {"id": "d", "kind": "follow-up", "topic": "kubernetes", "follows": "c"},
        {"id": "e", "kind": "logistics", "topic": "salary"},
        {"id": "f", "kind": "scenario", "topic": "storage", "needs_experience": True},
        {"id": "g", "topic": "behavioral"},
        {"id": "h", "topic": "aws"},
    ]
    assert [i["id"] for i in technical_only(items)] == ["a", "h"]


def test_novelty_voices_are_never_used():
    from secondchair.simtest import parse_voices
    listing = ("Anna (German (Germany)) de_DE    # Hallo!\nBad News                en_US    # The sky is falling\n"
               "Bells                   en_US    # Do you hear\nSamantha                en_US    # Hello\n"
               "Alice (Italian (Italy)) it_IT    # Ciao!\nBubbles                 en_US    # Hi\n")
    voices = parse_voices(listing, {"en": ["Samantha"], "de": ["Anna"], "it": ["Alice"]})
    assert voices == {"en": ["Samantha"], "de": ["Anna (German (Germany))"], "it": ["Alice (Italian (Italy))"]}


def test_calibration_groups_questions_by_confidence_band_and_counts_the_wrong_ones():
    rows = [{"lang": "de", "heard": "x", "confidence": 0.5, "wer": 0.6}, {"lang": "de", "heard": "x", "confidence": 0.52, "wer": 0.0},
            {"lang": "de", "heard": "x", "confidence": 0.9, "wer": 0.0}, {"lang": "en", "heard": "x", "confidence": 0.9, "wer": 0.1},
            {"lang": "en", "heard": None, "confidence": 0.9, "wer": None}, {"lang": "en", "heard": "x", "confidence": None, "wer": 0.0}]
    text = calibration(rows)
    assert "| de | 0.40-0.55 | 2 | 30% | 1 |" in text
    assert "| de | 0.85-1.00 | 1 | 0% | 0 |" in text
    assert "| en | 0.85-1.00 | 1 | 10% | 0 |" in text       # the unheard row and the row without a confidence are skipped
    assert text.count("| en |") == 1


def test_the_report_adds_the_calibration_only_when_confidences_exist():
    rows = [{**row("en", "x", id="a"), "confidence": 0.8}]
    assert "Confidence against recognition" in report(summarize(rows), rows, "b")
    rows[0].pop("confidence")
    assert "Confidence against recognition" not in report(summarize(rows), rows, "b")
