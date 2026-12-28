"""Descubrimiento, enriquecimiento y publicación de productos para Central Radar."""
import logging
import math
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import requests

from product_sources import enrich_product, _is_placeholder_title, _is_placeholder_image_url
from public_marketplace_search import search_public_marketplace
from radar_store import (
    get_last_run_state as get_radar_last_run,
    get_pending_catalog_products,
    get_pending_telegram_products,
    mark_catalog_sync,
    save_products,
    save_run_state,
)

logger = logging.getLogger(__name__)

DISCOVERY_QUERIES = (
    ("tecnologia", ["accesorios electronicos", "audifonos inalambricos", "smartwatch", "cargador portatil", "teclado gamer", "mouse inalambrico"]),
    ("ropa", ["ropa hombre mujer", "camisa hombre", "vestido mujer", "sudadera con capucha", "pantalon casual", "chaqueta impermeable"]),
    ("calzado", ["zapatos tenis", "zapatos deportivos", "tenis running", "botas casuales", "sandalias verano"]),
    ("accesorios", ["relojes bolsos billeteras", "reloj inteligente", "mochila impermeable", "billetera cuero", "gafas de sol"]),
    ("hogar", ["organizacion cocina hogar", "organizador cocina", "lampara LED", "aspiradora robot", "juego de sábanas"]),
    ("moda", ["gafas accesorios moda", "pañuelo seda", "cinto de cuero", "sombrero sol", "bolso mano"]),
    ("deportes", ["accesorios fitness deporte", "bandas resistencia", "mancuernas gimnasio", "botella deportiva", "esterilla yoga"]),
    ("belleza", ["cuidado personal belleza", "brochas maquillaje", "secador de pelo", "organizador cosmeticos", "espejo LED"]),
    ("bienestar", ["masaje bienestar", "masajeador cuello", "aceites esenciales", "cojín lumbar", "rodillo espuma"]),
    ("juguetes", ["juguetes juegos educativos", "bloques construccion", "puzzle educativo", "juguete electronico", "coche RC"]),
    ("oficina", ["accesorios oficina estudio", "organizador escritorio", "cuaderno notas", "lampara escritorio", "soporte monitor"]),
    ("motos", ["accesorios motocicleta", "casco motocicleta", "guantes moto", "intercomunicador casco", "soporte movil moto"]),
    ("ferreteria", ["herramientas hogar", "taladro inalambrico", "juego de herramientas", "linterna LED potente", "cinta metrica"]),
)
PRODUCT_URL_RE = {
    "amazon": re.compile(r"^https://(?:www\.)?amazon\.[a-z.]+/(?:dp|gp/product|gp/aw/d)/[A-Z0-9]{10}(?:[/?#]|$)", re.I),
    "aliexpress": re.compile(r"^https://(?:(?:www|[a-z]{2})\.)?aliexpress\.[a-z.]+/item/\d+(?:\.html)?(?:[/?#]|$)", re.I),
}
ALLOWED_PLATFORMS = set(PRODUCT_URL_RE.keys())


def _limit(value, default=50):
    try:
        cap = max(50, min(100, int(os.getenv("CENTRAL_INGESTION_MAX_LIMIT", "100"))))
        return max(50, min(cap, int(value)))
    except (TypeError, ValueError):
        return default


def _next_discovery_batch():
    last_run = get_radar_last_run()
    previous = last_run.get("categories") if isinstance(last_run, dict) else []
    if not isinstance(previous, (list, tuple)):
        previous = [previous] if previous else []
    category_names = [item[0] for item in DISCOVERY_QUERIES]
    last_category = next(
        (str(value).strip().lower() for value in reversed(previous) if str(value).strip().lower() in category_names),
        None,
    )
    next_index = (category_names.index(last_category) + 1) % len(DISCOVERY_QUERIES) if last_category else 0
    return [DISCOVERY_QUERIES[next_index]]


def _valid_candidate(product):
    platform = str(product.get("platform") or "").lower()
    url = str(product.get("product_url") or product.get("url") or "").strip()
    external_id = str(product.get("external_id") or "").strip()
    return bool(platform in PRODUCT_URL_RE and external_id and PRODUCT_URL_RE[platform].match(url))


