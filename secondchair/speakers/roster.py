"""The people present in a room meeting, typed in on the call page before Start.

The user is always in the roster and always first. The names also go to the speech model as vocabulary, the same way
interviewer names do, so Whisper spells them right when someone is addressed.
"""
from __future__ import annotations

NAME_MAX = 60
ROSTER_MAX = 20
DEFAULT_SELF = "Me"


def clean_name(raw: str) -> str:
    """One name on one line; empty when nothing usable is left."""
    name = " ".join(str(raw).split())
    if any(ord(c) < 32 for c in name):
        return ""
    return name[:NAME_MAX]


def parse(text: str) -> list[str]:
    """Names typed as "Anna Muster, Ben; Carla" or one per line."""
    for sep in (";", "\n"):
        text = text.replace(sep, ",")
    return [n for n in (clean_name(p) for p in text.split(",")) if n]


def build(names: list[str], self_name: str | None) -> list[str]:
    """The roster: the user first, then the others in the order typed, without duplicates (case does not matter)."""
    me = clean_name(self_name or "") or DEFAULT_SELF
    out = [me]
    seen = {me.casefold()}
    for name in (clean_name(n) for n in names):
        if name and name.casefold() not in seen:
            seen.add(name.casefold())
            out.append(name)
    return out[:ROSTER_MAX]


def vocabulary(roster: list[str], vocab: str | None) -> str | None:
    """The speech-model hint: the roster names first (without the placeholder for the user), then the vocabulary."""
    names = [n for n in roster if n != DEFAULT_SELF]
    known = {n.casefold() for n in names}
    extra = [v.strip() for v in (vocab or "").split(",") if v.strip() and v.strip().casefold() not in known]
    joined = ", ".join([*names, *extra])
    return joined or None
