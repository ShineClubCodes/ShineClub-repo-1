"""ShineClub Universal Import Engine — ONE intelligent ingestion/reconciliation pipeline.

Every upload surface in the app (Shiprocket billing, Blitzship financial imports, COD
remittance reconciliation, Razorpay reports, expense sheets) feeds this engine:

    file → sheet/header detection → provider & report-type identification (deterministic
    signatures + AI semantic fallback) → column mapping (remembered per provider/report)
    → row classification → cross-verification against API/webhook/database evidence →
    preview (matched / new / corrections* / conflicts / review / irrelevant) → commit.

User-governed rules (locked in via ask_human):
  * exact duplicates (reliable identity) auto-reconcile and are counted ONCE;
  * EVERY non-duplicate financial correction requires explicit user approval — pending
    corrections never touch the Profit Engine until approved (and are reversible);
  * ambiguous/unmatched records are preserved in a review queue, excluded from
    financial calculations until confirmed;
  * wrong-block uploads are auto-routed to the detected destination (shown in preview).

Financial rows continue into the SAME unified `financial_transactions` ledger and
dedup/version engine (blitzship_billing.commit_transactions) — no parallel accounting.
"""
import hashlib
import io
import json
import logging
import os
import uuid

import pandas as pd
from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile

from auth import get_current_user
from database import db, now_iso

try:
    from storage import put_object
except ImportError:
    put_object = None

logger = logging.getLogger(__name__)
universal_router = APIRouter(prefix="/imports", tags=["universal-imports"])

TXS = "financial_transactions"
MAPS = "import_mappings"
SESSIONS = "import_sessions"
PROVIDERS = ("shiprocket", "blitzship", "razorpay", "expenses", "unknown")

REPORT_TYPES = {
    "shiprocket": ("shipping_charges", "rto_freight", "additional_charges", "cod_remittance",
                   "wallet_billing", "freight_gst", "passbook"),
    "blitzship": ("shipping_charges", "rto_freight", "additional_charges", "cod_remittance",
                  "wallet_billing"),
    "razorpay": ("payments", "settlements", "refunds"),
    "expenses": ("expense_register",),
    "unknown": (),
}

# deterministic signature: provider/report → column-name fragments (lowered, any-hit)
_SIGNATURES = [
    ("razorpay", "payments", ("payment_id", "razorpay_payment_id", "payment id")),
    ("razorpay", "settlements", ("settlement_id", "settlement id", "settlement_utr", "utr no")),
    ("razorpay", "refunds", ("refund_id", "refund id")),
    ("razorpay", "payments", ("card network", "issuer bank", "payment method", "payment_status")),
    ("shiprocket", "passbook", ("passbook", "opening balance", "closing balance", "debit")),
    ("shiprocket", "cod_remittance", ("remittance id", "crf id", "remittance date", "cod remitted", "remittance utr", "cod amount")),
    ("shiprocket", "freight_gst", ("igst", "cgst", "sgst", "gst amount", "tax invoice")),
    ("shiprocket", "rto_freight", ("rto freight", "reverse freight", "rto charge", "return freight")),
    ("shiprocket", "shipping_charges", ("forward freight", "freight", "shipping charges", "courier charge")),
    ("shiprocket", "wallet_billing", ("wallet",)),
    ("expenses", "expense_register", ("paid by", "hamza", "abdullah")),
]
_PROVIDER_HINTS = [("razorpay", ("razorpay", "rzp", "settlement_utr")),
                   ("shiprocket", ("shiprocket", "awb", "courier", "channel order")),
                   ("blitzship", ("blitzship", "waybill"))]

_CONFIDENCE = {"high": 0.85, "medium": 0.6}


