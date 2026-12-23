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

from db import get_connection, upsert_product
from init_db import init_database
from pricing import publish_catalog_product
from url_import import import_url
from product_sources import (
    ALLOWED_CATEGORIES,
    enrich_product,
    _is_placeholder_title,
    _is_placeholder_image_url,
)

POLL_INTERVAL = int(os.getenv("TELEGRAM_POLL_INTERVAL", "3"))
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


def _queue_path() -> _Path:
    base = _env("TEMP") or _env("TMP") or "/tmp"
    return _Path(base) / "entradas_telegram.jsonl"


def _enqueue_url_first(
    url: str,
    category: str | None = None,
    title: str | None = None,
    price=None,
    image_url=None,
    currency=None,
) -> dict:
    platform = "aliexpress" if "aliexpress." in url.lower() else "amazon"
    norm_url = _normalize_affiliate_url(url, platform)
    cat = (category or "otros").strip().lower()
    if cat not in ALLOWED_CATEGORIES:
        cat = "otros"
    record = {
        "external_id": hashlib.sha1(norm_url.encode("utf-8")).hexdigest()[:16],
        "platform": platform,
        "category": cat,
        "title": (title or norm_url)[:220],
        "url": norm_url,
        "price": price,
        "currency": str(currency or "").strip().upper() or None,
        "image_url": image_url if (image_url and not BAD_IMAGE_RE.search(str(image_url))) else None,
        "source": "telegram_url_first",
    }
    qpath = _queue_path()
    qpath.parent.mkdir(parents=True, exist_ok=True)
    with qpath.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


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
    comm = p.get("estimated_commission_cop")
    if comm is None:
        comm = meta.get("estimated_commission_cop")
    try:
        if float(comm or 0) > 0:
            parts.append(f"Comisión est.: ${float(comm):,.0f} COP")
    except Exception:
        pass
    return "\n" + " · ".join(parts) if parts else ""


def _format_product(p):
    p = dict(p) if not isinstance(p, dict) else p
    title = html.escape(_clean_tg_text(p.get("title") or "Sin título")[:90])
    price = p.get("current_price")
    currency_value = str(p.get("currency") or "").upper()
    currency = html.escape(currency_value if currency_value not in {"", "UNK", "N/D"} else "N/D")
    platform = html.escape(str(p.get("platform") or "N/D")[:40])
    category = html.escape(str(p.get("category") or "N/D")[:40])
    metadata = p.get("source_metadata") or {}
    field_sources = metadata.get("field_sources") or {}
    verified_sources = {"public_product_page", "user"}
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
    url = _product_link(p.get("affiliate_url") or p.get("product_url")) or _store_link()
    seller_name = str(p.get("seller_name") or "").strip()
    seller_url = _product_link(p.get("seller_url"))
    description = " ".join(str(p.get("description") or "").split())

    missing = []
    if _is_placeholder_title(p.get("title")):
        missing.append("título real")
    if price is None:
        missing.append("precio")
    if not _has_product_image(p):
        missing.append("imágenes")
    if not seller_name:
        missing.append("vendedor")

    lines = [
        f"<b>{title}</b>",
        f"Precio: {('$ ' + f'{float(price):,.0f}' if currency == 'COP' else '$ ' + f'{float(price):,.2f}') + ' ' + currency if price is not None else 'N/D'}".strip(),
        *(
            [
                f"Descuento real: -{round((1.0 - float(price) / float(metadata['previous_price'])) * 100)}% (antes $ {float(metadata['previous_price']):,.0f} {currency})"
            ]
            if price is not None
            and metadata.get("previous_price")
            and float(metadata["previous_price"]) > float(price)
            else []
        ),
        f"Oportunidad estimada: {_score_text(p.get('opportunity_score'))}/100" + (" (provisional: faltan métricas verificadas)" if not (demand_known and trend_known) else ""),
        f"Modelo: precio {_score_text(p.get('price_score'))}, demanda {_score_text(p.get('demand_score')) if demand_known else 'N/D'}, tendencia {_score_text(p.get('trend_score')) if trend_known else 'N/D'}",
        f"Rating: {rating} | Reseñas: {reviews} | Ventas: {sales}",
        f"Plataforma: {platform} | Categoría: {category}",
    ]
    if seller_name:
        seller_text = html.escape(seller_name[:80])
        if seller_url:
            seller_text = f'<a href="{html.escape(seller_url, quote=True)}">{seller_text}</a>'
        lines.append(f"Vendedor: {seller_text}")
    if description:
        lines.append(html.escape(description[:300]))
    if metadata.get("catalog_status") == "stale":
        lines.append("<b>Estado:</b> precio pendiente de verificación en la tienda")
    if missing:
        lines.append("<b>Datos faltantes:</b> " + html.escape(", ".join(missing)))
    if url:
        lines.append(f'<a href="{html.escape(url, quote=True)}">Ver producto</a>')
    comp_extra = _competitive_admin_lines(p)
    if comp_extra:
        lines.append(comp_extra.strip("\n"))
    return "\n".join(lines)


