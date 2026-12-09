"""Blitzship Financial Imports — provider-aware unified financial ledger.

Five upload blocks (shipping_charges / rto_freight / cod_remittance / additional_charges /
wallet_billing) → ONE parser → ONE ledger collection `financial_transactions`.

Blitzship exposes NO financial API (verified) — imports are the financial source of truth.
Design rules (user-specified):
  - identity: provider tx id > invoice/billing ref > fingerprint(provider|category|awb|order_ref|
    amount|date|direction|normalized description) — never AWB+amount alone;
  - same identity + same values → skip (duplicate); same identity + different values → versioned
    CORRECTION (old preserved, supersedes chain); reversals/refunds are entries, never deletions;
  - cross-block + cross-source dedup via the single identity space;
  - unmatched records stay visible in a queue (never discarded); manual match writes an audit note;
  - expense debits only; wallet recharge = cash movement; COD remittance = settlement, never revenue;
  - missing values stay None (Data Unavailable), never 0.
Mappings are format-agnostic (auto-detect + manual override) — unverified against real Blitzship
exports until the user provides samples.
"""
import hashlib
import io
import logging
import re
import uuid

import pandas as pd
from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile
from pymongo import UpdateOne

from auth import get_current_user
from database import db, now_iso

logger = logging.getLogger(__name__)
blitzship_billing_router = APIRouter(prefix="/blitzship/imports", tags=["blitzship-imports"])

TXS = "financial_transactions"
IMPORTS = "blitzship_financial_imports"

TYPES = {"shipping_charges", "rto_freight", "cod_remittance", "additional_charges", "wallet_billing"}
BLOCK_DEFAULT_CATEGORY = {"shipping_charges": "forward_freight", "rto_freight": "rto_freight",
                          "cod_remittance": "cod_remittance", "additional_charges": "other_charge",
                          "wallet_billing": None}
EXPENSE_CATEGORIES = {"forward_freight", "rto_freight", "cod_fee", "ndr_fee", "weight_discrepancy",
                      "handling", "fuel_surcharge", "other_charge", "adjustment"}
CASH_CATEGORIES = {"cod_remittance", "wallet_recharge", "wallet_credit", "refund", "reversal"}

CANONICAL = {
    "awb": ("awb", "waybill", "awb number", "awb no", "tracking id", "tracking number"),
    "order_ref": ("order ref", "order reference", "order id", "order_id", "reference id", "channel order"),
    "shopify_order_id": ("shopify order id", "shopify order", "shopify order number", "shopify"),
    "tx_id": ("transaction id", "txn id", "transaction reference", "transaction no", "ref no", "reference number"),
    "invoice_ref": ("invoice no", "invoice number", "invoice", "bill no", "billing reference"),
    "amount": ("amount", "total", "charge amount", "net amount", "value"),
    "debit": ("debit", "debit amount", "dr"),
    "credit": ("credit", "credit amount", "cr"),
    "tx_date": ("transaction date", "date", "created", "remittance date", "charge date"),
    "description": ("description", "particulars", "narration", "remarks", "type"),
    "category": ("category", "charge type", "fee type", "transaction type"),
    "utr": ("utr", "utr number", "bank reference", "bank ref"),
    "payment_mode": ("payment mode", "payment type", "pay mode"),
    "cod_amount": ("cod amount", "cod collected", "collectable amount", "cod value"),
    "freight": ("forward freight", "freight charges", "freight", "shipping charge", "shipping charges", "courier charge"),
    "rto_charge": ("rto freight", "reverse freight", "rto charges", "rto charge", "return freight"),
    "cod_fee": ("cod fee", "cod charges", "cod handling", "cod handling fee"),
    "courier": ("courier partner", "courier", "carrier"),
    "weight": ("chargeable weight", "charged weight", "weight"),
}

async def _bust_pipeline_cache():
    """Invalidate derived caches that consume shipment/financial data (recomputable, narrow scope)."""
    await db.reconciliation_cache.delete_many({"_id": {"$regex": "^(pop\\||pe\\||ck\\||pe_shopify_orders$)"}})


