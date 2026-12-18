"""Compatibilidad: delega la inyección antigua al descubrimiento oficial verificado."""


def harvest_discounted_products(min_per_store=8):
    from marketplace_ingestion import run_marketplace_ingestion

    results = run_marketplace_ingestion(
        target_per_platform=min_per_store,
        min_discount_pct=40,
    )
    return {
        platform: {
            "found": item.get("received", 0),
            "injected": item.get("verified_and_saved", 0),
            "published": item.get("verified_and_saved", 0),
        }
        for platform, item in results.items()
    }
