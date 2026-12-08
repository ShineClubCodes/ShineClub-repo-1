"""ShineClub Unified Reconciliation Engine — cross-source shipment/financial graph.

Connects every uploaded report (freight, COD, passbook, VAS/NDR, invoices, debit/credit
notes) with every other report AND with live Shiprocket API data, producing ONE canonical
shipment-level dataset + consolidated financial totals. Reports and API are independent
evidence sources — the engine links them by AWB/UTR/CRF/order-ID, never by amount alone.

Guarantees (user-locked):
  * COD collectable value ≠ actual COD cash received (separate fields, never merged).
  * Wallet recharge is a cash movement, never an expense.
  * No financial posting without explicit approval — this engine only EVIDENCES and
    RECONCILES; the existing unified ledger + approval workflow own the postings.
  * Missing fields stay None (never fabricated to 0). Provider isolation enforced.
"""
import asyncio
import io
import json
import logging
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
recon_router = APIRouter(prefix="/recon", tags=["reconciliation"])

SESSIONS = "recon_sessions"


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
    """Normalize AWB: strip trailing .0 only for purely numeric values (Excel float artifact)."""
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


# --------------------------------------------------------------------------- #
# File reading (all sheets, corruption-tolerant .xls)
# --------------------------------------------------------------------------- #
def _read_all_sheets(content: bytes, filename: str):
    """→ {sheet_name: DataFrame} preserving every sheet."""
    name = (filename or "").lower()
    try:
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
        # csv
        try:
            return {"Sheet1": pd.read_csv(io.BytesIO(content), encoding="utf-8")}
        except UnicodeDecodeError:
            return {"Sheet1": pd.read_csv(io.BytesIO(content), encoding="latin1")}
    except UnicodeDecodeError:
        return {"Sheet1": pd.read_csv(io.BytesIO(content), encoding="latin1")}


def _df_rows(df: pd.DataFrame, header_row: int = 0):
    """DataFrame → list of row dicts with original column names."""
    if df is None or df.empty:
        return [], []
    hr = header_row
    # detect header row: first row containing report keywords
    keys = ("awb", "order", "amount", "date", "utr", "remittance", "charge", "id", "debit", "credit", "cod", "freight")
    for i in range(min(10, len(df))):
        joined = " ".join(str(v).lower() for v in df.iloc[i].tolist())
        if any(k in joined for k in keys):
            hr = i
            break
    cols = [str(c).strip() for c in df.iloc[hr].tolist()]
    rows = []
    for i in range(hr + 1, len(df)):
        r = df.iloc[i]
        if r.isna().all():
            continue
        rows.append({cols[j]: r.iloc[j] for j in range(len(cols))})
    return rows, cols


def _col(cols, *needles):
    low = {str(c).lower(): c for c in cols}
    for n in needles:
        for lc, orig in low.items():
            if n in lc:
                return orig
    return None


# --------------------------------------------------------------------------- #
# Report-type classification + row extraction
# --------------------------------------------------------------------------- #
REPORT_TYPES = {
    "freight":   {"keys": ("forward freight", "freight charges", "shipping charges", "courier charge", "freight charge"),
                  "fields": {"awb": ("awb", "waybill"), "amount": ("freight", "forward freight", "shipping charges", "courier charge"),
                             "order": ("order id", "order_id", "channel order"), "courier": ("courier", "courier name"),
                             "rto": ("rto freight", "reverse freight", "rto charge", "return freight"),
                             "other": ("other charges", "vas", "ndr", "weight discrepancy")}},
    "cod":       {"keys": ("cod available", "remittance amount", "cod remitted", "crf id", "remittance date"),
                  "fields": {"awb": ("awb", "waybill"), "crf": ("crf id", "crf number", "remittance id"),
                             "cod_available": ("cod available", "cod collectable", "order value", "cod amount"),
                             "remitted": ("remittance amount", "net cod", "cod remitted", "remitted"),
                             "utr": ("utr", "utr no", "transaction id"), "date": ("remittance date", "date"),
                             "status": ("status", "remarks"), "freight_deduct": ("freight charges from cod", "freight from cod"),
                             "early_cod": ("early cod charges", "early cod"), "rto_reversal": ("rto reversal amount"),
                             "adjusted": ("adjusted amount", "total_adjusted_amt")}},
    "passbook":  {"keys": ("opening balance", "closing balance", "debit", "credit", "passbook", "wallet"),
                  "fields": {"date": ("date", "transaction date"), "desc": ("description", "particulars", "narration"),
                             "debit": ("debit", "debit amount", "withdrawal"), "credit": ("credit", "credit amount", "deposit"),
                             "balance": ("balance", "closing balance", "opening balance"), "awb": ("awb", "waybill"),
                             "utr": ("utr", "reference", "transaction id")}},
    "invoice":   {"keys": ("invoice", "tax invoice", "gst", "igst", "cgst", "sgst", "bill"),
                  "fields": {"invoice_no": ("invoice no", "invoice number", "bill no"), "date": ("invoice date", "date"),
                             "amount": ("total", "amount", "invoice amount", "gross"), "gst": ("gst", "igst", "cgst", "sgst", "tax"),
                             "awb": ("awb", "waybill")}},
    "vas_ndr":   {"keys": ("vas", "ndr", "value added", "non delivery", "delivery boost", "early cod", "weight discrepancy"),
                  "fields": {"awb": ("awb", "waybill"), "amount": ("amount", "charge", "fee"), "desc": ("description", "charge type", "service"),
                             "date": ("date", "charge date")}},
}