_RULES = [
    (("reversal", "reversed", "chargeback"), "reversal"),
    (("refund", "credit note"), "refund"),
    (("remittance", "remitted", "cod settlement", "settlement"), "cod_remittance"),
    (("recharge", "top up", "topup", "wallet load", "added to wallet"), "wallet_recharge"),
    (("rto", "reverse", "return freight", "return charge"), "rto_freight"),
    (("cod fee", "cod charge", "cod handling"), "cod_fee"),
    (("weight", "discrepancy", "excess"), "weight_discrepancy"),
    (("ndr",), "ndr_fee"),
    (("handling",), "handling"),
    (("fuel", "surcharge"), "fuel_surcharge"),
    (("freight", "shipping charge", "courier charge", "forward"), "forward_freight"),
    (("adjustment",), "adjustment"),
]


def _num(v):
    if v is None:
        return None
    s = re.sub(r"[^\d.\-]", "", str(v))
    try:
        return float(s) if s not in ("", "-", ".") else None
    except ValueError:
        return None


def _iso(v):
    if v is None or str(v).strip() in ("", "nan", "NaT"):
        return None
    try:
        d = pd.to_datetime(v, dayfirst=not re.match(r"^\s*\d{4}[-/]\d{1,2}[-/]\d{1,2}", str(v)), errors="coerce")
        return None if pd.isna(d) else d.date().isoformat()
    except Exception:
        return None


def _norm_desc(v):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", str(v or "").lower())).strip()[:60]


def categorize(desc: str, block: str) -> str:
    d = str(desc or "").lower()
    for keys, cat in _RULES:
        if any(k in d for k in keys):
            return cat
    return BLOCK_DEFAULT_CATEGORY.get(block) or ("wallet_debit" if block == "wallet_billing" else "other_charge")


def detect_columns(cols):
    """canonical field → best-matching file column (first exact-ish hit)."""
    mapping = {}
    lowered = {str(c).strip().lower(): c for c in cols}
    for field, keys in CANONICAL.items():
        for k in keys:
            if k in lowered:
                mapping[field] = lowered[k]
                break
        else:
            for lc, orig in lowered.items():
                if any(k in lc for k in keys if len(k) > 3):
                    mapping.setdefault(field, orig)
                    break
    return mapping


def fingerprint(provider, category, awb, order_ref, amount, tx_date, direction, desc):
    base = f"{provider}|{category}|{(awb or '').upper()}|{order_ref or ''}|{amount}|{tx_date}|{direction}|{_norm_desc(desc)}"
    return hashlib.sha256(base.encode()).hexdigest()[:24]


def _read(content: bytes, filename: str) -> pd.DataFrame:
    name = (filename or "").lower()
    try:
        if name.endswith(".xls"):
            try:
                return pd.read_excel(io.BytesIO(content), engine="xlrd")
            except Exception as e:
                if "corruption" in str(e).lower() or "seen" in str(e).lower():
                    import xlrd
                    ws = xlrd.open_workbook(file_contents=content, ignore_workbook_corruption=True).sheet_by_index(0)
                    rows = [[c.value for c in row] for row in ws.get_rows()]
                    return pd.DataFrame(rows[1:], columns=[str(c).strip() for c in rows[0]]) if rows else pd.DataFrame()
                raise
        if name.endswith((".xlsx", ".xlsm")):
            return pd.read_excel(io.BytesIO(content), engine="openpyxl")
        return pd.read_csv(io.BytesIO(content))
    except UnicodeDecodeError:
        return pd.read_csv(io.BytesIO(content), encoding="latin1")


