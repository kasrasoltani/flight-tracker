"""One search: route analysis + prices + self-transfer combos + date insights."""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from statistics import mean
from urllib.parse import quote

from . import config
from .data import Dataset
from .paths import find_paths
from .prices import PriceClient, PriceError

log = logging.getLogger(__name__)
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


class SearchError(Exception):
    pass


IRAN_NOTE = ("Iran note: since the 2026 conflict and sanctions, foreign airlines don't fly to Iran and many "
             "countries have suspended Iranian airlines. Only routes with tickets seen in the last few days are "
             "shown, but schedules change fast. Always confirm with the airline or agency.")


def _dt(s: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(s) if s else None
    except ValueError:
        return None


def connection_minutes(leg1: dict, leg2: dict) -> int | None:
    """Minutes between landing from leg 1 and taking off on leg 2 (None if unknown)."""
    arr, dep = _dt(leg1.get("arrival_at")), _dt(leg2.get("departure_at"))
    if not arr or not dep:
        return None
    return int((dep - arr).total_seconds() // 60)


def combine(legs1: list[dict], legs2: list[dict], limit: int = 3) -> list[dict]:
    """Cheapest workable two-ticket pairs (leg 2 leaves 2.5–24 h after leg 1 lands)."""
    pairs = []
    for a in legs1:
        for b in legs2:
            if a.get("price") is None or b.get("price") is None:
                continue
            gap = connection_minutes(a, b)
            if gap is None:
                # No arrival time known: only allow if leg 2 is on a later calendar day
                da, db = _dt(a.get("departure_at")), _dt(b.get("departure_at"))
                if not da or not db or db.date() <= da.date():
                    continue
            elif not (config.MIN_CONNECTION_MIN <= gap <= config.MAX_CONNECTION_MIN):
                continue
            pairs.append({"total": a["price"] + b["price"], "connection_min": gap, "legs": [a, b]})
    pairs.sort(key=lambda p: p["total"])
    return pairs[:limit]


def google_flights_url(o: str, d: str, when: str) -> str:
    return "https://www.google.com/travel/flights?q=" + quote(f"Flights from {o} to {d} on {when}")


def date_insights(calendar: dict[str, dict], months: dict[str, dict]) -> dict:
    today = date.today()
    priced = {d: o["price"] for d, o in calendar.items()
              if o.get("price") is not None and d >= today.isoformat()}
    out: dict = {}
    if priced:
        cheapest = min(priced, key=priced.get)
        priciest = max(priced, key=priced.get)
        avg = mean(priced.values())
        by_wd: dict[int, list] = {}
        for d, p in priced.items():
            by_wd.setdefault(date.fromisoformat(d).weekday(), []).append(p)
        wd_avg = {WEEKDAYS[k]: round(mean(v)) for k, v in sorted(by_wd.items())}
        out.update({
            "cheapest_day": {"date": cheapest, "price": priced[cheapest]},
            "priciest_day": {"date": priciest, "price": priced[priciest]},
            "month_average": round(avg),
            "weekday_average": wd_avg,
            "cheapest_weekday": min(wd_avg, key=wd_avg.get) if len(wd_avg) >= 3 else None,
            "days_with_prices": len(priced),
        })
    this_month = today.strftime("%Y-%m")
    mp = {m: o["price"] for m, o in months.items()
          if o.get("price") is not None and m[:7] >= this_month}
    if mp:
        best = min(mp, key=mp.get)
        out["cheapest_month"] = {"month": best, "price": mp[best]}
    return out


def run_search(ds: Dataset, client: PriceClient, origin: str, dest: str,
               day: str | None = None, month: str | None = None) -> dict:
    a, b = ds.resolve(origin), ds.resolve(dest)
    if not a:
        raise SearchError(f"Couldn't find '{origin}'. Pick a city or airport from the list.")
    if not b:
        raise SearchError(f"Couldn't find '{dest}'. Pick a city or airport from the list.")
    if a.code == b.code:
        raise SearchError("From and To are the same place.")
    if not day and not month:
        month = date.today().strftime("%Y-%m")
    if day:
        try:
            d0 = date.fromisoformat(day)
        except ValueError:
            raise SearchError("Date must look like 2027-03-14.")
        if d0 < date.today():
            raise SearchError("That date is in the past.")
        month = d0.strftime("%Y-%m")

    paths = find_paths(ds, a.code, b.code)
    result = {
        "from": a.as_dict(), "to": b.as_dict(), "day": day, "month": month,
        "currency": client.currency.upper(), "paths": {**paths, "hubs": [h.as_dict() for h in paths["hubs"]]},
        "one_ticket": [], "direct": [], "self_transfer": [], "calendar": {}, "months": {},
        "insights": {}, "errors": [], "data_source": ds.source,
        "links": {"google_flights": google_flights_url(a.name, b.name, day or month)},
    }
    if "Iran" in (a.country, b.country):
        result["notes"] = [IRAN_NOTE]
    else:
        result["notes"] = []
    if not client.ready:
        result["errors"].append("Prices are off: add your free Travelpayouts token to .env to see prices. "
                                "Routes below come from airline route data and aren't confirmed.")
        return result

    when = day or month
    hubs = paths["hubs"]
    with ThreadPoolExecutor(max_workers=8) as pool:
        f_one = pool.submit(client.offers, a.code, b.code, when, False, 30)
        f_cal = pool.submit(client.by_day, a.code, b.code, month)
        f_mon = pool.submit(client.by_month, a.code, b.code)
        hub_jobs = {}
        for h in hubs:
            if day:
                nxt = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
                hub_jobs[h.code] = (pool.submit(client.offers, a.code, h.code, day, False, 15),
                                    pool.submit(client.offers, h.code, b.code, day, False, 15),
                                    pool.submit(client.offers, h.code, b.code, nxt, False, 15))
            else:
                hub_jobs[h.code] = (pool.submit(client.by_day, a.code, h.code, month),
                                    pool.submit(client.by_day, h.code, b.code, month))

        def take(fut, default):
            try:
                return fut.result()
            except PriceError as e:
                if str(e) not in result["errors"]:
                    result["errors"].append(str(e))
            except Exception as e:                     # never let one leg kill the search
                log.exception("price job failed")
                result["errors"].append(f"Some prices couldn't load ({e.__class__.__name__}).")
            return default

        one = take(f_one, [])
        result["one_ticket"] = [o for o in one if (o.get("transfers") or 0) > 0][:10]
        result["direct"] = [o for o in one if (o.get("transfers") or 0) == 0][:10]
        result["calendar"] = take(f_cal, {})
        result["months"] = take(f_mon, {})

        combos, confirmed, unconfirmed = [], [], []
        for h in hubs:
            jobs = hub_jobs[h.code]
            hd = h.as_dict()
            if day:
                legs1 = take(jobs[0], [])
                legs2 = take(jobs[1], []) + take(jobs[2], [])
                seen = bool(legs1) and bool(legs2)
                for c in combine(legs1, legs2, limit=2):
                    combos.append({**c, "hub": hd})
            else:
                l1, l2 = take(jobs[0], {}), take(jobs[1], {})
                seen = bool(l1) and bool(l2)
                for dstr, leg1 in l1.items():
                    nxt = (date.fromisoformat(dstr) + timedelta(days=1)).isoformat()
                    cands = [x for x in (l2.get(dstr), l2.get(nxt)) if x]
                    for c in combine([leg1], cands, limit=1):
                        combos.append({**c, "hub": hd})
            hd["confirmed"] = seen
            (confirmed if seen else unconfirmed).append(hd)

    # Compare each combo with the cheapest single ticket on the same day
    ref_by_day = {d: o["price"] for d, o in result["calendar"].items() if o.get("price") is not None}
    for o in one:
        dd = (o.get("departure_at") or "")[:10]
        if o.get("price") is not None and (dd not in ref_by_day or o["price"] < ref_by_day[dd]):
            ref_by_day[dd] = o["price"]
    for c in combos:
        dd = (c["legs"][0].get("departure_at") or "")[:10]
        ref = ref_by_day.get(dd)
        c["single_ticket_price"] = ref
        c["saves"] = (ref - c["total"]) if ref is not None else None
    combos.sort(key=lambda c: c["total"])

    # Only trust routes that real tickets were seen on in the last few days.
    # (Route databases lag behind reality: e.g. Baku-Tabriz is "on record" but suspended in 2026.)
    direct_seen = bool(result["direct"]) or any(
        (o.get("transfers") or 0) == 0 for o in [*result["calendar"].values(), *result["months"].values()])
    result["paths"]["direct_on_record"] = paths["direct"]
    result["paths"]["direct"] = direct_seen
    result["paths"]["hubs"] = confirmed
    result["paths"]["unconfirmed_hubs"] = [h["code"] for h in unconfirmed]
    anything = direct_seen or confirmed or result["one_ticket"] or result["calendar"] or result["months"]
    if not anything and not result["errors"]:
        result["errors"].append("No tickets were seen on this route in the last few days. "
                                "It may not be operating right now, or few people search it.")
    names = ds.airline_names
    for o in [*result["direct"], *result["one_ticket"], *result["calendar"].values(),
              *result["months"].values(), *[leg for c in combos for leg in c["legs"]]]:
        if o.get("airline"):
            o["airline_name"] = names.get(o["airline"], o["airline"])
    result["self_transfer"] = combos[:8]
    result["insights"] = date_insights(result["calendar"], result["months"])
    return result
