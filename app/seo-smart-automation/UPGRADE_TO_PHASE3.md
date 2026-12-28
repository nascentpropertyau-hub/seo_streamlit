# Upgrade a running copy (GitHub Codespaces) to Phase 3

Your data lives in `backend/seo_app.db`. The steps below keep it.

1. Stop the server (Ctrl+C in the terminal that runs uvicorn).
2. In Codespaces, drag the new zip (`seo-smart-automation-phase3.zip`) into the file explorer (top level).
3. In the terminal, from the folder that contains `seo-smart-automation`:
   ```bash
   cp seo-smart-automation/backend/seo_app.db ~/seo_app.db.backup     # safety copy
   cp seo-smart-automation/backend/.env ~/env.backup
   unzip -o "$(ls -t *.zip | head -1)"                                 # overwrites code, keeps your db and .env
   cd seo-smart-automation/backend
   source .venv/bin/activate
   pip install -r requirements.txt
   alembic upgrade head                                                # applies migration 0003
   uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```
4. Open the forwarded port as before and choose **Backlink Management**.

If `unzip` replaced your `.env` or database by mistake, copy the backups back (`cp ~/env.backup seo-smart-automation/backend/.env`).
Codespaces stops after idle time, and the built-in scheduler only runs while the server runs.
