"""AI Business Analyst — answers ShineClub questions grounded STRICTLY in verified DB data.

Every number in the fact pack comes from the same authoritative services that power the
dashboards (finance.report, cogs_engine.product_analytics, meta dashboard, shipment population).
The LLM may ONLY use these facts — it must flag estimates/missing data and never fabricate.
"""
import os
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Body
from dotenv import load_dotenv

from database import db, now_iso
from auth import get_current_user

load_dotenv()
ai_router = APIRouter(prefix="/ai/analyst", tags=["ai"])
EMERGENT_LLM_KEY = os.environ.get("EMERGENT_LLM_KEY")


def _month_bounds(d: date):
    start = d.replace(day=1)
    nxt = (start + timedelta(days=32)).replace(day=1)
    end = nxt - timedelta(days=1)
    return start, end


def _pnl_snapshot(rep: dict) -> dict:
    p = rep.get("profitability", {})
    adv = rep.get("advertising", {})
    m = rep.get("metrics", {})
    pop_orders = (m.get("aov", {}) or {})  # for order basis we read summary below
    ns = p.get("net_sales")
    cogs = p.get("cogs") or 0
    fwd = p.get("forward_shipping") or 0
    rto = p.get("rto_shipping") or 0
    cod = p.get("cod_handling_fee") or 0
    gw = p.get("gateway_fees") or 0
    total_ad = adv.get("total_ad_cost") or 0
    o = rep.get("orders", {}) or {}
    orders = o.get("shipped")
    contribution = p.get("contribution_profit")
    contrib_before_ad = None
    breakeven_cpa = None
    if ns is not None and orders:
        contrib_before_ad = round(ns - cogs - fwd - rto - cod - gw, 2)
        breakeven_cpa = round(contrib_before_ad / orders, 2)
    return {
        "net_sales_shipped": ns,
        "net_sales_available": p.get("net_sales_available"),
        "cogs": cogs, "cogs_complete": rep.get("cogs", {}).get("complete"),
        "cogs_missing_orders": rep.get("cogs", {}).get("missing_orders"),
        "forward_shipping": fwd, "rto_shipping": rto, "cod_handling_fee": cod,
        "gateway_fees": gw, "gateway_configured": rep.get("gateway_fees", {}).get("configured"),
        "advertising_total_ad_cost": total_ad, "advertising_base_spend": adv.get("base_ad_spend"),
        "other_operating_expenses": p.get("other_expenses"),
        "contribution_profit": contribution,
        "net_profit": p.get("net_profit"),
        "shipped_orders": orders,
        "delivered": o.get("delivered"),
        "rto_orders": o.get("rto"),
        "cpa": (m.get("cpa", {}) or {}).get("value"),
        "aov": (m.get("aov", {}) or {}).get("value"),
        "business_roas": (m.get("business_roas", {}) or {}).get("value"),
        "contribution_before_advertising": contrib_before_ad,
        "break_even_cpa": breakeven_cpa,
        "data_quality": rep.get("data_quality"),
    }


_FACT_CACHE = {"pack": None, "at": 0.0}
_FACT_TTL = 60  # seconds — the same verified numbers power a burst of chat turns


async def build_fact_pack(force=False):
    """Run REAL queries. Returns a structured, verified fact pack (no LLM involved).
    Cached briefly (60s) since it powers consecutive chat turns."""
    import time
    if not force and _FACT_CACHE["pack"] is not None and (time.time() - _FACT_CACHE["at"]) < _FACT_TTL:
        return _FACT_CACHE["pack"]
    pack = await _build_fact_pack_uncached()
    _FACT_CACHE["pack"] = pack
    _FACT_CACHE["at"] = time.time()
    return pack


