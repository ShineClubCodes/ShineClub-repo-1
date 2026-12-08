"""Blitzship (BlitzShipz) integration — second shipping provider in the unified pipeline.

VERIFIED API surface (probed live 2026-12-07/08):
  Base URL: https://open.blitzshipz.com/api/v1 · Auth: header `x-api-key` (Access Key, Settings → Profile)
  GET /orders/{orderRef}/track — current status + full event history (waybill, orderId=orderRef,
      status, statusDateTime, statusLocation, vendorCode, orderStatus[] events). NO charges/COD/payment fields.
  GET /webhooks — webhook management (registration via dashboard Settings → Webhooks).
  Everything else probed → 404. No roster/list endpoint confirmed yet; financial endpoints unknown.

Consequences (per user rules): shipments enter via (a) webhooks, (b) manual AWB add, (c) active-set
track refresh. Charges, COD collection/remittance, payment mode = DATA UNAVAILABLE (never fabricated).
Blitzship is webhook-first; the track endpoint is the authoritative fallback for active records.
"""
import asyncio
import base64
import hashlib
import logging
import os
from datetime import date

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException, Request

from auth import get_current_user
from database import db, now_iso

logger = logging.getLogger(__name__)
blitzship_router = APIRouter(prefix="/blitzship", tags=["blitzship"])
blitzship_hook_router = APIRouter(tags=["blitzship-hooks"])

BASE = "https://open.blitzshipz.com/api/v1"
CONFIG_ID = "singleton"

# Blitzship raw status → existing normalized lifecycle vocabulary (DEFAULT_STATUS_MAP buckets).
STATUS_MAP = {
    "manifested": "Pickup Generated", "pickup pending": "Pickup Generated",
    "picked up": "Picked Up", "in transit": "In Transit", "out for delivery": "Out for Delivery",
    "delivered": "Delivered", "ndr": "NDR / Delivery Exception",
    "rto": "RTO In Transit", "rto initiated": "RTO Initiated", "rto in transit": "RTO In Transit",
    "rto delivered": "RTO Received", "lost": "NDR / Delivery Exception",
    "cancelled": "Cancelled", "canceled": "Cancelled",
}
RTO_WORDS = ("rto", "return")


def _key() -> str:
    return (os.environ.get("BLITZSHIP_API_KEY") or "").strip()


def normalize_blitz_status(raw: str) -> str:
    """Blitzship status string → normalized lifecycle status; unknown kept as-is (flagged Other)."""
    s = (raw or "").strip().lower()
    return STATUS_MAP.get(s) or (raw.strip() if raw and raw.strip() else "Other")


async def _get_config():
    return await db.blitzship_config.find_one({"_id": CONFIG_ID})


async def _bget(path: str):
    """One GET with timeout + 429 backoff; raises HTTPException on auth failure."""
    for attempt in range(2):
        headers = {"x-api-key": _key(), "Accept": "application/json"}
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.get(f"{BASE}{path}", headers=headers)
        if r.status_code == 401:
            raise HTTPException(401, "Blitzship rejected the API key ('Invalid or inactive') — update BLITZSHIP_API_KEY.")
        if r.status_code == 429 and attempt == 0:
            await asyncio.sleep(3)
            continue
        if r.status_code >= 400:
            raise HTTPException(502, f"Blitzship API error {r.status_code}: {r.text[:200]}")
        return r.json()
    raise HTTPException(502, "Blitzship request failed after retry")


async def fetch_track(order_ref: str) -> dict:
    """Authoritative per-order track payload (current status + event history)."""
    d = await _bget(f"/orders/{order_ref}/track")
    data = d.get("data")
    if not isinstance(data, dict):
        raise HTTPException(502, "Blitzship track returned no data")
    return data


def _iso(v):
    s = str(v or "").strip()
    return s[:10] if len(s) >= 10 and s[4] == "-" else None