# --------------------------------------------------------------------------- #
# File / sheet / header reading
# --------------------------------------------------------------------------- #
def _clean(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    s = str(v)
    return None if s.lower() in ("nan", "nat", "none") else s


def _header_row(raw: pd.DataFrame) -> int:
    keys = ("awb", "order", "amount", "date", "debit", "credit", "utr", "description",
            "payment", "remittance", "charge", "id", "status", "particular", "gst")
    for i in range(min(20, len(raw))):
        joined = " ".join(str(v).lower() for v in raw.iloc[i].tolist())
        if sum(1 for k in keys if k in joined) >= 2:
            return i
    return 0


def _read_excel(content: bytes, filename: str, sheet_name=None):
    """Explicit engine selection: .xls → xlrd, .xlsx/.xlsm → openpyxl. Never guess by content.
    Legacy .xls exports (e.g. Shiprocket COD reports) can have a non-fatal OLE2 FAT-chain quirk
    ('Workbook corruption: seen[..] == 4'); xlrd's ignore_workbook_corruption=True is the
    documented, safe way to parse those — data is still read correctly."""
    name = (filename or "").lower()
    try:
        if name.endswith(".xls"):
            try:
                return pd.read_excel(io.BytesIO(content), sheet_name=sheet_name, header=None, engine="xlrd")
            except Exception as e:
                if "corruption" in str(e).lower() or "seen" in str(e).lower():
                    import xlrd
                    wb = xlrd.open_workbook(file_contents=content, ignore_workbook_corruption=True)
                    if sheet_name is None:
                        return {ws.name: pd.DataFrame([[c.value for c in row] for row in ws.get_rows()]) for ws in wb.sheets()}
                    return pd.DataFrame([[c.value for c in row] for row in wb.sheet_by_name(sheet_name).get_rows()])
                raise
        if name.endswith((".xlsx", ".xlsm")):
            return pd.read_excel(io.BytesIO(content), sheet_name=sheet_name, header=None, engine="openpyxl")
        raise HTTPException(400, f"Unsupported Excel format for '{filename}'. Use .xls, .xlsx or .xlsm.")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(400, f"Could not read Excel file '{filename}': {e}")


def _read_csv(content: bytes):
    try:
        return pd.read_csv(io.BytesIO(content), header=None)
    except UnicodeDecodeError:
        return pd.read_csv(io.BytesIO(content), header=None, encoding="latin1")


def read_file(content: bytes, filename: str) -> dict:
    """→ {sheets: [{name, columns, row_count, header_row, sample, fingerprint}]}.
    Supports csv/xls/xlsm/xlsx, multi-sheet workbooks, leading banner rows."""
    name = (filename or "").lower()
    sheets = []
    if name.endswith((".xlsx", ".xlsm", ".xls")):
        frames = _read_excel(content, filename, sheet_name=None)
    else:
        frames = {"Sheet1": _read_csv(content)}
    for sname, raw in frames.items():
        if raw is None or raw.empty:
            continue
        hr = _header_row(raw)
        df = raw.iloc[hr:].copy()
        df.columns = [str(c).strip() for c in df.iloc[0].tolist()]
        df = df.iloc[1:].dropna(how="all")
        cols = [c for c in df.columns if not c.startswith("Unnamed")]
        sample = [{c: (lambda v: None if v is None else v[:60])(_clean(r.get(c))) for c in cols}
                  for _, r in df.head(8).iterrows()]
        fp = hashlib.sha256(("|".join(sorted(str(c).lower() for c in cols))).encode()).hexdigest()[:16]
        sheets.append({"name": str(sname), "columns": [str(c) for c in cols], "row_count": int(len(df)),
                       "header_row": hr, "sample_rows": sample, "fingerprint": fp})
    if not sheets:
        raise HTTPException(400, "No readable sheets/rows found in the file.")
    return {"sheets": sheets}


def _sheet_frame(content: bytes, filename: str, sheet_name: str, header_row: int) -> pd.DataFrame:
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm", ".xls")):
        raw = _read_excel(content, filename, sheet_name=sheet_name)
    else:
        raw = _read_csv(content)
    df = raw.iloc[header_row:].copy()
    df.columns = [str(c).strip() for c in df.iloc[0].tolist()]
    return df.iloc[1:].dropna(how="all")


# --------------------------------------------------------------------------- #
# Provider / report-type identification (deterministic + AI fallback)
# --------------------------------------------------------------------------- #
def _detect_signature(cols, sample, filename):
    lowered = [str(c).lower() for c in cols]
    hay = " ".join(lowered) + " " + (filename or "").lower()
    hits = []
    for provider, rtype, keys in _SIGNATURES:
        if any(k in hay for k in keys):
            hits.append((provider, rtype, 0.9))
    if hits:
        return hits[0]
    phits = [p for p, keys in _PROVIDER_HINTS if any(k in hay for k in keys)]
    return (phits[0], None, 0.55) if phits else ("unknown", None, 0.2)


def _norm_awb(v):
    """Normalize AWB: strip trailing .0 only for purely numeric values (Excel float artifact)."""
    if v is None:
        return None
    s = str(v).strip().upper()
    if s.replace(".", "").isdigit() and s.endswith(".0"):
        return s[:-2]
    return s or None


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


async def ai_identify(cols, sample_rows, filename):
    """Semantic provider/report identification when deterministic signatures are unsure."""
    if not os.environ.get("EMERGENT_LLM_KEY"):
        return None
    system = ("You classify e-commerce logistics/payment report files for an Indian D2C brand. "
              "Reply ONLY with JSON.")
    prompt = (
        f"Filename: {filename}\nColumns: {cols}\nSample rows: {json.dumps(sample_rows[:5])}\n\n"
        "Identify the provider and report type. provider ∈ shiprocket|blitzship|razorpay|expenses|unknown.\n"
        "report_type ∈ shipping_charges|rto_freight|additional_charges|cod_remittance|wallet_billing|"
        "freight_gst|passbook|payments|settlements|refunds|expense_register|unknown.\n"
        "Also suggest canonical column mapping for fields: awb, order_ref, shopify_order_id, tx_id, "
        "invoice_ref, amount, debit, credit, tx_date, description, category, utr, payment_mode, "
        "cod_amount, freight, rto_charge, cod_fee, courier, weight (map ONLY fields actually present; "
        "value = exact column name from the file).\n"
        'JSON: {"provider": "...", "report_type": "...", "confidence": 0.0-1.0, '
        '"reasoning": "one sentence", "mapping": {...}}')
    try:
        out = _json_of(await _llm(prompt, system))
    except Exception as e:
        logger.warning("ai_identify failed: %s", e)
        return None
    if not out or out.get("provider") not in PROVIDERS:
        return None
    rt = out.get("report_type")
    if rt not in REPORT_TYPES.get(out["provider"], ()) and rt != "unknown":
        rt = None
    return {"provider": out["provider"], "report_type": rt, "confidence": float(out.get("confidence") or 0.5),
            "reasoning": str(out.get("reasoning") or "")[:300], "mapping": out.get("mapping") or {}, "source": "ai"}


async def identify(sheet, filename):
    """→ {provider, report_type, confidence, reasoning, source} — deterministic first, AI fallback."""
    provider, rtype, conf = _detect_signature(sheet["columns"], sheet["sample_rows"], filename)
    if conf >= _CONFIDENCE["high"]:
        return {"provider": provider, "report_type": rtype, "confidence": conf,
                "reasoning": "matched known column signature", "source": "signature"}
    ai = await ai_identify(sheet["columns"], sheet["sample_rows"], filename)
    if ai and ai["confidence"] >= conf:
        return ai
    return {"provider": provider, "report_type": rtype, "confidence": conf,
            "reasoning": "partial column-name match", "source": "signature"}


async def remembered_mapping(provider, report_type, fingerprint):
    doc = await db[MAPS].find_one({"provider": provider, "report_type": report_type})
    if not doc:
        return None
    if fingerprint in (doc.get("fingerprints") or []):
        return doc.get("mapping")
    return None


# --------------------------------------------------------------------------- #
# Cross-verification + preview classification
# --------------------------------------------------------------------------- #
def _dest_block(provider, report_type, filename):
    """The existing upload surface this report routes into."""
    if provider == "shiprocket" and report_type in ("passbook", "freight_gst", "cod_remittance"):
        return {"surface": "shiprocket_billing", "block": report_type}
    if provider in ("shiprocket", "blitzship") and report_type:
        return {"surface": "financial_imports", "block": report_type}
    if provider == "razorpay":
        return {"surface": "razorpay", "block": report_type}
    if provider == "expenses":
        return {"surface": "expenses", "block": "expense_register"}
    return {"surface": None, "block": None}


async def cross_verify(rows, provider):
    """Attach existing-evidence comparison to each parsed row (PURE of writes)."""
    from blitzship_billing import fingerprint
    out = []
    awbs = [r["awb"] for r in rows if r.get("awb")]
    ship_by_awb = {}
    if awbs:
        async for s in db.shipments.find({"awb_number": {"$in": awbs}},
                                         {"awb_number": 1, "forward_freight": 1, "rto_freight": 1,
                                          "cod_fee": 1, "external_id": 1, "sr_channel_order_id": 1,
                                          "source_system": 1}):
            ship_by_awb[s["awb_number"]] = s
    for i, tx in enumerate(rows):
        tx["awb"] = _norm_awb(tx.get("awb"))
        fp = fingerprint(provider, tx["category"], tx.get("awb"), tx.get("order_ref"), tx["amount"],
                         tx.get("tx_date"), tx["direction"], tx.get("description"))
        tx_key = (f"ptx:{provider}:{tx['provider_tx_id']}" if tx.get("provider_tx_id") else
                  f"inv:{provider}:{tx['invoice_ref']}" if tx.get("invoice_ref") else f"fp:{provider}:{fp}")
        existing = await db[TXS].find_one({"tx_key": tx_key, "status": "active"},
                                          {"amount": 1, "tx_date": 1, "direction": 1, "source": 1,
                                           "counted_via": 1, "category": 1})
        ship = ship_by_awb.get(tx.get("awb"))
        api_val = ship.get(tx["category"]) if ship and tx["category"] in ("forward_freight", "rto_freight", "cod_fee") else None
        rec = {"row": i + 1, **tx, "tx_key": tx_key, "fingerprint": fp,
               "matched_shipment": bool(ship), "shipment_external_id": (ship or {}).get("external_id")}
        if existing and existing["amount"] == tx["amount"] and existing.get("tx_date") == tx.get("tx_date") \
                and existing["direction"] == tx["direction"]:
            rec.update(verdict="matched", confidence=0.98,
                       explanation=f"Identical {existing.get('source', 'import')} record already in the ledger "
                                   f"(₹{tx['amount']}, {tx.get('tx_date') or 'undated'}) — counted once.",
                       evidence={"existing": {"source": existing.get("source"), "amount": existing["amount"],
                                              "tx_date": existing.get("tx_date"),
                                              "counted_via": existing.get("counted_via")}})
        elif api_val is not None and abs(api_val - tx["amount"]) < 0.01:
            rec.update(verdict="matched", confidence=0.95,
                       explanation=f"Shiprocket API already carries this {tx['category']} on AWB {tx.get('awb')} "
                                   f"(₹{api_val}) — report becomes additional evidence, never double-counted.",
                       evidence={"api": {"category": tx["category"], "amount": api_val, "awb": tx.get("awb")}})
        elif existing:
            rec.update(verdict="correction", confidence=0.7, requires_approval=True,
                       explanation=f"A {existing.get('source', 'import')} record with the SAME identity exists but "
                                   f"values differ (existing ₹{existing['amount']}/{existing.get('tx_date')} vs "
                                   f"report ₹{tx['amount']}/{tx.get('tx_date')}). Applying needs your approval.",
                       evidence={"existing": {"source": existing.get("source"), "amount": existing["amount"],
                                              "tx_date": existing.get("tx_date")}})
        elif api_val is not None:
            rec.update(verdict="correction", confidence=0.6, requires_approval=True,
                       explanation=f"API value for this charge is ₹{api_val} but the report says ₹{tx['amount']} "
                                   f"on AWB {tx.get('awb')} — possible corrected charge; needs your approval.",
                       evidence={"api": {"category": tx["category"], "amount": api_val, "awb": tx.get("awb")}})
        elif not ship and tx.get("awb"):
            rec.update(verdict="review", confidence=0.4,
                       explanation=f"AWB {tx['awb']} is not in the shipment database — preserved in the review "
                                   "queue and excluded from profit/cash until confirmed.",
                       evidence=None)
        else:
            rec.update(verdict="new", confidence=0.9,
                       explanation="No existing record with this identity — a genuinely new transaction "
                                   "that will enter the unified ledger on commit.",
                       evidence=None)
        out.append(rec)
    return out


def _totals(records):
    t = {"report_amount": round(sum(r["amount"] for r in records), 2)}
    t["already_accounted"] = round(sum(r["amount"] for r in records if r["verdict"] == "matched"), 2)
    t["new_amount"] = round(sum(r["amount"] for r in records if r["verdict"] == "new"), 2)
    t["pending_review"] = round(sum(r["amount"] for r in records if r["verdict"] in ("review", "correction")), 2)
    return t


def _preview_stats(records):
    def n(v):
        return sum(1 for r in records if r["verdict"] == v)
    return {"matched": n("matched"), "new": n("new"), "corrections": n("correction"),
            "conflicts": n("conflict"), "review": n("review"), **_totals(records)}


# --------------------------------------------------------------------------- #
# Razorpay rows (API cross-verified against razorpay_payments)
# --------------------------------------------------------------------------- #
async def _razorpay_rows(df, mapping, report_type):
    def col(r, *keys):
        for k in keys:
            for c in df.columns:
                if k in str(c).lower():
                    v = _clean(r.get(c))
                    if v is not None:
                        return v
        return None
    rows = []
    for _, r in df.iterrows():
        pay_id = col(r, "payment_id", "payment id", "razorpay_payment_id") if report_type != "settlements" \
            else col(r, "settlement_id", "settlement id")
        amt = col(r, "amount", "settled amount", "net amount")
        try:
            amount = round(abs(float(str(amt).replace(",", "").replace("₹", ""))), 2) if amt else None
        except ValueError:
            continue
        if not amount:
            continue
        cat = {"payments": "prepaid_payment", "settlements": "prepaid_settlement",
               "refunds": "refund"}[report_type]
        direction = "debit" if report_type == "refunds" else "credit"
        rows.append({"category": cat, "kind": "charge", "amount": amount, "direction": direction,
                     "awb": None, "order_ref": None, "shopify_order_id": None,
                     "provider_tx_id": pay_id, "invoice_ref": col(r, "utr", "invoice"),
                     "utr": col(r, "utr"), "tx_date": None, "description": col(r, "description", "notes"),
                     "payment_mode": col(r, "method", "payment method"),
                     "cod_amount": None, "courier": None})
    return rows


async def _rz_verify(rows, report_type):
    out = []
    ids = [r["provider_tx_id"] for r in rows if r.get("provider_tx_id")]
    known = set()
    if ids and report_type == "payments":
        async for p in db.razorpay_payments.find({"_id": {"$in": ids}}, {"_id": 1}):
            known.add(p["_id"])
    elif ids and report_type == "settlements":
        async for s in db.razorpay_settlements.find({"_id": {"$in": ids}}, {"_id": 1}):
            known.add(s["_id"])
    for i, tx in enumerate(rows):
        pid = tx.get("provider_tx_id")
        if pid and pid in known:
            out.append({**tx, "row": i + 1, "verdict": "matched", "confidence": 0.98,
                        "explanation": f"Razorpay API already holds {pid} — report is confirming evidence, "
                                       "counted once.",
                        "evidence": {"api": {"razorpay_id": pid}}})
        elif pid:
            out.append({**tx, "row": i + 1, "verdict": "review", "confidence": 0.5,
                        "explanation": f"{pid} is not in the Razorpay API data — preserved for review; "
                                       "excluded from financials until confirmed.",
                        "evidence": None})
        else:
            out.append({**tx, "row": i + 1, "verdict": "review", "confidence": 0.4,
                        "explanation": "No Razorpay payment/settlement ID on this row — cannot verify identity.",
                        "evidence": None})
    return out


# --------------------------------------------------------------------------- #
# Sessions + endpoints
# --------------------------------------------------------------------------- #
@universal_router.post("/analyze")
async def analyze(file: UploadFile = File(...), hint_block: str = Form(None),
                  hint_provider: str = Form(None), user=Depends(get_current_user)):
    """Universal entry: understand the file, route it, cross-verify, and return a full preview.
    Nothing is written to the financial ledger here."""
    from blitzship_billing import detect_columns, parse_rows
    content = await file.read()
    return await _analyze_content(content, file.filename, hint_block, hint_provider, user)


async def _analyze_content(content: bytes, filename: str, hint_block: str, hint_provider: str, user):
    from blitzship_billing import detect_columns, parse_rows
    try:
        parsed = read_file(content, filename)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(400, f"Could not read file: {e}")

    sheet = parsed["sheets"][0]
    ident = await identify(sheet, filename)
    # trust the upload tile's provider when identification is not confident (user chose the block)
    if ident["confidence"] < 0.95 and hint_provider and hint_provider != "unknown":
        provider = hint_provider
    else:
        provider = ident["provider"] if ident["provider"] != "unknown" else (hint_provider or "unknown")
    report_type = ident["report_type"]
    # honour the tile's explicit block when it's a valid destination for the provider
    if hint_block and hint_block in REPORT_TYPES.get(provider, ()):
        block = hint_block
        routed = bool(report_type and report_type != hint_block)
    else:
        dest = _dest_block(provider, report_type, filename)
        routed = bool(hint_block and dest["block"] and dest["block"] != hint_block)
        block = dest["block"] or hint_block

    remembered = await remembered_mapping(provider, report_type, sheet["fingerprint"]) if report_type else None
    mapping = remembered or (ident.get("mapping") if ident.get("source") == "ai" else None) \
        or detect_columns(sheet["columns"])

    df = _sheet_frame(content, filename, sheet["name"], sheet["header_row"])
    records, unsupported = [], None
    if provider == "razorpay":
        if not report_type:
            report_type, dest, block = "payments", _dest_block("razorpay", "payments", filename), "payments"
        rows = await _razorpay_rows(df, mapping, report_type)
        records = await _rz_verify(rows, report_type)
        unsupported = ("Razorpay reports are verified against API payments/settlements for evidence and "
                       "review — settlement figures stay API-authoritative; report-only rows never alter "
                       "cash or profit without your confirmation.")
    elif block in ("freight_gst", "passbook") and provider == "shiprocket":
        import shiprocket_billing as sb
        rows, summary, total = sb._parse(df, block)
        records = [{"row": i + 1, "legacy_row": r, "verdict": "new", "confidence": 0.8,
                    "amount": r.get("amount") or r.get("debit") or r.get("credit") or 0,
                    "description": r.get("description"), "awb": r.get("awb"),
                    "explanation": "Parsed by the Shiprocket billing importer — enters the unified ledger "
                                   "via its existing pipeline on commit.",
                    "evidence": None} for i, r in enumerate(rows)]
        unsupported = None
    elif block in REPORT_TYPES.get(provider, ()):
        rows = parse_rows(df, block, mapping)
        records = await cross_verify(rows, provider)
    else:
        records = []
        unsupported = ("This file could not be matched to any supported import destination. "
                       "Confirm the provider/report mapping below, or upload it from a specific upload block.")

    stats = _preview_stats(records) if records else {"matched": 0, "new": 0, "corrections": 0,
                                                     "conflicts": 0, "review": 0,
                                                     **_totals(records)}
    import base64 as _b64
    session = {"_id": uuid.uuid4().hex[:16], "filename": filename, "created_at": now_iso(),
               "provider": provider, "report_type": report_type, "block": block,
               "hint_block": hint_block, "routed": routed, "identification": ident,
               "sheet": {k: sheet[k] for k in ("name", "columns", "row_count", "fingerprint", "header_row")},
               "sheets": [{k: s[k] for k in ("name", "row_count")} for s in parsed["sheets"]],
               "mapping": mapping, "records": records[:20000], "stats": stats,
               "unsupported_note": unsupported, "status": "previewed",
               "_content": _b64.b64encode(content).decode()}
    import base64 as _b64
    session["_content"] = _b64.b64encode(content).decode()   # for commit-through pipelines
    await db[SESSIONS].insert_one(dict(session))
    session["session_id"] = session.pop("_id")
    session.pop("_content", None)
    session["records"] = records[:200]          # full set stays server-side for commit
    session["records_total"] = stats.get("total", len(records))
    session["stats"]["total_rows"] = sheet["row_count"]
    return {k: v for k, v in session.items()}


@universal_router.post("/commit")
async def commit(session_id: str = Body(...), mapping: dict = Body(None),
                 block: str = Body(None), user=Depends(get_current_user)):
    """Commit a previewed analysis through the destination's EXISTING pipeline.
    Corrections stay pending (never enter the ledger) until approved via /corrections."""
    from blitzship_billing import commit_transactions, parse_rows
    s = await db[SESSIONS].find_one({"_id": session_id})
    if not s:
        raise HTTPException(404, "analysis session not found — re-run analyze")
    if s.get("status") == "committed":
        return {"ok": True, "already_committed": True, "stats": s.get("commit_stats")}
    use_block = block or s.get("block")
    provider = s["provider"]
    use_mapping = mapping or s.get("mapping") or {}

    if use_block in ("freight_gst", "passbook") and provider == "shiprocket":
        # transparently route through the existing Shiprocket billing upload pipeline (same ledger)
        import shiprocket_billing as sb
        from blitzship_billing import emit_shiprocket_upload
        import base64 as _b64
        import_id = uuid.uuid4().hex[:12]
        content = _b64.b64decode(s.get("_content", ""))
        df = _sheet_frame(content, s["filename"], s["sheet"]["name"], s["sheet"]["header_row"])
        rows, summary, total = sb._parse(df, use_block)
        ledger = await emit_shiprocket_upload(use_block, rows, import_id, s["filename"], summary)
        await db[SESSIONS].update_one({"_id": session_id}, {"$set": {"status": "committed",
                                      "commit_stats": ledger, "committed_at": now_iso()}})
        return {"ok": True, "provider": provider, "block": use_block, "import_id": import_id, **ledger,
                "note": "Committed via the existing Shiprocket billing pipeline."}
    if provider == "razorpay":
        await db[SESSIONS].update_one({"_id": session_id}, {"$set": {"status": "committed",
                                      "commit_stats": s["stats"], "committed_at": now_iso()}})
        return {"ok": True, "provider": provider, "block": use_block, **s["stats"],
                "note": "Razorpay report recorded as verification evidence only — no ledger changes."}
    if use_block not in REPORT_TYPES.get(provider, ()):
        raise HTTPException(400, "No destination block resolved for this file.")

    records = s["records"]
    approved_ids = set((s.get("approved_corrections") or []))
    import_id = uuid.uuid4().hex[:12]
    commit_rows, pending = [], 0
    for r in records:
        row = {k: r.get(k) for k in ("category", "kind", "amount", "direction", "awb", "order_ref",
                                     "shopify_order_id", "provider_tx_id", "invoice_ref", "utr",
                                     "tx_date", "description", "payment_mode", "cod_amount", "courier")}
        if r["verdict"] == "correction" and r["row"] not in approved_ids:
            await db[SESSIONS].update_one(
                {"_id": session_id, "records.row": r["row"]},
                {"$set": {"records.$.verdict": "pending_correction", "records.$.import_id": import_id}})
            pending += 1
            continue
        if r["verdict"] == "review":
            row["counted_via"] = "review_only"       # preserved, NEVER counted
            pending += 1
        commit_rows.append(row)
    stats = await commit_transactions(commit_rows, use_block, s["filename"], use_mapping,
                                      provider=provider, import_id=import_id)
    stats["pending_review_or_correction"] = pending
    stats["approved_corrections_applied"] = len(approved_ids)
    # remember the confirmed mapping for future reports from this provider/type
    if s.get("report_type"):
        await db[MAPS].update_one(
            {"provider": provider, "report_type": s["report_type"]},
            {"$set": {"mapping": use_mapping, "confirmed_by": user.get("email"), "updated_at": now_iso()},
             "$addToSet": {"fingerprints": s["sheet"]["fingerprint"]}}, upsert=True)
    await db[SESSIONS].update_one({"_id": session_id},
                                  {"$set": {"status": "committed", "import_id": import_id,
                                            "commit_stats": stats, "committed_at": now_iso()}})
    return {"ok": True, "provider": provider, "block": use_block, "import_id": import_id, **stats}


@universal_router.post("/corrections/{session_id}/decide")
async def decide_correction(session_id: str, row: int = Body(...), approve: bool = Body(...),
                            user=Depends(get_current_user)):
    """Approve/reject a proposed correction. Approval writes a versioned correction through the
    unified engine (original preserved, supersede chain + audit). Rejection keeps the original."""
    from blitzship_billing import commit_transactions
    s = await db[SESSIONS].find_one({"_id": session_id})
    if not s:
        raise HTTPException(404, "session not found")
    rec = next((r for r in s["records"] if r["row"] == row), None)
    if not rec:
        raise HTTPException(404, "record not found")
    if rec["verdict"] not in ("correction", "pending_correction"):
        return {"ok": True, "already_resolved": True, "verdict": rec["verdict"]}
    if approve:
        row_tx = {k: rec.get(k) for k in ("category", "kind", "amount", "direction", "awb", "order_ref",
                                          "shopify_order_id", "provider_tx_id", "invoice_ref", "utr",
                                          "tx_date", "description", "payment_mode", "cod_amount", "courier")}
        stats = await commit_transactions([row_tx], s.get("block") or s.get("report_type") or "wallet_billing",
                                          s["filename"], s.get("mapping") or {}, provider=s["provider"],
                                          import_id=s.get("import_id"), write_import_record=False)
        verdict, info = "correction_applied", stats
    else:
        verdict, info = "correction_rejected", {"rejected": True}
    await db[SESSIONS].update_one({"_id": session_id, "records.row": row},
                                  {"$set": {f"records.$.verdict": verdict,
                                            "records.$.decided_by": user.get("email"),
                                            "records.$.decided_at": now_iso()}})
    return {"ok": True, "verdict": verdict, **({"detail": info} if isinstance(info, dict) else {})}


@universal_router.post("/analyze-batch")
async def analyze_batch(files: list[UploadFile] = File(...), hint_provider: str = Form(None),
                        user=Depends(get_current_user)):
    """Analyze multiple reports in one batch — each file gets its own session + cross-file linking."""
    sessions = []
    for f in files:
        content = await f.read()
        s = await _analyze_content(content, f.filename, None, hint_provider, user)
        sessions.append(s)
    links = _cross_file_links(sessions)
    return {"sessions": sessions, "batch_links": links, "count": len(sessions)}


def _cross_file_links(sessions):
    """Find shared identifiers (AWB, UTR, invoice_ref) across uploaded files."""
    by_key = {}
    for s in sessions:
        for r in s.get("records", []):
            for k in ("awb", "utr", "invoice_ref"):
                v = r.get(k)
                if v:
                    by_key.setdefault(f"{k}:{v}", []).append({"session": s["session_id"],
                                                              "filename": s["filename"],
                                                              "row": r["row"],
                                                              "amount": r.get("amount"),
                                                              "report_type": s.get("report_type")})
    return {k: v for k, v in by_key.items() if len({x["session"] for x in v}) > 1}


@universal_router.post("/commit-batch")
async def commit_batch(session_ids: list = Body(...), user=Depends(get_current_user)):
    """Commit multiple previewed sessions in one batch."""
    results = []
    for sid in session_ids:
        r = await commit(session_id=sid, mapping=None, block=None, user=user)
        results.append({"session_id": sid, **r})
    return {"ok": True, "results": results, "count": len(results)}


@universal_router.get("/sessions")
async def list_sessions(status: str = None, user=Depends(get_current_user)):
    q = {}
    if status:
        q["status"] = status
    rows = await db[SESSIONS].find(q, {"records": 0}).sort("created_at", -1).to_list(200)
    for r in rows:
        r["session_id"] = str(r.pop("_id"))
    return {"sessions": rows}


@universal_router.get("/sessions/{session_id}")
async def get_session(session_id: str, user=Depends(get_current_user)):
    s = await db[SESSIONS].find_one({"_id": session_id})
    if not s:
        raise HTTPException(404, "session not found")
    s["session_id"] = s.pop("_id")
    return s
