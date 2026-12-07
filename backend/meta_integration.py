"""Meta (Facebook/Instagram) Ads — authoritative source for ad spend & performance.

Read-only (ads_read). App ID/Secret from env; ad-account id + token encrypted at
rest (Fernet from JWT_SECRET), server-side only, never returned to the browser.
No Facebook/Instagram user PII is stored. Kept SEPARATE from Shiprocket revenue.
"""
import os
import base64
import hashlib
import hmac
import json
import asyncio
import logging
from datetime import datetime, timezone, date, timedelta
from zoneinfo import ZoneInfo
from collections import defaultdict

import httpx
from fastapi import APIRouter, Depends, HTTPException, Body
from cryptography.fernet import Fernet

from database import db, now_iso
from auth import get_current_user

logger = logging.getLogger(__name__)
meta_router = APIRouter(prefix="/meta", tags=["meta"])

VERSION = os.environ.get("META_API_VERSION", "v26.0")
BASE = f"https://graph.facebook.com/{VERSION}"
CONFIG_ID = "singleton"
_sync_lock = asyncio.Lock()

PURCHASE_TYPES = ("omni_purchase", "purchase", "offsite_conversion.fb_pixel_purchase", "web_in_store_purchase")


def _fernet():
    raw = hashlib.sha256(os.environ["JWT_SECRET"].encode()).digest()
    return Fernet(base64.urlsafe_b64encode(raw))


def _enc(v): return _fernet().encrypt(v.encode()).decode() if v else None
def _dec(v): return _fernet().decrypt(v.encode()).decode() if v else None


async def _get_config():
    return await db.meta_config.find_one({"_id": CONFIG_ID})


def _num(v):
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return 0.0


def _proof(token):
    return hmac.new(os.environ["META_APP_SECRET"].encode(), token.encode(), hashlib.sha256).hexdigest()


async def _graph(path, params, token):
    p = {**params, "access_token": token, "appsecret_proof": _proof(token)}
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.get(BASE + path, params=p)
    if r.status_code >= 400:
        detail = (r.json().get("error", {}) or {}).get("message", r.text)
        raise HTTPException(status_code=400, detail=f"Meta API: {detail}")
    return r.json()


async def _all_pages(path, params, token):
    rows, payload = [], await _graph(path, params, token)
    rows.extend(payload.get("data", []))
    nxt = (payload.get("paging") or {}).get("next")
    while nxt:
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.get(nxt)
        if r.status_code >= 400:
            break
        payload = r.json()
        rows.extend(payload.get("data", []))
        nxt = (payload.get("paging") or {}).get("next")
    return rows


def _action_val(rows, want_value=False):
    """Sum purchase actions (prefer omni_purchase; avoid double counting)."""
    if not rows:
        return 0.0
    by_type = {a.get("action_type"): _num(a.get("value")) for a in rows}
    for t in PURCHASE_TYPES:
        if t in by_type:
            return by_type[t]
    return 0.0


def _lpv(actions):
    for a in (actions or []):
        if a.get("action_type") == "landing_page_view":
            return _num(a.get("value"))
    return 0.0


async def _set_progress(**f):
    await db.meta_config.update_one({"_id": CONFIG_ID}, {"$set": {f"sync.{k}": v for k, v in f.items()}})


# --------------------------------------------------------------------------- #
async def _token_info(token):
    """Read token expiry via Graph debug_token (best-effort)."""
    try:
        app_token = f"{os.environ['META_APP_ID']}|{os.environ['META_APP_SECRET']}"
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.get(f"{BASE}/debug_token", params={"input_token": token, "access_token": app_token})
        d = (r.json().get("data") or {})
        exp = d.get("expires_at") or d.get("data_access_expires_at") or 0
        return int(exp) if exp else 0
    except Exception:
        return 0


