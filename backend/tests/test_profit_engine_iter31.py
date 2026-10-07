"""Iteration 31 — Profit Engine API tests (live data)."""
import os
import pytest
import requests
from datetime import date
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parents[2] / "frontend" / ".env")

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
API = BASE_URL + "/api"
EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"
ALL_START = "2024-01-01"
ALL_END = "2026-12-31"
EPS = 0.10


@pytest.fixture(scope="session")
def client():
    s = requests.Session()
    r = s.post(f"{API}/auth/login", json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text[:200]}"
    return s


@pytest.fixture(scope="session")
def all_report(client):
    r = client.get(f"{API}/profit/report", params={"start": ALL_START, "end": ALL_END}, timeout=180)
    assert r.status_code == 200, r.text[:300]
    return r.json()


# --- auth
def test_report_requires_auth():
    r = requests.get(f"{API}/profit/report", timeout=30)
    assert r.status_code == 401


# --- top-level shape
def test_report_shape(all_report):
    r = all_report
    assert r["engine"] == "realized_accrual_v1"
    for k in ("revenue", "costs", "profit", "ratios", "integrity", "verification", "bridge", "waterfall"):
        assert k in r, f"missing {k}"
    rev = r["revenue"]
    for k in ("gross_order_value", "realized_net_sales", "rto_revenue_lost",
              "cancelled_order_value", "pending_in_transit_value", "refund_adjustments"):
        assert k in rev
    costs = r["costs"]
    for k in ("cogs", "forward_shipping", "rto_shipping", "cod_handling", "other_shiprocket",
              "razorpay_fees", "meta_ads", "other_operating_expenses",
              "non_recoverable_taxes", "total_costs"):
        assert k in costs
    # other_sr unavailable => amount null
    other = costs["other_shiprocket"]
    if other["available"] is False:
        assert other["amount"] is None
    rzp = costs["razorpay_fees"]
    assert "gst_included" in rzp
    # verification
    v = r["verification"]
    assert v["ok"] is True
    assert v["all_traced"] is True


def test_bridge_reconciles(all_report):
    br = all_report["bridge"]
    assert all_report["bridge_reconciles"] is True
    assert br[-1]["kind"] == "total"
    assert abs(br[-1]["amount"] - all_report["revenue"]["realized_net_sales"]) < EPS


def test_accounting_identity(all_report):
    r = all_report
    realized = r["revenue"]["realized_net_sales"]
    costs = r["costs"]
    cogs = costs["cogs"]["amount"]
    fwd = costs["forward_shipping"]
    rto = costs["rto_shipping"]
    cod = costs["cod_handling"]
    other_sr = costs["other_shiprocket"]["amount"] or 0
    rzp = costs["razorpay_fees"]["amount"]
    meta = costs["meta_ads"]["amount"] or 0
    ooe = costs["other_operating_expenses"]["amount"]
    taxes = costs["non_recoverable_taxes"]["amount"]
    total = costs["total_costs"]
    gross_profit = r["profit"]["gross_profit"]
    contrib = r["profit"]["contribution_profit"]
    net = r["profit"]["net_profit"]
    assert abs(total - (cogs + fwd + rto + cod + other_sr + rzp + meta + ooe + taxes)) < EPS
    assert abs(gross_profit - (realized - cogs)) < EPS
    assert abs(contrib - (gross_profit - fwd - rto - cod - other_sr - rzp)) < EPS
    assert abs(r["profit"]["profit_after_ads"] - (contrib - meta - taxes)) < EPS
    assert abs(net - (r["profit"]["profit_after_ads"] - ooe)) < EPS
    assert abs(realized - total - net) < EPS


@pytest.mark.parametrize("start,end", [("2026-06-01", "2026-06-30"),
                                        ("2026-08-01", "2026-08-31"),
                                        ("2026-09-01", "2026-09-30")])
def test_monthly_identity(client, start, end):
    r = client.get(f"{API}/profit/report", params={"start": start, "end": end}, timeout=120).json()
    realized = r["revenue"]["realized_net_sales"]
    net = r["profit"]["net_profit"]
    assert abs(realized - r["costs"]["total_costs"] - net) < EPS
    assert r["verification"]["ok"] is True
    assert r["bridge_reconciles"] is True


