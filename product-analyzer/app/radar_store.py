"""Persistent Radar catalog stored outside Neon in a private Vercel Blob store."""
from __future__ import annotations

import json
import math
import os
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

CATALOG_PATH = "radar/catalog.json"
STATE_PATH = "radar/state/latest.json"
LOCK_PATH = "radar/locks/catalog.json"
VERIFIED_SOURCES = {"public_product_page", "user"}
MAX_PRODUCTS = 10000
MAX_HISTORY = 300
LOCK_MAX_AGE = timedelta(minutes=20)
MIN_HISTORY_INTERVAL = timedelta(hours=2)


class RadarStoreError(RuntimeError):
    pass


class RadarStoreBusy(RadarStoreError):
    pass


def _client():
    try:
        from vercel.blob import sync as blob
    except ImportError as exc:
        raise RadarStoreError("Falta la dependencia vercel-blob para el almacenamiento de Radar.") from exc
    if not (os.getenv("BLOB_READ_WRITE_TOKEN") or os.getenv("VERCEL_BLOB_READ_WRITE_TOKEN") or (os.getenv("BLOB_STORE_ID") and os.getenv("VERCEL_OIDC_TOKEN"))):
        raise RadarStoreError("El almacenamiento privado de Radar no está configurado.")
    return blob


def _now():
    return datetime.now(timezone.utc)


def _iso(value=None):
    return (value or _now()).isoformat()