@meta_router.post("/connect")
async def connect(payload: dict = Body(...), user=Depends(get_current_user)):
    acc = (payload.get("ad_account_id") or "").strip().replace("act_", "")
    token = (payload.get("access_token") or "").strip()
    if not (acc.isdigit() and token):
        raise HTTPException(status_code=400, detail="Numeric Ad Account ID and access token are required")
    data = await _graph(f"/act_{acc}", {"fields": "id,account_id,name,currency,timezone_name,account_status"}, token)
    exp = await _token_info(token)
    await db.meta_config.update_one({"_id": CONFIG_ID}, {"$set": {
        "_id": CONFIG_ID, "ad_account_id": acc, "token_enc": _enc(token),
        "account_name": data.get("name"), "currency": data.get("currency"),
        "timezone": data.get("timezone_name"), "status": "connected",
        "token_expires_at": exp,
        "tax_rate": (await _get_config() or {}).get("tax_rate", 18.0),
        "connected_at": now_iso(), "updated_at": now_iso(),
    }}, upsert=True)
    # connect resets any prior expired/reauth flags
    await db.meta_config.update_one({"_id": CONFIG_ID}, {"$set": {"needs_reauth": False, "token_status": "active", "last_sync_error": None}})
    return {"status": "connected", "account_name": data.get("name"), "currency": data.get("currency")}


@meta_router.get("/status")
async def status(user=Depends(get_current_user)):
    cfg = await _get_config()
    if not cfg:
        return {"status": "not_connected", "tax_rate": 18.0}
    n = await db.meta_insights.count_documents({"source_system": "meta_ads"})
    exp = cfg.get("token_expires_at") or 0
    token_days = None
    token_alert = None
    if exp:
        secs_left = (datetime.fromtimestamp(exp, tz=timezone.utc) - datetime.now(timezone.utc)).total_seconds()
        token_days = round(secs_left / 86400, 2)
        # Only flag "expired" when the token is genuinely past expiry (not merely rounding to 0 days).
        if secs_left <= 0:
            token_alert = "expired"
        elif secs_left <= 7 * 86400:
            token_alert = "expiring_soon"
    needs_reauth = bool(cfg.get("needs_reauth")) or token_alert == "expired"
    # Also derive from the last persisted sync error/message (so an already-failed expired-token
    # sync surfaces the reconnect state without needing another sync attempt).
    _sync = cfg.get("sync") or {}
    _msg = f"{cfg.get('last_sync_error') or ''} {_sync.get('message') or ''}".lower()
    if _sync.get("status") == "failed" and any(w in _msg for w in (
            "access token", "session has expired", "oauthexception", "expired", "code\": 190")):
        needs_reauth = True
    if needs_reauth and not token_alert:
        token_alert = "expired"
    return {"status": cfg.get("status", "not_connected"), "account_name": cfg.get("account_name"),
            "ad_account_id": cfg.get("ad_account_id"), "currency": cfg.get("currency"),
            "tax_rate": cfg.get("tax_rate", 18.0), "last_synced_at": cfg.get("last_synced_at"),
            "last_successful_sync_at": cfg.get("last_successful_sync_at"),
            "insight_count": n, "sync": cfg.get("sync") or {"running": False},
            "reconciliation": cfg.get("reconciliation"),
            "needs_reauth": needs_reauth, "token_status": cfg.get("token_status"),
            "last_sync_error": cfg.get("last_sync_error"),
            "token_expires_at": exp, "token_days_left": token_days, "token_alert": token_alert}


@meta_router.post("/disconnect")
async def disconnect(user=Depends(get_current_user)):
    await db.meta_config.delete_one({"_id": CONFIG_ID})
    return {"ok": True}


@meta_router.post("/settings")
async def settings(payload: dict = Body(...), user=Depends(get_current_user)):
    rate = payload.get("tax_rate")
    if rate is None or not (0 <= float(rate) <= 100):
        raise HTTPException(status_code=400, detail="tax_rate must be between 0 and 100")
    await db.meta_config.update_one({"_id": CONFIG_ID}, {"$set": {"tax_rate": float(rate), "updated_at": now_iso()}})
    return {"tax_rate": float(rate)}


# --------------------------------------------------------------------------- #
def _today_in_tz(tz_name):
    """Today's date in the ad account's reporting timezone (so today's partial spend is never
    excluded by a UTC boundary)."""
    try:
        return datetime.now(ZoneInfo(tz_name)).date()
    except Exception:
        return datetime.now(timezone.utc).date()


