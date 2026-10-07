"""Iteration 30 — Razorpay integration + Money & Cash integration tests.

Covers:
- /api/razorpay/status, /connect, /summary, /payments, /sync idempotency, /webhook security
- Money & Cash integration (data.razorpay, where-is-my-money razorpay_settled/pending,
  data_completeness.payment_gateway, headline.receivable_remittance_pending)
- Pipeline invariant (8 stages, sum == orders_classified; Razorpay NOT in pipeline)
- Profit parity /finance/report == headline.net_profit (no double count)
- Money events include customer_payment_captured / razorpay_fee / razorpay_fee_tax
  and cash_in with source razorpay_settlement; rebuild idempotency
- Regression (/dashboard, /recon/population/summary, /meta/dashboard, /shiprocket/status)
"""
import os
import time
import pytest
import requests
from pathlib import Path

# Resolve backend URL
_env_url = os.environ.get("REACT_APP_BACKEND_URL")
if not _env_url:
    envf = Path("/app/frontend/.env")
    if envf.exists():
        for ln in envf.read_text().splitlines():
            if ln.startswith("REACT_APP_BACKEND_URL="):
                _env_url = ln.split("=", 1)[1].strip()
                break
BASE_URL = (_env_url or "").rstrip("/")
assert BASE_URL, "REACT_APP_BACKEND_URL not configured"
API = f"{BASE_URL}/api"

EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"


