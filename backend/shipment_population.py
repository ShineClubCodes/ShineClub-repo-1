"""AUTHORITATIVE Shiprocket SHIPMENT-LEVEL order population.

Shiprocket decides the order population. EVERY shipment in the `shipments`
collection (matched OR unmatched to a Shopify/Shiprocket order record) is counted.
A shipment is NEVER dropped because matching failed — matching only enriches it
with commercial/order value.

Shipped Orders = shipments whose Shiprocket status is post-dispatch (Shipped, In
Transit, Out for Delivery, Picked Up, Delivered, NDR, RTO*). RTO orders WERE
shipped, so they stay in Shipped. Cancelled-before-dispatch / New / Pending are
excluded from Shipped.

Financial value is taken from the shipment's own order_value, else the linked
Shiprocket order record. If neither exists → 'Shipped — Financial Value
Unavailable' (counted in the population, value surfaced under Data Quality).
"""
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Body

from database import db, now_iso
from auth import get_current_user

population_router = APIRouter(prefix="/recon/population", tags=["reconciliation"])
STATUS_MAP_ID = "shipment_status_map"
CACHE_TTL = 900


def _num_f(v):
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return 0.0


def _num_i(v):
    try:
        return int(float(str(v).replace(",", "").strip()))
    except (TypeError, ValueError):
        return 0

# Configurable status mapping (Shiprocket documented statuses). Defaults from live data.
DEFAULT_STATUS_MAP = {
    "shipped": ["Shipped", "In Transit", "Out for Delivery", "Picked Up", "Delivered",
                "NDR / Delivery Exception", "RTO Initiated", "RTO In Transit",
                "RTO Received", "RTO Delivered", "Returned"],
    "delivered": ["Delivered"],
    "rto": ["RTO Initiated", "RTO In Transit", "RTO Received", "RTO Delivered", "Returned"],
    "cancelled_before_dispatch": ["Cancelled", "Cancellation Requested", "Canceled"],
    "pending_unshipped": ["Pending", "New", "Invoiced", "Ready to Ship", "Pickup Scheduled",
                          "Pickup Queue", "Pickup Error", "Pickup Generated", "Awaiting Pickup"],
}


async def get_status_map():
    doc = await db.reconciliation_settings.find_one({"_id": STATUS_MAP_ID})
    m = (doc or {}).get("map") or {}
    return {k: (m.get(k) or DEFAULT_STATUS_MAP[k]) for k in DEFAULT_STATUS_MAP}


def classify_shipment(status: str, smap: dict) -> dict:
    s = status or "Other"
    is_shipped = s in smap["shipped"]
    is_delivered = s in smap["delivered"]
    is_rto = s in smap["rto"]
    is_cancelled = s in smap["cancelled_before_dispatch"]
    is_pending = s in smap["pending_unshipped"]
    if is_shipped:
        bucket = "shipped"
    elif is_cancelled:
        bucket = "cancelled_before_dispatch"
    elif is_pending:
        bucket = "pending_unshipped"
    else:
        bucket = "other_unshipped"
    return {"is_shipped": is_shipped, "is_delivered": is_delivered, "is_rto": is_rto,
            "is_cancelled_before_dispatch": is_cancelled, "is_pending_unshipped": is_pending,
            "bucket": bucket}


def resolve_value(ship: dict, order_link: dict, shopify_by_num: dict):
    """Reconcile a shipment's financial value from BOTH Shiprocket and Shopify.
    Returns (value_used, shopify_value, shiprocket_value, channel_order_id, source)."""
    coid = (ship.get("sr_channel_order_id") or (order_link or {}).get("external_order_id")
            or ship.get("order_external_id"))
    coid = str(coid) if coid not in (None, "") else None
    # Shiprocket value: shipment order_value → enriched sr_order_total → linked order payment
    sr_val = ship.get("order_value")
    if sr_val is None:
        sr_val = ship.get("sr_order_total")
    if sr_val is None and order_link is not None:
        sr_val = order_link.get("order_value") or order_link.get("payment")
    sr_val = float(sr_val) if sr_val not in (None, "") else None
    # Shopify value = order net_sales (excl tax/shipping) via channel_order_id
    so = shopify_by_num.get(coid) if coid else None
    sho_val = float(so["net_sales"]) if so and so.get("net_sales") is not None else None

    if sho_val is not None and sr_val is not None:
        tol = max(5.0, 0.25 * max(sho_val, 1))   # tax/shipping/discount tolerance
        if abs(sho_val - sr_val) <= tol:
            source = "shopify_shiprocket_reconciled"
        else:
            source = "conflict_shopify_used"
        value_used = sho_val                      # Shopify precedence for Shipped Sales
    elif sho_val is not None:
        source, value_used = "shopify_only", sho_val
    elif sr_val is not None:
        source, value_used = "shiprocket_only", sr_val
    else:
        source, value_used = "unavailable", None
    return value_used, sho_val, sr_val, coid, source