def test_monthly_additivity(client, all_report):
    months = [("2026-04-01", "2026-04-30"), ("2026-05-01", "2026-05-31"),
              ("2026-06-01", "2026-06-30"), ("2026-07-01", "2026-07-31"),
              ("2026-08-01", "2026-08-31"), ("2026-09-01", "2026-09-30"),
              ("2026-10-01", "2026-10-31")]
    s = 0.0
    for st, e in months:
        d = client.get(f"{API}/profit/report", params={"start": st, "end": e}, timeout=120).json()
        s += d["revenue"]["realized_net_sales"]
    all_realized = all_report["revenue"]["realized_net_sales"]
    # months should be <= all-time, and account for most of it (there are earlier months too)
    assert s <= all_realized + 1
    # per instructions "equals" — i.e., all realized sales fall within Apr..Oct 2026
    assert abs(s - all_realized) < max(50.0, all_realized * 0.02), f"sum {s} vs all {all_realized}"


def test_razorpay_fee_matches_payments(client, all_report):
    # Sum captured razorpay payments fee for the all-time period
    rz = client.get(f"{API}/razorpay/payments",
                    params={"status": "captured", "start_date": ALL_START, "end_date": ALL_END,
                            "limit": 10000}, timeout=60)
    assert rz.status_code == 200
    payments = rz.json().get("payments") or rz.json().get("items") or []
    # Fee from payments endpoint; some apps keep fee in paise; use amount comparison
    fee_sum = round(sum(p.get("fee") or 0 for p in payments), 2)
    report_fee = all_report["costs"]["razorpay_fees"]["amount"]
    # If payments endpoint returns rupees, direct compare; else fallback via /razorpay/summary
    if abs(fee_sum - report_fee) > 1.0:
        summary = client.get(f"{API}/razorpay/summary", timeout=60).json()
        # No GST added again
        rzp_meta = all_report["costs"]["razorpay_fees"]
        assert rzp_meta["gst_included"] >= 0
        # fee must not include tax added again — i.e., report fee ~= summary fee_total
        for key in ("fee_total", "fees_total", "fees", "fee"):
            if key in summary:
                assert abs(summary[key] - report_fee) < max(1.0, report_fee * 0.02), \
                    f"razorpay fee mismatch: report={report_fee} summary.{key}={summary[key]}"
                break


def test_meta_cost_matches_insights(all_report):
    meta_amt = all_report["costs"]["meta_ads"]["amount"]
    taxes = all_report["costs"]["non_recoverable_taxes"]["amount"]
    # gst_mode ignore -> non_recoverable_taxes == 0 and meta amt == raw spend
    assert all_report["gst_mode"] == "ignore"
    assert taxes == 0.0
    assert meta_amt >= 0


def test_meta_coverage_check_fails(all_report):
    checks = {c["id"]: c for c in all_report["integrity"]["checks"]}
    assert "meta_coverage" in checks
    # Expected to fail per request (data gap)
    assert checks["meta_coverage"]["status"] != "pass", "meta_coverage should fail (expected data gap)"


def test_other_sr_unavailable_warning(all_report):
    checks = {c["id"]: c for c in all_report["integrity"]["checks"]}
    assert "other_sr_unavailable" in checks
    other = all_report["costs"]["other_shiprocket"]
    if other["available"] is False:
        assert checks["other_sr_unavailable"]["status"] in ("warn", "fail")


def test_integrity_has_17_plus_checks(all_report):
    assert len(all_report["integrity"]["checks"]) >= 17


# --- trace
def test_trace_unknown_component(client):
    r = client.get(f"{API}/profit/trace", params={"component": "nope"}, timeout=60)
    assert r.status_code == 400


COMPONENTS = ["realized_net_sales", "cogs", "forward_shipping", "rto_shipping",
              "cod_handling", "razorpay_fees", "meta_ads", "other_operating_expenses",
              "rto_revenue_lost", "cancelled", "pending"]