def _read_json(path, default):
    blob = _client()
    try:
        result = blob.get_blob(path, access="private")
    except FileNotFoundError:
        return default
    except Exception as exc:
        if getattr(exc, "status_code", None) == 404:
            return default
        raise
    try:
        return json.loads(result.body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise RadarStoreError(f"El archivo persistente de Radar está dañado: {path}") from exc


def _write_json(path, value):
    body = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return _client().put_blob(
        path,
        body,
        access="private",
        content_type="application/json; charset=utf-8",
        allow_overwrite=True,
        cache_control_max_age=60,
    )


def _uploaded_age(metadata):
    uploaded = metadata.uploaded_at
    if uploaded.tzinfo is None:
        uploaded = uploaded.replace(tzinfo=timezone.utc)
    return _now() - uploaded


@contextmanager
def _write_lock():
    blob = _client()
    payload = json.dumps({"owner": uuid.uuid4().hex, "created_at": _iso()}).encode("utf-8")
    lock = None
    try:
        try:
            lock = blob.put_blob(
                LOCK_PATH,
                payload,
                access="private",
                content_type="application/json",
                allow_overwrite=False,
                cache_control_max_age=60,
            )
        except Exception as first_error:
            try:
                current = blob.head_blob(LOCK_PATH)
            except FileNotFoundError:
                lock = blob.put_blob(
                    LOCK_PATH, payload, access="private", content_type="application/json",
                    allow_overwrite=False, cache_control_max_age=60,
                )
            else:
                if _uploaded_age(current) <= LOCK_MAX_AGE:
                    raise RadarStoreBusy("Ya hay una actualización de Radar en ejecución.") from first_error
                blob.delete_blob(LOCK_PATH, if_match=current.etag)
                lock = blob.put_blob(
                    LOCK_PATH, payload, access="private", content_type="application/json",
                    allow_overwrite=False, cache_control_max_age=60,
                )
        yield
    finally:
        if lock is not None:
            try:
                blob.delete_blob(LOCK_PATH, if_match=lock.etag)
            except Exception:
                pass


def _source_is_verified(source):
    return source in VERIFIED_SOURCES


CATEGORY_FALLBACK_IMAGES = {
    "tecnologia": "https://images.unsplash.com/photo-1505740420928-5e560c06d30e?w=800",
    "hogar": "https://images.unsplash.com/photo-1583847268964-b28dc8f51f92?w=800",
    "calzado": "https://images.unsplash.com/photo-1542291026-7eec264c27ff?w=800",
    "ropa": "https://images.unsplash.com/photo-1521572267360-ee0c2909d518?w=800",
    "accesorios": "https://images.unsplash.com/photo-1523275335684-37898b6baf30?w=800",
    "deportes": "https://images.unsplash.com/photo-1517838277536-f5f99be501cd?w=800",
    "belleza": "https://images.unsplash.com/photo-1522337360788-8b13dee7a37e?w=800",
    "bienestar": "https://images.unsplash.com/photo-1544367567-0f2fcb009e0b?w=800",
    "juguetes": "https://images.unsplash.com/photo-1596461404969-9ae70f2830c1?w=800",
    "oficina": "https://images.unsplash.com/photo-1497215728101-856f4ea42174?w=800",
    "motos": "https://images.unsplash.com/photo-1558981806-ec527fa84c39?w=800",
    "ferreteria": "https://images.unsplash.com/photo-1504148455328-c376907d081c?w=800",
    "moda": "https://images.unsplash.com/photo-1445205170230-053b83016050?w=800",
    "otros": "https://images.unsplash.com/photo-1526170375885-4d8ecf77b99f?w=800",
}


def _clean_product(product, existing=None):
    item = dict(existing or {})
    incoming = dict(product or {})
    metadata = dict(item.get("source_metadata") or {})
    new_metadata = dict(incoming.get("source_metadata") or {})
    new_sources = new_metadata.get("field_sources")
    if not isinstance(new_sources, dict):
        new_sources = {}
    seller = incoming.get("seller")
    if isinstance(seller, dict):
        incoming.setdefault("seller_name", seller.get("name"))
        incoming.setdefault("seller_url", seller.get("url") or seller.get("@id"))
        if new_sources.get("seller"):
            new_sources.setdefault("seller_name", new_sources["seller"])
            new_sources.setdefault("seller_url", new_sources["seller"])
    if incoming.get("gallery_urls") and not incoming.get("image_gallery"):
        incoming["image_gallery"] = incoming["gallery_urls"]
    field_sources = dict(metadata.get("field_sources") or {})
    fields = (
        "title", "price", "previous_price", "currency", "image_url", "description",
        "rating", "reviews_count", "sales_estimate", "category", "seller_name", "seller_url",
    )
    for field in fields:
        value = incoming.get(field)
        if field == "price" and value is None:
            value = incoming.get("current_price")
        source = new_sources.get(field)
        current_source = field_sources.get(field)
        if value not in (None, "") and (
            _source_is_verified(source) or not _source_is_verified(current_source)
        ):
            item[field] = value
            if source:
                field_sources[field] = source
            elif field not in field_sources:
                field_sources[field] = "discovery"
    for key, value in incoming.items():
        if key not in fields and key not in {"source_metadata", "price_history", "status", "first_seen_at", "last_seen_at"} and value is not None:
            item[key] = value
    item["source_metadata"] = {**metadata, **new_metadata, "field_sources": field_sources}
    return item
def _advertised_discount(item):
    meta = item.get("source_metadata") or {}
    sources = meta.get("field_sources") or {}
    try:
        current = float(item.get("price"))
        previous = float(item.get("previous_price"))
    except (TypeError, ValueError):
        return None
    currency = str(item.get("currency") or "").upper()
    if (
        current <= 0 or previous <= current or not currency
        or sources.get("price") not in VERIFIED_SOURCES
        or sources.get("previous_price") not in VERIFIED_SOURCES
        or sources.get("currency") not in VERIFIED_SOURCES
    ):
        return None
    return round((previous - current) / previous * 100, 2)


def _historical_discount(history, item):
    currency = str(item.get("currency") or "").upper()
    if len(history) < 2 or not currency:
        return None
    prices = []
    for entry in history:
        if entry.get("currency") != currency:
            continue
        try:
            value = float(entry.get("price"))
        except (TypeError, ValueError):
            continue
        if value > 0:
            prices.append(value)
    if len(prices) < 2:
        return None
    baseline = max(prices[:-1])
    current = prices[-1]
    if baseline <= current:
        return None
    return round((baseline - current) / baseline * 100, 2)


def _score(item, history):
    from analysis import compute_demand_score, compute_opportunity_score, compute_trend_score
    meta = item.get("source_metadata") or {}
    sources = meta.get("field_sources") or {}
    demand_values = [
        item.get("rating") if sources.get("rating") in VERIFIED_SOURCES else None,
        item.get("reviews_count") if sources.get("reviews_count") in VERIFIED_SOURCES else None,
        item.get("sales_estimate") if sources.get("sales_estimate") in VERIFIED_SOURCES else None,
    ]
    demand = compute_demand_score(*demand_values) if any(value is not None for value in demand_values) else None
    trend_prices = [entry.get("price") for entry in history if entry.get("currency") == item.get("currency")]
    trend = compute_trend_score(trend_prices) if len(trend_prices) >= 2 else None
    discount = _historical_discount(history, item)
    price_score = round(min(100.0, max(0.0, discount * 2)), 2) if discount is not None else None
    opportunity = (
        compute_opportunity_score(price_score, demand, trend)
        if price_score is not None and demand is not None and trend is not None
        else None
    )
    return price_score, demand, trend, opportunity


def _merge_product(product, existing=None):
    item = _clean_product(product, existing)
    now = _iso()
    item["platform"] = str(item.get("platform") or "").lower()
    item["external_id"] = str(item.get("external_id") or "").strip()
    item["product_url"] = str(item.get("product_url") or item.get("url") or "").strip()
    category = str(item.get("category") or "").strip().lower()
    item["category"] = category if category in CATEGORY_FALLBACK_IMAGES and category != "otros" else None
    item["first_seen_at"] = (existing or {}).get("first_seen_at") or now
    item["last_seen_at"] = now
    metadata = dict(item.get("source_metadata") or {})
    sources = dict(metadata.get("field_sources") or {})
    history = list((existing or {}).get("price_history") or [])
    try:
        price = float(item.get("price"))
        currency = str(item.get("currency") or "").upper()
    except (TypeError, ValueError, OverflowError):
        price, currency = None, ""
    if price and math.isfinite(price) and price > 0 and re.fullmatch(r"[A-Z]{3}", currency) and sources.get("price") in VERIFIED_SOURCES and sources.get("currency") in VERIFIED_SOURCES:
        previous = history[-1] if history else None
        changed = not previous or previous.get("price") != price or previous.get("currency") != currency
        elapsed = MIN_HISTORY_INTERVAL
        if previous and previous.get("recorded_at"):
            try:
                elapsed = datetime.fromisoformat(now) - datetime.fromisoformat(previous["recorded_at"])
            except (TypeError, ValueError):
                elapsed = MIN_HISTORY_INTERVAL
        if changed or elapsed >= MIN_HISTORY_INTERVAL:
            history.append({"price": price, "currency": currency, "recorded_at": now})
    item["price_history"] = history[-MAX_HISTORY:]
    item["price_history_points"] = len(item["price_history"])
    item["advertised_discount_pct"] = _advertised_discount(item)
    item["discount_pct"] = _historical_discount(item["price_history"], item)
    item["price_score"], item["demand_score"], item["trend_score"], item["opportunity_score"] = _score(item, item["price_history"])
    title = str(item.get("title") or "").strip()
    image = str(item.get("image_url") or "").strip()
    try:
        image_parsed = urlparse(image)
        image_valid = image_parsed.scheme in {"http", "https"} and bool(image_parsed.hostname) and not re.search(r"placeholder|example\.com|01rrzVoKd5L", image, re.I)
    except ValueError:
        image_valid = False
    valid_price = price is not None and math.isfinite(price) and price > 0
    valid_currency = bool(re.fullmatch(r"[A-Z]{3}", currency)) and currency not in {"UNK", "N/D"}
    try:
        previous_price = float(item.get("previous_price"))
        valid_previous_price = math.isfinite(previous_price) and previous_price > 0 and sources.get("previous_price") in VERIFIED_SOURCES
    except (TypeError, ValueError, OverflowError):
        previous_price = None
        valid_previous_price = False
    valid_title = bool(title) and title.casefold() != "producto" and not title.casefold().startswith(("producto amazon", "producto aliexpress", "producto url"))
    required = {
        "title": valid_title,
        "price": valid_price,
        "previous_price": valid_previous_price,
        "currency": valid_currency,
        "image_url": image_valid,
        "category": item.get("category") is not None,
    }
    item["missing_fields"] = [
        field for field, valid in required.items()
        if not valid or sources.get(field) not in VERIFIED_SOURCES
    ]
    item["status"] = "verified" if not item["missing_fields"] else "pending_verification"
    if not valid_previous_price or not valid_price or not valid_currency:
        metadata["discount_status"] = "unverified"
    elif previous_price <= price:
        metadata["discount_status"] = "not_eligible_offer"
    else:
        metadata["discount_status"] = "verified" if ((previous_price - price) / previous_price * 100) >= 40 else "not_eligible_offer"
    metadata["advertised_discount_pct"] = item["advertised_discount_pct"]
    metadata["missing_fields"] = item["missing_fields"]
    metadata["price_history_points"] = item["price_history_points"]
    metadata["catalog_status"] = "current" if item["status"] == "verified" else "pending_verification"
    item["source_metadata"] = metadata
    return item
def _product_key(product):
    platform = str(product.get("platform") or "").lower()
    external_id = str(product.get("external_id") or "").strip()
    if platform not in {"amazon", "aliexpress"} or not external_id:
        return None
    return f"{platform}:{external_id}"


def save_products(products, run_state=None):
    incoming = [dict(item) for item in (products or []) if isinstance(item, dict)]
    if not incoming and run_state is None:
        return []
    with _write_lock():
        catalog = _read_json(CATALOG_PATH, {"schema_version": 1, "products": {}})
        records = catalog.get("products") if isinstance(catalog, dict) else {}
        if not isinstance(records, dict):
            records = {}
        saved = []
        for product in incoming:
            key = _product_key(product)
            if not key:
                continue
            existing = records.get(key)
            merged = _merge_product(product, existing)
            metadata = dict(merged.get("source_metadata") or {})
            notification = metadata.get("telegram_notification")
            if merged.get("status") == "verified" and metadata.get("discount_status") == "verified" and not isinstance(notification, dict):
                metadata["telegram_notification"] = {"status": "pending", "attempts": 0}
                merged["source_metadata"] = metadata
            records[key] = merged
            saved.append({**merged, "_new_discovery": existing is None})
        ordered = sorted(records.items(), key=lambda pair: pair[1].get("last_seen_at") or "", reverse=True)
        catalog = {"schema_version": 1, "updated_at": _iso(), "products": dict(ordered[:MAX_PRODUCTS])}
        _write_json(CATALOG_PATH, catalog)
        if run_state is not None:
            state = dict(run_state)
            state["updated_at"] = _iso()
            state["catalog_count"] = len(catalog["products"])
            _write_json(STATE_PATH, state)
            run_path = f"radar/runs/{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}.json"
            _write_json(run_path, state)
        return saved


def get_products(query=None, limit=25, platform=None, verified_only=False):
    catalog = _read_json(CATALOG_PATH, {"products": {}})
    records = catalog.get("products") if isinstance(catalog, dict) else {}
    products = list(records.values()) if isinstance(records, dict) else []
    clean_query = " ".join(str(query or "").split()).casefold()
    selected = []
    for item in products:
        if platform and item.get("platform") != platform:
            continue
        if verified_only and item.get("status") != "verified":
            continue
        searchable = " ".join(str(value or "").casefold() for value in (item.get("title"), item.get("category"), item.get("description")))
        if clean_query and clean_query not in searchable:
            continue
        if item.get("product_url"):
            selected.append(item)
    selected.sort(
        key=lambda item: (
            item.get("opportunity_score") is not None,
            item.get("opportunity_score") or 0,
            item.get("discount_pct") or 0,
            item.get("last_seen_at") or "",
        ),
        reverse=True,
    )
    return selected[:max(1, min(100, int(limit or 25)))]


def get_last_run_state():
    state = _read_json(STATE_PATH, {})
    return state if isinstance(state, dict) else {}


def get_status():
    catalog = _read_json(CATALOG_PATH, {"products": {}})
    records = catalog.get("products") if isinstance(catalog, dict) else {}
    products = list(records.values()) if isinstance(records, dict) else []
    state = get_last_run_state()
    counts = {
        "total": len(products),
        "verified": sum(1 for item in products if item.get("status") == "verified"),
        "pending": sum(1 for item in products if item.get("status") != "verified"),
        "amazon": sum(1 for item in products if item.get("platform") == "amazon"),
        "aliexpress": sum(1 for item in products if item.get("platform") == "aliexpress"),
    }
    return {**counts, "last_run": state, "storage": "vercel_blob_private"}


def get_pending_telegram_products(limit=20):
    catalog = _read_json(CATALOG_PATH, {"products": {}})
    records = catalog.get("products") if isinstance(catalog, dict) else {}
    pending = []
    for item in records.values() if isinstance(records, dict) else []:
        metadata = item.get("source_metadata") if isinstance(item.get("source_metadata"), dict) else {}
        notification = metadata.get("telegram_notification") if isinstance(metadata.get("telegram_notification"), dict) else {}
        if item.get("status") == "verified" and metadata.get("discount_status") == "verified" and notification.get("status") == "pending":
            pending.append(item)
    pending.sort(key=lambda item: (item.get("first_seen_at") or "", item.get("platform") or "", item.get("external_id") or ""))
    return pending[:max(1, min(100, int(limit or 20)))]



def get_pending_catalog_products(limit=200):
    """Devuelve productos de Radar que aún no se han sincronizado al catálogo interno."""
    catalog = _read_json(CATALOG_PATH, {"products": {}})
    records = catalog.get("products") if isinstance(catalog, dict) else {}
    pending = []
    for item in records.values() if isinstance(records, dict) else []:
        if not item.get("product_url"):
            continue
        metadata = item.get("source_metadata") if isinstance(item.get("source_metadata"), dict) else {}
        sync = metadata.get("catalog_sync") if isinstance(metadata.get("catalog_sync"), dict) else {}
        field_sources = metadata.get("field_sources") if isinstance(metadata.get("field_sources"), dict) else {}
        retry_title = (
            sync.get("status") == "skipped"
            and sync.get("last_error") == "title_not_verified"
            and field_sources.get("title") in VERIFIED_SOURCES
        )
        if sync.get("status") not in {"synced", "skipped"} or retry_title:
            pending.append(item)
    pending.sort(key=lambda item: (item.get("first_seen_at") or "", item.get("platform") or "", item.get("external_id") or ""))
    return pending[:max(1, min(500, int(limit or 200)))]


def mark_catalog_sync(updates):
    """Registra en Radar el resultado de cada intento de sincronización con Neon."""
    incoming = [dict(item) for item in (updates or []) if isinstance(item, dict)]
    if not incoming:
        return 0
    updated = 0
    with _write_lock():
        catalog = _read_json(CATALOG_PATH, {"schema_version": 1, "products": {}})
        records = catalog.get("products") if isinstance(catalog, dict) else {}
        if not isinstance(records, dict):
            return 0
        for entry in incoming:
            key = _product_key(entry)
            if not key or key not in records:
                continue
            product = records[key]
            metadata = dict(product.get("source_metadata") or {})
            previous = dict(metadata.get("catalog_sync") or {})
            status = str(entry.get("status") or "failed")
            sync = {
                "status": status,
                "attempts": int(previous.get("attempts") or 0) + 1,
                "last_attempt_at": _iso(),
            }
            if status == "synced":
                sync["synced_at"] = sync["last_attempt_at"]
            elif entry.get("error"):
                sync["last_error"] = str(entry["error"])[:160]
            metadata["catalog_sync"] = sync
            product["source_metadata"] = metadata
            updated += 1
        if updated:
            catalog["updated_at"] = _iso()
            _write_json(CATALOG_PATH, catalog)
    return updated


def mark_telegram_notification(platform, external_id, sent, error=None):
    key = f"{str(platform or '').lower()}:{str(external_id or '').strip()}"
    with _write_lock():
        catalog = _read_json(CATALOG_PATH, {"schema_version": 1, "products": {}})
        records = catalog.get("products") if isinstance(catalog, dict) else {}
        if not isinstance(records, dict) or key not in records:
            return None
        product = records[key]
        metadata = dict(product.get("source_metadata") or {})
        notification = dict(metadata.get("telegram_notification") or {})
        notification["status"] = "sent" if sent else "pending"
        notification["attempts"] = int(notification.get("attempts") or 0) + 1
        notification["last_attempt_at"] = _iso()
        if sent:
            notification["sent_at"] = notification["last_attempt_at"]
            notification.pop("last_error", None)
        else:
            notification["last_error"] = str(error or "telegram_send_failed")[:120]
        metadata["telegram_notification"] = notification
        product["source_metadata"] = metadata
        _write_json(CATALOG_PATH, catalog)
        return product


def save_run_state(state):
    save_products([], run_state=state)
