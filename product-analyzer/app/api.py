"""
Central Product Analyzer REST API.
"""

import asyncio
import logging
import os
import re
import secrets
import time
import unicodedata
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Optional
from urllib.parse import urlsplit

import requests
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from psycopg2.extras import Json
from pydantic import BaseModel, Field

from admin_auth import (
    authenticate_admin,
    clear_admin_cookie,
    require_admin,
    set_admin_cookie,
)
from analysis import score_product
from db import get_connection, upsert_product
from init_db import init_database
from notifications import _config as _config_telegram, send_telegram_alert
from pricing import publish_catalog_product
from product_sources import enrich_product
from publications import ensure_draft_storage, router as publication_router
from storefront_sections import (
    PUBLIC_CARD_QUALITY_FILTER,
    ensure_storefront_section_storage,
    router as storefront_sections_router,
)
from telegram_alert import _allowed_chat, _handle as handle_telegram_update
from url_import import import_url

API_VERSION = "1.3.0"
logger = logging.getLogger("central_api")

ALLOWED_IMPORT_CATEGORIES = {
    "ropa",
    "calzado",
    "accesorios",
    "tecnologia",
    "hogar",
    "moda",
    "deportes",
    "belleza",
    "bienestar",
    "juguetes",
    "oficina",
    "motos",
    "ferreteria",
    "otros",
}


def _is_valid_raster_image_url(url: str | None) -> bool:
    u = (url or "").strip().lower()
    parsed = urlsplit(u)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    if ".svg" in u or "01rrzvokd5l" in u or "enlace-de-la-imagen.jpg" in u or "placeholder" in u:
        return False
    return True


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    init_database()
    ensure_draft_storage()
    ensure_storefront_section_storage()
    yield


app = FastAPI(
    title="Central Product Analyzer API",
    description="Ingesta, análisis, comparación y monetización de productos reales.",
    version=API_VERSION,
    lifespan=lifespan,
)

app.include_router(publication_router, prefix="/api/v1")
app.include_router(storefront_sections_router, prefix="/api/v1")


@app.middleware("http")
async def add_security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


@app.middleware("http")
async def normalize_legacy_api_prefix(request, call_next):
    path = request.scope.get("path", "")
    if path.startswith("/api/v1/v1/"):
        request.scope["path"] = "/api/v1/" + path[len("/api/v1/v1/"):]
    elif path == "/api/v1/v1":
        request.scope["path"] = "/api/v1"
    return await call_next(request)


default_origins = ",".join(
    [
        "http://localhost:3000",
        "http://localhost:8000",
        "https://central-7ykr.vercel.app",
        "https://central-five-pied.vercel.app",
        "https://central-jorgedevop27-9650.vercel.app",
        "https://central-git-main-jorgedevop27-9650.vercel.app",
    ]
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in os.getenv("ALLOWED_ORIGINS", default_origins).split(",")
        if origin.strip()
    ],
    allow_methods=["*"],
    allow_headers=["*"],
)

core_router = APIRouter(tags=["core"])


class AdminLoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


@core_router.post("/auth/login")
def admin_login(payload: AdminLoginRequest, response: Response):
    email = authenticate_admin(payload.email)
    set_admin_cookie(response, email)
    return {"authenticated": True}


@core_router.get("/auth/session")
def admin_session(email: str = Depends(require_admin)):
    return {"authenticated": True, "email": email}


@core_router.post("/auth/logout")
def admin_logout(response: Response):
    clear_admin_cookie(response)
    return {"authenticated": False}


@core_router.get("/health")
@core_router.get("/healthz")
def health():
    try:
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
            return {"status": "ok", "database": "ok", "version": API_VERSION}
        finally:
            conn.close()
    except Exception:
        raise HTTPException(
            status_code=503,
            detail={"status": "degraded", "database": "error"},
        )


def _publish_external_product(conn, product_id, product, platform_label):
    price = product.get("price")
    currency = product.get("currency") or "COP"
    price_display = f"{price:,.2f} {currency}" if price is not None else "Consultar"
    image_url = product.get("image_url") if _is_valid_raster_image_url(product.get("image_url")) else None
    product_url = product.get("product_url") or None
    score = product.get("_score")
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO published_cards (
                product_id, title, subtitle, price_display, image_url, product_url,
                sale_price, cost_price, profit_amount, profit_margin_pct,
                opportunity_score, footer, accent, is_published, published_at, updated_at
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,0,0,%s,%s,%s,TRUE,NOW(),NOW())
            ON CONFLICT (product_id) DO UPDATE SET
                title=EXCLUDED.title, subtitle=EXCLUDED.subtitle,
                price_display=EXCLUDED.price_display, image_url=EXCLUDED.image_url,
                product_url=EXCLUDED.product_url, sale_price=EXCLUDED.sale_price,
                cost_price=EXCLUDED.cost_price, opportunity_score=EXCLUDED.opportunity_score,
                is_published=TRUE, published_at=NOW(), updated_at=NOW()
            """,
            (
                product_id,
                product["title"],
                f"{platform_label} · producto original",
                price_display,
                image_url,
                product_url,
                price,
                price,
                score or 0,
                f"Oferta {platform_label}",
                "#b6f23a",
            ),
        )


@core_router.post("/store/sync", dependencies=[Depends(require_admin)])
def sync_store_catalog():
    raise HTTPException(
        status_code=410,
        detail="La ingesta automática está desactivada. Usa la importación por URL de Amazon o AliExpress.",
    )


@core_router.post("/amazon/sync", dependencies=[Depends(require_admin)])
def sync_amazon_store(limit: int = Query(20, ge=1, le=20)):
    raise HTTPException(
        status_code=410,
        detail="La búsqueda automática de Amazon está desactivada. Usa la importación por URL.",
    )


@core_router.get("/telegram/status")
def telegram_status():
    token, chat_id = _config_telegram()
    if not token:
        return {
            "configured": False,
            "connected": False,
            "chat_configured": bool(chat_id),
            "username": None,
        }
    try:
        r = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=10)
        payload = r.json()
        if r.ok and isinstance(payload, dict) and payload.get("ok") is True:
            data = payload.get("result") or {}
            if not isinstance(data, dict):
                data = {}
            return {
                "configured": bool(chat_id),
                "connected": True,
                "chat_configured": bool(chat_id),
                "username": data.get("username"),
            }
        return {
            "configured": bool(chat_id),
            "connected": False,
            "chat_configured": bool(chat_id),
            "username": None,
        }
    except (requests.RequestException, ValueError) as exc:
        print(f"[telegram] status check error: {type(exc).__name__}: {exc}")
        return {
            "configured": bool(chat_id),
            "connected": False,
            "chat_configured": bool(chat_id),
            "username": None,
        }


def _claim_telegram_update(update_id: int) -> bool:
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO telegram_webhook_updates (update_id)
                VALUES (%s)
                ON CONFLICT (update_id) DO UPDATE SET
                    status = 'PROCESSING',
                    attempts = telegram_webhook_updates.attempts + 1,
                    received_at = NOW(),
                    last_error = NULL
                WHERE telegram_webhook_updates.status = 'FAILED'
                   OR (
                       telegram_webhook_updates.status = 'PROCESSING'
                       AND telegram_webhook_updates.received_at < NOW() - INTERVAL '5 minutes'
                   )
                RETURNING update_id
                """,
                (update_id,),
            )
            claimed = cur.fetchone()
        conn.commit()
        return bool(claimed)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _finish_telegram_update(update_id: int, error: str | None = None) -> None:
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            if error:
                cur.execute(
                    """
                    UPDATE telegram_webhook_updates
                    SET status = 'FAILED', last_error = %s, processed_at = NULL
                    WHERE update_id = %s
                    """,
                    (error[:120], update_id),
                )
            else:
                cur.execute(
                    """
                    UPDATE telegram_webhook_updates
                    SET status = 'DONE', last_error = NULL, processed_at = NOW()
                    WHERE update_id = %s
                    """,
                    (update_id,),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@core_router.post("/telegram/webhook")
async def telegram_webhook(request: Request):
    secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
    if not secret:
        raise HTTPException(status_code=503, detail="Webhook secreto no configurado")

    supplied_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not supplied_secret or not secrets.compare_digest(
        supplied_secret.encode("utf-8"), secret.encode("utf-8")
    ):
        print(
            f"[telegram-webhook] 403 secret_len={len(secret)} supplied_len={len(supplied_secret)}"
        )
        raise HTTPException(status_code=403, detail="Webhook no autorizado")

    update = await request.json()
    if not isinstance(update, dict):
        raise HTTPException(status_code=400, detail="Actualización inválida")

    update_id = update.get("update_id")
    if not isinstance(update_id, int):
        raise HTTPException(status_code=400, detail="Identificador de actualización inválido")

    message = update.get("message")
    if not isinstance(message, dict):
        return {"status": "ignored"}

    chat = message.get("chat")
    text = message.get("text")
    if not isinstance(chat, dict) or not isinstance(text, str):
        return {"status": "ignored"}

    chat_id = chat.get("id")
    if chat_id is None:
        return {"status": "ignored"}

    token, configured_chat = _config_telegram()
    if not token or not configured_chat:
        raise HTTPException(status_code=503, detail="Bot o chat autorizado no configurado")
    allowed = _allowed_chat(chat_id)
    print(
        f"[telegram-webhook] chat_id={chat_id!r} allowed={allowed} "
        f"configured_len={len(str(configured_chat).strip())}"
    )
    if not allowed:
        return {"status": "ignored"}

    claimed = await asyncio.to_thread(_claim_telegram_update, update_id)
    if not claimed:
        return {"status": "duplicate"}

    try:
        handled = await asyncio.to_thread(handle_telegram_update, token, str(chat_id), text)
    except Exception as exc:
        await asyncio.to_thread(_finish_telegram_update, update_id, type(exc).__name__)
        raise HTTPException(status_code=500, detail="No se pudo procesar la actualización de Telegram")
    if handled is False:
        await asyncio.to_thread(_finish_telegram_update, update_id, "telegram_send_failed")
        raise HTTPException(status_code=502, detail="Telegram no confirmó el envío de la respuesta")
    await asyncio.to_thread(_finish_telegram_update, update_id)
    return {"status": "ok"}


@core_router.get("/pipeline/cron")
def pipeline_cron(authorization: str = Header(default="", alias="Authorization")):
    expected = (os.getenv("CRON_SECRET") or "").strip()
    supplied = authorization.removeprefix("Bearer ").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="CRON_SECRET no está configurado")
    if not supplied or not secrets.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Cron no autorizado")
    from job_runner import run_job
    return run_job("pipeline", include_result=True)