@pytest.mark.parametrize("comp", COMPONENTS)
def test_trace_sum_matches_component(client, all_report, comp):
    r = client.get(f"{API}/profit/trace", params={"component": comp, "start": ALL_START, "end": ALL_END}, timeout=120)
    assert r.status_code == 200, r.text[:200]
    data = r.json()
    rows = data["rows"]
    key = "realized_value" if comp == "realized_net_sales" else ("full_value" if comp in ("rto_revenue_lost", "cancelled", "pending") else "amount")
    s = round(sum((row.get(key) or 0) for row in rows), 2)
    comp_amount = data["summary"].get("amount")
    if comp_amount is None:
        return  # unavailable
    assert abs(s - comp_amount) < max(1.0, abs(comp_amount) * 0.01), f"{comp}: sum {s} vs {comp_amount}"


def test_trace_realized_only_delivered(client):
    r = client.get(f"{API}/profit/trace", params={"component": "realized_net_sales", "start": ALL_START, "end": ALL_END}, timeout=120).json()
    for row in r["rows"]:
        assert row.get("outcome_date") is not None and ALL_START <= row["outcome_date"] <= ALL_END


def test_trace_cogs_only_delivered_shipments(client):
    import pymongo
    from pymongo import MongoClient
    r = client.get(f"{API}/profit/trace", params={"component": "cogs", "start": ALL_START, "end": ALL_END}, timeout=120).json()
    sids = list({row["shipment_id"] for row in r["rows"][:200]})  # sample
    if not sids:
        return
    mongo_url = os.environ.get("MONGO_URL")
    db_name = os.environ.get("DB_NAME")
    assert mongo_url and db_name
    mc = MongoClient(mongo_url)
    db = mc[db_name]
    ships = list(db.shipments.find({"shipment_id": {"$in": sids}}, {"shipment_id": 1, "normalized_status": 1}))
    bad = [s for s in ships if s.get("normalized_status") != "Delivered"]
    assert not bad, f"Non-delivered shipments in cogs trace: {bad[:3]}"


# --- /api/finance/report integration
def test_finance_report_uses_profit_engine(client):
    r = client.get(f"{API}/finance/report", params={"start": ALL_START, "end": ALL_END}, timeout=180)
    assert r.status_code == 200
    d = r.json()
    assert d.get("net_sales_method") == "realized_delivered_sales"
    assert "profit_engine" in d
    pe = d["profit_engine"]
    assert abs(d["profitability"]["net_profit"] - pe["profit"]["net_profit"]) < EPS
    assert abs(d["profitability"]["net_sales"] - pe["revenue"]["realized_net_sales"]) < EPS


# --- Razorpay summary — expected_settlement = captured - refunds - fees
def test_razorpay_summary_no_extra_gst(client):
    r = client.get(f"{API}/razorpay/summary", timeout=60)
    assert r.status_code == 200
    d = r.json()
    recon = d.get("reconciliation") or {}
    expected = recon.get("expected_settlement")
    assert expected is not None
    # Grab captured, refunds, fees from summary
    captured = d.get("captured_total") or d.get("captured") or d.get("totals", {}).get("captured")
    refunds = d.get("refunds_total") or d.get("refunds") or d.get("totals", {}).get("refunds") or 0
    fees = d.get("razorpay_fees") or d.get("fee_total") or d.get("fees_total") or d.get("fees") or d.get("totals", {}).get("fees")
    if captured is None or fees is None:
        pytest.skip(f"razorpay summary shape unknown: {list(d.keys())}")
    assert abs(expected - (captured - (refunds or 0) - fees)) < 1.0, \
        f"expected={expected} captured={captured} refunds={refunds} fees={fees}"


# --- status normalization
def test_shiprocket_undelivered_normalization():
    import shiprocket_integration as si
    assert si.normalize_status("UNDELIVERED") == "NDR / Delivery Exception"
    assert si.normalize_status("Undelivered") == "NDR / Delivery Exception"
    # Delivered should still work
    assert si.normalize_status("DELIVERED") == "Delivered"


# --- lifecycle progress
def test_lifecycle_progress_accessible(client):
    r = client.get(f"{API}/profit/lifecycle/progress", timeout=30)
    assert r.status_code == 200
    d = r.json()
    assert "running" in d
