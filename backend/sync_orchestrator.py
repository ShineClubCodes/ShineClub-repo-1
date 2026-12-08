"""Master 'SYNC ALL DATA' orchestration — ONE button, production-grade pipeline.

Runs every integration in the correct dependency order, reusing the EXISTING
authoritative sync/enrichment/reconciliation functions (no second calculation
system). Each step is idempotent (upsert by stable external id), so repeated
runs never duplicate orders/shipments/freight/revenue/expenses. A failure in one
component is isolated: last-known-good data is preserved and the component is
flagged, while independent components continue.

Pipeline:
  1. Shopify        — connectivity + bust Net-Sales cache (Shopify read live on demand)
  2-6. Shiprocket   — orders → shipments → billing/freight → tracking → RTO/reconciliation
       (reuses shiprocket_integration._run_sync, which also runs value-enrichment
        + busts the reconciliation caches)
  7. Enrichment     — reported from the Shiprocket step (781/781 financial values)
  8. Reconciliation — reported from the Shiprocket step (Shopify ↔ Shiprocket)
  9. Meta Ads       — incremental sync if connected & token valid, else REAUTH_REQUIRED
 10. Expenses       — live authoritative classification (no external fetch)
 11. Calculations   — recompute derived aggregates (caches already busted)
 12. Dashboard      — warm the authoritative population so every panel reads fresh data
"""
import asyncio
import logging
import os

from fastapi import APIRouter, Depends, HTTPException

from database import db, now_iso
from auth import get_current_user

logger = logging.getLogger(__name__)
sync_all_router = APIRouter(prefix="/sync", tags=["sync"])
STATE_ID = "orchestrator"
_orch_lock = asyncio.Lock()

STEPS = [
    ("shopify", "Shopify (Net Sales source)"),
    ("shiprocket_orders", "Shiprocket Orders"),
    ("shiprocket_shipments", "Shiprocket Shipments"),
    ("tracking", "Tracking / Status"),
    ("billing", "Billing / Freight"),
    ("enrichment", "Financial-Value Enrichment"),
    ("reconciliation", "Shopify ↔ Shiprocket Reconciliation"),
    ("razorpay", "Razorpay Payments & Settlements"),
    ("blitzship", "Blitzship Shipments"),
    ("meta", "Meta Ads"),
    ("expenses", "Expenses"),
    ("products", "Product Discovery & COGS"),
    ("lifecycle", "Delivery / RTO Lifecycle Dates"),
    ("money_events", "Financial & Cash Events"),
    ("calculations", "Recalculate Metrics"),
    ("dashboard_refresh", "Dashboard Refresh"),
]


async def _set(patch: dict):
    patch.setdefault("heartbeat_at", now_iso())
    await db.sync_state.update_one({"_id": STATE_ID}, {"$set": patch}, upsert=True)


async def _step(key: str, status: str, message: str = ""):
    await _set({f"components.{key}": {"status": status, "message": message, "at": now_iso()}})


