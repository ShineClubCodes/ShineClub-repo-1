"""Tests for new features: Import replace mode + Monthly trends."""
import os
import pytest
import requests

BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL")).rstrip("/")
API = f"{BASE_URL}/api"
ADMIN_EMAIL = "shop.shineclub@gmail.com"
ADMIN_PASSWORD = "ShineClub@2026"

SAMPLE_PARTNER = "/app/sample_data/partner_expenses.xlsx"
SAMPLE_COMPANY = "/app/sample_data/company_expenses.xlsx"


@pytest.fixture(scope="module")
def s():
    sess = requests.Session()
    r = sess.post(f"{API}/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    assert r.status_code == 200, r.text
    return sess


def _count(s):
    r = s.get(f"{API}/expenses")
    assert r.status_code == 200
    return len(r.json())


def _count_by_source(s, source_type):
    r = s.get(f"{API}/expenses", params={"source_type": source_type})
    assert r.status_code == 200
    return len(r.json())


def test_replace_company_keeps_count_stable(s):
    before = _count(s)
    partner_before = _count_by_source(s, "partner_personal")
    with open(SAMPLE_COMPANY, "rb") as f:
        r = s.post(f"{API}/expenses/import",
                   files={"file": ("company_expenses.xlsx", f,
                                   "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                   data={"mode": "replace"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["inserted"] == 84, f"expected 84 inserted, got {body}"
    assert body["replaced"] > 0, f"expected replaced>0, got {body}"
    assert body["mode"] == "replace"
    after = _count(s)
    assert after == before, f"count changed: before={before} after={after}"
    # partner rows must not be affected
    partner_after = _count_by_source(s, "partner_personal")
    assert partner_after == partner_before, f"partner count shifted {partner_before}->{partner_after}"


def test_manual_expense_not_deleted_by_replace(s):
    # create a manual company expense (no source_file)
    r = s.post(f"{API}/expenses", json={
        "description": "TEST_manual_no_source_file",
        "amount": 42.0, "source_type": "company_account", "date": "2026-01-15",
    })
    assert r.status_code == 200
    eid = r.json()["id"]
    try:
        with open(SAMPLE_COMPANY, "rb") as f:
            r2 = s.post(f"{API}/expenses/import",
                        files={"file": ("company_expenses.xlsx", f,
                                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                        data={"mode": "replace"})
        assert r2.status_code == 200
        # manual row must still exist
        rget = s.get(f"{API}/expenses")
        ids = [x["id"] for x in rget.json()]
        assert eid in ids, "manual (source_file-less) expense was deleted by replace"
    finally:
        s.delete(f"{API}/expenses/{eid}")


def test_append_mode_adds_rows_then_restore(s):
    before = _count(s)
    with open(SAMPLE_COMPANY, "rb") as f:
        r = s.post(f"{API}/expenses/import",
                   files={"file": ("company_expenses.xlsx", f,
                                   "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                   data={"mode": "append"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["inserted"] == 84
    assert body["replaced"] == 0
    after = _count(s)
    assert after == before + 84, f"append should add 84 rows: {before} -> {after}"
    # restore state
    with open(SAMPLE_COMPANY, "rb") as f:
        r = s.post(f"{API}/expenses/import",
                   files={"file": ("company_expenses.xlsx", f,
                                   "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                   data={"mode": "replace"})
    assert r.status_code == 200
    restored = _count(s)
    assert restored == before, f"restore failed: baseline={before} now={restored}"


def test_trends_endpoint_shape(s):
    r = s.get(f"{API}/expenses/trends")
    assert r.status_code == 200, r.text
    body = r.json()
    assert "months" in body
    months = body["months"]
    assert isinstance(months, list)
    if months:
        # sorted ascending
        keys = [m["month"] for m in months]
        assert keys == sorted(keys), f"months not sorted: {keys}"
        for m in months:
            assert set(["month", "total", "marketing", "shipping", "inventory"]).issubset(m.keys())
            # YYYY-MM
            assert len(m["month"]) == 7 and m["month"][4] == "-"
            # numeric
            for k in ("total", "marketing", "shipping", "inventory"):
                assert isinstance(m[k], (int, float))


def test_trends_respects_filter(s):
    r = s.get(f"{API}/expenses/trends", params={"source_type": "partner_personal"})
    assert r.status_code == 200
    r2 = s.get(f"{API}/expenses/trends", params={"source_type": "company_account"})
    assert r2.status_code == 200
    r3 = s.get(f"{API}/expenses/trends")
    assert r3.status_code == 200
    # sum of filtered totals should be <= all totals per matching month
    all_map = {m["month"]: m["total"] for m in r3.json()["months"]}
    for m in r.json()["months"]:
        assert m["total"] <= all_map.get(m["month"], 0) + 0.01
