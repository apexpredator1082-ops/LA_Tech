"""Read-only hardware replacement manual lookup (iFixit API + OEM links + local PDF library)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote, quote_plus

import httpx

from diagnosis.core.config import get_settings
from diagnosis.core.models import Severity, TriageReport

IFIXIT_SUGGEST_URL = "https://www.ifixit.com/api/2.0/suggest/{query}?doctypes=guide,device"
IFIXIT_GUIDE_URL = "https://www.ifixit.com/api/2.0/guides/{guide_id}"

# Common Apple ProductType / Model Identifier -> human-friendly marketing name for manual lookups.
APPLE_IDENTIFIER_MAP: dict[str, str] = {
    "iPhone14,2": "iPhone 13 Pro",
    "iPhone14,3": "iPhone 13 Pro Max",
    "iPhone14,4": "iPhone 13 mini",
    "iPhone14,5": "iPhone 13",
    "iPhone14,7": "iPhone 14",
    "iPhone14,8": "iPhone 14 Plus",
    "iPhone15,2": "iPhone 14 Pro",
    "iPhone15,3": "iPhone 14 Pro Max",
    "iPhone15,4": "iPhone 15",
    "iPhone15,5": "iPhone 15 Plus",
    "iPhone16,1": "iPhone 15 Pro",
    "iPhone16,2": "iPhone 15 Pro Max",
    "iPhone17,1": "iPhone 16 Pro",
    "iPhone17,2": "iPhone 16 Pro Max",
    "iPhone17,3": "iPhone 16",
    "iPhone17,4": "iPhone 16 Plus",
    "MacBookPro18,3": "MacBook Pro 14-inch 2021",
    "MacBookPro18,4": "MacBook Pro 14-inch 2021",
    "MacBookPro18,1": "MacBook Pro 16-inch 2021",
    "MacBookPro18,2": "MacBook Pro 16-inch 2021",
    "Mac14,2": "MacBook Air 13-inch M2",
    "Mac14,15": "MacBook Air 15-inch M2",
    "Mac15,12": "MacBook Air 13-inch M3",
    "Mac15,13": "MacBook Air 15-inch M3",
}

_SAFE_CACHE_RE = re.compile(r"[^A-Za-z0-9._-]+")
_ALLOWED_LOCAL_EXTS = {".pdf", ".md", ".txt", ".html"}


def normalize_device_query(raw_query: str) -> str:
    """Translate raw Apple/device identifiers into human-friendly search terms."""
    cleaned = raw_query.strip()
    for ident, friendly in APPLE_IDENTIFIER_MAP.items():
        if ident.lower() in cleaned.lower():
            cleaned = re.sub(re.escape(ident), friendly, cleaned, flags=re.IGNORECASE)
    return cleaned


def build_oem_manual_links(query: str, platform: str | None = None) -> list[dict[str, str]]:
    """Build direct official OEM service manual & repair documentation links."""
    q_enc = quote_plus(query)
    plat = (platform or "").lower()
    links: list[dict[str, str]] = [
        {
            "source": "iFixit",
            "title": f"iFixit Repair Guides for '{query}'",
            "url": f"https://www.ifixit.com/Search?query={q_enc}",
        }
    ]
    if plat in {"ios", "apple", "macos", "mac", ""} or any(
        tok in query.lower() for tok in ("iphone", "ipad", "macbook", "imac", "apple")
    ):
        links.append(
            {
                "source": "Apple Support Manuals",
                "title": f"Apple Manuals & Self Service Repair ({query})",
                "url": f"https://support.apple.com/en-us/docs?q={q_enc}",
            }
        )
    if plat in {"android", ""} or any(tok in query.lower() for tok in ("pixel", "samsung", "galaxy", "motorola", "oneplus")):
        links.append(
            {
                "source": "Google / OEM Repair",
                "title": f"Official OEM Repair Manuals ({query})",
                "url": f"https://www.ifixit.com/Search?doctype=guide&query={q_enc}",
            }
        )
    if plat in {"pc", ""} or any(tok in query.lower() for tok in ("dell", "thinkpad", "lenovo", "hp", "asus", "acer", "laptop")):
        links.extend(
            [
                {
                    "source": "Dell Support Manuals",
                    "title": f"Dell Service Manuals ({query})",
                    "url": f"https://www.dell.com/support/search/en-us#q={q_enc}&t=Manuals",
                },
                {
                    "source": "Lenovo Support Manuals",
                    "title": f"Lenovo Hardware Maintenance Manuals ({query})",
                    "url": f"https://pcsupport.lenovo.com/us/en/search?query={q_enc}",
                },
                {
                    "source": "HP Support Manuals",
                    "title": f"HP Service & Maintenance Guides ({query})",
                    "url": f"https://support.hp.com/us-en/search?q={q_enc}",
                },
            ]
        )
    return links


def search_local_manuals(query: str, manuals_dir: Path | None = None) -> list[dict[str, Any]]:
    """Search local PDF/markdown manuals dropped into diagnosis/manuals/."""
    target_dir = manuals_dir or get_settings().manuals_dir
    if not target_dir.exists():
        return []
    tokens = [tok.lower() for tok in query.split() if len(tok) >= 2]
    matches: list[dict[str, Any]] = []
    for path in sorted(target_dir.iterdir()):
        if not path.is_file() or path.name.upper() == "AGENT.MD":
            continue
        if path.suffix.lower() not in _ALLOWED_LOCAL_EXTS:
            continue
        name_lower = path.name.lower()
        if not tokens or any(tok in name_lower for tok in tokens):
            matches.append(
                {
                    "filename": path.name,
                    "size_bytes": path.stat().st_size,
                    "url": f"/api/manuals/local/{quote(path.name)}",
                    "source": "local_library",
                }
            )
    return matches


def resolve_local_manual_path(filename: str, manuals_dir: Path | None = None) -> Path:
    """Safely resolve a local manual filename inside diagnosis/manuals/ without path traversal."""
    target_dir = (manuals_dir or get_settings().manuals_dir).resolve()
    candidate = (target_dir / filename).resolve()
    if candidate.parent != target_dir or not candidate.is_file():
        raise FileNotFoundError(f"Manual '{filename}' not found.")
    if candidate.suffix.lower() not in _ALLOWED_LOCAL_EXTS or candidate.name.upper() == "AGENT.MD":
        raise FileNotFoundError(f"Manual '{filename}' is not an allowed manual file.")
    return candidate


def search_hardware_manuals(
    query: str,
    platform: str | None = None,
    manuals_dir: Path | None = None,
    cache_dir: Path | None = None,
    timeout: float = 6.0,
) -> dict[str, Any]:
    """Search local manuals, iFixit public API (with local JSON cache), and OEM manual links."""
    normalized = normalize_device_query(query)
    if not normalized:
        raise ValueError("Manual search query cannot be empty.")

    local_hits = search_local_manuals(normalized, manuals_dir=manuals_dir)
    oem_links = build_oem_manual_links(normalized, platform=platform)

    settings = get_settings()
    cdir = Path(cache_dir) if cache_dir is not None else settings.manuals_cache_dir
    cdir.mkdir(parents=True, exist_ok=True)
    cache_key = _SAFE_CACHE_RE.sub("-", normalized.lower()).strip("-")[:80] or "query"
    cache_file = cdir / f"search-{cache_key}.json"

    ifixit_guides: list[dict[str, Any]] = []
    ifixit_devices: list[dict[str, Any]] = []
    source_status = "live"

    try:
        url = IFIXIT_SUGGEST_URL.format(query=quote(normalized))
        with httpx.Client(timeout=timeout, headers={"User-Agent": "LA-Tech-Bench-Diagnosis/1.0"}) as client:
            resp = client.get(url)
            resp.raise_for_status()
            payload = resp.json()

        for item in payload.get("results", []):
            dtype = item.get("dataType")
            if dtype == "guide":
                ifixit_guides.append(
                    {
                        "guide_id": item.get("guideid"),
                        "title": item.get("title") or item.get("display_title") or "Repair Guide",
                        "summary": item.get("summary") or "",
                        "url": item.get("url") or "",
                        "image_url": (item.get("image") or {}).get("standard") if isinstance(item.get("image"), dict) else None,
                    }
                )
            elif dtype == "device":
                ifixit_devices.append(
                    {
                        "title": item.get("title") or item.get("display_title") or "Device",
                        "url": item.get("url") or "",
                    }
                )
        cache_file.write_text(
            json.dumps({"guides": ifixit_guides, "devices": ifixit_devices}, indent=2),
            encoding="utf-8",
        )
    except Exception:
        ifixit_guides = ifixit_devices = []
        if cache_file.exists():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                ifixit_guides = cached.get("guides", [])
                ifixit_devices = cached.get("devices", [])
                source_status = "cached_offline"
            except (json.JSONDecodeError, OSError):
                pass  # corrupt cache — report offline without guides
        else:
            pass  # source_status already carries the fallback reason

    return {
        "query": query,
        "normalized_query": normalized,
        "platform": platform or "all",
        "source_status": source_status,
        "local_manuals": local_hits,
        "ifixit_guides": ifixit_guides[:12],
        "ifixit_devices": ifixit_devices[:6],
        "oem_links": oem_links,
    }


def fetch_ifixit_guide(
    guide_id: int,
    cache_dir: Path | None = None,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """Fetch a full iFixit step-by-step hardware replacement guide (cached locally)."""
    settings = get_settings()
    cdir = Path(cache_dir) if cache_dir is not None else settings.manuals_cache_dir
    cdir.mkdir(parents=True, exist_ok=True)
    cache_file = cdir / f"guide-{guide_id}.json"

    raw: dict[str, Any] | None = None
    source_status = "live"
    try:
        url = IFIXIT_GUIDE_URL.format(guide_id=guide_id)
        with httpx.Client(timeout=timeout, headers={"User-Agent": "LA-Tech-Bench-Diagnosis/1.0"}) as client:
            resp = client.get(url)
            resp.raise_for_status()
            raw = resp.json()
        cache_file.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    except Exception:
        raw = None
        if cache_file.exists():
            try:
                raw = json.loads(cache_file.read_text(encoding="utf-8"))
                source_status = "cached_offline"
            except (json.JSONDecodeError, OSError):
                raw = None  # corrupt cache — treat as no cache
        if raw is not None:
            pass
        else:
            raise

    tools = [t.get("text") for t in raw.get("tools", []) if isinstance(t, dict) and t.get("text")]
    parts = [p.get("text") for p in raw.get("parts", []) if isinstance(p, dict) and p.get("text")]
    steps = []
    for idx, step in enumerate(raw.get("steps", []), start=1):
        lines = [
            ln.get("text_raw", "").strip()
            for ln in step.get("lines", [])
            if isinstance(ln, dict) and ln.get("text_raw")
        ]
        steps.append(
            {
                "number": step.get("orderby", idx),
                "title": step.get("title") or f"Step {idx}",
                "instructions": lines,
            }
        )

    return {
        "guide_id": guide_id,
        "source_status": source_status,
        "title": raw.get("title") or f"Guide #{guide_id}",
        "device": raw.get("category") or "",
        "difficulty": raw.get("difficulty") or "Unknown",
        "time_required": raw.get("time_required") or "Unknown",
        "url": raw.get("url") or f"https://www.ifixit.com/Guide/-/{guide_id}",
        "tools": tools,
        "parts": parts,
        "steps": steps,
    }


def extract_manual_suggestions(report: TriageReport) -> list[dict[str, str]]:
    """Auto-suggest hardware replacement manual queries from a completed TriageReport."""
    suggestions: list[dict[str, str]] = []
    seen: set[str] = set()
    detected_models: dict[str, str] = {}

    for chk in report.checks:
        details = chk.details or {}
        if chk.category == "apple" and details.get("product_type"):
            detected_models["apple"] = normalize_device_query(str(details["product_type"]))
        elif chk.category == "android" and details.get("model"):
            detected_models["android"] = str(details["model"])
        elif chk.category == "macos" and details.get("model_identifier"):
            detected_models["macos"] = normalize_device_query(str(details["model_identifier"]))
        elif chk.category == "pc" and details.get("node"):
            detected_models["pc"] = str(details.get("node"))

    for chk in report.checks:
        model = detected_models.get(chk.category)
        if not model:
            continue
        part = ""
        if "battery" in chk.name and chk.status in {Severity.WARN, Severity.CRITICAL}:
            part = "battery replacement"
        elif "thermal" in chk.name and chk.status in {Severity.WARN, Severity.CRITICAL}:
            part = "fan thermal paste replacement"
        elif "storage" in chk.name and chk.status in {Severity.WARN, Severity.CRITICAL}:
            part = "SSD storage replacement" if chk.category in {"pc", "macos"} else "teardown"
        query = f"{model} {part}".strip()
        if query.lower() not in seen:
            seen.add(query.lower())
            suggestions.append({"platform": chk.category, "query": query, "reason": chk.summary})

    # Auto-suggest manuals from reported symptom keywords (e.g. HDMI, battery, screen, fan, charging port)
    symptom = (report.symptom_note or "").strip().lower()
    if symptom:
        part_hints = (
            ("hdmi", "HDMI port replacement"),
            ("screen", "screen replacement"),
            ("display", "display screen replacement"),
            ("battery", "battery replacement"),
            ("charge", "charging port battery replacement"),
            ("charging", "charging port replacement"),
            ("fan", "fan cooling replacement"),
            ("overheat", "thermal paste fan replacement"),
            ("hot", "thermal paste fan replacement"),
            ("drive", "SSD hard drive replacement"),
            ("ssd", "SSD replacement"),
            ("joycon", "Joy-Con joystick replacement"),
            ("joystick", "joystick replacement"),
        )
        matched_part = next((hint for kw, hint in part_hints if kw in symptom), "")
        primary_cat = report.categories[0] if report.categories else "device"
        base_model = detected_models.get(primary_cat) or primary_cat.upper()
        if matched_part:
            q = f"{base_model} {matched_part}".strip()
            if q.lower() not in seen:
                seen.add(q.lower())
                suggestions.insert(0, {"platform": primary_cat, "query": q, "reason": f"Reported issue: {report.symptom_note}"})

    # Always include base model suggestion if detected and not yet added
    for cat, model in detected_models.items():
        if model.lower() not in seen:
            seen.add(model.lower())
            suggestions.append({"platform": cat, "query": model, "reason": f"Detected {cat} device"})

    return suggestions[:6]
