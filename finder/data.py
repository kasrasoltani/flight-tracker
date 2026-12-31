"""Airports, cities and the global route network.

Primary source: Travelpayouts' free data files (current airports, cities, airline routes).
Fallback: OpenFlights (older, but always reachable on GitHub).
Files are cached in data/cache/ and refreshed every DATASET_MAX_AGE_DAYS.

Everything is grouped by *city* (IST = Istanbul Airport + Sabiha Gökçen), because
that's how price search works and how people think about trips.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import time
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import requests

from . import config
from .geo import km_between

log = logging.getLogger(__name__)

TP = "https://api.travelpayouts.com/data"
TP_FILES = {
    "airports": f"{TP}/en/airports.json",
    "cities": f"{TP}/en/cities.json",
    "countries": f"{TP}/en/countries.json",
    "routes": f"{TP}/routes.json",
    "airlines": f"{TP}/en/airlines.json",
}
OF = "https://raw.githubusercontent.com/jpatokal/openflights/master/data"
OF_FILES = {"airports": f"{OF}/airports.dat", "routes": f"{OF}/routes.dat"}


@dataclass
class Place:
    code: str                 # city code (IATA metropolitan code, e.g. IST, LON)
    name: str
    country: str
    lat: float
    lon: float
    airports: list[str] = field(default_factory=list)
    airport_names: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"code": self.code, "name": self.name, "country": self.country,
                "lat": self.lat, "lon": self.lon, "airports": self.airports}


def _fold(s: str) -> str:
    """'İzmir' -> 'izmir', 'Tabrīz' -> 'tabriz' for forgiving search."""
    s = s.replace("İ", "I").replace("ı", "i")
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).lower().strip()


def _cached_download(name: str, url: str, max_age_days: float) -> bytes | None:
    path = config.CACHE_DIR / name
    fresh = path.exists() and (time.time() - path.stat().st_mtime) < max_age_days * 86400
    if fresh:
        return path.read_bytes()
    try:
        r = requests.get(url, timeout=60, headers={"Accept-Encoding": "gzip, deflate"})
        r.raise_for_status()
        path.write_bytes(r.content)
        return r.content
    except Exception as e:
        log.warning("Download failed for %s (%s)", url, e)
        return path.read_bytes() if path.exists() else None   # stale is better than nothing


class Dataset:
    def __init__(self):
        self.places: dict[str, Place] = {}              # city code -> Place
        self.airport_city: dict[str, str] = {}          # airport IATA -> city code
        self.graph: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        self.source = "none"
        self.airline_names: dict[str, str] = {}
        self._index: list[tuple[str, str]] = []         # (folded text, city code)

    # ------------------------------------------------------------------ loading
    def load(self, max_age_days: float | None = None) -> "Dataset":
        max_age = config.DATASET_MAX_AGE_DAYS if max_age_days is None else max_age_days
        raw = {k: _cached_download(f"tp_{k}.json", u, max_age) for k, u in TP_FILES.items()}
        if not raw.get("airlines"):
            al = _cached_download("of_airlines.dat", f"{OF}/airlines.dat", max_age)
            if al:
                for row in csv.reader(io.StringIO(al.decode("utf-8", "replace"))):
                    if len(row) > 3 and row[3] not in ("", "-", "\\N"):
                        self.airline_names.setdefault(row[3], row[1])
        if raw["airports"] and raw["cities"] and raw["routes"]:
            self.load_travelpayouts(json.loads(raw["airports"]), json.loads(raw["cities"]),
                                    json.loads(raw["routes"]),
                                    json.loads(raw["countries"]) if raw["countries"] else [])
            self.source = "travelpayouts"
            if raw.get("airlines"):
                self.airline_names = {a["code"]: a.get("name") or a["code"]
                                      for a in json.loads(raw["airlines"]) if a.get("code")}
        else:
            ap = _cached_download("of_airports.dat", OF_FILES["airports"], max_age)
            rt = _cached_download("of_routes.dat", OF_FILES["routes"], max_age)
            if not (ap and rt):
                raise RuntimeError("Couldn't download airport/route data. Check the internet connection.")
            self.load_openflights(ap.decode("utf-8", "replace"), rt.decode("utf-8", "replace"))
            self.source = "openflights"
        self._build_index()
        log.info("Dataset: %d places, %d with routes (%s)", len(self.places),
                 len(self.graph), self.source)
        return self

    def load_travelpayouts(self, airports: list, cities: list, routes: list, countries: list):
        country_names = {c.get("code"): c.get("name") for c in countries if c.get("code")}
        for c in cities:
            code, coords = c.get("code"), c.get("coordinates") or {}
            if not code or coords.get("lat") is None:
                continue
            self.places[code] = Place(code, c.get("name") or code,
                                      country_names.get(c.get("country_code"), c.get("country_code", "")),
                                      float(coords["lat"]), float(coords["lon"]))
        for a in airports:
            code, city = a.get("code"), a.get("city_code")
            if not code or not city or a.get("iata_type", "airport") != "airport":
                continue
            if a.get("flightable") is False:
                continue
            self.airport_city[code] = city
            if city not in self.places:
                coords = a.get("coordinates") or {}
                if coords.get("lat") is None:
                    continue
                self.places[city] = Place(city, a.get("name") or city,
                                          country_names.get(a.get("country_code"), ""),
                                          float(coords["lat"]), float(coords["lon"]))
            self.places[city].airports.append(code)
            if a.get("name"):
                self.places[city].airport_names.append(a["name"])
        for r in routes:
            o = r.get("departure_airport_iata") or r.get("origin_airport_iata") or r.get("origin")
            d = r.get("arrival_airport_iata") or r.get("destination_airport_iata") or r.get("destination")
            if not o or not d or (r.get("transfers") or 0) > 0:
                continue
            self.add_route(o, d, r.get("airline_iata") or r.get("airline") or "?")

    def load_openflights(self, airports_dat: str, routes_dat: str):
        for row in csv.reader(io.StringIO(airports_dat)):
            if len(row) < 8 or row[4] in ("", "\\N"):
                continue
            iata, city, country = row[4], row[2] or row[1], row[3]
            try:
                lat, lon = float(row[6]), float(row[7])
            except ValueError:
                continue
            self.airport_city[iata] = iata               # OpenFlights has no metro codes
            self.places[iata] = Place(iata, city, country, lat, lon, [iata], [row[1]])
        for row in csv.reader(io.StringIO(routes_dat)):
            if len(row) < 8 or row[7] not in ("0", ""):
                continue
            self.add_route(row[2], row[4], row[0] or "?")

    def add_route(self, origin_airport: str, dest_airport: str, airline: str):
        o = self.airport_city.get(origin_airport, origin_airport)
        d = self.airport_city.get(dest_airport, dest_airport)
        if o != d and o in self.places and d in self.places:
            self.graph[o][d].add(airline)

    def _build_index(self):
        self._index = []
        for p in self.places.values():
            texts = [p.code, p.name, *p.airports, *p.airport_names]
            self._index.append((" | ".join(_fold(t) for t in texts if t), p.code))

    # ------------------------------------------------------------------ queries
    def search(self, query: str, limit: int = 8) -> list[dict]:
        q = _fold(query)
        if not q:
            return []
        scored = []
        for text, code in self._index:
            if q not in text:
                continue
            p = self.places[code]
            score = 0
            if code.lower() == q or q in [a.lower() for a in p.airports]:
                score += 100
            if _fold(p.name).startswith(q):
                score += 50
            score += min(len(self.graph.get(code, {})), 300) / 10     # busier places first
            scored.append((score, code))
        scored.sort(reverse=True)
        return [self.places[c].as_dict() for _, c in scored[:limit]]

    def resolve(self, code: str) -> Place | None:
        code = (code or "").strip().upper()
        if code in self.places:
            return self.places[code]
        city = self.airport_city.get(code)
        return self.places.get(city) if city else None

    def distance(self, a: str, b: str) -> float:
        pa, pb = self.places[a], self.places[b]
        return km_between(pa.lat, pa.lon, pb.lat, pb.lon)

    def airlines(self, a: str, b: str) -> set[str]:
        return set(self.graph.get(a, {}).get(b, set()))
