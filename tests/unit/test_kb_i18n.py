"""German and Italian layers: merged from kb/i18n, found by German wording, shown in the asked language, budgets checked."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"kb_{name}", ROOT / "kb" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ENTRY = {"id": "k8s-pod", "topic": "kubernetes", "type": "concept", "question": "What is a Kubernetes pod?",
         "aliases": ["explain pods", "what is a pod", "pod basics"], "keywords": ["pod", "container"],
         "headline": "A pod is the smallest deployable unit.", "bullets": ["It wraps containers."], "detail": "It shares network and storage.",
         "commands": [], "followups": [], "needs_experience": False, "sources": [], "status": "draft"}
LAYERS = {"id": "k8s-pod",
          "de": {"question": "Was ist ein Kubernetes Pod?", "aliases": ["Erkläre Pods", "Was genau ist ein Pod", "Pod Grundlagen"],
                 "headline": "Ein Pod ist die kleinste Einheit.", "bullets": ["Er bündelt Container."], "approach": ["Erst die Definition", "Dann ein Beispiel"],
                 "detail": "Er teilt Netzwerk und Speicher."},
          "it": {"question": "Che cos'è un pod Kubernetes?", "aliases": ["Spiega i pod", "Cosa è un pod", "Basi dei pod"],
                 "headline": "Un pod è l'unità più piccola.", "bullets": ["Raggruppa i container."], "detail": "Condivide rete e storage."}}


def build_bank(tmp_path: Path):
    build_index, query = load("build_index"), load("query")
    (tmp_path / "entries").mkdir()
    (tmp_path / "i18n").mkdir()
    (tmp_path / "entries" / "a.jsonl").write_text(json.dumps(ENTRY) + "\n")
    (tmp_path / "i18n" / "a.jsonl").write_text(json.dumps(LAYERS, ensure_ascii=False) + "\n")
    build_index.ROOT, build_index.OUT = tmp_path, tmp_path / "build"
    build_index.build()
    return query.Bank(tmp_path / "build" / "kb.sqlite")


def test_german_wording_finds_the_entry_and_counts_as_covered(tmp_path):
    bank = build_bank(tmp_path)
    decision, found = bank.lookup("Was genau ist ein Pod", language="de")
    assert found and found[0]["id"] == "k8s-pod" and found[0]["coverage"] >= 0.5
    assert decision == "prepared"


def test_the_answer_comes_in_the_asked_language_with_its_own_approach(tmp_path):
    from secondchair.answer.kbindex import entry_to_answer
    bank = build_bank(tmp_path)
    entry = bank.lookup("Che cos'è un pod Kubernetes", language="it")[1][0]["entry"]
    assert entry_to_answer(entry, "it").headline.startswith("Un pod")
    german = entry_to_answer(entry, "de")
    assert german.headline.startswith("Ein Pod") and german.approach == ["Erst die Definition", "Dann ein Beispiel"]


def test_layer_budgets_are_checked():
    validate = load("validate")
    assert validate.check_layers(LAYERS, {"k8s-pod"}, "x") == []
    long = json.loads(json.dumps(LAYERS))
    long["de"]["headline"] = "wort " * 20
    del long["it"]["aliases"]
    problems = validate.check_layers(long, {"k8s-pod"}, "x")
    assert any("de headline" in p for p in problems) and any("it missing aliases" in p for p in problems)
    assert validate.check_layers(LAYERS, set(), "x")[0].endswith("unknown id k8s-pod")
