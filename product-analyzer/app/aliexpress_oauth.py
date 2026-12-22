"""Retired AliExpress OAuth integration with manual URL-first helpers.

Central imports AliExpress products from real public URLs provided manually
and does not call marketplace OAuth, affiliate, search, or catalog APIs.
"""
import hashlib
import re
from urllib.parse import urlsplit

from fastapi import APIRouter

router = APIRouter()

_ALIEXPRESS_URL_RE = re.compile(r"^https?://([a-z0-9-]+\.)*aliexpress\.[a-z.]{2,}/", re.I)
_BAD_IMG_RE = re.compile(r"(\.svg($|\?)|01rrzVoKd5L|placeholder|example\.com)", re.I)


def ensure_aliexpress_oauth_storage():
    return None


def aliexpress_channel_status() -> dict:
    return {
        "platform": "aliexpress",
        "mode": "manual_url_first",
        "oauth_retired": True,
        "auto_sync_enabled": False,
        "reason": "29: Invalid app Key",
    }


def normalize_manual_aliexpress_url(url: str) -> str | None:
    clean = str(url or "").strip()
    if not clean or not _ALIEXPRESS_URL_RE.match(clean):
        return None
    parsed = urlsplit(clean)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    return clean[:1000]


def build_manual_aliexpress_queue_item(
    url: str,
    category: str = "otros",
    title: str | None = None,
    price: float | int | None = None,
    previous_price: float | int | None = None,
    currency: str = "COP",
    image_url: str | None = None,
) -> dict | None:
    norm_url = normalize_manual_aliexpress_url(url)
    if not norm_url:
        return None
    img = str(image_url or "").strip()
    if img and _BAD_IMG_RE.search(img):
        img = ""
    return {
        "external_id": hashlib.sha1(norm_url.encode("utf-8")).hexdigest()[:16],
        "platform": "aliexpress",
        "category": (category or "otros").strip().lower(),
        "title": (title or norm_url)[:220],
        "url": norm_url,
        "price": price,
        "previous_price": previous_price,
        "currency": (currency or "COP").strip().upper(),
        "image_url": img or None,
        "source": "aliexpress_manual_url_first",
    }
