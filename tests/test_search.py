from datetime import date, timedelta

import pytest

from fakes import FakePriceClient
from finder import search as S


def test_combine_respects_connection_window():
    a = {"price": 100, "departure_at": "2027-03-01T08:00:00", "arrival_at": "2027-03-01T10:00:00"}
    too_tight = {"price": 50, "departure_at": "2027-03-01T11:00:00"}
    ok = {"price": 70, "departure_at": "2027-03-01T13:30:00"}
    too_late = {"price": 10, "departure_at": "2027-03-03T13:30:00"}
    pairs = S.combine([a], [too_tight, ok, too_late])
    assert [p["total"] for p in pairs] == [170]
    assert pairs[0]["connection_min"] == 210


def test_day_search_builds_everything(ds):
    day = (date.today() + timedelta(days=20)).isoformat()
    r = S.run_search(ds, FakePriceClient(), "TBZ", "ADB", day=day)
    assert r["from"]["code"] == "TBZ" and r["to"]["code"] == "ADB"
    assert r["paths"]["hubs"][0]["code"] == "IST"
    assert r["one_ticket"] or r["direct"]
    assert r["calendar"] and r["months"]
    assert r["insights"]["cheapest_day"]["price"] == min(o["price"] for o in r["calendar"].values())
    for c in r["self_transfer"]:
        assert c["legs"][0]["destination"] == c["legs"][1]["origin"] == c["hub"]["code"]
        assert c["total"] == c["legs"][0]["price"] + c["legs"][1]["price"]


def test_month_search_finds_combos(ds):
    month = (date.today().replace(day=1) + timedelta(days=40)).strftime("%Y-%m")
    r = S.run_search(ds, FakePriceClient(), "TBZ", "ADB", month=month)
    assert r["self_transfer"], "expected at least one two-ticket combo across the month"


def test_without_token_still_shows_routes(ds):
    c = FakePriceClient(); c.ready = False
    r = S.run_search(ds, c, "TBZ", "ADB")
    assert r["paths"]["hubs"] and "token" in r["errors"][0]


def test_bad_input(ds):
    with pytest.raises(S.SearchError):
        S.run_search(ds, FakePriceClient(), "TBZ", "TBZ")
    with pytest.raises(S.SearchError):
        S.run_search(ds, FakePriceClient(), "XXX", "ADB")
    with pytest.raises(S.SearchError):
        S.run_search(ds, FakePriceClient(), "TBZ", "ADB", day="2020-01-01")
