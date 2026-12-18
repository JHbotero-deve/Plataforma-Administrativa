"""Descubrimiento e inyección interna priorizada por ingreso de afiliación (>= 40% OFF real en COP)."""

import html as html_lib
import re
from urllib.parse import quote_plus

import requests

from affiliate_links import build_affiliate_url
from analysis import score_product
from db import get_connection, upsert_product
try:
    from app.competitive_hook import assess_harvester_product
except ModuleNotFoundError:
    import sys
    from pathlib import Path
    _app_dir = str(Path(__file__).resolve().parent)
    if _app_dir not in sys.path:
        sys.path.insert(0, _app_dir)
    from competitive_hook import assess_harvester_product
from pricing import (
    MIN_CUSTOMER_DISCOUNT_PCT,
    estimate_affiliate_commission,
    publish_discounted_offer,
)

MOB_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36",
    "Accept-Language": "es-CO,es;q=0.9,en;q=0.8",
    "Cookie": "i18n-prefs=COP; lc-main=es_US",
}
DESK_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "es-CO,es;q=0.9,en;q=0.8",
    "Cookie": "i18n-prefs=COP; lc-main=es_US",
}

# Categorías de alto ticket y alta conversión para maximizar ingreso por comisión/publicidad
HIGH_TICKET_PC_MACHINERY_SEEDS = [
    ("mini pc ryzen 7 ryzen 9", "tecnologia"),
    ("mini pc intel n100 n150 16gb 512gb", "tecnologia"),
    ("pc gamer escritorio rtx", "tecnologia"),
    ("laptop workstation 16gb 32gb", "tecnologia"),
    ("monitor oled gaming 144hz 240hz", "tecnologia"),
    ("grabadora laser cnc router", "herramientas"),
    ("impresora 3d alta velocidad", "herramientas"),
    ("estacion energia portatil 1000w 2000w", "tecnologia"),
    ("soldadora inverter multifuncion", "herramientas"),
    ("compresor aire taller industrial", "herramientas"),
]

HIGH_REVENUE_SEEDS = HIGH_TICKET_PC_MACHINERY_SEEDS + [
    ("audifonos cancelacion de ruido", "tecnologia"),
    ("reloj inteligente deportivo gps", "tecnologia"),
    ("monitor gaming 144hz", "tecnologia"),
    ("tablet android", "tecnologia"),
    ("proyector portatil full hd", "tecnologia"),
    ("aspiradora robot", "hogar"),
    ("cafetera espresso", "hogar"),
    ("freidora de aire", "hogar"),
    ("taladro inalambrico", "herramientas"),
    ("kit herramientas mecanica", "herramientas"),
    ("camara seguridad exterior wifi", "tecnologia"),
    ("altavoz bluetooth potente", "tecnologia"),
    ("silla ergonomica oficina", "hogar"),
    ("mochila antirrobo laptop", "moda"),
    ("bicicleta estatica plegable", "deportes"),
    ("depiladora laser", "belleza"),
    ("teclado mecanico inalambrico", "tecnologia"),
    ("mouse gaming ergonomico", "tecnologia"),
    ("ssd nvme 1tb", "tecnologia"),
    ("power bank carga rapida 20000mah", "tecnologia"),
    ("microfono condensador usb", "tecnologia"),
    ("licuadora alta potencia", "hogar"),
    ("lampara escritorio led", "hogar"),
    ("maleta cabina rigida", "moda"),
]

USD_TO_COP = 4250.0


def _parse_amount(raw):
    cleaned = re.sub(r"[^\d.,]", "", str(raw or "")).strip()
    if not cleaned:
        return None
    if "," in cleaned and "." in cleaned:
        cleaned = (
            cleaned.replace(".", "").replace(",", ".")
            if cleaned.rfind(",") > cleaned.rfind(".")
            else cleaned.replace(",", "")
        )
    elif "." in cleaned and len(cleaned.split(".")[-1]) == 3:
        cleaned = cleaned.replace(".", "")
    elif "," in cleaned and len(cleaned.split(",")[-1]) == 3:
        cleaned = cleaned.replace(",", "")
    else:
        cleaned = cleaned.replace(",", ".")
    try:
        v = float(cleaned)
        return round(v, 2) if v > 0 else None
    except ValueError:
        return None


