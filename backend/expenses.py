"""Native AI-powered Expense Tracker for ShineClub Metrics.

- CRUD for expenses (company_account | partner_personal, with paid_by).
- AI categorisation of descriptions into a fixed set of business categories
  (Emergent universal key via emergentintegrations), with a deterministic
  keyword fallback so it always works.
- Excel/CSV import (company sheet + two-partner sheet) with AI re-categorisation.
- Stats: dashboard cards, category breakdown, partner contributions, recurring
  expense detection and potential-duplicate flags.
- AI business analyst report + AI Q&A over the actual database.
"""
import os
import io
import json
import math
import uuid
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Body, UploadFile, File, Form
from pydantic import BaseModel

from database import db, now_iso, to_oid
from auth import get_current_user
import expense_classification as exp_cls

logger = logging.getLogger(__name__)

expenses_router = APIRouter(prefix="/expenses", tags=["expenses"])
partners_router = APIRouter(prefix="/partners", tags=["partners"])

CATEGORIES = [
    "Marketing & Advertising",
    "Inventory / Raw Material",
    "Packaging",
    "Shipping & Logistics",
    "Software & Subscriptions",
    "Equipment / Assets",
    "Salaries / Freelancers",
    "Banking / Payment Fees",
    "Travel & Fuel",
    "Legal / Accounting / GST",
    "Office Expenses",
    "Communication",
    "Samples / R&D",
    "Miscellaneous",
]

# deterministic keyword fallback (also seeds the AI for consistency)
_KEYWORDS = [
    (["shiprocket", "shipping", "courier", "delivery", "logistics", "awb", "rto"], "Shipping & Logistics"),
    (["facebook", "meta ad", "meta", "instagram", "insta", "google ads", "ads", "promo", "marketing", "advert"], "Marketing & Advertising"),
    (["stock", "piece", "towel", "inventory", "raw material", "raw"], "Inventory / Raw Material"),
    (["packaging", "box", "mailer", "pouch", "bubble", "tape"], "Packaging"),
    (["shopify", "gemini", "software", "subscription", "saas", "canva", "chatgpt", "openai", "notion", "app recharge"], "Software & Subscriptions"),
    (["mouse", "printer", "mic", "asset", "laptop", "camera", "tripod", "equipment", "monitor", "keyboard"], "Equipment / Assets"),
    (["salary", "freelanc", "video edit", "naman", "payroll", "wages", "editor", "designer"], "Salaries / Freelancers"),
    (["bank", "razorpay fee", "payment fee", "gateway fee", "transaction fee", "processing fee"], "Banking / Payment Fees"),
    (["petrol", "fuel", "travel", "uber", "ola", "cab", "taxi", "diesel"], "Travel & Fuel"),
    (["gst", "legal", "account", "documentation", "ca ", "lawyer", "compliance", "registration"], "Legal / Accounting / GST"),
    (["office", "rent", "electricity", "water bill", "chair", "desk"], "Office Expenses"),
    (["sim", "mobile", "phone", "internet", "wifi", "recharge sim", "call"], "Communication"),
    (["sample", "r&d", "prototype", "testing"], "Samples / R&D"),
]


def _keyword_category(desc: str) -> str:
    d = (desc or "").lower()
    for keys, cat in _KEYWORDS:
        if any(k in d for k in keys):
            return cat
    return "Miscellaneous"


# --------------------------------------------------------------------------- #
# AI helpers (Emergent universal key)
# --------------------------------------------------------------------------- #
def _llm_key():
    return os.environ.get("EMERGENT_LLM_KEY", "")


async def _llm_send(system: str, prompt: str, model: str = "gpt-5.4-mini") -> str:
    from emergentintegrations.llm.chat import LlmChat, UserMessage
    chat = LlmChat(api_key=_llm_key(), session_id=str(uuid.uuid4()),
                   system_message=system).with_model("openai", model)
    return await chat.send_message(UserMessage(text=prompt))


def _strip_json(text: str) -> str:
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.split("```", 2)[1] if "```" in t[3:] else t.strip("`")
        if t.lstrip().lower().startswith("json"):
            t = t.lstrip()[4:]
    return t.strip()


