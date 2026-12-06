"""Topic hints: when the knowledge-base lookup is unsure what a question is about, offer the likely topics so the
operator can confirm one with a click. Pure functions, no I/O."""
from __future__ import annotations

import re
from typing import Any

MAX_TOPICS = 4
CLOSE_RATIO = 0.6        # a candidate this close to the best score counts as a rival
NO_MATCH = 0.2           # the best candidate explains under a fifth of the question: the KB does not know it
LOW_COVERAGE = 0.4       # the best candidate explains less than this share of the question words
_TOPIC = re.compile(r"^[\w .+#/\-]{1,40}$")


def _topic(candidate: dict[str, Any]) -> str:
    return str((candidate.get("entry") or {}).get("topic") or "").strip()


def suggest(candidates: list[dict[str, Any]]) -> list[str]:
    """Topics to offer, best first, or [] when the lookup is sure enough that buttons would only be noise.

    Unsure means two different topics among the close candidates (for example SSH and Kubernetes both match),
    or a best candidate that covers little of the question."""
    if not candidates:
        return []
    best = candidates[0]
    if float(best.get("coverage", 1.0)) < NO_MATCH:
        return []            # a literature question must not offer "terraform", nor a Python GC question "kubernetes": the buttons would steer the answer off topic
    rivals = {_topic(c) for c in candidates if float(c.get("score", 0)) >= CLOSE_RATIO * float(best.get("score", 0))}
    rivals.discard("")
    if len(rivals) < 2 and float(best.get("coverage", 1.0)) >= LOW_COVERAGE:
        return []
    topics: list[str] = []
    for candidate in candidates:
        topic = _topic(candidate)
        if topic and topic not in topics:
            topics.append(topic)
    return topics[:MAX_TOPICS]


def clean_topic(raw: str) -> str:
    """Validate a topic chosen by the operator (a suggested one or typed text). Raises ValueError when unusable."""
    topic = " ".join(str(raw or "").split())
    if not _TOPIC.match(topic):
        raise ValueError("topic must be 1 to 40 letters, digits or simple punctuation")
    return topic