def map_track(data: dict) -> dict:
    """PURE. Blitzship track payload → normalized shipment doc fields (financial fields = None,
    never fabricated). lc_* dates derived from the event history."""
    events = data.get("orderStatus") or []
    waybill = str(data.get("waybill") or "")
    order_ref = str(data.get("orderId") or "")
    raw_status = str(data.get("status") or "")
    norm = normalize_blitz_status(raw_status)
    ev_dates = sorted(_iso(e.get("statusDateTime")) for e in events if _iso(e.get("statusDateTime")))
    delivered = next((_iso(e.get("statusDateTime")) for e in events
                      if normalize_blitz_status(e.get("status")) == "Delivered"), None)
    rto_init = next((_iso(e.get("statusDateTime")) for e in events
                     if "rto" in str(e.get("status") or "").lower()
                     or "return" in str(e.get("instructions") or "").lower()), None)
    rto_done = next((_iso(e.get("statusDateTime")) for e in events
                     if normalize_blitz_status(e.get("status")) in ("RTO Received", "RTO Delivered")), None)
    doc = {
        "shipment_id": waybill, "sr_order_id": order_ref, "sr_channel_order_id": order_ref,
        "awb_number": waybill, "courier_name": data.get("vendorCode"),
        "channel_id": None, "channel_name": "Blitzship",
        "payment_method": None, "is_cod": None,                      # unavailable — not exposed by track API
        "original_status": raw_status, "normalized_status": norm,
        "is_rto": norm.startswith("RTO"),
        "shipment_date": ev_dates[0] if ev_dates else _iso(data.get("statusDateTime")),
        "products": None,
        "sr_zone": None, "applied_weight": None, "charged_weight": None, "weight_discrepancy": None,
        "forward_freight": None, "forward_freight_applied": None, "forward_freight_charged": None,
        "rto_freight": None, "cod_fee": None, "freight_charges_raw": None,
        "has_actual_charges": False,                                  # no charges endpoint confirmed
        "order_value": None, "sr_order_total": None,
        "lc_delivered_date": delivered, "lc_rto_initiated_date": rto_init, "lc_rto_delivered_date": rto_done,
        "lc_source": "blitzship_track_events" if (delivered or rto_init or rto_done) else None,
        "lc_checked_at": now_iso(),
        "source": "blitzship",
    }
    return doc


async def upsert_from_track(order_ref: str, data: dict) -> tuple:
    """Fetch-mapped track data → idempotent shipment upsert + dedup'd tracking events.
    Never overwrites a Shiprocket shipment: identity is (source_system='blitzship', external_id).
    Pickup-pending orders without an AWB are keyed 'orderref:{ref}' and upgraded to the waybill
    once Blitzship assigns one (same record, never a duplicate)."""
    doc = map_track(data)
    ref_key = doc["sr_order_id"] or str(order_ref)
    if not ref_key and not doc["shipment_id"]:
        raise HTTPException(502, "Blitzship track payload has no waybill or order reference")
    # Identity resolution: same logical shipment may appear waybill-keyed, orderref-keyed, or
    # in a waybill-less track view. Merge by (external_id OR sr_order_id) — never duplicate.
    existing = await db.shipments.find_one(
        {"source_system": "blitzship",
         "$or": [{"external_id": doc["shipment_id"] or f"orderref:{ref_key}"},
                 {"sr_order_id": ref_key}]})
    if existing:
        q = {"_id": existing["_id"]}                                   # always update the found record
        if str(existing["external_id"]).startswith("orderref:") and doc["awb_number"]:
            pass                                                     # upgrade: adopt waybill identity
        else:
            doc["shipment_id"] = existing["external_id"]             # keep established identity
        if not doc["awb_number"]:
            doc["awb_number"] = existing.get("awb_number")           # never downgrade the AWB
    elif not doc["shipment_id"]:
        doc["shipment_id"] = f"orderref:{ref_key}"
        q = {"source_system": "blitzship", "external_id": doc["shipment_id"]}
    else:
        q = {"source_system": "blitzship", "external_id": doc["shipment_id"]}
    now = now_iso()
    stored = await db.shipments.find_one_and_update(
        q,
        {"$set": {**doc, "external_id": doc["shipment_id"], "updated_at": now},
         "$setOnInsert": {"created_at": now}},
        upsert=True, return_document=True)
    inserted = 0
    for e in (data.get("orderStatus") or []):
        key = f"blitz|{doc['shipment_id']}|{e.get('status')}|{_iso(e.get('statusDateTime'))}|{(e.get('instructions') or '')[:40]}"
        r = await db.shipment_events.update_one(
            {"event_key": key},
            {"$setOnInsert": {"event_key": key, "order_id": doc["sr_order_id"],
                              "status": e.get("status"), "normalized_status": normalize_blitz_status(e.get("status")),
                              "event_date": _iso(e.get("statusDateTime")), "source": "blitzship",
                              "created_at": now_iso()}},
            upsert=True)
        inserted += 1 if r.upserted_id else 0
    # Late-update reopen: archived shipment whose status CHANGED → back to active.
    from completion_engine import reopen
    await reopen({"source_system": "blitzship", "awb_number": doc["awb_number"],
                  "normalized_status": {"$ne": doc["normalized_status"]}},
                 f"Blitzship status → {doc['normalized_status']}")
    return stored, inserted