async def categorize_batch(descriptions: list[str]) -> list[dict]:
    """Return list aligned with input: {category, subcategory, expense_type, confidence}."""
    fallback = [{"category": _keyword_category(d), "subcategory": None,
                 "expense_type": "operating", "confidence": 0.55} for d in descriptions]
    if not descriptions or not _llm_key():
        return fallback
    system = (
        "You are an expense classifier for an Indian e-commerce brand. "
        "Classify each expense description into EXACTLY ONE of these categories:\n"
        + "\n".join(f"- {c}" for c in CATEGORIES)
        + "\nBe consistent: 'Shiprocket recharge', 'courier charge', 'shipping' all map to "
          "'Shipping & Logistics'; 'Facebook Ads', 'Meta Ad recharge', 'Instagram promo' all map to "
          "'Marketing & Advertising'. Do NOT invent new categories. "
          "Return ONLY a JSON array; each element: "
          '{"category": <one of the list>, "subcategory": <short or null>, '
          '"expense_type": "operating"|"capital"|"one_time", "confidence": 0..1}. '
          "Preserve input order, one element per description."
    )
    numbered = "\n".join(f"{i+1}. {d}" for i, d in enumerate(descriptions))
    try:
        raw = await _llm_send(system, f"Classify these {len(descriptions)} descriptions:\n{numbered}")
        arr = json.loads(_strip_json(raw))
        out = []
        for i in range(len(descriptions)):
            item = arr[i] if i < len(arr) and isinstance(arr[i], dict) else {}
            cat = item.get("category")
            if cat not in CATEGORIES:
                cat = _keyword_category(descriptions[i])
            out.append({
                "category": cat,
                "subcategory": item.get("subcategory"),
                "expense_type": item.get("expense_type", "operating"),
                "confidence": float(item.get("confidence", 0.6)),
            })
        return out
    except Exception as e:
        logger.error(f"categorize_batch failed, using fallback: {e}")
        return fallback


async def categorize_one(description: str) -> dict:
    return (await categorize_batch([description]))[0]


# --------------------------------------------------------------------------- #
# serialization + parsing helpers
# --------------------------------------------------------------------------- #
def _clean(doc: dict) -> dict:
    doc["id"] = str(doc.pop("_id"))
    return doc


def _to_amount(v) -> float:
    if v is None:
        return 0.0
    try:
        if isinstance(v, float) and math.isnan(v):
            return 0.0
    except Exception:
        pass
    s = str(v).replace("₹", "").replace("Rs.", "").replace("Rs", "").replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return 0.0


def _to_iso_date(v):
    if v is None:
        return None
    if isinstance(v, (pd.Timestamp, datetime)):
        try:
            return v.date().isoformat()
        except Exception:
            return None
    try:
        if isinstance(v, float) and math.isnan(v):
            return None
    except Exception:
        pass
    # Excel serial date
    try:
        f = float(v)
        if 30000 < f < 60000:
            return (datetime(1899, 12, 30) + timedelta(days=int(f))).date().isoformat()
    except (ValueError, TypeError):
        pass
    s = str(v).strip()
    return s or None


# --------------------------------------------------------------------------- #
# CRUD
# --------------------------------------------------------------------------- #
class ExpenseIn(BaseModel):
    date: str | None = None
    description: str
    amount: float = 0.0
    source_type: str = "company_account"  # company_account | partner_personal
    paid_by: str | None = None
    notes: str | None = None
    category: str | None = None
    subcategory: str | None = None


def _range_query(start, end, source_type, paid_by, search):
    q = {}
    if source_type and source_type != "all":
        q["source_type"] = source_type
    if paid_by and paid_by != "all":
        q["paid_by"] = paid_by
    if start or end:
        d = {}
        if start:
            d["$gte"] = start
        if end:
            d["$lte"] = end
        q["date"] = d
    if search:
        q["description"] = {"$regex": search, "$options": "i"}
    return q


@expenses_router.get("")
async def list_expenses(source_type: str = "all", paid_by: str = "all",
                        start: str = None, end: str = None, search: str = None,
                        user=Depends(get_current_user)):
    q = _range_query(start, end, source_type, paid_by, search)
    docs = await db.expenses.find(q).sort("date", -1).to_list(1000)
    return [_clean(d) for d in docs]


