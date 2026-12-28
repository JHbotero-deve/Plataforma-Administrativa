"""Central published-card API."""
import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from admin_auth import require_admin
from db import get_connection
from notifications import send_telegram_publication
from pricing import build_customer_offer, publish_catalog_product
from storefront_sections import PUBLIC_CARD_QUALITY_FILTER

router = APIRouter(tags=["publications"])


def ensure_draft_storage():
    migrations = (
        "016_admin_publication_drafts.sql",
        "020_storefront_exclusions.sql",
        "021_marketplace_search_requests.sql",
    )
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            for name in migrations:
                migration = Path(__file__).with_name("sql") / name
                with migration.open(encoding="utf-8") as file:
                    cur.execute(file.read())
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


class PublicationPayload(BaseModel):
    product_id: Optional[int] = Field(default=None, gt=0)
    title: Optional[str] = Field(default=None, max_length=500)
    subtitle: Optional[str] = Field(default=None, max_length=500)
    price_display: Optional[str] = Field(default=None, max_length=100)
    image_url: Optional[str] = Field(default=None, max_length=2_000_000)
    product_url: Optional[str] = Field(default=None, max_length=2000)
    sale_price: Optional[float] = Field(default=None, gt=0)
    cost_price: Optional[float] = Field(default=None, ge=0)
    opportunity_score: Optional[float] = None
    footer: Optional[str] = Field(default=None, max_length=200)
    accent: Optional[str] = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    is_published: bool = True


class PublicationVisibilityPayload(BaseModel):
    is_published: bool


class PublicationDraftPayload(BaseModel):
    subtitle: Optional[str] = Field(default=None, max_length=500)
    footer: str = Field(default="Disponible en Central", max_length=200)
    accent: str = Field(default="#b6f23a", pattern=r"^#[0-9a-fA-F]{6}$")
    is_published: bool = True
    expected_revision: int = Field(default=0, ge=0)


class PublicationOrderPayload(BaseModel):
    publication_ids: list[int]


PUBLICATION_FIELD_SOURCES = {"public_product_page", "user"}


def _publication_block_reason(product):
    metadata = product.get("source_metadata") if isinstance(product.get("source_metadata"), dict) else {}
    field_sources = metadata.get("field_sources") if isinstance(metadata.get("field_sources"), dict) else {}
    required = ("title", "price", "currency", "image_url", "category", "previous_price")
    missing = set(metadata.get("missing_fields") or [])
    missing.update(product.get("missing_fields") or [])
    if missing.intersection(required):
        return "Faltan datos obligatorios verificados: " + ", ".join(sorted(missing.intersection(required))) + "."
    unverified = [field for field in required if field_sources.get(field) not in PUBLICATION_FIELD_SOURCES]
    if unverified:
        return "No tienen procedencia verificada estos campos: " + ", ".join(unverified) + "."
    if str(metadata.get("catalog_status") or "current").lower() == "stale" or product.get("catalog_current") is False:
        return "El producto está vencido y necesita revalidación."
    title = str(product.get("title") or "").strip()
    image = str(product.get("image_url") or "").strip()
    url = str(product.get("affiliate_url") or product.get("product_url") or "").strip()
    if not title or title.lower().startswith(("producto amazon", "producto aliexpress", "producto url-")):
        return "El producto no tiene un título real."
    if not image.startswith(("https://", "http://")) or re.search(r"(\.svg($|\?)|placeholder|example\.com|enlace-de-la-imagen\.jpg)", image, re.I):
        return "Falta una imagen válida del producto."
    if not url.startswith(("https://", "http://")):
        return "Falta una URL de compra válida."
    offer = build_customer_offer(
        product.get("current_price"),
        product.get("previous_price"),
        category=product.get("category"),
        platform=product.get("platform"),
    )
    if not offer:
        return "El descuento real debe ser de al menos 40% y menor al 90%."
    return None


