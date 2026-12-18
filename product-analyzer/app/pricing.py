"""Validación de ofertas y estimación de comisión usando la tasa real del afiliado."""
import math
import os
from affiliate_links import build_affiliate_url
from product_sources import _is_placeholder_image_url, _is_placeholder_title

try:
    MIN_CUSTOMER_DISCOUNT_PCT = float(os.getenv("PROMOTION_MIN_DISCOUNT_PCT") or os.getenv("PROMOTION_MIN_DISCOUNT", "15"))
except ValueError:
    MIN_CUSTOMER_DISCOUNT_PCT = 15.0
if not 0 < MIN_CUSTOMER_DISCOUNT_PCT < 98:
    MIN_CUSTOMER_DISCOUNT_PCT = 15.0


def _commission_rate_percent(value):
    try:
        rate = float(str(value).strip().replace("%", ""))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(rate) or rate <= 0:
        return None
    if rate <= 1:
        rate *= 100
    return rate if rate <= 100 else None


def estimate_affiliate_commission(current_price, category=None, platform=None, commission_rate=None):
    """Calcula comisión solo cuando el marketplace entrega una tasa real."""
    try:
        price = float(current_price)
    except (TypeError, ValueError):
        return None
    rate = _commission_rate_percent(commission_rate)
    if not math.isfinite(price) or price <= 0 or rate is None:
        return None
    return round(price * rate / 100, 2)


def build_customer_offer(current_price, reference_price=None, min_discount_pct=MIN_CUSTOMER_DISCOUNT_PCT, category=None, platform=None, commission_rate=None):
    try:
        sale_price = float(current_price)
        reference = float(reference_price)
        min_disc = float(min_discount_pct)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(value) for value in (sale_price, reference, min_disc)):
        return None
    if sale_price <= 0 or reference <= 0 or sale_price >= reference or min_disc <= 0 or min_disc >= 98:
        return None
    real_discount_pct = round((reference - sale_price) / reference * 100.0, 2)
    if real_discount_pct < min_disc or real_discount_pct >= 98:
        return None
    rate = _commission_rate_percent(commission_rate)
    return {
        "sale_price": round(sale_price, 2),
        "reference_price": round(reference, 2),
        "discount_pct": real_discount_pct,
        "savings_amount": round(reference - sale_price, 2),
        "commission_rate_pct": rate,
        "estimated_commission": estimate_affiliate_commission(sale_price, commission_rate=rate),
    }


