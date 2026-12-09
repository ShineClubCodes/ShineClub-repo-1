#!/usr/bin/env python3
"""Focused verification for financial-dashboard classification/no-fallback bug."""
import json
import math
import os
import sys

import requests


BASE_URL = os.environ.get("TEST_BASE_URL", "https://bi-dashboard-44--353jhr33.preview.emergentagent.com")
API = f"{BASE_URL.rstrip('/')}/api"
EMAIL = os.environ.get("TEST_ADMIN_EMAIL", "shop.shineclub@gmail.com")
PASSWORD = os.environ.get("TEST_ADMIN_PASSWORD", "ShineClub@2026")
START = "2024-01-01"
END = "2026-12-31"


def assert_true(condition, message):
    if not condition:
        raise AssertionError(message)


def amount_close(a, b, tol=0.05):
    return a is not None and b is not None and abs(float(a) - float(b)) <= tol


def warning_types(report):
    return {w.get("type") for w in report.get("warnings", [])}


def main():
    s = requests.Session()
    print(f"Using API: {API}")
    login = s.post(f"{API}/auth/login", json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    print("login", login.status_code)
    assert_true(login.status_code == 200, f"login failed: {login.text[:500]}")

    results = {"base_url": BASE_URL, "checks": []}

    def record(name, ok, details=None):
        results["checks"].append({"name": name, "ok": bool(ok), "details": details or {}})
        print(("PASS" if ok else "FAIL"), name, json.dumps(details or {}, default=str)[:1000])

    shiprocket_id = None
    shiprocket_original_cat = None

    try:
        # Force the intended authoritative state before testing the no-fallback contract.
        reset = s.post(f"{API}/finance/shopify-net-sales", json={"net_sales": None, "source": "shopify"}, timeout=30)
        assert_true(reset.status_code == 200, f"initial Shopify reset failed: {reset.text[:500]}")

        expenses_resp = s.get(f"{API}/finance/expenses", timeout=30)
        assert_true(expenses_resp.status_code == 200, f"expenses failed: {expenses_resp.text[:500]}")
        expenses = expenses_resp.json()
        cats = expenses.get("by_category", {})
        operating_total = expenses.get("operating_total")
        expected_cats = {"inventory_purchase", "shiprocket_recharge", "meta_recharge", "operating", "other"}
        present_cats = set(cats.keys())
        only_operating_included = all(
            (e.get("finance_category") == "operating") == bool(e.get("include_in_profit"))
            for e in expenses.get("expenses", [])
        )
        record(
            "expense categories and include flags",
            expected_cats.issubset(present_cats) and only_operating_included and operating_total < 10000,
            {"present_cats": sorted(present_cats), "operating_total": operating_total, "only_operating_included": only_operating_included},
        )

        for e in expenses.get("expenses", []):
            if e.get("finance_category") == "shiprocket_recharge":
                shiprocket_id = e["id"]
                shiprocket_original_cat = e.get("finance_category")
                shiprocket_amount = e.get("amount") or 0
                break
        assert_true(shiprocket_id, "no shiprocket_recharge expense available for reclassification test")

        report_resp = s.get(f"{API}/finance/report", params={"start": START, "end": END}, timeout=60)
        assert_true(report_resp.status_code == 200, f"report failed: {report_resp.text[:500]}")
        report = report_resp.json()
        other = report.get("other_expenses", {})
        excl = other.get("excluded_cash_movements", {})
        top_excl = report.get("excluded_cash_movements", {})
        wtypes = warning_types(report)
        record(
            "report operating-only other expenses and cash-movement exclusions",
            amount_close(other.get("amount"), operating_total)
            and other.get("amount", 0) < 10000
            and {"inventory_purchase", "shiprocket_recharge", "meta_recharge", "other"}.issubset(set(excl.keys()) | set(top_excl.keys()))
            and {"cash_movements_excluded", "expense_classification_incomplete"}.issubset(wtypes),
            {"other_expenses": other, "top_excluded_cash_movements": top_excl, "warnings": sorted(wtypes)},
        )

        rev_ns = report.get("revenue", {}).get("net_sales", {})
        profit = report.get("profitability", {})
        no_shopify_ok = (
            report.get("net_sales_source") == "shopify"
            and rev_ns.get("amount") is None
            and rev_ns.get("available") is False
            and report.get("data_quality") == "INCOMPLETE"
            and profit.get("contribution_profit") is None
            and profit.get("net_profit") is None
            and profit.get("net_profit_note")
            and "shopify_net_sales_unavailable" in wtypes
            and rev_ns.get("shiprocket_proxy") not in (None, 0)
        )
        record(
            "Shopify unset withholds Net Sales/Profit and shows Shiprocket proxy only",
            no_shopify_ok,
            {"net_sales": rev_ns, "data_quality": report.get("data_quality"), "profitability": {k: profit.get(k) for k in ["contribution_profit", "net_profit", "net_profit_note"]}, "warnings": sorted(wtypes)},
        )

        waterfall_net_profit = next((w for w in profit.get("waterfall", []) if w.get("label") == "Net Profit"), None)
        derived_profit_hidden_ok = waterfall_net_profit is None or waterfall_net_profit.get("amount") in (None, 0)
        derived_profit_hidden_ok = derived_profit_hidden_ok and report.get("metrics", {}).get("profit_per_order", {}).get("value") is None
        record(
            "all derived profit displays are withheld when Shopify Net Sales unavailable",
            derived_profit_hidden_ok,
            {"waterfall_net_profit": waterfall_net_profit, "profit_per_order": report.get("metrics", {}).get("profit_per_order")},
        )

        # Verify setting Shopify Net Sales makes profit numeric and formulas use the provided Shopify value.
        set_resp = s.post(f"{API}/finance/shopify-net-sales", json={"net_sales": 758958, "source": "shopify"}, timeout=30)
        assert_true(set_resp.status_code == 200, f"set Shopify failed: {set_resp.text[:500]}")
        report2_resp = s.get(f"{API}/finance/report", params={"start": START, "end": END}, timeout=60)
        assert_true(report2_resp.status_code == 200, f"report2 failed: {report2_resp.text[:500]}")
        report2 = report2_resp.json()
        p2 = report2.get("profitability", {})
        expected_contrib = round(
            758958
            - (report2.get("cogs", {}).get("amount") or 0)
            - (report2.get("shipping", {}).get("forward", {}).get("amount") or 0)
            - (report2.get("shipping", {}).get("rto", {}).get("amount") or 0)
            - (report2.get("advertising", {}).get("total_ad_cost") or 0)
            - (report2.get("gateway_fees", {}).get("used_in_pl") or 0),
            2,
        )
        expected_profit = round(expected_contrib - (report2.get("other_expenses", {}).get("amount") or 0), 2)
        report2_ok = (
            report2.get("revenue", {}).get("net_sales", {}).get("amount") == 758958
            and report2.get("revenue", {}).get("net_sales", {}).get("available") is True
            and report2.get("data_quality") == "PARTIALLY RECONCILED"
            and amount_close(p2.get("contribution_profit"), expected_contrib)
            and amount_close(p2.get("net_profit"), expected_profit)
            and report2.get("metrics", {}).get("aov", {}).get("value") is not None
            and report2.get("metrics", {}).get("mer", {}).get("value") is not None
        )
        record(
            "Shopify value drives numeric profit and metrics",
            report2_ok,
            {"net_sales": report2.get("revenue", {}).get("net_sales"), "data_quality": report2.get("data_quality"), "expected_contribution": expected_contrib, "actual_contribution": p2.get("contribution_profit"), "expected_net_profit": expected_profit, "actual_net_profit": p2.get("net_profit"), "metrics": report2.get("metrics", {})},
        )

        # Double-count prevention: ad spend should be Meta total once, recharges excluded; shipping actuals once.
        ad_total = report2.get("advertising", {}).get("total_ad_cost")
        ad_in_profit = p2.get("advertising")
        double_count_ok = amount_close(ad_total, ad_in_profit) and amount_close(
            report2.get("shipping", {}).get("forward", {}).get("amount"), p2.get("forward_shipping")
        ) and amount_close(report2.get("shipping", {}).get("rto", {}).get("amount"), p2.get("rto_shipping"))
        record(
            "advertising/shipping/COGS counted once from authoritative sources",
            double_count_ok,
            {"advertising_total": ad_total, "profit_advertising": ad_in_profit, "shipping": report2.get("shipping"), "profitability_shipping": {"forward": p2.get("forward_shipping"), "rto": p2.get("rto_shipping")}, "cogs": report2.get("cogs", {}).get("amount")},
        )

        # Reclassification override: shiprocket recharge becomes operating when explicitly classified, then restore.
        class_resp = s.post(f"{API}/finance/expenses/{shiprocket_id}/classify", json={"finance_category": "operating"}, timeout=30)
        assert_true(class_resp.status_code == 200, f"classify to operating failed: {class_resp.text[:500]}")
        exp_after = s.get(f"{API}/finance/expenses", timeout=30).json()
        op_after = exp_after.get("operating_total")
        reclass_ok = amount_close(op_after, operating_total + shiprocket_amount)
        record(
            "explicit reclassification override includes Shiprocket recharge in profit",
            reclass_ok,
            {"before_operating_total": operating_total, "shiprocket_amount": shiprocket_amount, "after_operating_total": op_after, "classify_response": class_resp.json()},
        )

        restore_resp = s.post(f"{API}/finance/expenses/{shiprocket_id}/classify", json={"finance_category": "shiprocket_recharge"}, timeout=30)
        assert_true(restore_resp.status_code == 200, f"restore classify failed: {restore_resp.text[:500]}")
        exp_restored = s.get(f"{API}/finance/expenses", timeout=30).json()
        record(
            "reclassification restore excludes Shiprocket recharge from profit",
            amount_close(exp_restored.get("operating_total"), operating_total),
            {"restored_operating_total": exp_restored.get("operating_total"), "restore_response": restore_resp.json()},
        )

        dash = s.get(f"{API}/dashboard", params={"start": START, "end": END}, timeout=60)
        assert_true(dash.status_code == 200, f"dashboard failed: {dash.text[:500]}")
        dashj = dash.json()
        meta = s.get(f"{API}/meta/dashboard", timeout=60)
        assert_true(meta.status_code == 200, f"meta dashboard failed: {meta.text[:500]}")
        metaj = meta.json()
        products = s.get(f"{API}/finance/products", timeout=60)
        assert_true(products.status_code == 200, f"finance products failed: {products.text[:500]}")
        record(
            "regression endpoints still respond with expected operational totals",
            dashj.get("shipment_cost", {}).get("total_shipments", 0) >= 900
            and dashj.get("shipment_cost", {}).get("total_actual_shipment_cost", 0) > 150000
            and dashj.get("rto", {}).get("total_rto_cost", 0) > 30000
            and metaj.get("base_ad_spend", 0) > 150000
            and "products" in products.json(),
            {"dashboard": {"total_shipments": dashj.get("shipment_cost", {}).get("total_shipments"), "total_shipment_cost": dashj.get("shipment_cost", {}).get("total_actual_shipment_cost"), "rto_cost_total": dashj.get("rto", {}).get("total_rto_cost")}, "meta_base_ad_spend": metaj.get("base_ad_spend"), "products_summary": products.json().get("summary")},
        )

        # Important edge: prove whether legacy shiprocket source can still silently fall back if enabled via API.
        settings_ship = s.post(f"{API}/finance/settings", json={"net_sales_source": "shiprocket", "shopify_net_sales": None}, timeout=30)
        assert_true(settings_ship.status_code == 200, f"shiprocket settings post failed: {settings_ship.text[:500]}")
        fallback_report = s.get(f"{API}/finance/report", params={"start": START, "end": END}, timeout=60).json()
        fallback_detected = (
            fallback_report.get("net_sales_source") == "shiprocket"
            and fallback_report.get("revenue", {}).get("net_sales", {}).get("amount") == fallback_report.get("revenue", {}).get("net_sales", {}).get("shiprocket_proxy")
            and fallback_report.get("profitability", {}).get("net_profit") is not None
        )
        record(
            "no hidden Shiprocket Net Sales fallback remains",
            not fallback_detected,
            {"fallback_detected": fallback_detected, "net_sales_source": fallback_report.get("net_sales_source"), "net_sales": fallback_report.get("revenue", {}).get("net_sales"), "net_profit": fallback_report.get("profitability", {}).get("net_profit"), "data_quality": fallback_report.get("data_quality")},
        )

        results["all_ok"] = all(c["ok"] for c in results["checks"])
        print("RESULT_JSON", json.dumps(results, indent=2, default=str))
        return 0 if results["all_ok"] else 2
    finally:
        # Leave the environment as requested: Shopify unset and authoritative source restored.
        try:
            if shiprocket_id and shiprocket_original_cat:
                s.post(f"{API}/finance/expenses/{shiprocket_id}/classify", json={"finance_category": shiprocket_original_cat}, timeout=30)
            s.post(f"{API}/finance/shopify-net-sales", json={"net_sales": None, "source": "shopify"}, timeout=30)
        except Exception as exc:  # pragma: no cover - cleanup best effort
            print(f"cleanup warning: {exc}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())