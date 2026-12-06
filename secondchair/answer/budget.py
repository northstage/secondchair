"""Readability budget for layered answers (docs/ARCHITECTURE.md, readability budget).

Limits are word counts measured on the English text. German and Italian words are longer, so their
allowance is the English limit times the language factor, rounded down. `enforce` truncates over-budget
fields at a word boundary and never reorders anything; `violations` only reports.
"""
from __future__ import annotations

import re
from dataclasses import replace

from secondchair.types import Answer, Language

BUDGET = {
    "headline_words": 12,
    "bullets_max": 3,
    "bullet_words": 12,
    "approach_max": 5,
    "approach_step_words": 14,
    "detail_words": 60,
    "language_factor": {"en": 1.0, "de": 1.3, "it": 1.3},
}

ELLIPSIS = "…"
_MARKER = re.compile(r"\*\*")


def word_count(text: str) -> int:
    """Words in the text; a bold marker (**) is not a word."""
    return len(_MARKER.sub("", text).split())


def allowance(words: int, language: Language) -> int:
    """The word limit for this language (German and Italian get the longer allowance)."""
    return int(words * BUDGET["language_factor"].get(language, 1.0))


def limits(language: Language) -> dict[str, int]:
    """Every limit the answer schema carries, already scaled for the language."""
    return {
        "headline": allowance(BUDGET["headline_words"], language),
        "bullets": BUDGET["bullets_max"],
        "bullet": allowance(BUDGET["bullet_words"], language),
        "approach": BUDGET["approach_max"],
        "approach_step": allowance(BUDGET["approach_step_words"], language),
        "detail": allowance(BUDGET["detail_words"], language),
    }


def truncate_words(text: str, limit: int) -> str:
    """Keep the first `limit` words and end with an ellipsis. Closes a bold span cut in half."""
    if word_count(text) <= limit:
        return text
    kept: list[str] = []
    used = 0
    for token in text.split():
        if not _MARKER.sub("", token):  # a bare ** marker costs no word
            kept.append(token)
            continue
        if used == limit:
            break
        kept.append(token)
        used += 1
    out = " ".join(kept)
    if out.count("**") % 2:
        out += "**"
    return out + ELLIPSIS


def enforce(answer: Answer, language: Language) -> Answer:
    """Return a copy with every over-budget field truncated. Extra bullets and approach steps are dropped
    from the end; the order of what remains is unchanged."""
    lim = limits(language)
    return replace(
        answer,
        headline=truncate_words(answer.headline, lim["headline"]),
        bullets=[truncate_words(b, lim["bullet"]) for b in answer.bullets[: lim["bullets"]]],
        approach=[truncate_words(s, lim["approach_step"]) for s in answer.approach[: lim["approach"]]],
        detail=truncate_words(answer.detail, lim["detail"]),
    )


def violations(answer: Answer, language: Language) -> list[str]:
    """Human-readable budget problems in the answer; empty when it fits."""
    lim = limits(language)
    problems: list[str] = []
    n = word_count(answer.headline)
    if n > lim["headline"]:
        problems.append(f"headline: {n} words, limit {lim['headline']}")
    if len(answer.bullets) > lim["bullets"]:
        problems.append(f"bullets: {len(answer.bullets)} items, limit {lim['bullets']}")
    for i, bullet in enumerate(answer.bullets, 1):
        n = word_count(bullet)
        if n > lim["bullet"]:
            problems.append(f"bullet {i}: {n} words, limit {lim['bullet']}")
    if len(answer.approach) > lim["approach"]:
        problems.append(f"approach: {len(answer.approach)} steps, limit {lim['approach']}")
    for i, step in enumerate(answer.approach, 1):
        n = word_count(step)
        if n > lim["approach_step"]:
            problems.append(f"approach step {i}: {n} words, limit {lim['approach_step']}")
    n = word_count(answer.detail)
    if n > lim["detail"]:
        problems.append(f"detail: {n} words, limit {lim['detail']}")
    return problems