def classify_report(cols, sample_rows, filename):
    hay = " ".join(str(c).lower() for c in cols) + " " + (filename or "").lower()
    # passbook takes priority if it has debit/credit columns (regardless of balance)
    if "debit" in hay and "credit" in hay:
        return "passbook"
    scores = {}
    for rt, cfg in REPORT_TYPES.items():
        s = sum(1 for k in cfg["keys"] if k in hay)
        if s:
            scores[rt] = s
    return max(scores, key=scores.get) if scores else "unknown"


def extract_rows(rows, cols, report_type, filename, sheet_name):
    """Extract normalized records from a report's rows."""
    cfg = REPORT_TYPES.get(report_type, {}).get("fields", {})
    out = []
    for i, r in enumerate(rows):
        get = lambda f: _col(cols, *cfg.get(f, ())) and _txt(r.get(_col(cols, *cfg.get(f, ()))))
        num = lambda f: _col(cols, *cfg.get(f, ())) and _num(r.get(_col(cols, *cfg.get(f, ()))))
        rec = {
            "source_file": filename, "source_sheet": sheet_name, "source_row": i + 2,
            "report_type": report_type, "provider": "shiprocket",
            "awb": _norm_awb(get("awb")), "order_id": get("order"), "crf": get("crf"),
            "utr": get("utr"), "invoice_no": get("invoice_no"),
            "date": _iso(get("date")), "courier": get("courier"),
            "amount": num("amount"), "cod_available": num("cod_available"),
            "remitted": num("remitted"), "freight": num("amount") if report_type == "freight" else None,
            "rto_freight": num("rto"), "other_charges": num("other"),
            "freight_deduct": num("freight_deduct"), "early_cod": num("early_cod"),
            "rto_reversal": num("rto_reversal"), "adjusted": num("adjusted"),
            "debit": num("debit"), "credit": num("credit"), "balance": num("balance"),
            "gst": num("gst"), "status": get("status"), "description": get("desc"),
        }
        out.append({k: v for k, v in rec.items() if v is not None})
    return out


# --------------------------------------------------------------------------- #
# Shiprocket API data (existing shipments collection)
# --------------------------------------------------------------------------- #
async def _api_shipments():
    """Existing live Shiprocket API data — independent evidence source."""
    ships = await db.shipments.find({"source_system": "shiprocket"},
                                    {"awb_number": 1, "external_id": 1, "sr_channel_order_id": 1,
                                     "order_value": 1, "forward_freight": 1, "rto_freight": 1,
                                     "cod_fee": 1, "is_cod": 1, "normalized_status": 1,
                                     "courier_name": 1, "remittance_status": 1, "remittance_date": 1,
                                     "remittance_utr": 1, "delivered_date": 1, "rto_delivered_date": 1}).to_list(300000)
    by_awb = {}
    for s in ships:
        a = _norm_awb(s.get("awb_number"))
        if a:
            by_awb[a] = s
    return ships, by_awb


