"""Iteration 25: Live E2E verification of Meta sync accuracy fix.

Verifies:
 - After sync, base_ad_spend includes today's partial spend (>163000)
 - Reconciliation object present & reconciled=true
 - Tax applied once (total = base + 18%)
 - Idempotency (2nd sync doesn't double)
 - Finance report propagates same base_ad_spend
 - Token status: not falsely expired
 - Regression: /api/dashboard shipment fields unchanged structure
"""
import os
import time
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
if not BASE_URL:
    # fallback to frontend .env
    try:
        for line in open("/app/frontend/.env"):
            if line.startswith("REACT_APP_BACKEND_URL="):
                BASE_URL = line.split("=", 1)[1].strip().rstrip("/")
                break
    except Exception:
        pass

EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"


@pytest.fixture(scope="module")
def session():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login",
               json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text[:200]}"
    return s


def _poll_sync(s, timeout=180):
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        r = s.get(f"{BASE_URL}/api/meta/sync/progress", timeout=30)
        if r.status_code == 200:
            last = r.json()
            if last.get("finished") or last.get("status") in ("success", "reconcile_required", "failed"):
                return last
        time.sleep(3)
    return last


def test_a_meta_sync_includes_today_and_reconciles(session):
    r = session.post(f"{BASE_URL}/api/meta/sync", timeout=30)
    assert r.status_code == 200, r.text[:300]
    prog = _poll_sync(session)
    print("SYNC PROGRESS:", prog)
    assert prog is not None

    st = session.get(f"{BASE_URL}/api/meta/status", timeout=30).json()
    print("STATUS:", {k: st.get(k) for k in ["token_status","token_alert","needs_reauth","last_successful_sync_at"]})
    rec = st.get("reconciliation")
    assert rec is not None, f"reconciliation missing in /meta/status: {st}"
    for k in ["meta_api_spend","db_spend","records_fetched","records_inserted","records_updated","date_range","reconciled","discrepancy"]:
        assert k in rec, f"missing reconciliation.{k}"
    assert "since" in rec["date_range"] and "until" in rec["date_range"]
    print("RECON:", rec)
    assert rec["reconciled"] is True, f"reconciled=False rec={rec}"
    tol = max(1.0, 0.005 * float(rec["meta_api_spend"] or 0))
    assert abs(float(rec["meta_api_spend"]) - float(rec["db_spend"])) <= tol


def test_b_dashboard_base_spend_and_tax(session):
    r = session.get(f"{BASE_URL}/api/meta/dashboard",
                    params={"start": "2024-01-01", "end": "2026-12-31"}, timeout=30)
    assert r.status_code == 200, r.text[:300]
    d = r.json()
    print("DASHBOARD KEYS:", list(d.keys()))
    base = float(d.get("base_ad_spend") or 0)
    tax = float(d.get("tax_amount") or 0)
    total = float(d.get("total_ad_cost") or 0)
    tax_rate = float(d.get("tax_rate") or 18.0)
    today_spend = float(d.get("today_spend") or 0)
    print(f"BASE={base} TAX={tax} TOTAL={total} TAX_RATE={tax_rate} TODAY={today_spend}")
    assert base > 163000, f"base_ad_spend too low: {base}"
    assert today_spend > 0, f"today_spend must be >0, got {today_spend}"
    assert abs(tax - round(base * tax_rate / 100.0, 2)) < 0.5
    assert abs(total - (base + tax)) < 0.5
    assert d.get("reconciliation") is not None


def test_c_idempotent_second_sync(session):
    st1 = session.get(f"{BASE_URL}/api/meta/status", timeout=30).json()
    d1 = session.get(f"{BASE_URL}/api/meta/dashboard",
                     params={"start": "2024-01-01", "end": "2026-12-31"}, timeout=30).json()
    n1 = st1.get("insight_count") or st1.get("reconciliation", {}).get("records_fetched")
    b1 = float(d1.get("base_ad_spend") or 0)

    r = session.post(f"{BASE_URL}/api/meta/sync", timeout=30)
    assert r.status_code == 200
    _poll_sync(session)

    st2 = session.get(f"{BASE_URL}/api/meta/status", timeout=30).json()
    d2 = session.get(f"{BASE_URL}/api/meta/dashboard",
                     params={"start": "2024-01-01", "end": "2026-12-31"}, timeout=30).json()
    n2 = st2.get("insight_count") or st2.get("reconciliation", {}).get("records_fetched")
    b2 = float(d2.get("base_ad_spend") or 0)
    print(f"count {n1}->{n2}  base {b1}->{b2}")
    if n1 and n2:
        assert abs(int(n2) - int(n1)) <= 5, f"insight_count drifted too much {n1}->{n2}"
    # base may drift up by today's accumulation but must NOT double
    assert b2 < b1 * 1.5, f"base doubled {b1}->{b2}"
    assert b2 >= b1 - 10, f"base regressed unexpectedly {b1}->{b2}"


def test_d_finance_propagation(session):
    dash = session.get(f"{BASE_URL}/api/meta/dashboard",
                       params={"start":"2024-01-01","end":"2026-12-31"}, timeout=30).json()
    fin = session.get(f"{BASE_URL}/api/finance/report",
                      params={"start":"2024-01-01","end":"2026-12-31"}, timeout=60).json()
    print("finance advertising:", fin.get("advertising"))
    adv = fin.get("advertising") or {}
    b_dash = float(dash.get("base_ad_spend") or 0)
    b_fin = float(adv.get("base_ad_spend") or 0)
    assert abs(b_dash - b_fin) < 1.0, f"finance base {b_fin} != dashboard base {b_dash}"


def test_e_token_status_not_falsely_expired(session):
    st = session.get(f"{BASE_URL}/api/meta/status", timeout=30).json()
    ts = st.get("token_status")
    alert = st.get("token_alert")
    needs = st.get("needs_reauth")
    seconds_left = st.get("token_seconds_left") or st.get("seconds_left")
    print(f"token_status={ts} alert={alert} needs_reauth={needs} seconds_left={seconds_left}")
    assert needs is not True, f"needs_reauth incorrectly true; status={st}"
    assert alert != "expired", f"token_alert=expired but token valid; status={st}"


def test_f_regression_dashboard(session):
    r = session.get(f"{BASE_URL}/api/dashboard",
                    params={"start":"2024-01-01","end":"2026-12-31"}, timeout=60)
    assert r.status_code == 200
    d = r.json()
    print("DASHBOARD TOP KEYS:", list(d.keys())[:20])
    # shipment_cost / rto structure preserved
    sc = d.get("shipment_cost") or {}
    rto = d.get("rto") or {}
    assert "total_actual_shipment_cost" in sc, f"shipment_cost keys: {list(sc.keys())}"
    assert "total_rto_cost" in rto, f"rto keys: {list(rto.keys())}"
