"""Descubrimiento y enriquecimiento de productos para Central Radar."""
import logging
import math
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from product_sources import enrich_product
from public_marketplace_search import search_public_marketplace
from radar_store import save_products

logger = logging.getLogger(__name__)

DISCOVERY_QUERIES = (
    ("tecnologia", "accesorios electronicos"),
    ("ropa", "ropa hombre mujer"),
    ("calzado", "zapatos tenis"),
    ("accesorios", "relojes bolsos billeteras"),
    ("hogar", "organizacion cocina hogar"),
    ("moda", "gafas accesorios moda"),
    ("deportes", "accesorios fitness deporte"),
    ("belleza", "cuidado personal belleza"),
    ("bienestar", "masaje bienestar"),
    ("juguetes", "juguetes juegos educativos"),
    ("oficina", "accesorios oficina estudio"),
    ("motos", "accesorios motocicleta"),
    ("ferreteria", "herramientas hogar"),
)
PRODUCT_URL_RE = {
    "amazon": re.compile(r"^https://(?:www\\.)?amazon\\.[a-z.]+/(?:dp|gp/product|gp/aw/d)/[A-Z0-9]{10}(?:[/?#]|$)", re.I),
    "aliexpress": re.compile(r"^https://(?:(?:www|[a-z]{2})\\.)?aliexpress\\.[a-z.]+/item/\\d+(?:\\.html)?(?:[/?#]|$)", re.I),
}


def _limit(value, default=3):
    try:
        cap = max(1, min(8, int(os.getenv("CENTRAL_INGESTION_MAX_LIMIT", "3"))))
        return max(1, min(cap, int(value)))
    except (TypeError, ValueError):
        return default


def _valid_candidate(product):
    platform = str(product.get("platform") or "").lower()
    url = str(product.get("product_url") or product.get("url") or "").strip()
    external_id = str(product.get("external_id") or "").strip()
    return bool(platform in PRODUCT_URL_RE and external_id and PRODUCT_URL_RE[platform].match(url))


def _search_candidates(platform, query, category, limit):
    if platform not in PRODUCT_URL_RE:
        raise ValueError("Marketplace no admitido.")
    return search_public_marketplace(platform, query, limit=limit)


def _is_provider_auth_error(error):
    message = str(error or "").casefold()
    return any(term in message for term in (
        "invalid_scope", "invalid_client", "invalidappkey", "invalid app key",
        "invalidappsecret", "invalid app secret", "insufficientpermission",
        "insufficient permission", "unauthorized", "29:",
    ))