@expenses_router.post("")
async def create_expense(payload: ExpenseIn, user=Depends(get_current_user)):
    data = payload.model_dump()
    if data["source_type"] != "partner_personal":
        data["paid_by"] = None
    ai = await categorize_one(data["description"])
    data["ai_category"] = ai["category"]
    data["ai_confidence"] = ai["confidence"]
    data["subcategory"] = data.get("subcategory") or ai.get("subcategory")
    data["expense_type"] = ai.get("expense_type", "operating")
    if not data.get("category"):
        data["category"] = ai["category"]
    # store the raw category so the authoritative service classifies live; pnl_bucket
    # is set ONLY on manual override (via /finance/expenses/{id}/classify).
    data["orig_category"] = payload.category or None
    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    res = await db.expenses.insert_one(data)
    doc = await db.expenses.find_one({"_id": res.inserted_id})
    return _clean(doc)


@expenses_router.put("/{item_id}")
async def update_expense(item_id: str, payload: dict = Body(...), user=Depends(get_current_user)):
    for k in ("id", "_id", "created_at"):
        payload.pop(k, None)
    if payload.get("source_type") == "company_account":
        payload["paid_by"] = None
    payload["updated_at"] = now_iso()
    r = await db.expenses.update_one({"_id": to_oid(item_id)}, {"$set": payload})
    if r.matched_count == 0:
        raise HTTPException(status_code=404, detail="Not found")
    return _clean(await db.expenses.find_one({"_id": to_oid(item_id)}))


@expenses_router.delete("/{item_id}")
async def delete_expense(item_id: str, user=Depends(get_current_user)):
    r = await db.expenses.delete_one({"_id": to_oid(item_id)})
    if r.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Not found")
    return {"ok": True}


@expenses_router.delete("")
async def clear_all_expenses(user=Depends(get_current_user)):
    r = await db.expenses.delete_many({})
    await db.duplicate_dismissals.delete_many({})
    return {"ok": True, "deleted": r.deleted_count}


@expenses_router.get("/categories")
async def get_categories(user=Depends(get_current_user)):
    return {"categories": CATEGORIES}


# --------------------------------------------------------------------------- #
# Import (Excel / CSV)
# --------------------------------------------------------------------------- #
def _find_col(cols, *needles):
    for c in cols:
        cl = str(c).lower()
        if any(n in cl for n in needles):
            return c
    return None


