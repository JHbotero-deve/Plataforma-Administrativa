"""Búsqueda de catálogo mediante Amazon Creators API oficial con fallback URL-first."""
import hashlib
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit, urlunparse

import requests

from analysis import score_product
from db import get_connection, upsert_product
from pricing import build_customer_offer, publish_discounted_offer
from storefront_sections import ensure_storefront_section_storage, get_refill_sections

API_URL = "https://creatorsapi.amazon"
TOKEN_CACHE = {"value": None, "expires_at": 0, "version": None}
TOKEN_ENDPOINTS = {
    "3.1": "https://api.amazon.com/auth/o2/token",
    "3.2": "https://api.amazon.co.uk/auth/o2/token",
    "3.3": "https://api.amazon.co.jp/auth/o2/token",
}
RESOURCES = [
    "images.primary.large",
    "images.variants.large",
    "itemInfo.title",
    "itemInfo.features",
    "itemInfo.byLineInfo",
    "itemInfo.classifications",
    "offersV2.listings.price",
    "offersV2.listings.merchantInfo",
]
BAD_IMAGE_RE = re.compile(r"(\.svg($|\?)|01rrzVoKd5L|enlace-de-la-imagen\.jpg|placeholder|example\.com)", re.I)
ASIN_RE = re.compile(r"/(?:dp|gp/product|exec/obidos/ASIN)/([A-Z0-9]{10})", re.I)


def _env(name, default=""):
    target = name.replace("\u00a0", "").strip().casefold()
    for key, value in os.environ.items():
        if key.replace("\u00a0", "").strip().casefold() == target and value and str(value).strip():
            return str(value).strip()
    return default


def _partner_tag():
    return _env("AMAZON_PARTNER_TAG") or _env("AMAZON_ASSOCIATE_TAG") or "jh0c35-20"


def _configuration():
    version = _env("AMAZON_CREDENTIAL_VERSION", "3.1")
    endpoint = TOKEN_ENDPOINTS.get(version)
    credential_id = _env("AMAZON_CREDENTIAL_ID")
    credential_secret = _env("AMAZON_CREDENTIAL_SECRET")
    partner_tag = _partner_tag()
    marketplace = _env("AMAZON_MARKETPLACE", "www.amazon.com").strip().lower()
    marketplace = marketplace.removeprefix("https://").removeprefix("http://").strip("/")
    if not endpoint or not credential_id or not credential_secret or not partner_tag:
        raise RuntimeError("Amazon Creators API sin credenciales OAuth; usando cola URL-first.")
    allowed_domains = {
        "www.amazon.com", "amazon.com", "www.amazon.ca", "amazon.ca", "www.amazon.com.mx",
        "www.amazon.co.uk", "www.amazon.de", "www.amazon.es", "www.amazon.fr", "www.amazon.it",
        "www.amazon.co.jp", "www.amazon.com.au", "www.amazon.in", "www.amazon.com.br",
        "www.amazon.nl", "www.amazon.se", "www.amazon.pl", "www.amazon.ae", "www.amazon.sg",
        "www.amazon.com.tr",
    }
    if marketplace not in allowed_domains:
        raise RuntimeError("AMAZON_MARKETPLACE no pertenece a un dominio Amazon admitido.")
    return version, endpoint, credential_id, credential_secret, partner_tag, marketplace


def _access_token(config):
    version, endpoint, credential_id, credential_secret, _, _ = config
    if TOKEN_CACHE["value"] and TOKEN_CACHE["version"] == version and time.time() < TOKEN_CACHE["expires_at"] - 120:
        return TOKEN_CACHE["value"]
    scopes_to_try = [
        _env("AMAZON_OAUTH_SCOPE", "creatorsapi/default"),
        "creatorsapi::default",
        "creatorsapi:default",
    ]
    response = None
    for sc in dict.fromkeys(s for s in scopes_to_try if s):
        response = requests.post(
            endpoint,
            data={
                "grant_type": "client_credentials",
                "client_id": credential_id,
                "client_secret": credential_secret,
                "scope": sc,
            },
            timeout=20,
        )
        if response.ok or "invalid_scope" not in response.text:
            break
    if not response.ok:
        raise RuntimeError(f"Amazon OAuth rechazó la autenticación (HTTP {response.status_code}).")
    payload = response.json()
    token = payload.get("access_token") if isinstance(payload, dict) else None
    if not token:
        raise RuntimeError("Amazon OAuth no devolvió un token de acceso.")
    TOKEN_CACHE.update({
        "value": token,
        "version": version,
        "expires_at": time.time() + int(payload.get("expires_in") or 3600),
    })
    return token


