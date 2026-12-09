"""Iteration 28 — CSS-only light-theme regression: ensure backend values unchanged."""
import os
import pytest
import requests

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', 'https://bi-dashboard-44--353jhr33.preview.emergentagent.com').rstrip('/')
EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"


@pytest.fixture(scope="module")
def session():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    return s


def test_dashboard_kpis(session):
    r = session.get(f"{BASE_URL}/api/dashboard", params={"start": "2024-01-01", "end": "2026-12-31"}, timeout=60)
    assert r.status_code == 200
    k = r.json().get("kpis", {})
    print("dashboard kpis:", k)
    assert 700 <= k.get("shipped_orders", 0) <= 850, f"shipped_orders={k.get('shipped_orders')}"
    assert 350000 <= k.get("net_revenue", 0) <= 385000, f"net_revenue={k.get('net_revenue')}"
    assert 900 <= k.get("total_shipments", 0) <= 1010, f"total_shipments={k.get('total_shipments')}"
    rto = k.get("rto_rate") or k.get("rto_percent") or 0
    assert 18 <= rto <= 24, f"rto_rate={rto}"
    assert 180000 <= k.get("cogs", 0) <= 210000, f"cogs={k.get('cogs')}"


def test_finance_report(session):
    r = session.get(f"{BASE_URL}/api/finance/report", timeout=60)
    assert r.status_code == 200
    j = r.json()
    p = j.get("profitability", {})
    print("profitability keys:", list(p.keys()))
    net_sales = p.get("net_sales") or p.get("net_sales_shipped") or (p.get("net_sales", {}) or {}).get("amount")
    if isinstance(net_sales, dict):
        net_sales = net_sales.get("amount")
    cogs = p.get("cogs")
    if isinstance(cogs, dict):
        cogs = cogs.get("amount")
    print("net_sales:", net_sales, "cogs:", cogs)
    assert net_sales and 700000 <= net_sales <= 780000, f"net_sales={net_sales}"
    assert cogs and 180000 <= cogs <= 210000, f"cogs={cogs}"
    assert "contribution_profit" in p or "contribution_margin" in p
    assert "net_profit" in p
    fg = p.get("freight_gst")
    if isinstance(fg, dict):
        fg = fg.get("amount")
    assert (fg or 0) == 0, f"freight_gst={fg}"


def test_finance_products(session):
    r = session.get(f"{BASE_URL}/api/finance/products", timeout=60)
    assert r.status_code == 200
    j = r.json()
    products = j.get("products") or j.get("items") or []
    print("product count:", len(products))
    assert len(products) == 5, f"expected 5 products, got {len(products)}"
    total_cogs = j.get("total_cogs") or sum((p.get("cogs") or p.get("total_cogs") or 0) for p in products)
    print("total_cogs:", total_cogs)
    assert 180000 <= total_cogs <= 210000, f"total_cogs={total_cogs}"
    glide = [p for p in products if "glidewash" in (p.get("name", "") or p.get("title", "")).lower()]
    print("glidewash:", glide)
    if glide:
        status = glide[0].get("cogs_status") or glide[0].get("status")
        assert status == "missing", f"GlideWash cogs_status={status}"


def test_meta_dashboard(session):
    r = session.get(f"{BASE_URL}/api/meta/dashboard", timeout=60)
    assert r.status_code == 200
    j = r.json()
    spend = j.get("base_ad_spend") or (j.get("kpis", {}) or {}).get("base_ad_spend") or j.get("total_spend")
    print("meta base_ad_spend:", spend)
    assert spend and 140000 <= spend <= 180000, f"base_ad_spend={spend}"
