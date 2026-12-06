"""Local knowledge-base lookup for the answer path. Wraps kb/query.py (SQLite FTS5, about 1 ms).

kb/query.py and kb/build_index.py are loaded by file path, so the kb directory does not need to be on
sys.path and the kb scripts keep working as standalone tools.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

from secondchair.answer.budget import enforce
from secondchair.types import Answer, Language

KB_DIR = Path(__file__).resolve().parents[2] / "kb"
DEFAULT_DB = KB_DIR / "build" / "kb.sqlite"
TOP_K = 5

_modules: dict[str, ModuleType] = {}


def _load(name: str, path: Path) -> ModuleType:
    if name not in _modules:
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load {path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _modules[name] = module
    return _modules[name]


def _stale(db_path: Path) -> bool:
    """True when an entry, a translated layer or the index code changed after the index was built (a synced Mac
    kept an index from before the language columns and every lookup failed)."""
    sources = [*KB_DIR.glob("entries/*.jsonl"), *KB_DIR.glob("i18n/*.jsonl"), KB_DIR / "build_index.py", KB_DIR / "query.py"]
    built = db_path.stat().st_mtime
    return any(path.stat().st_mtime > built for path in sources if path.exists())


def ensure_index(db_path: Path = DEFAULT_DB) -> Path:
    """Return the index path, building it with kb/build_index.py when it is missing or older than its sources.

    The build writes into a staging directory next to the target and is moved into place when complete,
    so a half-written index is never read. The digest and stats files go to the staging directory and are
    discarded; run build_index.py directly to produce them.
    """
    if db_path.exists() and not _stale(db_path):
        return db_path
    build = _load("secondchair_kb_build_index", KB_DIR / "build_index.py")
    staging = db_path.parent / f".staging-{os.getpid()}"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    original_out = build.OUT
    build.OUT = staging
    try:
        build.build()
        os.replace(staging / "kb.sqlite", db_path)
    finally:
        build.OUT = original_out
        shutil.rmtree(staging, ignore_errors=True)
    return db_path


@dataclass(frozen=True)
class Lookup:
    kind: str                       # 'prepared' (one entry clearly matches) or 'live' (ask Claude)
    entry: dict[str, Any] | None    # the matched entry when prepared, else None
    candidates: list[dict[str, Any]]  # top 5, best first: {id, score, coverage, entry}
    score: float                    # BM25 score of the best candidate (higher is better)
    ms: float                       # time spent in the lookup


class KnowledgeBase:
    def __init__(self, db_path: Path | None = None) -> None:
        path = ensure_index(db_path or DEFAULT_DB)
        self._bank = _load("secondchair_kb_query", KB_DIR / "query.py").Bank(path)

    def lookup(self, question: str, language: Language = "en") -> Lookup:
        start = time.perf_counter()
        decision, found = self._bank.lookup(question, k=TOP_K, language=language)
        ms = (time.perf_counter() - start) * 1000
        candidates = list(found[:TOP_K])
        score = float(candidates[0]["score"]) if candidates else 0.0
        kind, entry = "live", None
        if decision == "prepared" and candidates:
            best = candidates[0]["entry"]
            # Entries are English. A prepared answer in German or Italian needs a translated layer,
            # otherwise the question goes to Claude.
            if language == "en" or (best.get("i18n") or {}).get(language):
                kind, entry = "prepared", best
        return Lookup(kind=kind, entry=entry, candidates=candidates, score=score, ms=ms)


def entry_to_answer(entry: dict[str, Any], language: Language = "en") -> Answer:
    """Map a knowledge-base entry to an Answer. For another language, the entry's `i18n` layer is used
    where present and English fills the rest. The answer is fitted to the budget."""
    layer = (entry.get("i18n") or {}).get(language) or {} if language != "en" else {}
    answer = Answer(
        headline=layer.get("headline", entry["headline"]),
        bullets=list(layer.get("bullets", entry["bullets"])),
        approach=list(layer.get("approach", entry.get("approach") or [])),
        detail=layer.get("detail", entry["detail"]),
        commands=list(entry.get("commands") or []),
        followups=list(layer.get("followups", entry.get("followups") or [])),
        source="prepared",
        entry_id=entry["id"],
    )
    return enforce(answer, language)