@core_router.get("/radar/cron")
def radar_cron(authorization: str = Header(default="", alias="Authorization")):
    expected = (os.getenv("CRON_SECRET") or "").strip()
    supplied = authorization.removeprefix("Bearer ").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="CRON_SECRET no está configurado")
    if not supplied or not secrets.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Cron no autorizado")
    from marketplace_ingestion import notify_pending_telegram_products, run_marketplace_ingestion
    try:
        results = run_marketplace_ingestion(target_per_platform=50)
        telegram = notify_pending_telegram_products()
        return {"status": "ok", "results": results, "telegram": telegram}
    except Exception as exc:
        logger.exception("Central Radar scheduled discovery failed")
        raise HTTPException(status_code=503, detail=f"Radar discovery failed: {type(exc).__name__}") from exc


@core_router.post("/catalog/sync", dependencies=[Depends(require_admin)])
def sync_catalog():
    from job_runner import run_job

    return run_job("pipeline", include_result=True)


@core_router.post("/admin/inject", dependencies=[Depends(require_admin)])
def admin_inject():
    raise HTTPException(
        status_code=410,
        detail="La búsqueda por APIs de marketplaces fue retirada. Usa la importación y el enriquecimiento URL-first.",
    )


@core_router.get("/pipeline/metrics", dependencies=[Depends(require_admin)])
def pipeline_metrics():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT pl.name AS platform,
                       COUNT(p.id) FILTER (WHERE p.is_active = TRUE) AS product_count,
                       COUNT(p.id) FILTER (WHERE p.product_url IS NOT NULL AND p.product_url <> '') AS with_url,
                       COUNT(p.id) FILTER (WHERE p.source_metadata->>'catalog_status' = 'stale'
                           OR (p.catalog_expires_at IS NOT NULL AND p.catalog_expires_at <= NOW())) AS stale,
                       MAX(p.updated_at) FILTER (WHERE p.is_active = TRUE) AS last_update
                FROM platforms pl
                LEFT JOIN products p ON p.platform_id = pl.id
                WHERE LOWER(pl.name) IN ('amazon', 'aliexpress')
                GROUP BY pl.name
                ORDER BY pl.name
                """
            )
            rows = cur.fetchall()
            return {
                "latest": None,
                "observed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "platforms": rows,
            }
    finally:
        conn.close()


@core_router.get("/intelligence/overview", dependencies=[Depends(require_admin)])
def intelligence_overview():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    COUNT(*) AS active_products,
                    SUM(CASE WHEN COALESCE(sales_estimate, 0) > 0 THEN 1 ELSE 0 END) AS products_with_demand,
                    SUM(CASE WHEN COALESCE(s.opportunity_score, 0) >= 70 THEN 1 ELSE 0 END) AS high_opportunity,
                    AVG(COALESCE(s.opportunity_score, 0)) AS avg_opportunity,
                    SUM(CASE WHEN catalog_expires_at <= NOW() + INTERVAL '24 hours' THEN 1 ELSE 0 END) AS expiring_24h
                FROM products p
                JOIN platforms pl ON pl.id = p.platform_id
                LEFT JOIN product_scores s ON s.product_id = p.id
                WHERE p.is_active = TRUE AND LOWER(pl.name) IN ('amazon', 'aliexpress')
                """
            )
            cat_row = cur.fetchone() or {}

            cur.execute(
                """
                SELECT COUNT(*) AS clicks,
                       COUNT(*) FILTER (WHERE converted = TRUE) AS conversions,
                       COALESCE(SUM(commission_earned) FILTER (WHERE converted = TRUE), 0) AS confirmed_commission
                FROM affiliate_clicks
                """
            )
            affiliate_row = cur.fetchone() or {}

            cur.execute(
                """
                SELECT p.id, p.title, pl.name AS platform, p.current_price, p.currency,
                       COALESCE(s.opportunity_score, 0) AS opportunity_score,
                       (SELECT COUNT(*) FROM affiliate_clicks ac WHERE ac.product_id=p.id) AS clicks,
                       (SELECT COUNT(*) FROM affiliate_clicks ac WHERE ac.product_id=p.id AND ac.converted=TRUE) AS conversions
                FROM products p
                JOIN platforms pl ON pl.id = p.platform_id
                LEFT JOIN product_scores s ON s.product_id = p.id
                WHERE p.is_active = TRUE AND LOWER(pl.name) IN ('amazon', 'aliexpress')
                ORDER BY opportunity_score DESC, p.updated_at DESC
                LIMIT 5
                """
            )
            top_products = cur.fetchall()
            cur.execute(
                """
                SELECT pl.name AS platform,
                       COUNT(p.id) AS products,
                       AVG(COALESCE(s.opportunity_score, 0)) AS avg_score,
                       SUM(CASE WHEN COALESCE(p.sales_estimate, 0) > 0 THEN 1 ELSE 0 END) AS demand
                FROM platforms pl
                LEFT JOIN products p ON p.platform_id = pl.id AND p.is_active = TRUE
                LEFT JOIN product_scores s ON s.product_id = p.id
                WHERE LOWER(pl.name) IN ('amazon', 'aliexpress')
                GROUP BY pl.name
                ORDER BY products DESC
                """
            )
            sources = cur.fetchall()

            return {
                "catalog": {
                    "active_products": int(cat_row.get("active_products") or 0),
                    "products_with_demand": int(cat_row.get("products_with_demand") or 0),
                    "high_opportunity": int(cat_row.get("high_opportunity") or 0),
                    "avg_opportunity": float(cat_row.get("avg_opportunity") or 0),
                    "expiring_24h": int(cat_row.get("expiring_24h") or 0),
                },
                "affiliate": {
                    "clicks": int(affiliate_row.get("clicks") or 0),
                    "conversions": int(affiliate_row.get("conversions") or 0),
                    "confirmed_commission": float(affiliate_row.get("confirmed_commission") or 0),
                },
                "top_products": top_products,
                "sources": sources,
            }
    finally:
        conn.close()


