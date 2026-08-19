#!/usr/bin/env python3
"""Focused verification for stale population metrics / integration resilience bug.

Does not trigger live Shiprocket/Meta syncs. It only reads APIs and rotates the
webhook token once (the requested non-external security flow).
"""
import json
import os
import re
from pathlib import Path

import requests
from pymongo import MongoClient


ROOT = Path("/app")
OUT = ROOT / "test_reports" / "bug_verification_iter22_api_output.json"
EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"


def parse_env(path):
    vals = {}
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        vals[k] = v.strip().strip('"').strip("'")
    return vals


def ok(name, passed, details=None, failures=None):
    print(f"[{'PASS' if passed else 'FAIL'}] {name}: {details if details is not None else ''}")
    if not passed:
        failures.append({"check": name, "details": details})


def main():
    failures = []
    fe = parse_env(ROOT / "frontend" / ".env")
    be = parse_env(ROOT / "backend" / ".env")
    base = fe["REACT_APP_BACKEND_URL"].rstrip("/")
    api = f"{base}/api"
    s = requests.Session()

    r = s.post(f"{api}/auth/login", json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    ok("login", r.status_code == 200, {"status": r.status_code}, failures)
    r.raise_for_status()

    def get(path, **params):
        resp = s.get(f"{api}{path}", params=params or None, timeout=90)
        ok(f"GET {path}", resp.status_code == 200, {"status": resp.status_code}, failures)
        resp.raise_for_status()
        return resp.json()

    def post(path):
        resp = s.post(f"{api}{path}", timeout=45)
        ok(f"POST {path}", resp.status_code == 200, {"status": resp.status_code}, failures)
        resp.raise_for_status()
        return resp.json()

    start, end = "2015-01-01", "2026-12-31"
    sr_before = get("/shiprocket/status")
    pop = get("/recon/population/summary", start=start, end=end)
    finance = get("/finance/report", start=start, end=end)
    dashboard = get("/dashboard", start=start, end=end)
    meta_status = get("/meta/status")
    meta_dash = get("/meta/dashboard", start="2024-01-01", end="2026-12-31")

    # DB truth: authoritative shipments collection and status fields.
    client = MongoClient(be["MONGO_URL"])
    db = client[be["DB_NAME"]]
    db_counts = {
        "total": db.shipments.count_documents({"source_system": "shiprocket"}),
        "matched": db.shipments.count_documents({"source_system": "shiprocket", "matched": True}),
        "delivered": db.shipments.count_documents({"source_system": "shiprocket", "normalized_status": "Delivered"}),
        "rto": db.shipments.count_documents({"source_system": "shiprocket", "is_rto": True}),
        "cancelled": db.shipments.count_documents({"source_system": "shiprocket", "normalized_status": "Cancelled"}),
        "orders_subset": db.orders.count_documents({"source_system": "shiprocket"}),
        "meta_insights": db.meta_insights.count_documents({"source_system": "meta_ads"}),
    }
    client.close()

    sr_expected = {
        "total_shipments": 957,
        "matched_shipments": 373,
        "unmatched_shipments": 584,
    }
    for k, v in sr_expected.items():
        ok(f"shiprocket/status {k}", sr_before.get(k) == v, {"actual": sr_before.get(k), "expected": v}, failures)
    ok("shiprocket/status raw webhook token absent", "webhook_token" not in sr_before, sorted(sr_before.keys()), failures)
    masked_before = sr_before.get("webhook_token_masked")
    ok("shiprocket/status masked token present", bool(masked_before) and "•" in masked_before, {"masked": masked_before}, failures)
    ok("shiprocket/status tracking_sync object present and counts intact", isinstance(sr_before.get("tracking_sync"), dict) and sr_before.get("total_shipments") == 957, sr_before.get("tracking_sync"), failures)

    p = pop["population"]
    expected_pop = {
        "total_shipments": 957,
        "shipped_orders": 781,
        "delivered_orders": 524,
        "rto_orders": 166,
        "cancelled_before_dispatch": 145,
        "unmatched_shipments": 17,
    }
    for k, v in expected_pop.items():
        ok(f"population summary {k}", p.get(k) == v, {"actual": p.get(k), "expected": v}, failures)
    ok("population shipped_sales", round(pop["sales"].get("shipped_sales", 0), 2) == 733934.00, pop["sales"], failures)

    orders = finance["orders"]
    expected_fin_orders = {
        "count": 781,
        "shipped": 781,
        "total_shipments": 957,
        "delivered": 524,
        "rto": 166,
        "cancelled": 145,
    }
    for k, v in expected_fin_orders.items():
        ok(f"finance/report orders.{k}", orders.get(k) == v, {"actual": orders.get(k), "expected": v}, failures)
    ok("finance/report rto_pct shipped denominator", abs(orders.get("rto_pct") - 21.25) < 0.02, orders.get("rto_pct"), failures)
    ok("finance profitability regression", finance["profitability"].get("net_sales") == 733934 and abs(finance["profitability"].get("net_profit") - 234064.89) < 0.02 and finance["other_expenses"].get("amount") == 35428, finance["profitability"], failures)
    ok("finance CPA/AOV shipped denominator", abs(finance["metrics"]["aov"].get("value") - 939.74) < 0.05 and 207 < finance["metrics"]["cpa"].get("value") < 209, finance["metrics"], failures)

    ok("dashboard endpoint 200 + OOE", dashboard.get("operating_expenses", {}).get("amount") == 35428 and dashboard.get("kpis", {}).get("other_operating_expenses") == 35428, dashboard.get("operating_expenses"), failures)
    ok("dashboard still has legacy total_orders in API", dashboard.get("kpis", {}).get("total_orders") == 781, {"actual": dashboard.get("kpis", {}).get("total_orders"), "expected_authoritative_shipped": 781}, failures)
    ok("dashboard RTO rate uses shipped denominator in API", abs(dashboard.get("rto", {}).get("rate", -1) - 21.25) < 0.05, {"actual": dashboard.get("rto", {}).get("rate"), "expected": 21.25}, failures)

    ok("meta/status reauth fields exist", all(k in meta_status for k in ["needs_reauth", "token_alert", "last_sync_error", "insight_count"]), meta_status, failures)
    ok("meta historical insights preserved", meta_status.get("insight_count") == db_counts["meta_insights"] and meta_status.get("insight_count", 0) > 0, {"status_count": meta_status.get("insight_count"), "db_count": db_counts["meta_insights"]}, failures)
    ok("meta/dashboard business truth uses authoritative shipped orders", meta_dash.get("shiprocket_ref", {}).get("orders") == 781, meta_dash.get("shiprocket_ref"), failures)

    ok("DB authoritative counts from shipments.normalized_status intact", db_counts == {"total": 957, "matched": 373, "delivered": 524, "rto": 166, "cancelled": 145, "orders_subset": 373, "meta_insights": db_counts["meta_insights"]}, db_counts, failures)

    # Rotate token once; do not print token. Verify new raw token is only in rotate response and not status.
    rot = post("/shiprocket/rotate-webhook-token")
    new_token = rot.get("webhook_token")
    sr_after = get("/shiprocket/status")
    ok("rotate token returned raw token once", bool(new_token) and len(new_token) >= 20, {"token_length": len(new_token or "")}, failures)
    ok("status after rotate masks token and omits raw", "webhook_token" not in sr_after and new_token not in json.dumps(sr_after), {"masked_after": sr_after.get("webhook_token_masked")}, failures)
    ok("status masked token changed after rotate", sr_after.get("webhook_token_masked") != masked_before, {"before": masked_before, "after": sr_after.get("webhook_token_masked")}, failures)

    # Static checks for non-live idempotency/resilience paths.
    sr_code = (ROOT / "backend" / "shiprocket_integration.py").read_text()
    meta_code = (ROOT / "backend" / "meta_integration.py").read_text()
    enrich_segment = sr_code.split("async def _enrich_tracking", 1)[1].split("@shiprocket_router.post", 1)[0]
    ok("tracking enrichment does not write db.shipments", "db.shipments" not in enrich_segment, None, failures)
    ok("Shiprocket shipments sync uses idempotent upsert_external", 'upsert_external("shipments", "shiprocket"' in sr_code and "shipments.insert_many" not in sr_code, None, failures)
    ok("Meta insights sync uses idempotent upsert", 'db.meta_insights.update_one' in meta_code and 'upsert=True' in meta_code and "meta_insights.insert_many" not in meta_code, None, failures)

    result = {
        "api_base": api,
        "failures": failures,
        "shiprocket_status_before": {k: sr_before.get(k) for k in ["total_shipments", "matched_shipments", "unmatched_shipments", "order_count", "webhook_token_masked", "tracking_sync"]},
        "population": p,
        "finance_orders": orders,
        "finance_profitability": finance["profitability"],
        "dashboard_kpis_subset": {"total_orders": dashboard.get("kpis", {}).get("total_orders"), "rto_rate": dashboard.get("rto", {}).get("rate"), "ooe": dashboard.get("kpis", {}).get("other_operating_expenses")},
        "meta_status_subset": {k: meta_status.get(k) for k in ["needs_reauth", "token_alert", "last_sync_error", "insight_count"]},
        "meta_dashboard_shiprocket_ref": meta_dash.get("shiprocket_ref"),
        "db_counts": db_counts,
    }
    OUT.write_text(json.dumps(result, indent=2))
    print(f"Wrote {OUT}")
    print(json.dumps(result, indent=2))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())