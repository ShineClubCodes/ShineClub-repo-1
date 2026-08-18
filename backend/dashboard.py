"""ShineClub dashboard — Shiprocket is the ONLY source of truth for orders,
revenue, fulfilment, RTO and collection. Expenses come from the AI Expense
Tracker. No mock/seed data, no customer PII.

Metrics Shiprocket does NOT expose via API (forward/RTO freight charges,
settlement) are returned as null and clearly labelled — never fabricated.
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
LIVE = {"Pending", "Processing", "Pickup Pending", "Picked Up", "In Transit"}
INTRANSIT = {"In Transit", "Picked Up"}
SHIPPING_NOTE = ("Not available via Shiprocket API — checked orders/show "
                 "shipments.cost, shipping_charges, cod_charges, other_charges (all 0.00).")
SETTLEMENT_NOTE = ("Not available via Shiprocket API — /orders/processing/cod-remittance "
                   "and /account/details/statements return 404.")


def _daterange(s, e):
    return [(s + timedelta(days=i)).isoformat() for i in range((e - s).days + 1)]


def _day(v):
    return str(v)[:10] if v else None


def _val_bucket(v):
    v = v or 0
    if v < 500: return "₹0–499"
    if v < 1000: return "₹500–999"
    if v < 2000: return "₹1000–1999"
    return "₹2000+"


async def get_dashboard(start: date, end: date, threshold: float = 20.0) -> dict:
    dates = _daterange(start, end)
    next_day = (end + timedelta(days=1)).isoformat()
    orders = await db.orders.find(
        {"source_system": "shiprocket", "order_date": {"$gte": start.isoformat(), "$lt": next_day}},
        {"raw_payload": 0}).to_list(100000)
    expenses = await db.expenses.find(
        {"date": {"$gte": start.isoformat(), "$lte": end.isoformat()}}).to_list(20000)
    connected = bool(await db.shiprocket_config.find_one({"_id": "singleton"}))
    has_orders = len(orders) > 0

    total_orders = len(orders)
    total_quantity = sum(int(o.get("quantity") or 0) for o in orders)
    gross_revenue = round(sum(o.get("subtotal") or o.get("payment") or 0 for o in orders), 2)
    total_discounts = round(sum(o.get("discount") or 0 for o in orders), 2)
    net_revenue = round(sum(o.get("net_revenue") or 0 for o in orders), 2)
    total_payment = round(sum(o.get("payment") or 0 for o in orders), 2)

    buckets = defaultdict(int)
    rev_by_status = defaultdict(float)
    money_received = money_pending = 0.0
    cod_orders = cod_revenue = cod_received = cod_pending = prepaid_revenue = 0.0
    fwd_total = rto_charge_total = cod_charge_total = other_charge_total = 0.0
    couriers = defaultdict(lambda: {"orders": 0, "delivered": 0, "rto": 0, "revenue": 0.0})
    products = defaultdict(lambda: {"units": 0, "revenue": 0.0, "orders": 0, "delivered": 0, "rto": 0})
    rto_by_courier = defaultdict(int)
    rto_by_value = defaultdict(int)

    for o in orders:
        ns = o.get("normalized_status") or "Other"
        pay = o.get("payment") or 0
        nr = o.get("net_revenue") or 0
        buckets[ns] += 1
        is_rto = ns in RTO_STATUSES
        # revenue by status group
        if ns == "Delivered": rev_by_status["delivered"] += nr
        elif ns in INTRANSIT: rev_by_status["in_transit"] += nr
        elif is_rto: rev_by_status["rto"] += nr
        elif ns == "Cancelled": rev_by_status["cancelled"] += nr
        # money flow
        if o.get("is_cod"):
            cod_orders += 1
            cod_revenue += pay
            if ns == "Delivered":
                money_received += pay; cod_received += pay
            elif ns in LIVE:
                money_pending += pay; cod_pending += pay
        else:
            if ns not in ("Cancelled", "Returned"):
                money_received += pay; prepaid_revenue += pay
        # charges (real, mostly 0 from API)
        fwd_total += o.get("forward_shipping_charge") or 0
        cod_charge_total += o.get("cod_charges") or 0
        other_charge_total += o.get("other_charges") or 0
        if is_rto:
            rto_charge_total += o.get("rto_charge") or 0
            rto_by_courier[o.get("courier_name") or "Unknown"] += 1
            rto_by_value[_val_bucket(pay)] += 1
        # couriers
        c = couriers[o.get("courier_name") or "Unknown"]
        c["orders"] += 1; c["revenue"] += nr
        if ns == "Delivered": c["delivered"] += 1
        if is_rto: c["rto"] += 1
        # products
        for it in (o.get("items") or []):
            key = it.get("name") or it.get("sku") or "Unknown"
            p = products[key]
            p["units"] += it.get("quantity") or 0
            p["revenue"] += it.get("net_total") or 0
            p["orders"] += 1
            if ns == "Delivered": p["delivered"] += 1
            if is_rto: p["rto"] += 1

    shipping_available = (fwd_total > 0 or rto_charge_total > 0)
    rto_total = sum(buckets.get(s, 0) for s in RTO_STATUSES)
    aov = round(net_revenue / total_orders, 2) if total_orders else None
    avg_qty = round(total_quantity / total_orders, 2) if total_orders else None

    total_expenses = round(sum(e.get("amount") or 0 for e in expenses), 2)

    def cat(n):
        return round(sum(e.get("amount") or 0 for e in expenses if (e.get("category") or "") == n), 2)

    ad_spend, exp_ship, product_cost = cat(AD_CAT), cat(SHIP_CAT), cat(COGS_CAT)

    kpis = {
        # executive
        "total_orders": total_orders if has_orders else None,
        "total_quantity": total_quantity if has_orders else None,
        "gross_revenue": gross_revenue if has_orders else None,
        "total_discounts": total_discounts if has_orders else None,
        "net_revenue": net_revenue if has_orders else None,
        "total_order_value": total_payment if has_orders else None,
        "money_received": round(money_received, 2) if has_orders else None,
        "money_to_be_received": round(money_pending, 2) if has_orders else None,
        "aov": aov,
        "avg_quantity": avg_qty,
        # revenue by status
        "revenue_delivered": round(rev_by_status["delivered"], 2) if has_orders else None,
        "revenue_in_transit": round(rev_by_status["in_transit"], 2) if has_orders else None,
        "revenue_rto": round(rev_by_status["rto"], 2) if has_orders else None,
        "revenue_cancelled": round(rev_by_status["cancelled"], 2) if has_orders else None,
        # money flow (cod/prepaid)
        "cod_orders": int(cod_orders) if has_orders else None,
        "cod_revenue": round(cod_revenue, 2) if has_orders else None,
        "cod_received": round(cod_received, 2) if has_orders else None,
        "cod_pending": round(cod_pending, 2) if has_orders else None,
        "prepaid_revenue": round(prepaid_revenue, 2) if has_orders else None,
        # settlement — NOT available via API
        "settled_amount": None,
        "pending_settlement": None,
        # shipping — real if present else N/A
        "forward_shipping": round(fwd_total, 2) if shipping_available else None,
        "rto_charge": round(rto_charge_total, 2) if shipping_available else None,
        "total_shipping": round(fwd_total + rto_charge_total, 2) if shipping_available else None,
        "cod_charges": round(cod_charge_total, 2) if shipping_available else None,
        "other_charges": round(other_charge_total, 2) if shipping_available else None,
        # expenses
        "total_expenses": total_expenses,
        "ad_spend": ad_spend if ad_spend else (0 if total_expenses else None),
        "net_revenue_after_charges": (round(net_revenue - (fwd_total + rto_charge_total), 2)
                                      if (has_orders and shipping_available) else None),
        "net_margin_after_charges": (round(net_revenue - (fwd_total + rto_charge_total) - total_expenses, 2)
                                     if has_orders else None),
    }

    # fulfilment with %
    def pctf(n):
        return round(n / total_orders * 100, 1) if total_orders else 0
    fnames = [("New", buckets.get("Pending", 0)), ("Processing", buckets.get("Processing", 0) + buckets.get("Pickup Pending", 0)),
              ("Picked Up", buckets.get("Picked Up", 0)), ("In Transit", buckets.get("In Transit", 0)),
              ("Delivered", buckets.get("Delivered", 0)), ("Cancelled", buckets.get("Cancelled", 0)),
              ("RTO", rto_total), ("RTO Received", buckets.get("RTO Received", 0)),
              ("NDR / Failed", buckets.get("NDR / Delivery Exception", 0) + buckets.get("Failed Delivery", 0)),
              ("Returned", buckets.get("Returned", 0))]
    fulfilment = [{"label": l, "count": c, "pct": pctf(c)} for l, c in fnames]

    rto = {
        "total_orders": total_orders, "total": rto_total,
        "initiated": buckets.get("RTO Initiated", 0), "in_transit": buckets.get("RTO In Transit", 0),
        "received": buckets.get("RTO Received", 0),
        "rate": round(rto_total / total_orders * 100, 2) if total_orders else 0,
        "delivered": buckets.get("Delivered", 0),
        "rto_cost": None, "forward_cost_lost": None,  # freight N/A
        "by_courier": sorted([{"courier": k, "rto": v} for k, v in rto_by_courier.items()], key=lambda x: -x["rto"])[:10],
        "by_value": [{"range": r, "rto": rto_by_value.get(r, 0)} for r in ["₹0–499", "₹500–999", "₹1000–1999", "₹2000+"]],
    }

    courier_rows = sorted([{
        "courier": k, "orders": v["orders"], "delivered": v["delivered"], "rto": v["rto"],
        "rto_pct": round(v["rto"] / v["orders"] * 100, 1) if v["orders"] else 0,
        "delivery_pct": round(v["delivered"] / v["orders"] * 100, 1) if v["orders"] else 0,
        "revenue": round(v["revenue"], 2),
        "avg_forward": None, "total_shipping": None,  # freight N/A
    } for k, v in couriers.items()], key=lambda x: -x["orders"])

    product_rows = sorted([{
        "product": k, "units": v["units"], "orders": v["orders"], "revenue": round(v["revenue"], 2),
        "aov": round(v["revenue"] / v["orders"], 2) if v["orders"] else 0,
        "delivered": v["delivered"], "rto": v["rto"],
        "rto_pct": round(v["rto"] / v["orders"] * 100, 1) if v["orders"] else 0,
    } for k, v in products.items()], key=lambda x: -x["revenue"])[:50]

    # RTO alerts: couriers/products whose RTO% crosses the threshold (min 5 orders)
    alerts = []
    for c in courier_rows:
        if c["orders"] >= 5 and c["rto_pct"] >= threshold:
            alerts.append({"type": "Courier", "name": c["courier"], "rto_pct": c["rto_pct"], "orders": c["orders"]})
    for p in product_rows:
        if p["orders"] >= 5 and p["rto_pct"] >= threshold:
            alerts.append({"type": "Product", "name": p["product"], "rto_pct": p["rto_pct"], "orders": p["orders"]})
    alerts.sort(key=lambda a: -a["rto_pct"])

    # daily series + monthly rto trend
    dd = defaultdict(lambda: {"revenue": 0.0, "net_revenue": 0.0, "orders": 0, "rto": 0, "delivered": 0, "received": 0.0, "pending": 0.0})
    for o in orders:
        d = _day(o.get("order_date"))
        if not d: continue
        a = dd[d]
        a["revenue"] += o.get("subtotal") or 0
        a["net_revenue"] += o.get("net_revenue") or 0
        a["orders"] += 1
        ns = o.get("normalized_status")
        if ns in RTO_STATUSES: a["rto"] += 1
        if ns == "Delivered": a["delivered"] += 1
        pay = o.get("payment") or 0
        if o.get("is_cod"):
            if ns == "Delivered": a["received"] += pay
            elif ns in LIVE: a["pending"] += pay
        elif ns not in ("Cancelled", "Returned"):
            a["received"] += pay
    e_exp = defaultdict(float)
    for e in expenses:
        d = _day(e.get("date"))
        if d: e_exp[d] += e.get("amount") or 0
    series = [{
        "date": d, "revenue": round(dd[d]["revenue"], 2), "net_revenue": round(dd[d]["net_revenue"], 2),
        "orders": dd[d]["orders"], "rto": dd[d]["rto"], "delivered": dd[d]["delivered"],
        "received": round(dd[d]["received"], 2), "pending": round(dd[d]["pending"], 2),
        "expenses": round(e_exp[d], 2),
    } for d in dates]

    catmap = defaultdict(float)
    for e in expenses:
        catmap[e.get("category") or "Miscellaneous"] += e.get("amount") or 0
    expense_categories = sorted([{"category": k, "amount": round(v, 2)} for k, v in catmap.items()],
                                key=lambda x: -x["amount"])

    return {
        "start": start.isoformat(), "end": end.isoformat(),
        "shiprocket_connected": connected, "has_orders": has_orders,
        "kpis": kpis, "fulfilment": fulfilment, "rto": rto,
        "couriers": courier_rows, "products": product_rows,
        "alerts": alerts, "rto_threshold": threshold,
        "series": series, "expense_categories": expense_categories,
        "shipping_available": shipping_available,
        "shipping_note": SHIPPING_NOTE, "settlement_note": SETTLEMENT_NOTE,
        "mock": False,
    }


@dashboard_router.get("")
async def dashboard(start: str = None, end: str = None, rto_threshold: float = 20.0, user=Depends(get_current_user)):
    today = date.today()
    e = date.fromisoformat(end) if end else today
    s = date.fromisoformat(start) if start else (e - timedelta(days=29))
    if s > e: s, e = e, s
    if (e - s).days > 1200: s = e - timedelta(days=1200)
    return await get_dashboard(s, e, rto_threshold)


@dashboard_router.get("/costs")
async def costs(group: str = "day", start: str = None, end: str = None, user=Depends(get_current_user)):
    today = date.today()
    e = date.fromisoformat(end) if end else today
    s = date.fromisoformat(start) if start else (e - timedelta(days=29))
    if s > e: s, e = e, s
    next_day = (e + timedelta(days=1)).isoformat()
    orders = await db.orders.find(
        {"source_system": "shiprocket", "order_date": {"$gte": s.isoformat(), "$lt": next_day}},
        {"raw_payload": 0}).to_list(100000)

    def period(od):
        ds = str(od)[:10]
        try:
            dt = date.fromisoformat(ds)
        except ValueError:
            return None
        if group == "month": return ds[:7]
        if group == "week": return (dt - timedelta(days=dt.weekday())).isoformat()
        return ds

    agg = defaultdict(lambda: {"money_received": 0.0, "money_to_be_received": 0.0,
                               "forward_shipping": 0.0, "rto_charge": 0.0, "orders": 0,
                               "net_revenue": 0.0, "rto": 0})
    for o in orders:
        p = period(o.get("order_date"))
        if not p: continue
        a = agg[p]; a["orders"] += 1
        a["net_revenue"] += o.get("net_revenue") or 0
        pay = o.get("payment") or 0
        ns = o.get("normalized_status")
        if o.get("is_cod"):
            if ns == "Delivered": a["money_received"] += pay
            elif ns in LIVE: a["money_to_be_received"] += pay
        elif ns not in ("Cancelled", "Returned"):
            a["money_received"] += pay
        a["forward_shipping"] += o.get("forward_shipping_charge") or 0
        if ns in RTO_STATUSES:
            a["rto"] += 1
            a["rto_charge"] += o.get("rto_charge") or 0
    series = []
    for k in sorted(agg):
        v = {kk: (round(vv, 2) if isinstance(vv, float) else vv) for kk, vv in agg[k].items()}
        v["period"] = k
        v["total_shipping"] = round(v["forward_shipping"] + v["rto_charge"], 2)
        series.append(v)
    return {"group": group, "series": series}