@core_router.get("/pipeline/summary", dependencies=[Depends(require_admin)])
def pipeline_summary():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT pl.name AS platform, COUNT(p.id) AS product_count,
                       MAX(p.updated_at) AS last_update
                FROM platforms pl
                LEFT JOIN products p
                  ON p.platform_id = pl.id AND p.is_active = TRUE
                WHERE LOWER(pl.name) IN ('amazon', 'aliexpress')
                GROUP BY pl.name
                ORDER BY pl.name
                """
            )
            return cur.fetchall()
    finally:
        conn.close()


@core_router.get("/products", dependencies=[Depends(require_admin)])
def list_products(
    category: Optional[str] = Query(None),
    platform: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            query = """
                SELECT p.id,
                       pc.id AS publication_id,
                       COALESCE(pc.is_published, FALSE) AS is_published,
                       COALESCE(pc.sort_order, 0) AS sort_order,
                       CASE WHEN p.source_metadata->'field_sources'->>'title' IN ('public_product_page', 'user')
                                  AND NOT (COALESCE(p.source_metadata->'missing_fields', '[]'::jsonb) ? 'title')
                                  AND LOWER(COALESCE(p.title, '')) NOT LIKE 'producto amazon %%'
                                  AND LOWER(COALESCE(p.title, '')) NOT LIKE 'producto aliexpress %%'
                                  AND LOWER(COALESCE(p.title, '')) NOT LIKE 'producto url-%%'
                                  AND LOWER(COALESCE(p.title, '')) NOT LIKE '%%oferta destacada global%%'
                                  AND LOWER(COALESCE(p.title, '')) NOT LIKE '%%producto verificado con%%'
                                  AND LOWER(COALESCE(p.title, '')) NOT LIKE '%%titulo real del producto%%'
                                  AND LOWER(COALESCE(p.title, '')) NOT LIKE '%%nombre real del producto%%'
                            THEN p.title ELSE NULL END AS title,
                       pl.name AS platform,
                       CASE WHEN p.source_metadata->'field_sources'->>'category' IN ('public_product_page', 'user')
                            THEN c.name ELSE NULL END AS category,
                       CASE WHEN p.source_metadata->'field_sources'->>'price' IN ('public_product_page', 'user') THEN p.current_price ELSE NULL END AS current_price,
                       CASE WHEN p.source_metadata->'field_sources'->>'currency' IN ('public_product_page', 'user') THEN p.currency ELSE NULL END AS currency,
                       CASE WHEN p.source_metadata->'field_sources'->>'rating' IN ('public_product_page', 'user') THEN p.rating ELSE NULL END AS rating,
                       CASE WHEN p.source_metadata->'field_sources'->>'reviews_count' IN ('public_product_page', 'user') THEN p.reviews_count ELSE NULL END AS reviews_count,
                       CASE WHEN p.source_metadata->'field_sources'->>'sales_estimate' IN ('public_product_page', 'user') THEN p.sales_estimate ELSE NULL END AS sales_estimate,
                       CASE WHEN p.source_metadata->'field_sources'->>'image_url' IN ('public_product_page', 'user')
                                  AND COALESCE(p.image_url, '') !~* '(\\.svg($|\\?)|01rrzVoKd5L|placeholder|example\\.com|enlace-de-la-imagen\\.jpg)'
                            THEN p.image_url ELSE NULL END AS image_url,
                       CASE WHEN p.source_metadata->'field_sources'->>'image_url' IN ('public_product_page', 'user')
                                  AND COALESCE(p.image_url, '') !~* '(\\.svg($|\\?)|01rrzVoKd5L|placeholder|example\\.com|enlace-de-la-imagen\\.jpg)'
                            THEN COALESCE(p.image_gallery, '[]'::jsonb) ELSE '[]'::jsonb END AS image_gallery,
                       p.product_url, p.affiliate_url, p.updated_at, p.source_metadata,
                       CASE WHEN p.source_metadata->'field_sources'->>'description' IN ('public_product_page', 'user')
                            THEN p.description ELSE NULL END AS description,
                       CASE WHEN p.source_metadata->'field_sources'->>'previous_price' IN ('public_product_page', 'user') THEN p.previous_price ELSE NULL END AS previous_price,
                       CASE WHEN p.source_metadata->'field_sources'->>'stock' IN ('public_product_page', 'user') THEN p.stock ELSE NULL END AS stock,
                       p.sku, p.catalog_expires_at, p.model_url, p.model_shape,
                       CASE WHEN p.source_metadata->'field_sources'->>'seller' IN ('public_product_page', 'user')
                            THEN seller.name ELSE NULL END AS seller_name,
                       p.source_metadata->>'seller_url' AS seller_url,
                       COALESCE(p.source_metadata->'missing_fields', '[]'::jsonb) AS missing_fields,
                       p.source_metadata->'field_sources' AS field_sources,
                       COALESCE(p.source_metadata->>'catalog_status', 'current') AS catalog_status,
                       CASE
                           WHEN COALESCE(p.source_metadata->>'catalog_status', 'current') = 'current'
                            AND NOT (COALESCE(p.source_metadata->'missing_fields', '[]'::jsonb) ?| ARRAY['title', 'price', 'currency', 'image_url', 'category'])
                           THEN 'verified' ELSE 'incomplete'
                       END AS data_quality,
                       s.opportunity_score
                FROM products p
                JOIN platforms pl ON pl.id = p.platform_id
                LEFT JOIN categories c ON c.id = p.category_id
                LEFT JOIN sellers seller ON seller.id = p.seller_id
                LEFT JOIN product_scores s ON s.product_id = p.id
                LEFT JOIN published_cards pc ON pc.product_id = p.id
                WHERE p.is_active = TRUE AND LOWER(pl.name) IN ('amazon', 'aliexpress')
            """
            params = []
            if category:
                query += " AND c.name = %s"
                params.append(category)
            if platform:
                query += " AND pl.name = %s"
                params.append(platform)
            query += (
                " ORDER BY COALESCE((p.source_metadata->>'estimated_commission_cop')::numeric, 0) DESC,"
                " COALESCE((p.source_metadata->>'discount_pct')::numeric, 0) DESC, p.updated_at DESC"
                " LIMIT %s OFFSET %s"
            )
            params.extend((limit, offset))
            cur.execute(query, params)
            return cur.fetchall()
    finally:
        conn.close()


def _seo_slug(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:90] or "producto"


@core_router.get("/publications/product/{product_id}")
def public_product(product_id: int):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT pc.id AS publication_id, pc.product_id, pc.title, pc.subtitle, pc.price_display,
                       pc.sale_price, pc.opportunity_score, pc.footer,
                       CASE WHEN p.source_metadata->'field_sources'->>'description' IN ('public_product_page', 'user') THEN p.description ELSE NULL END AS description,
                       pc.sale_price AS current_price,
                       CASE WHEN p.source_metadata->'field_sources'->>'previous_price' IN ('public_product_page', 'user') THEN p.previous_price ELSE NULL END AS previous_price,
                       CASE WHEN p.source_metadata->'field_sources'->>'previous_price' IN ('public_product_page', 'user') THEN p.previous_price ELSE NULL END AS original_price,
                       CASE WHEN p.source_metadata->'field_sources'->>'previous_price' IN ('public_product_page', 'user') AND p.previous_price>0 AND pc.sale_price>0 THEN ROUND((p.previous_price-pc.sale_price)/p.previous_price*100,2) ELSE NULL END AS discount_pct,
                       p.currency,
                       CASE WHEN NULLIF(pc.image_url, '') IS NOT NULL
                                 AND pc.image_url !~* '(\\.svg($|\\?)|01rrzVoKd5L|placeholder|example\\.com)'
                            THEN pc.image_url
                            WHEN p.source_metadata->'field_sources'->>'image_url' IN ('public_product_page', 'user')
                                 AND COALESCE(p.image_url, '') !~* '(\\.svg($|\\?)|01rrzVoKd5L|placeholder|example\\.com)'
                            THEN p.image_url ELSE NULL END AS image_url,
                       CASE WHEN p.source_metadata->'field_sources'->>'image_url' IN ('public_product_page', 'user')
                            THEN COALESCE(p.image_gallery, '[]'::jsonb) ELSE '[]'::jsonb END AS image_gallery,
                       COALESCE(NULLIF(pc.product_url, ''), NULLIF(p.product_url, '')) AS product_url,
                       p.affiliate_url, p.sku, p.external_id,
                       p.source_metadata->>'detected_brand' AS detected_brand,
                       COALESCE(p.source_metadata->'detected_specs', '[]'::jsonb) AS detected_specs,
                       CASE WHEN p.source_metadata->'field_sources'->>'stock' IN ('public_product_page', 'user') THEN p.stock ELSE NULL END AS stock,
                       pl.name AS platform,
                       CASE WHEN p.source_metadata->'field_sources'->>'category' IN ('public_product_page', 'user') THEN c.name ELSE NULL END AS category,
                       CASE WHEN p.source_metadata->'field_sources'->>'rating' IN ('public_product_page', 'user') THEN p.rating ELSE NULL END AS rating,
                       CASE WHEN p.source_metadata->'field_sources'->>'reviews_count' IN ('public_product_page', 'user') THEN p.reviews_count ELSE NULL END AS reviews_count,
                       p.updated_at,
                       CASE WHEN p.source_metadata->'field_sources'->>'seller' IN ('public_product_page', 'user') THEN seller.name ELSE NULL END AS seller_name,
                       p.source_metadata->>'seller_url' AS seller_url
                FROM published_cards pc
                JOIN products p ON p.id=pc.product_id
                JOIN platforms pl ON pl.id=p.platform_id
                LEFT JOIN categories c ON c.id=p.category_id
                LEFT JOIN sellers seller ON seller.id=p.seller_id
                WHERE pc.product_id=%s AND pc.is_published=TRUE AND p.is_active=TRUE
                  {PUBLIC_CARD_QUALITY_FILTER}
                  AND NOT (COALESCE(p.source_metadata->'missing_fields', '[]'::jsonb) ?| ARRAY['title', 'price', 'currency', 'image_url', 'category'])
                """,
                (product_id,),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(404, "Producto publicado no encontrado")
    row["slug"] = _seo_slug(row["title"]) + f"-{row['product_id']}"
    base = os.getenv("PUBLIC_STORE_URL", "https://central-7ykr.vercel.app").rstrip("/")
    row["canonical_url"] = base + "/producto/" + row["slug"]
    return row


