from dotenv import load_dotenv
from pathlib import Path

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

import os
import logging

from fastapi import FastAPI, APIRouter, Depends
from starlette.middleware.cors import CORSMiddleware

from database import db, now_iso
from auth import auth_router, get_current_user, seed_admin
from crud import all_crud_routers, ENTITIES
from expenses import (
    expenses_router, partners_router, ensure_expense_indexes, seed_expenses_data,
)
from db_layer import ensure_external_indexes
from dashboard import dashboard_router
from shiprocket_integration import shiprocket_router, webhook_router
from meta_integration import meta_router
from finance import finance_router
from profit_engine import profit_router
from cockpit import cockpit_router
from cod_reconciliation import cod_router
from shopify_integration import shopify_router
from reconciliation import reconciliation_router
from shipment_population import population_router
from sync_orchestrator import sync_all_router
from ai_analyst import ai_router
from shiprocket_billing import billing_router
from money_engine import money_router
from razorpay_integration import razorpay_router
from universal_import import universal_router
from reconciliation_engine import recon_router
from document_audit import audit_router

app = FastAPI(title="ShineClub BI API")
api_router = APIRouter(prefix="/api")


@api_router.get("/")
async def root():
    return {"message": "ShineClub BI API", "status": "ok"}


@api_router.get("/stats/overview")
async def stats_overview(user=Depends(get_current_user)):
    """Counts per collection + recent daily summaries for the verification UI."""
    counts = {"users": await db.users.count_documents({})}
    for _, collection, _, _ in ENTITIES:
        counts[collection] = await db[collection].count_documents({})

    summaries = await db.daily_summaries.find().sort("date", -1).to_list(30)
    for s in summaries:
        s["id"] = str(s.pop("_id"))

    totals = {
        "net_revenue": round(sum(s.get("net_revenue", 0) for s in summaries), 2),
        "net_profit": round(sum(s.get("net_profit", 0) for s in summaries), 2),
        "ad_spend": round(sum(s.get("ad_spend", 0) for s in summaries), 2),
        "product_cost": round(sum(s.get("product_cost", 0) for s in summaries), 2),
        "shipping_cost": round(sum(s.get("shipping_cost", 0) for s in summaries), 2),
        "rto_cost": round(sum(s.get("rto_cost", 0) for s in summaries), 2),
    }
    unmatched = await db.reconciliation_records.count_documents(
        {"match_status": {"$ne": "matched"}})
    return {"counts": counts, "totals": totals, "daily_summaries": summaries,
            "unmatched_reconciliations": unmatched}


# mount routers
app.include_router(auth_router, prefix="/api")
for r in all_crud_routers():
    api_router.include_router(r)
api_router.include_router(expenses_router)
api_router.include_router(partners_router)
api_router.include_router(dashboard_router)
api_router.include_router(shiprocket_router)
api_router.include_router(meta_router)
api_router.include_router(finance_router)
api_router.include_router(shopify_router)
api_router.include_router(reconciliation_router)
api_router.include_router(population_router)
api_router.include_router(sync_all_router)
api_router.include_router(ai_router)
api_router.include_router(billing_router)
api_router.include_router(money_router)
api_router.include_router(razorpay_router)
api_router.include_router(profit_router)
api_router.include_router(cockpit_router)
api_router.include_router(cod_router)
api_router.include_router(universal_router)
api_router.include_router(recon_router)
api_router.include_router(audit_router)
api_router.include_router(webhook_router)
from blitzship_integration import blitzship_router, blitzship_hook_router
api_router.include_router(blitzship_router)
api_router.include_router(blitzship_hook_router)
from blitzship_billing import blitzship_billing_router
api_router.include_router(blitzship_billing_router)
app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[os.environ.get("FRONTEND_URL", "http://localhost:3000")],
    allow_origin_regex=r"https://.*\.preview\.emergentagent\.com",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


@app.on_event("startup")
async def startup():
    await db.users.create_index("email", unique=True)
    await db.password_reset_tokens.create_index("expires_at", expireAfterSeconds=3600)
    await db.login_attempts.create_index("identifier")
    for _, collection, _, _ in ENTITIES:
        await db[collection].create_index("source_system")
    await db.orders.create_index("external_id")
    await db.orders.create_index("normalized_status")
    await db.shipment_events.create_index("event_key", unique=True)
    await db.meta_insights.create_index([("source_system", 1), ("external_id", 1)], unique=True)
    await db.daily_summaries.create_index("date", unique=True)
    await ensure_expense_indexes()
    await ensure_external_indexes()
    r = await db.sync_state.update_many({"running": True},
        {"$set": {"running": False, "finished": True, "status": "failed",
                  "summary": "Sync interrupted by a server restart — run Sync All again.", "finished_at": now_iso()}})
    if r.modified_count:
        logger.warning("Reset %s stale running sync state(s) from before restart", r.modified_count)
    await seed_admin()
    await seed_expenses_data()
    logger.info("Startup complete: indexes, admin and sample data ready.")


@app.on_event("shutdown")
async def shutdown():
    db.client.close() if hasattr(db, "client") else None