@expenses_router.post("/import")
async def import_expenses(file: UploadFile = File(...), mode: str = Form("append"),
                          user=Depends(get_current_user)):
    content = await file.read()
    name = (file.filename or "").lower()

    def _looks_like_header(vals):
        joined = [str(v).lower() for v in vals]
        return any(("description" in v) or v.strip() == "desc" or ("item" in v)
                   or ("particular" in v) for v in joined)

    is_csv = name.endswith(".csv")

    def _read(**kw):
        if is_csv:
            return pd.read_csv(io.BytesIO(content), **kw)
        try:
            engine = "xlrd" if name.endswith(".xls") else "openpyxl"
            return pd.read_excel(io.BytesIO(content), sheet_name=0, engine=engine, **kw)
        except Exception as e:
            if "corruption" in str(e).lower() or "seen" in str(e).lower():
                import xlrd
                ws = xlrd.open_workbook(file_contents=content, ignore_workbook_corruption=True).sheet_by_index(0)
                return pd.DataFrame([[c.value for c in row] for row in ws.get_rows()], header=None)
            raise

    try:
        raw = _read(header=None)
        header_row = 0
        for i in range(min(15, len(raw))):
            if _looks_like_header(raw.iloc[i].tolist()):
                header_row = i
                break
        df = _read(header=header_row)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not read file: {e}")

    cols = list(df.columns)
    c_date = _find_col(cols, "date")
    c_desc = _find_col(cols, "description", "desc", "item", "particular")
    c_category = _find_col(cols, "category")
    c_paidby = _find_col(cols, "paid by", "paidby", "paid_by")
    c_hamza = _find_col(cols, "hamza")
    c_abdullah = _find_col(cols, "abdullah")
    c_total = _find_col(cols, "total")
    c_amount = _find_col(cols, "amount")
    c_notes = _find_col(cols, "note")

    # company sheets sometimes put the item text in the "Category" column (no Description col)
    desc_col = c_desc or c_category
    if not desc_col:
        raise HTTPException(status_code=400, detail="No Description or Category column found in the file")

    is_partner_file = bool(c_hamza and c_abdullah)
    rows = []

    def rec(desc, amount, source_type, paid_by, date, notes, orig_category=None):
        return {"description": str(desc).strip(), "amount": float(amount),
                "source_type": source_type, "paid_by": paid_by,
                "date": date, "notes": (str(notes).strip() if notes and str(notes) != "nan" else None),
                "orig_category": (str(orig_category).strip() if orig_category and str(orig_category) != "nan" else None)}

    for _, row in df.iterrows():
        desc = row.get(desc_col)
        if desc is None or str(desc).strip() == "" or str(desc).strip().lower() == "nan":
            continue
        if str(desc).strip().lower() in ("totals", "total", "totals →", "grand total"):
            continue
        date = _to_iso_date(row.get(c_date)) if c_date else None
        notes = row.get(c_notes) if c_notes else None
        # raw sheet category (meaningful on the partner register; == desc on company sheet)
        orig_cat = row.get(c_category) if (c_category and c_category != desc_col) else None

        if is_partner_file:
            # each partner column represents that partner's own contribution for the row
            ham = _to_amount(row.get(c_hamza))
            abd = _to_amount(row.get(c_abdullah))
            total = _to_amount(row.get(c_total)) if c_total else 0.0
            if ham > 0:
                rows.append(rec(desc, ham, "partner_personal", "Hamza", date, notes, orig_cat))
            if abd > 0:
                rows.append(rec(desc, abd, "partner_personal", "Abdullah", date, notes, orig_cat))
            if ham <= 0 and abd <= 0 and total > 0:
                paid = str(row.get(c_paidby, "")).strip() if c_paidby else ""
                rows.append(rec(desc, total, "partner_personal", paid or None, date, notes, orig_cat))
        else:
            amt = _to_amount(row.get(c_amount)) if c_amount else _to_amount(row.get(c_total))
            if amt <= 0:
                continue
            rows.append(rec(desc, amt, "company_account", None, date, notes, orig_cat))

    if not rows:
        raise HTTPException(status_code=400, detail="No valid expense rows found in the file")

    # AI re-categorise all descriptions (normalise messy source labels)
    ai = await categorize_batch([r["description"] for r in rows])
    docs = []
    for r, a in zip(rows, ai):
        r.update({
            "category": a["category"], "ai_category": a["category"],
            "ai_confidence": a["confidence"], "subcategory": a.get("subcategory"),
            "expense_type": a.get("expense_type", "operating"),
            "source_file": file.filename, "imported": True,
            "created_at": now_iso(), "updated_at": now_iso(),
        })
        docs.append(r)

    # replace mode: drop previously-imported rows of the same source before inserting
    replaced = 0
    if mode == "replace":
        target = "partner_personal" if is_partner_file else "company_account"
        res = await db.expenses.delete_many(
            {"source_type": target, "source_file": {"$exists": True}})
        replaced = res.deleted_count

    await db.expenses.insert_many(docs)
    by_source = defaultdict(int)
    for d in docs:
        by_source[d["source_type"]] += 1
    return {"ok": True, "inserted": len(docs), "replaced": replaced, "mode": mode,
            "file_type": "partner" if is_partner_file else "company",
            "by_source": dict(by_source)}


# --------------------------------------------------------------------------- #
# Stats / dashboard
# --------------------------------------------------------------------------- #
def _month_bounds(dt):
    start = dt.replace(day=1)
    nxt = (start + timedelta(days=32)).replace(day=1)
    return start.date().isoformat(), (nxt - timedelta(days=1)).date().isoformat()