def _safe_url(value, image=False):
    try:
        parsed = urlsplit(str(value or "").strip())
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme != "https" or not host or parsed.username or parsed.password or port not in {None, 443}:
        return None
    if image:
        if BAD_IMAGE_RE.search(parsed.geturl()):
            return None
        allowed = host in {"m.media-amazon.com", "images-na.ssl-images-amazon.com", "images-eu.ssl-images-amazon.com"}
    else:
        allowed = host == "amazon.com" or host.endswith(".amazon.com") or any(
            host == d or host.endswith("." + d)
            for d in (
                "amazon.ca", "amazon.com.mx", "amazon.co.uk", "amazon.de", "amazon.es",
                "amazon.fr", "amazon.it", "amazon.co.jp", "amazon.com.au", "amazon.in",
                "amazon.com.br", "amazon.nl", "amazon.se", "amazon.pl", "amazon.ae",
                "amazon.sg", "amazon.com.tr",
            )
        )
    return parsed.geturl() if allowed else None


def _ensure_partner_tag(url: str) -> str:
    tag = _partner_tag()
    if not tag:
        return url
    parsed = urlsplit(url)
    qs = parse_qs(parsed.query)
    if "tag" not in qs:
        qs["tag"] = [tag]
        return urlunparse(parsed._replace(query=urlencode(qs, doseq=True)))
    return url


def _queue_candidates(category=None, query=None):
    """Lee URLs reales de Amazon desde la cola URL-first (nunca inventa ASINs)."""
    temp_dir = Path(_env("TEMP") or _env("TMP") or "/tmp")
    queue_files = [temp_dir / "entradas_telegram.jsonl", Path("entradas_telegram.jsonl")]
    q_terms = [t.lower() for t in re.findall(r"\w+", str(query or "")) if len(t) > 2]
    out = []
    seen = set()

    for qf in queue_files:
        if not qf.exists():
            continue
        for raw in qf.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip().lstrip("\ufeff")
            if not line or line.startswith("#"):
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            raw_url = str(rec.get("url") or rec.get("product_url") or "").strip()
            safe_url = _safe_url(raw_url, image=False)
            if not safe_url or re.search(r"/dp/B0(MOTO|FERR)\d+", safe_url, re.I):
                continue
            tagged_url = _ensure_partner_tag(safe_url)
            if tagged_url in seen:
                continue
            cat = str(rec.get("category") or category or "otros").strip().lower()
            if category and cat != str(category).strip().lower():
                continue
            title = str(rec.get("title") or "").strip()
            if q_terms and title and not any(t in title.lower() for t in q_terms):
                continue
            img = _safe_url(rec.get("image_url"), image=True)
            if not img:
                continue
            try:
                price = float(rec["price"]) if rec.get("price") is not None else None
            except (TypeError, ValueError):
                price = None
            if price is None or price <= 0:
                continue
            try:
                prev_price = float(rec["previous_price"]) if rec.get("previous_price") is not None else None
            except (TypeError, ValueError):
                prev_price = None
            m_asin = ASIN_RE.search(tagged_url)
            ext_id = (m_asin.group(1).upper() if m_asin else hashlib.sha1(tagged_url.encode()).hexdigest()[:16])
            seen.add(tagged_url)
            out.append({
                "platform": "amazon",
                "external_id": ext_id,
                "title": (title or f"Amazon {ext_id}")[:500],
                "description": None,
                "image_url": img,
                "gallery_urls": [img],
                "product_url": tagged_url,
                "price": price,
                "previous_price": prev_price if prev_price and prev_price > price else None,
                "currency": str(rec.get("currency") or "USD").upper()[:10],
                "rating": None,
                "reviews_count": 0,
                "sales_estimate": None,
                "category": cat,
                "seller": None,
                "source_metadata": {
                    "import_method": "telegram_url_first_queue",
                    "metadata_source": "user_queue",
                    "partner_tag": _partner_tag(),
                },
            })
    if out:
        print(f"[amazon-creators] queue candidates ready: {len(out)}")
    return out


