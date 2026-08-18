"""ShineClub business dashboard — MOCK data service.

Architecture note: the API shape and aggregation live here behind
`get_dashboard(start, end)`. Today it returns deterministic realistic MOCK
metrics; later, swap the body of the private `_day_metrics` / table builders
for real MongoDB aggregations (orders, payments, shipments, ad_spend, expenses)
without changing the endpoint or the frontend.
"""
import random
import hashlib
from datetime import datetime, timedelta, date

from fastapi import APIRouter, Depends

from auth import get_current_user

dashboard_router = APIRouter(prefix="/dashboard", tags=["dashboard"])

PRODUCTS = [
    ("ShineClub Glow Serum", "SC-GLOW-30", 699, 180),
    ("ShineClub Face Cleanser", "SC-CLEAN-100", 449, 95),
    ("ShineClub Radiance Combo", "SC-KIT-COMBO", 999, 260),
    ("ShineClub Night Repair", "SC-NIGHT-30", 799, 210),
    ("ShineClub Sunscreen SPF50", "SC-SUN-50", 549, 140),
]
CAMPAIGNS = [
    "Prospecting — Serum UGC", "Retargeting — Combo", "Lookalike — Cleanser",
    "Brand — Search", "Interest — Skincare 18-34",
]
EXPENSE_CATS = [
    ("Salaries / Freelancers", "Ops & content team"),
    ("Software & Subscriptions", "Shopify + apps"),
    ("Packaging", "Boxes & mailers"),
    ("Office Expenses", "Rent & utilities"),
    ("Banking / Payment Fees", "Gateway fees"),
]
CUSTOMERS = ["Aarav S.", "Diya P.", "Kabir M.", "Ananya R.", "Vivaan K.",
             "Ishaan T.", "Myra J.", "Reyansh G.", "Saanvi B.", "Aditya N."]
STATUSES = ["delivered", "delivered", "delivered", "in_transit", "rto", "cancelled"]


def _seed(text: str) -> int:
    return int(hashlib.md5(text.encode()).hexdigest(), 16) % (2 ** 31)


def _day_metrics(d: str) -> dict:
    r = random.Random(_seed(d))
    orders = r.randint(28, 85)
    aov = r.randint(640, 960)
    revenue = orders * aov
    delivered = int(orders * r.uniform(0.72, 0.85))
    cancelled = max(0, int(orders * r.uniform(0.03, 0.08)))
    rto = max(0, orders - delivered - cancelled - r.randint(0, 3))
    ad_spend = int(revenue * r.uniform(0.18, 0.30))
    product_cost = int(revenue * r.uniform(0.28, 0.35))
    shipping_cost = orders * r.randint(60, 95)
    other_expenses = int(revenue * r.uniform(0.04, 0.09))
    profit = revenue - ad_spend - product_cost - shipping_cost - other_expenses
    return {
        "date": d,
        "revenue": revenue, "orders": orders,
        "delivered": delivered, "cancelled": cancelled, "rto": rto,
        "ad_spend": ad_spend, "product_cost": product_cost,
        "shipping_cost": shipping_cost, "other_expenses": other_expenses,
        "profit": profit,
        "cpa": round(ad_spend / delivered, 2) if delivered else 0,
        "roas": round(revenue / ad_spend, 2) if ad_spend else 0,
        "rto_rate": round(rto / orders * 100, 2) if orders else 0,
    }


def _daterange(start: date, end: date):
    days = (end - start).days
    return [(start + timedelta(days=i)).isoformat() for i in range(days + 1)]


