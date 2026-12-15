"""Generación de enlaces afiliados usando las APIs oficiales de las plataformas."""
import hashlib
import hmac
import os
import time
from urllib.parse import urlparse

import requests


ALIEXPRESS_API_URL = "https://api-sg.aliexpress.com/sync"
ALIEXPRESS_LEGACY_API_URL = "https://eco.taobao.com/router/rest"


def _raise_aliexpress_error(payload):
    error = payload.get("error_response") if isinstance(payload, dict) else None
    if not error:
        return
    if isinstance(error, dict):
        code = error.get("code") or error.get("sub_code") or "unknown"
        message = error.get("msg") or error.get("message") or error.get("sub_msg") or "sin descripción"
        raise RuntimeError(f"AliExpress rechazó la solicitud ({code}: {str(message)[:180]}).")
    raise RuntimeError("AliExpress rechazó la solicitud.")


def _legacy_aliexpress_api_request(method, parameters, app_key, app_secret):
    """Fallback al protocolo TOP oficial documentado por AliExpress."""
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
    app_signature = os.getenv("ALIEXPRESS_APP_SIGNATURE", "").strip()
    if app_signature:
        params["app_signature"] = app_signature
    canonical = "".join(key + str(params[key]) for key in sorted(params))
    params["sign"] = hmac.new(
        app_secret.encode("utf-8"),
        canonical.encode("utf-8"),
        hashlib.md5,
    ).hexdigest().upper()
    response = requests.post(
        ALIEXPRESS_LEGACY_API_URL,
        data=params,
        headers={"Content-Type": "application/x-www-form-urlencoded;charset=utf-8"},
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise RuntimeError("AliExpress devolvió una respuesta API no válida.")
    _raise_aliexpress_error(payload)
    return payload


def aliexpress_api_request(method: str, parameters: dict) -> dict:
    """Call AliExpress affiliate API; fallback to the documented TOP gateway on permission mismatch."""
    app_key = os.getenv("ALIEXPRESS_APP_KEY", "").strip()
    app_secret = os.getenv("ALIEXPRESS_APP_SECRET", "").strip()
    if not app_key or not app_secret:
        raise RuntimeError("AliExpress Affiliate API requiere App Key y App Secret.")

    params = {
        "app_key": app_key,
        "method": method,
        "sign_method": "sha256",
        "timestamp": str(int(time.time() * 1000)),
        "format": "json",
        "v": "2.0",
        **parameters,
    }
    app_signature = os.getenv("ALIEXPRESS_APP_SIGNATURE", "").strip()
    if app_signature:
        params["app_signature"] = app_signature
    canonical = "".join(key + str(params[key]) for key in sorted(params))
    params["sign"] = hmac.new(
        app_secret.encode("utf-8"),
        canonical.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest().upper()

    response = requests.post(
        ALIEXPRESS_API_URL,
        data=params,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise RuntimeError("AliExpress devolvió una respuesta API no válida.")
    error = payload.get("error_response")
    code = str((error or {}).get("code") or (error or {}).get("sub_code") or "") if isinstance(error, dict) else ""
    if code.casefold() in {"insufficientpermission", "isv.permission-api", "isv.invalid-app-permission"}:
        return _legacy_aliexpress_api_request(method, parameters, app_key, app_secret)
    _raise_aliexpress_error(payload)
    return payload


def generate_aliexpress_affiliate_url(source_url: str) -> str | None:
    """Devuelve el enlace promocional oficial; None si no hay credenciales."""
    parsed = urlparse(source_url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if (
        parsed.scheme == "https"
        and not parsed.username
        and not parsed.password
        and host in {"s.click.aliexpress.com", "a.aliexpress.com"}
    ):
        return source_url
    app_key = os.getenv("ALIEXPRESS_APP_KEY", "").strip()
    app_secret = os.getenv("ALIEXPRESS_APP_SECRET", "").strip()
    tracking_id = (os.getenv("ALIEXPRESS_TRACKING_ID") or os.getenv("ALIEXPRESS_AFFILIATE_TRACKING_ID") or "").strip()
    if not (app_key and app_secret and tracking_id):
        return None

    payload = aliexpress_api_request(
        "aliexpress.affiliate.link.generate",
        {
            "promotion_link_type": "0",
            "source_values": source_url,
            "tracking_id": tracking_id,
        },
    )

    def find_link(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if (
                    key in {"promotion_link", "promotionLink"}
                    and isinstance(child, str)
                ):
                    try:
                        parsed_link = urlparse(child)
                        host = (parsed_link.hostname or "").lower().rstrip(".")
                        port = parsed_link.port
                    except ValueError:
                        continue
                    if (
                        parsed_link.scheme in {"http", "https"}
                        and not parsed_link.username
                        and not parsed_link.password
                        and port in {None, 443}
                        and (
                            host == "aliexpress.com"
                            or host.endswith(".aliexpress.com")
                        )
                    ):
                        return parsed_link._replace(scheme="https").geturl()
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
        raise RuntimeError("AliExpress no devolvió enlace promocional; revisa credenciales, tracking ID y elegibilidad.")
    return link


_AFFILIATE_URL_CACHE: dict[str, str] = {}


def build_amazon_affiliate_url(source_url: str) -> str:
    """Añade AMAZON_PARTNER_TAG (o AMAZON_ASSOCIATE_TAG) a enlaces de Amazon sin romper la ruta canónica."""
    if not source_url:
        return source_url
    from urllib.parse import parse_qsl, urlencode, urlunparse
    parsed = urlparse(source_url.strip())
    host = (parsed.hostname or "").lower().rstrip(".")
    if "amazon." not in host:
        return source_url
    partner_tag = (os.getenv("AMAZON_PARTNER_TAG") or os.getenv("AMAZON_ASSOCIATE_TAG") or "").strip()
    if not partner_tag:
        return source_url
    query_items = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k.lower() != "tag"]
    query_items.append(("tag", partner_tag))
    return urlunparse(parsed._replace(scheme="https", query=urlencode(query_items)))


def build_affiliate_url(source_url: str, platform: str | None = None) -> str:
    """Devuelve la URL monetizada para Amazon Associates o AliExpress Portals con fallback seguro."""
    if not source_url or not isinstance(source_url, str):
        return source_url
    clean_url = source_url.strip()
    if clean_url in _AFFILIATE_URL_CACHE:
        return _AFFILIATE_URL_CACHE[clean_url]

    plat = (platform or "").strip().lower()
    host = (urlparse(clean_url).hostname or "").lower().rstrip(".")
    result = clean_url

    if plat == "amazon" or "amazon." in host:
        result = build_amazon_affiliate_url(clean_url)
    elif plat == "aliexpress" or "aliexpress." in host:
        try:
            promo = generate_aliexpress_affiliate_url(clean_url)
            if promo:
                result = promo
        except Exception:
            promo = None
        if result == clean_url:
            tracking_id = (os.getenv("ALIEXPRESS_TRACKING_ID") or os.getenv("ALIEXPRESS_AFFILIATE_TRACKING_ID") or "").strip()
            if tracking_id and host not in {"s.click.aliexpress.com", "a.aliexpress.com"}:
                from urllib.parse import parse_qsl, urlencode, urlunparse
                parsed = urlparse(clean_url)
                q = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k.lower() not in {"tracking_id", "aff_platform"}]
                q.extend([("aff_platform", "portals-tool"), ("tracking_id", tracking_id)])
                result = urlunparse(parsed._replace(scheme="https", query=urlencode(q)))

    _AFFILIATE_URL_CACHE[clean_url] = result
    return result


_AFFILIATE_URL_CACHE: dict[str, str] = {}


def build_amazon_affiliate_url(source_url: str) -> str:
    """Añade AMAZON_PARTNER_TAG (o AMAZON_ASSOCIATE_TAG) a enlaces de Amazon sin romper la ruta canónica."""
    if not source_url:
        return source_url
    from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
    parsed = urlparse(source_url.strip())
    host = (parsed.hostname or "").lower().rstrip(".")
    if "amazon." not in host:
        return source_url
    partner_tag = (os.getenv("AMAZON_PARTNER_TAG") or os.getenv("AMAZON_ASSOCIATE_TAG") or "").strip()
    if not partner_tag:
        return source_url
    query_items = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k.lower() != "tag"]
    query_items.append(("tag", partner_tag))
    return urlunparse(parsed._replace(scheme="https", query=urlencode(query_items)))


def _aliexpress_fallback_url(clean_url: str) -> str:
    from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
    tracking_id = (os.getenv("ALIEXPRESS_TRACKING_ID") or os.getenv("ALIEXPRESS_AFFILIATE_TRACKING_ID") or "").strip()
    if not tracking_id:
        return clean_url
    parsed = urlparse(clean_url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if host in {"s.click.aliexpress.com", "a.aliexpress.com"}:
        return clean_url
    q = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k.lower() not in {"tracking_id", "aff_platform"}]
    q.extend([("aff_platform", "portals-tool"), ("tracking_id", tracking_id)])
    return urlunparse(parsed._replace(scheme="https", query=urlencode(q)))


def build_affiliate_url(source_url: str, platform: str | None = None) -> str:
    """Devuelve la URL monetizada para Amazon Associates o AliExpress Portals con fallback seguro."""
    if not source_url or not isinstance(source_url, str):
        return source_url
    clean_url = source_url.strip()
    if clean_url in _AFFILIATE_URL_CACHE:
        return _AFFILIATE_URL_CACHE[clean_url]

    plat = (platform or "").strip().lower()
    host = (urlparse(clean_url).hostname or "").lower().rstrip(".")
    result = clean_url

    if plat == "amazon" or "amazon." in host:
        result = build_amazon_affiliate_url(clean_url)
    elif plat == "aliexpress" or "aliexpress." in host:
        try:
            promo = generate_aliexpress_affiliate_url(clean_url)
            if promo:
                result = promo
        except Exception:
            promo = None
        if result == clean_url:
            result = _aliexpress_fallback_url(clean_url)

    _AFFILIATE_URL_CACHE[clean_url] = result
    return result
