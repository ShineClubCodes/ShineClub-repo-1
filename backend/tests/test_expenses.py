"""ShineClub AI Expense Tracker backend tests."""
import os
import time
import pytest
import requests

BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or "https://bi-dashboard-44--353jhr33.preview.emergentagent.com").rstrip("/")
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


# ---- Google Sheets fully removed ----
def test_sheets_status_removed(s):
    r = s.get(f"{API}/sheets/status")
    assert r.status_code == 404

def test_sheets_login_removed(s):
    r = s.get(f"{API}/oauth/sheets/login", allow_redirects=False)
    assert r.status_code == 404

def test_sheets_callback_removed(s):
    r = s.get(f"{API}/oauth/sheets/callback", allow_redirects=False)
    assert r.status_code == 404


# ---- categories + partners ----
def test_categories(s):
    r = s.get(f"{API}/expenses/categories")
    assert r.status_code == 200
    cats = r.json()["categories"]
    assert "Marketing & Advertising" in cats
    assert "Shipping & Logistics" in cats
    assert "Inventory / Raw Material" in cats

def test_partners_list_has_seed(s):
    r = s.get(f"{API}/partners")
    assert r.status_code == 200
    names = [p["name"] for p in r.json()]
    assert "Hamza" in names
    assert "Abdullah" in names


# ---- AI categorisation on create ----
@pytest.fixture(scope="module")
def created_ids():
    return []

def _create(s, desc, amount, src, paid_by=None):
    r = s.post(f"{API}/expenses", json={
        "description": f"TEST_{desc}", "amount": amount,
        "source_type": src, "paid_by": paid_by,
        "date": "2026-01-10",
    })
    assert r.status_code == 200, r.text
    return r.json()

@pytest.mark.parametrize("desc,expected_cat", [
    ("Meta ads recharge", "Marketing & Advertising"),
    ("Shiprocket recharge", "Shipping & Logistics"),
    ("120 piece stock", "Inventory / Raw Material"),
    ("Gemini Pro subscription", "Software & Subscriptions"),
    ("Petrol", "Travel & Fuel"),
])
def test_ai_categorisation(s, desc, expected_cat, created_ids):
    e = _create(s, desc, 100.0, "company_account")
    created_ids.append(e["id"])
    assert e["category"] == expected_cat, f"{desc} -> got {e['category']}"
    assert e["paid_by"] is None

def test_create_partner_expense(s, created_ids):
    e = _create(s, "Shiprocket recharge partner", 500.0, "partner_personal", "Hamza")
    created_ids.append(e["id"])
    assert e["source_type"] == "partner_personal"
    assert e["paid_by"] == "Hamza"
    assert e["category"] == "Shipping & Logistics"

def test_create_partner_expense_abdullah(s, created_ids):
    e = _create(s, "Meta ad partner Abdullah", 750.0, "partner_personal", "Abdullah")
    created_ids.append(e["id"])
    assert e["paid_by"] == "Abdullah"


# ---- override category persists ----
def test_override_category(s, created_ids):
    eid = created_ids[0]
    r = s.put(f"{API}/expenses/{eid}", json={"category": "Miscellaneous"})
    assert r.status_code == 200
    assert r.json()["category"] == "Miscellaneous"
    r = s.get(f"{API}/expenses")
    row = next((x for x in r.json() if x["id"] == eid), None)
    assert row["category"] == "Miscellaneous"


