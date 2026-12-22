"""Restricts marketplace traffic to public product-page GET requests and allowlisted endpoints."""

from functools import wraps
import os
import re
from urllib.parse import urlsplit

import requests

AMAZON_PAGE_DOMAINS = {
    "amazon.com", "amazon.ca", "amazon.com.mx", "amazon.co.uk",
    "amazon.de", "amazon.es", "amazon.fr", "amazon.it", "amazon.co.jp",
    "amazon.com.au", "amazon.in", "amazon.nl", "amazon.se", "amazon.pl",
    "amazon.ae", "amazon.sg", "amazon.com.tr", "amazon.com.br",
}
ALIEXPRESS_PAGE_DOMAINS = {"aliexpress.com", "aliexpress.us", "aliexpress.ru"}
AMAZON_IMAGE_DOMAINS = {"media-amazon.com", "ssl-images-amazon.com", "images-amazon.com"}
ALIEXPRESS_IMAGE_DOMAINS = {"aliexpress-media.com", "alicdn.com"}
AMAZON_SHORTLINKS = {
    "amzn.to", "amzn.eu", "amzn.asia", "amzn.co.uk", "a.co", "link.amazon",
}
ALIEXPRESS_SHORTLINKS = {
    "a.aliexpress.com", "s.click.aliexpress.com", "click.aliexpress.com", "alii.pub",
}
AMAZON_DOMAINS = tuple(
    sorted(AMAZON_PAGE_DOMAINS | AMAZON_IMAGE_DOMAINS | AMAZON_SHORTLINKS | {"creatorsapi.amazon"})
)
ALIEXPRESS_DOMAINS = tuple(
    sorted(ALIEXPRESS_PAGE_DOMAINS | ALIEXPRESS_IMAGE_DOMAINS | ALIEXPRESS_SHORTLINKS | {"taobao.com"})
)

IMAGE_PATH_RE = re.compile(r"\.(?:avif|gif|jpe?g|png|webp)(?:$|/)", re.I)
PRODUCT_PATHS = (
    "/dp/", "/gp/product/", "/gp/aw/d/", "/gp/aw/s", "/deals",
)
AMAZON_API_PATHS = {
    "creatorsapi.amazon": {"/catalog/v1/searchItems", "/catalog/v1/getItems"},
    "api.amazon.com": {"/auth/o2/token"},
    "api.amazon.co.uk": {"/auth/o2/token"},
    "api.amazon.co.jp": {"/auth/o2/token"},
}
ALIEXPRESS_API_PATHS = {
    "api-sg.aliexpress.com": {"/sync"},
    "eco.taobao.com": {"/router/rest"},
}

OFFICIAL_API_HOSTS = set(AMAZON_API_PATHS) | set(ALIEXPRESS_API_PATHS)


class MarketplaceAccessBlocked(requests.RequestException):
    """Raised before a prohibited marketplace request can leave the application."""


def _host_matches(host, domains):
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def _header_get(headers, name):
    if not headers:
        return ""
    if name in headers:
        return headers.get(name) or ""
    target = name.casefold()
    for k, v in headers.items():
        if str(k).casefold() == target:
            return v or ""
    return ""


def _aliexpress_api_enabled() -> bool:
    return os.getenv("ALLOW_ALIEXPRESS_API_REQUESTS", "false").strip().lower() in {
        "1", "true", "yes", "on",
    }


def _official_api_paths() -> dict[str, set[str]]:
    paths = {k: set(v) for k, v in AMAZON_API_PATHS.items()}
    if _aliexpress_api_enabled():
        for k, v in ALIEXPRESS_API_PATHS.items():
            paths[k] = set(v)
    return paths


