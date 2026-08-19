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
from shipping import compute_shipping
import expense_classification as exp_cls
import cogs_engine
from shipment_population import get_shipped_sales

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


async def _shipment_metrics(start: date, end: date) -> dict:
    """AUTHORITATIVE logistics/cost/RTO analytics from the full `shipments` dataset
    (all ~954 shipments, incl. those not matched to an order). Actual Shiprocket
    billing only — no estimates, no double counting. Forward freight and RTO return
    freight are kept strictly separate."""
    next_day = (end + timedelta(days=1)).isoformat()
    ships = await db.shipments.find(
        {"source_system": "shiprocket", "shipment_date": {"$gte": start.isoformat(), "$lt": next_day}},
        {"raw_payload": 0}).to_list(200000)

    total = len(ships)
    matched = sum(1 for s in ships if s.get("matched"))
    fwd_all = rto_all = cod_all = 0.0
    fwd_matched = rto_matched = cod_matched = 0.0
    n_fwd = n_rto_freight = n_charged = 0
    n_rto = n_delivered = n_cancelled = 0
    rto_init = rto_transit = rto_recv = 0
    rto_fwd = rto_return = rto_cod = rto_order_value = 0.0
    rto_charge_cov = 0
    by_courier = defaultdict(int)
    by_value = defaultdict(int)
    clog = defaultdict(lambda: {"fwd": 0.0, "rto_freight": 0.0, "cod": 0.0,
                                "shipments": 0, "rto": 0, "delivered": 0, "n_charged": 0})

    for s in ships:
        ff, rf, cf = s.get("forward_freight"), s.get("rto_freight"), s.get("cod_fee")
        ns = s.get("normalized_status") or "Other"
        is_rto = s.get("is_rto")
        is_matched = s.get("matched")
        if s.get("has_actual_charges"):
            n_charged += 1
        if ff is not None:
            fwd_all += ff
            if ff > 0: n_fwd += 1
            if is_matched: fwd_matched += ff
        if rf is not None:
            rto_all += rf
            if rf > 0: n_rto_freight += 1
            if is_matched: rto_matched += rf
        if cf is not None:
            cod_all += cf
            if is_matched: cod_matched += cf
        if ns == "Delivered": n_delivered += 1
        elif ns == "Cancelled": n_cancelled += 1
        cname = s.get("courier_name") or ("Unmatched (courier n/a)" if not is_matched else "Unknown")
        cl = clog[cname]
        cl["shipments"] += 1
        if ns == "Delivered": cl["delivered"] += 1
        if ff is not None: cl["fwd"] += ff; cl["n_charged"] += 1
        if rf is not None: cl["rto_freight"] += rf
        if cf is not None: cl["cod"] += cf
        if is_rto:
            n_rto += 1
            cl["rto"] += 1
            if ns == "RTO Initiated": rto_init += 1
            elif ns == "RTO In Transit": rto_transit += 1
            elif ns == "RTO Received": rto_recv += 1
            if ff is not None: rto_fwd += ff
            if rf is not None: rto_return += rf
            if cf is not None: rto_cod += cf
            if s.get("has_actual_charges"): rto_charge_cov += 1
            ov = s.get("order_value")
            rto_order_value += ov or 0
            by_courier[cname] += 1
            by_value[_val_bucket(ov) if ov is not None else "Unknown value"] += 1

    # COST FIGURES come from the SINGLE authoritative shipping service (same code path
    # used by the Financial Dashboard) so the two can never diverge again.
    sh = await compute_shipping(start.isoformat(), end.isoformat())
    avail = sh["available"]
    fwd_auth = sh["forward_shipping"] or 0.0            # Σ forward_freight (all shipments)
    rto_auth = sh["rto_shipping"] or 0.0                # Σ rto_freight (return leg)
    cod_auth = sh["cod_charges"] or 0.0                 # separate, NOT in total
    total_shipping_auth = sh["total_shipping"] or 0.0   # Forward + RTO (no COD)
    round_trip_rto = sh["rto_round_trip_cost"] or 0.0   # analytics: fwd+return of RTO shipments

    shipment_cost = {
        "total_shipments": total, "forward_shipments": n_fwd, "rto_shipments": n_rto,
        "delivered_shipments": n_delivered, "cancelled_shipments": n_cancelled,
        "matched_shipments": matched, "unmatched_shipments": total - matched,
        "total_forward_freight": round(fwd_auth, 2) if avail else None,
        "total_rto_freight": round(rto_auth, 2) if avail else None,
        "total_cod_charges": round(cod_auth, 2) if avail else None,
        "total_ndr_charges": None, "vas_charges": None, "gst_taxes": None, "adjustments": None,
        # AUTHORITATIVE total shipping = Forward + RTO (COD shown separately, not added).
        "total_actual_shipment_cost": round(total_shipping_auth, 2) if avail else None,
        "total_shipment_cost_with_cod": round(total_shipping_auth + cod_auth, 2) if avail else None,
        "avg_cost_per_shipment": round(total_shipping_auth / total, 2) if (avail and total) else None,
        "avg_forward_freight": round(fwd_auth / n_fwd, 2) if (avail and n_fwd) else None,
        "avg_rto_freight": round(rto_auth / n_rto_freight, 2) if (avail and n_rto_freight) else None,
    }
    rto = {
        "total_orders": total, "total": n_rto,
        "initiated": rto_init, "in_transit": rto_transit, "received": rto_recv,
        "rate": round(n_rto / total * 100, 2) if total else 0,
        "delivered": n_delivered,
        "order_value": round(rto_order_value, 2),
        "forward_freight": round(rto_fwd, 2) if avail else None,       # forward leg of RTO shipments (analytics)
        "rto_freight": round(rto_auth, 2) if avail else None,          # authoritative RTO Shipping (return leg)
        "cod_charges": round(rto_cod, 2) if avail else None,
        "vas_charges": None, "taxes": None,
        # AUTHORITATIVE RTO Shipping (P&L) = Σ rto_freight (return leg). Same number everywhere.
        "total_rto_cost": round(rto_auth, 2) if avail else None,
        # analytics only: total money spent on shipments that ended in RTO (forward + return)
        "round_trip_cost": round(round_trip_rto, 2) if avail else None,
        "avg_rto_cost": round(rto_auth / n_rto, 2) if (avail and n_rto) else None,
        "charge_coverage": rto_charge_cov, "charge_coverage_of": n_rto,
        "by_courier": sorted([{"courier": k, "rto": v} for k, v in by_courier.items()], key=lambda x: -x["rto"])[:12],
        "by_value": [{"range": r, "rto": by_value.get(r, 0)} for r in ["₹0–499", "₹500–999", "₹1000–1999", "₹2000+", "Unknown value"]],
    }
    return {
        "shipment_cost": shipment_cost, "rto": rto, "shipping_available": avail,
        "shipping_reconciliation": sh["reconciliation"] | {"fields_used": sh["fields_used"],
            "shipments_total": sh["shipments_total"], "shipments_matched": sh["shipments_matched"],
            "shipments_unmatched": sh["shipments_unmatched"], "shipments_missing_charges": sh["shipments_missing_charges"],
            "shipments_with_forward": sh["shipments_with_forward"], "shipments_with_rto_freight": sh["shipments_with_rto_freight"],
            "rto_round_trip_cost": sh["rto_round_trip_cost"], "warnings": sh["warnings"]},
        "courier_logistics": dict(clog),
        "sums": {"fwd_all": fwd_auth, "rto_all": rto_auth, "cod_all": cod_auth,
                 "fwd_matched": fwd_matched, "rto_matched": rto_matched, "cod_matched": cod_matched,
                 "total_rto_cost": round(rto_auth, 2), "total_shipment_cost": round(total_shipping_auth, 2)},
        "match": {"total": total, "matched": matched, "unmatched": total - matched},
    }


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
    sm = await _shipment_metrics(start, end)   # authoritative logistics/cost/RTO

    # AUTHORITATIVE order/shipment population — the SAME service as Order Reconciliation &
    # the Financial Dashboard. Drives ALL user-facing order/shipment counts, RTO% and denominators.
    _ss = await get_shipped_sales(start.isoformat(), end.isoformat())
    _pop = _ss.get("population") or {}
    pop_total_shipments = int(_pop.get("total_shipments") or 0)
    pop_shipped = int(_pop.get("shipped_orders") or 0)
    pop_delivered = int(_pop.get("delivered_orders") or 0)
    pop_rto = int(_pop.get("rto_orders") or 0)
    pop_cancelled = int(_pop.get("cancelled_before_dispatch") or 0)
    pop_pending = int(_pop.get("unshipped_pending") or 0)
    pop_unmatched = int(_pop.get("unmatched_shipments") or 0)
    pop_shipped_sales = round(_ss.get("shipped_sales") or 0, 2)
    # RTO rate = RTO ÷ Shipped (NOT ÷ total shipments and NOT ÷ 373). RTO stays inside Shipped.
    pop_rto_rate = round(pop_rto / pop_shipped * 100, 2) if pop_shipped else 0.0
    pop_delivered_rate = round(pop_delivered / pop_shipped * 100, 2) if pop_shipped else 0.0
    # Override the shipment-metrics RTO card so every dashboard shows the SAME RTO count/rate.
    sm["rto"]["total_orders"] = pop_shipped
    sm["rto"]["total"] = pop_rto
    sm["rto"]["rate"] = pop_rto_rate

    matched_order_subset = len(orders)   # Shopify-matched subset (revenue/COGS/payment detail only)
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
    couriers = defaultdict(lambda: {"orders": 0, "delivered": 0, "rto": 0, "revenue": 0.0})
    products = defaultdict(lambda: {"units": 0, "revenue": 0.0, "orders": 0, "delivered": 0, "rto": 0})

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
        # couriers (order-level performance)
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

    # cost/RTO come from the AUTHORITATIVE shipments dataset (sm)
    shipping_available = sm["shipping_available"]
    S = sm["sums"]
    rto_total = sm["rto"]["total"]
    aov = round(net_revenue / total_orders, 2) if total_orders else None
    avg_qty = round(total_quantity / total_orders, 2) if total_orders else None

    total_expenses = round(sum(e.get("amount") or 0 for e in expenses), 2)

    # AUTHORITATIVE Other Operating Expenses — the SAME classification service used
    # by the Financial Engine. Only the OPERATING bucket counts; inventory / shipping
    # recharge / Meta recharge / internal transfers are excluded (no double counting).
    oe = await exp_cls.compute_operating(db, start.isoformat(), end.isoformat())
    other_operating_expenses = oe["operating_total"]
    expense_by_bucket = oe["by_bucket"]

    def cat(n):
        return round(sum(e.get("amount") or 0 for e in expenses if (e.get("category") or "") == n), 2)

    ad_spend, exp_ship, product_cost = cat(AD_CAT), cat(SHIP_CAT), cat(COGS_CAT)

    # AUTHORITATIVE product COGS (same engine as the Financial Dashboard) — snapshot-based over
    # the shipped, de-duplicated shipment population. Manual SKU COGS only; missing flagged.
    _cogs = await cogs_engine.get_cogs_for_period(start.isoformat(), end.isoformat())

    kpis = {
        # executive — AUTHORITATIVE shipment population (same source as Order Reconciliation & Financials)
        "total_orders": pop_shipped,                 # = Shipped Orders (dispatched, incl. RTO)
        "shipped_orders": pop_shipped,
        "total_shipments": pop_total_shipments,
        "delivered_orders": pop_delivered,
        "rto_orders": pop_rto,
        "cancelled_before_dispatch": pop_cancelled,
        "pending_unshipped": pop_pending,
        "unmatched_shipments": pop_unmatched,
        "rto_rate": pop_rto_rate,
        "delivered_rate": pop_delivered_rate,
        "matched_order_subset": matched_order_subset,
        "total_quantity": total_quantity if has_orders else None,
        "gross_revenue": gross_revenue if has_orders else None,
        "total_discounts": total_discounts if has_orders else None,
        "net_revenue": net_revenue if has_orders else None,
        "shipped_sales": pop_shipped_sales,
        "total_order_value": total_payment if has_orders else None,
        "money_received": round(money_received, 2) if has_orders else None,
        "money_to_be_received": round(money_pending, 2) if has_orders else None,
        # AOV (Shipped) = authoritative Shipped Sales ÷ Shipped Orders
        "aov": round(pop_shipped_sales / pop_shipped, 2) if pop_shipped else aov,
        "aov_matched_subset": aov,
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
        # shipping/logistics — SINGLE authoritative source (shared shipping service).
        # Forward + RTO (COD separate). Same numbers as the Financial Dashboard.
        "forward_shipping": round(S["fwd_all"], 2) if shipping_available else None,
        "rto_charge": round(S["rto_all"], 2) if shipping_available else None,
        "rto_cost_total": S["total_rto_cost"] if shipping_available else None,   # = RTO Shipping (return leg)
        "rto_round_trip_cost": sm["rto"].get("round_trip_cost") if shipping_available else None,  # analytics only
        "total_shipping": round(S["fwd_all"] + S["rto_all"], 2) if shipping_available else None,
        "total_shipment_cost": S["total_shipment_cost"] if shipping_available else None,  # = total_shipping (no COD)
        "cod_charges": round(S["cod_all"], 2) if shipping_available else None,   # separate, not in total/P&L
        "other_charges": None,
        # expenses
        "total_expenses": total_expenses,
        # AUTHORITATIVE product COGS (single source — same as Financial Dashboard)
        "cogs": _cogs["total_cogs"],
        "cogs_complete": _cogs["complete"],
        "cogs_missing_orders": _cogs["missing"]["orders"],
        "cogs_missing_units": _cogs["missing"]["units"],
        # AUTHORITATIVE Other Operating Expenses (same as Financial Engine)
        "other_operating_expenses": other_operating_expenses,
        "ad_spend": ad_spend if ad_spend else (0 if total_expenses else None),
        # margin uses ONLY charges attributable to the matched orders (apples-to-apples)
        "net_revenue_after_charges": (round(net_revenue - (S["fwd_matched"] + S["rto_matched"]), 2)
                                      if (has_orders and shipping_available) else None),
        "net_margin_after_charges": (round(net_revenue - (S["fwd_matched"] + S["rto_matched"] + S["cod_matched"]) - other_operating_expenses, 2)
                                     if has_orders else None),
    }

    order_rto_total = sum(buckets.get(s, 0) for s in RTO_STATUSES)

    # fulfilment with %
    def pctf(n):
        return round(n / total_orders * 100, 1) if total_orders else 0
    fnames = [("New", buckets.get("Pending", 0)), ("Processing", buckets.get("Processing", 0) + buckets.get("Pickup Pending", 0)),
              ("Picked Up", buckets.get("Picked Up", 0)), ("In Transit", buckets.get("In Transit", 0)),
              ("Delivered", buckets.get("Delivered", 0)), ("Cancelled", buckets.get("Cancelled", 0)),
              ("RTO", order_rto_total), ("RTO Received", buckets.get("RTO Received", 0)),
              ("NDR / Failed", buckets.get("NDR / Delivery Exception", 0) + buckets.get("Failed Delivery", 0)),
              ("Returned", buckets.get("Returned", 0))]
    fulfilment = [{"label": l, "count": c, "pct": pctf(c)} for l, c in fnames]

    # RTO analytics (AUTHORITATIVE — from the full shipments dataset)
    rto = sm["rto"]

    # Total shipment cost panel (AUTHORITATIVE — from the full shipments dataset)
    shipment_cost = sm["shipment_cost"]

    # courier performance: order-level counts + logistics cost from matched shipments
    clog = sm["courier_logistics"]
    courier_rows = sorted([{
        "courier": k, "orders": v["orders"], "delivered": v["delivered"], "rto": v["rto"],
        "rto_pct": round(v["rto"] / v["orders"] * 100, 1) if v["orders"] else 0,
        "delivery_pct": round(v["delivered"] / v["orders"] * 100, 1) if v["orders"] else 0,
        "revenue": round(v["revenue"], 2),
        "avg_forward": (round(clog[k]["fwd"] / clog[k]["n_charged"], 2)
                        if (k in clog and clog[k]["n_charged"]) else None),
        "total_shipping": (round(clog[k]["fwd"] + clog[k]["rto_freight"], 2)
                           if (k in clog and shipping_available) else None),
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
        "shipment_cost": shipment_cost,
        "shipment_match": sm["match"],
        "shipping_reconciliation": sm["shipping_reconciliation"],
        "couriers": courier_rows, "products": product_rows,
        "alerts": alerts, "rto_threshold": threshold,
        "series": series, "expense_categories": expense_categories,
        "expense_by_bucket": expense_by_bucket,
        "operating_expenses": {"amount": other_operating_expenses, "count": oe["operating_count"],
                               "by_source": oe["by_source"], "excluded": oe["excluded"],
                               "definition": "Authoritative Other Operating Expenses (classification service). "
                                             "Inventory / shipping recharge / Meta recharge / internal transfers excluded."},
        "shipping_available": shipping_available,
        "shipping_source": "Actual Shiprocket freight/RTO/COD charges from the /shipments API.",
        "shipping_note": (SHIPPING_NOTE if not shipping_available else
                          "Forward/RTO/COD charges are ACTUAL amounts from Shiprocket's /shipments API. "
                          "VAS, freight-GST, NDR and fuel surcharge are not itemised by the API. "
                          "Statement/passbook ledger & settlement amounts are not exposed via API "
                          "(download from the Shiprocket panel → Billing)."),
        "settlement_note": SETTLEMENT_NOTE,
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
        a["forward_shipping"] += o.get("forward_freight") if o.get("forward_freight") is not None else (o.get("forward_shipping_charge") or 0)
        if ns in RTO_STATUSES:
            a["rto"] += 1
            a["rto_charge"] += o.get("rto_freight") if o.get("rto_freight") is not None else (o.get("rto_charge") or 0)
    series = []
    for k in sorted(agg):
        v = {kk: (round(vv, 2) if isinstance(vv, float) else vv) for kk, vv in agg[k].items()}
        v["period"] = k
        v["total_shipping"] = round(v["forward_shipping"] + v["rto_charge"], 2)
        series.append(v)
    return {"group": group, "series": series}


@dashboard_router.get("/rto-table")
async def rto_table(start: str = None, end: str = None, courier: str = None,
                    product: str = None, rto_status: str = "all", user=Depends(get_current_user)):
    """Detailed per-shipment RTO cost table from the FULL shipments dataset
    (actual charges, no PII, incl. shipments not matched to an order)."""
    q = {"source_system": "shiprocket", "is_rto": True}
    if rto_status in ("RTO Initiated", "RTO In Transit", "RTO Received"):
        q["normalized_status"] = rto_status
    if courier:
        q["courier_name"] = courier
    if start or end:
        rng = {}
        if start: rng["$gte"] = start
        if end: rng["$lte"] = end + "T23:59:59"
        q["shipment_date"] = rng
    docs = await db.shipments.find(q, {"raw_payload": 0}).sort("shipment_date", -1).to_list(50000)
    rows = []
    for s in docs:
        if product and not any((product.lower() in (p.get("name") or "").lower()) for p in (s.get("products") or [])):
            continue
        ff = s.get("forward_freight")
        rf = s.get("rto_freight")
        cf = s.get("cod_fee")
        total = None
        if ff is not None or rf is not None:
            total = round((ff or 0) + (rf or 0), 2)
        rows.append({
            "order_id": s.get("order_external_id") or s.get("sr_order_id"),
            "matched": bool(s.get("matched")),
            "order_date": (s.get("shipment_date") or "")[:10],
            "order_value": s.get("order_value"),
            "quantity": sum(int(p.get("quantity") or 0) for p in (s.get("products") or [])),
            "shipment_id": s.get("shipment_id"),
            "awb": s.get("awb_number"),
            "courier": s.get("courier_name") or "—",
            "rto_status": s.get("normalized_status"),
            "forward_freight": ff,
            "rto_freight": rf,
            "vas_charges": None,
            "other_charges": cf,     # COD fee (rate-card; typically waived on RTO)
            "taxes": None,
            "total_rto_cost": total,
            "rto_date": (s.get("shipment_date") or "")[:10] or None,
        })
    couriers = sorted({(s.get("courier_name") or "Unmatched (courier n/a)") for s in docs})
    total_cost = round(sum((r["total_rto_cost"] or 0) for r in rows), 2)
    return {"count": len(rows), "rows": rows, "couriers": couriers,
            "total_rto_cost": total_cost,
            "note": "Total RTO Cost = actual forward freight + actual RTO return freight (Shiprocket /shipments API). "
                    "COD fee shown under 'Other' is the rate-card value and is typically waived on RTO — NOT added to Total RTO Cost. "
                    "VAS & taxes are not itemised by the Shiprocket API. Unmatched shipments still count toward RTO cost."}


@dashboard_router.get("/reconciliation")
async def reconciliation(user=Depends(get_current_user)):
    """Reconcile the dashboard's stored data against LIVE Shiprocket totals."""
    import shiprocket_integration as si
    cfg = await si._get_config()
    if not cfg:
        return {"connected": False}

    live_orders = live_shipments = live_rto = None
    wallet = None
    financial_note = ("Per-shipment freight / RTO / COD charges ARE reconciled from the Shiprocket "
                      "/shipments API (the authoritative logistics source). A full financial (money-in / money-out) "
                      "reconciliation is NOT possible via API: the statement/passbook ledger returns only the wallet "
                      "balance, and the settlement / COD-remittance list endpoints return 404. "
                      "Download the Shiprocket panel → Billing → Passbook / COD Remittance report for a full ledger match.")
    try:
        d = await si._sr(cfg, "GET", "/orders", params={"per_page": 1, "page": 1})
        meta = (d.get("meta") or {}).get("pagination") or {}
        live_orders = int(meta.get("total") or 0) or None
    except Exception:
        pass
    try:
        rows_all = await si._fetch_shipments(cfg)
        seen = set()
        live_shipments = 0
        live_rto = 0
        for s in rows_all:
            sid = str(s.get("id") or "")
            if not sid or sid in seen:
                continue
            seen.add(sid)
            live_shipments += 1
            if "RTO" in (s.get("status") or "").upper():
                live_rto += 1
    except Exception:
        pass
    try:
        w = await si._sr(cfg, "GET", "/account/details/wallet-balance")
        wallet = si._charge((w.get("data") or {}).get("balance_amount"))
    except Exception:
        pass

    db_orders = await db.orders.count_documents({"source_system": "shiprocket"})
    db_shipments = await db.shipments.count_documents({"source_system": "shiprocket"})
    db_rto = await db.shipments.count_documents({"source_system": "shiprocket", "is_rto": True})
    db_matched = await db.shipments.count_documents({"source_system": "shiprocket", "matched": True})
    db_charged = await db.shipments.count_documents({"source_system": "shiprocket", "has_actual_charges": True})

    def diff(a, b):
        return (a - b) if (a is not None and b is not None) else None

    return {
        "connected": True,
        "wallet_balance": wallet,
        "orders": {"shiprocket": live_orders, "dashboard": db_orders, "difference": diff(live_orders, db_orders),
                   "note": "Shiprocket's /orders API only exposes these orders to the API user. Used for order-value/revenue."},
        "shipments": {"shiprocket": live_shipments, "dashboard": db_shipments, "difference": diff(live_shipments, db_shipments),
                      "note": "Authoritative logistics dataset — used for shipment-cost & RTO-cost analytics."},
        "rto": {"shiprocket": live_rto, "dashboard": db_rto, "difference": diff(live_rto, db_rto)},
        "charges": {"shiprocket": live_shipments, "dashboard": db_charged, "difference": diff(live_shipments, db_charged),
                    "note": "Shipments stored with actual charges vs shipments available live."},
        "matching": {"total_shipments": db_shipments, "matched_to_orders": db_matched,
                     "unmatched": db_shipments - db_matched,
                     "note": "Unmatched shipments STILL count toward logistics/RTO cost totals."},
        "financial_note": financial_note,
    }
