"""ShineClub business dashboard — REAL data service.

Aggregates real MongoDB data only:
* `orders` (source_system=shopify): gross sales, refunds, fulfillment,
  cancellations, tax and shipping charged to customer.
* `expenses` (Native AI Expense Tracker): total spend + category buckets
  (Marketing -> ad spend, Shipping & Logistics -> shipping, Inventory / Raw
  Material -> COGS).
* `order_items`: product performance (units + revenue).

Rules:
* Never fabricate. Any metric ShineClub cannot source yet (RTO, carrier
  delivery status, Meta Ads campaign spend/ROAS when no ad expense recorded)
  is returned as null and rendered "Not recorded" by the UI — distinct from a
  real zero.
* Works before Shopify is connected: falls back to whatever real expenses /
  orders exist.
"""
from collections import defaultdict
from datetime import datetime, timedelta, date

from fastapi import APIRouter, Depends

from database import db
from auth import get_current_user

dashboard_router = APIRouter(prefix="/dashboard", tags=["dashboard"])

AD_CAT = "Marketing & Advertising"
SHIP_CAT = "Shipping & Logistics"
COGS_CAT = "Inventory / Raw Material"


def _daterange(start: date, end: date):
    days = (end - start).days
    return [(start + timedelta(days=i)).isoformat() for i in range(days + 1)]


def _day(iso_ts):
    """Date portion of an ISO timestamp/date string, or None."""
    if not iso_ts:
        return None
    return str(iso_ts)[:10]


async def _fetch_orders(start: date, end: date):
    """Shopify orders whose placed_at falls in [start, end] (inclusive)."""
    next_day = (end + timedelta(days=1)).isoformat()
    q = {
        "source_system": "shopify",
        "placed_at": {"$gte": start.isoformat(), "$lt": next_day},
    }
    return await db.orders.find(q, {"raw_payload": 0}).to_list(20000)


async def _fetch_expenses(start: date, end: date):
    q = {"date": {"$gte": start.isoformat(), "$lte": end.isoformat()}}
    return await db.expenses.find(q).to_list(20000)