def build_population(shipments: list, order_by_srid: dict, order_by_ext: dict, smap: dict,
                     shopify_by_num: dict = None) -> dict:
    """PURE aggregation over the FULL shipment list → counts, sales, reconciliation, rows.
    Financial value is reconciled from BOTH Shopify and Shiprocket; each order counted ONCE."""
    shopify_by_num = shopify_by_num or {}
    agg = {k: {"orders": 0, "sales": 0.0, "value_unavailable": 0}
           for k in ("total", "shipped", "delivered", "rto", "cancelled_before_dispatch",
                     "pending_unshipped", "other_unshipped")}
    unmatched = 0
    src_counts = {k: 0 for k in ("shopify_only", "shiprocket_only", "shopify_shiprocket_reconciled",
                                 "conflict_shopify_used", "unavailable", "duplicate_suppressed")}
    src_totals = {"shopify": 0.0, "shiprocket": 0.0, "reconciled": 0.0}
    shipped_value_available = shipped_value_unavailable = 0
    shipped_sales = 0.0
    seen_order_keys = set()
    rows = []

    for sh in shipments:
        srid = str(sh.get("sr_order_id") or "")
        ext = str(sh.get("order_external_id") or "")
        o = order_by_srid.get(srid) or order_by_ext.get(ext)
        value_used, sho_val, sr_val, coid, source = resolve_value(sh, o, shopify_by_num)
        matched = (o is not None) or (coid is not None and coid in shopify_by_num)
        if not matched:
            unmatched += 1
        cls = classify_shipment(sh.get("normalized_status"), smap)

        # dedup: count each real order value once (across multiple shipments of same order)
        order_key = coid or (f"sr:{srid}" if srid else None)
        is_duplicate = False
        if cls["is_shipped"] and value_used is not None and order_key is not None:
            if order_key in seen_order_keys:
                is_duplicate = True
            else:
                seen_order_keys.add(order_key)

        eff_value = None if is_duplicate else value_used   # value contributing to sales
        recon_status = "duplicate_suppressed" if is_duplicate else source

        def add(bucket):
            agg[bucket]["orders"] += 1
            if eff_value is not None:
                agg[bucket]["sales"] += eff_value
            elif value_used is None:
                agg[bucket]["value_unavailable"] += 1

        agg["total"]["orders"] += 1
        if eff_value is not None:
            agg["total"]["sales"] += eff_value
        add(cls["bucket"])
        if cls["is_delivered"]:
            add("delivered")
        if cls["is_rto"]:
            add("rto")

        if cls["is_shipped"]:
            src_counts[recon_status if recon_status in src_counts else "unavailable"] += 1
            if is_duplicate:
                pass
            elif value_used is None:
                shipped_value_unavailable += 1
            else:
                shipped_value_available += 1
                shipped_sales += value_used
                if source == "shopify_only":
                    src_totals["shopify"] += value_used
                elif source == "shiprocket_only":
                    src_totals["shiprocket"] += value_used
                else:
                    src_totals["reconciled"] += value_used

        rows.append({
            "shipment_id": sh.get("shipment_id"), "sr_order_id": sh.get("sr_order_id"),
            "channel_order_id": coid, "awb": sh.get("awb_number"),
            "shipment_status": sh.get("normalized_status"), "original_status": sh.get("original_status"),
            "order_date": (o or {}).get("order_date"), "shipment_date": sh.get("shipment_date"),
            "sales_value": round(value_used, 2) if value_used is not None else None,
            "shopify_value": round(sho_val, 2) if sho_val is not None else None,
            "shiprocket_value": round(sr_val, 2) if sr_val is not None else None,
            "value_source": source, "financial_value_available": value_used is not None,
            "shopify_match": bool(coid and coid in shopify_by_num),
            "matched": matched, "is_duplicate": is_duplicate,
            "is_shipped": cls["is_shipped"], "is_delivered": cls["is_delivered"], "is_rto": cls["is_rto"],
            "bucket": cls["bucket"], "reconciliation_status": recon_status,
            "forward_freight": sh.get("forward_freight"), "rto_freight": sh.get("rto_freight"),
            "cod_handling_fee": sh.get("cod_fee"), "courier": sh.get("courier_name"),
        })

    def _clean(d):
        return {"orders": d["orders"], "sales": round(d["sales"], 2),
                "value_unavailable_orders": d["value_unavailable"]}

    counts = {k: _clean(v) for k, v in agg.items()}
    reconciles = (counts["total"]["orders"] ==
                  counts["shipped"]["orders"] + counts["cancelled_before_dispatch"]["orders"]
                  + counts["pending_unshipped"]["orders"] + counts["other_unshipped"]["orders"])

    return {
        "status_map": smap,
        "counts": counts,
        "population": {
            "total_shipments": counts["total"]["orders"],
            "shipped_orders": counts["shipped"]["orders"],
            "delivered_orders": counts["delivered"]["orders"],
            "rto_orders": counts["rto"]["orders"],
            "cancelled_before_dispatch": counts["cancelled_before_dispatch"]["orders"],
            "unshipped_pending": counts["pending_unshipped"]["orders"] + counts["other_unshipped"]["orders"],
            "unmatched_shipments": unmatched,
        },
        "sales": {
            "shipped_sales": round(shipped_sales, 2),
            "delivered_sales": counts["delivered"]["sales"],
            "rto_sales": counts["rto"]["sales"],
            "cancelled_sales": counts["cancelled_before_dispatch"]["sales"],
        },
        "value_reconciliation": {
            "total_shipped_shipments": counts["shipped"]["orders"],
            "shopify_only": src_counts["shopify_only"],
            "shiprocket_only": src_counts["shiprocket_only"],
            "shopify_shiprocket_reconciled": src_counts["shopify_shiprocket_reconciled"],
            "shopify_shiprocket_conflict": src_counts["conflict_shopify_used"],
            "duplicate_suppressed": src_counts["duplicate_suppressed"],
            "neither_source_available": src_counts["unavailable"],
            "shipped_with_financial_value": shipped_value_available,
            "shipped_financial_value_unavailable": shipped_value_unavailable,
            "shipped_sales_total": round(shipped_sales, 2),
            "value_from_shopify": round(src_totals["shopify"], 2),
            "value_from_shiprocket": round(src_totals["shiprocket"], 2),
            "value_reconciled_both": round(src_totals["reconciled"], 2),
        },
        "data_quality": {
            "shipped_orders": counts["shipped"]["orders"],
            "shipped_with_financial_value": shipped_value_available,
            "shipped_financial_value_unavailable": shipped_value_unavailable,
            "shipped_sales_value_available": round(shipped_sales, 2),
            "note": ("%d shipped orders still have no retrievable value after BOTH Shopify and "
                     "Shiprocket attempts — flagged, never excluded." % shipped_value_unavailable),
        },
        "reconciliation_identity": {
            "reconciles": reconciles,
            "formula": "Total Shipments = Shipped + Cancelled-before-dispatch + Unshipped/Pending + Other",
        },
        "rows": rows,
    }


