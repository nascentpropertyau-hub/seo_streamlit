"""Central configuration. All secrets come from environment variables / .env,
never from code, and are never sent to the browser."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./seo_app.db"   # lite mode; use postgresql+psycopg://... for a shared server
    redis_url: str = "redis://localhost:6379/0"
    secret_key: str = "dev-only-change-me"
    access_token_minutes: int = 30
    refresh_token_days: int = 7
    cors_origins: str = "http://localhost:5173"
    # Phase 2
    pagespeed_api_key: str = ""          # free key from Google Cloud; server side only
    crawl_delay_seconds: float = 0.5     # polite delay between requests to the same site
    # Phase 3
    backlink_lost_after: int = 2         # consecutive failed checks before a live backlink is marked LOST
    backlink_recheck_hours: int = 24     # a backlink is re-verified at most this often
    auto_verify_hours: int = 24          # 0 = no built-in scheduler (use the Celery beat / cron / CLI instead)
    # Phase 5 (DataForSEO: pay-as-you-go; credentials stay on the server)
    serpapi_api_key: str = ""            # from serpapi.com; when set, it is used instead of DataForSEO
    dataforseo_login: str = ""
    dataforseo_password: str = ""        # the API password from the DataForSEO "API Access" page, not the site login
    dataforseo_base_url: str = "https://api.dataforseo.com"
    dataforseo_monthly_budget_usd: float = 10.0   # hard stop: no paid call is made once this month's spend would exceed it
    dataforseo_serp_price_usd: float = 0.002      # ESTIMATE per 10 results (live), only used to show a cost before running
    dataforseo_volume_price_usd: float = 0.15     # ESTIMATE per search-volume request (billed per request, any keyword count)
    rank_default_depth: int = 20                  # organic results scanned per keyword (billed per 10)
    tech_scan_hours: int = 24                     # scheduled technical scans per website; 0 = off
    tech_sample_urls: int = 20                    # sitemap URLs status-checked per scan
    tech_sample_pages: int = 8                    # pages downloaded for canonical / noindex checks
    app_timezone: str = "UTC"                     # decides what 'today' means for task deadlines, e.g. Asia/Kolkata
    task_check_minutes: int = 60                  # overdue / due-soon check interval; 0 = off
    task_remind_days: int = 1                     # remind the assignee this many days before the deadline (0 = on the day only)
    smtp_host: str = ""                           # empty = e-mail digests are off (in-app notifications always work)
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""                           # e.g. "SEO Smart Automation <seo@youragency.com>"
    smtp_starttls: bool = True
    digest_minutes: int = 60                      # how often unread notifications are e-mailed to users who opted in; 0 = off
    app_url: str = ""                             # optional: link shown in e-mails, e.g. https://seo.youragency.com
    rank_check_days: int = 0                      # 0 = never check automatically (no surprise spend)
    celery_eager: bool = False           # True = run jobs inside the API process (no worker/Redis needed)


@lru_cache
def get_settings() -> Settings:
    return Settings()
