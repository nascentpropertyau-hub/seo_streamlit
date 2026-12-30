import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = Path(tempfile.mkdtemp()) / "streamlit_test.db"
os.environ.update(DATABASE_URL=os.environ.get("STREAMLIT_TEST_DATABASE_URL", f"sqlite:///{DB}"), SETUP_CODE="open-sesame", DISABLE_SCHEDULER="1",
                  SECRET_KEY="test-secret-key-for-pytest-only-0123456789", CRAWL_DELAY_SECONDS="0",
                  DATAFORSEO_LOGIN="", DATAFORSEO_PASSWORD="", PAGESPEED_API_KEY="", SMTP_HOST="", GEMINI_API_KEY="")
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]
