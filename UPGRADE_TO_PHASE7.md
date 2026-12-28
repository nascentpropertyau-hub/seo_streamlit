# Upgrade a running copy (GitHub Codespaces) to Phase 7

Phase 7 **changes the tasks table and adds one table** (migration 0006), so `alembic upgrade head` is required. Existing tasks (for example demo tasks) are kept.
No new keys or paid services.

1. Stop the server (Ctrl+C in the terminal that runs uvicorn).
2. Drag `seo-smart-automation-phase7.zip` into the Codespaces file explorer (top level, next to the `seo-smart-automation` folder).
3. In the terminal, from that folder:
   ```bash
   cp seo-smart-automation/backend/seo_app.db ~/seo_app.db.backup      # safety copy
   unzip -o "$(ls -t *.zip | head -1)"                                  # overwrites code only (the zip holds no db or .env)
   cd seo-smart-automation/backend
   source .venv/bin/activate
   alembic upgrade head                                                 # adds task columns and the task timeline table
   uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```
4. Open **Task Management** (hard-refresh with Ctrl+Shift+R if you still see the old page).

## Set your time zone (recommended)
Add to `backend/.env` and restart, so "due today" and "overdue" follow your own calendar day:
```
APP_TIMEZONE=Asia/Kolkata
```

## Try it
1. As a manager or admin: Task Management, Tasks, **New task**; assign it to an employee with a deadline. The employee sees a bell notification.
2. As the employee: open the task, press Start, then Mark complete (or Mark failed, which asks for a reason). Add a comment.
3. Alerts: a reminder arrives the day before and on the day of a deadline, and an overdue alert the day after it passes. Admins can press **Run deadline check now** on the Team tab to trigger the check immediately (it only sends what is due).
4. The Team tab shows each employee's open, overdue and finished work and what they recorded in the other modules.
