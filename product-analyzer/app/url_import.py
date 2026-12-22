"""URL import: detects platform, filters assets, and builds product dict."""

from __future__ import annotations

import hashlib
import logging
import math
import re
from typing import Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

AMAZON_DOMAINS = (
    "amazon.com", "amazon.ca", "amazon.com.mx", "amazon.co.uk", "amazon.de",
    "amazon.es", "amazon.fr", "amazon.it", "amazon.co.jp", "amazon.com.au",
    "amazon.in", "amazon.nl", "amazon.se", "amazon.pl", "amazon.ae",
    "amazon.sg", "amazon.com.tr", "amazon.com.br",
)
AMAZON_SHORTLINKS = {
    "amzn.to", "amzn.eu", "amzn.asia", "amzn.com", "amzn.ca",
    "amzn.de", "amzn.co.uk", "a.co", "link.amazon",
}
ALIEXPRESS_DOMAINS = (
    "aliexpress.com", "es.aliexpress.com", "aliexpress.us", "aliexpress.ru",
)
ALIEXPRESS_SHORTLINKS = {
    "a.aliexpress.com", "s.click.aliexpress.com", "click.aliexpress.com", "alii.pub",
}
ASIN_RE = re.compile(r"/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})(?:[/?]|$)", re.I)
ALIEXPRESS_ITEM_RE = re.compile(r"/item/(\d+)(?:\.html)?", re.I)
_BAD_IMAGE_RE = re.compile(
    r"(\.svg($|\?)|01rrzVoKd5L|placeholder|example\.com|enlace-de-la-imagen\.jpg)",
    re.I,
)

ALLOWED_CATEGORIES = {
    "ropa", "calzado", "accesorios", "tecnologia", "hogar", "moda",
    "deportes", "belleza", "bienestar", "juguetes", "oficina",
    "motos", "ferreteria",
}


def _host_matches(host: str, domains) -> bool:
    return any(
        host in {domain, "www." + domain, "m." + domain, "smile." + domain}
        for domain in domains
    )


def detect_platform(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme != "https":
        raise ValueError("La URL del producto debe usar HTTPS.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("La URL contiene un puerto no válido.") from exc
    if parsed.username or parsed.password or port not in (None, 443):
        raise ValueError("La URL contiene credenciales o un puerto no permitido.")
    if _host_matches(host, AMAZON_DOMAINS) or host in AMAZON_SHORTLINKS:
        return "amazon"
    if _host_matches(host, ALIEXPRESS_DOMAINS) or host in ALIEXPRESS_SHORTLINKS:
        return "aliexpress"
    raise ValueError(
        "La URL debe pertenecer a Amazon o AliExpress mediante un dominio oficial o enlace corto oficial."
    )


def _external_id(url: str, platform: str) -> str:
    parsed = urlparse(url)
    if platform == "amazon":
        match = ASIN_RE.search(parsed.path)
        if match:
            return match.group(1).upper()
    elif platform == "aliexpress":
        match = ALIEXPRESS_ITEM_RE.search(parsed.path)
        if match:
            return match.group(1)
    match_digits = re.search(r"(\d{8,})", parsed.path + parsed.query)
    if match_digits:
        return match_digits.group(1)
    return "URL-" + hashlib.sha256(url.encode("utf-8")).hexdigest()[:24].upper()


def _sanitize_image_url(image_url: Optional[str]) -> Optional[str]:
    cleaned = (image_url or "").strip()
    if not cleaned:
        return None
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme not in ("http", "https") or not host:
        raise ValueError("La imagen debe ser una URL HTTP o HTTPS válida.")
    if host in {"enlace-de-la-imagen.jpg", "example.com", "www.example.com", "placeholder.com"}:
        return None
    if _BAD_IMAGE_RE.search(cleaned):
        return None
    return cleaned


def import_url(
    url: str,
    category: Optional[str] = None,
    title: Optional[str] = None,
    price: Optional[float] = None,
    currency: Optional[str] = None,
    image_url: Optional[str] = None,
    external_id: Optional[str] = None,
) -> dict:
    url = (url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("La URL debe comenzar con https://.")

    platform = detect_platform(url)
    resolved_url = url

    supplied_id = str(external_id or "").strip()
    detected_id = _external_id(resolved_url, platform)
    resolved_external_id = (
        supplied_id[:150]
        if supplied_id and not supplied_id.upper().startswith("URL-")
        else detected_id
    )
    external_id_source = (
        "user"
        if supplied_id and not supplied_id.upper().startswith("URL-")
        else "url"
        if not detected_id.startswith("URL-")
        else "pending_redirect"
    )
    raw_title = (title or "").strip()
    final_title = raw_title or f"Producto {platform.title()} {resolved_external_id}"
    final_image = _sanitize_image_url(image_url)
    final_price = price
    final_currency = (currency or "").strip().upper()[:10] or ("USD" if platform == "amazon" else None)
    category_value = str(category or "").strip().lower()
    final_category = category_value if category_value in ALLOWED_CATEGORIES else None

    if final_price is not None and (
        not math.isfinite(float(final_price)) or float(final_price) <= 0
    ):
        raise ValueError("El precio debe ser un número mayor que cero.")

    missing_fields = []
    if not raw_title:
        missing_fields.append("title")
    if final_price is None:
        missing_fields.append("price")
    if not final_category:
        missing_fields.append("category")
    if not final_image:
        missing_fields.append("image_url")
    raw_currency = str(currency or "").strip()
    if not final_currency or (not raw_currency and final_price is not None and final_currency.upper() == "USD"):
        if "currency" not in missing_fields:
            missing_fields.append("currency")

    return {
        "platform": platform,
        "external_id": resolved_external_id,
        "title": final_title[:500],
        "category": final_category,
        "image_url": final_image,
        "product_url": resolved_url,
        "price": final_price,
        "currency": final_currency,
        "rating": None,
        "reviews_count": None,
        "gallery_urls": [final_image] if final_image else [],
        "sales_estimate": None,
        "source_metadata": {
            "import_method": "authorized_cli_url",
            "metadata_source": (
                "cli"
                if any(v is not None and v != "" for v in (title, price, image_url, final_category, currency))
                else "url_only"
            ),
            "manual_fields": [
                field
                for field, supplied in (
                    ("title", title),
                    ("price", price),
                    ("image_url", final_image),
                    ("currency", currency),
                    ("category", final_category),
                )
                if supplied is not None and supplied != ""
            ],
            "category_source": "user" if final_category else None,
            "original_url": url,
            "resolved_url": resolved_url,
            "external_id_source": external_id_source,
            "gallery_urls": [final_image] if final_image else [],
            "missing_fields": missing_fields,
            "field_sources": {
                "title": "user" if raw_title else "url",
                **{
                    key: "user"
                    for key, supplied in (
                        ("price", final_price is not None),
                        ("currency", bool(final_currency)),
                        ("image_url", bool(final_image)),
                        ("category", bool(final_category)),
                    )
                    if supplied
                },
            },
        },
    }
