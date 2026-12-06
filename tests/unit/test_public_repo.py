"""The repository is meant to be public: no private notes, tracker ids or home directories of real people.

Real names and company names from real calls cannot be listed here without publishing them, so the rule for those is in
CLAUDE.md (made-up names in tests); this test covers the patterns that can be matched in general."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKIP_SUFFIX = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".wav", ".sqlite3", ".swiftmodule"}
SKIP_PREFIX = ("kb/entries/", "kb/i18n/", "kb/research/", "tests/overnight/")      # study material: no personal data, and very large
FORBIDDEN = {
    "a tracker id": re.compile(r"\b(?:IVO|INFRA|AMUX)-\d+\b"),
    "a home directory of a person": re.compile(r"/(?:home|Users)/(?!user\b|you\b|name\b|me\b|runner\b)[a-z][a-z0-9_.-]*/"),
}
LOCAL_DENYLIST = ROOT / "internal" / "denylist.txt"       # a maintainer's own patterns (private domains, hosts), git-ignored, one regex per line
if LOCAL_DENYLIST.is_file():
    for line in LOCAL_DENYLIST.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            FORBIDDEN[f"a local denylist entry ({line.strip()[:12]}...)"] = re.compile(line.strip())


def tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [f for f in out.splitlines() if not f.startswith(SKIP_PREFIX) and Path(f).suffix.lower() not in SKIP_SUFFIX]


def test_private_notes_are_not_tracked():
    files = set(tracked())
    assert not {f for f in files if f.endswith(("CLAUDE.internal.md", "CLAUDE.local.md"))}
    assert not [f for f in files if f.startswith("internal/")]


def test_no_private_strings_in_tracked_files():
    found = []
    for name in tracked():
        try:
            text = (ROOT / name).read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        for what, pattern in FORBIDDEN.items():
            if pattern.search(text):
                found.append(f"{name}: {what}")
    assert not found, "\n".join(found)
