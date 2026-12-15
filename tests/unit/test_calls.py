"""Upcoming-calls list: the vocabulary of the call that is on now reaches the speech model."""
from datetime import datetime

from secondchair.server import vocab_for_now

CALLS = [
    {"id": "a", "title": "Call A", "start": "2026-10-27T10:30:00", "vocabulary": ["Hetzner", "Elasticsearch"]},
    {"id": "b", "title": "Call B", "start": "2026-10-27T15:00:00", "vocabulary": ["Kubernetes"]},
    {"id": "c", "title": "No terms", "start": "2026-10-27T18:00:00"},
]


def test_vocabulary_of_the_call_that_is_on_now():
    assert vocab_for_now(CALLS, datetime(2026, 10, 27, 10, 40)) == "Hetzner, Elasticsearch"
    assert vocab_for_now(CALLS, datetime(2026, 10, 27, 10, 20)) == "Hetzner, Elasticsearch"    # 15 minutes early counts
    assert vocab_for_now(CALLS, datetime(2026, 10, 27, 14, 50)) == "Kubernetes"


def test_no_vocabulary_outside_any_call_or_without_terms():
    assert vocab_for_now(CALLS, datetime(2026, 10, 27, 12, 30)) is None
    assert vocab_for_now(CALLS, datetime(2026, 10, 27, 18, 5)) is None
    assert vocab_for_now([], datetime(2026, 10, 27, 12, 30)) is None


def test_same_meeting_listed_twice_merges_its_terms():
    link = "https://meet.example.com/abc"
    calls = [
        {"id": "int_1", "title": "Interview", "start": "2026-10-27T10:30:00", "url": link, "vocabulary": ["Acme", "Jane Doe"]},
        {"id": "sc-1", "title": "By hand", "start": "2026-10-27T10:30:00", "url": link, "vocabulary": ["acme", "Slurm", "InfiniBand"]},
        {"id": "other", "title": "Other call", "start": "2026-10-27T10:30:00", "url": "https://meet.example.com/zzz", "vocabulary": ["Unrelated"]},
    ]
    assert vocab_for_now(calls, datetime(2026, 10, 27, 10, 40)) == "Acme, Jane Doe, Slurm, InfiniBand"