@router.get("/publications")
def list_publications(
    request: Request,
    limit: int = Query(20, ge=1, le=5000),
    category: str | None = Query(None),
    include_unpublished: bool = False,
):
    if include_unpublished:
        require_admin(request)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cat_str = category if isinstance(category, str) else ""
            clean_category = cat_str.strip().lower()
            category_clause = " AND LOWER(TRIM(COALESCE(c.name, ''))) = %s" if clean_category else ""
            published_clause = "" if include_unpublished else f""" AND pc.is_published = TRUE
                {PUBLIC_CARD_QUALITY_FILTER}
                AND p.is_active = TRUE
                AND p.source_metadata->'field_sources'->>'title' IN ('public_product_page', 'user')
                AND p.source_metadata->'field_sources'->>'price' IN ('public_product_page', 'user')
                AND p.source_metadata->'field_sources'->>'currency' IN ('public_product_page', 'user')
                AND p.source_metadata->'field_sources'->>'image_url' IN ('public_product_page', 'user')
                AND p.source_metadata->'field_sources'->>'category' IN ('public_product_page', 'user')
                AND p.source_metadata->'field_sources'->>'previous_price' IN ('public_product_page', 'user')
                AND NOT (COALESCE(p.source_metadata->'missing_fields', '[]'::jsonb) ?| ARRAY['title', 'price', 'currency', 'image_url', 'category', 'previous_price'])
                AND pc.sale_price = p.current_price
                AND p.previous_price > p.current_price
                AND ROUND((p.previous_price - p.current_price) / p.previous_price * 100, 2) >= 40
                AND ROUND((p.previous_price - p.current_price) / p.previous_price * 100, 2) < 90"""
            where = published_clause + category_clause
            private_fields = (
                "pc.cost_price, pc.profit_amount, pc.profit_margin_pct"
                if include_unpublished
                else "NULL::NUMERIC AS cost_price, NULL::NUMERIC AS profit_amount, NULL::NUMERIC AS profit_margin_pct"
            )
            customer_price = "p.current_price" if include_unpublished else "pc.sale_price"
            order_by = "pc.sort_order ASC, pc.published_at DESC, pc.id DESC"
            cur.execute(
                f"""
                SELECT pc.id, pc.product_id, pc.title, pc.subtitle, pc.price_display,
                       COALESCE(NULLIF(pc.image_url, ''), NULLIF(p.image_url, '')) AS image_url,
                       COALESCE(NULLIF(pc.product_url, ''), NULLIF(p.product_url, '')) AS product_url,
                       pc.sale_price, {private_fields},
                       pc.opportunity_score, pc.footer,
                       pc.accent, pc.is_published, pc.sort_order, pc.published_at,
                       {customer_price} AS current_price,
                       p.previous_price AS original_price,
                       CASE WHEN p.previous_price > 0 AND pc.sale_price > 0
                            THEN ROUND((p.previous_price - pc.sale_price) / p.previous_price * 100, 2)
                            ELSE NULL END AS discount_pct,
                       p.currency, p.image_gallery, p.affiliate_url, p.external_id, p.sku,
                       p.description, p.stock, p.rating, p.reviews_count,
                       p.updated_at, pl.name AS platform, c.name AS category,
                       seller.name AS seller_name, p.source_metadata->>'seller_url' AS seller_url,
                       p.source_metadata->>'competitive_tier' AS competitive_tier,
                       COALESCE((p.source_metadata->>'competitive_score')::numeric, 0) AS competitive_score,
                       p.source_metadata->>'detected_brand' AS detected_brand,
                       COALESCE(p.source_metadata->'detected_specs', '[]'::jsonb) AS detected_specs,
                       COALESCE((p.source_metadata->>'estimated_commission_cop')::numeric, 0) AS estimated_commission_cop
                FROM published_cards pc
                JOIN products p ON p.id = pc.product_id
                LEFT JOIN platforms pl ON pl.id = p.platform_id
                LEFT JOIN categories c ON c.id = p.category_id
                LEFT JOIN sellers seller ON seller.id = p.seller_id
                WHERE 1=1 {where}
                ORDER BY {order_by}
                LIMIT %s
                """,
                ((clean_category, limit) if clean_category else (limit,)),
            )
            rows = cur.fetchall()
            base_url = os.getenv("PUBLIC_STORE_URL", "https://central-7ykr.vercel.app").rstrip("/")
            for row in rows:
                slug = unicodedata.normalize("NFKD", row["title"] or "").encode("ascii", "ignore").decode().lower()
                slug = re.sub(r"[^a-z0-9]+", "-", slug).strip("-")[:90] or "producto"
                row["slug"] = f"{slug}-{row['product_id']}"
                row["canonical_url"] = f"{base_url}/producto/{row['slug']}"
            return rows
    finally:
        conn.close()


