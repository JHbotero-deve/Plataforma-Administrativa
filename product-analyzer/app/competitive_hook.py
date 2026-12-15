from app.competitive_analyzer import ProductCandidate, evaluate_competitive_product


def assess_harvester_product(store: str, prod: dict, default_rate: float = 0.075) -> dict:
    title = str(prod.get("title") or "")
    price = float(prod.get("price") or prod.get("current_price") or 0.0)
    prev_price = float(prod.get("previous_price") or price)
    rate = float(prod.get("commission_rate") or default_rate)
    sales = int(prod.get("sales_estimate") or prod.get("sales_count") or 0)
    rating_raw = float(prod.get("rating") or 0.0)
    rating_pct = rating_raw * 20.0 if 0 < rating_raw <= 5.0 else rating_raw

    candidate = ProductCandidate(
        platform=store,
        product_id=str(prod.get("product_id") or prod.get("id") or ""),
        title=title,
        current_price_cop=price,
        previous_price_cop=prev_price,
        commission_rate=rate,
        sales_count=sales,
        rating_pct=rating_pct,
        product_url=str(prod.get("affiliate_url") or prod.get("product_url") or ""),
        category=str(prod.get("category") or "tecnologia"),
    )
    return evaluate_competitive_product(candidate)
