"""Turns recognized text lines with positions (from secondchair-screen) into readable text: panes side by side become
separate blocks read left to right, and the indentation of code is kept. Pure functions, no I/O."""
from __future__ import annotations

import re
import statistics
from typing import Any

GUTTER_CHARS = 3.0         # a vertical gap this many characters wide separates two panes
MAX_INDENT = 40
_NUMBER_ONLY = re.compile(r"^\s*\d{1,4}\s*$")


def _char_width(lines: list[dict[str, Any]]) -> float:
    widths = [float(l["w"]) / max(len(l["t"]), 1) for l in lines if len(l["t"]) >= 3]
    return statistics.median(widths) if widths else 0.01


def _columns(lines: list[dict[str, Any]], char: float) -> list[list[dict[str, Any]]]:
    """Split at vertical gutters: x ranges that no line covers, wider than a few characters."""
    spans = sorted((float(l["x"]), float(l["x"]) + float(l["w"])) for l in lines)
    cuts: list[float] = []
    reach = spans[0][1]
    for start, end in spans[1:]:
        if start - reach >= GUTTER_CHARS * char:
            cuts.append((start + reach) / 2)
        reach = max(reach, end)
    columns: list[list[dict[str, Any]]] = [[] for _ in range(len(cuts) + 1)]
    for line in lines:
        index = sum(1 for cut in cuts if float(line["x"]) >= cut)
        columns[index].append(line)
    return columns


def _rows(column: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Pieces on the same text row (the recognizer may split a line at a wide gap) are joined."""
    rows: list[list[dict[str, Any]]] = []
    for line in sorted(column, key=lambda l: (float(l["y"]), float(l["x"]))):
        if rows and abs(float(line["y"]) - float(rows[-1][0]["y"])) < float(line["h"]) * 0.5:
            rows[-1].append(line)
        else:
            rows.append([line])
    return rows


def _drop_line_numbers(rows: list[list[dict[str, Any]]]) -> list[list[dict[str, Any]]]:
    """An editor's line-number gutter is dropped when most rows start with a bare number."""
    firsts = [min(row, key=lambda l: float(l["x"])) for row in rows]
    numbered = sum(1 for first in firsts if _NUMBER_ONLY.match(first["t"]))
    if len(rows) >= 4 and numbered / len(rows) >= 0.6:
        return [[l for l in row if not _NUMBER_ONLY.match(l["t"])] or row for row in rows if row]
    return rows


def lines_to_text(lines: list[dict[str, Any]], min_confidence: float = 0.0) -> str:
    """Readable text for one window: panes left to right (blank line between), each pane top to bottom with its
    indentation, in characters."""
    lines = [l for l in lines if str(l.get("t", "")).strip() and float(l.get("c", 1.0)) >= min_confidence]
    if not lines:
        return ""
    char = _char_width(lines)
    blocks = []
    for column in _columns(lines, char):
        rows = _drop_line_numbers(_rows(column))
        rows = [r for r in rows if r]
        if not rows or all(_NUMBER_ONLY.match(l["t"]) for row in rows for l in row):
            continue                      # empty, or a pane that is only the editor's line numbers
        left = min(float(l["x"]) for row in rows for l in row)
        out = []
        for row in rows:
            row = sorted(row, key=lambda l: float(l["x"]))
            text = ""
            cursor = left
            for n, piece in enumerate(row):
                gap = round((float(piece["x"]) - cursor) / char) if char else 0
                text += " " * (min(max(gap, 0), MAX_INDENT) if n == 0 else max(gap, 1))
                text += piece["t"]
                cursor = float(piece["x"]) + float(piece["w"])
            out.append(text.rstrip())
        blocks.append("\n".join(out))
    return "\n\n".join(blocks)
