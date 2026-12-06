"""Screenshots during a call: at most five, spread over the call, early for a coding screen, nothing when it fails."""
import asyncio

from secondchair import shots


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def make(tmp_path, planned=None, ok=True, cap=5):
    clock, calls = Clock(), []

    async def capture(path):
        calls.append(path)
        if ok:
            path.write_bytes(b"x" * 3000)
        return ok
    return shots.Shots(tmp_path / "s", planned_s=planned, cap=cap, capture=capture, clock=clock, stamp=lambda: "143205"), clock, calls


def test_slots_follow_the_planned_length_or_fixed_minutes():
    assert shots.offsets(1800) == [180.0, 540.0, 900.0, 1260.0, 1620.0]
    assert shots.offsets(None) == [60.0, 300.0, 720.0, 1200.0, 1800.0]
    assert len(shots.offsets(3600, cap=3)) == 3


def test_never_more_than_the_cap_and_names_say_when(tmp_path):
    snaps, clock, _ = make(tmp_path, planned=1800)

    async def go():
        clock.now = 185
        first = await snaps.snap()
        for _ in range(9):
            await snaps.snap("screen")
        return first
    first = asyncio.run(go())
    assert first.name == "01-143205-timer.jpg" and len(snaps.taken) == 5 and snaps.left == 0
    assert snaps.next_in() is None


def test_a_screen_event_uses_up_the_earliest_slot(tmp_path):
    snaps, clock, _ = make(tmp_path, planned=1800)
    clock.now = 60
    asyncio.run(snaps.snap("screen"))
    assert snaps.next_in() == 540 - 60       # the 180 s slot is gone, the next is the 540 s one


def test_a_failed_capture_takes_no_slot_and_leaves_no_file(tmp_path):
    snaps, _, calls = make(tmp_path, ok=False)
    assert asyncio.run(snaps.snap()) is None
    assert snaps.left == 5 and not list((tmp_path / "s").glob("*.jpg")) and len(calls) == 1


def test_run_publishes_each_picture_and_stops_when_done(tmp_path, monkeypatch):
    snaps, clock, _ = make(tmp_path, planned=100, cap=2)
    events = []

    async def fake_sleep(seconds):
        clock.now += max(seconds, 0.0) + 0.001
    monkeypatch.setattr(shots.asyncio, "sleep", fake_sleep)
    asyncio.run(snaps.run(events.append))
    assert [(e["n"], e["of"], e["ok"]) for e in events] == [(1, 2, True), (2, 2, True)]


def test_stop_and_start_inside_one_call_keeps_the_count(tmp_path):
    snaps, clock, _ = make(tmp_path, planned=1800)
    asyncio.run(snaps.snap())
    asyncio.run(snaps.snap())
    clock.now = 50
    snaps.begin()
    assert snaps.left == 3 and snaps.next_in() == 900.0 - 0     # the third slot, counted from the new start


def test_only_a_real_call_with_the_option_gets_screenshots(tmp_path):
    from types import SimpleNamespace

    from secondchair.pipeline import _shots_for
    on = SimpleNamespace(screenshots=True, planned_minutes=30, purpose="live")
    log = tmp_path / "2026-10-29_14-30-00.jsonl"
    assert _shots_for(on, log).folder == tmp_path / "2026-10-29_14-30-00-shots"
    assert _shots_for(on, None) is None                                           # no answer log: nowhere to keep them
    assert _shots_for(SimpleNamespace(screenshots=True, planned_minutes=None, purpose="training"), log) is None
    assert _shots_for(SimpleNamespace(screenshots=False, planned_minutes=30, purpose="live"), log) is None
