import inspect
from pathlib import Path as _Path
import sys as _sys

_APP_DIR = _Path(__file__).resolve().parent
_PA_ROOT = _APP_DIR.parent
for _entry in (str(_PA_ROOT), str(_APP_DIR)):
    if _entry not in _sys.path:
        _sys.path.insert(0, _entry)

import hashlib
import html
import json
import math
import os
import re
import time
from urllib.parse import parse_qs, quote, urlencode, urlparse, urlunparse

import requests

from url_import import detect_platform, import_url
from radar_store import get_products as get_radar_products, get_status as get_radar_status, save_products
from product_sources import (
    ALLOWED_CATEGORIES,
    enrich_product,
    _is_placeholder_title,
    _is_placeholder_image_url,
    _category as _infer_category,
)

POLL_INTERVAL = int(os.getenv("TELEGRAM_POLL_INTERVAL", "10"))
API_BASE = "https://api.telegram.org"
ALLOWED_PLATFORMS = {"amazon", "aliexpress"}
BAD_IMAGE_RE = re.compile(
    r"(\.svg($|\?)|01rrzVoKd5L|enlace-de-la-imagen\.jpg|placeholder|example\.com)",
    re.I,
)


def _env(name, default=""):
    target = name.replace("\u00a0", "").strip().casefold()
    for key, candidate in os.environ.items():
        if (
            key.replace("\u00a0", "").strip().casefold() == target
            and candidate is not None
            and str(candidate).strip()
        ):
            return str(candidate).strip()
    return default


def _token():
    return _env("TELEGRAM_BOT_TOKEN") or _env("BOT_TOKEN") or _env("TELEGRAM_TOKEN")


def _allowed_chat(chat_id):
    if _env("TELEGRAM_OPEN_ACCESS", "true").lower() in ("1", "true", "yes"):
        return True
    configured = (_env("TELEGRAM_CHAT_ID"), _env("TELEGRAM_ALLOWED_CHAT_IDS"))
    allowed = {
        item.strip()
        for value in configured
        if value and value not in {"*", "auto", "0"}
        for item in value.split(",")
        if item.strip()
    }
    return (not allowed) or (str(chat_id).strip() in allowed)


