"""Búsqueda de marketplaces oficiales con verificación pública de cada URL."""

from db import get_connection
from marketplace_ingestion import search_and_import


def search_and_publish(query, limit: int = 8, category: str = "tecnologia"):
    clean_query = " ".join(str(query or "").split())[:120]
    if not clean_query:
        return {
            "status": "empty",
            "query": "",
            "found": 0,
            "verified": 0,
            "pending_verification": 0,
            "published": 0,
            "products": [],
            "errors": ["Escribe un término de búsqueda."],
        }

    result = search_and_import(clean_query, limit=limit, category=category)
    products = result.get("products") or []
    errors = list(result.get("errors") or [])
    verified = sum(1 for product in products if product.get("verified"))

    if verified:
        status = "completed"
    elif products:
        status = "pending_verification"
    elif errors:
        status = "error"
    else:
        status = "empty"

    return {
        "status": status,
        "query": clean_query,
        "category": (category or "tecnologia").strip().lower(),
        "found": len(products),
        "verified": verified,
        "pending_verification": len(products) - verified,
        "published": verified,
        "products": products,
        "errors": errors,
    }


def process_marketplace_search_requests(limit: int = 2):
    """Consume solicitudes pendientes de búsqueda en Neon si existe la tabla."""
    max_items = max(1, min(20, int(limit or 2)))
    processed = 0
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.marketplace_search_requests') AS tbl")
            tbl_row = cur.fetchone() or {}
            if not (tbl_row.get("tbl") if isinstance(tbl_row, dict) else tbl_row[0]):
                return 0

            cur.execute(
                """
                SELECT id, query
                FROM marketplace_search_requests
                WHERE COALESCE(status, 'pending') = 'pending'
                ORDER BY created_at ASC, id ASC
                LIMIT %s
                """,
                (max_items,),
            )
            requests_rows = cur.fetchall()

        for row in requests_rows:
            req_id = row["id"] if isinstance(row, dict) else row[0]
            req_query = row["query"] if isinstance(row, dict) else row[1]
            outcome = search_and_publish(req_query, limit=8)
            final_status = "completed" if outcome["status"] != "error" else "error"
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE marketplace_search_requests
                    SET status = %s, updated_at = NOW()
                    WHERE id = %s
                    """,
                    (final_status, req_id),
                )
            conn.commit()
            processed += 1
        return processed
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
