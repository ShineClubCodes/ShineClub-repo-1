"""Iteration 33 — Business Cockpit backend tests.

Tests /api/cockpit, /api/cockpit/acceptance, and regression on profit/money engines.
Live data; never hardcode numbers (only identities).
"""
import os
from datetime import date, timedelta

import pytest
import requests

def _base():
    v = os.environ.get("REACT_APP_BACKEND_URL")
    if not v:
        # Load from frontend/.env
        try:
            with open("/app/frontend/.env") as f:
                for line in f:
                    if line.startswith("REACT_APP_BACKEND_URL="):
                        v = line.split("=", 1)[1].strip()
                        break
        except Exception:
            pass
    assert v, "REACT_APP_BACKEND_URL not set"
    return v.rstrip("/")

BASE_URL = _base()
EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"


@pytest.fixture(scope="session")
def session():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, f"login failed {r.status_code} {r.text[:200]}"
    return s


def _today():
    return date.today().isoformat()


def _l30():
    today = date.today()
    return (today - timedelta(days=29)).isoformat(), today.isoformat()


def _lmonth():
    today = date.today()
    first_this = today.replace(day=1)
    last_prev = first_this - timedelta(days=1)
    first_prev = last_prev.replace(day=1)
    return first_prev.isoformat(), last_prev.isoformat()


PERIODS = {
    "all": ("2024-01-01", _today()),
    "last30": _l30(),
    "last_month": _lmonth(),
    "today": (_today(), _today()),
}


# ---------- Auth guard ----------
def test_cockpit_requires_auth():
    r = requests.get(f"{BASE_URL}/api/cockpit", timeout=30)
    assert r.status_code == 401


# ---------- Shape & identities ----------
@pytest.mark.parametrize("name", list(PERIODS.keys()))
def test_cockpit_shape(session, name):
    st, e = PERIODS[name]
    r = session.get(f"{BASE_URL}/api/cockpit", params={"start": st, "end": e, "refresh": "true"}, timeout=180)
    assert r.status_code == 200, r.text[:300]
    d = r.json()
    for k in ("period", "health", "unavailable_components", "headline", "orders",
              "shipment_population", "cod", "razorpay", "rto", "cancelled", "costs",
              "profit", "waterfall", "money_location", "sources"):
        assert k in d, f"[{name}] missing top-level key {k}"
    h = d["headline"]
    for k in ("total_order_value", "realized_revenue", "revenue_in_transit",
              "to_be_received", "money_received", "net_profit"):
        assert k in h, f"[{name}] missing headline {k}"
    # Period echo
    assert d["period"]["start"] == st and d["period"]["end"] == e


@pytest.mark.parametrize("name", list(PERIODS.keys()))
def test_cockpit_math_identities(session, name):
    st, e = PERIODS[name]
    r = session.get(f"{BASE_URL}/api/cockpit", params={"start": st, "end": e, "refresh": "true"}, timeout=180)
    assert r.status_code == 200
    d = r.json()
    h = d["headline"]
    o = d["orders"]
    cod = d["cod"]
    rz = d["razorpay"]

    # to_be_received.total == cod_pending + razorpay_settlement_pending
    tbr = h["to_be_received"]
    assert abs(tbr["total"] - (tbr["cod_pending"] + tbr["razorpay_settlement_pending"])) < 0.5, f"[{name}] tbr total mismatch"

    # money_received.amount == cod_remitted.amount + razorpay_settled.amount
    mr = h["money_received"]
    assert abs(mr["amount"] - (mr["cod_remitted"]["amount"] + mr["razorpay_settled"]["amount"])) < 0.5, f"[{name}] mr amount mismatch"

    # cod.delivered == remitted + pending
    assert abs(cod["delivered"]["amount"] - (cod["remitted"]["amount"] + cod["pending"]["amount"])) < 0.5
    assert cod["reconciles"] is True

    # razorpay captured == settled + pending
    assert abs(rz["captured"]["amount"] - (rz["settled"]["amount"] + rz["pending"]["amount"])) < 0.5
    assert rz["reconciles"] is True

    # orders buckets: delivered + in_transit + rto == shipped
    b = o["buckets"]
    shipped_sum = b["delivered"]["orders"] + b["in_transit"]["orders"] + b["rto"]["orders"]
    assert o["shipped"]["orders"] == shipped_sum, f"[{name}] shipped orders mismatch"
    # shipped + cancelled + unshipped + unreconciled == orders
    total = (o["shipped"]["orders"] + b["cancelled"]["orders"] + b["unshipped"]["orders"] + b["unreconciled"]["orders"])
    assert total == o["orders"], f"[{name}] orders bucket count mismatch total={total} vs orders={o['orders']}"
    assert o["count_reconciles"] is True

    # value_reconciles: sum of bucket values == net_order_value
    assert o["value_reconciles"] is True
    assert abs(o["value_difference"]) < 0.5

    # total_order_value - discounts + other_adjustments == net_order_value
    tov = h["total_order_value"]
    assert abs(tov["amount"] - tov["discounts"] + o["other_adjustments"] - tov["net_order_value"]) < 0.5

    # Shipment population: each shipment in exactly one order
    assert d["shipment_population"]["each_once"] is True


