"""Razorpay — authoritative source for PREPAID payment + settlement verification.

READ-ONLY. Never creates payments/orders. Razorpay is NOT a sales source — Shopify
remains revenue. Razorpay verifies the PAYMENT side of prepaid orders and provides the
actual SETTLEMENT (cash-toward-bank) timing + fees/GST via settlements/recon/combined.

Secrets come ONLY from env (RAZORPAY_KEY_ID/SECRET/WEBHOOK_SECRET) — never returned,
never logged, never stored in the DB. No customer PII (email/contact) is persisted.

"Razorpay Settled" ≠ "Bank Received" — settlement is Razorpay→merchant-bank; we never
claim the money is visible in the bank without an independent/manual confirmation.
"""
import os
import hmac
import time
import asyncio
import hashlib
import logging
from datetime import datetime, timezone, date

import httpx
from fastapi import APIRouter, Depends, Request, HTTPException

from database import db, now_iso
from auth import get_current_user

logger = logging.getLogger(__name__)
razorpay_router = APIRouter(prefix="/razorpay", tags=["razorpay"])
BASE = "https://api.razorpay.com/v1"
CONFIG_ID = "singleton"
_sync_lock = asyncio.Lock()
HIST_START_EPOCH = 1704067200  # 2024-01-01 — aligns with the app's data window


def _keys():
    return os.environ.get("RAZORPAY_KEY_ID"), os.environ.get("RAZORPAY_KEY_SECRET")


def _rupees(paise):
    try:
        return round(float(paise) / 100.0, 2)
    except (TypeError, ValueError):
        return 0.0


