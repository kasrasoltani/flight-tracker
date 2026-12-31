"""Which ways exist from A to B? Direct, or one stop through a hub."""
from __future__ import annotations

from dataclasses import dataclass

from . import config
from .data import Dataset


@dataclass
class Hub:
    code: str
    name: str
    country: str
    lat: float
    lon: float
    detour: float           # (A→H + H→B) / A→B, 1.0 = perfectly on the way
    airlines_in: int        # airlines flying A→H
    airlines_out: int       # airlines flying H→B
    score: float

    def as_dict(self) -> dict:
        return {k: (round(v, 3) if isinstance(v, float) else v) for k, v in self.__dict__.items()}


def find_paths(ds: Dataset, origin: str, dest: str, max_hubs: int | None = None,
               max_detour: float | None = None) -> dict:
    max_hubs = config.MAX_HUBS if max_hubs is None else max_hubs
    max_detour = config.MAX_DETOUR if max_detour is None else max_detour
    direct_airlines = sorted(ds.airlines(origin, dest))
    straight = max(ds.distance(origin, dest), 1.0)

    # Short trips allow a bigger relative detour (500 km → via a hub 300 km away is fine)
    allowed = max_detour + (0.6 if straight < 1500 else 0.0)

    hubs = []
    for h, airlines_in in ds.graph.get(origin, {}).items():
        if h == dest:
            continue
        airlines_out = ds.airlines(h, dest)
        if not airlines_out:
            continue
        detour = (ds.distance(origin, h) + ds.distance(h, dest)) / straight
        if detour > allowed:
            continue
        # More airlines on both legs = more competition and backup options; less detour = better
        conn = min(len(airlines_in), 8) + min(len(airlines_out), 8)
        score = conn / detour
        p = ds.places[h]
        hubs.append(Hub(h, p.name, p.country, p.lat, p.lon, detour,
                        len(airlines_in), len(airlines_out), score))
    hubs.sort(key=lambda x: x.score, reverse=True)
    return {
        "direct": bool(direct_airlines),
        "direct_airlines": direct_airlines,
        "distance_km": round(straight),
        "hubs": hubs[:max_hubs],
        "hub_count": len(hubs),
    }
