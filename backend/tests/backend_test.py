"""ShineClub BI backend regression tests."""
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://bi-dashboard-44--353jhr33.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"

ADMIN_EMAIL = "shop.shineclub@gmail.com"
ADMIN_PASSWORD = "ShineClub@2026"

ENTITIES = [
    ("products", 3),
    ("orders", 6),
    ("order-items", 6),
    ("payments", 5),
    ("refunds", 0),
    ("shipments", 6),
    ("ad-spend", 5),
    ("expenses", 3),
    ("settlements", 1),
    ("reconciliation", 6),
    ("daily-summaries", 5),
    ("sync-logs", 4),
]


@pytest.fixture(scope="session")
def auth_session():
    s = requests.Session()
    r = s.post(f"{API}/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    assert r.status_code == 200, f"Login failed: {r.status_code} {r.text}"
    body = r.json()
    assert body["email"] == ADMIN_EMAIL
    assert "access_token" in s.cookies
    assert "refresh_token" in s.cookies
    return s


# -- auth --
def test_login_invalid():
    r = requests.post(f"{API}/auth/login", json={"email": ADMIN_EMAIL, "password": "wrong"})
    assert r.status_code == 401


def test_me_unauth():
    r = requests.get(f"{API}/auth/me")
    assert r.status_code == 401


def test_me_auth(auth_session):
    r = auth_session.get(f"{API}/auth/me")
    assert r.status_code == 200
    body = r.json()
    assert body["email"] == ADMIN_EMAIL
    assert body["role"] == "admin"
    assert "password_hash" not in body


# -- unauth CRUD blocked --
@pytest.mark.parametrize("endpoint", [e for e, _ in ENTITIES])
def test_crud_unauth(endpoint):
    r = requests.get(f"{API}/{endpoint}")
    assert r.status_code == 401


# -- seed counts --
@pytest.mark.parametrize("endpoint,expected", ENTITIES)
def test_seed_counts(auth_session, endpoint, expected):
    r = auth_session.get(f"{API}/{endpoint}")
    assert r.status_code == 200
    data = r.json()
    assert isinstance(data, list)
    assert len(data) == expected, f"{endpoint}: expected {expected} got {len(data)}"


# -- stats overview --
def test_stats_overview(auth_session):
    r = auth_session.get(f"{API}/stats/overview")
    assert r.status_code == 200
    body = r.json()
    assert "counts" in body and "totals" in body and "daily_summaries" in body
    assert body["unmatched_reconciliations"] == 1
    assert body["counts"]["orders"] == 6
    assert body["counts"]["reconciliation_records"] == 6
    assert len(body["daily_summaries"]) == 5


# -- reconciliation fallback --
def test_reconciliation_fallback(auth_session):
    r = auth_session.get(f"{API}/reconciliation")
    assert r.status_code == 200
    records = r.json()
    fallback = [x for x in records if x.get("match_status") == "partial"]
    assert len(fallback) == 1
    f = fallback[0]
    assert f["match_method"] == "fallback_phone_amount"
    assert f["match_confidence"] == 0.75
    assert f["shopify_order_id"] in (None, "")
    matched = [x for x in records if x.get("match_status") == "matched"]
    assert len(matched) == 5
    for m in matched:
        assert m["match_method"] == "exact_shopify_id"


def test_order_1006_no_shopify_id(auth_session):
    r = auth_session.get(f"{API}/orders")
    orders = r.json()
    o1006 = next((o for o in orders if o["order_number"] == "#1006"), None)
    assert o1006 is not None
    assert o1006.get("shopify_order_id") in (None, "")
    assert o1006["match_status"] == "fallback"


# -- filters --
def test_filter_shopify_order_id(auth_session):
    r = auth_session.get(f"{API}/payments", params={"shopify_order_id": "1001"})
    assert r.status_code == 200
    data = r.json()
    assert len(data) >= 1
    for d in data:
        assert d["shopify_order_id"] == "1001"


def test_filter_source_system(auth_session):
    r = auth_session.get(f"{API}/shipments", params={"source_system": "shiprocket"})
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 6
    for d in data:
        assert d["source_system"] == "shiprocket"


# -- CRUD create/update/delete on expenses (safe collection) --
def test_expense_crud(auth_session):
    payload = {"category": "misc", "description": "TEST_expense", "amount": 123.45,
               "expense_date": "2026-06-10"}
    r = auth_session.post(f"{API}/expenses", json=payload)
    assert r.status_code == 200, r.text
    created = r.json()
    eid = created["id"]
    assert created["description"] == "TEST_expense"

    r = auth_session.get(f"{API}/expenses/{eid}")
    assert r.status_code == 200
    assert r.json()["amount"] == 123.45

    r = auth_session.put(f"{API}/expenses/{eid}", json={"amount": 200.0})
    assert r.status_code == 200
    assert r.json()["amount"] == 200.0

    r = auth_session.get(f"{API}/expenses/{eid}")
    assert r.json()["amount"] == 200.0

    r = auth_session.delete(f"{API}/expenses/{eid}")
    assert r.status_code == 200

    r = auth_session.get(f"{API}/expenses/{eid}")
    assert r.status_code == 404


def test_get_404(auth_session):
    r = auth_session.get(f"{API}/orders/000000000000000000000000")
    assert r.status_code == 404


# -- Google Sheets OAuth hardening --
def test_sheets_status_configured(auth_session):
    r = auth_session.get(f"{API}/sheets/status")
    assert r.status_code == 200
    body = r.json()
    assert body["configured"] is True
    assert body["connected"] is False


def test_sheets_login_unauth():
    # no cookies -> should 401 (not crash)
    r = requests.get(f"{API}/oauth/sheets/login", allow_redirects=False)
    assert r.status_code in (401, 400), r.status_code


def test_sheets_login_auth_redirects_to_google(auth_session):
    r = auth_session.get(f"{API}/oauth/sheets/login", allow_redirects=False)
    assert r.status_code == 307, f"expected 307, got {r.status_code}"
    loc = r.headers.get("location", "")
    assert "accounts.google.com" in loc, loc


def test_sheets_callback_error_redirects_gracefully():
    r = requests.get(
        f"{API}/oauth/sheets/callback",
        params={"state": "unknown-state-xyz", "error": "access_denied"},
        allow_redirects=False,
    )
    assert r.status_code == 307, r.status_code
    loc = r.headers.get("location", "")
    assert "sheets=error" in loc, loc
    assert loc.startswith("https://bi-dashboard-44--353jhr33.preview.emergentagent.com"), loc


def test_sheets_callback_unknown_state_no_error():
    r = requests.get(
        f"{API}/oauth/sheets/callback",
        params={"state": "unknown-state-xyz", "code": "irrelevant"},
        allow_redirects=False,
    )
    assert r.status_code == 307
    assert "sheets=error" in r.headers.get("location", "")


def test_logout(auth_session):
    # use separate session so we don't destroy shared one
    s = requests.Session()
    s.post(f"{API}/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    r = s.post(f"{API}/auth/logout")
    assert r.status_code == 200
    r = s.get(f"{API}/auth/me")
    assert r.status_code == 401
