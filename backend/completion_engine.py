"""Completion engine — logical sync lifecycle states for shipments.

ACTIVE   = still needs routine per-record API work (tracking, lifecycle dates, COD remittance).
COMPLETE = verified terminal outcome → excluded from routine per-record API calls.

Archiving is a SYNCHRONIZATION state only: completed records are never deleted and never
excluded from financial reports (profit/money engines read all shipments regardless).
Reopened automatically by the Shiprocket fulfilment webhook, by a COD remittance report that
lists an archived AWB as pending, or manually via a full historical resync.
"""
import logging

from pymongo import UpdateOne

from database import db, now_iso

logger = logging.getLogger(__name__)

RTO_TERMINAL = {"RTO Received", "RTO Delivered"}


def classify_sync_state(s: dict, c: dict, prepaid_settled) -> dict:
    """PURE. Shipment doc + classify_shipment() result + prepaid-settlement flag
    (True settled / False linked-unsettled / None no linked Razorpay payment) → sync flags.
    Completion criteria (verified, never estimated):
      cancelled before dispatch → complete (no financial action)
      RTO terminal (returned to origin) → complete
      delivered COD → complete ONLY when Shiprocket remittance_status is 'Remittance success'
      delivered prepaid → complete on delivery; fin_complete only when the linked Razorpay
        payment is confirmed settled (None = no linked payment → settlement stays monitored)
    A delivered/RTO record missing its verified lifecycle dates stays ACTIVE until fetched."""
    delivered = c["is_delivered"]
    cancelled = c["is_cancelled_before_dispatch"]
    rto_done = s.get("normalized_status") in RTO_TERMINAL
    lc_complete = delivered or rto_done or cancelled
    remitted = "success" in str(s.get("remittance_status") or "").lower()
    cod_pending = delivered and s.get("is_cod") and not remitted
    missing_dates = ((delivered and not s.get("lc_delivered_date"))
                     or (c["is_rto"] and not (s.get("lc_rto_initiated_date") or s.get("lc_rto_delivered_date"))))
    if cancelled:
        fin_complete, basis = True, "cancelled before dispatch — no financial action"
    elif rto_done:
        fin_complete, basis = True, "RTO returned to origin"
    elif delivered and s.get("is_cod"):
        fin_complete = remitted
        basis = "COD remitted (Shiprocket 'Remittance success')" if remitted else "awaiting COD remittance"
    elif delivered:
        fin_complete = prepaid_settled is True
        basis = ("prepaid settled (Razorpay recon)" if prepaid_settled is True
                 else "prepaid delivered — no linked payment; settlement monitored" if prepaid_settled is None
                 else "prepaid delivered — awaiting Razorpay settlement")
    else:
        fin_complete, basis = False, "shipment in progress"
    sync_completed = lc_complete and not cod_pending and not missing_dates
    return {"lc_complete": lc_complete, "fin_complete": fin_complete,
            "sync_completed": sync_completed, "completion_basis": basis}


async def _settlement_maps():
    """{linked order numbers}, {settled order numbers} from Razorpay payments + recon."""
    pays = await db.razorpay_payments.find(
        {"status": "captured", "shopify_order_number": {"$nin": [None, ""]}},
        {"shopify_order_number": 1}).to_list(300000)
    settled_ids = {x["payment_id"] for x in await db.razorpay_recon.find({"type": "payment"}, {"payment_id": 1}).to_list(300000)}
    linked = {str(p["shopify_order_number"]) for p in pays}
    settled = {str(p["shopify_order_number"]) for p in pays if p["_id"] in settled_ids}
    return linked, settled


async def sweep() -> dict:
    """(Re)classify every non-archived shipment. Idempotent; bulk writes in batches of 500."""
    from shipment_population import get_status_map, classify_shipment
    smap = await get_status_map()
    linked, settled = await _settlement_maps()
    stats = {"scanned": 0, "newly_completed": 0, "still_active": 0, "fin_complete": 0}
    batch = []
    async for s in db.shipments.find({"source_system": {"$in": ["shiprocket", "blitzship"]}, "sync_completed": {"$ne": True}},
                                     {"raw_payload": 0, "line_items": 0, "products": 0}):
        c = classify_shipment(s.get("normalized_status"), smap)
        num = str(s.get("sr_channel_order_id") or "")
        pre = (num in settled) if num in linked else None
        st = classify_sync_state(s, c, pre)
        stats["scanned"] += 1
        if st["fin_complete"]:
            stats["fin_complete"] += 1
        if st["sync_completed"]:
            stats["newly_completed"] += 1
            st["completed_at"] = now_iso()
        else:
            stats["still_active"] += 1
        batch.append(UpdateOne({"_id": s["_id"]}, {"$set": {**st, "completion_classified_at": now_iso()}}))
        if len(batch) >= 500:
            await db.shipments.bulk_write(batch, ordered=False)
            batch = []
    if batch:
        await db.shipments.bulk_write(batch, ordered=False)
    stats["total_completed"] = await db.shipments.count_documents({"source_system": {"$in": ["shiprocket", "blitzship"]}, "sync_completed": True})
    return stats


