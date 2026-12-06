"""Company logos for the Upcoming list, taken from the company's own website and kept on this machine.

Off unless the setting `company_logos` is on. The website of a company comes from the domains the user added in Settings (`company_domains`; `KNOWN` is an optional
built-in list, empty by default); a name is never guessed into a domain, because the guess found another
company's icon (acme.com is not Acme). A company without a known website keeps its initials. The page's own icon
(apple-touch-icon, icon link, favicon.ico) is fetched once over https and cached by domain next to the settings; a miss is
remembered for a week. No third-party logo or favicon service is asked, so no company name goes anywhere but to that
company's own site. A private address is never fetched. Nothing here is sent to the pipeline."""
from __future__ import annotations

import ipaddress
import json
import re
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable
from urllib.parse import urljoin, urlparse

IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif", "image/svg+xml", "image/x-icon", "image/vnd.microsoft.icon"}
MAX_BYTES = 300_000
# Company (as slug() writes it) -> its own website. Add a company only after checking its real domain.
KNOWN: dict[str, str] = {}      # nothing ships built in; each user adds their own in Settings (company_domains)
DOMAIN = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$")
MISS_TTL_S = 7 * 24 * 3600
_LEGAL = re.compile(r"\b(ag|gmbh|inc|ltd|llc|sa|sarl|corp|co|group|holding|the)\b\.?", re.I)
_LINK = re.compile(r"<link\b[^>]*>", re.I)
_REL = re.compile(r"""rel\s*=\s*["']?([^"'>]+)""", re.I)
_HREF = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.I)

Fetch = Callable[..., "tuple[bytes, str] | None"]


def slug(name: str) -> str | None:
    """The company name as a bare lowercase word for guessing a domain: "Example AI" -> "exampleai". None when unusable."""
    word = re.sub(r"[^a-z0-9]", "", _LEGAL.sub(" ", name.lower()))
    return word if 2 <= len(word) <= 40 else None


def _public(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        return False
    return bool(infos) and all(ipaddress.ip_address(i[4][0]).is_global for i in infos)


class _Guard(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlparse(newurl)
        if target.scheme != "https" or not target.hostname or not _public(target.hostname):
            raise urllib.error.URLError("redirect refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def http_get(url: str, limit: int = MAX_BYTES, truncate: bool = False) -> tuple[bytes, str] | None:
    """One https GET (blocking): the body (at most `limit` bytes) and its content type, or None on any problem.

    A longer body is refused, or with `truncate` cut at `limit` (the icon links of a page are in its first bytes)."""
    target = urlparse(url)
    if target.scheme != "https" or not target.hostname or not _public(target.hostname):
        return None
    opener = urllib.request.build_opener(_Guard)
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; secondchair)", "Accept": "image/*,text/html;q=0.8"})
    try:
        with opener.open(request, timeout=4) as reply:
            body = reply.read(limit + 1)
            ctype = (reply.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    except (urllib.error.URLError, OSError, ValueError):
        return None
    if len(body) > limit:
        return (body[:limit], ctype) if truncate else None
    return body, ctype


def icon_urls(domain: str, html: str) -> list[str]:
    """Where a site keeps its icon: the touch icon and icon links of its home page, then /favicon.ico."""
    base, found = f"https://{domain}/", []
    for tag in _LINK.findall(html[:200_000]):
        rel, href = _REL.search(tag), _HREF.search(tag)
        kind = rel.group(1).lower() if rel else ""
        if href and "icon" in kind and "mask" not in kind:
            found.append((0 if "apple-touch" in kind else 1, urljoin(base, href.group(1))))
    return [u for _, u in sorted(found)] + [base + "favicon.ico"]


def icon_for(domain: str, fetch: Fetch = http_get) -> tuple[bytes, str] | None:
    page = fetch(f"https://{domain}/", 200_000, True)
    html = page[0].decode("utf-8", "replace") if page and page[1] in ("text/html", "application/xhtml+xml") else ""
    for url in icon_urls(domain, html)[:5]:
        got = fetch(url, MAX_BYTES)
        if got and got[1] in IMAGE_TYPES and len(got[0]) > 100:
            return got
    return None


def domain_of(name: str, extra: dict[str, str] | None = None) -> str | None:
    """The known website of a company: the user's own entry first, then the checked list; None when unknown."""
    word = slug(name)
    return {**KNOWN, **(extra or {})}.get(word) if word else None


def find(name: str, folder: Path, fetch: Fetch = http_get, domains: dict[str, str] | None = None,
         now: float | None = None) -> tuple[bytes, str] | None:
    """The cached logo of a company with a known website, else fetched once; None when there is none (remembered for a week)."""
    domain = domain_of(name, domains)
    if domain is None or not DOMAIN.match(domain):
        return None
    image, meta = folder / f"{domain}.img", folder / f"{domain}.json"
    try:
        info = json.loads(meta.read_text(encoding="utf-8"))
        if info.get("type") and image.is_file():
            return image.read_bytes(), info["type"]
        if not info.get("type") and (now or time.time()) - info.get("at", 0) < MISS_TTL_S:
            return None
    except (OSError, ValueError):
        pass
    got = icon_for(domain, fetch)
    folder.mkdir(parents=True, exist_ok=True)
    if got:
        image.write_bytes(got[0])
    meta.write_text(json.dumps({"type": got[1] if got else None, "at": now or time.time()}), encoding="utf-8")
    return got
