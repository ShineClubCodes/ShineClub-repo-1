"""Shiprocket panel-only billing uploads (Phase 25).

Some Shiprocket billing items are NOT exposed by the API (Freight GST / tax invoice,
COD remittance / settlement, passbook / statement ledger). This lets the merchant upload
those panel exports (CSV/XLSX); we parse, store and feed them into the pipeline:
  * freight_gst      -> a labelled "Freight GST" line that reduces Contribution/Net Profit
  * cod_remittance   -> cash reconciliation only (money received; does NOT change profit)
  * passbook         -> stored reference + credit/debit/net summary (no double-count of freight)

Idempotent: re-uploading the same (type, filename) REPLACES that upload; different files of a
type accumulate. Nothing here estimates or fabricates.
"""
import re
import io
import logging

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from bson import ObjectId

from database import db, now_iso
from auth import get_current_user

logger = logging.getLogger(__name__)
billing_router = APIRouter(prefix="/shiprocket/billing", tags=["shiprocket-billing"])
UPLOADS = "shiprocket_billing_uploads"
TYPES = {"freight_gst", "cod_remittance", "passbook"}


def _num(v):
    try:
        s = str(v).replace(",", "").replace("₹", "").replace("Rs", "").strip()
        return float(s) if s not in ("", "-", "nan", "None") else 0.0
    except (TypeError, ValueError):
        return 0.0


def _find(cols, *keys):
    low = {str(c).strip().lower(): c for c in cols}
    for k in keys:
        for lc, orig in low.items():
            if k in lc:
                return orig
    return None


def _read(content, filename):
    name = (filename or "").lower()
    is_csv = name.endswith(".csv")
    def _xl(**kw):
        try:
            engine = "xlrd" if name.endswith(".xls") else "openpyxl"
            return pd.read_excel(io.BytesIO(content), sheet_name=0, engine=engine, **kw)
        except Exception as e:
            if "corruption" in str(e).lower() or "seen" in str(e).lower():
                import xlrd
                ws = xlrd.open_workbook(file_contents=content, ignore_workbook_corruption=True).sheet_by_index(0)
                rows = [[c.value for c in row] for row in ws.get_rows()]
                if not rows:
                    return pd.DataFrame()
                hr = kw.get("header", 0)
                if hr is None:
                    return pd.DataFrame(rows)
                header = [str(c).strip() for c in rows[hr]]
                return pd.DataFrame(rows[hr + 1:], columns=header)
            raise
    read = (lambda **kw: pd.read_csv(io.BytesIO(content), **kw)) if is_csv else _xl
    raw = read(header=None)
    header_row = 0
    for i in range(min(15, len(raw))):
        joined = " ".join(str(v).lower() for v in raw.iloc[i].tolist())
        if any(t in joined for t in ("amount", "gst", "tax", "credit", "debit",
                                     "remittance", "order", "awb", "date", "utr", "cod")):
            header_row = i
            break
    return read(header=header_row)


PASSBOOK_RULES = [  # order matters — first match wins
    ("recharge", ("recharge", "wallet top", "amount added", "added to wallet", "payment received", "credit added")),
    ("gst", ("gst", "igst", "cgst", "sgst", "tax")),
    ("early_cod", ("early cod", "early_cod", "remittance fee", "premium cod", "cod remittance charge", "express remittance")),
    ("delivery_boost", ("delivery boost", "boost")),
    ("ndr", ("ndr", "re-attempt", "reattempt")),
    ("weight", ("weight", "discrepancy", "excess")),
    ("rto", ("rto",)),
    ("cod_charge", ("cod charge", "cod fee", "cod_charges", "cod handling")),
    ("vas", ("vas", "value added", "insurance", "secure shipment", "packaging", "label", "whatsapp", "sms", "call")),
    ("reversal", ("reversal", "reversed", "refund", "credit note", "cancel", "adjust")),
    ("freight", ("freight", "shipping charge", "awb", "forward", "shipment charge", "courier")),
]
PASSBOOK_PROFIT_CATEGORIES = ("vas", "ndr", "delivery_boost", "early_cod", "reversal", "other")


def categorize_passbook(desc: str) -> str:
    d = (desc or "").lower()
    for cat, keys in PASSBOOK_RULES:
        if any(k in d for k in keys):
            return cat
    return "other"