async def compute_population(start_iso: str, end_iso: str, force: bool = False):
    smap = await get_status_map()
    key = f"pop|{start_iso}|{end_iso}"
    if not force:
        c = await db.reconciliation_cache.find_one({"_id": key})
        if c and "rows" in (c.get("data") or {}):
            try:
                if (datetime.now(timezone.utc) - datetime.fromisoformat(c["computed_at"])).total_seconds() < CACHE_TTL:
                    return {**c["data"], "cached": True, "period": {"start": start_iso, "end": end_iso}}
            except Exception:
                pass
    next_day = (date.fromisoformat(end_iso) + timedelta(days=1)).isoformat()
    shipments = await db.shipments.find(
        {"source_system": {"$in": ["shiprocket", "blitzship"]}, "shipment_date": {"$gte": start_iso, "$lt": next_day}},
        {"raw_payload": 0}).to_list(300000)
    orders = await db.orders.find({"source_system": "shiprocket"}, {"raw_payload": 0}).to_list(300000)
    order_by_srid = {str(o.get("shiprocket_order_id") or o.get("sr_order_id") or ""): o for o in orders}
    for o in orders:
        order_by_srid.setdefault(str(o.get("external_order_id") or ""), o)
    order_by_ext = {str(o.get("external_order_id") or ""): o for o in orders}
    # Shopify order-level values (net_sales) keyed by order_number, for cross-platform reconciliation
    shopify_by_num = {}
    try:
        from shopify_integration import fetch_orders
        so = await fetch_orders(start_iso, end_iso)
        if so:
            shopify_by_num = {str(o.get("order_number")): o for o in so}
    except Exception:
        shopify_by_num = {}
    built = build_population(shipments, order_by_srid, order_by_ext, smap, shopify_by_num)
    computed_at = datetime.now(timezone.utc).isoformat()
    await db.reconciliation_cache.update_one({"_id": key},
        {"$set": {"_id": key, "data": built, "computed_at": computed_at}}, upsert=True)
    return {**built, "cached": False, "period": {"start": start_iso, "end": end_iso}}