def _send_product(token, chat_id, product):
    url = _store_link()
    reply_markup = (
        {"inline_keyboard": [[{"text": "🛒 Abrir Producto en Tienda", "url": url}]]}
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
            + "Guardado en cola URL-first (sin exigir API): "
            + (
                f'<a href="{html.escape(link, quote=True)}">{html.escape(payload["url"][:120])}</a>'
                if link
                else html.escape(str(payload.get("url") or ""))
            )
        )
        return _send(token, chat_id, msg)
    if isinstance(payload, dict) and payload.get("published_in_central") is not None:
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
        return (
            None,
            "Uso: /agregar URL (opcional: categoría|URL|precio|título|imagen|moneda)",
            None,
        )

    if parts[0].lower() in ALLOWED_CATEGORIES:
        category = parts[0].lower()
        if len(parts) < 2 or not parts[1]:
            return None, "Incluye la URL después de la categoría.", None
        url = parts[1]
        details = parts[2:]
    else:
        category = None
        url = parts[0]
        details = parts[1:]

    if not _is_http_url(url):
        return None, "URL inválida.", None

    price = None
    if details and details[0]:
        price = float(details[0].replace(",", "."))
        if not math.isfinite(price) or price <= 0:
            return None, "El precio debe ser mayor que cero.", None

    manual_title = title or (details[1] if len(details) > 1 and details[1] else None)
    manual_img = details[2] if len(details) > 2 and details[2] else None
    manual_curr = details[3] if len(details) > 3 and details[3] else None

    try:
        product = import_url(
            url,
            category,
            title=manual_title,
            price=price,
            image_url=manual_img,
            currency=manual_curr,
        )
        try:
            product = enrich_product(product)
        except Exception:
            pass
        cat = category or product.get("category") or "otros"
        product["product_url"] = _normalize_affiliate_url(
            product.get("product_url") or url,
            product.get("platform") or "amazon",
        )
        conn = get_connection()
        try:
            product_id = upsert_product(conn, product.get("platform") or "amazon", cat, product)
            offer = publish_catalog_product(conn, product_id, product)
            product["published_in_central"] = isinstance(offer, dict)
            return product_id, product, None
        finally:
            conn.close()
    except Exception as exc:
        print(f"[telegram-bot] _add_url fallback: {type(exc).__name__}")
        rec = _enqueue_url_first(
            url,
            category=category,
            title=manual_title,
            price=price,
            image_url=manual_img,
            currency=manual_curr,
        )
        return "QUEUED", {**rec, "queued": True}, None


def _search_external_candidates(query: str, platform: str, limit: int = 2):
    q = " ".join((query or "").split()).strip()
    if not q:
        return []
    candidates = []
    try:
        from marketplace_search import search_marketplace  # type: ignore

        rows = search_marketplace(q, platform=platform, limit=limit) or []
        for row in rows:
            if not isinstance(row, dict):
                continue
            url = _product_link(row.get("url") or row.get("product_url"))
            if not url:
                continue
            candidates.append(
                {
                    "title": str(row.get("title") or q)[:180],
                    "url": _normalize_affiliate_url(url, platform),
                    "price": row.get("price"),
                    "currency": row.get("currency") or ("USD" if platform == "amazon" else "COP"),
                    "image_url": row.get("image_url"),
                    "platform": platform,
                }
            )
    except Exception:
        pass

    if not candidates:
        if platform == "amazon":
            tag = _env("AMAZON_PARTNER_TAG", "jh0c35-20")
            search_url = f"https://www.amazon.com/s?k={quote(q)}" + (
                f"&tag={quote(tag)}" if tag else ""
            )
        else:
            search_url = (
                f"https://www.aliexpress.com/w/wholesale-{quote(q.replace(' ', '-'))}.html"
            )
        candidates.append(
            {
                "title": f"Búsqueda {platform}: {q}",
                "url": search_url,
                "price": None,
                "currency": "USD" if platform == "amazon" else "COP",
                "image_url": None,
                "platform": platform,
                "is_search_fallback": True,
            }
        )
    return candidates[:limit]