async def get_dashboard(start: date, end: date) -> dict:
    dates = _daterange(start, end)
    orders = await _fetch_orders(start, end)
    expenses = await _fetch_expenses(start, end)
    shopify_connected = bool(await db.shopify_config.find_one({"_id": "singleton"}))
    has_orders = len(orders) > 0

    # ---- order-derived (real) ----
    gross_revenue = round(sum(o.get("total_amount", 0) or 0 for o in orders), 2)
    refunds = round(sum(o.get("refund_amount", 0) or 0 for o in orders), 2)
    net_revenue = round(gross_revenue - refunds, 2)
    tax_collected = round(sum((o.get("total_tax") or 0) for o in orders), 2)
    shipping_charged = round(sum((o.get("shipping_charged") or 0) for o in orders), 2)
    total_orders = len(orders)
    fulfilled = sum(1 for o in orders if o.get("fulfillment_status") == "fulfilled")
    unfulfilled = sum(1 for o in orders if (o.get("fulfillment_status") or "unfulfilled") != "fulfilled")
    cancelled = sum(1 for o in orders if o.get("order_status") == "cancelled")
    refunded = sum(1 for o in orders if (o.get("refund_count") or 0) > 0)
    aov = round(gross_revenue / total_orders, 2) if total_orders else None

    # ---- expense-derived (real) ----
    total_expenses = round(sum(e.get("amount", 0) or 0 for e in expenses), 2)

    def cat_total(name):
        return round(sum(e.get("amount", 0) or 0 for e in expenses
                         if (e.get("category") or "") == name), 2)

    ad_spend = cat_total(AD_CAT)
    shipping_cost = cat_total(SHIP_CAT)
    product_cost = cat_total(COGS_CAT)
    other_expenses = round(total_expenses - ad_spend - shipping_cost - product_cost, 2)

    net_profit = round(net_revenue - total_expenses, 2)

    has_ad = ad_spend > 0
    roas = round(net_revenue / ad_spend, 2) if has_ad else None
    cpa = round(ad_spend / total_orders, 2) if (has_ad and total_orders) else None

    kpis = {
        "gross_revenue": gross_revenue if has_orders else None,
        "refunds": refunds if has_orders else None,
        "net_revenue": net_revenue if has_orders else None,
        "total_expenses": total_expenses,
        "net_profit": net_profit if (has_orders or total_expenses) else None,
        "orders": total_orders,
        "fulfilled": fulfilled if has_orders else None,
        "unfulfilled": unfulfilled if has_orders else None,
        "cancelled": cancelled if has_orders else None,
        "refunded": refunded if has_orders else None,
        "rto": None,                       # from Shiprocket later
        "delivered": None,                 # carrier-level, not in Shopify
        "aov": aov,
        "ad_spend": ad_spend if has_ad else None,
        "shipping_cost": shipping_cost if shipping_cost else (0 if total_expenses else None),
        "product_cost": product_cost if product_cost else (0 if total_expenses else None),
        "other_expenses": other_expenses if total_expenses else None,
        "tax_collected": tax_collected if has_orders else None,
        "shipping_charged": shipping_charged if has_orders else None,
        "roas": roas,
        "cpa": cpa,
        "rto_pct": None,                   # needs Shiprocket
        "cancellation_pct": round(cancelled / total_orders * 100, 2) if total_orders else None,
    }
    not_recorded = [k for k, v in kpis.items() if v is None]

    # ---- daily series (real; zeros are genuine) ----
    orev, oref, ocnt = defaultdict(float), defaultdict(float), defaultdict(int)
    for o in orders:
        d = _day(o.get("placed_at"))
        if d:
            orev[d] += o.get("total_amount", 0) or 0
            oref[d] += o.get("refund_amount", 0) or 0
            ocnt[d] += 1
    eexp, ead = defaultdict(float), defaultdict(float)
    for e in expenses:
        d = _day(e.get("date"))
        if d:
            eexp[d] += e.get("amount", 0) or 0
            if (e.get("category") or "") == AD_CAT:
                ead[d] += e.get("amount", 0) or 0

    series = []
    for d in dates:
        rev = round(orev[d], 2)
        ref = round(oref[d], 2)
        exp = round(eexp[d], 2)
        series.append({
            "date": d,
            "revenue": rev,
            "net_revenue": round(rev - ref, 2),
            "orders": ocnt[d],
            "refunds": ref,
            "expenses": exp,
            "ad_spend": round(ead[d], 2),
            "profit": round(rev - ref - exp, 2),
        })

    # ---- tables (real) ----
    order_rows = sorted(orders, key=lambda o: o.get("placed_at") or "", reverse=True)[:50]
    orders_table = [{
        "order": o.get("order_number") or o.get("shopify_order_id"),
        "date": _day(o.get("placed_at")),
        "customer": o.get("customer_name") or "—",
        "amount": round(o.get("total_amount", 0) or 0, 2),
        "payment": o.get("financial_status") or "—",
        "fulfillment": o.get("fulfillment_status") or "unfulfilled",
    } for o in order_rows]

    # product performance from order_items of orders in range
    order_ids = {o.get("shopify_order_id") for o in orders if o.get("shopify_order_id")}
    prod = defaultdict(lambda: {"units": 0, "revenue": 0.0, "sku": None})
    if order_ids:
        items = await db.order_items.find(
            {"source_system": "shopify", "shopify_order_id": {"$in": list(order_ids)}},
            {"raw_payload": 0}).to_list(50000)
        for it in items:
            name = it.get("product_name") or "Unknown"
            prod[name]["units"] += it.get("quantity", 0) or 0
            prod[name]["revenue"] += it.get("line_total", 0) or 0
            prod[name]["sku"] = prod[name]["sku"] or it.get("sku")
    products_table = sorted(
        [{"name": n, "sku": v["sku"] or "—", "units": v["units"],
          "revenue": round(v["revenue"], 2)} for n, v in prod.items()],
        key=lambda x: x["revenue"], reverse=True)[:20]

    # expense breakdown by category (real)
    cat = defaultdict(float)
    for e in expenses:
        cat[e.get("category") or "Miscellaneous"] += e.get("amount", 0) or 0
    expense_categories = sorted(
        [{"category": k, "amount": round(v, 2)} for k, v in cat.items()],
        key=lambda x: x["amount"], reverse=True)

    expense_rows = sorted(expenses, key=lambda e: e.get("date") or "", reverse=True)[:50]
    expenses_table = [{
        "date": e.get("date") or "—",
        "category": e.get("category") or "Miscellaneous",
        "description": e.get("description"),
        "amount": round(e.get("amount", 0) or 0, 2),
    } for e in expense_rows]

    return {
        "start": start.isoformat(), "end": end.isoformat(),
        "shopify_connected": shopify_connected,
        "has_orders": has_orders,
        "kpis": kpis,
        "not_recorded": not_recorded,
        "series": series,
        "tables": {
            "orders": orders_table,
            "products": products_table,
            "expense_categories": expense_categories,
            "expenses": expenses_table,
        },
        "mock": False,
    }


@dashboard_router.get("")
async def dashboard(start: str = None, end: str = None, user=Depends(get_current_user)):
    today = date.today()
    e = date.fromisoformat(end) if end else today
    s = date.fromisoformat(start) if start else (e - timedelta(days=6))
    if s > e:
        s, e = e, s
    if (e - s).days > 400:
        s = e - timedelta(days=400)
    return await get_dashboard(s, e)
