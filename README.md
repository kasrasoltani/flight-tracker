# Flight Finder

[![tests](https://github.com/kasrasoltani/flight-tracker/actions/workflows/tests.yml/badge.svg)](https://github.com/kasrasoltani/flight-tracker/actions/workflows/tests.yml)

**Type where you're flying from and to, anywhere in the world. Flight Finder works out every sensible way to get
there, prices each one, shows when it's cheapest to fly, and messages you on Telegram when the price drops.**

![Flight Finder: İzmir to London, with direct flights, the route map and price insights](docs/screenshot-search.png)

| Two tickets via a hub | Cheapest day and month | On a phone |
|---|---|---|
| ![Two-ticket combos via hub cities](docs/screenshot-combos.png) | ![Month calendar coloured by price](docs/screenshot-calendar.png) | ![Mobile layout](docs/screenshot-mobile.png) |

<sub>Screenshots use the built-in demo mode (`python app.py --demo`), so the prices shown are made up.</sub>

It started as a scraper for one route I fly a lot (Tabriz → Istanbul). Now it works for any pair of cities and runs
24/7 on my home PC as a small web app I can open from my laptop or phone.

## What it does

- **Finds the paths.** Direct flights where they exist, plus one-stop routes through hub cities that are actually on
  the way, using the global airline route network (≈ 6,000 airports)
- **Prices every option:**
  - *Direct* flights
  - *One ticket with stops*, as sold by airlines and agencies
  - *Two tickets via a hub*: separately booked legs that fit together (2.5–24 h to change). Often cheaper,
    especially with low-cost and regional airlines, and clearly marked as riskier.
- **Shows when to fly:** a month calendar coloured by price, the cheapest weekday, and a chart of the cheapest months
- **Telegram price alerts for anyone:** tap *Alert me on Telegram*, then *Start* in the bot. No sign-up, email or
  password. The bot messages you when the route drops 5% or more, or goes under your target. `/list` and `/stop` manage alerts.
- **Only real routes:** a route or connection city is shown only if real tickets were seen on it in the last few
  days. Route databases lag behind reality (e.g. Baku ⇄ Tabriz is "on record" but suspended since Sept 2026).
- **Iran-aware:** searches touching Iran explain the 2026 situation (no foreign airlines, many routes suspended)
- **Map** of the direct route and hub paths, drawn from bundled Natural Earth data. No map tiles or API keys, so it
  works offline and can't break when a tile provider changes its terms.
- **Links out** to Aviasales and Google Flights to confirm the price and book

## How it works

```mermaid
flowchart LR
    UI[Web page<br/>From / To / month or day] --> API[Flask app]
    API --> D[Route network<br/>airports, cities, airline routes]
    D --> P[Path finder<br/>direct + 1-stop hubs<br/>ranked by connectivity and detour]
    API --> TP[Price client<br/>Travelpayouts Data API<br/>+ 3 h cache]
    P --> S[Search]
    TP --> S
    S -->|direct, one-ticket, two-ticket combos,<br/>calendar, months, insights| UI
    UI -->|Alert me| API
    API -->|t.me/bot?start=code| BOT[Telegram bot<br/>long polling]
    BOT --> DB[(SQLite<br/>users, alerts)]
    W[Alert checker<br/>every 3 h, one lookup per route] --> TP
    W --> DB
    W -->|price drop| BOT
```

**Path finding.** Airports are grouped into cities (Istanbul = IST + SAW). For a trip A → B, every city H with routes
A → H and H → B is a candidate hub. Hubs are kept only if the detour is small (A→H→B ≤ 1.6 × A→B, more slack for short
trips) and ranked by how many airlines fly each leg. More airlines means more competition and more backup flights.

**Two-ticket combos.** For each top hub, the app fetches leg prices, computes each leg's landing time from departure
plus duration, and keeps pairs where the second flight leaves 2.5–24 hours after the first lands. Each combo is
compared with the cheapest single ticket on the same day, so you see exactly how much it saves.

**Prices** come from the free Travelpayouts (Aviasales) Data API, which serves prices found by real users' searches in
the last few days. That's ideal for comparing routes and dates. Always confirm the final price on the booking site.

## Run it

```bash
git clone https://github.com/kasrasoltani/flight-tracker.git
cd flight-tracker
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                 # Windows: copy .env.example .env
# put your free token from app.travelpayouts.com/profile/api-token into .env
python app.py
```

Open **http://localhost:8800**. On the first start it downloads the airport and route data (a few MB, cached for
two weeks).

No token yet? Run `python app.py --demo` to try the interface with made-up prices.

### Keep it running (Windows)

`run_app.bat` starts the app and restarts it if it stops. To start it automatically when you log in:

```powershell
schtasks /Create /TN "Flight Finder" /TR "C:\flight-tracker\run_app.bat" /SC ONLOGON /F
schtasks /Run /TN "Flight Finder"
```

To open it from your phone on the same Wi-Fi, use `http://<your-PC's-IP>:8800`. Find the IP with `ipconfig`, and allow
Python through Windows Firewall when asked.

### Telegram alerts (optional)

Create a bot with @BotFather, put its token in `TELEGRAM_BOT_TOKEN`, restart. Visitors tap **Alert me on Telegram**,
which opens `t.me/<your_bot>?start=<code>`. Tapping Start links that alert to their Telegram account. Alerts that
watch the same route share one price lookup, each person can have up to 5, and links expire after a day if unused.

## Tests

```bash
pip install -r requirements-dev.txt
pytest -q
```

The tests use a small fixed route network and a fake price source, so they run offline. They cover path ranking, the
connection-time rules for two-ticket combos, hiding routes with no recent tickets, the price client (normalising,
caching, errors), the alert store and limits, alert decisions, and the Telegram bot flow.

## Project structure

```
app.py               Flask app + JSON API
finder/
  data.py            airports, cities, airline routes (Travelpayouts files, OpenFlights fallback)
  paths.py           direct + one-stop hub path finding
  prices.py          Travelpayouts Data API client with SQLite cache
  search.py          one search: prices, two-ticket combos, calendar, insights
  store.py           SQLite: Telegram users and their alerts
  alerts.py          checks alerts (one lookup per route) and decides who to message
  telegram_bot.py    /start <code>, /list, /stop via long polling
templates/, static/  the web page (vanilla JS + Leaflet)
tests/               pytest suite and the fake price source
legacy/              the original Tabriz/Tehran → Turkey scraper (pateh.com), kept for reference
```

## Limits

- Prices are cached from recent searches, so very new or rarely searched routes can have gaps.
- Iranian domestic and some regional carriers are poorly covered by international price data. The original
  pateh.com scraper is in `legacy/`. pateh.com stopped returning results to it on 15 Nov 2026, and it needs new
  selectors before it can be plugged back in.
- Two-ticket combos aren't protected: if the first flight is late, the second airline won't rebook you.

## License

MIT
