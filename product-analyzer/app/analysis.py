import math


_VERIFIED_SOURCES = {"public_product_page", "user", "batch_ingest", "url_first_manual"}


def _safe_float(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError):
        return None


def compute_price_score(price: float, category_avg_price: float, previous_price=None) -> float:
    price_f = _safe_float(price)
    if price_f is None or price_f <= 0:
        return 0.0

    avg_f = _safe_float(category_avg_price)
    market_score = 50.0
    if avg_f and avg_f > 0:
        ratio = price_f / avg_f
        market_score = max(0.0, min(100.0, (2.0 - ratio) * 50.0))

    prev_f = _safe_float(previous_price)
    if prev_f is not None and prev_f > price_f:
        discount_pct = (prev_f - price_f) / prev_f
        verified_discount = min(1.0, discount_pct / 0.50)
        market_score += (100.0 - market_score) * verified_discount * 0.40

    return round(max(0.0, min(100.0, market_score)), 2)


def compute_demand_score(rating, reviews_count, sales_estimate) -> float:
    rating_f = _safe_float(rating)
    reviews_f = _safe_float(reviews_count) or 0.0
    sales_f = _safe_float(sales_estimate) or 0.0

    has_rating = rating_f is not None and rating_f > 0
    has_reviews = reviews_f > 0
    has_sales = sales_f > 0
    if not (has_rating or has_reviews or has_sales):
        return 50.0

    rating_component = (max(0.0, min(5.0, rating_f or 0.0)) / 5.0) * 40.0
    reviews_component = min(math.log10(reviews_f + 1.0) * 10.0, 30.0) if has_reviews else 0.0
    sales_component = min(math.log10(sales_f + 1.0) * 12.0, 30.0) if has_sales else 0.0

    # Si falta reseña/venta pero hay rating verificado, reescala suavemente sin castigar a 0.
    if has_rating and not has_reviews and not has_sales:
        return round(max(0.0, min(100.0, rating_component * 1.6 + 10.0)), 2)

    return round(max(0.0, min(100.0, rating_component + reviews_component + sales_component)), 2)


def compute_trend_score(price_history: list) -> float:
    """price_history: lista de precios ordenada de más viejo a más nuevo."""
    clean = [v for v in (_safe_float(x) for x in (price_history or [])) if v is not None and v > 0]
    if len(clean) < 2:
        return 50.0

    first, last = clean[0], clean[-1]
    variation = (first - last) / first  # positivo si el precio bajó
    score = 50.0 + (variation * 60.0)
    return round(max(0.0, min(100.0, score)), 2)


def compute_opportunity_score(
    price_score,
    demand_score,
    trend_score,
    weights=(0.4, 0.4, 0.2),
) -> float:
    w_price, w_demand, w_trend = weights
    total = w_price + w_demand + w_trend
    if total <= 0:
        w_price, w_demand, w_trend = 0.4, 0.4, 0.2
        total = 1.0
    score = (
        float(price_score) * w_price
        + float(demand_score) * w_demand
        + float(trend_score) * w_trend
    ) / total
    return round(max(0.0, min(100.0, score)), 2)


def score_product(conn, product_id: int, category_avg_price: float):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT current_price, previous_price, rating, reviews_count, sales_estimate, source_metadata "
            "FROM products WHERE id = %s",
            (product_id,),
        )
        p = cur.fetchone()
        if not p:
            raise ValueError(f"Producto {product_id} no encontrado.")

        cur.execute(
            "SELECT price FROM price_history WHERE product_id = %s ORDER BY recorded_at ASC",
            (product_id,),
        )
        history = [row["price"] for row in cur.fetchall()]

    meta = p.get("source_metadata") if isinstance(p.get("source_metadata"), dict) else {}
    field_sources = meta.get("field_sources") if isinstance(meta.get("field_sources"), dict) else {}

    def verified_val(col_name):
        src = field_sources.get(col_name)
        if src in _VERIFIED_SOURCES or src is None:
            return p.get(col_name)
        return None

    current_price = _safe_float(p.get("current_price"))
    if current_price is None or current_price <= 0:
        raise ValueError(f"Producto {product_id} sin precio válido para puntuar.")

    previous_price = verified_val("previous_price")
    if previous_price is None and _safe_float(meta.get("previous_price")):
        previous_price = meta.get("previous_price")

    price_score = compute_price_score(current_price, category_avg_price, previous_price)
    demand_score = compute_demand_score(
        verified_val("rating"),
        verified_val("reviews_count"),
        verified_val("sales_estimate"),
    )
    trend_score = compute_trend_score(history)
    opportunity_score = compute_opportunity_score(price_score, demand_score, trend_score)

    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO product_scores (
                product_id, price_score, demand_score,
                trend_score, opportunity_score, calculated_at
            )
            VALUES (%s, %s, %s, %s, %s, NOW())
            ON CONFLICT (product_id) DO UPDATE SET
                price_score = EXCLUDED.price_score,
                demand_score = EXCLUDED.demand_score,
                trend_score = EXCLUDED.trend_score,
                opportunity_score = EXCLUDED.opportunity_score,
                calculated_at = NOW();
            """,
            (product_id, price_score, demand_score, trend_score, opportunity_score),
        )
    conn.commit()
    return opportunity_score
