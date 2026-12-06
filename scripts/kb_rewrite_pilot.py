"""Rewrite KB entries into the spoken style and check that no fact was lost. Costs real money (capped).

    python scripts/kb_rewrite_pilot.py          # pilot: SECONDCHAIR_PILOT_N entries (20), writes reports/kb-rewrite-pilot.json only
    python scripts/kb_rewrite_pilot.py apply    # every entry; writes the rewritten ones back into kb/entries

Each rewrite is checked programmatically (budgets, no trailing ellipsis, every number, flag and CamelCase term of the
original still present) and retried once with the problems named. An entry that still fails keeps its original text.
The judge model grades a sample (SECONDCHAIR_JUDGE_EVERY, default 1 in the pilot and 1 in 10 when applying).
Env: SECONDCHAIR_REWRITE_MODEL, SECONDCHAIR_JUDGE_MODEL, SECONDCHAIR_COST_CAP_USD (0.6 pilot, 12 apply), SECONDCHAIR_CONCURRENCY (6).
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from anthropic import APIError, AsyncAnthropic  # noqa: E402

from secondchair.answer.budget import limits, word_count  # noqa: E402
from secondchair.answer.cost import SPEND_MESSAGE, CostMeter, spend_allowed  # noqa: E402
from secondchair.answer.provider import thinking_params  # noqa: E402
from secondchair.credentials import resolve_api_key  # noqa: E402

APPLY = "apply" in sys.argv[1:]
COUNT = int(os.environ.get("SECONDCHAIR_PILOT_N", "20"))
CONCURRENCY = int(os.environ.get("SECONDCHAIR_CONCURRENCY", "6"))
JUDGE_EVERY = int(os.environ.get("SECONDCHAIR_JUDGE_EVERY", "10" if APPLY else "1"))
REWRITER = os.environ.get("SECONDCHAIR_REWRITE_MODEL", "claude-sonnet-5-5")
JUDGE = os.environ.get("SECONDCHAIR_JUDGE_MODEL", "claude-sonnet-5-5")
CAP = float(os.environ.get("SECONDCHAIR_COST_CAP_USD", "12" if APPLY else "0.6"))
REPORT = ROOT / "reports" / "kb-rewrite-pilot.json"
FIELDS = ("headline", "bullets", "approach", "detail")

REWRITE_PROMPT = """You rewrite interview answers so a candidate can say them aloud. The facts stay exactly the same: add no claim, drop no key fact, change no number, flag or command.

Style: an experienced engineer talking in an interview. First person ("I'd start by...", "In practice I..."), complete spoken sentences only, no labels like "Check:", no fragments, no markdown.

