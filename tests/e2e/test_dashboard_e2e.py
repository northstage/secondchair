"""Dashboard in Chromium (Playwright, sync API) against the running app, with the fake Anthropic API
behind it. Phone and half-screen sizes, light and dark, consent, layered answer, keyboard, no layout shift,
contrast. The reconnect check is optional and skipped."""
import re

import pytest
from playwright.sync_api import expect

pytestmark = [pytest.mark.ui, pytest.mark.e2e]

PHONE = (390, 844)
HALF_SCREEN = (960, 800)
LIVE_Q = "What would you name a gecko that lives on the moon?"
LIVE_Q_2 = "How would you name a second gecko living on Mars?"
HEADLINE = "Use a Pod, the smallest deployable unit."

CONTRAST_JS = """(selector) => {
  const parse = (value) => value.match(/[\\d.]+/g).slice(0, 3).map(Number);
  const luminance = ([r, g, b]) => {
    const channel = (c) => {
      c /= 255;
      return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    };
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
  };
  const el = document.querySelector(selector);
  const card = el.closest('.card');
  const fg = luminance(parse(getComputedStyle(el).color));
  const bg = luminance(parse(getComputedStyle(card).backgroundColor));
  return (Math.max(fg, bg) + 0.05) / (Math.min(fg, bg) + 0.05);
}"""


def open_app(page, app):
    page.goto(app.url + "/#live")
    expect(page.get_by_test_id("connection")).to_have_attribute("data-state", "connected")


def accept_consent(page):
    dialog = page.get_by_test_id("consent")
    expect(dialog).to_be_visible()
    page.get_by_test_id("consent-check").check()
    page.get_by_test_id("consent-accept").click()
    expect(dialog).to_be_hidden()


def ask(page, text):
    box = page.get_by_test_id("ask-input")
    box.fill(text)
    box.press("Enter")
    try:
        expect(page.get_by_test_id("question")).not_to_be_empty()
    except AssertionError as exc:
        banner = page.get_by_test_id("error").inner_text()
        raise AssertionError(f"no question shown; banner={banner!r}; page={getattr(page, 'diagnostics', [])}") from exc


def expect_answer(page):
    expect(page.get_by_test_id("headline")).to_have_text(HEADLINE)
    expect(page.get_by_test_id("bullet-3")).to_contain_text("Namespace")
    expect(page.get_by_test_id("cost")).to_contain_text("$")   # the cost refresh runs after the answer is done


def overflow_report(page):
    return page.evaluate("""() => {
      const limit = window.innerWidth;
      let widest = 0;
      for (const el of document.querySelectorAll('body *')) {
        const rects = el.getClientRects();
        if (!rects.length) continue;
        widest = Math.max(widest, el.getBoundingClientRect().right);
      }
      return {
        scroll: document.documentElement.scrollWidth,
        client: document.documentElement.clientWidth,
        widest: widest,
        limit: limit,
      };
    }""")


