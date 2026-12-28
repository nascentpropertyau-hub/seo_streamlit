# Upgrade a running copy (GitHub Codespaces) to Phase 4

Phase 4 has no database change, so your data and `.env` stay as they are.

1. Stop the server (Ctrl+C in the terminal that runs uvicorn).
2. Drag `seo-smart-automation-phase4.zip` into the Codespaces file explorer (top level, next to the `seo-smart-automation` folder).
3. In the terminal, from that folder:
   ```bash
   cp seo-smart-automation/backend/seo_app.db ~/seo_app.db.backup      # safety copy
   unzip -o "$(ls -t *.zip | head -1)"                                  # overwrites code only (the zip holds no db or .env)
   cd seo-smart-automation/backend
   source .venv/bin/activate
   alembic upgrade head                                                 # nothing to apply; safe to run
   uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```
4. Open **Discovery & Diversity**. If the page looks like the old one, hard-refresh the browser (Ctrl+Shift+R).

Try it: upload a small CSV of 5-10 real directories, upload the same file again (everything should come back as duplicate
with history), then choose a client, open the Known Sites Library and press *Use for client*.
