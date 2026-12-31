from datetime import date, timedelta

import pytest

from fakes import FakePriceClient
from finder import config, prices, watch


class Resp:
    def __init__(self, status, data):
        self.status_code, self._d = status, data

    def json(self):
        return self._d


class Session:
    def __init__(self, resp):
        self.resp, self.calls = resp, 0

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls += 1
        assert headers["X-Access-Token"] == "T"
        return self.resp


@pytest.fixture(autouse=True)
def tmp_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(watch, "WATCH_FILE", tmp_path / "watch.json")


def test_offers_are_normalised_and_cached():
    s = Session(Resp(200, {"success": True, "data": [{
        "origin": "TBZ", "destination": "IST", "price": 120, "airline": "W5", "flight_number": "114",
        "departure_at": "2027-03-01T08:00:00+03:30", "duration": 150, "transfers": 0,
        "link": "/search/TBZ0103IST1"}]}))
    c = prices.PriceClient(token="T", currency="usd", market="", session=s)
    o = c.offers("TBZ", "IST", "2027-03-01")[0]
    assert o["price"] == 120 and o["arrival_at"].startswith("2027-03-01T10:30")
    assert o["link"] == "https://www.aviasales.com/search/TBZ0103IST1"
    c.offers("TBZ", "IST", "2027-03-01")
    assert s.calls == 1                                # second call came from the cache


def test_clear_errors():
    with pytest.raises(prices.PriceError, match="token"):
        prices.PriceClient(token="", session=Session(None)).offers("A", "B", "2027-03")
    bad = prices.PriceClient(token="T", market="", session=Session(Resp(401, {})))
    with pytest.raises(prices.PriceError, match="rejected"):
        bad.offers("A", "B", "2027-03")


def test_watch_alerts_on_drop(monkeypatch):
    sent = []
    monkeypatch.setattr(watch, "notify", lambda t: sent.append(t) or True)
    day = (date.today() + timedelta(days=30)).isoformat()
    item = watch.add("TBZ", "IST", day, target=None)

    class Dropping(FakePriceClient):
        price = 200

        def offers(self, *a, **k):
            out = super().offers(*a, **k)
            for o in out:
                o["price"] = self.price
            return out

    c = Dropping()
    assert watch.check_all(c) == []                    # first check just records the price
    c.price = 150
    alerts = watch.check_all(c)
    assert len(alerts) == 1 and "150" in alerts[0] and sent
    saved = watch.load()[0]
    assert saved["id"] == item["id"] and saved["best"] == 150 and len(saved["history"]) == 2
    assert watch.remove(item["id"]) and watch.load() == []
