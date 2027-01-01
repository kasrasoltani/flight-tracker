"""A fake price source with realistic shapes, used by tests and the offline demo."""
import hashlib
from datetime import date, datetime, timedelta

from finder.prices import _offer


def _n(*parts) -> int:
    return int(hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()[:8], 16)


class FakePriceClient:
    def __init__(self, currency="usd"):
        self.currency = currency
        self.ready = True
        self.calls = []

    def _ticket(self, o, d, day, k=0, transfers=None):
        h = _n(o, d, day, k)
        base = 60 + (_n(o, d) % 260)
        price = base + (h % 90) + (40 if date.fromisoformat(day).weekday() >= 4 else 0)
        dep = datetime.fromisoformat(day) + timedelta(hours=5 + h % 16, minutes=(h // 7) % 60)
        t = transfers if transfers is not None else (h // 13) % 3
        return _offer({"origin": o, "destination": d, "origin_airport": o, "destination_airport": d,
                       "price": price, "airline": ["TK", "A3", "LH", "BA", "U2"][h % 5],
                       "flight_number": str(100 + h % 900), "departure_at": dep.isoformat(),
                       "duration": 200 + (h % 90) + t * 150, "transfers": t,
                       "link": f"/search/{o}{day[8:]}{day[5:7]}{d}1"}, self.currency)

    def offers(self, o, d, departure, direct=False, limit=30):
        self.calls.append(("offers", o, d, departure))
        days = [departure] if len(departure) == 10 else [f"{departure}-{i:02d}" for i in range(1, 29)]
        out = [self._ticket(o, d, dd, k) for dd in days for k in range(3)]
        if direct:
            out = [x for x in out if not x["transfers"]]
        return sorted(out, key=lambda x: x["price"])[:limit]

    def by_day(self, o, d, month, direct=False):
        self.calls.append(("by_day", o, d, month))
        return {f"{month}-{i:02d}": self._ticket(o, d, f"{month}-{i:02d}") for i in range(1, 29)}

    def by_month(self, o, d):
        self.calls.append(("by_month", o, d))
        start = date.today().replace(day=1)
        out = {}
        for k in range(8):
            m = (start.replace(year=start.year + (start.month + k - 1) // 12, month=(start.month + k - 1) % 12 + 1))
            out[m.isoformat()] = self._ticket(o, d, m.replace(day=10).isoformat())
        return out