def parse_rows(df: pd.DataFrame, block: str, mapping: dict) -> list:
    """File rows → normalized transaction dicts (no DB access). direction: debit=expense/outflow."""
    df = df.dropna(how="all")
    get = lambda r, f: (r.get(mapping[f]) if mapping.get(f) else None)  # noqa: E731
    out = []
    for idx, r in df.iterrows():
        desc = str(get(r, "description") or get(r, "category") or "")[:200]
        cat_col = str(get(r, "category") or "").strip()
        cat = categorize(desc or cat_col, block)
        dr = _num(get(r, "debit"))
        cr = _num(get(r, "credit"))
        amt = _num(get(r, "amount"))
        # block-specific amount columns take precedence for that block's category
        if block == "shipping_charges" and _num(get(r, "freight")) is not None:
            amt, cat = _num(get(r, "freight")), "forward_freight"
        elif block == "rto_freight" and _num(get(r, "rto_charge")) is not None:
            amt, cat = _num(get(r, "rto_charge")), "rto_freight"
        elif block == "additional_charges" and _num(get(r, "cod_fee")) is not None and cat == "other_charge":
            amt, cat = _num(get(r, "cod_fee")), "cod_fee"
        if dr is not None or cr is not None:
            amount = dr if dr is not None else cr
            direction = "debit" if dr is not None else "credit"
        elif amt is not None:
            amount = abs(amt)
            if block in ("cod_remittance",):
                direction = "credit"
            elif cat in ("wallet_recharge", "refund", "reversal", "wallet_credit", "cod_remittance"):
                direction = "credit"
            else:
                direction = "debit"
        else:
            continue
        if not amount:
            continue
        kind = "reversal" if cat in ("reversal", "refund") else "charge"
        _awb = get(r, "awb")
        _awb = (str(int(_awb)) if isinstance(_awb, (int, float)) and float(_awb).is_integer() else str(_awb).strip().upper() or None) if _awb is not None else None
        out.append({
            "category": cat, "kind": kind, "amount": round(float(amount), 2), "direction": direction,
            "awb": _awb,
            "order_ref": (str(get(r, "order_ref")).strip() or None) if get(r, "order_ref") is not None else None,
            "shopify_order_id": (str(get(r, "shopify_order_id")).strip() or None) if get(r, "shopify_order_id") is not None else None,
            "provider_tx_id": (str(get(r, "tx_id")).strip() or None) if get(r, "tx_id") is not None else None,
            "invoice_ref": (str(get(r, "invoice_ref")).strip() or None) if get(r, "invoice_ref") is not None else None,
            "utr": (str(get(r, "utr")).strip() or None) if get(r, "utr") is not None else None,
            "tx_date": _iso(get(r, "tx_date")), "description": desc or None,
            "payment_mode": (str(get(r, "payment_mode")).strip().lower() or None) if get(r, "payment_mode") is not None else None,
            "cod_amount": _num(get(r, "cod_amount")),
            "courier": (str(get(r, "courier")).strip() or None) if get(r, "courier") is not None else None,
        })
    return out