# --------------------------------------------------------------------------- #
# Reconciliation graph: link every record to its shipment/batch
# --------------------------------------------------------------------------- #
def _link_records(records, api_by_awb):
    """Link each record to a shipment (by AWB) and batch (by UTR/CRF)."""
    shipments = {}   # awb → canonical shipment record
    batches = {}     # utr|crf → batch
    for r in records:
        awb = r.get("awb")
        if awb and awb in api_by_awb:
            ship = api_by_awb[awb]
            key = f"shiprocket:{awb}"
            if key not in shipments:
                shipments[key] = {
                    "awb": awb, "order_id": ship.get("sr_channel_order_id"), "external_id": ship.get("external_id"),
                    "courier": ship.get("courier_name"), "status": ship.get("normalized_status"),
                    "order_value": ship.get("order_value"), "is_cod": ship.get("is_cod"),
                    "api_forward_freight": ship.get("forward_freight"), "api_rto_freight": ship.get("rto_freight"),
                    "api_cod_fee": ship.get("cod_fee"), "api_remittance_status": ship.get("remittance_status"),
                    "api_remittance_date": ship.get("remittance_date"), "api_remittance_utr": ship.get("remittance_utr"),
                    "api_delivered_date": ship.get("delivered_date"), "api_rto_delivered_date": ship.get("rto_delivered_date"),
                    "sources": [], "report_evidence": [],
                }
            shipments[key]["sources"].append(f"{r['source_file']}:{r['source_sheet']}:{r['source_row']}")
            shipments[key]["report_evidence"].append(r)
        # batch link (UTR or CRF)
        for bk in ("utr", "crf"):
            bv = r.get(bk)
            if bv:
                bkey = f"{bk}:{bv}"
                batches.setdefault(bkey, {"id": bv, "kind": bk, "records": [], "awbs": set()})
                batches[bkey]["records"].append(r)
                if awb:
                    batches[bkey]["awbs"].add(awb)
    for b in batches.values():
        b["awbs"] = sorted(b["awbs"])
    return shipments, batches


# --------------------------------------------------------------------------- #
# Consolidated totals
# --------------------------------------------------------------------------- #
def _consolidate(shipments, batches, records):
    """Build the unified financial picture across all sources."""
    ships = list(shipments.values())
    # freight
    fwd = sum((s.get("api_forward_freight") or 0) for s in ships)
    rto = sum((s.get("api_rto_freight") or 0) for s in ships)
    other = sum((s.get("api_cod_fee") or 0) for s in ships)
    # freight from reports (evidence, not double-counted with API)
    rep_fwd = sum((r.get("freight") or 0) for r in records if r.get("freight") and r.get("awb") in shipments)
    # COD
    cod_avail = sum((r.get("cod_available") or 0) for r in records if r.get("cod_available"))
    cod_remitted = sum((r.get("remitted") or 0) for r in records if r.get("remitted"))
    cod_pending = sum((s.get("order_value") or 0) for s in ships
                      if s.get("is_cod") and s.get("api_remittance_status") != "Remittance success")
    # wallet
    wallet_debits = sum((r.get("debit") or 0) for r in records if r.get("debit"))
    wallet_credits = sum((r.get("credit") or 0) for r in records if r.get("credit"))
    # VAS/NDR from passbook descriptions
    vas = sum((r.get("debit") or 0) for r in records
              if r.get("debit") and any(k in (r.get("description") or "").lower()
                                        for k in ("vas", "ndr", "value added", "non delivery", "delivery boost", "early cod", "weight")))
    # GST
    gst = sum((r.get("gst") or 0) for r in records if r.get("gst"))
    return {
        "shipments": {
            "total": len(ships), "delivered": sum(1 for s in ships if "delivered" in (s.get("status") or "")),
            "rto": sum(1 for s in ships if "rto" in (s.get("status") or "")),
            "missing_from_api": sum(1 for r in records if r.get("awb") and r["awb"] not in shipments),
        },
        "freight": {"api_forward": round(fwd, 2), "api_rto": round(rto, 2), "api_other": round(other, 2),
                    "report_forward": round(rep_fwd, 2), "report_gst": round(gst, 2)},
        "cod": {"gross_available": round(cod_avail, 2), "net_remitted": round(cod_remitted, 2),
                "pending": round(cod_pending, 2)},
        "wallet": {"debits": round(wallet_debits, 2), "credits": round(wallet_credits, 2),
                   "net": round(wallet_credits - wallet_debits, 2)},
        "other_charges": {"vas_ndr": round(vas, 2), "gst": round(gst, 2)},
        "batches": {"count": len(batches), "with_utr": sum(1 for b in batches.values() if b["kind"] == "utr")},
    }


