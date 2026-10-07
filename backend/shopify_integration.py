"""Shopify integration — Net Sales ONLY.

Shopify is the AUTHORITATIVE source for a single figure: NET SALES.
It is deliberately NOT used for orders, products, COGS, shipping, payments,
refunds or expenses — those stay with Shiprocket / Meta / internal inputs.

Net Sales is computed with Shopify's own definition:
    Net Sales = Gross Sales − Discounts − Returns   (excludes tax & shipping)
Per the Orders API, `current_subtotal_price` already equals
(line-item price × qty) − discounts − returns, excluding tax and shipping,
so Net Sales for a period = Σ current_subtotal_price over the store's orders
CREATED within that period (Shopify's own date basis, shop timezone).

Auth: a merchant custom-app Admin API access token (shpat_…) with read_orders.
Token + domain are Fernet-encrypted (key derived from JWT_SECRET), server-side
only, never returned to the browser. No customer PII is ever fetched or stored
(we request only financial + status fields).
"""
import os
import re
import base64
import hashlib
import asyncio
import logging
from datetime import datetime, date, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Depends, HTTPException, Body
from cryptography.fernet import Fernet

from database import db, now_iso
from auth import get_current_user

logger = logging.getLogger(__name__)
shopify_router = APIRouter(prefix="/shopify", tags=["shopify"])

API_VERSION = "2026-01"
CONFIG_ID = "singleton"
CACHE_TTL_SECONDS = 900  # 15 min — avoids re-hitting Shopify on every dashboard re-render


def _fernet():
    raw = hashlib.sha256(os.environ["JWT_SECRET"].encode()).digest()
    return Fernet(base64.urlsafe_b64encode(raw))


def _enc(v): return _fernet().encrypt(v.encode()).decode() if v else None
def _dec(v): return _fernet().decrypt(v.encode()).decode() if v else None


def _norm_domain(d: str) -> str:
    d = (d or "").strip().lower()
    d = re.sub(r"^https?://", "", d).strip("/")
    if d and "." not in d:
        d = f"{d}.myshopify.com"
    return d


async def _get_config():
    return await db.shopify_config.find_one({"_id": CONFIG_ID})


class ShopifyScopeError(Exception):
    """Raised when the token lacks read_orders / protected-customer-data access."""


async def _mint_token(domain: str, client_id: str, client_secret: str):
    """client_credentials grant for a merchant custom app → short-lived shpat_ token."""
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"https://{domain}/admin/oauth/access_token",
                         json={"client_id": client_id, "client_secret": client_secret,
                               "grant_type": "client_credentials"})
    if r.status_code != 200:
        raise HTTPException(status_code=400, detail="Shopify token exchange failed — check the Client ID and Secret.")
    d = r.json()
    tok = d.get("access_token")
    if not tok:
        raise HTTPException(status_code=400, detail="Shopify returned no access token.")
    return tok, d.get("scope", "") or "", int(d.get("expires_in") or 0)


async def _get_valid_token(cfg: dict, force: bool = False) -> str:
    """Return a live token; for client_credentials mode re-mint before expiry."""
    if cfg.get("auth_mode") == "token":
        return _dec(cfg["token_enc"])
    exp = cfg.get("token_expires_at")
    if not force and cfg.get("token_enc") and exp:
        try:
            if datetime.fromisoformat(exp) > datetime.now(timezone.utc) + timedelta(minutes=5):
                return _dec(cfg["token_enc"])
        except Exception:
            pass
    domain = _dec(cfg["domain_enc"])
    token, scope, expires_in = await _mint_token(domain, _dec(cfg["client_id_enc"]), _dec(cfg["client_secret_enc"]))
    await db.shopify_config.update_one({"_id": CONFIG_ID}, {"$set": {
        "token_enc": _enc(token),
        "token_expires_at": (datetime.now(timezone.utc) + timedelta(seconds=max(expires_in - 60, 60))).isoformat(),
        "granted_scopes": scope,
        "orders_access": ("read_orders" in scope),
        "scope_error": None if "read_orders" in scope else "read_orders scope not granted for this app.",
        "updated_at": now_iso(),
    }})
    return token


