import math
from competitive_analyzer import ProductCandidate, evaluate_competitive_product

USD_TO_COP_DEFAULT = 4200.0


def _to_float(value, default: float = 0.0) -> float:
    if value is None or isinstance(value, bool):
        return default
    try:
        num = float(str(value).replace(",", "").strip())
        return num if math.isfinite(num) else default
    except (TypeError, ValueError):
        return default


def _to_int(value, default: int = 0) -> int:
    return int(_to_float(value, float(default)))


def assess_harvester_product(
    store: str,
    prod: dict,
    default_rate: float = 0.075,
    usd_to_cop: float = USD_TO_COP_DEFAULT,
) -> dict:
    data = prod if isinstance(prod, dict) else {}
    platform = str(store or data.get("platform") or "unknown").strip().lower()
    title = str(data.get("title") or "").strip()

    raw_price = data.get("price") if data.get("price") is not None else data.get("current_price")
    price = _to_float(raw_price, 0.0)
    prev_price = _to_float(data.get("previous_price"), price)

    currency = str(data.get("currency") or "COP").strip().upper()
    if currency == "USD" and 0 < price < 50_000:
        fx = _to_float(data.get("usd_to_cop"), usd_to_cop)
        price *= fx
        prev_price *= fx

    raw_rate = data.get("commission_rate")
    rate = _to_float(raw_rate, default_rate) if raw_rate is not None else _to_float(default_rate, 0.075)
    if rate > 1.0:
        rate = rate / 100.0

    sales = _to_int(
        data.get("sales_estimate") if data.get("sales_estimate") is not None else data.get("sales_count"),
        0,
    )

    rating_raw = _to_float(data.get("rating"), 0.0)
    if rating_raw <= 0:
        rating_pct = 0.0
    elif rating_raw <= 5.0:
        rating_pct = rating_raw * 20.0
    else:
        rating_pct = min(100.0, rating_raw)

    category = str(data.get("category") or "tecnologia").strip().lower() or "tecnologia"
    product_url = str(data.get("affiliate_url") or data.get("product_url") or data.get("url") or "").strip()

    candidate = ProductCandidate(
        platform=platform,
        product_id=str(data.get("product_id") or data.get("id") or "").strip(),
        title=title,
        current_price_cop=price,
        previous_price_cop=prev_price,
        commission_rate=rate,
        sales_count=sales,
        rating_pct=rating_pct,
        product_url=product_url,
        category=category,
    )
    return evaluate_competitive_product(candidate)
