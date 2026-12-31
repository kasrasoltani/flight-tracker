"""Checks every active alert, one price lookup per route, and decides who to message."""
from __future__ import annotations

import logging
from datetime import date
from typing import Callable

from . import config
from .prices import PriceClient, PriceError
from .store import Store

log = logging.getLogger(__name__)


def cheapest(client: PriceClient, origin: str, dest: str, period: str) -> dict | None:
    today = date.today().isoformat()
    if len(period) == 7:
        offers = [o for d, o in client.by_day(origin, dest, period).items()
                  if d >= today and o.get("price") is not None]
    else:
        offers = [o for o in client.offers(origin, dest, period) if o.get("price") is not None]
    return min(offers, key=lambda o: o["price"]) if offers else None


def decide(alert: dict, price: float) -> str | None:
    """Why to message (or None): a new low that's a real drop, or crossing the target."""
    prev, target = alert.get("best"), alert.get("target")
    if target is not None and price <= target and (prev is None or prev > target):
        return "target"
    if prev is not None and price <= prev * (1 - config.DROP_ALERT_PCT / 100):
        return "drop"
    return None


def format_alert(alert: dict, offer: dict, reason: str, site_url: str = "") -> str:
    price = f"{offer['price']:,.0f} {offer['currency']}"
    why = (f"under your target of {alert['target']:,.0f}" if reason == "target"
           else f"down from {alert['best']:,.0f}")
    when = (offer.get("departure_at") or "")[:16].replace("T", " ")
    airline = offer.get("airline_name") or offer.get("airline") or ""
    stops = "direct" if not offer.get("transfers") else f"{offer['transfers']} stop(s)"
    lines = [f"✈️ <b>{alert['label']}</b> ({alert['period']})",
             f"Now <b>{price}</b>, {why}.",
             f"{when} · {airline} · {stops}".strip(" ·")]
    if offer.get("link"):
        lines.append(f'<a href="{offer["link"]}">Check this ticket</a>')
    if site_url:
        lines.append(f'<a href="{site_url}">Search more options</a>')
    lines.append("Prices are from recent searches and can change. /list to see your alerts.")
    return "\n".join(lines)


def check_all(store: Store, client_for: Callable[[str], PriceClient],
              send: Callable[[int, str], bool], site_url: str = "") -> int:
    """Check every active alert once. Returns how many messages were sent."""
    store.expire(date.today().isoformat())
    groups: dict[tuple, list[dict]] = {}
    for a in store.all_active():
        groups.setdefault((a["origin"], a["dest"], a["period"], a["currency"]), []).append(a)
    sent = 0
    for (o, d, period, cur), alerts in groups.items():
        try:
            offer = cheapest(client_for(cur), o, d, period)
        except PriceError as e:
            log.warning("alert check %s-%s %s: %s", o, d, period, e)
            continue
        if not offer:
            continue
        for a in alerts:
            reason = decide(a, offer["price"])
            if reason and send(a["chat_id"], format_alert(a, offer, reason, site_url)):
                sent += 1
            best = offer["price"] if a.get("best") is None else min(a["best"], offer["price"])
            store.record_check(a["id"], offer["price"], best)
    return sent
