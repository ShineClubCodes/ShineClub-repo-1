"""Shopify ↔ Shiprocket ORDER-LEVEL reconciliation layer.

Shopify = authoritative for commercial/order financials (net sales, discounts,
refunds, financial/fulfilment status, cancellation). Shiprocket = authoritative
for logistics (shipment status, shipped/delivered/RTO dates, forward/RTO freight,
COD handling fee). Matched per order: Shopify order_number ↔ Shiprocket
external_order_id (Shiprocket channel_order_id for Shopify orders).

Three revenue metrics (never conflated):
  Shopify Net Sales   = Σ Shopify net_sales over ALL orders in range.
  Shipped Sales       = Σ net_sales of orders CONFIRMED SHIPPED by Shiprocket.
  Realized Net Sales  = Σ net_sales of orders passing the CONFIGURABLE realized-sale
                        rule (already net of refunds/reversals).
Realized Net Sales is the revenue basis for the profitability engine.
"""
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Body

from database import db, now_iso
from auth import get_current_user

reconciliation_router = APIRouter(prefix="/recon", tags=["reconciliation"])
SETTINGS_ID = "singleton"
CACHE_TTL = 900

# Shiprocket normalized statuses that mean the parcel has physically shipped (or beyond).
SHIPPED_STATUSES = {"In Transit", "Out for Delivery", "Picked Up", "Delivered",
                    "NDR / Delivery Exception", "Failed Delivery",
                    "RTO Initiated", "RTO In Transit", "RTO Received", "Returned"}
RTO_STATUSES = {"RTO Initiated", "RTO In Transit", "RTO Received"}

# Configurable realized-sale rules. Each returns True when the order counts as realized.
REALIZED_RULES = {
    "delivered": {
        "label": "Delivered only — revenue realized when Shiprocket marks the order Delivered (net of refunds). Cash-basis; most conservative.",
        "fn": lambda f: f["is_delivered"] and not f["is_cancelled"],
    },
    "shipped_excl_rto": {
        "label": "Shipped & not RTO/cancelled — revenue realized once shipped, excluding RTO/cancelled (net of refunds).",
        "fn": lambda f: f["is_shipped"] and not f["is_rto"] and not f["is_cancelled"],
    },
    "ordered_excl_cancel": {
        "label": "All non-cancelled orders (accrual) — revenue for every order except cancelled ones (net of refunds).",
        "fn": lambda f: not f["is_cancelled"],
    },
}
DEFAULT_RULE = "delivered"


async def get_settings():
    s = await db.reconciliation_settings.find_one({"_id": SETTINGS_ID})
    rule = (s or {}).get("realized_rule") or DEFAULT_RULE
    if rule not in REALIZED_RULES:
        rule = DEFAULT_RULE
    return {"realized_rule": rule, "rule_label": REALIZED_RULES[rule]["label"],
            "available_rules": [{"id": k, "label": v["label"]} for k, v in REALIZED_RULES.items()]}


def evaluate_order(rec: dict, sr: dict, rule: str) -> dict:
    """PURE per-order classification. `rec`=Shopify order dict, `sr`=matched Shiprocket
    order dict or None. Returns flags + realized revenue + reconciliation_status."""
    matched = sr is not None
    ns = (sr or {}).get("normalized_status")
    is_shipped = matched and (bool((sr or {}).get("shipped_date")) or ns in SHIPPED_STATUSES)
    is_delivered = matched and ns == "Delivered"
    is_rto = matched and ns in RTO_STATUSES
    is_cancelled = bool(rec.get("cancelled_at")) or (matched and ns == "Cancelled")
    fin = (rec.get("financial_status") or "").lower()
    is_refunded = (rec.get("refunds") or 0) > 0 or fin in ("refunded", "partially_refunded")

    flags = {"is_matched": matched, "is_shipped": is_shipped, "is_delivered": is_delivered,
             "is_rto": is_rto, "is_cancelled": is_cancelled, "is_refunded": is_refunded}

    if not matched:
        status = "unmatched"
    elif is_cancelled:
        status = "cancelled"
    elif is_rto:
        status = "rto"
    elif is_delivered:
        status = "delivered_refunded" if is_refunded else "delivered"
    elif is_shipped:
        status = "in_transit"
    else:
        status = "pending"

    is_realized = REALIZED_RULES[rule]["fn"](flags)
    realized_rev = round(rec.get("net_sales") or 0, 2) if is_realized else 0.0
    return {**flags, "reconciliation_status": status, "is_realized": is_realized,
            "realized_revenue": realized_rev}


