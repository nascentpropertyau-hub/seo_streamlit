# SEO Smart Automation: user guide

Roles: **admin** (everything, users, duplicate overrides), **manager** (all clients, assign work, team view), **employee** (only the clients assigned to them).

| Module | What to do there |
|---|---|
| Dashboard | Real counts only; filter by client, website, employee and dates. |
| Website Audit | Enter a client website; get crawl issues, speed (needs PAGESPEED_API_KEY) and on-page findings. |
| Backlink Management | Record each backlink you submit. Only the verifier marks one *live* or *lost*; lost ones alert the owner. |
| Discovery & Diversity | Import your own CSV seed lists; get suggestions that were never used for this client (duplicates are blocked; admins may override with a reason). |
| Keyword Tracking | Add keywords; "Check rankings" uses DataForSEO within the monthly budget. Blank position = not found. |
| Technical SEO | robots.txt, sitemap, redirects, canonical/noindex. Shows what is new and what was fixed since the last scan. |
| Task Management | Create, assign, start, complete or fail (with a reason). Overdue is worked out from the deadline; people are alerted once. |
| Reports | Generate a saved snapshot per client and period; export PDF, Excel, CSV. |
| Bell / Notifications | Alerts for you. Optional e-mail digest. |

Honesty rules the system follows: no invented sites, metrics or rankings; "no data yet" is shown instead of zero; demo data is labelled and never goes into reports.

Troubleshooting: forgot a password, ask an admin; a page looks old, press Ctrl+Shift+R; the server stopped, restart uvicorn (see `UPGRADE_TO_PHASE8.md`).
