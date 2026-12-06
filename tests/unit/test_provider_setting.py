"""Which provider `serve` uses: the flag, else the personal setting, and training never on the API."""
import json

import pytest

from secondchair import cli, usersettings


@pytest.fixture
def settings(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    monkeypatch.setattr(usersettings, "default_path", lambda: path)
    return path


def provider(argv):
    return cli._provider(cli._build_parser().parse_args(["serve", *argv]))


def test_without_a_setting_answers_come_from_the_cli(settings):
    assert provider([]) == "claude-cli"


def test_the_personal_setting_chooses_the_api(settings):
    settings.write_text(json.dumps({"provider": "api"}))
    assert provider([]) == "api"


def test_the_flag_wins_over_the_setting(settings):
    settings.write_text(json.dumps({"provider": "api"}))
    assert provider(["--provider", "claude-cli"]) == "claude-cli"


def test_training_stays_on_the_subscription_whatever_the_setting(settings):
    settings.write_text(json.dumps({"provider": "api"}))
    assert provider(["--purpose", "training"]) == "claude-cli"


def test_an_unknown_value_falls_back_to_the_cli(settings):
    settings.write_text(json.dumps({"provider": "openai"}))
    assert provider([]) == "claude-cli"
