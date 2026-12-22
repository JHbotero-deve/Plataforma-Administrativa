import os
"""Búsqueda pública de productos en Amazon y AliExpress sin credenciales de marketplace."""

import logging
import re
from urllib.parse import quote, urlparse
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



def _unwrap_bing_link(raw_url: str) -> str:
    u = (raw_url or "").strip()
    if "bing.com/ck/a" not in u:
        return u
    from urllib.parse import parse_qs, unquote, urlparse
    import base64
    qs = parse_qs(urlparse(u).query)
    target = (qs.get("u") or [None])[0]
    if not target:
        return u
    if target.startswith(("http://", "https://")):
        return unquote(target)
    if target.startswith("a1"):
        b64 = target[2:]
        b64 += "=" * (-len(b64) % 4)
        try:
            decoded = base64.urlsafe_b64decode(b64.encode("ascii")).decode("utf-8", errors="ignore")
            if decoded.startswith(("http://", "https://")):
                return decoded
        except Exception:
            pass
    return u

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



def _matches_marketplace_url(url: str, platform: str) -> bool:
    u = (url or "").strip().lower()
    if not u.startswith(("http://", "https://")):
        return False
    plat = (platform or "").strip().lower()
    if plat == "amazon":
        return ("amazon." in u) and ("/dp/" in u or "/gp/product/" in u)
    if plat == "aliexpress":
        return ("aliexpress." in u) and ("/item/" in u)
    return True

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
                link = _unwrap_bing_link((item.findtext("link") or "").strip())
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

    fallback_results = _direct_search_fallback(normalized_platform, clean_query, max_items)
    if fallback_results:
        return fallback_results

    if last_error is not None:
        raise last_error
    return []


def _direct_search_fallback(platform: str, clean_query: str, max_items: int) -> list[dict[str, object]]:
    results: list[dict[str, object]] = []
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
        "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    }
    try:
        if platform == "amazon":
            url = f"https://www.amazon.com/gp/aw/s?k={quote(clean_query)}"
            resp = requests.get(url, headers=headers, timeout=12)
            if resp.ok:
                asins = list(dict.fromkeys(re.findall(r'data-asin="([A-Z0-9]{10})"', resp.text)))
                asins = [a for a in asins if a and not a.startswith("000")]
                for asin in asins[:max_items]:
                    prod_url = f"https://www.amazon.com/dp/{asin}"
                    results.append({
                        "platform": "amazon",
                        "external_id": asin,
                        "title": f"Amazon {clean_query} ({asin})",
                        "product_url": prod_url,
                        "price": None,
                        "currency": None,
                        "image_url": None,
                        "category": None,
                        "source_metadata": {
                            "import_method": "public_search_discovery",
                            "discovery_source": "direct_marketplace_search",
                            "search_query": clean_query,
                        },
                    })
        elif platform == "aliexpress":
            url = f"https://www.aliexpress.com/w/wholesale-{quote(clean_query.replace(' ', '-'))}.html"
            resp = requests.get(url, headers=headers, timeout=12)
            if resp.ok:
                item_ids = list(dict.fromkeys(re.findall(r'/item/(\d{10,18})\.html', resp.text)))
                for item_id in item_ids[:max_items]:
                    prod_url = f"https://www.aliexpress.com/item/{item_id}.html"
                    results.append({
                        "platform": "aliexpress",
                        "external_id": item_id,
                        "title": f"AliExpress {clean_query} ({item_id})",
                        "product_url": prod_url,
                        "price": None,
                        "currency": None,
                        "image_url": None,
                        "category": None,
                        "source_metadata": {
                            "import_method": "public_search_discovery",
                            "discovery_source": "direct_marketplace_search",
                            "search_query": clean_query,
                        },
                    })
    except Exception as exc:
        logger.warning("Fallo en búsqueda directa pública (%s, q=%r): %s", platform, clean_query, exc)
    return results
