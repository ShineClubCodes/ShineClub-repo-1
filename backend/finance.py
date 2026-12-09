"""ShineClub Financial Calculation Engine (Phase 8).

Sources ONLY: Shiprocket (operational/commerce), Meta Ads (advertising),
internal financial inputs (COGS, gateway fees, other operating expenses).
NO Shopify. NO Razorpay. No invented values — missing data is flagged, never
silently zeroed in a way that inflates profit. Every configurable calculation
returns its active definition/basis.
"""
import os
from datetime import date, datetime, timedelta, timezone
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Body

from database import db, now_iso
from auth import get_current_user
from shiprocket_integration import RTO_STATUSES
from shopify_integration import get_net_sales
from reconciliation import get_realized_net_sales
from shipment_population import get_shipped_sales
from shipping import compute_shipping
from shipping import DATE_LABEL

finance_router = APIRouter(prefix="/finance", tags=["finance"])
SETTINGS_ID = "singleton"

DEFAULT_SETTINGS = {
    "_id": SETTINGS_ID,
    "deduct_discounts": True,          # Net Sales = Gross - real Shiprocket discounts
    "date_basis": "order_date",        # order_date | delivery_date | rto_date
    "cpa_denominator": "orders",       # orders | delivered | meta_purchases
    "aov_denominator": "orders",       # orders | delivered
    "order_basis": "orders",           # profit-per-order denominator: orders | delivered
    "roas_revenue_basis": "net_sales", # net_sales | gross
    "mer_revenue_basis": "net_sales",  # net_sales | gross
    "historical_cpa_benchmark": 250,   # DISPLAY ONLY — never used in live calc
    "net_sales_source": "shopify",     # shopify (authoritative) | shiprocket (operational proxy)
    "shopify_net_sales": None,         # manual/imported Shopify Net Sales for the period; NO Shiprocket fallback
}

# Expense finance-classification is delegated to the SINGLE authoritative service
# (expense_classification.py). Only the OPERATING bucket is deducted from profit.
import expense_classification as exp_cls
import cogs_engine
import cogs_changes

DATE_FIELDS = {"order_date": "order_date", "delivery_date": "delivered_date", "rto_date": "rto_received_date"}
DATE_LABELS = {"order_date": "Order Date", "delivery_date": "Delivery Date", "rto_date": "RTO Date"}


# --------------------------------------------------------------------------- #
# PURE CALCULATOR (deterministic — unit-tested)
# --------------------------------------------------------------------------- #
def compute_contribution(net_sales, cogs, forward_shipping, rto_shipping, ad_spend, cod_fee=0.0, gateway_fees=0.0):
    """Contribution = Net Sales − COGS − Forward − RTO − Advertising − COD handling fee − Gateway Fees.

    `cod_fee` is the Shiprocket COD handling/collection fee charged TO the merchant
    (shipments.cod_fee ← /shipments charges.cod_charges). It is NOT the gross COD
    collected from customers (that is order revenue, never deducted here)."""
    return round(net_sales - cogs - forward_shipping - rto_shipping - ad_spend - cod_fee - gateway_fees, 2)


def compute_net_profit(contribution, other_expenses):
    """Net Profit = Contribution Profit − Other Operating Expenses."""
    return round(contribution - other_expenses, 2)


def compute_cpa(ad_spend, denominator):
    return round(ad_spend / denominator, 2) if denominator else None


def compute_aov(net_sales, denominator):
    return round(net_sales / denominator, 2) if denominator else None


def compute_roas(revenue, ad_spend):
    return round(revenue / ad_spend, 2) if ad_spend else None


def compute_rto_pct(rto, orders):
    return round(rto / orders * 100, 2) if orders else 0.0


# --------------------------------------------------------------------------- #
async def get_settings():
    s = await db.financial_settings.find_one({"_id": SETTINGS_ID})
    if not s:
        await db.financial_settings.insert_one({**DEFAULT_SETTINGS})
        return {**DEFAULT_SETTINGS}
    return {**DEFAULT_SETTINGS, **s}


@finance_router.get("/settings")
async def read_settings(user=Depends(get_current_user)):
    return await get_settings()


@finance_router.post("/settings")
async def update_settings(payload: dict = Body(...), user=Depends(get_current_user)):
    allowed = {k for k in DEFAULT_SETTINGS if k not in ("_id", "net_sales_source")}  # net_sales_source hard-locked to Shopify
    upd = {k: v for k, v in payload.items() if k in allowed}
    await db.financial_settings.update_one({"_id": SETTINGS_ID}, {"$set": {**upd, "updated_at": now_iso()}}, upsert=True)
    return await get_settings()


# ---- COGS (SKU-level internal input) ----
@finance_router.get("/cogs")
async def list_cogs(user=Depends(get_current_user)):
    rows = await db.cogs_config.find({}, {"_id": 0}).sort("sku", 1).to_list(5000)
    return rows


@finance_router.post("/cogs")
async def upsert_cogs(payload: dict = Body(...), user=Depends(get_current_user)):
    """Product display name only. Every COGS cost change goes through /cogs/preview + /cogs/apply."""
    sku = str(payload.get("sku") or "").strip()
    if not sku:
        raise HTTPException(status_code=400, detail="sku is required")
    if payload.get("unit_cogs") not in (None, ""):
        raise HTTPException(status_code=400, detail="COGS changes need a preview and approval: use POST /api/finance/cogs/preview")
    if not payload.get("product_name"):
        raise HTTPException(status_code=400, detail="product_name is required")
    return await cogs_engine.set_product_name(sku, payload["product_name"])


@finance_router.post("/cogs/preview")
async def cogs_preview(payload: dict = Body(...), user=Depends(get_current_user)):
    """Unified COGS change preview (set_current | add | correct | recalc). Writes nothing to COGS."""
    try:
        return await cogs_changes.preview(payload.get("action"), payload, user.get("email"))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@finance_router.post("/cogs/apply")
async def cogs_apply(payload: dict = Body(...), user=Depends(get_current_user)):
    """Apply an approved preview. Rejected if the timeline or order data changed since the preview."""
    try:
        return await cogs_changes.apply(payload.get("preview_id"), user.get("email"))
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=409, detail=str(e))


