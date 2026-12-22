import re
from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg2 import errors

from admin_auth import require_admin
from db import get_connection
from tiktok_creator import creator_configured, get_creator_profile, sync_showcase

router = APIRouter(prefix="/tiktok/creator", tags=["tiktok-creator"])

_BAD_IMAGE_SQL = r"(\.svg($|\?)|01rrzVoKd5L|placeholder|example\.com|enlace-de-la-imagen\.jpg)"
_BAD_IMAGE_RE = re.compile(_BAD_IMAGE_SQL, re.I)


@router.get("/status", dependencies=[Depends(require_admin)])
def creator_status():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT open_id, granted_scopes, user_type,
                       last_sync_at, last_error, updated_at
                FROM tiktok_creator_state
                WHERE id = 1
                """
            )
            state = cur.fetchone()
        return {
            "configured": creator_configured(),
            "state": state,
        }
    except errors.UndefinedTable:
        conn.rollback()
        return {
            "configured": creator_configured(),
            "state": None,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.get("/profile", dependencies=[Depends(require_admin)])
def creator_profile():
    if not creator_configured():
        raise HTTPException(status_code=503, detail="TikTok Creator no está configurado")
    try:
        return get_creator_profile()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)[:240])


@router.post("/sync", dependencies=[Depends(require_admin)])
def creator_sync(limit: int = Query(200, ge=1, le=2000)):
    if not creator_configured():
        raise HTTPException(status_code=503, detail="TikTok Creator no está configurado")
    try:
        return sync_showcase(limit=limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)[:240])


@router.get("/products", dependencies=[Depends(require_admin)])
def creator_products(limit: int = Query(100, ge=1, le=500)):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT p.id, p.title, p.current_price, p.currency,
                p.image_url, p.product_url, p.updated_at,
                t.tiktok_product_id, t.showcase_status,
                t.affiliate_url, t.commission_rate,
                t.estimated_commission, t.video_url,
                t.content_type, t.synced_at
                FROM tiktok_creator_products t
                JOIN products p ON p.id = t.product_id
                WHERE p.is_active = TRUE
                AND COALESCE(p.image_url, '') !~* '{_BAD_IMAGE_SQL}'
                ORDER BY t.synced_at DESC
                LIMIT %s
                """,
                (limit,),
            )
            return cur.fetchall()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
