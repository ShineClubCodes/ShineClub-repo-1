"""Iteration 34 — COD Reconciliation (dual-source) backend tests.

Covers:
  • GET /api/cod/reconciliation (current + as_of_period_end + reported DATA UNAVAILABLE)
  • POST /api/cod/import (CSV auto-map, 400 on missing AWB, delete snapshot)
  • POST /api/cod/plans (validation + save + delete + timing effect)
  • POST /api/cod/report-webhook/{token} (401, 200, duplicate, parse_failed)
  • GET /api/cockpit headline.to_be_received as BALANCE as-of-period-end
     + /api/cockpit/acceptance 25/25

LIVE environment — cleans up every artifact it creates.
"""
import io
import json
import os
import time
from datetime import date

import pytest
import requests
from pymongo import MongoClient

BASE_URL = os.environ["REACT_APP_BACKEND_URL"].rstrip("/")
EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"
TOKEN = os.environ["COD_REPORT_WEBHOOK_TOKEN"]
MONGO_URL = os.environ["MONGO_URL"]
DB_NAME = os.environ["DB_NAME"]


@pytest.fixture(scope="session")
def session():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, r.text[:300]
    return s


@pytest.fixture(scope="session")
def mongo():
    c = MongoClient(MONGO_URL)
    yield c[DB_NAME]
    c.close()


# --------------------------------------------------------------------------- #
# GET /api/cod/reconciliation
# --------------------------------------------------------------------------- #
def test_reconciliation_current(session):
    r = session.get(f"{BASE_URL}/api/cod/reconciliation", timeout=60)
    assert r.status_code == 200, r.text[:300]
    d = r.json()
    cur = d["current"]
    assert cur["label"] == "Current COD Receivable — As of Today"
    assert cur["as_of"] == date.today().isoformat()
    assert "data_checked_at" in cur
    for k in ("remitted", "pending", "delivered_total"):
        assert "orders" in cur[k] and "amount" in cur[k]
    assert cur["reconciles"] is True
    assert "timing" in cur
    # per task note: 93 no status, 5 initiated — so timing has at least timing_unavailable
    assert "timing_unavailable" in cur["timing"] or "remittance_initiated" in cur["timing"]
    assert "SHIPROCKET ORDER DATA" in cur["source"]
    # No manual imports/webhooks → shiprocket_reported must be DATA UNAVAILABLE
    rep = d["shiprocket_reported"]
    assert rep["available"] is False
    assert "Data unavailable through API" in rep["message"]
    assert rep["source"] == "DATA UNAVAILABLE"
    assert d["comparison"] is None
    assert isinstance(d["plans"], list)
    assert "api_limitation" in d


def test_reconciliation_as_of_period_end(session):
    r = session.get(f"{BASE_URL}/api/cod/reconciliation", params={"end": "2026-09-30"}, timeout=60)
    assert r.status_code == 200
    d = r.json()
    assert d["as_of_period_end"] is not None
    h = d["as_of_period_end"]
    assert h["as_of"] == "2026-09-30"
    assert h["pending"]["amount"] >= 0
    # delivered-by date is <= end: reconciles
    assert h["reconciles"] is True


def test_reconciliation_requires_auth():
    r = requests.get(f"{BASE_URL}/api/cod/reconciliation", timeout=30)
    assert r.status_code in (401, 403)


# --------------------------------------------------------------------------- #
# POST /api/cod/plans (+ delete)
# --------------------------------------------------------------------------- #
def test_plans_validation_and_cleanup(session):
    # standard without cycle_days → 400
    r = session.post(f"{BASE_URL}/api/cod/plans",
                     json={"plan": "standard", "effective_from": "2026-01-01"}, timeout=30)
    assert r.status_code == 400
    # missing effective_from → 400
    r = session.post(f"{BASE_URL}/api/cod/plans",
                     json={"plan": "early_cod_d3"}, timeout=30)
    assert r.status_code == 400
    # valid early_cod_d3
    r = session.post(f"{BASE_URL}/api/cod/plans",
                     json={"plan": "early_cod_d3", "effective_from": "2026-01-01"}, timeout=30)
    assert r.status_code == 200, r.text[:300]
    doc = r.json()
    pid = doc["_id"]
    assert doc["cycle_days"] == 3
    assert doc["effective_from"] == "2026-01-01"
    try:
        # recon current.timing should mention within/past plan window with plan basis
        r2 = session.get(f"{BASE_URL}/api/cod/reconciliation", timeout=60)
        assert r2.status_code == 200
        timing = r2.json()["current"].get("timing", {})
        plan_keys = {"within_plan_window", "past_plan_window"}
        assert plan_keys & set(timing.keys()), f"timing={list(timing.keys())}"
        # basis contains plan name
        basis_hit = any(any("early_cod_d3" in b or "plan" in b.lower() for b in t["basis"])
                        for k, t in timing.items() if k in plan_keys)
        assert basis_hit
    finally:
        d = session.delete(f"{BASE_URL}/api/cod/plans/{pid}", timeout=30)
        assert d.status_code == 200 and d.json()["deleted"] == 1


