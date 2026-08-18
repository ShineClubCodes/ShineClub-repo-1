"""Shiprocket integration — LIVE, single source of truth for orders & fulfilment.

Auth: POST /v1/external/auth/login (API-user email+password) -> bearer token
(valid ~240h). Credentials + token are Fernet-encrypted (key from JWT_SECRET),
server-side only, never returned to the frontend or logged.

NO customer/PII is ever fetched or stored — order financials + fulfilment only.
"""
import os
import re
import hmac
import base64
import hashlib
import asyncio
import logging
from datetime import datetime, timezone, timedelta

import httpx
from fastapi import APIRouter, Depends, HTTPException, Body, Request
from cryptography.fernet import Fernet

from database import db, now_iso
from auth import get_current_user
import db_layer

logger = logging.getLogger(__name__)
shiprocket_router = APIRouter(prefix="/shiprocket", tags=["shiprocket"])
# Public webhook lives on a NEUTRAL path: Shiprocket forbids the words
# "shiprocket"/"sr"/"kartrocket"/"kr" in the callback URL.
webhook_router = APIRouter(prefix="/hooks", tags=["hooks"])

BASE = "https://apiv2.shiprocket.in/v1/external"
CONFIG_ID = "singleton"
_sync_lock = asyncio.Lock()


def _fernet():
    raw = hashlib.sha256(os.environ["JWT_SECRET"].encode()).digest()
    return Fernet(base64.urlsafe_b64encode(raw))


def _enc(v): return _fernet().encrypt(v.encode()).decode() if v else None
def _dec(v): return _fernet().decrypt(v.encode()).decode() if v else None


async def _get_config():
    return await db.shiprocket_config.find_one({"_id": CONFIG_ID})


# --------------------------------------------------------------------------- #
# auth / token
# --------------------------------------------------------------------------- #
async def _login(email: str, password: str) -> dict:
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{BASE}/auth/login", json={"email": email, "password": password})
    if r.status_code != 200:
        raise HTTPException(status_code=400,
                            detail="Shiprocket login failed — check the API user email/password.")
    return r.json()


async def _get_token(cfg: dict, force: bool = False) -> str:
    exp = cfg.get("token_expires_at")
    if not force and exp:
        try:
            if datetime.fromisoformat(exp) > datetime.now(timezone.utc) + timedelta(minutes=5):
                return _dec(cfg["token_enc"])
        except Exception:
            pass
    data = await _login(cfg["api_user"], _dec(cfg["api_password_enc"]))
    token = data.get("token")
    await db.shiprocket_config.update_one({"_id": CONFIG_ID}, {"$set": {
        "token_enc": _enc(token),
        "token_expires_at": (datetime.now(timezone.utc) + timedelta(hours=240)).isoformat(),
        "updated_at": now_iso(),
    }})
    return token


async def _sr(cfg: dict, method: str, path: str, **kwargs):
    for attempt in range(2):
        token = await _get_token(cfg, force=(attempt == 1))
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.request(method, f"{BASE}{path}", headers=headers, **kwargs)
        if r.status_code == 401 and attempt == 0:
            cfg = await _get_config()
            continue
        if r.status_code == 429:
            await asyncio.sleep(3)
            if attempt == 0:
                continue
        r.raise_for_status()
        return r.json()
    raise HTTPException(status_code=502, detail="Shiprocket request failed after re-auth")