async def get_shipped_sales(start_iso: str, end_iso: str):
    """AUTHORITATIVE Shipped Sales for the profitability engine = reconciled financial value of
    the SHIPPED shipment population (Shopify+Shiprocket). Single source of truth."""
    r = await compute_population(start_iso, end_iso)
    pop, sales, vr = r["population"], r["sales"], r["value_reconciliation"]
    return {
        "available": pop["shipped_orders"] > 0,
        "shipped_sales": sales["shipped_sales"],
        "shipped_orders": pop["shipped_orders"],
        "delivered_sales": sales["delivered_sales"], "rto_sales": sales["rto_sales"],
        "value_reconciliation": vr, "population": pop,
        "method": "shipped_sales_reconciled",
    }


def _range(start, end):
    t = date.today()
    return (start or "2024-01-01"), (end or t.isoformat())


@population_router.get("/status-map")
async def read_status_map(user=Depends(get_current_user)):
    return {"map": await get_status_map(), "default": DEFAULT_STATUS_MAP}


import asyncio


async def enrich_values(limit: int = None, only_missing: bool = True, recent_days: int = None):
    """Fetch each shipment's Shiprocket order (/orders/show/{sr_order_id}) → channel_order_id +
    order total + product line items, persisted so Shopify + Shiprocket value reconciliation and
    per-SKU COGS can run. Idempotent. When recent_days is set, shipments created within that
    window are ALSO re-checked (so late-arriving channel value / line items refresh)."""
    from shiprocket_integration import _get_config, _sr
    cfg = await _get_config()
    if not cfg:
        return {"error": "Shiprocket not connected"}
    q = {"source_system": "shiprocket", "sync_completed": {"$ne": True}}
    # sync_completed≠true applies to EVERY condition below: archived (verified-complete) records
    # never get routine /orders/show calls. Delivered-unremitted COD, failed and missing-data
    # records are active by definition (completion criteria require remittance/dates), so their
    # monitoring is unaffected. only_missing=False (manual full resync) still selects everything.
    if only_missing:
        # shipments still missing channel-order enrichment OR product line items,
        # plus (optionally) any recent shipment so late-arriving info is refreshed.
        conds = [{"sr_channel_order_id": {"$exists": False}},
                 {"line_items": {"$exists": False}},
                 {"remittance_status": {"$exists": False}},
                 {"value_enrich_failed": True},
                 {"is_cod": True, "normalized_status": "Delivered",
                  "remittance_status": {"$not": {"$regex": "success", "$options": "i"}}}]
        if recent_days:
            from datetime import date, timedelta
            cutoff = (date.today() - timedelta(days=recent_days)).isoformat()
            conds.append({"shipment_date": {"$gte": cutoff}})
        q["$or"] = conds
    ships = await db.shipments.find(q, {"raw_payload": 0}).to_list(300000)
    if limit:
        ships = ships[:limit]
    total = len(ships)
    ok = fail = 0
    await db.reconciliation_settings.update_one({"_id": "enrich_progress"},
        {"$set": {"running": True, "total": total, "done": 0, "ok": 0, "fail": 0, "updated_at": now_iso()}}, upsert=True)

    async def one(sh):
        nonlocal ok, fail
        try:
            r = await _sr(cfg, "GET", f"/orders/show/{sh.get('sr_order_id')}")
            d = r.json() if hasattr(r, "json") else r
            data = d.get("data") if isinstance(d, dict) else None
            if not isinstance(data, dict):
                raise ValueError("no data")
            coid = data.get("channel_order_id")
            total_v = data.get("net_total") or data.get("total")
            upd = {"sr_channel_order_id": str(coid) if coid not in (None, "") else None,
                   "sr_order_total": float(total_v) if total_v not in (None, "") else None,
                   "value_enriched_at": now_iso()}
            # COD remittance lifecycle fields (per-order) — critical for cash reconciliation.
            # Available via /orders/show; persisted but NEVER treated as proof of bank receipt.
            upd["remittance_status"] = (str(data.get("remittance_status")).strip() or None) if data.get("remittance_status") not in (None, "") else None
            upd["remittance_date"] = (str(data.get("remittance_date")).strip() or None) if data.get("remittance_date") not in (None, "") else None
            upd["remittance_utr"] = (str(data.get("remittance_utr")).strip() or None) if data.get("remittance_utr") not in (None, "") else None
            upd["partial_cod_value"] = data.get("partial_cod_value")
            upd["partial_cod_collected"] = data.get("partial_cod_collected")
            upd["remittance_checked_at"] = now_iso()
            if sh.get("order_value") is None and upd["sr_order_total"] is not None:
                upd["order_value"] = upd["sr_order_total"]
            # LINE ITEMS — persist product breakdown so per-SKU COGS can be applied to the FULL
            # shipment population (matched AND unmatched). Shiprocket /orders/show returns `products`.
            prods = data.get("products")
            if isinstance(prods, list) and prods:
                line_items = []
                for p in prods:
                    if not isinstance(p, dict):
                        continue
                    qty = int(_num_i(p.get("quantity") or p.get("units") or 1))
                    line_items.append({
                        "sku": str(p.get("channel_sku") or p.get("sku") or "").strip() or None,
                        "name": p.get("name"),
                        "product_id": str(p.get("product_id") or "").strip() or None,
                        "quantity": qty,
                        "price": _num_f(p.get("selling_price") or p.get("price")),
                        "net_total": _num_f(p.get("net_total")),
                    })
                if line_items:
                    upd["line_items"] = line_items
                    upd["line_items_source"] = "shiprocket_orders_show"
                    upd["line_items_enriched_at"] = now_iso()
            await db.shipments.update_one({"_id": sh["_id"]}, {"$set": upd, "$unset": {"value_enrich_failed": ""}})
            ok += 1
        except Exception:
            await db.shipments.update_one({"_id": sh["_id"]}, {"$set": {"value_enrich_failed": True, "sr_channel_order_id": None}})
            fail += 1

    for i in range(0, total, 5):
        await asyncio.gather(*[one(s) for s in ships[i:i + 5]])
        await db.reconciliation_settings.update_one({"_id": "enrich_progress"},
            {"$set": {"done": min(i + 5, total), "ok": ok, "fail": fail, "updated_at": now_iso()}})
    await db.reconciliation_settings.update_one({"_id": "enrich_progress"},
        {"$set": {"running": False, "done": total, "ok": ok, "fail": fail, "updated_at": now_iso()}})
    await db.reconciliation_cache.delete_many({"_id": {"$regex": "^pop\\|"}})
    return {"total": total, "enriched": ok, "failed": fail}