@core_router.post("/affiliate/click")
def affiliate_click(payload: dict):
    product_id = int(payload.get("product_id") or 0)
    if product_id <= 0:
        raise HTTPException(400, "product_id es obligatorio")
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT p.product_url, p.affiliate_url, pc.product_url AS card_url,
                       pl.name AS platform,
                       CASE
                            WHEN p.source_metadata->'field_sources'->>'estimated_commission_cop' IN ('affiliate_program', 'user')
                             AND COALESCE(p.source_metadata->>'estimated_commission_cop', '') ~ '^[0-9]+([.][0-9]+)?
                FROM products p
                JOIN platforms pl ON pl.id = p.platform_id
                JOIN published_cards pc ON pc.product_id = p.id AND pc.is_published = TRUE
                WHERE p.id = %s AND p.is_active = TRUE {PUBLIC_CARD_QUALITY_FILTER}
                """,
                (product_id,),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(404, "Producto no encontrado")

            from affiliate_links import build_affiliate_url

            raw_url = (row["affiliate_url"] or row["card_url"] or row["product_url"] or "").strip()
            target_url = build_affiliate_url(raw_url, str(row["platform"] or ""))
            if not target_url:
                raise HTTPException(400, "El producto no tiene una URL de compra válida")

            cur.execute(
                "INSERT INTO affiliate_clicks(product_id, platform, target_url) VALUES(%s, %s, %s) RETURNING id",
                (product_id, row["platform"], target_url),
            )
            click = cur.fetchone()
            conn.commit()
            return {
                "click_id": click["id"],
                "product_id": product_id,
                "platform": row["platform"],
                "url": target_url,
                "estimated_commission_cop": float(row["est_comm"] or 0),
                "tracking": True,
            }
    finally:
        conn.close()


class AffiliateConversionPayload(BaseModel):
    commission_earned: float = Field(ge=0)


@core_router.get("/affiliate/clicks", dependencies=[Depends(require_admin)])
def list_affiliate_clicks(limit: int = Query(100, ge=1, le=500)):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT ac.id, ac.product_id, ac.platform, ac.target_url, ac.clicked_at, ac.converted,
                       ac.commission_earned, p.title
                FROM affiliate_clicks ac
                LEFT JOIN products p ON p.id = ac.product_id
                ORDER BY ac.clicked_at DESC, ac.id DESC
                LIMIT %s
                """,
                (limit,),
            )
            return cur.fetchall()
    finally:
        conn.close()


@core_router.get("/affiliate/earnings", dependencies=[Depends(require_admin)])
def affiliate_earnings():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*) AS clicks,
                       COUNT(*) FILTER (WHERE converted = TRUE) AS conversions,
                       COALESCE(SUM(commission_earned) FILTER (WHERE converted = TRUE AND commission_earned IS NOT NULL), 0) AS confirmed_commission_cop
                FROM affiliate_clicks
                """
            )
            affiliate = cur.fetchone() or {}
            cur.execute(
                """
                SELECT
                    COALESCE(SUM(
                        CASE
                            WHEN p.source_metadata->'field_sources'->>'estimated_commission_cop' IN ('affiliate_program', 'user')
                             AND COALESCE(p.source_metadata->>'estimated_commission_cop', '') ~ '^[0-9]+([.][0-9]+)?$'
                            THEN CASE WHEN (p.source_metadata->>'estimated_commission_cop')::numeric > 0 THEN 1 ELSE 0 END
                            ELSE 0
                        END
                    ), 0) AS products_with_verified_estimate,
                    COALESCE(SUM(
                        CASE
                            WHEN p.source_metadata->'field_sources'->>'estimated_commission_cop' IN ('affiliate_program', 'user')
                             AND COALESCE(p.source_metadata->>'estimated_commission_cop', '') ~ '^[0-9]+([.][0-9]+)?$'
                            THEN (p.source_metadata->>'estimated_commission_cop')::numeric
                            ELSE 0
                        END
                    ), 0) AS potential_estimated_commission_cop
                FROM products p
                WHERE p.is_active = TRUE
                  AND COALESCE(p.source_metadata->>'catalog_status', 'current') <> 'stale'
                """
            )
            estimates = cur.fetchone() or {}
        return {
            "clicks": int(affiliate.get("clicks") or 0),
            "conversions": int(affiliate.get("conversions") or 0),
            "confirmed_commission_cop": float(affiliate.get("confirmed_commission_cop") or 0),
            "products_with_verified_estimate": int(estimates.get("products_with_verified_estimate") or 0),
            "potential_estimated_commission_cop": float(estimates.get("potential_estimated_commission_cop") or 0),
            "currency": "COP",
            "estimate_is_revenue": False,
        }
    finally:
        conn.close()


@core_router.patch("/affiliate/clicks/{click_id}/conversion", dependencies=[Depends(require_admin)])
def confirm_affiliate_conversion(click_id: int, payload: AffiliateConversionPayload):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE affiliate_clicks
                SET converted = TRUE, commission_earned = %s
                WHERE id = %s RETURNING id
                """,
                (payload.commission_earned, click_id),
            )
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="Clic de afiliación no encontrado")
        conn.commit()
        return {"id": click_id, "status": "confirmed"}
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@core_router.get("/public/robots.txt")
def public_robots():
    base = os.getenv("PUBLIC_STORE_URL", "https://central-7ykr.vercel.app").rstrip("/")
    return Response(
        f"User-agent: *\nAllow: /\nDisallow: /admin\nDisallow: /api/\nSitemap: {base}/sitemap.xml\n",
        media_type="text/plain",
    )


@core_router.get("/public/sitemap.xml")
def public_sitemap():
    base = os.getenv("PUBLIC_STORE_URL", "https://central-7ykr.vercel.app").rstrip("/")
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"""SELECT pc.product_id,pc.title
                FROM published_cards pc
                JOIN products p ON p.id=pc.product_id
                WHERE pc.is_published=TRUE AND p.is_active=TRUE
                {PUBLIC_CARD_QUALITY_FILTER}
                AND NOT (COALESCE(p.source_metadata->'missing_fields', '[]'::jsonb) ?| ARRAY['title', 'price', 'currency', 'image_url', 'category'])""")
            cur.execute(
                f"SELECT pc.product_id, pc.title FROM published_cards pc JOIN products p ON p.id=pc.product_id "
                f"WHERE pc.is_published=TRUE AND p.is_active=TRUE {PUBLIC_CARD_QUALITY_FILTER} "
                "AND NOT (COALESCE(p.source_metadata->'missing_fields', '[]'::jsonb) ?| ARRAY['title', 'price', 'currency', 'image_url', 'category'])"
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    urls = [base + "/", base + "/tienda"] + [
        base + "/producto/" + _seo_slug(r["title"]) + f"-{r['product_id']}" for r in rows
    ]
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join("<url><loc>" + u + "</loc></url>" for u in urls)
        + "</urlset>"
    )
    return Response(xml, media_type="application/xml")


class ProductImport(BaseModel):
    url: str = Field(min_length=10, max_length=2000)
    category: Optional[str] = Field(default=None, min_length=2, max_length=100)
    external_id: Optional[str] = Field(default=None, max_length=150)
    title: Optional[str] = Field(default=None, max_length=500)
    description: Optional[str] = Field(default=None, max_length=5000)
    price: Optional[float] = Field(default=None, gt=0)
    previous_price: Optional[float] = Field(default=None, gt=0)
    currency: Optional[str] = Field(default=None, min_length=3, max_length=10)
    image_url: Optional[str] = Field(default=None, max_length=2000)
    gallery_urls: list[str] = Field(default_factory=list, max_length=10)
    rating: Optional[float] = Field(default=None, ge=0, le=5)
    reviews_count: int = Field(default=0, ge=0)
    sales_estimate: Optional[int] = Field(default=None, ge=0)


class ProductImportBatch(BaseModel):
    products: list[ProductImport]


