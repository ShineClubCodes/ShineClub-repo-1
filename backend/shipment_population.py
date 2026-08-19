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


def build_population(shipments: list, order_by_srid: dict, order_by_ext: dict, smap: dict) -> dict:
    """PURE aggregation over the FULL shipment list → counts, sales and rows."""
    agg = {k: {"orders": 0, "sales": 0.0, "value_unavailable": 0, "value_unknown": 0.0}
           for k in ("total", "shipped", "delivered", "rto", "cancelled_before_dispatch",
                     "pending_unshipped", "other_unshipped")}
    unmatched = 0
    shipped_value_available = shipped_value_unavailable = 0
    shipped_sales_available = shipped_sales_unknown = 0.0
    rows = []

    for sh in shipments:
        srid = str(sh.get("sr_order_id") or "")
        ext = str(sh.get("order_external_id") or "")
        o = order_by_srid.get(srid) or order_by_ext.get(ext)
        channel_order_id = (o or {}).get("external_order_id") or sh.get("order_external_id")
        # commercial value: shipment.order_value → linked order.order_value
        value = sh.get("order_value")
        if value is None and o is not None:
            value = o.get("order_value")
        fin_available = value is not None
        matched = o is not None
        if not matched:
            unmatched += 1

        cls = classify_shipment(sh.get("normalized_status"), smap)

        def add(bucket):
            agg[bucket]["orders"] += 1
            if fin_available:
                agg[bucket]["sales"] += float(value)
            else:
                agg[bucket]["value_unavailable"] += 1

        agg["total"]["orders"] += 1
        if fin_available:
            agg["total"]["sales"] += float(value)
        else:
            agg["total"]["value_unavailable"] += 1

        add(cls["bucket"])
        if cls["is_delivered"]:
            add("delivered")
        if cls["is_rto"]:
            add("rto")

        if cls["is_shipped"]:
            if fin_available:
                shipped_value_available += 1
                shipped_sales_available += float(value)
            else:
                shipped_value_unavailable += 1

        if not fin_available:
            recon_status = "financial_value_unavailable"
        elif matched:
            recon_status = "fully_matched"
        else:
            recon_status = "shiprocket_only"

        rows.append({
            "shipment_id": sh.get("shipment_id"), "sr_order_id": sh.get("sr_order_id"),
            "channel_order_id": channel_order_id, "awb": sh.get("awb_number"),
            "shipment_status": sh.get("normalized_status"), "original_status": sh.get("original_status"),
            "order_date": (o or {}).get("order_date"), "shipment_date": sh.get("shipment_date"),
            "sales_value": round(float(value), 2) if fin_available else None,
            "financial_value_available": fin_available,
            "shopify_match": bool(channel_order_id),
            "matched": matched,
            "is_shipped": cls["is_shipped"], "is_delivered": cls["is_delivered"], "is_rto": cls["is_rto"],
            "bucket": cls["bucket"], "reconciliation_status": recon_status,
            "forward_freight": sh.get("forward_freight"), "rto_freight": sh.get("rto_freight"),
            "cod_handling_fee": sh.get("cod_fee"), "courier": sh.get("courier_name"),
        })

    def _clean(d):
        return {"orders": d["orders"], "sales": round(d["sales"], 2),
                "value_unavailable_orders": d["value_unavailable"]}

    counts = {k: _clean(v) for k, v in agg.items()}
    # reconciliation identity: total = shipped + cancelled + pending + other_unshipped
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
            "shipped_sales": round(shipped_sales_available, 2),
            "delivered_sales": counts["delivered"]["sales"],
            "rto_sales": counts["rto"]["sales"],
            "cancelled_sales": counts["cancelled_before_dispatch"]["sales"],
        },
        "data_quality": {
            "shipped_orders": counts["shipped"]["orders"],
            "shipped_with_financial_value": shipped_value_available,
            "shipped_financial_value_unavailable": shipped_value_unavailable,
            "shipped_sales_value_available": round(shipped_sales_available, 2),
            "note": ("%d shipped orders have no retrievable commercial value (unmatched Shiprocket "
                     "shipments) — counted in Shipped Orders but flagged 'Shipped — Financial Value "
                     "Unavailable', NOT silently excluded." % shipped_value_unavailable),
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
        {"source_system": "shiprocket", "shipment_date": {"$gte": start_iso, "$lt": next_day}},
        {"raw_payload": 0}).to_list(300000)
    orders = await db.orders.find({"source_system": "shiprocket"}, {"raw_payload": 0}).to_list(300000)
    order_by_srid = {str(o.get("shiprocket_order_id") or o.get("sr_order_id") or ""): o for o in orders}
    # db.orders external_order_id links to shipment.order_external_id AND shipment.sr_order_id in this data
    for o in orders:
        order_by_srid.setdefault(str(o.get("external_order_id") or ""), o)
    order_by_ext = {str(o.get("external_order_id") or ""): o for o in orders}
    built = build_population(shipments, order_by_srid, order_by_ext, smap)
    computed_at = datetime.now(timezone.utc).isoformat()
    await db.reconciliation_cache.update_one({"_id": key},
        {"$set": {"_id": key, "data": built, "computed_at": computed_at}}, upsert=True)
    return {**built, "cached": False, "period": {"start": start_iso, "end": end_iso}}


def _range(start, end):
    t = date.today()
    return (start or "2024-01-01"), (end or t.isoformat())


@population_router.get("/status-map")
async def read_status_map(user=Depends(get_current_user)):
    return {"map": await get_status_map(), "default": DEFAULT_STATUS_MAP}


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
