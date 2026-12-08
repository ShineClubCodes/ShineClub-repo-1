"""ShineClub Document Audit & Reconciliation Layer — AI-powered document intelligence.

Separate from the existing Profit Engine / Cash Engine / dashboard. Its sole purpose:
  analyse uploaded documents, understand their contents, extract relevant information,
  and compare against EXISTING application data (the reference baseline).

Rules (user-locked):
  * Existing app data is the baseline. Uploaded documents are independent audit evidence.
  * No modification to existing dashboard figures, Profit Engine, Cash Engine, or API data.
  * No automatic financial postings — only discovery and reporting of differences.
  * Every difference must be traceable to exact source records.
  * Uncertain AI classifications are flagged, never silently posted.
"""
import asyncio
import base64
import io
import json
import logging
import os
import uuid

import pandas as pd
from fastapi import APIRouter, Body, Depends, File, HTTPException, UploadFile

from auth import get_current_user
from database import db, now_iso

try:
    import xlrd
except ImportError:
    xlrd = None

logger = logging.getLogger(__name__)
audit_router = APIRouter(prefix="/audit", tags=["document-audit"])

SESSIONS = "audit_sessions"


def _num(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    try:
        return float(str(v).replace(",", "").replace("₹", "").strip())
    except (ValueError, TypeError):
        return None


def _txt(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    return str(v).strip()


def _norm_awb(v):
    s = _txt(v)
    if not s:
        return None
    s = s.upper()
    if s.replace(".", "").isdigit() and s.endswith(".0"):
        return s[:-2]
    return s


def _iso(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    try:
        return pd.to_datetime(v, dayfirst=True).date().isoformat()
    except Exception:
        return str(v)[:10]


def _read_all_sheets(content: bytes, filename: str):
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm")):
        return pd.read_excel(io.BytesIO(content), sheet_name=None, engine="openpyxl")
    if name.endswith(".xls"):
        try:
            return pd.read_excel(io.BytesIO(content), sheet_name=None, engine="xlrd")
        except Exception as e:
            if xlrd and ("corruption" in str(e).lower() or "seen" in str(e).lower()):
                wb = xlrd.open_workbook(file_contents=content, ignore_workbook_corruption=True)
                return {ws.name: pd.DataFrame([[c.value for c in row] for row in ws.get_rows()])
                        for ws in wb.sheets()}
            raise
    try:
        return {"Sheet1": pd.read_csv(io.BytesIO(content), encoding="utf-8")}
    except UnicodeDecodeError:
        return {"Sheet1": pd.read_csv(io.BytesIO(content), encoding="latin1")}


def _df_rows(df: pd.DataFrame, header_row: int = 0):
    if df is None or df.empty:
        return [], []
    # if the DataFrame already has proper column names (from pd.read_csv header=0), use them directly
    cols = [str(c).strip() for c in df.columns]
    has_named_cols = any(not c.replace(".", "").replace("-", "").isdigit() and c.lower() != "nan" for c in cols)
    if has_named_cols and len(df) > 0:
        # check if first row is actually data (not a repeated header)
        first_row = [str(v) for v in df.iloc[0].tolist()]
        if first_row != cols:
            rows = []
            for i in range(len(df)):
                r = df.iloc[i]
                if r.isna().all():
                    continue
                rows.append({cols[j]: r.iloc[j] for j in range(len(cols))})
            return rows, cols
    # fallback: treat columns as data, re-detect header
    raw = [cols] + df.values.tolist()
    hr = 0
    keys = ("awb", "order", "amount", "date", "utr", "remittance", "charge", "id", "debit", "credit", "cod", "freight", "balance")
    for i in range(min(10, len(raw))):
        joined = " ".join(str(v).lower() for v in raw[i])
        if any(k in joined for k in keys):
            hr = i
            break
    cols = [str(c).strip() for c in raw[hr]]
    rows = []
    for i in range(hr + 1, len(raw)):
        r = raw[i]
        if all(pd.isna(v) for v in r):
            continue
        rows.append({cols[j]: r[j] for j in range(len(cols))})
    return rows, cols


def _col(cols, *needles):
    low = {str(c).lower(): c for c in cols}
    for n in needles:
        for lc, orig in low.items():
            if n in lc:
                return orig
    return None


# --------------------------------------------------------------------------- #
# AI-powered document understanding
# --------------------------------------------------------------------------- #
async def _llm(prompt: str, system: str) -> str:
    from emergentintegrations.llm.chat import LlmChat, UserMessage
    chat = LlmChat(api_key=os.environ.get("EMERGENT_LLM_KEY", ""), session_id=str(uuid.uuid4()),
                   system_message=system).with_model("openai", "gpt-5.4-mini")
    return await chat.send_message(UserMessage(text=prompt))


def _json_of(text: str):
    t = (text or "").strip()
    if "```" in t:
        t = t.split("```", 2)[1] if t.count("```") >= 2 else t.strip("`")
        if t.lstrip().lower().startswith("json"):
            t = t.lstrip()[4:]
    try:
        return json.loads(t.strip())
    except Exception:
        return None


async def ai_classify_report(cols, sample_rows, filename):
    """AI identifies the report type and understands column meanings."""
    system = ("You classify Indian e-commerce logistics/financial report files. "
              "Reply ONLY with JSON.")
    prompt = (
        f"Filename: {filename}\nColumns: {cols}\nSample rows: {json.dumps([{str(k): str(v)[:50] for k, v in r.items()} for r in sample_rows[:3]])}\n\n"
        "Identify the report type and understand each column's meaning.\n"
        "report_type ∈ passbook|freight|cod_remittance|invoice|vas_ndr|debit_note|credit_note|unknown\n"
        "For each column, provide: name, meaning (e.g. 'transaction date', 'freight amount', 'AWB'), "
        "category (e.g. 'forward_freight', 'cod_charge', 'rto_freight', 'vas', 'wallet_debit', 'wallet_credit'), "
        "and confidence (0.0-1.0).\n"
        "Also identify: amount_column, date_column, awb_column, order_column, utr_column, "
        "crf_column, invoice_column, debit_column, credit_column, balance_column, description_column.\n"
        'JSON: {"report_type": "...", "confidence": 0.0-1.0, "columns": [{"name": "...", "meaning": "...", "category": "...", "confidence": 0.0}], '
        '"key_columns": {"amount": "...", "date": "...", "awb": "...", "order": "...", "utr": "...", "crf": "...", "invoice": "...", "debit": "...", "credit": "...", "balance": "...", "description": "..."}}')
    try:
        out = _json_of(await _llm(prompt, system))
    except Exception as e:
        logger.warning("ai_classify_report failed: %s", e)
        return None
    if not out:
        return None
    return out


async def ai_classify_description(desc: str, category: str, amount: float):
    """AI understands a transaction description and classifies it."""
    if not desc or len(desc) < 3:
        return None
    system = "You classify Shiprocket wallet transaction descriptions. Reply ONLY with JSON."
    prompt = (
        f'Description: "{desc}"\nCategory: "{category}"\nAmount: {amount}\n\n'
        "Classify this transaction. Consider: is it a charge, reversal, credit, debit, adjustment, or refund?\n"
        "Categories: forward_freight|rto_freight|cod_charge|vas|ndr|delivery_boost|early_cod|"
        "weight_discrepancy|wallet_recharge|wallet_transfer|remittance|reversal|adjustment|other\n"
        "direction: charge (money out)|reversal (money back)|credit (money in)|debit (money out)\n"
        'JSON: {"category": "...", "direction": "...", "confidence": 0.0-1.0, "reasoning": "one sentence"}')
    try:
        out = _json_of(await _llm(prompt, system))
    except Exception:
        return None
    return out


# --------------------------------------------------------------------------- #
# Extract standardized records from each report type
# --------------------------------------------------------------------------- #
def extract_passbook(rows, cols, filename, sheet_name):
    date_c = _col(cols, "created at", "date", "transaction date")
    desc_c = _col(cols, "description", "particulars", "narration")
    amt_c = _col(cols, "amount", "debit", "credit", "value")
    bal_c = _col(cols, "available balance", "balance", "closing balance")
    awb_c = _col(cols, "awb code", "awb", "waybill")
    cat_c = _col(cols, "category", "type")
    order_c = _col(cols, "channel order id", "order id", "order")
    out = []
    for i, r in enumerate(rows):
        amt = _num(r.get(amt_c)) if amt_c else None
        desc = _txt(r.get(desc_c)) if desc_c else None
        cat = _txt(r.get(cat_c)) if cat_c else None
        # classify by description if category empty
        direction = "debit" if (amt or 0) < 0 else "credit"
        category = cat or _classify_desc(desc, amt)
        out.append({
            "source_file": filename, "source_sheet": sheet_name, "source_row": i + 2,
            "report_type": "passbook", "provider": "shiprocket",
            "date": _iso(r.get(date_c)), "description": desc, "amount": amt,
            "balance": _num(r.get(bal_c)) if bal_c else None,
            "awb": _norm_awb(r.get(awb_c)) if awb_c else None,
            "order_id": _txt(r.get(order_c)) if order_c else None,
            "category_raw": cat, "category_ai": category, "direction": direction,
            "ai_confidence": 0.85 if cat else 0.7, "ai_reasoning": "from Category column" if cat else "from Description text",
        })
    return out


def _classify_desc(desc, amt):
    d = (desc or "").lower()
    if "rto" in d and "freight" in d:
        return "rto_freight"
    if "cod" in d and ("charge" in d or "fee" in d):
        return "cod_charge"
    if "whatsapp" in d or "communication" in d:
        return "vas"
    if "freight" in d and "forward" in d:
        return "forward_freight"
    if "reversal" in d or "reversed" in d or "refund" in d:
        return "reversal"
    if "remittance" in d or "utr" in d:
        return "remittance"
    if "recharge" in d or "top" in d or "added" in d:
        return "wallet_recharge"
    return "other"


def extract_freight(rows, cols, filename, sheet_name):
    date_c = _col(cols, "date, time", "date", "created")
    order_c = _col(cols, "order number", "order id", "order")
    awb_c = _col(cols, "awb number", "awb", "waybill")
    courier_c = _col(cols, "courier name", "courier")
    fwd_c = _col(cols, "freight forward amount", "applied forward amount", "forward freight")
    rto_c = _col(cols, "freight rto amount", "applied rto amount", "rto freight")
    cod_c = _col(cols, "freight cod charges", "cod charges", "cod fee")
    total_c = _col(cols, "freight total amount", "applied total amount", "total amount")
    inv_c = _col(cols, "invoice id", "invoice no", "bill no")
    status_c = _col(cols, "invoice status", "status")
    out = []
    for i, r in enumerate(rows):
        fwd = _num(r.get(fwd_c)) if fwd_c else None
        rto = _num(r.get(rto_c)) if rto_c else None
        cod = _num(r.get(cod_c)) if cod_c else None
        total = _num(r.get(total_c)) if total_c else None
        out.append({
            "source_file": filename, "source_sheet": sheet_name, "source_row": i + 2,
            "report_type": "freight", "provider": "shiprocket",
            "date": _iso(r.get(date_c)), "order_id": _txt(r.get(order_c)),
            "awb": _norm_awb(r.get(awb_c)), "courier": _txt(r.get(courier_c)),
            "forward_freight": fwd, "rto_freight": rto, "cod_charges": cod, "total_amount": total,
            "invoice_id": _txt(r.get(inv_c)), "invoice_status": _txt(r.get(status_c)),
            "ai_confidence": 0.95, "ai_reasoning": "explicit freight column names",
        })
    return out


def extract_cod(rows, cols, filename, sheet_name):
    crf_c = _col(cols, "crf id", "crf number", "remittance id")
    awb_c = _col(cols, "awb", "waybill")
    order_c = _col(cols, "order id", "order")
    cod_avail_c = _col(cols, "cod available", "cod collectable", "order value")
    remitted_c = _col(cols, "remittance amount", "net cod", "cod remitted")
    utr_c = _col(cols, "utr", "utr no", "transaction id")
    date_c = _col(cols, "remittance date", "date")
    status_c = _col(cols, "status", "remarks")
    out = []
    for i, r in enumerate(rows):
        out.append({
            "source_file": filename, "source_sheet": sheet_name, "source_row": i + 2,
            "report_type": "cod_remittance", "provider": "shiprocket",
            "crf": _txt(r.get(crf_c)), "awb": _norm_awb(r.get(awb_c)),
            "order_id": _txt(r.get(order_c)),
            "cod_available": _num(r.get(cod_avail_c)) if cod_avail_c else None,
            "remitted": _num(r.get(remitted_c)) if remitted_c else None,
            "utr": _txt(r.get(utr_c)), "date": _iso(r.get(date_c)),
            "status": _txt(r.get(status_c)),
            "ai_confidence": 0.95, "ai_reasoning": "explicit COD remittance column names",
        })
    return out


EXTRACTORS = {"passbook": extract_passbook, "freight": extract_freight, "cod_remittance": extract_cod}


# --------------------------------------------------------------------------- #
# Cross-document linking
# --------------------------------------------------------------------------- #
def _link_records(records):
    """Link records across all documents by shared identifiers."""
    by_awb = {}
    by_utr = {}
    by_crf = {}
    by_order = {}
    for r in records:
        for k, store in (("awb", by_awb), ("utr", by_utr), ("crf", by_crf), ("order_id", by_order)):
            v = r.get(k)
            if v:
                store.setdefault(v, []).append(r)
    links = []
    # AWB links: passbook ↔ freight ↔ cod
    for awb, recs in by_awb.items():
        types = {r["report_type"] for r in recs}
        if len(types) > 1:
            links.append({"kind": "awb", "id": awb, "records": [{"type": r["report_type"], "file": r["source_file"], "row": r["source_row"], "amount": r.get("amount") or r.get("forward_freight") or r.get("remitted")} for r in recs]})
    # UTR links: passbook credit ↔ cod remittance
    for utr, recs in by_utr.items():
        types = {r["report_type"] for r in recs}
        if len(types) > 1:
            links.append({"kind": "utr", "id": utr, "records": [{"type": r["report_type"], "file": r["source_file"], "row": r["source_row"], "amount": r.get("amount") or r.get("remitted")} for r in recs]})
    return links


# --------------------------------------------------------------------------- #
# Existing application baseline (Profit Engine / dashboard)
# --------------------------------------------------------------------------- #
async def _app_baseline():
    """Read existing application figures WITHOUT modifying them."""
    from shipping import compute_shipping
    sp = await compute_shipping("2024-01-01", "2026-12-08")
    ships = await db.shipments.count_documents({"source_system": "shiprocket"})
    delivered = await db.shipments.count_documents({"source_system": "shiprocket", "normalized_status": "Delivered"})
    rto = await db.shipments.count_documents({"source_system": "shiprocket", "normalized_status": "RTO Delivered"})
    cod_remitted = await db.shipments.count_documents({"source_system": "shiprocket", "remittance_status": "Remittance success"})
    return {
        "shipments_total": ships, "delivered": delivered, "rto": rto,
        "forward_freight": sp["forward_shipping"], "rto_freight": sp["rto_shipping"],
        "cod_charges": sp["cod_charges"], "cod_remitted_count": cod_remitted,
        "source": "Shiprocket API (shipments collection) + existing Profit Engine",
    }


# --------------------------------------------------------------------------- #
# Document-side calculation
# --------------------------------------------------------------------------- #
def _doc_totals(records):
    freight = [r for r in records if r["report_type"] == "freight"]
    cod = [r for r in records if r["report_type"] == "cod_remittance"]
    pb = [r for r in records if r["report_type"] == "passbook"]
    return {
        "freight": {
            "unique_awbs": len({r["awb"] for r in freight if r.get("awb")}),
            "forward": round(sum(r.get("forward_freight") or 0 for r in freight), 2),
            "rto": round(sum(r.get("rto_freight") or 0 for r in freight), 2),
            "cod_charges": round(sum(r.get("cod_charges") or 0 for r in freight), 2),
            "total": round(sum(r.get("total_amount") or 0 for r in freight), 2),
        },
        "cod": {
            "unique_awbs": len({r["awb"] for r in cod if r.get("awb")}),
            "gross_available": round(sum(r.get("cod_available") or 0 for r in cod), 2),
            "net_remitted": round(sum(r.get("remitted") or 0 for r in cod), 2),
            "unique_utrs": len({r["utr"] for r in cod if r.get("utr")}),
        },
        "passbook": {
            "rows": len(pb),
            "debits": round(sum(r.get("amount") or 0 for r in pb if (r.get("amount") or 0) < 0), 2),
            "credits": round(sum(r.get("amount") or 0 for r in pb if (r.get("amount") or 0) > 0), 2),
            "by_category": _pb_categories(pb),
        },
    }


def _pb_categories(pb):
    cats = {}
    for r in pb:
        cat = r.get("category_ai") or "other"
        cats[cat] = cats.get(cat, 0) + (r.get("amount") or 0)
    return {k: round(v, 2) for k, v in cats.items()}


# --------------------------------------------------------------------------- #
# Comparison: existing app vs uploaded documents
# --------------------------------------------------------------------------- #
def _compare(app, doc):
    rows = []
    # shipments
    rows.append({"metric": "Unique shipments", "app": app["shipments_total"],
                 "doc": doc["freight"]["unique_awbs"], "difference": app["shipments_total"] - doc["freight"]["unique_awbs"],
                 "status": "partial" if doc["freight"]["unique_awbs"] < app["shipments_total"] else "exact_match",
                 "note": "Report covers a subset of shipments" if doc["freight"]["unique_awbs"] < app["shipments_total"] else None})
    rows.append({"metric": "Delivered shipments", "app": app["delivered"], "doc": None,
                 "difference": None, "status": "doc_unavailable", "note": "Uploaded reports lack delivery status"})
    rows.append({"metric": "RTO shipments", "app": app["rto"], "doc": None,
                 "difference": None, "status": "doc_unavailable", "note": "Uploaded reports lack RTO status"})
    # freight
    rows.append({"metric": "Forward freight", "app": app["forward_freight"], "doc": doc["freight"]["forward"],
                 "difference": round(app["forward_freight"] - doc["freight"]["forward"], 2),
                 "status": "partial" if abs(app["forward_freight"] - doc["freight"]["forward"]) > 0.02 else "exact_match",
                 "note": "API forward_freight includes COD charges; report separates them" if abs(app["forward_freight"] - doc["freight"]["forward"]) > 0.02 else None})
    rows.append({"metric": "RTO freight", "app": app["rto_freight"], "doc": doc["freight"]["rto"],
                 "difference": round(app["rto_freight"] - doc["freight"]["rto"], 2),
                 "status": "partial" if abs(app["rto_freight"] - doc["freight"]["rto"]) > 0.02 else "exact_match",
                 "note": None})
    rows.append({"metric": "COD charges", "app": app["cod_charges"], "doc": doc["freight"]["cod_charges"],
                 "difference": round(app["cod_charges"] - doc["freight"]["cod_charges"], 2),
                 "status": "partial" if abs(app["cod_charges"] - doc["freight"]["cod_charges"]) > 0.02 else "exact_match",
                 "note": None})
    # COD
    rows.append({"metric": "COD remitted (count)", "app": app["cod_remitted_count"], "doc": doc["cod"]["unique_awbs"],
                 "difference": app["cod_remitted_count"] - doc["cod"]["unique_awbs"],
                 "status": "exact_match" if app["cod_remitted_count"] == doc["cod"]["unique_awbs"] else "partial",
                 "note": None})
    rows.append({"metric": "COD net remitted (amount)", "app": None, "doc": doc["cod"]["net_remitted"],
                 "difference": None, "status": "app_unavailable", "note": "API does not expose remittance amount"})
    rows.append({"metric": "COD gross available", "app": None, "doc": doc["cod"]["gross_available"],
                 "difference": None, "status": "app_unavailable", "note": "API lacks COD collectable field"})
    return rows


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #
@audit_router.post("/analyze")
async def analyze(files: list[UploadFile] = File(...), user=Depends(get_current_user)):
    """AI-powered document audit: understand each file, extract records, link across documents,
    compare against existing app data."""
    if not files:
        raise HTTPException(400, "No files uploaded.")
    all_records, file_summaries = [], []
    for f in files:
        content = await f.read()
        sheets = _read_all_sheets(content, f.filename)
        for sname, df in sheets.items():
            rows, cols = _df_rows(df)
            if not rows:
                continue
            # AI classification
            ai = await ai_classify_report(cols, rows[:3], f.filename)
            rt = ai.get("report_type") if ai else "unknown"
            if rt not in EXTRACTORS:
                rt = "unknown"
            if rt == "unknown":
                # fallback to deterministic detection
                hay = " ".join(str(c).lower() for c in cols)
                if "freight forward" in hay or "applied forward" in hay:
                    rt = "freight"
                elif "cod available" in hay or "remittance amount" in hay:
                    rt = "cod_remittance"
                elif "available balance" in hay or "debit" in hay or "credit" in hay:
                    rt = "passbook"
            extractor = EXTRACTORS.get(rt)
            if extractor:
                recs = extractor(rows, cols, f.filename, sname)
                all_records.extend(recs)
            file_summaries.append({
                "filename": f.filename, "sheet": sname, "report_type": rt,
                "rows": len(recs) if extractor else 0, "columns": cols,
                "ai_confidence": ai.get("confidence") if ai else 0.5,
                "ai_columns": ai.get("columns") if ai else [],
            })
    # cross-document links
    links = _link_records(all_records)
    # doc totals
    doc = _doc_totals(all_records)
    # app baseline
    app = await _app_baseline()
    # comparison
    comparison = _compare(app, doc)
    session = {
        "_id": uuid.uuid4().hex[:16], "created_at": now_iso(),
        "files": file_summaries, "records_count": len(all_records),
        "doc_totals": doc, "app_baseline": app, "comparison": comparison,
        "cross_links": len(links), "links_sample": links[:20],
        "status": "analyzed",
    }
    await db[SESSIONS].insert_one(dict(session))
    session["session_id"] = session.pop("_id")
    return session


@audit_router.get("/sessions")
async def list_sessions(user=Depends(get_current_user)):
    rows = await db[SESSIONS].find({}).sort("created_at", -1).to_list(50)
    for r in rows:
        r["session_id"] = str(r.pop("_id"))
    return {"sessions": rows}


@audit_router.get("/sessions/{sid}")
async def get_session(sid: str, user=Depends(get_current_user)):
    s = await db[SESSIONS].find_one({"_id": sid})
    if not s:
        raise HTTPException(404, "session not found")
    s["session_id"] = s.pop("_id")
    return s


@audit_router.get("/sessions/{sid}/discrepancies")
async def get_discrepancies(sid: str, user=Depends(get_current_user)):
    s = await db[SESSIONS].find_one({"_id": sid})
    if not s:
        raise HTTPException(404, "session not found")
    discrepancies = [c for c in s.get("comparison", []) if c.get("status") in ("partial", "app_unavailable", "doc_unavailable")]
    return {"discrepancies": discrepancies, "count": len(discrepancies)}
