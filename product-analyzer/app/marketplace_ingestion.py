"""Descubre candidatos URL-first/APIs y verifica cada URL antes de persistir."""
import json
import logging
import math
import os
import re
from pathlib import Path

from amazon_creators import search_products as search_amazon
from analysis import score_product
from db import get_connection, upsert_product
from product_sources import enrich_product

logger = logging.getLogger(__name__)

BAD_IMAGE_RE = re.compile(
    r"(\.svg($|\?)|01rrzVoKd5L|enlace-de-la-imagen\.jpg|placeholder|example\.com)",
    re.I,
)
FAKE_ASIN_RE = re.compile(r"/dp/B0(MOTO|FERR)\d+", re.I)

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


def _limit(value, default=8):
    try:
        return max(1, min(10, int(value)))
    except (TypeError, ValueError):
        return default


def _has_clean_image(url: str | None) -> bool:
    u = str(url or "").strip()
    return u.startswith(("http://", "https://")) and not BAD_IMAGE_RE.search(u)


def _manual_aliexpress_queue(category: str | None = None, limit: int = 10) -> list[dict]:
    """Lee enlaces reales de AliExpress desde cola local (URL-first, sin API)."""
    temp_dir = Path(os.getenv("TEMP") or os.getenv("TMP") or "/tmp")
    files = [temp_dir / "entradas_telegram.jsonl", Path("entradas_telegram.jsonl")]
    out = []
    seen = set()
    for path in files:
        if not path.exists():
            continue
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip().lstrip("\ufeff")
            if not line or line.startswith("#"):
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            url = str(rec.get("url") or rec.get("product_url") or "").strip()
            if "aliexpress." not in url.lower() or url in seen or FAKE_ASIN_RE.search(url):
                continue
            rec_cat = str(rec.get("category") or category or "otros").strip().lower()
            if category and rec_cat != category:
                continue
            img = str(rec.get("image_url") or "").strip()
            if img and not _has_clean_image(img):
                continue
            seen.add(url)
            out.append({
                "platform": "aliexpress",
                "external_id": str(rec.get("external_id") or abs(hash(url)))[:16],
                "title": str(rec.get("title") or url)[:500],
                "product_url": url,
                "image_url": img or None,
                "price": rec.get("price"),
                "previous_price": rec.get("previous_price"),
                "currency": str(rec.get("currency") or "COP").upper()[:10],
                "category": rec_cat,
                "source_metadata": {"import_method": "aliexpress_manual_url_first"},
            })
            if len(out) >= limit:
                return out
    return out


def _search_candidates(platform, query, category, limit):
    if platform == "amazon":
        return search_amazon(query, category, limit=limit, page=1) or []
    if platform == "aliexpress":
        if os.getenv("ALIEXPRESS_API_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}:
            from promotion_bots import _search_bucket
            return _search_bucket(category, query, page_no=1, review=False, minimum_discount=0)[:limit]
        return _manual_aliexpress_queue(category=category, limit=limit)
    raise ValueError("Marketplace no admitido.")


def _is_candidate_persistable(product: dict) -> bool:
    meta = product.get("source_metadata") or {}
    url = str(product.get("product_url") or product.get("url") or "").strip()
    if not url.startswith(("http://", "https://")) or FAKE_ASIN_RE.search(url):
        return False
    if not _has_clean_image(product.get("image_url")):
        return False
    try:
        price = float(product.get("price") if product.get("price") is not None else product.get("current_price"))
    except (TypeError, ValueError):
        return False
    if not math.isfinite(price) or price <= 0:
        return False
    if meta.get("catalog_refresh_verified") and meta.get("enrichment_status") == "complete":
        return True
    return str(meta.get("import_method") or "").endswith("url_first") or str(meta.get("metadata_source") or "") == "user_queue"


def _persist_verified(product, category):
    if not _is_candidate_persistable(product):
        return None
    currency = str(product.get("currency") or "COP").upper()[:10]
    price = float(product.get("price") if product.get("price") is not None else product.get("current_price"))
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
                     AND current_price>0 AND is_active=TRUE
                     AND COALESCE(image_url, '') !~* '(\\.svg($|\\?)|01rrzVoKd5L|placeholder|example\\.com)'""",
                (category, currency),
            )
            row = cur.fetchone() or {}
        average = float(row.get("average") or price)
        return product_id, score_product(conn, product_id, average)
    finally:
        conn.close()


def search_and_import(query, limit=8, category="tecnologia"):
    """Busca en ambos marketplaces; solo guarda y puntúa candidatos válidos con imagen limpia."""
    query = " ".join(str(query or "").split())[:120]
    if not query:
        return {"products": [], "errors": ["Escribe un término de búsqueda."]}
    limit = _limit(limit)
    cat = (category or "tecnologia").strip().lower()
    products = []
    errors = []
    seen = set()
    per_platform = max(1, math.ceil(limit / 2))
    for platform in ("amazon", "aliexpress"):
        try:
            candidates = _search_candidates(platform, query, cat, per_platform)
        except Exception as exc:
            errors.append(f"{platform}: {type(exc).__name__}: {str(exc)[:180]}")
            continue
        for candidate in candidates:
            external_id = str(candidate.get("external_id") or "").strip()
            if not external_id or (platform, external_id) in seen:
                continue
            seen.add((platform, external_id))
            item = dict(candidate)
            item["platform"] = platform
            item["category"] = cat
            meta = dict(item.get("source_metadata") or {})
            meta["discovery_query"] = query
            meta["discovery_provider"] = (
                "amazon_creators_api" if platform == "amazon" else "aliexpress_manual_url_first"
            )
            item["source_metadata"] = meta
            try:
                enriched = enrich_product(item, force=False)
            except Exception:
                enriched = item
            try:
                saved = _persist_verified(enriched, cat)
                verified_meta = enriched.get("source_metadata") or {}
                products.append({
                    "id": saved[0] if saved else None,
                    "title": enriched.get("title") or item.get("title"),
                    "current_price": enriched.get("price") if saved else None,
                    "currency": enriched.get("currency") if saved else None,
                    "product_url": enriched.get("product_url") or item.get("product_url"),
                    "affiliate_url": enriched.get("affiliate_url") or item.get("affiliate_url"),
                    "image_url": enriched.get("image_url") if _has_clean_image(enriched.get("image_url")) else None,
                    "platform": platform,
                    "category": cat,
                    "opportunity_score": saved[1] if saved else None,
                    "verified": bool(saved),
                    "source_metadata": verified_meta,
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
        "insufficient permission", "unauthorized", "29:",
    ))


def run_marketplace_ingestion(target_per_platform=8):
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
                        "[marketplace-discovery] %s: credenciales rechazadas (%s); se omite en este ciclo.",
                        platform, str(exc)[:160],
                    )
                    break
                continue
            received += len(candidates)
            for candidate in candidates:
                item = dict(candidate)
                item["platform"] = platform
                item["category"] = category
                try:
                    enriched = enrich_product(item, force=False)
                except Exception:
                    enriched = item
                try:
                    saved = _persist_verified(enriched, category)
                    if saved:
                        verified += 1
                    else:
                        pending += 1
                except Exception as exc:
                    errors.append(f"{category}/{item.get('external_id')}: {type(exc).__name__}: {str(exc)[:160]}")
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
