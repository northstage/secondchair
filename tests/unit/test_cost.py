import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from secondchair.answer.cost import PRICES, CostMeter, ModelPrice


def test_cost_of_one_call_from_the_price_table():
    meter = CostMeter(prices={"m": ModelPrice(input=1.0, output=2.0, cache_read=0.1, cache_write=1.25)})
    cost = meter.add("m", input_tokens=1000, output_tokens=200)
    assert cost == pytest.approx((1000 * 1.0 + 200 * 2.0) / 1_000_000)
    assert meter.total_usd == pytest.approx(cost)


def test_cache_reads_and_writes_are_priced_separately():
    meter = CostMeter(prices={"m": ModelPrice(1.0, 2.0, 0.1, 1.25)})
    cost = meter.add("m", 100, 10, cache_read=5000, cache_write=2000)
    expected = (100 * 1.0 + 10 * 2.0 + 5000 * 0.1 + 2000 * 1.25) / 1_000_000
    assert cost == pytest.approx(expected)
    assert meter.cache_read_tokens == 5000
    assert meter.cache_write_tokens == 2000


def test_totals_accumulate_over_calls():
    meter = CostMeter(prices={"m": ModelPrice(1.0, 1.0, 0.0, 0.0)})
    meter.add("m", 1_000_000, 0)
    meter.add("m", 0, 1_000_000)
    assert meter.total_usd == pytest.approx(2.0)
    assert meter.calls == 2
    assert meter.input_tokens == 1_000_000
    assert meter.output_tokens == 1_000_000


def test_over_cap_once_total_reaches_cap():
    meter = CostMeter(cap_usd=0.01, prices={"m": ModelPrice(1.0, 1.0, 0.0, 0.0)})
    meter.add("m", 5000, 0)
    assert not meter.over_cap
    meter.add("m", 5000, 0)
    assert meter.over_cap


def test_no_cap_never_over():
    meter = CostMeter(prices={"m": ModelPrice(1000.0, 1000.0, 0.0, 0.0)})
    meter.add("m", 10_000_000, 10_000_000)
    assert not meter.over_cap


def test_zero_cap_is_over_before_any_call():
    assert CostMeter(cap_usd=0.0).over_cap


def test_price_overrides_replace_table_entries():
    meter = CostMeter(prices={"claude-opus-5-5": ModelPrice(10.0, 10.0, 0.0, 0.0)})
    assert meter.price_for("claude-opus-5-5").input == 10.0
    assert meter.price_for("claude-sonnet-5-5") == PRICES["claude-sonnet-5-5"]


def test_unknown_model_is_charged_at_the_most_expensive_price_and_recorded():
    meter = CostMeter()
    cost = meter.add("some-new-model", 1_000_000, 0)
    assert cost == pytest.approx(max(p.input for p in PRICES.values()))
    assert "some-new-model" in meter.unpriced


def test_negative_tokens_rejected():
    with pytest.raises(ValueError):
        CostMeter().add("claude-opus-5-5", -1, 0)
