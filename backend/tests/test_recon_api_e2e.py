"""End-to-end API tests for Shopify↔Shiprocket order-level reconciliation.
Hits the public REACT_APP_BACKEND_URL using cookie auth."""
import os, time, pytest, requests
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / "frontend" / ".env")
BASE = os.environ["REACT_APP_BACKEND_URL"].rstrip("/")
EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"
START = "2024-01-01"
END = "2026-12-31"


@pytest.fixture(scope="module")
def sess():
    s = requests.Session()
    r = s.post(f"{BASE}/api/auth/login", json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, r.text
    return s


@pytest.fixture(scope="module")
def summary(sess):
    r = sess.get(f"{BASE}/api/recon/summary", params={"start": START, "end": END, "refresh": True}, timeout=90)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j.get("available") is True, j
    return j


def test_settings_default(sess):
    r = sess.get(f"{BASE}/api/recon/settings", timeout=15)
    assert r.status_code == 200
    j = r.json()
    assert j["realized_rule"] == "delivered"
    assert "rule_label" in j and j["rule_label"]
    ids = {x["id"] for x in j["available_rules"]}
    assert ids == {"delivered", "shipped_excl_rto", "ordered_excl_cancel"}


def test_summary_three_distinct_metrics(summary):
    m = summary["metrics"]
    a, b, c = m["shopify_net_sales"], m["shipped_sales"], m["realized_net_sales"]
    assert a > b > c > 0, m
    # Rough ranges from context
    assert 5_00_000 < a < 15_00_000
    assert 1_00_000 < b < 6_00_000
    assert 50_000 < c < 3_00_000


def test_summary_funnel_stages_order(summary):
    stages = [f["stage"] for f in summary["funnel"]]
    assert stages == ["Shopify Orders", "Shiprocket Orders", "Matched Orders",
                      "Shipped", "Delivered", "RTO", "Cancelled", "Refunded"]
    for f in summary["funnel"]:
        assert "orders" in f and isinstance(f["orders"], int)
        # Shiprocket Orders amount may be null
        assert "amount" in f


def test_difference_explained(summary):
    d = summary["difference_explained"]
    m = summary["metrics"]
    assert abs(d["shopify_minus_realized"] - round(m["shopify_net_sales"] - m["realized_net_sales"], 2)) < 1.0
    for k in ("cancelled", "rto", "refunded_reversals", "in_transit_pending", "unmatched"):
        assert k in d["components"]


def test_orders_by_status(sess):
    for status in ("delivered", "rto", "cancelled", "unmatched", "in_transit"):
        r = sess.get(f"{BASE}/api/recon/orders",
                     params={"start": START, "end": END, "status": status}, timeout=90)
        assert r.status_code == 200, (status, r.text)
        j = r.json()
        assert j["available"] is True
        # every returned row belongs to that bucket
        for row in j["rows"][:5]:
            assert row["reconciliation_status"] == status
        if status == "delivered":
            assert j["count"] > 0
            row = j["rows"][0]
            for k in ("shopify_order_id", "order_number", "net_sales", "refunds", "financial_status",
                      "shiprocket_channel_order_id", "shipment_id", "shipment_status", "shipped_date",
                      "forward_freight", "rto_freight", "cod_handling_fee",
                      "reconciliation_status", "is_realized"):
                assert k in row, k


def test_rule_switch_changes_realized(sess, summary):
    baseline_realized = summary["metrics"]["realized_net_sales"]
    try:
        r = sess.post(f"{BASE}/api/recon/settings", json={"realized_rule": "shipped_excl_rto"}, timeout=15)
        assert r.status_code == 200 and r.json()["realized_rule"] == "shipped_excl_rto"
        r2 = sess.get(f"{BASE}/api/recon/summary",
                      params={"start": START, "end": END}, timeout=90)
        assert r2.status_code == 200
        new = r2.json()["metrics"]["realized_net_sales"]
        assert new != baseline_realized
        assert new > baseline_realized  # shipped_excl_rto ⊇ delivered
        # finance report should reflect switch
        rf = sess.get(f"{BASE}/api/finance/report",
                      params={"start": START, "end": END}, timeout=90)
        assert rf.status_code == 200
        jf = rf.json()
        assert jf["net_sales_method"] == "order_level_realized"
        assert abs(jf["revenue"]["net_sales"]["amount"] - new) < 1.0
    finally:
        sess.post(f"{BASE}/api/recon/settings", json={"realized_rule": "delivered"}, timeout=15)


def test_finance_report_uses_realized(sess, summary):
    r = sess.get(f"{BASE}/api/finance/report", params={"start": START, "end": END}, timeout=90)
    assert r.status_code == 200
    j = r.json()
    assert j["net_sales_method"] == "order_level_realized"
    ns = j["revenue"]["net_sales"]
    assert abs(ns["amount"] - summary["metrics"]["realized_net_sales"]) < 1.0
    for k in ("shopify_net_sales", "shipped_sales", "realized_rule", "realized_rule_label",
              "difference_explained"):
        assert k in ns, k
    prof = j["profitability"]
    assert isinstance(prof["contribution_profit"], (int, float))
    assert isinstance(prof["net_profit"], (int, float))


def test_shipping_and_cod_regression(sess):
    r = sess.get(f"{BASE}/api/finance/report", params={"start": START, "end": END}, timeout=90)
    j = r.json()
    sh = j["shipping"]
    def _amt(x): return x["amount"] if isinstance(x, dict) else x
    assert abs(_amt(sh["forward"]) - 115363) < 5000, sh
    assert abs(_amt(sh["rto"]) - 16061) < 3000, sh
    assert abs(_amt(sh["total"]) - 131424) < 5000, sh
    rec = j.get("shipping_reconciliation", {})
    assert rec.get("reconciled") is True
    assert rec.get("difference_unreconciled") == 0
    assert abs(j["profitability"]["cod_handling_fee"] - 28905) < 3000

    # /api/dashboard KPIs must equal
    d = sess.get(f"{BASE}/api/dashboard", params={"start": START, "end": END}, timeout=60).json()
    k = d["kpis"]
    assert abs(k["forward_shipping"] - _amt(sh["forward"])) < 1
    assert abs(k["rto_charge"] - _amt(sh["rto"])) < 1
    assert abs(k["total_shipping"] - _amt(sh["total"])) < 1


def test_persistent_mapping(sess, summary):
    # ensure summary/orders call has happened → docs should be persisted
    r = sess.get(f"{BASE}/api/recon/orders",
                 params={"start": START, "end": END, "status": "delivered"}, timeout=90)
    assert r.status_code == 200
    row = r.json()["rows"][0]
    assert row["shiprocket_channel_order_id"] is not None
    assert str(row["shiprocket_channel_order_id"]) == str(row["order_number"])