@expenses_router.get("/stats")
async def expense_stats(source_type: str = "all", paid_by: str = "all",
                        start: str = None, end: str = None,
                        user=Depends(get_current_user)):
    q = _range_query(start, end, source_type, paid_by, None)
    docs = await db.expenses.find(q).to_list(5000)

    total = round(sum(d.get("amount", 0) for d in docs), 2)
    company = round(sum(d.get("amount", 0) for d in docs if d.get("source_type") == "company_account"), 2)
    partner = round(sum(d.get("amount", 0) for d in docs if d.get("source_type") == "partner_personal"), 2)

    # this month (independent of selected range)
    now = datetime.now(timezone.utc)
    ms, me = _month_bounds(now)
    this_month = round(sum(d.get("amount", 0) for d in docs
                           if d.get("date") and ms <= d["date"] <= me), 2)

    # category breakdown
    cat = defaultdict(float)
    for d in docs:
        cat[d.get("category") or "Miscellaneous"] += d.get("amount", 0)
    category_breakdown = sorted(
        [{"category": k, "amount": round(v, 2)} for k, v in cat.items()],
        key=lambda x: x["amount"], reverse=True)

    def cat_total(name):
        return round(sum(d.get("amount", 0) for d in docs if (d.get("category") or "") == name), 2)

    # AUTHORITATIVE P&L classification (same service used by Financial Engine & dashboards)
    pnl = defaultdict(lambda: {"count": 0, "amount": 0.0})
    for d in docs:
        b = exp_cls.bucket_of(d)
        pnl[b]["count"] += 1
        pnl[b]["amount"] += d.get("amount", 0)
    pnl_buckets = {k: {"count": v["count"], "amount": round(v["amount"], 2)} for k, v in pnl.items()}
    operating_total = round(pnl["operating"]["amount"], 2)

    # partner contributions
    pc = defaultdict(float)
    for d in docs:
        if d.get("source_type") == "partner_personal" and d.get("paid_by"):
            pc[d["paid_by"]] += d.get("amount", 0)
    partners = [{"name": k, "amount": round(v, 2)} for k, v in
                sorted(pc.items(), key=lambda x: x[1], reverse=True)]
    contribution_message = None
    difference = 0.0
    if len(partners) >= 2:
        difference = round(partners[0]["amount"] - partners[1]["amount"], 2)
        if difference == 0:
            contribution_message = "Both partners are equally invested."
        else:
            contribution_message = (f"{partners[0]['name']} has contributed "
                                    f"₹{difference:,.0f} more than {partners[1]['name']}.")

    # recurring detection: same normalised description appearing 3+ times
    groups = defaultdict(list)
    for d in docs:
        key = (d.get("description") or "").strip().lower()
        groups[key].append(d)
    dismissed = set()
    async for dd in db.duplicate_dismissals.find({}):
        dismissed.add(tuple(sorted(dd.get("ids", []))))

    recurring = []
    for key, items in groups.items():
        if key and (len(items) >= 3 or any(i.get("is_recurring") for i in items)):
            amounts = [i.get("amount", 0) for i in items]
            recurring.append({
                "description": items[0].get("description"),
                "category": items[0].get("category"),
                "count": len(items),
                "avg_amount": round(sum(amounts) / len(amounts), 2),
                "total": round(sum(amounts), 2),
            })
    recurring.sort(key=lambda x: x["total"], reverse=True)

    # potential duplicates: group by identical description + amount (count >= 2)
    duplicates = []
    for key, items in groups.items():
        if len(items) < 2:
            continue
        by_amt = defaultdict(list)
        for i in items:
            by_amt[round(i.get("amount", 0), 2)].append(i)
        for amt, grp in by_amt.items():
            if len(grp) < 2:
                continue
            ids = sorted(str(g["_id"]) for g in grp)
            if tuple(ids) in dismissed:
                continue
            if any(g.get("is_recurring") for g in grp):
                continue
            duplicates.append({
                "description": grp[0].get("description"),
                "amount": amt,
                "count": len(grp),
                "dates": [g.get("date") for g in grp],
                "ids": ids,
            })
    duplicates.sort(key=lambda x: x["count"], reverse=True)

    return {
        "cards": {
            "total": total, "this_month": this_month,
            "company": company, "partner": partner,
            "operating": operating_total,
            "marketing": cat_total("Marketing & Advertising"),
            "inventory": cat_total("Inventory / Raw Material"),
            "shipping": cat_total("Shipping & Logistics"),
        },
        "pnl_buckets": pnl_buckets,
        "pnl_labels": exp_cls.BUCKET_LABELS,
        "operating_total": operating_total,
        "category_breakdown": category_breakdown,
        "partner_contributions": {
            "partners": partners, "difference": difference, "message": contribution_message,
        },
        "recurring": recurring[:10],
        "duplicates": duplicates[:20],
        "count": len(docs),
    }


@expenses_router.post("/duplicates/resolve")
async def resolve_duplicate(payload: dict = Body(...), user=Depends(get_current_user)):
    """Resolve a flagged potential-duplicate pair.

    action='dismiss'  -> remember the pair as 'not a duplicate' (won't show again)
    action='recurring' -> mark both expenses as recurring (removed from duplicates,
                          surfaced in the Recurring section)
    """
    ids = payload.get("ids") or []
    action = payload.get("action", "dismiss")
    if len(ids) < 2:
        raise HTTPException(status_code=400, detail="Two expense ids are required")
    key = sorted(ids)
    await db.duplicate_dismissals.update_one(
        {"ids": key}, {"$set": {"ids": key, "action": action, "created_at": now_iso()}},
        upsert=True)
    if action == "recurring":
        oids = [to_oid(i) for i in ids if to_oid(i)]
        await db.expenses.update_many({"_id": {"$in": oids}},
                                      {"$set": {"is_recurring": True, "updated_at": now_iso()}})
    return {"ok": True, "action": action}


