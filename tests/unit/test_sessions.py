"""Past sessions and user settings: listing, reading, name safety, masked calendar links."""
import json

import pytest

from secondchair import sessions, usersettings


def write(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


@pytest.fixture
def dirs(tmp_path):
    interviews, transcripts = tmp_path / "i", tmp_path / "t"
    interviews.mkdir(), transcripts.mkdir()
    write(interviews / "2026-10-27_11-56-30.jsonl", [
        {"type": "answer", "id": 1, "question": "Q1", "source": "live", "answer": {"headline": "H1"}},
        {"type": "answer", "id": 2, "question": "Q2", "source": "prepared", "answer": {"headline": "H2"}},
        {"type": "rating", "id": 1, "score": 4, "tag": None},
        {"type": "rating", "id": 1, "score": None, "tag": "too long"},
    ])
    write(transcripts / "2026-10-27_10-41-45.jsonl", [{"text": "hello"}, {"text": "world"}])
    (transcripts / "notes.jsonl").write_text("{}")   # not a session name: ignored
    return interviews, transcripts


def test_sessions_are_listed_newest_first_with_counts(dirs):
    items = sessions.list_sessions(*dirs)
    assert [(i["kind"], i["count"]) for i in items] == [("interview", 2), ("transcript", 2)]
    assert items[0]["rated"] == 1 and items[0]["average"] == 4.0


def test_interview_detail_merges_ratings(dirs):
    detail = sessions.read_session("interview", "2026-10-27_11-56-30", *dirs)
    assert detail["answers"][0]["rating"] == {"score": 4, "tags": ["too long"]}
    assert detail["answers"][1]["rating"] is None


def test_transcript_detail_returns_lines(dirs):
    assert len(sessions.read_session("transcript", "2026-10-27_10-41-45", *dirs)["lines"]) == 2


@pytest.mark.parametrize("kind,name", [("interview", "../secret"), ("interview", "2026-10-27_00-00-00"),
                                       ("other", "2026-10-27_11-56-30")])
def test_unknown_or_unsafe_names_are_refused(dirs, kind, name):
    with pytest.raises(ValueError):
        sessions.read_session(kind, name, *dirs)


def test_calendar_links_are_stored_but_shown_masked(tmp_path):
    path = tmp_path / "settings.json"
    secret = "https://calendar.example.com/ical/private-abcdef123456/basic.ics"
    data = usersettings.add_calendar(usersettings.load(path), secret, "Work")
    usersettings.save(path, data)
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    shown = json.dumps(usersettings.public(usersettings.load(path)))
    assert "private-abcdef123456" not in shown and "calendar.example.com" in shown
    with pytest.raises(ValueError):
        usersettings.add_calendar(usersettings.load(path), secret, None)
    entry = usersettings.load(path)["calendars"][0]
    assert usersettings.remove_calendar(usersettings.load(path), entry["id"])["calendars"] == []


def test_titles_rename_clear_and_validate(dirs, tmp_path):
    path = tmp_path / "cfg" / "session_titles.json"
    name = "2026-10-27_11-56-30"
    assert sessions.exists("interview", name, *dirs) and not sessions.exists("transcript", name, *dirs)
    assert sessions.set_title(path, "interview", name, "  Acme   tech screen ") == "Acme tech screen"
    titles = sessions.load_titles(path)
    assert sessions.list_sessions(*dirs, titles)[0]["title"] == "Acme tech screen"
    assert sessions.read_session("interview", name, *dirs, titles)["title"] == "Acme tech screen"
    assert sessions.list_sessions(*dirs, titles)[1]["title"] == ""             # others keep the default name
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    assert sessions.set_title(path, "interview", name, "   ") == ""            # empty goes back to the default
    assert sessions.load_titles(path) == {}
    for bad in ("x" * 81, "a\x00b"):
        with pytest.raises(ValueError):
            sessions.set_title(path, "interview", name, bad)
    with pytest.raises(ValueError):
        sessions.set_title(path, "interview", "../../etc/passwd", "x")
    with pytest.raises(ValueError):
        sessions.set_title(path, "other", name, "x")
    assert sessions.load_titles(tmp_path / "missing.json") == {}
