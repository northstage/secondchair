"""Calendar import from iCal (ICS) feeds: Google "secret address in iCal format", Outlook and Teams publish links.

The feed URL is a secret (whoever has it can read the calendar), so it lives only in the settings file with mode 600
and is never logged. Events are parsed locally; recurring events are expanded for the window asked for.
"""
from __future__ import annotations

import hashlib
import html
import re
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

import icalendar
import recurring_ical_events

MAX_FEED_BYTES = 5_000_000
_LINK = re.compile(r"https?://[^\s<>\"')]+")
_PLATFORMS = (
    ("meet.google.com", "Google Meet"),
    ("teams.microsoft.com", "Microsoft Teams"),
    ("teams.live.com", "Microsoft Teams"),
    ("zoom.us", "Zoom"),
    ("webex.com", "Webex"),
    ("whereby.com", "Whereby"),
)
_INTERVIEW_WORDS = re.compile(r"\b(interview|screen|screening|recruiter|technical|tech|colloquio|vorstellungsgespr)", re.I)


def normalize_url(url: str) -> str:
    """webcal:// is https:// for fetching; anything else than http(s) is refused."""
    url = url.strip()
    if url.lower().startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    if not re.match(r"^https?://", url, re.I):
        raise ValueError("the calendar link must start with https:// or webcal://")
    return url


def fetch(url: str, timeout: float = 15.0) -> str:
    """Download one feed (blocking; call it in a thread). Size-capped."""
    request = urllib.request.Request(normalize_url(url), headers={"User-Agent": "secondchair"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - scheme checked above
        data = response.read(MAX_FEED_BYTES + 1)
    if len(data) > MAX_FEED_BYTES:
        raise ValueError("the calendar feed is larger than 5 MB")
    return data.decode("utf-8", errors="replace")


def clean_text(raw: str) -> str:
    """Invite descriptions often carry HTML: drop the tags, keep line breaks, unescape entities."""
    text = re.sub(r"(?i)<\s*br\s*/?\s*>|</p\s*>|</div\s*>", "\n", raw or "")
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text).replace("\\n", "\n").replace("\\,", ",")
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+\n", "\n", text)).strip()


def meeting_link(*texts: str) -> tuple[str | None, str | None]:
    """First video-meeting link found in the texts and its platform name."""
    for text in texts:
        for match in _LINK.finditer(text or ""):
            url = match.group(0).rstrip(".,;")
            for host, name in _PLATFORMS:
                if host in url.lower():
                    return url, name
    return None, None


def suggest_mode(title: str) -> str:
    return "interview" if _INTERVIEW_WORDS.search(title or "") else "transcribe"


def _local(value: Any) -> datetime | None:
    """A calendar date-time as naive local time; all-day events (plain dates) give None."""
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone().replace(tzinfo=None)
        return value
    return None


SKIP_CUTYPES = ("ROOM", "RESOURCE")


def attendee_names(attendees: list[Any]) -> list[str]:
    """Display names of the people invited: the CN parameter only, never a name guessed from an address. Rooms,
    resources and people who declined are left out."""
    names: list[str] = []
    for attendee in attendees:
        params = getattr(attendee, "params", {}) or {}
        if str(params.get("CUTYPE", "")).upper() in SKIP_CUTYPES or str(params.get("PARTSTAT", "")).upper() == "DECLINED":
            continue
        name = " ".join(str(params.get("CN", "")).strip().strip('"').split())
        if name and "@" not in name and not any(ord(c) < 32 for c in name) and name not in names:
            names.append(name[:80])
    return names[:20]


def parse_events(text: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
    """Events between two naive local datetimes, recurring ones expanded, earliest first."""
    calendar = icalendar.Calendar.from_ical(text)
    window_start = start.astimezone().astimezone(timezone.utc)
    window_end = end.astimezone().astimezone(timezone.utc)
    events = []
    for item in recurring_ical_events.of(calendar).between(window_start, window_end):
        if str(item.get("STATUS", "")).upper() == "CANCELLED":
            continue
        begin = _local(item.get("DTSTART").dt if item.get("DTSTART") else None)
        if begin is None:
            continue
        finish = _local(item.get("DTEND").dt) if item.get("DTEND") else None
        finish = finish or begin + timedelta(hours=1)
        title = str(item.get("SUMMARY", "")).strip() or "(no title)"
        location = str(item.get("LOCATION", "")).strip()
        description = clean_text(str(item.get("DESCRIPTION", "")))
        url, platform = meeting_link(location, str(item.get("DESCRIPTION", "")), description)
        attendees = item.get("ATTENDEE", [])
        attendees = attendees if isinstance(attendees, list) else [attendees]
        uid = str(item.get("UID", title))
        events.append({
            "id": hashlib.sha1(f"{uid}|{begin.isoformat()}".encode()).hexdigest()[:10],
            "title": title,
            "start": begin.isoformat(timespec="minutes"),
            "end": finish.isoformat(timespec="minutes"),
            "url": url,
            "platform": platform,
            "location": location,
            "description": description[:4000],
            "attendees": [re.sub(r"(?i)^mailto:", "", str(a)) for a in attendees][:20],
            "attendee_names": attendee_names(attendees),
            "suggested_mode": suggest_mode(title),
            "source": "calendar",
        })
    return sorted(events, key=lambda e: e["start"])


def upcoming(feed_texts: list[str], days: int = 7, now: datetime | None = None) -> list[dict[str, Any]]:
    """Events from the start of today to `days` ahead across all feeds (a finished event earlier today stays visible)."""
    now = now or datetime.now()
    begin = datetime.combine(now.date(), datetime.min.time())
    merged: dict[str, dict[str, Any]] = {}
    for text in feed_texts:
        for event in parse_events(text, begin, begin + timedelta(days=days)):
            merged[event["id"]] = event
    return sorted(merged.values(), key=lambda e: e["start"])

