import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))

from finder.data import Dataset   # noqa: E402

AIRPORTS = [
    # code, city, country, lat, lon
    ("TBZ", "Tabriz", "Iran", 38.13, 46.24),
    ("IKA", "Tehran", "Iran", 35.42, 51.15),
    ("IST", "Istanbul", "Turkey", 41.26, 28.74),
    ("ADB", "Izmir", "Turkey", 38.29, 27.16),
    ("GYD", "Baku", "Azerbaijan", 40.47, 50.05),
    ("DXB", "Dubai", "UAE", 25.25, 55.36),
    ("LHR", "London", "United Kingdom", 51.47, -0.45),
    ("JFK", "New York", "United States", 40.64, -73.78),
]
ROUTES = [("TBZ", "IST", "W5"), ("TBZ", "IKA", "IR"), ("IKA", "IST", "TK"), ("IKA", "IST", "W5"),
          ("IST", "ADB", "TK"), ("IST", "ADB", "PC"), ("TBZ", "GYD", "J2"), ("GYD", "IST", "J2"),
          ("IKA", "DXB", "EK"), ("DXB", "ADB", "FZ"), ("IST", "LHR", "TK"), ("ADB", "IST", "TK")]


@pytest.fixture
def ds():
    d = Dataset()
    ap = "\n".join(f'{i},"{c}","{c}","{co}","{code}","X{code}",{lat},{lon},0,0,U,x,airport,src'
                   for i, (code, c, co, lat, lon) in enumerate(AIRPORTS))
    rt = "\n".join(f"{al},1,{o},1,{d_},2,,0,738" for o, d_, al in ROUTES)
    d.load_openflights(ap, rt)
    d._build_index()
    d.airline_names = {"TK": "Turkish Airlines", "PC": "Pegasus"}
    return d
