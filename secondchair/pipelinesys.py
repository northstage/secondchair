"""Optional link to a pipeline system that keeps interviews (a small HTTP API, see the README).

Off unless defined: with no `pipeline.json` (or SECONDCHAIR_PIPELINE_URL) and no token, `load()` returns None, no
request is ever made and the dashboard shows nothing about it. The token comes from SECONDCHAIR_PIPELINE_TOKEN or the
file ~/.config/secondchair/pipeline_token (mode 600); it is never logged and never sent to the dashboard.

Interview metadata is read, and so is the shared list of upcoming calls (`calls`, `put_call`, `delete_call`: title, time,
meeting link and the like, written with the optional calls-only token). Only interview metadata is read otherwise. Written back are the assessment text the user approved (went_well, went_wrong) and,
when the user picks them, the outcome and the next step of the call. When a session was started from a pipeline call,
the numbers of the session (answers, minutes, slow answers) go to the process timeline when it ends.
Session transcripts and answers never leave the machine, with one opt-in exception: with the setting
`upload_transcripts` on, the whole-call transcript of a session linked to a pipeline interview is uploaded when the
session ends (`upload_transcript`), so other Claude sessions can read it by interview id. The pipeline keeps one
transcript per interview (replaced on each upload) for 90 days. Questions and answers are not part of it.
"""
from __future__ import annotations

import json
import os
import re
import stat
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode, urlparse

from secondchair import callplan, icalfeed

URL_ENV = "SECONDCHAIR_PIPELINE_URL"
TOKEN_ENV = "SECONDCHAIR_PIPELINE_TOKEN"
CALLS_TOKEN_ENV = "SECONDCHAIR_PIPELINE_CALLS_TOKEN"     # a token that may only write the shared calls list
CALL_ID = re.compile(r"^[A-Za-z0-9_.:@-]{1,128}$")
INTERVIEW_ID = re.compile(r"^int_[0-9a-f]{8,32}$")
ITEM_ID = re.compile(r"^itm_[0-9a-f]{8,32}$")
EVENT_MAX = 500
WRITABLE = ("went_well", "went_wrong")
OUTCOMES = ("pending", "next_round", "rejected", "withdrawn_by_me")   # values the pipeline already holds
NEXT_STEP_MAX = 300
FEEDBACK_SOURCE = "self-assessment"
TEXT_MAX = 2000
TRANSCRIPT_MAX = 1_000_000      # bytes of text the pipeline takes per interview (413 above); a one-hour call is a few hundred KB


def config_dir() -> Path:
    return Path.home() / ".config" / "secondchair"


class PipelineError(RuntimeError):
    """The pipeline did not answer as expected (network, login, unknown interview).

    `retryable` is true for a failure that may pass by itself (the pipeline cannot be reached, or answered 5xx)."""

    def __init__(self, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True)
