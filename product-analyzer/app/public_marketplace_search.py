"""Búsqueda pública de productos en Amazon y AliExpress sin credenciales de marketplace."""

from __future__ import annotations

import base64
import logging
import os
import re
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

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

DIRECT_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
}

BING_RSS_URL = "https://www.bing.com/search"
DUCKDUCKGO_HTML_URL = "https://html.duckduckgo.com/html/"
REQUEST_TIMEOUT_SECONDS = 5
DIRECT_TIMEOUT_SECONDS = 6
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


def _build_queries(platform: str, clean_query: str) -> tuple[str, ...]:
    if platform == "amazon":
        return (
            f"site:amazon.com/dp {clean_query}",
            f"site:amazon.com {clean_query}",
        )
    return (
        f"site:aliexpress.com/item {clean_query}",
        f"site:aliexpress.com {clean_query}",
    )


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
    url = (raw_url or "").strip()
    if "bing.com/ck/a" not in url:
        return url
    target = (parse_qs(urlparse(url).query).get("u") or [None])[0]
    if not target:
        return url
    if target.startswith(("http://", "https://")):
        return unquote(target)
    if target.startswith("a1"):
        encoded = target[2:]
        encoded += "=" * (-len(encoded) % 4)
        try:
            decoded = base64.urlsafe_b64decode(encoded.encode("ascii")).decode(
                "utf-8", errors="ignore"
            )
            if decoded.startswith(("http://", "https://")):
                return decoded
        except Exception:
            return url
    return url


def _unwrap_search_link(raw_url: str) -> str:
    url = (raw_url or "").strip()
    if url.startswith("//"):
        url = "https:" + url
    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    for key in ("uddg", "url", "target"):
        target = (params.get(key) or [None])[0]
        if target and target.startswith(("http://", "https://")):
            return unquote(target)
    return url


class _DuckDuckGoResults(HTMLParser):
    def __init__(self):
        super().__init__()
        self.items = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        values = dict(attrs)
        classes = set((values.get("class") or "").split())
        if "result__a" in classes or values.get("data-testid") == "result-title-a":
            self.current = {"url": values.get("href") or "", "title": []}

    def handle_data(self, data):
        if self.current is not None:
            self.current["title"].append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.current is not None:
            self.items.append({
                "url": _unwrap_search_link(self.current["url"]),
                "title": " ".join(" ".join(self.current["title"]).split()),
            })
            self.current = None


def _parse_duckduckgo_results(body, platform, clean_query, seen_ids, results, max_items):
    parser = _DuckDuckGoResults()
    parser.feed(body or "")
    for entry in parser.items:
        link = entry["url"]
        if not _matches_marketplace_url(link, platform):
            continue
        try:
            if detect_platform(link) != platform:
                continue
        except ValueError:
            continue
        parsed = urlparse(link)
        normalized_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        external_id = _external_id(normalized_url, platform)
        if not external_id or external_id in seen_ids:
            continue
        title = _clean_title(entry["title"]) or f"{platform.title()} {clean_query}"
        seen_ids.add(external_id)
        results.append({
            "platform": platform,
            "external_id": external_id,
            "title": title[:500],
            "product_url": normalized_url,
            "price": None,
            "currency": None,
            "image_url": None,
            "category": None,
            "source_metadata": {
                "import_method": "public_search_discovery",
                "discovery_source": "duckduckgo_public_html",
                "search_query": clean_query,
            },
        })
        if len(results) >= max_items:
            return


