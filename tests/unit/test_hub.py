import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from secondchair.hub import HISTORY, Hub


def event(n: int) -> dict:
    return {"type": "transcript", "text": f"line {n}", "language": "en", "final": True}


async def test_subscriber_receives_events_in_order():
    hub = Hub()
    queue = hub.subscribe()
    for n in range(3):
        hub.publish(event(n))
    received = [queue.get_nowait()["text"] for _ in range(3)]
    assert received == ["line 0", "line 1", "line 2"]


async def test_every_subscriber_gets_every_event():
    hub = Hub()
    first, second = hub.subscribe(), hub.subscribe()
    hub.publish(event(1))
    assert first.get_nowait() == second.get_nowait() == event(1)


async def test_history_keeps_the_last_fifty_events():
    hub = Hub()
    for n in range(HISTORY + 10):
        hub.publish(event(n))
    snapshot = hub.snapshot()
    assert HISTORY == 50
    assert len(snapshot) == 50
    assert snapshot[0]["text"] == "line 10"
    assert snapshot[-1]["text"] == f"line {HISTORY + 9}"


async def test_late_subscriber_sees_history_through_snapshot_not_queue():
    hub = Hub()
    hub.publish(event(1))
    queue = hub.subscribe()
    assert hub.snapshot() == [event(1)]
    assert queue.empty()
    hub.publish(event(2))
    assert queue.get_nowait() == event(2)


async def test_slow_client_drops_its_oldest_event_only():
    hub = Hub(queue_size=3)
    slow = hub.subscribe()
    fast = hub.subscribe()
    for n in range(5):
        hub.publish(event(n))
        assert fast.get_nowait() == event(n)  # the fast client keeps up and never drops
    kept = [slow.get_nowait()["text"] for _ in range(slow.qsize())]
    assert kept == ["line 2", "line 3", "line 4"]
    assert hub.dropped == 2


async def test_unsubscribed_queue_gets_nothing_more():
    hub = Hub()
    queue = hub.subscribe()
    hub.unsubscribe(queue)
    hub.publish(event(1))
    assert queue.empty()
    assert hub.subscriber_count == 0


async def test_publish_never_blocks_without_subscribers():
    hub = Hub()
    for n in range(1000):
        hub.publish(event(n))
    assert len(hub.snapshot()) == HISTORY


def test_clear_forgets_the_history():
    hub = Hub()
    hub.publish({"type": "transcript", "text": "old"})
    hub.clear()
    assert hub.snapshot() == []