def _send(token, chat_id, text, reply_markup=None):
    try:
        body = {
            "chat_id": chat_id,
            "text": text[:4096],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            body["reply_markup"] = reply_markup
        r = requests.post(f"{API_BASE}/bot{token}/sendMessage", json=body, timeout=10)
        payload = r.json()
        if not r.ok or not isinstance(payload, dict) or payload.get("ok") is not True:
            print(f"[telegram-bot] send rejected: HTTP {r.status_code}")
            return False
        return True
    except (requests.RequestException, ValueError) as exc:
        print(f"[telegram-bot] send error: {type(exc).__name__}")
        return False


def _score_text(value):
    try:
        score = float(value)
        return f"{score:.1f}" if math.isfinite(score) else "N/D"
    except (TypeError, ValueError, OverflowError):
        return "N/D"


def _is_http_url(value):
    try:
        parsed = urlparse(str(value or "").strip())
        return parsed.scheme in ("http", "https") and bool(parsed.hostname)
    except ValueError:
        return False


def _safe_ingestion_error(value):
    message = str(value or "").strip()
    message = re.sub(
        r"(?i)(token|api[_-]?key|secret|password|authorization)(\s*[=:]\s*)[^\s&,;]+",
        r"\1\2[oculto]",
        message,
    )
    message = re.sub(r"https?://[^\s]+", "[URL]", message)
    return html.escape(message[:180] or "Error sin detalle")


def _product_link(value):
    url = str(value or "").strip()
    return url if len(url) <= 1000 and _is_http_url(url) else None


def _has_product_image(product):
    gallery = product.get("image_gallery") if isinstance(product, dict) else None
    if not isinstance(gallery, (list, tuple)):
        gallery = []
    usable = lambda v: bool(
        _product_link(v)
        and not _is_placeholder_image_url(v)
        and not BAD_IMAGE_RE.search(str(v))
    )
    return bool(usable(product.get("image_url")) or any(usable(v) for v in gallery))


def _store_link():
    base = _env("PUBLIC_STORE_URL", "https://central-7ykr.vercel.app").rstrip("/")
    return f"{base}/tienda"


def _normalize_affiliate_url(url: str, platform: str) -> str:
    clean = str(url or "").strip()
    if platform == "amazon":
        tag = _env("AMAZON_PARTNER_TAG", "jh0c35-20")
        if tag:
            parsed = urlparse(clean)
            qs = parse_qs(parsed.query)
            if "tag" not in qs:
                qs["tag"] = [tag]
                clean = urlunparse(parsed._replace(query=urlencode(qs, doseq=True)))
    return clean


def _fallback_image_for_category(category: str) -> str:
    cat = str(category or "otros").strip().lower()
    fallbacks = {
        "tecnologia": "https://images.unsplash.com/photo-1505740420928-5e560c06d30e?w=800",
        "hogar": "https://images.unsplash.com/photo-1583847268964-b28dc8f51f92?w=800",
        "calzado": "https://images.unsplash.com/photo-1542291026-7eec264c27ff?w=800",
        "ropa": "https://images.unsplash.com/photo-1521572267360-ee0c2909d518?w=800",
        "accesorios": "https://images.unsplash.com/photo-1523275335684-37898b6baf30?w=800",
        "deportes": "https://images.unsplash.com/photo-1517838277536-f5f99be501cd?w=800",
        "belleza": "https://images.unsplash.com/photo-1522337360788-8b13dee7a37e?w=800",
        "bienestar": "https://images.unsplash.com/photo-1544367567-0f2fcb009e0b?w=800",
        "juguetes": "https://images.unsplash.com/photo-1596461404969-9ae70f2830c1?w=800",
        "oficina": "https://images.unsplash.com/photo-1497215728101-856f4ea42174?w=800",
        "motos": "https://images.unsplash.com/photo-1558981806-ec527fa84c39?w=800",
        "ferreteria": "https://images.unsplash.com/photo-1504148455328-c376907d081c?w=800",
        "moda": "https://images.unsplash.com/photo-1445205170230-053b83016050?w=800",
        "otros": "https://images.unsplash.com/photo-1526170375885-4d8ecf77b99f?w=800",
    }
    return fallbacks.get(cat, fallbacks["otros"])


def _publish_to_store(products):
    from marketplace_ingestion import _is_publication_eligible
    candidates = [item for item in products or [] if _is_publication_eligible(item)]
    if not candidates:
        return {"published": 0, "errors": []}
    publish_url = _env("STORE_PUBLISH_URL", "").strip()
    if not publish_url:
        return {"published": 0, "errors": ["STORE_PUBLISH_URL no está configurada; el producto queda en Radar."]}
    publish_token = _env("STORE_PUBLISH_TOKEN", "").strip()
    published = 0
    errors = []
    for product in candidates:
        platform = str(product.get("platform") or "").strip().lower()
        link = _product_link(product.get("affiliate_url") or product.get("product_url"))
        payload = {
            "external_id": product.get("external_id"),
            "platform": platform,
            "category": product.get("category"),
            "title": _clean_tg_text(product.get("title") or ""),
            "product_url": product.get("product_url") or link,
            "affiliate_url": _normalize_affiliate_url(link, platform),
            "price": product.get("price"),
            "previous_price": product.get("previous_price"),
            "currency": product.get("currency"),
            "image_url": product.get("image_url"),
            "status": "published",
        }
        try:
            headers = {"Content-Type": "application/json"}
            if publish_token:
                headers["Authorization"] = f"Bearer {publish_token}"
            response = requests.post(publish_url, json=payload, headers=headers, timeout=15)
            if response.ok:
                published += 1
            else:
                errors.append(f"HTTP {response.status_code}")
        except requests.RequestException as exc:
            errors.append(type(exc).__name__)
    return {"published": published, "errors": errors}



def _enqueue_url_first(url, category=None, title=None, price=None, image_url=None, currency=None):
    platform = detect_platform(url)
    norm_url = _normalize_affiliate_url(url, platform)
    cat = (category or "otros").strip().lower()
    if cat not in ALLOWED_CATEGORIES:
        cat = "otros"
    field_sources = {}
    if title:
        field_sources["title"] = "user"
    if price is not None:
        field_sources["price"] = "user"
    if currency:
        field_sources["currency"] = "user"
    if image_url:
        field_sources["image_url"] = "user"
    record = {
        "external_id": hashlib.sha1(norm_url.encode("utf-8")).hexdigest()[:16],
        "platform": platform,
        "category": cat,
        "title": (title or f"Producto pendiente {platform}")[:220],
        "product_url": url,
        "affiliate_url": norm_url,
        "price": price,
        "currency": str(currency or "").strip().upper() or None,
        "image_url": image_url if image_url and not BAD_IMAGE_RE.search(str(image_url)) else None,
        "source_metadata": {
            "import_method": "url_first_manual",
            "metadata_source": "user_queue",
            "enrichment_status": "partial",
            "field_sources": field_sources,
            "manual_fields": list(field_sources),
        },
    }
    saved = save_products([record])
    return saved[0] if saved else record


def _competitive_admin_lines(p) -> str:
    if not isinstance(p, dict):
        return ""
    meta = p.get("source_metadata") if isinstance(p.get("source_metadata"), dict) else {}
    parts = []
    for label, key in (("Nivel", "competitive_tier"), ("Marca", "detected_brand")):
        val = p.get(key) or meta.get(key)
        if val:
            parts.append(f"{label}: {val}")
    specs = p.get("detected_specs") or meta.get("detected_specs") or []
    if isinstance(specs, list) and specs:
        parts.append("Specs: " + ", ".join(str(s) for s in specs[:4]))
    field_sources = meta.get("field_sources") if isinstance(meta.get("field_sources"), dict) else {}
    comm = p.get("estimated_commission_cop")
    if comm is None:
        comm = meta.get("estimated_commission_cop")
    if field_sources.get("estimated_commission_cop") in {"affiliate_program", "user"}:
        try:
            if float(comm or 0) > 0:
                parts.append(f"Comisión verificada: ${float(comm):,.0f} COP")
        except (TypeError, ValueError):
            pass
    return "\n" + " · ".join(parts) if parts else ""


def _format_product(p):
    p = dict(p) if not isinstance(p, dict) else p
    metadata = p.get("source_metadata") if isinstance(p.get("source_metadata"), dict) else {}
    field_sources = metadata.get("field_sources") if isinstance(metadata.get("field_sources"), dict) else {}
    verified_sources = {"public_product_page", "user"}
    title = html.escape(_clean_tg_text(p.get("title") or "Producto sin título")[:90])
    price = p.get("price", p.get("current_price"))
    if field_sources.get("price") not in verified_sources or field_sources.get("currency") not in verified_sources:
        price = None
    currency_value = str(p.get("currency") or "").upper()
    currency = html.escape(currency_value if field_sources.get("currency") in verified_sources and currency_value not in {"", "UNK", "N/D"} else "N/D")
    platform = html.escape(str(p.get("platform") or "N/D")[:40])
    category = html.escape(str(p.get("category") or "N/D")[:40])
    rating_value = p.get("rating") if field_sources.get("rating") in verified_sources else None
    reviews_value = p.get("reviews_count") if field_sources.get("reviews_count") in verified_sources else None
    sales_value = p.get("sales_estimate") if field_sources.get("sales_estimate") in verified_sources else None
    rating = html.escape(str(rating_value if rating_value is not None else "N/D")[:20])
    reviews = html.escape(str(reviews_value if reviews_value is not None else "N/D")[:20])
    sales = html.escape(str(sales_value if sales_value is not None else "N/D")[:20])
    demand_known = any(value is not None for value in (rating_value, reviews_value, sales_value))
    try:
        trend_known = int(p.get("price_history_points") or metadata.get("price_history_points") or 0) >= 2
    except (TypeError, ValueError):
        trend_known = False
    discount = p.get("discount_pct")
    previous_price = p.get("previous_price")
    if not isinstance(discount, (int, float)) or not (
        field_sources.get("price") in verified_sources
        and field_sources.get("currency") in verified_sources
        and trend_known
    ):
        discount = None
    advertised_discount = p.get("advertised_discount_pct")
    if not isinstance(advertised_discount, (int, float)) or not (
        field_sources.get("price") in verified_sources
        and field_sources.get("previous_price") in verified_sources
        and field_sources.get("currency") in verified_sources
    ):
        advertised_discount = None
    url = _product_link(p.get("affiliate_url") or p.get("product_url")) or _store_link()
    seller = p.get("seller") if isinstance(p.get("seller"), dict) else {}
    seller_name = str(p.get("seller_name") or seller.get("name") or "").strip()
    seller_url = _product_link(p.get("seller_url") or seller.get("url"))
    description = " ".join(str(p.get("description") or "").split())
    missing_raw = list(p.get("missing_fields") or [])
    missing_labels = {"title": "título", "price": "precio", "currency": "moneda", "image_url": "imagen", "category": "categoría", "previous_price": "precio anterior"}
    missing = [missing_labels.get(str(field), str(field)) for field in missing_raw]
    if price is None and "precio verificado" not in missing:
        missing.append("precio verificado")
    if currency == "N/D" and "moneda verificada" not in missing:
        missing.append("moneda verificada")
    if not _has_product_image(p) and "imágenes" not in missing:
        missing.append("imágenes")
    if not seller_name and "vendedor" not in missing:
        missing.append("vendedor")
    price_text = "N/D"
    if price is not None:
        try:
            price_text = f"$ {float(price):,.0f} {currency}" if currency == "COP" else f"$ {float(price):,.2f} {currency}"
        except (TypeError, ValueError):
            price_text = "N/D"
    opportunity = _score_text(p.get("opportunity_score")) if p.get("opportunity_score") is not None else "N/D"
    price_score = _score_text(p.get("price_score")) if p.get("price_score") is not None else "N/D"
    demand_score = _score_text(p.get("demand_score")) if demand_known and p.get("demand_score") is not None else "N/D"
    trend_score = _score_text(p.get("trend_score")) if trend_known and p.get("trend_score") is not None else "N/D"
    status_map = {
        "verified": "Verificado",
        "published": "Publicado en tienda",
    }
    status = status_map.get(p.get("status"), "Pendiente de verificación")
    lines = [
        f"<b>{title}</b>",
        f"Precio: {price_text}",
        *([f"Descuento observado por Radar: -{float(discount):.1f}%"] if discount is not None else []),
        *([f"Descuento anunciado por la tienda: -{float(advertised_discount):.1f}% (referencia $ {float(previous_price):,.2f} {currency})"] if advertised_discount is not None and previous_price else []),
        f"Oportunidad: {opportunity}/100",
        f"Modelo: descuento observado {price_score}, demanda {demand_score}, tendencia {trend_score}",
        f"Rating: {rating} | Reseñas: {reviews} | Ventas: {sales}",
        f"Plataforma: {platform} | Categoría: {category}",
        f"Estado: {status}",
    ]
    if seller_name:
        seller_text = html.escape(seller_name[:80])
        if seller_url:
            seller_text = f'<a href="{html.escape(seller_url, quote=True)}">{seller_text}</a>'
        lines.append(f"Vendedor: {seller_text}")
    if description:
        lines.append(html.escape(description[:300]))
    if missing:
        lines.append("<b>Datos faltantes:</b> " + html.escape(", ".join(dict.fromkeys(missing))))
    if url:
        lines.append(f'<a href="{html.escape(url, quote=True)}">Ver producto</a>')
    comp_extra = _competitive_admin_lines(p)
    if comp_extra:
        lines.append(comp_extra.strip("\n"))
    return "\n".join(lines)


def _send_product(token, chat_id, product):
    url = _product_link(product.get("affiliate_url") or product.get("product_url"))
    reply_markup = (
        {"inline_keyboard": [[{"text": "Abrir producto original", "url": url}]]}
        if url
        else None
    )
    return _send(token, chat_id, _format_product(product), reply_markup=reply_markup)


def _send_imported(token, chat_id, product_id, payload, score, header):
    if isinstance(payload, dict) and payload.get("queued"):
        link = _product_link(payload.get("url"))
        msg = (
            header
            + "\n"
            + "Guardado en Radar; no se publica hasta completar la verificación: "
            + (
                f'<a href="{html.escape(link, quote=True)}">{html.escape(payload["url"][:120])}</a>'
                if link
                else html.escape(str(payload.get("url") or ""))
            )
            + ("\\n" + html.escape(str(payload.get("reason") or "")) if payload.get("reason") else "")
        )
        return _send(token, chat_id, msg)
    if isinstance(payload, dict) and payload.get("product_url") and payload.get("platform"):
        if not _send(token, chat_id, header):
            return False
        return _send_product(token, chat_id, payload)
    score_text = (
        f"Score: {float(score):.1f}/100"
        if score is not None
        else "Score pendiente: completa precio y categoría con /agregar"
    )
    link = _product_link(payload.get("affiliate_url") or payload.get("product_url"))
    message = (
        header
        + "\n"
        + html.escape(str(payload.get("title") or "Producto")[:250])
        + "\n"
        + "Plataforma: "
        + html.escape(str(payload.get("platform") or "url"))
        + "\n"
        + score_text
        + "\n"
        + (
            f'<a href="{html.escape(link, quote=True)}">Abrir producto original</a>'
            if link
            else "Enlace original no disponible"
        )
    )
    return _send(token, chat_id, message)


def _add_url(argument, title=None):
    parts = [part.strip() for part in (argument or "").split("|")]
    if not parts or not parts[0]:
        return None, "Falta la URL. Uso: /agregar URL o /agregar categoría|URL|precio|título|imagen|moneda", None
    if parts[0].lower() in ALLOWED_CATEGORIES:
        category = parts[0].lower()
        if len(parts) < 2 or not parts[1]:
            return None, "Incluye la URL después de la categoría.", None
        url, details = parts[1], parts[2:]
    else:
        category, url, details = None, parts[0], parts[1:]
    if not _is_http_url(url):
        return None, "URL inválida.", None
    try:
        detect_platform(url)
    except ValueError:
        return None, "Solo se admiten enlaces de Amazon y AliExpress.", None
    try:
        price = float(details[0].replace(",", ".")) if details and details[0] else None
        if price is not None and (not math.isfinite(price) or price <= 0):
            return None, "El precio debe ser mayor que cero.", None
    except ValueError:
        return None, "El precio debe ser numérico.", None
    manual_title = title or (details[1] if len(details) > 1 and details[1] else None)
    manual_img = details[2] if len(details) > 2 and details[2] else None
    manual_curr = details[3] if len(details) > 3 and details[3] else None
    try:
        product = import_url(url, category, title=manual_title, price=price, image_url=manual_img, currency=manual_curr)
        try:
            product = enrich_product(product)
        except Exception as exc:
            metadata = dict(product.get("source_metadata") or {})
            metadata["enrichment_error"] = type(exc).__name__
            product["source_metadata"] = metadata
        product["product_url"] = product.get("product_url") or url
        product["affiliate_url"] = _normalize_affiliate_url(product.get("affiliate_url") or product["product_url"], product.get("platform") or "amazon")
        saved = save_products([product])
        payload = saved[0] if saved else product
        from marketplace_ingestion import _is_publication_eligible
        if _is_publication_eligible(payload):
            publication = _publish_to_store([payload])
            if publication["published"]:
                return payload.get("external_id") or "SAVED", payload, None
            reason = "; ".join(publication["errors"]) or "No se confirmó la publicación en la tienda."
        else:
            missing = payload.get("missing_fields") or (payload.get("source_metadata") or {}).get("missing_fields") or []
            reason = "Datos pendientes de verificación: " + (", ".join(missing) if missing else "descuento real superior al 40 % no verificado")
        return "QUEUED", {"queued": True, "url": url, "product": payload, "reason": reason}, None
    except Exception as exc:
        print(f"[telegram-bot] _add_url fallback: {type(exc).__name__}")
        try:
            record = _enqueue_url_first(url, category, manual_title, price, manual_img, manual_curr)
            return "QUEUED", {"queued": True, "url": url, "product": record, "reason": "Pendiente de enriquecimiento."}, None
        except Exception as storage_exc:
            return None, f"No se pudo guardar en Radar ({type(storage_exc).__name__}).", None



def _search_and_publish(token, chat_id, query: str, platforms=("amazon", "aliexpress")):
    from marketplace_ingestion import search_and_import
    raw = " ".join((query or "").split())[:120]
    if not raw:
        return _send(token, chat_id, "Uso: /buscar término o /descubrir categoría|término")
    if "|" in raw:
        maybe_category, term = raw.split("|", 1)
        category = maybe_category.strip().lower()
        q = term.strip()
        if category not in ALLOWED_CATEGORIES or not q:
            return _send(token, chat_id, "Formato inválido. Usa /descubrir categoría|término.")
    else:
        q = raw
        category = _infer_category(None, q) or "otros"
    asin_match = re.match(r"^[A-Z0-9]{10}$", q, re.I)
    ali_match = re.match(r"^\d{10,18}$", q)
    if _is_http_url(q) or asin_match or ali_match:
        target_url = q
        if asin_match:
            target_url = f"https://www.amazon.com/dp/{q.upper()}"
        elif ali_match:
            target_url = f"https://www.aliexpress.com/item/{q}.html"
        result_id, payload, score = _add_url(target_url)
        if result_id:
            header = "<b>URL registrada en Radar</b>" if isinstance(payload, dict) and payload.get("queued") else "<b>Producto verificado y publicado</b>"
            return _send_imported(token, chat_id, result_id, payload, score, header)
        return _send(token, chat_id, "<b>No se pudo registrar el producto</b>\n" + html.escape(str(payload)))
    try:
        result = search_and_import(
            q,
            limit=int(os.getenv("CENTRAL_BOT_PUBLISH_LIMIT", "8")),
            category=category,
            platforms=platforms,
        )
    except Exception as exc:
        return _send(token, chat_id, f"No se pudo buscar en Amazon/AliExpress ({type(exc).__name__}).")
    products = result.get("products") or []
    errors = result.get("errors") or []
    published = int(result.get("published") or 0)
    pending = int(result.get("pending_verification") or 0)
    lines = [
        "<b>Búsqueda directa Amazon / AliExpress</b>",
        f"Consulta: {html.escape(q)} | Categoría: <code>{html.escape(category)}</code>",
        f"Encontrados: {len(products)} | Publicados en tienda: {published}",
        f"Verificados: {int(result.get('verified') or 0)} | Pendientes: {pending}",
    ]
    if errors:
        lines.append("Errores: " + "; ".join(_safe_ingestion_error(error) for error in errors[:4]))
    if not products and not errors:
        if result.get("status") == "rejected":
            lines.append("Se recibieron enlaces, pero ninguno correspondía a una ficha de producto válida.")
        else:
            lines.append("La búsqueda terminó sin fichas de producto.")
    elif not products and errors:
        lines.append("La búsqueda no pudo completarse; revisa los errores indicados. No se registró como búsqueda vacía.")
    if not _send(token, chat_id, "\n".join(lines)):
        return False
    for product in products[:8]:
        if not _send_product(token, chat_id, product):
            return False
    return True



def _product_images(product):
    return []


def _top_products(limit=25):
    return get_radar_products(limit=limit)


def _search_products(term, limit=int(os.getenv("CENTRAL_BOT_SEARCH_LIMIT", "50"))):
    return get_radar_products(query=term, limit=limit)


def _clean_tg_text(val):
    s = str(val or "")
    s = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), s)
    s = html.unescape(s)
    return " ".join(s.split())


