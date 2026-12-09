import json
import os
from math import isclose

import requests


API = os.environ.get("API_BASE", "https://bi-dashboard-44--353jhr33.preview.emergentagent.com").rstrip("/")
EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"


def assert_eq(name, actual, expected):
    if actual != expected:
        raise AssertionError(f"{name}: expected {expected!r}, got {actual!r}")


def assert_close(name, actual, expected, tol=0.02):
    if actual is None or not isclose(float(actual), float(expected), rel_tol=0, abs_tol=tol):
        raise AssertionError(f"{name}: expected ~{expected!r}, got {actual!r}")


def get(session, path):
    r = session.get(f"{API}{path}", timeout=60)
    if r.status_code >= 400:
        raise AssertionError(f"GET {path} failed {r.status_code}: {r.text[:500]}")
    return r.json()


def main():
    s = requests.Session()
    login = s.post(
        f"{API}/api/auth/login",
        json={"email": EMAIL, "password": PASSWORD},
        timeout=30,
    )
    if login.status_code >= 400:
        raise AssertionError(f"login failed {login.status_code}: {login.text[:500]}")

    results = {"api_base": API}

    dash = get(s, "/api/dashboard?start=2015-01-01&end=2026-12-31")
    k = dash["kpis"]
    rto = dash["rto"]
    assert_eq("dashboard kpis.total_orders", k.get("total_orders"), 781)
    assert_eq("dashboard kpis.shipped_orders", k.get("shipped_orders"), 781)
    assert_eq("dashboard kpis.total_shipments", k.get("total_shipments"), 957)
    assert_eq("dashboard kpis.rto_orders", k.get("rto_orders"), 166)
    assert_close("dashboard kpis.rto_rate", k.get("rto_rate"), 21.25)
    assert_close("dashboard kpis.delivered_rate", k.get("delivered_rate"), 67.09)
    assert_close("dashboard kpis.aov", k.get("aov"), 939.74)
    assert_eq("dashboard rto.total", rto.get("total"), 166)
    assert_close("dashboard rto.rate", rto.get("rate"), 21.25)
    assert_eq("dashboard rto.total_orders", rto.get("total_orders"), 781)
    results["dashboard"] = {"kpis": {x: k.get(x) for x in ["total_orders", "shipped_orders", "total_shipments", "rto_orders", "rto_rate", "delivered_rate", "aov"]}, "rto": {x: rto.get(x) for x in ["total", "rate", "total_orders"]}}

    meta_dash = get(s, "/api/meta/dashboard?start=2024-01-01&end=2026-12-31")
    sr_ref = meta_dash["shiprocket_ref"]
    assert_eq("meta dashboard shiprocket_ref.orders", sr_ref.get("orders"), 781)
    assert_eq("meta dashboard shiprocket_ref.net_revenue", sr_ref.get("net_revenue"), 733934)
    assert_close("meta dashboard cac", meta_dash.get("cac"), 245.85)
    assert_close("meta dashboard true_roas", meta_dash.get("true_roas"), 3.82)
    results["meta_dashboard"] = {"shiprocket_ref": sr_ref, "cac": meta_dash.get("cac"), "true_roas": meta_dash.get("true_roas"), "series_len": len(meta_dash.get("series") or [])}

    meta_status = get(s, "/api/meta/status")
    assert_eq("meta status needs_reauth", meta_status.get("needs_reauth"), True)
    assert_eq("meta status token_alert", meta_status.get("token_alert"), "expired")
    assert_eq("meta status insight_count", meta_status.get("insight_count"), 227)
    sync_msg = json.dumps(meta_status.get("sync") or {}) + " " + str(meta_status.get("last_sync_error") or "")
    if "Session has expired" not in sync_msg and "expired" not in sync_msg.lower():
        raise AssertionError(f"meta status did not preserve expired-token sync message: {sync_msg[:300]}")
    results["meta_status"] = {k: meta_status.get(k) for k in ["status", "needs_reauth", "token_alert", "insight_count", "last_sync_error"]}

    sr = get(s, "/api/shiprocket/status")
    assert_eq("shiprocket total_shipments", sr.get("total_shipments"), 957)
    assert_eq("shiprocket matched_shipments", sr.get("matched_shipments"), 373)
    assert_eq("shiprocket unmatched_shipments", sr.get("unmatched_shipments"), 584)
    if "webhook_token" in sr:
        raise AssertionError("shiprocket status exposes raw webhook_token key")
    masked = sr.get("webhook_token_masked")
    if not masked or "•" not in masked:
        raise AssertionError(f"webhook token is not masked: {masked!r}")
    if not isinstance(sr.get("tracking_sync"), dict):
        raise AssertionError("shiprocket status missing tracking_sync object")
    results["shiprocket_status"] = {k: sr.get(k) for k in ["total_shipments", "matched_shipments", "unmatched_shipments", "webhook_token_masked", "tracking_sync"]}

    fin = get(s, "/api/finance/report?start=2024-01-01&end=2026-12-31&date_basis=order_date")
    assert_eq("finance orders.count", fin["orders"].get("count"), 781)
    assert_eq("finance revenue.net_sales.amount", fin["revenue"]["net_sales"].get("amount"), 733934)
    assert_eq("finance other_expenses.amount", fin["other_expenses"].get("amount"), 35428)
    assert_close("finance profitability.net_profit", fin["profitability"].get("net_profit"), 234064.89)
    assert_close("finance cpa shipped", fin["metrics"]["cpa"].get("value"), 208.35, tol=0.2)
    assert_close("finance aov shipped", fin["metrics"]["aov"].get("value"), 939.74, tol=0.2)
    results["finance_report"] = {"orders": fin["orders"], "net_sales": fin["revenue"]["net_sales"].get("amount"), "other_expenses": fin["other_expenses"].get("amount"), "net_profit": fin["profitability"].get("net_profit"), "cpa": fin["metrics"]["cpa"].get("value"), "aov": fin["metrics"]["aov"].get("value")}

    pop = get(s, "/api/recon/population/summary?start=2024-01-01&end=2026-12-31")
    pp = pop["population"]
    assert_eq("population total_shipments", pp.get("total_shipments"), 957)
    assert_eq("population shipped_orders", pp.get("shipped_orders"), 781)
    assert_eq("population delivered_orders", pp.get("delivered_orders"), 524)
    assert_eq("population rto_orders", pp.get("rto_orders"), 166)
    assert_eq("population cancelled_before_dispatch", pp.get("cancelled_before_dispatch"), 145)
    results["population_summary"] = pp

    print(json.dumps({"ok": True, "results": results}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()