# --------------------------------------------------------------------------- #
# status normalisation
# --------------------------------------------------------------------------- #
def normalize_status(status: str) -> str:
    s = (status or "").strip().lower()
    if not s:
        return "Other"
    if "rto" in s or "return to origin" in s:
        if any(k in s for k in ("delivered", "received")):
            return "RTO Received"
        if any(k in s for k in ("transit", "ofd", "out for delivery", "picked")):
            return "RTO In Transit"
        return "RTO Initiated"
    if "return" in s:
        return "Returned"
    if "cancel" in s:
        return "Cancelled"
    if "delivered" in s:
        return "Delivered"
    if "out for delivery" in s or s == "ofd":
        return "In Transit"
    if "transit" in s or s == "shipped":
        return "In Transit"
    if "ndr" in s or "exception" in s or "undelivered" in s:
        return "NDR / Delivery Exception"
    if "fail" in s:
        return "Failed Delivery"
    if "picked" in s or "pickup generated" in s or "pickup complete" in s:
        return "Picked Up"
    if "pickup" in s or "manifest" in s or "ready to ship" in s or "awb assigned" in s:
        return "Pickup Pending"
    if "processing" in s or "invoiced" in s:
        return "Processing"
    if "new" in s or "pending" in s or "order placed" in s or "order confirmed" in s:
        return "Pending"
    return "Other"


RTO_STATUSES = {"RTO Initiated", "RTO In Transit", "RTO Received"}


def _num(v):
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return 0.0


_PII_TERMS = ("customer", "billing", "email", "phone", "address", "pincode",
              "latitude", "longitude", "recipient", "consignee")
_PII_KEYS = {"pickup_boy_name", "pickup_boy_contact_no",
             "delivery_executive_name", "delivery_executive_number"}


def _strip_pii(o):
    """Recursively drop any customer/PII fields so they are never stored."""
    if isinstance(o, dict):
        return {k: _strip_pii(v) for k, v in o.items()
                if k not in _PII_KEYS and not any(t in k.lower() for t in _PII_TERMS)}
    if isinstance(o, list):
        return [_strip_pii(x) for x in o]
    return o


_DATE_FMTS = ["%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%d %b %Y, %I:%M %p",
              "%d %b %Y", "%Y-%m-%d", "%d-%m-%Y %H:%M", "%d-%m-%Y"]


def _date(v):
    """Parse Shiprocket's varied date formats -> ISO string (or None)."""
    if not v or str(v).startswith("0000"):
        return None
    s = str(v).strip()
    for fmt in _DATE_FMTS:
        try:
            return datetime.strptime(s, fmt).isoformat()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).isoformat()
    except ValueError:
        return s[:10] if (len(s) >= 10 and s[4:5] == "-") else None


def _map_order(o: dict) -> dict:
    items = o.get("products") or o.get("order_items") or []
    quantity = sum(int(_num(i.get("units") or i.get("quantity") or 0)) for i in items)
    payment = _num(o.get("total") if o.get("total") not in (None, "", 0, "0") else
                   (o.get("net_total") if o.get("net_total") is not None else o.get("grand_total")))
    subtotal = _num(o.get("sub_total") if o.get("sub_total") not in (None, "") else
                    (o.get("subtotal") if o.get("subtotal") is not None else o.get("total_order_value")))
    if not subtotal:
        subtotal = payment
    if not payment:
        payment = subtotal
    discount = o.get("total_discount")
    if discount is None or str(discount) == "":
        discount = o.get("discount")
    if discount is None or str(discount) == "":
        discount = sum(_num(i.get("total_discount") or i.get("discount") or 0) for i in items)
    discount = _num(discount)
    method = (o.get("payment_method") or "").strip().lower()
    is_cod = bool(o.get("cod")) or method == "cod"
    item_list = []
    for i in items:
        iqty = int(_num(i.get("quantity") or i.get("units") or 0))
        iprice = _num(i.get("price"))
        idisc = _num(i.get("discount"))
        inet = _num(i.get("net_total")) or round(iprice * iqty - idisc, 2)
        item_list.append({"name": i.get("name"), "sku": i.get("channel_sku") or i.get("sku"),
                          "quantity": iqty, "price": iprice, "net_total": inet, "discount": idisc})

    shipments = o.get("shipments") or []
    sh = shipments[0] if isinstance(shipments, list) and shipments else (shipments if isinstance(shipments, dict) else {})
    fwd_ship = _num(sh.get("freight_charges") or sh.get("freight") or sh.get("shipping_charges") or sh.get("cost") or o.get("shipping_charges") or 0)
    rto_charge = _num(sh.get("rto_charges") or sh.get("rto_charge") or sh.get("rto_freight") or 0)
    original = o.get("status") or o.get("current_status") or ""
    normalized = normalize_status(original)
    rto_status = normalized if normalized in RTO_STATUSES else "Not RTO"

    return {
        "external_order_id": str(o.get("channel_order_id") or o.get("order_id") or o.get("id") or ""),
        "shiprocket_order_id": str(o.get("id") or o.get("order_id") or ""),
        "shipment_id": str(sh.get("id") or sh.get("shipment_id") or "") or None,
        "order_date": _date(o.get("order_date") or o.get("created_at") or o.get("channel_created_at")),
        "subtotal": round(subtotal, 2),
        "payment": round(payment, 2),
        "quantity": quantity,
        "discount": round(discount, 2),
        "net_revenue": round(subtotal - discount, 2),
        "payment_method": "cod" if is_cod else "prepaid",
        "payment_status": o.get("payment_status"),
        "is_cod": is_cod,
        "items": item_list,
        "cod_charges": _num(sh.get("cod_charges") or o.get("cod_charges") or 0),
        "other_charges": _num(o.get("other_charges") or 0),
        "forward_shipping_charge": round(fwd_ship, 2),
        "rto_charge": round(rto_charge, 2),
        "original_status": original,
        "normalized_status": normalized,
        "courier_name": sh.get("courier") or sh.get("courier_name"),
        "awb_number": sh.get("awb") or sh.get("awb_code"),
        "shipped_date": _date(sh.get("shipped_date")),
        "delivered_date": _date(sh.get("delivered_date")),
        "rto_status": rto_status,
        "rto_initiated_date": _date(sh.get("rto_initiated_date")),
        "rto_received_date": _date(sh.get("rto_delivered_date")),
        "source": "shiprocket",
    }


