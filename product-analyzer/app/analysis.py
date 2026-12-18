def compute_price_score(price: float, category_avg_price: float, previous_price=None) -> float:
    market_score = 50.0
    if category_avg_price and category_avg_price > 0:
        ratio = price / category_avg_price
        market_score = max(0, min(100, (2 - ratio) * 50))
    if previous_price is not None and previous_price > price > 0:
        prev_f = float(previous_price)
        verified_discount = min(1.0, (prev_f - float(price)) / prev_f / 0.5)
        market_score += (100 - market_score) * verified_discount * 0.4
    return round(max(0, min(100, market_score)), 2)


def compute_demand_score(rating, reviews_count, sales_estimate, commission_rate_pct=None) -> float:
    rating = float(rating or 0)
    reviews_count = float(reviews_count or 0)
    sales_estimate = float(sales_estimate or 0)
    if rating <= 0 and reviews_count <= 0 and sales_estimate <= 0:
        return 50.0

    rating_component = (rating / 5) * 40          # hasta 40 puntos
    reviews_component = min(reviews_count / 5, 30)  # hasta 30 puntos
    sales_component = min(sales_estimate / 10, 30)  # hasta 30 puntos

    demand_score = rating_component + reviews_component + sales_component
    try:
        commission_rate = float(commission_rate_pct or 0)
    except (TypeError, ValueError):
        commission_rate = 0
    if commission_rate > 0 and commission_rate <= 100:
        commission_score = min(100, commission_rate * 10)
        demand_score = demand_score * 0.8 + commission_score * 0.2
    return round(demand_score, 2)


def compute_trend_score(price_history: list) -> float:
    """price_history: lista de precios ordenada de más viejo a más nuevo."""
    if len(price_history) < 2:
        return 50.0  # sin histórico suficiente, score neutral

    first, last = float(price_history[0]), float(price_history[-1])
    if first == 0:
        return 50.0

    variation = (first - last) / first  # positivo si el precio bajó
    score = 50 + (variation * 100)
    return round(max(0, min(100, score)), 2)


def compute_opportunity_score(price_score, demand_score, trend_score, weights=(0.4, 0.4, 0.2)) -> float:
    w_price, w_demand, w_trend = weights
    return round(
        price_score * w_price + demand_score * w_demand + trend_score * w_trend, 2
    )


def score_product(conn, product_id: int, category_avg_price: float):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT current_price, previous_price, rating, reviews_count, sales_estimate, source_metadata "
            "FROM products WHERE id = %s", (product_id,)
        )
        p = cur.fetchone()

        cur.execute(
            "SELECT price FROM price_history WHERE product_id = %s "
            "ORDER BY recorded_at ASC", (product_id,)
        )
        history = [row["price"] for row in cur.fetchall()]

    field_sources = (p.get("source_metadata") or {}).get("field_sources") or {}
    verified_sources = {"public_product_page", "user"}
    rating = p["rating"] if field_sources.get("rating") in verified_sources else None
    reviews_count = p["reviews_count"] if field_sources.get("reviews_count") in verified_sources else None
    sales_source = field_sources.get("sales_estimate")
    sales_estimate = p["sales_estimate"] if sales_source in verified_sources | {"affiliate_api"} else None
    commission_rate = (p.get("source_metadata") or {}).get("commission_rate_pct") if field_sources.get("commission_rate") == "affiliate_api" else None
    previous_price = p["previous_price"] if field_sources.get("previous_price") in verified_sources else None
    price_score = compute_price_score(float(p["current_price"]), category_avg_price, previous_price)
    demand_score = compute_demand_score(rating, reviews_count, sales_estimate, commission_rate)
    trend_score = compute_trend_score(history)
    opportunity_score = compute_opportunity_score(price_score, demand_score, trend_score)

    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO product_scores (product_id, price_score, demand_score,
                trend_score, opportunity_score, calculated_at)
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

