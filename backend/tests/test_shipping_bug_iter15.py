"""Iteration 15 - Verify Shiprocket shipping is reconciled between
Business Dashboard (/api/dashboard) and Financial Dashboard (/api/finance/report).
Uses cookie auth. Wide date range."""
import os
import requests
import pytest

BASE = os.environ.get("REACT_APP_BACKEND_URL", "https://bi-dashboard-44--353jhr33.preview.emergentagent.com").rstrip("/")
EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"
START, END = "2024-01-01", "2026-12-31"


@pytest.fixture(scope="module")
def sess():
    s = requests.Session()
    r = s.post(f"{BASE}/api/auth/login",
               json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    return s


@pytest.fixture(scope="module")
def finance(sess):
    r = sess.get(f"{BASE}/api/finance/report",
                 params={"start": START, "end": END}, timeout=60)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture(scope="module")
def dash(sess):
    r = sess.get(f"{BASE}/api/dashboard",
                 params={"start": START, "end": END}, timeout=60)
    assert r.status_code == 200, r.text
    return r.json()


def test_finance_shipping_shape(finance):
    sh = finance["shipping"]
    assert sh["forward"]["amount"] is not None
    assert sh["rto"]["amount"] is not None
    assert sh["total"] is not None
    # total = forward + rto
    assert round(sh["total"], 2) == round(sh["forward"]["amount"] + sh["rto"]["amount"], 2)


def test_finance_reconciliation_block(finance):
    rc = finance["shipping_reconciliation"]
    assert rc["reconciled"] is True
    assert rc["difference_unreconciled"] == 0.0
    assert rc["date_basis"] == "Shipment Date"
    assert rc["shipments_included"] > 0
    print("finance recon:", rc)


def test_dashboard_reconciliation_block(dash):
    rc = dash["shipping_reconciliation"]
    assert rc["reconciled"] is True
    assert rc["difference_unreconciled"] == 0.0
    assert rc["date_basis"] == "Shipment Date"
    print("dashboard recon:", rc)


def test_dashboard_kpis_total_equals_forward_plus_rto(dash):
    k = dash["kpis"]
    assert round(k["total_shipping"], 2) == round(k["forward_shipping"] + k["rto_charge"], 2)


def test_finance_and_dashboard_match(finance, dash):
    fsh = finance["shipping"]
    k = dash["kpis"]
    assert round(fsh["forward"]["amount"], 2) == round(k["forward_shipping"], 2)
    assert round(fsh["rto"]["amount"], 2) == round(k["rto_charge"], 2)
    assert round(fsh["total"], 2) == round(k["total_shipping"], 2)
    # reconciliation blocks match
    a = finance["shipping_reconciliation"]
    b = dash["shipping_reconciliation"]
    for k2 in ("total_shipping_cost", "forward_shipping_cost",
               "rto_shipping_cost", "shipments_included",
               "cod_charges_excluded", "rto_shipments_included"):
        assert a[k2] == b[k2], f"{k2}: {a[k2]} != {b[k2]}"


def test_cod_not_in_total(finance, dash):
    fsh = finance["shipping"]
    cod = finance["shipping_reconciliation"]["cod_charges_excluded"]
    assert cod is not None and cod > 0
    # cod separate, total is forward+rto only
    assert round(fsh["total"], 2) == round(fsh["forward"]["amount"] + fsh["rto"]["amount"], 2)
    # dashboard shipment_cost separation
    sc = dash.get("shipment_cost") or {}
    if sc:
        assert round(sc["total_actual_shipment_cost"], 2) == round(dash["kpis"]["total_shipping"], 2)
        # with_cod should be strictly larger than without
        if sc.get("total_shipment_cost_with_cod") is not None:
            assert sc["total_shipment_cost_with_cod"] >= sc["total_actual_shipment_cost"]


def test_rto_definition(dash, finance):
    # kpis.rto_charge = return-leg only
    assert dash["kpis"]["rto_charge"] == finance["shipping"]["rto"]["amount"]
    rto_block = dash.get("rto") or {}
    if rto_block:
        assert round(rto_block["total_rto_cost"], 2) == round(dash["kpis"]["rto_charge"], 2)
        # round-trip is a separate analytics field, must be >= rto return leg
        rt = rto_block.get("round_trip_cost")
        if rt is not None:
            assert rt >= rto_block["total_rto_cost"]


def test_expected_ranges(finance):
    # Expected approx values from live store — allow drift
    fw = finance["shipping"]["forward"]["amount"]
    rt = finance["shipping"]["rto"]["amount"]
    tot = finance["shipping"]["total"]
    # OLD divergent numbers must be gone
    assert not (44000 < fw < 48000), f"forward looks like old buggy 46381: {fw}"
    assert not (2000 < rt < 3500), f"rto looks like old buggy 2674: {rt}"
    # Should be in a plausibly larger range
    assert 80000 <= fw <= 200000, f"forward out of range: {fw}"
    assert 8000 <= rt <= 40000, f"rto out of range: {rt}"
    assert 90000 <= tot <= 220000
    print(f"forward={fw} rto={rt} total={tot}")


def test_profitability_uses_shared_shipping(finance):
    p = finance["profitability"]
    assert p["forward_shipping"] == finance["shipping"]["forward"]["amount"]
    assert p["rto_shipping"] == finance["shipping"]["rto"]["amount"]
    assert isinstance(p.get("net_sales"), (int, float))
    assert isinstance(p.get("contribution_profit"), (int, float))
    assert isinstance(p.get("net_profit"), (int, float))


def test_waterfall_order(finance):
    wf = finance.get("waterfall") or finance["profitability"].get("waterfall")
    labels = [step.get("label") for step in wf]
    expected = ["Net Sales", "COGS", "Forward Shipping", "RTO Shipping",
                "Advertising", "Payment Gateway", "Contribution",
                "Other Operating Expenses", "Net Profit"]
    # loose match: each expected keyword appears in order
    idx = 0
    for lbl in labels:
        if idx < len(expected) and expected[idx].split()[0].lower() in (lbl or "").lower():
            idx += 1
    assert idx >= 7, f"waterfall order off: labels={labels}"


def test_date_basis_does_not_affect_shipping(sess):
    r1 = sess.get(f"{BASE}/api/finance/report",
                  params={"start": START, "end": END, "date_basis": "order_date"}, timeout=60).json()
    r2 = sess.get(f"{BASE}/api/finance/report",
                  params={"start": START, "end": END, "date_basis": "delivery_date"}, timeout=60).json()
    assert r1["shipping"]["forward"]["amount"] == r2["shipping"]["forward"]["amount"]
    assert r1["shipping"]["rto"]["amount"] == r2["shipping"]["rto"]["amount"]
    assert r1["shipping"]["total"] == r2["shipping"]["total"]


def test_empty_range_shipping_incomplete(sess):
    r = sess.get(f"{BASE}/api/finance/report",
                 params={"start": "2019-01-01", "end": "2019-01-02"}, timeout=60).json()
    sh = r["shipping"]
    # available=false OR amounts null
    assert (sh.get("available") is False) or (sh["forward"]["amount"] in (None, 0) and sh["total"] in (None, 0))
    warns = r.get("warnings", [])
    types = [w.get("type") for w in warns]
    assert any("shipping" in (t or "") for t in types), f"warnings: {warns}"


def test_shopify_net_sales_still_live(finance):
    assert finance.get("net_sales_method") in ("live_shopify_api", "shopify_live", "shopify")
    ns = finance["profitability"]["net_sales"]
    assert isinstance(ns, (int, float)) and ns > 0


def test_no_500s_and_recharges_excluded_from_other_expenses(finance):
    other = finance.get("other_expenses") or {}
    excl = other.get("excluded_cash_movements") or finance.get("excluded_cash_movements") or []
    # Should mention shiprocket_recharge etc
    joined = str(excl).lower()
    assert "shiprocket_recharge" in joined or "recharge" in joined, f"excluded not found: {excl}"
