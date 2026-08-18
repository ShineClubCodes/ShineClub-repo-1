"""ShineClub business dashboard — REAL data (Shiprocket orders + Expense Tracker).

Single source of truth for orders/fulfilment is Shiprocket. Expenses come from
the Native AI Expense Tracker. No mock/seed data, no customer PII.
"""
from collections import defaultdict
from datetime import timedelta, date

from fastapi import APIRouter, Depends

from database import db
from auth import get_current_user
from shiprocket_integration import RTO_STATUSES

dashboard_router = APIRouter(prefix="/dashboard", tags=["dashboard"])

AD_CAT = "Marketing & Advertising"
SHIP_CAT = "Shipping & Logistics"
COGS_CAT = "Inventory / Raw Material"


def _daterange(start: date, end: date):
    return [(start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]


def _day(v):
    return str(v)[:10] if v else None


async def get_dashboard(start: date, end: date) -> dict:
    dates = _daterange(start, end)
    next_day = (end + timedelta(days=1)).isoformat()
    orders = await db.orders.find(
        {"source_system": "shiprocket",
         "order_date": {"$gte": start.isoformat(), "$lt": next_day}},
        {"raw_payload": 0}).to_list(50000)
    expenses = await db.expenses.find(
        {"date": {"$gte": start.isoformat(), "$lte": end.isoformat()}}).to_list(20000)
    connected = bool(await db.shiprocket_config.find_one({"_id": "singleton"}))
    has_orders = len(orders) > 0

    # ---- sales ----
    total_orders = len(orders)
    total_quantity = sum(int(o.get("quantity") or 0) for o in orders)
    gross_revenue = round(sum(o.get("subtotal") or 0 for o in orders), 2)
    total_discounts = round(sum(o.get("discount") or 0 for o in orders), 2)
    net_revenue = round(sum(o.get("net_revenue") or 0 for o in orders), 2)
    aov = round(net_revenue / total_orders, 2) if total_orders else None

    # ---- fulfilment buckets ----
    buckets = defaultdict(int)
    for o in orders:
        buckets[o.get("normalized_status") or "Other"] += 1

    def b(*names):
        return sum(buckets.get(n, 0) for n in names)

    rto_total = b(*RTO_STATUSES)
    fulfilment = {
        "pending": buckets.get("Pending", 0),
        "processing": b("Processing", "Pickup Pending"),
        "picked_up": buckets.get("Picked Up", 0),
        "in_transit": buckets.get("In Transit", 0),
        "delivered": buckets.get("Delivered", 0),
        "cancelled": buckets.get("Cancelled", 0),
        "rto": rto_total,
        "rto_received": buckets.get("RTO Received", 0),
        "ndr_failed": b("NDR / Delivery Exception", "Failed Delivery"),
        "returned": buckets.get("Returned", 0),
    }
    rto = {
        "total": rto_total,
        "initiated": buckets.get("RTO Initiated", 0),
        "in_transit": buckets.get("RTO In Transit", 0),
        "received": buckets.get("RTO Received", 0),
        "rate": round(rto_total / total_orders * 100, 2) if total_orders else 0,
    }

    # ---- expenses ----
    total_expenses = round(sum(e.get("amount") or 0 for e in expenses), 2)

    def cat(n):
        return round(sum(e.get("amount") or 0 for e in expenses if (e.get("category") or "") == n), 2)

    ad_spend, shipping_cost, product_cost = cat(AD_CAT), cat(SHIP_CAT), cat(COGS_CAT)
    other_expenses = round(total_expenses - ad_spend - shipping_cost - product_cost, 2)
    net_profit = round(net_revenue - total_expenses, 2)

    LIVE = {"Pending", "Processing", "Pickup Pending", "Picked Up", "In Transit"}
    money_received = money_pending = fwd_total = rto_charge_total = 0.0
    for o in orders:
        pay = o.get("payment") or 0
        ns = o.get("normalized_status")
        if o.get("is_cod"):
            if ns == "Delivered":
                money_received += pay
            elif ns in LIVE:
                money_pending += pay
        elif ns not in ("Cancelled", "Returned"):
            money_received += pay
        fwd_total += o.get("forward_shipping_charge") or 0
        if ns in RTO_STATUSES:
            rto_charge_total += o.get("rto_charge") or 0

    kpis = {
        "total_orders": total_orders if has_orders else None,
        "total_quantity": total_quantity if has_orders else None,
        "gross_revenue": gross_revenue if has_orders else None,
        "total_discounts": total_discounts if has_orders else None,
        "net_revenue": net_revenue if has_orders else None,
        "total_expenses": total_expenses,
        "net_profit": net_profit if (has_orders or total_expenses) else None,
        "aov": aov,
        "ad_spend": ad_spend if ad_spend else (0 if total_expenses else None),
        "shipping_cost": shipping_cost if shipping_cost else (0 if total_expenses else None),
        "product_cost": product_cost if product_cost else (0 if total_expenses else None),
        "other_expenses": other_expenses if total_expenses else None,
        "money_received": round(money_received, 2) if has_orders else None,
        "money_to_be_received": round(money_pending, 2) if has_orders else None,
        "forward_shipping": round(fwd_total, 2) if has_orders else None,
        "rto_charge": round(rto_charge_total, 2) if has_orders else None,
        "total_shipping": round(fwd_total + rto_charge_total, 2) if has_orders else None,
    }
    not_recorded = [k for k, v in kpis.items() if v is None]

    # ---- daily series ----
    o_rev, o_net, o_cnt = defaultdict(float), defaultdict(float), defaultdict(int)
    o_rto = defaultdict(int)
    for o in orders:
        d = _day(o.get("order_date"))
        if d:
            o_rev[d] += o.get("subtotal") or 0
            o_net[d] += o.get("net_revenue") or 0
            o_cnt[d] += 1
            if o.get("normalized_status") in RTO_STATUSES:
                o_rto[d] += 1
    e_exp, e_ad = defaultdict(float), defaultdict(float)
    for e in expenses:
        d = _day(e.get("date"))
        if d:
            e_exp[d] += e.get("amount") or 0
            if (e.get("category") or "") == AD_CAT:
                e_ad[d] += e.get("amount") or 0
    series = [{
        "date": d, "revenue": round(o_rev[d], 2), "net_revenue": round(o_net[d], 2),
        "orders": o_cnt[d], "rto": o_rto[d], "expenses": round(e_exp[d], 2),
        "ad_spend": round(e_ad[d], 2), "profit": round(o_net[d] - e_exp[d], 2),
    } for d in dates]

    # ---- tables ----
    order_rows = sorted(orders, key=lambda o: o.get("order_date") or "", reverse=True)[:50]
    orders_table = [{
        "order": o.get("external_order_id") or o.get("shiprocket_order_id"),
        "date": _day(o.get("order_date")), "quantity": o.get("quantity"),
        "subtotal": o.get("subtotal"), "net_revenue": o.get("net_revenue"),
        "status": o.get("normalized_status"), "courier": o.get("courier_name") or "—",
        "awb": o.get("awb_number") or "—", "rto": o.get("rto_status"),
    } for o in order_rows]

    catmap = defaultdict(float)
    for e in expenses:
        catmap[e.get("category") or "Miscellaneous"] += e.get("amount") or 0
    expense_categories = sorted(
        [{"category": k, "amount": round(v, 2)} for k, v in catmap.items()],
        key=lambda x: x["amount"], reverse=True)

    return {
        "start": start.isoformat(), "end": end.isoformat(),
        "shiprocket_connected": connected, "has_orders": has_orders,
        "kpis": kpis, "fulfilment": fulfilment, "rto": rto,
        "not_recorded": not_recorded, "series": series,
        "tables": {"orders": orders_table, "expense_categories": expense_categories},
        "mock": False,
    }


@dashboard_router.get("")
async def dashboard(start: str = None, end: str = None, user=Depends(get_current_user)):
    today = date.today()
    e = date.fromisoformat(end) if end else today
    s = date.fromisoformat(start) if start else (e - timedelta(days=29))
    if s > e:
        s, e = e, s
    if (e - s).days > 400:
        s = e - timedelta(days=400)
    return await get_dashboard(s, e)


@dashboard_router.get("/costs")
async def costs(group: str = "day", start: str = None, end: str = None, user=Depends(get_current_user)):
    today = date.today()
    e = date.fromisoformat(end) if end else today
    s = date.fromisoformat(start) if start else (e - timedelta(days=29))
    if s > e:
        s, e = e, s
    next_day = (e + timedelta(days=1)).isoformat()
    orders = await db.orders.find(
        {"source_system": "shiprocket", "order_date": {"$gte": s.isoformat(), "$lt": next_day}},
        {"raw_payload": 0}).to_list(50000)
    LIVE = {"Pending", "Processing", "Pickup Pending", "Picked Up", "In Transit"}

    def period(od):
        ds = str(od)[:10]
        try:
            dt = date.fromisoformat(ds)
        except ValueError:
            return None
        if group == "month":
            return ds[:7]
        if group == "week":
            return (dt - timedelta(days=dt.weekday())).isoformat()
        return ds

    agg = defaultdict(lambda: {"money_received": 0.0, "money_to_be_received": 0.0,
                               "forward_shipping": 0.0, "rto_charge": 0.0, "orders": 0})
    for o in orders:
        p = period(o.get("order_date"))
        if not p:
            continue
        a = agg[p]
        a["orders"] += 1
        pay = o.get("payment") or 0
        ns = o.get("normalized_status")
        if o.get("is_cod"):
            if ns == "Delivered":
                a["money_received"] += pay
            elif ns in LIVE:
                a["money_to_be_received"] += pay
        elif ns not in ("Cancelled", "Returned"):
            a["money_received"] += pay
        a["forward_shipping"] += o.get("forward_shipping_charge") or 0
        if ns in RTO_STATUSES:
            a["rto_charge"] += o.get("rto_charge") or 0
    series = []
    for kk in sorted(agg):
        v = {k2: (round(v2, 2) if isinstance(v2, float) else v2) for k2, v2 in agg[kk].items()}
        v["period"] = kk
        v["total_shipping"] = round(v["forward_shipping"] + v["rto_charge"], 2)
        series.append(v)
    return {"group": group, "series": series}