@finance_router.get("/cogs/audit")
async def cogs_audit(sku: str = None, user=Depends(get_current_user)):
    return await cogs_changes.audit_log(sku)


@finance_router.get("/cogs/timeline/{sku}")
async def cogs_timeline(sku: str, user=Depends(get_current_user)):
    return await cogs_engine.get_cogs_timeline(sku)


@finance_router.delete("/cogs/{sku}")
async def delete_cogs(sku: str, user=Depends(get_current_user)):
    if await db.order_line_cogs.count_documents({"sku": sku}):
        raise HTTPException(status_code=400, detail="This product has costed orders — correct its periods instead of deleting")
    await db.cogs_config.delete_one({"sku": sku})
    return {"ok": True}


# ---- Payment Gateway Fees (internal input — NOT Razorpay) ----
@finance_router.get("/gateway-fees")
async def list_fees(user=Depends(get_current_user)):
    rows = await db.gateway_fees.find({}).sort("date", -1).to_list(5000)
    for r in rows:
        r["id"] = str(r.pop("_id"))
    return rows


@finance_router.post("/gateway-fees")
async def add_fee(payload: dict = Body(...), user=Depends(get_current_user)):
    doc = {"amount": float(payload.get("amount") or 0), "date": payload.get("date") or date.today().isoformat(),
           "method": payload.get("method"), "description": payload.get("description"),
           "reference": payload.get("reference"), "created_at": now_iso()}
    r = await db.gateway_fees.insert_one(doc)
    doc.pop("_id", None)
    return {"id": str(r.inserted_id), **doc}


@finance_router.delete("/gateway-fees/{fee_id}")
async def delete_fee(fee_id: str, user=Depends(get_current_user)):
    from bson import ObjectId
    await db.gateway_fees.delete_one({"_id": ObjectId(fee_id)})
    return {"ok": True}


@finance_router.post("/shopify-net-sales")
async def set_shopify_net_sales(payload: dict = Body(...), user=Depends(get_current_user)):
    """Manually set/import Shopify Net Sales (authoritative). No Shiprocket fallback."""
    v = payload.get("net_sales")
    await db.financial_settings.update_one(
        {"_id": SETTINGS_ID},
        {"$set": {"shopify_net_sales": (None if v in (None, "") else float(v)),
                  "net_sales_source": payload.get("source", "shopify"), "updated_at": now_iso()}}, upsert=True)
    return await get_settings()


# ---- Expense classification (authoritative service; cash movements ≠ P&L) ----
@finance_router.get("/expenses")
async def list_expenses(start: str = None, end: str = None, user=Depends(get_current_user)):
    res = await exp_cls.compute_operating(db, start, end)
    out = [{
        "id": e["id"], "date": e["date"], "description": e["description"],
        "amount": e["amount"], "finance_category": e["bucket"],
        "bucket_label": e["bucket_label"], "include_in_profit": e["included_in_ooe"],
        "auto": not e["manual_override"], "reason": e["reason"],
        "source": e["source_type"], "orig_category": e["orig_category"],
        "date_estimated": e["date_estimated"], "notes": None,
    } for e in res["entries"]]
    return {"expenses": out,
            "by_category": res["by_bucket"],
            "by_bucket": res["by_bucket"],
            "operating_total": res["operating_total"],
            "excluded": res["excluded"],
            "labels": exp_cls.BUCKET_LABELS,
            "rules": {b: exp_cls.REASONS[b] for b in exp_cls.BUCKETS}}


@finance_router.get("/expense-audit")
async def expense_audit(start: str = None, end: str = None, user=Depends(get_current_user)):
    """Full classification audit — every expense with its P&L treatment + reason."""
    return await exp_cls.audit(db, start, end)


@finance_router.post("/expenses/{expense_id}/classify")
async def classify(expense_id: str, payload: dict = Body(...), user=Depends(get_current_user)):
    from bson import ObjectId
    cat = payload.get("finance_category") or payload.get("pnl_bucket")
    if cat not in exp_cls.BUCKETS:
        raise HTTPException(status_code=400, detail=f"bucket must be one of {exp_cls.BUCKETS}")
    await db.expenses.update_one({"_id": ObjectId(expense_id)},
                                 {"$set": {"pnl_bucket": cat, "updated_at": now_iso()}})
    return {"id": expense_id, "finance_category": cat, "include_in_profit": exp_cls.included(cat)}


# --------------------------------------------------------------------------- #
async def _cogs_map():
    rows = await db.cogs_config.find({}, {"_id": 0}).to_list(5000)
    return {str(r["sku"]): r["unit_cogs"] for r in rows if r.get("unit_cogs") is not None}


def _prod_key(it):
    """Stable product identity: SKU first, else product-id, else name (flagged)."""
    sku = str(it.get("sku") or "").strip()
    if sku:
        return sku, True
    pid = str(it.get("product_id") or "").strip()
    if pid:
        return pid, True
    return str(it.get("name") or "?").strip(), False


