# Run on a Windows laptop with NOTHING to install except Python packages

This "lite mode" uses SQLite (a database file built into Python), so you do NOT need PostgreSQL, Docker,
Node.js or admin rights. The web app is pre-built and served by the backend.
Good for one person or a small team of ~5 on one computer. (For a shared server later, switch to PostgreSQL.)

You need: **Python 3.10 or newer** (check with `python --version`) and internet access for `pip install`.
All commands are for PowerShell.

## One-time setup
```powershell
cd "<path-to>\seo-smart-automation\backend"
copy .env.example .env
notepad .env
```
In Notepad change ONLY this line (type any long random text, 40+ characters), save, close:
```
SECRET_KEY=type-any-long-random-text-here-at-least-40-characters
```
Leave `DATABASE_URL=sqlite:///./seo_app.db` and `CELERY_EAGER=true` as they are. Then:
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
alembic upgrade head
python ..\scripts\create_admin.py you@company.com "Your Name"
```
(`create_admin.py` asks you to choose a password, minimum 10 characters.)
If PowerShell refuses the activate script, run `Set-ExecutionPolicy -Scope Process Bypass` and try again.

## Every time you want to use it
```powershell
cd "<path-to>\seo-smart-automation\backend"
.venv\Scripts\Activate.ps1
uvicorn app.main:app
```
Open **http://localhost:8000** and sign in. Stop with Ctrl+C. Your data is the file `backend\seo_app.db`
(copy it to make a backup).

## First use
1. Open **Website Audit**, click **+ New client**, type a name, Save client.
2. Click **+ Add website to client**, enter the site's address, Save website.
3. Press **Run audit**. (Optional: put a free `PAGESPEED_API_KEY` in `backend\.env`; see README.)
4. Optional demo data: `python ..\scripts\seed_demo.py`, then tick "Show demo data" on the Dashboard.

## Troubleshooting
* `pip install` fails with a proxy, SSL or "could not find a version" error: your company network blocks PyPI.
  Ask IT for the internal package mirror, then `pip install -r requirements.txt --index-url <mirror-url>`, or tell me the error.
* `python` is not recognized: try `py` instead of `python` everywhere.
* Audit says "cannot resolve host" or times out: the company firewall/proxy blocks that site from this computer.
  The audit tool does not use the company proxy settings on purpose (a safety feature), so some networks cannot be audited.
* To use PostgreSQL later, see README.md.