def _search_candidates(platform, query, category, limit):
    if platform not in PRODUCT_URL_RE:
        raise ValueError("Marketplace no admitido.")
    backoff = float(os.getenv("CENTRAL_SEARCH_BACKOFF_SEC", "0.6"))
    last_exc = None
    for attempt in range(2):
        try:
            return search_public_marketplace(platform, query, limit=limit)
        except Exception as exc:
            last_exc = exc
            msg = str(exc)
            if attempt == 0 and ("503" in msg or "429" in msg or "Service Unavailable" in msg):
                time.sleep(backoff)
                continue
            raise
    raise last_exc


def _is_provider_auth_error(error):
    return False


def _normalize_affiliate_url(url, platform):
    clean = str(url or "").strip()
    if platform == "amazon":
        tag = (os.getenv("AMAZON_PARTNER_TAG") or "jh0c35-20").strip()
        if tag:
            parsed = urlparse(clean)
            qs = parse_qs(parsed.query)
            if "tag" not in qs:
                qs["tag"] = [tag]
                clean = urlunparse(parsed._replace(query=urlencode(qs, doseq=True)))
    return clean


def _enabled_platforms(requested=("amazon", "aliexpress")):
    raw = (os.getenv("CENTRAL_PLATFORMS") or "amazon,aliexpress").strip().lower()
    allowed = {p.strip() for p in raw.split(",") if p.strip() in PRODUCT_URL_RE}
    if not allowed:
        allowed = {"amazon", "aliexpress"}
    return tuple(p for p in requested if p in allowed)


def _infer_category(text, fallback="otros"):
    haystack = str(text or "").casefold()
    rules = (
        ("tecnologia", ("telefono", "celular", "smartphone", "pixel", "iphone", "laptop", "portatil", "audifono", "cargador", "teclado", "mouse", "tablet", "pc ", "usb")),
        ("calzado", ("zapato", "tenis", "zapatilla", "bota", "sandalia", "running")),
        ("accesorios", ("reloj", "smartwatch", "mochila", "bolso", "billetera", "gafa", "cartera")),
        ("ropa", ("camisa", "vestido", "sudadera", "pantalon", "chaqueta", "camiseta", "hoodie")),
        ("hogar", ("cocina", "lampara", "aspiradora", "sabana", "organizador", "hogar")),
        ("deportes", ("fitness", "mancuerna", "yoga", "deporte", "gimnasio", "banda")),
        ("belleza", ("maquillaje", "brocha", "secador", "cosmetico", "espejo")),
        ("bienestar", ("masaje", "esencial", "lumbar", "espuma")),
        ("juguetes", ("juguete", "bloque", "puzzle", "rc ", "educativo")),
        ("oficina", ("escritorio", "cuaderno", "monitor", "oficina")),
        ("motos", ("moto", "casco", "guante", "intercomunicador")),
        ("ferreteria", ("taladro", "herramienta", "linterna", "cinta metrica")),
    )
    for cat, keywords in rules:
        if any(k in haystack for k in keywords):
            return cat
    return fallback if fallback in CATEGORY_FALLBACK_IMAGES else "otros"


def _is_publication_eligible(item):
    if not isinstance(item, dict) or item.get("status") != "verified":
        return False
    metadata = item.get("source_metadata") if isinstance(item.get("source_metadata"), dict) else {}
    sources = metadata.get("field_sources") if isinstance(metadata.get("field_sources"), dict) else {}
    required = ("title", "price", "currency", "previous_price", "image_url", "category")
    if any(sources.get(field) not in {"public_product_page", "user"} for field in required):
        return False
    title = str(item.get("title") or "").strip()
    category = str(item.get("category") or "").strip().lower()
    image = str(item.get("image_url") or "").strip()
    url = str(item.get("product_url") or "").strip()
    if not title or _is_placeholder_title(title) or category not in CATEGORY_FALLBACK_IMAGES or category == "otros":
        return False
    if not url or not image or _is_placeholder_image_url(image):
        return False
    try:
        current = float(item.get("price"))
        previous = float(item.get("previous_price"))
    except (TypeError, ValueError, OverflowError):
        return False
    currency = str(item.get("currency") or "").upper()
    if not math.isfinite(current) or not math.isfinite(previous) or current <= 0 or previous <= current:
        return False
    if not re.fullmatch(r"[A-Z]{3}", currency) or currency in {"UNK", "N/D"}:
        return False
    return ((previous - current) / previous * 100) >= 40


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