async def reopen(query: dict, reason: str) -> int:
    """Return archived shipments matching `query` to the active pool (never deletes anything)."""
    r = await db.shipments.update_many(
        {**query, "sync_completed": True},
        {"$set": {"sync_completed": False, "lc_complete": False, "fin_complete": False,
                  "reopened_at": now_iso(), "reopen_reason": reason}})
    if r.modified_count:
        logger.info("reopened %s archived shipment(s): %s", r.modified_count, reason)
    return r.modified_count


async def health() -> dict:
    """Sync-state summary for the dashboard health panel."""
    from shipment_population import get_status_map, classify_shipment
    smap = await get_status_map()
    base = {"source_system": {"$in": ["shiprocket", "blitzship"]}}
    total = await db.shipments.count_documents(base)
    completed = await db.shipments.count_documents({**base, "sync_completed": True})
    failed = await db.shipments.count_documents({**base, "value_enrich_failed": True})
    act = {"in_transit": 0, "awaiting_cod_remittance": 0, "awaiting_rto_return": 0,
           "unshipped": 0, "incomplete_lifecycle_data": 0, "other": 0}
    async for s in db.shipments.find({**base, "sync_completed": {"$ne": True}},
                                     {"raw_payload": 0, "line_items": 0, "products": 0}):
        c = classify_shipment(s.get("normalized_status"), smap)
        cod_pend = c["is_delivered"] and s.get("is_cod") and "success" not in str(s.get("remittance_status") or "").lower()
        missing_dates = ((c["is_delivered"] and not s.get("lc_delivered_date"))
                         or (c["is_rto"] and not (s.get("lc_rto_initiated_date") or s.get("lc_rto_delivered_date"))))
        if cod_pend:
            act["awaiting_cod_remittance"] += 1
        elif c["is_rto"] and s.get("normalized_status") not in RTO_TERMINAL:
            act["awaiting_rto_return"] += 1
        elif missing_dates:
            act["incomplete_lifecycle_data"] += 1
        elif c["is_shipped"]:
            act["in_transit"] += 1
        elif c["is_pending_unshipped"] or c["bucket"] == "other_unshipped":
            act["unshipped"] += 1
        else:
            act["other"] += 1
    pays = await db.razorpay_payments.find({"status": "captured"}, {"amount": 1}).to_list(300000)
    settled_ids = {x["payment_id"] for x in await db.razorpay_recon.find({"type": "payment"}, {"payment_id": 1}).to_list(300000)}
    pend_pays = [p for p in pays if p["_id"] not in settled_ids]
    sr = await db.shiprocket_config.find_one({"_id": "singleton"}, {"last_synced_at": 1, "tracking_sync": 1})
    rz = await db.razorpay_config.find_one({"_id": "singleton"}, {"last_synced_at": 1})
    meta = await db.meta_config.find_one({"_id": "singleton"}, {"last_synced_at": 1, "token_status": 1})
    bz = await db.blitzship_config.find_one({"_id": "singleton"}, {"last_synced_at": 1})
    per_provider = {}
    for p in ("shiprocket", "blitzship"):
        t = await db.shipments.count_documents({"source_system": p})
        c = await db.shipments.count_documents({"source_system": p, "sync_completed": True})
        per_provider[p] = {"total": t, "completed": c, "active": t - c}
    state = await db.sync_state.find_one({"_id": "orchestrator"}, {"components": 0})
    return {
        "shipments_total": total, "completed": completed, "active": total - completed,
        "active_breakdown": act, "failed_records": failed,
        "per_provider": per_provider,
        "awaiting_settlement": {"payments": len(pend_pays), "amount": round(sum(p.get("amount") or 0 for p in pend_pays), 2)},
        "checkpoints": {"shiprocket": (sr or {}).get("last_synced_at"), "razorpay": (rz or {}).get("last_synced_at"),
                        "meta": (meta or {}).get("last_synced_at"), "blitzship": (bz or {}).get("last_synced_at")},
        "last_run": {k: (state or {}).get(k) for k in ("running", "finished", "status", "summary", "started_at", "finished_at", "last_run_stats", "mode")},
    }