async def _sf_get(cfg: dict, path: str, params: dict = None):
    for attempt in range(2):
        token = await _get_valid_token(cfg, force=(attempt == 1))
        domain = _dec(cfg["domain_enc"])
        url = f"https://{domain}/admin/api/{API_VERSION}/{path}"
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.get(url, params=params or {}, headers={"X-Shopify-Access-Token": token})
        if r.status_code == 401 and attempt == 0:
            cfg = await _get_config()
            continue
        if r.status_code == 401:
            raise HTTPException(status_code=400, detail="Shopify token invalid or revoked — reconnect.")
        if r.status_code == 403:
            raise ShopifyScopeError("read_orders not granted / Protected Customer Data not approved for this custom app.")
        if r.status_code == 429:
            await asyncio.sleep(2)
            if attempt == 0:
                continue
        r.raise_for_status()
        return r
    raise HTTPException(status_code=502, detail="Shopify request failed after re-auth")


# --------------------------------------------------------------------------- #
# connect / status / disconnect
# --------------------------------------------------------------------------- #
@shopify_router.post("/connect")
async def connect(payload: dict = Body(...), user=Depends(get_current_user)):
    domain = _norm_domain(payload.get("store_domain") or payload.get("domain"))
    access_token = (payload.get("access_token") or payload.get("token") or "").strip()
    client_id = (payload.get("client_id") or "").strip()
    client_secret = (payload.get("client_secret") or "").strip()
    if not domain:
        raise HTTPException(status_code=400, detail="Store domain is required.")

    granted_scopes = None
    token_expires_at = None
    if client_id and client_secret:
        auth_mode = "client_credentials"
        token, granted_scopes, expires_in = await _mint_token(domain, client_id, client_secret)
        token_expires_at = (datetime.now(timezone.utc) + timedelta(seconds=max(expires_in - 60, 60))).isoformat()
    elif access_token:
        auth_mode = "token"
        token = access_token
    else:
        raise HTTPException(status_code=400, detail="Provide either Client ID + Secret, or an Admin API access token.")

    # validate → /shop.json
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"https://{domain}/admin/api/{API_VERSION}/shop.json",
                        headers={"X-Shopify-Access-Token": token})
    if r.status_code in (401, 403):
        raise HTTPException(status_code=400, detail="Could not authenticate — check the store domain and credentials.")
    if r.status_code == 404:
        raise HTTPException(status_code=400, detail="Store not found — check the .myshopify.com domain.")
    r.raise_for_status()
    shop = r.json().get("shop", {})
    iana = shop.get("iana_timezone") or "UTC"

    # orders access
    if granted_scopes is not None:
        orders_ok = "read_orders" in granted_scopes
        scope_error = None if orders_ok else "read_orders scope not granted — enable it in the app's Admin API scopes."
    else:
        async with httpx.AsyncClient(timeout=30) as c2:
            rc = await c2.get(f"https://{domain}/admin/api/{API_VERSION}/orders/count.json",
                              params={"status": "any"}, headers={"X-Shopify-Access-Token": token})
        orders_ok = rc.status_code != 403
        scope_error = None if orders_ok else "read_orders scope not granted — enable it, reinstall, then reconnect."

    doc = {
        "_id": CONFIG_ID,
        "domain_enc": _enc(domain),
        "auth_mode": auth_mode,
        "token_enc": _enc(token),
        "token_expires_at": token_expires_at,
        "granted_scopes": granted_scopes,
        "shop_name": shop.get("name"),
        "currency": shop.get("currency"),
        "iana_timezone": iana,
        "orders_access": orders_ok,
        "scope_error": scope_error,
        "status": "connected",
        "connected_at": now_iso(),
        "updated_at": now_iso(),
    }
    if auth_mode == "client_credentials":
        doc["client_id_enc"] = _enc(client_id)
        doc["client_secret_enc"] = _enc(client_secret)
    await db.shopify_config.update_one({"_id": CONFIG_ID}, {"$set": doc}, upsert=True)
    await db.shopify_ns_cache.delete_many({})
    return {"status": "connected", "shop_name": shop.get("name"), "currency": shop.get("currency"),
            "iana_timezone": iana, "orders_access": orders_ok, "scope_error": scope_error,
            "granted_scopes": granted_scopes}