def _duckduckgo_search(platform, clean_query, max_items, seen_ids):
    query = f"site:{'amazon.com' if platform == 'amazon' else 'aliexpress.com'} {clean_query}"
    response = requests.get(
        DUCKDUCKGO_HTML_URL,
        params={"q": query},
        headers=DIRECT_HEADERS,
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    body = response.text[:1_500_000]
    lowered = body.casefold()
    if any(marker in lowered for marker in ("anomaly-modal", "captcha challenge", "bots use duckduckgo", "unusual traffic")):
        raise RuntimeError("El buscador público solicitó verificación; se omite sin intentar eludirla.")
    results = []
    _parse_duckduckgo_results(body, platform, clean_query, seen_ids, results, max_items)
    return results


def _matches_marketplace_url(url: str, platform: str) -> bool:
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    pattern = PRODUCT_PATHS.get(platform)
    if pattern is None:
        return False
    host = parsed.netloc.lower()
    if platform == "amazon" and "amazon." not in host:
        return False
    if platform == "aliexpress" and "aliexpress." not in host:
        return False
    return bool(pattern.search(parsed.path))


def _parse_rss_items(
    root: ET.Element,
    platform: str,
    clean_query: str,
    rss_query: str,
    seen_ids: set[str],
    results: list[dict[str, Any]],
    max_items: int,
) -> None:
    path_pattern = PRODUCT_PATHS[platform]
    for item in root.findall(".//item"):
        link = _unwrap_bing_link((item.findtext("link") or "").strip())
        raw_title = item.findtext("title") or ""
        if not link or not raw_title or not _matches_marketplace_url(link, platform):
            continue

        try:
            detected = detect_platform(link)
        except ValueError:
            continue

        parsed = urlparse(link)
        if detected != platform or not path_pattern.search(parsed.path):
            continue

        normalized_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        external_id = _external_id(normalized_url, platform)
        if external_id in seen_ids:
            continue

        title = _clean_title(raw_title)
        if not title:
            continue

        seen_ids.add(external_id)
        results.append(
            {
                "platform": platform,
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
            return


def _is_requests_get_patched() -> bool:
    get_fn = requests.get
    return hasattr(get_fn, "assert_called") or hasattr(get_fn, "_mock_name")


def _fetch_rss_root(
    session: requests.Session | None,
    rss_query: str,
    patched: bool,
) -> ET.Element:
    if patched or session is None:
        response = requests.get(
            BING_RSS_URL,
            params={"format": "rss", "q": rss_query},
            headers=HEADERS,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
    else:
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
) -> list[dict[str, Any]]:
    """Busca enlaces públicos de productos vía RSS y respaldo directo sin credenciales."""
    normalized_platform = _normalize_platform(platform)
    clean_query = _clean_query(query)
    if not clean_query:
        return []

    max_items = _clamp_limit(limit)
    queries = _build_queries(normalized_platform, clean_query)

    results: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    last_error: Exception | None = None

    patched = _is_requests_get_patched()
    session = None if patched else requests.Session()
    try:
        for rss_query in queries:
            try:
                root = _fetch_rss_root(session, rss_query, patched)
            except (requests.RequestException, RuntimeError) as exc:
                logger.warning(
                    "Fallo consultando RSS público (%s, q=%r): %s",
                    normalized_platform,
                    rss_query,
                    exc,
                )
                last_error = exc
                continue

            _parse_rss_items(
                root=root,
                platform=normalized_platform,
                clean_query=clean_query,
                rss_query=rss_query,
                seen_ids=seen_ids,
                results=results,
                max_items=max_items,
            )
            if len(results) >= max_items:
                return results
    finally:
        if session is not None:
            session.close()

    remaining = max_items - len(results)
    if remaining > 0:
        try:
            fallback_results = _duckduckgo_search(normalized_platform, clean_query, remaining, seen_ids)
            results.extend(fallback_results)
        except (requests.RequestException, RuntimeError) as exc:
            logger.warning("Fallo en búsqueda pública alternativa (%s, q=%r): %s", normalized_platform, clean_query, exc)
            last_error = exc

    remaining = max_items - len(results)
    if remaining > 0:
        try:
            fallback_results = _direct_search_fallback(normalized_platform, clean_query, remaining, seen_ids)
            results.extend(fallback_results)
        except (requests.RequestException, RuntimeError) as exc:
            last_error = exc
        else:
            last_error = None

    if results:
        return results
    if last_error is not None:
        raise last_error
    return []


def _direct_search_fallback(
    platform: str,
    clean_query: str,
    max_items: int,
    seen_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    seen = seen_ids if seen_ids is not None else set()
    results: list[dict[str, Any]] = []
    try:
        if platform == "amazon":
            url = f"https://www.amazon.com/gp/aw/s?k={quote(clean_query)}"
            resp = requests.get(url, headers=DIRECT_HEADERS, timeout=DIRECT_TIMEOUT_SECONDS)
            resp.raise_for_status()
            if any(marker in resp.text.casefold() for marker in (
                "captcha", "robot check", "unusual traffic", "verify you are human",
                "automated access", "access denied", "security verification",
            )):
                raise RuntimeError("La tienda solicitó verificación o bloqueó la consulta pública.")
            asins = [
                asin
                for asin in dict.fromkeys(re.findall(r'data-asin="([A-Z0-9]{10})"', resp.text))
                if asin and not asin.startswith("000") and asin not in seen
            ]
            for asin in asins[:max_items]:
                seen.add(asin)
                results.append(
                    {
                        "platform": "amazon",
                        "external_id": asin,
                        "title": f"Amazon {clean_query} ({asin})"[:500],
                        "product_url": f"https://www.amazon.com/dp/{asin}",
                        "price": None,
                        "currency": None,
                        "image_url": None,
                        "category": None,
                        "source_metadata": {
                            "import_method": "public_search_discovery",
                            "discovery_source": "direct_marketplace_search",
                            "search_query": clean_query,
                        },
                    }
                )
        elif platform == "aliexpress":
            slug = quote(clean_query.replace(" ", "-"))
            url = f"https://www.aliexpress.com/w/wholesale-{slug}.html"
            resp = requests.get(url, headers=DIRECT_HEADERS, timeout=DIRECT_TIMEOUT_SECONDS)
            resp.raise_for_status()
            if any(marker in resp.text.casefold() for marker in (
                "captcha", "robot check", "unusual traffic", "verify you are human",
                "automated access", "access denied", "security verification",
            )):
                raise RuntimeError("La tienda solicitó verificación o bloqueó la consulta pública.")
            item_ids = [
                item_id
                for item_id in dict.fromkeys(re.findall(r"/item/(\d{10,18})\.html", resp.text))
                if item_id not in seen
            ]
            for item_id in item_ids[:max_items]:
                seen.add(item_id)
                results.append(
                    {
                        "platform": "aliexpress",
                        "external_id": item_id,
                        "title": f"AliExpress {clean_query} ({item_id})"[:500],
                        "product_url": f"https://www.aliexpress.com/item/{item_id}.html",
                        "price": None,
                        "currency": None,
                        "image_url": None,
                        "category": None,
                        "source_metadata": {
                            "import_method": "public_search_discovery",
                            "discovery_source": "direct_marketplace_search",
                            "search_query": clean_query,
                        },
                    }
                )
    except (requests.RequestException, RuntimeError) as exc:
        logger.warning(
            "Fallo en búsqueda directa pública (%s, q=%r): %s", platform, clean_query, exc
        )
        raise
    return results
