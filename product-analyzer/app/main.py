import os
import re
import time

from analysis import score_product
from db import get_connection
from init_db import init_database
from marketplace_ingestion import run_marketplace_ingestion
from notifications import send_telegram_alert
from pricing import publish_catalog_product
from product_sources import enrich_pending_products
from storefront_sections import ensure_storefront_section_storage, get_storefront_sections

SCORE_THRESHOLD = float(os.getenv("SCORE_THRESHOLD", "50"))
_BAD_IMAGE_SQL = r"(\.svg($|\?)|01rrzVoKd5L|placeholder|example\.com|enlace-de-la-imagen\.jpg)"
_BAD_IMAGE_RE = re.compile(_BAD_IMAGE_SQL, re.I)


def build_url(title: str, product_url: str | None) -> str:
    if product_url and product_url != "#":
        return product_url
    store_url = os.getenv("PUBLIC_STORE_URL", "https://central-7ykr.vercel.app").rstrip("/")
    return f"{store_url}/tienda"


def _clean_image(url: str | None) -> str | None:
    u = (url or "").strip()
    if not u.startswith(("http://", "https://")) or _BAD_IMAGE_RE.search(u):
        return None
    return u


def expire_catalog(conn=None):
    owns_conn = conn is None
    db_conn = conn or get_connection()
    try:
        with db_conn.cursor() as cur:
            cur.execute(
                """
                UPDATE products
                SET source_metadata = COALESCE(source_metadata, '{}'::jsonb) ||
                    jsonb_build_object('catalog_status', 'stale', 'catalog_stale_at', NOW()::text)
                WHERE is_active = TRUE
                  AND catalog_expires_at IS NOT NULL
                  AND catalog_expires_at <= NOW()
                  AND source_metadata->>'catalog_status' IS DISTINCT FROM 'stale'
                RETURNING id
                """
            )
            expired = cur.rowcount
            cur.execute(
                """
                UPDATE published_cards pc
                SET subtitle = 'Precio pendiente de verificación',
                    price_display = 'Precio pendiente de verificación',
                    sale_price = NULL, cost_price = NULL, profit_amount = NULL,
                    profit_margin_pct = NULL, opportunity_score = 0,
                    footer = 'Precio observado anteriormente · verifica el precio actual en la tienda',
                    updated_at = NOW()
                FROM products p
                WHERE p.id = pc.product_id AND pc.is_published = TRUE
                  AND p.is_active = TRUE AND p.catalog_expires_at <= NOW()
                """
            )
        if owns_conn:
            db_conn.commit()
        print(f"[catalog] productos marcados para revalidación: {expired}")
    finally:
        if owns_conn:
            db_conn.close()


