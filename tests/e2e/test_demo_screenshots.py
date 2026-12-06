"""Screenshots for the website and the README, drawn from made-up data only (Acme Web, Example Corp, invented
people). Skipped unless SECONDCHAIR_DEMO_SHOTS=1; CI runs it from the manual `screenshots` job and uploads
reports/demo/. Nothing here reads a real calendar, call or folder: every list is answered by a route below."""
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import expect

pytestmark = [
    pytest.mark.ui,
    pytest.mark.e2e,
    pytest.mark.skipif(os.environ.get("SECONDCHAIR_DEMO_SHOTS") != "1", reason="set SECONDCHAIR_DEMO_SHOTS=1 to draw the demo screenshots"),
]

OUT = Path(__file__).resolve().parents[2] / "reports" / "demo"
DESKTOP, PHONE = (1600, 1000), (390, 844)
SCHEMES = ("light", "dark")

QUESTION = "Roughly how long would the new site take, and where would you host it?"
ANSWER = {
    "headline": "About ten weeks, hosted in Switzerland.",
    "bullets": [
        "We would plan ten weeks from kickoff to launch, in three steps.",
        "Hosting runs on Swiss servers, with backups every night.",
        "Later changes go live in minutes, after your approval.",
    ],
    "approach": ["Confirm the scope and the pages", "Give the range and what it depends on", "Offer a fixed quote after a short workshop"],
    "detail": "The range depends on the number of pages and on how much content you bring. After a half-day workshop we give you a fixed price and a dated plan.",
    "commands": [],
    "followups": ["What does hosting cost per month?"],
}


def day(offset: int, hour: int, minute: int = 0) -> str:
    return (datetime.now() + timedelta(days=offset)).replace(hour=hour, minute=minute, second=0, microsecond=0).isoformat(timespec="minutes")


def call(ident: str, title: str, start: str, **extra) -> dict:
    base = {"end": None, "url": "https://meet.example.com/abc-defg-hij", "platform": "Google Meet", "location": "", "description": "",
            "attendees": [], "suggested_mode": "interview", "language": "en", "vocabulary": [], "interviewers": [],
            "technical": False, "source": "calendar", "company": None}
    return {**base, "id": ident, "title": title, "start": start, **extra}


EVENTS = [
    call("c1", "Acme Web: Website relaunch kickoff", day(0, 14), company="Acme Web", suggested_mode="interview",
         room={"names": ["Pat Example"], "count": 1, "source": "calendar"}),
    call("c2", "Example Corp: Hosting and support questions", day(1, 10, 30), company="Example Corp"),
    call("c3", "Team workshop in the office", day(2, 9), url=None, platform=None, suggested_mode="transcribe",
         room={"names": ["Dana Demo", "Chris Sample", "Alex Sample"], "count": 3, "source": "calendar"}),
]

BASE_SESSION = {"kind": "transcript", "rated": 0, "average": None, "interview_id": None, "languages": ["en"]}
SESSIONS = [
    {**BASE_SESSION, "name": "2026-12-03_14-02-11", "started": "2026-12-03T14:02:11", "title": "", "count": 312, "minutes": 47,
     "company": "Acme Web", "call_title": "Acme Web: Website relaunch kickoff", "suggested": True},
    {**BASE_SESSION, "name": "2026-12-02_10-30-04", "started": "2026-12-02T10:30:04", "title": "Workshop with Example Corp", "count": 540, "minutes": 118,
     "company": "Example Corp", "call_title": "Example Corp: Content workshop", "suggested": False},
    {**BASE_SESSION, "name": "2026-12-01_16-00-40", "started": "2026-12-01T16:00:40", "title": "", "count": 148, "minutes": 25, "languages": ["de", "en"]},
    {**BASE_SESSION, "name": "2026-11-30_09-15-00", "started": "2026-11-30T09:15:00", "title": "Team planning in the room", "count": 402, "minutes": 61},
]

MEETING_LINES = [
    ("Dana Demo", "Let's start with what we heard from the customers last month."),
    ("Chris Sample", "Most of them asked for shorter answers on the support line."),
    ("Alex Sample", "I can draft a first version by Thursday and share it with the team."),
    ("Dana Demo", "Good. Chris, can you check the numbers from the help desk before then?"),
    ("Chris Sample", "Yes, I'll send them tomorrow morning."),
    ("Alex Sample", "Then we meet again on Friday to decide which changes go live first."),
]
SPEAKERS = {
    "speakers": [{"name": "Dana Demo", "heard": True, "seconds": 410, "colour": 1},
                 {"name": "Chris Sample", "heard": True, "seconds": 350, "colour": 2},
                 {"name": "Alex Sample", "heard": True, "seconds": 380, "colour": 3}],
    "roster": ["Dana Demo", "Chris Sample", "Alex Sample"], "unclear_s": 0, "samples": {},
}


def json_route(page, pattern: str, body) -> None:
    page.route(pattern, lambda route: route.fulfill(content_type="application/json", body=json.dumps(body)))


