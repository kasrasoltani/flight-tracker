"""SQLite store for Telegram users and their price alerts."""
from __future__ import annotations

import json
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config

MAX_ACTIVE_PER_USER = 5
PENDING_TTL_HOURS = 24

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    chat_id     INTEGER PRIMARY KEY,
    name        TEXT,
    created_at  TEXT
);
CREATE TABLE IF NOT EXISTS alerts (
    id          TEXT PRIMARY KEY,
    chat_id     INTEGER,             -- NULL until the person taps Start in Telegram
    origin      TEXT NOT NULL,
    dest        TEXT NOT NULL,
    period      TEXT NOT NULL,       -- 'YYYY-MM' (whole month) or 'YYYY-MM-DD'
    label       TEXT,
    currency    TEXT NOT NULL,
    target      REAL,
    status      TEXT NOT NULL,       -- pending | active | stopped
    best        REAL,
    last        REAL,
    checked_at  TEXT,
    history     TEXT DEFAULT '[]',
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS alerts_status ON alerts(status);
CREATE INDEX IF NOT EXISTS alerts_chat ON alerts(chat_id);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class LimitReached(Exception):
    pass


class Store:
    def __init__(self, path: Path | None = None):
        self.path = path or (config.DATA_DIR / "flightfinder.sqlite")
        self._lock = threading.Lock()
        self.db = sqlite3.connect(str(self.path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def _q(self, sql: str, args=()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def _x(self, sql: str, args=()) -> int:
        with self._lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur.rowcount

    # ------------------------------------------------------------------ alerts
    def create_pending(self, origin: str, dest: str, period: str, label: str, currency: str,
                       target: float | None) -> dict:
        aid = secrets.token_urlsafe(9).replace("-", "x").replace("_", "y")   # safe for /start
        self._x("INSERT INTO alerts (id, origin, dest, period, label, currency, target, status, created_at) "
                "VALUES (?,?,?,?,?,?,?,'pending',?)",
                (aid, origin.upper(), dest.upper(), period, label, currency.lower(), target, _now()))
        return self.get(aid)

    def get(self, aid: str) -> dict | None:
        rows = self._q("SELECT * FROM alerts WHERE id=?", (aid,))
        return rows[0] if rows else None

    def activate(self, aid: str, chat_id: int, name: str = "") -> dict:
        """Link a pending alert to the Telegram user who tapped Start."""
        a = self.get(aid)
        if not a:
            raise KeyError("unknown alert")
        if a["status"] == "active" and a["chat_id"] == chat_id:
            return a
        if a["status"] != "pending":
            raise KeyError("alert already used")
        if len(self.active_for(chat_id)) >= MAX_ACTIVE_PER_USER:
            raise LimitReached
        self._x("INSERT OR IGNORE INTO users (chat_id, name, created_at) VALUES (?,?,?)", (chat_id, name, _now()))
        self._x("UPDATE alerts SET chat_id=?, status='active' WHERE id=?", (chat_id, aid))
        return self.get(aid)

    def active_for(self, chat_id: int) -> list[dict]:
        return self._q("SELECT * FROM alerts WHERE chat_id=? AND status='active' ORDER BY created_at", (chat_id,))

    def stop(self, aid: str, chat_id: int) -> bool:
        return self._x("UPDATE alerts SET status='stopped' WHERE id=? AND chat_id=?", (aid, chat_id)) > 0

    def stop_all(self, chat_id: int) -> int:
        return self._x("UPDATE alerts SET status='stopped' WHERE chat_id=? AND status='active'", (chat_id,))

    def all_active(self) -> list[dict]:
        return self._q("SELECT * FROM alerts WHERE status='active'")

    def record_check(self, aid: str, price: float, best: float | None) -> None:
        a = self.get(aid)
        hist = json.loads(a.get("history") or "[]")[-60:] + [[_now(), price]]
        self._x("UPDATE alerts SET last=?, best=?, checked_at=?, history=? WHERE id=?",
                (price, best, _now(), json.dumps(hist), aid))

    def expire(self, today: str) -> int:
        """Drop never-confirmed links after a day, and alerts whose date has passed."""
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=PENDING_TTL_HOURS)).isoformat(timespec="seconds")
        n = self._x("DELETE FROM alerts WHERE status='pending' AND created_at < ?", (cutoff,))
        n += self._x("UPDATE alerts SET status='stopped' WHERE status='active' AND "
                     "((length(period)=10 AND period < ?) OR (length(period)=7 AND period < ?))",
                     (today, today[:7]))
        return n

    def stats(self) -> dict:
        r = self._q("SELECT COUNT(DISTINCT chat_id) users, COUNT(*) alerts FROM alerts WHERE status='active'")[0]
        return {"users": r["users"], "active_alerts": r["alerts"]}