def _enrich_candidate(candidate, platform, category, query):
    item = dict(candidate)
    item["platform"] = platform
    item["category"] = item.get("category") or category
    item["product_url"] = item.get("product_url") or item.get("url")
    metadata = dict(item.get("source_metadata") or {})
    metadata.update({
        "discovery_query": query,
        "discovery_category": category,
        "discovery_provider": metadata.get("discovery_source") or "public_search",
    })
    item["source_metadata"] = metadata
    try:
        existing_sources = dict(metadata.get("field_sources") or {})
        needs_discount_refresh = (
            not item.get("previous_price")
            or existing_sources.get("previous_price") not in {"public_product_page", "user"}
        )
        enriched = enrich_product(item, force=needs_discount_refresh)
        if not isinstance(enriched, dict):
            enriched = item
    except Exception as exc:
        enriched = item
        metadata = dict(enriched.get("source_metadata") or {})
        metadata["enrichment_error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        enriched["source_metadata"] = metadata
    meta = dict(enriched.get("source_metadata") or {})
    sources = dict(meta.get("field_sources") or {})
    verified_sources = {"public_product_page", "user"}
    missing = []
    title = str(enriched.get("title") or "").strip()
    if not title or _is_placeholder_title(title) or sources.get("title") not in verified_sources:
        missing.append("title")
    current_price = None
    try:
        current_price = float(enriched.get("price", enriched.get("current_price")))
        if not math.isfinite(current_price) or current_price <= 0 or sources.get("price") not in verified_sources:
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        current_price = None
        missing.append("price")
    currency = str(enriched.get("currency") or "").upper()
    if not re.fullmatch(r"[A-Z]{3}", currency) or currency in {"UNK", "N/D"} or sources.get("currency") not in verified_sources:
        missing.append("currency")
    image = str(enriched.get("image_url") or "").strip()
    if _is_placeholder_image_url(image) or sources.get("image_url") not in verified_sources:
        missing.append("image_url")
    category_value = str(enriched.get("category") or "").strip().lower()
    if category_value not in CATEGORY_FALLBACK_IMAGES or category_value == "otros" or sources.get("category") not in verified_sources:
        missing.append("category")
    previous_price = None
    previous_price_valid = False
    try:
        previous_price = float(enriched.get("previous_price"))
        previous_price_valid = (
            math.isfinite(previous_price)
            and previous_price > 0
            and sources.get("previous_price") in verified_sources
        )
    except (TypeError, ValueError, OverflowError):
        pass
    discount_pct = None
    if not previous_price_valid:
        missing.append("previous_price")
        discount_status = "unverified"
    elif current_price is None:
        discount_status = "unverified"
    elif previous_price <= current_price:
        discount_status = "not_eligible_offer"
    else:
        discount_pct = round((previous_price - current_price) / previous_price * 100, 2)
        discount_status = "verified" if discount_pct >= 40 else "not_eligible_offer"
    meta.update({
        "missing_fields": missing,
        "enrichment_status": "complete" if not missing else "partial",
        "discount_pct": discount_pct,
        "discount_status": discount_status,
    })
    if not missing:
        meta.pop("enrichment_error", None)
    enriched["discount_pct"] = discount_pct
    enriched["source_metadata"] = meta
    enriched["status"] = "verified" if not missing else "pending_verification"
    return enriched
def _status(received, saved, errors, verified=0):
    if verified and errors:
        return "partial"
    if verified:
        return "completed"
    if saved:
        return "pending_verification"
    if errors:
        return "error"
    if received:
        return "rejected"
    return "empty"


def _record_enrichment_errors(products, errors_by_platform):
    for product in products:
        metadata = product.get("source_metadata") if isinstance(product.get("source_metadata"), dict) else {}
        message = metadata.get("enrichment_error")
        platform = str(product.get("platform") or "").lower()
        if message and platform in errors_by_platform:
            entry = f"enriquecimiento: {str(message)[:160]}"
            if entry not in errors_by_platform[platform]:
                errors_by_platform[platform].append(entry)



def search_and_import(query, limit=25, category="otros", platforms=("amazon", "aliexpress")):
    clean_query = " ".join(str(query or "").split())[:120]
    if not clean_query:
        return {"status": "error", "products": [], "errors": ["Escribe un término de búsqueda."]}
    target = _limit(limit)
    category = str(category or "otros").strip().lower()
    if category == "otros":
        category = _infer_category(clean_query, "otros")
    requested = _enabled_platforms(platforms)
    if not requested:
        return {"status": "error", "products": [], "errors": ["No hay marketplaces habilitados para buscar."]}
    per_platform = target
    search_results = {}

    def discover(platform):
        try:
            candidates = _search_candidates(platform, clean_query, category, per_platform)
            return platform, len(candidates), candidates, []
        except Exception as exc:
            logger.warning("[marketplace-search] %s: %s", platform, exc)
            return platform, 0, [], [f"{platform}: {type(exc).__name__}: {str(exc)[:160]}"]

    with ThreadPoolExecutor(max_workers=len(requested)) as executor:
        for platform, received, candidates, errors in executor.map(discover, requested):
            search_results[platform] = {"received": received, "candidates": candidates, "errors": errors}

    tasks = [
        (platform, candidate)
        for platform in requested
        for candidate in search_results[platform]["candidates"]
    ]

    def enrich(task):
        platform, candidate = task
        return _enrich_candidate(candidate, platform, category, clean_query)

    with ThreadPoolExecutor(max_workers=min(4, max(1, len(tasks)))) as executor:
        enriched = list(executor.map(enrich, tasks)) if tasks else []
    products = [item for item in enriched if _valid_candidate(item)]
    errors_by_platform = {platform: list(search_results[platform]["errors"]) for platform in requested}
    _record_enrichment_errors(products, errors_by_platform)
    saved_records = save_products(products, {
        "type": "search",
        "query": clean_query,
        "category": category,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "status": "running",
        "errors": [error for values in errors_by_platform.values() for error in values],
    })
    new_records = []
    updated_count = 0
    for record in saved_records:
        item = dict(record)
        if item.pop("_new_discovery", False):
            new_records.append(item)
        else:
            updated_count += 1
    saved_by_key = {(item.get("platform"), item.get("external_id")): item for item in saved_records}
    for item in products:
        stored = saved_by_key.get((item.get("platform"), item.get("external_id")))
        if stored:
            item.update({key: value for key, value in stored.items() if key != "_new_discovery"})
    results = {}
    for platform in requested:
        all_rows = [item for item in saved_records if item.get("platform") == platform]
        rows = [item for item in new_records if item.get("platform") == platform]
        verified = sum(1 for item in rows if item.get("status") == "verified")
        results[platform] = {
            "received": search_results[platform]["received"],
            "saved": len(all_rows),
            "new": len(rows),
            "updated": len(all_rows) - len(rows),
            "verified": verified,
            "pending": len(rows) - verified,
            "eligible_offers": sum(1 for item in rows if _is_publication_eligible(item)),
            "errors": errors_by_platform[platform],
        }
    errors = [error for platform in requested for error in errors_by_platform[platform]]
    verified = sum(item["verified"] for item in results.values())
    pending = sum(item["pending"] for item in results.values())
    received_total = sum(item["received"] for item in results.values())
    status = (
        "partial" if (verified or pending or updated_count) and errors else
        "updated" if updated_count and not (verified or pending) else
        "completed" if verified else
        "pending_verification" if pending else
        "error" if errors else
        "rejected" if received_total else
        "empty"
    )
    run_state = {
        "type": "search",
        "query": clean_query,
        "category": category,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "platforms": results,
        "errors": errors,
    }
    save_run_state(run_state)
    return {
        "status": status,
        "query": clean_query,
        "found": len(new_records),
        "updated": updated_count,
        "verified": verified,
        "pending_verification": pending,
        "eligible_offers": sum(1 for item in new_records if _is_publication_eligible(item)),
        "published": 0,
        "products": new_records,
        "errors": errors,
        "platforms": results,
        "publish_errors": [],
    }



def notify_pending_telegram_products():
    """Envía ofertas verificadas pendientes y conserva reintentos en Radar."""
    try:
        limit = max(1, min(10, int(os.getenv("CENTRAL_BOT_DISCOVERY_NOTIFY_LIMIT", "8"))))
        pending = get_pending_telegram_products(limit=limit)
    except Exception as exc:
        logger.warning("[telegram-autopost] no se pudo leer la cola de Radar: %s", type(exc).__name__)
        return {"status": "storage_error", "sent": 0, "failed": 0, "pending": None}
    if not pending:
        return {"status": "no_pending", "sent": 0, "failed": 0, "pending": 0}
    try:
        from telegram_alert import _send_product, _token
        token = _token()
        chat_id = (os.getenv("TELEGRAM_CHAT_ID") or os.getenv("CHAT_ID") or "").strip()
    except Exception as exc:
        logger.warning("[telegram-autopost] adaptador no disponible: %s", type(exc).__name__)
        return {"status": "adapter_error", "sent": 0, "failed": len(pending), "pending": len(pending)}
    if not token or not chat_id:
        return {"status": "not_configured", "sent": 0, "failed": 0, "pending": len(pending)}
    sent = 0
    failed = 0
    for index, product in enumerate(pending):
        try:
            delivered = _send_product(token, chat_id, product)
        except Exception as exc:
            logger.warning("[telegram-autopost] envío fallido (%s)", type(exc).__name__)
            delivered = False
        if delivered:
            sent += 1
        else:
            failed += 1
        if index + 1 < len(pending):
            time.sleep(1.2)
    remaining = len(get_pending_telegram_products(limit=100))
    return {"status": "partial" if failed else "sent", "sent": sent, "failed": failed, "pending": remaining}


def sync_radar_products_to_catalog(products):
    """Copia candidatos reales de Radar al catálogo interno y publica solo ofertas elegibles."""
    from db import get_connection, upsert_product
    from pricing import publish_catalog_product

    summary = {
        "status": "no_products",
        "imported": 0,
        "published": 0,
        "skipped": 0,
        "errors": [],
        "platforms": {
            "amazon": {"imported": 0, "published": 0, "skipped": 0, "errors": []},
            "aliexpress": {"imported": 0, "published": 0, "skipped": 0, "errors": []},
        },
    }
    candidates = [dict(item) for item in (products or []) if isinstance(item, dict)]
    if not candidates:
        return summary
    sync_updates = []
    try:
        conn = get_connection()
    except Exception as exc:
        summary["status"] = "error"
        summary["errors"].append(f"Neon: {type(exc).__name__}")
        return summary

    try:
        for product in candidates:
            platform = str(product.get("platform") or "").strip().lower()
            platform_result = summary["platforms"].get(platform)
            if not _valid_candidate(product) or platform_result is None:
                summary["skipped"] += 1
                if platform_result is not None:
                    platform_result["skipped"] += 1
                sync_updates.append({"platform": platform, "external_id": product.get("external_id"), "status": "skipped", "error": "invalid_product_url_or_id"})
                continue
            title = str(product.get("title") or "").strip()
            metadata = product.get("source_metadata") if isinstance(product.get("source_metadata"), dict) else {}
            field_sources = metadata.get("field_sources") if isinstance(metadata.get("field_sources"), dict) else {}
            if not title or _is_placeholder_title(title) or field_sources.get("title") not in {"public_product_page", "user"}:
                summary["skipped"] += 1
                platform_result["skipped"] += 1
                sync_updates.append({"platform": platform, "external_id": product.get("external_id"), "status": "skipped", "error": "title_not_verified"})
                continue
            category = str(product.get("category") or "otros").strip().lower()
            if category not in CATEGORY_FALLBACK_IMAGES:
                category = "otros"
            db_product = dict(product)
            db_product["title"] = title
            db_product["product_url"] = str(product.get("product_url") or product.get("url") or "").strip()
            db_product["price"] = product.get("price") if product.get("price") is not None else product.get("current_price")
            db_product["gallery_urls"] = product.get("gallery_urls") or product.get("image_gallery") or []
            db_product["currency"] = product.get("currency") or "UNK"
            metadata = dict(product.get("source_metadata") or {})
            metadata["catalog_origin"] = "central_radar"
            metadata["radar_last_seen_at"] = product.get("last_seen_at")
            db_product["source_metadata"] = metadata
            try:
                incoming_price = db_product.get("price")
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT p.current_price
                        FROM products p
                        JOIN platforms pl ON pl.id = p.platform_id
                        WHERE LOWER(pl.name) = LOWER(%s) AND p.external_id = %s
                        """,
                        (platform, str(product.get("external_id") or "")),
                    )
                    existing = cur.fetchone()
                if existing and incoming_price is not None:
                    try:
                        if float(existing.get("current_price")) == float(incoming_price):
                            db_product["price"] = None
                    except (TypeError, ValueError, OverflowError):
                        pass
                product_id = upsert_product(conn, platform, category, db_product)
                summary["imported"] += 1
                platform_result["imported"] += 1
                sync_updates.append({"platform": platform, "external_id": product.get("external_id"), "status": "synced"})
                if _is_publication_eligible(product):
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            SELECT p.id, p.title, p.current_price, p.previous_price, p.currency,
                                   p.image_url, p.source_metadata, p.product_url, p.affiliate_url,
                                   pl.name AS platform, c.name AS category
                            FROM products p
                            JOIN platforms pl ON pl.id = p.platform_id
                            LEFT JOIN categories c ON c.id = p.category_id
                            WHERE p.id = %s
                            """,
                            (product_id,),
                        )
                        saved_product = cur.fetchone()
                    if saved_product and publish_catalog_product(
                        conn, product_id, saved_product, product.get("opportunity_score"), commit=False
                    ):
                        summary["published"] += 1
                        platform_result["published"] += 1
                else:
                    with conn.cursor() as cur:
                        cur.execute(
                            "UPDATE published_cards SET is_published = FALSE, updated_at = NOW() WHERE product_id = %s",
                            (product_id,),
                        )
                conn.commit()
            except Exception as exc:
                conn.rollback()
                error = f"{platform}:{product.get('external_id')}: {type(exc).__name__}"
                summary["errors"].append(error)
                platform_result["errors"].append(error)
                sync_updates.append({"platform": platform, "external_id": product.get("external_id"), "status": "failed", "error": error})
                logger.exception("[radar-catalog-sync] fallo al importar producto %s", product.get("external_id"))
    finally:
        conn.close()

    try:
        mark_catalog_sync(sync_updates)
    except Exception as exc:
        error = f"Radar sync state: {type(exc).__name__}"
        summary["errors"].append(error)
        summary["status"] = "partial" if summary["imported"] else "error"
    if summary["errors"]:
        summary["status"] = "partial" if summary["imported"] else "error"
    elif summary["imported"]:
        summary["status"] = "completed"
    return summary