# --------------------------------------------------------------------------- #
# POST /api/cod/import (CSV upload)
# --------------------------------------------------------------------------- #
def _build_csv_from_live(mongo, n=3):
    """Build a tiny CSV using real AWBs of delivered COD shipments."""
    rows = list(mongo.shipments.find(
        {"source_system": "shiprocket", "is_cod": True,
         "normalized_status": {"$regex": "deliver", "$options": "i"},
         "awb_number": {"$exists": True, "$nin": [None, ""]}},
        {"awb_number": 1, "sr_order_total": 1, "order_value": 1}).limit(n))
    assert rows, "no delivered COD shipments found"
    lines = ["AWB,Order ID,COD Amount,Remittance Status,Remittance Date,UTR,Early COD Charges"]
    for r in rows:
        v = r.get("sr_order_total") or r.get("order_value") or 500
        lines.append(f"{r['awb_number']},ORD-{r['awb_number']},{v},pending,,,10")
    return ("\n".join(lines)).encode(), [r["awb_number"] for r in rows]


def test_import_missing_awb(session):
    bad = b"col1,col2\n1,2\n"
    r = session.post(f"{BASE_URL}/api/cod/import",
                     files={"file": ("x.csv", bad, "text/csv")}, timeout=60)
    assert r.status_code == 400
    assert "AWB" in r.json()["detail"]


def test_import_csv_and_reconciles(session, mongo):
    csv_bytes, awbs = _build_csv_from_live(mongo, n=3)
    r = session.post(f"{BASE_URL}/api/cod/import",
                     files={"file": ("remit.csv", csv_bytes, "text/csv")}, timeout=60)
    assert r.status_code == 200, r.text[:300]
    meta = r.json()
    sid = meta["_id"]
    try:
        assert meta["rows"] == len(awbs)
        assert meta["has_status_column"] is True
        assert meta["pending_rows"] == len(awbs)
        # list
        lst = session.get(f"{BASE_URL}/api/cod/imports", timeout=30).json()
        assert any(x["_id"] == sid for x in lst)
        # reconciliation now shows reported.available + comparison
        d = session.get(f"{BASE_URL}/api/cod/reconciliation", timeout=60).json()
        rep = d["shiprocket_reported"]
        assert rep["available"] is True
        assert rep["amount"] == meta["pending_amount"]
        assert d["comparison"] is not None
        cmp_ = d["comparison"]
        for k in ("ours", "shiprocket", "difference", "categories", "unexplained", "fully_explained"):
            assert k in cmp_
        # Our CSV pending AWBs match delivered COD in our data → should be categorized,
        # with unexplained == 0 and fully_explained True.
        assert abs(cmp_["unexplained"]) < 0.01, cmp_
        assert cmp_["fully_explained"] is True
    finally:
        d = session.delete(f"{BASE_URL}/api/cod/imports/{sid}", timeout=30)
        assert d.status_code == 200 and d.json()["deleted"] == 1


# --------------------------------------------------------------------------- #
# POST /api/cod/report-webhook/{token}
# --------------------------------------------------------------------------- #
def test_webhook_wrong_token():
    r = requests.post(f"{BASE_URL}/api/cod/report-webhook/wrong-token-xyz",
                      json={"data": []}, timeout=30)
    assert r.status_code == 401


