import os
import time


from analysis import score_product
from db import get_connection
from init_db import init_database
from notifications import send_telegram_alert
from pricing import publish_catalog_product, publish_discounted_offer
from product_sources import enrich_pending_products
from tiktok_creator import creator_configured, sync_showcase

SCORE_THRESHOLD = float(os.getenv("SCORE_THRESHOLD", "50"))
def build_url(title: str, product_url: str | None) -> str:
    if product_url and product_url != "#":
        return product_url
    store_url = os.getenv("PUBLIC_STORE_URL", "https://central-7ykr.vercel.app").rstrip("/")
    return f"{store_url}/tienda"


def expire_catalog():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE products
                SET source_metadata = COALESCE(source_metadata, '{}'::jsonb) ||
                    jsonb_build_object('catalog_status', 'stale', 'catalog_stale_at', NOW()::text)
                WHERE is_active = TRUE
                  AND catalog_expires_at IS NOT NULL
                  AND catalog_expires_at <= NOW()
                  AND source_metadata->>'catalog_status' IS DISTINCT FROM 'stale'
                RETURNING id
            """)
            expired = cur.rowcount
            cur.execute("""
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
            """)
        conn.commit()
        print(f"== Productos marcados para revalidación (sin borrarlos ni desactivarlos): {expired} ==")
    finally:
        conn.close()



def run_pipeline():
    print("== Iniciando catálogo URL-first: solo páginas públicas de producto ==")
    conn = get_connection()
    try:
        recovered = enrich_pending_products(conn, limit=80, max_workers=4)
        print(f"[url-enrichment] productos enriquecidos/revalidados desde sus URLs públicas: {recovered}")
        expire_catalog()
        with conn.cursor() as cur:
            cur.execute("""
                SELECT p.id, p.title, p.current_price, p.currency, p.image_url, p.source_metadata,
                       p.product_url, p.affiliate_url, pl.name AS platform,
                       COALESCE(s.opportunity_score, 0) AS opportunity_score
                FROM products p
                JOIN platforms pl ON pl.id = p.platform_id
                LEFT JOIN product_scores s ON s.product_id = p.id
                WHERE p.is_active = TRUE AND p.current_price > 0 AND p.currency NOT IN ('UNK', 'N/D')
                  AND p.image_url IS NOT NULL AND p.image_url <> ''
                  AND p.product_url IS NOT NULL AND p.product_url <> ''
                  AND p.title IS NOT NULL AND LOWER(p.title) NOT LIKE 'producto amazon %%'
                  AND LOWER(p.title) NOT LIKE 'producto aliexpress %%'
                  AND LOWER(p.title) NOT LIKE 'producto url-%%'
                  AND LOWER(p.title) NOT IN ('producto', 'producto amazon', 'producto aliexpress', 'producto url')
                  AND LOWER(p.title) <> 'producto'
                  AND LOWER(p.title) NOT LIKE '%%oferta destacada global%%'
                  AND LOWER(p.title) NOT LIKE '%%producto verificado con%%'
                  AND LOWER(p.title) NOT LIKE '%%titulo real del producto%%'
                  AND LOWER(p.title) NOT LIKE '%%nombre real del producto%%'
                  AND (p.catalog_expires_at IS NULL OR p.catalog_expires_at > NOW())
                  AND COALESCE(p.source_metadata->>'catalog_status', 'current') <> 'stale'
                  AND pl.name IN ('amazon', 'aliexpress')
                ORDER BY p.updated_at DESC LIMIT 1000
            """)
            catalog_rows = cur.fetchall()
        published = 0
        for row in catalog_rows:
            metadata = row.get("source_metadata") or {}
            field_sources = metadata.get("field_sources") or {}
            verified_offer = all(field_sources.get(field) in {"public_product_page", "user"} for field in ("title", "price", "currency", "image_url"))
            previous_price = metadata.get("previous_price")
            discounted = publish_discounted_offer(conn, row["id"], {
                "title": row["title"], "current_price": row["current_price"],
                "previous_price": previous_price, "currency": row["currency"],
                "image_url": row["image_url"], "product_url": row["product_url"],
                "affiliate_url": row.get("affiliate_url"), "platform": row["platform"],
            }, row["opportunity_score"]) if verified_offer else None
            if discounted or publish_catalog_product(conn, row["id"], row, row["opportunity_score"], commit=False):
                published += 1
        if published:
            conn.commit()
        print(f"[storefront] productos reales elegibles publicados/actualizados: {published}")

        averages = {}
        with conn.cursor() as cur:
            cur.execute("""
                SELECT c.name AS category, p.currency, AVG(p.current_price) AS avg_price
                FROM products p
                JOIN categories c ON c.id = p.category_id
                WHERE p.is_active = TRUE AND p.current_price IS NOT NULL AND p.currency NOT IN ('UNK', 'N/D')
                GROUP BY c.name, p.currency
            """)
            for row in cur.fetchall():
                averages[(row["category"], row["currency"])] = float(row["avg_price"] or 0)
            cur.execute("""
                SELECT p.id
                FROM products p
                WHERE p.is_active = TRUE
                  AND p.current_price IS NOT NULL
                  AND p.current_price > 0
                  AND p.category_id IS NOT NULL
                  AND p.title IS NOT NULL
                  AND LOWER(p.title) NOT LIKE 'producto amazon %%'
                  AND LOWER(p.title) NOT LIKE 'producto aliexpress %%'
                  AND LOWER(p.title) NOT LIKE 'producto url-%%'
                  AND LOWER(p.title) <> 'producto'
                  AND LOWER(p.title) NOT LIKE '%%oferta destacada global%%'
                  AND LOWER(p.title) NOT LIKE '%%producto verificado con%%'
                  AND LOWER(p.title) NOT LIKE '%%titulo real del producto%%'
                  AND LOWER(p.title) NOT LIKE '%%nombre real del producto%%'
                  AND COALESCE(p.source_metadata->>'catalog_status', 'current') <> 'stale'
                  AND p.image_url IS NOT NULL
                  AND p.image_url <> ''
                  AND LOWER(COALESCE(p.image_url, '')) NOT LIKE '%%enlace-de-la-imagen.jpg%%'
                  AND LOWER(COALESCE(p.image_url, '')) NOT LIKE '%%placeholder%%'
                  AND LOWER(COALESCE(p.image_url, '')) NOT LIKE '%%example.com%%'
                  AND p.source_metadata->'field_sources'->>'title' IN ('public_product_page', 'user')
                  AND p.source_metadata->'field_sources'->>'price' IN ('public_product_page', 'user')
                  AND p.source_metadata->'field_sources'->>'currency' IN ('public_product_page', 'user')
                  AND p.source_metadata->'field_sources'->>'image_url' IN ('public_product_page', 'user')
                  AND p.source_metadata->'field_sources'->>'category' IN ('public_product_page', 'user')
                  AND NOT (COALESCE(p.source_metadata->'missing_fields', '[]'::jsonb) ?| ARRAY['title', 'price', 'currency', 'image_url'])
                ORDER BY p.updated_at DESC
                LIMIT 500
            """)
            product_ids = [row["id"] for row in cur.fetchall()]
        print(f"[catalog] productos listos para puntuar: {len(product_ids)}")

        for product_id in set(product_ids):
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT c.name AS category, p.currency
                    FROM products p
                    LEFT JOIN categories c ON c.id = p.category_id
                    WHERE p.id = %s
                """, (product_id,))
                row = cur.fetchone()
            if not row:
                continue
            score = score_product(conn, product_id, averages.get((row["category"], row["currency"]), 0))
            print(f"Producto {product_id} -> opportunity_score = {score}")
            # Las alertas a Telegram se envían filtradas (>=40% OFF + afiliado) tras el harvester
    finally:
        conn.close()


    if creator_configured():
        try:
            result = sync_showcase(limit=200)
            print(f"[tiktok] productos sincronizados: {result.get('synced', 0)}")
        except Exception as exc:
            print(f"[tiktok] error sincronizando Creator: {exc}")
    else:
        print("[tiktok] integración no configurada; se conserva el ciclo principal.")
    print("== Ciclo completo ==")


    _broadcast_top_harvested_deals(limit=5)



