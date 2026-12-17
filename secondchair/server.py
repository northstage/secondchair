"""FastAPI app: one static dashboard page, a WebSocket for live events, and a few JSON routes.

The server binds 127.0.0.1 by default; `--host 0.0.0.0` serves the local network. There is no login: it is meant for
networks you control. Listening never starts before consent is given.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import secrets
import time
from dataclasses import replace
from datetime import datetime, timedelta
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from secondchair.buildinfo import build_info
from secondchair import callplan, icalfeed, logos, pipelinesys, sessions as session_store, usersettings
from secondchair.layout import lines_to_text
from secondchair.screen import detect_tool
from secondchair.screenreader import ScreenHelperError, ScreenReader, list_windows
from secondchair.credentials import resolve_api_key
from secondchair.hub import Hub
from secondchair.answer.clicli import check_cli
from secondchair.keycheck import check_key
from secondchair.pipeline import Pipeline, build_pipeline
from secondchair.audio.mac_tap import make_live_source
from secondchair import speakers as speaker_labels
from secondchair.speakers import roster as speaker_roster
from secondchair.speakers import transcript as speaker_transcript
from secondchair.speakers import voiceprint

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self' ws: wss:; "
    "img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'"
)


def _version() -> str:
    return build_info()["version"]      # not the installed metadata: a copy updated by rsync keeps the old one


class FreshStatic(StaticFiles):
    """The page and its script always travel together: without this the browser kept an old app.js beside a new
    index.html after an update and the dashboard threw "null is not an object" on Start."""

    def file_response(self, *args: Any, **kwargs: Any):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"      # revalidate (the etag makes it a cheap 304)
        return response


@dataclass
class Config:
    host: str = "127.0.0.1"
    port: int = 8765
    language: str = "en"
    source: str = "file"              # file, device, tap, blackhole, monitor or mic
    base_source: str | None = None    # the source before a start switched to the room microphone, to switch back
    audio_path: str | None = None
    stt: str = "faster-whisper"
    model: str = "claude-sonnet-5-5"
    provider: str = "api"             # api (an Anthropic key, billed) or claude-cli (the Claude CLI on the subscription)
    kb_path: str | None = None
    replay_realtime: bool = False
    assume_consent: bool = False      # operator has confirmed on this machine; skips the dialog, Start still needed
    mode: str = "interview"           # interview (answers questions) or transcribe (transcript only)
    screenshots: bool = False          # take a few screenshots of the whole screen during a call (set per call)
    planned_minutes: int | None = None  # length of the call, to spread the screenshots over it
    purpose: str = "live"             # live (a real call) or training (practice and simulation: own log folder, never the API key)
    logo_fetch: Callable[..., Any] | None = None     # tests: stands in for the website lookup of company logos
    calls_path: str | None = None      # upcoming-calls list, default ~/.config/secondchair/calls.json
    vocab: str | None = None           # transcribe mode: names and terms to help the speech model
    stt_model: str | None = None       # transcribe mode, mlx: Hugging Face repo of the Whisper model
    interview_log_dir: str | None = None   # interview mode: answers and ratings are logged here (JSONL)
    transcript_dir: str | None = None  # transcribe mode: one JSONL file per run goes here
    pipeline_dir: str | None = None    # folder with pipeline.json and pipeline_token (optional pipeline system), default ~/.config/secondchair
    titles_path: str | None = None     # names given to past sessions, default beside the settings file
    settings_path: str | None = None   # calendar feeds and defaults, default ~/.config/secondchair/settings.json
    roster: list[str] = field(default_factory=list)   # room meetings: the people present, typed before Start
    prepared_only: bool = False        # interview mode: prepared answers only, no model call (a Settings choice, read at build time)
    speaker_labels: bool = False       # room meetings: label who said what at Stop (a Settings choice, read at build time)
    self_name: str | None = None       # the name the user's own voice is shown as
    voice_path: str | None = None      # the enrolled voice, default ~/.config/secondchair/voiceprint.json
    voice_recorder: Callable[..., Any] | None = None   # tests: stands in for the microphone during voice enrolment


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class ConsentIn(BaseModel):
    accepted: bool


def vocab_for_now(calls: list[dict[str, Any]], now: datetime | None = None) -> str | None:
    """Names and terms of the call that is on now (from 15 minutes before its start to 90 minutes after), else None.

    The same call can be listed twice (a pipeline interview and a call added by hand share the meeting link): their
    terms are merged, the first one's first, so terms typed on one are not lost behind the other."""
    now = now or datetime.now()
    terms: list[str] = []
    link = None
    for call in sorted(calls, key=lambda c: c["start"]):
        try:
            start = datetime.fromisoformat(call["start"])
        except ValueError:
            continue
        if start.tzinfo is not None:
            start = start.astimezone().replace(tzinfo=None)
        if not (start - timedelta(minutes=15) <= now <= start + timedelta(minutes=90) and call.get("vocabulary")):
            continue
        if terms and not (link and call.get("url") == link):
            break
        link = link or call.get("url")
        terms = callplan.vocabulary(terms, call["vocabulary"])
    return ", ".join(terms) or None


class CallIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    start: str = Field(min_length=10, max_length=40)       # ISO 8601; with an offset (Z, +01:00) it is exact, without one it is wall-clock time in `tz`, else on this machine
    tz: str | None = Field(default=None, max_length=64)    # IANA zone for a start without an offset, e.g. Europe/Zurich; not stored
    url: str | None = Field(default=None, max_length=600)
    language: str = "de"
    note: str | None = Field(default=None, max_length=500)
    vocabulary: list[str] = Field(default_factory=list, max_length=50)   # names and terms for the speech model
    interviewers: str | None = Field(default=None, max_length=300)       # names are added to the vocabulary
    technical: bool | None = None                                        # None: not said
    namespace: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")   # the shared list's group, default "manual"


class RatingIn(BaseModel):
    id: int
    score: int | None = Field(default=None, ge=1, le=5)
    tag: str | None = Field(default=None, max_length=40)


class ScreenIn(BaseModel):
    text: str | None = Field(default=None, max_length=20000)     # pasted or recognized text, split by line shape
    problem: str | None = Field(default=None, max_length=20000)
    code: str | None = Field(default=None, max_length=20000)
    output: str | None = Field(default=None, max_length=20000)
    window_title: str = Field(default="", max_length=300)


class TitleIn(BaseModel):
    title: str = Field(default="", max_length=200)


class SpeakerRenameIn(BaseModel):
    old: str = Field(min_length=1, max_length=60)
    new: str = Field(min_length=1, max_length=60)


class EnrollIn(BaseModel):
    seconds: int = Field(default=20, ge=10, le=60)


async def record_microphone(seconds: int) -> bytes:
    """`seconds` of the room microphone as 16 kHz mono PCM, for voice enrolment. Kept in memory only."""
    source = make_live_source("mic")
    pcm = bytearray()
    async for frame in source.frames():
        pcm.extend(frame)
        if len(pcm) >= seconds * 32000:
            break
    close = getattr(source, "close", None)
    if callable(close):
        close()
    return bytes(pcm)


class WatchIn(BaseModel):
    window_id: int | None = None      # none: pick the one window that matches a known coding tool


class ReadNowIn(BaseModel):
    image: bool = False               # also send a picture of the window to the model (a diagram text cannot describe)


class LinkIn(BaseModel):
    interview_id: str | None = None