@core_router.post("/products/import-url", dependencies=[Depends(require_admin)])
def import_product_from_url(payload: ProductImport):
    category = (payload.category or "").strip().lower() or None
    if category and category not in ALLOWED_IMPORT_CATEGORIES:
        raise HTTPException(status_code=400, detail="Categoría no permitida.")
    if (
        payload.previous_price is not None
        and payload.price is not None
        and payload.previous_price < payload.price
    ):
        raise HTTPException(
            status_code=400,
            detail="El precio anterior debe ser igual o superior al precio actual.",
        )
    if payload.image_url and not _is_valid_raster_image_url(payload.image_url):
        raise HTTPException(
            status_code=400,
            detail="La imagen principal debe ser una URL raster válida (sin SVG ni placeholder).",
        )
    for image in payload.gallery_urls:
        if not _is_valid_raster_image_url(image):
            raise HTTPException(
                status_code=400,
                detail="Todas las imágenes de galería deben ser URLs raster válidas.",
            )
    try:
        product = import_url(
            payload.url,
            category,
            title=payload.title,
            price=payload.price,
            currency=payload.currency,
            image_url=payload.image_url,
            external_id=payload.external_id,
        )
        merged = {
            "description": payload.description
            if payload.description is not None
            else product.get("description"),
            "previous_price": payload.previous_price
            if payload.previous_price is not None
            else product.get("previous_price"),
            "rating": payload.rating if payload.rating is not None else product.get("rating"),
            "reviews_count": payload.reviews_count
            if payload.reviews_count
            else (product.get("reviews_count") or 0),
            "sales_estimate": payload.sales_estimate
            if payload.sales_estimate is not None
            else product.get("sales_estimate"),
            "gallery_urls": list(
                dict.fromkeys((product.get("gallery_urls") or []) + payload.gallery_urls)
            )[:10],
        }
        product.update(merged)
        metadata = dict(product.get("source_metadata") or {})
        manual_fields = set(metadata.get("manual_fields") or [])
        field_sources = dict(metadata.get("field_sources") or {})
        for field, value in (
            ("description", payload.description),
            ("previous_price", payload.previous_price),
            ("rating", payload.rating),
            ("reviews_count", payload.reviews_count if payload.reviews_count else None),
            ("sales_estimate", payload.sales_estimate),
            ("image_url", payload.image_url),
        ):
            if value is not None:
                manual_fields.add(field)
                field_sources[field] = "user"
        if not product.get("image_url") and product.get("gallery_urls"):
            product["image_url"] = product["gallery_urls"][0]
            if product["image_url"] in payload.gallery_urls:
                manual_fields.add("image_url")
                field_sources["image_url"] = "user"
        metadata["manual_fields"] = sorted(manual_fields)
        metadata["field_sources"] = field_sources
        product["source_metadata"] = metadata
        product = enrich_product(product)
        category = category or product.get("category") or "otros"
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        raise HTTPException(status_code=502, detail="No fue posible procesar la URL")

    conn = get_connection()
    try:
        product_id = upsert_product(conn, product["platform"], category, product)
        score = None
        effective_currency = (product.get("currency") or payload.currency or "COP").upper()
        if product.get("price") is not None and category and product.get("image_url") and product.get("title"):
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT AVG(p.current_price) AS avg_price
                    FROM products p
                    JOIN categories c ON c.id = p.category_id
                    WHERE p.is_active = TRUE AND c.name = %s
                      AND p.currency = %s AND p.current_price IS NOT NULL
                    """,
                    (category, effective_currency),
                )
                row = cur.fetchone() or {}
                average = row.get("avg_price")
            score = score_product(conn, product_id, float(average or product["price"]))
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.id, p.title, p.description, pl.name AS platform, c.name AS category,
                       p.current_price, p.previous_price, p.currency, p.image_url, p.image_gallery,
                       p.rating, p.reviews_count, p.sales_estimate, p.product_url, p.affiliate_url,
                       p.source_metadata, p.updated_at, p.catalog_expires_at, p.model_url, p.model_shape
                FROM products p
                JOIN platforms pl ON pl.id = p.platform_id
                LEFT JOIN categories c ON c.id = p.category_id
                WHERE p.id = %s
                """,
                (product_id,),
            )
            saved = cur.fetchone()
        customer_offer = publish_catalog_product(conn, product_id, dict(saved), score)
        return {"product": saved, "opportunity_score": score, "customer_offer": customer_offer}
    finally:
        conn.close()


@core_router.post("/products/import-cli")
def import_product_from_cli(
    payload: ProductImport,
    x_central_ingest_key: str = Header(default="", alias="X-Central-Ingest-Key"),
):
    expected_key = (os.getenv("CENTRAL_INGEST_API_KEY") or "").strip()
    if not expected_key:
        raise HTTPException(status_code=503, detail="La importación CLI no está configurada.")
    if not x_central_ingest_key or not secrets.compare_digest(
        x_central_ingest_key, expected_key
    ):
        raise HTTPException(status_code=401, detail="Credencial de ingesta inválida.")

    result = import_product_from_url(payload)
    product = result["product"]
    score = result.get("opportunity_score")
    notified = send_telegram_alert(
        {
            "title": product.get("title"),
            "price": product.get("current_price"),
            "url": product.get("affiliate_url") or product.get("product_url"),
            "score": score if score is not None else "pendiente",
            "platform": product.get("platform"),
            "category": product.get("category"),
            "affiliate_link_generated": bool(product.get("affiliate_url")),
        }
    )
    return {
        "product": product,
        "opportunity_score": score,
        "telegram_notified": bool(notified),
        "affiliate_link_generated": bool(product.get("affiliate_url")),
    }


@core_router.post("/products/import-cli/batch")
def import_products_from_cli_batch(
    payload: ProductImportBatch,
    x_central_ingest_key: str = Header(default="", alias="X-Central-Ingest-Key"),
):
    expected_key = (os.getenv("CENTRAL_INGEST_API_KEY") or "").strip()
    if not expected_key:
        raise HTTPException(status_code=503, detail="La importación CLI no está configurada.")
    if not x_central_ingest_key or not secrets.compare_digest(
        x_central_ingest_key, expected_key
    ):
        raise HTTPException(status_code=401, detail="Credencial de ingesta inválida.")
    if not payload.products or len(payload.products) > 100:
        raise HTTPException(status_code=400, detail="El lote debe contener entre 1 y 100 productos.")
    items = []
    for index, item in enumerate(payload.products):
        try:
            result = import_product_from_url(item)
            product = result["product"]
            score = result.get("opportunity_score")
            notified = send_telegram_alert(
                {
                    "title": product.get("title"),
                    "price": product.get("current_price"),
                    "url": product.get("affiliate_url") or product.get("product_url"),
                    "score": score if score is not None else "pendiente",
                    "platform": product.get("platform"),
                    "category": product.get("category"),
                    "affiliate_link_generated": bool(product.get("affiliate_url")),
                    "previous_price": product.get("previous_price"),
                    "currency": product.get("currency"),
                    "image_url": product.get("image_url"),
                }
            )
            items.append(
                {
                    "index": index,
                    "ok": True,
                    "product": product,
                    "opportunity_score": score,
                    "telegram_notified": bool(notified),
                }
            )
        except HTTPException as exc:
            items.append(
                {
                    "index": index,
                    "ok": False,
                    "status_code": exc.status_code,
                    "error": exc.detail,
                }
            )
        except Exception:
            logger.exception("CLI batch item %s failed", index)
            items.append(
                {
                    "index": index,
                    "ok": False,
                    "status_code": 500,
                    "error": "No fue posible procesar este producto.",
                }
            )
    imported = sum(1 for item in items if item["ok"])
    return {
        "total": len(items),
        "imported": imported,
        "failed": len(items) - imported,
        "telegram_notified": sum(1 for item in items if item.get("telegram_notified")),
        "items": items,
    }


class ProductImages(BaseModel):
    images: list[str] = Field(default_factory=list, max_length=5)


