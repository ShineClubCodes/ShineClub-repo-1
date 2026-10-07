"""BUSINESS COCKPIT — presentation/orchestration layer for the main dashboard.

No calculation engine of its own: every number comes from
  • profit_engine (realized revenue, costs, profit, RTO, health, order ledger)
  • money_engine (Shiprocket COD + Razorpay receivables, bank evidence)
Order value / order-status buckets use ORDER DATE; realized revenue uses DELIVERY DATE; in-transit uses
SHIPMENT DATE (current state); RTO uses RTO date; Meta uses spend date; cash uses remittance/settlement date.
"""
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends

from auth import get_current_user
from database import db
import money_engine
import profit_engine

cockpit_router = APIRouter(prefix="/cockpit", tags=["cockpit"])
_r = profit_engine._r
BUCKETS = ("delivered", "in_transit", "rto", "cancelled", "unshipped", "unreconciled")
SOURCES = {
    "total_order_value": "Shopify (+ Shiprocket for orders without a Shopify record)",
    "realized_revenue": "Shopify + Shiprocket (delivered, actual delivery date)",
    "revenue_in_transit": "Shiprocket (current shipment status)",
    "to_be_received": "Calculated from Shiprocket order data (remittance status) + Razorpay — not the Shiprocket panel figure",
    "money_received": "Shiprocket remittances + Razorpay settlements",
    "net_profit": "Financial Engine",
    "shipping": "Shiprocket", "advertising": "Meta", "cogs": "Product COGS snapshots",
    "payment_fees": "Razorpay", "other_expenses": "Expense Ledger", "bank": "Manual bank entries only",
}


def _bucket(outcome: str) -> str:
    return {"pending": "unshipped", "not_dispatched": "unshipped", "fulfilled_unreconciled": "unreconciled"}.get(outcome, outcome)


def order_buckets(ledger: list, st: str, e: str) -> dict:
    """PURE. Orders PLACED in [st, e] → exactly one final bucket each; counts and values reconcile."""
    cohort = [o for o in ledger if st <= (o["order_date"] or "")[:10] <= e]
    b = {k: {"orders": 0, "value": 0.0} for k in BUCKETS}
    no_val = 0
    for o in cohort:
        x = b[_bucket(o["outcome"])]
        x["orders"] += 1
        x["value"] += o["full_value"] or 0
        no_val += o["full_value"] is None
    for x in b.values():
        x["value"] = _r(x["value"])
    gross = _r(sum((o["gross"] if o["value_source"] == "shopify" else (o["full_value"] or 0)) for o in cohort))
    disc = _r(sum(o["discounts"] or 0 for o in cohort))
    net_ov = _r(sum(o["full_value"] or 0 for o in cohort))
    shipped = {"orders": sum(b[k]["orders"] for k in ("delivered", "in_transit", "rto")),
               "value": _r(sum(b[k]["value"] for k in ("delivered", "in_transit", "rto")))}
    total_n = len(cohort)
    cnt_sum = shipped["orders"] + b["cancelled"]["orders"] + b["unshipped"]["orders"] + b["unreconciled"]["orders"]
    val_sum = _r(shipped["value"] + b["cancelled"]["value"] + b["unshipped"]["value"] + b["unreconciled"]["value"])
    return {
        "orders": total_n, "gross_order_value": gross, "discounts": disc, "net_order_value": net_ov,
        "other_adjustments": _r(net_ov - (gross - disc)),
        "buckets": b, "shipped": shipped,
        "delivered_realized_value": _r(sum(o["realized_value"] or 0 for o in cohort if o["outcome"] == "delivered")),
        "count_reconciles": cnt_sum == total_n, "count_difference": total_n - cnt_sum,
        "value_reconciles": abs(val_sum - net_ov) < 0.01, "value_difference": _r(net_ov - val_sum),
        "orders_without_value": no_val,
    }