# --------------------------------------------------------------------------- #
# Monthly trends
# --------------------------------------------------------------------------- #
@expenses_router.get("/trends")
async def expense_trends(source_type: str = "all", paid_by: str = "all",
                         start: str = None, end: str = None,
                         user=Depends(get_current_user)):
    q = _range_query(start, end, source_type, paid_by, None)
    docs = await db.expenses.find(q).to_list(5000)
    months = {}
    for d in docs:
        date = d.get("date")
        if not date or len(str(date)) < 7:
            continue
        m = str(date)[:7]  # YYYY-MM
        e = months.setdefault(m, {"total": 0.0, "Marketing & Advertising": 0.0,
                                  "Shipping & Logistics": 0.0, "Inventory / Raw Material": 0.0})
        amt = d.get("amount", 0)
        e["total"] += amt
        cat = d.get("category")
        if cat in e:
            e[cat] += amt
    series = [{"month": m,
               "total": round(v["total"], 2),
               "marketing": round(v["Marketing & Advertising"], 2),
               "shipping": round(v["Shipping & Logistics"], 2),
               "inventory": round(v["Inventory / Raw Material"], 2)}
              for m, v in sorted(months.items())]
    return {"months": series}


# --------------------------------------------------------------------------- #
# AI analyst + chat
# --------------------------------------------------------------------------- #
async def _build_context(start, end, source_type, paid_by):
    stats = await expense_stats(source_type, paid_by, start, end,
                                user={"id": "sys"})  # reuse aggregation
    docs = await db.expenses.find(_range_query(start, end, source_type, paid_by, None)).to_list(600)
    lines = []
    for d in docs:
        lines.append(f"{d.get('date') or 'undated'} | {d.get('description')} | "
                     f"{d.get('category')} | {d.get('source_type')} | "
                     f"{d.get('paid_by') or '-'} | ₹{d.get('amount', 0):.0f}")
    return stats, "\n".join(lines[:600])


@expenses_router.post("/analyze")
async def analyze(payload: dict = Body(default={}), user=Depends(get_current_user)):
    start = payload.get("start"); end = payload.get("end")
    source_type = payload.get("source_type", "all"); paid_by = payload.get("paid_by", "all")
    stats, rows = await _build_context(start, end, source_type, paid_by)
    if not _llm_key():
        raise HTTPException(status_code=400, detail="LLM key not configured")
    system = (
        "You are a sharp business expense analyst for an Indian e-commerce brand (currency ₹/INR). "
        "Analyse ONLY the provided data. NEVER invent facts or numbers not present in the data. "
        "Produce a concise report with short sections: Total expenses, Biggest categories, "
        "Partner contribution, Notable/large transactions, Recurring expenses, Potential duplicates, "
        "and 3 concrete cost-saving suggestions. Use ₹ and be specific with numbers from the data. "
        "Keep it tight and scannable (use plain text with clear headings)."
    )
    prompt = (f"Aggregated stats JSON:\n{json.dumps(stats.get('cards'))}\n"
              f"P&L classification buckets (authoritative — 'operating' = Other Operating Expenses; "
              f"inventory/shipping/meta/transfer are excluded from Net Profit):\n{json.dumps(stats.get('pnl_buckets'))}\n"
              f"Category breakdown:\n{json.dumps(stats.get('category_breakdown'))}\n"
              f"Partner contributions:\n{json.dumps(stats.get('partner_contributions'))}\n"
              f"Recurring:\n{json.dumps(stats.get('recurring'))}\n"
              f"Potential duplicates:\n{json.dumps(stats.get('duplicates'))}\n\n"
              f"Raw expense rows (date | description | category | source | paid_by | amount):\n{rows}")
    try:
        report = await _llm_send(system, prompt, model="gpt-5.4")
    except Exception as e:
        logger.error(f"analyze failed: {e}")
        raise HTTPException(status_code=502, detail="AI analysis failed. Please retry.")
    return {"report": report, "generated_at": now_iso()}