@core_router.patch("/products/{product_id}/images", dependencies=[Depends(require_admin)])
def update_product_images(product_id: int, payload: ProductImages):
    clean = [str(x).strip() for x in payload.images if str(x).strip()]
    if len(clean) > 5:
        raise HTTPException(status_code=400, detail="Máximo 5 imágenes por producto")
    if any(len(x) > 2_000_000 for x in clean):
        raise HTTPException(status_code=400, detail="Cada imagen es demasiado grande")
    if any(not _is_valid_raster_image_url(x) for x in clean):
        raise HTTPException(
            status_code=400,
            detail="Todas las imágenes deben ser URLs raster válidas (sin SVG ni placeholder).",
        )
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE products SET image_gallery=%s, image_url=%s, updated_at=NOW()
                WHERE id=%s RETURNING id, image_url, image_gallery, updated_at
                """,
                (Json(clean), clean[0] if clean else None, product_id),
            )
            result = cur.fetchone()
            if not result:
                raise HTTPException(status_code=404, detail="Producto no encontrado")
        conn.commit()
        return result
    except HTTPException:
        conn.rollback()
        raise
    finally:
        conn.close()


class ModelUpdate(BaseModel):
    model_url: Optional[str] = None
    model_shape: Optional[str] = None


@core_router.patch("/products/{product_id}/model", dependencies=[Depends(require_admin)])
def set_product_model(product_id: int, update: ModelUpdate):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE products
                SET model_url = COALESCE(%s, model_url),
                    model_shape = COALESCE(%s, model_shape)
                WHERE id = %s
                RETURNING id, model_url, model_shape
                """,
                (update.model_url, update.model_shape, product_id),
            )
            result = cur.fetchone()
            if not result:
                raise HTTPException(status_code=404, detail="Producto no encontrado")
        conn.commit()
        return result
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@core_router.delete("/products/{product_id}", dependencies=[Depends(require_admin)])
def archive_product(product_id: int):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE products SET is_active = FALSE, storefront_excluded = TRUE, updated_at = NOW() WHERE id = %s RETURNING id",
                (product_id,),
            )
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="Producto no encontrado")
            cur.execute(
                "UPDATE published_cards SET is_published = FALSE, updated_at = NOW() WHERE product_id = %s",
                (product_id,),
            )
        conn.commit()
        return {"id": product_id, "status": "archived"}
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@core_router.get("/products/{product_id}", dependencies=[Depends(require_admin)])
def get_product(product_id: int):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.*, pl.name AS platform, c.name AS category,
                       s.opportunity_score
                FROM products p
                JOIN platforms pl ON pl.id = p.platform_id
                LEFT JOIN categories c ON c.id = p.category_id
                LEFT JOIN product_scores s ON s.product_id = p.id
                WHERE p.id = %s
                """,
                (product_id,),
            )
            product = cur.fetchone()
            if not product:
                raise HTTPException(status_code=404, detail="Producto no encontrado")
            cur.execute(
                """
                SELECT price, recorded_at
                FROM price_history
                WHERE product_id = %s
                ORDER BY recorded_at ASC
                """,
                (product_id,),
            )
            history = cur.fetchall()
        return {"product": product, "price_history": history}
    finally:
        conn.close()


@core_router.get("/comparison", dependencies=[Depends(require_admin)])
def price_comparison(limit: int = Query(100, ge=1, le=500)):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM product_price_comparison LIMIT %s", (limit,))
            return cur.fetchall()
    finally:
        conn.close()


@core_router.get("/opportunities/top", dependencies=[Depends(require_admin)])
def top_opportunities(limit: int = Query(12, ge=1, le=50)):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.id, p.title, pl.name AS platform,
                       p.current_price, p.currency,
                       COALESCE(s.opportunity_score, 0) AS opportunity_score,
                       p.image_url, p.product_url, p.affiliate_url,
                       c.name AS category,
                       p.source_metadata->'field_sources' AS field_sources,
                       COALESCE(p.source_metadata->>'catalog_status', 'current') AS catalog_status
                  FROM products p
                  JOIN platforms pl ON pl.id = p.platform_id
                  LEFT JOIN categories c ON c.id = p.category_id
                  LEFT JOIN product_scores s ON s.product_id = p.id
                WHERE p.is_active = TRUE
                  AND p.current_price > 0
                  AND LOWER(pl.name) IN ('amazon', 'aliexpress')
                  AND p.currency NOT IN ('UNK', 'N/D')
                  AND p.title IS NOT NULL
                  AND p.source_metadata->'field_sources'->>'title' IN ('public_product_page', 'user')
                  AND p.source_metadata->'field_sources'->>'category' IN ('public_product_page', 'user')
                  AND p.source_metadata->'field_sources'->>'price' IN ('public_product_page', 'user')
                  AND p.source_metadata->'field_sources'->>'currency' IN ('public_product_page', 'user')
                  AND p.source_metadata->'field_sources'->>'image_url' IN ('public_product_page', 'user')
                  AND NOT (COALESCE(p.source_metadata->'missing_fields', '[]'::jsonb) ?| ARRAY['title', 'price', 'currency', 'image_url', 'category'])
                  AND LOWER(COALESCE(p.title, '')) NOT LIKE 'producto amazon %%'
                  AND LOWER(COALESCE(p.title, '')) NOT LIKE 'producto aliexpress %%'
                  AND LOWER(COALESCE(p.title, '')) NOT LIKE 'producto url-%%'
                  AND LOWER(COALESCE(p.title, '')) NOT LIKE '%%oferta destacada global%%'
                  AND p.image_url IS NOT NULL
                  AND p.image_url <> ''
                  AND p.image_url !~* '(\\.svg($|\\?)|01rrzVoKd5L|placeholder|example\\.com|enlace-de-la-imagen\\.jpg)'
                  AND LOWER(p.image_url) NOT LIKE '%%enlace-de-la-imagen.jpg%%'
                  AND p.product_url IS NOT NULL
                  AND p.product_url <> ''
                  AND COALESCE(p.source_metadata->>'catalog_status', 'current') = 'current'
                  AND (p.catalog_expires_at IS NULL OR p.catalog_expires_at > NOW())
                ORDER BY opportunity_score DESC, p.updated_at DESC
                LIMIT %s
                """,
                (limit,),
            )
            return cur.fetchall()
    finally:
        conn.close()


app.include_router(core_router, prefix="/api/v1")

                            THEN (p.source_metadata->>'estimated_commission_cop')::numeric
                            ELSE 0
                        END AS est_comm
                FROM products p
                JOIN platforms pl ON pl.id = p.platform_id
                JOIN published_cards pc ON pc.product_id = p.id AND pc.is_published = TRUE
                WHERE p.id = %s AND p.is_active = TRUE {PUBLIC_CARD_QUALITY_FILTER}
                """,
                (product_id,),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(404, "Producto no encontrado")

            from affiliate_links import build_affiliate_url

            raw_url = (row["affiliate_url"] or row["card_url"] or row["product_url"] or "").strip()
            target_url = build_affiliate_url(raw_url, str(row["platform"] or ""))
            if not target_url:
                raise HTTPException(400, "El producto no tiene una URL de compra válida")

            cur.execute(
                "INSERT INTO affiliate_clicks(product_id, platform, target_url) VALUES(%s, %s, %s) RETURNING id",
                (product_id, row["platform"], target_url),
            )
            click = cur.fetchone()
            conn.commit()
            return {
                "click_id": click["id"],
                "product_id": product_id,
                "platform": row["platform"],
                "url": target_url,
                "estimated_commission_cop": float(row["est_comm"] or 0),
                "tracking": True,
            }
    finally:
        conn.close()


class AffiliateConversionPayload(BaseModel):
    commission_earned: float = Field(ge=0)


@core_router.get("/affiliate/clicks", dependencies=[Depends(require_admin)])
def list_affiliate_clicks(limit: int = Query(100, ge=1, le=500)):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT ac.id, ac.product_id, ac.platform, ac.target_url, ac.clicked_at, ac.converted,
                       ac.commission_earned, p.title
                FROM affiliate_clicks ac
                LEFT JOIN products p ON p.id = ac.product_id
                ORDER BY ac.clicked_at DESC, ac.id DESC
                LIMIT %s
                """,
                (limit,),
            )
            return cur.fetchall()
    finally:
        conn.close()


@core_router.get("/affiliate/earnings", dependencies=[Depends(require_admin)])
def affiliate_earnings():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*) AS clicks,
                       COUNT(*) FILTER (WHERE converted = TRUE) AS conversions,
                       COALESCE(SUM(commission_earned) FILTER (WHERE converted = TRUE AND commission_earned IS NOT NULL), 0) AS confirmed_commission_cop
                FROM affiliate_clicks
                """
            )
            affiliate = cur.fetchone() or {}
            cur.execute(
                """
                SELECT
                    COALESCE(SUM(
                        CASE
                            WHEN p.source_metadata->'field_sources'->>'estimated_commission_cop' IN ('affiliate_program', 'user')
                             AND COALESCE(p.source_metadata->>'estimated_commission_cop', '') ~ '^[0-9]+([.][0-9]+)?$'
                            THEN CASE WHEN (p.source_metadata->>'estimated_commission_cop')::numeric > 0 THEN 1 ELSE 0 END
                            ELSE 0
                        END
                    ), 0) AS products_with_verified_estimate,
                    COALESCE(SUM(
                        CASE
                            WHEN p.source_metadata->'field_sources'->>'estimated_commission_cop' IN ('affiliate_program', 'user')
                             AND COALESCE(p.source_metadata->>'estimated_commission_cop', '') ~ '^[0-9]+([.][0-9]+)?$'
                            THEN (p.source_metadata->>'estimated_commission_cop')::numeric
                            ELSE 0
                        END
                    ), 0) AS potential_estimated_commission_cop
                FROM products p
                WHERE p.is_active = TRUE
                  AND COALESCE(p.source_metadata->>'catalog_status', 'current') <> 'stale'
                """
            )
            estimates = cur.fetchone() or {}
        return {
            "clicks": int(affiliate.get("clicks") or 0),
            "conversions": int(affiliate.get("conversions") or 0),
            "confirmed_commission_cop": float(affiliate.get("confirmed_commission_cop") or 0),
            "products_with_verified_estimate": int(estimates.get("products_with_verified_estimate") or 0),
            "potential_estimated_commission_cop": float(estimates.get("potential_estimated_commission_cop") or 0),
            "currency": "COP",
            "estimate_is_revenue": False,
        }
    finally:
        conn.close()


@core_router.patch("/affiliate/clicks/{click_id}/conversion", dependencies=[Depends(require_admin)])
def confirm_affiliate_conversion(click_id: int, payload: AffiliateConversionPayload):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE affiliate_clicks
                SET converted = TRUE, commission_earned = %s
                WHERE id = %s RETURNING id
                """,
                (payload.commission_earned, click_id),
            )
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="Clic de afiliación no encontrado")
        conn.commit()
        return {"id": click_id, "status": "confirmed"}
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@core_router.get("/public/robots.txt")
def public_robots():
    base = os.getenv("PUBLIC_STORE_URL", "https://central-7ykr.vercel.app").rstrip("/")
    return Response(
        f"User-agent: *\nAllow: /\nDisallow: /admin\nDisallow: /api/\nSitemap: {base}/sitemap.xml\n",
        media_type="text/plain",
    )


