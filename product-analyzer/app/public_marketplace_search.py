"""Búsqueda pública de productos en Amazon y AliExpress sin credenciales de marketplace."""
import re
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

import requests

from url_import import _external_id, detect_platform

PRODUCT_PATHS = {
    "amazon": re.compile(r"/(?:dp|gp/product|gp/aw/d)/[A-Z0-9]{10}(?:/|$)", re.I),
    "aliexpress": re.compile(r"/item/\d+(?:\.html)?(?:/|$)", re.I),
}
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; CentralRadar/1.0; +https://central-7ykr.vercel.app)",
    "Accept": "application/rss+xml, application/xml;q=0.9, text/xml;q=0.8",
}


def search_public_marketplace(platform, query, limit=2):
    platform = str(platform or "").strip().lower()
    if platform not in PRODUCT_PATHS:
        raise ValueError("Marketplace no admitido.")
    clean_query = " ".join(str(query or "").split())[:100]
    if not clean_query:
        return []
    limit = max(1, min(10, int(limit or 2)))
    domain = "amazon.com" if platform == "amazon" else "aliexpress.com"
    path_query = (
        f"site:{domain}/dp OR site:{domain}/gp/product"
        if platform == "amazon"
        else f"site:{domain}/item"
    )
    queries = (f"{path_query} {clean_query}", f"site:{domain} {clean_query}")
    results = []
    seen = set()
    had_valid_feed = False
    last_error = None
    for rss_query in queries:
        try:
            response = requests.get(
                "https://www.bing.com/search",
                params={"format": "rss", "q": rss_query},
                headers=HEADERS,
                timeout=8,
            )
            response.raise_for_status()
            try:
                root = ET.fromstring(response.content)
            except ET.ParseError as exc:
                last_error = RuntimeError("El buscador público devolvió un feed inválido.")
                last_error.__cause__ = exc
                continue
            had_valid_feed = True
            last_error = None
        except requests.RequestException as exc:
            last_error = exc
            continue
        for node in root.findall(".//item"):
            link = (node.findtext("link") or "").strip()
            title = " ".join((node.findtext("title") or "").split())
            if not link or not title:
                continue
            try:
                detected = detect_platform(link)
            except ValueError:
                continue
            parsed = urlparse(link)
            if detected != platform or not PRODUCT_PATHS[platform].search(parsed.path):
                continue
            normalized = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
            external_id = _external_id(normalized, platform)
            if external_id in seen:
                continue
            title = re.sub(r"\s*[-|]\s*(Amazon\.com|AliExpress)(?:\s+.*)?$", "", title, flags=re.I).strip()
            if len(title) < 5:
                continue
            seen.add(external_id)
            results.append({
                "platform": platform,
                "external_id": external_id,
                "title": title[:500],
                "product_url": normalized,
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
            })
            if len(results) >= limit:
                return results
    if results:
        return results
    if last_error:
        raise last_error
    return []