def _iso_date(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    try:
        return pd.to_datetime(v, dayfirst=not re.match(r"^\s*\d{4}[-/]\d{1,2}[-/]\d{1,2}", str(v))).date().isoformat()
    except Exception:
        return str(v)[:10]


def _parse(df, btype):
    cols = list(df.columns)
    df = df.dropna(how="all")
    rows, summary, total = [], {}, 0.0

    if btype == "freight_gst":
        gst_cols = [c for c in cols if any(k in str(c).lower() for k in ("gst", "tax", "igst", "cgst", "sgst"))]
        if not gst_cols:
            amt = _find(cols, "amount", "total")
            gst_cols = [amt] if amt else []
        if not gst_cols:
            raise HTTPException(status_code=400, detail="No GST/tax amount column found in the file.")
        for _, r in df.iterrows():
            g = sum(_num(r.get(c)) for c in gst_cols)
            if g:
                total += g
        summary = {"freight_gst_total": round(total, 2), "columns_used": [str(c) for c in gst_cols], "rows": int(len(df))}

    elif btype == "cod_remittance":
        c_amt = _find(cols, "remittance amount", "net cod", "cod amount", "amount", "net amount", "remitted", "order value", "cod collectable", "total adjusted")
        c_ord = _find(cols, "order id", "order_id", "channel order", "order")
        c_awb = _find(cols, "awb")
        c_utr = _find(cols, "utr", "reference", "transaction id")
        c_dt = _find(cols, "remittance date", "date")
        if not c_amt:
            raise HTTPException(status_code=400, detail="No remittance/COD amount column found.")
        for _, r in df.iterrows():
            a = _num(r.get(c_amt))
            if not a:
                continue
            total += a
            rows.append({"order_id": (str(r.get(c_ord)) if c_ord else None),
                         "awb": (str(r.get(c_awb)) if c_awb else None),
                         "amount": round(a, 2), "utr": (str(r.get(c_utr)) if c_utr else None),
                         "date": (str(r.get(c_dt)) if c_dt else None)})
        summary = {"cod_remitted_total": round(total, 2), "orders": len(rows)}

    else:  # passbook / statement ledger
        c_credit = _find(cols, "credit")
        c_debit = _find(cols, "debit")
        c_amt = _find(cols, "amount")
        c_type = _find(cols, "type", "transaction", "description", "particular", "narration")
        c_dt = _find(cols, "date")
        c_awb = _find(cols, "awb")
        credits = debits = gst = 0.0
        by_cat = {}
        for _, r in df.iterrows():
            cr = _num(r.get(c_credit)) if c_credit else 0.0
            dr = _num(r.get(c_debit)) if c_debit else 0.0
            if not c_credit and not c_debit and c_amt:
                a = _num(r.get(c_amt))
                if a >= 0:
                    cr = a
                else:
                    dr = -a
            if not cr and not dr:
                continue
            credits += cr
            debits += dr
            raw_desc = str(r.get(c_type)) if c_type else ""
            cat = categorize_passbook(raw_desc)
            if cat == "gst":
                gst += (cr + dr)
            b = by_cat.setdefault(cat, {"debit": 0.0, "credit": 0.0, "rows": 0})
            b["debit"] += dr; b["credit"] += cr; b["rows"] += 1
            rows.append({"date": _iso_date(r.get(c_dt)) if c_dt else None, "description": raw_desc[:200],
                         "awb": (str(r.get(c_awb)) if c_awb else None),
                         "debit": round(dr, 2), "credit": round(cr, 2), "category": cat})
        total = round(credits - debits, 2)
        summary = {"credits_total": round(credits, 2), "debits_total": round(debits, 2),
                   "net": total, "gst_in_ledger": round(gst, 2), "rows": int(len(df)),
                   "by_category": {k: {kk: (round(vv, 2) if isinstance(vv, float) else vv) for kk, vv in v.items()}
                                   for k, v in by_cat.items()},
                   "note": "Categorised ledger. Freight/RTO/COD/weight rows reconcile against /shipments (never re-added); "
                           "only VAS/NDR/Delivery-Boost/Early-COD/adjustment categories enter profit."}

    return rows[:5000], summary, round(total, 2)


@billing_router.post("/upload")
async def upload_billing(file: UploadFile = File(...), type: str = Form(...), user=Depends(get_current_user)):
    btype = (type or "").strip().lower()
    if btype not in TYPES:
        raise HTTPException(status_code=400, detail=f"type must be one of {sorted(TYPES)}")
    content = await file.read()
    try:
        df = _read(content, file.filename)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not read file: {e}")
    rows, summary, total = _parse(df, btype)
    # idempotent: same (type, filename) replaces; different files accumulate.
    # Reverse ledger txs of replaced uploads first — replacement must not orphan financial evidence.
    replaced = await db[UPLOADS].find({"type": btype, "filename": file.filename}, {"_id": 1}).to_list(100)
    for old in replaced:
        await db.financial_transactions.update_many(
            {"import_id": f"sr-{old['_id']}", "status": "active"},
            {"$set": {"status": "reversed", "reversed_at": now_iso(),
                      "reversal_reason": "replaced by re-upload of same file"}})
    await db[UPLOADS].delete_many({"type": btype, "filename": file.filename})
    doc = {"type": btype, "filename": file.filename, "uploaded_at": now_iso(),
           "row_count": int(len(df)), "total": total, "summary": summary, "rows": rows}
    res = await db[UPLOADS].insert_one(dict(doc))
    await db.reconciliation_cache.delete_many({})   # so the P&L reflects the new GST immediately
    # Unified ledger: same dedup/version engine as Blitzship + API cross-dedup (never double-counts).
    from blitzship_billing import emit_shiprocket_upload
    ledger = await emit_shiprocket_upload(btype, rows, str(res.inserted_id), file.filename, summary)
    return {"ok": True, "id": str(res.inserted_id), "type": btype, "filename": file.filename,
            "total": total, "summary": summary, "row_count": doc["row_count"], "ledger": ledger}


@billing_router.get("/uploads")
async def list_uploads(user=Depends(get_current_user)):
    rows = await db[UPLOADS].find({}, {"rows": 0}).sort("uploaded_at", -1).to_list(500)
    for r in rows:
        r["id"] = str(r.pop("_id"))
    return {"uploads": rows, "summary": await summary_totals()}


@billing_router.delete("/uploads/{upload_id}")
async def delete_upload(upload_id: str, user=Depends(get_current_user)):
    await db[UPLOADS].delete_one({"_id": ObjectId(upload_id)})
    # reverse the unified-ledger records this upload emitted (audit preserved, never hard-deleted)
    await db.financial_transactions.update_many(
        {"import_id": f"sr-{upload_id}", "status": "active"},
        {"$set": {"status": "reversed", "reversed_at": now_iso(), "reversal_reason": "legacy upload deleted"}})
    await db.reconciliation_cache.delete_many({})
    return {"ok": True}


async def summary_totals():
    async def _sum(btype, key):
        rows = await db[UPLOADS].find({"type": btype}).to_list(1000)
        return round(sum(r.get("total") or 0 for r in rows), 2), len(rows)
    gst, gst_n = await _sum("freight_gst", "freight_gst_total")
    cod, cod_n = await _sum("cod_remittance", "cod_remitted_total")
    pb_rows = await db[UPLOADS].find({"type": "passbook"}).to_list(1000)
    pb_net = round(sum(r.get("total") or 0 for r in pb_rows), 2)
    return {
        "freight_gst_total": gst, "freight_gst_uploads": gst_n,
        "cod_remitted_total": cod, "cod_remittance_uploads": cod_n,
        "passbook_net": pb_net, "passbook_uploads": len(pb_rows),
    }


# ---- helpers consumed by the financial pipeline ----
async def get_freight_gst(start: str = None, end: str = None) -> float:
    """Uploaded Freight GST — a real shipping tax cost fed into the P&L. (Account-level;
    uploads are treated as current totals since Shiprocket tax exports are account-wide.)"""
    rows = await db[UPLOADS].find({"type": "freight_gst"}, {"total": 1}).to_list(1000)
    return round(sum(r.get("total") or 0 for r in rows), 2)


async def get_cod_remitted() -> float:
    rows = await db[UPLOADS].find({"type": "cod_remittance"}, {"total": 1}).to_list(1000)
    return round(sum(r.get("total") or 0 for r in rows), 2)


async def get_passbook_rows(start: str, end: str):
    """Categorised passbook rows in [start, end] (charge/billing date) across all uploads."""
    ups = await db[UPLOADS].find({"type": "passbook"}).to_list(1000)
    out = []
    for u in ups:
        for r in u.get("rows") or []:
            d = r.get("date")
            if d and start <= d <= end:
                out.append({**r, "upload": u.get("filename")})
    return {"uploads": len(ups), "rows": out}
