"""Shopify integration — current client-credentials auth (no shpat_ token).

Auth: Dev Dashboard app -> client_credentials grant against the shop's
`/admin/oauth/access_token` endpoint using client_id + client_secret. The
client_secret and access_token are encrypted (Fernet, key from JWT_SECRET) and
never returned to the frontend. All Shopify calls go through this service layer.
"""
import os
import re
import hmac
import base64
import hashlib
import logging
from datetime import datetime, timezone, timedelta

import httpx
from fastapi import APIRouter, Depends, HTTPException, Body, Request
from cryptography.fernet import Fernet

from database import db, now_iso
from auth import get_current_user
import db_layer

logger = logging.getLogger(__name__)
shopify_router = APIRouter(prefix="/shopify", tags=["shopify"])

API_VERSION = "2025-01"
CONFIG_ID = "singleton"  # single-store internal tool


def _fernet():
    raw = hashlib.sha256(os.environ["JWT_SECRET"].encode()).digest()
    return Fernet(base64.urlsafe_b64encode(raw))


def _enc(v): return _fernet().encrypt(v.encode()).decode() if v else None
def _dec(v): return _fernet().decrypt(v.encode()).decode() if v else None


def _norm_domain(d: str) -> str:
    d = (d or "").strip().replace("https://", "").replace("http://", "").strip("/")
    return d


async def _get_config():
    return await db.shopify_config.find_one({"_id": CONFIG_ID})


async def _exchange_token(shop: str, client_id: str, client_secret: str) -> str:
    url = f"https://{shop}/admin/oauth/access_token"
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(url, json={
            "client_id": client_id, "client_secret": client_secret,
            "grant_type": "client_credentials",
        })
    if r.status_code != 200:
        raise HTTPException(status_code=400,
                            detail=f"Shopify token exchange failed ({r.status_code}): {r.text[:200]}")
    return r.json()  # {access_token, scope, expires_in}


async def _get_valid_token(cfg: dict) -> str:
    """Return a non-expired access token, re-exchanging via client_credentials if needed.
    client_credentials tokens are short-lived, so we refresh before expiry."""
    exp = cfg.get("token_expires_at")
    if exp:
        try:
            if datetime.fromisoformat(exp) > datetime.now(timezone.utc) + timedelta(minutes=2):
                return _dec(cfg["access_token_enc"])
        except Exception:
            pass
    td = await _exchange_token(cfg["shop_domain"], cfg["client_id"], _dec(cfg["client_secret_enc"]))
    token = td.get("access_token")
    await db.shopify_config.update_one({"_id": CONFIG_ID}, {"$set": {
        "access_token_enc": _enc(token),
        "granted_scopes": td.get("scope") or "",
        "token_expires_at": (datetime.now(timezone.utc) + timedelta(seconds=int(td.get("expires_in", 3600)))).isoformat(),
        "updated_at": now_iso(),
    }})
    return token


class ShopifyScopeError(Exception):
    """403 from Shopify because a required Admin API scope isn't approved."""
    def __init__(self, scopes):
        self.scopes = scopes
        super().__init__(", ".join(scopes) if scopes else "permission denied")


_SCOPE_RE = re.compile(r"read_[a-z_]+")
REQUIRED_SCOPES = ["read_orders", "read_products", "read_customers",
                   "read_fulfillments", "read_returns"]
WEBHOOK_TOPICS = ["orders/create", "orders/updated", "orders/fulfilled",
                  "orders/cancelled", "refunds/create"]


def _scope_help(missing) -> str:
    need = list(REQUIRED_SCOPES)
    for m in (missing or []):
        if m not in need:
            need.append(m)
    return ("Shopify is connected but the app isn't authorised to read this data. "
            "Open your app in the Shopify Dev Dashboard → Configuration → Admin API access scopes and enable: "
            + ", ".join(need) + ". To sync orders older than 60 days also enable 'read_all_orders', "
            "and approve Protected Customer Data access. Save, re-install/approve the app on your store, "
            "then click Sync Now again.")