async def _run_all(full: bool = False):
    started = now_iso()
    await _set({"running": True, "finished": False, "started_at": started, "mode": "full" if full else "incremental",
                "components": {k: {"status": "pending", "message": "", "at": None} for k, _ in STEPS},
                "summary": "Sync in progress…"})
    reauth = []
    failed = []

    # ---- 1. Shopify: connectivity + fresh Net Sales ----
    try:
        from shopify_integration import _get_config as sf_cfg
        cfg = await sf_cfg()
        if not cfg or cfg.get("status") != "connected":
            await _step("shopify", "skipped", "Shopify not connected (Net Sales unavailable).")
        elif cfg.get("orders_access") is False:
            await _step("shopify", "reauth_required", cfg.get("scope_error") or "read_orders scope missing — reconnect Shopify.")
            reauth.append("Shopify")
        else:
            await db.shopify_ns_cache.delete_many({})   # force fresh Net Sales next read
            await _step("shopify", "success", "Connected — Net Sales cache refreshed.")
    except Exception as e:
        await _step("shopify", "failed", str(e)[:200]); failed.append("shopify")
        logger.warning("orchestrator shopify step failed: %s", e)

    # ---- 2-8. Shiprocket full pipeline (orders→shipments→billing→tracking→recon→enrichment) ----
    try:
        from shiprocket_integration import _run_sync as sr_run, _sync_lock as sr_lock, _get_config as sr_cfg
        if not await sr_cfg():
            for k in ("shiprocket_orders", "shiprocket_shipments", "tracking", "billing", "enrichment", "reconciliation"):
                await _step(k, "skipped", "Shiprocket not connected.")
        else:
            await _set({"components.shiprocket_orders": {"status": "running", "message": "Syncing…", "at": now_iso()}})
            async with sr_lock:
                await sr_run(incremental=not full)
            cfg = await sr_cfg()
            comp = (cfg.get("sync") or {}).get("components") or {}
            trk = cfg.get("tracking_sync") or {}
            def m(ok, okmsg, badmsg):
                return ("success", okmsg) if ok else ("failed", badmsg)
            s, msg = m(comp.get("orders", True), "Orders synced.", "Order sync failed."); await _step("shiprocket_orders", s, msg)
            s, msg = m(comp.get("shipments", True), "Full shipment population synced.", "Shipment sync failed."); await _step("shiprocket_shipments", s, msg)
            if comp.get("tracking", True):
                await _step("tracking", "success", "Statuses refreshed.")
            else:
                await _step("tracking", "stale", trk.get("note") or "Tracking incomplete — last-known statuses retained.")
            s, msg = m(comp.get("billing", True), "Freight/RTO/COD updated.", "Billing sync failed."); await _step("billing", s, msg)
            # enrichment + reconciliation are run inside sr_run (only_missing enrichment + cache bust)
            from shipment_population import compute_population
            pop = await compute_population("2015-01-01", "2035-12-31", force=True)
            P = pop.get("population") or {}
            vr = pop.get("value_reconciliation") or {}
            await _step("enrichment", "success",
                        f"{vr.get('resolved', P.get('shipped_orders', 0))}/{P.get('shipped_orders', 0)} shipped valued, "
                        f"{vr.get('unavailable', 0)} unavailable.")
            await _step("reconciliation", "success",
                        f"{P.get('total_shipments', 0)} shipments · {P.get('shipped_orders', 0)} shipped · "
                        f"{P.get('delivered_orders', 0)} delivered · {P.get('rto_orders', 0)} RTO.")
            for k in ("shiprocket_orders", "shiprocket_shipments", "billing"):
                st = (await db.sync_state.find_one({"_id": STATE_ID}) or {}).get("components", {}).get(k, {})
                if st.get("status") == "failed":
                    failed.append(k)
    except Exception as e:
        for k in ("shiprocket_orders", "shiprocket_shipments", "tracking", "billing", "enrichment", "reconciliation"):
            await _step(k, "failed", str(e)[:200])
        failed.append("shiprocket")
        logger.error("orchestrator shiprocket step failed: %s", e)

    # ---- 8b. Razorpay (prepaid payments + settlements) — read-only, idempotent ----
    try:
        kid = os.environ.get("RAZORPAY_KEY_ID")
        if not kid:
            await _step("razorpay", "skipped", "Razorpay keys not configured.")
        else:
            await _set({"components.razorpay": {"status": "running", "message": "Syncing Razorpay payments & settlements…", "at": now_iso()}})
            import razorpay_integration as rzp
            res = await rzp.run_sync(incremental=True)
            s = res.get("stats") or {}
            if res.get("status") == "failed":
                await _step("razorpay", "failed", (res.get("errors") or ["sync failed"])[0]); failed.append("razorpay")
            else:
                await _step("razorpay", "success",
                            f"{s.get('payments',0)} payments, {s.get('settlements',0)} settlements, "
                            f"{s.get('refunds',0)} refunds, {s.get('recon',0)} recon rows.")
    except Exception as e:
        await _step("razorpay", "failed", str(e)[:200]); failed.append("razorpay")
        logger.warning("orchestrator razorpay step failed: %s", e)

    # ---- 8c. Blitzship (second shipping provider) — isolated: its failure never blocks Shiprocket ----
    try:
        import blitzship_integration as bz
        if not bz._key():
            await _step("blitzship", "skipped", "Blitzship API key not configured.")
        else:
            await _set({"components.blitzship": {"status": "running", "message": "Syncing active Blitzship shipments…", "at": now_iso()}})
            r = await bz.run_sync()
            if r.get("status") == "success":
                await _step("blitzship", "success",
                            f"{r.get('active_checked', 0)} active checked · {r.get('failed', 0)} failed · roster/charges/COD endpoints unpublished (Data Unavailable).")
            else:
                await _step("blitzship", "failed", r.get("message") or "Blitzship sync failed"); failed.append("blitzship")
    except Exception as e:
        await _step("blitzship", "failed", str(e)[:200]); failed.append("blitzship")
        logger.warning("orchestrator blitzship step failed: %s", e)

    # ---- 9. Meta Ads (skip if not connected / reauth required) ----
    try:
        from meta_integration import _run_sync as meta_run, _get_config as meta_cfg
        cfg = await meta_cfg()
        if not cfg or cfg.get("status") != "connected":
            await _step("meta", "skipped", "Meta Ads not connected.")
        else:
            sync = cfg.get("sync") or {}
            _msg = f"{cfg.get('last_sync_error') or ''} {sync.get('message') or ''}".lower()
            expired = bool(cfg.get("needs_reauth")) or (sync.get("status") == "failed" and any(
                w in _msg for w in ("access token", "session has expired", "expired", "oauthexception")))
            if expired:
                await _step("meta", "reauth_required", "Meta token expired — reconnect. Last-known spend preserved.")
                reauth.append("Meta")
            else:
                await _set({"components.meta": {"status": "running", "message": "Syncing ad spend…", "at": now_iso()}})
                await meta_run()
                cfg2 = await meta_cfg()
                if cfg2.get("needs_reauth"):
                    await _step("meta", "reauth_required", "Meta token expired — reconnect. Last-known spend preserved.")
                    reauth.append("Meta")
                else:
                    n = await db.meta_insights.count_documents({"source_system": "meta_ads"})
                    await _step("meta", "success", f"Ad spend synced ({n} daily records).")
    except Exception as e:
        await _step("meta", "failed", str(e)[:200]); failed.append("meta")
        logger.warning("orchestrator meta step failed: %s", e)

    # ---- 10. Expenses (live authoritative classification — no external fetch) ----
    try:
        import expense_classification as exp_cls
        agg = await exp_cls.compute_operating(db, None, None)
        await _step("expenses", "success", f"Other Operating Expenses ₹{agg['operating_total']} ({agg['operating_count']} entries).")
    except Exception as e:
        await _step("expenses", "failed", str(e)[:200]); failed.append("expenses")

    # ---- 10b. Product discovery + COGS application (auto-discover new SKUs, preserve manual
    # COGS, apply known COGS to new lines, flag missing — idempotent). ----
    try:
        await _set({"components.products": {"status": "running", "message": "Discovering products & applying COGS…", "at": now_iso()}})
        import cogs_engine
        d = await cogs_engine.discover_products()
        a = await cogs_engine.apply_cogs(only_missing=True)
        await _step("products", "success",
                    f"{d['discovered']} products ({d['created']} new). "
                    f"COGS snapshots: {a['snapshots_created']} new. Manual COGS preserved.")
    except Exception as e:
        await _step("products", "failed", str(e)[:200]); failed.append("products")
        logger.warning("orchestrator products step failed: %s", e)

    # ---- 10b2. Actual delivery / RTO dates (revenue recognition) — only missing ones ----
    try:
        await _set({"components.lifecycle": {"status": "running", "message": "Fetching actual delivery/RTO dates…", "at": now_iso()}})
        import profit_engine
        lc = await profit_engine.enrich_lifecycle(only_missing=True)
        import completion_engine
        comp_stats = await completion_engine.sweep()
        await _set({"last_run_stats": comp_stats})
        await _step("lifecycle", "success",
                    f"{lc.get('total', 0)} checked · {lc.get('from_api', 0)} from tracking · {lc.get('unavailable', 0)} unavailable. "
                    f"Completion sweep: {comp_stats['newly_completed']} archived, {comp_stats['still_active']} active.")
    except Exception as e:
        await _step("lifecycle", "failed", str(e)[:200]); failed.append("lifecycle")
        logger.warning("orchestrator lifecycle step failed: %s", e)

    # ---- 10c. Money & Cash: rebuild financial_events + cash_events (idempotent, deterministic ids).
    # Reads the authoritative population + remittance + expenses + Meta; persists the audit trail
    # that backs the Money & Cash panel. Never fabricates bank/settlement data. ----
    try:
        await _set({"components.money_events": {"status": "running", "message": "Building financial & cash events…", "at": now_iso()}})
        import money_engine
        me = await money_engine.rebuild_events()
        await _step("money_events", "success",
                    f"{me['financial_events']} financial + {me['cash_events']} cash events "
                    f"({me['financial_events_total']}/{me['cash_events_total']} total).")
    except Exception as e:
        await _step("money_events", "failed", str(e)[:200]); failed.append("money_events")
        logger.warning("orchestrator money step failed: %s", e)

    # ---- 11-12. Recalculate + warm dashboard population caches ----
    try:
        await db.reconciliation_cache.delete_many({})
        from shipment_population import compute_population
        await compute_population("2015-01-01", "2035-12-31", force=True)
        await _step("calculations", "success", "Derived metrics recalculated from the authoritative dataset.")
        await _step("dashboard_refresh", "success", "All dashboards will show the synced data.")
    except Exception as e:
        await _step("calculations", "failed", str(e)[:200])
        await _step("dashboard_refresh", "failed", str(e)[:200])
        failed.append("calculations")

    if failed:
        summary = f"Sync completed with issues — failed: {', '.join(sorted(set(failed)))}. Good data preserved."
        status = "partial"
    elif reauth:
        summary = f"Sync complete — action needed: reconnect {', '.join(reauth)}. Everything else is up to date."
        status = "partial"
    else:
        summary = "SYNC ALL complete — every dashboard is up to date."
        status = "success"
    await _set({"running": False, "finished": True, "finished_at": now_iso(),
                "summary": summary, "status": status, "reauth_required": reauth, "failed": sorted(set(failed))})