def build_reconciliation(shopify_orders: list, sr_by_num: dict, sr_orders: list, rule: str) -> dict:
    """PURE aggregation → per-order rows, funnel (count + ₹) and the 3 revenue metrics."""
    rows = []
    shopify_net = shipped_sales = realized = 0.0
    by = {k: {"orders": 0, "amount": 0.0} for k in
          ("shopify", "matched", "shipped", "delivered", "rto", "cancelled", "refunded", "unmatched", "pending")}
    diff = {"cancelled": 0.0, "rto": 0.0, "refunded_reversals": 0.0, "in_transit_pending": 0.0, "unmatched": 0.0}

    for rec in shopify_orders:
        key = str(rec.get("order_number"))
        sr = sr_by_num.get(key)
        ev = evaluate_order(rec, sr, rule)
        net = round(rec.get("net_sales") or 0, 2)
        shopify_net += net
        by["shopify"]["orders"] += 1; by["shopify"]["amount"] += net
        if ev["is_matched"]:
            by["matched"]["orders"] += 1; by["matched"]["amount"] += net
        else:
            by["unmatched"]["orders"] += 1; by["unmatched"]["amount"] += net
            diff["unmatched"] += net
        if ev["is_shipped"]:
            by["shipped"]["orders"] += 1; by["shipped"]["amount"] += net
            shipped_sales += net
        if ev["is_delivered"]:
            by["delivered"]["orders"] += 1; by["delivered"]["amount"] += net
        if ev["is_rto"]:
            by["rto"]["orders"] += 1; by["rto"]["amount"] += net
            diff["rto"] += net
        if ev["is_cancelled"]:
            by["cancelled"]["orders"] += 1; by["cancelled"]["amount"] += net
            diff["cancelled"] += net
        if ev["is_refunded"]:
            by["refunded"]["orders"] += 1; by["refunded"]["amount"] += net
            diff["refunded_reversals"] += round(rec.get("refunds") or 0, 2)
        if ev["reconciliation_status"] in ("pending", "in_transit"):
            by["pending"]["orders"] += 1; by["pending"]["amount"] += net
            diff["in_transit_pending"] += net
        if ev["is_realized"]:
            realized += ev["realized_revenue"]

        rows.append({
            "shopify_order_id": rec.get("shopify_order_id"), "order_number": rec.get("order_number"),
            "name": rec.get("name"), "shopify_order_date": rec.get("order_date"),
            "gross_sales": rec.get("gross_sales"), "discounts": rec.get("discounts"),
            "refunds": rec.get("refunds"), "net_sales": net,
            "financial_status": rec.get("financial_status"), "fulfillment_status": rec.get("fulfillment_status"),
            "cancelled_at": rec.get("cancelled_at"),
            "line_items": rec.get("line_items"),
            "shiprocket_channel_order_id": (sr or {}).get("external_order_id"),
            "shiprocket_order_id": (sr or {}).get("shiprocket_order_id"),
            "shipment_id": (sr or {}).get("shipment_id"),
            "shipment_status": (sr or {}).get("normalized_status"),
            "shipped_date": (sr or {}).get("shipped_date"), "delivered_date": (sr or {}).get("delivered_date"),
            "rto_status": (sr or {}).get("rto_status"), "rto_date": (sr or {}).get("rto_received_date") or (sr or {}).get("rto_initiated_date"),
            "forward_freight": (sr or {}).get("forward_freight"), "rto_freight": (sr or {}).get("rto_freight"),
            "cod_handling_fee": (sr or {}).get("cod_fee"),
            "reconciliation_status": ev["reconciliation_status"], "is_realized": ev["is_realized"],
            **{k: ev[k] for k in ("is_matched", "is_shipped", "is_delivered", "is_rto", "is_cancelled", "is_refunded")},
        })

    funnel = [
        {"stage": "Shopify Orders", **_r(by["shopify"])},
        {"stage": "Shiprocket Orders", "orders": len(sr_orders), "amount": None},
        {"stage": "Matched Orders", **_r(by["matched"])},
        {"stage": "Shipped", **_r(by["shipped"])},
        {"stage": "Delivered", **_r(by["delivered"])},
        {"stage": "RTO", **_r(by["rto"])},
        {"stage": "Cancelled", **_r(by["cancelled"])},
        {"stage": "Refunded", **_r(by["refunded"])},
    ]
    shopify_net = round(shopify_net, 2)
    shipped_sales = round(shipped_sales, 2)
    realized = round(realized, 2)
    return {
        "rule": rule, "rule_label": REALIZED_RULES[rule]["label"],
        "metrics": {
            "shopify_net_sales": shopify_net,
            "shipped_sales": shipped_sales,
            "realized_net_sales": realized,
        },
        "difference_explained": {
            "shopify_minus_realized": round(shopify_net - realized, 2),
            "components": {k: round(v, 2) for k, v in diff.items()},
            "note": "Shopify Net Sales − Realized Net Sales is explained by cancelled + RTO + in-transit/pending + unmatched (+ refund reversals already netted into each order's net_sales).",
        },
        "funnel": funnel,
        "counts": {k: v["orders"] for k, v in by.items()},
        "rows": rows,
    }