async def _api_get(shop: str, token: str, path: str, params: dict | None = None):
    url = f"https://{shop}/admin/api/{API_VERSION}/{path}"
    async with httpx.AsyncClient(timeout=60) as c:
        for attempt in range(4):
            r = await c.get(url, params=params, headers={"X-Shopify-Access-Token": token})
            if r.status_code == 429:
                import asyncio
                await asyncio.sleep(int(r.headers.get("Retry-After", 2)))
                continue
            if r.status_code == 403:
                try:
                    err = str(r.json().get("errors", ""))
                except Exception:
                    err = r.text[:200]
                raise ShopifyScopeError(_SCOPE_RE.findall(err))
            r.raise_for_status()
            return r.json(), r.headers.get("Link", "")
    raise HTTPException(status_code=429, detail="Shopify rate limit — try again")


async def _installed_scopes(shop: str, token: str) -> list:
    """Authoritative list of scope handles actually granted to THIS store install."""
    try:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(
                f"https://{shop}/admin/api/{API_VERSION}/graphql.json",
                headers={"X-Shopify-Access-Token": token, "Content-Type": "application/json"},
                json={"query": "{ currentAppInstallation { accessScopes { handle } } }"})
        return [s["handle"] for s in r.json()["data"]["currentAppInstallation"]["accessScopes"]]
    except Exception:
        return []


# --------------------------------------------------------------------------- #
# connection
# --------------------------------------------------------------------------- #
@shopify_router.post("/connect")
async def connect(payload: dict = Body(...), user=Depends(get_current_user)):
    shop = _norm_domain(payload.get("shop_domain"))
    client_id = (payload.get("client_id") or "").strip()
    client_secret = (payload.get("client_secret") or "").strip()
    if not (shop and client_id and client_secret):
        raise HTTPException(status_code=400, detail="shop_domain, client_id and client_secret are required")
    if not shop.endswith("myshopify.com"):
        raise HTTPException(status_code=400, detail="Use the myshopify.com domain, e.g. your-store.myshopify.com")

    td = await _exchange_token(shop, client_id, client_secret)
    token = td.get("access_token")
    if not token:
        raise HTTPException(status_code=400, detail="No access token returned by Shopify")
    granted = td.get("scope") or ""
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=int(td.get("expires_in", 3600)))).isoformat()
    # verify with a harmless call
    try:
        shop_data, _ = await _api_get(shop, token, "shop.json")
        store_name = shop_data.get("shop", {}).get("name", shop)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Connected but verification failed: {e}")

    await db.shopify_config.update_one({"_id": CONFIG_ID}, {"$set": {
        "_id": CONFIG_ID, "shop_domain": shop, "client_id": client_id,
        "client_secret_enc": _enc(client_secret), "access_token_enc": _enc(token),
        "granted_scopes": granted, "token_expires_at": expires_at,
        "api_version": API_VERSION, "store_name": store_name,
        "status": "connected", "missing_scopes": None,
        "connected_at": now_iso(), "updated_at": now_iso(),
    }}, upsert=True)
    return {"status": "connected", "store_name": store_name, "shop_domain": shop,
            "granted_scopes": granted}


@shopify_router.get("/status")
async def status(user=Depends(get_current_user)):
    cfg = await _get_config()
    if not cfg:
        return {"status": "not_connected"}
    return {"status": cfg.get("status", "not_connected"),
            "store_name": cfg.get("store_name"), "shop_domain": cfg.get("shop_domain"),
            "missing_scopes": cfg.get("missing_scopes"),
            "granted_scopes": cfg.get("granted_scopes"),
            "has_order_access": "read_orders" in (cfg.get("granted_scopes") or ""),
            "webhooks_registered": cfg.get("webhooks_registered", False),
            "last_synced_at": cfg.get("last_synced_at"),
            "last_synced_at_ist": db_layer.to_ist(cfg.get("last_synced_at")) if cfg.get("last_synced_at") else None}


@shopify_router.post("/refresh")
async def refresh_token(user=Depends(get_current_user)):
    """Re-mint the client_credentials token so it picks up newly released/installed scopes."""
    cfg = await _get_config()
    if not cfg:
        raise HTTPException(status_code=400, detail="Shopify not connected")
    td = await _exchange_token(cfg["shop_domain"], cfg["client_id"], _dec(cfg["client_secret_enc"]))
    token = td.get("access_token")
    installed = await _installed_scopes(cfg["shop_domain"], token)
    granted = ",".join(installed) if installed else (td.get("scope") or "")
    await db.shopify_config.update_one({"_id": CONFIG_ID}, {"$set": {
        "access_token_enc": _enc(token), "granted_scopes": granted,
        "token_expires_at": (datetime.now(timezone.utc) + timedelta(seconds=int(td.get("expires_in", 3600)))).isoformat(),
        "status": "connected", "missing_scopes": None, "updated_at": now_iso(),
    }})
    has = "read_orders" in installed
    return {"granted_scopes": granted, "installed_scopes": installed, "has_order_access": has,
            "message": ("Token refreshed — read_orders is granted. Click Sync Now."
                        if has else
                        "Refreshed, but this store's app install still has NO scopes. Adding scopes and "
                        "releasing a version is not enough — click the INSTALL (or Update) button on the app "
                        "in the Dev Dashboard to re-grant the scopes to your store (or Uninstall then Install "
                        "again), then Refresh once more.")}