async def run_sync() -> dict:
    """Incremental sync: track-refresh every ACTIVE Blitzship shipment (roster endpoint unconfirmed).
    Completed/archived shipments are never re-fetched — same rule as Shiprocket."""
    if not _key():
        return {"status": "skipped", "message": "Blitzship API key not configured"}
    ships = await db.shipments.find(
        {"source_system": "blitzship", "sync_completed": {"$ne": True}},
        {"sr_order_id": 1, "awb_number": 1, "shipment_date": 1}).to_list(100000)
    stats = {"active_checked": 0, "updated": 0, "failed": 0}
    sem = asyncio.Semaphore(5)

    async def one(s):
        ref = s.get("awb_number") or s.get("sr_order_id")  # track by waybill (orderRef view omits it)
        if not ref:
            stats["failed"] += 1
            return
        async with sem:
            try:
                data = await fetch_track(ref)
                await upsert_from_track(ref, data)
                stats["active_checked"] += 1
            except Exception as e:
                stats["failed"] += 1
                logger.info("blitzship track failed %s: %s", ref, str(e)[:120])

    for i in range(0, len(ships), 25):
        await asyncio.gather(*[one(s) for s in ships[i:i + 25]])
        await asyncio.sleep(0.1)
    # bust only the derived pipeline caches that consume shipment data (recomputable, narrow scope)
    await db.reconciliation_cache.delete_many({"_id": {"$regex": "^(pop\\||pe\\||ck\\||pe_shopify_orders$)"}})
    await db.blitzship_config.update_one(
        {"_id": CONFIG_ID},
        {"$set": {"status": "connected", "last_synced_at": now_iso(),
                  "tracking_sync": {"ok": stats["failed"] == 0, "last_attempt_at": now_iso(),
                                    "failed_calls": stats["failed"], "total_calls": len(ships)}}},
        upsert=True)
    return {"status": "success", **stats, "total_active": len(ships)}


# --------------------------------------------------------------------------- #
# Management endpoints
# --------------------------------------------------------------------------- #
@blitzship_router.get("/status")
async def status(user=Depends(get_current_user)):
    cfg = await _get_config() or {}
    n = await db.shipments.count_documents({"source_system": "blitzship"})
    return {"connected": bool(_key()), "shipments": n,
            "last_synced_at": cfg.get("last_synced_at"), "tracking_sync": cfg.get("tracking_sync"),
            "api": {"base": BASE, "confirmed_endpoints": ["GET /orders/{orderRef}/track", "GET /webhooks"],
                    "unavailable": "roster/list, charges/billing, COD remittance — not published; fields stored as Data Unavailable"}}


@blitzship_router.post("/sync")
async def sync(user=Depends(get_current_user)):
    return await run_sync()


@blitzship_router.post("/shipments")
async def add_shipment(payload: dict = Body(...), user=Depends(get_current_user)):
    """Manual backfill: register a Blitzship order ref / AWB and pull its track data now.
    (Until Blitzship confirms a bulk roster endpoint, this + webhooks are the discovery paths.)"""
    ref = str(payload.get("waybill") or payload.get("order_ref") or "").strip()
    if not ref:
        raise HTTPException(400, "waybill or order_ref is required")
    data = await fetch_track(ref)
    stored, events = await upsert_from_track(ref, data)
    return {"ok": True, "waybill": stored.get("awb_number"), "order_ref": stored.get("sr_order_id"),
            "status": stored.get("normalized_status"), "events_stored": events}


