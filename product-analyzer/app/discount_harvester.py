"""Ingesta masiva basada exclusivamente en APIs oficiales y validación de catálogo."""
from marketplace_ingestion import run_marketplace_ingestion


def harvest_discounted_products(min_per_store=40):
    try:
        target = max(1, min(50, int(min_per_store)))
    except (TypeError, ValueError):
        target = 40
    results = run_marketplace_ingestion(target_per_platform=target)
    summary = {}
    for platform in ("amazon", "aliexpress"):
        item = results.get(platform) or {}
        summary[platform] = {
            "found": int(item.get("received") or 0),
            "injected": int(item.get("verified_and_saved") or 0),
            "published": int(item.get("published") or 0),
            "pending": int(item.get("pending_public_verification") or 0),
            "duplicates_skipped": int(item.get("duplicates_skipped") or 0),
            "status": item.get("status") or "unknown",
            "errors": item.get("errors") or [],
        }
    return summary