@shopify_router.post("/disconnect")
async def disconnect(user=Depends(get_current_user)):
    await db.shopify_config.delete_one({"_id": CONFIG_ID})
    return {"ok": True}


# --------------------------------------------------------------------------- #
# sync
# --------------------------------------------------------------------------- #
def _next_page_info(link: str):
    for part in link.split(","):
        if 'rel="next"' in part:
            seg = part[part.find("<") + 1:part.find(">")]
            if "page_info=" in seg:
                return seg.split("page_info=")[1].split("&")[0]
    return None


def _map_order(o: dict) -> dict:
    oid = str(o["id"])
    return {
        "shopify_order_id": oid, "order_number": o.get("name"),
        "placed_at": o.get("created_at"), "shopify_updated_at": o.get("updated_at"),
        "financial_status": o.get("financial_status"),
        "fulfillment_status": o.get("fulfillment_status") or "unfulfilled",
        "payment_status": o.get("financial_status"),
        "currency": o.get("currency"),
        "subtotal": float(o.get("subtotal_price") or 0),
        "total_discount": float(o.get("total_discounts") or 0),
        "total_amount": float(o.get("total_price") or 0),
        "total_tax": float(o["total_tax"]) if o.get("total_tax") is not None else None,
        "shipping_charged": (float(sum(float(s.get("price", 0)) for s in o.get("shipping_lines", [])))
                             if o.get("shipping_lines") else None),
        "order_status": "cancelled" if o.get("cancelled_at") else "open",
        "cancelled_at": o.get("cancelled_at"),
        "cancel_reason": o.get("cancel_reason"),
        # customer PII intentionally NOT stored (privacy) — order financials only
        "customer_name": None, "customer_email": None, "customer_phone": None,
        "source_name": o.get("source_name"),
        "refund_count": len(o.get("refunds", [])),
        "refund_amount": round(sum(
            float(t.get("amount", 0))
            for rf in o.get("refunds", []) for t in rf.get("transactions", [])), 2),
        # RTO is NOT from Shopify — authoritative source is Shiprocket (later)
        "rto_status": "Not Available", "return_status": "Not Available",
        "rto_date": None, "return_date": None, "rto_reason": None,
    }


async def _persist_order(o: dict) -> str:
    """Upsert an order and its line items. Returns 'created' or 'updated'."""
    oid = str(o["id"])
    action, _ = await db_layer.upsert_external("orders", "shopify", oid, _map_order(o), raw_payload=o)
    for li in o.get("line_items", []):
        lid = str(li["id"])
        await db_layer.upsert_external("order_items", "shopify", lid, {
            "order_id": None, "shopify_order_id": oid,
            "product_id": str(li.get("product_id")) if li.get("product_id") else None,
            "variant_id": str(li.get("variant_id")) if li.get("variant_id") else None,
            "product_name": li.get("title"), "variant_title": li.get("variant_title"),
            "sku": li.get("sku"), "quantity": li.get("quantity", 0),
            "unit_price": float(li.get("price") or 0),
            "discount": float(sum(float(d.get("amount", 0)) for d in li.get("discount_allocations", []))),
            "line_total": float(li.get("price") or 0) * li.get("quantity", 0),
        }, raw_payload=li)
    return action


def _webhook_address() -> str:
    return f"{os.environ['FRONTEND_URL'].rstrip('/')}/api/shopify/webhook"