def publish_discounted_offer(conn, product_id, product, opportunity_score=None):
    with conn.cursor() as cur:
        cur.execute("SELECT storefront_excluded FROM products WHERE id = %s", (product_id,))
        exclusion = cur.fetchone()
    if exclusion and exclusion.get("storefront_excluded") is True:
        return None
    price = product.get("current_price")
    if price is None:
        price = product.get("price")
    prev_price = product.get("previous_price")
    if prev_price is None:
        prev_price = product.get("original_price")
    metadata = product.get("source_metadata") or {}
    commission_rate = product.get("commission_rate") or metadata.get("commission_rate_pct")
    offer = build_customer_offer(
        price,
        prev_price,
        category=product.get("category"),
        platform=product.get("platform"),
        commission_rate=commission_rate,
    )
    image = product.get("image_url") or product.get("image")
    if not offer or not product.get("title") or not image:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE published_cards SET is_published = FALSE, sale_price = NULL, cost_price = NULL, profit_amount = NULL, profit_margin_pct = NULL, price_display = NULL, updated_at = NOW() WHERE product_id = %s",
                (product_id,),
            )
        conn.commit()
        return None
    with conn.cursor() as cur:
        cur.execute("UPDATE products SET is_active = TRUE WHERE id = %s", (product_id,))
    currency = str(product.get("currency") or "COP").upper()
    price_display = f"$ {offer['sale_price']:,.0f} {currency}" if currency == "COP" else f"{offer['sale_price']:,.2f} {currency}"
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO published_cards (
                product_id, title, subtitle, price_display, image_url, product_url,
                sale_price, cost_price, profit_amount, profit_margin_pct,
                opportunity_score, footer, accent, is_published, published_at, updated_at
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,NULL,NULL,NULL,%s,%s,%s,TRUE,NOW(),NOW())
            ON CONFLICT (product_id) DO UPDATE SET
                title=EXCLUDED.title, subtitle=EXCLUDED.subtitle,
                price_display=EXCLUDED.price_display, image_url=EXCLUDED.image_url,
                product_url=EXCLUDED.product_url, sale_price=EXCLUDED.sale_price,
                cost_price=NULL, profit_amount=NULL, profit_margin_pct=NULL,
                opportunity_score=EXCLUDED.opportunity_score,
                footer=EXCLUDED.footer, is_published=TRUE,
                published_at=NOW(), updated_at=NOW()
            """,
            (
                product_id,
                product["title"],
                f"-{offer['discount_pct']:.0f}% OFF real en tienda",
                price_display,
                image,
                build_affiliate_url(product.get("affiliate_url") or product.get("product_url"), platform=product.get("platform")),
                offer["sale_price"],
                opportunity_score or 0,
                "Oferta verificada · precio real en tienda",
                "#b6f23a",
            ),
        )
    conn.commit()
    return offer


def publish_catalog_product(conn, product_id, product, opportunity_score=None, commit=True):
    """Publica productos externos a su precio real, sin inventar descuentos ni costes."""
    with conn.cursor() as cur:
        cur.execute("SELECT storefront_excluded FROM products WHERE id = %s", (product_id,))
        exclusion = cur.fetchone()
    if exclusion and exclusion.get("storefront_excluded") is True:
        return None
    title = str(product.get("title") or "").strip()
    image = product.get("image_url") or product.get("image")
    product_url = build_affiliate_url(product.get("affiliate_url") or product.get("product_url"), platform=product.get("platform"))
    metadata = product.get("source_metadata") or {}
    missing_fields = set(metadata.get("missing_fields") or [])
    if missing_fields.intersection({"title", "price", "currency", "image_url"}):
        return None
    if metadata.get("metadata_source") in {"url_only", "public_product_page", "public_product_page_empty"}:
        field_sources = metadata.get("field_sources") or {}
        verified = {"public_product_page", "user"}
        if any(field_sources.get(field) not in verified for field in ("title", "price", "currency", "image_url")):
            return None
    try:
        price = float(product.get("current_price") if product.get("current_price") is not None else product.get("price"))
    except (TypeError, ValueError):
        return None
    if _is_placeholder_title(title) or _is_placeholder_image_url(image) or not product_url or not math.isfinite(price) or price <= 0:
        return None
    currency = str(product.get("currency") or "").upper()
    if not currency or currency in {"UNK", "N/D"}:
        return None
    platform = str(product.get("platform") or "marketplace").replace("_", " ").title()
    with conn.cursor() as cur:
        cur.execute("UPDATE products SET is_active = TRUE WHERE id = %s", (product_id,))
        cur.execute("""
            INSERT INTO published_cards (
                product_id, title, subtitle, price_display, image_url, product_url,
                sale_price, cost_price, profit_amount, profit_margin_pct,
                opportunity_score, footer, accent, is_published, published_at, updated_at
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,NULL,NULL,NULL,%s,%s,%s,TRUE,NOW(),NOW())
            ON CONFLICT (product_id) DO UPDATE SET
                title=EXCLUDED.title, subtitle=EXCLUDED.subtitle,
                price_display=EXCLUDED.price_display, image_url=EXCLUDED.image_url,
                product_url=EXCLUDED.product_url, sale_price=EXCLUDED.sale_price,
                cost_price=NULL, profit_amount=NULL, profit_margin_pct=NULL,
                opportunity_score=EXCLUDED.opportunity_score,
                footer=EXCLUDED.footer, is_published=TRUE, updated_at=NOW()
        """, (
            product_id, title, f"Producto de {platform}",
            f"{price:,.2f} {currency}", image, product_url, price,
            opportunity_score or 0, "Precio de referencia del comercio · compra externa", "#b6f23a",
        ))
    if commit:
        conn.commit()
    return {"sale_price": price, "discount_pct": None, "publication_type": "catalog"}