@shopify_router.get("/status")
async def status(user=Depends(get_current_user)):
    cfg = await _get_config()
    if not cfg:
        return {"status": "not_connected", "purpose": "Net Sales only"}
    return {
        "status": cfg.get("status", "not_connected"),
        "shop_name": cfg.get("shop_name"),
        "domain": _dec(cfg["domain_enc"]) if cfg.get("domain_enc") else None,
        "currency": cfg.get("currency"),
        "iana_timezone": cfg.get("iana_timezone"),
        "orders_access": cfg.get("orders_access"),
        "scope_error": cfg.get("scope_error"),
        "connected_at": cfg.get("connected_at"),
        "purpose": "Net Sales only — Shopify is NOT used for orders/products/COGS/shipping/payments/expenses.",
    }


@shopify_router.post("/disconnect")
async def disconnect(user=Depends(get_current_user)):
    await db.shopify_config.delete_one({"_id": CONFIG_ID})
    await db.shopify_ns_cache.delete_many({})
    return {"ok": True}


# --------------------------------------------------------------------------- #
# NET SALES computation (the ONLY thing Shopify is used for)
# --------------------------------------------------------------------------- #
def _parse_link_next(link_header: str):
    if not link_header:
        return None
    for part in link_header.split(","):
        seg = part.split(";")
        if len(seg) < 2 or 'rel="next"' not in seg[1]:
            continue
        m = re.search(r"page_info=([^&>]+)", seg[0])
        if m:
            return m.group(1)
    return None


async def _compute_net_sales(cfg: dict, start_iso: str, end_iso: str):
    """Σ current_subtotal_price over orders CREATED in [start,end] (shop tz)."""
    tz = ZoneInfo(cfg.get("iana_timezone") or "UTC")
    start_dt = datetime.fromisoformat(start_iso).replace(tzinfo=tz)
    end_dt = (datetime.fromisoformat(end_iso) + timedelta(days=1)).replace(tzinfo=tz) - timedelta(seconds=1)

    params = {
        "status": "any",
        "created_at_min": start_dt.isoformat(),
        "created_at_max": end_dt.isoformat(),
        "limit": 250,
        "fields": "id,created_at,current_subtotal_price,subtotal_price,test,financial_status,cancelled_at",
    }
    total, count, page_info = 0.0, 0, None
    pages = 0
    while True:
        p = dict(params)
        if page_info:
            # when paginating with page_info, other filters must be dropped
            p = {"limit": 250, "page_info": page_info,
                 "fields": params["fields"]}
        r = await _sf_get(cfg, "orders.json", p)
        for o in r.json().get("orders", []):
            if o.get("test"):
                continue
            v = o.get("current_subtotal_price")
            if v is None:
                v = o.get("subtotal_price")
            total += float(v or 0)
            count += 1
        page_info = _parse_link_next(r.headers.get("Link") or r.headers.get("link"))
        pages += 1
        if not page_info or pages >= 200:
            break
    return round(total, 2), count