@finance_router.get("/products")
async def products(search: str = None, sort: str = "units",
                   start: str = None, end: str = None, user=Depends(get_current_user)):
    """AUTHORITATIVE Product panel. Auto-discovers products from the FULL shipment population
    (idempotent), merges the persistent catalog + manual COGS, and reports period product
    profitability. COGS is manual-only; missing is flagged, never fabricated."""
    e = date.fromisoformat(end) if end else date.today()
    st = date.fromisoformat(start) if start else date(2024, 1, 1)
    await cogs_engine.discover_products()                       # keep catalog current (no COGS written)
    catalog = {c["_id"]: c for c in await db.products.find({}).to_list(20000)}
    analytics = await cogs_engine.product_analytics(st.isoformat(), e.isoformat())
    an = {p["product_key"]: p for p in analytics["products"]}
    out = []
    keys = set(catalog) | set(an)
    for key in keys:
        c = catalog.get(key, {})
        a = an.get(key, {})
        cfg = await db.cogs_config.find_one({"sku": c.get("sku") or key}, {"_id": 0}) or {}
        uc = cfg.get("unit_cogs")
        out.append({
            "product_id": key, "sku": c.get("sku") or (key if c.get("has_stable_id", True) else None),
            "name": cfg.get("product_name") or c.get("name") or a.get("name") or key,
            "discovered_name": c.get("discovered_name"),
            "variant": None,
            "shopify_product_id": None, "shopify_variant_id": None,
            "shiprocket_ids": c.get("product_ids") or [],
            "source": ", ".join(c.get("sources") or ["shiprocket"]),
            "has_stable_id": c.get("has_stable_id", True),
            "unit_cogs": uc, "currency": "INR",
            "units_sold": a.get("units", 0), "revenue": a.get("sales", 0),
            "total_cogs": a.get("total_cogs"),
            "revenue_after_cogs": a.get("gross_profit"),
            "margin_pct": a.get("gross_margin_pct"), "cogs_pct": a.get("cogs_pct"),
            "status": "configured" if uc is not None else "not_configured",
            "cogs_status": "set" if uc is not None else ("no_current" if cogs_engine.normalized_history(cfg) else "missing"),
            "units_missing_cogs": a.get("units_missing_cogs", 0),
            "active": c.get("active", True),
            "mapping_status": c.get("mapping_status", "ok"),
            "effective_date": cfg.get("effective_date"),
            "history_versions": len(cfg.get("history") or []),
            "last_synced": c.get("last_synced"),
            "last_updated": cfg.get("updated_at"),
            "name_variants": (c.get("name_variants") or None),
        })
    if search:
        sq = search.lower()
        out = [p for p in out if sq in (p["name"] or "").lower() or sq in str(p["product_id"]).lower()
               or sq in str(p["sku"] or "").lower()]
    keymap = {"units": lambda p: -p["units_sold"], "unit_cogs": lambda p: -(p["unit_cogs"] or 0),
              "total_cogs": lambda p: -(p["total_cogs"] or 0), "name": lambda p: (p["name"] or "").lower()}
    out.sort(key=keymap.get(sort, keymap["units"]))
    total_units = sum(p["units_sold"] for p in out)
    with_cogs = sum(1 for p in out if p["cogs_status"] == "set")
    total_cogs = round(sum(p["total_cogs"] or 0 for p in out), 2)
    missing_units = sum(p["units_missing_cogs"] for p in out)
    conflicts = sum(1 for p in out if p["mapping_status"] == "conflict")
    return {
        "products": out,
        "summary": {"total_products": len(out), "with_cogs": with_cogs,
                    "missing_cogs": len(out) - with_cogs, "total_units_sold": total_units,
                    "total_cogs": total_cogs, "units_missing_cogs": missing_units,
                    "mapping_conflicts": conflicts},
        "period": {"start": st.isoformat(), "end": e.isoformat()},
        "note": "Products auto-discovered from the FULL Shiprocket shipment population (matched AND "
                "unmatched, via /orders/show line items). SKU is the stable key. Manual COGS only; "
                "Shopify/Shiprocket never set or overwrite COGS. Missing COGS is flagged, never ₹0.",
    }


@finance_router.get("/products/data-quality")
async def products_data_quality(start: str = None, end: str = None, user=Depends(get_current_user)):
    """COGS data-quality audit for a period: products/units/orders/sales with missing COGS."""
    e = date.fromisoformat(end) if end else date.today()
    st = date.fromisoformat(start) if start else date(2024, 1, 1)
    cogs = await cogs_engine.get_cogs_for_period(st.isoformat(), e.isoformat())
    analytics = await cogs_engine.product_analytics(st.isoformat(), e.isoformat())
    missing_products = [p for p in analytics["products"] if p["cogs_status"] == "missing"]
    return {
        "period": {"start": st.isoformat(), "end": e.isoformat()},
        "total_cogs": cogs["total_cogs"],
        "complete": cogs["complete"],
        "lines_with_cogs": cogs["lines_with_cogs"], "lines_missing_cogs": cogs["lines_missing_cogs"],
        "shipments_included": cogs["shipments_included"],
        "orders_affected": cogs["missing"]["orders"],
        "units_affected": cogs["missing"]["units"],
        "sales_affected": cogs["missing"]["revenue"],
        "missing_by_product": [{"sku": p["sku"], "name": p["name"], "units": p["units"],
                                "sales": p["sales"], "units_missing_cogs": p["units_missing_cogs"]}
                               for p in missing_products],
        "note": "Shipments with missing product COGS are NEVER dropped — they count fully in sales, "
                "RTO, shipped population and all operational metrics. Only the COGS component is flagged.",
    }


@finance_router.post("/products/discover")
async def discover(user=Depends(get_current_user)):
    """Manually run product discovery + apply known COGS (idempotent)."""
    d = await cogs_engine.discover_products()
    a = await cogs_engine.apply_cogs(only_missing=True)
    return {"discovery": d, "cogs_applied": a}


@finance_router.post("/products/{product_key}/map")
async def map_product(product_key: str, payload: dict = Body(...), user=Depends(get_current_user)):
    """Manual product mapping/merge for SKUs that are the SAME product. Merges `source_key`
    (or a list `source_keys`) INTO `product_key` (the canonical SKU). Durable: writes an alias
    in `product_merges` so future discovery/COGS roll the merged SKUs into the canonical product.
    COGS is NEVER changed automatically — the canonical SKU's manual COGS applies to all."""
    target = product_key
    action = payload.get("action", "merge")
    if action == "resolve_conflict":
        await db.products.update_one({"_id": target}, {"$set": {"mapping_status": "ok", "updated_at": now_iso()}})
        return {"ok": True, "product_key": target, "mapping_status": "ok"}
    sources = payload.get("source_keys") or ([payload.get("source_key")] if payload.get("source_key") else [])
    sources = [str(s).strip() for s in sources if s and str(s).strip() and str(s).strip() != target]
    if not sources:
        raise HTTPException(status_code=400, detail="source_key/source_keys required and must differ from target")
    for source in sources:
        await db.product_merges.update_one({"_id": source}, {"$set": {"_id": source, "canonical": target, "merged_at": now_iso()}}, upsert=True)
        await db.order_line_cogs.update_many({"sku": source}, {"$set": {"sku": target}})
        await db.products.update_one({"_id": target}, {"$addToSet": {"merged_from": source}})
        await db.products.delete_one({"_id": source})
        # remove the alias SKU's standalone COGS config so only the canonical COGS applies
        await db.cogs_config.delete_one({"sku": source})
    await db.products.update_one({"_id": target}, {"$set": {"mapping_status": "ok", "updated_at": now_iso()}})
    # rebuild snapshots + catalog so aggregates reflect the merge immediately
    await cogs_engine.discover_products()
    await cogs_changes.resnapshot_skus(list(sources) + [target], "product_merge", user.get("email"))
    await db.reconciliation_cache.delete_many({})
    return {"ok": True, "merged": sources, "into": target}