async def _register_webhooks(shop: str, token: str) -> list:
    """Idempotently register order/refund webhooks. Requires the relevant read scopes."""
    address = _webhook_address()
    existing, _ = await _api_get(shop, token, "webhooks.json", {"limit": 250})
    have = {(w.get("topic"), w.get("address")) for w in existing.get("webhooks", [])}
    results = []
    async with httpx.AsyncClient(timeout=30) as c:
        for topic in WEBHOOK_TOPICS:
            if (topic, address) in have:
                results.append({"topic": topic, "status": "exists"})
                continue
            r = await c.post(
                f"https://{shop}/admin/api/{API_VERSION}/webhooks.json",
                headers={"X-Shopify-Access-Token": token, "Content-Type": "application/json"},
                json={"webhook": {"topic": topic, "address": address, "format": "json"}})
            if r.status_code == 403 or (r.status_code == 422 and "scope" in r.text.lower()):
                raise ShopifyScopeError(["read_orders"])
            results.append({"topic": topic, "status": ("created" if r.status_code in (200, 201)
                                                       else f"error {r.status_code}: {r.text[:120]}")})
    return results


@shopify_router.post("/sync")
async def sync(user=Depends(get_current_user)):
    cfg = await _get_config()
    if not cfg:
        raise HTTPException(status_code=400, detail="Shopify not connected")
    shop = cfg["shop_domain"]
    token = await _get_valid_token(cfg)
    incremental = bool(cfg.get("last_synced_at"))
    log_id = await db_layer.start_sync("shopify", "orders", "incremental" if incremental else "full")
    processed = created = updated = failed = 0
    errors = []

    try:
        # ---- orders ----
        params = {"status": "any", "limit": 250}
        if incremental:
            params["updated_at_min"] = cfg["last_synced_at"]
        page_info = None
        pages = 0
        while pages < 40:
            pages += 1
            p = {"limit": 250, "page_info": page_info} if page_info else params
            data, link = await _api_get(shop, token, "orders.json", p)
            for o in data.get("orders", []):
                processed += 1
                try:
                    action = await _persist_order(o)
                    created += action == "created"; updated += action == "updated"
                except Exception as e:
                    failed += 1; errors.append(f"order {o.get('id')}: {e}")
            page_info = _next_page_info(link)
            if not page_info:
                break

        # ---- products (paginated) ----
        p_page = None
        p_pages = 0
        while p_pages < 60:
            p_pages += 1
            pp = {"limit": 250, "page_info": p_page} if p_page else {"limit": 250}
            pdata, plink = await _api_get(shop, token, "products.json", pp)
            for pr in pdata.get("products", []):
                for v in pr.get("variants", [{}]):
                    ext = str(v.get("id") or pr["id"])
                    await db_layer.upsert_external("products", "shopify", ext, {
                        "shopify_product_id": str(pr["id"]),
                        "shopify_variant_id": str(v.get("id")) if v.get("id") else None,
                        "name": pr.get("title"), "variant_title": v.get("title"),
                        "sku": v.get("sku"), "selling_price": float(v.get("price") or 0),
                        "inventory_quantity": v.get("inventory_quantity"),
                        "status": pr.get("status", "active"),
                        # COGS not fetched here; only if Shopify InventoryItem exposes it (not assumed)
                    }, raw_payload={"product_id": pr["id"], "variant": v})
            p_page = _next_page_info(plink)
            if not p_page:
                break

        status_val = "success" if not failed else "partial"
    except ShopifyScopeError as e:
        await db_layer.finish_sync(log_id, status="failed", processed=processed,
                                   created=created, updated=updated, failed=failed,
                                   errors=[f"Missing Shopify scopes: {e}"])
        await db.shopify_config.update_one({"_id": CONFIG_ID}, {"$set": {
            "status": "scope_error", "missing_scopes": e.scopes, "updated_at": now_iso()}})
        raise HTTPException(status_code=403, detail=_scope_help(e.scopes))
    except Exception as e:
        status_val = "failed"; errors.append(str(e))
        logger.error(f"Shopify sync failed: {e}")

    await db_layer.finish_sync(log_id, status=status_val, processed=processed,
                               created=created, updated=updated, failed=failed, errors=errors[:20])
    # only advance the incremental watermark when a pull actually succeeded
    set_fields = {"status": "connected", "missing_scopes": None, "updated_at": now_iso()}
    if status_val in ("success", "partial"):
        set_fields["last_synced_at"] = now_iso()
        try:
            await _register_webhooks(shop, token)
            set_fields["webhooks_registered"] = True
        except Exception as e:
            logger.warning(f"Webhook auto-register skipped: {e}")
    await db.shopify_config.update_one({"_id": CONFIG_ID}, {"$set": set_fields})
    return {"status": status_val, "processed": processed, "created": created,
            "updated": updated, "failed": failed, "errors": errors[:10]}


