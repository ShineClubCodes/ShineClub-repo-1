"""
Backend regression tests for authoritative Expense Classification (iteration 20).
Tests /api/finance/expense-audit, /api/finance/report, /api/dashboard, /api/expenses/stats,
override endpoint POST /api/finance/expenses/{id}/classify, and classification spot checks.
"""
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://bi-dashboard-44--353jhr33.preview.emergentagent.com").rstrip("/")
EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"

FULL_START = "2024-01-01"
FULL_END = "2026-12-31"


@pytest.fixture(scope="session")
def client():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    return s


# ---------- expense-audit ----------
def test_audit_full_range_totals(client):
    r = client.get(f"{BASE_URL}/api/finance/expense-audit", params={"start": FULL_START, "end": FULL_END}, timeout=60)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["operating_total"] == 35428.0, d.get("operating_total")
    # entries with in_ooe true
    ooe_entries = [e for e in d["rows"] if e.get("included_in_ooe")]
    assert len(ooe_entries) == 42, len(ooe_entries)
    assert d.get("operating_count") == 42
    by_source = d.get("by_source", {})
    assert by_source.get("partner_personal", {}).get("amount") == 7260.0
    assert by_source.get("partner_personal", {}).get("count") == 5
    assert by_source.get("company_account", {}).get("amount") == 28168.0
    assert by_source.get("company_account", {}).get("count") == 37
    by_bucket = d.get("by_bucket", {})
    for k in ("operating", "inventory", "shipping", "meta", "transfer"):
        assert k in by_bucket, f"bucket {k} missing"
    # transfer bucket should include the 11000 PNB entry
    assert by_bucket["transfer"]["amount"] == 11000.0


def test_audit_july_2026(client):
    r = client.get(f"{BASE_URL}/api/finance/expense-audit", params={"start": "2026-07-01", "end": "2026-07-31"}, timeout=60)
    assert r.status_code == 200
    assert r.json()["operating_total"] == 19004.0


def test_audit_june_2026(client):
    r = client.get(f"{BASE_URL}/api/finance/expense-audit", params={"start": "2026-06-01", "end": "2026-06-30"}, timeout=60)
    assert r.status_code == 200
    assert r.json()["operating_total"] == 8684.0


# ---------- finance report ----------
def test_finance_report_other_expenses_and_net_profit(client):
    r = client.get(f"{BASE_URL}/api/finance/report", params={"start": FULL_START, "end": FULL_END}, timeout=60)
    assert r.status_code == 200
    d = r.json()
    assert d["other_expenses"]["amount"] == 35428.0
    cp = d["profitability"]["contribution_profit"]
    np_ = d["profitability"]["net_profit"]
    assert abs((cp - 35428.0) - np_) < 0.5, (cp, np_)
    # revenue basis = REALIZED (delivered) net sales from the profit engine
    net_sales = d.get("profitability", {}).get("net_sales")
    assert d["net_sales_method"] == "realized_delivered_sales"
    assert net_sales == d["profit_engine"]["revenue"]["realized_net_sales"]


# ---------- dashboard ----------
def test_dashboard_operating_expenses(client):
    r = client.get(f"{BASE_URL}/api/dashboard", params={"start": FULL_START, "end": FULL_END}, timeout=60)
    assert r.status_code == 200
    d = r.json()
    assert d["operating_expenses"]["amount"] == 35428.0
    assert d["kpis"]["other_operating_expenses"] == 35428.0
    assert "expense_by_bucket" in d
    assert "net_margin_after_charges" in d["kpis"]


# ---------- expenses/stats ----------
def test_expenses_stats(client):
    r = client.get(f"{BASE_URL}/api/expenses/stats", timeout=60)
    assert r.status_code == 200
    d = r.json()
    assert d["cards"]["operating"] == 35428.0
    assert "pnl_buckets" in d
    pb = d["pnl_buckets"]
    op = pb.get("operating")
    # Accept either scalar or {count,amount} shape
    if isinstance(op, dict):
        assert op.get("amount") == 35428.0, op
    else:
        assert op == 35428.0, op


# ---------- classification spot-checks ----------
CLASSIFICATION_EXPECTATIONS = [
    ("Courier charge", "operating"),
    ("Naman video edit", "operating"),
    ("video editor", "operating"),
    ("Instagram promo expense", "operating"),
    ("Shopify Recharge", "operating"),
    ("Domain", "operating"),
    ("Petrol", "operating"),
    ("Gemini Pro", "operating"),
    ("Mic ", "operating"),
    ("Printer", "operating"),
    ("Mouse", "operating"),
    ("Shiprocket", "shipping"),
    ("Shipping Recharge", "shipping"),
    ("Meta Ad account Recharge", "meta"),
    ("Facebook Ads", "meta"),
    ("120 Piece stock", "inventory"),
    ("600 peice towels", "inventory"),
    ("Shampoo Bottles Inventory", "inventory"),
    ("Microfiber Inventory", "inventory"),
    ("Microfiber sample", "operating"),
    ("Shampoo sample", "operating"),
    ("Car duster sample", "operating"),
    ("Assset Cash in PNB account", "transfer"),
]


def test_classification_spot_checks(client):
    r = client.get(f"{BASE_URL}/api/finance/expense-audit", params={"start": FULL_START, "end": FULL_END}, timeout=60)
    assert r.status_code == 200
    entries = r.json()["rows"]
    missing = []
    wrong = []
    for keyword, expected in CLASSIFICATION_EXPECTATIONS:
        matches = [e for e in entries if keyword.lower() in (e.get("description") or "").lower()]
        if not matches:
            missing.append(keyword)
            continue
        for m in matches:
            b = m.get("bucket") or m.get("finance_category")
            if b != expected:
                wrong.append((keyword, m.get("description"), expected, b))
    assert not wrong, f"Wrong classifications: {wrong}"
    # Missing keywords are informational (data may not have them exactly)
    if missing:
        print("Missing keywords (informational):", missing)


# ---------- override endpoint ----------
def test_classify_override_roundtrip(client):
    r = client.get(f"{BASE_URL}/api/finance/expense-audit", params={"start": FULL_START, "end": FULL_END}, timeout=60)
    assert r.status_code == 200
    d = r.json()
    original_total = d["operating_total"]
    # pick one operating entry
    op_entries = [e for e in d["rows"] if (e.get("bucket") == "operating") and e.get("id")]
    assert op_entries, "no operating entries with id"
    target = op_entries[0]
    exp_id = target["id"]
    amt = target.get("amount") or 0

    # reclassify to transfer
    r2 = client.post(f"{BASE_URL}/api/finance/expenses/{exp_id}/classify", json={"finance_category": "transfer"}, timeout=30)
    assert r2.status_code in (200, 204), r2.text

    r3 = client.get(f"{BASE_URL}/api/finance/expense-audit", params={"start": FULL_START, "end": FULL_END}, timeout=60)
    new_total = r3.json()["operating_total"]
    assert abs(original_total - new_total - amt) < 0.5, (original_total, new_total, amt)

    # revert
    r4 = client.post(f"{BASE_URL}/api/finance/expenses/{exp_id}/classify", json={"finance_category": "operating"}, timeout=30)
    assert r4.status_code in (200, 204)

    r5 = client.get(f"{BASE_URL}/api/finance/expense-audit", params={"start": FULL_START, "end": FULL_END}, timeout=60)
    assert abs(r5.json()["operating_total"] - original_total) < 0.5
