"""Customer offer rules; validates real marketplace discounts (>=40%) and estimates affiliate commission."""

import math
import re

from affiliate_links import build_affiliate_url
from product_sources import _is_placeholder_image_url, _is_placeholder_title

MIN_CUSTOMER_DISCOUNT_PCT = 40.0
_BAD_IMAGE_RE = re.compile(
    r"(\.svg($|\?)|01rrzVoKd5L|placeholder|example\.com|enlace-de-la-imagen\.jpg)",
    re.I,
)

# Tasas de comisión referenciales por categoría para priorización interna de ingresos por afiliación
CATEGORY_COMMISSION_RATES = {
    "tecnologia": 0.05,
    "oficina": 0.055,
    "hogar": 0.07,
    "deportes": 0.07,
    "moda": 0.08,
    "ropa": 0.08,
    "calzado": 0.08,
    "accesorios": 0.075,
    "belleza": 0.08,
    "bienestar": 0.075,
    "herramientas": 0.06,
    "ferreteria": 0.06,
    "motos": 0.065,
    "juguetes": 0.07,
}


def _has_clean_image(image: str | None) -> bool:
    u = str(image or "").strip()
    if not u.startswith(("http://", "https://")):
        return False
    if _is_placeholder_image_url(u) or _BAD_IMAGE_RE.search(u):
        return False
    return True


def _format_price(amount: float, currency: str) -> str:
    curr = str(currency or "COP").upper()
    if curr == "COP":
        return f"$ {amount:,.0f} {curr}"
    return f"{amount:,.2f} {curr}"


def estimate_affiliate_commission(current_price, category=None, platform=None):
    """Calcula el ingreso interno estimado por conversión según precio y categoría."""
    try:
        price = float(current_price)
    except (TypeError, ValueError):
        return 0.0
    if price <= 0 or not math.isfinite(price):
        return 0.0
    cat_key = str(category or "").strip().lower()
    rate = CATEGORY_COMMISSION_RATES.get(cat_key, 0.06)
    if str(platform or "").strip().lower() == "aliexpress":
        rate = max(rate, 0.075)
    return round(price * rate, 2)


def build_customer_offer(
    current_price,
    reference_price=None,
    min_discount_pct=MIN_CUSTOMER_DISCOUNT_PCT,
    category=None,
    platform=None,
):
    """Valida que el producto tenga en la tienda un descuento real >= 40% sin alterar su precio real."""
    try:
        sale_price = float(current_price)
        reference = float(reference_price)
        min_disc = float(min_discount_pct)
    except (TypeError, ValueError):
        return None

    if not all(math.isfinite(value) for value in (sale_price, reference, min_disc)):
        return None
    if sale_price <= 0 or reference <= 0 or sale_price >= reference:
        return None

    if reference / sale_price > 15.0:
        return None

    real_discount_pct = round((reference - sale_price) / reference * 100.0, 2)
    if real_discount_pct < min_disc or real_discount_pct >= 90.0:
        return None

    est_comm = estimate_affiliate_commission(sale_price, category=category, platform=platform)
    return {
        "sale_price": round(sale_price, 2),
        "reference_price": round(reference, 2),
        "discount_pct": real_discount_pct,
        "savings_amount": round(reference - sale_price, 2),
        "estimated_commission": est_comm,
    }


def _unpublish_catalog_product(conn, product_id, commit=True):
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE published_cards SET is_published = FALSE, updated_at = NOW() WHERE product_id = %s",
            (product_id,),
        )
    if commit:
        conn.commit()