async def commit_transactions(rows: list, block: str, filename: str, mapping: dict, provider: str = "blitzship",
                              import_id: str = None, write_import_record: bool = True) -> dict:
    """Dedup + version + write for ANY provider. Identity is provider-scoped (same AWB/amount on
    different providers = different transactions). Re-running is fully idempotent."""
    import_id = import_id or uuid.uuid4().hex[:12]
    stats = {"import_id": import_id, "rows": len(rows), "inserted": 0, "skipped_duplicates": 0,
             "corrections": 0, "conflicts": 0, "unmatched": 0, "undated": 0}
    ops, audit_rows = [], []
    ship_cache = {}
    now = now_iso()

    async def match_shipment(awb, order_ref):
        key = (awb, order_ref)
        if key not in ship_cache:
            q = {"source_system": provider,
                 "$or": ([{"awb_number": awb}] if awb else []) + ([{"sr_order_id": order_ref}] if order_ref else [])}
            ship_cache[key] = await db.shipments.find_one(q, {"external_id": 1, "sr_channel_order_id": 1}) if q["$or"] else None
        return ship_cache[key]

    sr_ship_charge_cache = {}

    async def sr_api_dedup(tx):
        """CRITICAL cross-source rule (Shiprocket only): the API already imports actual shipment
        charges. A manual row for the same AWB+category+amount is the SAME underlying charge →
        reconciled_duplicate (evidence kept, never counted again). Different amount → conflict."""
        if provider != "shiprocket" or tx["category"] not in ("forward_freight", "rto_freight", "cod_fee") or not tx.get("awb"):
            return None
        awb = tx["awb"]
        if awb not in sr_ship_charge_cache:
            sr_ship_charge_cache[awb] = await db.shipments.find_one(
                {"source_system": "shiprocket", "awb_number": awb},
                {"forward_freight": 1, "rto_freight": 1, "cod_fee": 1})
        s = sr_ship_charge_cache[awb]
        api_val = (s or {}).get(tx["category"])
        if api_val is None:
            return None
        return "reconciled_duplicate" if abs(api_val - tx["amount"]) < 0.01 else "conflict_api"

    for i, tx in enumerate(rows):
        fp = fingerprint(provider, tx["category"], tx["awb"], tx["order_ref"], tx["amount"],
                         tx["tx_date"], tx["direction"], tx["description"])
        tx_key = f"ptx:{provider}:{tx['provider_tx_id']}" if tx.get("provider_tx_id") else \
                 f"inv:{provider}:{tx['invoice_ref']}" if tx.get("invoice_ref") else f"fp:{provider}:{fp}"
        ship = await match_shipment(tx["awb"], tx["order_ref"])
        matched = bool(ship)
        if not matched:
            stats["unmatched"] += 1
        if not tx["tx_date"]:
            stats["undated"] += 1
        # counted_via: how this record feeds the P&L (never twice). reconciled_duplicate rows are
        # evidence only — the charge is already counted via the provider API or another source.
        counted_via = tx.pop("counted_via", None)
        api_check = await sr_api_dedup(tx)
        if api_check == "reconciled_duplicate":
            counted_via = "reconciled_duplicate"
            stats["api_reconciled"] = stats.get("api_reconciled", 0) + 1
        elif api_check == "conflict_api":
            counted_via = "conflict_review"
            tx["conflict"] = True
            stats["conflicts"] += 1
        elif not counted_via:
            if provider == "blitzship":
                counted_via = "ledger" if tx["category"] in EXPENSE_CATEGORIES else "cash_only"
            elif tx["category"] in ("forward_freight", "rto_freight", "cod_fee"):
                counted_via = "reconcile_only"        # legacy path already excludes these from P&L
            elif tx["category"] in CASH_CATEGORIES or tx["category"] == "cod_remittance":
                counted_via = "cash_only"
            elif tx["category"] == "freight_gst":
                counted_via = "gst_legacy"            # P&L via legacy Freight-GST total
            else:
                counted_via = "passbook_legacy_counted"  # P&L via legacy passbook profit categories
        doc = {**tx, "provider": provider, "tx_key": tx_key, "source": tx.pop("source", None) or "import",
               "block": block, "fingerprint": fp, "status": "active", "matched": matched,
               "counted_via": counted_via,
               "shipment_external_id": (ship or {}).get("external_id"),
               "import_id": import_id, "source_file": filename, "source_row": i + 1,
               "mapping_used": mapping, "created_at": now}
        existing = await db[TXS].find_one({"tx_key": tx_key, "status": "active"})
        if not existing:
            # Revival: an identical transaction was reversed (e.g. legacy same-file replacement
            # reversed it). Restore it instead of duplicating — re-parented to this upload so
            # future delete/replace of THIS upload reverses it correctly.
            rev = await db[TXS].find_one({"tx_key": tx_key, "status": "reversed",
                                          "amount": doc["amount"], "tx_date": doc["tx_date"],
                                          "direction": doc["direction"]})
            if rev:
                ops.append(UpdateOne({"_id": rev["_id"]},
                                     {"$set": {"status": "active", "revived_at": now,
                                               "reversal_reason": None, "import_id": import_id,
                                               "source_file": filename},
                                      "$unset": {"reversed_at": ""}}))
                stats["skipped_duplicates"] += 1
                stats["revived"] = stats.get("revived", 0) + 1
                continue
        if existing:
            same = (existing["amount"] == doc["amount"] and existing.get("tx_date") == doc["tx_date"]
                    and existing["direction"] == doc["direction"])
            if same:
                stats["skipped_duplicates"] += 1
                continue
            # same identity, changed values → versioned correction; conflict if sources differ
            conflict = existing.get("source") != doc["source"]
            ops.append(UpdateOne({"_id": existing["_id"]},
                                 {"$set": {"status": "superseded", "superseded_at": now,
                                           "superseded_by": import_id}}))
            doc["kind"] = "correction"
            doc["supersedes"] = existing["tx_key"]
            if conflict:
                doc["conflict"] = True
                stats["conflicts"] += 1
            stats["corrections"] += 1
        elif tx["kind"] == "reversal":
            orig = await db[TXS].find_one({"provider": provider, "status": "active", "direction": "debit",
                                           "amount": doc["amount"],
                                           "$or": ([{"awb": tx["awb"]}] if tx["awb"] else [{}])})
            if orig:
                doc["reverses"] = orig["tx_key"]
        ops.append(UpdateOne({"tx_key": tx_key, "import_id": import_id}, {"$set": doc}, upsert=True))
        audit_rows.append({k: doc[k] for k in ("tx_key", "category", "amount", "direction", "awb",
                                               "order_ref", "tx_date", "kind")})
        if len(ops) >= 400:
            await db[TXS].bulk_write(ops, ordered=False)
            ops = []
    if ops:
        await db[TXS].bulk_write(ops, ordered=False)

    # light shipment enrichment: payment mode / COD amount from imports (fills what the API lacks)
    if provider == "blitzship":
        for tx in rows:
            if tx.get("payment_mode") and (tx.get("awb") or tx.get("order_ref")):
                q = {"source_system": "blitzship",
                     "$or": ([{"awb_number": tx["awb"]}] if tx.get("awb") else []) +
                            ([{"sr_order_id": tx["order_ref"]}] if tx.get("order_ref") else []),
                     "is_cod": None}
                is_cod = tx["payment_mode"] == "cod"
                upd = {"is_cod": is_cod, "payment_method": tx["payment_mode"]}
                if tx.get("cod_amount") is not None and is_cod:
                    upd["order_value"] = tx["cod_amount"]
                await db.shipments.update_many(q, {"$set": upd})

    stats["inserted"] = stats["rows"] - stats["skipped_duplicates"]
    if write_import_record:
        imp = {"_id": import_id, "type": block, "provider": provider, "filename": filename, "imported_at": now,
               "status": "active", "mapping": mapping, **{k: stats[k] for k in
               ("rows", "inserted", "skipped_duplicates", "corrections", "conflicts", "unmatched", "undated")},
               "rows_audit": audit_rows[:5000]}
        await db[IMPORTS].insert_one(imp)
    await _bust_pipeline_cache()
    return stats