def _display_value(value):
    return value.get("displayValue") or value.get("value") if isinstance(value, dict) else value


def _amount(value):
    if not isinstance(value, dict):
        return None
    money = value.get("money") or value
    raw = money.get("amount") if isinstance(money, dict) else None
    try:
        amount = float(raw)
        return amount if amount > 0 else None
    except (TypeError, ValueError):
        return None


def normalize_item(item, category, marketplace="www.amazon.com"):
    if not isinstance(item, dict):
        return None
    asin = str(item.get("asin") or "").strip().upper()
    info = item.get("itemInfo") or {}
    title = str(_display_value(info.get("title")) or "").strip()
    features_data = info.get("features") or {}
    features = features_data.get("displayValues") or [] if isinstance(features_data, dict) else []
    brand_data = (info.get("byLineInfo") or {}).get("brand") or {}
    brand = str(_display_value(brand_data) or "").strip()
    description_parts = ([f"Marca: {brand}"] if brand else []) + [
        str(_display_value(feature)).strip()
        for feature in features
        if _display_value(feature) and str(_display_value(feature)).strip()
    ]
    description = " · ".join(dict.fromkeys(description_parts))[:5000] or None
    raw_url = _safe_url(item.get("detailPageURL"))
    url = _ensure_partner_tag(raw_url) if raw_url else None
    images = item.get("images") or {}
    primary = images.get("primary") or {}
    image = _safe_url((primary.get("large") or {}).get("url"), image=True)
    if not asin or not title or not url or not image:
        return None
    gallery = [image]
    for variant in (images.get("variants") or []):
        if isinstance(variant, dict):
            cand = _safe_url(((variant.get("large") or {}).get("url")), image=True)
            if cand and cand not in gallery:
                gallery.append(cand)
    listings = ((item.get("offersV2") or {}).get("listings") or [])
    listing = listings[0] if listings and isinstance(listings[0], dict) else {}
    price_data = listing.get("price") or {}
    current_price = _amount(price_data)
    saving_basis = price_data.get("savingBasis") or {}
    previous_price = _amount(saving_basis)
    if current_price is None:
        return None
    currency = str((price_data.get("money") or {}).get("currency") or (saving_basis.get("money") or {}).get("currency") or "USD").upper()
    merchant = listing.get("merchantInfo") or {}
    seller_name = str(merchant.get("name") or "").strip()
    seller_id = str(merchant.get("id") or seller_name).strip()
    seller = {"external_id": seller_id, "name": seller_name} if seller_name and seller_id else None
    return {
        "platform": "amazon",
        "external_id": asin,
        "title": title[:500],
        "description": description,
        "image_url": image,
        "gallery_urls": gallery[:10],
        "product_url": url,
        "price": current_price,
        "previous_price": previous_price if previous_price and previous_price > current_price else None,
        "currency": currency[:10],
        "rating": None,
        "reviews_count": 0,
        "sales_estimate": None,
        "category": category,
        "seller": seller,
        "source_metadata": {
            "import_method": "amazon_creators_api",
            "metadata_source": "amazon_creators_api",
            "marketplace": marketplace,
            "partner_tag": _partner_tag(),
            **({"brand": brand} if brand else {}),
        },
    }


def _api_search(config, keywords, limit, page=1):
    _, _, _, _, partner_tag, marketplace = config
    payload = {
        "keywords": keywords,
        "searchIndex": "All",
        "itemCount": min(max(int(limit), 1), 10),
        "itemPage": min(max(int(page), 1), 10),
        "sortBy": "Relevance",
        "partnerTag": partner_tag,
        "marketplace": marketplace,
        "resources": RESOURCES,
    }
    response = requests.post(
        f"{API_URL}/catalog/v1/searchItems",
        headers={
            "Authorization": f"Bearer {_access_token(config)}",
            "Content-Type": "application/json",
            "x-marketplace": marketplace,
        },
        json=payload,
        timeout=30,
    )
    if response.status_code == 401:
        TOKEN_CACHE.update({"value": None, "expires_at": 0, "version": None})
        response = requests.post(
            f"{API_URL}/catalog/v1/searchItems",
            headers={
                "Authorization": f"Bearer {_access_token(config)}",
                "Content-Type": "application/json",
                "x-marketplace": marketplace,
            },
            json=payload,
            timeout=30,
        )
    if not response.ok:
        raise RuntimeError(f"Amazon Creators API SearchItems respondió HTTP {response.status_code}.")
    data = response.json()
    return ((data.get("searchResult") or {}).get("items") or []) if isinstance(data, dict) else []


