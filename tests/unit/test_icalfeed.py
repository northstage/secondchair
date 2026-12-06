"""Calendar import: events from an iCal feed, recurring ones expanded, descriptions cleaned, links found."""
import time
from datetime import datetime

import pytest

from secondchair import icalfeed

ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//EN
BEGIN:VEVENT
UID:screen-1
DTSTART:20261027T151500Z
DTEND:20261027T161500Z
SUMMARY:Acme Tech Screen
LOCATION:Google Meet https://meet.google.com/her-tpev-hdy
DESCRIPTION:<p>Hey <span>Pat</span></p><p>You will meet two members.</p>\\nJoin: https://meet.google.com/her-tpev-hdy
ATTENDEE:mailto:pat@example.com
END:VEVENT
BEGIN:VEVENT
UID:cancelled-1
DTSTART:20261027T170000Z
SUMMARY:Cancelled call
STATUS:CANCELLED
END:VEVENT
BEGIN:VEVENT
UID:allday-1
DTSTART;VALUE=DATE:20261027
SUMMARY:Holiday
END:VEVENT
BEGIN:VEVENT
UID:weekly-1
DTSTART:20261020T090000Z
DTEND:20261020T093000Z
RRULE:FREQ=WEEKLY
SUMMARY:Planning with the customer
DESCRIPTION:Join https://teams.microsoft.com/l/meetup-join/abc
END:VEVENT
END:VCALENDAR
"""


@pytest.fixture(autouse=True)
def utc(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def events():
    return icalfeed.upcoming([ICS], days=7, now=datetime(2026, 10, 27, 8, 0))


def test_events_are_sorted_and_all_day_and_cancelled_are_skipped():
    assert [e["title"] for e in events()] == ["Planning with the customer", "Acme Tech Screen"]


def test_meeting_details_are_extracted_and_html_is_stripped():
    screen = events()[1]
    assert (screen["start"], screen["end"]) == ("2026-10-27T15:15", "2026-10-27T16:15")
    assert screen["url"] == "https://meet.google.com/her-tpev-hdy"
    assert screen["platform"] == "Google Meet"
    assert "<" not in screen["description"] and "Hey Pat" in screen["description"]
    assert screen["attendees"] == ["pat@example.com"]
    assert screen["suggested_mode"] == "interview"


def test_recurring_event_is_expanded_into_the_window():
    weekly = events()[0]
    assert weekly["start"] == "2026-10-27T09:00"
    assert weekly["platform"] == "Microsoft Teams"
    assert weekly["suggested_mode"] == "transcribe"


def test_same_event_in_two_feeds_appears_once():
    both = icalfeed.upcoming([ICS, ICS], days=7, now=datetime(2026, 10, 27, 8, 0))
    assert len(both) == 2


def test_webcal_links_become_https_and_other_schemes_are_refused():
    assert icalfeed.normalize_url("webcal://calendar.example.com/x.ics") == "https://calendar.example.com/x.ics"
    with pytest.raises(ValueError):
        icalfeed.normalize_url("file:///etc/passwd")


def test_meeting_link_platforms():
    assert icalfeed.meeting_link("see https://zoom.us/j/123.")[1] == "Zoom"
    assert icalfeed.meeting_link("no link here") == (None, None)
