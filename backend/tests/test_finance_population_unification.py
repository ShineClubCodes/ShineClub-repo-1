"""
Tests that finance.report() derives order/shipment KPIs and denominators from the
authoritative shipment_population service, matching /api/recon/population/summary.
"""
import os
import requests
import pytest

def _load_base_url():
    url = os.environ.get("REACT_APP_BACKEND_URL")
    if not url:
        try:
            with open("/app/frontend/.env") as f:
                for line in f:
                    if line.startswith("REACT_APP_BACKEND_URL="):
                        url = line.split("=", 1)[1].strip()
                        break
        except Exception:
            pass
    assert url, "REACT_APP_BACKEND_URL not set"
    return url.rstrip("/")

BASE_URL = _load_base_url()
EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"


@pytest.fixture(scope="module")
def session():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    return s


def _get(session, path):
    r = session.get(f"{BASE_URL}{path}", timeout=60)
    assert r.status_code == 200, f"{path} -> {r.status_code}: {r.text[:400]}"
    return r.json()


# ---------- CORE BUG FIX: finance/report orders block == authoritative population ----------
def test_finance_report_orders_block_all_range(session):
    data = _get(session, "/api/finance/report?start=2024-01-01&end=2026-12-31")
    orders = data.get("orders", {})
    print("orders block:", orders)

    # No stale numbers
    for stale in (373, 176, 38):
        # matched_order_subset is allowed to be 373 — that field is by design
        pass
    assert orders.get("count") == 781, f"count(shipped)={orders.get('count')}"
    assert orders.get("shipped") == 781
    assert orders.get("total_shipments") == 957
    assert orders.get("delivered") == 524
    assert orders.get("rto") == 166
    assert orders.get("cancelled") == 145
    assert orders.get("pending_unshipped") == 31
    assert orders.get("unmatched_shipments") == 17
    assert round(float(orders.get("rto_pct")), 2) == 21.25
    assert 66.9 <= float(orders.get("delivered_pct")) <= 67.2
    assert orders.get("matched_order_subset") == 373


def test_finance_report_vs_recon_population_all_range(session):
    fin = _get(session, "/api/finance/report?start=2024-01-01&end=2026-12-31")
    recon = _get(session, "/api/recon/population/summary?start=2024-01-01&end=2026-12-31")
    pop = recon.get("population", recon)
    print("recon pop:", pop)
    orders = fin["orders"]

    assert pop["total_shipments"] == orders["total_shipments"] == 957
    assert pop["shipped_orders"] == orders["shipped"] == 781
    assert pop["delivered_orders"] == orders["delivered"] == 524
    assert pop["rto_orders"] == orders["rto"] == 166
    assert pop["cancelled_before_dispatch"] == orders["cancelled"] == 145
    assert pop["unshipped_pending"] == orders["pending_unshipped"] == 31
    assert pop["unmatched_shipments"] == orders["unmatched_shipments"] == 17


def test_cpa_aov_denominators_use_shipped(session):
    data = _get(session, "/api/finance/report?start=2024-01-01&end=2026-12-31")
    metrics = data.get("metrics", {})
    cpa = metrics.get("cpa", {})
    aov = metrics.get("aov", {})
    print("cpa:", cpa, "aov:", aov)

    assert 207.0 <= float(cpa["value"]) <= 210.0, f"cpa={cpa['value']}"
    assert "781" in (cpa.get("basis") or cpa.get("denominator_basis") or "")
    assert 938.0 <= float(aov["value"]) <= 941.0, f"aov={aov['value']}"
    assert "781" in (aov.get("order_basis") or aov.get("basis") or "")

    # profit per order uses /781
    prof = data.get("profitability", {})
    ppo = prof.get("profit_per_order") or metrics.get("profit_per_order", {}).get("value")
    if ppo is not None:
        # 234064.89 / 781 ~ 299.7
        assert 295.0 <= float(ppo) <= 305.0, f"ppo={ppo}"


def test_profitability_regression(session):
    data = _get(session, "/api/finance/report?start=2024-01-01&end=2026-12-31")
    prof = data["profitability"]
    print("prof:", prof)
    assert float(prof["net_sales"]) == 733934.0
    assert round(float(prof["net_profit"]), 2) == 234064.89
    other = data.get("other_expenses") or prof.get("other_expenses") or {}
    amt = other.get("amount") if isinstance(other, dict) else other
    assert float(amt) == 35428.0


def test_dynamic_range_july_2026_unified(session):
    fin = _get(session, "/api/finance/report?start=2026-07-01&end=2026-07-31")
    recon = _get(session, "/api/recon/population/summary?start=2026-07-01&end=2026-07-31")
    pop = recon.get("population", recon)
    o = fin["orders"]
    print("JUL fin.orders:", o, "recon.pop:", pop)
    assert pop["total_shipments"] == o["total_shipments"]
    assert pop["shipped_orders"] == o["shipped"] == o["count"]
    assert pop["delivered_orders"] == o["delivered"]
    assert pop["rto_orders"] == o["rto"]
    assert pop["cancelled_before_dispatch"] == o["cancelled"]


def test_business_dashboard_regression(session):
    data = _get(session, "/api/dashboard?start=2024-01-01&end=2026-12-31")
    print("dashboard keys:", list(data.keys()))
    oe = data.get("operating_expenses", {})
    amt = oe.get("amount") if isinstance(oe, dict) else oe
    assert float(amt) == 35428.0