@sync_all_router.post("/all")
async def sync_all(full: bool = False, user=Depends(get_current_user)):
    """ONE button — full production reconciliation across every integration.
    Default INCREMENTAL (active records only); ?full=true = exceptional full historical resync."""
    # Cross-replica lock (production runs >1 replica; an in-process lock is not enough).
    # Stale locks (process killed mid-sync) are stolen after 10 min without a heartbeat.
    from datetime import datetime, timezone, timedelta
    stale = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    r = await db.sync_state.update_one(
        {"_id": STATE_ID, "$or": [{"running": {"$ne": True}}, {"heartbeat_at": {"$lt": stale}}]},
        {"$set": {"running": True, "heartbeat_at": now_iso()}})
    if r.modified_count == 0:
        cur = await db.sync_state.find_one({"_id": STATE_ID}, {"running": 1})
        if cur and cur.get("running"):
            raise HTTPException(status_code=409, detail="A full sync is already running")
        await db.sync_state.update_one({"_id": STATE_ID},
            {"$set": {"running": True, "heartbeat_at": now_iso()}}, upsert=True)

    async def _heartbeat():
        while True:
            await asyncio.sleep(30)
            try:
                await db.sync_state.update_one({"_id": STATE_ID}, {"$set": {"heartbeat_at": now_iso()}})
            except Exception:
                pass

    async def _guarded():
        hb = asyncio.create_task(_heartbeat())
        async with _orch_lock:
            try:
                await _run_all(full)
            except asyncio.CancelledError:
                logger.error("SYNC ALL task cancelled (server restart/deploy?)")
                try:
                    await _set({"running": False, "finished": True, "status": "failed",
                                "summary": "Sync interrupted by a server restart — run Sync All again.",
                                "finished_at": now_iso()})
                except Exception:
                    pass
                raise
            except Exception as e:
                logger.error("SYNC ALL crashed: %s", e)
                await _set({"running": False, "finished": True, "status": "failed",
                            "summary": f"Sync failed: {e}", "finished_at": now_iso()})
            finally:
                hb.cancel()

    asyncio.create_task(_guarded())
    return {"started": True}


@sync_all_router.get("/all/progress")
async def sync_all_progress(user=Depends(get_current_user)):
    st = await db.sync_state.find_one({"_id": STATE_ID}) or {"running": False, "finished": False}
    st.pop("_id", None)
    st["steps"] = [{"key": k, "label": lbl} for k, lbl in STEPS]
    return st



@sync_all_router.get("/health")
async def sync_health(user=Depends(get_current_user)):
    """Active vs completed record counts, checkpoints and last-run stats for the dashboard."""
    import completion_engine
    return await completion_engine.health()