def _row_to_dict(row):
    if isinstance(row, dict):
        return dict(row)
    if isinstance(row, (tuple, list)):
        keys = (
            "title", "current_price", "currency", "product_url", "affiliate_url",
            "image_url", "image_gallery", "description", "source_metadata",
            "seller_name", "seller_url", "rating", "reviews_count",
            "sales_estimate", "platform", "category", "price_score",
            "demand_score", "trend_score", "opportunity_score",
        )
        return dict(zip(keys, row))
    return {}

def _search_and_publish(token, chat_id, query: str, platforms=("amazon", "aliexpress")):
    raw = " ".join((query or "").split())[:120]
    if not raw:
        return _send(token, chat_id, "Uso: /buscar [categoria|]producto  |  /amazon producto  |  /aliexpress producto")
    if "|" in raw:
        maybe_cat, rest = raw.split("|", 1)
        cat, q = maybe_cat.strip().lower(), rest.strip()
        if cat not in ALLOWED_CATEGORIES or not q:
            cat, q = "otros", raw
    else:
        q = raw
        terms = {
            "tecnologia": ("celular", "portatil", "laptop", "tablet", "audifono", "auricular", "computador", "teclado"),
            "ropa": ("camiseta", "pantalon", "chaqueta", "sudadera", "vestido", "ropa"),
            "calzado": ("zapato", "tenis", "bota", "sandalia", "calzado"),
            "accesorios": ("reloj", "bolso", "billetera", "gafas", "joya", "accesorio"),
            "hogar": ("cocina", "mueble", "organizador", "lampara", "hogar", "sarten"),
            "moda": ("moda", "gafas de sol"),
            "deportes": ("deporte", "fitness", "bicicleta", "gimnasio", "yoga"),
            "belleza": ("maquillaje", "cosmetico", "serum", "belleza", "skincare"),
            "bienestar": ("masaje", "bienestar", "cuidado personal"),
            "juguetes": ("juguete", "juego", "muneca", "lego"),
            "oficina": ("oficina", "papeleria", "escritorio", "mouse", "impresora"),
            "motos": ("moto", "casco", "motocicleta"),
            "ferreteria": ("herramienta", "taladro", "ferreteria", "destornillador"),
        }
        normalized = q.casefold()
        cat = next((name for name, words in terms.items() if any(word in normalized for word in words)), "otros")
    result = None
    error_detail = ""
    try:
        from marketplace_search import search_and_publish as mp_search_and_publish
        result = mp_search_and_publish(q, limit=int(os.getenv("CENTRAL_BOT_PUBLISH_LIMIT", "50")), category=cat)
    except Exception as exc:
        error_detail = type(exc).__name__
        print(f"[telegram-bot] marketplace search error: {error_detail}")
    if not isinstance(result, dict):
        result = {}
    verified = int(result.get("verified") or result.get("published") or 0)
    found = int(result.get("found") or 0)
    pending = int(result.get("pending_verification") or 0)
    store_url = html.escape(_store_link(), quote=True)
    if verified:
        msg = "\n".join([
            "<b>Búsqueda pública completada</b>",
            f"Consulta: {html.escape(q)}",
            f"Categoría: <code>{html.escape(cat)}</code>",
            f"Productos verificados y guardados: <b>{verified}</b>",
            f"Pendientes de verificación: {pending}",
            f'<a href="{store_url}">Abrir tienda</a>',
        ])
        return _send(token, chat_id, msg)
    queued_count = 0
    for plat in platforms:
        for cand in _search_external_candidates(q, plat, limit=int(os.getenv("CENTRAL_BOT_EXTERNAL_CANDIDATES", "10"))):
            if cand.get("is_search_fallback"):
                continue
            cand_url = _product_link(cand.get("url"))
            if cand_url:
                _enqueue_url_first(
                    cand_url,
                    category=cat,
                    title=cand.get("title"),
                    price=cand.get("price"),
                    image_url=cand.get("image_url"),
                    currency=cand.get("currency"),
                )
                queued_count += 1
    errors = result.get("errors") or []
    detail = "; ".join(str(error)[:100] for error in errors[:2]) or error_detail
    lines = [
        "<b>Sin verificación automática en vivo (sin bloquear el flujo)</b>",
        f"Consulta: {html.escape(q)} | Categoría: <code>{html.escape(cat)}</code>",
        f"Candidatos: {found} | Pendientes: {pending} | Encolados URL-first: <b>{queued_count}</b>",
    ]
    if detail:
        lines.append(f"Detalle: {html.escape(detail)}")
    lines.append("Envía un enlace directo de Amazon/AliExpress o ejecuta tu lote en <code>scripts/urls.txt</code> para publicar al instante.")
    lines.append(f'<a href="{store_url}">Abrir tienda</a>')
    return _send(token, chat_id, "\n".join(lines))
