"""Shared lightweight utility helpers (single source of truth, zero duplication)."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlparse


def safe_json_list(raw: str | None) -> list[Any]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except (ValueError, TypeError):
        return []


def safe_json_str_list(raw: str | None) -> list[str]:
    return [str(x).strip() for x in safe_json_list(raw) if str(x).strip()]


def safe_json_dict(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, TypeError):
        return {}


def normalize_website_url(raw: str | None) -> str | None:
    """Normalize a website URL cleanly without fabricating domains; return None if invalid."""
    if not raw:
        return None
    cleaned = str(raw).strip()
    if not cleaned or any(ch in cleaned for ch in ("\n", "\r", "\t", " ")):
        return None
    candidate = cleaned if cleaned.startswith(("http://", "https://")) else f"https://{cleaned}"
    try:
        parsed = urlparse(candidate)
        _ = parsed.port  # validates numeric port range
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or "." not in parsed.hostname:
        return None
    return candidate


def extract_domain(url: str | None) -> str:
    """Extract lowercase hostname without leading 'www.'."""
    norm = normalize_website_url(url)
    if not norm:
        return ""
    host = (urlparse(norm).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def is_valid_http_url(url: str | None) -> bool:
    """Verify URL uses http:// or https:// with a valid hostname."""
    if not url:
        return False
    try:
        parsed = urlparse(url.strip())
        _ = parsed.port
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.hostname)