class DebriefIn(BaseModel):
    went_well: str = Field(default="", max_length=2000)
    went_wrong: str = Field(default="", max_length=2000)
    outcome: Literal["pending", "next_round", "rejected", "withdrawn_by_me"] | None = None
    next_step: str | None = Field(default=None, max_length=300)


class DetachIn(BaseModel):
    id: int


class SteerIn(BaseModel):
    id: int
    topic: str = Field(min_length=1, max_length=60)


class LanguageIn(BaseModel):
    language: str = Field(pattern="^(en|de|it)$")


class PurposeIn(BaseModel):
    purpose: str = Field(pattern="^(live|training)$")


class StartIn(BaseModel):
    mode: str | None = Field(default=None, pattern="^(interview|transcribe)$")
    purpose: str | None = Field(default=None, pattern="^(live|training)$")
    language: str | None = Field(default=None, pattern="^(en|de|it)$")
    vocabulary: list[str] | None = Field(default=None, max_length=60)   # None keeps it, [] clears it
    interview_id: str | None = Field(default=None, pattern=r"^int_[0-9a-f]{8,32}$")   # the pipeline call this session is for
    interview_title: str | None = Field(default=None, max_length=160)   # shown next to Listening so you see which call it is
    call_title: str | None = Field(default=None, max_length=160)        # names the session when it has no pipeline call to take the name from
    screenshots: bool | None = None   # a few screenshots of the whole screen during this call; None keeps the setting
    planned_minutes: int | None = Field(default=None, ge=5, le=240)
    audio: str | None = Field(default=None, pattern="^(system|mic)$")   # system: the call on this computer; mic: a meeting in the room
    roster: list[str] | None = Field(default=None, max_length=20)       # room meetings: who is present; None keeps it


class CalendarIn(BaseModel):
    url: str = Field(min_length=10, max_length=2000)
    name: str | None = Field(default=None, max_length=60)


class CompanyDomainIn(BaseModel):
    company: str = Field(min_length=2, max_length=80)
    domain: str = Field(min_length=3, max_length=200)


class SettingsIn(BaseModel):
    default_language: str | None = Field(default=None, pattern="^(en|de|it)$")
    upload_transcripts: bool | None = None      # send the transcript of a linked call to the pipeline system when it ends
    company_logos: bool | None = None           # look up each company's logo on its own website (kept on this machine)
    prepared_only: bool | None = None           # answer only from the built-in knowledge base; no question text goes to a model
    speaker_labels: bool | None = None          # room meetings: label who said what (downloads a small model once)
    my_name: str | None = Field(default=None, max_length=60)   # how the user's own voice is shown in transcripts


class HoldIn(BaseModel):
    on: bool


class PendingIn(BaseModel):
    pid: int | None = None            # none: all of them (dismiss only)


class AskIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    mode: Literal["auto", "follow_up", "new"] = "auto"
    replace: int | None = None        # id of a misheard question this text corrects
    images: list[str] = Field(default_factory=list, max_length=3)   # base64 JPEGs, downscaled by the page


class ComposeIn(BaseModel):
    on: bool


STOP_WAIT_S = 10.0           # how long Stop waits for the run to end before it answers
SESSION_GAP_S = 600.0         # a Start this long after the last Stop begins a new session (new files), a shorter pause continues it
SESSION_INFO_TTL_S = 600.0    # how long the call behind a past session is remembered
UPLOAD_RETRY_S = (0, 30, 120, 600)      # waits before each upload attempt: now, then after a failure that may pass
CALL_TTL_S = 3 * 3600      # a bare Start within this time of the last one still belongs to the same pipeline call


class _Session:
    def __init__(self, initial_consent: bool = False) -> None:
        self.consent = initial_consent
        self.pipeline: Pipeline | None = None
        self.run_task: asyncio.Task[None] | None = None
        self.reader: ScreenReader | None = None            # the window being read in a coding or whiteboard interview
        self.watch_task: asyncio.Task[None] | None = None
        self.interviews: dict[str, str] = {}               # session log file -> the pipeline call it reports to when it ends
        self.reported: set[str] = set()
        self.call: tuple[str, str, float] | None = None    # the pipeline call being run (id, title, last used): every session of it links to it
        self.key_problem: str | None = None                # what the last key check at Start found, None when fine
        self.uploaded: set[str] = set()                    # session files whose transcript upload was started
        self.upload: dict[str, str] | None = None          # the last transcript upload: {"name", "state": sending|sent|failed, "detail"}
        self.tasks: set[asyncio.Task[None]] = set()        # background uploads, kept so they are not collected early
        self.stopped_at: float | None = None               # when the last run ended (monotonic), to tell a pause from a new call


