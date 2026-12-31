"""Flight Finder web app. Run:  python app.py   then open http://localhost:8800"""
import logging
import sys
import threading
from datetime import date

from flask import Flask, jsonify, render_template, request

from finder import config, watch
from finder.data import Dataset
from finder.prices import PriceClient
from finder.search import SearchError, run_search

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("flightfinder")

app = Flask(__name__)
dataset = Dataset()
_clients: dict[str, PriceClient] = {}
_ready = threading.Event()


DEMO = "--demo" in sys.argv          # fake prices, to try the interface without a token


def client(currency: str | None = None) -> PriceClient:
    cur = (currency or config.CURRENCY).lower()
    if cur not in _clients:
        if DEMO:
            sys.path.insert(0, str(config.BASE_DIR / "tests"))
            from fakes import FakePriceClient
            _clients[cur] = FakePriceClient(currency=cur)
        else:
            _clients[cur] = PriceClient(currency=cur)
    return _clients[cur]


def _load_dataset():
    try:
        dataset.load()
    except Exception:
        log.exception("Couldn't load airport data")
    finally:
        _ready.set()


@app.get("/")
def index():
    return render_template("index.html", default_currency=config.CURRENCY.upper())


@app.get("/api/status")
def status():
    return jsonify({"ready": _ready.is_set(), "places": len(dataset.places), "source": dataset.source,
                    "prices": bool(config.TRAVELPAYOUTS_TOKEN) or DEMO, "demo": DEMO,
                    "alerts": bool(config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID)})


@app.get("/api/places")
def places():
    _ready.wait(timeout=60)
    return jsonify(dataset.search(request.args.get("q", ""), limit=8))


@app.get("/api/search")
def search():
    _ready.wait(timeout=60)
    try:
        res = run_search(dataset, client(request.args.get("currency")),
                         request.args.get("from", ""), request.args.get("to", ""),
                         day=request.args.get("date") or None, month=request.args.get("month") or None)
    except SearchError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify(res)


@app.get("/api/watch")
def watch_list():
    return jsonify(watch.load())


@app.post("/api/watch")
def watch_add():
    body = request.get_json(force=True) or {}
    o, d, when = body.get("origin"), body.get("dest"), body.get("when")
    if not (o and d and when):
        return jsonify({"error": "origin, dest and when are required"}), 400
    target = body.get("target")
    item = watch.add(o, d, when, body.get("label", ""), float(target) if target else None)
    return jsonify(item), 201


@app.delete("/api/watch/<item_id>")
def watch_remove(item_id):
    return jsonify({"removed": watch.remove(item_id)})


@app.post("/api/watch/check")
def watch_check():
    return jsonify({"alerts": watch.check_all(client())})


def main():
    threading.Thread(target=_load_dataset, daemon=True).start()
    if config.TRAVELPAYOUTS_TOKEN and not DEMO:
        watch.start_background(client())
    from waitress import serve
    log.info("Flight Finder on http://localhost:%s", config.PORT)
    serve(app, host=config.HOST, port=config.PORT, threads=8)


if __name__ == "__main__":
    main()