class PipelineSystem:
    url: str
    token: str
    opener: Callable[..., Any] = urllib.request.urlopen
    calls_token: str | None = None      # writes the shared calls list; the reader token only reads it

    def __repr__(self) -> str:      # keeps the token out of logs and tracebacks
        return f"PipelineSystem(url={self.url!r})"

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None, token: str | None = None) -> Any:
        return self._send(method, path, json.dumps(body).encode() if body is not None else None, "application/json", token)

    def _send(self, method: str, path: str, data: bytes | None, content_type: str, token: str | None = None) -> Any:
        request = urllib.request.Request(
            f"{self.url}/api/v1{path}", method=method, data=data,
            headers={"Authorization": f"Bearer {token or self.token}", "Content-Type": content_type,
                     "User-Agent": "secondchair/1.0"})
        try:
            return json.loads(self.opener(request, timeout=15).read() or b"{}")
        except urllib.error.HTTPError as exc:
            raise PipelineError(f"the pipeline answered {exc.code}", retryable=exc.code >= 500) from exc
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise PipelineError("the pipeline cannot be reached", retryable=True) from exc

    def interviews(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        query = urlencode({"from": start.astimezone().isoformat(), "to": end.astimezone().isoformat()})
        data = self._call("GET", f"/interviews?{query}")
        rows = data.get("interviews", data) if isinstance(data, dict) else data
        return [r for r in rows if isinstance(r, dict) and INTERVIEW_ID.match(str(r.get("id", "")))]

    def processes(self) -> dict[str, dict[str, Any]]:
        """Open processes (one application with all its calls) by item id; the step and the state of each."""
        data = self._call("GET", "/processes")
        rows = data.get("processes", data) if isinstance(data, dict) else data
        return {str(r["id"]): r for r in rows if isinstance(r, dict) and ITEM_ID.match(str(r.get("id", "")))}

    def interview(self, interview_id: str) -> dict[str, Any]:
        if not INTERVIEW_ID.match(interview_id):
            raise ValueError("not an interview id")
        return self._call("GET", f"/interviews/{interview_id}")

    def write_assessment(self, interview_id: str, went_well: str, went_wrong: str,
                         outcome: str | None = None, next_step: str | None = None) -> dict[str, Any]:
        """Store the user's own assessment, and the outcome and next step when given. Nothing else is touched.

        An outcome other than pending also marks the call as done."""
        if not INTERVIEW_ID.match(interview_id):
            raise ValueError("not an interview id")
        fields: dict[str, Any] = {"went_well": went_well.strip()[:TEXT_MAX], "went_wrong": went_wrong.strip()[:TEXT_MAX],
                                  "feedback_source": FEEDBACK_SOURCE}
        if outcome is not None:
            if outcome not in OUTCOMES:
                raise ValueError("unknown outcome")
            fields["outcome"] = outcome
            if outcome != "pending":
                fields["status"] = "done"
        if next_step is not None:
            fields["next_step"] = next_step.strip()[:NEXT_STEP_MAX]
        return self._call("PATCH", f"/interviews/{interview_id}", fields)


    def upload_transcript(self, interview_id: str, text: str, language: str | None = None) -> None:
        """Store the transcript of a call (PUT /interviews/{id}/transcript, reader or admin token).

        The pipeline keeps one per interview and replaces it on each upload, so the caller sends the whole call."""
        if not INTERVIEW_ID.match(interview_id):
            raise ValueError("not an interview id")
        if len(text.encode("utf-8")) > TRANSCRIPT_MAX:
            raise PipelineError("the transcript is larger than the pipeline accepts")
        body: dict[str, Any] = {"text": text}
        if language in ("en", "de", "it"):
            body["language"] = language
        self._call("PUT", f"/interviews/{interview_id}/transcript", body)

    def calls(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        """The shared list of upcoming calls (GET /calls), every namespace; rows without a usable id are dropped."""
        query = urlencode({"from": start.astimezone().isoformat(), "to": end.astimezone().isoformat()})
        data = self._call("GET", f"/calls?{query}")
        rows = data.get("calls", data) if isinstance(data, dict) else data
        return [r for r in rows if isinstance(r, dict) and CALL_ID.match(str(r.get("id", "")))]

    def put_call(self, call_id: str, call: dict[str, Any]) -> None:
        """Create or replace one shared call under a caller-chosen id (PUT /calls/{id}); idempotent."""
        if not CALL_ID.match(call_id):
            raise ValueError("not a call id")
        self._call("PUT", f"/calls/{call_id}", call, self.calls_token)

    def delete_call(self, call_id: str) -> None:
        if not CALL_ID.match(call_id):
            raise ValueError("not a call id")
        self._call("DELETE", f"/calls/{call_id}", None, self.calls_token)

    def add_session_event(self, interview_id: str, detail: str) -> dict[str, Any]:
        """Add a line to the timeline of the process the interview belongs to. Numbers only, written by the caller."""
        row = self.interview(interview_id)
        item_id = str(row.get("item_id") or (row.get("item") or {}).get("id") or "")
        if not ITEM_ID.match(item_id):
            raise PipelineError("the interview has no process")
        return self._call("POST", f"/items/{item_id}/events", {"type": "interview", "detail": detail[:EVENT_MAX]})


def load(directory: Path | None = None, env: dict[str, str] | None = None) -> PipelineSystem | None:
    """The configured pipeline, or None when none is defined (the normal case)."""
    env = os.environ if env is None else env
    directory = directory or config_dir()
    url = (env.get(URL_ENV) or "").strip()
    try:
        if not url and (directory / "pipeline.json").is_file():
            url = str(json.loads((directory / "pipeline.json").read_text(encoding="utf-8")).get("url", "")).strip()
    except (OSError, ValueError):
        return None
    token = (env.get(TOKEN_ENV) or "").strip()
    token_file = directory / "pipeline_token"
    if not token and token_file.is_file():
        if os.name == "posix" and token_file.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            return None                      # a token other users can read is not used
        token = token_file.read_text(encoding="utf-8").strip()
    calls_token = (env.get(CALLS_TOKEN_ENV) or "").strip()
    calls_file = directory / "pipeline_calls_token"
    if not calls_token and calls_file.is_file() and not (os.name == "posix" and calls_file.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO)):
        calls_token = calls_file.read_text(encoding="utf-8").strip()
    parsed = urlparse(url)
    local = parsed.hostname in ("localhost", "127.0.0.1")
    if not url or not token or not parsed.netloc or (parsed.scheme != "https" and not (local and parsed.scheme == "http")):
        return None
    return PipelineSystem(url.rstrip("/"), token, calls_token=calls_token or None)


# ------------------------------------------------------------------ shaping what the pipeline returns

def _local(stamp: str | None) -> datetime | None:
    if not stamp:
        return None
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
    except ValueError:
        return None


SECTION = re.compile(r"^#{2,3}\s+(.+?)\s*$")
BULLET = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.+?)\s*$")