Return one JSON object with exactly the keys headline, bullets, approach, detail:
- headline: one sentence, at most {headline} words.
- bullets: the same number of items as the input (at most {bullets}), each one complete sentence of at most {bullet} words.
- approach: the same number of steps as the input (at most {approach}), each a short complete sentence of at most {approach_step} words.
- detail: a short spoken paragraph, at most {detail} words.
Every sentence must be complete and inside its limit: rephrase shorter rather than trail off. Keep technical terms in English. Nothing but the JSON object."""

JUDGE_PROMPT = """You compare an interview answer before and after a rewrite into spoken style.
Score 1-5: fidelity (5 = every fact, number and command preserved, nothing added; 1 = facts changed or invented), spoken (5 = reads like a person speaking, complete sentences, no labels).
Reply with only a JSON object: {"fidelity": n, "spoken": n, "note": "<=20 words"}"""


def load_entries() -> list[dict]:
    entries = []
    for path in sorted((ROOT / "kb" / "entries").glob("*.jsonl")):
        for line in path.read_text().splitlines():
            if line.strip():
                entries.append(json.loads(line))
    return [e for e in entries if e.get("question") and e.get("headline") and e.get("bullets")
            and e.get("approach") and e.get("detail") and not e.get("needs_experience") and e.get("language", "en") == "en"]


def as_json(text: str) -> dict:
    if "{" not in text:
        raise RuntimeError(f"no JSON in reply: {text[:120]!r}")
    return json.loads(text[text.index("{"): text.rindex("}") + 1])


async def ask(client: AsyncAnthropic, cost: CostMeter, model: str, system: str, user: str, tokens: int) -> dict:
    message = await client.messages.create(model=model, max_tokens=tokens, system=system,
                                           messages=[{"role": "user", "content": user}],
                                           extra_body=thinking_params(model))
    cost.add(model, message.usage.input_tokens or 0, message.usage.output_tokens or 0, 0, 0)
    return as_json("".join(b.text for b in message.content if b.type == "text"))


_TERM = re.compile(r"(?<![\w-])--?[a-z][\w-]+|\b[a-z]+[A-Z]\w*|\b\d[\w.]*|\b[A-Z]{2,}\w*")


def flat(fields: dict) -> str:
    return " ".join([fields["headline"], *fields["bullets"], *fields["approach"], fields["detail"]])


def lost_terms(before: dict, after: dict) -> list[str]:
    """Numbers, flags, CamelCase and acronyms of the original that the rewrite no longer contains."""
    new = flat(after).lower()
    return sorted({t for t in _TERM.findall(re.sub(r"\*\*", "", flat(before))) if t.lower() not in new})


def over_budget(after: dict) -> list[str]:
    lim = limits("en")
    problems = []
    if word_count(after["headline"]) > lim["headline"]:
        problems.append("headline")
    if len(after["bullets"]) > lim["bullets"] or any(word_count(b) > lim["bullet"] for b in after["bullets"]):
        problems.append("bullets")
    if len(after["approach"]) > lim["approach"] or any(word_count(a) > lim["approach_step"] for a in after["approach"]):
        problems.append("approach")
    if word_count(after["detail"]) > lim["detail"]:
        problems.append("detail")
    if any(str(x).rstrip().endswith("…") for x in [after["headline"], after["detail"], *after["bullets"], *after["approach"]]):
        problems.append("trailing-ellipsis")
    return problems


async def rewrite(client, cost, system, entry) -> tuple[dict | None, list[str], list[str]]:
    before = {k: entry[k] for k in FIELDS}
    user = json.dumps({"question": entry["question"], **before}, ensure_ascii=False)
    after, problems, lost = None, [], []
    for attempt in range(2):
        prompt = user if attempt == 0 else (user + "\n\nYour previous rewrite had problems: over the word limit in "
                                            f"{problems}; missing terms {lost}. Fix them, keep every term.")
        try:
            raw = await ask(client, cost, REWRITER, system, prompt, 1200)
            after = {k: raw[k] for k in FIELDS}
        except (RuntimeError, KeyError, ValueError) as exc:
            problems, lost = [f"unusable reply ({type(exc).__name__})"], []
            after = None
            continue
        problems, lost = over_budget(after), lost_terms(before, after)
        if not problems and not lost:
            break
    return after, problems, lost


def store(entries_by_file: dict[Path, list[dict]]) -> None:
    for path, rows in entries_by_file.items():
        path.write_text("".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows))


async def main() -> int:
    if not spend_allowed():
        print(SPEND_MESSAGE, file=sys.stderr)
        return 2
    client = AsyncAnthropic(api_key=resolve_api_key().value, max_retries=6)
    cost = CostMeter(cap_usd=CAP)
    lim = limits("en")
    system = REWRITE_PROMPT.format(headline=lim["headline"], bullets=lim["bullets"], bullet=lim["bullet"],
                                   approach=lim["approach"], approach_step=lim["approach_step"], detail=lim["detail"])
    files: dict[Path, list[dict]] = {}
    for path in sorted((ROOT / "kb" / "entries").glob("*.jsonl")):
        files[path] = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    eligible = {e["id"] for rows in files.values() for e in rows if e.get("question") and e.get("headline")
                and e.get("bullets") and e.get("approach") and e.get("detail") and not e.get("needs_experience")
                and e.get("language", "en") == "en"}
    pool = [e for rows in files.values() for e in rows if e["id"] in eligible]
    if APPLY:   # resumable: an entry whose bullets no longer start with a bold label was already rewritten
        pool = [e for e in pool if all(b.startswith("**") for b in e["bullets"])]
    if not APPLY:
        random.Random(11).shuffle(pool)
        pool = pool[:COUNT]
    gate = asyncio.Semaphore(CONCURRENCY)
    rows, done = [], 0

    async def one(index: int, entry: dict) -> None:
        nonlocal done
        async with gate:
            if cost.over_cap:
                return
            before = {k: entry[k] for k in FIELDS}
            try:
                after, problems, lost = await rewrite(client, cost, system, entry)
            except APIError as exc:   # keep the original entry; a rerun picks it up again
                after, problems, lost = None, [f"api error: {type(exc).__name__}"], []
            row = {"id": entry["id"], "question": entry["question"], "before": before, "after": after,
                   "over_budget": problems, "lost_terms": lost, "applied": False}
            if after is not None and not problems and not lost:
                row["applied"] = True
                if index % JUDGE_EVERY == 0:
                    try:
                        verdict = await ask(client, cost, JUDGE, JUDGE_PROMPT, json.dumps(
                            {"question": entry["question"], "before": before, "after": after}, ensure_ascii=False), 1500)
                        row.update(verdict)
                        if verdict["fidelity"] <= 3:
                            row["applied"] = False
                    except (RuntimeError, KeyError, ValueError):
                        pass
            if row["applied"] and APPLY:
                entry.update(after)
            rows.append(row)
            done += 1
            if done % 50 == 0:
                if APPLY:
                    store(files)   # save as we go: a crash must not lose finished entries
                print(f"{done}/{len(pool)} cost {cost.total_usd:.2f} USD", flush=True)

    await asyncio.gather(*(one(i, e) for i, e in enumerate(pool)))
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text(json.dumps({"cost_usd": round(cost.total_usd, 4), "rewriter": REWRITER, "apply": APPLY, "rows": rows},
                                 indent=2, ensure_ascii=False))
    if APPLY:
        store(files)
    judged = [r for r in rows if "fidelity" in r]
    print(f"entries {len(rows)} applied {sum(r['applied'] for r in rows)} kept-original {sum(not r['applied'] for r in rows)}  "
          f"lost-terms {sum(bool(r['lost_terms']) for r in rows)}  over-budget {sum(bool(r['over_budget']) for r in rows)}")
    if judged:
        print(f"judged {len(judged)}  fidelity {statistics.mean(r['fidelity'] for r in judged):.2f}  "
              f"spoken {statistics.mean(r['spoken'] for r in judged):.2f}  fidelity<=3: {sum(r['fidelity'] <= 3 for r in judged)}")
    print(f"total cost {cost.total_usd:.3f} USD")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
