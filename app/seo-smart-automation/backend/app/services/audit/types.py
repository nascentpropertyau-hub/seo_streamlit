"""Shared types for audit stages."""
from dataclasses import dataclass, field
from typing import Callable

# fetch(url, method="GET", ...) -> FetchResult. The real one is safe_fetcher.fetch;
# tests pass a fake so no network is needed.
Fetcher = Callable[..., object]


@dataclass
class Issue:
    category: str   # health | performance | onpage
    severity: str   # error | warning | recommendation
    code: str
    message: str
    page_url: str | None = None
    detail: dict | None = None