def create_app(config: Config, *, pipeline_factory: Callable[[Hub], Pipeline] | None = None,
               key_check: Callable[[str], Awaitable[str | None]] | None = check_key,
               cli_check: Callable[[], Awaitable[str | None]] | None = check_cli) -> FastAPI:
    hub = Hub()
    session = _Session(config.assume_consent)
    def default_factory(h: Hub) -> Pipeline:
        vocab = config.vocab or vocab_for_now(load_calls() + pipeline_cache["events"] + pipeline_cache["shared"])   # an explicit --vocab wins over the call list
        prefs = usersettings.load(settings_file)
        return build_pipeline(replace(config, vocab=vocab, speaker_labels=bool(prefs["speaker_labels"]), prepared_only=bool(prefs["prepared_only"]),
                                      self_name=prefs["my_name"] or None), h)

    factory = pipeline_factory or default_factory

    calls_path = Path(config.calls_path) if config.calls_path else Path.home() / ".config" / "secondchair" / "calls.json"

    def load_calls() -> list[dict[str, Any]]:
        try:
            return json.loads(calls_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def save_calls(calls: list[dict[str, Any]]) -> None:
        calls_path.parent.mkdir(parents=True, exist_ok=True)
        calls_path.write_text(json.dumps(calls, ensure_ascii=False, indent=2), encoding="utf-8")
        calls_path.chmod(0o600)                  # meeting links carry passcodes

    settings_file = Path(config.settings_path) if config.settings_path else usersettings.default_path()
    titles_file = Path(config.titles_path) if config.titles_path else settings_file.with_name("session_titles.json")
    links_file = settings_file.with_name("session_links.json")
    pipeline_cache: dict[str, Any] = {"at": -1e9, "events": [], "error": None, "shared": [], "shared_stale": False}
    shared_file = settings_file.with_name("shared_calls.json")     # the last synced shared list, for when the pipeline cannot be reached

    def pipeline_system() -> pipelinesys.PipelineSystem | None:
        """The optional pipeline system. None unless one is defined; then nothing below ever calls out."""
        return pipelinesys.load(Path(config.pipeline_dir) if config.pipeline_dir else None)
    calendar_cache: dict[str, Any] = {"at": -1e9, "events": [], "errors": []}
    CALENDAR_TTL_S = 300
    PIPELINE_TTL_S = 60

    async def refresh_calendars() -> None:
        feeds = usersettings.load(settings_file)["calendars"]
        texts: list[str] = []
        errors: list[dict[str, str]] = []
        for feed in feeds:
            try:
                texts.append(await asyncio.to_thread(icalfeed.fetch, feed["url"]))
            except Exception as exc:   # the message may carry the URL: report only the type
                errors.append({"name": feed["name"], "error": type(exc).__name__})
        try:
            events = await asyncio.to_thread(icalfeed.upcoming, texts, 7)
        except Exception as exc:
            events = []
            errors.append({"name": "calendar", "error": f"parse failed ({type(exc).__name__})"})
        calendar_cache.update(at=time.monotonic(), events=events, errors=errors)

    def sync_shared(system: pipelinesys.PipelineSystem) -> tuple[list[dict[str, Any]], bool]:
        """The shared calls list (blocking; call it in a thread) and whether it is the last synced copy instead of a fresh read.

        A pipeline without the list (older) or out of reach is not an error here: the copy on disk, if any, is shown.
        Calls added by hand before the list existed are uploaded once (needs the calls token), then calls.json is kept
        as calls.json.imported."""
        now = datetime.now()
        window = (now - timedelta(hours=3), now + timedelta(days=14))
        try:
            rows = system.calls(*window)
            local = [c for c in load_calls() if c.get("start", "") >= datetime.combine(now.date(), datetime.min.time()).isoformat()]
            if system.calls_token and local:
                known = {r["id"] for r in rows}
                links = {r["url"] for r in rows if r.get("url")}      # the same call from another device is not uploaded twice
                try:
                    for call in local:
                        if call["id"] not in known and not (call.get("url") and call["url"] in links):
                            system.put_call(call["id"], pipelinesys.call_body(call))
                    calls_path.replace(calls_path.with_name(calls_path.name + ".imported"))
                    rows = system.calls(*window)
                except Exception:       # keep calls.json: the next refresh tries again
                    pass
            try:
                shared_file.parent.mkdir(parents=True, exist_ok=True)
                shared_file.write_text(json.dumps({"rows": rows}, ensure_ascii=False), encoding="utf-8")
                shared_file.chmod(0o600)        # meeting links carry passcodes
            except OSError:
                pass                            # the offline copy is a nicety
            return rows, False
        except Exception:               # no list yet, no network, a bad answer: fall back to the copy on disk
            try:
                rows = json.loads(shared_file.read_text(encoding="utf-8"))["rows"]
                return [r for r in rows if isinstance(r, dict)], True
            except (OSError, ValueError, KeyError, TypeError):
                return [], False

    def manual_events() -> list[dict[str, Any]]:
        today = datetime.combine(datetime.now().date(), datetime.min.time()).isoformat()
        events = []
        for call in load_calls():
            if call["start"] < today:
                continue
            url, platform = icalfeed.meeting_link(call.get("url") or "")
            events.append({"id": call["id"], "title": call["title"], "start": call["start"][:16], "end": None,
                           "url": call.get("url"), "platform": platform, "location": "", "description": call.get("note") or "",
                           "attendees": [], "suggested_mode": icalfeed.suggest_mode(call["title"]),
                           "language": call.get("language"), "vocabulary": call.get("vocabulary", []), "source": "manual",
                           "interviewers": callplan.names_from(call.get("interviewers")), "technical": call.get("technical")})
        return events

    def interview_dir() -> Path | None:
        return Path(config.interview_log_dir) if config.interview_log_dir else None

    def transcript_dir() -> Path:
        return Path(config.transcript_dir) if config.transcript_dir else Path.home() / "Documents" / "secondchair" / "transcripts"

    def get_pipeline() -> Pipeline:
        if session.pipeline is None:
            hub.clear()      # a new session: the lines and answers of the previous call must not come back on a reload or a second device
            hub.publish({"type": "session"}, record=False)      # open pages empty themselves too
            session.pipeline = factory(hub)
        return session.pipeline

    def state() -> dict[str, Any]:
        pipe = session.pipeline
        try:
            key_source = resolve_api_key().source
        except RuntimeError:
            key_source = "unreadable"
        return {
            "api_key": key_source,          # where the key comes from; the key itself never leaves the process
            "key_problem": session.key_problem,
            "provider": config.provider,
            "listening": bool(pipe and pipe.listening),
            "language": config.language,
            "consent": session.consent,
            "model": config.model,
            "mode": config.mode,
            "audio": "mic" if config.source == "mic" else "system",
            "purpose": config.purpose,
            "interview": current_call() if config.purpose == "live" else None,
            "screenshots": config.screenshots and config.purpose == "live" and config.mode == "interview",
            "cost": pipe.cost_summary() if pipe else {},
            "prepared_only": bool(usersettings.load(settings_file)["prepared_only"]),
            "transcript_upload": session.upload,
            "build": build_info(),
        }

    def current_call() -> dict[str, str] | None:
        """The pipeline call this computer is running, until a different call is started or CALL_TTL_S passes without use."""
        call = session.call
        if call is not None and time.monotonic() - call[2] < CALL_TTL_S:
            return {"id": call[0], "title": call[1]}
        return None

    def link_session(pipe: Pipeline, interview_id: str) -> None:
        """Tie everything this session writes (answer log, whole-call transcript, screenshots) to the pipeline call at once,
        so it is linked even when the call ends without a single answer."""
        for path, kind in ((pipe.log_path, "interview"), (pipe.capture_path, "transcript"), (pipe.transcript_path, "transcript")):
            if path is not None:
                session_store.set_link(links_file, kind, path.stem, interview_id)
        session.interviews[str(pipe.log_path or pipe.transcript_path)] = interview_id

    def name_session(pipe: Pipeline, title: str) -> None:
        """Give the files of this session the name of its call, unless the user already named them."""
        titles = session_store.load_titles(titles_file)
        for path, kind in ((pipe.log_path, "interview"), (pipe.transcript_path, "transcript")):
            if path is not None and f"{kind}/{path.stem}" not in titles:
                try:
                    session_store.set_title(titles_file, kind, path.stem, title)
                except ValueError:
                    pass

    async def report_session(pipe: Pipeline) -> None:
        """Once per session started from a pipeline call: add the numbers to its process (the link was made at Start).
        Questions, answers and transcripts are never part of it."""
        system = pipeline_system()
        path = pipe.log_path or pipe.transcript_path
        key = str(path)
        interview_id = session.interviews.get(key)
        if system is None or not interview_id or path is None or key in session.reported or not path.exists():
            return
        session.reported.add(key)
        try:
            name = path.stem
            when = f"secondchair session {name[:10]} {name[11:16].replace('-', ':')}"
            facts = None
            if pipe.log_path is not None:
                detail = await asyncio.to_thread(session_store.read_session, "interview", name, interview_dir(), transcript_dir(), {})
                facts = session_store.facts(detail)
            if facts and facts["answers"]:
                text = (f"{when}: {facts['answers']} answers ({facts['live']} live, {facts['prepared']} prepared)"
                        + (f", {facts['minutes']} min" if facts["minutes"] else "")
                        + f", {facts['slow']} slow, {facts['clarifications']} unclear. Assessment: open the session in secondchair.")
            else:
                lines = await asyncio.to_thread(session_store.read_session, "transcript", name, interview_dir(), transcript_dir(), {})
                if not lines.get("lines"):
                    return
                text = f"{when}: {len(lines['lines'])} transcript lines kept in secondchair, no answers. Open the session in secondchair."
            await asyncio.to_thread(system.add_session_event, interview_id, text)
        except (pipelinesys.PipelineError, ValueError, OSError) as exc:
            hub.publish({"type": "error", "id": None, "message": f"Pipeline: the session numbers were not saved ({exc})"})

    def call_transcript(path: Path, interview_id: str) -> tuple[str, str | None]:
        """The pipeline keeps one transcript per call and replaces it on each upload, so send every session of this
        call (this one and the earlier ones linked to the same interview) in one text."""
        linked = {f"{name.split('/', 1)[1]}.jsonl" for name, target in session_store.load_links(links_file).items()
                  if target == interview_id and name.startswith("transcript/")}
        files = sorted({path, *(path.parent / name for name in linked if (path.parent / name).is_file())})
        return session_store.transcript_text(files)

    def set_upload(name: str, state: str, detail: str = "") -> None:
        session.upload = {"name": name, "state": state, "detail": detail}
        hub.publish({"type": "upload", **session.upload})

    async def upload_session(pipe: Pipeline) -> None:
        """With the setting on, send the whole-call transcript of a session linked to a pipeline call when it ends.

        A failure that may pass (pipeline unreachable, 5xx) is tried again after UPLOAD_RETRY_S; the local file stays
        either way. Only the file name and the result are logged, never the text."""
        path = pipe.capture_path or pipe.transcript_path
        key = str(pipe.log_path or pipe.transcript_path)
        interview_id = session.interviews.get(key)
        system = pipeline_system()
        if (system is None or not interview_id or path is None or key in session.uploaded or not path.is_file()
                or not usersettings.load(settings_file)["upload_transcripts"]):
            return
        session.uploaded.add(key)
        for attempt, delay in enumerate(UPLOAD_RETRY_S):
            await asyncio.sleep(delay)
            try:
                text, language = await asyncio.to_thread(call_transcript, path, interview_id)
                if not text.strip():
                    return
                set_upload(path.name, "sending")
                await asyncio.to_thread(system.upload_transcript, interview_id, text, language)
            except (pipelinesys.PipelineError, ValueError, OSError) as exc:
                retry = isinstance(exc, pipelinesys.PipelineError) and exc.retryable and attempt + 1 < len(UPLOAD_RETRY_S)
                log.warning("transcript upload of %s failed (%s)%s", path.name, exc, ", trying again" if retry else "")
                if not retry:
                    set_upload(path.name, "failed", str(exc))
                    hub.publish({"type": "error", "id": None, "message": f"Pipeline: the transcript was not uploaded ({exc}). It stays on this machine."})
                    return
                continue
            log.info("transcript %s uploaded", path.name)
            set_upload(path.name, "sent")
            return

    async def run_pipeline(pipe: Pipeline) -> None:
        try:
            await pipe.run()
        except Exception as exc:
            log.exception("listening failed")
            hub.publish({"type": "error", "id": None, "message": f"{type(exc).__name__}: {exc}"})
        session.stopped_at = time.monotonic()
        await report_session(pipe)
        task = asyncio.create_task(upload_session(pipe))      # in the background: a retry must not keep a new Start waiting
        session.tasks.add(task)
        task.add_done_callback(session.tasks.discard)

    async def start_listening() -> str | None:
        """Start the pipeline. Returns an error message, or None when listening has started."""
        if not session.consent:
            return "consent required before listening"
        try:
            pipe = get_pipeline()
        except (ValueError, RuntimeError) as exc:
            return str(exc)
        if session.run_task is not None and not session.run_task.done():
            return None
        if (session.pipeline is not None and not session.pipeline.listening and session.stopped_at is not None
                and time.monotonic() - session.stopped_at > SESSION_GAP_S):
            session.pipeline = None      # a long pause: this is another call, so it gets its own files
            try:
                pipe = get_pipeline()
            except (ValueError, RuntimeError) as exc:
                return str(exc)
        log.info("start requested (mode=%s, language=%s)", config.mode, config.language)
        session.run_task = asyncio.create_task(run_pipeline(pipe))
        await asyncio.sleep(0)
        return None

    async def ask_manual(text: str) -> str | None:
        if not session.consent:
            return "consent required before asking"
        try:
            pipe = get_pipeline()
        except (ValueError, RuntimeError) as exc:
            return str(exc)
        try:
            await pipe.ask(text)
        except ValueError as exc:
            return str(exc)
        return None

    async def warm_provider() -> None:
        """The CLI provider starts its spare process ahead of the first question (and again when the language changes)."""
        warm = getattr(session.pipeline and session.pipeline.provider, "warm", None)
        if warm is not None:
            await warm(config.language)

    def stop_listening() -> None:
        log.info("stop requested (listening=%s)", bool(session.pipeline and session.pipeline.listening))
        if session.pipeline is not None:
            session.pipeline.stop()
            close = getattr(session.pipeline.provider, "aclose", None)
            if close is not None:                      # no idle CLI process is left behind after Stop
                asyncio.ensure_future(close())

    app = FastAPI(title="secondchair", version=_version())
    app.state.hub = hub

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {"ok": True, "version": _version(), **{k: v for k, v in build_info().items() if k != "version"}}

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"Content-Security-Policy": CSP, "Cache-Control": "no-cache"})

    app.mount("/static", FreshStatic(directory=STATIC_DIR), name="static")

    @app.get("/api/version")
    async def api_version() -> dict[str, str]:
        return build_info()

    @app.get("/api/state")
    async def api_state() -> dict[str, Any]:
        return state()

    @app.get("/api/calls")
    async def api_calls() -> list[dict[str, Any]]:
        return sorted(load_calls(), key=lambda c: c["start"])

    @app.post("/api/calls")
    async def api_calls_add(body: CallIn) -> dict[str, Any]:
        try:
            moment = pipelinesys.aware(body.start, body.tz)
        except ValueError as exc:
            raise HTTPException(422, f"start: {exc}") from exc
        naive = not re.search(r"(Z|[+-]\d\d:?\d\d)$", body.start.strip())      # no offset given: tell the caller which zone was assumed
        call = {"id": "sc-" + secrets.token_hex(6), **body.model_dump(exclude={"tz"})}
        call["start"] = moment.astimezone().isoformat(timespec="minutes")     # one form everywhere: this machine's wall clock plus its offset
        call["vocabulary"] = callplan.vocabulary(body.vocabulary, callplan.names_from(body.interviewers))
        shared = False
        system = pipeline_system()
        if system is not None:      # the shared list first, so every device sees the call; this device alone if that fails
            try:
                await asyncio.to_thread(system.put_call, call["id"], pipelinesys.call_body(call))
                shared, pipeline_cache["at"] = True, -1e9
            except Exception:
                shared = False
        if not shared:
            save_calls(load_calls() + [call])
        return {**call, "shared": shared, **({"assumed_zone": body.tz or moment.astimezone().tzname()} if naive else {})}

    @app.delete("/api/calls/{call_id}")
    async def api_calls_delete(call_id: str) -> dict[str, bool]:
        calls = load_calls()
        save_calls([c for c in calls if c["id"] != call_id])
        deleted = len(calls) != len(load_calls())
        system = pipeline_system()
        if system is not None:
            try:
                await asyncio.to_thread(system.delete_call, call_id)
                deleted, pipeline_cache["at"] = True, -1e9
            except Exception:       # not in the shared list, or it cannot be reached: the local delete stands
                pass
        return {"deleted": deleted}

    def logo_url(company: str | None, prefs: dict[str, Any]) -> str | None:
        domain = logos.domain_of(company, prefs["company_domains"]) if prefs["company_logos"] and company else None
        if domain:      # the domain is in the URL so a browser that kept an older (wrong) image for this name asks again
            return "/api/logo?name=" + quote(company) + "&d=" + quote(domain)
        return None

    call_memory: dict[str, tuple[float, dict[str, Any]]] = {}      # interview id -> (when read, what the list shows of it)
    recent_memory: dict[str, Any] = {"at": -1e9, "rows": []}        # the interviews of the last two weeks, for suggestions

    def call_facts(row: dict[str, Any]) -> dict[str, Any]:
        item, people = row.get("item") or {}, callplan.names_from(row.get("interviewers"))
        return {"id": row["id"], "title": pipelinesys.call_title(item, row, people), "company": pipelinesys.company_of(item, people)}

    async def describe_sessions(items: list[dict[str, Any]], links: dict[str, str]) -> None:
        """Add to each session what call it was: the linked interview, else the one it probably was (never written, only shown)."""
        system = pipeline_system()
        if system is None:
            return
        prefs = usersettings.load(settings_file)
        now = time.monotonic()
        wanted = {i for i in (links.get(f"{it['kind']}/{it['name']}") for it in items) if i and now - call_memory.get(i, (-1e9, {}))[0] > SESSION_INFO_TTL_S}
        for interview_id in sorted(wanted)[:20]:
            try:
                call_memory[interview_id] = (now, call_facts(await asyncio.to_thread(system.interview, interview_id)))
            except (pipelinesys.PipelineError, ValueError, KeyError):
                pass
        if any(not links.get(f"{it['kind']}/{it['name']}") for it in items) and now - recent_memory["at"] > SESSION_INFO_TTL_S:
            try:
                clock = datetime.now()
                recent_memory.update(at=now, rows=await asyncio.to_thread(system.interviews, clock - timedelta(days=14), clock + timedelta(days=1)))
            except pipelinesys.PipelineError:
                pass
        for it in items:
            known = call_memory.get(links.get(f"{it['kind']}/{it['name']}") or "", (0, None))[1]
            guess = None
            if known is None and not links.get(f"{it['kind']}/{it['name']}"):
                started = datetime.fromisoformat(it["started"])
                near = pipelinesys.candidates(recent_memory["rows"], started)
                best = min(near, key=lambda r: abs((pipelinesys._local(r.get("starts_at")) or started) - started), default=None)
                guess = call_facts(best) if best else None
            shown = known or guess
            if shown:
                it.update(call_title=shown["title"], company=shown["company"], call_id=shown["id"], suggested=known is None,
                          logo=logo_url(shown["company"], prefs))

    @app.get("/api/upcoming")
    async def api_upcoming(refresh: bool = False) -> dict[str, Any]:
        if refresh or time.monotonic() - calendar_cache["at"] > CALENDAR_TTL_S:
            await refresh_calendars()
        default = usersettings.load(settings_file)["default_language"]
        errors = list(calendar_cache["errors"])
        events = [{"language": default, **e} for e in calendar_cache["events"]] + manual_events()
        system = pipeline_system()
        if system is not None:
            if refresh or time.monotonic() - pipeline_cache["at"] > PIPELINE_TTL_S:
                now = datetime.now()
                try:
                    rows = await asyncio.to_thread(system.interviews, now - timedelta(hours=3), now + timedelta(days=14))
                    try:      # the step of each process is a nicety: an older pipeline without it still lists the calls
                        processes = await asyncio.to_thread(system.processes)
                    except pipelinesys.PipelineError:
                        processes = {}
                    pipeline_cache.update(at=time.monotonic(), error=None,
                                          events=[e for e in (pipelinesys.to_event(r, processes.get(str(r.get("item_id") or (r.get("item") or {}).get("id")))) for r in rows) if e])
                except pipelinesys.PipelineError as exc:
                    pipeline_cache.update(at=time.monotonic(), error=str(exc), events=[])
                rows, stale = await asyncio.to_thread(sync_shared, system)
                pipeline_cache.update(shared=[e for e in (pipelinesys.shared_event(r) for r in rows) if e], shared_stale=stale)
            if pipeline_cache["error"]:
                errors.append({"calendar": "Pipeline", "error": pipeline_cache["error"]})
            if pipeline_cache["shared_stale"]:
                errors.append({"calendar": "Shared calls", "error": "the pipeline cannot be reached: showing the last synced list"})
            interview_urls = {e["url"] for e in pipeline_cache["events"] if e.get("url")}
            shared = [{**e, **({"stale": True} if pipeline_cache["shared_stale"] else {})} for e in pipeline_cache["shared"]
                      if not (e.get("url") and e["url"] in interview_urls)]
            urls = interview_urls | {e["url"] for e in shared if e.get("url")}
            shared_ids = {e["id"] for e in shared}
            events = [e for e in events if not (e.get("url") and e["url"] in urls) and e["id"] not in shared_ids] + shared + pipeline_cache["events"]
        prefs = usersettings.load(settings_file)
        events = [{**e, "language": e.get("language") or default} for e in events]
        for e in events:
            e["room"] = callplan.room_from(e, prefs.get("my_name"))     # fills "People in the room" on the call page
            e["company"] = e.get("company") or callplan.company_from_title(e.get("title"))
            if logo := logo_url(e["company"], prefs):
                e["logo"] = logo
        return {"events": sorted(events, key=lambda e: e["start"]), "errors": errors}

    @app.post("/api/settings/company-domains")
    async def api_company_domain_add(body: CompanyDomainIn) -> dict[str, Any]:
        """Tell secondchair the real website of a company, so its logo can be shown."""
        word = logos.slug(body.company)
        domain = body.domain.strip().lower().removeprefix("https://").removeprefix("http://").removeprefix("www.").split("/")[0]
        if word is None or not logos.DOMAIN.match(domain):
            raise HTTPException(status_code=400, detail="a company name and a web address like acme.com are needed")
        data = usersettings.load(settings_file)
        data["company_domains"] = {**data["company_domains"], word: domain}
        usersettings.save(settings_file, data)
        return usersettings.public(data)

    @app.delete("/api/settings/company-domains/{word}")
    async def api_company_domain_delete(word: str) -> dict[str, Any]:
        data = usersettings.load(settings_file)
        data["company_domains"] = {k: v for k, v in data["company_domains"].items() if k != word}
        usersettings.save(settings_file, data)
        return usersettings.public(data)

    logo_dir = settings_file.with_name("logos")
    logo_gate = asyncio.Semaphore(3)

    @app.get("/api/logo")
    async def api_logo(name: str) -> Response:
        """The cached or freshly looked-up logo of a company; 404 when the setting is off or none was found."""
        prefs = usersettings.load(settings_file)
        if not prefs["company_logos"]:
            raise HTTPException(status_code=404, detail="company logos are off")
        async with logo_gate:
            got = await asyncio.to_thread(logos.find, name[:80], logo_dir, config.logo_fetch or logos.http_get, prefs["company_domains"])
        if got is None:
            raise HTTPException(status_code=404, detail="no logo")
        return Response(got[0], media_type=got[1], headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff",
                                                            "Content-Security-Policy": "default-src 'none'; sandbox"})

    @app.get("/api/settings")
    async def api_settings() -> dict[str, Any]:
        return usersettings.public(usersettings.load(settings_file))

    @app.post("/api/settings")
    async def api_settings_set(body: SettingsIn) -> dict[str, Any]:
        data = usersettings.load(settings_file)
        if body.default_language is not None:
            data["default_language"] = body.default_language
        if body.upload_transcripts is not None:
            data["upload_transcripts"] = body.upload_transcripts
        if body.company_logos is not None:
            data["company_logos"] = body.company_logos
        if body.prepared_only is not None and body.prepared_only != data["prepared_only"]:
            data["prepared_only"] = body.prepared_only
            if session.pipeline is not None and not session.pipeline.listening:
                session.pipeline = None       # the choice is read when the pipeline is built
        if body.speaker_labels is not None and body.speaker_labels != data["speaker_labels"]:
            data["speaker_labels"] = body.speaker_labels
            if session.pipeline is not None and not session.pipeline.listening:
                session.pipeline = None       # the choice is read when the pipeline is built
        if body.my_name is not None:
            data["my_name"] = speaker_roster.clean_name(body.my_name)
        usersettings.save(settings_file, data)
        return usersettings.public(data)

    @app.post("/api/settings/calendars")
    async def api_calendar_add(body: CalendarIn) -> dict[str, Any]:
        try:
            data = usersettings.add_calendar(usersettings.load(settings_file), body.url, body.name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        usersettings.save(settings_file, data)
        calendar_cache["at"] = -1e9
        return usersettings.public(data)

    @app.delete("/api/settings/calendars/{calendar_id}")
    async def api_calendar_remove(calendar_id: str) -> dict[str, Any]:
        data = usersettings.remove_calendar(usersettings.load(settings_file), calendar_id)
        usersettings.save(settings_file, data)
        calendar_cache["at"] = -1e9
        return usersettings.public(data)

    @app.get("/api/sessions")
    async def api_sessions() -> list[dict[str, Any]]:
        # folder reads can block (macOS asks for permission to read Documents): never on the event loop
        try:
            items = await asyncio.wait_for(asyncio.to_thread(
                session_store.list_sessions, interview_dir(), transcript_dir(), session_store.load_titles(titles_file)), 4)
            links = session_store.load_links(links_file)
            items = [{**item, "interview_id": links.get(f"{item['kind']}/{item['name']}")} for item in items]
            try:
                await asyncio.wait_for(describe_sessions(items, links), 6)      # a nicety: the list works without it
            except (asyncio.TimeoutError, KeyError, ValueError, TypeError):
                pass
            return items
        except asyncio.TimeoutError:
            raise HTTPException(504, "The session folder does not answer. On macOS, allow the app that runs secondchair "
                                "to access Documents (System Settings > Privacy & Security > Files and Folders).")

    @app.get("/api/sessions/{kind}/{name}")
    async def api_session(kind: str, name: str) -> dict[str, Any]:
        try:
            return await asyncio.wait_for(asyncio.to_thread(
                session_store.read_session, kind, name, interview_dir(), transcript_dir(),
                session_store.load_titles(titles_file)), 4)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    async def linked_interview(kind: str, name: str) -> dict[str, Any]:
        """Pipeline view of one session: the linked interview, the interviews it may belong to, and numbers for the debrief."""
        system = pipeline_system()
        if system is None:
            raise HTTPException(status_code=404, detail="no pipeline system is defined")
        try:
            detail = await asyncio.wait_for(asyncio.to_thread(
                session_store.read_session, kind, name, interview_dir(), transcript_dir(), {}), 4)
        except (ValueError, asyncio.TimeoutError) as exc:
            raise HTTPException(status_code=404, detail="unknown session") from exc
        started = datetime.fromisoformat(detail["started"])
        link = session_store.load_links(links_file).get(f"{kind}/{name}")
        try:
            if link:
                return {"linked": pipelinesys.summary(await asyncio.to_thread(system.interview, link)), "candidates": [],
                        "facts": session_store.facts(detail) if kind == "interview" else None}
            rows = await asyncio.to_thread(system.interviews, started - timedelta(days=1), started + timedelta(days=1))
        except pipelinesys.PipelineError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"linked": None, "candidates": [pipelinesys.summary(r) for r in pipelinesys.candidates(rows, started)],
                "facts": session_store.facts(detail) if kind == "interview" else None}

    @app.get("/api/sessions/{kind}/{name}/interview")
    async def api_session_interview(kind: str, name: str) -> dict[str, Any]:
        return await linked_interview(kind, name)

    @app.put("/api/sessions/{kind}/{name}/interview")
    async def api_session_link(kind: str, name: str, body: LinkIn) -> dict[str, Any]:
        if pipeline_system() is None:
            raise HTTPException(status_code=404, detail="no pipeline system is defined")
        try:
            session_store.set_link(links_file, kind, name, body.interview_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return await linked_interview(kind, name)

    @app.post("/api/sessions/{kind}/{name}/debrief")
    async def api_session_debrief(kind: str, name: str, body: DebriefIn) -> dict[str, Any]:
        """Write the user's own assessment to the linked interview. Only the two texts, and the outcome and next step
        when the user chose them, go out."""
        system = pipeline_system()
        link = session_store.load_links(links_file).get(f"{kind}/{name}")
        if system is None or not link:
            raise HTTPException(status_code=404, detail="no pipeline system is defined, or the session is not linked to an interview")
        try:
            row = await asyncio.to_thread(system.write_assessment, link, body.went_well, body.went_wrong,
                                          body.outcome, body.next_step)
        except pipelinesys.PipelineError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"linked": pipelinesys.summary(row)}

    @app.get("/api/pipeline")
    async def api_pipeline() -> dict[str, Any]:
        """Whether a pipeline system is defined. The page shows its parts only when this says so."""
        system = pipeline_system()
        return {"configured": system is not None, "url": system.url if system else None}

    voice_file = Path(config.voice_path) if config.voice_path else voiceprint.default_path()

    @app.get("/api/voice")
    async def api_voice() -> dict[str, Any]:
        """Whether the user's voice is enrolled (never the numbers) and whether speaker labels can run here."""
        problem = speaker_labels.available()
        return {**voiceprint.status(voice_file), "available": problem is None, "problem": problem}

    @app.delete("/api/voice")
    async def api_voice_delete() -> dict[str, Any]:
        """One click deletes the voice profile."""
        return {"deleted": await asyncio.to_thread(voiceprint.delete, voice_file), "enrolled": False}

    @app.post("/api/voice/enroll")
    async def api_voice_enroll(body: EnrollIn | None = None) -> dict[str, Any]:
        """Record the user reading aloud with the room microphone, keep only the embedding, drop the audio."""
        body = body or EnrollIn()
        if session.pipeline is not None and session.pipeline.listening:
            raise HTTPException(status_code=409, detail="stop listening before enrolling your voice")
        problem = speaker_labels.available()
        if problem:
            raise HTTPException(status_code=503, detail=problem)
        from secondchair.speakers.diarize import OnnxEmbedder          # numpy and sherpa-onnx: only with the extra
        from secondchair.speakers.speakerpass import enroll as speaker_enroll
        record = config.voice_recorder or record_microphone
        embedder = OnnxEmbedder()
        try:
            pcm = await record(body.seconds)
            vector = await asyncio.to_thread(speaker_enroll, pcm, embedder)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (OSError, RuntimeError) as exc:
            raise HTTPException(status_code=503, detail=f"the microphone could not be read ({type(exc).__name__})") from exc
        return voiceprint.save(voice_file, [float(x) for x in vector], embedder.name, len(pcm) / 32000)

    def transcript_file(name: str) -> Path:
        if not session_store.NAME.match(name):
            raise HTTPException(status_code=404, detail="unknown session")
        path = transcript_dir() / f"{name}.jsonl"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="unknown session")
        return path

    @app.get("/api/sessions/transcript/{name}/speakers")
    async def api_speakers(name: str) -> dict[str, Any]:
        """Who was there, and two or three sentences per speaker so they can be named without replaying audio."""
        path = transcript_file(name)
        rows = await asyncio.to_thread(speaker_transcript.read_rows, path)
        meta = speaker_transcript.load_meta(path)
        people = speaker_transcript.who(rows, meta["roster"])
        return {"speakers": people, "roster": meta["roster"], "unclear_s": speaker_transcript.unclear_seconds(rows),
                "samples": {p["name"]: speaker_transcript.samples(rows, p["name"]) for p in people if p["heard"]}}

    @app.put("/api/sessions/transcript/{name}/speakers")
    async def api_speaker_rename(name: str, body: SpeakerRenameIn) -> dict[str, Any]:
        """Rename a speaker: the labels in the stored transcript are rewritten. The same name twice merges them."""
        path = transcript_file(name)
        try:
            changed = await asyncio.to_thread(speaker_transcript.relabel, path, body.old, body.new)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"changed": changed, **(await api_speakers(name))}

    @app.put("/api/sessions/{kind}/{name}/title")
    async def api_session_title(kind: str, name: str, body: TitleIn) -> dict[str, str]:
        """Rename a past session (an empty name goes back to the default). Only the display name changes."""
        try:
            found = await asyncio.wait_for(asyncio.to_thread(session_store.exists, kind, name, interview_dir(), transcript_dir()), 4)
            if not found:
                raise ValueError("unknown session")
            return {"title": session_store.set_title(titles_file, kind, name, body.title)}
        except asyncio.TimeoutError:
            raise HTTPException(504, "The session folder does not answer. On macOS, allow the app that runs secondchair "
                                "to access Documents (System Settings > Privacy & Security > Files and Folders).")
        except ValueError as exc:
            status = 404 if str(exc) == "unknown session" else 400
            raise HTTPException(status_code=status, detail=str(exc)) from exc

    @app.post("/api/consent")
    async def api_consent(body: ConsentIn) -> dict[str, Any]:
        session.consent = body.accepted
        if not body.accepted:
            stop_listening()
            await stop_watching()
        return {
            "consent": session.consent,
            "listening": False,
            "note": "Listening does not start on consent. Press Start to begin; Stop ends it at any time.",
        }

    async def warn_if_key_unusable() -> None:
        """Interview mode only: say before the call, not during it, when live answers cannot work. Start goes ahead."""
        if config.mode != "interview":
            return
        if config.provider == "claude-cli":
            problem = await cli_check() if cli_check else None
            await warm_provider()
        else:
            if not key_check:
                return
            try:
                key = resolve_api_key().value
            except RuntimeError:
                return
            if key is None:
                return
            problem = await key_check(key)
        session.key_problem = problem
        if problem:
            hub.publish({"type": "error", "id": None, "message": problem})

    def purpose_problem(purpose: str, mode: str) -> str | None:
        """Training is practice: it must not spend the API key, which is for real calls only."""
        if purpose == "training" and mode == "interview" and config.provider == "api":
            return "training runs on the subscription: start the server with --provider claude-cli (the API key is for live calls)"
        return None

    @app.post("/api/purpose")
    async def api_purpose(body: PurposeIn) -> dict[str, Any]:
        """Set live or training while idle. Training logs to its own folder, so practice never mixes with real calls."""
        pipe = session.pipeline
        if pipe is not None and pipe.listening:
            raise HTTPException(status_code=409, detail="stop listening before changing between live and training")
        if body.purpose != config.purpose:
            problem = purpose_problem(body.purpose, config.mode)
            if problem:
                raise HTTPException(status_code=409, detail=problem)
            config.purpose = body.purpose
            session.pipeline = None       # the log folder is fixed when the pipeline is built
        return state()

    @app.post("/api/start")
    async def api_start(body: StartIn | None = None) -> dict[str, Any]:
        if body is not None:
            pipe = session.pipeline
            if pipe is not None and pipe.listening:
                raise HTTPException(status_code=409, detail="stop listening before changing mode, language or vocabulary")
            if "interview_id" in body.model_fields_set:       # the call page names the call (or none); a bare Start keeps it
                if (body.interview_id or None) != (session.call[0] if session.call else None):
                    session.pipeline = None      # another call than the last one: its own files and an empty Live page, whatever the pause
                session.call = (body.interview_id, body.interview_title or "", time.monotonic()) if body.interview_id else None
            changed = False
            if body.mode and body.mode != config.mode:
                config.mode, changed = body.mode, True
            if body.purpose and body.purpose != config.purpose:
                problem = purpose_problem(body.purpose, body.mode or config.mode)
                if problem:
                    raise HTTPException(status_code=409, detail=problem)
                config.purpose, changed = body.purpose, True
            if body.audio == "mic" and config.source != "mic":
                config.base_source, config.source, changed = config.source, "mic", True
            elif body.audio == "system" and config.source == "mic" and config.base_source:
                config.source, config.base_source, changed = config.base_source, None, True
            if body.language:
                config.language = body.language
                if pipe is not None:
                    pipe.language = body.language
            if body.screenshots is not None and body.screenshots != config.screenshots:
                config.screenshots, changed = body.screenshots, True
            if body.planned_minutes != config.planned_minutes and (body.planned_minutes or body.screenshots is not None):
                config.planned_minutes, changed = body.planned_minutes, True
            if body.vocabulary is not None:
                vocab = ", ".join(v.strip() for v in body.vocabulary if v.strip()) or None
                if vocab != config.vocab:
                    config.vocab, changed = vocab, True
            if body.roster is not None:
                people = [n for n in (speaker_roster.clean_name(x) for x in body.roster) if n]
                if people != config.roster:
                    config.roster, changed = people, True
            if changed:
                session.pipeline = None   # the mode and the speech hint are fixed when the pipeline is built
        error = await start_listening()
        if error is not None:
            status = 409 if error.startswith("consent") else 503
            raise HTTPException(status_code=status, detail=error)
        await warn_if_key_unusable()
        pipe = session.pipeline
        if body is not None and body.call_title and pipe is not None:
            name_session(pipe, body.call_title)
        call = current_call()
        if call is not None and pipe is not None and config.purpose == "live":
            try:
                await asyncio.to_thread(link_session, pipe, call["id"])       # everything of this session belongs to that call
            except ValueError as exc:
                hub.publish({"type": "error", "id": None, "message": f"The session could not be linked to its call ({exc})"})
            else:
                session.call = (call["id"], call["title"], time.monotonic())
        return state()

    @app.post("/api/stop")
    async def api_stop() -> dict[str, Any]:
        stop_listening()
        task = session.run_task
        if task is not None and not task.done():
            await asyncio.wait({task}, timeout=STOP_WAIT_S)      # answer with the state after the stop, not the one before it
        if session.pipeline is not None:
            await report_session(session.pipeline)
        return state()

    @app.post("/api/language")
    async def api_language(body: LanguageIn) -> dict[str, Any]:
        """Switch the interview language while running: the speech model, the knowledge base and the answers follow."""
        config.language = body.language
        if session.pipeline is not None:
            session.pipeline.language = body.language
            if session.pipeline.listening:
                asyncio.ensure_future(session.pipeline.warm_stt())      # the model of the new language loads now, not at the first line
                await warm_provider()
        return state()

    @app.post("/api/rating")
    async def api_rating(body: RatingIn) -> dict[str, bool]:
        try:
            get_pipeline().rate(body.id, body.score, body.tag)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True}

    @app.post("/api/steer")
    async def api_steer(body: SteerIn) -> dict[str, bool]:
        try:
            get_pipeline().steer(body.id, body.topic)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True}

    @app.post("/api/screen")
    async def api_screen(body: ScreenIn) -> dict[str, Any]:
        """Give the shared screen (coding problem, code, output) to the assistant; answers what is new on it."""
        if not session.consent:
            raise HTTPException(status_code=409, detail="consent required before reading the screen")
        try:
            pipe = get_pipeline()
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        try:
            return await pipe.read_screen(text=body.text, problem=body.problem, code=body.code, output=body.output,
                                          window_title=body.window_title)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    async def stop_watching() -> None:
        reader, task = session.reader, session.watch_task
        session.reader = session.watch_task = None
        if reader is not None:
            await reader.stop()
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    async def watch(reader: ScreenReader, pipe: Pipeline) -> None:
        """Pass what the helper reads on to the pipeline until the window goes away or the watch is stopped."""
        title = ""
        said_off = False
        try:
            async for row in reader.reads():
                kind = row.get("type")
                if kind == "window":
                    title = f"{row.get('title', '')} {row.get('app', '')}"
                    hub.publish({"type": "screen_watch", "on": True, "window": row.get("title") or row.get("app"),
                                 "tool": getattr(detect_tool(title), "name", "")})
                elif kind == "read":
                    window = row.get("window") or {}
                    text = lines_to_text(row.get("lines") or [], min_confidence=0.3)
                    shown = f"{window.get('title', '')} {window.get('app', '')}"
                    try:
                        try:
                            await pipe.read_screen(text=text, window_title=shown, source="window", image=row.get("image"))
                        except ValueError:
                            if not row.get("image"):
                                raise
                            await pipe.read_screen(text=text, window_title=shown, source="window")   # picture refused: text still counts
                    except ValueError as exc:
                        said_off = True
                        hub.publish({"type": "screen_watch", "on": False, "message": str(exc)})
                        return
                elif kind == "paused":
                    hub.publish({"type": "screen_watch", "on": True, "paused": True, "message": row.get("reason", "")})
                elif kind in ("gone", "error"):
                    said_off = True
                    hub.publish({"type": "screen_watch", "on": False, "message": row.get("message", "")})
                    return
        except ScreenHelperError as exc:
            said_off = True
            hub.publish({"type": "screen_watch", "on": False, "message": str(exc)})
        finally:
            if session.reader is reader:
                session.reader = session.watch_task = None
                if not said_off:
                    hub.publish({"type": "screen_watch", "on": False, "message": "the screen reader stopped"})

    @app.get("/api/screen/windows")
    async def api_screen_windows() -> dict[str, Any]:
        try:
            windows = await list_windows()
        except ScreenHelperError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        for w in windows:
            tool = detect_tool(f"{w.get('title', '')} {w.get('app', '')}")
            w["tool"] = tool.name if tool else ""
        return {"windows": windows, "watching": session.reader is not None}

    @app.post("/api/screen/watch")
    async def api_screen_watch(body: WatchIn | None = None) -> dict[str, Any]:
        """Start reading one window. Without a window id, the one window that matches a known coding tool is used;
        when none or several match the list is returned so the user can pick."""
        if not session.consent:
            raise HTTPException(status_code=409, detail="consent required before reading the screen")
        try:
            pipe = get_pipeline()
            windows = await list_windows()
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ScreenHelperError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        for w in windows:
            tool = detect_tool(f"{w.get('title', '')} {w.get('app', '')}")
            w["tool"] = tool.name if tool else ""
        chosen = body.window_id if body and body.window_id is not None else None
        if chosen is None:
            matches = [w for w in windows if w["tool"]]
            if len(matches) != 1:
                return {"started": False, "windows": windows}
            chosen = int(matches[0]["id"])
        elif not any(w["id"] == chosen for w in windows):
            raise HTTPException(status_code=404, detail="that window cannot be read")
        await stop_watching()
        reader = ScreenReader(window_id=chosen)
        session.reader = reader
        session.watch_task = asyncio.create_task(watch(reader, pipe))
        return {"started": True, "window_id": chosen}

    @app.post("/api/screen/watch/stop")
    async def api_screen_watch_stop() -> dict[str, bool]:
        await stop_watching()
        hub.publish({"type": "screen_watch", "on": False, "message": ""})
        return {"ok": True}

    @app.post("/api/screen/read-now")
    async def api_screen_read_now(body: ReadNowIn | None = None) -> dict[str, bool]:
        """Read the window now; with `image` a picture of it goes to the model too (opt-in, capped per session)."""
        if session.reader is None:
            raise HTTPException(status_code=409, detail="no window is being read")
        image = bool(body and body.image)
        if image and get_pipeline().pictures_left == 0:
            raise HTTPException(status_code=409, detail="picture limit reached for this session; text reading still works")
        await session.reader.read_now(image=image)
        return {"ok": True}

    @app.post("/api/screen/clear")
    async def api_screen_clear() -> dict[str, bool]:
        get_pipeline().clear_screen()
        return {"ok": True}

    @app.post("/api/compose")
    async def api_compose(body: ComposeIn) -> dict[str, bool]:
        """The user is typing a question: spoken ones that arrive meanwhile wait as chips."""
        try:
            get_pipeline().set_composing(body.on)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {"on": body.on}

    @app.post("/api/hold")
    async def api_hold(body: HoldIn) -> dict[str, bool]:
        """Keep the current answer on screen; new spoken questions wait as chips until answered or dismissed."""
        try:
            get_pipeline().hold(body.on)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"on": body.on}

    @app.post("/api/pending/answer")
    async def api_pending_answer(body: PendingIn) -> dict[str, Any]:
        if body.pid is None:
            raise HTTPException(status_code=400, detail="pid is required")
        try:
            return {"id": get_pipeline().answer_pending(body.pid)}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/pending/dismiss")
    async def api_pending_dismiss(body: PendingIn | None = None) -> dict[str, bool]:
        get_pipeline().dismiss_pending(body.pid if body else None)
        return {"ok": True}

    @app.post("/api/new-topic")
    async def api_new_topic() -> dict[str, bool]:
        get_pipeline().new_topic()
        return {"ok": True}

    @app.post("/api/detach")
    async def api_detach(body: DetachIn) -> dict[str, bool]:
        try:
            get_pipeline().detach(body.id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True}

    @app.post("/api/ask")
    async def api_ask(body: AskIn) -> dict[str, Any]:
        if not session.consent:
            raise HTTPException(status_code=409, detail="consent required before asking")
        try:
            pipe = get_pipeline()
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        try:
            qid = await pipe.ask(body.text, body.mode, body.replace, body.images)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"id": qid}

    async def pump(websocket: WebSocket, queue: asyncio.Queue[dict[str, Any]]) -> None:
        while True:
            event = await queue.get()
            await websocket.send_json(event)

    async def receive(websocket: WebSocket) -> None:
        while True:
            raw = await websocket.receive_text()
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                hub.publish({"type": "error", "id": None, "message": "message is not JSON"})
                continue
            kind = message.get("type") if isinstance(message, dict) else None
            if kind == "ask":
                error = await ask_manual(str(message.get("text", "")))
            elif kind == "start":
                error = await start_listening()
            elif kind == "stop":
                stop_listening()
                error = None
            else:
                error = f"unknown message type: {kind}"
            if error:
                hub.publish({"type": "error", "id": None, "message": error})

    @app.websocket("/ws")
    async def ws(websocket: WebSocket) -> None:
        await websocket.accept()
        # No await between subscribe and snapshot, so no event is lost or sent twice.
        queue = hub.subscribe()
        history = hub.snapshot()
        try:
            await websocket.send_json({"type": "snapshot", "events": history, "state": state()})
            tasks = {asyncio.create_task(pump(websocket, queue)), asyncio.create_task(receive(websocket))}
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            for task in done:
                exc = task.exception()
                if exc is not None and not isinstance(exc, WebSocketDisconnect):
                    log.warning("websocket closed: %s", exc)
        finally:
            hub.unsubscribe(queue)

    return app