def _enrich_candidate(candidate, platform, category, query):
    item = dict(candidate)
    item["platform"] = platform
    item["category"] = category
    item["product_url"] = item.get("product_url") or item.get("url")
    metadata = dict(item.get("source_metadata") or {})
    metadata.update({
        "discovery_query": query,
        "discovery_category": category,
        "discovery_provider": metadata.get("discovery_source") or "public_search",
    })
    field_sources = dict(metadata.get("field_sources") or {})
    field_sources.setdefault("category", "discovery")
    metadata["field_sources"] = field_sources
    item["source_metadata"] = metadata
    try:
        enriched = enrich_product(item, force=False)
        return enriched if isinstance(enriched, dict) else item
    except Exception as exc:
        metadata["enrichment_error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        metadata["enrichment_status"] = "partial"
        item["source_metadata"] = metadata
        return item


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


def search_and_import(query, limit=4, category="otros", platforms=("amazon", "aliexpress")):
    clean_query = " ".join(str(query or "").split())[:120]
    if not clean_query:
        return {"products": [], "errors": ["Escribe un término de búsqueda."]}
    target = _limit(limit)
    category = str(category or "otros").strip().lower()
    requested = tuple(platform for platform in platforms if platform in PRODUCT_URL_RE)
    if not requested:
        return {"products": [], "errors": ["No hay marketplaces válidos para buscar."]}
    per_platform = max(1, math.ceil(target / len(requested)))
    search_results = {}

    def discover(platform):
        try:
            candidates = _search_candidates(platform, clean_query, category, per_platform)
            return platform, len(candidates), candidates, None
        except Exception as exc:
            return platform, 0, [], f"{platform}: {type(exc).__name__}: {str(exc)[:160]}"

    with ThreadPoolExecutor(max_workers=len(requested)) as executor:
        for platform, received, candidates, error in executor.map(discover, requested):
            search_results[platform] = {"received": received, "candidates": candidates, "errors": [error] if error else []}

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
    results = {}
    for platform in requested:
        candidates = [item for item in products if item.get("platform") == platform]
        results[platform] = {
            "received": search_results[platform]["received"],
            "saved": len(candidates),
            "verified": sum(1 for item in candidates if (item.get("source_metadata") or {}).get("enrichment_status") == "complete"),
            "pending": sum(1 for item in candidates if (item.get("source_metadata") or {}).get("enrichment_status") != "complete"),
            "errors": errors_by_platform[platform],
        }
    errors = [error for platform in requested for error in errors_by_platform[platform]]
    saved_records = save_products(products, {
        "type": "search",
        "query": clean_query,
        "category": category,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "platforms": results,
        "errors": errors,
        "status": "completed" if products else ("error" if errors else "empty"),
    })
    saved_by_key = {(item.get("platform"), item.get("external_id")): item for item in saved_records}
    for item in products:
        stored = saved_by_key.get((item.get("platform"), item.get("external_id")))
        if stored:
            item.update(stored)
    verified = sum(1 for item in saved_records if item.get("status") == "verified")
    received_total = sum(item["received"] for item in results.values())
    final_status = (
        "partial" if verified and errors else
        "completed" if verified else
        "pending_verification" if saved_records else
        "error" if errors else
        "rejected" if received_total else
        "empty"
    )
    return {
        "status": final_status,
        "query": clean_query,
        "found": len(saved_records),
        "verified": verified,
        "pending_verification": max(0, len(saved_records) - verified),
        "published": 0,
        "products": saved_records,
        "errors": errors,
        "platforms": results,
    }


def run_marketplace_ingestion(target_per_platform=3, categories=None):
    target = _limit(target_per_platform)
    if categories:
        requested = {str(value).strip().lower() for value in categories}
        selected = [item for item in DISCOVERY_QUERIES if item[0] in requested]
    else:
        mode = str(os.getenv("CENTRAL_INGESTION_ROTATION", "slot")).strip().lower()
        if mode == "all":
            selected = list(DISCOVERY_QUERIES)
        else:
            slot = int(time.time() // 7200) % len(DISCOVERY_QUERIES)
            selected = [DISCOVERY_QUERIES[slot]]
    if not selected:
        raise ValueError("No hay categorías válidas para descubrir.")
    max_categories = max(1, min(3, int(os.getenv("CENTRAL_INGESTION_CATEGORIES_PER_CYCLE", "1"))))
    if len(selected) > max_categories:
        slot = int(time.time() // 7200) % len(DISCOVERY_QUERIES)
        selected = [DISCOVERY_QUERIES[(slot + offset) % len(DISCOVERY_QUERIES)] for offset in range(max_categories)]
    started_at = datetime.now(timezone.utc).isoformat()

    def discover_platform(platform):
        received = 0
        errors = []
        candidates = []
        for category, query in selected:
            try:
                found = _search_candidates(platform, query, category, target)
                received += len(found)
                candidates.extend((category, query, candidate) for candidate in found)
            except Exception as exc:
                errors.append(f"{category}: {type(exc).__name__}: {str(exc)[:160]}")
                if _is_provider_auth_error(exc):
                    logger.warning("[marketplace-discovery] %s: acceso rechazado; se omite el resto del ciclo.", platform)
                    break
        return platform, received, errors, candidates

    with ThreadPoolExecutor(max_workers=2) as executor:
        discoveries = list(executor.map(discover_platform, ("amazon", "aliexpress")))
    candidates = []
    result = {}
    for platform, received, errors, found in discoveries:
        result[platform] = {
            "received": received,
            "verified_and_saved": 0,
            "pending_public_verification": 0,
            "saved_to_radar": 0,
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
    _record_enrichment_errors(products, {platform: result[platform]["errors"] for platform in result})
    stored = save_products(products, {
        "type": "scheduled_discovery" if not categories else "manual_refill",
        "categories": [item[0] for item in selected],
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "status": "running",
        "platforms": result,
        "errors": [error for item in result.values() for error in item["errors"]],
    })
    for platform in ("amazon", "aliexpress"):
        rows = [item for item in stored if item.get("platform") == platform]
        verified = sum(1 for item in rows if item.get("status") == "verified")
        result[platform]["verified_and_saved"] = verified
        result[platform]["pending_public_verification"] = len(rows) - verified
        result[platform]["saved_to_radar"] = len(rows)
        result[platform]["status"] = _status(result[platform]["received"], len(rows), result[platform]["errors"], verified)
    from radar_store import save_run_state
    has_verified = any(item["verified_and_saved"] for item in result.values())
    has_saved = any(item["saved_to_radar"] for item in result.values())
    has_errors = any(item["errors"] for item in result.values())
    has_received = any(item["received"] for item in result.values())
    final_status = (
        "partial" if has_verified and has_errors else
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
        "errors": [error for item in result.values() for error in item["errors"]],
    })
    for platform, item in result.items():
        logger.info(
            "[marketplace-discovery] %s: recibidos=%s guardados_radar=%s verificados=%s pendientes=%s estado=%s",
            platform, item["received"], item["saved_to_radar"], item["verified_and_saved"],
            item["pending_public_verification"], item["status"],
        )
    return result