def _tables(dates, totals):
    r = random.Random(_seed("|".join(dates)))
    total_orders = totals["orders"] or 1

    products = []
    weights = [r.uniform(0.6, 1.4) for _ in PRODUCTS]
    wsum = sum(weights)
    for (name, sku, price, cost), w in zip(PRODUCTS, weights):
        units = max(1, int(total_orders * (w / wsum)))
        rev = units * price
        products.append({
            "name": name, "sku": sku, "units_sold": units,
            "revenue": rev, "cost": units * cost, "margin_pct": round((price - cost) / price * 100, 1),
        })
    products.sort(key=lambda x: x["revenue"], reverse=True)

    campaigns = []
    ad_left = totals["ad_spend"]
    for i, name in enumerate(CAMPAIGNS):
        spend = int(ad_left * (0.35 if i == 0 else r.uniform(0.1, 0.22)))
        spend = min(spend, ad_left)
        ad_left -= spend
        clicks = max(1, int(spend / r.uniform(6, 12)))
        purchases = max(0, int(clicks * r.uniform(0.02, 0.06)))
        campaigns.append({
            "campaign": name, "spend": spend,
            "impressions": clicks * r.randint(18, 40), "clicks": clicks,
            "purchases": purchases,
            "cpa": round(spend / purchases, 2) if purchases else 0,
            "roas": round(purchases * r.randint(700, 950) / spend, 2) if spend else 0,
        })

    orders = []
    for i in range(25):
        d = r.choice(dates)
        pr = r.choice(PRODUCTS)
        qty = r.randint(1, 3)
        orders.append({
            "order_id": f"#{1000 + _seed(d + str(i)) % 9000}",
            "date": d, "customer": r.choice(CUSTOMERS),
            "product": pr[0], "qty": qty, "amount": pr[2] * qty,
            "status": r.choice(STATUSES),
            "payment": r.choice(["Prepaid", "COD"]),
        })
    orders.sort(key=lambda x: x["date"], reverse=True)

    expenses = []
    for i, (cat, desc) in enumerate(EXPENSE_CATS):
        expenses.append({
            "date": r.choice(dates), "category": cat, "description": desc,
            "amount": r.randint(2000, 48000),
        })
    expenses.sort(key=lambda x: x["amount"], reverse=True)

    return {"products": products, "campaigns": campaigns,
            "orders": orders, "expenses": expenses}


def get_dashboard(start: date, end: date) -> dict:
    dates = _daterange(start, end)
    series = [_day_metrics(d) for d in dates]

    agg_keys = ["revenue", "orders", "delivered", "cancelled", "rto",
                "ad_spend", "product_cost", "shipping_cost", "other_expenses", "profit"]
    totals = {k: sum(day[k] for day in series) for k in agg_keys}

    orders = totals["orders"] or 1
    kpis = {
        "revenue": totals["revenue"],
        "orders": totals["orders"],
        "delivered": totals["delivered"],
        "cancelled": totals["cancelled"],
        "rto": totals["rto"],
        "ad_spend": totals["ad_spend"],
        "product_cost": totals["product_cost"],
        "shipping_cost": totals["shipping_cost"],
        "other_expenses": totals["other_expenses"],
        "net_profit": totals["profit"],
        "profit_per_order": round(totals["profit"] / orders, 2),
        "cpa": round(totals["ad_spend"] / totals["delivered"], 2) if totals["delivered"] else 0,
        "roas": round(totals["revenue"] / totals["ad_spend"], 2) if totals["ad_spend"] else 0,
        "rto_pct": round(totals["rto"] / orders * 100, 2),
        "cancellation_pct": round(totals["cancelled"] / orders * 100, 2),
    }
    return {"start": start.isoformat(), "end": end.isoformat(),
            "kpis": kpis, "series": series, "tables": _tables(dates, totals),
            "mock": True}


@dashboard_router.get("")
async def dashboard(start: str = None, end: str = None, user=Depends(get_current_user)):
    today = date.today()
    e = date.fromisoformat(end) if end else today
    s = date.fromisoformat(start) if start else (e - timedelta(days=6))
    if s > e:
        s, e = e, s
    if (e - s).days > 400:
        s = e - timedelta(days=400)
    return get_dashboard(s, e)