def prepare(page, live_app) -> None:
    """Answer every list with the made-up data above, then open the app."""
    json_route(page, "**/api/upcoming*", {"events": EVENTS, "errors": []})
    json_route(page, "**/api/sessions", SESSIONS)
    started = "2026-11-30T09:15:00"
    start = datetime.fromisoformat(started)
    lines = [{"at": (start + timedelta(minutes=i)).isoformat(), "speaker": who, "text": text} for i, (who, text) in enumerate(MEETING_LINES)]
    json_route(page, "**/api/sessions/transcript/2026-11-30_09-15-00", {"kind": "transcript", "name": "2026-11-30_09-15-00",
                                                                         "started": started, "title": "Team planning in the room", "lines": lines})
    json_route(page, "**/api/sessions/transcript/2026-11-30_09-15-00/speakers", SPEAKERS)
    page.goto(live_app.url + "/#home")
    expect(page.get_by_test_id("connection")).to_have_attribute("data-state", "connected")


def accept(page) -> None:
    page.get_by_test_id("consent-check").check()
    page.get_by_test_id("consent-accept").click()
    expect(page.get_by_test_id("consent")).to_be_hidden()


# Things the fake server and the bare CI runner would show that a real call does not: topic guesses from a
# knowledge base lookup, stage timings of a fake model, the typed-question label, the missing speakers extra.
HIDE_JS = """() => {
  for (const el of document.querySelectorAll('[data-testid=topics], [data-testid=timing-strip], .thread-bar')) el.style.display = 'none';
  for (const el of document.querySelectorAll('p, div, span')) {
    const text = (el.textContent || '').trim();
    if ((text.startsWith('Live answer (') || text.startsWith('speaker labels need')) && el.children.length === 0) el.style.display = 'none';
  }
}"""


def save(page, name: str, scheme: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    page.evaluate(HIDE_JS)                 # element styles, not a style tag: the page's policy forbids inline CSS
    page.wait_for_timeout(250)
    page.screenshot(path=str(OUT / f"{name}-{scheme}.png"))


@pytest.mark.parametrize("scheme", SCHEMES)
def test_home_and_quick_start(scheme, live_app, new_page):
    page = new_page(*DESKTOP, scheme)
    prepare(page, live_app)
    accept(page)
    expect(page.locator("#view-home .row-card").first).to_be_visible()
    save(page, "1-home", scheme)


@pytest.mark.parametrize("scheme", SCHEMES)
def test_home_on_a_phone(scheme, live_app, new_page):
    page = new_page(*PHONE, scheme)
    prepare(page, live_app)
    accept(page)
    expect(page.locator("#view-home .row-card").first).to_be_visible()
    save(page, "6-home-phone", scheme)


@pytest.mark.parametrize("live_app", [ANSWER], indirect=True)
@pytest.mark.parametrize("scheme", SCHEMES)
def test_live_answer_during_a_customer_call(scheme, live_app, new_page):
    page = new_page(*DESKTOP, scheme)
    prepare(page, live_app)
    accept(page)
    page.goto(live_app.url + "/#live")
    page.get_by_test_id("start-button").click()
    expect(page.get_by_test_id("listening-indicator")).to_have_attribute("data-on", "true")
    box = page.get_by_test_id("ask-input")
    box.fill(QUESTION)
    box.press("Enter")
    expect(page.get_by_test_id("headline")).to_have_text(ANSWER["headline"])
    expect(page.get_by_test_id("bullet-3")).to_contain_text("minutes")
    expect(page.get_by_test_id("cost")).to_contain_text("$")
    save(page, "2-live-answer", scheme)


@pytest.mark.parametrize("scheme", SCHEMES)
def test_in_person_meeting_with_speaker_names(scheme, live_app, new_page):
    page = new_page(*DESKTOP, scheme)
    prepare(page, live_app)
    accept(page)
    page.goto(live_app.url + "/#session/transcript/2026-11-30_09-15-00")
    expect(page.get_by_test_id("speakers")).to_be_visible()
    assert "null" not in page.get_by_test_id("speakers").inner_text()
    expect(page.locator(".lines li").first).to_contain_text("Dana Demo")
    save(page, "3-meeting-speakers", scheme)


@pytest.mark.parametrize("scheme", SCHEMES)
def test_past_sessions(scheme, live_app, new_page):
    page = new_page(*DESKTOP, scheme)
    prepare(page, live_app)
    accept(page)
    page.goto(live_app.url + "/#past")
    expect(page.locator("#view-past .row-card.has-avatar")).to_have_count(4)
    save(page, "4-past-sessions", scheme)


@pytest.mark.parametrize("scheme", SCHEMES)
def test_consent_dialog_and_settings(scheme, live_app, new_page):
    page = new_page(*DESKTOP, scheme)
    prepare(page, live_app)
    expect(page.get_by_test_id("consent")).to_be_visible()
    save(page, "5a-consent", scheme)
    accept(page)
    page.goto(live_app.url + "/#settings")
    expect(page.locator("#view-settings")).to_be_visible()
    page.wait_for_timeout(800)             # the speakers check answers after the page is drawn
    save(page, "5b-settings", scheme)
