"""The key check at Start: a clear sentence for each failure, nothing sent without a key, and Start still goes ahead."""
import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient

from secondchair.keycheck import check_key
from secondchair.server import Config, create_app


def reply(status, message):
    def handler(request):
        return httpx2.Response(status, json={"type": "error", "error": {"type": "invalid_request_error", "message": message}})
    return handler


def fake(handler):
    return anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler))


@pytest.mark.parametrize("status,message,expect", [
    (400, "Your credit balance is too low to access the Anthropic API.", "credit is used up"),
    (401, "invalid x-api-key", "refused"),
    (403, "forbidden", "no permission"),
    (500, "boom", "check failed"),
])
async def test_each_failure_gets_its_own_sentence(status, message, expect):
    problem = await check_key("sk-test", base_url="https://api.example.test", http_client=fake(reply(status, message)))
    assert problem is not None and expect in problem and "sk-test" not in problem


async def test_a_working_key_and_a_busy_account_are_fine():
    ok = fake(lambda request: httpx2.Response(200, json={
        "id": "m", "type": "message", "role": "assistant", "model": "x", "content": [{"type": "text", "text": "o"}],
        "stop_reason": "max_tokens", "usage": {"input_tokens": 1, "output_tokens": 1}}))
    assert await check_key("sk-test", base_url="https://api.example.test", http_client=ok) is None
    busy = fake(reply(429, "rate limited"))
    assert await check_key("sk-test", base_url="https://api.example.test", http_client=busy) is None


def test_start_warns_but_goes_ahead_and_state_carries_the_problem(tmp_path, monkeypatch):
    monkeypatch.setenv("SECONDCHAIR_API_KEY", "sk-test")
    asked = []

    async def empty(key):
        asked.append(key)
        return "The API credit is used up."

    config = Config(settings_path=str(tmp_path / "s.json"), calls_path=str(tmp_path / "c.json"), mode="interview",
                    interview_log_dir=str(tmp_path / "i"), transcript_dir=str(tmp_path / "t"), assume_consent=True)
    from tests.unit.test_pipelinesys import factory
    with TestClient(create_app(config, pipeline_factory=factory, key_check=empty)) as client:
        started = client.post("/api/start", json={})
        assert started.status_code == 200 and started.json()["key_problem"] == "The API credit is used up."
        assert asked == ["sk-test"]
        with client.websocket_connect("/ws") as ws:
            events = ws.receive_json()["events"]
        assert any(e.get("type") == "error" and "credit" in e.get("message", "") for e in events)


def test_no_key_means_no_request(tmp_path, monkeypatch):
    for name in ("SECONDCHAIR_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SECONDCHAIR_API_KEY_FILE", str(tmp_path / "missing"))
    asked = []

    async def never(key):
        asked.append(key)

    config = Config(settings_path=str(tmp_path / "s.json"), calls_path=str(tmp_path / "c.json"), mode="interview",
                    interview_log_dir=str(tmp_path / "i"), transcript_dir=str(tmp_path / "t"), assume_consent=True)
    from tests.unit.test_pipelinesys import factory
    with TestClient(create_app(config, pipeline_factory=factory, key_check=never)) as client:
        assert client.post("/api/start", json={}).status_code == 200
    assert asked == []
