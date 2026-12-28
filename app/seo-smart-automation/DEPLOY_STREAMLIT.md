# Streamlit edition

The Streamlit pages in `st_app/` call the existing backend in the same process, so login, per-client
permissions, duplicate rules, rate limits and report generation are the same code as before.

## Run on your computer
    pip install -r requirements.txt
    SETUP_CODE="any private phrase" streamlit run streamlit_app.py

On Windows PowerShell: `$env:SETUP_CODE="any private phrase"; streamlit run streamlit_app.py`
Or copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and edit it.

## Deploy on Streamlit Community Cloud
1. Push this folder to a GitHub repository (keep it private).
2. Create a hosted PostgreSQL database and copy its connection string.
3. In Streamlit Cloud, create an app with main file `streamlit_app.py`, Python 3.12 or newer.
4. Paste the settings from `.streamlit/secrets.toml.example` into **Secrets**, with real values.
5. Open the app and create the first administrator using your `SETUP_CODE`.

Without `DATABASE_URL` the app uses a local SQLite file, which Streamlit Cloud deletes on restart.

## What is different from the React app
- Reloading the browser tab signs you out.
- An audit runs while you wait; keep the page open until it finishes.
- Scheduled checks (backlinks, rank checks, scans, deadline alerts, e-mail digest) run only while the app
  is awake. A sleeping free app skips them.
- New: an Administration page for users, clients and client access. Removing access is not offered,
  because the backend has no endpoint for it.
- Notifications name the page to open instead of linking to it, and the unread count is in the sidebar.

## Tests
    pip install pytest
    pytest streamlit_tests