def run_pipeline():
    print("== Iniciando catálogo oficial Amazon/AliExpress ==")
    init_database()
    ensure_storefront_section_storage()
    discovery = {}
    try:
        discovery = run_marketplace_ingestion(target_per_platform=8)
        for platform, result in discovery.items():
            print(
                f"[discovery:{platform}] recibidos={result.get('received', 0)} "
                f"verificados={result.get('verified_and_saved', 0)} "
                f"estado={result.get('status', 'ok')}"
            )
    except Exception as exc:
        discovery = {"status": "error", "error": type(exc).__name__}
        print(f"[discovery] ciclo de búsqueda omitido: {type(exc).__name__}: {str(exc)[:180]}")

    conn = get_connection()
    published = 0
    try:
        recovered = enrich_pending_products(conn, limit=80, max_workers=4)
        print(f"[url-enrichment] productos enriquecidos/revalidados: {recovered}")
        expire_catalog(conn)

        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT p.id, p.title, p.current_price, p.previous_price, p.currency, p.image_url, p.source_metadata,
                       p.product_url, p.affiliate_url, pl.name AS platform, c.name AS category,
                       COALESCE(s.opportunity_score, 0) AS opportunity_score
                FROM products p
                JOIN platforms pl ON pl.id = p.platform_id
                LEFT JOIN categories c ON c.id = p.category_id
                LEFT JOIN product_scores s ON s.product_id = p.id
                WHERE p.is_active = TRUE AND LOWER(pl.name) IN ('amazon', 'aliexpress')
                  AND p.current_price > 0 AND p.currency NOT IN ('UNK', 'N/D')
                  AND p.image_url IS NOT NULL AND p.image_url <> ''
                  AND p.image_url !~* '{_BAD_IMAGE_SQL}'
                  AND p.product_url IS NOT NULL AND p.product_url <> ''
                  AND p.title IS NOT NULL
                  AND (p.catalog_expires_at IS NULL OR p.catalog_expires_at > NOW())
                  AND COALESCE(p.source_metadata->>'catalog_status', 'current') <> 'stale'
                ORDER BY p.updated_at DESC LIMIT 1000
                """
            )
            catalog_rows = cur.fetchall()

        for row in catalog_rows:
            if publish_catalog_product(conn, row["id"], row, row["opportunity_score"], commit=False):
                published += 1
        conn.commit()
        print(f"[catalog] ofertas con descuento real verificado publicadas/actualizadas: {published}")

        averages = {}
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT c.name AS category, p.currency, AVG(p.current_price) AS avg_price
                FROM products p
                JOIN platforms pl ON pl.id = p.platform_id
                JOIN categories c ON c.id = p.category_id
                WHERE p.is_active = TRUE AND LOWER(pl.name) IN ('amazon', 'aliexpress')
                  AND p.current_price IS NOT NULL AND p.current_price > 0
                  AND p.currency NOT IN ('UNK', 'N/D')
                  AND COALESCE(p.image_url, '') !~* '{_BAD_IMAGE_SQL}'
                GROUP BY c.name, p.currency
                """
            )
            for row in cur.fetchall():
                averages[(row["category"], row["currency"])] = float(row["avg_price"] or 0)

            cur.execute(
                f"""
                SELECT p.id
                FROM products p
                JOIN platforms pl ON pl.id = p.platform_id
                WHERE p.is_active = TRUE AND LOWER(pl.name) IN ('amazon', 'aliexpress')
                  AND p.current_price IS NOT NULL AND p.current_price > 0
                  AND p.category_id IS NOT NULL AND p.title IS NOT NULL
                  AND p.image_url IS NOT NULL AND p.image_url <> ''
                  AND p.image_url !~* '{_BAD_IMAGE_SQL}'
                  AND NOT (COALESCE(p.source_metadata->'missing_fields', '[]'::jsonb) ?| ARRAY['title', 'price', 'currency', 'image_url'])
                ORDER BY p.updated_at DESC LIMIT 500
                """
            )
            product_ids = [row["id"] for row in cur.fetchall()]

        print(f"[catalog] productos listos para puntuar: {len(product_ids)}")
        for product_id in set(product_ids):
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT c.name AS category, p.currency, p.current_price
                    FROM products p
                    LEFT JOIN categories c ON c.id = p.category_id
                    WHERE p.id = %s
                    """,
                    (product_id,),
                )
                row = cur.fetchone()
            if row:
                avg_price = averages.get((row["category"], row["currency"])) or float(row["current_price"] or 0)
                score = score_product(conn, product_id, avg_price)
                print(f"Producto {product_id} -> opportunity_score = {score}")
    finally:
        conn.close()

    telegram_result = _broadcast_top_verified_offers(limit=int(os.getenv("CENTRAL_TELEGRAM_PER_SECTION", "1")))
    print("== Ciclo de catálogo completo ==")
    return {"discovery": discovery, "published": published, "telegram": telegram_result}


def _broadcast_top_verified_offers(limit: int = 1):
    """Publica productos verificados por sección y reintenta los envíos fallidos."""
    try:
        per_section = max(1, min(10, int(limit)))
    except (TypeError, ValueError):
        per_section = 1
    sections = get_storefront_sections()
    conn = get_connection()
    sent = 0
    failed = 0
    section_results = {}
    try:
        for section in sections:
            if section.get("is_active") is False:
                continue
            slug = str(section.get("slug") or "").strip()
            title = str(section.get("title") or slug).strip()
            categories = [str(value).strip().lower() for value in (section.get("category_names") or []) if str(value).strip()]
            if not slug:
                continue
            params = [slug]
            category_filter = ""
            featured_filter = ""
            if categories:
                category_filter = "AND LOWER(c.name) = ANY(%s)"
                params.append(categories)
            else:
                featured_filter = """
                  AND p.previous_price > p.current_price
                  AND ROUND((p.previous_price - p.current_price) / p.previous_price * 100, 2) >= 40
                  AND ROUND((p.previous_price - p.current_price) / p.previous_price * 100, 2) < 90
                """
            params.append(per_section)
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT p.id, COALESCE(pc.title, p.title) AS title,
                           p.current_price, p.previous_price, p.currency,
                           COALESCE(NULLIF(pc.image_url, ''), NULLIF(p.image_url, '')) AS image_url,
                           COALESCE(p.affiliate_url, NULLIF(pc.product_url, ''), p.product_url) AS final_url,
                           pl.name AS platform, c.name AS category,
                           COALESCE(s.opportunity_score, pc.opportunity_score, 0) AS opportunity_score
                    FROM published_cards pc
                    JOIN products p ON p.id = pc.product_id
                    JOIN platforms pl ON pl.id = p.platform_id
                    LEFT JOIN categories c ON c.id = p.category_id
                    LEFT JOIN product_scores s ON s.product_id = p.id
                    WHERE pc.is_published = TRUE AND p.is_active = TRUE
                      AND LOWER(pl.name) IN ('amazon', 'aliexpress')
                      AND p.current_price > 0
                      AND COALESCE(p.currency, '') NOT IN ('', 'UNK', 'N/D')
                      AND COALESCE(NULLIF(pc.image_url, ''), NULLIF(p.image_url, '')) IS NOT NULL
                      AND COALESCE(NULLIF(pc.image_url, ''), NULLIF(p.image_url, '')) !~* '{_BAD_IMAGE_SQL}'
                      AND COALESCE(NULLIF(pc.product_url, ''), NULLIF(p.product_url, '')) IS NOT NULL
                      AND p.title IS NOT NULL AND p.title <> ''
                      AND (p.catalog_expires_at IS NULL OR p.catalog_expires_at > NOW())
                      AND COALESCE(p.source_metadata->>'catalog_status', 'current') <> 'stale'
                      AND NOT (COALESCE(p.source_metadata->'missing_fields', '[]'::jsonb) ?| ARRAY['title', 'price', 'currency', 'image_url', 'category'])
                      AND NOT (COALESCE(p.source_metadata->'telegram_sections_notified', '[]'::jsonb) ? %s)
                      {category_filter}
                      {featured_filter}
                    ORDER BY COALESCE(s.opportunity_score, pc.opportunity_score, 0) DESC, pc.updated_at DESC
                    LIMIT %s
                    """,
                    tuple(params),
                )
                products = cur.fetchall() or []
            section_sent = 0
            for product in products:
                image = _clean_image(product.get("image_url"))
                if not image:
                    continue
                payload = {
                    "title": product.get("title"),
                    "price": product.get("current_price"),
                    "previous_price": product.get("previous_price"),
                    "currency": product.get("currency"),
                    "image_url": image,
                    "url": build_url(product.get("title") or "", product.get("final_url")),
                    "score": round(float(product.get("opportunity_score") or 0), 1),
                    "platform": product.get("platform"),
                    "category": product.get("category"),
                    "section_title": title,
                }
                try:
                    delivered = send_telegram_alert(payload)
                    if not delivered:
                        failed += 1
                        print(f"[telegram-autopost] Telegram no confirmó producto {product['id']} en {slug}; queda pendiente.")
                        continue
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            UPDATE products
                            SET source_metadata = COALESCE(source_metadata, '{}'::jsonb) ||
                                jsonb_build_object(
                                    'telegram_sections_notified',
                                    COALESCE(source_metadata->'telegram_sections_notified', '[]'::jsonb) || jsonb_build_array(%s),
                                    'telegram_notified_at', NOW()::text
                                )
                            WHERE id = %s
                            """,
                            (slug, product["id"]),
                        )
                    conn.commit()
                    sent += 1
                    section_sent += 1
                    time.sleep(1.2)
                except Exception as exc:
                    conn.rollback()
                    failed += 1
                    print(f"[telegram-autopost] producto {product.get('id')} sección {slug}: {type(exc).__name__}")
            section_results[slug] = {"title": title, "sent": section_sent, "candidates": len(products)}
        print(f"[telegram-autopost] publicaciones enviadas: {sent}; fallidas/reintentables: {failed}; secciones: {len(section_results)}")
        return {"sent": sent, "failed": failed, "sections": section_results}
    finally:
        conn.close()
