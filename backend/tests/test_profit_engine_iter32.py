"""
Iteration 32 — Profit Engine v2 (realized_accrual_v2) end-to-end verification.

Covers:
- /api/profit/report new fields (health, unavailable_components, rto, exposure, profit)
- Meta unavailability behaviour for all-after-token period vs all-time partial
- /api/profit/acceptance returns 18 A..R tests, all pass for all-time / last30 / today
- /api/profit/outcome order/marketing outcome shape
- /api/profit/trace components (incl rto_costs)
- /api/profit/events canonical types + ORDER_DELIVERED == realized_net_sales
- /api/finance/report still consistent with profit_engine
"""
import os
import datetime as dt
import pytest
import requests

# Load frontend env for REACT_APP_BACKEND_URL
_env_path = "/app/frontend/.env"
if "REACT_APP_BACKEND_URL" not in os.environ and os.path.exists(_env_path):
    for line in open(_env_path):
        if line.startswith("REACT_APP_BACKEND_URL"):
            os.environ["REACT_APP_BACKEND_URL"] = line.split("=", 1)[1].strip().strip('"')
BASE = os.environ["REACT_APP_BACKEND_URL"].rstrip("/")
EMAIL = "shop.shineclub@gmail.com"
PASS = "ShineClub@2026"


@pytest.fixture(scope="module")
def sess():
    s = requests.Session()
    r = s.post(f"{BASE}/api/auth/login", json={"email": EMAIL, "password": PASS}, timeout=30)
    assert r.status_code == 200, r.text
    return s


# Helpers
def today_iso():
    return dt.date.today().isoformat()


def last_n_days(n: int):
    end = dt.date.today()
    start = end - dt.timedelta(days=n - 1)
    return start.isoformat(), end.isoformat()


# ------------------ /profit/report ------------------

