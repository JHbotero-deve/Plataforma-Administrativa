"""Generación de enlaces afiliados: Amazon Associates activo y AliExpress URL-first."""
import hashlib
import hmac
import os
import re
import time
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests

ALIEXPRESS_API_URL = "https://api-sg.aliexpress.com/sync"
ALIEXPRESS_LEGACY_API_URL = "https://eco.taobao.com/router/rest"
_ALI_SHORT_HOSTS = {"s.click.aliexpress.com", "a.aliexpress.com"}
_AFFILIATE_URL_CACHE: dict[str, str] = {}
_CACHE_MAX_SIZE = 4096


def _env_truthy(name: str, default: str = "false") -> bool:
    return (os.getenv(name, default) or "").strip().lower() in {"1", "true", "yes", "on"}


def _aliexpress_api_enabled() -> bool:
    # Desactivado por defecto para evitar timeouts y error 29: Invalid app Key en ingesta manual.
    if not _env_truthy("ALIEXPRESS_API_ENABLED", "false"):
        return False
    app_key = (os.getenv("ALIEXPRESS_APP_KEY") or "").strip()
    app_secret = (os.getenv("ALIEXPRESS_APP_SECRET") or "").strip()
    return bool(app_key and app_secret)


def _raise_aliexpress_error(payload):
    error = payload.get("error_response") if isinstance(payload, dict) else None
    if not error:
        return
    if isinstance(error, dict):
        code = error.get("code") or error.get("sub_code") or "unknown"
        message = error.get("msg") or error.get("message") or error.get("sub_msg") or "sin descripción"
        raise RuntimeError(f"AliExpress rechazó la solicitud ({code}: {str(message)[:180]}).")
    raise RuntimeError("AliExpress rechazó la solicitud.")


