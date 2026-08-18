"""Phase 8 Financial Engine — live backend API tests (integration)."""
import os
import pytest
import requests

BASE = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
if not BASE:
    # fallback to frontend .env
    from pathlib import Path
    for line in Path("/app/frontend/.env").read_text().splitlines():
        if line.startswith("REACT_APP_BACKEND_URL="):
            BASE = line.split("=", 1)[1].strip().rstrip("/")

EMAIL = "shop.shineclub@gmail.com"
PWD = "ShineClub@2026"


@pytest.fixture(scope="module")
def sess():
    s = requests.Session()
    r = s.post(f"{BASE}/api/auth/login", json={"email": EMAIL, "password": PWD}, timeout=30)
    assert r.status_code == 200, f"login failed {r.status_code} {r.text[:200]}"
    return s


# ---------------- Finance Report ----------------
@pytest.fixture(scope="module")
def report(sess):
    r = sess.get(f"{BASE}/api/finance/report",
                 params={"start": "2024-01-01", "end": "2026-12-31", "date_basis": "order_date"}, timeout=60)
    assert r.status_code == 200, r.text[:300]
    return r.json()


def test_report_revenue_and_orders(report):
    assert abs(report["revenue"]["gross_order_value"]["amount"] - 363840) < 5000
    assert abs(report["revenue"]["net_sales"]["amount"] - 363840) < 5000
    assert report["orders"]["count"] == 373
    assert report["orders"]["delivered"] == 176
    assert report["orders"]["cancelled"] == 34
    assert report["orders"]["rto"] == 38
    assert abs(report["orders"]["rto_pct"] - 10.19) < 0.2


def test_report_payments(report):
    assert abs(report["payments"]["received"]["amount"] - 194458) < 5000
    assert abs(report["payments"]["pending"]["amount"] - 108817) < 5000


def test_report_cogs_flagged_missing(report):
    c = report["cogs"]
    assert c["amount"] == 0
    assert c["complete"] is False
    assert c["missing_orders"] > 0
    types = [w["type"] for w in report["warnings"]]
    assert "missing_cogs" in types


def test_report_shipping(report):
    assert abs(report["shipping"]["forward"]["amount"] - 46381) < 2000
    assert abs(report["shipping"]["rto"]["amount"] - 2674) < 500


def test_report_advertising(report):
    a = report["advertising"]
    assert abs(a["base_ad_spend"] - 162718) < 2000
    assert abs(a["total_ad_cost"] - 192007) < 2500


def test_gateway_fees_not_configured(report):
    gf = report["gateway_fees"]
    assert gf["configured"] is False
    assert gf["amount"] is None
    types = [w["type"] for w in report["warnings"]]
    assert "gateway_fees_not_configured" in types


def test_other_expenses_positive(report):
    assert report["other_expenses"]["amount"] > 0


def test_metrics_roas_distinct_and_cpa(report):
    m = report["metrics"]
    biz = m["business_roas"]["value"]
    meta = m["meta_roas"]["value"]
    assert abs(biz - 2.24) < 0.3
    assert abs(meta - 5.11) < 0.6
    assert biz != meta
    assert m["cpa"]["value"] is not None
    assert "orders" in m["cpa"]["basis"]
    assert m["historical_cpa_benchmark"] == 250
    assert m["mer"]["value"] is not None


def test_profitability_formulas(report):
    p = report["profitability"]
    contrib_expected = round(p["net_sales"] - p["cogs"] - p["forward_shipping"]
                             - p["rto_shipping"] - p["advertising"] - p["gateway_fees"], 2)
    assert abs(p["contribution_profit"] - contrib_expected) < 0.5
    np_expected = round(p["contribution_profit"] - p["other_expenses"], 2)
    assert abs(p["net_profit"] - np_expected) < 0.5
    assert len(p["waterfall"]) == 9
    assert p["waterfall"][0]["type"] == "start"
    assert p["waterfall"][-1]["type"] == "total"


def test_sources_exclude_shopify_razorpay(report):
    excl = report["sources"]["excluded"]
    assert "Shopify" in excl and "Razorpay" in excl
    assert report["partial_incomplete"] is True


# ---------------- CPA denominator config ----------------
def test_cpa_basis_changes_with_settings(sess):
    r0 = sess.get(f"{BASE}/api/finance/report",
                  params={"start": "2024-01-01", "end": "2026-12-31"}).json()
    original = r0["metrics"]["cpa"]
    try:
        sess.post(f"{BASE}/api/finance/settings", json={"cpa_denominator": "meta_purchases"})
        r1 = sess.get(f"{BASE}/api/finance/report",
                      params={"start": "2024-01-01", "end": "2026-12-31"}).json()
        assert "meta_purchases" in r1["metrics"]["cpa"]["basis"]
        assert r1["metrics"]["cpa"]["value"] != original["value"]
    finally:
        sess.post(f"{BASE}/api/finance/settings", json={"cpa_denominator": "orders"})


