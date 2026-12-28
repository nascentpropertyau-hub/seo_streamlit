import pytest

from app.services.safe_fetcher import UnsafeURLError, fetch, is_public_ip, resolve_public_ips, validate_url
from app.services.url_normalizer import InvalidURL, normalize_domain, normalize_url


@pytest.mark.parametrize("value", [
    "www.example.com", "example.com", "http://example.com", "https://example.com",
    "https://www.Example.COM/", "HTTP://EXAMPLE.COM:80/", "example.com.", "https://example.com/#top",
])
def test_domain_variations_are_the_same_domain(value):
    assert normalize_domain(value) == "example.com"


def test_subdomain_reduces_to_registrable_domain():
    assert normalize_domain("https://blog.example.co.uk/post") == "example.co.uk"


@pytest.mark.parametrize("bad", ["", "   ", "localhost", "http://127.0.0.1", "http://[::1]/", "nodots"])
def test_invalid_domains(bad):
    with pytest.raises(InvalidURL):
        normalize_domain(bad)


def test_url_normalization():
    a = normalize_url("HTTP://www.Example.com/Submit/?b=2&utm_source=x&a=1#frag")
    b = normalize_url("https://example.com/Submit?a=1&b=2")
    assert a == b == "https://example.com/Submit?a=1&b=2"
    assert normalize_url("example.com/") == "https://example.com"


def test_non_http_scheme_rejected():
    with pytest.raises(InvalidURL):
        normalize_url("ftp://example.com/x")


@pytest.mark.parametrize("ip,public", [
    ("8.8.8.8", True), ("127.0.0.1", False), ("10.1.2.3", False), ("192.168.0.5", False),
    ("172.16.0.1", False), ("169.254.169.254", False), ("0.0.0.0", False), ("::1", False),
    ("fe80::1", False), ("fc00::1", False), ("::ffff:127.0.0.1", False), ("100.64.0.1", False),
])
def test_ip_classification(ip, public):
    assert is_public_ip(ip) is public


@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "ftp://example.com", "http://127.0.0.1/", "http://169.254.169.254/latest/meta-data",
    "http://10.0.0.1:8080/", "http://[::1]/", "gopher://x",
])
def test_validate_url_blocks_unsafe(url):
    with pytest.raises(UnsafeURLError):
        validate_url(url)


def test_localhost_hostname_blocked_at_connection_time():
    with pytest.raises(UnsafeURLError):
        resolve_public_ips("localhost", 80)
    with pytest.raises(UnsafeURLError):
        fetch("http://localhost:9/", retries=0)
