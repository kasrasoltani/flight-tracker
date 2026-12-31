from datetime import date, timedelta

import pytest

from fakes import FakePriceClient
from finder import alerts
from finder.store import LimitReached, MAX_ACTIVE_PER_USER, Store
from finder.telegram_bot import Bot


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "t.sqlite")


def future(days=30):
    return (date.today() + timedelta(days=days)).isoformat()


def test_link_then_activate(store):
    a = store.create_pending("TBZ", "IST", future(), "Tabriz → Istanbul", "usd", None)
    assert a["status"] == "pending" and a["chat_id"] is None
    b = store.activate(a["id"], 111, "Kasra")
    assert b["status"] == "active" and b["chat_id"] == 111
    with pytest.raises(KeyError):                      # someone else can't reuse the link
        store.activate(a["id"], 222)
    assert store.activate(a["id"], 111)["chat_id"] == 111   # tapping Start twice is fine


def test_per_user_limit(store):
    for _ in range(MAX_ACTIVE_PER_USER):
        store.activate(store.create_pending("A", "B", future(), "x", "usd", None)["id"], 1)
    extra = store.create_pending("A", "B", future(), "x", "usd", None)
    with pytest.raises(LimitReached):
        store.activate(extra["id"], 1)


def test_decide():
    assert alerts.decide({"best": None, "target": None}, 100) is None          # first check: just record
    assert alerts.decide({"best": 100, "target": None}, 96) is None            # 4% isn't enough
    assert alerts.decide({"best": 100, "target": None}, 94) == "drop"
    assert alerts.decide({"best": 120, "target": 100}, 99) == "target"
    assert alerts.decide({"best": 95, "target": 100}, 93) is None              # already under target, small move


class Prices(FakePriceClient):
    price = 200

    def offers(self, *a, **k):
        out = super().offers(*a, **k)
        for o in out:
            o["price"] = self.price
        return out


def test_check_all_groups_routes_and_messages(store):
    day = future()
    a1 = store.activate(store.create_pending("TBZ", "IST", day, "Tabriz → Istanbul", "usd", None)["id"], 1)
    a2 = store.activate(store.create_pending("TBZ", "IST", day, "Tabriz → Istanbul", "usd", 150)["id"], 2)
    c = Prices()
    sent = []
    send = lambda chat, text: sent.append((chat, text)) or True

    assert alerts.check_all(store, lambda cur: c, send) == 0
    assert len([x for x in c.calls if x[0] == "offers"]) == 1     # two people, one lookup
    c.price = 140
    assert alerts.check_all(store, lambda cur: c, send) == 2
    chats = {chat for chat, _ in sent}
    assert chats == {1, 2}
    assert "target" in [t for chat, t in sent if chat == 2][0]
    assert store.get(a1["id"])["best"] == 140


def test_past_dates_expire(store):
    a = store.activate(store.create_pending("A", "B", future(), "x", "usd", None)["id"], 1)
    store._x("UPDATE alerts SET period=? WHERE id=?", ((date.today() - timedelta(days=2)).isoformat(), a["id"]))
    store.expire(date.today().isoformat())
    assert store.get(a["id"])["status"] == "stopped"


class FakeTelegram:
    def __init__(self):
        self.sent = []

    def post(self, url, json=None, timeout=None):
        method = url.rsplit("/", 1)[1]
        if method == "sendMessage":
            self.sent.append(json)
        return type("R", (), {"json": lambda s: {"ok": True, "result": {"username": "test_bot"}}})()


def msg(chat, text):
    return {"update_id": 1, "message": {"chat": {"id": chat, "type": "private"},
                                        "from": {"first_name": "K"}, "text": text}}


def test_bot_flow(store):
    tg = FakeTelegram()
    bot = Bot("T", store, "https://example.com", session=tg)
    bot.username = "test_bot"
    a = store.create_pending("TBZ", "IST", future(), "Tabriz → Istanbul", "usd", None)
    assert bot.link_for(a["id"]) == f"https://t.me/test_bot?start={a['id']}"

    bot.handle(msg(42, f"/start {a['id']}"))
    assert "Watching" in tg.sent[-1]["text"] and store.get(a["id"])["chat_id"] == 42

    bot.handle(msg(42, "/list"))
    stop_btn = tg.sent[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    bot.handle({"update_id": 2, "callback_query": {"id": "q", "data": stop_btn,
                                                   "message": {"chat": {"id": 42}}}})
    assert store.active_for(42) == []

    bot.handle(msg(42, "/start bogus"))
    assert "expired" in tg.sent[-1]["text"]
