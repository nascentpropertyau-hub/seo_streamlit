"""Canonical domain and URL normalization.

Every duplicate check in the system (global, client level, submission URL) goes
through these two functions, and the database CHECK constraints refuse any
stored value that is not already in this canonical form.

    www.example.com, example.com, http://example.com, https://example.com/
    -> all normalize to the domain  "example.com"
"""
import ipaddress
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

import tldextract

# Use the Public Suffix List snapshot bundled with the package: no network calls.
_extract = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)

_TRACKING_PREFIXES = ("utm_",)
_TRACKING_PARAMS = {"fbclid", "gclid", "msclkid", "mc_cid", "mc_eid", "igshid", "yclid"}


class InvalidURL(ValueError):
    """Raised when a value cannot be turned into a usable domain or URL."""


def _host_of(value: str) -> str:
    value = (value or "").strip()
    if not value:
        raise InvalidURL("empty value")
    if "://" not in value:
        value = "//" + value  # lets urlsplit see the host
    try:
        host = urlsplit(value).hostname
    except ValueError as exc:
        raise InvalidURL(str(exc)) from exc
    if not host:
        raise InvalidURL("no host found")
    host = host.rstrip(".").lower()
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise InvalidURL("invalid international domain") from exc
    try:
        ipaddress.ip_address(host)
        raise InvalidURL("IP addresses are not accepted")
    except ValueError as exc:
        if isinstance(exc, InvalidURL):
            raise
    return host


def normalize_domain(value: str) -> str:
    """Return the registrable domain in lowercase, e.g. 'example.com'."""
    host = _host_of(value)
    ext = _extract(host)
    if not ext.domain or not ext.suffix:
        raise InvalidURL(f"not a valid public domain: {host}")
    return f"{ext.domain}.{ext.suffix}".lower()


def normalize_url(value: str) -> str:
    """Return a canonical URL used for submission-URL duplicate checks.

    https scheme, lowercase host without 'www.', no default port, no fragment,
    tracking parameters removed, remaining parameters sorted, no trailing slash.
    """
    value = (value or "").strip()
    if "://" not in value:
        value = "https://" + value
    host = _host_of(value)
    normalize_domain(host)  # validates it is a real public domain
    parts = urlsplit(value)
    if parts.scheme.lower() not in ("http", "https"):
        raise InvalidURL("only http and https URLs are accepted")
    if host.startswith("www."):
        host = host[4:]
    try:
        port = parts.port
    except ValueError as exc:
        raise InvalidURL("invalid port") from exc
    netloc = host if port in (None, 80, 443) else f"{host}:{port}"
    path = quote(unquote(parts.path), safe="/:@!$&'()*+,;=-._~").rstrip("/")
    query = sorted(
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in _TRACKING_PARAMS and not k.lower().startswith(_TRACKING_PREFIXES)
    )
    return f"https://{netloc}{path}" + (f"?{urlencode(query)}" if query else "")
