"""Tests for the new Money & Cash engine endpoints (iteration 29).

Covers: /money/summary, /money/orders, /money/order/{key}, /money/settings,
/money/bank-receipt(s), /money/rebuild, /money/events, and regression against
/api/finance/report + existing dashboard/meta/recon endpoints.
"""
import os
import pytest
import requests

def _read_env():
    try:
        with open("/app/frontend/.env") as f:
            for ln in f:
                if ln.startswith("REACT_APP_BACKEND_URL"):
                    return ln.split("=", 1)[1].strip().strip('"').rstrip("/")
    except Exception:
        pass
    return None

BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or _read_env() or "").rstrip("/")
API = f"{BASE_URL}/api"
EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"
START = "2024-01-01"
END = "2026-12-31"


# --- auth / session -----------------------------------------------------
@pytest.fixture(scope="module")
def session():
    s = requests.Session()
    r = s.post(f"{API}/auth/login", json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    return s


# --- /money/summary -----------------------------------------------------
@pytest.fixture(scope="module")
def summary(session):
    r = session.get(f"{API}/money/summary", params={"start": START, "end": END}, timeout=60)
    assert r.status_code == 200, r.text
    return r.json()


def test_summary_structure(summary):
    for k in ("headline", "where_is_my_money", "cash_flow",
              "profit_to_cash_bridge", "order_pipeline", "data_completeness", "totals"):
        assert k in summary, f"missing key {k}"


def test_headline_cash_available_unavailable_by_default(session, summary):
    # Default state: no opening cash, no receipts -> cash_available.amount is null, UNAVAILABLE
    s = session.get(f"{API}/money/settings").json()
    if s.get("opening_bank_cash") is None and not s.get("bank_receipts"):
        ca = summary["headline"]["cash_available"]
        assert ca["amount"] is None, f"expected null, got {ca['amount']}"
        assert ca["confidence"] == "UNAVAILABLE"


def test_headline_net_profit_matches_finance(session, summary):
    r = session.get(f"{API}/finance/report", params={"start": START, "end": END}, timeout=60)
    assert r.status_code == 200
    fin = (r.json().get("profitability") or {})
    np_money = summary["headline"]["net_profit"]["amount"]
    np_fin = fin.get("net_profit")
    # If either is None, both must be None
    if np_fin is None or np_money is None:
        assert np_fin == np_money
    else:
        assert abs(np_money - np_fin) < 1.0, f"money.net_profit={np_money} finance.net_profit={np_fin}"


def test_pipeline_reconciles_to_total(summary):
    pipeline = summary["order_pipeline"]
    assert len(pipeline) == 8, f"expected 8 stages, got {len(pipeline)}"
    s = sum(p["orders"] for p in pipeline)
    total = summary["totals"]["orders_classified"]
    assert s == total, f"sum of pipeline={s} vs orders_classified={total}"


def test_accounting_safety_rto_cancelled_not_in_cash(summary):
    for p in summary["order_pipeline"]:
        if p["state"] in ("RTO", "CANCELLED"):
            assert p["confidence"] == "LOST"
    bank = summary["where_is_my_money"]["bank_confirmed_cash"]
    # bank_confirmed_cash should not include RTO/cancelled; null when no manual
    if bank["opening_balance"] is None and not bank["confirmed_receipts"]:
        assert bank["amount"] is None
    rem_bank = summary["where_is_my_money"]["remitted_bank_receipt_pending"]
    assert rem_bank["confidence"] == "EXPECTED"
    tr = summary["where_is_my_money"]["money_in_transit"]
    assert tr["confidence"] == "IN_TRANSIT"


def test_wallet_live(summary):
    w = summary["where_is_my_money"]["shiprocket_wallet"]
    assert w["confidence"] in ("CONFIRMED", "UNAVAILABLE")
    # live wallet usually CONFIRMED with number
    if w["confidence"] == "CONFIRMED":
        assert isinstance(w["amount"], (int, float))


# --- /money/orders ------------------------------------------------------
@pytest.mark.parametrize("state", [
    "IN_TRANSIT", "DELIVERED_REMIT_PEND", "REMITTED_BANK_PEND", "PREPAID_SETTLE_NA", "RTO"
])
def test_orders_by_state(session, state):
    r = session.get(f"{API}/money/orders", params={"state": state, "start": START, "end": END}, timeout=60)
    assert r.status_code == 200
    body = r.json()
    assert "orders" in body
    for o in body["orders"][:5]:
        assert o["state"] == state
        for f in ("confidence", "value", "is_cod", "remittance_status", "order_key"):
            assert f in o


# --- /money/order/{key} -------------------------------------------------
def test_order_timeline(session):
    r = session.get(f"{API}/money/orders",
                    params={"state": "REMITTED_BANK_PEND", "start": START, "end": END}, timeout=60)
    orders = r.json()["orders"]
    if not orders:
        pytest.skip("no REMITTED_BANK_PEND orders available")
    key = orders[0]["order_key"]
    r2 = session.get(f"{API}/money/order/{key}", timeout=60)
    assert r2.status_code == 200, r2.text
    body = r2.json()
    for k in ("order", "timeline", "order_revenue", "order_costs",
              "order_profit", "cash_status", "ad_note"):
        assert k in body


# --- /money/settings opening cash flow ---------------------------------
def test_opening_cash_flow_confirms(session):
    # Set opening cash
    r = session.post(f"{API}/money/settings", json={"opening_bank_cash": 50000}, timeout=30)
    assert r.status_code == 200
    assert r.json().get("opening_bank_cash") == 50000.0
    # Summary flips to CONFIRMED
    s = session.get(f"{API}/money/summary", params={"start": START, "end": END}, timeout=60).json()
    ca = s["headline"]["cash_available"]
    assert ca["amount"] == 50000.0
    assert ca["confidence"] == "CONFIRMED"
    # Reset
    r = session.post(f"{API}/money/settings", json={"opening_bank_cash": None}, timeout=30)
    assert r.status_code == 200
    assert r.json().get("opening_bank_cash") is None


# --- bank receipt create/list/delete -----------------------------------
def test_bank_receipt_lifecycle(session):
    # pick an order
    r = session.get(f"{API}/money/orders",
                    params={"state": "REMITTED_BANK_PEND", "start": START, "end": END}, timeout=60)
    orders = r.json()["orders"]
    order_key = orders[0]["order_key"] if orders else "TEST_ORDER_KEY"
    payload = {"amount": 1000, "date": "2026-01-15", "reference": "TESTUTR", "order_key": order_key}
    r = session.post(f"{API}/money/bank-receipt", json=payload, timeout=30)
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    try:
        lst = session.get(f"{API}/money/bank-receipts", timeout=30).json()["receipts"]
        assert any(x["id"] == rid for x in lst)
        # summary cash_available includes receipt (confidence CONFIRMED)
        s = session.get(f"{API}/money/summary", params={"start": START, "end": END}, timeout=60).json()
        assert (s["headline"]["cash_available"]["amount"] or 0) >= 1000
        assert s["headline"]["cash_available"]["confidence"] == "CONFIRMED"
        if orders:
            # order should appear in BANK_RECEIVED
            r = session.get(f"{API}/money/orders",
                            params={"state": "BANK_RECEIVED", "start": START, "end": END}, timeout=60)
            assert any(o["order_key"] == order_key for o in r.json()["orders"])
    finally:
        d = session.delete(f"{API}/money/bank-receipt/{rid}", timeout=30)
        assert d.status_code == 200
        lst = session.get(f"{API}/money/bank-receipts", timeout=30).json()["receipts"]
        assert not any(x["id"] == rid for x in lst)


# --- rebuild idempotency ------------------------------------------------
def test_rebuild_idempotent(session):
    r1 = session.post(f"{API}/money/rebuild", timeout=180).json()
    r2 = session.post(f"{API}/money/rebuild", timeout=180).json()
    assert r1["financial_events_total"] == r2["financial_events_total"], (r1, r2)
    assert r1["cash_events_total"] == r2["cash_events_total"], (r1, r2)
    assert r1["financial_events"] > 100
    assert r1["cash_events"] > 100


# --- /money/events ------------------------------------------------------
@pytest.mark.parametrize("kind", ["financial", "cash"])
def test_events_list(session, kind):
    r = session.get(f"{API}/money/events", params={"kind": kind, "limit": 20}, timeout=60)
    assert r.status_code == 200
    body = r.json()
    assert body["kind"] == kind
    assert isinstance(body["events"], list)
    if body["events"]:
        e = body["events"][0]
        for k in ("id", "event_type", "amount", "source"):
            assert k in e
        assert isinstance(e["id"], str)


# --- regression: existing endpoints -------------------------------------
@pytest.mark.parametrize("path", ["/dashboard", "/recon/population/summary", "/meta/dashboard"])
def test_regression_existing_endpoints(session, path):
    r = session.get(f"{API}{path}", timeout=60)
    assert r.status_code == 200, f"{path} -> {r.status_code} {r.text[:200]}"
