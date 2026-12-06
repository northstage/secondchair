import codecs
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from secondchair.answer.provider import IncrementalAnswerParser, ParseError
from secondchair.types import AnswerEvent

# Non-ASCII text, escaped quotes, escaped backslash and an unknown key with nested values, so every
# parser state is exercised across the split points.
SAMPLE = {
    "headline": 'Pods stuck in Pending: check the "FailedScheduling" event — first.',
    "bullets": ["**Events:** kubectl describe shows the reason",
                "**Größe:** Requests über Node-Kapazität",
                "**Taints:** tolerations \\ backslash"],
    "approach": ["Clarify the namespace.", "Hypothesis: no node fits.",
                 "Check events then capacity.", "Decide: fix requests."],
    "detail": "Pending means the scheduler has not placed the pod yet. Read the Events section.",
    "commands": ["kubectl describe pod web-0 -n app"],
    "followups": ["What if the events are empty?"],
}
EXPECTED = [
    AnswerEvent("headline", SAMPLE["headline"]),
    AnswerEvent("bullet", SAMPLE["bullets"]),
    AnswerEvent("approach", SAMPLE["approach"]),
    AnswerEvent("detail", SAMPLE["detail"]),
    AnswerEvent("commands", SAMPLE["commands"]),
    AnswerEvent("followups", SAMPLE["followups"]),
]
TEXT_UTF8 = json.dumps(SAMPLE, ensure_ascii=False, indent=1)
TEXT_ESCAPED = json.dumps(SAMPLE, ensure_ascii=True)


def run(chunks):
    parser = IncrementalAnswerParser()
    events = []
    for chunk in chunks:
        events.extend(parser.feed(chunk))
    parser.finish()
    return events


def test_whole_text_emits_every_key_in_schema_order():
    assert run([TEXT_UTF8]) == EXPECTED
    assert run([TEXT_ESCAPED]) == EXPECTED


@pytest.mark.parametrize("text", [TEXT_UTF8, TEXT_ESCAPED])
def test_every_byte_split_gives_identical_events(text):
    whole = run([text])
    data = text.encode("utf-8")
    for i in range(len(data) + 1):
        decoder = codecs.getincrementaldecoder("utf-8")()
        first = decoder.decode(data[:i])
        second = decoder.decode(data[i:], final=True)
        assert run([first, second]) == whole, f"split at byte {i}"


def test_one_character_at_a_time_gives_identical_events():
    assert run(list(TEXT_UTF8)) == EXPECTED


def test_headline_is_emitted_before_later_keys_arrive():
    parser = IncrementalAnswerParser()
    cut = TEXT_UTF8.index('"bullets"')
    assert [e.kind for e in parser.feed(TEXT_UTF8[:cut])] == ["headline"]


def test_unknown_keys_are_skipped_including_nested_strings_with_braces():
    extra = '{"note": {"a": [1, "}]", {"b": null}]}, "score": 0.5, '
    text = TEXT_UTF8.replace("{", extra, 1)
    assert run([text]) == EXPECTED


def test_code_fence_around_the_object_is_ignored():
    assert run(["```json\n" + TEXT_UTF8 + "\n```"]) == EXPECTED


def test_truncated_stream_raises_on_finish():
    parser = IncrementalAnswerParser()
    parser.feed(TEXT_UTF8[: len(TEXT_UTF8) // 2])
    with pytest.raises(ParseError):
        parser.finish()


def test_non_string_array_item_is_a_parse_error():
    with pytest.raises(ParseError):
        IncrementalAnswerParser().feed('{"bullets": [1]}')


def test_bad_escape_is_a_parse_error():
    with pytest.raises(ParseError):
        IncrementalAnswerParser().feed('{"headline": "bad \\q escape"}')


def test_overlong_headline_is_fitted_to_the_budget():
    long_headline = " ".join(f"w{i}" for i in range(1, 21))
    events = run([json.dumps({"headline": long_headline, "bullets": []})])
    headline = events[0].value
    assert headline.endswith("…")
    assert len(headline.rstrip("…").split()) == 12


def test_has_headline_tells_a_cut_off_tail_from_no_answer():
    parser = IncrementalAnswerParser()
    parser.feed('{"headline": "Check events first.", "bullets": ["**Events:** desc')
    assert parser.has_headline is True
    with pytest.raises(ParseError):
        parser.finish()
    empty = IncrementalAnswerParser()
    empty.feed('{"headline": "Che')
    assert empty.has_headline is False
