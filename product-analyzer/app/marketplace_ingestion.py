"""Descubre candidatos mediante APIs oficiales y verifica cada URL públicamente."""
import logging
import math
from datetime import datetime, timezone

from amazon_creators import search_products as search_amazon
from analysis import score_product
from db import get_connection, upsert_product
from product_sources import enrich_product
from promotion_bots import _search_bucket
from pricing import publish_catalog_product


logger = logging.getLogger(__name__)
DISCOVERY_QUERIES = (
    ("tecnologia", "auriculares bluetooth"),
    ("tecnologia", "mini proyector portatil"),
    ("tecnologia", "power bank carga rapida"),
    ("tecnologia", "accesorios celular"),
    ("hogar", "organizador cocina"),
    ("hogar", "iluminacion led hogar"),
    ("hogar", "aspiradora robot"),
    ("deportes", "accesorios fitness"),
    ("deportes", "accesorios ciclismo"),
    ("belleza", "cuidado personal"),
    ("belleza", "herramientas cabello"),
    ("moda", "mochilas urbanas"),
)


def _limit(value, default=8):
    try:
        return max(1, min(50, int(value)))
    except (TypeError, ValueError):
        return default


def _discovery_page(now=None):
    current = now or datetime.now(timezone.utc)
    return int(current.timestamp() // 900) % 10 + 1


def _search_candidates(platform, query, category, limit, page=1):
    if platform == "amazon":
        return search_amazon(query, category, limit=limit, page=page) or []
    if platform == "aliexpress":
        return _search_bucket(category, query, page_no=page, review=False, minimum_discount=0, limit=limit)[:limit]
    raise ValueError("Marketplace no admitido.")


def _persist_verified(product, category):
    metadata = product.get("source_metadata") or {}
    if not metadata.get("catalog_refresh_verified") or metadata.get("enrichment_status") != "complete":
        return None
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO categories(name) VALUES(%s) ON CONFLICT(name) DO NOTHING",
                (category,),
            )
        conn.commit()
        product_id = upsert_product(conn, product["platform"], category, product)
        with conn.cursor() as cur:
            cur.execute(
                """SELECT AVG(current_price) AS average FROM products
                   WHERE category_id=(SELECT id FROM categories WHERE name=%s)
                     AND currency=%s AND current_price IS NOT NULL
                     AND current_price>0 AND is_active=TRUE""",
                (category, product.get("currency") or "USD"),
            )
            row = cur.fetchone() or {}
        average = float(row.get("average") or product["price"])
        score = score_product(conn, product_id, average)
        published = publish_catalog_product(
            conn,
            product_id,
            {**product, "current_price": product.get("price"), "category": category},
            score,
            commit=False,
        )
        conn.commit()
        return product_id, score, bool(published)
    finally:
        conn.close()


def search_and_import(query, limit=8):
    """Busca en ambos marketplaces; solo guarda y puntúa datos verificados por URL."""
    query = " ".join(str(query or "").split())[:120]
    if not query:
        return {"products": [], "errors": ["Escribe un término de búsqueda."]}
    limit = _limit(limit)
    category = "busquedas"
    products = []
    errors = []
    seen = set()
    per_platform = max(1, math.ceil(limit / 2))
    for platform in ("amazon", "aliexpress"):
        try:
            candidates = _search_candidates(platform, query, category, per_platform)
        except Exception as exc:
            errors.append(f"{platform}: {type(exc).__name__}: {str(exc)[:180]}")
            continue
        for candidate in candidates:
            external_id = str(candidate.get("external_id") or "").strip()
            if not external_id or (platform, external_id) in seen:
                continue
            seen.add((platform, external_id))
            candidate = dict(candidate)
            candidate["platform"] = platform
            candidate["category"] = category
            metadata = dict(candidate.get("source_metadata") or {})
            metadata["discovery_query"] = query
            metadata["discovery_provider"] = "amazon_creators_api" if platform == "amazon" else "aliexpress_affiliate_api"
            candidate["source_metadata"] = metadata
            try:
                verified = enrich_product(candidate, force=True)
                verified_metadata = verified.get("source_metadata") or {}
                is_verified = bool(verified_metadata.get("catalog_refresh_verified") and verified_metadata.get("enrichment_status") == "complete")
                saved = _persist_verified(verified, category) if is_verified else None
                products.append({
                    "id": saved[0] if saved else None,
                    "title": verified.get("title") or candidate.get("title"),
                    "current_price": verified.get("price") if verified_metadata.get("catalog_refresh_verified") else None,
                    "currency": verified.get("currency") if verified_metadata.get("catalog_refresh_verified") else None,
                    "product_url": verified.get("product_url") or candidate.get("product_url"),
                    "affiliate_url": verified.get("affiliate_url") or candidate.get("affiliate_url"),
                    "image_url": verified.get("image_url") if verified_metadata.get("catalog_refresh_verified") else None,
                    "platform": platform,
                    "category": category,
                    "opportunity_score": saved[1] if saved else None,
                    "verified": bool(saved and verified_metadata.get("catalog_refresh_verified")),
                    "published": bool(saved and saved[2]),
                    "source_metadata": verified_metadata,
                })
            except Exception as exc:
                errors.append(f"{platform}/{external_id}: {type(exc).__name__}: {str(exc)[:180]}")
            if len(products) >= limit:
                return {"products": products, "errors": errors}
    return {"products": products, "errors": errors}


