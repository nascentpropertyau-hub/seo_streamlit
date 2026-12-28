# SEO Smart Automation System

Internal SEO agency platform. **Status: all 8 phases complete** (Phase 1: foundation, login and roles, dashboard,
duplicate-prevention engine. Phase 2: website health checker, PageSpeed, on-page checker. Phase 3: backlink tracker, verification, alerts. Phase 4: CSV discovery, Known Sites Library, suggestions, diversity, overrides. Phase 5: keyword and competitor rank tracking via DataForSEO. Phase 6: technical SEO monitoring. Phase 7: task management, employee dashboards, overdue alerts. Phase 8: client reports with PDF/Excel/CSV export, notifications page and optional e-mail digest, final security and end-to-end tests).

## What exists in Phase 1
| Area | Files |
|---|---|
| Database schema + Section H constraints/triggers | `backend/app/db/models.py`, `backend/alembic/versions/0001_initial.py` |
| Duplicate prevention engine (global + client + admin override) | `backend/app/services/dedup_service.py` |
| Domain/URL normalization | `backend/app/services/url_normalizer.py` |
| SSRF-safe HTTP client (used by every later module) | `backend/app/services/safe_fetcher.py` |
| Login, roles, users, clients, dashboard API | `backend/app/api/v1/*.py`, `backend/app/core/security.py` |
| React app: login, sidebar (8 modules), dashboard, dark mode | `frontend/src/` |
| **Phase 2** health checker (status, redirects, SSL, response time) | `backend/app/services/audit/health.py` |
| Phase 2 crawler + broken internal link detector (robots.txt aware, same domain only) | `backend/app/services/audit/crawler.py` |
| Phase 2 on-page checker (title, description, H1/H2, alt, canonical, robots, duplicates) | `backend/app/services/audit/onpage.py` |
| Phase 2 Google PageSpeed Insights client | `backend/app/services/audit/pagespeed.py` |
| **Phase 3** submission tracker + duplicate checks (Section H at submission level) | `backend/app/services/backlinks/tracker.py` |
| Phase 3 verifier (fetches the page, finds the link, dofollow/anchor/redirect/destination checks) | `backend/app/services/backlinks/verifier.py` |
| Phase 3 alerts (lost / recovered / changed / broken destination) | `backend/app/services/backlinks/notifications.py` |
| Phase 3 API + page | `backend/app/api/v1/backlinks.py`, `frontend/src/pages/Backlinks.tsx` |
| **Phase 4** CSV seed import, library queries, suggestions, diversity engine | `backend/app/services/discovery.py` |
| Phase 4 API + page (5 tabs) | `backend/app/api/v1/discovery.py`, `frontend/src/pages/Discovery.tsx` |
| **Phase 5** DataForSEO client (SERP, search volume, locations; cost and error handling) | `backend/app/services/keywords/dataforseo.py` |
| Phase 5 keyword tracker (runs, history, alerts, competitors, budget guard) | `backend/app/services/keywords/tracker.py` |
| Phase 5 API + page (Rankings, Competitors, Add keywords, Usage) | `backend/app/api/v1/keywords.py`, `frontend/src/pages/Keywords.tsx` |
| **Phase 6** technical checks (robots.txt, sitemap, redirects, canonical/noindex) | `backend/app/services/technical/checks.py` |
| Phase 6 scan runner (history, new/fixed tracking, alerts, scheduler) | `backend/app/services/technical/scanner.py` |
| Phase 6 API + page | `backend/app/api/v1/technical.py`, `frontend/src/pages/Technical.tsx` |
| **Phase 7** tasks, status rules, overdue detection, dashboards | `backend/app/services/tasks.py` |
| Phase 7 API + page (My dashboard, Tasks, Team) | `backend/app/api/v1/tasks.py`, `frontend/src/pages/Tasks.tsx` |
| Phase 2 audit runner, background task, websites/audits API | `services/audit/runner.py`, `workers/tasks.py`, `api/v1/websites.py` |
| Website Audit screen | `frontend/src/pages/Audit.tsx` |
| **Phase 8** report builder (snapshots) and PDF / Excel / CSV exporters | `backend/app/services/reports/` |
| Phase 8 e-mail digest, notifications API, reports API | `backend/app/services/digest.py`, `backend/app/api/v1/{notifications,reports}.py` |
| Phase 8 pages | `frontend/src/pages/{Reports,Notifications}.tsx` |
| Tests (428) | `backend/tests/` |