@blitzship_router.post("/shipments/batch")
async def add_shipments_batch(payload: dict = Body(...), user=Depends(get_current_user)):
    """Onboarding backfill: import many Blitzship refs (waybills or order refs) at once.
    Validated, deduped, per-ref results; already-known refs are never re-created."""
    refs = payload.get("refs")
    if not isinstance(refs, list) or not refs:
        raise HTTPException(400, "refs must be a non-empty list of waybills/order refs")
    refs = list(dict.fromkeys(str(r).strip() for r in refs if str(r or "").strip()))[:500]
    known = {d["external_id"] async for d in db.shipments.find({"source_system": "blitzship"}, {"external_id": 1})}
    res = {"total": len(refs), "imported": 0, "already_known": 0, "failed": 0, "results": []}
    sem = asyncio.Semaphore(5)

    async def one(ref):
        async with sem:
            if ref in known or f"orderref:{ref}" in known:
                res["already_known"] += 1
                res["results"].append({"ref": ref, "status": "already_known"})
                return
            try:
                data = await fetch_track(ref)
                stored, _ = await upsert_from_track(ref, data)
                res["imported"] += 1
                res["results"].append({"ref": ref, "status": "imported",
                                       "waybill": stored.get("awb_number"), "normalized": stored.get("normalized_status")})
            except Exception as e:
                res["failed"] += 1
                res["results"].append({"ref": ref, "status": "failed", "error": str(e)[:150]})

    for i in range(0, len(refs), 25):
        await asyncio.gather(*[one(r) for r in refs[i:i + 25]])
    # bust only the derived pipeline caches that consume shipment data (recomputable, narrow scope)
    await db.reconciliation_cache.delete_many({"_id": {"$regex": "^(pop\\||pe\\||ck\\||pe_shopify_orders$)"}})
    return res


@blitzship_router.get("/webhook-info")
async def webhook_info(user=Depends(get_current_user)):
    cfg = await _get_config() or {}
    token = cfg.get("webhook_token")
    if not token:
        token = base64.urlsafe_b64encode(os.urandom(24)).decode().rstrip("=")
        await db.blitzship_config.update_one({"_id": CONFIG_ID}, {"$set": {"webhook_token": token}}, upsert=True)
    events = await db.blitzship_webhook_events.find({}, {"body": 0}).sort("received_at", -1).limit(10).to_list(10)
    return {"path": f"/api/hooks/blitzship/{token}",
            "setup": "Blitzship dashboard → Settings → Webhooks → paste this URL. Events confirmed: Picked up, In transit, Out for delivery, Delivered, NDR, RTO, Lost.",
            "note": "Webhook signature scheme is not published; every event triggers an authoritative track re-fetch, so spoofed payloads cannot inject false data — they can only trigger a refresh.",
            "recent_events": events}


# --------------------------------------------------------------------------- #
# Webhook receiver — tolerant parser + authoritative re-fetch (payload schema unpublished)
# --------------------------------------------------------------------------- #
@blitzship_hook_router.post("/hooks/blitzship/{token}")
async def blitzship_webhook(token: str, request: Request):
    cfg = await _get_config() or {}
    import secrets as _sec
    if not cfg.get("webhook_token") or not _sec.compare_digest(token, cfg["webhook_token"]):
        raise HTTPException(401, "invalid token")
    raw = await request.body()
    eid = hashlib.sha256(raw).hexdigest()
    if await db.blitzship_webhook_events.find_one({"_id": eid}, {"_id": 1}):
        return {"status": "duplicate_ignored"}
    await db.blitzship_webhook_events.insert_one({"_id": eid, "received_at": now_iso(), "body": raw.decode("utf-8", "replace")[:200000]})
    import json as _json
    try:
        body = _json.loads(raw or b"{}")
    except Exception:
        body = {}
    ref = next((str(body.get(k)) for k in ("waybill", "awb", "orderRef", "order_id", "orderId", "reference")
                if body.get(k)), None)
    result = {"status": "received", "ref": ref}
    if ref and _key():
        try:
            data = await fetch_track(ref)          # authoritative — webhook payload is a trigger, not truth
            _, events = await upsert_from_track(ref, data)
            result.update({"status": "processed", "events_stored": events})
        except Exception as e:
            result.update({"status": "fetch_failed", "error": str(e)[:200]})
    return result