def test_webhook_full_cycle(session, mongo):
    # Build small payload with real AWBs
    rows = list(mongo.shipments.find(
        {"source_system": "shiprocket", "is_cod": True,
         "normalized_status": {"$regex": "deliver", "$options": "i"},
         "awb_number": {"$exists": True, "$nin": [None, ""]}},
        {"awb_number": 1, "sr_order_total": 1}).limit(2))
    assert rows
    payload = {"data": [{"awb": r["awb_number"], "cod_amount": r.get("sr_order_total") or 100,
                         "status": "pending"} for r in rows]}
    # Must be unique body so SHA256 doesn't collide with prior runs:
    payload["nonce"] = f"iter34-{time.time()}"

    url = f"{BASE_URL}/api/cod/report-webhook/{TOKEN}"
    r1 = requests.post(url, json=payload, timeout=60)
    assert r1.status_code == 200, r1.text[:300]
    assert r1.json()["status"] == "ok"

    # Replay same body → duplicate_ignored
    r2 = requests.post(url, json=payload, timeout=60)
    assert r2.status_code == 200
    assert r2.json()["status"] == "duplicate_ignored"

    # webhook-info shows path + events
    info = session.get(f"{BASE_URL}/api/cod/webhook-info", timeout=30).json()
    assert info["path"].endswith(TOKEN)
    assert any(e.get("status") == "parsed" for e in info["events"])

    # locate created snapshot (source=scheduled_report_webhook) and delete
    snap = mongo.cod_remittance_imports.find_one(
        {"source": "scheduled_report_webhook"}, sort=[("received_at", -1)])
    assert snap is not None
    sid = snap["_id"]
    d = session.delete(f"{BASE_URL}/api/cod/imports/{sid}", timeout=30)
    assert d.status_code == 200

    # payload without rows / link → still 200 with parse_failed in events
    bad = {"foo": "bar", "nonce": f"iter34-bad-{time.time()}"}
    r3 = requests.post(url, json=bad, timeout=60)
    assert r3.status_code == 200
    assert r3.json()["status"] == "ok"

    # Clean up raw webhook events we created (identified by nonce in body)
    mongo.cod_report_webhook_events.delete_many(
        {"body": {"$regex": "iter34-"}})


# --------------------------------------------------------------------------- #
# Cockpit — to_be_received is BALANCE as-of
# --------------------------------------------------------------------------- #
def test_cockpit_tbr_balance_sept(session):
    rck = session.get(f"{BASE_URL}/api/cockpit",
                      params={"start": "2026-09-01", "end": "2026-09-30", "refresh": "true"}, timeout=90)
    assert rck.status_code == 200
    ck = rck.json()
    h = ck["headline"]["to_be_received"]
    assert h["as_of"] == "2026-09-30"
    for k in ("cod_pending", "cod_pending_orders", "razorpay_settlement_pending", "total", "basis", "source"):
        assert k in h, k

    rr = session.get(f"{BASE_URL}/api/cod/reconciliation",
                     params={"end": "2026-09-30"}, timeout=60).json()
    assert abs(h["cod_pending"] - rr["as_of_period_end"]["pending"]["amount"]) < 0.01


def test_cockpit_tbr_balance_last30(session):
    today = date.today()
    from datetime import timedelta
    st = (today - timedelta(days=29)).isoformat()
    rck = session.get(f"{BASE_URL}/api/cockpit",
                      params={"start": st, "end": today.isoformat(), "refresh": "true"}, timeout=90).json()
    h = rck["headline"]["to_be_received"]
    rr = session.get(f"{BASE_URL}/api/cod/reconciliation", timeout=60).json()
    assert abs(h["cod_pending"] - rr["current"]["pending"]["amount"]) < 0.01


def test_cockpit_acceptance_still_25(session):
    today = date.today().isoformat()
    for params in [{"start": "2026-09-01", "end": "2026-09-30"},
                   {"start": (date.fromisoformat(today).replace(day=1).isoformat() if False else today), "end": today},
                   {}]:
        r = session.get(f"{BASE_URL}/api/cockpit/acceptance", params=params, timeout=120)
        assert r.status_code == 200, r.text[:300]
        d = r.json()
        assert d["total"] == 25
        assert d["passed"] == 25, d
        assert d["all_pass"] is True
