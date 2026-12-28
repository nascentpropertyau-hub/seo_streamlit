"""Website health checker: availability, status code, response time, redirects, SSL."""
import socket
import ssl
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

from app.services.audit.types import Issue
from app.services.safe_fetcher import UnsafeURLError, fetch as safe_fetch, resolve_public_ips
from app.services.url_normalizer import InvalidURL, normalize_domain

SLOW_MS = 3000
SSL_ERROR_DAYS = 14
SSL_WARN_DAYS = 30


@dataclass
class SSLInfo:
    valid: bool
    expires_at: datetime | None = None
    days_left: int | None = None
    error: str | None = None


@dataclass
class HealthResult:
    url: str
    available: bool = False
    status_code: int | None = None
    response_ms: int | None = None
    final_url: str | None = None
    redirect_chain: list = field(default_factory=list)
    server: str | None = None
    error: str | None = None
    ssl: SSLInfo | None = None
    issues: list = field(default_factory=list)

    def to_dict(self) -> dict:
        d = {k: getattr(self, k) for k in ("url", "available", "status_code", "response_ms", "final_url",
                                           "server", "error")}
        d["redirect_chain"] = [{"status": s, "from": a, "to": b} for s, a, b in self.redirect_chain]
        if self.ssl:
            d["ssl"] = {"valid": self.ssl.valid, "days_left": self.ssl.days_left, "error": self.ssl.error,
                        "expires_at": self.ssl.expires_at.isoformat() if self.ssl.expires_at else None}
        return d


def get_ssl_info(host: str, port: int = 443, timeout: float = 8.0) -> SSLInfo:
    """Check the TLS certificate. Connects only to a validated public IP."""
    try:
        ip = resolve_public_ips(host, port)[0]
        with socket.create_connection((ip, port), timeout=timeout) as sock:
            with ssl.create_default_context().wrap_socket(sock, server_hostname=host) as tls:
                cert = tls.getpeercert()
        expires = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
        return SSLInfo(True, expires, (expires - datetime.now(timezone.utc)).days)
    except ssl.SSLCertVerificationError as exc:
        return SSLInfo(False, error=f"certificate failed verification: {exc.verify_message}")
    except (OSError, UnsafeURLError, ssl.SSLError, KeyError, ValueError) as exc:
        return SSLInfo(False, error=f"could not check certificate: {exc}")


def check_health(url: str, fetch=safe_fetch, ssl_info=get_ssl_info) -> HealthResult:
    res = HealthResult(url=url)
    add = lambda sev, code, msg, **d: res.issues.append(Issue("health", sev, code, msg, url, d or None))  # noqa: E731

    try:
        r = fetch(url, timeout=15.0, retries=1)
    except UnsafeURLError as exc:
        res.error = str(exc)
        add("error", "blocked_url", f"URL refused for safety reasons: {exc}")
        return res
    except httpx.TimeoutException:
        res.error = "timeout"
        add("error", "timeout", "The website did not respond in time (connection timeout).")
        return res
    except httpx.HTTPError as exc:
        res.error = type(exc).__name__
        add("error", "connection_failed", f"Could not connect to the website ({type(exc).__name__}).")
        return res

    res.available = r.status_code < 500
    res.status_code, res.response_ms, res.final_url = r.status_code, r.elapsed_ms, r.final_url
    res.redirect_chain, res.server = r.redirect_chain, r.headers.get("server")

    # ---- status code
    sc = r.status_code
    if sc >= 500:
        add("error", "server_error", f"The server returned HTTP {sc}.", status=sc)
    elif sc in (404, 410):
        add("error", "not_found", f"The page returned HTTP {sc} (not found).", status=sc)
    elif sc in (401, 403, 429):
        add("warning", "access_restricted",
            f"HTTP {sc}: access is restricted or the site blocks automated checks. Results may be incomplete.", status=sc)
    elif sc >= 400:
        add("error", "client_error", f"The page returned HTTP {sc}.", status=sc)

    # ---- speed of the server response
    if r.elapsed_ms > SLOW_MS:
        add("warning", "slow_response", f"The page took {r.elapsed_ms} ms to respond (over {SLOW_MS} ms).", ms=r.elapsed_ms)

    # ---- redirects
    chain = r.redirect_chain
    if len(chain) >= 2:
        add("warning", "redirect_chain", f"{len(chain)} redirects happen before the final page. Link directly to the final URL.",
            chain=[b for _, _, b in chain])
    if chain and chain[0][0] in (302, 307):
        add("warning", "temporary_redirect", f"The first redirect is temporary (HTTP {chain[0][0]}). Use a 301 if the move is permanent.")
    try:
        if normalize_domain(url) != normalize_domain(r.final_url):
            add("warning", "redirect_other_domain", f"The site redirects to a different domain ({r.final_url}).")
    except InvalidURL:
        pass
    if url.lower().startswith("https://") and r.final_url.lower().startswith("http://"):
        add("error", "https_downgrade", "An https URL redirects to plain http.")

    # ---- HTTPS / SSL
    if not r.final_url.lower().startswith("https://"):
        add("error", "no_https", "The website is served over plain http. Use HTTPS.")
    else:
        host = r.final_url.split("/")[2].split(":")[0]
        res.ssl = ssl_info(host)
        if not res.ssl.valid:
            add("error", "ssl_invalid", f"SSL problem: {res.ssl.error}")
        elif res.ssl.days_left is not None and res.ssl.days_left < 0:
            add("error", "ssl_expired", "The SSL certificate has expired.")
        elif res.ssl.days_left is not None and res.ssl.days_left < SSL_ERROR_DAYS:
            add("error", "ssl_expiring", f"The SSL certificate expires in {res.ssl.days_left} days.", days=res.ssl.days_left)
        elif res.ssl.days_left is not None and res.ssl.days_left < SSL_WARN_DAYS:
            add("warning", "ssl_expiring_soon", f"The SSL certificate expires in {res.ssl.days_left} days.", days=res.ssl.days_left)
    return res