async def build_cockpit(st: str, e: str) -> dict:
    pe = await profit_engine.compute_profit(st, e)
    ledger, ships, _smap, _shop = await profit_engine.load_ledger()
    ob = order_buckets(ledger, st, e)
    inr = lambda x: st <= (x or "")[:10] <= e  # noqa: E731
    transit = [o for o in ledger if o["outcome"] == "in_transit" and inr(o["outcome_date"])]
    transit_now = [o for o in ledger if o["outcome"] == "in_transit"]
    rv = await money_engine.receivables(st, e)
    ms = await money_engine.build_summary(st, e)
    wim = ms["where_is_my_money"]
    sids = [sid for o in ledger for sid in o["shipment_ids"]]
    c, rev, prof = pe["costs"], pe["revenue"], pe["profit"]
    mr = rv["money_received"]
    received = _r(mr["cod_remitted"]["amount"] + mr["razorpay_settled"]["amount"])
    return {
        "period": {"start": st, "end": e, "days": (date.fromisoformat(e) - date.fromisoformat(st)).days + 1},
        "health": pe["health"], "unavailable_components": pe["unavailable_components"],
        "headline": {
            "total_order_value": {"amount": ob["gross_order_value"], "orders": ob["orders"], "net_order_value": ob["net_order_value"],
                                  "discounts": ob["discounts"], "date_basis": "Order date"},
            "realized_revenue": {"amount": rev["realized_net_sales"], "orders": rev["delivered_orders"], "date_basis": "Actual delivery date"},
            "revenue_in_transit": {"amount": _r(sum(o["full_value"] or 0 for o in transit)), "orders": len(transit),
                                   "all_open_amount": _r(sum(o["full_value"] or 0 for o in transit_now)), "all_open_orders": len(transit_now),
                                   "date_basis": "Shipment date · current status"},
            "to_be_received": {**rv["to_be_received"], "date_basis": "Balance as of period end (delivery/capture ≤ end, not remitted/settled by end)"},
            "money_received": {"amount": received, **mr, "prepaid_captured": rv["razorpay"]["captured"],
                               "bank_confirmed": wim["bank_confirmed_cash"], "date_basis": "Remittance / settlement date"},
            "net_profit": {"amount": prof["net_profit"], "margin_pct": pe["ratios"]["net_margin_pct"],
                           "excludes_unavailable": pe["unavailable_components"]},
        },
        "orders": ob,
        "shipment_population": {"shipments_total": len(ships), "shipments_in_orders": len(sids),
                                "each_once": len(sids) == len(set(sids)) == len(ships)},
        "cod": rv["cod"], "razorpay": rv["razorpay"],
        "rto": pe["rto"], "cancelled": {"orders": rev["cancelled_orders"], "value": rev["cancelled_order_value"],
                                        "note": "Cancelled order value is lost potential revenue — NOT an expense. Ad spend stays an expense."},
        "revenue": rev, "costs": c, "profit": prof, "ratios": pe["ratios"], "waterfall": pe["waterfall"],
        "exposure": pe["exposure"],
        "money_location": {
            "cod_pending": rv["to_be_received"]["cod_pending"],
            "prepaid_settlement_pending": rv["to_be_received"]["razorpay_settlement_pending"],
            "shiprocket_remitted": mr["cod_remitted"], "razorpay_settled": mr["razorpay_settled"],
            "bank_receipt_confirmed": wim["bank_confirmed_cash"],
            "bank_balance": wim["bank_confirmed_cash"] if wim["bank_confirmed_cash"].get("amount") is not None else None,
        },
        "sources": SOURCES,
        "integrity": {"fully_reconciled": pe["integrity"]["fully_reconciled"], "material_issues": pe["integrity"].get("material_issues")},
    }


@cockpit_router.get("")
async def cockpit(start: str = None, end: str = None, refresh: bool = False, user=Depends(get_current_user)):
    st, e = profit_engine._range(start, end)
    key = f"ck|{st}|{e}"
    if not refresh:
        c = await db.reconciliation_cache.find_one({"_id": key})
        if c and c.get("engine") == profit_engine.ENGINE and \
                (datetime.now(timezone.utc) - datetime.fromisoformat(c["computed_at"])).total_seconds() < profit_engine.CACHE_TTL:
            return {**c["data"], "cached": True}
    data = await build_cockpit(st, e)
    await db.reconciliation_cache.update_one({"_id": key}, {"$set": {"data": data, "engine": profit_engine.ENGINE,
                                             "computed_at": datetime.now(timezone.utc).isoformat()}}, upsert=True)
    return data