SR_CAT_MAP = {"recharge": "wallet_recharge", "gst": "freight_gst", "early_cod": "early_cod",
              "delivery_boost": "delivery_boost", "ndr": "ndr_fee", "weight": "weight_discrepancy",
              "rto": "rto_freight", "cod_charge": "cod_fee", "vas": "vas", "reversal": "reversal",
              "freight": "forward_freight", "other": "other_charge"}


async def emit_shiprocket_upload(btype: str, rows: list, upload_id: str, filename: str, summary: dict = None) -> dict:
    """Shiprocket manual uploads (passbook / cod_remittance / freight_gst) → the SAME unified
    financial_transactions ledger and dedup/version engine as Blitzship. Legacy upload docs and
    P&L read paths are untouched; these records add evidence + API cross-deduplication."""
    txs = []
    if btype == "passbook":
        for r in rows:
            dr = r.get("debit") if r.get("debit") is not None else r.get("debit_amount")
            cr = r.get("credit") if r.get("credit") is not None else r.get("credit_amount")
            amt = dr if dr else cr
            if not amt:
                continue
            cat = SR_CAT_MAP.get(r.get("category"), "other_charge")
            txs.append({"category": cat, "kind": "reversal" if cat == "reversal" else "charge",
                        "amount": round(float(amt), 2),
                        "direction": "debit" if dr else "credit",
                        "awb": r.get("awb"), "order_ref": None, "shopify_order_id": None,
                        "provider_tx_id": None, "invoice_ref": None, "utr": None,
                        "tx_date": r.get("date"), "description": (r.get("description") or "")[:200],
                        "payment_mode": None, "cod_amount": None, "courier": None})
    elif btype == "cod_remittance":
        for r in rows:
            if not r.get("amount"):
                continue
            txs.append({"category": "cod_remittance", "kind": "charge",
                        "amount": round(float(r["amount"]), 2), "direction": "credit",
                        "awb": r.get("awb"), "order_ref": (str(r.get("order_id")) if r.get("order_id") else None),
                        "shopify_order_id": None, "provider_tx_id": None,
                        "invoice_ref": r.get("utr"), "utr": r.get("utr"), "tx_date": r.get("date"),
                        "description": "COD remittance (Shiprocket report)", "payment_mode": None,
                        "cod_amount": None, "courier": None})
    elif btype == "freight_gst":
        total = (summary or {}).get("total_gst")
        if total:
            txs.append({"category": "freight_gst", "kind": "charge", "amount": round(float(total), 2),
                        "direction": "debit", "awb": None, "order_ref": None, "shopify_order_id": None,
                        "provider_tx_id": None, "invoice_ref": None, "utr": None, "tx_date": None,
                        "description": f"Freight GST total from {filename}", "payment_mode": None,
                        "cod_amount": None, "courier": None})
    if not txs:
        return {"emitted": 0}
    stats = await commit_transactions(txs, btype, filename, {}, provider="shiprocket",
                                      import_id=f"sr-{upload_id}", write_import_record=False)
    return stats


