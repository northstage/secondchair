"""Nothing that spends API money runs by accident: the paid scripts and live tests need an explicit flag, a plain
dispatch of the workflow (a serve or mac run) never starts the live job, and Opus is not a default."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from secondchair.answer.cost import SPEND_ENV, spend_allowed

ROOT = Path(__file__).resolve().parents[2]


def test_spending_is_off_unless_the_flag_is_exactly_one(monkeypatch):
    monkeypatch.delenv(SPEND_ENV, raising=False)
    assert not spend_allowed()
    for value in ("", "0", "true", "yes"):
        monkeypatch.setenv(SPEND_ENV, value)
        assert not spend_allowed()
    monkeypatch.setenv(SPEND_ENV, "1")
    assert spend_allowed()


@pytest.mark.parametrize("script", ["scripts/quality_eval.py", "scripts/kb_rewrite_pilot.py"])
def test_paid_scripts_refuse_without_the_flag_and_make_no_request(script):
    env = {k: v for k, v in os.environ.items() if k != SPEND_ENV and not k.startswith("ANTHROPIC_")}
    env["HOME"] = str(ROOT / "reports")                       # no key file is found, nothing could be sent anyway
    done = subprocess.run([sys.executable, script], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 2 and SPEND_ENV in done.stderr


def test_the_live_job_runs_only_when_asked_and_opus_is_not_a_default():
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    live = workflow.split("\n  live:\n", 1)[1].split("\n  quality:", 1)[0] if "\n  live:\n" in workflow else ""
    assert "if: inputs.live" in live and "workflow_dispatch" not in live.split("steps:")[0]
    assert "      live:\n        description:" in workflow
    assert "opus" not in (ROOT / "tests/live/test_live_smoke.py").read_text(encoding="utf-8").split("MODELS =", 1)[1].split("\n", 1)[0]