**No admin rights / no Docker / no Node.js / no database installer?** Follow `START_HERE_WINDOWS.md` (SQLite "lite mode": only Python is needed; the web app is pre-built and served by the backend at http://localhost:8000). The rest of this README describes the PostgreSQL setup for a shared server; every feature works on both databases and all 428 tests pass on both.

## Setup on your laptop (about 10 minutes)
Requirements: Python 3.11+, Node 20+, Docker Desktop.

1. **Configuration**: copy `.env.example` to `.env` (project root) and set `SECRET_KEY`
   (`python -c "import secrets; print(secrets.token_urlsafe(48))"`). Also copy it to `backend/.env`.
2. **Database + Redis**: `docker compose up -d`
3. **Backend**
   ```
   cd backend
   python -m venv .venv
   .venv\Scripts\activate          # Windows   (macOS/Linux: source .venv/bin/activate)
   pip install -r requirements.txt
   alembic upgrade head            # creates all tables, constraints and triggers
   python ../scripts/create_admin.py you@company.com "Your Name"
   uvicorn app.main:app --reload   # API on http://localhost:8000  (docs: /docs)
   ```
4. **Frontend** (new terminal): `cd frontend && npm install && npm run dev` then open http://localhost:5173
5. **Optional demo data**: `python ../scripts/seed_demo.py` (run in `backend`). Demo rows are flagged `is_demo`
   and hidden until you tick "Show demo data". Remove them any time with `--remove`.
6. **Run the tests** (needs a throwaway database whose name contains "test"):
   create it with `docker compose exec db createdb -U seo seo_test`, then
   `TEST_DATABASE_URL=postgresql+psycopg://seo:seo_password@localhost:5432/seo_test pytest`
   (on Windows PowerShell: `$env:TEST_DATABASE_URL="..."; pytest`). The tests refuse to run on any other database.

## Phase 2: running audits
1. Update the database: `alembic upgrade head` (adds the audit tables).
2. **Get a free PageSpeed API key**: open https://console.cloud.google.com, create a project, enable the
   "PageSpeed Insights API", then Credentials > Create credentials > API key (restrict it to that API).
   Put it in `backend/.env` as `PAGESPEED_API_KEY=...`. Free quota applies; see the Google Cloud console for current limits.
   Without a key audits still run, and the report says speed analysis was skipped.
3. **Start the background worker** (second terminal, in `backend`, venv active):
   `celery -A app.workers.celery_app worker --loglevel=info`   (Windows: add `--pool=solo`).
   No Redis/worker handy? Set `CELERY_EAGER=true` in `.env`: audits then run inside the API request (slower request, simpler setup).
4. Open **Website Audit**, pick a client, add a website (or type a URL) and press **Run audit**.

How an audit is judged: an audit is "completed" only after every stage ran. A website that is down is a valid
completed audit with an error. If Redis is not running, the audit is marked failed with a clear message.
Safety: every request goes through the SSRF-safe fetcher, the crawler stays on the website's own domain,
obeys robots.txt, waits 0.5 s between requests, and is capped at 50 pages and 50 extra link checks.

## Phase 3: backlinks
1. Update the database: `alembic upgrade head` (adds verification columns, check history, notifications).
   Any demo backlink marked live without a verification date is reset to *submitted*: nothing is "live" unless verified.
2. Open **Backlink Management** > **+ Log a backlink**. Statuses: pending, in progress, submitted, live, failed, rejected, lost.
   Employees set the first five by hand; **live and lost are set only by the verifier** (the database enforces it).
3. After submitting, save the **page where the backlink appears**. Press **Verify now**, or let the scheduler do it.
4. **Scheduler**: the app re-checks every submitted/live/lost backlink every `AUTO_VERIFY_HOURS` (default 24, set 0 to turn off).
   With Celery: `celery -A app.workers.celery_app beat`. Or run `python ../scripts/verify_backlinks.py` from cron / Task Scheduler.
5. A live backlink is marked **lost** only after `BACKLINK_LOST_AFTER` (default 2) consecutive failed checks, so one flaky
   server does not cause a false alarm. Alerts go to the responsible employee (bell icon), not repeated within 7 days.

What each check records: referring page status, link found or not, dofollow/nofollow (rel nofollow/ugc/sponsored, meta robots),
anchor text, redirect changes, destination page status, last verified date, full history.
Outcomes: link found / link removed / page deleted (404, 410) / server error / unreachable or blocking checks /
inconclusive (page larger than the download limit: nothing is claimed) / no page URL yet.

Duplicate rules at submission: one active backlink per client per site (database-enforced). A second one needs an
administrator override with a reason (saved with name and date). Failed and rejected submissions free the site for a retry.
Another client may use the same site (Known Sites Library rule); other clients' names are hidden from employees.

## Phase 4: discovery and diversity
No database change and no new settings. Open **Discovery & Diversity**:
1. **Import CSV**: upload your own seed list (columns `url` required; `name`, `category`, `submission_url`, `notes` optional;
   comma, semicolon or tab separated; header optional; max 2 MB / 5000 rows). Every row goes through the Section H check.
   New sites are saved; duplicates are excluded and shown with their history; bad rows are reported with their line number.
   Categories should be one of the backlink types (e.g. `business_directory`, `forum`); others are saved but flagged and ignored by diversity.
2. **Known Sites Library**: every site the company knows, with how many clients use it and how many live links it has.
   Choose a client at the top and press *Use for client* to assign an existing site to that client (client-level check only).
   If the client already used it, an administrator can override with a reason. Managers/admins can change a site's status or category.
3. **Suggestions**: unused sites for the chosen client, ranked so the backlink types it has least of come first.
4. **Diversity**: counted from the client's real backlinks (failed/rejected excluded). Warnings need at least 10 backlinks:
   more than 40% in one type, fewer than 5 types, more than 60% nofollow among verified links, or many untyped backlinks.
5. **Overrides** (administrators only): record a single-use override with scope, client and a reason of 15+ characters, and review the full history.

The system never invents sites: everything in the library came from a CSV you uploaded or a backlink you logged by hand.

## Phase 5: keyword and competitor tracking
Needs `alembic upgrade head` (migration 0004) and, for real checks, a DataForSEO account. Open **Keyword Tracking**:
1. Set `DATAFORSEO_LOGIN` (your account email) and `DATAFORSEO_PASSWORD` (the **API password** from the DataForSEO dashboard, not your login password) in `backend/.env`, then restart.
   Without them the page still works for adding keywords and seeing cost estimates; checks are switched off.
2. **Add keywords** (one per line, up to 80 characters and 10 words), pick a location (searchable once connected), device and language.
   The tracked domain is the client's website; give it explicitly if the client has several.
3. **Check rankings**: you always see the estimated cost first. The real position is the organic rank from Google results to the chosen depth
   (default top 20). If the site is not in that depth the keyword is shown as **not found**; the system never guesses a position.
4. History, best position, change since last check, and alerts (dropped out, left page 1, fell 5+ places, reached the top 3) are stored per keyword.
5. **Competitors**: add domains or pick from suggestions (taken from real top-10 results). They cost nothing extra because they are read from the same results.
6. **Search volume** is a separate paid call (one request for up to 1000 keywords). Keyword difficulty and intent are not included, because they need other paid
   endpoints that have not been integrated; the page does not show invented numbers.
7. **Cost protection**: a monthly budget (`DATAFORSEO_MONTHLY_BUDGET_USD`, default 10) stops checks, every paid call is logged (Usage tab for admins and managers),
   failed requests are never retried automatically (retrying would be billed twice), and a run stops after 3 consecutive errors.
   Automatic checks are off unless you set `RANK_CHECK_DAYS` (for example 7).

## Phase 6: technical SEO monitoring
Needs `alembic upgrade head` (migration 0005). No paid API and no new keys. Open **Technical SEO**, choose a website and press **Scan now**
(or wait for the automatic scan: every `TECH_SCAN_HOURS`, default 24, set 0 to switch off; real websites only, never demo data).
A scan reads public pages only, politely (a short pause between requests, 15 to 60 requests in total), through the same SSRF-safe fetcher as the audit.
1. **robots.txt**: missing, failing (5xx), returning a web page instead of text, larger than 500 KB, blocking the whole site (or Googlebot), or not pointing to a sitemap.
2. **Sitemap**: found through robots.txt, `/sitemap.xml` or `/sitemap_index.xml`; invalid XML, a web page instead of XML, empty, over 50,000 URLs, gzip handled with a size limit,
   sitemap indexes (first 5 files), URLs on another domain, http URLs on an https site, duplicates. An even sample of up to `TECH_SAMPLE_URLS` (20) sitemap URLs is status-checked
   (404/410, 5xx, redirects, blocked by robots.txt). If the site answers 401/403/429 to most pages it is reported once as "blocks automated checks" instead of dozens of fake errors.
3. **Redirects**: the four versions of the address (http/https, with/without www) must end on one final URL; http must redirect to https; redirect chains, temporary redirects, loops;
   and a page that does not exist must answer 404 (a "soft 404" is reported).
4. **Canonical and indexing** on the homepage and a sample of sitemap pages (`TECH_SAMPLE_PAGES`, default 8): missing, empty, multiple or invalid canonical, canonical to another domain or http,
   canonical not in `<head>`, sitemap URL whose canonical is a different page, canonical target that is a 404 or redirects, and noindex (meta tag or header) on the homepage or on a page listed in the sitemap.
Every finding is an **error**, **warning** or **recommendation**. Each scan is compared with the previous one: findings are marked **NEW**, and problems that are gone are listed as **fixed**
only if this scan could really look at them again (if the sitemap could not be read, earlier page problems are reported as "not checked again", never as fixed).
New **errors** raise one summary notification (bell) for the people assigned to the client, or the admins if nobody is. The first scan of a website never alerts.

## Phase 7: tasks, employee dashboards, overdue alerts
Needs `alembic upgrade head` (migration 0006). Open **Task Management**:
1. **Tasks**: title, details, type, priority, client, assignee and deadline. Managers and admins can assign work to any active employee (who must be assigned to that client).
   Employees see only tasks assigned to them or created by them, can create tasks for themselves, and cannot see other people's tasks at all.
2. **Status**: pending, in progress, completed, failed. A failed task needs a reason; completed and failed tasks can be reopened. Every change, reassignment, deadline move and comment is kept in the task's activity timeline.
3. **Overdue is calculated, not typed in**: a task is overdue when it is still open after its deadline day. That way, resuming work on a late task can never make the status flip back and forth.
   The deadline day follows `APP_TIMEZONE` (default UTC; for India use `Asia/Kolkata`).
4. **Alerts** (bell): the assignee is told when a task is assigned or its deadline moves; a reminder goes out the day before and on the day (`TASK_REMIND_DAYS`); one overdue alert goes to the assignee and the person who created the task
   (or the admins if nobody is left). Each alert is sent once per deadline; moving the deadline re-arms it. Demo tasks never alert. The check runs every `TASK_CHECK_MINUTES` (default 60) and 30 seconds after the server starts, so a restart cannot hide alerts.
   Admins can also press **Run deadline check now** on the Team tab.
5. **My dashboard**: open, due today, overdue, completed in the period, and the share finished on time (shown as "No data yet" until some finished task had a deadline), plus work recorded elsewhere (backlinks submitted, live and lost, audits, rank checks, technical scans) and a 14-day completion chart.
   Managers can switch to any employee. **Team** (managers and admins) compares everyone side by side.

## API keys
Phase 2: `PAGESPEED_API_KEY` (free). Phase 5: `DATAFORSEO_LOGIN/PASSWORD` (paid).
Keys live only in the server `.env`. Discovery starts from your own CSV seed lists (Phase 4).

## How duplicate prevention works (Section H)
* Every domain is normalized (`www.example.com`, `http://example.com` -> `example.com`) before any check.
* `backlink_sites.normalized_domain` is UNIQUE and `submission_pages.normalized_url` is UNIQUE company-wide, so the
  database itself rejects a second copy, whichever code path or employee tries.
* `suggestions` allows only one `discovery` row per site; `client_site_usage` allows one normal row per (client, site).
* Reusing a known site for another client goes through `reuse_for_client` (client-level check only).
* An administrator override (`override_duplicate`) records admin, date and reason, is single-use, and is checked
  by database triggers (admin only, append-only history, matching site/client/scope).
* Concurrent employees are serialized per domain with a PostgreSQL advisory lock; the test suite runs 20 parallel
  discovery workers and verifies every site goes to exactly one of them.

## Known limits
* Login tokens are stateless (no server-side logout/revocation); disabling a user blocks them immediately.
* The login rate limiter is in memory (fine for one server process).
* PageSpeed and the real-network parts of the audit (DNS, TLS, real sites) could not be exercised against live websites in the
  build environment: they are covered by tests with simulated web servers and simulated Google responses. Run one real audit
  on a site you own after setup, and tell me if anything looks off.
* Pages that need JavaScript to render their content are analysed as served (no headless browser yet).
* DataForSEO was exercised only against a simulated server in the build environment (no internet there) using the documented request and response format.
  Check one real keyword first and compare it with a manual Google search from the same country. Prices in the estimate are approximations; the real cost is read from each response.
* Technical checks read the site as an anonymous visitor. Pages that need JavaScript to show their canonical tag, or that block our User-Agent, can look different to Google. Only a sample of sitemap URLs is tested on each scan, so a problem on an unsampled URL is not seen until the sample reaches it.
* Google results vary by location, device and personalisation, so a position can differ slightly from what you see in your own browser.


## Phase 8: reports, notifications, final checks
- **Reports** (any user, for the clients they can access): pick a client, a period (up to 366 days, not in the future) and the sections (backlinks, keyword rankings, technical SEO, website audit, tasks). The report is saved as a snapshot, so the PDF, Excel and CSV files always match the screen and an old report never changes. Demo data is never included. A section without data says so ("No technical scan has completed yet") instead of showing zeros. Keywords that were not found stay blank; submitted-but-unverified backlinks are not counted as live.
- **Exports**: PDF (landscape, bundled DejaVu font: Latin, Greek and Cyrillic text print correctly; characters outside that, such as Devanagari, print as `?` in the PDF but are intact in Excel and CSV), Excel (Summary sheet plus one sheet per section, frozen header, filters) and CSV (one file per section, or a zip of all). Text that could run as a spreadsheet formula (`=`, `+`, `-`, `@`) is neutralised, because page titles and error messages come from other people's websites.
- **Notifications page** (bell, "View all"): full history, filter by type, unread only, mark read, paging.
- **E-mail digest (optional, off by default)**: set `SMTP_HOST` and `SMTP_FROM` (see `backend/.env.example`), then each user can tick "Send me e-mail" on the Notifications page. One e-mail per run lists their unread alerts of the last 3 days. A notification is marked as e-mailed only after the mail server accepted it, so a failed send is retried on the next run. Admins can press "Send digests now".
- **Final checks added**: a test that walks every API route and proves anonymous and forged-token requests get 401, refresh tokens are rejected as access tokens, deactivated users lose access immediately, employees cannot read other clients' reports, and exports resist formula injection.
- Limits you should know: nothing here was tested against a real mail server or the live internet (this build environment has none); e-mail sending was tested against a fake mail server and the SMTP login/STARTTLS calls against a stand-in.

## Look and feel
The interface uses a soft grey frame, a pill navigation bar, a floating icon rail (light/dark switch, notifications page, log out), borderless rounded white cards and one accent colour (orange). The accent is defined once in `frontend/tailwind.config.js` (`brand`); change those values to re-colour the whole app, then rebuild with `npm run build` (the zip already contains the built version).

**Fonts.** Text uses Helvetica (Arial on Windows, which looks the same). Headings and big numbers use Coolvetica when it is available. Coolvetica is not free for commercial use, so it is not bundled: buy or download a licensed copy, then either install it on the computer, or copy `Coolvetica-Regular.woff2` into `frontend/dist/fonts/` on the server and refresh the browser. Without it, headings fall back to Helvetica.