def run_marketplace_ingestion(target_per_platform=40, categories=None):
    target = _limit(target_per_platform)
    if categories:
        requested = {str(value).strip().lower() for value in categories}
        selected = [item for item in DISCOVERY_QUERIES if item[0] in requested]
        if not selected:
            raise ValueError("No hay categorías válidas para descubrir.")
    else:
        mode = str(os.getenv("CENTRAL_INGESTION_ROTATION", "slot")).strip().lower()
        selected = _next_discovery_batch() if mode == "slot" else list(DISCOVERY_QUERIES)
    started_at = datetime.now(timezone.utc).isoformat()

    def discover_platform(platform):
        received = 0
        errors = []
        candidates = []
        for category, queries in selected:
            query_list = list(queries) if isinstance(queries, (list, tuple)) else [queries]
            query_cap = max(1, min(6, int(os.getenv("CENTRAL_CATEGORY_QUERY_LIMIT", "6"))))
            query_list = query_list[:query_cap]
            per_query_target = max(1, math.ceil(target / max(1, len(query_list))))
            cat_found = []
            for query in query_list:
                remaining = target - len(cat_found)
                if remaining <= 0:
                    break
                try:
                    found = _search_candidates(platform, query, category, min(remaining, per_query_target))
                    received += len(found)
                    cat_found.extend((category, query, candidate) for candidate in found)
                except Exception as exc:
                    entry = f"{category} ({query}): {type(exc).__name__}: {str(exc)[:160]}"
                    if entry not in errors and len(errors) < 8:
                        errors.append(entry)
                    logger.warning("[marketplace-discovery] %s %s (%s): %s", platform, category, query, exc)
            candidates.extend(cat_found)
        return platform, received, errors, candidates

    active_platforms = _enabled_platforms(("amazon", "aliexpress"))
    if not active_platforms:
        raise RuntimeError("No hay marketplaces habilitados para Radar.")
    with ThreadPoolExecutor(max_workers=len(active_platforms)) as executor:
        discoveries = list(executor.map(discover_platform, active_platforms))
    candidates = []
    result = {}
    errors_by_platform = {}
    for platform, received, errors, found in discoveries:
        errors_by_platform[platform] = errors
        result[platform] = {
            "received": received,
            "verified_and_saved": 0,
            "pending_public_verification": 0,
            "saved_to_radar": 0,
            "published": 0,
            "products": [],
            "errors": errors,
            "status": "empty",
        }
        candidates.extend((platform, category, query, candidate) for category, query, candidate in found)

    def enrich(task):
        platform, category, query, candidate = task
        return _enrich_candidate(candidate, platform, category, query)

    with ThreadPoolExecutor(max_workers=min(4, max(1, len(candidates)))) as executor:
        enriched = list(executor.map(enrich, candidates)) if candidates else []
    products = [item for item in enriched if _valid_candidate(item)]
    _record_enrichment_errors(products, errors_by_platform)
    for platform in result:
        result[platform]["errors"] = errors_by_platform[platform]
    stored = save_products(products, {
        "type": "scheduled_discovery" if not categories else "manual_refill",
        "categories": [item[0] for item in selected],
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "status": "running",
        "platforms": result,
        "errors": [error for values in errors_by_platform.values() for error in values],
    })
    pending_error = None
    try:
        pending_catalog = get_pending_catalog_products(limit=200)
    except Exception as exc:
        pending_catalog = []
        pending_error = f"Radar queue: {type(exc).__name__}"
        logger.exception("[radar-catalog-sync] no se pudo recuperar la cola pendiente")
    sync_by_key = {}
    for item in pending_catalog + stored:
        key = (str(item.get("platform") or "").lower(), str(item.get("external_id") or "").strip())
        if key[0] and key[1]:
            sync_by_key[key] = item
    try:
        catalog_sync = sync_radar_products_to_catalog(list(sync_by_key.values()))
    except Exception as exc:
        logger.exception("[radar-catalog-sync] error inesperado durante la sincronización")
        catalog_sync = {
            "status": "error", "imported": 0, "published": 0, "skipped": 0,
            "errors": [f"Catalog sync: {type(exc).__name__}"],
            "platforms": {
                "amazon": {"imported": 0, "published": 0, "skipped": 0, "errors": []},
                "aliexpress": {"imported": 0, "published": 0, "skipped": 0, "errors": []},
            },
        }
    if pending_error:
        catalog_sync.setdefault("errors", []).append(pending_error)
        catalog_sync["status"] = "partial" if catalog_sync.get("imported") else "error"
    for platform in tuple(result.keys()):
        rows = [dict(item) for item in stored if item.get("platform") == platform]
        new_rows = []
        updated_count = 0
        for row in rows:
            if row.pop("_new_discovery", False):
                new_rows.append(row)
            else:
                updated_count += 1
        verified = sum(1 for item in rows if item.get("status") == "verified")
        pending = len(rows) - verified
        result[platform]["verified_and_saved"] = verified
        result[platform]["pending_public_verification"] = pending
        result[platform]["saved_to_radar"] = len(rows)
        result[platform]["newly_discovered"] = len(new_rows)
        result[platform]["updated"] = updated_count
        result[platform]["eligible_offers"] = sum(1 for item in new_rows if _is_publication_eligible(item))
        platform_sync = catalog_sync["platforms"].get(platform, {})
        result[platform]["catalog_imported"] = platform_sync.get("imported", 0)
        result[platform]["published"] = platform_sync.get("published", 0)
        result[platform]["catalog_skipped"] = platform_sync.get("skipped", 0)
        result[platform]["catalog_sync_errors"] = platform_sync.get("errors", [])
        result[platform]["products"] = new_rows
        result[platform]["errors"] = errors_by_platform[platform]
        result[platform]["status"] = _status(result[platform]["received"], len(rows), result[platform]["errors"], verified)
    all_errors = [f"{platform}: {error}" for platform, values in errors_by_platform.items() for error in values]
    all_errors.extend(catalog_sync.get("errors") or [])
    has_verified = any(item["verified_and_saved"] for item in result.values())
    has_saved = any(item["saved_to_radar"] for item in result.values())
    has_errors = bool(all_errors)
    has_received = any(item["received"] for item in result.values())
    final_status = (
        "partial" if (has_verified or has_saved) and has_errors else
        "completed" if has_verified else
        "pending_verification" if has_saved else
        "error" if has_errors else
        "rejected" if has_received else
        "empty"
    )
    save_run_state({
        "type": "scheduled_discovery" if not categories else "manual_refill",
        "categories": [item[0] for item in selected],
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "status": final_status,
        "platforms": result,
        "errors": all_errors,
    })
    for platform, item in result.items():
        logger.info(
            "[marketplace-discovery] %s: recibidos=%s guardados_radar=%s verificados=%s pendientes=%s estado=%s",
            platform, item["received"], item["saved_to_radar"], item["verified_and_saved"],
            item["pending_public_verification"], item["status"],
        )
    result["catalog_sync"] = {key: value for key, value in catalog_sync.items() if key != "platforms"}
    return result