@router.put("/publications/order", dependencies=[Depends(require_admin)])
def reorder_publications(payload: PublicationOrderPayload):
    publication_ids = payload.publication_ids
    if (
        not publication_ids
        or any(publication_id <= 0 for publication_id in publication_ids)
        or len(publication_ids) != len(set(publication_ids))
    ):
        raise HTTPException(status_code=422, detail="El orden de publicaciones no es válido")

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT pc.id
                FROM published_cards pc
                ORDER BY pc.sort_order ASC, pc.published_at DESC, pc.id DESC
                FOR UPDATE OF pc
                """
            )
            current_ids = [row["id"] for row in cur.fetchall()]
            requested_ids = set(publication_ids)
            if not requested_ids.issubset(current_ids):
                raise HTTPException(
                    status_code=409,
                    detail="Las tarjetas cambiaron. Actualiza la administración e inténtalo de nuevo.",
                )
            ordered_ids = publication_ids + [
                publication_id for publication_id in current_ids if publication_id not in requested_ids
            ]
            for position, publication_id in enumerate(ordered_ids):
                cur.execute(
                    """
                    UPDATE published_cards
                    SET sort_order = %s, updated_at = NOW()
                    WHERE id = %s
                    """,
                    (position, publication_id),
                )
        conn.commit()
        return {"status": "saved", "publication_ids": ordered_ids}
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.get("/publications/drafts", dependencies=[Depends(require_admin)])
def list_publication_drafts():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT publication_id, subtitle, footer, accent,
                       is_published, revision, updated_at
                FROM admin_publication_drafts
                """
            )
            rows = cur.fetchall()
        return {str(row["publication_id"]): row for row in rows}
    finally:
        conn.close()


@router.put("/publications/{publication_id}/draft", dependencies=[Depends(require_admin)])
def save_publication_draft(publication_id: int, payload: PublicationDraftPayload):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM published_cards WHERE id = %s", (publication_id,))
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="Publicación no encontrada")
            cur.execute(
                "SELECT revision FROM admin_publication_drafts WHERE publication_id = %s",
                (publication_id,),
            )
            current_draft = cur.fetchone()
            if current_draft:
                if current_draft["revision"] != payload.expected_revision:
                    raise HTTPException(
                        status_code=409,
                        detail="El borrador cambió en otro dispositivo. Tu copia local se conservó.",
                    )
                cur.execute(
                    """
                    UPDATE admin_publication_drafts
                    SET subtitle = %s, footer = %s, accent = %s,
                        is_published = %s, revision = revision + 1, updated_at = NOW()
                    WHERE publication_id = %s AND revision = %s
                    RETURNING revision, updated_at
                    """,
                    (
                        payload.subtitle,
                        payload.footer,
                        payload.accent,
                        payload.is_published,
                        publication_id,
                        payload.expected_revision,
                    ),
                )
            else:
                if payload.expected_revision != 0:
                    raise HTTPException(
                        status_code=409,
                        detail="El borrador cambió en otro dispositivo. Tu copia local se conservó.",
                    )
                cur.execute(
                    """
                    INSERT INTO admin_publication_drafts (
                        publication_id, subtitle, footer, accent,
                        is_published, revision, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, 1, NOW())
                    ON CONFLICT (publication_id) DO NOTHING
                    RETURNING revision, updated_at
                    """,
                    (
                        publication_id,
                        payload.subtitle,
                        payload.footer,
                        payload.accent,
                        payload.is_published,
                    ),
                )
            saved = cur.fetchone()
            if not saved:
                raise HTTPException(
                    status_code=409,
                    detail="El borrador cambió en otro dispositivo. Tu copia local se conservó.",
                )
        conn.commit()
        return {
            "status": "saved",
            "revision": saved["revision"],
            "updated_at": saved["updated_at"],
        }
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.delete("/publications/{publication_id}/draft", dependencies=[Depends(require_admin)])
def delete_publication_draft(publication_id: int):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM admin_publication_drafts WHERE publication_id = %s",
                (publication_id,),
            )
        conn.commit()
        return {"status": "deleted"}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.post("/publications", dependencies=[Depends(require_admin)])
