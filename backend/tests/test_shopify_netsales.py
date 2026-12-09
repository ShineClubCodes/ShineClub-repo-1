"""Shopify Net-Sales-only integration + finance report tests (iteration 14)."""
import os
import time
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://bi-dashboard-44--353jhr33.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"

EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"

STORE_DOMAIN = "v50cde-7y.myshopify.com"
CLIENT_ID = "56baa87ed257166bcb0bd1d3a8c8bdeb"
CLIENT_SECRET = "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"

EXPECTED_WATERFALL = [
    "Net Sales",
    "COGS",
    "Forward Shipping",
    "RTO Shipping",
    "Advertising",  # 'Advertising (Total Ad Cost)'
    "Payment Gateway Fees",
    "Contribution Profit",
    "Other Operating Expenses",
    "Net Profit",
]


@pytest.fixture(scope="module")
def session():
    s = requests.Session()
    r = s.post(f"{API}/auth/login",
               json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    return s


def _connect(session):
    r = session.post(f"{API}/shopify/connect", json={
        "store_domain": STORE_DOMAIN,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
    }, timeout=60)
    assert r.status_code == 200, f"connect failed: {r.status_code} {r.text}"
    return r.json()


# ---------------- Shopify /status ----------------
def test_01_status_shape(session):
    r = session.get(f"{API}/shopify/status", timeout=30)
    assert r.status_code == 200
    data = r.json()
    assert "Net Sales only" in (data.get("purpose") or "")


# ---------------- Connect happy path ----------------
def test_02_connect_success(session):
    data = _connect(session)
    assert data["status"] == "connected"
    assert data["shop_name"] == "ShineClub"
    assert data["currency"] == "INR"
    assert data["iana_timezone"] == "Asia/Kolkata"
    assert data["orders_access"] is True
    assert "read_orders" in (data.get("granted_scopes") or "")


def test_03_status_connected(session):
    r = session.get(f"{API}/shopify/status", timeout=30)
    d = r.json()
    assert d["status"] == "connected"
    assert d["shop_name"] == "ShineClub"


# ---------------- Net sales — full year ----------------
def test_04_netsales_full_year(session):
    r = session.get(f"{API}/shopify/net-sales",
                    params={"start": "2026-01-01", "end": "2026-12-31", "refresh": "true"},
                    timeout=180)
    assert r.status_code == 200
    d = r.json()
    assert d["available"] is True
    assert d["method"] == "live_shopify_api"
    assert isinstance(d["net_sales"], (int, float)) and d["net_sales"] > 0
    # live store — assert broad range
    assert 500_000 < d["net_sales"] < 2_000_000, f"net_sales out of expected range: {d['net_sales']}"
    assert d["order_count"] >= 900
    assert "definition" in d and "Gross Sales" in d["definition"]
    pytest.full_year = d  # stash


# ---------------- Narrow range < full year ----------------
def test_05_netsales_narrow(session):
    r = session.get(f"{API}/shopify/net-sales",
                    params={"start": "2026-04-01", "end": "2026-04-30", "refresh": "true"},
                    timeout=180)
    assert r.status_code == 200
    d = r.json()
    assert d["available"] is True
    assert d["method"] == "live_shopify_api"
    full = pytest.full_year
    assert d["net_sales"] < full["net_sales"], "narrow range not less than full year"
    assert d["order_count"] < full["order_count"]


# ---------------- Finance report — connected ----------------
def test_06_finance_report_connected(session):
    r = session.get(f"{API}/finance/report",
                    params={"start": "2026-01-01", "end": "2026-12-31"}, timeout=180)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d.get("net_sales_method") == "live_shopify_api"
    ns = d["revenue"]["net_sales"]
    assert ns["available"] is True
    assert isinstance(ns.get("amount"), (int, float)) and ns["amount"] > 0
    assert ns.get("label") == "Net Sales — Shopify"

    prof = d["profitability"]
    assert isinstance(prof.get("contribution_profit"), (int, float))
    assert isinstance(prof.get("net_profit"), (int, float))

    # Waterfall order (nested under profitability)
    wf = d.get("waterfall") or (d.get("profitability") or {}).get("waterfall") or []
    labels = [w.get("label") for w in wf]
    print("Waterfall labels:", labels)
    assert len(labels) == len(EXPECTED_WATERFALL), f"waterfall length mismatch: {labels}"
    for got, expected in zip(labels, EXPECTED_WATERFALL):
        assert expected.lower() in got.lower(), f"expected '{expected}' at that slot, got '{got}'"

    # Other operating expenses small + excluded cash movements present
    other = d.get("other_expenses") or {}
    assert isinstance(other.get("amount"), (int, float))
    assert other["amount"] < 50_000, f"other_expenses.amount unexpectedly large: {other['amount']}"

    excluded = d.get("excluded_cash_movements") or {}
    for k in ("inventory_purchase", "meta_recharge", "shiprocket_recharge", "other"):
        assert k in excluded, f"missing excluded key {k} in {list(excluded.keys())}"

    # Payment gateway fees null/N/A → treated as 0 in waterfall
    pg = d.get("payment_gateway_fees") or d.get("payment_fees") or {}
    # accept either shape; verify the waterfall slot is 0 or None
    pg_slot = next((w for w in wf if "payment gateway" in (w.get("label") or "").lower()), None)
    assert pg_slot is not None
    assert (pg_slot.get("amount") in (0, 0.0, None)), f"PG fees not zero: {pg_slot}"


# ---------------- Disconnect → unavailable ----------------
def test_07_disconnect_unavailable(session):
    r = session.post(f"{API}/shopify/disconnect", timeout=30)
    assert r.status_code == 200

    r = session.get(f"{API}/finance/report",
                    params={"start": "2026-01-01", "end": "2026-12-31"}, timeout=60)
    assert r.status_code == 200
    d = r.json()
    ns = d["revenue"]["net_sales"]
    assert ns["available"] is False
    assert ns.get("amount") in (None, 0) or ns.get("amount") is None
    # unavailable_message
    msg = ns.get("unavailable_message") or d.get("unavailable_message") or ""
    assert "unavailable" in msg.lower(), f"missing unavailable_message: {ns} / top={d.get('unavailable_message')}"
    assert d.get("net_sales_method") == "not_connected"
    assert d["profitability"]["contribution_profit"] is None
    assert d["profitability"]["net_profit"] is None
    assert d.get("data_quality") == "INCOMPLETE"

    warnings = d.get("warnings") or []
    types = [w.get("type") for w in warnings]
    assert "shopify_net_sales_unavailable" in types, f"warnings: {warnings}"

    # No Shiprocket fallback — gross_order_value is separate
    rev = d["revenue"]
    if "gross_order_value" in rev:
        # gross_order_value should exist but net_sales.amount must remain null
        assert rev["net_sales"].get("amount") in (None, 0) or rev["net_sales"].get("amount") is None


# ---------------- Manual fallback ----------------
def test_08_manual_fallback(session):
    r = session.post(f"{API}/finance/shopify-net-sales",
                     json={"net_sales": 500000, "source": "shopify"}, timeout=30)
    assert r.status_code == 200, r.text

    r = session.get(f"{API}/finance/report",
                    params={"start": "2026-01-01", "end": "2026-12-31"}, timeout=60)
    d = r.json()
    assert d["net_sales_method"] == "manual_entry"
    ns = d["revenue"]["net_sales"]
    assert ns["available"] is True
    assert ns.get("amount") == 500000
    assert isinstance(d["profitability"]["contribution_profit"], (int, float))
    assert isinstance(d["profitability"]["net_profit"], (int, float))
    types = [w.get("type") for w in (d.get("warnings") or [])]
    assert "shopify_net_sales_manual" in types

    # Clear manual
    r = session.post(f"{API}/finance/shopify-net-sales", json={"net_sales": None}, timeout=30)
    assert r.status_code == 200


# ---------------- Connect validation ----------------
def test_09_connect_bad_secret(session):
    r = session.post(f"{API}/shopify/connect", json={
        "store_domain": STORE_DOMAIN,
        "client_id": CLIENT_ID,
        "client_secret": "not-a-real-secret-xxx",
    }, timeout=30)
    assert r.status_code == 400
    assert "token exchange" in (r.json().get("detail") or "").lower() or "check" in (r.json().get("detail") or "").lower()


def test_10_connect_missing_domain(session):
    r = session.post(f"{API}/shopify/connect",
                     json={"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET}, timeout=30)
    assert r.status_code == 400


# ---------------- Cleanup: reconnect real creds ----------------
def test_99_cleanup_reconnect(session):
    d = _connect(session)
    assert d["status"] == "connected"
    # ensure manual is cleared (idempotent)
    session.post(f"{API}/finance/shopify-net-sales", json={"net_sales": None}, timeout=30)