class TestProfitReport:
    def test_report_engine_and_shape(self, sess):
        start, end = last_n_days(30)
        r = sess.get(f"{BASE}/api/profit/report", params={"start": start, "end": end}, timeout=120)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d.get("engine") == "realized_accrual_v2", d.get("engine")
        # health block
        h = d.get("health")
        assert h and set(["level", "label", "message", "reasons"]).issubset(h.keys())
        assert h["level"] in ("red", "yellow", "green")
        assert isinstance(h["reasons"], list)
        for rr in h["reasons"]:
            assert set(["id", "label", "detail", "blocking"]).issubset(rr.keys())
        # unavailable_components
        assert isinstance(d.get("unavailable_components"), list)
        # rto block keys
        rto = d["rto"]
        for k in ["rto_orders", "rto_revenue_lost", "rto_shipping_cost",
                  "rto_forward_shipping", "rto_cod_fees", "other_rto_costs",
                  "total_rto_cost", "rto_rate", "delivered_rate",
                  "cancellation_rate", "pending_rate"]:
            assert k in rto, f"missing rto.{k}"
        # exposure
        exp = d["exposure"]
        for k in ["open_orders", "open_order_value", "costs_already_incurred"]:
            assert k in exp
        # profit
        p = d["profit"]
        for k in ["gross_profit", "contribution_profit", "profit_after_ads", "net_profit"]:
            assert k in p

    def test_rto_total_cost_formula(self, sess):
        """total_rto_cost = rto_shipping_cost + other_rto_costs, excludes rto_revenue_lost."""
        start, end = last_n_days(30)
        d = sess.get(f"{BASE}/api/profit/report", params={"start": start, "end": end}, timeout=120).json()
        rto = d["rto"]
        ship = rto.get("rto_shipping_cost") or 0.0
        other = rto.get("other_rto_costs") or 0.0
        total = rto.get("total_rto_cost") or 0.0
        assert abs(total - (ship + other)) < 0.5, (total, ship, other)
        # does NOT include revenue lost
        rev_lost = rto.get("rto_revenue_lost") or 0.0
        if rev_lost > 0:
            assert abs(total - (ship + other + rev_lost)) > 0.5 or rev_lost == 0

    def test_meta_unavailable_period_after_token_expiry(self, sess):
        """For 2026-09-08..2026-10-07 (fully after Meta token expiry 2026-08-19)."""
        r = sess.get(f"{BASE}/api/profit/report",
                     params={"start": "2026-09-08", "end": "2026-10-07"}, timeout=120)
        assert r.status_code == 200
        d = r.json()
        meta = d["costs"]["meta_ads"]
        assert meta.get("amount") is None, f"meta amount should be null, got {meta.get('amount')}"
        assert meta.get("status") == "unavailable", meta.get("status")
        assert d["health"]["level"] == "red", d["health"]
        # unavailable_components lists meta
        joined = " ".join(d.get("unavailable_components") or []).lower()
        assert "meta" in joined

    def test_all_time_meta_partial(self, sess):
        r = sess.get(f"{BASE}/api/profit/report",
                     params={"start": "2024-01-01", "end": today_iso()}, timeout=180)
        d = r.json()
        meta = d["costs"]["meta_ads"]
        # partial => amount is a number, status != unavailable
        assert meta.get("amount") is not None
        assert meta.get("amount", 0) >= 0
        # Health should be red or yellow but not green while gaps exist
        assert d["health"]["level"] in ("red", "yellow")

    def test_contribution_formula_excludes_meta(self, sess):
        """contribution = gross − fwd − rto − cod − other_sr − razorpay (NO meta).
        Costs can be plain float OR {amount: float} dict."""
        def amt(x):
            if x is None: return 0
            if isinstance(x, (int, float)): return x
            if isinstance(x, dict): return x.get("amount") or 0
            return 0
        r = sess.get(f"{BASE}/api/profit/report",
                     params={"start": "2024-01-01", "end": today_iso()}, timeout=180).json()
        p = r["profit"]
        c = r["costs"]
        gross = p["gross_profit"]
        fwd = amt(c.get("forward_shipping"))
        rto = amt(c.get("rto_shipping"))
        cod = amt(c.get("cod_handling"))
        osr = amt(c.get("other_shiprocket"))
        rzp = amt(c.get("razorpay_fees"))
        contrib_expected = gross - fwd - rto - cod - osr - rzp
        assert abs(p["contribution_profit"] - contrib_expected) < 2.0, \
            (p["contribution_profit"], contrib_expected)

    def test_profit_after_ads_and_net(self, sess):
        def amt(x):
            if x is None: return 0
            if isinstance(x, (int, float)): return x
            if isinstance(x, dict): return x.get("amount") or 0
            return 0
        r = sess.get(f"{BASE}/api/profit/report",
                     params={"start": "2024-01-01", "end": today_iso()}, timeout=180).json()
        p = r["profit"]
        c = r["costs"]
        meta = amt(c.get("meta_ads"))
        taxes = amt(c.get("non_recoverable_taxes"))
        ooe = amt(c.get("other_operating_expenses"))
        paa_expected = p["contribution_profit"] - meta - taxes
        assert abs(p["profit_after_ads"] - paa_expected) < 2.0, (p["profit_after_ads"], paa_expected)
        net_expected = p["profit_after_ads"] - ooe
        assert abs(p["net_profit"] - net_expected) < 2.0, (p["net_profit"], net_expected)


# ------------------ /profit/acceptance ------------------

class TestAcceptance:
    @pytest.mark.parametrize("label,start,end", [
        ("alltime", "2024-01-01", today_iso()),
        ("last30", *last_n_days(30)),
        ("today", today_iso(), today_iso()),
    ])
    def test_18_tests_all_pass(self, sess, label, start, end):
        r = sess.get(f"{BASE}/api/profit/acceptance",
                     params={"start": start, "end": end}, timeout=120)
        assert r.status_code == 200, r.text
        d = r.json()
        tests = d.get("tests") or d.get("results") or []
        assert len(tests) == 18, f"[{label}] expected 18, got {len(tests)}"
        ids = sorted([t["id"] for t in tests])
        expected_ids = [chr(c) for c in range(ord("A"), ord("R") + 1)]
        assert ids == expected_ids, ids
        for t in tests:
            assert "title" in t and "pass" in t and "evidence" in t
        failed = [t["id"] for t in tests if not t.get("pass")]
        assert not failed, f"[{label}] failing acceptance tests: {failed} | details: {[t for t in tests if t['id'] in failed]}"


# ------------------ /profit/outcome ------------------

class TestOutcome:
    def test_outcome_shape(self, sess):
        start, end = last_n_days(30)
        r = sess.get(f"{BASE}/api/profit/outcome", params={"start": start, "end": end}, timeout=120)
        assert r.status_code == 200, r.text
        d = r.json()
        for k in ["orders_generated", "gross_order_value", "funnel", "shipped",
                  "funnel_reconciles", "advertising_spend", "advertising_attribution",
                  "actual_costs", "eventual_contribution"]:
            assert k in d, f"missing {k}"
        f = d["funnel"]
        for status in ["delivered", "rto", "in_transit", "pending", "cancelled",
                       "fulfilled_unreconciled", "not_dispatched"]:
            assert status in f, f"funnel.{status} missing"
            assert "orders" in f[status] and "value" in f[status]
        assert d["funnel_reconciles"] is True
        # Meta coverage gap in last 30 => advertising_spend may be null; attribution text present
        assert isinstance(d["advertising_attribution"], str) and len(d["advertising_attribution"]) > 0