async def get_net_sales(start_iso: str, end_iso: str, force: bool = False):
    """Public helper used by the Financial Engine.

    Returns dict: {available, net_sales, currency, order_count, method, computed_at,
                   period, error}. NEVER falls back to another source.
    """
    cfg = await _get_config()
    if not cfg or cfg.get("status") != "connected":
        return {"available": False, "net_sales": None, "method": "not_connected",
                "error": "Shopify not connected."}
    if cfg.get("orders_access") is False:
        return {"available": False, "net_sales": None, "method": "scope_error",
                "error": cfg.get("scope_error") or "read_orders not granted."}

    key = f"{start_iso}|{end_iso}"
    if not force:
        cached = await db.shopify_ns_cache.find_one({"_id": key})
        if cached:
            try:
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(cached["computed_at"])).total_seconds()
                if age < CACHE_TTL_SECONDS:
                    return {**{k: cached[k] for k in ("net_sales", "currency", "order_count", "method", "computed_at")},
                            "available": True, "period": {"start": start_iso, "end": end_iso}, "cached": True}
            except Exception:
                pass
    try:
        value, count = await _compute_net_sales(cfg, start_iso, end_iso)
    except ShopifyScopeError as e:
        await db.shopify_config.update_one({"_id": CONFIG_ID}, {"$set": {"orders_access": False, "scope_error": str(e)}})
        return {"available": False, "net_sales": None, "method": "scope_error", "error": str(e)}
    except HTTPException as e:
        return {"available": False, "net_sales": None, "method": "error", "error": e.detail}
    except Exception as e:
        logger.warning("Shopify net-sales compute failed: %s", e)
        return {"available": False, "net_sales": None, "method": "error", "error": "Shopify Net Sales could not be retrieved."}

    doc = {"_id": key, "net_sales": value, "currency": cfg.get("currency"), "order_count": count,
           "method": "live_shopify_api", "computed_at": datetime.now(timezone.utc).isoformat()}
    await db.shopify_ns_cache.update_one({"_id": key}, {"$set": doc}, upsert=True)
    return {"available": True, "net_sales": value, "currency": cfg.get("currency"), "order_count": count,
            "method": "live_shopify_api", "computed_at": doc["computed_at"],
            "period": {"start": start_iso, "end": end_iso}, "cached": False}


def _to_f(v):
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return 0.0


async def fetch_orders(start_iso: str, end_iso: str) -> list:
    """Order-level Shopify commercial/financial data for reconciliation (NO customer PII).
    Matches Shiprocket via order_number ↔ Shiprocket external_order_id."""
    cfg = await _get_config()
    if not cfg or cfg.get("status") != "connected" or cfg.get("orders_access") is False:
        return None
    tz = ZoneInfo(cfg.get("iana_timezone") or "UTC")
    start_dt = datetime.fromisoformat(start_iso).replace(tzinfo=tz)
    end_dt = (datetime.fromisoformat(end_iso) + timedelta(days=1)).replace(tzinfo=tz) - timedelta(seconds=1)
    params = {
        "status": "any", "created_at_min": start_dt.isoformat(), "created_at_max": end_dt.isoformat(),
        "limit": 250,
        "fields": "id,order_number,name,created_at,cancelled_at,financial_status,fulfillment_status,"
                  "current_subtotal_price,subtotal_price,total_discounts,current_total_price,total_price,"
                  "line_items,refunds,test",
    }
    out, page_info, pages = [], None, 0
    while True:
        p = dict(params) if not page_info else {"limit": 250, "page_info": page_info, "fields": params["fields"]}
        r = await _sf_get(cfg, "orders.json", p)
        for o in r.json().get("orders", []):
            if o.get("test"):
                continue
            lis = o.get("line_items") or []
            gross = round(sum(_to_f(li.get("price")) * int(li.get("quantity") or 0) for li in lis), 2)
            net = _to_f(o.get("current_subtotal_price"))
            sub = _to_f(o.get("subtotal_price"))
            out.append({
                "shopify_order_id": str(o.get("id")),
                "order_number": o.get("order_number"),
                "name": o.get("name"),
                "order_date": (o.get("created_at") or "")[:10],
                "created_at": o.get("created_at"),
                "cancelled_at": o.get("cancelled_at"),
                "financial_status": o.get("financial_status"),
                "fulfillment_status": o.get("fulfillment_status"),
                "gross_sales": gross,
                "discounts": _to_f(o.get("total_discounts")),
                "net_sales": net,
                "subtotal": sub,
                "refunds": round(max(sub - net, 0.0), 2),
                "line_items": [{"sku": str(li.get("sku") or ""), "name": li.get("title") or li.get("name"),
                                "quantity": int(li.get("quantity") or 0)} for li in lis],
            })
        page_info = _parse_link_next(r.headers.get("Link") or r.headers.get("link"))
        pages += 1
        if not page_info or pages >= 200:
            break
    return out