# --------------------------------------------------------------------------- #
# Shopify data page
# --------------------------------------------------------------------------- #
@shopify_router.get("/orders")
async def shopify_orders(search: str = None, start: str = None, end: str = None,
                         user=Depends(get_current_user)):
    q = {"source_system": "shopify"}
    if start or end:
        rng = {}
        if start: rng["$gte"] = start
        if end: rng["$lte"] = end + "T23:59:59+00:00"
        q["placed_at"] = rng
    if search:
        q["$or"] = [
            {"order_number": {"$regex": search, "$options": "i"}},
            {"shopify_order_id": {"$regex": search, "$options": "i"}},
            {"customer_name": {"$regex": search, "$options": "i"}},
        ]
    docs = await db.orders.find(q, {"raw_payload": 0}).sort("placed_at", -1).to_list(500)
    for d in docs:
        d["id"] = str(d.pop("_id"))
    total_sales = round(sum(d.get("total_amount", 0) for d in docs), 2)
    refund_amt = round(sum(d.get("refund_amount", 0) or 0 for d in docs), 2)
    return {
        "summary": {
            "total_orders": len(docs),
            "paid_orders": sum(1 for d in docs if d.get("financial_status") == "paid"),
            "cancelled_orders": sum(1 for d in docs if d.get("order_status") == "cancelled"),
            "refunded_orders": sum(1 for d in docs if (d.get("refund_count") or 0) > 0),
            "total_sales": total_sales, "refund_amount": refund_amt,
        },
        "orders": docs,
    }


# --------------------------------------------------------------------------- #
# webhooks
# --------------------------------------------------------------------------- #
@shopify_router.post("/webhook")
async def shopify_webhook(request: Request):
    """Public Shopify webhook receiver — HMAC-verified with the app secret."""
    cfg = await _get_config()
    if not cfg:
        raise HTTPException(status_code=404, detail="Shopify not configured")
    body = await request.body()
    secret = _dec(cfg["client_secret_enc"]) or ""
    digest = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()
    if not hmac.compare_digest(digest, request.headers.get("X-Shopify-Hmac-Sha256", "")):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")
    topic = request.headers.get("X-Shopify-Topic", "")
    import json as _json
    try:
        payload = _json.loads(body)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")
    try:
        if topic.startswith("orders/"):
            await _persist_order(payload)
        elif topic.startswith("refunds/"):
            oid = payload.get("order_id")
            if oid:
                o, _ = await _api_get(cfg["shop_domain"], await _get_valid_token(cfg),
                                      f"orders/{oid}.json")
                if o.get("order"):
                    await _persist_order(o["order"])
    except Exception as e:
        logger.error(f"Webhook {topic} processing error: {e}")
    return {"ok": True, "topic": topic}


@shopify_router.post("/webhooks/register")
async def webhooks_register(user=Depends(get_current_user)):
    cfg = await _get_config()
    if not cfg:
        raise HTTPException(status_code=400, detail="Shopify not connected")
    shop = cfg["shop_domain"]; token = await _get_valid_token(cfg)
    try:
        results = await _register_webhooks(shop, token)
    except ShopifyScopeError as e:
        raise HTTPException(status_code=403, detail=_scope_help(e.scopes))
    await db.shopify_config.update_one({"_id": CONFIG_ID}, {"$set": {
        "webhooks_registered": True, "webhook_topics": WEBHOOK_TOPICS, "updated_at": now_iso()}})
    return {"registered": results, "address": _webhook_address()}


@shopify_router.get("/webhooks")
async def webhooks_list(user=Depends(get_current_user)):
    cfg = await _get_config()
    if not cfg:
        raise HTTPException(status_code=400, detail="Shopify not connected")
    shop = cfg["shop_domain"]; token = await _get_valid_token(cfg)
    try:
        data, _ = await _api_get(shop, token, "webhooks.json", {"limit": 250})
    except ShopifyScopeError as e:
        raise HTTPException(status_code=403, detail=_scope_help(e.scopes))
    return {"address": _webhook_address(),
            "webhooks": [{"id": w.get("id"), "topic": w.get("topic"),
                          "address": w.get("address"), "created_at": w.get("created_at")}
                         for w in data.get("webhooks", [])]}