@core_router.get("/public/sitemap.xml")
def public_sitemap():
    base = os.getenv("PUBLIC_STORE_URL", "https://central-7ykr.vercel.app").rstrip("/")
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"""SELECT pc.product_id,pc.title
                FROM published_cards pc
                JOIN products p ON p.id=pc.product_id
                WHERE pc.is_published=TRUE AND p.is_active=TRUE
                {PUBLIC_CARD_QUALITY_FILTER}
                AND NOT (COALESCE(p.source_metadata->'missing_fields', '[]'::jsonb) ?| ARRAY['title', 'price', 'currency', 'image_url', 'category'])""")
            cur.execute(
                f"SELECT pc.product_id, pc.title FROM published_cards pc JOIN products p ON p.id=pc.product_id "
                f"WHERE pc.is_published=TRUE AND p.is_active=TRUE {PUBLIC_CARD_QUALITY_FILTER} "
                "AND NOT (COALESCE(p.source_metadata->'missing_fields', '[]'::jsonb) ?| ARRAY['title', 'price', 'currency', 'image_url', 'category'])"
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    urls = [base + "/", base + "/tienda"] + [
        base + "/producto/" + _seo_slug(r["title"]) + f"-{r['product_id']}" for r in rows
    ]
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join("<url><loc>" + u + "</loc></url>" for u in urls)
        + "</urlset>"
    )
    return Response(xml, media_type="application/xml")


class ProductImport(BaseModel):
    url: str = Field(min_length=10, max_length=2000)
    category: Optional[str] = Field(default=None, min_length=2, max_length=100)
    external_id: Optional[str] = Field(default=None, max_length=150)
    title: Optional[str] = Field(default=None, max_length=500)
    description: Optional[str] = Field(default=None, max_length=5000)
    price: Optional[float] = Field(default=None, gt=0)
    previous_price: Optional[float] = Field(default=None, gt=0)
    currency: Optional[str] = Field(default=None, min_length=3, max_length=10)
    image_url: Optional[str] = Field(default=None, max_length=2000)
    gallery_urls: list[str] = Field(default_factory=list, max_length=10)
    rating: Optional[float] = Field(default=None, ge=0, le=5)
    reviews_count: int = Field(default=0, ge=0)
    sales_estimate: Optional[int] = Field(default=None, ge=0)


class ProductImportBatch(BaseModel):
    products: list[ProductImport]


@core_router.post("/products/import-url", dependencies=[Depends(require_admin)])
def import_product_from_url(payload: ProductImport):
    category = (payload.category or "").strip().lower() or None
    if category and category not in ALLOWED_IMPORT_CATEGORIES:
        raise HTTPException(status_code=400, detail="Categoría no permitida.")
    if (
        payload.previous_price is not None
        and payload.price is not None
        and payload.previous_price < payload.price
    ):
        raise HTTPException(
            status_code=400,
            detail="El precio anterior debe ser igual o superior al precio actual.",
        )
    if payload.image_url and not _is_valid_raster_image_url(payload.image_url):
        raise HTTPException(
            status_code=400,
            detail="La imagen principal debe ser una URL raster válida (sin SVG ni placeholder).",
        )
    for image in payload.gallery_urls:
        if not _is_valid_raster_image_url(image):
            raise HTTPException(
                status_code=400,
                detail="Todas las imágenes de galería deben ser URLs raster válidas.",
            )
    try:
        product = import_url(
            payload.url,
            category,
            title=payload.title,
            price=payload.price,
            currency=payload.currency,
            image_url=payload.image_url,
            external_id=payload.external_id,
        )
        merged = {
            "description": payload.description
            if payload.description is not None
            else product.get("description"),
            "previous_price": payload.previous_price
            if payload.previous_price is not None
            else product.get("previous_price"),
            "rating": payload.rating if payload.rating is not None else product.get("rating"),
            "reviews_count": payload.reviews_count
            if payload.reviews_count
            else (product.get("reviews_count") or 0),
            "sales_estimate": payload.sales_estimate
            if payload.sales_estimate is not None
            else product.get("sales_estimate"),
            "gallery_urls": list(
                dict.fromkeys((product.get("gallery_urls") or []) + payload.gallery_urls)
            )[:10],
        }
        product.update(merged)
        metadata = dict(product.get("source_metadata") or {})
        manual_fields = set(metadata.get("manual_fields") or [])
        field_sources = dict(metadata.get("field_sources") or {})
        for field, value in (
            ("description", payload.description),
            ("previous_price", payload.previous_price),
            ("rating", payload.rating),
            ("reviews_count", payload.reviews_count if payload.reviews_count else None),
            ("sales_estimate", payload.sales_estimate),
            ("image_url", payload.image_url),
        ):
            if value is not None:
                manual_fields.add(field)
                field_sources[field] = "user"
        if not product.get("image_url") and product.get("gallery_urls"):
            product["image_url"] = product["gallery_urls"][0]
            if product["image_url"] in payload.gallery_urls:
                manual_fields.add("image_url")
                field_sources["image_url"] = "user"
        metadata["manual_fields"] = sorted(manual_fields)
        metadata["field_sources"] = field_sources
        product["source_metadata"] = metadata
        product = enrich_product(product)
        category = category or product.get("category") or "otros"
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        raise HTTPException(status_code=502, detail="No fue posible procesar la URL")

    conn = get_connection()
    try:
        product_id = upsert_product(conn, product["platform"], category, product)
        score = None
        effective_currency = (product.get("currency") or payload.currency or "COP").upper()
        if product.get("price") is not None and category and product.get("image_url") and product.get("title"):
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT AVG(p.current_price) AS avg_price
                    FROM products p
                    JOIN categories c ON c.id = p.category_id
                    WHERE p.is_active = TRUE AND c.name = %s
                      AND p.currency = %s AND p.current_price IS NOT NULL
                    """,
                    (category, effective_currency),
                )
                row = cur.fetchone() or {}
                average = row.get("avg_price")
            score = score_product(conn, product_id, float(average or product["price"]))
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.id, p.title, p.description, pl.name AS platform, c.name AS category,
                       p.current_price, p.previous_price, p.currency, p.image_url, p.image_gallery,
                       p.rating, p.reviews_count, p.sales_estimate, p.product_url, p.affiliate_url,
                       p.source_metadata, p.updated_at, p.catalog_expires_at, p.model_url, p.model_shape
                FROM products p
                JOIN platforms pl ON pl.id = p.platform_id
                LEFT JOIN categories c ON c.id = p.category_id
                WHERE p.id = %s
                """,
                (product_id,),
            )
            saved = cur.fetchone()
        customer_offer = publish_catalog_product(conn, product_id, dict(saved), score)
        return {"product": saved, "opportunity_score": score, "customer_offer": customer_offer}
    finally:
        conn.close()


@core_router.post("/products/import-cli")
def import_product_from_cli(
    payload: ProductImport,
    x_central_ingest_key: str = Header(default="", alias="X-Central-Ingest-Key"),
):
    expected_key = (os.getenv("CENTRAL_INGEST_API_KEY") or "").strip()
    if not expected_key:
        raise HTTPException(status_code=503, detail="La importación CLI no está configurada.")
    if not x_central_ingest_key or not secrets.compare_digest(
        x_central_ingest_key, expected_key
    ):
        raise HTTPException(status_code=401, detail="Credencial de ingesta inválida.")

    result = import_product_from_url(payload)
    product = result["product"]
    score = result.get("opportunity_score")
    notified = send_telegram_alert(
        {
            "title": product.get("title"),
            "price": product.get("current_price"),
            "url": product.get("affiliate_url") or product.get("product_url"),
            "score": score if score is not None else "pendiente",
            "platform": product.get("platform"),
            "category": product.get("category"),
            "affiliate_link_generated": bool(product.get("affiliate_url")),
        }
    )
    return {
        "product": product,
        "opportunity_score": score,
        "telegram_notified": bool(notified),
        "affiliate_link_generated": bool(product.get("affiliate_url")),
    }


