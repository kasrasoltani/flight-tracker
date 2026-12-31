"""Watchlist: re-check saved routes every few hours, Telegram you when the price drops."""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from datetime import date, datetime, timezone

import requests

from . import config
from .prices import PriceClient, PriceError

log = logging.getLogger(__name__)
WATCH_FILE = config.DATA_DIR / "watchlist.json"
_lock = threading.Lock()


def load() -> list[dict]:
    if not WATCH_FILE.exists():
        return []
    return json.loads(WATCH_FILE.read_text(encoding="utf-8"))


def _save(items: list[dict]) -> None:
    tmp = WATCH_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(WATCH_FILE)


def add(origin: str, dest: str, when: str, label: str = "", target: float | None = None) -> dict:
    item = {"id": uuid.uuid4().hex[:8], "origin": origin.upper(), "dest": dest.upper(),
            "when": when, "label": label or f"{origin.upper()} → {dest.upper()}",
            "target": target, "best": None, "last": None, "checked_at": None, "history": []}
    with _lock:
        items = load()
        items.append(item)
        _save(items)
    return item


def remove(item_id: str) -> bool:
    with _lock:
        items = load()
        kept = [i for i in items if i["id"] != item_id]
        _save(kept)
    return len(kept) != len(items)


def cheapest(client: PriceClient, item: dict) -> dict | None:
    when = item["when"]
    if len(when) == 7:                                   # a whole month
        days = client.by_day(item["origin"], item["dest"], when)
        today = date.today().isoformat()
        offers = [o for d, o in days.items() if d >= today and o.get("price") is not None]
    else:
        offers = [o for o in client.offers(item["origin"], item["dest"], when) if o.get("price") is not None]
    return min(offers, key=lambda o: o["price"]) if offers else None


def notify(text: str) -> bool:
    if not (config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID):
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage",
                          data={"chat_id": config.TELEGRAM_CHAT_ID, "text": text,
                                "parse_mode": "HTML", "disable_web_page_preview": "true"}, timeout=15)
        return r.ok
    except requests.RequestException:
        return False


def check_all(client: PriceClient) -> list[str]:
    """Check every watched route once. Returns the alert texts it sent (or would send)."""
    alerts = []
    with _lock:
        items = load()
    for it in items:
        if len(it["when"]) == 10 and it["when"] < date.today().isoformat():
            continue                                      # date has passed
        try:
            best = cheapest(client, it)
        except PriceError as e:
            log.warning("watch %s: %s", it["label"], e)
            continue
        if not best:
            continue
        price, prev = best["price"], it.get("best")
        it["last"] = price
        it["checked_at"] = datetime.now(timezone.utc).isoformat(timespec="minutes")
        it["history"] = (it.get("history") or [])[-60:] + [[it["checked_at"], price]]
        dropped = prev is not None and price <= prev * (1 - config.DROP_ALERT_PCT / 100)
        hit_target = it.get("target") is not None and price <= it["target"] and (prev is None or prev > it["target"])
        if dropped or hit_target:
            why = "hit your target" if hit_target else f"dropped from {prev:,.0f}"
            text = (f"✈️ <b>{it['label']}</b> ({it['when']})\n"
                    f"Now <b>{price:,.0f} {best['currency']}</b>, {why}.\n"
                    f"{(best.get('departure_at') or '')[:16].replace('T', ' ')} · {best.get('airline') or ''}\n"
                    f"{best.get('link') or ''}")
            notify(text)
            alerts.append(text)
        if prev is None or price < prev:
            it["best"] = price
    with _lock:
        current = {i["id"]: i for i in load()}
        for it in items:
            if it["id"] in current:
                current[it["id"]].update({k: it[k] for k in ("best", "last", "checked_at", "history")})
        _save(list(current.values()))
    return alerts


def start_background(client: PriceClient) -> threading.Thread:
    def loop():
        time.sleep(60)                                    # let the app start first
        while True:
            try:
                check_all(client)
            except Exception:
                log.exception("watchlist check failed")
            time.sleep(config.WATCH_EVERY_HOURS * 3600)
    t = threading.Thread(target=loop, name="watchlist", daemon=True)
    t.start()
    return t
