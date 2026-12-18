import html
import os
from urllib.parse import urlsplit

import requests


def _env_value(*names):
    for name in names:
        normalized_name = name.replace("\u00a0", "").strip().casefold()
        for key, value in os.environ.items():
            normalized_key = key.replace("\u00a0", "").strip().casefold()
            if normalized_key == normalized_name and value and value.strip():
                return value.strip()
    return ""


def _config():
    return (
        _env_value("TELEGRAM_BOT_TOKEN", "BOT_TOKEN", "TELEGRAM_TOKEN"),
        _env_value("TELEGRAM_ALERT_CHAT_ID", "TELEGRAM_CHAT_ID", "CHAT_ID"),
    )


def _http_url(value):
    url = str(value or "").strip()
    try:
        parsed = urlsplit(url)
        if parsed.scheme in ("http", "https") and parsed.hostname:
            return url
    except ValueError:
        pass
    return None


def _post_telegram(token, method, payload, timeout):
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/{method}",
            json=payload,
            timeout=timeout,
        )
    except requests.RequestException as exc:
        print(f"[telegram] connection error: {type(exc).__name__}")
        return False

    try:
        result = response.json()
    except ValueError:
        result = {}

    if not response.ok or not isinstance(result, dict) or result.get("ok") is not True:
        print(f"[telegram] {method} rejected: HTTP {response.status_code}")
        return False
    return True


def send_telegram_alert(product_info):
    token, chat_id = _config()
    if not token or not chat_id:
        print("[telegram] Variables TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID no configuradas.")
        return False

    title = html.escape(str(product_info.get("title") or "Producto")[:120])
    raw_price = product_info.get("price", product_info.get("current_price"))
    raw_prev = product_info.get("previous_price")
    currency = html.escape(str(product_info.get("currency") or "COP").upper()[:12])
    try:
        p_num = float(raw_price)
        price = f"$ {p_num:,.0f} {currency}" if currency == "COP" else f"$ {p_num:,.2f} {currency}"
    except (TypeError, ValueError):
        price = html.escape(str(raw_price or "N/D")[:80])
    prev_line = None
    try:
        prev_num = float(raw_prev)
        if prev_num > float(raw_price):
            pct = round((1.0 - float(raw_price) / prev_num) * 100)
            prev_fmt = f"$ {prev_num:,.0f} {currency}" if currency == "COP" else f"$ {prev_num:,.2f} {currency}"
            prev_line = f"<b>Antes:</b> <s>{prev_fmt}</s> (-{pct}% OFF)"
    except (TypeError, ValueError):
        pass
    score = html.escape(str(product_info.get("score", product_info.get("opportunity_score", "N/D")))[:40])
    category = html.escape(str(product_info.get("category") or "N/D")[:100])
    platform = html.escape(str(product_info.get("platform") or "Central")[:80])
    url = _http_url(product_info.get("url") or product_info.get("product_url"))

    lines = [
        "<b>Oportunidad con descuento detectada</b>",
        f"<b>Producto:</b> {title}",
        f"<b>Precio oferta:</b> {price}",
    ]
    if prev_line:
        lines.append(prev_line)
    lines.extend([
        f"<b>Score:</b> {score}/100",
        f"<b>Plataforma:</b> {platform}",
        f"<b>Categoría:</b> {category}",
    ])
    if product_info.get("discount") is not None:
        discount = html.escape(str(product_info["discount"])[:20])
        lines.append(f"<b>Descuento:</b> {discount}%")
    if product_info.get("commission_rate") is not None:
        commission = html.escape(str(product_info["commission_rate"])[:20])
        lines.append(f"<b>Comisión afiliada:</b> {commission}%")
    if product_info.get("sales_estimate") is not None:
        sales = html.escape(str(product_info["sales_estimate"])[:20])
        lines.append(f"<b>Ventas últimos 30 días:</b> {sales}")
    if product_info.get("promo_code"):
        promo_code = html.escape(str(product_info["promo_code"])[:60])
        lines.append(f"<b>Cupón:</b> <code>{promo_code}</code>")
    if product_info.get("affiliate_link_generated") is False:
        lines.append("<b>Afiliación:</b> pendiente de configurar o generar.")
    if url:
        lines.append(f'<a href="{html.escape(url, quote=True)}">Ver producto</a>')

    return _post_telegram(
        token,
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": "\n".join(lines),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=10,
    )


def send_telegram_publication(publication):
    token, chat_id = _config()
    if not token or not chat_id:
        raise RuntimeError("Configura TELEGRAM_BOT_TOKEN y TELEGRAM_CHAT_ID")

    title = html.escape(str(publication.get("title") or "Producto")[:120])
    subtitle = html.escape(str(publication.get("subtitle") or "")[:100])
    description = html.escape(str(publication.get("description") or "")[:120])
    price = html.escape(str(publication.get("price_display") or "Consultar")[:60])
    seller = html.escape(str(publication.get("seller_name") or "Vendedor no informado")[:70])
    url = _http_url(publication.get("store_url") or publication.get("product_url"))
    seller_url = _http_url(publication.get("seller_url"))
    lines = [f"<b>{title}</b>"]
    if subtitle:
        lines.append(subtitle)
    if description:
        lines.append(description)
    lines.append(f"<b>Precio:</b> {price}")
    lines.append(f"<b>Vendedor:</b> {seller}")
    if url and len(url) <= 250:
        lines.append(f'<a href="{html.escape(url, quote=True)}">Ver producto</a>')
    if seller_url and len(seller_url) <= 160:
        lines.append(f'<a href="{html.escape(seller_url, quote=True)}">Tienda del vendedor</a>')
    caption = "\n".join(lines)
    if len(caption) > 4096:
        raise RuntimeError("La ficha supera el límite de texto de Telegram.")

    payload = {
        "chat_id": chat_id,
        "text": caption,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if not _post_telegram(token, "sendMessage", payload, timeout=15):
        raise RuntimeError("Telegram no pudo enviar la publicación.")
    return True


def send_store_sale_notification(order, invoice, items):
    token, chat_id = _config()
    if not token or not chat_id:
        return False

    currency = html.escape(str(order.get("currency") or "COP"))
    total = html.escape(str(order.get("total_amount") or "0"))
    profit = html.escape(str(order.get("estimated_profit") or "0"))
    lines = [
        "<b>Venta aprobada en Central</b>",
        f"<b>Pedido:</b> {html.escape(str(order.get('reference') or '—'))}",
        f"<b>Total:</b> {currency} {total}",
        f"<b>Utilidad bruta estimada:</b> {currency} {profit}",
        "<b>Productos:</b>",
    ]
    for item in items[:10]:
        lines.append(
            f"• {html.escape(str(item.get('product_title') or 'Producto'))} "
            f"× {int(item.get('quantity') or 0)}"
        )
    if len(items) > 10:
        lines.append(f"… y {len(items) - 10} productos más")
    lines.append(
        "Utilidad estimada antes de comisiones, impuestos, envíos y devoluciones."
    )
    return _post_telegram(
        token,
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": "\n".join(lines),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=15,
    )
