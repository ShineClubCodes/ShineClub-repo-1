#!/usr/bin/env python3
"""Focused API verification for financial-engine operating expense bug."""
import json
import math
import os
import sys
from pathlib import Path

import requests


ROOT = Path("/app")
BASE = os.environ.get("TEST_BASE_URL", "https://bi-dashboard-44--353jhr33.preview.emergentagent.com").rstrip("/")
API = f"{BASE}/api"
EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"
START = "2024-01-01"
END = "2026-12-31"


def approx(actual, expected, tol=0.01):
    return actual is not None and math.isclose(float(actual), float(expected), abs_tol=tol)


def assert_true(condition, message, evidence=None):
    if not condition:
        raise AssertionError(message + (f" | evidence={evidence}" if evidence is not None else ""))
    print(f"PASS: {message}")


def parse_backend_env():
    env = {}
    p = ROOT / "backend" / ".env"
    if not p.exists():
        return env
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k] = v.strip().strip('"').strip("'")
    return env


def db_client():
    try:
        from pymongo import MongoClient
    except Exception as exc:  # pragma: no cover - diagnostic only
        print(f"WARN: pymongo unavailable, DB-only stale-flag check skipped: {exc}")
        return None, None
    env = parse_backend_env()
    client = MongoClient(env.get("MONGO_URL", "mongodb://localhost:27017"))
    return client, client[env.get("DB_NAME", "test_database")]


def request_json(session, method, path, **kwargs):
    resp = session.request(method, f"{API}{path}", timeout=30, **kwargs)
    if resp.status_code >= 400:
        raise AssertionError(f"{method} {path} failed: {resp.status_code} {resp.text[:500]}")
    if not resp.text:
        return None
    return resp.json()


def get_report(session):
    return request_json(session, "GET", "/finance/report", params={"start": START, "end": END})


