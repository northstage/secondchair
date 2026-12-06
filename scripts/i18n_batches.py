#!/usr/bin/env python3
"""Pick the KB entries that get a German and Italian layer first, and cut them into batches for translators.

  python scripts/i18n_batches.py OUT_DIR [--count 300] [--batch 20] [--extra-ids FILE]

Order: the entries behind the simulation questions (so the gain can be measured), then `--extra-ids` (one id per line,
for example the entries linked to a tailored question set), then the other technical entries, an equal share per
priority topic, picked with a fixed seed. Behavioural entries and entries that need personal experience are left out:
the candidate answers those on a live call. Writes OUT_DIR/in-NN.jsonl (English entries) and OUT_DIR/ids.txt.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRIORITY = ["kubernetes", "linux", "networking", "ansible", "security", "terraform", "aws", "ci-cd", "docker",
            "observability-sre", "git", "system-design", "devops-practices", "databases", "incidents", "coding"]
FIELDS = ["id", "topic", "question", "aliases", "keywords", "headline", "bullets", "approach", "detail"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out")
    parser.add_argument("--count", type=int, default=300)
    parser.add_argument("--batch", type=int, default=20)
    parser.add_argument("--extra-ids")
    args = parser.parse_args()
    entries = {}
    for path in sorted((ROOT / "kb/entries").glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                entry = json.loads(line)
                entries.setdefault(entry["id"], entry)
    done = {json.loads(line)["id"] for path in (ROOT / "kb/i18n").glob("*.jsonl") for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}

    def eligible(entry: dict) -> bool:
        return entry["type"] != "behavioral" and not entry.get("needs_experience") and entry["id"] not in done

    chosen: list[str] = []
    wanted = [q["id"] for q in json.loads((ROOT / "tests/overnight/questions.json").read_text(encoding="utf-8"))]
    if args.extra_ids:
        wanted += [line.strip() for line in Path(args.extra_ids).read_text(encoding="utf-8").splitlines() if line.strip()]
    for entry_id in wanted:
        if entry_id in entries and eligible(entries[entry_id]) and entry_id not in chosen:
            chosen.append(entry_id)
    rng = random.Random(7)
    pools = {t: [e["id"] for e in entries.values() if e["topic"] == t and eligible(e) and e["id"] not in chosen] for t in PRIORITY}
    for pool in pools.values():
        rng.shuffle(pool)
    while len(chosen) < args.count and any(pools.values()):
        for topic in PRIORITY:
            if pools[topic] and len(chosen) < args.count:
                chosen.append(pools[topic].pop())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "ids.txt").write_text("\n".join(chosen) + "\n", encoding="utf-8")
    for n in range(0, len(chosen), args.batch):
        lines = [json.dumps({k: entries[i].get(k) for k in FIELDS}, ensure_ascii=False) for i in chosen[n:n + args.batch]]
        (out / f"in-{n // args.batch + 1:02d}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(chosen)} entries in {-(-len(chosen) // args.batch)} batches")
    return 0


if __name__ == "__main__":
    sys.exit(main())
