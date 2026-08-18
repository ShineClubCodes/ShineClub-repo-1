"""Tests for the new Clear All expenses endpoint + duplicates removal + AI chat."""
import os
import pytest
import requests

BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or "").rstrip("/")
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


def _restore(s):
    """Re-import both sample files (append mode) to restore ~109-row baseline."""
    # Ensure DB empty first, then append both files
    s.delete(f"{API}/expenses")
    with open(SAMPLE_PARTNER, "rb") as f:
        rp = s.post(f"{API}/expenses/import",
                    files={"file": ("partner_expenses.xlsx", f,
                                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                    data={"mode": "append"}, timeout=120)
    assert rp.status_code == 200, rp.text
    with open(SAMPLE_COMPANY, "rb") as f:
        rc = s.post(f"{API}/expenses/import",
                    files={"file": ("company_expenses.xlsx", f,
                                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                    data={"mode": "append"}, timeout=120)
    assert rc.status_code == 200, rc.text
    return rp.json()["inserted"] + rc.json()["inserted"]


def test_delete_single_still_works(s):
    # create a throwaway expense, delete by id, expect ok
    r = s.post(f"{API}/expenses", json={
        "description": "TEST_single_delete", "amount": 12.0,
        "source_type": "company_account", "date": "2026-01-01",
    })
    assert r.status_code == 200
    eid = r.json()["id"]
    r2 = s.delete(f"{API}/expenses/{eid}")
    assert r2.status_code == 200
    assert r2.json() == {"ok": True}
    # confirm gone from list
    lst = s.get(f"{API}/expenses").json()
    assert not any(x["id"] == eid for x in lst)


def test_clear_all_deletes_everything_then_restore(s):
    # Snapshot count before
    before = s.get(f"{API}/expenses").json()
    n_before = len(before)
    assert n_before > 0, "expected non-empty DB before clear-all"

    # Clear all
    r = s.delete(f"{API}/expenses")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("ok") is True
    assert body.get("deleted") == n_before

    # DB now empty
    lst = s.get(f"{API}/expenses").json()
    assert lst == []
    stats = s.get(f"{API}/expenses/stats").json()
    assert stats["count"] == 0
    assert stats["cards"]["total"] == 0
    assert stats["cards"]["partner"] == 0
    assert stats["cards"]["company"] == 0
    assert stats["duplicates"] == []
    assert stats["recurring"] == []

    # Restore the ~109-row baseline
    restored = _restore(s)
    assert restored > 100, f"restore only inserted {restored}"


def test_clear_all_on_empty_db_is_ok(s):
    # Should still return ok with deleted=0 (idempotent)
    s.delete(f"{API}/expenses")  # first wipe
    r = s.delete(f"{API}/expenses")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "deleted": 0}
    # Restore baseline
    _restore(s)


def test_ai_chat_after_restore(s):
    r = s.post(f"{API}/expenses/chat",
               json={"question": "How much did we spend on shipping?"}, timeout=90)
    assert r.status_code == 200, r.text
    ans = r.json().get("answer", "")
    assert ans and len(ans) > 5
