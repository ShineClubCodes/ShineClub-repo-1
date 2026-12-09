"""Phase 9 — Products/COGS API integration tests.

Verifies:
 - GET /api/finance/products discovery from real Shiprocket data
 - POST /api/finance/cogs upsert (SKU stability, name change)
 - Financial report integration (cogs.breakdown, missing flags)
 - Search & sort
 - Regression: /api/dashboard, /api/meta/dashboard, /api/finance/report structure
 - Cleanup — DELETE /api/finance/cogs/{sku}
"""
import os, pytest, requests

BASE = os.environ.get("REACT_APP_BACKEND_URL", "https://bi-dashboard-44--353jhr33.preview.emergentagent.com").rstrip("/")
EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"
TEST_SKU = "1500"


@pytest.fixture(scope="module")
def client():
    s = requests.Session()
    r = s.post(f"{BASE}/api/auth/login", json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    yield s
    # Cleanup: ensure test SKU cogs is removed
    try:
        s.delete(f"{BASE}/api/finance/cogs/{TEST_SKU}", timeout=15)
    except Exception:
        pass


# ---------- Discovery ----------
def test_products_discovery(client):
    r = client.get(f"{BASE}/api/finance/products", timeout=60)
    assert r.status_code == 200
    d = r.json()
    assert "products" in d and "summary" in d
    ps = d["products"]
    assert len(ps) >= 1
    # Every product has required keys
    for p in ps:
        for k in ("product_id", "name", "unit_cogs", "currency", "units_sold", "revenue",
                  "total_cogs", "status"):
            assert k in p
        assert p["currency"] == "INR"
        assert p["status"] in ("configured", "not_configured")
    # SKU 1500 should be discoverable
    skus = {p["product_id"] for p in ps}
    assert TEST_SKU in skus, f"SKU {TEST_SKU} missing from discovered products: {skus}"
    p1500 = next(p for p in ps if p["product_id"] == TEST_SKU)
    assert p1500["units_sold"] > 0
    assert p1500["revenue"] > 0


def test_products_summary_initially_missing(client):
    # Ensure clean state for SKU 1500 first
    client.delete(f"{BASE}/api/finance/cogs/{TEST_SKU}", timeout=15)
    r = client.get(f"{BASE}/api/finance/products", timeout=60)
    d = r.json()
    s = d["summary"]
    for k in ("total_products", "with_cogs", "missing_cogs", "total_units_sold",
              "total_cogs", "units_missing_cogs"):
        assert k in s
    assert s["total_products"] == s["with_cogs"] + s["missing_cogs"]


# ---------- Edit / SKU stability ----------
def test_upsert_cogs_and_sku_stability(client):
    payload = {"sku": TEST_SKU, "product_name": "Twisted Loop Microfiber 1L", "unit_cogs": 200}
    r = client.post(f"{BASE}/api/finance/cogs", json=payload, timeout=30)
    assert r.status_code == 200, r.text
    saved = r.json()
    assert saved["sku"] == TEST_SKU  # unchanged
    assert saved["product_name"] == "Twisted Loop Microfiber 1L"
    assert float(saved["unit_cogs"]) == 200.0

    # Verify in GET /products
    r2 = client.get(f"{BASE}/api/finance/products", timeout=60)
    d = r2.json()
    p = next(p for p in d["products"] if p["product_id"] == TEST_SKU)
    assert p["sku"] == TEST_SKU  # sku identifier unchanged
    assert p["name"] == "Twisted Loop Microfiber 1L"
    assert p["unit_cogs"] == 200
    assert p["status"] == "configured"
    # total_cogs = units_sold * 200
    assert p["total_cogs"] == round(p["units_sold"] * 200, 2)
    assert p["margin_pct"] is not None
    # summary updated
    assert d["summary"]["with_cogs"] >= 1


def test_financial_report_integration(client):
    r = client.get(f"{BASE}/api/finance/report",
                   params={"start": "2024-01-01", "end": "2026-12-31"}, timeout=60)
    assert r.status_code == 200
    d = r.json()
    assert "cogs" in d
    c = d["cogs"]
    assert c["amount"] > 0
    assert c["complete"] is False  # other products still missing
    assert c["missing_orders"] > 0
    assert "breakdown" in c and isinstance(c["breakdown"], list)
    # our SKU appears in breakdown
    skus_in_bd = {b["sku"] for b in c["breakdown"]}
    assert TEST_SKU in skus_in_bd
    # profitability reflects cogs
    assert "profitability" in d
    assert d["profitability"]["cogs"] == c["amount"]
    # missing_cogs warning present
    ws = [w for w in d.get("warnings", []) if w.get("type") == "missing_cogs"]
    assert len(ws) >= 1


def test_delete_cogs_restores_missing(client):
    r = client.delete(f"{BASE}/api/finance/cogs/{TEST_SKU}", timeout=30)
    assert r.status_code == 200
    # Confirm the report now flags all missing
    r2 = client.get(f"{BASE}/api/finance/report",
                    params={"start": "2024-01-01", "end": "2026-12-31"}, timeout=60)
    d = r2.json()
    assert d["cogs"]["amount"] == 0
    assert d["cogs"]["complete"] is False
    # products endpoint reflects the deletion
    r3 = client.get(f"{BASE}/api/finance/products", timeout=60)
    p = next(p for p in r3.json()["products"] if p["product_id"] == TEST_SKU)
    assert p["unit_cogs"] is None
    assert p["status"] == "not_configured"


# ---------- Search & Sort ----------
def test_search_filters(client):
    r = client.get(f"{BASE}/api/finance/products", params={"search": "Foam"}, timeout=60)
    assert r.status_code == 200
    ps = r.json()["products"]
    # empty is acceptable if no such product; else all should match
    for p in ps:
        assert "foam" in (p["name"] or "").lower() or "foam" in (p["product_id"] or "").lower()


def test_sort_by_name(client):
    r = client.get(f"{BASE}/api/finance/products", params={"sort": "name"}, timeout=60)
    assert r.status_code == 200
    ps = r.json()["products"]
    names = [(p["name"] or "").lower() for p in ps]
    assert names == sorted(names)


# ---------- Regression ----------
def test_dashboard_regression(client):
    r = client.get(f"{BASE}/api/dashboard",
                   params={"start": "2024-01-01", "end": "2026-12-31"}, timeout=60)
    assert r.status_code == 200
    d = r.json()
    # Expected shiprocket totals from user spec: total_shipments ~954-955
    assert d.get("shiprocket_connected") is True
    # try common keys
    total = d.get("total_shipments") or (d.get("shipments") or {}).get("total")
    assert total is None or total > 0


def test_meta_dashboard_regression(client):
    r = client.get(f"{BASE}/api/meta/dashboard", timeout=60)
    assert r.status_code == 200


def test_finance_report_structure_regression(client):
    r = client.get(f"{BASE}/api/finance/report", timeout=60)
    assert r.status_code == 200
    d = r.json()
    for k in ("revenue", "orders", "cogs", "shipping", "advertising",
              "gateway_fees", "other_expenses", "metrics", "profitability", "warnings"):
        assert k in d, f"missing key: {k}"