async def get_charge_sums(st: str, e: str) -> dict:
    """Active Blitzship expense transactions dated in [st, e] → sums for the profit engine."""
    q = {"provider": "blitzship", "status": "active", "tx_date": {"$gte": st, "$lte": e},
         "category": {"$in": list(EXPENSE_CATEGORIES | {"refund", "reversal"})}}
    rows = await db[TXS].find(q, {"category": 1, "amount": 1, "direction": 1, "kind": 1}).to_list(300000)
    by = {}
    for r in rows:
        sign = 1 if r["direction"] == "debit" else -1
        cat = "refund" if r["kind"] == "reversal" else r["category"]
        by[cat] = by.get(cat, 0.0) + sign * r["amount"]
    def g(c):
        return round(by.get(c, 0.0), 2)
    other = sum(g(c) for c in ("ndr_fee", "weight_discrepancy", "handling", "fuel_surcharge",
                               "other_charge", "adjustment", "refund"))
    return {"available": bool(rows), "records": len(rows), "forward": g("forward_freight"),
            "rto": g("rto_freight"), "cod_fee": g("cod_fee"), "other": round(other, 2),
            "by_category": {k: round(v, 2) for k, v in by.items()}}


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #
@blitzship_billing_router.post("/preview")
async def preview(file: UploadFile = File(...), type: str = Form(...), user=Depends(get_current_user)):
    btype = (type or "").strip().lower()
    if btype not in TYPES:
        raise HTTPException(400, f"type must be one of {sorted(TYPES)}")
    content = await file.read()
    try:
        df = _read(content, file.filename)
    except Exception as e:
        raise HTTPException(400, f"Could not read file: {e}")
    df = df.dropna(how="all")
    mapping = detect_columns(list(df.columns))
    sample = [{str(c): (None if pd.isna(v) else (str(v)[:60])) for c, v in row.items()}
              for _, row in df.head(8).iterrows()]
    return {"columns": [str(c) for c in df.columns], "suggested_mapping": mapping,
            "detected_fields": sorted(mapping.keys()), "row_count": int(len(df)),
            "sample_rows": sample,
            "note": "Mapping is auto-detected from column names — review before committing. "
                    "Format-agnostic: unverified against official Blitzship exports until samples are shared."}


@blitzship_billing_router.post("/commit")
async def commit(file: UploadFile = File(...), type: str = Form(...), mapping: str = Form(None),
                 user=Depends(get_current_user)):
    btype = (type or "").strip().lower()
    if btype not in TYPES:
        raise HTTPException(400, f"type must be one of {sorted(TYPES)}")
    content = await file.read()
    try:
        df = _read(content, file.filename)
    except Exception as e:
        raise HTTPException(400, f"Could not read file: {e}")
    import json as _json
    use_mapping = _json.loads(mapping) if mapping else detect_columns(list(df.columns))
    rows = parse_rows(df, btype, use_mapping)
    if not rows:
        raise HTTPException(400, "No importable transactions found — check the column mapping in preview.")
    stats = await commit_transactions(rows, btype, file.filename, use_mapping)
    return {"ok": True, **stats}


