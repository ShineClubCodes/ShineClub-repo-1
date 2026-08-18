"""ShineClub Business Dashboard (MOCK data) backend tests."""
import os
import pytest
import requests

BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL")
            or "https://shineclub-metrics.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"
ADMIN_EMAIL = "shop.shineclub@gmail.com"
ADMIN_PASSWORD = "ShineClub@2026"

EXPECTED_KPI_KEYS = {
    "revenue", "orders", "delivered", "cancelled", "rto",
    "ad_spend", "product_cost", "shipping_cost", "other_expenses",
    "net_profit", "profit_per_order", "cpa", "roas",
    "rto_pct", "cancellation_pct",
}
EXPECTED_SERIES_KEYS = {"date", "revenue", "orders", "ad_spend", "profit", "cpa", "rto_rate"}
EXPECTED_TABLE_KEYS = {"orders", "products", "campaigns", "expenses"}


@pytest.fixture(scope="module")
def s():
    sess = requests.Session()
    r = sess.post(f"{API}/auth/login",
                  json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    assert r.status_code == 200, r.text
    return sess


# ---- auth ----
def test_dashboard_requires_auth():
    r = requests.get(f"{API}/dashboard")
    assert r.status_code == 401


# ---- shape ----
def test_dashboard_shape_and_kpis(s):
    r = s.get(f"{API}/dashboard", params={"start": "2026-01-01", "end": "2026-01-07"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data.get("mock") is True
    assert set(data["kpis"].keys()) == EXPECTED_KPI_KEYS
    # series: 7 days, correct keys
    assert len(data["series"]) == 7
    for row in data["series"]:
        assert EXPECTED_SERIES_KEYS.issubset(row.keys())
    # tables
    assert set(data["tables"].keys()) == EXPECTED_TABLE_KEYS
    for k in EXPECTED_TABLE_KEYS:
        assert isinstance(data["tables"][k], list)
        assert len(data["tables"][k]) > 0


def test_net_profit_formula(s):
    r = s.get(f"{API}/dashboard", params={"start": "2026-01-01", "end": "2026-01-07"})
    k = r.json()["kpis"]
    expected = (k["revenue"] - k["ad_spend"] - k["product_cost"]
                - k["shipping_cost"] - k["other_expenses"])
    assert k["net_profit"] == expected


def test_deterministic(s):
    p = {"start": "2026-01-01", "end": "2026-01-07"}
    a = s.get(f"{API}/dashboard", params=p).json()
    b = s.get(f"{API}/dashboard", params=p).json()
    assert a == b


def test_default_range_no_params(s):
    r = s.get(f"{API}/dashboard")
    assert r.status_code == 200
    d = r.json()
    # default: last 7 days -> 7 series entries
    assert len(d["series"]) == 7


def test_single_day_range(s):
    r = s.get(f"{API}/dashboard", params={"start": "2026-01-05", "end": "2026-01-05"})
    assert r.status_code == 200
    assert len(r.json()["series"]) == 1


def test_swapped_dates_handled(s):
    r = s.get(f"{API}/dashboard", params={"start": "2026-01-07", "end": "2026-01-01"})
    assert r.status_code == 200
    assert len(r.json()["series"]) == 7
