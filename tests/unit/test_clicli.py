"""The Claude CLI provider, against a fake `claude` (a small Python script that speaks stream-json): the same events as
the API provider, the API variables are removed from its environment, a spare process is reused, and a missing login
becomes one clear sentence."""
import asyncio
import json
import sys
import textwrap

import pytest

from secondchair.answer.clicli import NO_THINKING_ENV, NOT_LOGGED_IN, STRIPPED_ENV, ClaudeCliProvider, check_cli, cli_env
from tests.fakes.anthropic_server import DEFAULT_ANSWER
from tests.unit.test_provider import CANDIDATES, ORDER, QUESTION

FAKE = textwrap.dedent('''
    import json, os, sys
    log = os.environ["FAKE_LOG"]
    def note(**row):
        with open(log, "a") as f:
            f.write(json.dumps(row) + "\\n")
    if "auth" in sys.argv:
        print(json.dumps({"loggedIn": os.environ.get("FAKE_LOGIN", "1") == "1"}))
        sys.exit(0)
    note(started=True, api_vars=[k for k in os.environ if k.startswith("ANTHROPIC_")], argv=sys.argv[1:])
    for line in sys.stdin:
        message = json.loads(line)
        note(asked=message["message"]["content"][:40])
        if os.environ.get("FAKE_LOGIN", "1") != "1":
            print(json.dumps({"type": "result", "is_error": True, "result": "Not logged in \\u00b7 Please run /login"}), flush=True)
            sys.exit(1)
        text = json.dumps(json.loads(os.environ["FAKE_ANSWER"]))
        for i in range(0, len(text), 30):
            print(json.dumps({"type": "stream_event", "event": {"type": "content_block_delta",
                  "delta": {"type": "text_delta", "text": text[i:i + 30]}}}), flush=True)
        print(json.dumps({"type": "result", "is_error": False, "stop_reason": "end_turn",
              "usage": {"input_tokens": 12, "output_tokens": 34, "cache_read_input_tokens": 5},
              "modelUsage": {"claude-sonnet-5-5": {}}}), flush=True)
        break
''')


@pytest.fixture
def fake(tmp_path, monkeypatch):
    script = tmp_path / "fakeclaude.py"
    script.write_text(FAKE)
    log = tmp_path / "log.jsonl"
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("FAKE_ANSWER", json.dumps(DEFAULT_ANSWER))
    monkeypatch.delenv("FAKE_LOGIN", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-must-not-reach-the-cli")
    monkeypatch.setenv("SECONDCHAIR_API_KEY", "sk-must-not-reach-the-cli")

    def rows():
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    return [sys.executable, str(script)], rows


async def collect(provider):
    return [event async for event in provider.stream(QUESTION, "en", CANDIDATES)]


async def test_same_events_as_the_api_provider_and_no_api_variables(fake):
    command, rows = fake
    provider = ClaudeCliProvider("claude-sonnet-5-5", command=command, retries=0)
    try:
        events = await collect(provider)
    finally:
        await provider.aclose()
    assert [e.kind for e in events] == ORDER
    assert events[0].value == DEFAULT_ANSWER["headline"]
    done = events[-1].value
    assert done["usage"]["output_tokens"] == 34 and done["usage"]["cache_read_input_tokens"] == 5
    assert done["model"] == "claude-sonnet-5-5"
    first = rows()[0]
    assert first["api_vars"] == []                                 # the CLI can never bill an API key
    assert "--no-session-persistence" in first["argv"] and "--system-prompt" in first["argv"]
    assert "--tools" in first["argv"] and "--model" in first["argv"]


async def test_a_warm_spare_is_used_and_replaced(fake):
    command, rows = fake
    provider = ClaudeCliProvider("claude-sonnet-5-5", command=command, retries=0)
    try:
        await provider.warm("en")
        for _ in range(100):                                        # the fake process needs a moment to write its row
            if any(r.get("started") for r in rows()):
                break
            await asyncio.sleep(0.05)
        assert len([r for r in rows() if r.get("started")]) == 1
        events = await collect(provider)
        assert events[-1].kind == "done"
        await asyncio.sleep(0.5)
        assert provider._spare is not None                          # the next question's process is already starting
    finally:
        await provider.aclose()
    assert provider._spare is None
    await provider.prewarm("anything")                              # after Stop nothing is started again
    assert provider._spare is None


async def test_a_missing_login_is_one_clear_sentence_and_is_not_retried(fake, monkeypatch):
    command, rows = fake
    monkeypatch.setenv("FAKE_LOGIN", "0")
    provider = ClaudeCliProvider("claude-sonnet-5-5", command=command, retries=1)
    try:
        events = await collect(provider)
    finally:
        await provider.aclose()
    assert [e.kind for e in events] == ["error"] and events[0].value == NOT_LOGGED_IN
    assert len([r for r in rows() if r.get("asked")]) == 1


async def test_check_cli_reports_login_without_a_model_call(fake, monkeypatch):
    command, rows = fake
    assert await check_cli(command) is None
    monkeypatch.setenv("FAKE_LOGIN", "0")
    assert await check_cli(command) == NOT_LOGGED_IN
    assert rows() == []                                             # only `auth status` ran, no question was asked


def test_the_environment_drops_every_api_variable():
    env = cli_env({**{name: "x" for name in STRIPPED_ENV}, "HOME": "/h", "CLAUDE_CODE_OAUTH_TOKEN": "t"})
    assert env == {"HOME": "/h", "CLAUDE_CODE_OAUTH_TOKEN": "t", **NO_THINKING_ENV}      # and thinking is off, as on the API path


def test_start_checks_the_cli_not_the_api_key_when_the_provider_is_the_cli(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from secondchair.server import Config, create_app
    from tests.unit.test_pipelinesys import factory

    monkeypatch.setenv("SECONDCHAIR_API_KEY", "sk-test")
    api_asked = []

    async def api(key):
        api_asked.append(key)

    async def cli():
        return NOT_LOGGED_IN

    config = Config(settings_path=str(tmp_path / "s.json"), calls_path=str(tmp_path / "c.json"), mode="interview",
                    provider="claude-cli", interview_log_dir=str(tmp_path / "i"), transcript_dir=str(tmp_path / "t"),
                    assume_consent=True)
    with TestClient(create_app(config, pipeline_factory=factory, key_check=api, cli_check=cli)) as client:
        started = client.post("/api/start", json={}).json()
    assert started["key_problem"] == NOT_LOGGED_IN and started["provider"] == "claude-cli"
    assert api_asked == []
