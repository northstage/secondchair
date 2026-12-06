import asyncio
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from secondchair.answer.cost import CostMeter, ModelPrice
from secondchair.answer.provider import AnthropicProvider, PreparedProvider, thinking_params
from secondchair.types import AnswerEvent
from tests.fakes.anthropic_server import DEFAULT_ANSWER, FakeAnthropic

QUESTION = "How would you debug a pod stuck in Pending?"
CANDIDATES = [{"id": "k8s-pod-pending", "score": 1.0, "coverage": 1.0, "entry": {
    "id": "k8s-pod-pending", "question": "A pod stays in Pending. What do you check?",
    "headline": "Pending means unscheduled: read the FailedScheduling event.",
    "bullets": ["**Events:** FailedScheduling names the cause"], "approach": None, "detail": "x"}}]
ORDER = ["headline", "bullet", "approach", "detail", "commands", "followups", "done"]
MODEL = "claude-fake-1"


def provider(srv: FakeAnthropic, **kwargs) -> AnthropicProvider:
    kwargs.setdefault("retries", 0)
    return AnthropicProvider(MODEL, api_key="test-key", base_url=srv.base_url, **kwargs)


async def collect(prov, language="en"):
    return [event async for event in prov.stream(QUESTION, language, CANDIDATES)]


async def test_headline_first_and_full_event_order():
    async with FakeAnthropic(chunk_size=40) as srv:
        events = await collect(provider(srv))
    assert [e.kind for e in events] == ORDER
    assert events[0].value == DEFAULT_ANSWER["headline"]
    assert events[1].value == DEFAULT_ANSWER["bullets"]
    assert events[-1].value["usage"]["input_tokens"] == 1000


async def test_headline_arrives_well_before_the_stream_ends():
    async with FakeAnthropic(chunk_size=60, delay_ms=150) as srv:
        prov = provider(srv)
        seen: dict[str, float] = {}
        start = time.perf_counter()
        async for event in prov.stream(QUESTION, "en", CANDIDATES):
            seen.setdefault(event.kind, time.perf_counter() - start)
    assert seen["headline"] < 1.0
    assert seen["headline"] < seen["done"] - 0.5


async def test_server_error_yields_error_event_then_next_call_works():
    async with FakeAnthropic(chunk_size=40) as srv:
        prov = provider(srv, retries=1)
        srv.failure = "500"
        first = await collect(prov)
        assert [e.kind for e in first] == ["error"]
        assert "500" in first[0].value or "InternalServerError" in first[0].value
        assert len(srv.requests) == 2  # the one retry before any event is allowed

        srv.failure = None
        second = await collect(prov)
        assert [e.kind for e in second] == ORDER
        assert len(srv.requests) == 3


async def test_midstream_drop_yields_error_and_no_done():
    async with FakeAnthropic(chunk_size=40, failure="drop_midstream") as srv:
        events = await collect(provider(srv))
    kinds = [e.kind for e in events]
    assert kinds[-1] == "error"
    assert "done" not in kinds


async def test_cancel_mid_stream_closes_quickly():
    async with FakeAnthropic(chunk_size=20, delay_ms=150) as srv:
        prov = provider(srv)
        got_headline = asyncio.Event()

        async def consume():
            async for event in prov.stream(QUESTION, "en", CANDIDATES):
                if event.kind == "headline":
                    got_headline.set()

        task = asyncio.create_task(consume())
        await asyncio.wait_for(got_headline.wait(), 5)
        cancelled_at = time.perf_counter()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert task.cancelled()
        assert time.perf_counter() - cancelled_at < 1.0


async def test_cost_meter_updated_from_usage():
    usage = {"input_tokens": 1000, "output_tokens": 200, "cache_read_input_tokens": 0,
             "cache_creation_input_tokens": 0}
    meter = CostMeter(cap_usd=1.0, prices={MODEL: ModelPrice(1.0, 2.0, 0.1, 1.25)})
    async with FakeAnthropic(chunk_size=40, usage=usage) as srv:
        events = await collect(provider(srv, cost=meter))
    done = events[-1]
    assert done.kind == "done"
    assert done.value["usage"]["output_tokens"] == 200
    assert meter.calls == 1
    assert meter.total_usd == pytest.approx((1000 * 1.0 + 200 * 2.0) / 1_000_000)


async def test_over_cap_refuses_without_calling_the_api():
    meter = CostMeter(cap_usd=0.0)
    async with FakeAnthropic() as srv:
        events = await collect(provider(srv, cost=meter))
        assert len(srv.requests) == 0
    assert [e.kind for e in events] == ["error"]


async def test_request_shape_has_cached_system_block_and_question():
    async with FakeAnthropic(chunk_size=40) as srv:
        await collect(provider(srv))
        body = srv.requests[0]
    assert body["model"] == MODEL
    assert body["stream"] is True
    assert body["max_tokens"] == 900
    assert "thinking" not in body                 # unknown model family: nothing extra is sent
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "headline" in body["system"][0]["text"]
    assert QUESTION in body["messages"][0]["content"]
    assert "k8s-pod-pending" in body["messages"][0]["content"]


async def test_german_request_asks_for_german_and_english_terms():
    async with FakeAnthropic(chunk_size=40) as srv:
        await collect(provider(srv), language="de")
        system_text = srv.requests[0]["system"][0]["text"]
    assert "German" in system_text
    assert "kubectl" in system_text


async def test_prepared_provider_replays_entry_instantly():
    entry = {"id": "k8s-pod-pending", "headline": "Pending means unscheduled.",
             "bullets": ["**Events:** read FailedScheduling"], "approach": ["Check events first."],
             "detail": "Read the events.", "commands": ["kubectl get events"], "followups": []}
    events = [e async for e in PreparedProvider(entry).stream(QUESTION, "en", [])]
    assert [e.kind for e in events] == ORDER
    assert events[0] == AnswerEvent("headline", "Pending means unscheduled.")
    assert events[-1].value["model"] == "prepared"


def test_thinking_is_switched_off_in_the_way_each_family_accepts():
    assert thinking_params("claude-haiku-5-5") == {"thinking": {"type": "disabled"}}
    assert thinking_params("claude-sonnet-5-5") == {"thinking": {"type": "between_tools"}}
    opus = thinking_params("claude-opus-5-5")
    assert opus["thinking"] == {"type": "adaptive"} and opus["output_config"] == {"effort": "low"}
    assert thinking_params("claude-fake-1") == {}