# --------------------------------------------------------------------------- #
# API vs report comparison
# --------------------------------------------------------------------------- #
def _compare_api_vs_reports(shipments, records, totals):
    """Metric-by-metric comparison: uploaded report total vs API total."""
    ships = list(shipments.values())
    api_fwd = sum((s.get("api_forward_freight") or 0) for s in ships)
    api_rto = sum((s.get("api_rto_freight") or 0) for s in ships)
    api_cod = sum((s.get("order_value") or 0) for s in ships if s.get("is_cod"))
    api_remitted = sum(1 for s in ships if s.get("api_remittance_status") == "Remittance success")
    rep_fwd = sum((r.get("freight") or 0) for r in records if r.get("freight"))
    rep_cod = sum((r.get("cod_available") or 0) for r in records if r.get("cod_available"))
    rep_remitted = sum((r.get("remitted") or 0) for r in records if r.get("remitted"))
    return [
        {"metric": "Forward freight", "report_total": round(rep_fwd, 2) if rep_fwd else None,
         "api_total": round(api_fwd, 2), "difference": round((rep_fwd or 0) - api_fwd, 2) if rep_fwd else None,
         "status": "exact_match" if rep_fwd and abs(rep_fwd - api_fwd) < 0.02 else ("partial" if rep_fwd else "not_comparable")},
        {"metric": "RTO freight", "report_total": None, "api_total": round(api_rto, 2),
         "difference": None, "status": "not_comparable"},
        {"metric": "COD gross value", "report_total": round(rep_cod, 2) if rep_cod else None,
         "api_total": round(api_cod, 2), "difference": round((rep_cod or 0) - api_cod, 2) if rep_cod else None,
         "status": "partial" if rep_cod else "not_comparable"},
        {"metric": "COD remitted", "report_total": round(rep_remitted, 2) if rep_remitted else None,
         "api_total": f"{api_remitted} shipments (amount not exposed)", "difference": None,
         "status": "api_no_amount"},
        {"metric": "Unique shipments", "report_total": len({r.get("awb") for r in records if r.get("awb")}),
         "api_total": len(ships), "difference": len(ships) - len({r.get("awb") for r in records if r.get("awb")}),
         "status": "exact_match" if len(ships) == len({r.get("awb") for r in records if r.get("awb")}) else "partial"},
    ]


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #
@recon_router.post("/analyze")
async def analyze(files: list[UploadFile] = File(...), user=Depends(get_current_user)):
    """Parse all uploaded reports + live API data, build the unified reconciliation graph."""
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
            rt = classify_report(cols, rows[:3], f.filename)
            recs = extract_rows(rows, cols, rt, f.filename, sname)
            all_records.extend(recs)
            file_summaries.append({"filename": f.filename, "sheet": sname, "report_type": rt,
                                   "rows": len(recs), "columns": cols})
    api_ships, api_by_awb = await _api_shipments()
    shipments, batches = _link_records(all_records, api_by_awb)
    totals = _consolidate(shipments, batches, all_records)
    comparison = _compare_api_vs_reports(shipments, all_records, totals)
    session = {"_id": uuid.uuid4().hex[:16], "created_at": now_iso(), "files": file_summaries,
               "records_count": len(all_records), "shipments": {k: {kk: vv for kk, vv in v.items() if kk != "report_evidence"}
                                                                for k, v in shipments.items()},
               "batches": {k: {**v, "records": len(v["records"])} for k, v in batches.items()},
               "totals": totals, "api_vs_reports": comparison, "status": "analyzed"}
    await db[SESSIONS].insert_one(dict(session))
    session["session_id"] = session.pop("_id")
    return session


@recon_router.get("/sessions")
async def list_sessions(user=Depends(get_current_user)):
    rows = await db[SESSIONS].find({}, {"shipments": 0, "batches": 0}).sort("created_at", -1).to_list(50)
    for r in rows:
        r["session_id"] = str(r.pop("_id"))
    return {"sessions": rows}


@recon_router.get("/sessions/{sid}")
async def get_session(sid: str, user=Depends(get_current_user)):
    s = await db[SESSIONS].find_one({"_id": sid})
    if not s:
        raise HTTPException(404, "session not found")
    s["session_id"] = s.pop("_id")
    return s


@recon_router.get("/sessions/{sid}/shipments")
async def get_shipments(sid: str, limit: int = 500, user=Depends(get_current_user)):
    s = await db[SESSIONS].find_one({"_id": sid})
    if not s:
        raise HTTPException(404, "session not found")
    return {"shipments": list(s["shipments"].values())[:limit]}