def main():
    print(f"Testing API base: {API}")
    session = requests.Session()
    request_json(session, "POST", "/auth/login", json={"email": EMAIL, "password": PASSWORD})
    print("PASS: authenticated as admin")

    created_expense_ids = []
    recharge_restore = None
    client, db = db_client()
    try:
        # Force the contract state for this bug: Shopify Net Sales unavailable.
        request_json(session, "POST", "/finance/shopify-net-sales", json={"net_sales": None, "source": "shopify"})

        report = get_report(session)
        assert_true(report["net_sales_source"] == "shopify", "report hard-locks net_sales_source to shopify", report.get("net_sales_source"))
        assert_true(report["data_quality"] == "INCOMPLETE", "data_quality is INCOMPLETE when Shopify Net Sales is unset", report.get("data_quality"))
        assert_true(report["revenue"]["net_sales"]["amount"] is None, "revenue.net_sales.amount is null when Shopify Net Sales is unset")
        assert_true(report["profitability"]["contribution_profit"] is None, "contribution_profit is withheld/null")
        assert_true(report["profitability"]["net_profit"] is None, "net_profit is withheld/null")
        assert_true(report["metrics"]["profit_per_order"]["value"] is None, "profit_per_order is withheld/null")

        other = report["other_expenses"]["amount"]
        assert_true(approx(other, 3465), "Other Operating Expenses equals operating-only ₹3,465", other)
        assert_true(not approx(other, 262308) and not approx(other, 418508), "Other Operating Expenses is not the stale/raw expense total", other)

        excluded = report["other_expenses"].get("excluded_cash_movements") or report.get("excluded_cash_movements") or {}
        for key in ("shiprocket_recharge", "meta_recharge", "inventory_purchase", "other"):
            assert_true(key in excluded, f"report excluded_cash_movements includes {key}", excluded)
        print(f"INFO: report excluded_cash_movements for dated report period: {json.dumps(excluded, ensure_ascii=False)}")

        # Full expense classifier summary should expose the exact uploaded cash-movement buckets.
        exp_summary = request_json(session, "GET", "/finance/expenses")
        expected_excluded = {
            "shiprocket_recharge": 19500,
            "meta_recharge": 113041,
            "inventory_purchase": 53050,
            "other": 233452,
        }
        for key, value in expected_excluded.items():
            got = (exp_summary.get("by_category") or {}).get(key, {}).get("amount")
            assert_true(approx(got, value), f"finance expenses by_category[{key}] is ₹{value}", exp_summary.get("by_category"))

        warning_types = {w.get("type") for w in report.get("warnings", [])}
        assert_true("cash_movements_excluded" in warning_types, "warnings include cash_movements_excluded", warning_types)
        assert_true("expense_classification_incomplete" in warning_types, "warnings include expense_classification_incomplete", warning_types)
        assert_true("shopify_net_sales_unavailable" in warning_types, "warnings include shopify_net_sales_unavailable", warning_types)

        wf = {w["label"].replace(" (unavailable)", ""): w.get("amount") for w in report["profitability"]["waterfall"]}
        assert_true(wf.get("Contribution Profit") is None, "waterfall Contribution Profit amount is null", wf)
        assert_true(wf.get("Net Profit") is None, "waterfall Net Profit amount is null", wf)
        assert_true(approx(wf.get("Other Operating Expenses"), -3465), "waterfall Other Operating Expenses row is numeric -₹3,465", wf)

        # net_sales_source must ignore shiprocket setting and still not fall back to Shiprocket proxy.
        request_json(session, "POST", "/finance/settings", json={"net_sales_source": "shiprocket"})
        locked = get_report(session)
        assert_true(locked["net_sales_source"] == "shopify", "POST settings net_sales_source=shiprocket is ignored in report", locked.get("net_sales_source"))
        assert_true(locked["revenue"]["net_sales"]["amount"] is None, "no Shiprocket net sales fallback after forbidden setting")
        assert_true(locked["profitability"]["net_profit"] is None, "no net_profit computed from Shiprocket proxy")

        # Explicit classification override: a previously non-operating temp expense should enter P&L only after classification.
        temp = request_json(session, "POST", "/expenses", json={
            "date": "2025-06-15",
            "description": "QA finance temporary neutral transfer",
            "amount": 777,
            "source_type": "company_account",
        })
        created_expense_ids.append(temp["id"])
        before_temp_class = get_report(session)["other_expenses"]["amount"]
        assert_true(approx(before_temp_class, 3465), "uncategorized temp expense is excluded before explicit operating classification", before_temp_class)
        request_json(session, "POST", f"/finance/expenses/{temp['id']}/classify", json={"finance_category": "operating"})
        after_temp_class = get_report(session)["other_expenses"]["amount"]
        assert_true(approx(after_temp_class, 3465 + 777), "explicit operating classification increases Other Operating Expenses", after_temp_class)
        request_json(session, "DELETE", f"/expenses/{temp['id']}")
        created_expense_ids.remove(temp["id"])

        # Auto recharge must not count; stale include_in_profit=true must not matter.
        stale = request_json(session, "POST", "/expenses", json={
            "date": "2025-06-16",
            "description": "Shiprocket wallet recharge QA stale include flag",
            "amount": 888,
            "source_type": "company_account",
        })
        created_expense_ids.append(stale["id"])
        if db is not None:
            from bson import ObjectId
            db.expenses.update_one({"_id": ObjectId(stale["id"])}, {"$set": {"include_in_profit": True}, "$unset": {"finance_category": ""}})
        stale_report = get_report(session)
        assert_true(approx(stale_report["other_expenses"]["amount"], 3465), "auto Shiprocket recharge with stale include_in_profit=true remains excluded", stale_report["other_expenses"])
        request_json(session, "DELETE", f"/expenses/{stale['id']}")
        created_expense_ids.remove(stale["id"])

        # Explicit recharge override is allowed, but must be restored afterward.
        expenses = request_json(session, "GET", "/finance/expenses")
        recharge = next((e for e in expenses.get("expenses", []) if e.get("finance_category") in ("shiprocket_recharge", "meta_recharge") and e.get("id") != stale["id"]), None)
        assert_true(recharge is not None, "found existing recharge expense for explicit override test")
        recharge_restore = {"id": recharge["id"], "cat": recharge["finance_category"], "amount": recharge["amount"]}
        request_json(session, "POST", f"/finance/expenses/{recharge['id']}/classify", json={"finance_category": "operating"})
        override_report = get_report(session)
        assert_true(approx(override_report["other_expenses"]["amount"], 3465 + recharge["amount"]), "explicitly reclassified recharge counts as operating override", override_report["other_expenses"])
        request_json(session, "POST", f"/finance/expenses/{recharge['id']}/classify", json={"finance_category": recharge_restore["cat"]})
        recharge_restore = None

        # Regression/read-only endpoints still respond; do not trigger syncs.
        dashboard = request_json(session, "GET", "/dashboard", params={"start": START, "end": END})
        meta = request_json(session, "GET", "/meta/dashboard", params={"start": START, "end": END})
        products = request_json(session, "GET", "/finance/products")
        assert_true("kpis" in dashboard and "shipment_cost" in dashboard, "/api/dashboard responds with Shiprocket metrics", dashboard.keys())
        assert_true("totals" in meta and "base_ad_spend" in meta, "/api/meta/dashboard responds with Meta metrics")
        assert_true("products" in products and "summary" in products, "/api/finance/products responds")

        final_report = get_report(session)
        assert_true(approx(final_report["other_expenses"]["amount"], 3465), "cleanup restored Other Operating Expenses to ₹3,465", final_report["other_expenses"])

        print("\nAPI BUG VERIFICATION PASSED")
        print(json.dumps({
            "other_expenses": final_report["other_expenses"],
            "excluded_cash_movements": final_report.get("excluded_cash_movements"),
            "data_quality": final_report.get("data_quality"),
            "waterfall": final_report["profitability"]["waterfall"],
        }, indent=2, ensure_ascii=False))
    finally:
        if recharge_restore:
            try:
                request_json(session, "POST", f"/finance/expenses/{recharge_restore['id']}/classify", json={"finance_category": recharge_restore["cat"]})
            except Exception as exc:
                print(f"WARN: failed to restore recharge classification: {exc}")
        for eid in list(created_expense_ids):
            try:
                request_json(session, "DELETE", f"/expenses/{eid}")
            except Exception as exc:
                print(f"WARN: failed to delete temp expense {eid}: {exc}")
        try:
            request_json(session, "POST", "/finance/shopify-net-sales", json={"net_sales": None, "source": "shopify"})
        except Exception as exc:
            print(f"WARN: failed to reset Shopify Net Sales to null: {exc}")
        if client:
            client.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)