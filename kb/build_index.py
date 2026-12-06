#!/usr/bin/env python3
"""Build the fast lookup artifacts from kb/entries/*.jsonl into kb/build/ (standard library only).

kb/build/kb.sqlite  SQLite with an FTS5 (BM25) index over question, aliases, keywords, headline, bullets,
                    approach, detail and followups (the last three add vocabulary, see query.WEIGHTS), plus a plain table with the full entry as JSON, read by id.
kb/build/digest.txt One line per entry, 'id | topic | question | headline'. Small enough for the cached
                    prefix of a Claude call, so the model can name the id of the best entry.
kb/build/stats.json Entry counts per topic and type.

The entries stay the source of truth; the build directory is generated and not committed.
"""
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).parent
OUT = ROOT / "build"


def load_entries():
    entries = {}
    for path in sorted((ROOT / "entries").glob("*.jsonl")):
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if not line.strip():
                continue
            entry = json.loads(line)
            if entry["id"] in entries:
                print(f"skip duplicate id {entry['id']} ({path.name}:{number})", file=sys.stderr)
                continue
            entries[entry["id"]] = entry
    for path in sorted((ROOT / "i18n").glob("*.jsonl")):          # German and Italian layers, kept apart from the English entries
        for line in path.read_text().splitlines():
            if line.strip():
                merge_layers(entries, json.loads(line))
    return entries


def merge_layers(entries, layers):
    """Add the German and Italian layers of one entry: `i18n` (the answer) and `aliases_i18n` (how it is asked)."""
    entry = entries.get(layers["id"])
    if entry is None:
        return
    for language in ("de", "it"):
        layer = layers.get(language)
        if layer:
            entry.setdefault("i18n", {})[language] = {k: layer[k] for k in ("headline", "bullets", "approach", "detail") if k in layer}
            entry.setdefault("aliases_i18n", {})[language] = [layer["question"], *layer.get("aliases", [])]


def build():
    entries = load_entries()
    OUT.mkdir(exist_ok=True)
    db_path = OUT / "kb.sqlite"
    if db_path.exists():
        db_path.unlink()
    db = sqlite3.connect(db_path)
    db.execute("CREATE TABLE entries (id TEXT PRIMARY KEY, topic TEXT, type TEXT, status TEXT, body TEXT)")
    db.execute("CREATE VIRTUAL TABLE fts USING fts5(id UNINDEXED, question, aliases, keywords, headline, "
               "bullets, approach, detail, followups, aliases_de, aliases_it, tokenize='porter unicode61')")
    for entry in entries.values():
        db.execute("INSERT INTO entries VALUES (?,?,?,?,?)",
                   (entry["id"], entry["topic"], entry["type"], entry["status"],
                    json.dumps(entry, ensure_ascii=False, separators=(",", ":"))))
        db.execute("INSERT INTO fts VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (entry["id"], entry["question"],
                    " ; ".join(entry["aliases"]),
                    " ".join(entry["keywords"]), entry["headline"], " ".join(entry["bullets"]),
                    " ".join(entry.get("approach") or []), entry.get("detail", ""),
                    " ".join(entry.get("followups") or []),
                    " ; ".join((entry.get("aliases_i18n") or {}).get("de", [])), " ; ".join((entry.get("aliases_i18n") or {}).get("it", []))))
    db.commit()
    db.close()
    with (OUT / "digest.txt").open("w") as digest:
        for entry in sorted(entries.values(), key=lambda e: (e["topic"], e["id"])):
            digest.write(f"{entry['id']} | {entry['topic']} | {entry['question']} | {entry['headline']}\n")
    stats = {"entries": len(entries),
             "topics": dict(Counter(e["topic"] for e in entries.values())),
             "types": dict(Counter(e["type"] for e in entries.values())),
             "with_approach": sum(1 for e in entries.values() if e.get("approach"))}
    (OUT / "stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    print(f"{len(entries)} entries indexed -> {OUT}")


if __name__ == "__main__":
    build()
