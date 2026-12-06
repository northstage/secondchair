"""Real Anthropic API, small and capped. Runs only on manual dispatch (needs a key, costs a little).

Writes reports/live-latency.json: time to the first event and to the headline per model, so the
model choice rests on numbers. The key comes from the environment (see secondchair/credentials.py)."""
import json
import os
import time
from pathlib import Path

import pytest

from secondchair.answer.cost import SPEND_ENV, CostMeter, spend_allowed
from secondchair.answer.provider import AnthropicProvider
from secondchair.credentials import resolve_api_key

pytestmark = pytest.mark.live

MODELS = os.environ.get("SECONDCHAIR_LIVE_MODELS", "claude-haiku-5-5,claude-sonnet-5-5").split(",")
QUESTIONS = [
    ("en", "How would you debug intermittent packet loss between two pods on different nodes?"),
    ("de", "Wie würden Sie einen hängenden NFS-Mount auf einem Produktionsserver untersuchen?"),
]
REPORT = Path("reports/live-latency.json")


@pytest.mark.parametrize("model", MODELS)
async def test_live_answer_streams_headline_first(model):
    if not spend_allowed():
        pytest.skip(f"spending is not allowed ({SPEND_ENV} is not 1)")
    if resolve_api_key().value is None:
        pytest.skip("no API key configured")
    cost = CostMeter(cap_usd=float(os.environ.get("SECONDCHAIR_COST_CAP_USD", "0.25")))
    provider = AnthropicProvider(model=model, cost=cost)
    rows = []
    for language, question in QUESTIONS:
        t0 = time.monotonic()
        first = headline = usage = None
        before = cost.total_usd
        kinds = []
        async for event in provider.stream(question, language, []):
            if first is None:
                first = round((time.monotonic() - t0) * 1000)
            if event.kind == "error":
                pytest.fail(f"{model}: {event.value}")
            kinds.append(event.kind)
            if event.kind == "done":
                usage = event.value.get("usage")
            if event.kind == "headline" and headline is None:
                headline = round((time.monotonic() - t0) * 1000)
        assert kinds[0] == "headline" and kinds[-1] == "done", kinds
        rows.append({"model": model, "language": language, "first_event_ms": first,
                     "headline_ms": headline, "total_ms": round((time.monotonic() - t0) * 1000),
                     "usage": usage, "cost_usd": round(cost.total_usd - before, 6)})
    REPORT.parent.mkdir(exist_ok=True)
    existing = json.loads(REPORT.read_text()) if REPORT.exists() else []
    REPORT.write_text(json.dumps(existing + rows, indent=2))
    assert cost.calls == len(QUESTIONS)
