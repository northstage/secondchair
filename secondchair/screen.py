"""What is on the shared screen in a coding or whiteboard interview: the problem, the candidate's code and the last
output, kept next to the spoken thread. Pure functions and a small state holder, no capture and no I/O (the Mac helper
that reads a window and the paste box both end up in `ScreenContext.update`)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

PROBLEM_MAX = 3000
CODE_MAX = 6000
OUTPUT_MAX = 1500
NEW_PROBLEM_JACCARD = 0.6      # a problem text less similar than this to the old one replaces it

_WORD = re.compile(r"\w+")


@dataclass(frozen=True)
class Tool:
    name: str
    kind: str                  # code | document | whiteboard
    titles: tuple[str, ...]
    layout: str = ""


def load_tools(path: Path | None = None) -> list[Tool]:
    path = path or Path(__file__).with_name("coding_tools.json")
    return [Tool(t["name"], t["kind"], tuple(p.lower() for p in t["titles"]), t.get("layout", ""))
            for t in json.loads(path.read_text(encoding="utf-8"))]


TOOLS = load_tools()


def detect_tool(window_title: str, tools: list[Tool] | None = None) -> Tool | None:
    """The coding tool whose title pattern appears in the window title or the page address, if any."""
    title = window_title.lower()
    for tool in tools if tools is not None else TOOLS:
        if any(pattern in title for pattern in tool.titles):
            return tool
    return None


# ------------------------------------------------------------------ splitting recognized text

_CODE_LINE = re.compile(
    r"^\s*(def |class |import |from \S+ import |function |const |let |var |return\b|elif |else:|try:|except\b|with .*:"
    r"|for .*[:{]\s*$|while .*[:{]\s*$|if .*[:{]\s*$|#include|public |private |func |package |SELECT |FROM |WHERE "
    r"|resource \"|FROM \w|RUN |apiVersion:|\$ |#!/)"
    r"|[;{}]\s*$|=>|^\s{4,}\S|^\s*[\w.\[\]]+\s*(=|\+=|-=)\s*\S|^\s*[\w.]+\(.*\)\s*$")
_OUTPUT_LINE = re.compile(
    r"Traceback|^\s*\w*(Error|Exception)\b|\bFAIL(ED)?\b|\bPASS(ED)?\b|\bpassed\b|\bfailed\b|^\s*Expected|^\s*Output\b|"
    r"^\s*stdout|^\s*panic:|AssertionError|^\s*(>>>|\$ )|^\s*\d+ (tests?|passed|failed)", re.IGNORECASE)


def split_text(text: str) -> dict[str, str]:
    """Sort recognized screen text into problem, code and output by line shape. Heuristic: when a window has a known
    layout the Mac helper reads each pane on its own and does not need this."""
    labels: list[tuple[str, str]] = []
    for line in text.splitlines():
        if not line.strip():
            labels.append(("blank", line))
        elif _OUTPUT_LINE.search(line):
            labels.append(("output", line))
        elif _CODE_LINE.search(line):
            labels.append(("code", line))
        else:
            labels.append(("prose", line))
    for i, (label, line) in enumerate(labels):    # a comment or a blank line between code lines belongs to the code
        if label in ("prose", "blank") and 0 < i < len(labels) - 1:
            before = next((l for l, _ in reversed(labels[:i]) if l != "blank"), None)
            after = next((l for l, _ in labels[i + 1:] if l != "blank"), None)
            if before == after == "code" and (label == "blank" or line.lstrip().startswith(("#", "//", "--"))):
                labels[i] = ("code", line)
    parts: dict[str, list[str]] = {"prose": [], "code": [], "output": []}
    for label, line in labels:
        if label != "blank":
            parts[label].append(line)
    return {"problem": "\n".join(parts["prose"]).strip(), "code": "\n".join(parts["code"]).rstrip(),
            "output": "\n".join(parts["output"]).strip()}


_LANGUAGE_HINTS = {
    "python": (r"\bdef \w+\(", r"\bimport \w+", r"^\s*elif\b", r"\bself\b", r":\s*$"),
    "go": (r"\bfunc \w*\(", r"\bpackage \w+", r":=", r"\bfmt\."),
    "javascript": (r"\bconst \w+ =", r"\bfunction\b", r"=>", r"\bconsole\.log\b", r"\blet \w+"),
    "java": (r"\bpublic (static )?\w+", r"\bSystem\.out\b", r"\bclass \w+ \{", r"\bString\[\]"),
    "bash": (r"^#!/bin/(ba)?sh", r"\bfi\b", r"\bdone\b", r"\$\{?\w+", r"\becho\b"),
    "sql": (r"\bSELECT\b", r"\bFROM\b", r"\bJOIN\b", r"\bGROUP BY\b"),
    "terraform": (r"\bresource \"", r"\bvariable \"", r"\bprovider \""),
    "dockerfile": (r"^FROM \w", r"^RUN ", r"^COPY ", r"^ENTRYPOINT"),
    "yaml": (r"^\s*apiVersion:", r"^\s*kind:", r"^\s*- name:", r"^\w[\w-]*:\s*$"),
}


def detect_language(code: str) -> str | None:
    """A guess at the programming language of a snippet: the one with the most keyword hits (at least two)."""
    scores = {name: sum(len(re.findall(p, code, re.MULTILINE)) > 0 for p in patterns)
              for name, patterns in _LANGUAGE_HINTS.items()}
    best = max(scores, key=lambda k: scores[k])
    return best if scores[best] >= 2 else None


# ------------------------------------------------------------------ state

def _tokens(text: str) -> frozenset[str]:
    return frozenset(_WORD.findall(text.lower()))


def _norm(text: str) -> str:
    return " ".join(text.split())


@dataclass
class ScreenContext:
    tool: str = ""
    kind: str = ""
    problem: str = ""
    code: str = ""
    output: str = ""
    reads: int = 0
    source: str = ""                          # paste | window
    image: str = ""                           # base64 JPEG of the window, only when the user asked for a picture
    _seen: dict[str, str] = field(default_factory=dict, repr=False)

    @property
    def active(self) -> bool:
        return bool(self.problem or self.code or self.output or self.image)

    @property
    def language(self) -> str | None:
        return detect_language(self.code) if self.code else None

    def clear(self) -> None:
        self.tool = self.kind = self.problem = self.code = self.output = self.source = self.image = ""
        self.reads = 0
        self._seen.clear()

    def update(self, *, problem: str | None = None, code: str | None = None, output: str | None = None,
               tool: Tool | None = None, source: str = "paste") -> list[str]:
        """Take a new reading and return what changed: any of "problem" (a new one), "code" and "output".
        A new problem starts the session over: the old code and output no longer belong to it."""
        changed: list[str] = []
        if tool is not None:
            self.tool, self.kind = tool.name, tool.kind
        problem = (problem or "").strip()[:PROBLEM_MAX]
        if problem and _norm(problem) != _norm(self.problem):
            old, new = _tokens(self.problem), _tokens(problem)
            if not old or len(old & new) / len(old | new) < NEW_PROBLEM_JACCARD:
                self.code = self.output = ""
                changed.append("problem")
            self.problem = problem
        code = (code or "").rstrip()[:CODE_MAX]
        if code and _norm(code) != _norm(self.code):
            self.code = code
            changed.append("code")
        output = (output or "").strip()[-OUTPUT_MAX:]
        if output and _norm(output) != _norm(self.output):
            self.output = output
            changed.append("output")
        if changed or self.active:
            self.source = source
        if changed:
            self.reads += 1
        return changed

    def render(self) -> str:
        """The screen as the model sees it."""
        head = f"Shared screen ({self.tool or 'unknown tool'}):"
        lines = [head]
        if self.problem:
            lines += ["PROBLEM:", self.problem]
        if self.code:
            lines += [f"CODE ({self.language or 'language unknown'}):", self.code]
        if self.output:
            lines += ["LAST OUTPUT:", self.output]
        if self.image:
            lines.append("A picture of the window is attached.")
        return "\n".join(lines)

    def summary(self) -> dict[str, object]:
        """What the dashboard shows: no text, only what is being read."""
        return {"tool": self.tool, "kind": self.kind, "source": self.source, "problem": bool(self.problem),
                "code": bool(self.code), "output": bool(self.output), "image": bool(self.image), "language": self.language, "reads": self.reads}
