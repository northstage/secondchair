#!/usr/bin/env python3
"""Measure the knowledge-base lookup on kb/eval/lookup_eval.jsonl (standard library only).

Usage (from kb/, after build_index.py):  python3 eval/run_eval.py [--json] [--query PATH] [--db PATH]

For each question the lookup returns candidates and a decision (prepared or live). Reported per language:
  top1 / top3          share of expected-entry questions whose entry is the first / one of the first 3 candidates
  prep_precision       of the questions decided prepared, share that point at the right entry
  prep_recall          share of the expected-entry questions decided prepared with the right entry
  false_prepared       share of off-topic questions (expected_id null) decided prepared
Each row has a split: 'dev' rows were used while tuning query.py, 'test' rows were not (hash of the entry id).
"""
import argparse
import importlib.util
import inspect
import json
import sys
from collections import defaultdict
from pathlib import Path

KB = Path(__file__).resolve().parent.parent
EVAL = KB / "eval" / "lookup_eval.jsonl"


def load_query(path):
    spec = importlib.util.spec_from_file_location("kb_query_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(query_path, db_path, language_aware=True, split="all"):
    query = load_query(query_path)
    bank = query.Bank(db_path)
    takes_language = "language" in inspect.signature(bank.lookup).parameters
    rows = [json.loads(line) for line in EVAL.read_text(encoding="utf-8").splitlines() if line.strip()]
    if split != "all":
        rows = [r for r in rows if r["split"] == split]
    stats = defaultdict(lambda: defaultdict(int))
    misses = []
    for row in rows:
        lang, expected = row["language"], row["expected_id"]
        if language_aware and takes_language:
            decision, found = bank.lookup(row["question"], k=3, language=lang)
        else:
            decision, found = bank.lookup(row["question"], k=3)
        ids = [c["id"] for c in found]
        top1 = ids[:1][0] if ids else None
        s = stats[lang]
        s["n"] += 1
        if decision == "prepared":
            s["prepared"] += 1
        if expected is None:
            s["off_topic"] += 1
            if decision == "prepared":
                s["false_prepared"] += 1
                misses.append(("FALSE-PREPARED", lang, row["question"], top1))
            continue
        s["on_topic"] += 1
        if top1 == expected:
            s["top1"] += 1
        if expected in ids:
            s["top3"] += 1
        elif len(misses) < 200:
            misses.append(("MISS-TOP3", lang, row["question"], expected))
        if decision == "prepared" and top1 == expected:
            s["prepared_correct"] += 1
        if decision == "prepared" and top1 != expected:
            misses.append(("WRONG-PREPARED", lang, row["question"], f"{top1} (want {expected})"))
    report = {}
    for lang in sorted(stats):
        s = stats[lang]
        pct = lambda a, b: round(100.0 * a / b, 1) if b else None
        report[lang] = {
            "n": s["n"], "on_topic": s["on_topic"], "off_topic": s["off_topic"],
            "top1": pct(s["top1"], s["on_topic"]), "top3": pct(s["top3"], s["on_topic"]),
            "prep_precision": pct(s["prepared_correct"], s["prepared"]),
            "prep_recall": pct(s["prepared_correct"], s["on_topic"]),
            "false_prepared": pct(s["false_prepared"], s["off_topic"]),
        }
    total = {k: sum(stats[l][k] for l in stats) for k in ("prepared", "prepared_correct", "on_topic", "off_topic", "false_prepared", "top1", "top3")}
    report["all"] = {
        "n": sum(stats[l]["n"] for l in stats),
        "on_topic": total["on_topic"], "off_topic": total["off_topic"], "top1": round(100.0 * total["top1"] / total["on_topic"], 1),
        "top3": round(100.0 * total["top3"] / total["on_topic"], 1),
        "prep_precision": round(100.0 * total["prepared_correct"] / total["prepared"], 1) if total["prepared"] else None,
        "prep_recall": round(100.0 * total["prepared_correct"] / total["on_topic"], 1),
        "false_prepared": round(100.0 * total["false_prepared"] / total["off_topic"], 1) if total["off_topic"] else None,
    }
    return report, misses


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--query", default=str(KB / "query.py"))
    ap.add_argument("--db", default=str(KB / "build" / "kb.sqlite"))
    ap.add_argument("--no-language", action="store_true", help="ignore per-language thresholds (baseline)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--split", choices=["all", "dev", "test"], default="all",
                    help="dev: used while tuning query.py; test: held out from tuning (see RESULTS.md)")
    ap.add_argument("--misses", type=int, default=0, help="print up to N misses")
    args = ap.parse_args()
    report, misses = run(args.query, args.db, language_aware=not args.no_language, split=args.split)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        cols = ["n", "on_topic", "off_topic", "top1", "top3", "prep_precision", "prep_recall", "false_prepared"]
        print("lang  " + "  ".join(f"{c:>14}" for c in cols))
        for lang, r in report.items():
            print(f"{lang:<5} " + "  ".join(f"{str(r[c]):>14}" for c in cols))
    for kind, lang, q, detail in misses[: args.misses]:
        print(f"  {kind:<15} {lang} {q!r} -> {detail}")


if __name__ == "__main__":
    main()
