"""Flight Finder web app. Run:  python app.py   then open http://localhost:8800"""
import logging
import sys
import threading
import time
from collections import defaultdict, deque

from flask import Flask, jsonify, render_template, request

from finder import alerts, config
from finder.data import Dataset
from finder.prices import PriceClient
from finder.search import SearchError, run_search
from finder.store import Store
from finder.telegram_bot import Bot

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("flightfinder")

app = Flask(__name__)
dataset = Dataset()
store = Store()
bot: Bot | None = None
_clients: dict[str, PriceClient] = {}
_ready = threading.Event()
DEMO = "--demo" in sys.argv          # fake prices, to try the interface without a token
CURRENCIES = {"usd", "eur", "try", "gbp", "irr", "rub", "aed"}


def client(currency: str | None = None) -> PriceClient:
    cur = (currency or config.CURRENCY).lower()
    if cur not in CURRENCIES:
        cur = config.CURRENCY
    if cur not in _clients:
        if DEMO:
            sys.path.insert(0, str(config.BASE_DIR / "tests"))
            from fakes import FakePriceClient
            _clients[cur] = FakePriceClient(currency=cur)
        else:
            _clients[cur] = PriceClient(currency=cur)
    return _clients[cur]


# ---------------------------------------------------------------- simple per-visitor rate limit
_hits: dict[tuple, deque] = defaultdict(deque)
_hits_lock = threading.Lock()


def visitor() -> str:
    # Behind Cloudflare Tunnel the real visitor IP is in CF-Connecting-IP
    return request.headers.get("CF-Connecting-IP") or request.remote_addr or "?"


def allowed(bucket: str, limit: int, window_s: int) -> bool:
    key, now = (bucket, visitor()), time.time()
    with _hits_lock:
        q = _hits[key]
        while q and q[0] < now - window_s:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True


# ---------------------------------------------------------------- pages and API
@app.get("/")
def index():
    return render_template("index.html", default_currency=config.CURRENCY.upper())


@app.get("/api/status")
def status():
    return jsonify({"ready": _ready.is_set(), "places": len(dataset.places), "source": dataset.source,
                    "prices": bool(config.TRAVELPAYOUTS_TOKEN) or DEMO, "demo": DEMO,
                    "alerts": bool(bot and bot.username), "bot": bot.username if bot else None})


@app.get("/api/places")
def places():
    _ready.wait(timeout=60)
    return jsonify(dataset.search(request.args.get("q", "")[:60], limit=8))


@app.get("/api/search")
def search():
    if not allowed("search", config.SEARCHES_PER_10_MIN, 600):
        return jsonify({"error": "Too many searches from your connection. Wait a few minutes and try again."}), 429
    _ready.wait(timeout=60)
    try:
        res = run_search(dataset, client(request.args.get("currency")),
                         request.args.get("from", ""), request.args.get("to", ""),
                         day=request.args.get("date") or None, month=request.args.get("month") or None)
    except SearchError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify(res)


@app.post("/api/alerts")
def create_alert():
    if not (bot and bot.username):
        return jsonify({"error": "Telegram alerts aren't set up on this site yet."}), 503
    if not allowed("alert", config.ALERT_LINKS_PER_HOUR, 3600):
        return jsonify({"error": "Too many alert links from your connection. Try again later."}), 429
    body = request.get_json(force=True) or {}
    o, d, period = body.get("origin", ""), body.get("dest", ""), body.get("when", "")
    if not (dataset.resolve(o) and dataset.resolve(d)) or len(period) not in (7, 10):
        return jsonify({"error": "Search a route first, then tap the alert button."}), 400
    try:
        target = float(body["target"]) if body.get("target") not in (None, "") else None
    except (TypeError, ValueError):
        return jsonify({"error": "Target price must be a number."}), 400
    label = str(body.get("label") or f"{o} → {d}")[:80]
    cur = (body.get("currency") or config.CURRENCY).lower()
    a = store.create_pending(o, d, period, label, cur if cur in CURRENCIES else config.CURRENCY, target)
    return jsonify({"link": bot.link_for(a["id"]), "bot": bot.username}), 201


# ---------------------------------------------------------------- background work
def _load_dataset():
    try:
        dataset.load()
    except Exception:
        log.exception("Couldn't load airport data")
    finally:
        _ready.set()


def _first_check(alert: dict):
    """Right after someone confirms an alert, record today's lowest price and tell them."""
    try:
        offer = alerts.cheapest(client(alert["currency"]), alert["origin"], alert["dest"], alert["period"])
    except Exception as e:
        log.warning("first check failed: %s", e)
        return
    if offer and bot:
        store.record_check(alert["id"], offer["price"], offer["price"])
        when = (offer.get("departure_at") or "")[:10]
        bot.send(alert["chat_id"], f"Lowest right now: <b>{offer['price']:,.0f} {offer['currency']}</b>"
                                   f" on {when}. I'll tell you when it drops.")


def _checker_loop():
    time.sleep(90)
    while True:
        try:
            n = alerts.check_all(store, client, bot.send, config.PUBLIC_URL)
            log.info("Alert check done, %d message(s) sent, %s", n, store.stats())
        except Exception:
            log.exception("alert check failed")
        time.sleep(config.WATCH_EVERY_HOURS * 3600)


def main():
    global bot
    threading.Thread(target=_load_dataset, daemon=True).start()
    if config.TELEGRAM_BOT_TOKEN and not DEMO:
        bot = Bot(config.TELEGRAM_BOT_TOKEN, store, config.PUBLIC_URL, on_new_alert=_first_check)
        if bot.start() and config.TRAVELPAYOUTS_TOKEN:
            threading.Thread(target=_checker_loop, name="alerts", daemon=True).start()
    from waitress import serve
    log.info("Flight Finder on http://localhost:%s", config.PORT)
    serve(app, host=config.HOST, port=config.PORT, threads=8)


if __name__ == "__main__":
    main()