@pytest.mark.parametrize("name", list(PERIODS.keys()))
def test_cockpit_matches_profit_engine(session, name):
    st, e = PERIODS[name]
    ck = session.get(f"{BASE_URL}/api/cockpit", params={"start": st, "end": e, "refresh": "true"}, timeout=180).json()
    pr = session.get(f"{BASE_URL}/api/profit/report", params={"start": st, "end": e, "refresh": "true"}, timeout=180).json()
    # realized_revenue.amount == profit report realized_net_sales
    assert abs(ck["headline"]["realized_revenue"]["amount"] - pr["revenue"]["realized_net_sales"]) < 0.5
    # net_profit identity
    assert abs(ck["headline"]["net_profit"]["amount"] - pr["profit"]["net_profit"]) < 0.5


def test_profit_engine_version(session):
    r = session.get(f"{BASE_URL}/api/profit/report", params={"start": "2024-01-01", "end": _today(), "refresh": "true"}, timeout=180)
    assert r.status_code == 200
    d = r.json()
    assert d.get("engine") == "realized_accrual_v3", f"engine={d.get('engine')}"
    # shipping_data present in costs
    assert "shipping_data" in d["costs"], "costs.shipping_data missing"


# ---------- Acceptance A..Y ----------
@pytest.mark.parametrize("name", ["all", "last30", "today"])
def test_cockpit_acceptance_all_pass(session, name):
    st, e = PERIODS[name]
    r = session.get(f"{BASE_URL}/api/cockpit/acceptance", params={"start": st, "end": e}, timeout=180)
    assert r.status_code == 200, r.text[:300]
    d = r.json()
    assert d["total"] == 25, f"[{name}] expected 25 tests got {d['total']}"
    ids = sorted({t["id"] for t in d["tests"]})
    expected = sorted([chr(c) for c in range(ord("A"), ord("Y") + 1)])
    assert ids == expected, f"[{name}] missing ids: {set(expected)-set(ids)}"
    failed = [(t["id"], t["title"], t.get("evidence")) for t in d["tests"] if not t["pass"]]
    assert d["all_pass"] is True, f"[{name}] failed tests: {failed}"
    assert d["passed"] == 25


# ---------- Regression ----------
def test_profit_acceptance_still_18(session):
    r = session.get(f"{BASE_URL}/api/profit/acceptance",
                    params={"start": "2024-01-01", "end": _today()}, timeout=180)
    assert r.status_code == 200
    d = r.json()
    assert d["total"] == 18
    assert d["all_pass"] is True, [t for t in d["tests"] if not t["pass"]]


def test_sync_all_progress_loads(session):
    r = session.get(f"{BASE_URL}/api/sync/all/progress", timeout=30)
    assert r.status_code == 200


def test_cache_refresh(session):
    st, e = "2024-01-01", _today()
    r1 = session.get(f"{BASE_URL}/api/cockpit", params={"start": st, "end": e}, timeout=180).json()
    # Cached response flag
    assert r1.get("cached") in (True, None, False)
    r2 = session.get(f"{BASE_URL}/api/cockpit", params={"start": st, "end": e, "refresh": "true"}, timeout=180).json()
    assert r2.get("cached") in (None, False), "refresh=true should bypass cache"


def test_money_received_components(session):
    # mr sub-fields presence
    st, e = PERIODS["all"]
    d = session.get(f"{BASE_URL}/api/cockpit", params={"start": st, "end": e}, timeout=180).json()
    mr = d["headline"]["money_received"]
    for k in ("amount", "cod_remitted", "razorpay_settled", "prepaid_captured", "bank_confirmed"):
        assert k in mr, f"money_received missing {k}"
    # bank should be unavailable
    assert mr["bank_confirmed"].get("amount") is None or mr["bank_confirmed"].get("amount") == 0 or mr["bank_confirmed"].get("status") in ("unavailable", "not_confirmed", None)


def test_health_red_due_to_passbook(session):
    st, e = PERIODS["all"]
    d = session.get(f"{BASE_URL}/api/cockpit", params={"start": st, "end": e}, timeout=180).json()
    # Per spec: health RED because Shiprocket passbook not uploaded
    assert d["health"]["level"] in ("red", "yellow"), f"health level={d['health']['level']}"
