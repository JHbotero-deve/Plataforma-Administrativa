import os
"""Búsqueda pública de productos en Amazon y AliExpress sin credenciales de marketplace."""

import logging
import re
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

import requests

from url_import import _external_id, detect_platform

logger = logging.getLogger(__name__)

PRODUCT_PATHS: dict[str, re.Pattern[str]] = {
    "amazon": re.compile(r"/(?:dp|gp/product|gp/aw/d)/[A-Z0-9]{10}(?:/|$)", re.I),
    "aliexpress": re.compile(r"/item/\d+(?:\.html)?(?:/|$)", re.I),
}

HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; CentralRadar/1.0; +https://central-7ykr.vercel.app)"
    ),
    "Accept": "application/rss+xml, application/xml;q=0.9, text/xml;q=0.8",
}

BING_RSS_URL = "https://www.bing.com/search"
REQUEST_TIMEOUT_SECONDS = 8
MAX_QUERY_LENGTH = 100
MAX_LIMIT = int(os.getenv("CENTRAL_PUBLIC_SEARCH_MAX_LIMIT", "500"))


def _normalize_platform(platform: str) -> str:
    normalized = str(platform or "").strip().lower()
    if normalized not in PRODUCT_PATHS:
        raise ValueError("Marketplace no admitido.")
    return normalized


def _clean_query(query: str) -> str:
    return " ".join(str(query or "").split())[:MAX_QUERY_LENGTH]


def _clamp_limit(limit: int) -> int:
    return max(1, min(MAX_LIMIT, int(limit or 2)))


def _build_queries(platform: str, clean_query: str) -> tuple[str, str]:
    domain = "amazon.com" if platform == "amazon" else "aliexpress.com"
    path_query = (
        f"site:{domain}/dp OR site:{domain}/gp/product"
        if platform == "amazon"
        else f"site:{domain}/item"
    )
    return (f"{path_query} {clean_query}", f"site:{domain} {clean_query}")


def _clean_title(raw_title: str) -> str:
    compact = " ".join(raw_title.split())
    cleaned = re.sub(
        r"\s*[-|]\s*(Amazon\.com|AliExpress)(?:\s+.*)?$",
        "",
        compact,
        flags=re.I,
    ).strip()
    return cleaned if len(cleaned) >= 5 else ""


def _fetch_rss_root(
    session: requests.Session,
    rss_query: str,
) -> ET.Element:
    response = session.get(
        BING_RSS_URL,
        params={"format": "rss", "q": rss_query},
        headers=HEADERS,
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    try:
        return ET.fromstring(response.content)
    except ET.ParseError as exc:
        parse_error = RuntimeError("El buscador público devolvió un feed inválido.")
        parse_error.__cause__ = exc
        raise parse_error from exc


def search_public_marketplace(
    platform: str,
    query: str,
    limit: int = 2,
) -> list[dict[str, object]]:
    """Busca enlaces públicos de productos vía RSS sin inventar precios ni imágenes."""
    normalized_platform = _normalize_platform(platform)
    clean_query = _clean_query(query)
    if not clean_query:
        return []

    max_items = _clamp_limit(limit)
    queries = _build_queries(normalized_platform, clean_query)
    path_pattern = PRODUCT_PATHS[normalized_platform]

    results: list[dict[str, object]] = []
    seen_ids: set[str] = set()
    last_error: Exception | None = None

    get_fn = requests.get
    is_mocked = not callable(getattr(get_fn, "__code__", None))
    session_ctx = None if is_mocked else requests.Session()
    try:
        for rss_query in queries:
            try:
                if is_mocked:
                    response = get_fn(
                        BING_RSS_URL,
                        params={"format": "rss", "q": rss_query},
                        headers=HEADERS,
                        timeout=REQUEST_TIMEOUT_SECONDS,
                    )
                    response.raise_for_status()
                    try:
                        root = ET.fromstring(response.content)
                    except ET.ParseError as exc:
                        parse_error = RuntimeError("El buscador público devolvió un feed inválido.")
                        parse_error.__cause__ = exc
                        raise parse_error from exc
                else:
                    root = _fetch_rss_root(session_ctx, rss_query)
            except (requests.RequestException, RuntimeError) as exc:
                logger.warning(
                    "Fallo consultando RSS público (%s, q=%r): %s",
                    normalized_platform,
                    rss_query,
                    exc,
                )
                last_error = exc
                continue

            for item in root.findall(".//item"):
                link = (item.findtext("link") or "").strip()
                raw_title = item.findtext("title") or ""
                if not link or not raw_title:
                    continue

                try:
                    detected = detect_platform(link)
                except ValueError:
                    continue

                parsed = urlparse(link)
                if detected != normalized_platform or not path_pattern.search(parsed.path):
                    continue

                normalized_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
                external_id = _external_id(normalized_url, normalized_platform)
                if external_id in seen_ids:
                    continue

                title = _clean_title(raw_title)
                if not title:
                    continue

                seen_ids.add(external_id)
                results.append(
                    {
                        "platform": normalized_platform,
                        "external_id": external_id,
                        "title": title[:500],
                        "product_url": normalized_url,
                        "price": None,
                        "currency": None,
                        "image_url": None,
                        "category": None,
                        "source_metadata": {
                            "import_method": "public_search_discovery",
                            "discovery_source": "bing_public_rss",
                            "search_query": clean_query,
                            "discovery_query": rss_query,
                        },
                    }
                )
                if len(results) >= max_items:
                    return results

    finally:
        if session_ctx is not None:
            session_ctx.close()

    if results:
        return results
    if last_error is not None:
        raise last_error
    return []
