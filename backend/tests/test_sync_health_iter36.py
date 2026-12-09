"""Iteration 36 — Sync health + incremental sync regression tests.

Covers:
- GET /api/sync/health shape (active_breakdown keys, checkpoints, last_run_stats).
- GET /api/sync/all/progress returns 15 components with expected statuses.
- Lifecycle message contains 'Completion sweep:'.
- POST /api/sync/all duplicate protection returns 409 while running.
- Cockpit financial integrity (archived records still included).
- Restart-safety: last_run is NOT the 'interrupted' summary.
"""
import os
import time
import threading
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://bi-dashboard-44--353jhr33.preview.emergentagent.com").rstrip("/")
EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"


@pytest.fixture(scope="module")
def client():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    return s


def test_sync_health_shape(client):
    r = client.get(f"{BASE_URL}/api/sync/health", timeout=30)
    assert r.status_code == 200
    d = r.json()
    for k in ("shipments_total", "completed", "active", "active_breakdown",
              "failed_records", "awaiting_settlement", "checkpoints", "last_run"):
        assert k in d, f"missing {k}"
    for k in ("in_transit", "awaiting_cod_remittance", "awaiting_rto_return",
              "unshipped", "incomplete_lifecycle_data", "other"):
        assert k in d["active_breakdown"], f"missing active_breakdown.{k}"
    for k in ("shiprocket", "razorpay", "meta"):
        assert d["checkpoints"].get(k), f"checkpoint {k} is null"
    lr = d["last_run"]
    assert lr.get("mode") in ("incremental", "full")
    stats = lr.get("last_run_stats", {})
    for k in ("scanned", "newly_completed", "still_active", "total_completed"):
        assert k in stats, f"missing last_run_stats.{k}"
    # restart safety: last run summary is NOT the interrupted sentinel
    assert "interrupted" not in (lr.get("summary") or "").lower()
    assert d["awaiting_settlement"]["payments"] >= 0


def test_sync_progress_15_components(client):
    r = client.get(f"{BASE_URL}/api/sync/all/progress", timeout=30)
    assert r.status_code == 200
    comps = r.json().get("components", {})
    assert len(comps) == 15, f"expected 15 components, got {len(comps)}: {list(comps)}"
    # meta reauth is a KNOWN expected state
    for name, v in comps.items():
        if name == "meta":
            assert v["status"] in ("reauth_required", "success"), v
        else:
            assert v["status"] == "success", f"{name} = {v}"
    assert "Completion sweep:" in comps["lifecycle"]["message"]


def test_cockpit_financial_integrity(client):
    r = client.get(f"{BASE_URL}/api/cockpit", params={"start": "2024-01-01", "end": "2026-12-07"}, timeout=60)
    assert r.status_code == 200
    h = r.json().get("headline", {})
    for k in ("total_order_value", "realized_revenue", "revenue_in_transit",
              "to_be_received", "money_received", "net_profit"):
        assert k in h, f"missing headline.{k}"
    # archived records must still be included
    assert h["total_order_value"]["amount"] > 2_400_000, h["total_order_value"]
    assert h["realized_revenue"]["amount"] > 1_300_000, h["realized_revenue"]
    assert h["to_be_received"]["total"] == 0


def test_duplicate_sync_returns_409(client):
    # ensure nothing running
    hr = client.get(f"{BASE_URL}/api/sync/health", timeout=30).json()
    if hr["last_run"].get("running"):
        pytest.skip("A sync is already running — cannot cleanly run duplicate test")

    results = {}
    def fire_first():
        results["first"] = client.post(f"{BASE_URL}/api/sync/all", timeout=60)
    t = threading.Thread(target=fire_first)
    t.start()
    time.sleep(3)
    second = client.post(f"{BASE_URL}/api/sync/all", timeout=30)
    t.join(timeout=120)

    assert results["first"].status_code == 200
    assert second.status_code == 409
    assert "already running" in second.text.lower()

    # wait for background sync to finish so we leave the env clean
    deadline = time.time() + 600
    while time.time() < deadline:
        d = client.get(f"{BASE_URL}/api/sync/health", timeout=30).json()
        if not d["last_run"].get("running"):
            break
        time.sleep(15)
    else:
        pytest.fail("sync did not finish within 10 minutes")