def _product_images(product):
    return []


def _top_products(limit=25):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.title, p.current_price, p.currency, p.product_url, p.affiliate_url, p.image_url, p.image_gallery,
                       p.description, p.source_metadata, seller.name AS seller_name, p.source_metadata->>'seller_url' AS seller_url,
                       p.rating, p.reviews_count, p.sales_estimate,
                       pl.name AS platform, c.name AS category,
                       COALESCE(s.price_score, 0) AS price_score,
                       COALESCE(s.demand_score, 0) AS demand_score,
                       COALESCE(s.trend_score, 0) AS trend_score,
                       (SELECT COUNT(*) FROM price_history ph WHERE ph.product_id = p.id) AS price_history_points,
                       COALESCE(s.opportunity_score, 0) AS opportunity_score
                FROM products p
                JOIN platforms pl ON pl.id = p.platform_id
                LEFT JOIN categories c ON c.id = p.category_id
                LEFT JOIN sellers seller ON seller.id = p.seller_id
                LEFT JOIN product_scores s ON s.product_id = p.id
                WHERE p.is_active = TRUE
                  AND p.product_url IS NOT NULL
                ORDER BY COALESCE(s.opportunity_score, 0) DESC, p.updated_at DESC
                LIMIT %s
                """,
                (limit,),
            )
            return cur.fetchall() or []
    finally:
        conn.close()


def _search_products(term, limit=int(os.getenv("CENTRAL_BOT_SEARCH_LIMIT", "50"))) :
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.title, p.current_price, p.currency, p.product_url, p.affiliate_url, p.image_url, p.image_gallery,
                       p.description, p.source_metadata, seller.name AS seller_name, p.source_metadata->>'seller_url' AS seller_url,
                       p.rating, p.reviews_count, p.sales_estimate,
                       pl.name AS platform, c.name AS category,
                       COALESCE(s.price_score, 0) AS price_score,
                       COALESCE(s.demand_score, 0) AS demand_score,
                       COALESCE(s.trend_score, 0) AS trend_score,
                       (SELECT COUNT(*) FROM price_history ph WHERE ph.product_id = p.id) AS price_history_points,
                       COALESCE(s.opportunity_score, 0) AS opportunity_score
                FROM products p
                JOIN platforms pl ON pl.id = p.platform_id
                LEFT JOIN categories c ON c.id = p.category_id
                LEFT JOIN sellers seller ON seller.id = p.seller_id
                LEFT JOIN product_scores s ON s.product_id = p.id
                WHERE p.is_active = TRUE
                  AND (p.title ILIKE %s OR COALESCE(c.name, '') ILIKE %s)
                ORDER BY COALESCE(s.opportunity_score, 0) DESC, p.updated_at DESC
                LIMIT %s
                """,
                (f"%{term}%", f"%{term}%", limit),
            )
            return cur.fetchall() or []
    finally:
        conn.close()



