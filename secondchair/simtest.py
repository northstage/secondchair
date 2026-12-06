"""Scoring for the simulation runs: did the app hear the spoken question, how fast did it answer. Pure functions.

`scripts/overnight.py` speaks questions on a Mac, reads the answer log and uses these to score every row and to write
the morning report. Nothing here touches the network, the audio or the model.
"""
from __future__ import annotations

import re
import statistics
from typing import Any, Iterable

STAGES = ("stt_done", "headline_shown", "answer_done")


NON_TECHNICAL_KINDS = frozenset({"behavioural", "behavioral", "logistics"})
NON_TECHNICAL_TOPICS = frozenset("""behavioral motivation salary background role-fit work-permit hiring-route remote-work languages
process self-description teamwork day-to-day next-role learning conditions sourcing retention travel questions next-step
onboarding closing contact introduction communication conflict availability""".split())


def technical_only(items: list[dict]) -> list[dict]:
    """Training asks technical questions only: the candidate answers personal and logistics questions on a live call.
    A question marked as needing personal experience goes too, and so does a follow-up whose parent was dropped."""
    def personal(item: dict) -> bool:
        return (item.get("kind") in NON_TECHNICAL_KINDS or item.get("topic") in NON_TECHNICAL_TOPICS
                or bool(item.get("needs_experience")))

    dropped = {item["id"] for item in items if personal(item)}
    changed = True
    while changed:                                  # a follow-up of a follow-up of a dropped question
        changed = False
        for item in items:
            if item["id"] not in dropped and item.get("follows") in dropped:
                dropped.add(item["id"])
                changed = True
    return [item for item in items if item["id"] not in dropped]


def normalize(text: str) -> list[str]:
    """Lowercase words without punctuation: what speech recognition is judged on."""
    return re.findall(r"[\w+#]+", text.lower().replace("-", " "))


def wer(spoken: str, heard: str) -> float:
    """Word error rate of the heard text against the spoken one (0 is perfect, can exceed 1)."""
    ref, hyp = normalize(spoken), normalize(heard)
    if not ref:
        return 0.0 if not hyp else 1.0
    prev = list(range(len(hyp) + 1))
    for i, word in enumerate(ref, 1):
        cur = [i]
        for j, other in enumerate(hyp, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (word != other)))
        prev = cur
    return prev[-1] / len(ref)


def keyword_hits(keywords: Iterable[str], heard: str, spoken: str) -> float | None:
    """Share of the technical terms that were said in the question and survived recognition. A wrong key word sends the
    answer to the wrong topic. Keywords the question never contains (they belong to the answer) do not count; None
    when the question holds no term at all."""
    said = " ".join(normalize(spoken))
    words = " ".join(normalize(heard))
    terms = [" ".join(normalize(k)) for k in keywords if normalize(k)]
    terms = [term for term in terms if term in said]
    return sum(1 for term in terms if term in words) / len(terms) if terms else None


# macOS novelty and effect voices: nobody (and no speech model) can transcribe them, so a run with them measures the voice.
NOVELTY_VOICES = frozenset("""Albert Bad Bahh Bells Boing Bubbles Cellos Good Jester Organ Superstar Trinoids Whisper Wobble Zarvox
Hysterical Deranged Pipe""".split())


def parse_voices(listing: str, preferred: dict[str, list[str]]) -> dict[str, list[str]]:
    """Voices per language from `say -v ?`. Names like "Anna (German (Germany))" have one space before the locale."""
    found: dict[str, list[str]] = {lang: [] for lang in preferred}
    for line in listing.splitlines():
        match = re.match(r"^(.+?)\s+([a-z]{2})_[A-Z]{2}\b", line)
        if match and match.group(2) in found and match.group(1).split()[0] not in NOVELTY_VOICES:
            found[match.group(2)].append(match.group(1).strip())
    first = lambda name: name.split(" (")[0]
    everywhere = set.intersection(*(set(first(n) for n in names) for names in found.values())) if found else set()
    # the same speaker in every language first, so a language never sounds like a different test; then the preferred ones
    return {lang: sorted(set(names), key=lambda n: (first(n) not in everywhere, first(n) not in preferred[lang], n))
            for lang, names in found.items()}