def publish_card(payload: PublicationPayload):
    if not payload.product_id:
        raise HTTPException(status_code=422, detail="product_id es obligatorio")
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.id, p.title, p.image_url, p.image_gallery, p.product_url, p.affiliate_url,
                       p.current_price, p.previous_price, p.currency, p.source_metadata,
                       CASE WHEN p.catalog_expires_at IS NULL OR p.catalog_expires_at > NOW() THEN TRUE ELSE FALSE END AS catalog_current,
                       pl.name AS platform, c.name AS category, s.opportunity_score
                FROM products p
                LEFT JOIN platforms pl ON pl.id = p.platform_id
                LEFT JOIN categories c ON c.id = p.category_id
                LEFT JOIN product_scores s ON s.product_id = p.id
                WHERE p.id = %s
                """,
                (payload.product_id,),
            )
            product = cur.fetchone()
            if not product:
                raise HTTPException(status_code=404, detail="Producto no encontrado")
            reason = _publication_block_reason(product)
            if reason:
                raise HTTPException(status_code=422, detail=reason)
            cur.execute(
                "UPDATE products SET is_active = TRUE, storefront_excluded = FALSE WHERE id = %s",
                (payload.product_id,),
            )
            offer = publish_catalog_product(
                conn,
                payload.product_id,
                product,
                payload.opportunity_score if payload.opportunity_score is not None else product.get("opportunity_score"),
                commit=False,
            )
            if not offer:
                raise HTTPException(status_code=422, detail="Central no pudo validar la oferta para publicarla.")
            cur.execute(
                """
                UPDATE published_cards
                SET subtitle = COALESCE(%s, subtitle),
                    footer = COALESCE(%s, footer),
                    accent = COALESCE(%s, accent),
                    is_published = %s,
                    updated_at = NOW()
                WHERE product_id = %s
                RETURNING id
                """,
                (
                    payload.subtitle,
                    payload.footer,
                    payload.accent,
                    payload.is_published,
                    payload.product_id,
                ),
            )
            publication = cur.fetchone()
            if not publication:
                raise HTTPException(status_code=500, detail="La tarjeta no quedó registrada.")
            if not payload.is_published:
                cur.execute(
                    "UPDATE products SET storefront_excluded = TRUE WHERE id = %s",
                    (payload.product_id,),
                )
            overrides = {
                field: getattr(payload, field)
                for field in ("subtitle", "footer", "accent")
                if getattr(payload, field) is not None
            }
            if overrides:
                cur.execute(
                    """
                    UPDATE products
                    SET source_metadata = jsonb_set(
                        COALESCE(source_metadata, '{}'::jsonb),
                        '{admin_card_overrides}',
                        COALESCE(source_metadata->'admin_card_overrides', '{}'::jsonb) || %s::jsonb,
                        TRUE
                    )
                    WHERE id = %s
                    """,
                    (json.dumps(overrides, ensure_ascii=False), payload.product_id),
                )
            cur.execute(
                "DELETE FROM admin_publication_drafts WHERE publication_id = %s",
                (publication["id"],),
            )
        conn.commit()
        return {
            "id": publication["id"],
            "product_id": payload.product_id,
            "status": "published" if payload.is_published else "draft",
        }
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.patch("/publications/{publication_id}/visibility", dependencies=[Depends(require_admin)])
def set_publication_visibility(publication_id: int, payload: PublicationVisibilityPayload):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT pc.product_id, pc.sale_price, p.title, p.image_url, p.product_url,
                       p.affiliate_url, p.current_price, p.previous_price, p.currency,
                       p.source_metadata,
                       CASE WHEN p.catalog_expires_at IS NULL OR p.catalog_expires_at > NOW() THEN TRUE ELSE FALSE END AS catalog_current,
                       pl.name AS platform, c.name AS category
                FROM published_cards pc
                JOIN products p ON p.id = pc.product_id
                LEFT JOIN platforms pl ON pl.id = p.platform_id
                LEFT JOIN categories c ON c.id = p.category_id
                WHERE pc.id = %s
                """,
                (publication_id,),
            )
            current = cur.fetchone()
            if not current:
                raise HTTPException(status_code=404, detail="Tarjeta no encontrada")
            if payload.is_published:
                reason = _publication_block_reason(current)
                if reason:
                    raise HTTPException(status_code=422, detail=reason)
                if float(current.get("sale_price") or 0) != float(current.get("current_price") or 0):
                    raise HTTPException(status_code=409, detail="El precio cambió. Actualiza la tarjeta desde el catálogo antes de publicarla.")
                cur.execute(
                    "UPDATE products SET is_active = TRUE, storefront_excluded = FALSE WHERE id = %s",
                    (current["product_id"],),
                )
                cur.execute(
                    "UPDATE published_cards SET is_published = TRUE, published_at = NOW(), updated_at = NOW() WHERE id = %s",
                    (publication_id,),
                )
            else:
                cur.execute(
                    "UPDATE published_cards SET is_published = FALSE, updated_at = NOW() WHERE id = %s",
                    (publication_id,),
                )
                cur.execute(
                    "UPDATE products SET storefront_excluded = TRUE WHERE id = %s",
                    (current["product_id"],),
                )
        conn.commit()
        return {"id": publication_id, "is_published": payload.is_published}
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.patch("/publications/{publication_id}", dependencies=[Depends(require_admin)])
def update_publication(publication_id: int, payload: PublicationPayload):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT pc.product_id, pc.title AS card_title, pc.subtitle AS card_subtitle,
                       pc.footer AS card_footer, pc.accent AS card_accent, pc.cost_price,
                       pc.sale_price, pc.price_display AS card_price_display,
                       pc.image_url AS card_image_url, pc.product_url AS card_product_url,
                       pc.opportunity_score AS card_opportunity_score,
                       p.title, p.image_url, p.image_gallery, p.product_url,
                       p.affiliate_url, p.current_price, p.previous_price, p.currency,
                       p.source_metadata,
                       CASE WHEN p.catalog_expires_at IS NULL OR p.catalog_expires_at > NOW() THEN TRUE ELSE FALSE END AS catalog_current,
                       pl.name AS platform, c.name AS category, s.opportunity_score
                FROM published_cards pc
                JOIN products p ON p.id = pc.product_id
                LEFT JOIN platforms pl ON pl.id = p.platform_id
                LEFT JOIN categories c ON c.id = p.category_id
                LEFT JOIN product_scores s ON s.product_id = p.id
                WHERE pc.id = %s
                """,
                (publication_id,),
            )
            current = cur.fetchone()
            if not current:
                raise HTTPException(status_code=404, detail="Publicación no encontrada")
            if payload.is_published:
                reason = _publication_block_reason(current)
                if reason:
                    raise HTTPException(status_code=422, detail=reason)
                cur.execute(
                    "UPDATE products SET is_active = TRUE, storefront_excluded = FALSE WHERE id = %s",
                    (current["product_id"],),
                )
            else:
                cur.execute(
                    "UPDATE products SET storefront_excluded = TRUE WHERE id = %s",
                    (current["product_id"],),
                )
            offer = build_customer_offer(
                current["current_price"],
                current["previous_price"],
                category=current.get("category"),
                platform=current.get("platform"),
            )
            if payload.is_published and not offer:
                raise HTTPException(status_code=422, detail="El descuento dejó de cumplir el mínimo para publicar.")
            currency = str(current.get("currency") or "").upper()
            canonical_price = current["current_price"]
            price_display = (
                f"$ {canonical_price:,.0f} {currency}"
                if currency == "COP" and canonical_price is not None
                else (f"{canonical_price:,.2f} {currency}" if canonical_price is not None else None)
            )
            subtitle = payload.subtitle if payload.subtitle is not None else current.get("card_subtitle")
            if subtitle is None and offer:
                subtitle = f"-{offer['discount_pct']:.0f}% OFF · descuento verificado"
            image = payload.image_url or current.get("card_image_url") or current["image_url"] or ((current["image_gallery"] or [None])[0])
            url = payload.product_url or current.get("card_product_url") or current["affiliate_url"] or current["product_url"]
            score = payload.opportunity_score if payload.opportunity_score is not None else (current.get("card_opportunity_score") if current.get("card_opportunity_score") is not None else current["opportunity_score"])
            cur.execute(
                """
                UPDATE published_cards
                SET title=%s, subtitle=%s, price_display=%s, image_url=%s, product_url=%s,
                    sale_price=%s, cost_price=NULL, profit_amount=NULL, profit_margin_pct=NULL,
                    opportunity_score=%s, footer=%s, accent=%s, is_published=%s,
                    published_at=CASE WHEN %s THEN NOW() ELSE published_at END,
                    updated_at=NOW()
                WHERE id=%s
                RETURNING id, is_published
                """,
                (
                    payload.title or current["card_title"] or current["title"],
                    subtitle,
                    payload.price_display or current.get("card_price_display") or price_display,
                    image,
                    url,
                    canonical_price,
                    score,
                    payload.footer if payload.footer is not None else current.get("card_footer"),
                    payload.accent if payload.accent is not None else current.get("card_accent"),
                    payload.is_published,
                    payload.is_published,
                    publication_id,
                ),
            )
            result = cur.fetchone()
            if not result:
                raise HTTPException(status_code=404, detail="Publicación no encontrada")
            metadata = current.get("source_metadata") if isinstance(current.get("source_metadata"), dict) else {}
            overrides = dict(metadata.get("admin_card_overrides") or {})
            for field in ("title", "subtitle", "price_display", "image_url", "product_url", "opportunity_score", "footer", "accent"):
                value = getattr(payload, field)
                if value is not None:
                    overrides[field] = value
            if overrides:
                cur.execute(
                    """
                    UPDATE products
                    SET source_metadata = jsonb_set(
                        COALESCE(source_metadata, '{}'::jsonb),
                        '{admin_card_overrides}',
                        %s::jsonb,
                        TRUE
                    )
                    WHERE id = %s
                    """,
                    (json.dumps(overrides, ensure_ascii=False), current["product_id"]),
                )
            cur.execute(
                "DELETE FROM admin_publication_drafts WHERE publication_id = %s",
                (publication_id,),
            )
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


@router.delete("/publications/{publication_id}", dependencies=[Depends(require_admin)])
def delete_publication(publication_id: int):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM published_cards WHERE id = %s RETURNING id, product_id",
                (publication_id,),
            )
            deleted = cur.fetchone()
            if not deleted:
                raise HTTPException(status_code=404, detail="Tarjeta no encontrada")
            cur.execute(
                "UPDATE products SET storefront_excluded = TRUE WHERE id = %s",
                (deleted["product_id"],),
            )
        conn.commit()
        return {"id": publication_id, "product_id": deleted["product_id"], "status": "deleted"}
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.post("/publications/{publication_id}/telegram", dependencies=[Depends(require_admin)])
def publish_publication_telegram(publication_id: int):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT pc.id, pc.product_id, pc.title, pc.subtitle, pc.price_display,
                       pc.image_url, pc.product_url
                FROM published_cards pc
                JOIN products p ON p.id = pc.product_id
                WHERE pc.id = %s AND pc.is_published = TRUE AND p.is_active = TRUE
                  {PUBLIC_CARD_QUALITY_FILTER}
                """,
                (publication_id,),
            )
            publication = cur.fetchone()
        if not publication:
            raise HTTPException(status_code=409, detail="Publica la tarjeta en la tienda antes de enviarla a Telegram.")
        base = os.getenv("PUBLIC_STORE_URL", "https://central-7ykr.vercel.app").rstrip("/")
        slug = unicodedata.normalize("NFKD", publication["title"] or "").encode("ascii", "ignore").decode().lower()
        slug = re.sub(r"[^a-z0-9]+", "-", slug).strip("-")[:90] or "producto"
        publication["store_url"] = f"{base}/producto/{slug}-{publication['product_id']}"
        send_telegram_publication(publication)
        return {"status": "sent", "channel": "telegram", "publication_id": publication_id}
    except HTTPException:
        raise
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    finally:
        conn.close()