def search_products(keywords, category, limit=10, page=1):
    try:
        config = _configuration()
        items = [
            product
            for item in _api_search(config, keywords, limit, page)
            if (product := normalize_item(item, category, config[5]))
        ]
        if items:
            return items
    except RuntimeError:
        pass
    return _queue_candidates(category=category, query=keywords)[:max(1, int(limit))]


def _publish_candidate(conn, category, product):
    product_id = upsert_product(conn, "amazon", category, product)
    price = product.get("price")
    if price is None or float(price) <= 0:
        return None
    with conn.cursor() as cur:
        cur.execute(
            """SELECT AVG(p.current_price) AS average
               FROM products p JOIN platforms pl ON pl.id=p.platform_id
               JOIN categories c ON c.id=p.category_id
               WHERE pl.name='amazon' AND c.name=%s AND p.currency=%s
                 AND p.current_price IS NOT NULL AND p.is_active=TRUE""",
            (category, product["currency"]),
        )
        average = float((cur.fetchone() or {}).get("average") or price)
    score = score_product(conn, product_id, average)
    offer = build_customer_offer(price, product.get("previous_price"))
    if offer:
        published = publish_discounted_offer(conn, product_id, {
            "title": product["title"],
            "current_price": price,
            "previous_price": product.get("previous_price"),
            "currency": product["currency"],
            "image_url": product["image_url"],
            "product_url": product["product_url"],
        }, score)
        return (product_id, score) if published else None
    from pricing import publish_catalog_product
    published = publish_catalog_product(conn, product_id, {
        "platform": "amazon",
        "title": product["title"],
        "current_price": price,
        "previous_price": product.get("previous_price"),
        "currency": product["currency"],
        "image_url": product["image_url"],
        "product_url": product["product_url"],
        "category": category,
        "source_metadata": product.get("source_metadata") or {},
    }, score)
    return (product_id, score) if published else (product_id, score)


def run_amazon_storefront_refill():
    ensure_storefront_section_storage()
    has_api = True
    try:
        _configuration()
    except RuntimeError:
        has_api = False

    conn = get_connection()
    results = {}
    total_published = 0
    seen = set()
    try:
        for section in get_refill_sections():
            slug = section["slug"]
            category = section["category_name"]
            target = int(section["target_count"])
            candidates = (
                search_products(section["search_keyword"], category, min(10, max(target, 1)), page=1)
                if has_api
                else _queue_candidates(category=category)[:target]
            )
            published = 0
            for product in candidates:
                if product["external_id"] in seen:
                    continue
                seen.add(product["external_id"])
                if _publish_candidate(conn, category, product):
                    published += 1
                    total_published += 1
            results[slug] = {"published": published, "candidates": len(candidates), "mode": "api" if has_api else "url_first_queue"}
    finally:
        conn.close()
    return {"status": "completed", "mode": "api" if has_api else "url_first_queue", "published": total_published, "sections": results}


def search_and_publish_amazon(query, category="tecnologia", limit=5):
    ensure_storefront_section_storage()
    candidates = search_products(query, category, limit=max(1, min(10, int(limit))), page=1)
    conn = get_connection()
    published_items = []
    imported_count = 0
    try:
        for product in candidates:
            upsert_product(conn, "amazon", category, product)
            imported_count += 1
            pub = _publish_candidate(conn, category, product)
            if pub:
                pid, score = pub
                published_items.append({
                    "id": pid,
                    "title": product["title"],
                    "price": product["price"],
                    "currency": product["currency"],
                    "score": score,
                    "url": product["product_url"],
                })
    finally:
        conn.close()
    return {
        "found": len(candidates),
        "imported": imported_count,
        "published": len(published_items),
        "items": published_items,
    }
