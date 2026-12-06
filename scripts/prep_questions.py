#!/usr/bin/env python3
"""Make a practice question set from the Likely questions of the upcoming pipeline calls (run on the Mac, desktop session).

  .venv/bin/python scripts/prep_questions.py [--out FILE] [--model claude-sonnet-5-5]
  .venv/bin/python scripts/overnight.py run --questions FILE --name prep   # then grade and report as usual

Reads the calls from the local server (`/api/upcoming`), so the pipeline token never leaves the server. Enrichment runs
through the Claude CLI on the subscription. The file holds interview content: it stays under ~/Documents, is never
committed, and this script prints only counts."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from secondchair.answer.clicli import cli_env, find_cli  # noqa: E402
from secondchair.prepset import build_items, parse_enrichment, prompt_for  # noqa: E402

DEFAULT_OUT = Path.home() / "Documents/secondchair/overnight/from-pipeline.json"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--model", default="claude-sonnet-5-5")
    args = parser.parse_args()
    cli = find_cli()
    if not cli:
        raise SystemExit("claude CLI not found")
    events = json.load(urllib.request.urlopen(f"{args.url}/api/upcoming", timeout=30))["events"]
    items = []
    for event in events:
        questions = event.get("likely_questions") or []
        if event.get("source") != "pipeline" or not questions:
            continue
        out = subprocess.run([*cli, "-p", "--model", args.model, "--tools", "", "--no-session-persistence", "--setting-sources", "",
                              prompt_for(questions)], capture_output=True, text=True, env=cli_env(), timeout=180)
        items += build_items(event["interview_id"], questions, parse_enrichment(out.stdout, len(questions)))
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    out_path.chmod(0o600)
    kinds = {k: sum(i["kind"] == k for i in items) for k in ("technical", "behavioural", "logistics")}
    print(f"{len(items)} questions from {len({i['interview'] for i in items})} calls -> {out_path} {kinds}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
