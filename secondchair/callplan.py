"""What the dashboard knows about a coming call, whatever its source (manual form, calendar, pipeline system).

Sources differ in how much they know; these pure helpers turn the loose text they have (a list of interviewers, a
kind, a prep note) into the same few fields: names for the speech model and whether the call is technical."""
from __future__ import annotations

import re

MAX_NAMES = 12
MAX_TERM = 80
_BRACKETS = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_SEPARATORS = re.compile(r"\s*(?:,|;|&|/|\band\b|\bund\b|\be\b|\bwith\b)\s*", re.IGNORECASE)
_NOT_TECHNICAL = re.compile(r"\bnot technical\b|\bnon[- ]technical\b|\bnicht technisch\b|\bnon tecnic[oa]\b", re.IGNORECASE)


def names_from(text: str | None) -> list[str]:
    """Person names out of a free list such as "Mary-Ann Muster (People Manager) and Thomas"."""
    found: list[str] = []
    for part in _SEPARATORS.split(_BRACKETS.sub(" ", text or "")):
        name = " ".join(part.split())
        if 2 <= len(name) <= MAX_TERM and name not in found:
            found.append(name)
    return found[:MAX_NAMES]


def company_term(company: str | None) -> str | None:
    """The company name without a trailing contact in brackets ("Acme People (Ann-Sophie)" -> "Acme People")."""
    name = " ".join(_BRACKETS.sub(" ", company or "").split())
    return name if 2 <= len(name) <= MAX_TERM else None


def vocabulary(*groups: list[str] | str | None) -> list[str]:
    """Terms for the speech model: names, company, anything typed, each once, in the order given."""
    terms: list[str] = []
    for group in groups:
        for term in ([group] if isinstance(group, str) else group or []):
            term = " ".join(str(term).split())
            if term and len(term) <= MAX_TERM and term.lower() not in {t.lower() for t in terms}:
                terms.append(term)
    return terms[:50]


def technical_from(kind: str | None, prep: str | None) -> bool | None:
    """True for a technical interview, False when the notes say it is not, None when nothing says."""
    if _NOT_TECHNICAL.search(prep or ""):
        return False
    if (kind or "").lower() == "technical":
        return True
    return None


def company_from_title(title: str | None) -> str | None:
    """"Acme: Senior SRE" -> "Acme": the part before the first colon, when it is short and not a generic word."""
    head = (title or "").split(":")[0].strip()
    if ":" not in (title or "") or not 2 <= len(head) <= 28 or re.fullmatch(r"(interview|call|meeting)", head, re.I):
        return None
    return head