# --------------------------------------------------------------------------- #
# connection
# --------------------------------------------------------------------------- #
@shiprocket_router.post("/connect")
async def connect(payload: dict = Body(...), user=Depends(get_current_user)):
    email = (payload.get("email") or "").strip()
    password = (payload.get("password") or "").strip()
    if not (email and password):
        raise HTTPException(status_code=400, detail="API user email and password are required")
    data = await _login(email, password)
    token = data.get("token")
    if not token:
        raise HTTPException(status_code=400, detail="No token returned by Shiprocket")
    webhook_token = (await _get_config() or {}).get("webhook_token") or base64.urlsafe_b64encode(os.urandom(24)).decode().rstrip("=")
    await db.shiprocket_config.update_one({"_id": CONFIG_ID}, {"$set": {
        "_id": CONFIG_ID, "api_user": email, "api_password_enc": _enc(password),
        "token_enc": _enc(token),
        "token_expires_at": (datetime.now(timezone.utc) + timedelta(hours=240)).isoformat(),
        "company_name": data.get("company_name") or data.get("first_name"),
        "webhook_token": webhook_token,
        "status": "connected", "connected_at": now_iso(), "updated_at": now_iso(),
    }}, upsert=True)
    return {"status": "connected", "company_name": data.get("company_name") or email}