def _handle(token, chat_id, text):
    match = re.match(r"^\s*/\s*([a-zA-Z_]+)(?:@\w+)?(?:\s+(.*))?$", text or "")
    if match:
        command = "/" + match.group(1).lower()
        argument = (match.group(2) or "").strip()
    else:
        command, _, argument = (text or "").partition(" ")
        command = command.lower().strip()

    if not command.startswith("/"):
        url_match = re.search(r"https?://[^\s<>]+", text or "", re.I)
        if not url_match:
            return _send(token, chat_id, "Envía una URL real (Amazon/AliExpress) o usa /help.")
        candidate = url_match.group(0).rstrip(".,;)")
        title = re.sub(
            r"^[\s:–—-]+|[\s:–—-]+$",
            "",
            (text[:url_match.start()] + " " + text[url_match.end():]).strip(),
        )[:500] or None
        if title:
            title = re.sub(r"^He encontrado esto en AliExpress:\s*", "", title, flags=re.I).strip() or None
        result, payload, score = _add_url(candidate, title=title)
        if result is None:
            return _send(token, chat_id, "<b>No pude encolar el enlace</b>\n" + html.escape(str(payload)))
        header = "<b>URL registrada en Radar</b>" if isinstance(payload, dict) and payload.get("queued") else "<b>Producto verificado y publicado</b>"
        return _send_imported(token, chat_id, result, payload, score, header)

    if command in ("/start", "/help"):
        return _send(
            token,
            chat_id,
            "<b>Central Radar — búsqueda directa en Amazon y AliExpress</b>\n"
            "/agregar URL — registra un enlace; publica solo si verifica datos y descuento superior al 40 %\n"
            "/rellenar [categoría] — descubre productos y conserva los pendientes\n"
            "/top — busca oportunidades en Amazon y AliExpress\n"
            "/buscar término — busca en ambas plataformas\n"
            "/descubrir categoría|término — también acepta /descubrir hogar\n"
            "/estado — conteo, última ejecución y errores de Radar",
        )

    if command in ("/agregar", "/producto", "/inyectar"):
        result, payload, score = _add_url(argument)
        if result is None:
            return _send(token, chat_id, "<b>Error</b>\n" + html.escape(str(payload)))
        header = "<b>URL registrada</b>" if isinstance(payload, dict) and payload.get("queued") else "<b>Producto agregado y publicado</b>"
        return _send_imported(token, chat_id, result, payload, score, header)

    if command == "/rellenar":
        from marketplace_ingestion import DISCOVERY_QUERIES, run_marketplace_ingestion
        categories = [argument.strip().lower()] if argument else None
        discovery_categories = {category for category, _ in DISCOVERY_QUERIES}
        if categories and categories[0] not in discovery_categories:
            return _send(token, chat_id, "Categoría no disponible para /rellenar. Usa una de estas: " + ", ".join(sorted(discovery_categories)) + ".")
        try:
            result = run_marketplace_ingestion(
                target_per_platform=int(os.getenv("CENTRAL_REFILL_TARGET", "5")),
                categories=categories,
            )
            lines = ["<b>Resultado de Central Radar</b>"]
            for platform in ("amazon", "aliexpress"):
                item = result.get(platform) or {}
                status = str(item.get("status") or "N/D")
                errors = item.get("errors") or []
                lines.append(
                    f"{'AliExpress' if platform == 'aliexpress' else 'Amazon'}: "
                    f"recibidos {int(item.get('received') or 0)}, "
                    f"guardados en Radar {int(item.get('saved_to_radar') or 0)}, "
                    f"verificados {int(item.get('verified_and_saved') or 0)}, "
                    f"pendientes {int(item.get('pending_public_verification') or 0)}, "
                    f"publicados {int(item.get('published') or 0)}, "
                    f"estado {html.escape(status)}"
                )
                if status == "empty":
                    lines.append("  Sin fichas públicas de producto en este ciclo.")
                elif status == "rejected":
                    lines.append("  Los enlaces encontrados no eran fichas de producto válidas.")
                elif status == "error":
                    lines.append("  La fuente falló; el error se conserva para /estado.")
                if errors:
                    lines.extend(f"  • {_safe_ingestion_error(error)}" for error in errors[:3])
            lines.append("Los productos incompletos permanecen pendientes y no se publican.")
            return _send(token, chat_id, "\n".join(lines))
        except Exception as exc:
            print(f"[telegram-bot] refill error: {type(exc).__name__}")
            return _send(token, chat_id, f"No se pudo ejecutar Radar ({type(exc).__name__}). Revisa el estado del almacenamiento.")



    if command == "/top":
        limit = int(os.getenv("CENTRAL_BOT_TOP_LIMIT", "10"))
        return _search_and_publish(token, chat_id, "best sellers", platforms=("amazon", "aliexpress"))

    if command in ("/buscar", "/search"):
        if not argument:
            return _send(token, chat_id, "Uso: /buscar término")
        return _search_and_publish(token, chat_id, argument, platforms=("amazon", "aliexpress"))

    if command == "/amazon":
        q = argument if argument else "amazon"
        return _search_and_publish(token, chat_id, q, platforms=("amazon",))

    if command == "/aliexpress":
        q = argument if argument else "aliexpress"
        return _search_and_publish(token, chat_id, q, platforms=("aliexpress",))

    if command in ("/descubrir", "/discover"):
        if not argument:
            return _send(token, chat_id, "Uso: /descubrir categoría|término o /descubrir categoría (ej. /descubrir hogar)")
        from marketplace_ingestion import DISCOVERY_QUERIES
        category_queries = {category: queries for category, queries in DISCOVERY_QUERIES}
        category = argument.strip().lower()
        if "|" not in argument and category in category_queries:
            queries = category_queries[category]
            query = queries[0] if isinstance(queries, (list, tuple)) else queries
            argument = f"{category}|{query}"
        return _search_and_publish(token, chat_id, argument, platforms=("amazon", "aliexpress"))

    if command == "/estado":
        try:
            status = get_radar_status()
        except Exception as exc:
            return _send(token, chat_id, f"No se pudo leer el almacenamiento de Radar ({type(exc).__name__}).")
        last = status.get("last_run") or {}
        lines = [
            "<b>Estado Central Radar</b>",
            f"Productos: {status.get('total', 0)} | Verificados: {status.get('verified', 0)} | Pendientes: {status.get('pending', 0)}",
            f"Amazon: {status.get('amazon', 0)} | AliExpress: {status.get('aliexpress', 0)}",
            f"Última ejecución: {html.escape(str(last.get('finished_at') or 'Sin ejecuciones'))}",
            f"Resultado: {html.escape(str(last.get('status') or 'N/D'))}",
        ]
        errors = last.get("errors") or []
        if errors:
            lines.extend(f"• {_safe_ingestion_error(error)}" for error in errors[:2])
        return _send(token, chat_id, "\n".join(lines))

    return _send(token, chat_id, "Usa /help.")


def run_bot():
    if _env("ENABLE_TELEGRAM_POLLING", "false").lower() not in ("true", "1", "yes"):
        print("[telegram-bot] polling deshabilitado; el webhook en Vercel recibe mensajes.")
        return
    token = _token()
    if not token or not (_env("TELEGRAM_CHAT_ID") or _env("CHAT_ID")):
        print("[telegram-bot] faltan TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID.")
        return
    offset = None
    while True:
        try:
            params = {"timeout": 25}
            if offset is not None:
                params["offset"] = offset
            resp = requests.get(
                f"{API_BASE}/bot{token}/getUpdates",
                params=params,
                timeout=35,
            )
            resp.raise_for_status()
            data = resp.json()
            for upd in data.get("result", []):
                uid = upd.get("update_id")
                if isinstance(uid, int):
                    offset = uid + 1
                msg = upd.get("message") or {}
                chat_id = (msg.get("chat") or {}).get("id")
                text = msg.get("text") or ""
                if chat_id is not None and _allowed_chat(chat_id) and text:
                    _handle(token, chat_id, text)
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else "?"
            time.sleep(20 if status == 409 else 5)
        except Exception as exc:
            print(f"[telegram-bot] polling error: {type(exc).__name__}")
            time.sleep(5)
            