# Upgrade a running copy (GitHub Codespaces) to Phase 6

Phase 6 **adds two database tables** (migration 0005), so `alembic upgrade head` is required. No new keys or paid services.

1. Stop the server (Ctrl+C in the terminal that runs uvicorn).
2. Drag `seo-smart-automation-phase6.zip` into the Codespaces file explorer (top level, next to the `seo-smart-automation` folder).
3. In the terminal, from that folder:
   ```bash
   cp seo-smart-automation/backend/seo_app.db ~/seo_app.db.backup      # safety copy
   unzip -o "$(ls -t *.zip | head -1)"                                  # overwrites code only (the zip holds no db or .env)
   cd seo-smart-automation/backend
   source .venv/bin/activate
   alembic upgrade head                                                 # creates the technical scan tables
   uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```
4. Open **Technical SEO** (hard-refresh with Ctrl+Shift+R if you still see the old page).

## Try it
1. Make sure a client has a website (Website Audit page).
2. Technical SEO, open the website, press **Scan now**. It takes well under a minute.
3. Open the real site in your browser and confirm a finding or two by hand (for example visit `/robots.txt` and `/sitemap.xml`).
4. Scan again later: new problems get a NEW badge and, for errors, a notification in the bell.

Automatic scans run in the same built-in scheduler as backlink verification (every `AUTO_VERIFY_HOURS`, default 24), and only websites
whose last scan is older than `TECH_SCAN_HOURS`. To switch them off, put `TECH_SCAN_HOURS=0` in `backend/.env`.
