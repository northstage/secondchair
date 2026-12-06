#!/usr/bin/env python3
"""Check kb/entries/*.jsonl against the schema and readability budgets in kb/README.md."""
import json
import re
import sys
from pathlib import Path

TOPICS = {"kubernetes", "aws", "terraform", "observability-sre", "incidents", "ci-cd", "linux",
          "networking", "behavioral", "coding", "ansible", "docker", "security", "databases",
          "system-design", "git", "devops-practices", "gpu-ml-infra"}
TYPES = {"concept", "troubleshooting", "design", "incident", "behavioral", "coding"}
REQUIRED = ["id", "topic", "type", "question", "aliases", "keywords", "headline", "bullets", "detail",
            "commands", "followups", "needs_experience", "sources", "status"]


def words(text):
    return len(re.sub(r"\*\*", "", text).split())


def check(entry, where):
    errors = []
    for key in REQUIRED:
        if key not in entry:
            errors.append(f"{where}: missing {key}")
    if errors:
        return errors
    if entry["topic"] not in TOPICS:
        errors.append(f"{where}: unknown topic {entry['topic']}")
    if entry["type"] not in TYPES:
        errors.append(f"{where}: unknown type {entry['type']}")
    if words(entry["headline"]) > 12:
        errors.append(f"{where}: headline over 12 words ({words(entry['headline'])})")
    if not 1 <= len(entry["bullets"]) <= 3:
        errors.append(f"{where}: bullets must be 1 to 3")
    for bullet in entry["bullets"]:
        if words(bullet) > 12:
            errors.append(f"{where}: bullet over 12 words: {bullet}")
    if words(entry["detail"]) > 60:
        errors.append(f"{where}: detail over 60 words ({words(entry['detail'])})")
    approach = entry.get("approach")
    if approach is not None:
        if not 2 <= len(approach) <= 5:
            errors.append(f"{where}: approach must have 2 to 5 steps")
        for step in approach:
            if words(step) > 14:
                errors.append(f"{where}: approach step over 14 words: {step}")
    if len(entry["aliases"]) < 3:
        errors.append(f"{where}: need at least 3 aliases")
    if entry["status"] not in {"draft", "reviewed"}:
        errors.append(f"{where}: bad status")
    return errors


LANGUAGES = ("de", "it")
LAYER_LIMITS = {"headline": 15, "bullet": 15, "approach step": 18, "detail": 78}      # the English budgets times 1.3


def check_layers(layers, ids, where):
    """One line of kb/i18n/*.jsonl: both languages, the budgets times 1.3, English technical terms kept."""
    errors = []
    if layers.get("id") not in ids:
        return [f"{where}: unknown id {layers.get('id')}"]
    for language in LANGUAGES:
        layer = layers.get(language)
        if not layer:
            errors.append(f"{where}: missing {language}")
            continue
        missing = [key for key in ("question", "aliases", "headline", "bullets", "detail") if key not in layer]
        if missing:
            errors.append(f"{where}: {language} missing {', '.join(missing)}")
            continue
        if len(layer["aliases"]) < 3:
            errors.append(f"{where}: {language} needs at least 3 aliases")
        if words(layer["headline"]) > LAYER_LIMITS["headline"]:
            errors.append(f"{where}: {language} headline over {LAYER_LIMITS['headline']} words")
        if not 1 <= len(layer["bullets"]) <= 3 or any(words(b) > LAYER_LIMITS["bullet"] for b in layer["bullets"]):
            errors.append(f"{where}: {language} bullets: 1 to 3, at most {LAYER_LIMITS['bullet']} words each")
        if words(layer["detail"]) > LAYER_LIMITS["detail"]:
            errors.append(f"{where}: {language} detail over {LAYER_LIMITS['detail']} words")
        steps = layer.get("approach") or []
        if steps and (not 2 <= len(steps) <= 5 or any(words(x) > LAYER_LIMITS["approach step"] for x in steps)):
            errors.append(f"{where}: {language} approach: 2 to 5 steps, at most {LAYER_LIMITS['approach step']} words each")
    return errors


def main():
    root = Path(__file__).parent
    seen = set()
    errors = []
    count = 0
    for path in sorted((root / "entries").glob("*.jsonl")):
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if not line.strip():
                continue
            where = f"{path.name}:{number}"
            try:
                entry = json.loads(line)
            except json.JSONDecodeError as exc:
                errors.append(f"{where}: invalid JSON ({exc})")
                continue
            count += 1
            errors.extend(check(entry, where))
            if entry.get("id") in seen:
                errors.append(f"{where}: duplicate id {entry.get('id')}")
            seen.add(entry.get("id"))
    layer_count = 0
    for path in sorted((root / "i18n").glob("*.jsonl")):
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if line.strip():
                layer_count += 1
                try:
                    errors.extend(check_layers(json.loads(line), seen, f"i18n/{path.name}:{number}"))
                except json.JSONDecodeError as exc:
                    errors.append(f"i18n/{path.name}:{number}: invalid JSON ({exc})")
    for message in errors:
        print(message)
    if layer_count:
        print(f"{layer_count} German and Italian layers")
    print(f"{count} entries, {len(errors)} problems")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