@pytest.fixture(scope="session")
def client():
    s = requests.Session()
    r = s.post(f"{API}/auth/login", json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, f"login failed {r.status_code} {r.text[:200]}"
    return s


# ---------- Razorpay endpoints ----------
class TestRazorpayStatus:
    def test_connect(self, client):
        r = client.post(f"{API}/razorpay/connect", timeout=30)
        assert r.status_code == 200, r.text[:300]
        j = r.json()
        assert j["status"] == "connected"
        assert j["mode"] == "live"

    def test_status(self, client):
        r = client.get(f"{API}/razorpay/status", timeout=30)
        assert r.status_code == 200
        j = r.json()
        assert j["status"] == "connected"
        assert j["keys_present"] is True
        assert j["webhook_secret_set"] is False
        c = j["counts"]
        assert c["payments"] > 0 and c["settlements"] > 0 and c["recon"] > 0
        for k in ("payments", "settlements", "refunds", "recon"):
            assert k in c

    def test_summary_structure(self, client):
        r = client.get(f"{API}/razorpay/summary",
                       params={"start": "2024-01-01", "end": "2026-12-31"}, timeout=30)
        assert r.status_code == 200
        j = r.json()
        for k in ("captured_total", "settled_total", "settlement_pending_total",
                 "razorpay_fees", "razorpay_fee_tax", "matched_payments",
                 "unmatched_payments", "payments_count", "reconciliation"):
            assert k in j, f"missing {k}"
        # settled + pending ≈ captured (within ₹5)
        assert abs((j["settled_total"] + j["settlement_pending_total"]) - j["captured_total"]) < 5.0
        # matched + unmatched = payments_count
        assert j["matched_payments"] + j["unmatched_payments"] == j["payments_count"]
        # reconciliation subkeys
        rec = j["reconciliation"]
        assert "expected_settlement" in rec and "actual_settled_net" in rec
        # live-drift sanity: captured roughly 299k (allow very wide range)
        assert 200000 < j["captured_total"] < 500000

    def test_payments_list_no_pii(self, client):
        r = client.get(f"{API}/razorpay/payments",
                       params={"status": "captured", "start": "2024-01-01", "end": "2026-12-31"},
                       timeout=30)
        assert r.status_code == 200
        j = r.json()
        assert isinstance(j.get("payments"), list)
        assert len(j["payments"]) > 0
        for p in j["payments"][:20]:
            assert "amount" in p and "status" in p and "method" in p and "created_date" in p
            # rupees not paise: typical captured range << 10,000,000 (paise would be *100)
            assert p["amount"] < 10_000_000
            # no PII fields
            for banned in ("email", "contact", "customer_email", "customer_contact"):
                assert banned not in p, f"PII field leaked: {banned}"


class TestSyncIdempotency:
    def test_incremental_sync_idempotent(self, client):
        before = client.get(f"{API}/razorpay/status", timeout=30).json()["counts"]
        r = client.post(f"{API}/razorpay/sync", params={"incremental": "true"}, timeout=30)
        assert r.status_code == 200
        # poll progress
        deadline = time.time() + 180
        while time.time() < deadline:
            p = client.get(f"{API}/razorpay/sync/progress", timeout=30).json()
            if p.get("finished") and not p.get("running"):
                break
            time.sleep(3)
        else:
            pytest.fail("razorpay incremental sync did not finish in 180s")
        after = client.get(f"{API}/razorpay/status", timeout=30).json()["counts"]
        for k in ("payments", "settlements", "recon"):
            assert after[k] == before[k], f"{k} not idempotent: before={before[k]} after={after[k]}"


class TestWebhookSecurity:
    def test_webhook_503_without_secret(self, client):
        # no secret configured → must 503 (not 500 / not processed)
        r = requests.post(f"{API}/razorpay/webhook", data=b"{}",
                          headers={"X-Razorpay-Signature": "deadbeef",
                                   "Content-Type": "application/json"}, timeout=15)
        assert r.status_code == 503, f"expected 503, got {r.status_code}: {r.text[:200]}"


# ---------- Money & Cash integration ----------
class TestMoneyIntegration:
    def test_money_summary_has_razorpay(self, client):
        r = client.get(f"{API}/money/summary",
                       params={"start": "2024-01-01", "end": "2026-12-31"}, timeout=60)
        assert r.status_code == 200
        j = r.json()
        data = j.get("data") or j
        assert "razorpay" in data, f"data.razorpay missing. keys={list(data.keys())[:30]}"
        assert data["razorpay"].get("connected") is True
        # where_is_my_money
        wm = data.get("where_is_my_money") or j.get("where_is_my_money") or {}
        assert "razorpay_settled" in wm and "razorpay_settlement_pending" in wm
        assert wm["razorpay_settled"].get("confidence") == "SETTLED"
        assert wm["razorpay_settlement_pending"].get("confidence") == "EXPECTED"
        assert wm["razorpay_settled"]["amount"] > 100000  # sanity
        # data_completeness
        dc = data.get("data_completeness") or j.get("data_completeness") or {}
        pg = dc.get("payment_gateway") or ""
        assert str(pg).upper().startswith("CONNECTED"), f"payment_gateway={pg}"
        # headline.receivable_remittance_pending includes razorpay captured — just check present & >0
        headline = data.get("headline") or j.get("headline") or {}
        rrp = headline.get("receivable_remittance_pending")
        amt = rrp.get("amount") if isinstance(rrp, dict) else rrp
        assert amt and amt > 0

    def test_pipeline_invariant_8_stages(self, client):
        r = client.get(f"{API}/money/summary",
                       params={"start": "2024-01-01", "end": "2026-12-31"}, timeout=60)
        j = r.json()
        data = j.get("data") or j
        pipeline = data.get("order_pipeline") or j.get("order_pipeline")
        assert pipeline is not None
        # pipeline is list of stage dicts
        if isinstance(pipeline, dict):
            stages = pipeline.get("stages") or []
        else:
            stages = pipeline
        assert len(stages) == 8, f"expected 8 stages, got {len(stages)}: {[s.get('key') or s.get('state') for s in stages]}"
        totals = data.get("totals") or j.get("totals") or {}
        classified = totals.get("orders_classified")
        assert classified is not None
        total_in_pipeline = sum((s.get("orders") or s.get("count") or 0) for s in stages)
        assert total_in_pipeline == classified, f"pipeline sum {total_in_pipeline} != classified {classified}"
        # Razorpay states must NOT appear in pipeline
        keys = [str(s.get("key") or s.get("state") or "").upper() for s in stages]
        for k in keys:
            assert "RAZORPAY" not in k, f"Razorpay leaked into pipeline stage: {k}"

    def test_profit_parity_no_double_count(self, client):
        r1 = client.get(f"{API}/money/summary",
                        params={"start": "2024-01-01", "end": "2026-12-31"}, timeout=60).json()
        data = r1.get("data") or r1
        headline = data.get("headline") or r1.get("headline") or {}
        np_h = headline.get("net_profit")
        np_h_amt = np_h.get("amount") if isinstance(np_h, dict) else np_h
        r2 = client.get(f"{API}/finance/report",
                        params={"start": "2024-01-01", "end": "2026-12-31"}, timeout=60).json()
        np_f = (r2.get("profitability") or {}).get("net_profit") or r2.get("net_profit")
        assert np_h_amt is not None and np_f is not None
        assert abs(float(np_h_amt) - float(np_f)) < 1.0, f"net_profit mismatch headline={np_h_amt} finance={np_f}"


class TestMoneyEvents:
    def test_rebuild_and_event_types(self, client):
        r = client.post(f"{API}/money/rebuild", timeout=120)
        assert r.status_code == 200
        j1 = r.json()
        fin1 = j1.get("financial_events_total") or j1.get("financial_total")
        cash1 = j1.get("cash_events_total") or j1.get("cash_total")
        # rebuild twice → identical totals
        r2 = client.post(f"{API}/money/rebuild", timeout=120)
        assert r2.status_code == 200
        j2 = r2.json()
        fin2 = j2.get("financial_events_total") or j2.get("financial_total")
        cash2 = j2.get("cash_events_total") or j2.get("cash_total")
        assert fin1 == fin2, f"financial events not idempotent {fin1} -> {fin2}"
        assert cash1 == cash2, f"cash events not idempotent {cash1} -> {cash2}"

        # financial events include razorpay types
        rf = client.get(f"{API}/money/events",
                        params={"kind": "financial", "limit": 5000}, timeout=60)
        assert rf.status_code == 200
        fj = rf.json()
        events = fj.get("events") or fj.get("items") or fj
        if isinstance(events, dict):
            events = events.get("events") or []
        types = {e.get("event_type") for e in events}
        for req in ("customer_payment_captured", "razorpay_fee", "razorpay_fee_tax"):
            assert req in types, f"missing financial event_type {req}; got sample={list(types)[:15]}"

        # cash events include razorpay_settlement cash_in
        rc = client.get(f"{API}/money/events",
                        params={"kind": "cash", "limit": 5000}, timeout=60)
        assert rc.status_code == 200
        cj = rc.json()
        cevents = cj.get("events") or cj.get("items") or cj
        if isinstance(cevents, dict):
            cevents = cevents.get("events") or []
        found = False
        for e in cevents:
            et = e.get("event_type") or e.get("type") or ""
            src = e.get("source") or ""
            if et in ("cash_in", "razorpay_settlement") and ("razorpay" in str(src).lower() or "razorpay_settlement" in et):
                found = True
                break
        assert found, "no cash_in event with razorpay_settlement source found"


# ---------- Regression ----------
class TestRegression:
    @pytest.mark.parametrize("path", [
        "/dashboard", "/recon/population/summary", "/meta/dashboard", "/shiprocket/status",
    ])
    def test_endpoint_200(self, client, path):
        r = client.get(f"{API}{path}", timeout=60)
        assert r.status_code == 200, f"{path} -> {r.status_code}: {r.text[:200]}"
