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
from pymongo import UpdateOne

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
    if "undelivered" in s or "not delivered" in s:
        return "NDR / Delivery Exception"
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


def _charge(v):
    """Parse a Shiprocket money/weight field -> float, or None when the API
    genuinely has no value ('N/A', '-', ''). 0.00 is a REAL value, kept as 0.0."""
    if v is None:
        return None
    s = str(v).replace(",", "").strip()
    if s in ("", "-", "N/A", "NA", "na", "null", "None"):
        return None
    try:
        return round(float(s), 2)
    except (TypeError, ValueError):
        return None


def _map_charges(ch: dict) -> dict:
    """Normalise the /shipments `charges` block into explicit, non-double-counted
    financial fields. These are ACTUAL Shiprocket charges (rate-card applied to the
    courier-verified charged weight) — not estimates."""
    if not isinstance(ch, dict):
        ch = {}
    applied = _charge(ch.get("applied_weight_amount"))
    charged = _charge(ch.get("charge_weight_amount"))
    forward = charged if charged is not None else applied
    rto_charged = _charge(ch.get("charged_weight_amount_rto"))
    rto_applied = _charge(ch.get("applied_weight_amount_rto"))
    rto = rto_charged if rto_charged is not None else rto_applied
    cod = _charge(ch.get("cod_charges"))
    aw = _charge(ch.get("applied_weight"))
    cw = _charge(ch.get("charged_weight"))
    zone = ch.get("zone")
    return {
        "forward_freight": forward,                         # actual forward leg freight
        "forward_freight_applied": applied,                 # freight on entered weight
        "forward_freight_charged": charged,                 # freight on courier-verified weight
        "rto_freight": rto,                                 # actual return-leg freight
        "cod_fee": cod,                                     # actual COD handling fee
        "freight_charges_raw": _charge(ch.get("freight_charges")),
        "sr_zone": zone if zone not in ("N/A", "-", "", None) else None,
        "applied_weight": aw,
        "charged_weight": cw,
        "weight_discrepancy": (round(cw - aw, 3) if (cw is not None and aw is not None) else None),
        "has_actual_charges": any(x is not None for x in (forward, rto, cod)),
    }