def marketplace_for_url(url):
    try:
        host = (urlsplit(str(url or "")).hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    if not host:
        return None
    if _host_matches(host, AMAZON_DOMAINS):
        return "Amazon"
    if _host_matches(host, ALIEXPRESS_DOMAINS):
        return "AliExpress"
    return None


def _is_public_product_page(request):
    if str(getattr(request, "method", "")).upper() != "GET":
        return False
    try:
        parsed = urlsplit(str(getattr(request, "url", "") or ""))
        host = (parsed.hostname or "").lower().rstrip(".")
        if (
            parsed.scheme != "https"
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
        ):
            return False
    except ValueError:
        return False
    if _host_matches(host, AMAZON_SHORTLINKS) or _host_matches(host, ALIEXPRESS_SHORTLINKS):
        return True
    if _host_matches(host, AMAZON_IMAGE_DOMAINS | ALIEXPRESS_IMAGE_DOMAINS):
        return bool(IMAGE_PATH_RE.search(parsed.path))
    labels = host.split(".")
    root_host = (
        ".".join(labels[1:])
        if len(labels) > 2
        and labels[0] in {
            "www", "m", "smile", "es", "pt", "fr", "de",
            "it", "nl", "pl", "tr", "ru", "ko", "ja",
        }
        else host
    )
    if root_host in AMAZON_PAGE_DOMAINS:
        return any(parsed.path.startswith(path) for path in PRODUCT_PATHS)
    if root_host in ALIEXPRESS_PAGE_DOMAINS:
        return bool(re.match(r"^(?:/item/\d+|/w/wholesale-[^/]+)(?:\.html)?(?:/|$)", parsed.path, re.I))
    return False


def _is_official_redirect_request(request):
    if str(getattr(request, "method", "")).upper() != "GET":
        return False
    try:
        parsed = urlsplit(str(getattr(request, "url", "") or ""))
        referer = urlsplit(str(_header_get(getattr(request, "headers", {}), "Referer")))
        host = (parsed.hostname or "").lower().rstrip(".")
        referer_host = (referer.hostname or "").lower().rstrip(".")
        if (
            parsed.scheme != "https"
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
            or referer.scheme != "https"
            or referer.username
            or referer.password
            or referer.port not in (None, 443)
        ):
            return False
    except ValueError:
        return False
    if host in OFFICIAL_API_HOSTS or referer_host in OFFICIAL_API_HOSTS:
        return False
    marketplace = marketplace_for_url(parsed.geturl())
    if not marketplace or marketplace_for_url(referer.geturl()) != marketplace:
        return False
    api_paths = _official_api_paths()
    if marketplace == "Amazon":
        destination_allowed = host not in api_paths and _host_matches(host, AMAZON_PAGE_DOMAINS)
        referer_allowed = referer_host not in api_paths and (
            _host_matches(referer_host, AMAZON_SHORTLINKS) or _host_matches(referer_host, AMAZON_PAGE_DOMAINS)
        )
    else:
        destination_allowed = host not in api_paths and _host_matches(host, ALIEXPRESS_PAGE_DOMAINS)
        referer_allowed = referer_host not in api_paths and (
            _host_matches(referer_host, ALIEXPRESS_SHORTLINKS) or _host_matches(referer_host, ALIEXPRESS_PAGE_DOMAINS)
        )
    return destination_allowed and referer_allowed


def _is_official_api_request(request):
    if str(getattr(request, "method", "")).upper() != "POST":
        return False
    try:
        parsed = urlsplit(str(getattr(request, "url", "") or ""))
        host = (parsed.hostname or "").lower().rstrip(".")
        if (
            parsed.scheme != "https"
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
        ):
            return False
    except ValueError:
        return False
    return parsed.path in _official_api_paths().get(host, set())


def install_marketplace_request_guard():
    original_send = requests.sessions.Session.send
    if getattr(original_send, "_marketplace_request_guard", False):
        return

    @wraps(original_send)
    def guarded_send(session, request, **kwargs):
        marketplace = marketplace_for_url(getattr(request, "url", None))
        if marketplace and not (
            _is_public_product_page(request)
            or _is_official_redirect_request(request)
            or _is_official_api_request(request)
        ):
            raise MarketplaceAccessBlocked(
                f"Solicitud no permitida a {marketplace}; solo se admiten páginas públicas, "
                "enlaces cortos oficiales y endpoints API oficiales allowlisted."
            )
        return original_send(session, request, **kwargs)

    guarded_send._marketplace_request_guard = True
    requests.sessions.Session.send = guarded_send


install_marketplace_request_guard()
