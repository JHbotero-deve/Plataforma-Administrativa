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

    telegram_result = _broadcast_top_verified_offers(limit=5)
    print("== Ciclo de catálogo completo ==")
    return {"discovery": discovery, "published": published, "telegram": telegram_result}


def _broadcast_top_verified_offers(limit: int = 5):
    """Publica en Telegram solo ofertas con precio anterior verificado y descuento real >=40%."""
    conn = get_connection()
    sent = 0
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT p.id, p.title, p.current_price, p.previous_price, p.currency, p.image_url,
                       COALESCE(p.affiliate_url, pc.product_url, p.product_url) AS final_url,
                       pl.name AS platform,
                       ROUND((p.previous_price - p.current_price) / p.previous_price * 100, 2) AS discount_pct,
                       COALESCE(s.opportunity_score, 0) AS opportunity_score
                FROM published_cards pc
                JOIN products p ON p.id = pc.product_id
                JOIN platforms pl ON pl.id = p.platform_id
                LEFT JOIN product_scores s ON s.product_id = p.id
                WHERE pc.is_published = TRUE AND p.is_active = TRUE
                  AND LOWER(pl.name) IN ('amazon', 'aliexpress')
                  AND p.current_price > 0 AND p.previous_price > p.current_price
                  AND p.image_url IS NOT NULL AND p.image_url !~* '{_BAD_IMAGE_SQL}'
                  AND ROUND((p.previous_price - p.current_price) / p.previous_price * 100, 2) >= 40
                  AND ROUND((p.previous_price - p.current_price) / p.previous_price * 100, 2) < 98
                  AND p.source_metadata->>'telegram_notified_at' IS NULL
                ORDER BY discount_pct DESC, pc.updated_at DESC
                LIMIT %s
                """,
                (limit,),
            )
            deals = cur.fetchall()
            for deal in deals:
                clean_img = _clean_image(deal["image_url"])
                if not clean_img:
                    continue
                try:
                    send_telegram_alert(
                        {
                            "title": deal["title"],
                            "price": deal["current_price"],
                            "previous_price": deal["previous_price"],
                            "discount_pct": round(float(deal["discount_pct"]), 1),
                            "currency": deal["currency"],
                            "image_url": clean_img,
                            "url": build_url(deal["title"], deal["final_url"]),
                            "score": round(float(deal["opportunity_score"]), 1),
                            "platform": deal["platform"],
                        }
                    )
                    cur.execute(
                        """
                        UPDATE products
                        SET source_metadata = COALESCE(source_metadata, '{}'::jsonb) ||
                            jsonb_build_object('telegram_notified_at', NOW()::text)
                        WHERE id = %s
                        """,
                        (deal["id"],),
                    )
                    conn.commit()
                    sent += 1
                    time.sleep(1.5)
                except Exception as exc:
                    conn.rollback()
                    print(f"[telegram-autopost] producto {deal['id']}: {type(exc).__name__}")
        print(f"[telegram-autopost] ofertas verificadas publicadas: {sent}")
        return {"sent": sent}
    finally:
        conn.close()
