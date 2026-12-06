"""Practice questions from the "Likely questions" of a pipeline call (for a user with a pipeline system; nothing here runs without a pipeline).

The questions and the enrichment stay on the Mac. The enrichment (language, kind, key terms, expected points) is one
`claude -p` call per interview on the subscription, never the API key. The result has the shape of
tests/overnight/questions.json, so `scripts/overnight.py run --questions <file>` trains on it; `technical_only`
still drops personal questions, because the candidate answers those on the call."""
from __future__ import annotations

import json
import re
from typing import Any

PROMPT = """You prepare practice questions for a job interview. Below is a numbered list of questions the interviewer is
likely to ask; many are only topics. For each one answer with an object in a JSON array, in the same order, with these keys:
"question" (what the interviewer would say aloud: one complete spoken question in the same language, at most 25 words;
keep the entry unchanged when it already is such a question), "lang" ("en", "de" or "it": the language of the question), "kind" ("technical", "behavioural" or "logistics"),
"topic" (one lowercase word), "keywords" (2 to 4 technical terms a good answer must contain, lowercase, empty for
non-technical), "expected_points" (2 to 4 short facts a good answer states, empty for non-technical).
Reply with the JSON array only.

{numbered}"""

KINDS = ("technical", "behavioural", "logistics")
LANGS = ("en", "de", "it")


def prompt_for(questions: list[str]) -> str:
    return PROMPT.format(numbered="\n".join(f"{n}. {q}" for n, q in enumerate(questions, 1)))


def parse_enrichment(text: str, count: int) -> list[dict[str, Any]]:
    """The model's JSON array, one object per question; anything missing or malformed becomes an empty object."""
    match = re.search(r"\[.*\]", text, re.S)
    try:
        rows = json.loads(match.group(0)) if match else []
    except ValueError:
        rows = []
    rows = [r if isinstance(r, dict) else {} for r in rows][:count]
    return rows + [{}] * (count - len(rows))


def build_items(interview_id: str, questions: list[str], enriched: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Question-set items. A question the model could not classify is kept as technical-unknown: it is still spoken."""
    items = []
    for n, (text, extra) in enumerate(zip(questions, enriched), 1):
        kind = extra.get("kind") if extra.get("kind") in KINDS else "technical"
        lang = extra.get("lang") if extra.get("lang") in LANGS else "en"
        spoken = extra.get("question")
        spoken = spoken.strip() if isinstance(spoken, str) and 8 <= len(spoken.strip()) <= 240 else text.strip()
        items.append({"id": f"pl-{interview_id[4:12]}-{n}", "lang": lang, "text": spoken, "kind": kind,
                      "topic": str(extra.get("topic") or "interview")[:30].lower(), "spoken_as": "question",
                      "keywords": [str(k).lower() for k in (extra.get("keywords") or [])][:6],
                      "expected_points": [str(p) for p in (extra.get("expected_points") or [])][:6],
                      "interview": interview_id})
    return items
