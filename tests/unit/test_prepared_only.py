"""Prepared answers only (issue 20): no question text may reach a model when the setting is on."""
import asyncio

from fastapi.testclient import TestClient

from secondchair.answer.provider import NoModelProvider
from secondchair.server import Config, create_app


def test_no_model_provider_only_reports_that_there_is_no_answer():
    async def run():
        return [e async for e in NoModelProvider().stream("What is a pod?", "en", [])]

    events = asyncio.run(run())
    assert [e.kind for e in events] == ["error"] and "No prepared answer" in events[0].value


def test_setting_is_off_by_default_and_shows_in_state(tmp_path):
    app = create_app(Config(settings_path=str(tmp_path / "settings.json"), transcript_dir=str(tmp_path / "t"),
                            calls_path=str(tmp_path / "calls.json")))
    with TestClient(app) as client:
        assert client.get("/api/settings").json()["prepared_only"] is False
        assert client.get("/api/state").json()["prepared_only"] is False
        assert client.post("/api/settings", json={"prepared_only": True}).json()["prepared_only"] is True
        assert client.get("/api/state").json()["prepared_only"] is True