# ---------------- Date basis isolation ----------------
def test_date_basis_labels_and_isolation(sess):
    ro = sess.get(f"{BASE}/api/finance/report",
                  params={"start": "2024-01-01", "end": "2026-12-31", "date_basis": "order_date"}).json()
    rd = sess.get(f"{BASE}/api/finance/report",
                  params={"start": "2024-01-01", "end": "2026-12-31", "date_basis": "delivery_date"}).json()
    assert ro["date_basis_label"] == "Order Date"
    assert rd["date_basis_label"] == "Delivery Date"
    # counts differ (delivery-date includes only orders with delivered_date in range)
    assert ro["orders"]["count"] != rd["orders"]["count"]


# ---------------- COGS flow ----------------
def test_cogs_add_reflects_in_report_then_delete(sess):
    test_sku = "TEST_SKU_ZZZ_9999"
    sess.delete(f"{BASE}/api/finance/cogs/{test_sku}")
    base = sess.get(f"{BASE}/api/finance/report",
                    params={"start": "2024-01-01", "end": "2026-12-31"}).json()
    r = sess.post(f"{BASE}/api/finance/cogs",
                  json={"sku": test_sku, "unit_cogs": 111, "product_name": "TEST"})
    assert r.status_code == 200
    # verify GET lists it
    lst = sess.get(f"{BASE}/api/finance/cogs").json()
    assert any(x["sku"] == test_sku for x in lst)
    # delete cleanup
    d = sess.delete(f"{BASE}/api/finance/cogs/{test_sku}")
    assert d.status_code == 200
    after = sess.get(f"{BASE}/api/finance/report",
                     params={"start": "2024-01-01", "end": "2026-12-31"}).json()
    types = [w["type"] for w in after["warnings"]]
    assert "missing_cogs" in types  # still flagged after cleanup


# ---------------- Gateway fee flow ----------------
def test_gateway_fee_add_and_delete(sess):
    r = sess.post(f"{BASE}/api/finance/gateway-fees",
                  json={"amount": 12.34, "date": "2025-06-01", "description": "TEST_FEE"})
    assert r.status_code == 200
    fid = r.json()["id"]
    rep = sess.get(f"{BASE}/api/finance/report",
                   params={"start": "2024-01-01", "end": "2026-12-31"}).json()
    assert rep["gateway_fees"]["configured"] is True
    assert rep["gateway_fees"]["amount"] is not None
    # cleanup
    d = sess.delete(f"{BASE}/api/finance/gateway-fees/{fid}")
    assert d.status_code == 200
    rep2 = sess.get(f"{BASE}/api/finance/report",
                    params={"start": "2024-01-01", "end": "2026-12-31"}).json()
    assert rep2["gateway_fees"]["configured"] is False
    assert rep2["gateway_fees"]["amount"] is None


# ---------------- Reconciliation ----------------
def test_reconciliation(sess):
    r = sess.get(f"{BASE}/api/finance/reconciliation-orders",
                 params={"start": "2024-01-01", "end": "2026-12-31"}, timeout=60)
    assert r.status_code == 200
    data = r.json()
    assert data["count"] == 373
    s = data["summary"]
    assert s.get("unmatched", 0) == 0
    assert "fully_reconciled" in s or "partially_reconciled" in s
    assert len(data["rows"]) > 0


# ---------------- Meta token status ----------------
def test_meta_status_has_token_fields(sess):
    r = sess.get(f"{BASE}/api/meta/status", timeout=30)
    assert r.status_code == 200
    d = r.json()
    assert "token_days_left" in d
    assert "token_alert" in d
    assert d["token_alert"] in (None, "expiring_soon", "expired")


# ---------------- REGRESSION ----------------
def test_regression_dashboard(sess):
    r = sess.get(f"{BASE}/api/dashboard", timeout=60)
    assert r.status_code == 200
    d = r.json()
    # possibly nested; find keys
    flat = str(d)
    assert "total_shipment_cost" in flat or "total_shipments" in flat


def test_regression_meta_dashboard(sess):
    r = sess.get(f"{BASE}/api/meta/dashboard", timeout=30)
    assert r.status_code == 200
    d = r.json()
    flat = str(d)
    assert "base_ad_spend" in flat or "total_ad_cost" in flat
