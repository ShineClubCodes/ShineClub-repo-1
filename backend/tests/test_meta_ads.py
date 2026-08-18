"""Meta Ads backend tests — status, dashboard, settings, sync, security & Shiprocket regression."""
import os
import time
import pytest
import requests

def _load_url():
    v = os.environ.get("REACT_APP_BACKEND_URL")
    if v:
        return v.rstrip("/")
    for p in ("/app/frontend/.env",):
        try:
            for line in open(p):
                if line.startswith("REACT_APP_BACKEND_URL="):
                    return line.split("=", 1)[1].strip().rstrip("/")
        except FileNotFoundError:
            pass
    raise RuntimeError("REACT_APP_BACKEND_URL not set")

BASE = _load_url()
EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"


@pytest.fixture(scope="module")
def client():
    s = requests.Session()
    r = s.post(f"{BASE}/api/auth/login", json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    return s


# ---------------- Meta status ----------------
def test_meta_status_connected(client):
    r = client.get(f"{BASE}/api/meta/status", timeout=30)
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "connected"
    assert d.get("account_name")
    assert d.get("currency") == "INR"
    assert d.get("tax_rate") in (18, 18.0)
    assert d.get("insight_count", 0) > 0
    # PII/security — no tokens
    body = r.text.lower()
    assert "access_token" not in body
    assert "token_enc" not in body
    assert "app_secret" not in body


# ---------------- Meta dashboard ----------------
@pytest.fixture(scope="module")
def dash(client):
    r = client.get(f"{BASE}/api/meta/dashboard", params={"start": "2024-01-01", "end": "2026-12-31"}, timeout=60)
    assert r.status_code == 200, r.text
    return r.json()


def test_dashboard_base_spend_and_tax(dash):
    assert abs(dash["base_ad_spend"] - 162717.7) < 500
    assert dash["tax_rate"] in (18, 18.0)
    # tax_amount == round(base*0.18, 2)
    expected_tax = round(dash["base_ad_spend"] * 0.18, 2)
    assert abs(dash["tax_amount"] - expected_tax) < 1
    assert abs(dash["total_ad_cost"] - (dash["base_ad_spend"] + dash["tax_amount"])) < 1
    assert abs(dash["total_ad_cost"] - 192007) < 600


def test_dashboard_windows_present(dash):
    for k in ("today_spend", "week_spend", "month_spend", "last_month_spend"):
        assert k in dash and isinstance(dash[k], (int, float))


def test_dashboard_totals_efficiency(dash):
    t = dash["totals"]
    for k in ("spend", "impressions", "clicks", "cpm", "cpc", "ctr", "roas"):
        assert k in t


def test_dashboard_grouping(dash):
    assert len(dash["by_campaign"]) == 8
    assert len(dash["by_adset"]) == 18
    assert len(dash["by_ad"]) == 25


def test_dashboard_meta_attributed_labelled(dash):
    ma = dash["meta_attributed"]
    assert abs(ma["purchases"] - 905) < 25
    assert abs(ma["purchase_value"] - 830739) < 5000
    assert "NOT Shiprocket" in ma["source"] or "Meta" in ma["source"]


def test_dashboard_shiprocket_ref_and_cac_roas(dash):
    sr = dash["shiprocket_ref"]
    assert sr["orders"] == 373
    assert abs(sr["net_revenue"] - 363840) < 2000
    assert abs(dash["cac"] - 514.76) < 5
    assert abs(dash["true_roas"] - 1.89) < 0.1


def test_dashboard_series_present(dash):
    assert isinstance(dash["series"], list) and len(dash["series"]) > 0


def test_dashboard_no_secrets(client):
    r = client.get(f"{BASE}/api/meta/dashboard", params={"start": "2024-01-01", "end": "2026-12-31"}, timeout=60)
    body = r.text.lower()
    assert "access_token" not in body
    assert "token_enc" not in body
    assert "app_secret" not in body


# ---------------- Settings — tax rate persist & recompute ----------------
def test_tax_rate_update_and_restore(client):
    # set to 12
    r = client.post(f"{BASE}/api/meta/settings", json={"tax_rate": 12}, timeout=30)
    assert r.status_code == 200
    assert r.json()["tax_rate"] == 12.0
    d = client.get(f"{BASE}/api/meta/dashboard", params={"start": "2024-01-01", "end": "2026-12-31"}, timeout=60).json()
    assert d["tax_rate"] in (12, 12.0)
    expected = round(d["base_ad_spend"] * 0.12, 2)
    assert abs(d["tax_amount"] - expected) < 1
    assert abs(d["total_ad_cost"] - (d["base_ad_spend"] + d["tax_amount"])) < 1
    # restore
    r = client.post(f"{BASE}/api/meta/settings", json={"tax_rate": 18}, timeout=30)
    assert r.status_code == 200 and r.json()["tax_rate"] == 18.0


def test_tax_rate_validation(client):
    r = client.post(f"{BASE}/api/meta/settings", json={"tax_rate": 150}, timeout=30)
    assert r.status_code == 400


# ---------------- Sync (single, idempotent) ----------------
def test_sync_idempotent_no_duplicates(client):
    before = client.get(f"{BASE}/api/meta/status", timeout=30).json()["insight_count"]
    r = client.post(f"{BASE}/api/meta/sync", timeout=30)
    assert r.status_code == 200
    assert r.json().get("started") is True
    # poll progress
    deadline = time.time() + 90
    finished = False
    status_val = None
    while time.time() < deadline:
        p = client.get(f"{BASE}/api/meta/sync/progress", timeout=30).json()
        if p.get("finished"):
            finished = True
            status_val = p.get("status")
            break
        time.sleep(2)
    assert finished, "Meta sync didn't finish in time"
    assert status_val in ("success", "partial"), f"sync status={status_val}"
    after = client.get(f"{BASE}/api/meta/status", timeout=30).json()["insight_count"]
    assert after == before, f"idempotency violated: {before} -> {after}"


# ---------------- PII check on stored docs (via dashboard rows aggregation surface) ----------------
def test_no_user_pii_in_dashboard(dash):
    txt = str(dash).lower()
    # heuristic — no email/phone patterns leaked
    for bad in ("@gmail", "@yahoo", "@hotmail", "phone", "email"):
        assert bad not in txt


# ---------------- Shiprocket regression ----------------
def test_shiprocket_dashboard_unchanged(client):
    r = client.get(f"{BASE}/api/dashboard", params={"start": "2024-01-01", "end": "2026-12-31"}, timeout=60)
    assert r.status_code == 200, r.text
    d = r.json()
    sc = d.get("shipment_cost", {})
    rto = d.get("rto", {})
    assert abs(sc.get("total_actual_shipment_cost", 0) - 160329) < 2000
    assert abs(rto.get("total_rto_cost", 0) - 37749) < 1500
    # tolerate a +/- 5 drift on shipment count
    assert abs(sc.get("total_shipments", 0) - 954) <= 5
    assert rto.get("total") == 165