@expenses_router.post("/chat")
async def chat(payload: dict = Body(...), user=Depends(get_current_user)):
    question = (payload.get("question") or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question is required")
    start = payload.get("start"); end = payload.get("end")
    source_type = payload.get("source_type", "all"); paid_by = payload.get("paid_by", "all")
    stats, rows = await _build_context(start, end, source_type, paid_by)
    if not _llm_key():
        raise HTTPException(status_code=400, detail="LLM key not configured")
    system = (
        "You answer questions about a business's expenses using ONLY the data provided. "
        "Currency is ₹/INR. If the data does not contain the answer, say so plainly. "
        "Never fabricate numbers. Be concise and specific, cite figures from the data."
    )
    prompt = (f"DATA — aggregated stats:\n{json.dumps(stats.get('cards'))}\n"
              f"P&L classification buckets ('operating' = Other Operating Expenses; inventory/shipping/meta/transfer excluded):\n{json.dumps(stats.get('pnl_buckets'))}\n"
              f"Category breakdown:\n{json.dumps(stats.get('category_breakdown'))}\n"
              f"Partner contributions:\n{json.dumps(stats.get('partner_contributions'))}\n"
              f"Recurring:\n{json.dumps(stats.get('recurring'))}\n"
              f"Expense rows:\n{rows}\n\nQUESTION: {question}")
    try:
        answer = await _llm_send(system, prompt, model="gpt-5.4")
    except Exception as e:
        logger.error(f"chat failed: {e}")
        raise HTTPException(status_code=502, detail="AI chat failed. Please retry.")
    return {"answer": answer}


# --------------------------------------------------------------------------- #
# Partners
# --------------------------------------------------------------------------- #
@partners_router.get("")
async def list_partners(user=Depends(get_current_user)):
    docs = await db.partners.find().sort("name", 1).to_list(100)
    return [{"id": str(d["_id"]), "name": d["name"]} for d in docs]


@partners_router.post("")
async def add_partner(payload: dict = Body(...), user=Depends(get_current_user)):
    name = (payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Partner name required")
    if await db.partners.find_one({"name": name}):
        raise HTTPException(status_code=400, detail="Partner already exists")
    res = await db.partners.insert_one({"name": name, "created_at": now_iso()})
    return {"id": str(res.inserted_id), "name": name}


# --------------------------------------------------------------------------- #
# indexes + seed
# --------------------------------------------------------------------------- #
async def ensure_expense_indexes():
    await db.expenses.create_index("date")
    await db.expenses.create_index("source_type")
    await db.expenses.create_index("category")
    await db.partners.create_index("name", unique=True)


async def seed_expenses_data():
    # remove legacy BI-seed expenses (old schema without source_type)
    await db.expenses.delete_many({"source_type": {"$exists": False}})
    for name in ("Hamza", "Abdullah"):
        if not await db.partners.find_one({"name": name}):
            await db.partners.insert_one({"name": name, "created_at": now_iso()})

    if await db.expenses.count_documents({}) > 0:
        return
    examples = [
        ("2026-05-30", "Packaging", 480.0, "company_account", None),
        ("2026-05-30", "Shipping Recharge", 2000.0, "company_account", None),
        ("2026-06-06", "Meta Ad Account Recharge", 5000.0, "company_account", None),
        ("2026-06-02", "Shopify Recharge", 2000.0, "company_account", None),
        (None, "120 Piece Stock", 19440.0, "partner_personal", "Hamza"),
        (None, "Facebook Ads", 3000.0, "partner_personal", "Hamza"),
        (None, "Shiprocket", 1000.0, "partner_personal", "Abdullah"),
        (None, "Facebook Ads", 4000.0, "partner_personal", "Abdullah"),
    ]
    ai = await categorize_batch([e[1] for e in examples])
    docs = []
    for (date, desc, amt, src, paid), a in zip(examples, ai):
        docs.append({
            "date": date, "description": desc, "amount": amt, "source_type": src,
            "paid_by": paid, "notes": "Startup expense" if src == "partner_personal" else None,
            "category": a["category"], "ai_category": a["category"],
            "ai_confidence": a["confidence"], "subcategory": a.get("subcategory"),
            "expense_type": a.get("expense_type", "operating"),
            "created_at": now_iso(), "updated_at": now_iso(),
        })
    await db.expenses.insert_many(docs)