@pytest.mark.parametrize("size", [PHONE, HALF_SCREEN], ids=["390x844", "960x800"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_no_horizontal_scroll_with_an_answer_on_screen(size, scheme, live_app, new_page, shot):
    page = new_page(*size, scheme=scheme)
    open_app(page, live_app)
    accept_consent(page)
    ask(page, LIVE_Q)
    expect_answer(page)

    report = overflow_report(page)
    assert report["scroll"] <= report["client"], report
    assert report["widest"] <= report["limit"] + 0.5, report
    shot(page, f"answer-{size[0]}x{size[1]}-{scheme}")


def test_consent_must_be_confirmed_before_listening(live_app, new_page):
    page = new_page(*PHONE)
    open_app(page, live_app)
    dialog = page.get_by_test_id("consent")
    expect(dialog).to_be_visible()
    accept = page.get_by_test_id("consent-accept")
    expect(accept).to_be_disabled()
    page.get_by_test_id("consent-check").check()
    expect(accept).to_be_enabled()
    accept.click()
    expect(dialog).to_be_hidden()

    indicator = page.get_by_test_id("listening-indicator")
    expect(indicator).to_have_attribute("data-on", "false")
    page.get_by_test_id("start-button").click()
    expect(indicator).to_have_attribute("data-on", "true")
    page.get_by_test_id("stop-button").click()
    expect(indicator).to_have_attribute("data-on", "false")


def test_typed_question_shows_headline_then_bullets_with_bold_key_terms(live_app, new_page, shot):
    page = new_page(*PHONE)
    open_app(page, live_app)
    accept_consent(page)
    ask(page, LIVE_Q)

    expect(page.get_by_test_id("question")).to_have_text(LIVE_Q)
    expect_answer(page)
    assert page.get_by_test_id("bullet-1").locator("strong").inner_text() == "Pod:"
    expect(page.get_by_test_id("layer2")).to_be_visible()      # nothing to click open: all of it is on the page
    shot(page, "typed-question-phone")


def test_the_whole_question_and_the_full_answer_show_without_a_click(live_app, new_page):
    page = new_page(*PHONE)
    open_app(page, live_app)
    accept_consent(page)
    ask(page, LIVE_Q)
    expect_answer(page)

    expect(page.get_by_test_id("question")).to_have_text(LIVE_Q)
    expect(page.get_by_test_id("expand-toggle")).to_have_count(0)
    expect(page.get_by_test_id("layer2")).to_be_visible()
    expect(page.get_by_test_id("approach")).to_have_count(0)      # the steps are not shown: the answer is what counts
    expect(page.get_by_test_id("detail")).to_contain_text("share network and storage")
    expect(page.get_by_test_id("commands")).to_contain_text("kubectl get pods")
    assert page.get_by_test_id("question").evaluate("el => el.scrollWidth <= el.clientWidth + 1")      # not cut at the side


def test_lines_already_shown_do_not_move_while_bullets_stream_in(live_app, new_page, shot):
    page = new_page(*PHONE)
    open_app(page, live_app)
    accept_consent(page)
    ask(page, LIVE_Q)

    headline = page.get_by_test_id("headline")
    expect(headline).to_have_text(HEADLINE)
    top_when_headline_shown = headline.bounding_box()["y"]
    question_top = page.get_by_test_id("question").bounding_box()["y"]

    expect(page.get_by_test_id("bullet-3")).to_contain_text("Namespace")
    assert abs(headline.bounding_box()["y"] - top_when_headline_shown) < 0.5
    assert abs(page.get_by_test_id("question").bounding_box()["y"] - question_top) < 0.5
    shot(page, "no-shift-phone")


def test_stop_button_ends_listening(live_app, new_page):
    page = new_page(*PHONE)
    open_app(page, live_app)
    accept_consent(page)
    indicator = page.get_by_test_id("listening-indicator")
    page.get_by_test_id("start-button").click()
    expect(indicator).to_have_attribute("data-on", "true")

    stop = page.get_by_test_id("stop-button")
    expect(stop).to_be_enabled()
    stop.click()
    expect(indicator).to_have_attribute("data-on", "false")
    expect(page.get_by_test_id("start-button")).to_be_enabled()


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("target", ["headline", "bullet-1"])
def test_text_contrast_meets_wcag_aa(scheme, target, live_app, new_page):
    page = new_page(*PHONE, scheme=scheme)
    open_app(page, live_app)
    accept_consent(page)
    ask(page, LIVE_Q)
    expect_answer(page)

    ratio = page.evaluate(CONTRAST_JS, f'[data-testid="{target}"]')
    assert ratio >= 4.5, f"{target} contrast {ratio:.2f} in {scheme} mode"


def test_keyboard_focus_visits_the_controls_in_reading_order(live_app, new_page):
    page = new_page(*PHONE)
    open_app(page, live_app)
    accept_consent(page)
    page.evaluate("() => document.activeElement && document.activeElement.blur()")

    visited = []
    for _ in range(14):
        page.keyboard.press("Tab")
        visited.append(page.evaluate(
            "() => { const el = document.activeElement; return el.dataset.testid || el.id || el.tagName; }"
        ))
    expected = ["history-toggle", "start-button", "ask-input", "ask-submit"]
    for name in expected:
        assert name in visited, visited
    positions = [visited.index(name) for name in expected]
    assert positions == sorted(positions), visited


def test_ctrl_k_focuses_the_question_box(live_app, new_page):
    page = new_page(*PHONE)
    open_app(page, live_app)
    accept_consent(page)
    page.get_by_test_id("headline").click()
    page.keyboard.press("Control+k")
    expect(page.get_by_test_id("ask-input")).to_be_focused()


def test_history_drawer_lists_earlier_questions(live_app, new_page):
    page = new_page(*PHONE)
    open_app(page, live_app)
    accept_consent(page)
    ask(page, LIVE_Q)
    expect_answer(page)
    ask(page, LIVE_Q_2)
    expect(page.get_by_test_id("question")).to_have_text(LIVE_Q_2)

    page.get_by_test_id("history-toggle").click()
    drawer = page.get_by_test_id("history-drawer")
    expect(drawer).to_be_visible()
    entries = page.get_by_test_id("history-entry")
    expect(entries).to_have_count(2)
    expect(entries.first).to_contain_text(LIVE_Q_2)
    entries.nth(1).click()
    expect(page.get_by_test_id("question")).to_have_text(LIVE_Q)
    expect(drawer).to_be_hidden()


@pytest.mark.skip(reason="optional: needs the server restarted under a live page")
def test_page_reconnects_after_the_server_restarts(live_app, new_page):
    page = new_page(*PHONE)
    open_app(page, live_app)
    live_app.stop()
    expect(page.get_by_test_id("connection")).to_have_attribute("data-state", re.compile("reconnecting|offline"))


def test_the_previous_answer_stays_below_when_a_new_question_comes(live_app, new_page):
    page = new_page(*PHONE)
    open_app(page, live_app)
    accept_consent(page)
    ask(page, LIVE_Q)
    expect_answer(page)
    first = page.get_by_test_id("headline").inner_text()
    page.get_by_test_id("ask-mode").select_option("new")      # Auto may read it as a follow-up and stay on the first question
    ask(page, "How do you debug a pod that keeps restarting?")
    expect(page.get_by_test_id("question")).to_have_text("How do you debug a pod that keeps restarting?")
    expect(page.get_by_test_id("earlier")).to_contain_text(first)
    expect(page.get_by_test_id("earlier")).to_contain_text("share network and storage")


def test_calls_in_the_upcoming_list_have_an_icon_drawn_from_the_company(live_app, new_page):
    """Initials from the company (the pipeline's field, else the title before the colon), a plain dot when there is none."""
    import json
    from datetime import datetime, timedelta
    start = (datetime.now() + timedelta(days=1)).replace(microsecond=0, second=0).isoformat(timespec="minutes")
    base = {"end": None, "url": None, "platform": None, "location": "", "description": "", "attendees": [], "suggested_mode": "interview",
            "language": "en", "vocabulary": [], "interviewers": [], "technical": None, "start": start}
    events = [{**base, "id": "a", "title": "Initech: Senior Infrastructure Engineer", "source": "manual", "company": "Initech"},
              {**base, "id": "b", "title": "Interview: Round 7", "source": "pipeline", "company": "Acme"},
              {**base, "id": "c", "title": "Interview: Round 3", "source": "pipeline"},
              {**base, "id": "d", "title": "Phone screen", "source": "manual"}]
    page = new_page(*PHONE)
    page.route("**/api/upcoming*", lambda route: route.fulfill(content_type="application/json", body=json.dumps({"events": events, "errors": []})))
    page.goto(live_app.url + "/#home")
    avatars = page.get_by_test_id("call-avatar")
    expect(avatars).to_have_count(4)
    assert [avatars.nth(i).inner_text() for i in range(4)] == ["IN", "AC", "•", "•"]
    expect(page.locator(".row-card .row-title").first).to_have_text("Initech: Senior Infrastructure Engineer")


PNG_1PX = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360f8cfc00000030101009a6d2ce00000000049454e44ae426082")


def test_a_logo_replaces_the_initials_and_a_missing_one_leaves_them(live_app, new_page):
    import json
    from datetime import datetime, timedelta
    start = (datetime.now() + timedelta(days=1)).isoformat(timespec="minutes")
    base = {"end": None, "url": None, "platform": None, "location": "", "description": "", "attendees": [], "suggested_mode": "interview",
            "language": "en", "vocabulary": [], "interviewers": [], "technical": None, "start": start, "source": "pipeline"}
    events = [{**base, "id": "a", "title": "Has logo", "company": "Acme", "logo": "/api/logo?name=Acme"},
              {**base, "id": "b", "title": "No logo", "company": "Nologo", "logo": "/api/logo?name=Nologo"}]
    page = new_page(*PHONE)
    page.route("**/api/upcoming*", lambda route: route.fulfill(content_type="application/json", body=json.dumps({"events": events, "errors": []})))
    page.route("**/api/logo?name=Acme*", lambda route: route.fulfill(content_type="image/png", body=PNG_1PX))
    page.route("**/api/logo?name=Nologo*", lambda route: route.fulfill(status=404, body="no logo"))
    page.goto(live_app.url + "/#home")
    avatars = page.get_by_test_id("call-avatar")
    expect(avatars).to_have_count(2)
    expect(avatars.nth(0).get_by_test_id("call-logo")).to_have_count(1)
    expect(avatars.nth(1)).to_have_text("NO")
    expect(page.get_by_test_id("call-logo")).to_have_count(1)


def test_past_sessions_say_which_call_they_were(live_app, new_page):
    import json
    base = {"kind": "transcript", "rated": 0, "average": None, "interview_id": None, "languages": ["en"], "minutes": 59}
    sessions = [{**base, "name": "2026-12-02_14-31-59", "started": "2026-12-02T14:31:59", "title": "", "count": 455,
                 "company": "Acme", "call_title": "Acme: Intro Pat", "suggested": True},
                {**base, "name": "2026-12-02_14-02-59", "started": "2026-12-02T14:02:59", "title": "My own name", "count": 88,
                 "company": "Globex", "call_title": "Contractor opportunity", "suggested": False, "interview_id": "int_aaaaaaaaaaaaaaaa"},
                {**base, "name": "2026-12-02_14-01-50", "started": "2026-12-02T14:01:50", "title": "", "count": 2, "minutes": None, "languages": []},
                {**base, "name": "2026-12-02_09-06-00", "started": "2026-12-02T09:06:00", "title": "", "count": 536, "languages": ["it", "en"]}]
    page = new_page(*PHONE)
    page.route("**/api/sessions", lambda route: route.fulfill(content_type="application/json", body=json.dumps(sessions)))
    page.goto(live_app.url + "/#past")
    rows = page.locator(".row-card.has-avatar")
    expect(rows).to_have_count(4)
    expect(rows.nth(0).locator(".row-title")).to_have_text("Acme: Intro Pat")
    expect(rows.nth(0)).to_contain_text("59 min")
    expect(rows.nth(0)).to_contain_text("English")
    expect(rows.nth(0)).to_contain_text("Probably this call")
    expect(rows.nth(1).locator(".row-title")).to_have_text("My own name")
    expect(rows.nth(1)).to_contain_text("Contractor opportunity")
    expect(rows.nth(1)).to_contain_text("Linked to a pipeline call")
    expect(rows.nth(3)).to_contain_text("Italian, English")
    expect(page.get_by_test_id("call-avatar").nth(0)).to_have_text("AC")
    page.goto(live_app.url + "/#home")
    home = page.locator("#view-home .row-card.has-avatar")
    expect(home).to_have_count(3)                                                     # the two-line session is not worth the front page
    expect(page.locator("#view-home .row-card.has-avatar", has_text="2 lines")).to_have_count(0)


def test_start_can_choose_the_room_microphone(live_app, new_page):
    import json
    page = new_page(*PHONE)
    sent = []
    page.route("**/api/start", lambda route: (sent.append(json.loads(route.request.post_data or "{}")), route.fulfill(
        content_type="application/json", body=json.dumps({"listening": True, "consent": True}))))
    page.goto(live_app.url + "/#home")
    accept_consent(page)
    note = page.get_by_test_id("room-note")
    expect(note).to_be_hidden()
    page.get_by_test_id("audio-source").select_option("mic")
    expect(note).to_be_visible()
    expect(note).to_contain_text("Tell them before you start")
    page.evaluate("() => window.dispatchEvent(new HashChangeEvent('hashchange'))")     # the page draws itself again
    expect(page.get_by_test_id("audio-source")).to_have_value("mic")
    expect(page.get_by_test_id("room-note")).to_be_visible()
    page.get_by_role("button", name="Start listening").click()
    page.wait_for_timeout(300)
    assert sent and sent[0]["audio"] == "mic"


def test_a_call_page_fills_the_people_in_the_room_from_the_invite(live_app, new_page):
    """The invite's names fill the roster box; what the user types survives a redraw and is what Start sends.
    A big invite fills nothing and says how many were invited."""
    import json
    from datetime import datetime, timedelta
    start = (datetime.now() + timedelta(days=1)).replace(microsecond=0, second=0).isoformat(timespec="minutes")
    base = {"end": None, "url": None, "platform": None, "location": "", "description": "", "attendees": [], "suggested_mode": "transcribe",
            "language": "en", "vocabulary": [], "interviewers": [], "technical": None, "start": start, "source": "calendar"}
    events = [{**base, "id": "small", "title": "Workshop at Example Corp",
               "room": {"names": ["Alice Example", "Bruno Sample"], "count": 2, "source": "calendar"}},
              {**base, "id": "big", "title": "All hands", "room": {"names": [], "count": 14, "source": "calendar"}}]
    sent = []
    page = new_page(*PHONE)
    page.route("**/api/upcoming*", lambda route: route.fulfill(content_type="application/json", body=json.dumps({"events": events, "errors": []})))
    page.route("**/api/start", lambda route: (sent.append(json.loads(route.request.post_data or "{}")), route.fulfill(
        content_type="application/json", body=json.dumps({"listening": True, "consent": True}))))
    page.goto(live_app.url + "/#call/small")
    accept_consent(page)
    roster = page.locator("#view-call").get_by_test_id("roster")
    expect(roster).to_be_hidden()                                                  # call audio: no roster
    page.locator("#view-call").get_by_test_id("audio-source").select_option("mic")
    expect(roster).to_have_value("Alice Example, Bruno Sample")
    expect(page.locator("#view-call").get_by_test_id("roster-hint")).to_contain_text("From the calendar invite")
    roster.fill("Alice Example, Carla Demo")
    page.evaluate("() => window.dispatchEvent(new HashChangeEvent('hashchange'))")     # the page draws itself again
    expect(roster).to_be_visible()                                                 # still the room microphone
    expect(roster).to_have_value("Alice Example, Carla Demo")
    page.get_by_role("button", name="Start without joining").click()
    page.wait_for_timeout(300)
    assert sent and sent[0]["roster"] == ["Alice Example", "Carla Demo"]
    page.goto(live_app.url + "/#call/big")
    page.locator("#view-call").get_by_test_id("audio-source").select_option("mic")
    expect(page.locator("#view-call").get_by_test_id("roster")).to_have_value("")
    expect(page.locator("#view-call").get_by_test_id("roster-hint")).to_have_text("Invite has 14 people; type who is in the room.")


def test_interview_answers_and_transcript_are_one_past_session(live_app, new_page):
    import json
    base = {"rated": 0, "average": None, "interview_id": None, "languages": ["en"], "minutes": 43, "title": "",
            "name": "2026-12-16_09-34-54", "started": "2026-12-16T09:34:54"}
    sessions = [{**base, "kind": "transcript", "count": 59},
                {**base, "kind": "interview", "count": 29}]
    answers = {**base, "kind": "interview", "count": 29, "answers": []}
    transcript = {**base, "kind": "transcript", "count": 59,
                  "lines": [{"at": "2026-12-16T09:35:11", "text": "Tell me about yourself", "language": "en"}]}
    page = new_page(*PHONE)
    page.route("**/api/sessions", lambda route: route.fulfill(content_type="application/json", body=json.dumps(sessions)))
    page.route("**/api/sessions/interview/*", lambda route: route.fulfill(content_type="application/json", body=json.dumps(answers)))
    page.route("**/api/sessions/transcript/*", lambda route: route.fulfill(content_type="application/json", body=json.dumps(transcript)))
    page.goto(live_app.url + "/#past")
    rows = page.locator(".row-card.has-avatar")
    expect(rows).to_have_count(1)
    expect(rows.nth(0)).to_contain_text("29 answers · 59 lines")
    page.goto(live_app.url + "/#session/interview/2026-12-16_09-34-54")                 # the row's own link
    section = page.get_by_test_id("session-transcript")
    expect(section).to_contain_text("Transcript · 59 lines")
    section.evaluate("el => { el.open = true; }")                                       # the consent dialog covers the page
    expect(section).to_contain_text("Tell me about yourself")