@finance_router.get("/products/suggested-merges")
async def suggested_merges(user=Depends(get_current_user)):
    """Likely-duplicate products to review (never auto-merged)."""
    return await cogs_engine.suggest_merges()


@finance_router.post("/products/{product_key}/unmerge")
async def unmerge_product(product_key: str, user=Depends(get_current_user)):
    """Undo merges into this canonical product (removes its aliases)."""
    aliases = [x["_id"] for x in await db.product_merges.find({"canonical": product_key}).to_list(1000)]
    r = await db.product_merges.delete_many({"canonical": product_key})
    await cogs_engine.discover_products()
    await cogs_changes.resnapshot_skus(aliases + [product_key], "product_unmerge", user.get("email"))
    await db.reconciliation_cache.delete_many({})
    return {"ok": True, "aliases_removed": r.deleted_count}


@finance_router.get("/report")
async def report(start: str = None, end: str = None, date_basis: str = None, user=Depends(get_current_user)):
    s = await get_settings()
    basis = date_basis or s["date_basis"]
    if basis not in DATE_FIELDS:
        basis = "order_date"
    field = DATE_FIELDS[basis]
    today = date.today()
    e = date.fromisoformat(end) if end else today
    st = date.fromisoformat(start) if start else (e - timedelta(days=364))
    lo, hi = st.isoformat(), (e + timedelta(days=1)).isoformat()

    orders = await db.orders.find(
        {"source_system": "shiprocket", field: {"$gte": lo, "$lt": hi}},
        {"raw_payload": 0}).to_list(200000)

    cogs_map = await _cogs_map()
    warnings = []

    n_orders = len(orders)
    quantity = sum(int(o.get("quantity") or 0) for o in orders)
    gross = round(sum(o.get("payment") or 0 for o in orders), 2)
    sr_net_sales = round(sum((o.get("net_revenue") if s["deduct_discounts"] else o.get("payment")) or 0 for o in orders), 2)
    # NET SALES: Shopify authoritative ONLY — hard-blocked, NO Shiprocket fallback under any setting.
    # REVENUE BASIS = AUTHORITATIVE SHIPPED SALES (reconciled Shopify+Shiprocket shipment population).
    # Single source of truth (shipment_population.get_shipped_sales). Shipped = actually dispatched
    # (incl RTO), cancelled-before-dispatch excluded, financial value reconciled from both sources.
    net_sales_source = "shipped_sales_reconciled"
    shipped = await get_shipped_sales(st.isoformat(), e.isoformat())
    recon_rev = await get_realized_net_sales(st.isoformat(), e.isoformat())  # secondary reference
    shopify_ns_manual = s.get("shopify_net_sales")
    if shipped.get("available"):
        net_sales = round(float(shipped["shipped_sales"]), 2)
        net_sales_available = True
        net_sales_method = "shipped_sales_reconciled"
    elif shopify_ns_manual is not None:
        net_sales = round(float(shopify_ns_manual), 2)
        net_sales_available = True
        net_sales_method = "manual_entry"
        warnings.append({"type": "shopify_net_sales_manual",
                         "message": "Net Sales is a MANUAL entry (shipment reconciliation unavailable)."})
    else:
        net_sales = None
        net_sales_available = False
        net_sales_method = "unavailable"
        warnings.append({"type": "shipped_sales_unavailable",
                         "message": "Shipped Sales unavailable — no shipped shipments/financial values for this period. "
                                    "Contribution & Net Profit are N/A. Shiprocket order value (₹%s) shown as a proxy." % sr_net_sales})
    ns_for_calc = net_sales if net_sales is not None else 0.0
    deductions = round(gross - sr_net_sales, 2)

    # AUTHORITATIVE ORDER/SHIPMENT POPULATION — the SAME service that drives the Order
    # Reconciliation screen (shipment_population.compute_population, via get_shipped_sales).
    # ALL order-status KPIs and denominators (Orders/Shipped/Delivered/RTO/Cancelled/Pending,
    # RTO rate, CPA, AOV, Profit-per-order) derive from this, NOT the old db.orders (373) subset.
    # RTO stays inside Shipped (it was dispatched). Cancelled-before-dispatch / pending are excluded.
    pop = shipped.get("population") or {}
    total_shipments = int(pop.get("total_shipments") or 0)
    shipped_orders = int(pop.get("shipped_orders") or 0)
    delivered = int(pop.get("delivered_orders") or 0)
    rto = int(pop.get("rto_orders") or 0)
    cancelled = int(pop.get("cancelled_before_dispatch") or 0)
    pending_unshipped = int(pop.get("unshipped_pending") or 0)
    unmatched_shipments = int(pop.get("unmatched_shipments") or 0)
    matched_order_count = len(orders)          # legacy matched-order subset (Shiprocket /orders API)
    # Authoritative order population = Shipped shipments (dispatched, incl. RTO).
    n_orders = shipped_orders

    pay_received = pay_pending = cod_received = cod_pending = prepaid = 0.0

    for o in orders:
        ns = o.get("normalized_status") or "Other"
        pay = o.get("payment") or 0
        is_rto = ns in RTO_STATUSES
        # payments (Shiprocket-available only)
        if o.get("is_cod"):
            if ns == "Delivered":
                pay_received += pay; cod_received += pay
            elif ns not in ("Cancelled", "Returned") and not is_rto:
                pay_pending += pay; cod_pending += pay
        else:
            if ns not in ("Cancelled", "Returned"):
                pay_received += pay; prepaid += pay

    # COGS — AUTHORITATIVE product + COGS engine (single source). Snapshot-based applied COGS
    # over the FULL shipped, de-duplicated shipment population (matched AND unmatched), aligned
    # 1:1 with Shipped Sales. Manual SKU COGS only; missing is flagged, NEVER fabricated.
    cogs = await cogs_engine.get_cogs_for_period(st.isoformat(), e.isoformat())
    cogs_total = cogs["total_cogs"]
    cogs_missing_skus = set(cogs["missing"]["skus"])
    cogs_missing_orders = cogs["missing"]["orders"]
    cogs_missing_revenue = cogs["missing"]["revenue"]
    cogs_missing_units = cogs["missing"]["units"]
    cogs_breakdown_list = cogs["breakdown"]

    # SHIPPING — SINGLE authoritative source (shared shipping service). Sourced from the
    # full `shipments` collection on SHIPMENT DATE basis (all shipments incl. unmatched),
    # NOT order-level fields. Identical numbers to the Business Dashboard by construction.
    ship = await compute_shipping(st.isoformat(), e.isoformat())
    forward = ship["forward_shipping"] or 0.0
    rto_ship = ship["rto_shipping"] or 0.0
    total_shipping = ship["total_shipping"] or 0.0
    fwd_missing = ship["shipments_missing_charges"]
    warnings.extend(ship["warnings"])

    # Advertising — Meta (base spend by ad date) + configurable tax => Total Ad Cost
    meta_cfg = await db.meta_config.find_one({"_id": "singleton"})
    tax_rate = (meta_cfg or {}).get("tax_rate", 18.0)
    ins = await db.meta_insights.find(
        {"source_system": "meta_ads", "date": {"$gte": lo, "$lte": e.isoformat()}}, {"_id": 0}).to_list(200000)
    base_ad_spend = round(sum(x.get("spend") or 0 for x in ins), 2)
    ad_tax = round(base_ad_spend * tax_rate / 100, 2)
    total_ad_cost = round(base_ad_spend + ad_tax, 2)
    meta_purchases = sum(int(x.get("purchases") or 0) for x in ins)
    meta_purchase_value = round(sum(x.get("purchase_value") or 0 for x in ins), 2)
    meta_reported_roas = compute_roas(meta_purchase_value, base_ad_spend)
    if not ins:
        warnings.append({"type": "missing_meta_spend", "message": "No Meta ad-spend data in this period."})

    # Gateway fees (internal; NOT Razorpay)
    fee_rows = await db.gateway_fees.find({"date": {"$gte": lo, "$lte": e.isoformat()}}, {"_id": 0}).to_list(5000)
    gateway_configured = await db.gateway_fees.count_documents({}) > 0
    gateway_fees = round(sum(f.get("amount") or 0 for f in fee_rows), 2)
    if not gateway_configured:
        warnings.append({"type": "gateway_fees_not_configured",
                         "message": "Payment Gateway Fees: Not configured — excluded from profit (treated as ₹0; configure to include)."})

    # Other operating expenses — AUTHORITATIVE classification service (single source).
    # Every genuine business expense that is NOT inventory / shipping recharge /
    # Meta recharge / internal transfer is an Other Operating Expense. Same numbers
    # used by the Business Dashboard, charts and AI summaries.
    exp_agg = await exp_cls.compute_operating(db, lo, e.isoformat())
    other_expenses = exp_agg["operating_total"]
    excluded_cash = exp_agg["excluded"]
    exp_by_bucket = exp_agg["by_bucket"]
    if excluded_cash:
        warnings.append({"type": "cash_movements_excluded",
                         "message": "Inventory purchases / Shiprocket recharges / Meta recharges / internal transfers are "
                                    "excluded from Other Operating Expenses (inventory via COGS; freight via /shipments; "
                                    "ad spend via Meta; transfers are not expenses)."})

    # data-quality flags
    if cogs_missing_orders:
        warnings.append({"type": "missing_cogs",
                         "message": f"COGS missing for {cogs_missing_orders} order(s) / {len(cogs_missing_skus)} SKU(s); "
                                    f"₹{round(cogs_missing_revenue,2)} net sales affected. COGS shown is PARTIAL.",
                         "affected_orders": cogs_missing_orders,
                         "affected_revenue": round(cogs_missing_revenue, 2),
                         "skus": sorted(cogs_missing_skus)[:50]})

    # P&L
    ad_spend_for_pl = total_ad_cost      # Phase-7 rule: Total Ad Cost used in profit math
    # COD HANDLING FEE — verified: shipments.cod_fee ← /shipments charges.cod_charges,
    # the per-shipment fee Shiprocket charges the merchant (NOT gross customer COD).
    cod_handling_fee = ship["cod_charges"] or 0.0
    # Freight GST (uploaded from the Shiprocket panel — not in the API). A real shipping tax
    # cost; reduces Contribution & Net Profit as its own labelled line. Zero if nothing uploaded.
    import shiprocket_billing
    freight_gst = await shiprocket_billing.get_freight_gst()
    cod_remitted = await shiprocket_billing.get_cod_remitted()
    contribution = compute_contribution(ns_for_calc, cogs_total, forward, rto_ship, ad_spend_for_pl, cod_handling_fee, gateway_fees)
    contribution = round(contribution - freight_gst, 2)
    net_profit = compute_net_profit(contribution, other_expenses)

    # AUTHORITATIVE P&L — profit_engine (realized/delivered revenue on delivery date, COGS on
    # delivered lines only, actual charges, Razorpay fees once, Meta actual spend, OOE).
    import profit_engine
    pe = await profit_engine.compute_profit(st.isoformat(), e.isoformat())
    pe = {k: v for k, v in pe.items() if k != "_trace"}
    shipped_sales_reference = net_sales
    net_sales = ns_for_calc = pe["revenue"]["realized_net_sales"]
    net_sales_available = True
    net_sales_method = "realized_delivered_sales"
    net_sales_source = "realized_delivered_sales"
    cogs_total = pe["costs"]["cogs"]["amount"]
    cogs_missing_orders = pe["costs"]["cogs"]["missing_orders"]
    cogs_missing_revenue = pe["costs"]["cogs"]["missing_revenue"]
    gateway_fees = pe["costs"]["razorpay_fees"]["amount"]
    gateway_configured = True
    other_expenses = pe["costs"]["other_operating_expenses"]["amount"]
    freight_gst = 0.0
    contribution = pe["profit"]["contribution_profit"]
    net_profit = pe["profit"]["net_profit"]
    warnings = [w for w in warnings if w.get("type") not in ("gateway_fees_not_configured", "missing_cogs")]
    for c in pe["integrity"]["checks"]:
        if c["status"] != "pass":
            warnings.append({"type": f"integrity_{c['id']}", "message": f"{c['label']}: {c['detail']}"})

    # gross COD collected FROM customers (revenue money-flow, NOT an expense) — kept separate
    cod_customer_collection = round(cod_received + cod_pending, 2)

    # denominators
    denoms = {"orders": n_orders, "delivered": delivered, "meta_purchases": meta_purchases}
    cpa_den = denoms.get(s["cpa_denominator"], n_orders)
    aov_den = denoms.get(s["aov_denominator"], n_orders)
    po_den = denoms.get(s["order_basis"], n_orders)
    roas_rev = ns_for_calc if s["roas_revenue_basis"] == "net_sales" else gross
    mer_rev = ns_for_calc if s["mer_revenue_basis"] == "net_sales" else gross

    cogs_complete = cogs_missing_orders == 0
    partial = not pe["integrity"]["fully_reconciled"]
    data_quality = "PARTIALLY RECONCILED" if partial else "COMPLETE"

    return {
        "period": {"start": st.isoformat(), "end": e.isoformat()},
        "date_basis": basis, "date_basis_label": DATE_LABELS[basis],
        "partial_incomplete": partial,
        "data_quality": data_quality,
        "net_sales_source": net_sales_source,
        "net_sales_method": net_sales_method,
        "revenue": {
            "gross_order_value": {"amount": gross, "source": "Shiprocket matched-order subset (operational proxy)", "date_basis": DATE_LABELS[basis],
                                  "definition": "Σ Shiprocket order total for the matched-order subset — NOT Net Sales, NOT the order population"},
            "net_sales": {"amount": net_sales, "available": net_sales_available,
                          "source": "Realized Net Sales — delivered orders (Shopify net / Shiprocket value)",
                          "method": net_sales_method,
                          "label": "Realized Net Sales — delivered orders",
                          "date_basis": "Actual delivery date",
                          "shipped_sales_reference": shipped_sales_reference,
                          "period": {"start": st.isoformat(), "end": e.isoformat()},
                          "shipped_orders": shipped.get("shipped_orders"),
                          "value_reconciliation": shipped.get("value_reconciliation"),
                          "realized_net_sales": recon_rev.get("realized_net_sales"),
                          "shopify_net_sales": recon_rev.get("shopify_net_sales"),
                          "realized_rule": recon_rev.get("rule"),
                          "error": None if net_sales_available else "Shipped Sales unavailable",
                          "unavailable_message": None if net_sales_available else "Shipped Sales unavailable",
                          "shiprocket_proxy": sr_net_sales,
                          "definition": "Shipped Sales = Σ reconciled financial value of shipped shipments (incl RTO, excl cancelled-before-dispatch); each order counted once. Revenue basis for profit."},
            "deductions": {"amount": deductions, "definition": "Shiprocket discounts (proxy)"},
        },
        "excluded_cash_movements": excluded_cash,
        "orders": {"count": n_orders, "shipped": shipped_orders, "total_shipments": total_shipments,
                   "quantity": quantity, "delivered": delivered, "cancelled": cancelled, "rto": rto,
                   "pending_unshipped": pending_unshipped, "unmatched_shipments": unmatched_shipments,
                   "rto_pct": compute_rto_pct(rto, shipped_orders),
                   "delivered_pct": compute_rto_pct(delivered, shipped_orders),
                   "matched_order_subset": matched_order_count,
                   "population_source": "Authoritative Shiprocket shipment population (same as Order Reconciliation)",
                   "date_basis": "Shipment Date (authoritative population)"},
        "payments": {
            "received": {"amount": round(pay_received, 2), "source": "Shiprocket", "date_basis": "Delivery (COD) / Order (prepaid)"},
            "pending": {"amount": round(pay_pending, 2), "source": "Shiprocket"},
            "cod_received": round(cod_received, 2), "cod_pending": round(cod_pending, 2),
            "prepaid": round(prepaid, 2),
            "note": "Shiprocket payment info only — NOT Razorpay settlements. Payment received ≠ revenue.",
        },
        "cogs": {"amount": cogs_total, "source": "Internal (manual, SKU-level) — authoritative COGS engine",
                 "complete": cogs_complete,
                 "missing_orders": cogs_missing_orders, "missing_skus": sorted(cogs_missing_skus)[:50],
                 "missing_units": cogs_missing_units,
                 "affected_revenue": round(cogs_missing_revenue, 2),
                 "definition": "Σ(Unit COGS × Quantity) via snapshot-based applied COGS over the shipped, de-duplicated shipment population",
                 "lines_with_cogs": cogs["lines_with_cogs"], "lines_missing_cogs": cogs["lines_missing_cogs"],
                 "basis": cogs["basis"],
                 "breakdown": cogs_breakdown_list[:50]},
        "shipping": {"forward": {"amount": ship["forward_shipping"], "source": "Shiprocket /shipments (all shipments)", "date_basis": DATE_LABEL},
                     "rto": {"amount": ship["rto_shipping"], "source": "Shiprocket /shipments (all shipments)"},
                     "cod_charges": {"amount": ship["cod_charges"], "note": "COD handling FEE charged by Shiprocket to the merchant — deducted ONCE in Contribution (NOT part of the shipping total; NOT the gross customer COD)."},
                     "total": ship["total_shipping"], "available": ship["available"],
                     "date_basis": DATE_LABEL,
                     "definition": "Forward Shipping (Σ forward_freight, all shipments) + RTO Shipping (Σ rto_freight). No double counting. Shipment Date basis."},
        "cod": {
            "handling_fee": {"amount": ship["cod_charges"], "used_in_pl": cod_handling_fee,
                             "field": "shipments.cod_fee ← Shiprocket /shipments charges.cod_charges",
                             "definition": "Per-shipment COD handling/collection FEE charged BY Shiprocket TO the merchant (rate-card ~₹26–71/shipment). Deducted ONCE in Contribution.",
                             "shipments_charged": ship["shipments_with_cod"]},
            "customer_collection": {"amount": cod_customer_collection,
                                    "field": "orders.payment where is_cod=true (Shiprocket)",
                                    "definition": "GROSS COD amount collected FROM customers (received + pending). This is revenue money-flow, NOT an expense — never deducted.",
                                    "received": round(cod_received, 2), "pending": round(cod_pending, 2)},
        },
        "shipping_reconciliation": ship["reconciliation"] | {"fields_used": ship["fields_used"],
                                    "shipments_total": ship["shipments_total"], "shipments_matched": ship["shipments_matched"],
                                    "shipments_unmatched": ship["shipments_unmatched"], "shipments_missing_charges": ship["shipments_missing_charges"],
                                    "shipments_with_forward": ship["shipments_with_forward"], "shipments_with_rto_freight": ship["shipments_with_rto_freight"],
                                    "rto_round_trip_cost": ship["rto_round_trip_cost"], "warnings": ship["warnings"]},
        "financial_reconciliation": {
            "note": "Every underlying transaction belongs to exactly ONE financial category — no amount is deducted twice.",
            "shiprocket_fields": {
                "forward_freight": {"field": "shipments.forward_freight ← /shipments charges.charge_weight_amount (fallback applied_weight_amount)",
                                    "meaning": "Actual forward-leg freight billed to the merchant.", "in_pl": "Contribution (Forward Shipping)", "amount": ship["forward_shipping"]},
                "rto_freight": {"field": "shipments.rto_freight ← /shipments charges.charged_weight_amount_rto",
                                "meaning": "Actual return-leg freight for RTO shipments billed to the merchant.", "in_pl": "Contribution (RTO Shipping)", "amount": ship["rto_shipping"]},
                "cod_collection": {"field": "orders.payment where is_cod=true",
                                   "meaning": "Gross COD collected FROM customers.", "in_pl": "NOT an expense — revenue money-flow only, kept separate.", "amount": cod_customer_collection},
                "cod_handling_fee": {"field": "shipments.cod_fee ← /shipments charges.cod_charges",
                                     "meaning": "COD handling FEE charged BY Shiprocket TO the merchant.", "in_pl": "Contribution (COD Handling Fee) — deducted once.", "amount": ship["cod_charges"]},
                "shiprocket_recharge": {"field": "expenses → shipping bucket (classification service)",
                                        "meaning": "Wallet top-up / cash funding into Shiprocket.", "in_pl": "EXCLUDED — cash movement; actual freight already captured from /shipments.", "amount": excluded_cash.get("shipping", 0.0)},
                "meta_recharge": {"field": "expenses → meta bucket (classification service)",
                                  "meaning": "Meta ad-account top-up / cash funding.", "in_pl": "EXCLUDED — cash movement; actual spend captured from Meta API.", "amount": excluded_cash.get("meta", 0.0)},
                "inventory_purchase": {"field": "expenses → inventory bucket (classification service)",
                                       "meaning": "Inventory acquisition (stock/cash movement).", "in_pl": "EXCLUDED — recognised via COGS when sold, never an extra P&L expense.", "amount": excluded_cash.get("inventory", 0.0)},
                "internal_transfer": {"field": "expenses → transfer bucket (classification service)",
                                      "meaning": "Internal transfer / capital movement (e.g. cash into bank).", "in_pl": "EXCLUDED — money merely moved; not a business expense.", "amount": excluded_cash.get("transfer", 0.0)},
            },
            "date_basis": {"shipping": DATE_LABEL, "orders_cogs_payments": DATE_LABELS[basis], "advertising": "Meta Ad Spend Date", "net_sales": "Shopify order-created date"},
        },
        "advertising": {"base_ad_spend": base_ad_spend, "tax_rate": tax_rate, "tax_amount": ad_tax,
                        "total_ad_cost": total_ad_cost, "source": "Meta Ads", "date_basis": "Meta Ad Spend Date",
                        "definition": "Total Ad Cost = Base Meta spend + configured tax; used in profit math"},
        "gateway_fees": {"amount": gateway_fees if gateway_configured else None,
                         "configured": gateway_configured, "source": "Internal (manual)",
                         "used_in_pl": gateway_fees, "note": None if gateway_configured else "Not configured"},
        "cod_handling_fee": {"amount": cod_handling_fee, "used_in_pl": cod_handling_fee,
                             "source": "Shiprocket /shipments (charges.cod_charges)",
                             "definition": "COD handling fee charged to the merchant — deducted once in Contribution."},
        "other_expenses": {"amount": other_expenses, "source": "Internal — authoritative expense classification (OPERATING bucket)",
                           "date_basis": "Expense Date", "excluded_cash_movements": excluded_cash,
                           "by_bucket": exp_by_bucket, "operating_count": exp_agg["operating_count"],
                           "by_source": exp_agg["by_source"],
                           "definition": "Σ every genuine business expense classified as Other Operating Expense "
                                         "(not inventory, shipping/Shiprocket recharge, Meta recharge, or internal transfer)."},
        "metrics": {
            "cpa": {"value": compute_cpa(base_ad_spend, cpa_den), "basis": f"Meta Spend ÷ {s['cpa_denominator']} ({cpa_den} shipped orders)",
                    "definition": "Cost per shipped order = Meta base ad spend ÷ authoritative Shipped Orders (shipment population)."},
            "aov": {"value": compute_aov(ns_for_calc, aov_den) if net_sales_available else None, "revenue_basis": "Shipped Sales",
                    "order_basis": f"{s['aov_denominator']} ({aov_den} shipped)", "date_basis": "Shipment population",
                    "definition": "Shipped AOV = Shipped Sales ÷ authoritative Shipped Orders (shipment population)."},
            "business_roas": {"value": compute_roas(roas_rev, base_ad_spend),
                              "revenue_basis": s["roas_revenue_basis"], "date_basis": DATE_LABELS[basis],
                              "definition": "Shipped Sales ÷ Meta ad spend"},
            "meta_roas": {"value": meta_reported_roas, "definition": "Meta-reported purchase value ÷ Meta spend",
                          "source": "Meta Ads"},
            "mer": {"value": compute_roas(mer_rev, base_ad_spend), "revenue_basis": s["mer_revenue_basis"],
                    "ad_spend_basis": "Meta base spend", "date_basis": DATE_LABELS[basis]},
            "profit_per_order": {"value": (round(net_profit / po_den, 2) if (net_sales_available and po_den) else None),
                                 "order_basis": f"{s['order_basis']} ({po_den} shipped)"},
            "historical_cpa_benchmark": s["historical_cpa_benchmark"],
        },
        "profitability": {
            "net_sales": net_sales, "net_sales_available": net_sales_available,
            "cogs": cogs_total, "forward_shipping": forward, "rto_shipping": rto_ship,
            "advertising": round((pe["costs"]["meta_ads"]["amount"] or 0) + pe["costs"]["non_recoverable_taxes"]["amount"], 2),
            "cod_handling_fee": cod_handling_fee, "gateway_fees": gateway_fees,
            "freight_gst": freight_gst,
            "cod_remitted_uploaded": cod_remitted,
            "contribution_profit": contribution if net_sales_available else None,
            "other_expenses": other_expenses,
            "net_profit": net_profit if net_sales_available else None,
            "net_profit_note": None if pe["integrity"]["fully_reconciled"] else "Financial Integrity Warning — profit is not fully reconciled (see integrity checks).",
            "gross_profit": pe["profit"]["gross_profit"],
            "waterfall": pe["waterfall"],
            "legacy_waterfall": [
                {"label": "Net Sales" + ("" if net_sales_available else " (unavailable)"), "amount": ns_for_calc, "type": "start"},
                {"label": "COGS", "amount": -cogs_total, "type": "cost"},
                {"label": "Forward Shipping", "amount": -forward, "type": "cost"},
                {"label": "RTO Shipping", "amount": -rto_ship, "type": "cost"},
                {"label": "Advertising (Total Ad Cost)", "amount": -total_ad_cost, "type": "cost"},
                {"label": "COD Handling Fee", "amount": -cod_handling_fee, "type": "cost"},
                {"label": "Payment Gateway Fees", "amount": -gateway_fees, "type": "cost"},
                {"label": "Freight GST (uploaded)", "amount": -freight_gst, "type": "cost"},
                {"label": "Contribution Profit", "amount": (contribution if net_sales_available else None), "type": "subtotal"},
                {"label": "Other Operating Expenses", "amount": -other_expenses, "type": "cost"},
                {"label": "Net Profit", "amount": (net_profit if net_sales_available else None), "type": "total"},
            ],
            "excluded_from_profit": excluded_cash,
        },
        "profit_engine": pe,
        "sources": {"operational": "Shiprocket", "advertising": "Meta Ads",
                    "net_sales": "Realized delivered sales (Shopify + Shiprocket lifecycle)",
                    "internal": "COGS, Other Expenses", "gateway": "Razorpay fees (payment evidence + cost; never revenue)", "excluded": []},
        "warnings": warnings,
    }


