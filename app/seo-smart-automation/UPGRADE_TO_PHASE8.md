# Upgrade a running copy (GitHub Codespaces) to Phase 8 (final)

Phase 8 **adds three tables** (migration 0007) and **two Python packages** (reportlab for PDF, openpyxl for Excel), so both `pip install` and `alembic upgrade head` are required. Nothing existing is changed.

1. Stop the server (Ctrl+C in the terminal that runs uvicorn).
2. Drag `seo-smart-automation-phase8.zip` into the Codespaces file explorer (top level, next to the `seo-smart-automation` folder).
3. In the terminal, from that folder:
   ```bash
   cp seo-smart-automation/backend/seo_app.db ~/seo_app.db.backup      # safety copy
   unzip -o "$(ls -t *.zip | head -1)"                                  # overwrites code only (no db or .env in the zip)
   cd seo-smart-automation/backend
   source .venv/bin/activate
   pip install -r requirements.txt                                      # adds reportlab and openpyxl
   alembic upgrade head                                                 # adds reports, user_prefs, notification_deliveries
   uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```
4. Open **Reports** (hard-refresh with Ctrl+Shift+R if you still see the old page).

## Try it
1. Reports: choose a client and period, **Generate report**, then download PDF, Excel or CSV.
2. Bell, **View all and e-mail settings**: filter, mark read.
3. E-mail (optional): add `SMTP_HOST` and `SMTP_FROM` (and user/password if your server needs them) to `backend/.env`, restart, then tick "Send me e-mail" on the Notifications page.

## Backups (do this regularly)
Lite mode keeps everything in one file, `backend/seo_app.db`. Copy it somewhere safe weekly (and before every upgrade). On PostgreSQL use `pg_dump`.