def _signed_aliexpress_post(url: str, method: str, parameters: dict, app_key: str, app_secret: str, *, legacy: bool = False) -> dict:
    if legacy:
        from datetime import datetime, timedelta, timezone
        params = {
            "app_key": app_key,
            "method": method,
            "sign_method": "hmac",
            "timestamp": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S"),
            "format": "json",
            "v": "2.0",
            **parameters,
        }
        digest_mod = hashlib.md5
    else:
        params = {
            "app_key": app_key,
            "method": method,
            "sign_method": "sha256",
            "timestamp": str(int(time.time() * 1000)),
            "format": "json",
            "v": "2.0",
            **parameters,
        }
        digest_mod = hashlib.sha256

    app_signature = (os.getenv("ALIEXPRESS_APP_SIGNATURE") or "").strip()
    if app_signature:
        params["app_signature"] = app_signature
    canonical = "".join(key + str(params[key]) for key in sorted(params))
    params["sign"] = hmac.new(app_secret.encode("utf-8"), canonical.encode("utf-8"), digest_mod).hexdigest().upper()

    response = requests.post(
        url,
        data=params,
        headers={"Content-Type": "application/x-www-form-urlencoded;charset=utf-8"},
        timeout=12,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise RuntimeError("AliExpress devolvió una respuesta API no válida.")
    return payload


def aliexpress_api_request(method: str, parameters: dict) -> dict:
    if not _aliexpress_api_enabled():
        raise RuntimeError("AliExpress API deshabilitada (modo manual URL-first; app_key 552816 sin API activa).")
    app_key = (os.getenv("ALIEXPRESS_APP_KEY") or "").strip()
    app_secret = (os.getenv("ALIEXPRESS_APP_SECRET") or "").strip()

    payload = _signed_aliexpress_post(ALIEXPRESS_API_URL, method, parameters, app_key, app_secret, legacy=False)
    error = payload.get("error_response")
    code = str((error or {}).get("code") or (error or {}).get("sub_code") or "") if isinstance(error, dict) else ""
    if code.casefold() in {"insufficientpermission", "isv.permission-api", "isv.invalid-app-permission"}:
        payload = _signed_aliexpress_post(ALIEXPRESS_LEGACY_API_URL, method, parameters, app_key, app_secret, legacy=True)
    _raise_aliexpress_error(payload)
    return payload


def _is_valid_aliexpress_promo_host(host: str) -> bool:
    return host in _ALI_SHORT_HOSTS or host == "aliexpress.com" or host.endswith(".aliexpress.com")


def generate_aliexpress_affiliate_url(source_url: str) -> str | None:
    """Devuelve enlace promocional si ya viene acortado o si API está explícitamente habilitada."""
    parsed = urlparse((source_url or "").strip())
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme == "https" and not parsed.username and not parsed.password and host in _ALI_SHORT_HOSTS:
        return parsed.geturl()
    if not _aliexpress_api_enabled():
        return None

    tracking_id = (os.getenv("ALIEXPRESS_TRACKING_ID") or os.getenv("ALIEXPRESS_AFFILIATE_TRACKING_ID") or "").strip()
    if not tracking_id:
        return None

    payload = aliexpress_api_request(
        "aliexpress.affiliate.link.generate",
        {"promotion_link_type": "0", "source_values": source_url, "tracking_id": tracking_id},
    )

    def find_link(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key in {"promotion_link", "promotionLink"} and isinstance(child, str):
                    try:
                        pl = urlparse(child)
                        ph = (pl.hostname or "").lower().rstrip(".")
                    except ValueError:
                        continue
                    if pl.scheme in {"http", "https"} and not pl.username and not pl.password and pl.port in {None, 443} and _is_valid_aliexpress_promo_host(ph):
                        return pl._replace(scheme="https").geturl()
                found = find_link(child)
                if found:
                    return found
        elif isinstance(value, list):
            for child in value:
                found = find_link(child)
                if found:
                    return found
        return None

    link = find_link(payload)
    if not link:
        raise RuntimeError("AliExpress no devolvió enlace promocional.")
    return link


def build_amazon_affiliate_url(source_url: str) -> str:
    """Añade AMAZON_PARTNER_TAG (por defecto jh0c35-20) sin romper la ruta canónica."""
    if not source_url:
        return source_url
    parsed = urlparse(source_url.strip())
    host = (parsed.hostname or "").lower().rstrip(".")
    if "amazon." not in host:
        return source_url
    raw_tag = os.getenv("AMAZON_PARTNER_TAG") or os.getenv("AMAZON_ASSOCIATE_TAG") or "jh0c35-20"
    partner_tag = re.sub(
        r"[^A-Za-z0-9-]",
        "",
        raw_tag.replace("\ufeff", "").replace("%EF%BB%BF", "").replace("%ef%bb%bf", "").strip(),
    )
    if not partner_tag:
        return source_url
    query_items = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k.lower() != "tag"]
    query_items.append(("tag", partner_tag))
    return urlunparse(parsed._replace(scheme="https", query=urlencode(query_items)))


def _aliexpress_fallback_url(clean_url: str) -> str:
    tracking_id = (os.getenv("ALIEXPRESS_TRACKING_ID") or os.getenv("ALIEXPRESS_AFFILIATE_TRACKING_ID") or "").strip()
    if not tracking_id:
        return clean_url
    parsed = urlparse(clean_url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if host in _ALI_SHORT_HOSTS:
        return clean_url
    q = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k.lower() not in {"tracking_id", "aff_platform"}]
    q.extend([("aff_platform", "portals-tool"), ("tracking_id", tracking_id)])
    return urlunparse(parsed._replace(scheme="https", query=urlencode(q)))


def build_affiliate_url(source_url: str, platform: str | None = None) -> str:
    """Devuelve la URL monetizada para Amazon o AliExpress (URL-first sin bloquear)."""
    if not source_url or not isinstance(source_url, str):
        return source_url
    clean_url = source_url.strip()
    plat = (platform or "").strip().lower()
    cache_key = f"{plat}:{clean_url}"
    if cache_key in _AFFILIATE_URL_CACHE:
        return _AFFILIATE_URL_CACHE[cache_key]

    host = (urlparse(clean_url).hostname or "").lower().rstrip(".")
    result = clean_url

    if plat == "amazon" or "amazon." in host:
        result = build_amazon_affiliate_url(clean_url)
    elif plat == "aliexpress" or "aliexpress." in host:
        try:
            promo = generate_aliexpress_affiliate_url(clean_url)
            result = promo or _aliexpress_fallback_url(clean_url)
        except Exception:
            result = _aliexpress_fallback_url(clean_url)

    if len(_AFFILIATE_URL_CACHE) >= _CACHE_MAX_SIZE:
        _AFFILIATE_URL_CACHE.clear()
    _AFFILIATE_URL_CACHE[cache_key] = result
    return result


def safe_generate_affiliate_link(source_url: str, platform: str | None = None) -> dict:
    try:
        url = build_affiliate_url(source_url, platform=platform)
        mode = "amazon_tag" if ("amazon." in (urlparse(url).hostname or "").lower()) else "aliexpress_url_first"
        return {"status": "ok", "mode": mode, "url": url}
    except Exception as exc:
        return {"status": "disabled", "reason": str(exc)[:180], "url": source_url}
