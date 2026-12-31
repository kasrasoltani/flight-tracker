"""Flight prices from the Travelpayouts (Aviasales) Data API.

These are cached prices found by real users' searches in the last few days, not a live
booking engine. They're good for comparing routes and dates; confirm the final price on
the booking site before you pay.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from datetime import datetime, timedelta

import requests

from . import config

log = logging.getLogger(__name__)
API = "https://api.travelpayouts.com"


class PriceError(Exception):
    pass


class _Cache:
    def __init__(self, path):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS c (k TEXT PRIMARY KEY, t REAL, v TEXT)")

    def get(self, key: str, max_age_s: float):
        with self._lock:
            row = self._db.execute("SELECT t, v FROM c WHERE k=?", (key,)).fetchone()
        if row and time.time() - row[0] < max_age_s:
            return json.loads(row[1])
        return None

    def put(self, key: str, value):
        with self._lock:
            self._db.execute("REPLACE INTO c VALUES (?,?,?)", (key, time.time(), json.dumps(value)))
            self._db.commit()


def _offer(raw: dict, currency: str) -> dict:
    """Normalise one ticket record."""
    dep = raw.get("departure_at")
    dur = raw.get("duration_to") or raw.get("duration")
    arr = None
    if dep and dur:
        try:
            arr = (datetime.fromisoformat(dep) + timedelta(minutes=int(dur))).isoformat()
        except ValueError:
            arr = None
    link = raw.get("link")
    return {
        "origin": raw.get("origin"),
        "destination": raw.get("destination"),
        "origin_airport": raw.get("origin_airport") or raw.get("origin"),
        "destination_airport": raw.get("destination_airport") or raw.get("destination"),
        "price": raw.get("price") if raw.get("price") is not None else raw.get("value"),
        "currency": currency.upper(),
        "airline": raw.get("airline"),
        "flight_number": raw.get("flight_number"),
        "departure_at": dep,
        "arrival_at": arr,
        "duration_min": int(dur) if dur else None,
        "transfers": raw.get("transfers", raw.get("number_of_changes")),
        "link": f"https://www.aviasales.com{link}" if link and link.startswith("/") else link,
    }


class PriceClient:
    def __init__(self, token: str | None = None, currency: str | None = None,
                 market: str | None = None, cache_hours: float | None = None, session=None):
        self.token = config.TRAVELPAYOUTS_TOKEN if token is None else token
        self.currency = (currency or config.CURRENCY).lower()
        self.market = config.MARKET if market is None else market
        self.max_age = 3600 * (config.PRICE_CACHE_HOURS if cache_hours is None else cache_hours)
        self.http = session or requests.Session()
        self.cache = _Cache(config.CACHE_DIR / "prices.sqlite")

    @property
    def ready(self) -> bool:
        return bool(self.token)

    def _get(self, path: str, params: dict) -> dict:
        if not self.token:
            raise PriceError("No Travelpayouts token yet. Add TRAVELPAYOUTS_TOKEN to .env and restart.")
        params = {k: v for k, v in params.items() if v not in (None, "")}
        params["currency"] = self.currency
        if self.market:
            params.setdefault("market", self.market)
        key = path + "?" + "&".join(f"{k}={params[k]}" for k in sorted(params))
        hit = self.cache.get(key, self.max_age)
        if hit is not None:
            return hit
        try:
            r = self.http.get(API + path, params=params, timeout=25,
                              headers={"X-Access-Token": self.token, "Accept-Encoding": "gzip, deflate"})
        except requests.RequestException as e:
            raise PriceError(f"Couldn't reach Travelpayouts: {e}")
        if r.status_code in (401, 403):
            raise PriceError("Travelpayouts rejected the token. Check TRAVELPAYOUTS_TOKEN in .env.")
        if r.status_code == 429:
            raise PriceError("Too many price requests right now. Wait a minute and try again.")
        try:
            data = r.json()
        except ValueError:
            raise PriceError(f"Unexpected answer from Travelpayouts (HTTP {r.status_code}).")
        if r.status_code >= 400 or data.get("success") is False:
            raise PriceError(f"Travelpayouts error: {data.get('error') or r.status_code}")
        self.cache.put(key, data)
        return data

    # ------------------------------------------------------------------ endpoints
    def offers(self, origin: str, dest: str, departure: str, direct: bool = False,
               limit: int = 30) -> list[dict]:
        """Tickets for a day (YYYY-MM-DD) or month (YYYY-MM), cheapest first."""
        data = self._get("/aviasales/v3/prices_for_dates", {
            "origin": origin, "destination": dest, "departure_at": departure,
            "one_way": "true", "direct": "true" if direct else "false",
            "sorting": "price", "limit": limit,
        })
        return [_offer(x, self.currency) for x in data.get("data", [])]

    def by_day(self, origin: str, dest: str, month: str, direct: bool = False) -> dict[str, dict]:
        """Cheapest ticket for each day of a month: {'2027-02-03': offer, ...}"""
        data = self._get("/aviasales/v3/grouped_prices", {
            "origin": origin, "destination": dest, "group_by": "departure_at",
            "departure_at": month, "direct": "true" if direct else "false",
        })
        return {d: _offer(v, self.currency) for d, v in (data.get("data") or {}).items()}

    def by_month(self, origin: str, dest: str) -> dict[str, dict]:
        """Cheapest ticket per month for the coming months."""
        data = self._get("/aviasales/v3/grouped_prices", {
            "origin": origin, "destination": dest, "group_by": "month",
        })
        return {m: _offer(v, self.currency) for m, v in (data.get("data") or {}).items()}