# Financial-data availability map — proven live against this API user's account.
FINANCIAL_SOURCE_MAP = [
    {"field": "Forward Freight", "source": "/shipments → charges.charge_weight_amount (fallback applied_weight_amount)", "status": "AVAILABLE", "note": "Actual freight on courier-verified charged weight."},
    {"field": "RTO Return Freight", "source": "/shipments → charges.charged_weight_amount_rto (fallback applied_weight_amount_rto)", "status": "AVAILABLE", "note": "Actual return-leg freight for RTO shipments."},
    {"field": "COD Charges", "source": "/shipments → charges.cod_charges", "status": "AVAILABLE", "note": "Per-shipment COD handling fee (rate-card)."},
    {"field": "Shipping Zone", "source": "/shipments → charges.zone", "status": "AVAILABLE", "note": "Zone A–E used for the rate slab."},
    {"field": "Applied / Charged Weight", "source": "/shipments → charges.applied_weight, charged_weight", "status": "AVAILABLE", "note": "Enables per-shipment weight-discrepancy visibility."},
    {"field": "Weight Discrepancy", "source": "/billing/discrepancy", "status": "AVAILABLE", "note": "Endpoint live; currently empty — no active weight disputes on this account."},
    {"field": "Wallet Balance", "source": "/account/details/wallet-balance", "status": "AVAILABLE", "note": "Current prepaid wallet balance."},
    {"field": "COD Remittance (per order)", "source": "/orders/show → remittance_status / remittance_date / remittance_utr", "status": "AVAILABLE ONLY THROUGH ANOTHER SHIPROCKET API", "note": "Per-order remittance status only; no bulk list endpoint."},
    {"field": "VAS Charges", "source": "orders → other_charges / giftwrap_charges", "status": "NOT AVAILABLE", "note": "Returns 0.00 for this account — no VAS billed via API."},
    {"field": "GST / Taxes on freight", "source": "shipments.tax / orders.tax", "status": "NOT AVAILABLE", "note": "Returns 0.00 — freight GST is not itemised in the API."},
    {"field": "NDR Charges", "source": "—", "status": "NOT AVAILABLE", "note": "No API field for NDR-specific charges."},
    {"field": "Fuel Surcharge", "source": "—", "status": "NOT AVAILABLE", "note": "Bundled inside freight; not itemised."},
    {"field": "Statement / Passbook Ledger", "source": "/account/details/statement", "status": "AVAILABLE ONLY THROUGH EXPORT/REPORT", "note": "API returns only the wallet-balance opening row — no transaction line items. Download from Shiprocket panel → Billing → Passbook."},
    {"field": "Settlement Amounts", "source": "/orders/processing/cod-remittance", "status": "NOT AVAILABLE", "note": "Endpoint returns 404. Download from Shiprocket panel → COD → Remittance report."},
    {"field": "Adjustments / Credits / Debits", "source": "statement ledger", "status": "AVAILABLE ONLY THROUGH EXPORT/REPORT", "note": "Not exposed via API; download from Shiprocket panel → Billing."},
]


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
    # AUTHORITATIVE shipment population (same dataset used by Order Reconciliation / Financials)
    total_shipments = await db.shipments.count_documents({"source_system": "shiprocket"})
    matched_shipments = await db.shipments.count_documents({"source_system": "shiprocket", "matched": True})
    log = {}
    if last_log:
        log = {k: last_log.get(k) for k in ("status", "records_processed", "records_created",
                                            "records_updated", "records_failed", "started_at", "finished_at")}
    wt = cfg.get("webhook_token") or ""
    masked = (wt[:3] + "•" * max(0, len(wt) - 6) + wt[-3:]) if len(wt) > 6 else ("•" * len(wt))
    return {
        "status": cfg.get("status", "not_connected"),
        "company_name": cfg.get("company_name"),
        "api_user": cfg.get("api_user"),
        "last_synced_at": cfg.get("last_synced_at"),
        "last_synced_at_ist": db_layer.to_ist(cfg.get("last_synced_at")) if cfg.get("last_synced_at") else None,
        "webhook_url": f"{base}/api/hooks/fulfilment",
        "webhook_token_masked": masked,          # secret masked — never expose the raw token in status
        "last_webhook_at": cfg.get("last_webhook_at"),
        "order_count": order_count,               # Shopify-matched order subset (NOT the shipment population)
        "matched_order_subset": order_count,
        "total_shipments": total_shipments,       # authoritative population
        "matched_shipments": matched_shipments,
        "unmatched_shipments": total_shipments - matched_shipments,
        "tracking_sync": cfg.get("tracking_sync") or {},
        "last_sync_log": log,
        "sync": cfg.get("sync") or {"running": False},
    }


@shiprocket_router.post("/rotate-webhook-token")
async def rotate_webhook_token(user=Depends(get_current_user)):
    """Rotate the webhook security token (use if the old one was exposed). Returns the new token ONCE."""
    cfg = await _get_config()
    if not cfg:
        raise HTTPException(status_code=400, detail="Shiprocket not connected")
    new_token = base64.urlsafe_b64encode(os.urandom(24)).decode().rstrip("=")
    await db.shiprocket_config.update_one({"_id": CONFIG_ID}, {"$set": {"webhook_token": new_token}})
    return {"ok": True, "webhook_token": new_token,
            "note": "Update this token in your Shiprocket panel webhook config. It will be masked hereafter."}


@shiprocket_router.post("/disconnect")
async def disconnect(user=Depends(get_current_user)):
    await db.shiprocket_config.delete_one({"_id": CONFIG_ID})
    return {"ok": True}


# --------------------------------------------------------------------------- #
# sync (background, full pagination) + progress
# --------------------------------------------------------------------------- #
async def _set_progress(**fields):
    await db.shiprocket_config.update_one({"_id": CONFIG_ID}, {"$set": {f"sync.{k}": v for k, v in fields.items()}})


async def _fetch_shipments(cfg):
    """Pull ALL shipments (paginated). The /shipments endpoint is the AUTHORITATIVE
    source for logistics: it carries the actual billing charges block, status, courier
    (via order), AWB and per-shipment products — and is more complete than /orders."""
    rows_all = []
    page = 1
    while page < 80:
        data = await _sr(cfg, "GET", "/shipments", params={"per_page": 100, "page": page})
        rows = data.get("data") if isinstance(data, dict) else (data or [])
        rows = rows or []
        rows_all.extend(rows)
        if len(rows) < 100:
            break
        page += 1
    return rows_all


