#!/usr/bin/env python3
"""Focused API verification for iteration 19 shipped financial-value bug."""
import json
import math
import os
import sys
import time
from collections import Counter, defaultdict

import requests


BASE = os.environ.get("API_BASE", "https://bi-dashboard-44--353jhr33.preview.emergentagent.com/api").rstrip("/")
EMAIL = os.environ.get("TEST_EMAIL", "shop.shineclub@gmail.com")
PASSWORD = os.environ.get("TEST_PASSWORD", "ShineClub@2026")
START = "2024-01-01"
END = "2026-12-31"
OUT = "/app/test_reports/bug_verification_19_api_results.json"


def ok_range(v, lo, hi):
    try:
        return lo <= float(v) <= hi
    except Exception:
        return False


def get_path(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def record(results, name, passed, detail=None):
    results["checks"].append({"name": name, "passed": bool(passed), "detail": detail})
    print(("PASS" if passed else "FAIL") + f" - {name}: {detail}")


def main():
    results = {"base": BASE, "checks": [], "snapshots": {}, "errors": []}
    s = requests.Session()
    try:
        r = s.post(f"{BASE}/auth/login", json={"email": EMAIL, "password": PASSWORD}, timeout=30)
        results["snapshots"]["login_status"] = r.status_code
        record(results, "login", r.status_code == 200, r.text[:300])
        if r.status_code != 200:
            raise RuntimeError("login failed")

        params = {"start": START, "end": END}
        pop_resp = s.get(f"{BASE}/recon/population/summary", params=params, timeout=120)
        results["snapshots"]["population_status"] = pop_resp.status_code
        record(results, "population summary 200", pop_resp.status_code == 200, pop_resp.text[:300])
        pop = pop_resp.json()
        results["snapshots"]["population"] = {
            "population": pop.get("population"),
            "sales": pop.get("sales"),
            "value_reconciliation": pop.get("value_reconciliation"),
            "data_quality": pop.get("data_quality"),
            "reconciliation_identity": pop.get("reconciliation_identity"),
            "cached": pop.get("cached"),
        }

        vr = pop.get("value_reconciliation") or {}
        dq = pop.get("data_quality") or {}
        population = pop.get("population") or {}
        sales = pop.get("sales") or {}

        record(results, "primary unavailable is zero", vr.get("shipped_financial_value_unavailable") == 0 and dq.get("shipped_financial_value_unavailable") == 0, {"vr": vr.get("shipped_financial_value_unavailable"), "dq": dq.get("shipped_financial_value_unavailable")})
        record(results, "all shipped have financial value", vr.get("shipped_with_financial_value") == vr.get("total_shipped_shipments") == population.get("shipped_orders"), {"with": vr.get("shipped_with_financial_value"), "total": vr.get("total_shipped_shipments"), "shipped_orders": population.get("shipped_orders")})
        required_vr = ["shopify_shiprocket_reconciled", "shiprocket_only", "shopify_only", "shopify_shiprocket_conflict", "duplicate_suppressed", "neither_source_available", "value_from_shopify", "value_from_shiprocket", "value_reconciled_both"]
        record(results, "value reconciliation breakdown keys present", all(k in vr for k in required_vr), {k: vr.get(k) for k in required_vr})
        record(results, "neither source available is zero", vr.get("neither_source_available") == 0, vr.get("neither_source_available"))
        record(results, "reconciled plus source-only covers shipped", (vr.get("shopify_shiprocket_reconciled", 0) + vr.get("shopify_only", 0) + vr.get("shiprocket_only", 0) + vr.get("shopify_shiprocket_conflict", 0)) == vr.get("shipped_with_financial_value"), vr)
        record(results, "shipped sales positive plausible", ok_range(sales.get("shipped_sales"), 600000, 900000), sales.get("shipped_sales"))

        record(results, "full population no 373 regression", ok_range(population.get("total_shipments"), 900, 1100) and not ok_range(population.get("total_shipments"), 350, 390), population)
        record(results, "population expected shipped/delivered/rto/cancelled/pending ranges", ok_range(population.get("shipped_orders"), 700, 850) and ok_range(population.get("delivered_orders"), 480, 600) and ok_range(population.get("rto_orders"), 140, 210) and ok_range(population.get("cancelled_before_dispatch"), 120, 180) and ok_range(population.get("unshipped_pending"), 20, 70), population)
        record(results, "unmatched shipments small", ok_range(population.get("unmatched_shipments"), 0, 60), population.get("unmatched_shipments"))
        record(results, "population reconciliation identity true", get_path(pop, "reconciliation_identity.reconciles") is True, pop.get("reconciliation_identity"))

        ship_resp = s.get(f"{BASE}/recon/population/shipments", params={**params, "bucket": "shipped"}, timeout=120)
        results["snapshots"]["shipments_status"] = ship_resp.status_code
        record(results, "shipped shipments endpoint 200", ship_resp.status_code == 200, ship_resp.text[:300])
        ship = ship_resp.json()
        rows = ship.get("rows") or []
        count = ship.get("count")
        results["snapshots"]["shipments"] = {"count": count, "sample": rows[:3]}
        record(results, "shipped rows count matches summary", count == population.get("shipped_orders") == vr.get("total_shipped_shipments"), {"endpoint_count": count, "summary": population.get("shipped_orders")})
        required_row_fields = ["shopify_value", "shiprocket_value", "sales_value", "value_source", "channel_order_id", "reconciliation_status", "is_duplicate"]
        record(results, "row financial fields present", bool(rows) and all(k in rows[0] for k in required_row_fields), rows[0] if rows else None)
        unavailable_rows = [r for r in rows if r.get("sales_value") is None or r.get("value_source") == "unavailable" or r.get("reconciliation_status") == "unavailable"]
        record(results, "no shipped row unavailable", len(unavailable_rows) == 0, {"unavailable_count": len(unavailable_rows), "sample": unavailable_rows[:3]})
        source_counts = Counter(r.get("value_source") for r in rows)
        recon_counts = Counter(r.get("reconciliation_status") for r in rows)
        results["snapshots"]["shipments"]["value_source_counts"] = dict(source_counts)
        results["snapshots"]["shipments"]["reconciliation_status_counts"] = dict(recon_counts)
        record(results, "previously-unmatched style Shiprocket-only values present", source_counts.get("shiprocket_only", 0) >= 1, dict(source_counts))

        dedup_sum = round(sum(float(r.get("sales_value") or 0) for r in rows if not r.get("is_duplicate")), 2)
        duplicate_rows = [r for r in rows if r.get("is_duplicate")]
        record(results, "deduped row sum equals shipped sales", math.isclose(dedup_sum, float(sales.get("shipped_sales") or 0), abs_tol=1.0), {"dedup_sum": dedup_sum, "summary_shipped_sales": sales.get("shipped_sales"), "duplicate_rows": len(duplicate_rows), "duplicate_suppressed_summary": vr.get("duplicate_suppressed")})
        # Detect actual order keys with repeated rows; this proves multiple shipments are not counted twice when present.
        by_key = defaultdict(list)
        for r0 in rows:
            key = r0.get("channel_order_id") or f"sr:{r0.get('sr_order_id')}"
            by_key[key].append(r0)
        repeated_keys = {k: len(v) for k, v in by_key.items() if k and len(v) > 1}
        record(results, "duplicate repeated orders suppressed when present", len(duplicate_rows) == sum(max(0, n - 1) for n in repeated_keys.values()) == vr.get("duplicate_suppressed", 0), {"repeated_keys_count": len(repeated_keys), "duplicate_rows": len(duplicate_rows), "summary": vr.get("duplicate_suppressed")})

        prog_resp = s.get(f"{BASE}/recon/population/enrich/progress", timeout=30)
        record(results, "enrich progress endpoint 200", prog_resp.status_code == 200, prog_resp.text[:300])
        prog = prog_resp.json()
        results["snapshots"]["enrich_progress_before"] = prog
        record(results, "enrichment completed/not running", prog.get("running") is False and int(prog.get("done") or 0) == int(prog.get("total") or 0) and int(prog.get("total") or 0) >= 900, prog)
        post_resp = s.post(f"{BASE}/recon/population/enrich", params={"background": "true"}, timeout=30)
        record(results, "enrich start accepted", post_resp.status_code == 200 and post_resp.json().get("status") in ("started", "already_running"), post_resp.text[:300])
        time.sleep(1)
        prog2_resp = s.get(f"{BASE}/recon/population/enrich/progress", timeout=30)
        results["snapshots"]["enrich_progress_after"] = prog2_resp.json() if prog2_resp.status_code == 200 else prog2_resp.text[:300]

        fin_resp = s.get(f"{BASE}/finance/report", params=params, timeout=120)
        record(results, "finance report 200", fin_resp.status_code == 200, fin_resp.text[:300])
        fin = fin_resp.json()
        results["snapshots"]["finance_keys"] = list(fin.keys())
        ship_fin = get_path(fin, "shipping") or get_path(fin, "profitability.shipping") or {}
        prof = fin.get("profitability") or {}
        ship_recon = fin.get("shipping_reconciliation") or {}
        results["snapshots"]["finance_shipping"] = {"shipping": ship_fin, "shipping_reconciliation": ship_recon, "profitability": prof}
        fwd = get_path(fin, "shipping.forward.amount") or ship_recon.get("forward_shipping_cost")
        rto = get_path(fin, "shipping.rto.amount") or ship_recon.get("rto_shipping_cost")
        total = get_path(fin, "shipping.total.amount") or ship_recon.get("total_shipping_cost")
        cod_fee = prof.get("cod_handling_fee")
        record(results, "finance shipping regression ranges", ok_range(fwd, 115000, 116500) and ok_range(rto, 16000, 16500) and ok_range(total, 131000, 132500), {"forward": fwd, "rto": rto, "total": total})
        record(results, "finance shipping reconciliation diff zero", ship_recon.get("difference_unreconciled") in (0, 0.0) and ship_recon.get("reconciled") is True, ship_recon)
        record(results, "COD handling fee separate once", ok_range(cod_fee, 28900, 29200), cod_fee)
        record(results, "finance net_sales_method order_level_realized", fin.get("net_sales_method") == "order_level_realized", fin.get("net_sales_method"))

        dash_resp = s.get(f"{BASE}/dashboard", params=params, timeout=120)
        record(results, "dashboard 200", dash_resp.status_code == 200, dash_resp.text[:300])
        dash = dash_resp.json()
        kpis = dash.get("kpis") or {}
        results["snapshots"]["dashboard_kpis_shipping"] = {"forward_shipping": kpis.get("forward_shipping"), "rto_charge": kpis.get("rto_charge"), "total_shipping": kpis.get("total_shipping")}
        record(results, "dashboard shipping equals finance", math.isclose(float(kpis.get("forward_shipping") or 0), float(fwd or 0), abs_tol=1) and math.isclose(float(kpis.get("rto_charge") or 0), float(rto or 0), abs_tol=1) and math.isclose(float(kpis.get("total_shipping") or 0), float(total or 0), abs_tol=1), {**results["snapshots"]["dashboard_kpis_shipping"], "finance_total": total})

        recon_resp = s.get(f"{BASE}/recon/summary", params=params, timeout=120)
        record(results, "recon summary 200", recon_resp.status_code == 200, recon_resp.text[:300])
        recon = recon_resp.json()
        results["snapshots"]["recon_summary"] = {"available": recon.get("available"), "metrics": recon.get("metrics"), "funnel_len": len(recon.get("funnel") or []), "rule": recon.get("rule")}
        metrics = recon.get("metrics") or {}
        record(results, "recon summary 3 metrics and funnel", recon.get("available") is True and all(k in metrics for k in ("shopify_net_sales", "shipped_sales", "realized_net_sales")) and len(recon.get("funnel") or []) >= 3, results["snapshots"]["recon_summary"])

    except Exception as e:
        results["errors"].append(repr(e))
        print(f"ERROR: {e!r}")
    finally:
        results["passed"] = all(c["passed"] for c in results["checks"]) and not results["errors"]
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2, sort_keys=True)
        print(f"Wrote {OUT}; overall passed={results['passed']}")
    return 0 if results["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())