def _clean_tg_text(val):
    s = str(val or '')
    s = re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), s)
    s = html.unescape(s)
    return ' '.join(s.split())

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
        return _send_imported(token, chat_id, result, payload, score, "<b>URL recibida (URL-first)</b>")

    if command in ("/start", "/help"):
        return _send(
            token,
            chat_id,
            "<b>Central Radar — búsqueda pública automática sin claves de marketplace</b>\n"
            "/agregar URL — importación manual opcional\n"
            "/rellenar [categoría] — ejecuta descubrimiento de Amazon y AliExpress\n"
            "/top — mejores productos activos en Neon\n"
            "/buscar término — busca el catálogo y descubre en Amazon/AliExpress si no hay coincidencias\n"
            "/descubrir categoría|término — búsqueda de ambas plataformas\n"
            "/estado — conteo en Neon",
        )

    if command in ("/agregar", "/producto", "/inyectar"):
        result, payload, score = _add_url(argument)
        if result is None:
            return _send(token, chat_id, "<b>Error</b>\n" + html.escape(str(payload)))
        header = "<b>URL registrada</b>" if isinstance(payload, dict) and payload.get("queued") else "<b>Producto agregado</b>"
        return _send_imported(token, chat_id, result, payload, score, header)

    if command == "/rellenar":
        from marketplace_ingestion import run_marketplace_ingestion
        categories = [argument.strip().lower()] if argument else None
        if categories and categories[0] not in ALLOWED_CATEGORIES:
            return _send(token, chat_id, "Categoría no válida. Usa /help.")
        try:
            result = run_marketplace_ingestion(target_per_platform=int(os.getenv("CENTRAL_REFILL_TARGET", "100")), categories=categories)
            lines = ["<b>Descubrimiento ejecutado</b>"]
            for platform in ("amazon", "aliexpress"):
                item = result.get(platform) or {}
                status = str(item.get("status") or "N/D")
                errors = item.get("errors") or []
                lines.append(
                    f"{'AliExpress' if platform == 'aliexpress' else 'Amazon'}: recibidos {int(item.get('received') or 0)}, "
                    f"guardados {int(item.get('verified_and_saved') or 0)}, "
                    f"pendientes {int(item.get('pending_public_verification') or 0)}, "
                    f"estado {html.escape(status)}"
                )
                if status == "empty":
                    lines.append("  Sin resultados públicos para las consultas de este ciclo.")
                elif status == "error":
                    lines.append("  La consulta pública falló; revisa los errores siguientes.")
                elif status == "configuration_error":
                    lines.append("  El proveedor rechazó la configuración o el acceso.")
                if errors:
                    lines.append(f"  Errores: {len(errors)}")
                    lines.extend(f"  • {_safe_ingestion_error(error)}" for error in errors[:2])
            lines.append("El descubrimiento automático continúa cada dos horas.")
            return _send(token, chat_id, "\n".join(lines))
        except Exception as exc:
            print(f"[telegram-bot] refill error: {type(exc).__name__}")
            return _send(token, chat_id, f"No se pudo ejecutar el descubrimiento ({type(exc).__name__}). Revisa los registros del servicio.")

    if command == "/top":
        rows = _top_products(limit=int(os.getenv("CENTRAL_BOT_TOP_LIMIT", "50")))
        if not rows:
            return _send(token, chat_id, "Aún no hay productos activos con imagen limpia en Neon.")
        _send(token, chat_id, f"<b>Top Neon ({len(rows)})</b>")
        for idx, r in enumerate(rows, 1):
            item = _row_to_dict(r)
            if item:
                item["title"] = f"{idx}. {_clean_tg_text(item.get('title')) or 'Producto'}"
                _send_product(token, chat_id, item)
        return True

    if command in ("/buscar", "/search"):
        rows = _search_products(argument, limit=int(os.getenv("CENTRAL_BOT_SEARCH_LIMIT", "50")))
        if not rows:
            if not argument:
                return _send(token, chat_id, "Uso: /buscar término")
            return _search_and_publish(token, chat_id, argument)
        for r in rows:
            item = _row_to_dict(r)
            if item:
                _send_product(token, chat_id, item)
        return True

    if command == "/amazon":
        q = argument if argument else "amazon"
        return _search_and_publish(token, chat_id, q, platforms=("amazon",))

    if command == "/aliexpress":
        q = argument if argument else "aliexpress"
        return _search_and_publish(token, chat_id, q, platforms=("aliexpress",))

    if command in ("/descubrir", "/discover"):
        if not argument:
            return _send(token, chat_id, "Uso: /descubrir categoría|término (ej. /descubrir tecnologia|audifonos)")
        return _search_and_publish(token, chat_id, argument)

    if command == "/estado":
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COUNT(*) AS total,
                           COUNT(*) FILTER (WHERE is_active = TRUE) AS active,
                           COUNT(*) FILTER (WHERE is_active = FALSE) AS inactive
                    FROM products
                    """
                )
                c = cur.fetchone() or {}
            qpath = _queue_path()
            queued = sum(
                1
                for l in qpath.read_text(encoding="utf-8", errors="replace").splitlines()
                if l.strip() and not l.strip().startswith("#")
            ) if qpath.exists() else 0
            return _send(
                token,
                chat_id,
                f"<b>Estado Neon</b>\nTotal: {c.get('total', 0)} | Activos: {c.get('active', 0)} | Inactivos: {c.get('inactive', 0)}\nCola local: {queued}",
            )
        finally:
            conn.close()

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
            