@finance_router.get("/reconciliation-orders")
async def reconciliation_orders(start: str = None, end: str = None, user=Depends(get_current_user)):
    today = date.today()
    e = date.fromisoformat(end) if end else today
    st = date.fromisoformat(start) if start else (e - timedelta(days=364))
    orders = await db.orders.find(
        {"source_system": "shiprocket", "order_date": {"$gte": st.isoformat(), "$lt": (e + timedelta(days=1)).isoformat()}},
        {"raw_payload": 0}).sort("order_date", -1).to_list(50000)
    rows = []
    counts = defaultdict(int)
    for o in orders:
        ns = o.get("normalized_status") or "Other"
        is_rto = ns in RTO_STATUSES
        shipment_matched = bool(o.get("shipment_id")) or bool(o.get("has_actual_charges"))
        payment_available = o.get("payment") is not None
        shipping_present = o.get("forward_freight") is not None
        terminal = ns in ("Delivered", "Cancelled") or is_rto
        if not shipment_matched:
            st_status = "unmatched"
        elif shipment_matched and payment_available and shipping_present and terminal:
            st_status = "fully_reconciled"
        else:
            st_status = "partially_reconciled"
        counts[st_status] += 1
        rows.append({
            "order_id": o.get("external_order_id"), "shiprocket_order_id": o.get("shiprocket_order_id"),
            "awb": o.get("awb_number"), "shipment_id": o.get("shipment_id"),
            "payment_status": o.get("payment_status") or ("COD" if o.get("is_cod") else "Prepaid"),
            "shipment_status": o.get("original_status"), "delivery_status": ns,
            "rto_status": "RTO" if is_rto else "—",
            "order_value": o.get("payment") or 0, "payment_received": (o.get("payment") or 0) if ns == "Delivered" else 0,
            "shipping_cost": o.get("forward_freight"), "rto_cost": o.get("rto_freight"),
            "reconciliation_status": st_status,
        })
    return {"count": len(rows), "summary": dict(counts), "rows": rows[:2000],
            "note": "Reconciliation uses Shiprocket + shipment + internal data only (no Shopify). "
                    "'Fully reconciled' requires shipment matched + payment info + shipping cost + a terminal status."}
