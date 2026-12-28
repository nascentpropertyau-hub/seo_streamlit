# Upgrade a running copy (GitHub Codespaces) to Phase 5

Phase 5 **adds six database tables** (migration 0004), so `alembic upgrade head` is required.

1. Stop the server (Ctrl+C in the terminal that runs uvicorn).
2. Drag `seo-smart-automation-phase5.zip` into the Codespaces file explorer (top level, next to the `seo-smart-automation` folder).
3. In the terminal, from that folder:
   ```bash
   cp seo-smart-automation/backend/seo_app.db ~/seo_app.db.backup      # safety copy
   unzip -o "$(ls -t *.zip | head -1)"                                  # overwrites code only (the zip holds no db or .env)
   cd seo-smart-automation/backend
   source .venv/bin/activate
   pip install -r requirements.txt                                      # nothing new, safe to run
   alembic upgrade head                                                 # creates the keyword tables
   uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```
4. Open **Keyword Tracking** (hard-refresh with Ctrl+Shift+R if you still see the old page).

## Connect DataForSEO (optional until you are ready to pay)
Add to `backend/.env`, then restart the server:
```
DATAFORSEO_LOGIN=your-account-email
DATAFORSEO_PASSWORD=your-API-password
DATAFORSEO_MONTHLY_BUDGET_USD=10
```
The password is the **API password** shown in the DataForSEO dashboard (API Access), not the one you log in with.
In Codespaces you can also store them as Codespaces secrets with the same names.

## First real test (costs a few cents)
1. Add 2 or 3 keywords for a client whose site you know ranks for something. Keep depth at the default.
2. Press **Check rankings**, read the cost shown, confirm.
3. Search the same keyword in Google yourself, same country. The position should match or be very close.
4. Open the **Usage** tab (admin/manager) to see what was charged.