def prep_sections(prep: str | None) -> dict[str, list[str]]:
    """The prep note of a call by section: "## Likely questions" and its bullets become {"likely questions": [...]}.

    The pipeline stores prep as Markdown with fixed ## sections (Rules, Likely questions, Pitch, Fit and gaps, Do not
    volunteer, Ask, After the call). Text outside a bullet is kept as one line. Nothing here leaves the machine."""
    out: dict[str, list[str]] = {}
    current = None
    for line in (prep or "").splitlines():
        head = SECTION.match(line)
        if head:
            current = head.group(1).strip().lower()
            out.setdefault(current, [])
        elif current and line.strip():
            bullet = BULLET.match(line)
            out[current].append((bullet.group(1) if bullet else line.strip())[:300])
    return out


_LIKELY_LANGUAGE = re.compile(r"\b(?:likely|(?:call|interview|meeting|screen) (?:is|will be) (?:held )?in)\s+(german|italian|english)\b", re.I)
_LANGUAGE_CODE = {"german": "de", "italian": "it", "english": "en"}


def language_from(prep: str | None) -> str | None:
    """"Likely German" in the prep note sets the language of the call; nothing said, nothing set."""
    found = _LIKELY_LANGUAGE.search(prep or "")
    return _LANGUAGE_CODE[found.group(1).lower()] if found else None


def process_label(process: dict[str, Any] | None) -> str | None:
    """"Step 2 of 4 · Hiring manager" for a process, falling back to what the state alone says."""
    if not process:
        return None
    step = process.get("step") or {}
    label = step.get("label") or ""
    if step.get("no") and step.get("total"):
        return f"Step {step['no']} of {step['total']}" + (f" · {label}" if label else "")
    return label or None


_AT_COMPANY = re.compile(r"\b(?:at|@)\s+([A-Z][\w&.\-]*(?:\s+[A-Z][\w&.\-]*){0,2})")


def company_of(item: dict[str, Any], people: list[str]) -> str | None:
    """The company of an application. The pipeline's field is sometimes the recruiter (a name that is also on the call):
    then the "... at Acme" of the title, else nothing."""
    name = str(item.get("company") or "").strip()
    if name and name.lower() not in {p.lower() for p in people}:
        return name
    found = _AT_COMPANY.search(str(item.get("display_title") or item.get("title") or ""))
    return found.group(1) if found and found.group(1).lower() not in {p.lower() for p in people} else None


_NOT_A_TITLE = re.compile(r"\bvia linkedin\b|just messaged you|^\s*(?:re|fwd?)\s*:", re.I)


def call_title(item: dict[str, Any], row: dict[str, Any], people: list[str]) -> str:
    """The title of an application, unless it is an e-mail or message subject that got in as one: then what the call itself says."""
    title = str(item.get("title") or "").strip()
    if title and not _NOT_A_TITLE.search(title):
        return title
    parts = [f"Round {row['round']}" if row.get("round") else "", ", ".join(people[:2])]
    return "Interview" + (": " + " · ".join(p for p in parts if p) if any(parts) else "")