def _r(d):
    return {"orders": d["orders"], "amount": round(d["amount"], 2)}


# --------------------------------------------------------------------------- #
async def _load_and_build(start_iso: str, end_iso: str, rule: str):
    from shopify_integration import fetch_orders
    shopify_orders = await fetch_orders(start_iso, end_iso)
    if shopify_orders is None:
        return None
    next_day = (date.fromisoformat(end_iso) + timedelta(days=1)).isoformat()
    sr_orders = await db.orders.find(
        {"source_system": "shiprocket", "order_date": {"$gte": start_iso, "$lt": next_day}},
        {"raw_payload": 0}).to_list(200000)
    sr_by_num = {str(o.get("external_order_id")): o for o in sr_orders}
    return build_reconciliation(shopify_orders, sr_by_num, sr_orders, rule)


async def compute_reconciliation(start_iso: str, end_iso: str, force: bool = False, persist: bool = True):
    s = await get_settings()
    rule = s["realized_rule"]
    key = f"{start_iso}|{end_iso}|{rule}"
    if not force:
        cached = await db.reconciliation_cache.find_one({"_id": key})
        if cached and "rows" in (cached.get("data") or {}):
            try:
                if (datetime.now(timezone.utc) - datetime.fromisoformat(cached["computed_at"])).total_seconds() < CACHE_TTL:
                    return {**cached["data"], "available": True, "cached": True, "computed_at": cached["computed_at"]}
            except Exception:
                pass
    built = await _load_and_build(start_iso, end_iso, rule)
    if built is None:
        return {"available": False, "reason": "Shopify not connected — order-level reconciliation unavailable.",
                "metrics": {"shopify_net_sales": None, "shipped_sales": None, "realized_net_sales": None}}
    computed_at = datetime.now(timezone.utc).isoformat()
    await db.reconciliation_cache.update_one({"_id": key},
        {"$set": {"_id": key, "data": built, "rows_count": len(built["rows"]), "computed_at": computed_at}}, upsert=True)
    if persist:
        for row in built["rows"]:
            await db.order_reconciliation.update_one(
                {"shopify_order_id": row["shopify_order_id"]},
                {"$set": {**row, "period_start": start_iso, "period_end": end_iso,
                          "rule": rule, "updated_at": now_iso()}}, upsert=True)
    return {**built, "available": True, "cached": False, "computed_at": computed_at}


async def get_realized_net_sales(start_iso: str, end_iso: str):
    """Revenue basis for the profitability engine = Realized Net Sales (order-level)."""
    r = await compute_reconciliation(start_iso, end_iso, persist=False)
    if not r.get("available"):
        return {"available": False, "realized_net_sales": None, "reason": r.get("reason"),
                "method": "reconciliation_unavailable"}
    m = r["metrics"]
    return {"available": True, "realized_net_sales": m["realized_net_sales"],
            "shopify_net_sales": m["shopify_net_sales"], "shipped_sales": m["shipped_sales"],
            "rule": r["rule"], "rule_label": r["rule_label"],
            "difference_explained": r["difference_explained"], "method": "order_level_realized"}


def _default_range(start, end):
    today = date.today()
    e = end or today.isoformat()
    st = start or (today - timedelta(days=364)).isoformat()
    return st, e


@reconciliation_router.get("/settings")
async def read_settings(user=Depends(get_current_user)):
    return await get_settings()


@reconciliation_router.post("/settings")
async def update_settings(payload: dict = Body(...), user=Depends(get_current_user)):
    rule = payload.get("realized_rule")
    if rule not in REALIZED_RULES:
        rule = DEFAULT_RULE
    await db.reconciliation_settings.update_one({"_id": SETTINGS_ID},
        {"$set": {"realized_rule": rule, "updated_at": now_iso()}}, upsert=True)
    await db.reconciliation_cache.delete_many({})   # rule changed → invalidate
    return await get_settings()


@reconciliation_router.get("/summary")
async def summary(start: str = None, end: str = None, refresh: bool = False, user=Depends(get_current_user)):
    st, e = _default_range(start, end)
    r = await compute_reconciliation(st, e, force=refresh)
    r.pop("rows", None)
    r["period"] = {"start": st, "end": e}
    return r


@reconciliation_router.get("/orders")
async def orders(start: str = None, end: str = None, status: str = None, refresh: bool = False,
                 user=Depends(get_current_user)):
    st, e = _default_range(start, end)
    r = await compute_reconciliation(st, e, force=refresh)
    if not r.get("available"):
        return {"available": False, "reason": r.get("reason"), "rows": []}
    rows = r["rows"]
    if status:
        rows = [x for x in rows if x["reconciliation_status"] == status]
    return {"available": True, "rule": r["rule"], "rule_label": r["rule_label"],
            "count": len(rows), "rows": rows[:3000], "period": {"start": st, "end": e}}
