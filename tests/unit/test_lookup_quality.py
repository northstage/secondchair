"""Quality floor for the knowledge-base lookup, measured on kb/eval/lookup_eval.jsonl.

The numbers below are the ones recorded in kb/eval/RESULTS.md after tuning (all splits). Each test asserts the
achieved value minus a small margin, so an accidental regression in kb/query.py or kb/build_index.py fails here
while noise from re-tuning does not. Raise the floors when the numbers improve; never lower them to pass.

Skips when the index cannot be built (see secondchair/answer/kbindex.py ensure_index).
"""
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

KB = ROOT / "kb"
MARGIN = 2.0  # percentage points

# Achieved on the whole evaluation set (kb/eval/RESULTS.md, 'after').
EN_TOP3 = 79.0
DE_TOP3 = 40.0
IT_TOP3 = 36.7
PREPARED_PRECISION = 95.6
PREPARED_RECALL = 16.5


@pytest.fixture(scope="module")
def report():
    from secondchair.answer.kbindex import DEFAULT_DB, ensure_index

    try:
        db_path = ensure_index(DEFAULT_DB)
    except Exception as exc:  # the index is generated; without it there is nothing to measure
        pytest.skip(f"knowledge-base index cannot be built: {exc}")
    spec = importlib.util.spec_from_file_location("kb_run_eval", KB / "eval" / "run_eval.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    result, _ = module.run(KB / "query.py", db_path, language_aware=True, split="all")
    return result


def test_eval_set_is_present_and_covers_three_languages():
    rows = [line for line in (KB / "eval" / "lookup_eval.jsonl").read_text(encoding="utf-8").splitlines() if line]
    assert len(rows) >= 600
    languages = {json.loads(row)["language"] for row in rows}
    assert {"en", "de", "it"} <= languages


def test_english_top3_within_margin(report):
    assert report["en"]["top3"] >= EN_TOP3 - MARGIN


def test_german_top3_within_margin(report):
    assert report["de"]["top3"] >= DE_TOP3 - MARGIN


def test_italian_top3_within_margin(report):
    assert report["it"]["top3"] >= IT_TOP3 - MARGIN


def test_prepared_precision_within_margin(report):
    assert report["all"]["prep_precision"] >= PREPARED_PRECISION - MARGIN


def test_prepared_recall_within_margin(report):
    assert report["all"]["prep_recall"] >= PREPARED_RECALL - MARGIN


def test_no_off_topic_question_is_answered_prepared(report):
    assert report["all"]["false_prepared"] == 0.0