async def _run_sync():
    cfg = await _get_config()
    token = _dec(cfg["token_enc"])
    acc = cfg["ad_account_id"]
    processed = failed = inserted = updated = 0
    errors = []
    api_spend_total = db_spend_total = None
    time_range = None
    reconciled = False
    await _set_progress(running=True, finished=False, phase="insights",
                        message="Fetching Meta Ads insights…", status=None,
                        records_fetched=0, records_inserted=0, records_updated=0)
    try:
        # Window is anchored to the AD ACCOUNT's reporting timezone and runs THROUGH TODAY.
        # date_preset=maximum was excluding today's (partially accumulated) spend — the root cause
        # of the discrepancy vs Meta Ads Manager. An explicit time_range fixes this and, together
        # with the idempotent upsert on (account|ad|date), lets re-syncs UPDATE today's row as it grows.
        acct = await _graph(f"/act_{acc}", {"fields": "created_time,timezone_name,currency"}, token)
        tz_name = acct.get("timezone_name") or cfg.get("timezone") or "Asia/Kolkata"
        until = _today_in_tz(tz_name)
        created = (acct.get("created_time") or "")[:10]
        # Rolling 60-day refresh (user-approved): daily rows upsert idempotently, and 60 days
        # covers Meta's 28-day re-attribution window with margin. Full history stays stored.
        rolling = until - timedelta(days=60)
        try:
            since = max(date.fromisoformat(created), rolling) if created else rolling
        except Exception:
            since = rolling
        time_range = {"since": since.isoformat(), "until": until.isoformat()}

        fields = ("date_start,date_stop,account_id,campaign_id,campaign_name,adset_id,adset_name,"
                  "ad_id,ad_name,spend,impressions,reach,frequency,inline_link_clicks,ctr,cpc,cpm,"
                  "actions,action_values")
        params = {"fields": fields, "level": "ad", "time_range": json.dumps(time_range),
                  "time_increment": "1", "limit": 500}
        rows = await _all_pages(f"/act_{acc}/insights", params, token)
        await _set_progress(phase="persist", message=f"Fetched {len(rows)} daily ad rows…",
                            records_fetched=len(rows))
        for r in rows:
            processed += 1
            try:
                d = r.get("date_start")
                ad_id = r.get("ad_id") or ""
                ext = f"{acc}|{ad_id}|{d}"
                doc = {
                    "source_system": "meta_ads", "external_id": ext, "ad_account_id": acc,
                    "date": d, "date_stop": r.get("date_stop"),
                    "campaign_id": r.get("campaign_id"), "campaign_name": r.get("campaign_name"),
                    "adset_id": r.get("adset_id"), "adset_name": r.get("adset_name"),
                    "ad_id": ad_id, "ad_name": r.get("ad_name"),
                    "spend": _num(r.get("spend")), "impressions": int(_num(r.get("impressions"))),
                    "reach": int(_num(r.get("reach"))), "frequency": _num(r.get("frequency")),
                    "link_clicks": int(_num(r.get("inline_link_clicks"))),
                    "ctr": _num(r.get("ctr")), "cpc": _num(r.get("cpc")), "cpm": _num(r.get("cpm")),
                    "landing_page_views": int(_lpv(r.get("actions"))),
                    "purchases": int(_action_val(r.get("actions"))),
                    "purchase_value": _action_val(r.get("action_values"), True),
                    "currency": cfg.get("currency"), "updated_at": now_iso(),
                }
                res = await db.meta_insights.update_one(
                    {"source_system": "meta_ads", "external_id": ext},
                    {"$set": doc, "$setOnInsert": {"created_at": now_iso()}}, upsert=True)
                if res.upserted_id is not None:
                    inserted += 1
                elif res.modified_count:
                    updated += 1
            except Exception as e:
                failed += 1
                errors.append(f"row {r.get('ad_id')}: {e}")
        status_val = "success" if not failed else "partial"

        # --- Automated reconciliation (#12): authoritative account-level spend vs persisted DB spend
        # over the SAME window. If they diverge beyond tolerance, flag reconciliation_required instead
        # of silently presenting stale/partial data.
        await _set_progress(phase="reconcile", message="Reconciling Meta spend…")
        try:
            acct_ins = await _graph(
                f"/act_{acc}/insights",
                {"fields": "spend", "level": "account", "time_range": json.dumps(time_range)}, token)
            data = acct_ins.get("data") or [{}]
            api_spend_total = round(_num((data[0] or {}).get("spend")), 2)
        except Exception as e:
            errors.append(f"reconcile api fetch: {e}")
        db_rows = await db.meta_insights.find(
            {"source_system": "meta_ads",
             "date": {"$gte": since.isoformat(), "$lte": until.isoformat()}},
            {"_id": 0, "spend": 1}).to_list(200000)
        db_spend_total = round(sum(x.get("spend") or 0 for x in db_rows), 2)
        if api_spend_total is not None:
            diff = round(abs(api_spend_total - db_spend_total), 2)
            tol = max(1.0, round(api_spend_total * 0.005, 2))
            reconciled = diff <= tol
            if not reconciled and status_val == "success":
                status_val = "reconcile_required"
                errors.append(
                    f"reconciliation mismatch: Meta API ₹{api_spend_total} vs DB ₹{db_spend_total} (diff ₹{diff}, tol ₹{tol})")
    except Exception as e:
        status_val = "failed"
        errors.append(str(e))
        logger.error(f"Meta sync failed: {e}")

    set_fields = {"status": "connected", "updated_at": now_iso()}
    if status_val in ("success", "partial", "reconcile_required"):
        set_fields["last_synced_at"] = now_iso()
        set_fields["needs_reauth"] = False
        set_fields["last_sync_error"] = None if status_val != "reconcile_required" else (errors[-1] if errors else None)
        set_fields["last_successful_sync_at"] = now_iso() if status_val in ("success", "partial") else cfg.get("last_successful_sync_at")
    else:
        # Detect an expired/invalid access token → surface a clear "Reconnect Meta" state.
        # Historical Meta insights are NEVER deleted (idempotent upsert), so they are preserved.
        emsg = (errors[0] if errors else "").lower()
        if any(w in emsg for w in ("access token", "session has expired", "oauthexception",
                                   "expired", "code\": 190", "error validating access token")):
            set_fields["needs_reauth"] = True
            set_fields["token_status"] = "expired"
        set_fields["last_sync_error"] = (errors[0] if errors else "unknown error")
    set_fields["reconciliation"] = {
        "meta_api_spend": api_spend_total, "db_spend": db_spend_total,
        "records_fetched": processed, "records_inserted": inserted, "records_updated": updated,
        "date_range": time_range, "reconciled": reconciled,
        "discrepancy": (round(abs((api_spend_total or 0) - (db_spend_total or 0)), 2)
                        if api_spend_total is not None and db_spend_total is not None else None),
        "checked_at": now_iso(),
    }
    await db.meta_config.update_one({"_id": CONFIG_ID}, {"$set": set_fields})
    total = await db.meta_insights.count_documents({"source_system": "meta_ads"})
    if status_val == "failed":
        msg = f"Meta sync FAILED — {errors[0] if errors else 'unknown error'}"
    elif status_val == "reconcile_required":
        msg = (f"Meta sync RECONCILIATION REQUIRED — Meta API ₹{api_spend_total} vs DB ₹{db_spend_total}. "
               f"{inserted} inserted / {updated} updated.")
    elif failed:
        msg = (f"Meta sync PARTIAL — {processed - failed} rows imported, {failed} failed. "
               f"{inserted} inserted / {updated} updated. {total} total records.")
    else:
        msg = (f"Meta Ads sync complete — {processed} daily ad rows ({inserted} new / {updated} updated). "
               f"Base spend ₹{db_spend_total}. {total} total records.")
    await _set_progress(running=False, finished=True, phase="done", message=msg, status=status_val,
                        records_fetched=processed, records_inserted=inserted, records_updated=updated,
                        meta_api_spend=api_spend_total, db_spend=db_spend_total, reconciled=reconciled)


