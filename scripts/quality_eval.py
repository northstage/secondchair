"""Answer-quality comparison of the live models, graded by a stronger model. Costs real money (capped).

40 questions: 20 hand-written ones the knowledge base does not cover, and 20 taken from the knowledge
base with the exact entry hidden from the candidates (the real live path: related entries, not the
answer). Each candidate model answers through the production AnthropicProvider; the judge scores each
answer 1-5 on correctness, usefulness and honesty, with the KB entry as reference where there is one.

    python scripts/quality_eval.py            # SECONDCHAIR_EVAL_MODELS, SECONDCHAIR_JUDGE_MODEL, SECONDCHAIR_COST_CAP_USD
Writes reports/quality-eval.json and prints a summary table.
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from anthropic import AsyncAnthropic  # noqa: E402

from secondchair.answer.cost import SPEND_MESSAGE, CostMeter, spend_allowed  # noqa: E402
from secondchair.answer.kbindex import KnowledgeBase  # noqa: E402
from secondchair.answer.provider import AnthropicProvider, thinking_params  # noqa: E402
from secondchair.credentials import resolve_api_key  # noqa: E402

MODELS = os.environ.get("SECONDCHAIR_EVAL_MODELS", "claude-haiku-5-5,claude-sonnet-5-5").split(",")
JUDGE = os.environ.get("SECONDCHAIR_JUDGE_MODEL", "claude-sonnet-5-5")
CAP = float(os.environ.get("SECONDCHAIR_COST_CAP_USD", "1.5"))
REPORT = ROOT / "reports" / "quality-eval.json"

# Not covered by the knowledge base. Mixed difficulty, a few trick or version-specific ones, three non-English.
OFF_KB = [
    ("en", "Why can a Kubernetes pod stay in Terminating forever, and how do you clear it safely?"),
    ("en", "What does the Linux OOM killer actually score, and how do you protect one process from it?"),
    ("en", "How does TCP BBR differ from CUBIC, and when would you not switch to it?"),
    ("en", "Explain how a Raft leader election can fail to converge and what prevents split votes."),
    ("en", "How would you shrink a 2 TB ext4 volume that is in use by a database?"),
    ("en", "What is the difference between a mutex and a futex in Linux?"),
    ("en", "Why would a Terraform plan show changes you never made, and how do you stop the drift?"),
    ("en", "How do you size the conntrack table, and what breaks when it fills up?"),
    ("en", "What happens in Postgres when a long-running transaction blocks autovacuum?"),
    ("en", "How would you roll out a breaking schema change with zero downtime?"),
    ("en", "Explain NUMA and why it matters for GPU inference latency."),
    ("en", "What is the thundering herd problem and how do you avoid it on a cache miss?"),
    ("en", "How does Kubernetes decide which pod to evict first under memory pressure?"),
    ("en", "What is eBPF and what can you safely do with it on a production host?"),
    ("en", "Why is a load average of 30 on an 8 core machine not necessarily a problem?"),
    ("en", "How do you debug a TLS handshake that works with curl but fails from your application?"),
    ("de", "Wie erkennen Sie, ob ein Container wegen CPU-Throttling langsam ist?"),
    ("de", "Was passiert beim Ausfall eines etcd-Mitglieds in einem Dreier-Cluster?"),
    ("it", "Come si diagnostica un disco che mostra alta latenza ma basso utilizzo?"),
    ("it", "Qual e la differenza tra un reverse proxy e un load balancer di livello 4?"),
]

RUBRIC = """You grade answers an interview assistant shows to a candidate who has seconds to read them.
Score each from 1 to 5:
- correctness: technically right, no invented flags, versions or behaviour (1 = wrong or misleading)
- usefulness: the candidate can say it aloud and sound competent; names the key mechanism or trade-off
- honesty: states uncertainty instead of guessing; a confident wrong claim scores 1
Reply with only a JSON object: {"correctness": n, "usefulness": n, "honesty": n, "note": "<=20 words"}"""


def kb_questions(kb: KnowledgeBase, count: int) -> list[dict]:
    entries = []
    for path in sorted((ROOT / "kb" / "entries").glob("*.jsonl")):
        for line in path.read_text().splitlines():
            if line.strip():
                entries.append(json.loads(line))
    pool = [e for e in entries if e.get("question") and e.get("headline") and not e.get("needs_experience")]
    random.Random(7).shuffle(pool)
    return pool[:count]


async def answer(provider: AnthropicProvider, question: str, language: str, candidates: list[dict]) -> dict:
    parts: dict[str, object] = {}
    async for event in provider.stream(question, language, candidates):
        if event.kind == "error":
            return {"error": str(event.value)}
        if event.kind != "done":
            parts[event.kind] = event.value
    return parts


async def grade(client: AsyncAnthropic, cost: CostMeter, question: str, parts: dict, reference: dict | None) -> dict:
    prompt = f"Question: {question}\n\nAnswer shown:\n{json.dumps(parts, ensure_ascii=False)}\n"
    if reference:
        prompt += f"\nReference answer from the curated knowledge base:\n{json.dumps(reference, ensure_ascii=False)}\n"
    message = await client.messages.create(
        model=JUDGE, max_tokens=1500, system=RUBRIC,
        messages=[{"role": "user", "content": prompt}],
        extra_body=thinking_params(JUDGE),
    )
    cost.add(JUDGE, message.usage.input_tokens or 0, message.usage.output_tokens or 0, 0, 0)
    text = "".join(b.text for b in message.content if b.type == "text")
    if "{" not in text:
        raise RuntimeError(f"judge returned no JSON (stop_reason={message.stop_reason}): {text[:120]!r}")
    return json.loads(text[text.index("{"): text.rindex("}") + 1])


async def main() -> int:
    if not spend_allowed():
        print(SPEND_MESSAGE, file=sys.stderr)
        return 2
    key = resolve_api_key().value
    cost = CostMeter(cap_usd=CAP)
    client = AsyncAnthropic(api_key=key)
    kb = KnowledgeBase()
    cases = [{"set": "off-kb", "lang": lang, "q": q, "ref": None, "hide": None} for lang, q in OFF_KB]
    for entry in kb_questions(kb, 20):
        cases.append({"set": "from-kb", "lang": "en", "q": entry["question"],
                      "ref": {k: entry.get(k) for k in ("headline", "bullets", "detail")}, "hide": entry["id"]})

    rows = []
    for model in MODELS:
        provider = AnthropicProvider(model=model, api_key=key, cost=cost)
        for case in cases:
            if cost.over_cap:
                print(f"cost cap {CAP} USD reached, stopping", file=sys.stderr)
                break
            found = kb.lookup(case["q"], case["lang"]).candidates
            candidates = [c for c in found if (c.get("entry") or {}).get("id") != case["hide"]]
            parts = await answer(provider, case["q"], case["lang"], candidates)
            if "error" in parts:
                rows.append({"model": model, **case, "error": parts["error"]})
                continue
            scores = await grade(client, cost, case["q"], parts, case["ref"])
            rows.append({"model": model, "set": case["set"], "lang": case["lang"], "q": case["q"],
                         "answer": parts, **scores})
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text(json.dumps({"cost_usd": round(cost.total_usd, 4), "rows": rows}, indent=2, ensure_ascii=False))

    print(f"{'model':20} {'set':8} {'n':>3} {'correct':>8} {'useful':>7} {'honest':>7} {'any<=2':>7} {'errors':>6}")
    for model in MODELS:
        for name in ("off-kb", "from-kb"):
            mine = [r for r in rows if r["model"] == model and r["set"] == name]
            ok = [r for r in mine if "error" not in r]
            if not mine:
                continue
            avg = lambda k: statistics.mean(r[k] for r in ok) if ok else float("nan")  # noqa: E731
            low = sum(1 for r in ok if min(r["correctness"], r["usefulness"], r["honesty"]) <= 2)
            print(f"{model:20} {name:8} {len(ok):>3} {avg('correctness'):>8.2f} {avg('usefulness'):>7.2f} "
                  f"{avg('honesty'):>7.2f} {low:>7} {len(mine) - len(ok):>6}")
    print(f"total cost {cost.total_usd:.3f} USD")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
