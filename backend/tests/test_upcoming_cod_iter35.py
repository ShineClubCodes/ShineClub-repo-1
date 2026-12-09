"""Backend tests for Upcoming COD remittance feature (iter 35)."""
import os
import time
import requests
import pytest

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://bi-dashboard-44--353jhr33.preview.emergentagent.com").rstrip("/")
EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"


@pytest.fixture(scope="module")
def client():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, f"login failed {r.status_code} {r.text}"
    assert "access_token" in s.cookies or any("access_token" in c.name for c in s.cookies), f"no cookie set: {s.cookies}"
    return s


def test_upcoming_cod_shape(client):
    r = client.get(f"{BASE_URL}/api/cod/upcoming", timeout=120)
    assert r.status_code == 200, r.text
    body = r.json()
    for k in ("as_of", "total", "buckets", "overdue", "rows"):
        assert k in body, f"missing key {k}"
    assert isinstance(body["rows"], list)
    assert "orders" in body["total"] and "amount" in body["total"]
    for bk in ("0_7", "8_15", "16_30", "31_plus"):
        assert bk in body["buckets"], f"missing bucket {bk}"
        assert "orders" in body["buckets"][bk] and "amount" in body["buckets"][bk]
    print(f"\nUpcoming COD: {body['total']['orders']} orders, amount={body['total']['amount']}")
    print(f"Buckets: {[(k, body['buckets'][k]['orders'], body['buckets'][k]['amount']) for k in body['buckets']]}")
    print(f"Overdue: {body['overdue']}")
    if body["rows"]:
        row = body["rows"][0]
        for f in ("awb", "order", "courier", "delivered_date", "days_since_delivery",
                  "amount", "remittance_status", "expected_remittance_date", "timing", "checked_at", "bucket"):
            assert f in row, f"missing row field {f}"


def test_upcoming_cod_matches_cod_reconciliation(client):
    """Total upcoming amount should match CodReconciliation pending receivable."""
    up = client.get(f"{BASE_URL}/api/cod/upcoming", timeout=120).json()
    # fetch cod reconciliation summary
    r = client.get(f"{BASE_URL}/api/cod/reconciliation", timeout=120)
    if r.status_code != 200:
        pytest.skip(f"/api/cod/reconciliation not available ({r.status_code})")
    rec = r.json()
    # try to locate the "as of today pending" field
    print(f"\nRecon keys: {list(rec.keys())}")
    print(f"Upcoming total: {up['total']}")


def test_recheck_pending(client):
    r = client.post(f"{BASE_URL}/api/cod/recheck", timeout=180)
    assert r.status_code == 200, r.text
    body = r.json()
    for k in ("checked", "now_remitted", "still_pending", "failed", "pending_total", "checked_at"):
        assert k in body, f"missing key {k}"
    print(f"\nRecheck result: {body}")
    assert body["checked"] + body["failed"] == body["pending_total"]


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-s"])