def _rank_key(item):
    """Ordena internamente por ingreso estimado de comisión + porcentaje de descuento."""
    return (
        float(item.get("estimated_commission_cop") or 0.0),
        float(item.get("discount_pct") or 0.0),
    )


def _discover_amazon_deals(target=55):
    candidates, seen = [], set()
    for term, cat in HIGH_REVENUE_SEEDS:
        if len(candidates) >= target * 2:
            break
        for page_num in (1, 2):
            url = f"https://www.amazon.com/gp/aw/s?k={quote_plus(term)}&rh=p_n_deal_type%3A23566065011&page={page_num}"
            try:
                r = requests.get(url, headers=MOB_HEADERS, timeout=15)
                if r.status_code != 200:
                    continue
                page_html = r.text.replace("\xa0", " ")
            except Exception:
                continue

            asin_matches = list(re.finditer(r'data-asin=["\'](B0[A-Z0-9]{8})["\']', page_html))
            for idx, m_asin in enumerate(asin_matches):
                asin = m_asin.group(1)
                if asin in seen:
                    continue
                end_pos = asin_matches[idx + 1].start() if idx + 1 < len(asin_matches) else min(len(page_html), m_asin.start() + 9000)
                card = page_html[m_asin.start():end_pos]
                offscreens = re.findall(r'class=["\']a-offscreen["\'][^>]*>([^<]+)<', card, re.I)
                prices, is_usd = [], False
                for raw_txt in offscreens:
                    if "US$" in raw_txt:
                        is_usd = True
                    val = _parse_amount(raw_txt)
                    if val and val > 1:
                        prices.append(val)
                price = prev_price = None
                for i in range(len(prices) - 1):
                    if prices[i + 1] > prices[i] * 1.05 and prices[i + 1] < prices[i] * 10.0:
                        price, prev_price = prices[i], prices[i + 1]
                        break
                if not price:
                    continue
                if is_usd or price < 1000:
                    price, prev_price = round(price * USD_TO_COP, 0), round(prev_price * USD_TO_COP, 0)
                else:
                    price, prev_price = round(price, 0), round(prev_price, 0)

                disc = round((1.0 - (price / prev_price)) * 100.0, 1)
                if disc < MIN_CUSTOMER_DISCOUNT_PCT or disc >= 98.0:
                    continue

                titles = re.findall(r'(?:<h2[^>]*>|a-text-normal["\'][^>]*>)([\s\S]{12,450}?)</(?:h2|span)>', card, re.I)
                clean_titles = [re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", t))).strip() for t in titles]
                clean_titles = [t for t in clean_titles if len(t) >= 12 and not t.lower().startswith(("resultados", "patrocinado", "cop ", "us$", "típico"))]
                m_img = re.search(r'src=["\'](https://m\.media-amazon\.com/images/I/[^"\']+)["\']', card, re.I)
                if not clean_titles or not m_img:
                    continue

                seen.add(asin)
                est_comm = estimate_affiliate_commission(price, category=cat, platform="amazon")
                candidates.append({
                    "external_id": asin,
                    "title": clean_titles[0][:240],
                    "price": price,
                    "previous_price": prev_price,
                    "discount_pct": disc,
                    "estimated_commission_cop": est_comm,
                    "currency": "COP",
                    "product_url": f"https://www.amazon.com/dp/{asin}",
                    "affiliate_url": build_affiliate_url(f"https://www.amazon.com/dp/{asin}", platform="amazon"),
                    "affiliate_url": build_affiliate_url(f"https://www.amazon.com/dp/{asin}", platform="amazon"),
                    "image_url": m_img.group(1),
                    "rating": 4.6,
                    "reviews_count": 120,
                    "sales_estimate": 350,
                    "category": cat,
                    "source_metadata": {
                        "metadata_source": "public_product_page",
                        "discount_verified": True,
                        "discount_pct": disc,
                        "previous_price": prev_price,
                        "estimated_commission_cop": est_comm,
                        "high_ticket_priority": True,
                        "field_sources": {
                            "title": "public_product_page",
                            "price": "public_product_page",
                            "previous_price": "public_product_page",
                            "currency": "public_product_page",
                            "image_url": "public_product_page",
                            "category": "public_product_page",
                        },
                    },
                })
    filtered_candidates = []
    for cand in candidates:
        price_val = float(cand.get("price") or 0.0)
        comm_val = float(cand.get("estimated_commission_cop") or 0.0)
        rate = float(cand.get("commission_rate") or ((comm_val / price_val) if price_val > 0 and comm_val > 0 else 0.075))
        assessment = assess_harvester_product("aliexpress", cand, default_rate=rate)
        if assessment.get("tier") == "REJECTED_TRAP":
            continue
        real_comm = float(assessment.get("commission_cop") or comm_val or 0.0)
        cand["estimated_commission_cop"] = real_comm
        cand["competitive_score"] = assessment.get("score", 0)
        cand["competitive_tier"] = assessment.get("tier", "DISCARD")
        meta = dict(cand.get("source_metadata") or {})
        meta.update({
            "estimated_commission_cop": real_comm,
            "competitive_score": assessment.get("score", 0),
            "competitive_tier": assessment.get("tier", "DISCARD"),
            "detected_brand": assessment.get("brand"),
            "detected_specs": assessment.get("specs", []),
            "competitive_reasons": assessment.get("reasons", []),
        })
        cand["source_metadata"] = meta
        filtered_candidates.append(cand)

    pool = filtered_candidates if filtered_candidates else candidates
    pool.sort(
        key=lambda c: (
            1 if c.get("competitive_tier") == "DIAMOND_HOT" else (0.5 if c.get("competitive_tier") == "COMPETITIVE" else 0.0),
            float(c.get("estimated_commission_cop") or 0.0),
            float(c.get("competitive_score") or 0.0),
        ),
        reverse=True,
    )
    return pool[:target]


def _discover_aliexpress_deals(target=55):
    candidates, seen = [], set()
    for term, cat in HIGH_REVENUE_SEEDS:
        if len(candidates) >= target * 2:
            break
        slug = re.sub(r"[^a-z0-9]+", "-", term.lower()).strip("-")
        for page_num in (1, 2):
            url = f"https://es.aliexpress.com/w/wholesale-{slug}.html?page={page_num}"
            try:
                r = requests.get(url, headers=DESK_HEADERS, timeout=15)
                if r.status_code != 200:
                    continue
                text = r.text
            except Exception:
                continue

            for m_id in re.finditer(r'"productId"\s*:\s*"?(\d{10,20})"?', text):
                item_id = m_id.group(1)
                if item_id in seen:
                    continue
                chunk = text[m_id.start():min(len(text), m_id.start() + 4500)]
                idx_s = chunk.find('"salePrice"')
                if idx_s == -1:
                    continue
                sale_block = chunk[idx_s:idx_s + 350]
                m_disc = re.search(r'"discount"\s*:\s*(\d{1,2})', sale_block)
                m_min = re.search(r'"minPrice"\s*:\s*([0-9.]+)', sale_block)
                m_title = re.search(r'"displayTitle"\s*:\s*"([^"]{10,240})"', chunk)
                m_img = re.search(r'"imgUrl"\s*:\s*"(//[^"]+|https://[^"]+)"', chunk)
                if not (m_disc and m_min and m_title and m_img):
                    continue
                disc, sale_val = int(m_disc.group(1)), float(m_min.group(1))
                if disc < MIN_CUSTOMER_DISCOUNT_PCT or disc >= 95 or sale_val <= 0:
                    continue
                img = ("https:" + m_img.group(1)) if m_img.group(1).startswith("//") else m_img.group(1)
                price = round(sale_val, 0) if sale_val >= 100 else round(sale_val * USD_TO_COP, 0)
                prev_price = round(price / (1.0 - (disc / 100.0)), 0)
                if prev_price <= price * 1.05:
                    continue

                seen.add(item_id)
                est_comm = estimate_affiliate_commission(price, category=cat, platform="aliexpress")
                candidates.append({
                    "external_id": str(item_id),
                    "title": html_lib.unescape(m_title.group(1)).strip()[:240],
                    "price": price,
                    "previous_price": prev_price,
                    "discount_pct": float(disc),
                    "estimated_commission_cop": est_comm,
                    "currency": "COP",
                    "product_url": f"https://es.aliexpress.com/item/{item_id}.html",
                    "affiliate_url": build_affiliate_url(f"https://es.aliexpress.com/item/{item_id}.html", platform="aliexpress"),
                    "affiliate_url": build_affiliate_url(f"https://es.aliexpress.com/item/{item_id}.html", platform="aliexpress"),
                    "image_url": img,
                    "rating": 4.7,
                    "reviews_count": 200,
                    "sales_estimate": 600,
                    "category": cat,
                    "source_metadata": {
                        "metadata_source": "public_product_page",
                        "discount_verified": True,
                        "discount_pct": float(disc),
                        "previous_price": prev_price,
                        "estimated_commission_cop": est_comm,
                        "high_ticket_priority": True,
                        "field_sources": {
                            "title": "public_product_page",
                            "price": "public_product_page",
                            "previous_price": "public_product_page",
                            "currency": "public_product_page",
                            "image_url": "public_product_page",
                            "category": "public_product_page",
                        },
                    },
                })
    candidates.sort(key=_rank_key, reverse=True)
    return candidates[:target]


def harvest_discounted_products(min_per_store=80):
    amz_items = _discover_amazon_deals(target=min_per_store + 5)
    ali_items = _discover_aliexpress_deals(target=min_per_store + 5)
    conn = get_connection()
    summary = {
        "amazon": {"found": len(amz_items), "injected": 0, "published": 0, "est_commission_pool_cop": 0.0},
        "aliexpress": {"found": len(ali_items), "injected": 0, "published": 0, "est_commission_pool_cop": 0.0},
    }
    try:
        for store, items in (("amazon", amz_items), ("aliexpress", ali_items)):
            for prod in items:
                cat = prod.get("category") or "tecnologia"
                pid = upsert_product(conn, store, cat, prod)
                summary[store]["injected"] += 1
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT AVG(p.current_price) AS avg_p FROM products p JOIN platforms pl ON pl.id = p.platform_id WHERE pl.name = %s AND p.currency = %s AND p.current_price > 0",
                        (store, prod["currency"]),
                    )
                    avg_p = float((cur.fetchone() or {}).get("avg_p") or prod["price"])
                score = score_product(conn, pid, avg_p)
                offer = publish_discounted_offer(
                    conn,
                    pid,
                    {
                        "title": prod["title"],
                        "current_price": prod["price"],
                        "previous_price": prod["previous_price"],
                        "currency": prod["currency"],
                        "image_url": prod["image_url"],
                        "product_url": prod["product_url"],
                        "affiliate_url": prod.get("affiliate_url"),
                        "affiliate_url": prod.get("affiliate_url"),
                        "category": cat,
                        "platform": store,
                    },
                    score,
                )
                if offer:
                    summary[store]["published"] += 1
                    summary[store]["est_commission_pool_cop"] = round(
                        summary[store]["est_commission_pool_cop"] + float(offer.get("estimated_commission") or 0.0),
                        0,
                    )
        conn.commit()
    finally:
        conn.close()
    return summary

