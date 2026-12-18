"""Descubre candidatos mediante APIs oficiales y verifica cada URL públicamente."""
import logging
import math

from amazon_creators import search_products as search_amazon
from analysis import score_product
from db import get_connection, upsert_product
from pricing import build_customer_offer, publish_discounted_offer
from product_sources import enrich_product
from promotion_bots import _search_bucket


logger = logging.getLogger(__name__)
DISCOVERY_QUERIES = (
    ("tecnologia", "auriculares bluetooth"),
    ("hogar", "organizador cocina"),
    ("deportes", "accesorios fitness"),
    ("belleza", "cuidado personal"),
)


def _limit(value, default=8):
    try:
        return max(1, min(10, int(value)))
    except (TypeError, ValueError):
        return default


def _search_candidates(platform, query, category, limit):
    if platform == "amazon":
        return search_amazon(query, category, limit=limit, page=1) or []
    if platform == "aliexpress":
        return _search_bucket(category, query, page_no=1, review=False, minimum_discount=0)[:limit]
    raise ValueError("Marketplace no admitido.")


def _persist_verified(product, category, min_discount_pct=40):
    metadata = dict(product.get("source_metadata") or {})
    if not metadata.get("catalog_refresh_verified") or metadata.get("enrichment_status") != "complete":
        return None
    field_sources = metadata.get("field_sources") or {}
    if any(field_sources.get(field) not in {"public_product_page", "user"} for field in ("title", "price", "currency", "image_url")):
        return None
    price = product.get("price") if product.get("price") is not None else product.get("current_price")
    previous_price = product.get("previous_price") or metadata.get("previous_price")
    offer = build_customer_offer(price, previous_price, min_discount_pct=min_discount_pct, category=category, platform=product.get("platform"))
    if not offer or not product.get("title") or not product.get("image_url") or not product.get("product_url"):
        return None
    metadata.update({"previous_price": offer["reference_price"], "discount_pct": offer["discount_pct"], "minimum_discount_pct": min_discount_pct})
    product = dict(product)
    product["previous_price"] = offer["reference_price"]
    product["source_metadata"] = metadata
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO categories(name) VALUES(%s) ON CONFLICT(name) DO NOTHING", (category,))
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
        average = float(row.get("average") or price)
        score = score_product(conn, product_id, average)
        published = publish_discounted_offer(conn, product_id, {
            "title": product["title"], "current_price": price, "previous_price": offer["reference_price"],
            "currency": product.get("currency"), "image_url": product["image_url"],
            "product_url": product["product_url"], "affiliate_url": product.get("affiliate_url"),
            "category": category, "platform": product["platform"],
        }, score)
        return (product_id, score) if published else None
    finally:
        conn.close()


def search_and_import(query, limit=8, min_discount_pct=40):
    """Busca ambos marketplaces e inyecta/publica solo ofertas verificadas con descuento mínimo."""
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
                offer = build_customer_offer(
                    verified.get("price") if verified.get("price") is not None else verified.get("current_price"),
                    verified.get("previous_price") or verified_metadata.get("previous_price"),
                    min_discount_pct=min_discount_pct, category=category, platform=platform,
                ) if is_verified else None
                if offer:
                    verified_metadata.update({"previous_price": offer["reference_price"], "discount_pct": offer["discount_pct"], "minimum_discount_pct": min_discount_pct})
                    verified["previous_price"] = offer["reference_price"]
                    verified["source_metadata"] = verified_metadata
                saved = _persist_verified(verified, category, min_discount_pct=min_discount_pct) if offer else None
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
                    "verified": bool(is_verified),
                    "published": bool(saved),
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
        "insufficient permission", "unauthorized",
    ))


def run_marketplace_ingestion(target_per_platform=8, min_discount_pct=40):
    """Ciclo de descubrimiento independiente: una API fallida no detiene la otra."""
    target = _limit(target_per_platform)
    per_query = max(1, math.ceil(target / len(DISCOVERY_QUERIES)))
    results = {}
    for platform in ("amazon", "aliexpress"):
        received = 0
        verified = 0
        pending = 0
        errors = []
        for category, query in DISCOVERY_QUERIES:
            try:
                candidates = _search_candidates(platform, query, category, min(10, per_query))
            except Exception as exc:
                errors.append(f"{category}: {type(exc).__name__}: {str(exc)[:160]}")
                if _is_provider_auth_error(exc):
                    logger.warning(
                        "[marketplace-discovery] %s: credenciales rechazadas (%s); se omite el proveedor en este ciclo.",
                        platform, str(exc)[:160],
                    )
                    break
                continue
            received += len(candidates)
            for candidate in candidates:
                candidate = dict(candidate)
                candidate["platform"] = platform
                candidate["category"] = category
                try:
                    enriched = enrich_product(candidate, force=True)
                    metadata = enriched.get("source_metadata") or {}
                    is_verified = bool(metadata.get("catalog_refresh_verified") and metadata.get("enrichment_status") == "complete")
                    saved = _persist_verified(enriched, category, min_discount_pct=min_discount_pct) if is_verified else None
                    if saved:
                        verified += 1
                    else:
                        pending += 1
                except Exception as exc:
                    errors.append(f"{category}/{candidate.get('external_id')}: {type(exc).__name__}: {str(exc)[:160]}")
        configuration_error = any(_is_provider_auth_error(error) for error in errors)
        results[platform] = {
            "received": received,
            "verified_and_saved": verified,
            "pending_public_verification": pending,
            "errors": errors[:8],
            "status": "configuration_error" if configuration_error else ("completed" if received else ("error" if errors else "empty")),
        }
    print("[marketplace-discovery] " + " | ".join(
        f"{platform}: recibidos={item['received']} verificados={item['verified_and_saved']} "
        f"pendientes={item['pending_public_verification']} estado={item['status']}"
        for platform, item in results.items()
    ))
    return results


def run_discounted_harvest_cycle(min_per_store=8):
    from discount_harvester import harvest_discounted_products
    return harvest_discounted_products(min_per_store=min_per_store)