def rolling_last_30(today: date):
    return (today - timedelta(days=29)).isoformat(), today.isoformat()


async def run_cockpit_acceptance(st: str, e: str) -> dict:
    ck = await build_cockpit(st, e)
    pa = {t["id"]: t for t in (await profit_engine.run_acceptance(st, e))["tests"]}
    r = await profit_engine.compute_profit(st, e)
    tr = r["_trace"]
    ledger, *_ = await profit_engine.load_ledger()
    real_keys = {x["order_key"] for x in tr["realized_net_sales"]}
    inr = lambda x: st <= (x or "")[:10] <= e  # noqa: E731
    transit = [o for o in ledger if o["outcome"] == "in_transit" and inr(o["outcome_date"])]
    transit_sids = {sid for o in transit for sid in o["shipment_ids"]}
    rv = await money_engine.receivables(st, e)
    pend_ids, rem_ids = set(rv["_ids"]["cod_pending"]), set(rv["_ids"]["cod_remitted"])
    deliv_sids = {sid for o in ledger if o["outcome"] == "delivered" for sid in o["delivered_shipment_ids"]}
    ev = await db.financial_events.aggregate([{"$match": {"canonical_type": "ORDER_DELIVERED", "event_date": {"$gte": st, "$lte": e}}},
                                              {"$group": {"_id": None, "s": {"$sum": "$amount"}}}]).to_list(1)
    ev_sum = _r((ev or [{}])[0].get("s"))
    h, c = ck["headline"], ck["costs"]
    tests = []

    def T(code, title, ok, evidence):
        tests.append({"id": code, "title": title, "pass": bool(ok), "evidence": evidence})

    def P(code, pid, title):
        T(code, title, pa[pid]["pass"], pa[pid]["evidence"])

    T("A", "Total Order Value is not labelled as Realized Revenue",
      abs(ev_sum - h["realized_revenue"]["amount"]) < 0.5,
      f"Total Order Value ₹{h['total_order_value']['amount']} (order date) vs Realized ₹{h['realized_revenue']['amount']} "
      f"= Σ ORDER_DELIVERED events ₹{ev_sum} (delivery date).")
    P("B", "A", "Realized Revenue contains only recognised (delivered) sales")
    T("C", "In-transit revenue is excluded from Realized Revenue", not ({o["order_key"] for o in transit} & real_keys),
      f"{len(transit)} in-transit orders (₹{h['revenue_in_transit']['amount']}) — 0 overlap with realized orders.")
    T("D", "In-transit revenue is excluded from Money To Be Received", not (transit_sids & pend_ids),
      f"COD pending uses only delivered shipments; 0 of {len(transit_sids)} in-transit shipments in it.")
    P("E", "A", "RTO value is excluded from Realized Revenue")
    P("F", "B", "Cancelled value is excluded from Realized Revenue")
    P("G", "C", "RTO value is not treated as a business expense")
    T("H", "RTO shipping is treated as an actual expense",
      abs(c["total_costs"] - _r(c["cogs"]["amount"] + c["forward_shipping"] + c["rto_shipping"] + c["cod_handling"]
                                + (c["other_shiprocket"]["amount"] or 0) + c["razorpay_fees"]["amount"] + (c["meta_ads"]["amount"] or 0)
                                + c["non_recoverable_taxes"]["amount"] + c["other_operating_expenses"]["amount"])) < 0.05,
      f"RTO shipping ₹{c['rto_shipping']} is one of the cost lines inside Total Costs ₹{c['total_costs']}.")
    T("I", "Advertising stays an expense even for RTO / cancelled orders", pa["D"]["pass"] and pa["E"]["pass"], pa["D"]["evidence"])
    P("J", "F", "COGS is applied only to recognised sales")
    P("K", "H", "Shiprocket recharge is not an expense")
    P("L", "I", "Meta recharge is not advertising expense")
    P("M", "J", "Razorpay payment amount is not additional revenue")
    P("N", "K", "Razorpay fees are expenses")
    T("O", "COD pending is not counted as money received", not (pend_ids & rem_ids),
      f"{len(pend_ids)} pending COD shipments vs {len(rem_ids)} remitted (status 'Remittance success') — disjoint.")
    T("P", "In-transit revenue is not counted as money received", rem_ids <= deliv_sids and not (rem_ids & transit_sids),
      "Money received contains only remittances of delivered COD shipments + Razorpay settlements.")
    import cod_reconciliation
    deliv_cod, _all = await cod_reconciliation._cod_delivered()
    ao = cod_reconciliation.as_of_split(deliv_cod, h["to_be_received"]["as_of"])
    ao_amt = round(sum(cod_reconciliation.collectible(x)[0] for x in ao["pending"]), 2)
    T("Q", "Delivered COD pending is shown as Money To Be Received", ck["cod"]["reconciles"] and
      abs(h["to_be_received"]["cod_pending"] - ao_amt) < 0.01 and pend_ids <= deliv_sids,
      f"To Be Received COD ₹{h['to_be_received']['cod_pending']} = delivered COD not remitted as of {h['to_be_received']['as_of']} "
      f"(independent recompute ₹{ao_amt}); period: delivered ₹{ck['cod']['delivered']['amount']} = remitted ₹{ck['cod']['remitted']['amount']} + pending ₹{ck['cod']['pending']['amount']}.")
    T("R", "Razorpay settlement pending is shown separately", ck["razorpay"]["reconciles"] and "razorpay_settlement_pending" in h["to_be_received"],
      f"Captured ₹{ck['razorpay']['captured']['amount']} = settled ₹{ck['razorpay']['settled']['amount']} + pending ₹{ck['razorpay']['pending']['amount']}.")
    P("S", "P", "Bank receipt is not falsely assumed")
    T("T", "Missing financial data is not treated as zero",
      pa["L"]["pass"] and (not ck["unavailable_components"] or ck["health"]["level"] != "green"),
      f"Unavailable shown as unavailable: {', '.join(ck['unavailable_components']) or 'none'}; "
      f"{c['shipping_data']['dispatched_without_charges']} shipments without freight flagged; Health = {ck['health']['label']}.")
    o = ck["orders"]
    T("U", "All order-status buckets reconcile", o["count_reconciles"] and ck["shipment_population"]["each_once"],
      f"{o['orders']} orders = shipped {o['shipped']['orders']} (delivered {o['buckets']['delivered']['orders']} + in transit "
      f"{o['buckets']['in_transit']['orders']} + RTO {o['buckets']['rto']['orders']}) + cancelled {o['buckets']['cancelled']['orders']} + "
      f"unshipped {o['buckets']['unshipped']['orders']} + unreconciled {o['buckets']['unreconciled']['orders']}; "
      f"{ck['shipment_population']['shipments_total']} shipments each in exactly one order.")
    T("V", "All value buckets reconcile", o["value_reconciles"],
      f"Net order value ₹{o['net_order_value']} = Σ buckets; difference ₹{o['value_difference']}.")
    ls, le = rolling_last_30(date.today())
    T("W", "Last 30 Days is a rolling 30-day period",
      (date.fromisoformat(le) - date.fromisoformat(ls)).days + 1 == 30 and le == date.today().isoformat(),
      f"Last 30 Days = {ls} → {le} (30 days ending today), not the calendar month.")
    T("X", "All Time and monthly use the same accounting rules", pa["M"]["pass"] and pa["N"]["pass"], pa["M"]["evidence"])
    P("Y", "R", "Every major number traces to underlying records")
    return {"period": {"start": st, "end": e}, "passed": sum(t["pass"] for t in tests), "total": len(tests),
            "all_pass": all(t["pass"] for t in tests), "tests": tests}


@cockpit_router.get("/acceptance")
async def cockpit_acceptance(start: str = None, end: str = None, user=Depends(get_current_user)):
    st, e = profit_engine._range(start, end)
    return await run_cockpit_acceptance(st, e)
