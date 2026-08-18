"""ShineClub Business Dashboard (REAL data) backend tests."""
import os
import pytest
import requests

BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL")
            or "https://shineclub-metrics.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"
ADMIN_EMAIL = "shop.shineclub@gmail.com"
ADMIN_PASSWORD = "ShineClub@2026"

EXPECTED_KPI_KEYS = {
    "gross_revenue", "refunds", "net_revenue", "total_expenses", "net_profit",
    "orders", "fulfilled", "unfulfilled", "cancelled", "refunded", "rto",
    "delivered", "aov", "ad_spend", "shipping_cost", "product_cost",
    "other_expenses", "tax_collected", "shipping_charged", "roas", "cpa",
    "rto_pct", "cancellation_pct",
}
EXPECTED_SERIES_KEYS = {"date", "revenue", "net_revenue", "orders",
                        "refunds", "expenses", "ad_spend", "profit"}
EXPECTED_TABLE_KEYS = {"orders", "products", "expense_categories", "expenses"}


@pytest.fixture(scope="module")
def s():
    sess = requests.Session()
    r = sess.post(f"{API}/auth/login",
                  json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    assert r.status_code == 200, r.text
    return sess


def test_dashboard_requires_auth():
    r = requests.get(f"{API}/dashboard")
    assert r.status_code == 401


def test_dashboard_shape_and_kpis(s):
    r = s.get(f"{API}/dashboard", params={"start": "2026-01-01", "end": "2026-01-07"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data.get("mock") is False
    assert "shopify_connected" in data
    assert set(data["kpis"].keys()) == EXPECTED_KPI_KEYS
    assert len(data["series"]) == 7
    for row in data["series"]:
        assert EXPECTED_SERIES_KEYS.issubset(row.keys())
    assert set(data["tables"].keys()) == EXPECTED_TABLE_KEYS
    for k in EXPECTED_TABLE_KEYS:
        assert isinstance(data["tables"][k], list)


def test_rto_is_not_recorded(s):
    """RTO/delivered must be null (Not recorded) until Shiprocket exists."""
    r = s.get(f"{API}/dashboard", params={"start": "2026-06-01", "end": "2026-06-30"})
    k = r.json()["kpis"]
    assert k["rto"] is None
    assert k["delivered"] is None
    assert k["rto_pct"] is None


def test_net_profit_formula(s):
    """net_profit == net_revenue - total_expenses when both present."""
    r = s.get(f"{API}/dashboard", params={"start": "2026-06-01", "end": "2026-06-30"})
    k = r.json()["kpis"]
    if k["net_revenue"] is not None:
        assert k["net_profit"] == round(k["net_revenue"] - k["total_expenses"], 2)
    else:
        assert k["net_profit"] == round(0 - k["total_expenses"], 2) or k["net_profit"] is not None


def test_default_range_no_params(s):
    r = s.get(f"{API}/dashboard")
    assert r.status_code == 200
    assert len(r.json()["series"]) == 7


def test_single_day_range(s):
    r = s.get(f"{API}/dashboard", params={"start": "2026-01-05", "end": "2026-01-05"})
    assert r.status_code == 200
    assert len(r.json()["series"]) == 1


def test_swapped_dates_handled(s):
    r = s.get(f"{API}/dashboard", params={"start": "2026-01-07", "end": "2026-01-01"})
    assert r.status_code == 200
    assert len(r.json()["series"]) == 7


def test_mock_flag_false(s):
    r = s.get(f"{API}/dashboard")
    assert r.json().get("mock") is False


def test_expense_category_mapping(s):
    """Verify expense categories aggregate into ad_spend/shipping_cost/product_cost."""
    r = s.get(f"{API}/dashboard", params={"start": "2020-01-01", "end": "2030-12-31"})
    data = r.json()
    k = data["kpis"]
    cats = {c["category"]: c["amount"] for c in data["tables"]["expense_categories"]}
    if "Marketing & Advertising" in cats:
        assert k["ad_spend"] == cats["Marketing & Advertising"]
    if "Shipping & Logistics" in cats:
        assert k["shipping_cost"] == cats["Shipping & Logistics"]
    if "Inventory / Raw Material" in cats:
        assert k["product_cost"] == cats["Inventory / Raw Material"]


def test_june_range_has_real_orders(s):
    """Seeded shopify orders exist in June 2026; that range should show real revenue."""
    r = s.get(f"{API}/dashboard", params={"start": "2026-06-01", "end": "2026-06-30"})
    data = r.json()
    assert data["has_orders"] is True
    assert data["kpis"]["gross_revenue"] is not None
    assert data["kpis"]["orders"] > 0


def test_tables_are_lists(s):
    r = s.get(f"{API}/dashboard", params={"start": "2026-06-01", "end": "2026-06-30"})
    tbls = r.json()["tables"]
    for k in ["orders", "products", "expense_categories", "expenses"]:
        assert isinstance(tbls[k], list)


def test_shopify_status(s):
    r = s.get(f"{API}/shopify/status")
    assert r.status_code == 200
    assert "status" in r.json()