def _broadcast_top_harvested_deals(limit: int = 5):
    """Autopublica en Telegram las mejores ofertas nuevas (>=40% OFF) con enlace de afiliado, sin repetir."""
    conn = get_connection()
    sent = 0
    locked = False
    lock_key = 2026121704
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s)", (lock_key,))
            locked = bool(cur.fetchone()[0])
        if not locked:
            print("[telegram-autopost] otro publicador ya está procesando ofertas; se omite este ciclo.")
            return 0
        with conn.cursor() as cur:
            cur.execute("""
                SELECT p.id,
                       p.title,
                       p.current_price,
                       p.currency,
                       p.image_url,
                       COALESCE(p.affiliate_url, pc.product_url, p.product_url) AS final_url,
                       pl.name AS platform,
                       COALESCE((p.source_metadata->>'previous_price')::numeric, 0) AS previous_price,
                       CASE WHEN COALESCE((p.source_metadata->>'previous_price')::numeric, 0) > p.current_price THEN ROUND((1 - p.current_price / NULLIF((p.source_metadata->>'previous_price')::numeric, 0)) * 100, 2) ELSE 0 END AS discount_pct,
                       COALESCE((p.source_metadata->>'estimated_commission_cop')::numeric, 0) AS commission_cop,
                       COALESCE(s.opportunity_score, 0) AS opportunity_score
                FROM published_cards pc
                JOIN products p ON p.id = pc.product_id
                JOIN platforms pl ON pl.id = p.platform_id
                LEFT JOIN product_scores s ON s.product_id = p.id
                WHERE pc.is_published = TRUE
                  AND p.is_active = TRUE
                  AND p.source_metadata->'field_sources'->>'title' IN ('public_product_page', 'user')
                  AND p.source_metadata->'field_sources'->>'price' IN ('public_product_page', 'user')
                  AND p.source_metadata->'field_sources'->>'currency' IN ('public_product_page', 'user')
                  AND p.source_metadata->'field_sources'->>'image_url' IN ('public_product_page', 'user')
                  AND NOT (COALESCE(p.source_metadata->'missing_fields', '[]'::jsonb) ?| ARRAY['title', 'price', 'currency', 'image_url'])
                  AND COALESCE((p.source_metadata->>'previous_price')::numeric, 0) > p.current_price
                  AND (COALESCE((p.source_metadata->>'previous_price')::numeric, 0) - p.current_price) / NULLIF(COALESCE((p.source_metadata->>'previous_price')::numeric, 0), 0) * 100 >= 40
                  AND (p.source_metadata->>'telegram_notified_at') IS NULL
                ORDER BY commission_cop DESC, discount_pct DESC, pc.updated_at DESC
                LIMIT %s
            """, (limit,))
            deals = cur.fetchall()

            for deal in deals:
                try:
                    delivered = send_telegram_alert({
                        "title": deal["title"],
                        "price": deal["current_price"],
                        "previous_price": deal["previous_price"],
                        "discount_pct": round(float(deal["discount_pct"]), 0),
                        "currency": deal.get("currency") or "COP",
                        "image_url": deal["image_url"],
                        "url": build_url(deal["title"], deal["final_url"]),
                        "score": round(float(deal["opportunity_score"]), 1),
                        "platform": deal["platform"],
                    })
                    if not delivered:
                        continue
                    cur.execute("""
                        UPDATE products
                        SET source_metadata = COALESCE(source_metadata, '{}'::jsonb) ||
                            jsonb_build_object('telegram_notified_at', NOW()::text)
                        WHERE id = %s
                    """, (deal["id"],))
                    conn.commit()
                    sent += 1
                    time.sleep(1.5)
                except Exception as exc:
                    print(f"[telegram-autopost] error enviando producto {deal['id']}: {type(exc).__name__}: {exc}")
        print(f"[telegram-autopost] ofertas nuevas (>=40% OFF) publicadas en Telegram: {sent}")
    finally:
        if locked:
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_unlock(%s)", (lock_key,))
                conn.commit()
            except Exception as exc:
                print(f"[telegram-autopost] error liberando bloqueo: {type(exc).__name__}")
        conn.close()