async def _build_fact_pack_uncached():
    import finance
    import cogs_engine
    from meta_integration import dashboard as meta_dashboard

    today = date.today()
    cm_s, cm_e = _month_bounds(today)
    lm_e = cm_s - timedelta(days=1)
    lm_s, _ = _month_bounds(lm_e)
    y = today - timedelta(days=1)
    dby = y - timedelta(days=1)

    async def rep(s, e):
        return await finance.report(start=s.isoformat(), end=e.isoformat(), date_basis=None, user=None)

    this_month = await rep(cm_s, cm_e)
    last_month = await rep(lm_s, lm_e)
    yday = await rep(y, y)
    day_before = await rep(dby, dby)

    prod = await cogs_engine.product_analytics(cm_s.isoformat(), cm_e.isoformat())
    prod_lm = await cogs_engine.product_analytics(lm_s.isoformat(), lm_e.isoformat())
    try:
        meta = await meta_dashboard(start=cm_s.isoformat(), end=cm_e.isoformat(), user=None)
        meta_campaigns = [{"name": c.get("name"), "spend": c.get("spend"),
                           "purchases": c.get("purchases"), "purchase_value": c.get("purchase_value"),
                           "roas": c.get("roas")} for c in (meta.get("by_campaign") or [])[:15]]
    except Exception:
        meta_campaigns = []

    def prof_products(pa):
        out = []
        for p in pa.get("products", []):
            out.append({"product": p["name"], "units": p["units"], "sales": p["sales"],
                        "cogs": p["total_cogs"], "gross_profit": p["gross_profit"],
                        "gross_margin_pct": p["gross_margin_pct"], "cogs_status": p["cogs_status"]})
        return out

    return {
        "generated_at": now_iso(),
        "currency": "INR",
        "periods": {"this_month": [cm_s.isoformat(), cm_e.isoformat()],
                    "last_month": [lm_s.isoformat(), lm_e.isoformat()],
                    "yesterday": y.isoformat(), "day_before_yesterday": dby.isoformat()},
        "this_month_pnl": _pnl_snapshot(this_month),
        "last_month_pnl": _pnl_snapshot(last_month),
        "yesterday_pnl": _pnl_snapshot(yday),
        "day_before_yesterday_pnl": _pnl_snapshot(day_before),
        "product_profitability_this_month": prof_products(prod),
        "product_profitability_last_month": prof_products(prod_lm),
        "meta_campaigns_this_month": meta_campaigns,
        "notes": {
            "cogs": "Product COGS is manual (SKU-level, snapshot-based). Where cogs_status='missing' or cogs_complete=false, COGS is INCOMPLETE — say so; do not estimate.",
            "net_sales": "net_sales_shipped is the authoritative reconciled Shipped Sales. If net_sales_available=false, profit is N/A.",
            "break_even_cpa": "break_even_cpa = (Net Sales − COGS − Forward − RTO − COD fee − Gateway) ÷ Shipped Orders — max CPA to break even.",
            "advertising": "advertising_total_ad_cost = Meta base spend + tax; CPA uses base spend.",
        },
    }


SYSTEM = (
    "You are the ShineClub AI Business Analyst. You answer ONLY using the verified FACTS json "
    "provided in the user message (sourced live from the company's financial database). "
    "HARD RULES:\n"
    "1. Every number you state MUST come from the FACTS. Never invent, estimate or guess a number. "
    "If a needed number is not in FACTS, say 'not available in the data'.\n"
    "2. Clearly distinguish FACTS from any reasoning. When data is incomplete (e.g. cogs_complete=false, "
    "net_sales_available=false, gateway not configured), explicitly flag it as INCOMPLETE/ESTIMATE-UNAVAILABLE — "
    "never silently fill gaps.\n"
    "3. Currency is INR (₹). Be concise, specific and quantitative. Show the actual figures.\n"
    "4. For 'why did X change' questions, compare the relevant periods in FACTS and attribute the change to the "
    "specific line items that moved (e.g. COGS up ₹X, ad spend up ₹Y).\n"
    "5. Do not reference SKUs as external truth; refer to products by name.\n"
    "6. If asked something the FACTS cannot answer, say what additional data would be needed."
)


async def _get_chat(session_id):
    if not EMERGENT_LLM_KEY:
        raise HTTPException(status_code=503, detail="AI key not configured (EMERGENT_LLM_KEY).")
    from emergentintegrations.llm.chat import LlmChat
    return LlmChat(api_key=EMERGENT_LLM_KEY, session_id=session_id, system_message=SYSTEM).with_model("openai", "gpt-5.4")


@ai_router.post("/chat")
async def chat(payload: dict = Body(...), user=Depends(get_current_user)):
    from emergentintegrations.llm.chat import UserMessage
    question = (payload.get("question") or "").strip()
    session_id = (payload.get("session_id") or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="question is required")
    if not session_id:
        import uuid
        session_id = str(uuid.uuid4())

    facts = await build_fact_pack()
    import json
    prompt = f"FACTS (verified, from database):\n{json.dumps(facts, default=str)}\n\nQUESTION: {question}"

    chat = await _get_chat(session_id)
    try:
        answer = await chat.send_message(UserMessage(text=prompt))
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"AI error: {str(e)[:200]}")

    doc = {"session_id": session_id, "question": question, "answer": answer,
           "created_at": now_iso()}
    await db.ai_chats.insert_one(dict(doc))
    return {"session_id": session_id, "question": question, "answer": answer,
            "facts": facts, "grounded": True}


@ai_router.get("/history")
async def history(session_id: str, user=Depends(get_current_user)):
    rows = await db.ai_chats.find({"session_id": session_id}, {"_id": 0}).sort("created_at", 1).to_list(200)
    return {"session_id": session_id, "messages": rows}


@ai_router.get("/facts")
async def facts(user=Depends(get_current_user)):
    """The current verified fact pack (transparency — what the AI can see)."""
    return await build_fact_pack()