@blitzship_billing_router.get("")
async def list_imports(user=Depends(get_current_user)):
    rows = await db[IMPORTS].find({}, {"rows_audit": 0}).sort("imported_at", -1).to_list(200)
    for r in rows:
        r["id"] = str(r.pop("_id"))
    return {"imports": rows}


@blitzship_billing_router.post("/{import_id}/reverse")
async def reverse_import(import_id: str, user=Depends(get_current_user)):
    """Controlled reversal: marks every transaction of this import reversed (audit preserved)."""
    imp = await db[IMPORTS].find_one({"_id": import_id})
    if not imp:
        raise HTTPException(404, "import not found")
    if imp.get("status") == "reversed":
        return {"ok": True, "already_reversed": True}
    r = await db[TXS].update_many({"import_id": import_id, "status": "active"},
                                  {"$set": {"status": "reversed", "reversed_at": now_iso(),
                                            "reversal_reason": f"import {import_id} reversed by user"}})
    await db[IMPORTS].update_one({"_id": import_id},
                                 {"$set": {"status": "reversed", "reversed_at": now_iso()}})
    await _bust_pipeline_cache()
    return {"ok": True, "transactions_reversed": r.modified_count}


@blitzship_billing_router.get("/transactions")
async def list_transactions(matched: str = None, category: str = None, limit: int = 200,
                            user=Depends(get_current_user)):
    q = {"provider": "blitzship", "status": "active"}
    if matched == "false":
        q["matched"] = False
    if category:
        q["category"] = category
    rows = await db[TXS].find(q, {"mapping_used": 0}).sort("created_at", -1).to_list(min(limit, 1000))
    for r in rows:
        r["id"] = str(r.pop("_id"))
    return {"transactions": rows, "count": len(rows)}


@blitzship_billing_router.post("/transactions/{tx_id}/match")
async def manual_match(tx_id: str, payload: dict = Body(...), user=Depends(get_current_user)):
    shopify_id = str(payload.get("shopify_order_id") or "").strip()
    if not shopify_id:
        raise HTTPException(400, "shopify_order_id is required")
    r = await db[TXS].update_one({"tx_key": tx_id, "provider": "blitzship"},
                                 {"$set": {"shopify_order_id": shopify_id, "matched": True,
                                           "match_audit": {"by": user.get("email"), "at": now_iso(),
                                                           "method": "manual"}}})
    if not r.matched_count:
        raise HTTPException(404, "transaction not found")
    await db.reconciliation_cache.delete_many({"_id": {"$regex": "^(pop|pe)\\|"}})
    return {"ok": True}


@blitzship_billing_router.get("/summary")
async def summary(user=Depends(get_current_user)):
    base = {"provider": "blitzship", "status": "active"}
    sums = await get_charge_sums("2000-01-01", "2999-01-01")
    remitted = await db[TXS].aggregate([
        {"$match": {**base, "category": "cod_remittance"}},
        {"$group": {"_id": None, "a": {"$sum": "$amount"}}}]).to_list(1)
    collected = await db[TXS].aggregate([
        {"$match": {**base, "cod_amount": {"$ne": None}}},
        {"$group": {"_id": None, "a": {"$sum": "$cod_amount"}}}]).to_list(1)
    unmatched = await db[TXS].count_documents({**base, "matched": False})
    conflicts = await db[TXS].count_documents({**base, "conflict": True})
    undated = await db[TXS].count_documents({**base, "tx_date": None})
    last = await db[IMPORTS].find_one({}, {"rows_audit": 0}, sort=[("imported_at", -1)])
    if last:
        last["id"] = str(last.pop("_id"))
    rem = round(remitted[0]["a"], 2) if remitted else 0.0
    col = round(collected[0]["a"], 2) if collected else 0.0
    return {"charges": sums,
            "cod": {"collected": col if collected else None, "remitted": rem if remitted else None,
                    "pending": round(col - rem, 2) if (collected and remitted) else None,
                    "note": "From imported reports only — Blitzship has no COD API (verified). "
                            "Pending is shown only when both collected and remitted are known."},
            "unmatched": unmatched, "conflicts": conflicts, "undated": undated, "last_import": last}