def _is_provider_auth_error(error):
    message = str(error or "").casefold()
    return any(term in message for term in (
        "invalid_scope", "invalid_client", "invalidappkey", "invalid app key",
        "invalidappsecret", "invalid app secret", "insufficientpermission",
        "insufficient permission", "unauthorized", "requiere credenciales",
        "faltan credenciales", "credenciales oficiales", "no está configurada",
    ))


def run_marketplace_ingestion(target_per_platform=8):
    """Ciclo de descubrimiento independiente: una API fallida no detiene la otra."""
    target = _limit(target_per_platform)
    page = _discovery_page()
    results = {}
    for platform in ("amazon", "aliexpress"): 
        received = 0
        verified = 0
        pending = 0
        published = 0
        duplicates = 0
        errors = []
        seen_external_ids = set()
        for query_index, (category, query) in enumerate(DISCOVERY_QUERIES):
            remaining = target - received
            if remaining <= 0:
                break
            queries_left = len(DISCOVERY_QUERIES) - query_index
            per_query = min(10, max(1, math.ceil(remaining / queries_left)))
            try:
                candidates = _search_candidates(platform, query, category, per_query, page=page)
            except Exception as exc:
                errors.append(f"{category}: {type(exc).__name__}: {str(exc)[:160]}")
                if _is_provider_auth_error(exc):
                    logger.warning(
                        "[marketplace-discovery] %s: credenciales rechazadas (%s); se omite el proveedor en este ciclo.",
                        platform, str(exc)[:160],
                    )
                    break
                continue
            candidates = candidates[:remaining]
            received += len(candidates)
            for candidate in candidates:
                candidate = dict(candidate)
                external_id = str(candidate.get("external_id") or "").strip()
                if not external_id or external_id in seen_external_ids:
                    duplicates += 1
                    continue
                seen_external_ids.add(external_id)
                candidate["platform"] = platform
                candidate["category"] = category
                metadata = dict(candidate.get("source_metadata") or {})
                metadata["discovery_query"] = query
                metadata["discovery_page"] = page
                metadata["discovery_provider"] = (
                    "amazon_creators_api" if platform == "amazon" else "aliexpress_affiliate_api"
                )
                candidate["source_metadata"] = metadata
                try:
                    enriched = enrich_product(candidate, force=True)
                    metadata = enriched.get("source_metadata") or {}
                    is_verified = bool(metadata.get("catalog_refresh_verified") and metadata.get("enrichment_status") == "complete")
                    saved = _persist_verified(enriched, category) if is_verified else None
                    if saved:
                        verified += 1
                        published += int(saved[2])
                    else:
                        pending += 1
                except Exception as exc:
                    errors.append(f"{category}/{candidate.get('external_id')}: {type(exc).__name__}: {str(exc)[:160]}")
        configuration_error = any(_is_provider_auth_error(error) for error in errors)
        results[platform] = {
            "page": page,
            "received": received,
            "verified_and_saved": verified,
            "published": published,
            "pending_public_verification": pending,
            "duplicates_skipped": duplicates,
            "errors": errors[:8],
            "status": "configuration_error" if configuration_error else ("completed" if received else ("error" if errors else "empty")),
        }
    print("[marketplace-discovery] " + " | ".join(
        f"{platform}: página={item['page']} recibidos={item['received']} verificados={item['verified_and_saved']} "
        f"pendientes={item['pending_public_verification']} estado={item['status']}"
        for platform, item in results.items()
    ))
    return results


def run_discounted_harvest_cycle(min_per_store=50):
    from discount_harvester import harvest_discounted_products
    return harvest_discounted_products(min_per_store=min_per_store)