_ORDINAL = re.compile(r"(\d+)(st|nd|rd|th)")


def _ship_date(v):
    """Parse the /shipments 'created_at' (e.g. '17th Apr 2026 09:15 PM') -> ISO."""
    if not v:
        return None
    s = _ORDINAL.sub(r"\1", str(v).strip())
    for fmt in ("%d %b %Y %I:%M %p", "%d %B %Y %I:%M %p", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(s, fmt).isoformat()
        except ValueError:
            continue
    return _date(v)


def _map_shipment(s: dict) -> dict:
    """Map a raw /shipments row -> stored shipment doc (NO customer PII)."""
    ch = _map_charges(s.get("charges") or {})
    status = s.get("status") or ""
    norm = normalize_status(status)
    products = [{"name": p.get("name"), "sku": p.get("channel_sku") or p.get("sku"),
                 "quantity": int(_num(p.get("quantity") or p.get("units") or 0))}
                for p in (s.get("products") or [])]
    method = (s.get("payment_method") or "").strip().lower()
    return {
        "shipment_id": str(s.get("id") or ""),
        "sr_order_id": str(s.get("order_id") or ""),
        "awb_number": s.get("awb") or None,
        "channel_id": str(s.get("channel_id") or "") or None,
        "channel_name": s.get("channel_name"),
        "payment_method": method or None,
        "is_cod": method == "cod",
        "original_status": status,
        "normalized_status": norm,
        "is_rto": norm in RTO_STATUSES,
        "shipment_date": _ship_date(s.get("created_at")),
        "products": products,
        "sr_zone": ch["sr_zone"],
        "applied_weight": ch["applied_weight"],
        "charged_weight": ch["charged_weight"],
        "weight_discrepancy": ch["weight_discrepancy"],
        "forward_freight": ch["forward_freight"],
        "forward_freight_applied": ch["forward_freight_applied"],
        "forward_freight_charged": ch["forward_freight_charged"],
        "rto_freight": ch["rto_freight"],
        "cod_fee": ch["cod_fee"],
        "freight_charges_raw": ch["freight_charges_raw"],
        "has_actual_charges": ch["has_actual_charges"],
        "source": "shiprocket",
    }


async def _sync_charges(cfg, progress: bool = True) -> dict:
    """AUTHORITATIVE logistics sync from /shipments:
    1) store EVERY shipment (all ~954, PII-free) into the `shipments` collection,
       linking to an order by sr_order_id / AWB where possible (unmatched kept),
    2) also enrich the matched `orders` with actual freight/RTO/COD (for order views).
    """
    if progress:
        await _set_progress(phase="shipments", message="Fetching all shipments & actual billing charges…")
    rows_all = await _fetch_shipments(cfg)

    # order lookup for matching (order value comes from the authoritative /orders data)
    order_by_srid, order_by_awb = {}, {}
    async for o in db.orders.find({"source_system": "shiprocket"},
                                  {"shiprocket_order_id": 1, "external_order_id": 1,
                                   "awb_number": 1, "payment": 1, "courier_name": 1}):
        srid = str(o.get("shiprocket_order_id") or "")
        awb = str(o.get("awb_number") or "")
        if srid:
            order_by_srid[srid] = o
        if awb:
            order_by_awb[awb] = o

    # Compare-before-write: the roster API forces a full fetch, but identical rows skip the DB
    # write. Comparison covers every financially/operationally relevant mapped field, so any
    # genuine change (charges, status, AWB, mapping) is still written and flows into recalculation.
    CMP_KEYS = ("sr_order_id", "awb_number", "channel_id", "channel_name", "payment_method", "is_cod",
                "original_status", "normalized_status", "is_rto", "shipment_date", "products", "sr_zone",
                "applied_weight", "charged_weight", "weight_discrepancy", "forward_freight",
                "forward_freight_applied", "forward_freight_charged", "rto_freight", "cod_fee",
                "freight_charges_raw", "has_actual_charges")
    existing = {}
    async for d in db.shipments.find({"source_system": "shiprocket"},
                                     {**{k: 1 for k in CMP_KEYS}, "external_id": 1, "matched": 1,
                                      "order_external_id": 1, "order_value": 1, "courier_name": 1}):
        existing[str(d.get("external_id"))] = d
    # unified-ledger evidence preload: emit API-charge records when missing or amount changed
    api_tx = {t["tx_key"]: t.get("amount")
              async for t in db.financial_transactions.find({"source": "api"}, {"tx_key": 1, "amount": 1})}
    api_ops = []

    seen_ship_ids = set()
    total = matched = with_fwd = with_rto = changed = skipped = 0
    order_charge_updates = {}
    for s in rows_all:
        sid = str(s.get("id") or "")
        if not sid or sid in seen_ship_ids:
            continue
        seen_ship_ids.add(sid)
        total += 1
        doc = _map_shipment(s)
        # match to an order
        srid = doc["sr_order_id"]
        awb = str(doc["awb_number"] or "")
        mo = order_by_srid.get(srid) or (order_by_awb.get(awb) if awb else None)
        if mo:
            matched += 1
            doc["matched"] = True
            doc["order_external_id"] = mo.get("external_order_id")
            doc["order_value"] = mo.get("payment") or 0
            doc["courier_name"] = mo.get("courier_name")
        else:
            doc["matched"] = False
            doc["order_external_id"] = None
            doc["order_value"] = None
            doc["courier_name"] = None
        if doc["forward_freight"]:
            with_fwd += 1
        if doc["rto_freight"]:
            with_rto += 1
        # Unified ledger evidence: API-sourced charges (counted via shipment fields — the ledger
        # never re-counts them; uploads matching these become reconciled_duplicates).
        for _cat, _val in (("forward_freight", doc.get("forward_freight")),
                           ("rto_freight", doc.get("rto_freight")),
                           ("cod_fee", doc.get("cod_fee"))):
            if _val:
                _k = f"api:sr:{sid}:{_cat}"
                if _k not in api_tx or abs((api_tx[_k] or 0) - _val) > 0.01:
                    _set = {"provider": "shiprocket", "tx_key": _k, "source": "api", "category": _cat,
                            "amount": round(float(_val), 2), "direction": "debit", "kind": "charge",
                            "awb": doc.get("awb_number"), "order_ref": doc.get("sr_channel_order_id"),
                            "shipment_external_id": sid, "tx_date": (doc.get("shipment_date") or "")[:10] or None,
                            "status": "active", "matched": True, "counted_via": "shipment_fields",
                            "updated_at": now_iso()}
                    if _k in api_tx:
                        _set["prev_amount"] = api_tx[_k]
                        _set["correction_note"] = "API charge updated by provider"
                    api_ops.append(UpdateOne({"tx_key": _k},
                                             {"$set": _set, "$setOnInsert": {"created_at": now_iso()}}, upsert=True))
        ex = existing.get(sid)
        if ex is not None and all(doc.get(k) == ex.get(k) for k in CMP_KEYS) \
                and doc["matched"] == bool(ex.get("matched")) \
                and doc["order_external_id"] == ex.get("order_external_id") \
                and doc["order_value"] == ex.get("order_value") \
                and doc["courier_name"] == ex.get("courier_name"):
            skipped += 1
            continue
        changed += 1
        await db_layer.upsert_external("shipments", "shiprocket", sid, doc,
                                       raw_payload=_strip_pii(s))
        if mo:
            # remember best charges for the order enrichment (only when the shipment changed)
            order_charge_updates[str(mo["_id"])] = doc

    # write unified-ledger API evidence (missing or amount-changed only — near zero on steady state)
    for i in range(0, len(api_ops), 500):
        if api_ops[i:i + 500]:
            await db.financial_transactions.bulk_write(api_ops[i:i + 500], ordered=False)

    # enrich matched orders with actual charges (keeps order-level views accurate)
    orders_updated = 0
    for oid_str, doc in order_charge_updates.items():
        upd = {
            "forward_freight": doc["forward_freight"], "rto_freight": doc["rto_freight"],
            "cod_fee": doc["cod_fee"], "sr_zone": doc["sr_zone"],
            "applied_weight": doc["applied_weight"], "charged_weight": doc["charged_weight"],
            "weight_discrepancy": doc["weight_discrepancy"],
            "has_actual_charges": doc["has_actual_charges"],
            "forward_shipping_charge": doc["forward_freight"] or 0.0,
            "rto_charge": doc["rto_freight"] or 0.0,
            "cod_charges": doc["cod_fee"] or 0.0,
            "shipment_id": doc["shipment_id"],
            "charges_source": "shiprocket /shipments API",
            "charges_synced_at": now_iso(), "updated_at": now_iso(),
        }
        from bson import ObjectId
        await db.orders.update_one({"_id": ObjectId(oid_str)}, {"$set": upd})
        orders_updated += 1

    if progress:
        await _set_progress(message=f"Processed {total} shipments ({matched} matched · {changed} changed · {skipped} unchanged)")
    return {"shipments_processed": total, "shipments_matched": matched,
            "shipments_unmatched": total - matched, "orders_enriched": orders_updated,
            "shipments_changed": changed, "shipments_skipped_unchanged": skipped,
            "with_forward_freight": with_fwd, "with_rto_freight": with_rto}


async def _run_sync(incremental: bool):
    cfg = await _get_config()
    log_id = await db_layer.start_sync("shiprocket", "orders", "incremental" if incremental else "full")
    created = updated = processed = failed = 0
    errors = []
    await _set_progress(running=True, done=0, total=0, phase="orders",
                        message="[1/5] Orders — fetching from Shiprocket…", finished=False)
    ch_stats = {}
    rto_count = 0
    orders_ok = shipments_ok = billing_ok = tracking_ok = True
    track_fail = 0
    tracking_total = 0
    try:
        params_base = {"per_page": 100, "sort": "ASC", "sort_by": "id"}
        if incremental and cfg.get("last_synced_at"):
            from datetime import date as _date_cls, timedelta as _td
            # creation-date filter (verified live: Shiprocket /orders has no updated-since) + 1-day overlap
            params_base["from"] = (_date_cls.fromisoformat(cfg["last_synced_at"][:10]) - _td(days=1)).isoformat()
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
            await _set_progress(done=processed, message=f"[1/5] Orders — imported {processed}…")
            if (total_pages and page >= total_pages) or not rows or len(rows) < params_base["per_page"]:
                break
            page += 1

        # ---- [2/5] Shipments + [3/5] Billing (full /shipments dataset, actual charges) ----
        try:
            await _set_progress(phase="shipments", message="[2/5] Shipments & [3/5] Billing — fetching all shipments + actual freight/RTO/COD…")
            ch_stats = await _sync_charges(cfg)
            logger.info(f"Shiprocket charges sync: {ch_stats}")
        except Exception as e:
            shipments_ok = billing_ok = False
            errors.append(f"shipments/billing: {e}")
            logger.error(f"Shiprocket charges sync failed: {e}")

        # ---- [4/5] RTO + tracking enrichment (statuses, dates, events) ----
        # INCREMENTAL: only ACTIVE (non-archived) shipments get per-record tracking calls;
        # FULL: every fetched order (exceptional manual resync).
        if incremental:
            act = await db.shipments.find({"source_system": "shiprocket", "sync_completed": {"$ne": True}},
                                          {"sr_order_id": 1, "shipment_id": 1, "sr_channel_order_id": 1}).to_list(100000)
            seen = set()
            targets = []
            for t in [(s.get("sr_order_id"), s.get("shipment_id"), s.get("sr_channel_order_id")) for s in act] + all_ids:
                if (t[0] or t[1]) and t not in seen:
                    seen.add(t)
                    targets.append(t)
        else:
            targets = all_ids
        await _set_progress(phase="rto", message=f"[4/5] RTO & tracking — updating {len(targets)} active shipment(s)…")
        enriched = track_fail = 0
        sem = asyncio.Semaphore(5)

        async def _trk(ext, shipment_id, channel_id):
            nonlocal track_fail, enriched
            async with sem:
                try:
                    await _enrich_tracking(cfg, ext, shipment_id, channel_id)
                except Exception as e:
                    track_fail += 1
                    errors.append(f"track {ext}: {e}")
                enriched += 1
                if enriched % 25 == 0:
                    await _set_progress(message=f"[4/5] RTO & tracking — {enriched}/{len(all_ids)}…")

        for i in range(0, len(targets), 25):
            await asyncio.gather(*[_trk(*t) for t in targets[i:i + 25]])
            await asyncio.sleep(0.1)
        # tracking is best-effort (statuses also come from the authoritative /shipments);
        # only flag it as a failed component if a large share of calls failed. Tracking NEVER
        # writes to the authoritative `shipments` collection, so a failure cannot corrupt the
        # population/financials — worst case, matched-order status dates are slightly stale.
        tracking_total = len(targets)
        if targets and track_fail > max(10, 0.25 * len(targets)):
            tracking_ok = False
        else:
            errors = [e for e in errors if not e.startswith("track ")]

        # ---- [5/5] Reconciliation summary (recompute counts from DB) ----
        await _set_progress(phase="reconciliation", message="[5/5] Reconciliation — recomputing totals…")
        rto_count = await db.shipments.count_documents({"source_system": "shiprocket", "is_rto": True})
        orders_ok = failed == 0
        status_val = "success" if not errors else "partial"
    except Exception as e:
        status_val = "failed"; errors.append(str(e))
        orders_ok = False
        logger.error(f"Shiprocket sync failed: {e}")

    await db_layer.finish_sync(log_id, status=status_val, processed=processed,
                               created=created, updated=updated, failed=failed, errors=errors[:20])
    set_fields = {"status": "connected", "updated_at": now_iso()}
    if status_val in ("success", "partial"):
        set_fields["last_synced_at"] = now_iso()
    # Persist tracking-sync health so the UI can show "stale" (last good data retained) rather
    # than a scary hard failure. Authoritative status/population is unaffected either way.
    set_fields["tracking_sync"] = {
        "ok": tracking_ok, "failed_calls": track_fail, "total_calls": tracking_total,
        "state": "ok" if tracking_ok else "stale",
        "last_attempt_at": now_iso(),
        "note": ("Tracking refresh incomplete — Shiprocket courier-track calls failed for a large share "
                 "of shipments (rate-limit/endpoint). Last-known shipment statuses from /shipments are "
                 "retained; nothing was overwritten with zeros.") if not tracking_ok else "Tracking refreshed.",
    }
    await db.shiprocket_config.update_one({"_id": CONFIG_ID}, {"$set": set_fields})

    ship_n = ch_stats.get("shipments_processed", 0)
    matched_n = ch_stats.get("shipments_matched", 0)
    total_orders_db = await db.orders.count_documents({"source_system": "shiprocket"})
    # AUTO-ENRICH & INVALIDATE: reconcile shipment financial values (Shiprocket+Shopify) and
    # rebuild the authoritative reconciled caches so every dashboard reflects fresh data.
    if status_val in ("success", "partial"):
        try:
            from shipment_population import enrich_values
            # Incremental: only active records (+ 45-day late-info window, archived excluded).
            # Full resync (manual, exceptional): refresh EVERY shipment incl. archived.
            await enrich_values(only_missing=incremental, recent_days=45 if incremental else None)
            await db.reconciliation_cache.delete_many({})   # bust population + realized caches
            await db.shopify_ns_cache.delete_many({})
        except Exception as _e:
            logger.warning(f"post-sync enrichment skipped: {_e}")
    # per-component status flags for the UI
    components = {"orders": orders_ok, "shipments": shipments_ok, "billing": billing_ok, "tracking": tracking_ok}
    failed_components = [k for k, ok in components.items() if not ok]
    if status_val == "failed":
        summary = f"Sync FAILED — {errors[0] if errors else 'unknown error'}"
    elif failed_components:
        summary = (f"Full Sync PARTIAL — {ship_n} shipments ({matched_n} Shopify-matched, "
                   f"{max(ship_n - matched_n, 0)} unmatched), {rto_count} RTOs. "
                   f"Failed: {', '.join(failed_components)}. Successful components remain updated; "
                   f"last-known data retained for failed ones.")
    else:
        summary = (f"Full Sync Complete — {ship_n} shipments ({matched_n} Shopify-matched, "
                   f"{max(ship_n - matched_n, 0)} unmatched), {rto_count} RTOs, billing updated.")
    await _set_progress(running=False, finished=True, phase="done",
                        message=summary, components=components,
                        failed_components=failed_components, status=status_val)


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
    """Master one-click FULL sync: Orders → Shipments → Billing → RTO → Reconciliation.
    Always runs a complete refresh (idempotent — no duplicates on repeat clicks)."""
    cfg = await _get_config()
    if not cfg:
        raise HTTPException(status_code=400, detail="Shiprocket not connected")
    if _sync_lock.locked():
        raise HTTPException(status_code=409, detail="A sync is already running")

    async def _guarded():
        async with _sync_lock:
            await _run_sync(incremental=False)

    asyncio.create_task(_guarded())
    return {"started": True, "mode": "full"}


@shiprocket_router.get("/sync/progress")
async def sync_progress(user=Depends(get_current_user)):
    cfg = await _get_config()
    if not cfg:
        raise HTTPException(status_code=400, detail="Shiprocket not connected")
    return cfg.get("sync") or {"running": False}


@shiprocket_router.post("/sync-charges")
async def sync_charges(user=Depends(get_current_user)):
    """Refresh ONLY the actual billing charges (freight/RTO/COD) from /shipments,
    without a full order re-sync. Runs in the background; poll /sync/progress."""
    cfg = await _get_config()
    if not cfg:
        raise HTTPException(status_code=400, detail="Shiprocket not connected")
    if _sync_lock.locked():
        raise HTTPException(status_code=409, detail="A sync is already running")

    async def _guarded():
        async with _sync_lock:
            await _set_progress(running=True, finished=False, phase="shipments", done=0, total=0,
                                message="Fetching all shipments & actual billing charges…")
            try:
                stats = await _sync_charges(cfg)
                await _set_progress(running=False, finished=True, phase="done",
                                    message=f"Shipments processed — {stats['shipments_processed']} "
                                            f"({stats['shipments_matched']} matched, "
                                            f"{stats['with_forward_freight']} with freight)")
            except Exception as e:
                await _set_progress(running=False, finished=True, phase="done",
                                    message=f"Shipments sync failed: {e}")

    asyncio.create_task(_guarded())
    return {"started": True}


@shiprocket_router.get("/billing-status")
async def billing_status(user=Depends(get_current_user)):
    """Live availability of Shiprocket financial data + the financial source map."""
    cfg = await _get_config()
    if not cfg:
        raise HTTPException(status_code=400, detail="Shiprocket not connected")
    wallet, discrepancies, statement_available = None, [], False
    try:
        w = await _sr(cfg, "GET", "/account/details/wallet-balance")
        wallet = _charge((w.get("data") or {}).get("balance_amount"))
    except Exception:
        pass
    try:
        d = await _sr(cfg, "GET", "/billing/discrepancy", params={"page": 1, "per_page": 50})
        discrepancies = _strip_pii(d.get("data") or [])[:50]
    except Exception:
        pass
    try:
        s = await _sr(cfg, "GET", "/account/details/statement", params={"page": 1, "per_page": 50})
        rows = s.get("data") or []
        statement_available = any(
            (r.get("transaction_id") or r.get("debit_amount") or r.get("credit_amount")) for r in rows)
    except Exception:
        pass
    orders_with_charges = await db.orders.count_documents(
        {"source_system": "shiprocket", "has_actual_charges": True})
    total_orders = await db.orders.count_documents({"source_system": "shiprocket"})
    return {
        "wallet_balance": wallet,
        "discrepancies": discrepancies,
        "discrepancy_count": len(discrepancies),
        "statement_ledger_available": statement_available,
        "orders_with_actual_charges": orders_with_charges,
        "total_orders": total_orders,
        "source_map": FINANCIAL_SOURCE_MAP,
    }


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
    # Late-update reopen: an archived shipment whose status CHANGED per webhook → active again.
    from completion_engine import reopen
    await reopen({"awb_number": awb, "normalized_status": {"$ne": norm}} if awb
                 else {"sr_order_id": sr_id or channel_id, "normalized_status": {"$ne": norm}},
                 f"Shiprocket webhook status → {norm}")
    await db.orders.update_one(
        {"source_system": "shiprocket",
         "$or": [{"external_id": sr_id}, {"external_order_id": channel_id}, {"awb_number": awb}]},
        {"$set": {k: v for k, v in upd.items() if v is not None}})
    await db.shiprocket_config.update_one({"_id": CONFIG_ID}, {"$set": {"last_webhook_at": now_iso()}})
    return {"ok": True}