@shiprocket_router.get("/orders/{order_id}")
async def order_detail(order_id: str, user=Depends(get_current_user)):
    doc = await db.orders.find_one(
        {"source_system": "shiprocket",
         "$or": [{"external_id": order_id}, {"external_order_id": order_id}, {"shiprocket_order_id": order_id}]},
        {"raw_payload": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Order not found")
    doc["id"] = str(doc.pop("_id"))
    events = await db.shipment_events.find(
        {"order_id": {"$in": [doc.get("external_id"), doc.get("external_order_id"), doc.get("shiprocket_order_id")]}},
        {"_id": 0, "event_key": 0}).sort("event_date", 1).to_list(200)
    doc["events"] = events
    return doc


@shiprocket_router.get("/orders.csv")
async def orders_csv(status_filter: str = "all", start: str = None, end: str = None,
                     user=Depends(get_current_user)):
    import csv, io
    q = {"source_system": "shiprocket"}
    if status_filter == "non_rto":
        q["normalized_status"] = {"$nin": list(RTO_STATUSES)}
    elif status_filter in FULFIL_FILTERS:
        q["normalized_status"] = {"$in": FULFIL_FILTERS[status_filter]}
    if start or end:
        rng = {}
        if start: rng["$gte"] = start
        if end: rng["$lte"] = end + "T23:59:59"
        q["order_date"] = rng
    docs = await db.orders.find(q, {"raw_payload": 0}).sort("order_date", -1).to_list(100000)
    buf = io.StringIO()
    cols = ["external_order_id", "order_date", "quantity", "subtotal", "discount", "net_revenue",
            "payment", "payment_method", "normalized_status", "courier_name", "awb_number",
            "delivered_date", "rto_status", "forward_shipping_charge", "rto_charge"]
    w = csv.writer(buf)
    w.writerow(cols)
    for d in docs:
        w.writerow([d.get(c, "") for c in cols])
    from fastapi.responses import Response
    return Response(content=buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=shineclub_orders.csv"})


@shiprocket_router.get("/status")
async def status(user=Depends(get_current_user)):
    cfg = await _get_config()
    if not cfg:
        return {"status": "not_connected"}
    base = os.environ["FRONTEND_URL"].rstrip("/")
    last_log = await db.sync_logs.find_one({"source_system": "shiprocket"}, sort=[("_id", -1)])
    order_count = await db.orders.count_documents({"source_system": "shiprocket"})
    log = {}
    if last_log:
        log = {k: last_log.get(k) for k in ("status", "records_processed", "records_created",
                                            "records_updated", "records_failed", "started_at", "finished_at")}
    return {
        "status": cfg.get("status", "not_connected"),
        "company_name": cfg.get("company_name"),
        "api_user": cfg.get("api_user"),
        "last_synced_at": cfg.get("last_synced_at"),
        "last_synced_at_ist": db_layer.to_ist(cfg.get("last_synced_at")) if cfg.get("last_synced_at") else None,
        "webhook_url": f"{base}/api/hooks/fulfilment",
        "webhook_token": cfg.get("webhook_token"),
        "last_webhook_at": cfg.get("last_webhook_at"),
        "order_count": order_count,
        "last_sync_log": log,
        "sync": cfg.get("sync") or {"running": False},
    }


@shiprocket_router.post("/disconnect")
async def disconnect(user=Depends(get_current_user)):
    await db.shiprocket_config.delete_one({"_id": CONFIG_ID})
    return {"ok": True}


# --------------------------------------------------------------------------- #
# sync (background, full pagination) + progress
# --------------------------------------------------------------------------- #
async def _set_progress(**fields):
    await db.shiprocket_config.update_one({"_id": CONFIG_ID}, {"$set": {f"sync.{k}": v for k, v in fields.items()}})


async def _run_sync(incremental: bool):
    cfg = await _get_config()
    log_id = await db_layer.start_sync("shiprocket", "orders", "incremental" if incremental else "full")
    created = updated = processed = failed = 0
    errors = []
    await _set_progress(running=True, done=0, total=0, phase="orders",
                        message="Fetching orders…", finished=False)
    try:
        params_base = {"per_page": 100, "sort": "ASC", "sort_by": "id"}
        if incremental and cfg.get("last_synced_at"):
            params_base["from"] = cfg["last_synced_at"][:10]
        page, total_pages = 1, None
        all_ids = []
        while page < 200:
            params = {**params_base, "page": page}
            data = await _sr(cfg, "GET", "/orders", params=params)
            rows = data.get("data") if isinstance(data, dict) else (data or [])
            rows = rows or []
            meta = (data.get("meta") or {}).get("pagination") or {} if isinstance(data, dict) else {}
            total_pages = int(meta.get("total_pages") or 0) or total_pages
            total_count = int(meta.get("total") or 0)
            if total_count:
                await _set_progress(total=total_count)
            for o in rows:
                processed += 1
                try:
                    doc = _map_order(o)
                    ext = doc["shiprocket_order_id"] or doc["external_order_id"]
                    if not ext:
                        continue
                    action, _ = await db_layer.upsert_external("orders", "shiprocket", ext, doc, raw_payload=_strip_pii(o))
                    created += action == "created"; updated += action == "updated"
                    all_ids.append((ext, doc.get("shipment_id"), doc.get("external_order_id")))
                except Exception as e:
                    failed += 1; errors.append(f"order {o.get('id')}: {e}")
            await _set_progress(done=processed, message=f"Imported {processed} orders…")
            if (total_pages and page >= total_pages) or not rows or len(rows) < params_base["per_page"]:
                break
            page += 1

        # ---- background tracking enrichment ----
        await _set_progress(phase="enrich", message="Enriching fulfilment/RTO tracking…")
        enriched = 0
        for ext, shipment_id, channel_id in all_ids:
            try:
                await _enrich_tracking(cfg, ext, shipment_id, channel_id)
            except Exception as e:
                errors.append(f"track {ext}: {e}")
            enriched += 1
            if enriched % 10 == 0:
                await _set_progress(message=f"Enriched tracking {enriched}/{len(all_ids)}…")
        status_val = "success" if not failed else "partial"
    except Exception as e:
        status_val = "failed"; errors.append(str(e))
        logger.error(f"Shiprocket sync failed: {e}")

    await db_layer.finish_sync(log_id, status=status_val, processed=processed,
                               created=created, updated=updated, failed=failed, errors=errors[:20])
    set_fields = {"status": "connected", "updated_at": now_iso()}
    if status_val in ("success", "partial"):
        set_fields["last_synced_at"] = now_iso()
    await db.shiprocket_config.update_one({"_id": CONFIG_ID}, {"$set": set_fields})
    await _set_progress(running=False, finished=True, phase="done",
                        message=f"Sync {status_val} — {created} new, {updated} updated"
                                + (f", {failed} failed" if failed else ""))


async def _enrich_tracking(cfg, ext_order_id, shipment_id, channel_order_id):
    """Pull tracking activities -> shipment_events (no PII), update order dates/status."""
    data = None
    if shipment_id:
        data = await _sr(cfg, "GET", f"/courier/track/shipment/{shipment_id}")
    if not data and channel_order_id:
        data = await _sr(cfg, "GET", "/courier/track", params={"order_id": channel_order_id})
    if not data:
        return
    td = data.get("tracking_data") or data
    activities = td.get("shipment_track_activities") or []
    for a in activities:
        evt_status = a.get("sr-status-label") or a.get("activity") or a.get("status") or ""
        evt_date = _date(a.get("date"))
        key = f"{ext_order_id}|{evt_status}|{evt_date}"
        await db.shipment_events.update_one(
            {"event_key": key},
            {"$setOnInsert": {"event_key": key, "order_id": ext_order_id,
                              "status": evt_status, "normalized_status": normalize_status(evt_status),
                              "event_date": evt_date, "source": "shiprocket",
                              "created_at": now_iso()}},
            upsert=True)
    # refresh order's latest normalized status from track header if present
    track = (td.get("shipment_track") or [{}])
    header = track[0] if track else {}
    latest = header.get("current_status") or ""
    if latest:
        norm = normalize_status(latest)
        upd = {"original_status": latest, "normalized_status": norm,
               "rto_status": norm if norm in RTO_STATUSES else "Not RTO",
               "delivered_date": _date(header.get("delivered_date")) or None,
               "updated_at": now_iso()}
        await db.orders.update_one({"source_system": "shiprocket", "external_id": ext_order_id},
                                   {"$set": {k: v for k, v in upd.items() if v is not None}})


@shiprocket_router.post("/sync")
async def sync(user=Depends(get_current_user)):
    cfg = await _get_config()
    if not cfg:
        raise HTTPException(status_code=400, detail="Shiprocket not connected")
    if _sync_lock.locked():
        raise HTTPException(status_code=409, detail="A sync is already running")
    incremental = bool(cfg.get("last_synced_at"))

    async def _guarded():
        async with _sync_lock:
            await _run_sync(incremental)

    asyncio.create_task(_guarded())
    return {"started": True, "mode": "incremental" if incremental else "full"}


@shiprocket_router.get("/sync/progress")
async def sync_progress(user=Depends(get_current_user)):
    cfg = await _get_config()
    if not cfg:
        raise HTTPException(status_code=400, detail="Shiprocket not connected")
    return cfg.get("sync") or {"running": False}


# --------------------------------------------------------------------------- #
# orders (read for the Orders page) — NO customer data
# --------------------------------------------------------------------------- #
FULFIL_FILTERS = {
    "pending": ["Pending"], "processing": ["Processing", "Pickup Pending"],
    "in_transit": ["In Transit", "Picked Up"], "delivered": ["Delivered"],
    "cancelled": ["Cancelled"], "returned": ["Returned"],
    "rto": list(RTO_STATUSES), "rto_initiated": ["RTO Initiated"],
    "rto_in_transit": ["RTO In Transit"], "rto_received": ["RTO Received"],
}


@shiprocket_router.get("/orders")
async def list_orders(status_filter: str = "all", search: str = None,
                      start: str = None, end: str = None, user=Depends(get_current_user)):
    q = {"source_system": "shiprocket"}
    if status_filter == "non_rto":
        q["normalized_status"] = {"$nin": list(RTO_STATUSES)}
    elif status_filter in FULFIL_FILTERS:
        q["normalized_status"] = {"$in": FULFIL_FILTERS[status_filter]}
    if start or end:
        rng = {}
        if start: rng["$gte"] = start
        if end: rng["$lte"] = end + "T23:59:59"
        q["order_date"] = rng
    if search:
        q["$or"] = [{"external_order_id": {"$regex": search, "$options": "i"}},
                    {"shiprocket_order_id": {"$regex": search, "$options": "i"}},
                    {"awb_number": {"$regex": search, "$options": "i"}},
                    {"courier_name": {"$regex": search, "$options": "i"}}]
    docs = await db.orders.find(q, {"raw_payload": 0}).sort("order_date", -1).to_list(1000)
    for d in docs:
        d["id"] = str(d.pop("_id"))
    return {"count": len(docs), "orders": docs}


# --------------------------------------------------------------------------- #
# webhook (public) — x-api-key verified; NO PII stored
# --------------------------------------------------------------------------- #
@webhook_router.post("/fulfilment")
async def webhook(request: Request):
    cfg = await _get_config()
    if not cfg:
        raise HTTPException(status_code=404, detail="Shiprocket not configured")
    provided = request.headers.get("x-api-key", "")
    if not hmac.compare_digest(provided, cfg.get("webhook_token") or ""):
        raise HTTPException(status_code=401, detail="Invalid webhook token")
    body = await request.json()
    awb = body.get("awb")
    sr_id = str(body.get("sr_order_id") or "")
    channel_id = str(body.get("order_id") or "")
    status_str = body.get("current_status") or ""
    norm = normalize_status(status_str)
    key = f"{awb}|{status_str}|{body.get('current_timestamp')}"
    await db.shipment_events.update_one(
        {"event_key": key},
        {"$setOnInsert": {"event_key": key, "order_id": sr_id or channel_id,
                          "status": status_str, "normalized_status": norm,
                          "event_date": _date(body.get("current_timestamp")),
                          "source": "shiprocket", "created_at": now_iso()}},
        upsert=True)
    upd = {"original_status": status_str, "normalized_status": norm,
           "rto_status": norm if norm in RTO_STATUSES else "Not RTO",
           "courier_name": body.get("courier_name") or None,
           "awb_number": awb or None, "updated_at": now_iso()}
    await db.orders.update_one(
        {"source_system": "shiprocket",
         "$or": [{"external_id": sr_id}, {"external_order_id": channel_id}, {"awb_number": awb}]},
        {"$set": {k: v for k, v in upd.items() if v is not None}})
    await db.shiprocket_config.update_one({"_id": CONFIG_ID}, {"$set": {"last_webhook_at": now_iso()}})
    return {"ok": True}
