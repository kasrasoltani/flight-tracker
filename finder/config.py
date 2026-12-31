"""Settings, read from the .env file next to app.py."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = BASE_DIR / "data"
CACHE_DIR = DATA_DIR / "cache"
for _d in (DATA_DIR, CACHE_DIR):
    _d.mkdir(parents=True, exist_ok=True)

TRAVELPAYOUTS_TOKEN = os.getenv("TRAVELPAYOUTS_TOKEN", "").strip()
CURRENCY = os.getenv("CURRENCY", "usd").strip().lower()
MARKET = os.getenv("MARKET", "").strip().lower()          # optional, e.g. "tr"
PRICE_CACHE_HOURS = float(os.getenv("PRICE_CACHE_HOURS", "3"))
DATASET_MAX_AGE_DAYS = float(os.getenv("DATASET_MAX_AGE_DAYS", "14"))

# Path search
MAX_HUBS = int(os.getenv("MAX_HUBS", "8"))                 # hubs priced per search
MAX_DETOUR = float(os.getenv("MAX_DETOUR", "1.6"))         # hub path ≤ 1.6× the straight distance
MIN_CONNECTION_MIN = int(os.getenv("MIN_CONNECTION_MIN", "150"))     # self-transfer: at least 2.5 h
MAX_CONNECTION_MIN = int(os.getenv("MAX_CONNECTION_MIN", "1440"))    # and at most 24 h

# Telegram price alerts for everyone (optional)
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
PUBLIC_URL = os.getenv("PUBLIC_URL", "").strip().rstrip("/")     # your site's address, used in messages
WATCH_EVERY_HOURS = float(os.getenv("WATCH_EVERY_HOURS", "3"))
DROP_ALERT_PCT = float(os.getenv("DROP_ALERT_PCT", "5"))

# Abuse limits per visitor (IP)
SEARCHES_PER_10_MIN = int(os.getenv("SEARCHES_PER_10_MIN", "30"))
ALERT_LINKS_PER_HOUR = int(os.getenv("ALERT_LINKS_PER_HOUR", "10"))

# Web server
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8800"))