def to_event(row: dict[str, Any], process: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """An interview of the pipeline as an entry of the Upcoming list."""
    start, end = _local(row.get("starts_at")), _local(row.get("ends_at"))
    if start is None or row.get("status") in ("cancelled", "done"):
        return None
    url = row.get("meeting_url") or ""
    platform = icalfeed.meeting_link(url)[1]
    item = row.get("item") or {}
    round_ = f"round {row['round']}" if row.get("round") else ""
    detail = ", ".join(x for x in (round_, row.get("kind") or "") if x)
    people = callplan.names_from(row.get("interviewers"))
    spoken = language_from(row.get("prep"))
    return {**({"language": spoken} if spoken else {}), "id": row["id"], "company": company_of(item, people), "title": call_title(item, row, people), "detail": detail + (" · with " + ", ".join(people[:3]) if people else ""), "start": start.isoformat(timespec="minutes"),
            "end": end.isoformat(timespec="minutes") if end else None, "url": url or None, "platform": platform,
            "location": "", "description": "\n".join(x for x in (detail, row.get("prep") or "") if x)[:4000],
            "attendees": [], "suggested_mode": "interview", "source": "pipeline", "interview_id": row["id"],
            "process": process_label(process), "likely_questions": prep_sections(row.get("prep")).get("likely questions", [])[:30],
            "interviewers": people, "technical": callplan.technical_from(row.get("kind"), row.get("prep")),
            "vocabulary": callplan.vocabulary(people, callplan.company_term(item.get("company")))}


def aware(stamp: str, zone: str | None = None) -> datetime:
    """A call time as an aware datetime. A time without an offset is wall-clock time in `zone` (an IANA name such as
    Europe/Zurich), else in this machine's zone. Raises ValueError for a stamp or zone that does not parse."""
    when = datetime.fromisoformat(stamp.strip().replace("Z", "+00:00"))
    if when.tzinfo is not None:
        return when
    if zone:
        try:
            return when.replace(tzinfo=ZoneInfo(zone))
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown time zone {zone!r}") from exc
    return when.astimezone()                 # a naive datetime is read as this machine's local time


def _utc(stamp: str) -> str:
    """A call time as UTC with a Z: the pipeline reads a time without one as UTC, so a local 09:10 would show an hour late."""
    try:
        when = aware(stamp)
    except ValueError:
        return stamp
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def call_body(call: dict[str, Any], namespace: str = "manual", source: str = "secondchair") -> dict[str, Any]:
    """A call added in secondchair (the CallIn fields) as the body of PUT /calls/{id}."""
    body = {"title": call["title"], "start": _utc(call["start"]), "namespace": call.get("namespace") or namespace, "source": source,
            "vocabulary": call.get("vocabulary") or [], "technical": call.get("technical")}
    for key in ("url", "language", "interviewers"):
        if call.get(key):
            body[key] = call[key]
    if call.get("note"):
        body["note"] = call["note"]
    return body


def shared_event(row: dict[str, Any]) -> dict[str, Any] | None:
    """A call of the shared list as an entry of the Upcoming list; None when it has no usable start or title."""
    start, end = _local(row.get("start")), _local(row.get("end"))
    title = str(row.get("title") or "").strip()
    if start is None or not title:
        return None
    url = row.get("url") or ""
    people = callplan.names_from(row.get("interviewers"))
    language = row.get("language") if row.get("language") in ("en", "de", "it") else None
    return {**({"language": language} if language else {}), "id": row["id"], "title": title,
            "start": start.isoformat(timespec="minutes"), "end": end.isoformat(timespec="minutes") if end else None,
            "url": url or None, "platform": icalfeed.meeting_link(url)[1], "location": "",
            "description": str(row.get("note") or "")[:4000], "attendees": [], "suggested_mode": icalfeed.suggest_mode(title),
            "source": "shared", "namespace": str(row.get("namespace") or ""), "interviewers": people,
            "technical": row.get("technical") if isinstance(row.get("technical"), bool) else None,
            "vocabulary": callplan.vocabulary(row.get("vocabulary") or [], people)}


def candidates(rows: list[dict[str, Any]], started: datetime) -> list[dict[str, Any]]:
    """Interviews a session that began at `started` (local time) may belong to: it started up to 30 minutes before an
    interview began and not later than 90 minutes after its planned end (interviews run over)."""
    found = []
    for row in rows:
        start, end = _local(row.get("starts_at")), _local(row.get("ends_at"))
        if start is None:
            continue
        if start - timedelta(minutes=30) <= started <= (end or start + timedelta(hours=1)) + timedelta(minutes=90):
            found.append(row)
    return found


def summary(row: dict[str, Any]) -> dict[str, Any]:
    """What the session page shows of an interview."""
    item = row.get("item") or {}
    return {k: row.get(k) for k in ("id", "round", "kind", "starts_at", "ends_at", "interviewers", "status", "outcome",
                                    "went_well", "went_wrong", "next_step", "permalink")} | {"title": item.get("title")}