def percentile(values: list[float], share: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


def _median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def summarize(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per language ("all" too): how many were heard, recognition accuracy, KB hits and the speed of the answer.

    A row is {lang, heard (None when no answer came), wer, key_hits, source, kb_hit, timings, grade}."""
    out: dict[str, dict[str, Any]] = {}
    for lang in sorted({r["lang"] for r in rows}) + ["all"]:
        mine = [r for r in rows if lang == "all" or r["lang"] == lang]
        heard = [r for r in mine if r.get("heard")]
        times = {s: [r["timings"][s] for r in heard if r.get("timings", {}).get(s)] for s in STAGES}
        grades = [r["grade"]["score"] for r in heard if r.get("grade") and r["grade"].get("score")]
        out[lang] = {
            "asked": len(mine),
            "heard": len(heard),
            "heard_rate": len(heard) / len(mine) if mine else 0.0,
            "wer_median": _median([r["wer"] for r in heard]),
            "wer_p90": percentile([r["wer"] for r in heard], 0.9),
            "key_hits": statistics.mean(hits) if (hits := [r["key_hits"] for r in heard if r["key_hits"] is not None]) else None,
            "kb_hit_rate": sum(1 for r in heard if r.get("kb_hit")) / len(heard) if heard else None,
            "live_share": sum(1 for r in heard if r.get("source") == "live") / len(heard) if heard else None,
            **{f"{s}_median": _median(times[s]) for s in STAGES},
            **{f"{s}_p90": percentile(times[s], 0.9) for s in STAGES},
            "grade_mean": statistics.mean(grades) if grades else None,
        }
    return out


def history_line(summary: dict[str, dict[str, Any]], build: str, day: str, note: str = "") -> dict[str, Any]:
    """One line of the learning history: the numbers of one run, the build that produced them and what was changed."""
    keep = ("asked", "heard_rate", "wer_median", "key_hits", "kb_hit_rate", "headline_shown_median", "answer_done_median", "grade_mean")
    return {"day": day, "build": build, "note": note, "all": {k: summary["all"][k] for k in keep},
            "by_language": {lang: {k: s[k] for k in keep} for lang, s in summary.items() if lang != "all"}}


def trend(history: list[dict[str, Any]]) -> str:
    """How the system improves over time: one row per run, oldest first, with what changed in between."""
    lines = ["| day | build | asked | heard | WER | key terms | KB hit | headline | done | grade | change |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for h in history:
        a = h["all"]
        lines.append(f"| {h['day']} | {h['build']} | {a['asked']} | {_fmt(a['heard_rate'], '%')} | {_fmt(a['wer_median'], '%')} | "
                     f"{_fmt(a['key_hits'], '%')} | {_fmt(a['kb_hit_rate'], '%')} | {_fmt(a['headline_shown_median'], 'ms')} | "
                     f"{_fmt(a['answer_done_median'], 'ms')} | {_fmt(a['grade_mean'])} | {h.get('note') or ''} |")
    return "\n".join(lines) + "\n"


def _fmt(value: Any, unit: str = "") -> str:
    if value is None:
        return "-"
    if unit == "%":
        return f"{value * 100:.0f}%"
    if unit == "ms":
        return f"{value / 1000:.1f}s"
    return f"{value:.2f}"


CONFIDENCE_BANDS = ((0.0, 0.4), (0.4, 0.55), (0.55, 0.7), (0.7, 0.85), (0.85, 1.01))


def calibration(rows: list[dict[str, Any]]) -> str:
    """Does the speech model's confidence tell a misheard question from a right one? Per language and confidence band:
    how many questions, their median WER and how many were wrong (WER over 25%). Rows without a confidence are skipped."""
    lines = ["| lang | confidence | n | WER med | wrong (WER>25%) |", "|---|---|---|---|---|"]
    scored = [r for r in rows if r.get("heard") and r.get("confidence") is not None and r.get("wer") is not None]
    for lang in sorted({r["lang"] for r in scored}):
        for low, high in CONFIDENCE_BANDS:
            part = [r for r in scored if r["lang"] == lang and low <= r["confidence"] < high]
            if part:
                wrong = sum(r["wer"] > 0.25 for r in part)
                lines.append(f"| {lang} | {low:.2f}-{min(high, 1):.2f} | {len(part)} | "
                             f"{_fmt(_median([r['wer'] for r in part]), '%')} | {wrong} |")
    return "\n".join(lines) + "\n"


def report(summary: dict[str, dict[str, Any]], rows: list[dict[str, Any]], build: str,
           previous: dict[str, dict[str, Any]] | None = None) -> str:
    """The morning report: one table per build, the weakest rows by id (never the question text), and the change."""
    lines = [f"# Simulation run, build {build}", "",
             "| lang | asked | heard | WER med | WER p90 | key terms | KB hit | headline med | headline p90 | done med | done p90 | grade |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for lang, s in summary.items():
        lines.append(f"| {lang} | {s['asked']} | {_fmt(s['heard_rate'], '%')} | {_fmt(s['wer_median'], '%')} | {_fmt(s['wer_p90'], '%')} | "
                     f"{_fmt(s['key_hits'], '%')} | {_fmt(s['kb_hit_rate'], '%')} | {_fmt(s['headline_shown_median'], 'ms')} | "
                     f"{_fmt(s['headline_shown_p90'], 'ms')} | {_fmt(s['answer_done_median'], 'ms')} | {_fmt(s['answer_done_p90'], 'ms')} | "
                     f"{_fmt(s['grade_mean'])} |")
    missed = [r["id"] for r in rows if not r.get("heard")]
    worst = sorted((r for r in rows if r.get("heard")), key=lambda r: r["wer"], reverse=True)[:5]
    slow = sorted((r for r in rows if r.get("timings", {}).get("answer_done")), key=lambda r: r["timings"]["answer_done"], reverse=True)[:5]
    lines += ["", f"No answer (not heard, or not taken as a question): {', '.join(missed) or 'none'}",
              "", "Worst recognition: " + ", ".join(f"{r['id']} ({r['lang']}, {r['wer'] * 100:.0f}%)" for r in worst),
              "", "Slowest answers: " + ", ".join(f"{r['id']} ({r['lang']}, {r['timings']['answer_done'] / 1000:.1f}s)" for r in slow)]
    if any(r.get("confidence") is not None for r in rows):
        lines += ["", "Confidence against recognition:", calibration(rows).rstrip()]
    if previous:
        a, b = previous.get("all", {}), summary.get("all", {})
        lines += ["", "Against the previous run (all languages): " + ", ".join(
            f"{name} {_fmt(a.get(key), unit)} -> {_fmt(b.get(key), unit)}" for name, key, unit in
            (("heard", "heard_rate", "%"), ("WER", "wer_median", "%"), ("headline", "headline_shown_median", "ms"),
             ("done", "answer_done_median", "ms")))]
    return "\n".join(lines) + "\n"
