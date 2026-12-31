from finder.paths import find_paths


def test_direct_and_hubs(ds):
    r = find_paths(ds, "TBZ", "ADB")
    assert r["direct"] is False
    codes = [h.code for h in r["hubs"]]
    assert codes[0] == "IST"                 # best connected and on the way
    assert "DXB" not in codes                # way too far out of the way
    assert "LHR" not in codes


def test_direct_route_detected(ds):
    r = find_paths(ds, "IST", "ADB")
    assert r["direct"] and set(r["direct_airlines"]) == {"TK", "PC"}


def test_search_is_forgiving(ds):
    assert ds.search("izmir")[0]["code"] == "ADB"
    assert ds.search("İZMİR")[0]["code"] == "ADB"
    assert ds.search("tab")[0]["code"] == "TBZ"
    assert ds.resolve("tbz").code == "TBZ"