# ---- stats ----
def test_stats(s):
    r = s.get(f"{API}/expenses/stats")
    assert r.status_code == 200
    body = r.json()
    assert "cards" in body
    for k in ("total", "this_month", "company", "partner", "marketing", "inventory", "shipping"):
        assert k in body["cards"]
    assert "partner_contributions" in body
    pc = body["partner_contributions"]
    partners = pc["partners"]
    # Hamza + Abdullah both should have contributions from partner rows
    names = [p["name"] for p in partners]
    assert "Hamza" in names and "Abdullah" in names
    assert pc.get("message"), "expected partner contribution message"
    assert "category_breakdown" in body and len(body["category_breakdown"]) > 0
    for cb in body["category_breakdown"]:
        # normalised categories only
        assert cb["category"] in [
            "Marketing & Advertising","Inventory / Raw Material","Packaging",
            "Shipping & Logistics","Software & Subscriptions","Equipment / Assets",
            "Salaries / Freelancers","Banking / Payment Fees","Travel & Fuel",
            "Legal / Accounting / GST","Office Expenses","Communication",
            "Samples / R&D","Miscellaneous",
        ], cb["category"]

def test_stats_company_expenses_not_in_partner_contrib(s):
    # Create a company expense; ensure it does not shift partner totals
    r1 = s.get(f"{API}/expenses/stats"); before = {p["name"]: p["amount"] for p in r1.json()["partner_contributions"]["partners"]}
    e = _create(s, "Company only expense", 999.0, "company_account")
    r2 = s.get(f"{API}/expenses/stats"); after = {p["name"]: p["amount"] for p in r2.json()["partner_contributions"]["partners"]}
    for k, v in before.items():
        assert after.get(k, 0) == v, f"partner {k} shifted by company expense"
    s.delete(f"{API}/expenses/{e['id']}")


# ---- filters ----
def test_filter_source(s):
    r = s.get(f"{API}/expenses", params={"source_type": "partner_personal"})
    assert r.status_code == 200
    for row in r.json():
        assert row["source_type"] == "partner_personal"

def test_filter_partner(s):
    r = s.get(f"{API}/expenses", params={"source_type": "partner_personal", "paid_by": "Hamza"})
    assert r.status_code == 200
    for row in r.json():
        assert row["paid_by"] == "Hamza"


# ---- import ----
def test_import_partner_file(s):
    with open(SAMPLE_PARTNER, "rb") as f:
        r = s.post(f"{API}/expenses/import",
                   files={"file": ("partner_expenses.xlsx", f,
                                   "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["inserted"] > 0
    assert body["file_type"] == "partner"
    assert body["by_source"].get("partner_personal", 0) > 0

def test_import_company_file(s):
    with open(SAMPLE_COMPANY, "rb") as f:
        r = s.post(f"{API}/expenses/import",
                   files={"file": ("company_expenses.xlsx", f,
                                   "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["inserted"] > 0
    assert body["file_type"] == "company"
    assert body["by_source"].get("company_account", 0) > 0


# ---- AI analyse + chat (live) ----
def test_ai_analyse(s):
    r = s.post(f"{API}/expenses/analyze", json={}, timeout=90)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("report") and len(body["report"]) > 50

def test_ai_chat_shipping(s):
    r = s.post(f"{API}/expenses/chat",
               json={"question": "How much did we spend on shipping?"}, timeout=90)
    assert r.status_code == 200, r.text
    ans = r.json().get("answer", "")
    assert ans and len(ans) > 5

def test_ai_chat_partner_invest(s):
    r = s.post(f"{API}/expenses/chat",
               json={"question": "How much did Hamza and Abdullah each invest?"}, timeout=90)
    assert r.status_code == 200
    ans = r.json().get("answer", "").lower()
    assert "hamza" in ans and "abdullah" in ans


# ---- add partner ----
def test_add_partner(s):
    name = f"TEST_Partner_{int(time.time())}"
    r = s.post(f"{API}/partners", json={"name": name})
    assert r.status_code == 200
    pid = r.json()["id"]
    r2 = s.get(f"{API}/partners")
    assert any(p["name"] == name for p in r2.json())
    # cleanup via mongo not exposed; leave TEST_ prefix


# ---- delete cleanup ----
def test_cleanup(s, created_ids):
    for eid in created_ids:
        s.delete(f"{API}/expenses/{eid}")