@core_router.post("/products/import-cli/batch")
def import_products_from_cli_batch(
    payload: ProductImportBatch,
    x_central_ingest_key: str = Header(default="", alias="X-Central-Ingest-Key"),
):
    expected_key = (os.getenv("CENTRAL_INGEST_API_KEY") or "").strip()
    if not expected_key:
        raise HTTPException(status_code=503, detail="La importación CLI no está configurada.")
    if not x_central_ingest_key or not secrets.compare_digest(
        x_central_ingest_key, expected_key
    ):
        raise HTTPException(status_code=401, detail="Credencial de ingesta inválida.")
    if not payload.products or len(payload.products) > 100:
        raise HTTPException(status_code=400, detail="El lote debe contener entre 1 y 100 productos.")
    items = []
    for index, item in enumerate(payload.products):
        try:
            result = import_product_from_url(item)
            product = result["product"]
            score = result.get("opportunity_score")
            notified = send_telegram_alert(
                {
                    "title": product.get("title"),
                    "price": product.get("current_price"),
                    "url": product.get("affiliate_url") or product.get("product_url"),
                    "score": score if score is not None else "pendiente",
                    "platform": product.get("platform"),
                    "category": product.get("category"),
                    "affiliate_link_generated": bool(product.get("affiliate_url")),
                    "previous_price": product.get("previous_price"),
                    "currency": product.get("currency"),
                    "image_url": product.get("image_url"),
                }
            )
            items.append(
                {
                    "index": index,
                    "ok": True,
                    "product": product,
                    "opportunity_score": score,
                    "telegram_notified": bool(notified),
                }
            )
        except HTTPException as exc:
            items.append(
                {
                    "index": index,
                    "ok": False,
                    "status_code": exc.status_code,
                    "error": exc.detail,
                }
            )
        except Exception:
            logger.exception("CLI batch item %s failed", index)
            items.append(
                {
                    "index": index,
                    "ok": False,
                    "status_code": 500,
                    "error": "No fue posible procesar este producto.",
                }
            )
    imported = sum(1 for item in items if item["ok"])
    return {
        "total": len(items),
        "imported": imported,
        "failed": len(items) - imported,
        "telegram_notified": sum(1 for item in items if item.get("telegram_notified")),
        "items": items,
    }


class ProductImages(BaseModel):
    images: list[str] = Field(default_factory=list, max_length=5)


@core_router.patch("/products/{product_id}/images", dependencies=[Depends(require_admin)])
def update_product_images(product_id: int, payload: ProductImages):
    clean = [str(x).strip() for x in payload.images if str(x).strip()]
    if len(clean) > 5:
        raise HTTPException(status_code=400, detail="Máximo 5 imágenes por producto")
    if any(len(x) > 2_000_000 for x in clean):
        raise HTTPException(status_code=400, detail="Cada imagen es demasiado grande")
    if any(not _is_valid_raster_image_url(x) for x in clean):
        raise HTTPException(
            status_code=400,
            detail="Todas las imágenes deben ser URLs raster válidas (sin SVG ni placeholder).",
        )
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE products SET image_gallery=%s, image_url=%s, updated_at=NOW()
                WHERE id=%s RETURNING id, image_url, image_gallery, updated_at
                """,
                (Json(clean), clean[0] if clean else None, product_id),
            )
            result = cur.fetchone()
            if not result:
                raise HTTPException(status_code=404, detail="Producto no encontrado")
        conn.commit()
        return result
    except HTTPException:
        conn.rollback()
        raise
    finally:
        conn.close()


class ModelUpdate(BaseModel):
    model_url: Optional[str] = None
    model_shape: Optional[str] = None


@core_router.patch("/products/{product_id}/model", dependencies=[Depends(require_admin)])
def set_product_model(product_id: int, update: ModelUpdate):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE products
                SET model_url = COALESCE(%s, model_url),
                    model_shape = COALESCE(%s, model_shape)
                WHERE id = %s
                RETURNING id, model_url, model_shape
                """,
                (update.model_url, update.model_shape, product_id),
            )
            result = cur.fetchone()
            if not result:
                raise HTTPException(status_code=404, detail="Producto no encontrado")
        conn.commit()
        return result
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@core_router.delete("/products/{product_id}", dependencies=[Depends(require_admin)])
def archive_product(product_id: int):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE products SET is_active = FALSE, storefront_excluded = TRUE, updated_at = NOW() WHERE id = %s RETURNING id",
                (product_id,),
            )
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="Producto no encontrado")
            cur.execute(
                "UPDATE published_cards SET is_published = FALSE, updated_at = NOW() WHERE product_id = %s",
                (product_id,),
            )
        conn.commit()
        return {"id": product_id, "status": "archived"}
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@core_router.get("/products/{product_id}", dependencies=[Depends(require_admin)])
def get_product(product_id: int):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.*, pl.name AS platform, c.name AS category,
                       s.opportunity_score
                FROM products p
                JOIN platforms pl ON pl.id = p.platform_id
                LEFT JOIN categories c ON c.id = p.category_id
                LEFT JOIN product_scores s ON s.product_id = p.id
                WHERE p.id = %s
                """,
                (product_id,),
            )
            product = cur.fetchone()
            if not product:
                raise HTTPException(status_code=404, detail="Producto no encontrado")
            cur.execute(
                """
                SELECT price, recorded_at
                FROM price_history
                WHERE product_id = %s
                ORDER BY recorded_at ASC
                """,
                (product_id,),
            )
            history = cur.fetchall()
        return {"product": product, "price_history": history}
    finally:
        conn.close()


@core_router.get("/comparison", dependencies=[Depends(require_admin)])
def price_comparison(limit: int = Query(100, ge=1, le=500)):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM product_price_comparison LIMIT %s", (limit,))
            return cur.fetchall()
    finally:
        conn.close()


@core_router.get("/opportunities/top", dependencies=[Depends(require_admin)])
def top_opportunities(limit: int = Query(12, ge=1, le=50)):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.id, p.title, pl.name AS platform,
                       p.current_price, p.currency,
                       COALESCE(s.opportunity_score, 0) AS opportunity_score,
                       p.image_url, p.product_url, p.affiliate_url,
                       c.name AS category,
                       p.source_metadata->'field_sources' AS field_sources,
                       COALESCE(p.source_metadata->>'catalog_status', 'current') AS catalog_status
                  FROM products p
                  JOIN platforms pl ON pl.id = p.platform_id
                  LEFT JOIN categories c ON c.id = p.category_id
                  LEFT JOIN product_scores s ON s.product_id = p.id
                WHERE p.is_active = TRUE
                  AND p.current_price > 0
                  AND LOWER(pl.name) IN ('amazon', 'aliexpress')
                  AND p.currency NOT IN ('UNK', 'N/D')
                  AND p.title IS NOT NULL
                  AND p.source_metadata->'field_sources'->>'title' IN ('public_product_page', 'user')
                  AND p.source_metadata->'field_sources'->>'category' IN ('public_product_page', 'user')
                  AND p.source_metadata->'field_sources'->>'price' IN ('public_product_page', 'user')
                  AND p.source_metadata->'field_sources'->>'currency' IN ('public_product_page', 'user')
                  AND p.source_metadata->'field_sources'->>'image_url' IN ('public_product_page', 'user')
                  AND NOT (COALESCE(p.source_metadata->'missing_fields', '[]'::jsonb) ?| ARRAY['title', 'price', 'currency', 'image_url', 'category'])
                  AND LOWER(COALESCE(p.title, '')) NOT LIKE 'producto amazon %%'
                  AND LOWER(COALESCE(p.title, '')) NOT LIKE 'producto aliexpress %%'
                  AND LOWER(COALESCE(p.title, '')) NOT LIKE 'producto url-%%'
                  AND LOWER(COALESCE(p.title, '')) NOT LIKE '%%oferta destacada global%%'
                  AND p.image_url IS NOT NULL
                  AND p.image_url <> ''
                  AND p.image_url !~* '(\\.svg($|\\?)|01rrzVoKd5L|placeholder|example\\.com|enlace-de-la-imagen\\.jpg)'
                  AND LOWER(p.image_url) NOT LIKE '%%enlace-de-la-imagen.jpg%%'
                  AND p.product_url IS NOT NULL
                  AND p.product_url <> ''
                  AND COALESCE(p.source_metadata->>'catalog_status', 'current') = 'current'
                  AND (p.catalog_expires_at IS NULL OR p.catalog_expires_at > NOW())
                ORDER BY opportunity_score DESC, p.updated_at DESC
                LIMIT %s
                """,
                (limit,),
            )
            return cur.fetchall()
    finally:
        conn.close()


app.include_router(core_router, prefix="/api/v1")