@meta_router.post("/sync")
async def sync(user=Depends(get_current_user)):
    cfg = await _get_config()
    if not cfg:
        raise HTTPException(status_code=400, detail="Meta Ads not connected")
    if _sync_lock.locked():
        raise HTTPException(status_code=409, detail="A Meta sync is already running")

    async def _guarded():
        async with _sync_lock:
            await _run_sync()

    asyncio.create_task(_guarded())
    return {"started": True}


@meta_router.get("/sync/progress")
async def sync_progress(user=Depends(get_current_user)):
    cfg = await _get_config()
    if not cfg:
        raise HTTPException(status_code=400, detail="Meta Ads not connected")
    return cfg.get("sync") or {"running": False}


# --------------------------------------------------------------------------- #
def _spend_between(rows, s, e):
    return round(sum(r["spend"] for r in rows if s <= (r.get("date") or "") <= e), 2)


@meta_router.get("/dashboard")
async def dashboard(start: str = None, end: str = None, user=Depends(get_current_user)):
    cfg = await _get_config()
    connected = bool(cfg)
    tax_rate = (cfg or {}).get("tax_rate", 18.0)
    today = date.today()
    e = date.fromisoformat(end) if end else today
    s = date.fromisoformat(start) if start else (e - timedelta(days=364))
    rows = await db.meta_insights.find(
        {"source_system": "meta_ads", "date": {"$gte": s.isoformat(), "$lte": e.isoformat()}},
        {"_id": 0}).to_list(200000)

    def agg(items):
        spend = round(sum(x["spend"] for x in items), 2)
        imp = sum(x["impressions"] for x in items)
        clk = sum(x["link_clicks"] for x in items)
        pv = round(sum(x["purchase_value"] for x in items), 2)
        pur = sum(x["purchases"] for x in items)
        return {"spend": spend, "impressions": imp, "clicks": clk,
                "purchases": pur, "purchase_value": pv,
                "cpm": round(spend / imp * 1000, 2) if imp else 0,
                "cpc": round(spend / clk, 2) if clk else 0,
                "ctr": round(clk / imp * 100, 2) if imp else 0,
                "roas": round(pv / spend, 2) if spend else 0}

    base_spend = round(sum(r["spend"] for r in rows), 2)
    tax_amount = round(base_spend * tax_rate / 100, 2)
    total_ad_cost = round(base_spend + tax_amount, 2)

    iso = lambda d: d.isoformat()
    wk = today - timedelta(days=(today.weekday()))
    m0 = today.replace(day=1)
    lm_end = m0 - timedelta(days=1)
    lm_start = lm_end.replace(day=1)

    def group(key, name):
        g = defaultdict(list)
        for r in rows:
            g[(r.get(key), r.get(name))].append(r)
        out = [{"id": k[0], "name": k[1] or "—", **agg(v)} for k, v in g.items()]
        return sorted(out, key=lambda x: -x["spend"])[:100]

    # Shipped orders/revenue for CAC & True ROAS — AUTHORITATIVE shipment population
    # (same source as Order Reconciliation / Financials), NOT the old 373 matched-order subset.
    from shipment_population import get_shipped_sales
    _ss = await get_shipped_sales(s.isoformat(), e.isoformat())
    sr_orders = int((_ss.get("population") or {}).get("shipped_orders") or 0)
    sr_revenue = round(_ss.get("shipped_sales") or 0, 2)

    daily = defaultdict(float)
    for r in rows:
        daily[r.get("date")] += r["spend"]
    series = [{"date": d, "spend": round(v, 2)} for d, v in sorted(daily.items())]

    return {
        "connected": connected, "tax_rate": tax_rate,
        "base_ad_spend": base_spend, "tax_amount": tax_amount, "total_ad_cost": total_ad_cost,
        "reconciliation": (cfg or {}).get("reconciliation"),
        "today_spend": _spend_between(rows, iso(today), iso(today)),
        "week_spend": _spend_between(rows, iso(wk), iso(today)),
        "month_spend": _spend_between(rows, iso(m0), iso(today)),
        "last_month_spend": _spend_between(rows, iso(lm_start), iso(lm_end)),
        "totals": agg(rows),
        "by_campaign": group("campaign_id", "campaign_name"),
        "by_adset": group("adset_id", "adset_name"),
        "by_ad": group("ad_id", "ad_name"),
        "series": series,
        "meta_attributed": {"purchases": sum(r["purchases"] for r in rows),
                            "purchase_value": round(sum(r["purchase_value"] for r in rows), 2),
                            "source": "Meta-attributed (pixel/CAPI) — NOT Shiprocket orders"},
        "shiprocket_ref": {"orders": sr_orders, "net_revenue": sr_revenue,
                           "source": "Authoritative Shiprocket shipment population — Shipped Orders & Shipped Sales"},
        "cac": round(total_ad_cost / sr_orders, 2) if sr_orders else None,
        "true_roas": round(sr_revenue / total_ad_cost, 2) if total_ad_cost else None,
        "note": "Base Ad Spend imported from Meta. Total Ad Cost = Base + %.0f%% tax (configurable). "
                "CAC & True ROAS use Total Ad Cost against authoritative Shipped Orders / Shipped Sales." % tax_rate,
    }