def _iso(epoch):
    try:
        return datetime.fromtimestamp(int(epoch), tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        return None


def _day(epoch):
    i = _iso(epoch)
    return i[:10] if i else None


def _norm_receipt(v):
    """Shopify order number as used across the app (channel_order_id). Strip a leading '#'."""
    if v in (None, ""):
        return None
    return str(v).strip().lstrip("#") or None


async def _get_config():
    return await db.razorpay_config.find_one({"_id": CONFIG_ID})


async def _rz(method: str, path: str, params: dict = None):
    kid, ks = _keys()
    if not (kid and ks):
        raise HTTPException(status_code=400, detail="Razorpay keys not configured on the server.")
    for attempt in range(4):
        try:
            async with httpx.AsyncClient(timeout=60) as c:
                r = await c.request(method, f"{BASE}{path}", auth=(kid, ks), params=params or {})
        except httpx.RequestError as e:
            if attempt == 3:
                raise HTTPException(status_code=502, detail=f"Razorpay request failed: {e}")
            await asyncio.sleep(1.5 * (2 ** attempt))
            continue
        if r.status_code == 429 or r.status_code >= 500:
            if attempt == 3:
                r.raise_for_status()
            await asyncio.sleep(1.5 * (2 ** attempt))  # exponential backoff
            continue
        if r.status_code in (401, 403):
            raise HTTPException(status_code=400, detail="Razorpay auth failed — check RAZORPAY_KEY_ID/SECRET.")
        r.raise_for_status()
        return r.json()
    raise HTTPException(status_code=502, detail="Razorpay request failed after retries")


async def _paginate(path: str, base_params: dict, cap_pages: int = 500):
    """Razorpay list pagination via count/skip (count max 100)."""
    skip = 0
    rows = []
    for _ in range(cap_pages):
        data = await _rz("GET", path, {**base_params, "count": 100, "skip": skip})
        items = data.get("items") or []
        rows.extend(items)
        if len(items) < 100:
            break
        skip += 100
    return rows


# --------------------------------------------------------------------------- #
# mappers (NO PII)
# --------------------------------------------------------------------------- #
def _map_payment(p: dict) -> dict:
    notes = p.get("notes") or {}
    domain = notes.get("domain") if isinstance(notes, dict) else None
    return {
        "_id": p.get("id"), "razorpay_payment_id": p.get("id"),
        "status": p.get("status"), "captured": bool(p.get("captured")),
        "amount": _rupees(p.get("amount")), "amount_refunded": _rupees(p.get("amount_refunded")),
        "currency": p.get("currency"), "method": p.get("method"),
        "razorpay_order_id": p.get("order_id"), "invoice_id": p.get("invoice_id"),
        "fee": _rupees(p.get("fee")), "tax": _rupees(p.get("tax")),
        "refund_status": p.get("refund_status"),
        "created_at": _iso(p.get("created_at")), "created_date": _day(p.get("created_at")),
        "shopify_domain": domain, "error_reason": p.get("error_reason"),
        "source": "razorpay", "source_reference": p.get("id"),
        "updated_at": now_iso(),
    }


def _map_settlement(s: dict) -> dict:
    return {
        "_id": s.get("id"), "razorpay_settlement_id": s.get("id"),
        "status": s.get("status"), "amount": _rupees(s.get("amount")),
        "fees": _rupees(s.get("fees")), "tax": _rupees(s.get("tax")),
        "utr": s.get("utr"), "currency": s.get("currency"),
        "created_at": _iso(s.get("created_at")), "created_date": _day(s.get("created_at")),
        "source": "razorpay", "source_reference": s.get("id"), "updated_at": now_iso(),
    }


def _map_refund(r: dict) -> dict:
    return {
        "_id": r.get("id"), "razorpay_refund_id": r.get("id"),
        "payment_id": r.get("payment_id"), "amount": _rupees(r.get("amount")),
        "status": r.get("status"), "currency": r.get("currency"),
        "created_at": _iso(r.get("created_at")), "created_date": _day(r.get("created_at")),
        "source": "razorpay", "source_reference": r.get("id"), "updated_at": now_iso(),
    }


def _map_recon(c: dict) -> dict:
    """settlements/recon/combined row — authoritative per-txn fee/tax/net + settlement link."""
    pid = c.get("payment_id") or c.get("entity_id")
    return {
        "_id": f"{pid}|{c.get('settlement_id') or 'pending'}",
        "payment_id": pid, "type": c.get("type"),
        "razorpay_order_id": c.get("order_id"),
        "shopify_order_number": _norm_receipt(c.get("order_receipt")),
        "amount": _rupees(c.get("amount")), "fee": _rupees(c.get("fee")), "tax": _rupees(c.get("tax")),
        "net_credit": _rupees(c.get("credit")), "debit": _rupees(c.get("debit")),
        "method": c.get("method"),
        "settlement_id": c.get("settlement_id"), "settlement_utr": c.get("settlement_utr"),
        "settled": bool(c.get("settled")), "settled_at": _iso(c.get("settled_at")),
        "settled_date": _day(c.get("settled_at")),
        "posted_at": _iso(c.get("posted_at")),
        "source": "razorpay_recon", "source_reference": c.get("settlement_id"), "updated_at": now_iso(),
    }


async def _upsert_many(coll: str, docs: list):
    if not docs:
        return 0
    from pymongo import UpdateOne
    ops = [UpdateOne({"_id": d["_id"]}, {"$set": d, "$setOnInsert": {"created_at_db": now_iso()}}, upsert=True)
           for d in docs if d.get("_id")]
    if not ops:
        return 0
    res = await db[coll].bulk_write(ops)
    return (res.upserted_count or 0) + (res.modified_count or 0)


# --------------------------------------------------------------------------- #
# sync
# --------------------------------------------------------------------------- #
async def _set_progress(**f):
    await db.razorpay_config.update_one({"_id": CONFIG_ID}, {"$set": {f"sync.{k}": v for k, v in f.items()}}, upsert=True)


async def run_sync(incremental: bool = True):
    cfg = await _get_config() or {}
    now_epoch = int(time.time())
    frm = HIST_START_EPOCH
    if incremental and cfg.get("last_synced_epoch"):
        frm = max(HIST_START_EPOCH, int(cfg["last_synced_epoch"]) - 86400)  # 1-day overlap
    stats = {"payments": 0, "settlements": 0, "refunds": 0, "recon": 0}
    errors = []
    await _set_progress(running=True, finished=False, phase="payments", message="Fetching Razorpay payments…", status=None)
    try:
        pays = await _paginate("/payments", {"from": frm, "to": now_epoch})
        stats["payments"] = await _upsert_many("razorpay_payments", [_map_payment(p) for p in pays])

        await _set_progress(phase="settlements", message="Fetching settlements…")
        setls = await _paginate("/settlements", {"from": frm, "to": now_epoch})
        stats["settlements"] = await _upsert_many("razorpay_settlements", [_map_settlement(s) for s in setls])

        await _set_progress(phase="refunds", message="Fetching refunds…")
        refs = await _paginate("/refunds", {"from": frm, "to": now_epoch})
        stats["refunds"] = await _upsert_many("razorpay_refunds", [_map_refund(r) for r in refs])

        # recon/combined — iterate month by month (authoritative fee/tax/net + Shopify receipt)
        await _set_progress(phase="recon", message="Fetching settlement reconciliation…")
        start_d = datetime.fromtimestamp(frm, tz=timezone.utc).date().replace(day=1)
        cur = date.today().replace(day=1)
        recon_docs = []
        m = start_d
        while m <= cur:
            try:
                rows = await _paginate("/settlements/recon/combined", {"year": m.year, "month": m.month})
                recon_docs.extend([_map_recon(c) for c in rows])
            except Exception as e:
                errors.append(f"recon {m.year}-{m.month}: {str(e)[:80]}")
            m = (m.replace(year=m.year + 1, month=1) if m.month == 12 else m.replace(month=m.month + 1))
        stats["recon"] = await _upsert_many("razorpay_recon", recon_docs)

        # enrich payments with fee/tax/net/settlement + Shopify order number from recon
        for rc in recon_docs:
            if rc.get("payment_id"):
                await db.razorpay_payments.update_one({"_id": rc["payment_id"]}, {"$set": {
                    "fee": rc["fee"], "tax": rc["tax"], "net_credit": rc["net_credit"],
                    "shopify_order_number": rc["shopify_order_number"],
                    "settlement_id": rc["settlement_id"], "settlement_utr": rc["settlement_utr"],
                    "settled": rc["settled"], "settled_date": rc["settled_date"]}})
        status_val = "success" if not errors else "partial"
    except HTTPException as e:
        status_val = "failed"; errors.append(str(e.detail))
    except Exception as e:
        status_val = "failed"; errors.append(str(e)); logger.error("Razorpay sync failed: %s", e)

    set_fields = {"status": "connected", "updated_at": now_iso()}
    if status_val in ("success", "partial"):
        set_fields["last_synced_at"] = now_iso()
        set_fields["last_synced_epoch"] = now_epoch
    await db.razorpay_config.update_one({"_id": CONFIG_ID}, {"$set": set_fields}, upsert=True)
    msg = (f"Razorpay sync {status_val} — {stats['payments']} payments, {stats['settlements']} settlements, "
           f"{stats['refunds']} refunds, {stats['recon']} recon rows.")
    await _set_progress(running=False, finished=True, phase="done", message=msg, status=status_val, stats=stats,
                        errors=errors[:10])
    return {"status": status_val, "stats": stats, "errors": errors[:10]}


# --------------------------------------------------------------------------- #
# aggregates consumed by the Money & Cash engine
# --------------------------------------------------------------------------- #
async def get_prepaid_map():
    """Map {shopify_order_number -> payment money state} for matched prepaid Razorpay payments.
    States: RAZORPAY_SETTLED | RAZORPAY_SETTLEMENT_PENDING | RAZORPAY_CAPTURED."""
    out = {}
    rows = await db.razorpay_payments.find(
        {"status": "captured", "shopify_order_number": {"$nin": [None, ""]}},
        {"_id": 0}).to_list(200000)
    for p in rows:
        key = p.get("shopify_order_number")
        if p.get("settled"):
            state = "RAZORPAY_SETTLED"
        elif p.get("settlement_id"):
            state = "RAZORPAY_SETTLEMENT_PENDING"
        else:
            state = "RAZORPAY_CAPTURED"
        out[key] = {"state": state, "amount": p.get("amount"), "net_credit": p.get("net_credit"),
                    "fee": p.get("fee"), "tax": p.get("tax"), "settled": bool(p.get("settled")),
                    "settlement_utr": p.get("settlement_utr"), "payment_id": p.get("razorpay_payment_id")}
    return out


async def get_prepaid_summary(start_iso: str, end_iso: str):
    """Prepaid payment/settlement aggregates for the period (by payment created date)."""
    cfg = await _get_config()
    connected = bool(cfg and cfg.get("status") == "connected")
    q = {"status": "captured", "created_date": {"$gte": start_iso, "$lte": end_iso}}
    pays = await db.razorpay_payments.find(q, {"_id": 0}).to_list(200000)
    captured = round(sum(p.get("amount") or 0 for p in pays), 2)
    settled = round(sum((p.get("amount") or 0) for p in pays if p.get("settled")), 2)
    pending = round(sum((p.get("amount") or 0) for p in pays if not p.get("settled")), 2)
    fees = round(sum(p.get("fee") or 0 for p in pays), 2)
    tax = round(sum(p.get("tax") or 0 for p in pays), 2)
    net_settled = round(sum((p.get("net_credit") or 0) for p in pays if p.get("settled")), 2)
    matched = sum(1 for p in pays if p.get("shopify_order_number"))
    unmatched = len(pays) - matched
    # refunds in period
    refs = await db.razorpay_refunds.find(
        {"created_date": {"$gte": start_iso, "$lte": end_iso}}, {"_id": 0}).to_list(200000)
    refunds_total = round(sum(r.get("amount") or 0 for r in refs), 2)
    # actual settlements (cash toward bank) in period
    setls = await db.razorpay_settlements.find(
        {"created_date": {"$gte": start_iso, "$lte": end_iso}}, {"_id": 0}).to_list(200000)
    settlements_amount = round(sum(s.get("amount") or 0 for s in setls), 2)
    return {
        "connected": connected,
        "captured_total": captured, "settlement_pending_total": pending, "settled_total": settled,
        "net_settled_total": net_settled, "razorpay_fees": fees, "razorpay_fee_tax": tax,
        "refunds_total": refunds_total, "settlements_count": len(setls),
        "settlements_amount": settlements_amount,
        "payments_count": len(pays), "matched_payments": matched, "unmatched_payments": unmatched,
        "reconciliation": {
            "expected_settlement": round(captured - refunds_total - fees, 2),
            "actual_settled_net": net_settled,
            "note": "Expected = captured − refunds − Razorpay fees (Razorpay 'fee' already INCLUDES its GST 'tax'; not deducted twice). Compared to Razorpay net credit.",
        },
    }


# --------------------------------------------------------------------------- #
# endpoints
# --------------------------------------------------------------------------- #
def _range(start, end):
    return (start or "2024-01-01"), (end or date.today().isoformat())


@razorpay_router.post("/connect")
async def connect(user=Depends(get_current_user)):
    """Validate the server-side keys (read-only ping) and mark connected. No secrets echoed."""
    kid, ks = _keys()
    if not (kid and ks):
        raise HTTPException(status_code=400, detail="RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET not set on the server.")
    await _rz("GET", "/payments", {"count": 1})  # 401/403 → clear error
    mode = "live" if kid.startswith("rzp_live_") else "test"
    await db.razorpay_config.update_one({"_id": CONFIG_ID}, {"$set": {
        "_id": CONFIG_ID, "status": "connected", "mode": mode,
        "key_id_masked": kid[:12] + "…", "connected_at": now_iso(), "updated_at": now_iso()}}, upsert=True)
    return {"status": "connected", "mode": mode}


@razorpay_router.get("/status")
async def status(user=Depends(get_current_user)):
    cfg = await _get_config()
    kid, ks = _keys()
    keys_present = bool(kid and ks)
    if not cfg:
        return {"status": "not_connected", "keys_present": keys_present,
                "webhook_secret_set": bool(os.environ.get("RAZORPAY_WEBHOOK_SECRET"))}
    counts = {c: await db[f"razorpay_{c}"].count_documents({}) for c in ("payments", "settlements", "refunds", "recon")}
    return {"status": cfg.get("status", "not_connected"), "mode": cfg.get("mode"),
            "key_id_masked": cfg.get("key_id_masked"), "keys_present": keys_present,
            "webhook_secret_set": bool(os.environ.get("RAZORPAY_WEBHOOK_SECRET")),
            "last_synced_at": cfg.get("last_synced_at"), "sync": cfg.get("sync") or {"running": False},
            "counts": counts}


@razorpay_router.post("/sync")
async def sync(incremental: bool = True, user=Depends(get_current_user)):
    kid, ks = _keys()
    if not (kid and ks):
        raise HTTPException(status_code=400, detail="Razorpay keys not configured.")
    if _sync_lock.locked():
        raise HTTPException(status_code=409, detail="A Razorpay sync is already running")

    async def _guarded():
        async with _sync_lock:
            await run_sync(incremental=incremental)

    asyncio.create_task(_guarded())
    return {"started": True, "mode": "incremental" if incremental else "full"}


@razorpay_router.get("/sync/progress")
async def sync_progress(user=Depends(get_current_user)):
    cfg = await _get_config()
    return (cfg or {}).get("sync") or {"running": False}


@razorpay_router.get("/summary")
async def summary(start: str = None, end: str = None, user=Depends(get_current_user)):
    st, e = _range(start, end)
    return await get_prepaid_summary(st, e)


@razorpay_router.get("/payments")
async def list_payments(status: str = None, settled: str = None, start: str = None, end: str = None,
                        user=Depends(get_current_user)):
    st, e = _range(start, end)
    q = {"created_date": {"$gte": st, "$lte": e}}
    if status:
        q["status"] = status
    if settled in ("true", "false"):
        q["settled"] = (settled == "true")
    rows = await db.razorpay_payments.find(q, {"_id": 0}).sort("created_at", -1).to_list(5000)
    return {"count": len(rows), "payments": rows}


@razorpay_router.post("/disconnect")
async def disconnect(user=Depends(get_current_user)):
    await db.razorpay_config.update_one({"_id": CONFIG_ID}, {"$set": {"status": "disconnected", "updated_at": now_iso()}}, upsert=True)
    return {"ok": True}


# --------------------------------------------------------------------------- #
# webhook (public) — HMAC-SHA256 validated; idempotent on Razorpay event id
# --------------------------------------------------------------------------- #
@razorpay_router.post("/webhook")
async def webhook(request: Request):
    secret = os.environ.get("RAZORPAY_WEBHOOK_SECRET")
    if not secret:
        raise HTTPException(status_code=503, detail="Razorpay webhook secret not configured")
    raw = await request.body()
    provided = request.headers.get("X-Razorpay-Signature", "")
    expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Invalid Razorpay webhook signature")
    body = await request.json()
    event = body.get("event")
    evt_id = request.headers.get("X-Razorpay-Event-Id") or hashlib.sha1(raw).hexdigest()
    # idempotent: ignore a replayed event id
    if await db.razorpay_webhook_events.find_one({"_id": evt_id}):
        return {"status": "duplicate_ignored"}
    await db.razorpay_webhook_events.insert_one({"_id": evt_id, "event": event, "received_at": now_iso()})
    payload = body.get("payload") or {}
    try:
        if event and event.startswith("payment."):
            p = ((payload.get("payment") or {}).get("entity")) or {}
            if p.get("id"):
                await db.razorpay_payments.update_one({"_id": p["id"]}, {"$set": _map_payment(p)}, upsert=True)
        elif event and event.startswith("refund."):
            r = ((payload.get("refund") or {}).get("entity")) or {}
            if r.get("id"):
                await db.razorpay_refunds.update_one({"_id": r["id"]}, {"$set": _map_refund(r)}, upsert=True)
        elif event and event.startswith("settlement."):
            s = ((payload.get("settlement") or {}).get("entity")) or {}
            if s.get("id"):
                await db.razorpay_settlements.update_one({"_id": s["id"]}, {"$set": _map_settlement(s)}, upsert=True)
    except Exception as e:
        logger.warning("razorpay webhook apply failed: %s", e)
    return {"status": "ok"}