def publish_discounted_offer(conn, product_id, product, opportunity_score=None, commit=True):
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

    offer = build_customer_offer(
        price,
        prev_price,
        category=product.get("category"),
        platform=product.get("platform"),
    )
    title = str(product.get("title") or "").strip()
    image = product.get("image_url") or product.get("image")
    if not offer or not title or _is_placeholder_title(title) or not _has_clean_image(image):
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE published_cards
                SET is_published = FALSE, sale_price = NULL, cost_price = NULL,
                    profit_amount = NULL, profit_margin_pct = NULL, price_display = NULL,
                    updated_at = NOW()
                WHERE product_id = %s
                """,
                (product_id,),
            )
        if commit:
            conn.commit()
        return None

    currency = str(product.get("currency") or "COP").upper()
    price_display = _format_price(offer["sale_price"], currency)
    product_url = build_affiliate_url(
        product.get("affiliate_url") or product.get("product_url"),
        platform=product.get("platform"),
    )
    with conn.cursor() as cur:
        cur.execute("UPDATE products SET is_active = TRUE WHERE id = %s", (product_id,))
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
                title,
                f"-{offer['discount_pct']:.0f}% OFF real en tienda",
                price_display,
                image,
                product_url,
                offer["sale_price"],
                opportunity_score or 0,
                "Oferta verificada · precio real en tienda",
                "#b6f23a",
            ),
        )
    if commit:
        conn.commit()
    return offer


def publish_catalog_product(conn, product_id, product, opportunity_score=None, commit=True):
    """Publica únicamente ofertas externas con descuento real verificado de al menos 40%."""
    with conn.cursor() as cur:
        cur.execute("SELECT storefront_excluded FROM products WHERE id = %s", (product_id,))
        exclusion = cur.fetchone()
    if exclusion and exclusion.get("storefront_excluded") is True:
        return None

    platform_name = str(product.get("platform") or "").strip().lower()
    if platform_name not in {"amazon", "aliexpress"}:
        _unpublish_catalog_product(conn, product_id, commit)
        return None

    metadata = product.get("source_metadata") if isinstance(product.get("source_metadata"), dict) else {}
    overrides = metadata.get("admin_card_overrides") if isinstance(metadata.get("admin_card_overrides"), dict) else {}
    title = str(overrides.get("title") or product.get("title") or "").strip()
    image = overrides.get("image_url") or product.get("image_url") or product.get("image")
    product_url = build_affiliate_url(
        overrides.get("product_url") or product.get("affiliate_url") or product.get("product_url"),
        platform=product.get("platform"),
    )
    missing_fields = set(metadata.get("missing_fields") or [])
    if missing_fields.intersection({"title", "price", "currency", "image_url", "previous_price"}):
        _unpublish_catalog_product(conn, product_id, commit)
        return None

    if not title or _is_placeholder_title(title) or not _has_clean_image(image) or not product_url:
        _unpublish_catalog_product(conn, product_id, commit)
        return None

    try:
        raw_price = product.get("current_price") if product.get("current_price") is not None else product.get("price")
        price = float(raw_price)
    except (TypeError, ValueError):
        _unpublish_catalog_product(conn, product_id, commit)
        return None
    try:
        previous_price = float(product.get("previous_price"))
    except (TypeError, ValueError):
        previous_price = None

    currency = str(product.get("currency") or "").upper()
    if not currency or currency in {"UNK", "N/D"} or not math.isfinite(price) or price <= 0:
        _unpublish_catalog_product(conn, product_id, commit)
        return None

    offer = build_customer_offer(
        price,
        previous_price,
        category=product.get("category"),
        platform=product.get("platform"),
    )
    if not offer:
        _unpublish_catalog_product(conn, product_id, commit)
        return None
    is_verified_offer = True

    platform_label = str(product.get("platform") or "marketplace").replace("_", " ").title()
    price_display = str(overrides.get("price_display") or _format_price(price, currency))
    subtitle = str(overrides.get("subtitle") or (f"-{offer['discount_pct']:.0f}% OFF · {platform_label}" if is_verified_offer else f"Precio vigente · {platform_label}"))
    footer = str(overrides.get("footer") or ("Descuento verificado · compra directa en el comercio" if is_verified_offer else "Producto verificado · compra directa en el comercio"))
    accent = str(overrides.get("accent") or "#b6f23a")
    if overrides.get("opportunity_score") is not None:
        opportunity_score = overrides["opportunity_score"]
    with conn.cursor() as cur:
        cur.execute("UPDATE products SET is_active = TRUE WHERE id = %s", (product_id,))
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
                footer=EXCLUDED.footer, is_published=TRUE, updated_at=NOW()
            """,
            (
                product_id,
                title,
                subtitle,
                price_display,
                image,
                product_url,
                price,
                opportunity_score or 0,
                footer,
                accent,
            ),
        )
    if commit:
        conn.commit()
    return {
        "sale_price": price,
        "discount_pct": offer["discount_pct"],
        "estimated_commission": offer["estimated_commission"],
        "publication_type": "offer",
    }