@population_router.post("/enrich")
async def enrich_endpoint(background: bool = True, user=Depends(get_current_user)):
    prog = await db.reconciliation_settings.find_one({"_id": "enrich_progress"})
    if prog and prog.get("running"):
        return {"status": "already_running", **{k: prog.get(k) for k in ("total", "done", "ok", "fail")}}
    if background:
        asyncio.create_task(enrich_values())
        return {"status": "started"}
    return await enrich_values()


@population_router.get("/enrich/progress")
async def enrich_progress(user=Depends(get_current_user)):
    p = await db.reconciliation_settings.find_one({"_id": "enrich_progress"}, {"_id": 0})
    return p or {"running": False, "total": 0, "done": 0}


@population_router.post("/status-map")
async def update_status_map(payload: dict = Body(...), user=Depends(get_current_user)):
    m = payload.get("map") or {}
    clean = {k: (m.get(k) if isinstance(m.get(k), list) else DEFAULT_STATUS_MAP[k]) for k in DEFAULT_STATUS_MAP}
    await db.reconciliation_settings.update_one({"_id": STATUS_MAP_ID},
        {"$set": {"map": clean, "updated_at": now_iso()}}, upsert=True)
    await db.reconciliation_cache.delete_many({"_id": {"$regex": "^pop\\|"}})
    return {"map": clean}


@population_router.get("/summary")
async def population_summary(start: str = None, end: str = None, refresh: bool = False, user=Depends(get_current_user)):
    st, e = _range(start, end)
    r = await compute_population(st, e, force=refresh)
    r.pop("rows", None)
    return r


@population_router.get("/shipments")
async def population_shipments(start: str = None, end: str = None, bucket: str = None, view: str = None,
                               recon_status: str = None, refresh: bool = False, user=Depends(get_current_user)):
    st, e = _range(start, end)
    r = await compute_population(st, e, force=refresh)
    rows = r["rows"]
    if view == "delivered":
        rows = [x for x in rows if x["is_delivered"]]
    elif view == "rto":
        rows = [x for x in rows if x["is_rto"]]
    elif bucket:
        rows = [x for x in rows if x["bucket"] == bucket]
    if recon_status:
        rows = [x for x in rows if x["reconciliation_status"] == recon_status]
    return {"count": len(rows), "rows": rows[:5000], "period": {"start": st, "end": e},
            "status_map": r["status_map"]}