# ------------------ /profit/trace ------------------

class TestTrace:
    @pytest.mark.parametrize("comp", [
        "realized_net_sales", "cogs", "forward_shipping", "rto_shipping",
        "cod_handling", "razorpay_fees", "meta_ads", "rto_costs",
    ])
    def test_trace_component_sum(self, sess, comp):
        start, end = "2024-01-01", today_iso()
        r = sess.get(f"{BASE}/api/profit/trace",
                     params={"component": comp, "start": start, "end": end}, timeout=180)
        assert r.status_code == 200, f"{comp}: {r.status_code} {r.text[:200]}"
        d = r.json()
        assert "rows" in d and "summary" in d
        assert "trace_sum" in d["summary"], f"{comp} no trace_sum"


# ------------------ /profit/events ------------------

class TestEvents:
    def test_events_canonical_types_and_delivered_sum(self, sess):
        start, end = "2024-01-01", today_iso()
        r = sess.get(f"{BASE}/api/profit/events",
                     params={"start": start, "end": end}, timeout=180)
        assert r.status_code == 200, r.text
        d = r.json()
        assert "types" in d and "rows" in d
        types_present = set((d["types"] or {}).keys()) if isinstance(d["types"], dict) \
            else set(t["type"] for t in d["types"])
        required = {
            "ORDER_CREATED", "ORDER_DELIVERED", "ORDER_RTO", "ORDER_CANCELLED",
            "PAYMENT_CAPTURED", "SHIPMENT_FREIGHT", "RTO_FREIGHT", "COD_FEE",
            "RAZORPAY_FEE", "RAZORPAY_SETTLEMENT", "META_AD_SPEND",
            "OTHER_EXPENSE", "SHIPROCKET_RECHARGE", "META_RECHARGE",
        }
        missing = required - types_present
        assert not missing, f"missing canonical types: {missing} | present: {types_present}"

        # Row canonical schema
        row = (d["rows"] or [None])[0]
        if row:
            for k in ["canonical_type", "recognition_category", "source",
                      "source_record_id", "event_date", "amount", "currency",
                      "reconciliation_status"]:
                assert k in row, f"row missing {k}: keys={list(row.keys())}"

    def test_delivered_sum_equals_realized(self, sess):
        start, end = "2024-01-01", today_iso()
        # Use the types aggregation (not row slice) for the delivered sum
        r = sess.get(f"{BASE}/api/profit/events",
                     params={"start": start, "end": end}, timeout=180).json()
        types = r["types"]
        if isinstance(types, list):
            delivered = next((t for t in types if t["type"] == "ORDER_DELIVERED"), None)
        else:
            delivered = {"amount": types.get("ORDER_DELIVERED", {}).get("amount")}
        assert delivered is not None, "no ORDER_DELIVERED aggregation row"
        delivered_sum = delivered["amount"]

        pr = sess.get(f"{BASE}/api/profit/report",
                      params={"start": start, "end": end}, timeout=180).json()
        realized = (pr.get("revenue") or {}).get("realized_net_sales")
        assert realized is not None
        assert abs(delivered_sum - realized) < max(1.0, 0.001 * realized), \
            f"ORDER_DELIVERED agg sum {delivered_sum} vs realized {realized}"


# ------------------ /finance/report ------------------

class TestFinanceReport:
    def test_finance_report_consistent(self, sess):
        start, end = "2024-01-01", today_iso()
        r = sess.get(f"{BASE}/api/finance/report",
                     params={"start": start, "end": end}, timeout=180)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d.get("net_sales_method") == "realized_delivered_sales", d.get("net_sales_method")
        # profitability.net_profit should equal profit_engine.net
        prof = d.get("profitability", {})
        pe = d.get("profit_engine", {}) or {}
        pe_net = (pe.get("profit") or {}).get("net_profit") or pe.get("net_profit")
        if pe_net is not None and "net_profit" in prof:
            assert abs(prof["net_profit"] - pe_net) < 1.0, (prof["net_profit"], pe_net)
