"""SSRF-safe HTTP client. EVERY request to a user-supplied or discovered URL
must go through this module.

Protections:
* only http/https
* the hostname is resolved by us and EVERY resulting IP must be public
  (blocks private, loopback, link-local, cloud-metadata, multicast, reserved)
* the connection is made to the validated IP itself, so a DNS answer cannot
  change between the check and the connection (DNS rebinding)
* redirects are followed manually (max 5) and each hop is re-validated
* connect/total timeouts, response size cap, retries with backoff on network errors
* proxy environment variables are ignored on purpose (trust_env=False)
"""
import ipaddress
import socket
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import httpcore
import httpx

MAX_REDIRECTS = 5
MAX_BYTES = 2 * 1024 * 1024
USER_AGENT = "SEOSmartAutomationBot/1.0 (internal SEO monitoring)"


class UnsafeURLError(Exception):
    """The URL points somewhere we refuse to connect to."""


def is_public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if getattr(addr, "ipv4_mapped", None):
        addr = addr.ipv4_mapped
    return addr.is_global and not addr.is_multicast


def resolve_public_ips(host: str, port: int) -> list[str]:
    """Resolve a host and return its IPs; raise if ANY of them is not public."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeURLError(f"cannot resolve host {host}") from exc
    ips = list(dict.fromkeys(i[4][0] for i in infos))
    if not ips:
        raise UnsafeURLError(f"cannot resolve host {host}")
    for ip in ips:
        if not is_public_ip(ip):
            raise UnsafeURLError(f"{host} resolves to a non-public address")
    return ips


def validate_url(url: str) -> None:
    """Cheap pre-check (scheme + literal IP hosts) before any network call."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise UnsafeURLError("only http and https URLs are allowed")
    try:
        if not is_public_ip(parts.hostname):
            raise UnsafeURLError("non-public IP address")
    except ValueError:
        pass  # a normal hostname; checked at connection time


class _SafeBackend(httpcore.SyncBackend):
    """Network backend that validates the resolved IPs at connection time."""

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        ip = resolve_public_ips(host, port)[0]
        return super().connect_tcp(ip, port, timeout=timeout, local_address=local_address,
                                   socket_options=socket_options)


@dataclass
class FetchResult:
    url: str
    final_url: str
    status_code: int
    headers: dict
    body: bytes
    redirect_chain: list = field(default_factory=list)  # [(status, from_url, to_url), ...]
    truncated: bool = False
    elapsed_ms: int = 0

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


def _client(timeout: float) -> httpx.Client:
    transport = httpx.HTTPTransport(retries=0)
    transport._pool._network_backend = _SafeBackend()  # httpx has no public hook for this
    return httpx.Client(
        transport=transport,
        timeout=httpx.Timeout(timeout, connect=5.0),
        follow_redirects=False,
        trust_env=False,
        headers={"User-Agent": USER_AGENT},
    )


def fetch(url: str, *, method: str = "GET", timeout: float = 20.0, retries: int = 2,
          max_bytes: int = MAX_BYTES, max_redirects: int = MAX_REDIRECTS) -> FetchResult:
    """Fetch a URL safely. Raises UnsafeURLError for blocked destinations and
    httpx.HTTPError after all retries for network failures. HTTP error statuses
    (404, 500...) are returned normally so callers can record them."""
    started = time.monotonic()
    chain: list = []
    current = url
    with _client(timeout) as client:
        for _hop in range(max_redirects + 1):
            validate_url(current)
            response = _request_with_retries(client, method, current, retries, max_bytes)
            status, headers, body, truncated = response
            location = headers.get("location")
            if status in (301, 302, 303, 307, 308) and location:
                nxt = urljoin(current, location)
                chain.append((status, current, nxt))
                current = nxt
                continue
            return FetchResult(url, current, status, headers, body, chain, truncated,
                               int((time.monotonic() - started) * 1000))
    raise UnsafeURLError(f"too many redirects (more than {max_redirects})")


def _request_with_retries(client, method, url, retries, max_bytes):
    last_exc = None
    for attempt in range(retries + 1):
        try:
            with client.stream(method, url) as r:
                body, truncated = b"", False
                if method != "HEAD":
                    for chunk in r.iter_bytes():
                        body += chunk
                        if len(body) > max_bytes:
                            body, truncated = body[:max_bytes], True
                            break
                return r.status_code, {k.lower(): v for k, v in r.headers.items()}, body, truncated
        except UnsafeURLError:
            raise
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(0.5 * (2 ** attempt))
    raise last_exc
