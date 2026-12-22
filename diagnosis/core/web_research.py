"""PII-safe, read-only live web search for OS-version-specific bench diagnosis.

Ensures every device specialist agent checks current, version-accurate diagnostic
guidance (new iOS/macOS/Android/One UI/SteamOS/Horizon OS releases and console
revisions) instead of relying on stale model training data.

Privacy guardrail: NEVER sends work-order numbers, serial numbers, UDIDs, or
customer identifiers — only generic platform, model, OS version, and sanitized
symptom keywords.
"""

from __future__ import annotations

import os
import re
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from diagnosis.core.models import utc_now_iso

_PII_TOKEN_RE = re.compile(
    r"\b(?:WO[-:]?\d+|[0-9a-f]{16,}|[A-Z0-9]{10,16}|[0-9]{3}-[0-9]{3}-[0-9]{4}|\S+@\S+)\b",
    re.IGNORECASE,
)


def sanitize_symptom_for_search(symptom_note: str | None) -> str:
    """Strip potential work-order IDs, serials, UDIDs, phone numbers, and emails."""
    if not symptom_note:
        return ""
    cleaned = _PII_TOKEN_RE.sub("", symptom_note)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:140]


def build_diagnostic_search_query(
    platform_label: str,
    os_version: str | None,
    model: str | None,
    symptom_note: str | None,
) -> str:
    """Build a focused, OS-version-anchored diagnostic search query with zero PII."""
    parts: list[str] = []
    if model and model.lower() not in {"unknown", "unknown-model", "android device", "apple device"}:
        parts.append(model.strip())
    else:
        parts.append(platform_label.strip())
    if os_version:
        parts.append(os_version.strip())
    symptom = sanitize_symptom_for_search(symptom_note)
    if symptom:
        parts.append(symptom)
    parts.append("diagnosis troubleshooting fix")
    return " ".join(p for p in parts if p).strip()


class _DDGResultParser(HTMLParser):
    """Minimal stdlib HTML parser for DuckDuckGo HTML search results."""

    def __init__(self) -> None:
        super().__init__()
        self.results: list[dict[str, str]] = []
        self._in_title = False
        self._in_snippet = False
        self._cur_title: list[str] = []
        self._cur_snippet: list[str] = []
        self._cur_href = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        cls = attr_map.get("class") or ""
        if tag == "a" and "result__a" in cls:
            self._in_title = True
            self._cur_title = []
            self._cur_href = self._unwrap_ddg_href(attr_map.get("href") or "")
        elif tag in {"a", "div", "span"} and "result__snippet" in cls:
            self._in_snippet = True
            self._cur_snippet = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_title:
            self._in_title = False
            title = " ".join("".join(self._cur_title).split())
            if title and self._cur_href:
                self.results.append({"title": title, "url": self._cur_href, "snippet": ""})
        elif self._in_snippet and tag in {"a", "div", "span"}:
            self._in_snippet = False
            snippet = " ".join("".join(self._cur_snippet).split())
            if self.results and snippet and not self.results[-1]["snippet"]:
                self.results[-1]["snippet"] = snippet[:260]

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._cur_title.append(data)
        elif self._in_snippet:
            self._cur_snippet.append(data)

    @staticmethod
    def _unwrap_ddg_href(href: str) -> str:
        if href.startswith("//"):
            href = "https:" + href
        parsed = urlparse(href)
        if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
            uddg = parse_qs(parsed.query).get("uddg", [""])[0]
            return unquote(uddg) if uddg else ""
        if parsed.scheme in {"http", "https"}:
            return href
        return ""


def _search_ollama_web(query: str, api_key: str, max_results: int, timeout: float) -> list[dict[str, str]]:
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(
            "https://ollama.com/api/web_search",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"query": query, "max_results": max_results},
        )
        resp.raise_for_status()
        raw = resp.json().get("results", [])
    return [
        {
            "title": str(item.get("title") or "").strip(),
            "url": str(item.get("url") or "").strip(),
            "snippet": str(item.get("content") or item.get("snippet") or "").strip()[:260],
        }
        for item in raw[:max_results]
        if item.get("url")
    ]


def _search_brave(query: str, api_key: str, max_results: int, timeout: float) -> list[dict[str, str]]:
    with httpx.Client(timeout=timeout) as client:
        resp = client.get(
            "https://api.search.brave.com/res/v1/web/search",
            params={"q": query, "count": max_results},
            headers={"X-Subscription-Token": api_key, "Accept": "application/json"},
        )
        resp.raise_for_status()
        raw = resp.json().get("web", {}).get("results", [])
    return [
        {
            "title": str(item.get("title") or "").strip(),
            "url": str(item.get("url") or "").strip(),
            "snippet": str(item.get("description") or "").strip()[:260],
        }
        for item in raw[:max_results]
        if item.get("url")
    ]


def _search_ddg(query: str, max_results: int, timeout: float) -> list[dict[str, str]]:
    with httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) LA-Tech-Bench-Research/1.0"},
    ) as client:
        resp = client.post("https://html.duckduckgo.com/html/", data={"q": query})
        resp.raise_for_status()
        parser = _DDGResultParser()
        parser.feed(resp.text)
    return parser.results[:max_results]


def search_live_diagnostic_kb(
    query: str,
    max_results: int = 5,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """Run a read-only live web search for current OS/device diagnostic references."""
    fetched_at = utc_now_iso()
    if not query.strip():
        return {"query": "", "fetched_at_utc": fetched_at, "source": "skipped", "results": [], "error": None}

    errors: list[str] = []

    ollama_key = os.environ.get("OLLAMA_API_KEY", "").strip()
    if ollama_key:
        try:
            hits = _search_ollama_web(query, ollama_key, max_results, timeout)
            if hits:
                return {"query": query, "fetched_at_utc": fetched_at, "source": "ollama_web_search", "results": hits, "error": None}
        except Exception as exc:
            errors.append(f"ollama=({type(exc).__name__}: {exc})")

    brave_key = os.environ.get("BRAVE_API_KEY", "").strip()
    if brave_key:
        try:
            hits = _search_brave(query, brave_key, max_results, timeout)
            if hits:
                return {"query": query, "fetched_at_utc": fetched_at, "source": "brave", "results": hits, "error": None}
        except Exception as exc:
            errors.append(f"brave=({type(exc).__name__}: {exc})")

    try:
        hits = _search_ddg(query, max_results, timeout)
        return {"query": query, "fetched_at_utc": fetched_at, "source": "duckduckgo", "results": hits, "error": "; ".join(errors) or None}
    except Exception as exc:
        errors.append(f"ddg=({type(exc).__name__}: {exc})")
        return {"query": query, "fetched_at_utc": fetched_at, "source": "offline", "results": [], "error": "; ".join(errors)}
