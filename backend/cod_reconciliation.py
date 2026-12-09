"""COD RECEIVABLE — dual-source reconciliation.

1. OUR CALCULATED COD RECEIVABLE — from shipment-level Shiprocket data (orders/show remittance
   status/date/UTR + actual delivery date). Event-dated, so it can be computed "as of" any date.
2. SHIPROCKET-REPORTED COD PENDING — ONLY from an official Shiprocket Remittance Report, delivered
   by (a) manual CSV/Excel import or (b) the panel's Scheduled Report → Webhook destination.
   The Shiprocket API exposes no equivalent figure (verified: /account/details/statement returns
   only the wallet balance; /orders/processing/cod-remittance → 404; the only documented webhook is
   tracking). Without a report, the figure is DATA UNAVAILABLE — never inferred.
"""
import re
import asyncio
import hashlib
import json
import logging
import os
import secrets
import uuid
from datetime import date

import httpx
import pandas as pd
from fastapi import APIRouter, Body, Depends, File, HTTPException, Request, UploadFile

from auth import get_current_user
from database import db, now_iso
from shiprocket_billing import _read

logger = logging.getLogger(__name__)
cod_router = APIRouter(prefix="/cod", tags=["cod"])

ROWS = "cod_remittance_rows"
IMPORTS = "cod_remittance_imports"
EVENTS = "cod_report_webhook_events"
PLANS = "cod_remittance_plans"
PLAN_TYPES = {"standard": None, "early_cod_d2": 2, "early_cod_d3": 3, "early_cod_d4": 4, "instant_cod": 0}

REMITTED_WORDS = ("remitted", "success", "paid", "settled", "completed", "transferred", "credited")
PENDING_WORDS = ("pending", "due", "upcoming", "initiat", "process", "transit", "scheduled", "eligible", "hold")
COLS = {
    "awb": ("awb",),
    "order_id": ("channel order", "order id", "order_id", "order no", "order number"),
    "cod_amount": ("cod amount", "cod value", "cod_amount", "collectable", "collectible", "amount collected"),
    "remitted_amount": ("remitted amount", "remittance amount", "amount remitted", "net remitted", "bank transfer",
                        "transferred amount", "paid amount", "net amount"),
    "remittance_id": ("remittance id", "remittance number", "remittance no", "crf", "batch"),
    "remittance_date": ("remittance date", "remitted on", "remitted date", "transfer date", "paid on", "payment date"),
    "utr": ("utr", "bank transaction", "bank ref", "transaction id"),
    "status": ("remittance status", "status"),
    "delivery_date": ("delivered date", "delivery date", "delivered on"),
    "eligible_date": ("expected", "eligible", "due date", "scheduled date"),
}
DEDUCTION_KEYS = ("deduct", "charge", "fee", "adjust", "hold", "early cod", "freight", "convenience", "recovery")


def _r(x):
    return round(float(x or 0), 2)


def _num(v):
    try:
        if v is None or (isinstance(v, float) and pd.isna(v)) or str(v).strip() in ("", "-", "nan", "None"):
            return None
        return float(str(v).replace(",", "").replace("₹", "").strip())
    except ValueError:
        return None


def _dt(v):
    if v is None or (isinstance(v, float) and pd.isna(v)) or str(v).strip() in ("", "-", "nan", "None", "NaT"):
        return None
    try:
        return pd.to_datetime(v, dayfirst=not re.match(r"^\s*\d{4}[-/]\d{1,2}[-/]\d{1,2}", str(v))).date().isoformat()
    except Exception:
        return None


def _txt(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    s = str(v).strip()
    return s if s and s.lower() not in ("nan", "none", "-") else None


def classify_status(s):
    t = (s or "").lower()
    if any(w in t for w in REMITTED_WORDS):
        return "remitted"
    if any(w in t for w in PENDING_WORDS):
        return "pending"
    return "unknown" if t else None


def map_columns(cols) -> dict:
    """PURE. Report column → canonical field; unknown columns are kept raw, deductions kept separately."""
    low = [(str(c).strip().lower(), c) for c in cols]
    out, used = {}, set()
    for field, keys in COLS.items():
        for k in keys:
            hit = next((orig for lc, orig in low if k in lc and orig not in used), None)
            if hit is not None:
                out[field] = hit
                used.add(hit)
                break
    out["deductions"] = [orig for lc, orig in low if orig not in used and any(k in lc for k in DEDUCTION_KEYS)]
    out["unmapped"] = [orig for lc, orig in low if orig not in used and orig not in out["deductions"]]
    return out


def parse_rows(df: pd.DataFrame) -> tuple:
    """PURE. DataFrame → (canonical rows, mapping). Never fills missing fields."""
    m = map_columns(df.columns)
    g = lambda r, f: r.get(m[f]) if f in m else None  # noqa: E731
    rows = []
    for _, r in df.iterrows():
        awb = _txt(g(r, "awb"))
        if not awb:
            continue
        ded = {str(c): _num(r.get(c)) for c in m["deductions"] if _num(r.get(c)) is not None}
        st = _txt(g(r, "status"))
        rows.append({
            "awb": awb.upper(), "order_id": _txt(g(r, "order_id")),
            "cod_amount": _num(g(r, "cod_amount")), "remitted_amount": _num(g(r, "remitted_amount")),
            "deductions": ded, "deductions_total": _r(sum(ded.values())) if ded else None,
            "remittance_id": _txt(g(r, "remittance_id")), "remittance_date": _dt(g(r, "remittance_date")),
            "utr": _txt(g(r, "utr")), "status_raw": st, "status": classify_status(st),
            "delivery_date": _dt(g(r, "delivery_date")), "eligible_date": _dt(g(r, "eligible_date")),
            "raw": {str(k): (None if (isinstance(v, float) and pd.isna(v)) else str(v)) for k, v in r.items()},
        })
    return rows, {k: ([str(x) for x in v] if isinstance(v, list) else str(v)) for k, v in m.items()}


async def _store_snapshot(rows, mapping, source, filename=None, received_at=None, raw_ref=None):
    sid = str(uuid.uuid4())
    for r in rows:
        r.update({"_id": f"{sid}|{r['awb']}|{r.get('remittance_id') or ''}", "snapshot_id": sid, "source": source})
    if rows:
        await db[ROWS].insert_many(rows)
    has_status = any(r["status"] in ("pending", "remitted") for r in rows)
    pend = [r for r in rows if r["status"] == "pending"]
    meta = {"_id": sid, "source": source, "filename": filename, "received_at": received_at or now_iso(),
            "rows": len(rows), "mapping": mapping, "raw_event_id": raw_ref,
            "has_status_column": has_status, "pending_rows": len(pend),
            "pending_amount": _r(sum(r["cod_amount"] or 0 for r in pend)) if has_status else None,
            "pending_with_amount": sum(1 for r in pend if r["cod_amount"] is not None),
            "remitted_rows": sum(1 for r in rows if r["status"] == "remitted")}
    # Late-update reopen: an AWB we archived as remitted but Shiprocket lists pending → active again.
    if pend:
        from completion_engine import reopen
        n = await reopen({"awb_number": {"$in": [r["awb"] for r in pend]}},
                         "Shiprocket COD report lists AWB as pending")
        if n:
            meta["reopened_archived"] = n
    await db[IMPORTS].insert_one(meta)
    return meta


# --------------------------------------------------------------------------- #
# OUR calculated receivable (event-dated, "as of" any date)
# --------------------------------------------------------------------------- #
async def _cod_delivered():
    from shipment_population import get_status_map, classify_shipment
    smap = await get_status_map()
    ships = await db.shipments.find({"source_system": "shiprocket", "is_cod": True},
                                    {"raw_payload": 0, "line_items": 0, "products": 0}).to_list(300000)
    return [s for s in ships if classify_shipment(s.get("normalized_status"), smap)["is_delivered"]], ships


def collectible(s):
    """COD collectible: partial-COD value when Shiprocket flags partial collection, else order total."""
    if s.get("partial_cod_collected") and _num(s.get("partial_cod_value")) is not None:
        return _num(s.get("partial_cod_value")), "partial_cod_value"
    v = s.get("sr_order_total") if s.get("sr_order_total") is not None else s.get("order_value")
    return v, "sr_order_total"


def as_of_split(deliv: list, as_of: str) -> dict:
    """PURE. Receivable balance at end of `as_of`: delivered by then and not remitted by then."""
    out = {"remitted": [], "pending": [], "remitted_date_unknown": [], "no_amount": [], "undated_delivery": []}
    for s in deliv:
        dd = s.get("lc_delivered_date")
        if not dd:
            out["undated_delivery"].append(s)
            continue
        if dd > as_of:
            continue
        v, _src = collectible(s)
        if v is None:
            out["no_amount"].append(s)
            continue
        ok = "success" in str(s.get("remittance_status") or "").lower()
        rd = str(s.get("remittance_date") or "")[:10] or None
        if ok and rd and rd <= as_of:
            out["remitted"].append(s)
        elif ok and not rd:
            out["remitted_date_unknown"].append(s)
        else:
            out["pending"].append(s)
    return out


async def _plans():
    return await db[PLANS].find({}).sort("effective_from", 1).to_list(1000)


def plan_for(plans, d):
    """PURE. Plan effective on date d (latest effective_from ≤ d) or None."""
    cand = [p for p in plans if p["effective_from"] <= d]
    return cand[-1] if cand else None


def timing_class(s, report_row, plans, today):
    """Timing of a pending COD shipment — only from data: report row, Shiprocket status, or user-configured plan."""
    if report_row and report_row.get("eligible_date"):
        ed = report_row["eligible_date"]
        return ("not_yet_eligible" if ed > today else "eligible_not_remitted"), f"Shiprocket report eligible date {ed}"
    if "initiat" in str(s.get("remittance_status") or "").lower():
        return "remittance_initiated", "Shiprocket status: Remittance Initiated"
    p = plan_for(plans, s["lc_delivered_date"])
    if p and p.get("cycle_days") is not None:
        due = (date.fromisoformat(s["lc_delivered_date"]).toordinal() + int(p["cycle_days"]))
        due_d = date.fromordinal(due).isoformat()
        return ("within_plan_window" if due_d >= today else "past_plan_window"), f"Your configured plan {p['plan']} (D+{p['cycle_days']}) → due {due_d}"
    return "timing_unavailable", "No eligibility date in Shiprocket data and no remittance plan configured"


async def latest_snapshot():
    return await db[IMPORTS].find_one({}, sort=[("received_at", -1)])


async def build(as_of_end: str = None) -> dict:
    today = date.today().isoformat()
    deliv, all_cod = await _cod_delivered()
    plans = await _plans()
    snap = await latest_snapshot()
    rep_rows = await db[ROWS].find({"snapshot_id": snap["_id"]}, {"raw": 0}).to_list(500000) if snap else []
    rep_by_awb = {}
    for r in rep_rows:
        rep_by_awb.setdefault(r["awb"], r)
    last_check = max([s.get("remittance_checked_at") or s.get("value_enriched_at") or "" for s in deliv] or [""])

    def pack(split, with_timing=False):
        amt = lambda lst: _r(sum(collectible(s)[0] for s in lst))  # noqa: E731
        d = {k: {"orders": len(v), "amount": amt(v) if k not in ("no_amount", "undated_delivery") else None} for k, v in split.items()}
        d["delivered_total"] = {"orders": sum(len(split[k]) for k in ("remitted", "pending", "remitted_date_unknown")),
                                "amount": _r(d["remitted"]["amount"] + d["pending"]["amount"] + d["remitted_date_unknown"]["amount"])}
        d["reconciles"] = abs(d["delivered_total"]["amount"] - d["remitted"]["amount"] - d["pending"]["amount"] - d["remitted_date_unknown"]["amount"]) < 0.01
        d["partial_cod_orders"] = sum(1 for k in ("remitted", "pending") for s in split[k] if collectible(s)[1] == "partial_cod_value")
        if with_timing:
            buckets = {}
            for s in split["pending"]:
                key, why = timing_class(s, rep_by_awb.get(str(s.get("awb_number") or "").upper()), plans, today)
                b = buckets.setdefault(key, {"orders": 0, "amount": 0.0, "basis": set()})
                b["orders"] += 1
                b["amount"] += collectible(s)[0]
                b["basis"].add(why.split(" → ")[0])
            d["timing"] = {k: {"orders": v["orders"], "amount": _r(v["amount"]), "basis": sorted(v["basis"])} for k, v in buckets.items()}
        return d

    cur = as_of_split(deliv, today)
    current = {**pack(cur, with_timing=True), "as_of": today, "data_checked_at": last_check or None,
               "label": "Current COD Receivable — As of Today",
               "note": "Current-state balance: ALL delivered COD not yet remitted, regardless of the selected period.",
               "source": "CALCULATED FROM SHIPROCKET ORDER DATA (orders/show remittance status/date/UTR + tracking delivery date)"}
    hist = None
    if as_of_end and as_of_end < today:
        hist = {**pack(as_of_split(deliv, as_of_end)), "as_of": as_of_end,
                "label": f"COD Receivable as of {as_of_end}",
                "note": "Delivered on/before this date and not remitted by this date (remittance after it counts as still due then).",
                "source": "CALCULATED FROM SHIPROCKET ORDER DATA"}

    reported = {"available": False, "label": "Shiprocket-reported COD pending",
                "message": "Data unavailable through API — import the official Shiprocket COD Remittance report "
                           "(Billing → COD Remittance → export) or schedule the Remittance Report to our webhook.",
                "source": "DATA UNAVAILABLE"}
    comparison = None
    if snap:
        reported = {"available": bool(snap.get("has_status_column")), "snapshot": {k: snap.get(k) for k in
                    ("_id", "source", "filename", "received_at", "rows", "pending_rows", "remitted_rows", "mapping")},
                    "label": "Shiprocket-reported COD pending",
                    "source": "SHIPROCKET REPORTED (" + ("MANUAL IMPORT" if snap["source"] == "manual_import" else "SCHEDULED REPORT WEBHOOK") + ")"}
        if snap.get("has_status_column"):
            reported["amount"] = snap["pending_amount"]
            reported["orders"] = snap["pending_rows"]
            if snap["pending_with_amount"] < snap["pending_rows"]:
                reported["incomplete"] = f"{snap['pending_rows'] - snap['pending_with_amount']} pending rows have no COD amount in the report."
            comparison = compare(cur["pending"], rep_rows, {str(s.get("awb_number") or "").upper(): s for s in all_cod})
        else:
            reported["message"] = ("The imported report has no remittance status column, so Shiprocket's pending figure "
                                   "cannot be determined from it (it may list remitted batches only).")
    return {"current": current, "as_of_period_end": hist, "shiprocket_reported": reported, "comparison": comparison,
            "plans": plans, "api_limitation": API_LIMITATION}


API_LIMITATION = ("Shiprocket API does not expose the dashboard's 'COD pending to be remitted' figure: "
                  "/v1/external/account/details/statement returns only the wallet balance, "
                  "/v1/external/orders/processing/cod-remittance returns 404, and the only documented webhook is tracking. "
                  "Per-order remittance status/date/UTR from /orders/show is used for our calculation. "
                  "Early/Instant COD plan is panel-only (not in API).")


def compare(ours_pending: list, rep_rows: list, our_by_awb: dict) -> dict:
    """PURE. AWB-level reconciliation; every category is computed from data, residual must be 0."""
    ours = {str(s.get("awb_number") or "").upper(): collectible(s)[0] for s in ours_pending}
    rep = {}
    for r in rep_rows:
        rep.setdefault(r["awb"], r)
    sr_pend = {a: r for a, r in rep.items() if r["status"] == "pending"}
    sr_rem = {a for a, r in rep.items() if r["status"] == "remitted"}
    ours_total = _r(sum(ours.values()))
    sr_total = _r(sum((r["cod_amount"] or 0) for r in sr_pend.values()))
    cat = {}

    def add(k, label, awbs, amount, sign):
        if awbs:
            cat[k] = {"label": label, "orders": len(awbs), "amount": _r(amount), "effect": sign, "awbs": sorted(awbs)[:100]}

    both = [a for a in ours if a in sr_pend]
    amt_diff = sum(ours[a] - (sr_pend[a]["cod_amount"] or 0) for a in both)
    add("both_pending_amount_diff", "Pending in both — COD amount differs (ours − Shiprocket)",
        [a for a in both if abs(ours[a] - (sr_pend[a]["cod_amount"] or 0)) > 0.01], amt_diff, "+")
    a1 = [a for a in ours if a in sr_rem]
    add("ours_pending_sr_remitted", "We show pending; Shiprocket report shows remitted (our status not refreshed yet)", a1, sum(ours[a] for a in a1), "+")
    a2 = [a for a in ours if a not in rep]
    add("ours_pending_not_in_report", "Delivered COD in our data but not listed in the Shiprocket report", a2, sum(ours[a] for a in a2), "+")
    b = [a for a in sr_pend if a not in ours]
    b_rem = [a for a in b if a in our_by_awb and "success" in str(our_by_awb[a].get("remittance_status") or "").lower()]
    b_nd = [a for a in b if a in our_by_awb and a not in b_rem]
    b_unk = [a for a in b if a not in our_by_awb]
    amt = lambda lst: sum(sr_pend[a]["cod_amount"] or 0 for a in lst)  # noqa: E731
    add("sr_pending_ours_remitted", "Shiprocket lists pending; our data shows Remittance success", b_rem, amt(b_rem), "−")
    add("sr_pending_not_delivered_ours", "Shiprocket lists pending; our data does not show it as delivered COD", b_nd, amt(b_nd), "−")
    add("sr_pending_unknown_awb", "Shiprocket lists pending; AWB not in our Shiprocket shipment data", b_unk, amt(b_unk), "−")
    ded = [a for a in sr_pend if sr_pend[a].get("deductions_total")]
    if ded:
        cat["report_deductions_info"] = {"label": "Deductions listed in the report on pending rows (informational — not netted above)",
                                         "orders": len(ded), "amount": _r(sum(sr_pend[a]["deductions_total"] for a in ded)), "effect": "info"}
    explained = sum(v["amount"] if v["effect"] == "+" else -v["amount"] for v in cat.values() if v["effect"] in ("+", "−"))
    diff = _r(ours_total - sr_total)
    unexplained = _r(diff - explained)
    return {"ours": ours_total, "shiprocket": sr_total, "difference": diff, "categories": cat,
            "unexplained": unexplained, "fully_explained": abs(unexplained) < 0.01,
            "message": None if abs(unexplained) < 0.01 else "Difference cannot currently be reconciled from Shiprocket API data."}


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #
@cod_router.get("/reconciliation")
async def reconciliation(end: str = None, user=Depends(get_current_user)):
    return await build(end)


@cod_router.post("/import")
async def import_report(file: UploadFile = File(...), user=Depends(get_current_user)):
    content = await file.read()
    try:
        df = _read(content, file.filename)
    except Exception as e:
        raise HTTPException(400, f"Could not read file: {e}")
    rows, mapping = parse_rows(df)
    if "awb" not in mapping:
        raise HTTPException(400, f"No AWB column found. Columns: {[str(c) for c in df.columns]}")
    meta = await _store_snapshot(rows, mapping, "manual_import", filename=file.filename)
    return {k: meta[k] for k in ("_id", "rows", "has_status_column", "pending_rows", "pending_amount", "remitted_rows", "mapping")}


@cod_router.get("/imports")
async def list_imports(user=Depends(get_current_user)):
    return await db[IMPORTS].find({}).sort("received_at", -1).to_list(200)


@cod_router.delete("/imports/{sid}")
async def delete_import(sid: str, user=Depends(get_current_user)):
    await db[ROWS].delete_many({"snapshot_id": sid})
    r = await db[IMPORTS].delete_one({"_id": sid})
    return {"deleted": r.deleted_count}


@cod_router.post("/plans")
async def add_plan(payload: dict = Body(...), user=Depends(get_current_user)):
    plan = payload.get("plan")
    if plan not in PLAN_TYPES:
        raise HTTPException(400, f"plan must be one of {list(PLAN_TYPES)}")
    days = PLAN_TYPES[plan]
    if plan == "standard":
        days = _num(payload.get("cycle_days"))
        if days is None:
            raise HTTPException(400, "Standard COD needs the cycle_days stated in your Shiprocket plan (no default assumed).")
    eff = _dt(payload.get("effective_from"))
    if not eff:
        raise HTTPException(400, "effective_from (date the plan took effect) is required.")
    doc = {"_id": str(uuid.uuid4()), "plan": plan, "cycle_days": int(days), "effective_from": eff,
           "entered_by": (user or {}).get("email"), "entered_at": now_iso(), "note": payload.get("note"),
           "source": "MANUAL ENTRY (Shiprocket plan not available via API)"}
    await db[PLANS].insert_one(doc)
    return doc


@cod_router.delete("/plans/{pid}")
async def delete_plan(pid: str, user=Depends(get_current_user)):
    return {"deleted": (await db[PLANS].delete_one({"_id": pid})).deleted_count}


@cod_router.get("/webhook-info")
async def webhook_info(user=Depends(get_current_user)):
    events = await db[EVENTS].find({}, {"body": 0}).sort("received_at", -1).limit(20).to_list(20)
    return {"path": f"/api/cod/report-webhook/{os.environ['COD_REPORT_WEBHOOK_TOKEN']}",
            "setup": "Shiprocket → Tools → Reports → Schedule Report → Remittance Report → Destination: Webhook → paste URL.",
            "events": events}


async def _download_rows(url):
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as c:
        r = await c.get(url)
        r.raise_for_status()
    name = url.split("?")[0].split("/")[-1] or "report.csv"
    return _read(r.content, name if "." in name else name + ".csv")


def _find_rows(body):
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        for k in ("data", "rows", "records", "report", "orders", "items"):
            v = body.get(k)
            if isinstance(v, list):
                return v
            if isinstance(v, dict):
                inner = _find_rows(v)
                if inner is not None:
                    return inner
    return None


def _find_url(body):
    if isinstance(body, dict):
        for k, v in body.items():
            if isinstance(v, str) and v.startswith("http") and any(w in k.lower() for w in ("url", "link", "file", "report")):
                return v
            if isinstance(v, dict):
                u = _find_url(v)
                if u:
                    return u
    return None


# --------------------------------------------------------------------------- #
# UPCOMING COD REMITTANCE — AWB-wise list of delivered COD awaiting remittance
# --------------------------------------------------------------------------- #
BUCKETS = (("0_7", "0–7 days", 0, 7), ("8_15", "8–15 days", 8, 15),
           ("16_30", "16–30 days", 16, 30), ("31_plus", "31+ days", 31, None))


def _due_date(s, report_row, plans):
    """Expected remittance date: Shiprocket report eligible date first, else configured plan."""
    if report_row and report_row.get("eligible_date"):
        return report_row["eligible_date"]
    p = plan_for(plans, s["lc_delivered_date"])
    if p and p.get("cycle_days") is not None:
        return date.fromordinal(date.fromisoformat(s["lc_delivered_date"]).toordinal() + int(p["cycle_days"])).isoformat()
    return None


def _bucket(days):
    for key, label, lo, hi in BUCKETS:
        if days >= lo and (hi is None or days <= hi):
            return key
    return "31_plus"


async def upcoming_list() -> dict:
    today = date.today().isoformat()
    deliv, _ = await _cod_delivered()
    plans = await _plans()
    snap = await latest_snapshot()
    rep_by_awb = {}
    if snap:
        for r in await db[ROWS].find({"snapshot_id": snap["_id"]}, {"awb": 1, "eligible_date": 1}).to_list(500000):
            rep_by_awb.setdefault(r["awb"], r)
    rows = []
    for s in as_of_split(deliv, today)["pending"]:
        v, src = collectible(s)
        dd = s["lc_delivered_date"]
        days = (date.fromisoformat(today) - date.fromisoformat(dd)).days
        rep = rep_by_awb.get(str(s.get("awb_number") or "").upper())
        key, basis = timing_class(s, rep, plans, today)
        rows.append({"awb": s.get("awb_number"), "order": s.get("sr_channel_order_id") or s.get("external_id"),
                     "sr_order_id": s.get("sr_order_id"), "courier": s.get("courier_name"),
                     "delivered_date": dd, "days_since_delivery": days, "bucket": _bucket(days),
                     "amount": _r(v), "amount_basis": "partial COD value" if src == "partial_cod_value" else "order total",
                     "remittance_status": s.get("remittance_status"), "expected_remittance_date": _due_date(s, rep, plans),
                     "timing": key, "timing_basis": basis,
                     "checked_at": s.get("remittance_checked_at") or s.get("value_enriched_at")})
    rows.sort(key=lambda x: -x["days_since_delivery"])
    buckets = {}
    for k, label, _, _ in BUCKETS:
        rs = [r for r in rows if r["bucket"] == k]
        buckets[k] = {"label": label, "orders": len(rs), "amount": _r(sum(r["amount"] for r in rs))}
    overdue = [r for r in rows if r["expected_remittance_date"] and r["expected_remittance_date"] < today]
    return {"as_of": today,
            "total": {"orders": len(rows), "amount": _r(sum(r["amount"] for r in rows))},
            "overdue": {"orders": len(overdue), "amount": _r(sum(r["amount"] for r in overdue)),
                        "note": "Past the expected remittance date (Shiprocket report eligible date or your configured plan)."},
            "buckets": buckets, "rows": rows,
            "note": "Delivered COD orders whose Shiprocket remittance status is not 'Remittance success', listed by AWB. In-transit, RTO and cancelled orders are excluded — no cash is due on them.",
            "source": "CALCULATED FROM SHIPROCKET ORDER DATA"}


@cod_router.get("/upcoming")
async def upcoming(user=Depends(get_current_user)):
    return await upcoming_list()


@cod_router.post("/recheck")
async def recheck_pending(limit: int = 200, user=Depends(get_current_user)):
    """Live re-check: fetch /orders/show per pending AWB and refresh remittance status/date/UTR."""
    from shiprocket_integration import _get_config, _sr
    cfg = await _get_config()
    if not cfg:
        raise HTTPException(400, "Shiprocket not connected")
    deliv, _ = await _cod_delivered()
    pend = [s for s in as_of_split(deliv, date.today().isoformat())["pending"] if s.get("sr_order_id")][:limit]
    res = {"checked": 0, "now_remitted": 0, "still_pending": 0, "failed": 0}
    sem = asyncio.Semaphore(5)

    async def one(s):
        async with sem:
            try:
                r = await _sr(cfg, "GET", f"/orders/show/{s['sr_order_id']}")
                data = (r.json() if hasattr(r, "json") else r).get("data")
                if not isinstance(data, dict) or not data:
                    raise ValueError("no data")
                upd = {"remittance_status": (str(data["remittance_status"]).strip() or None) if data.get("remittance_status") not in (None, "") else None,
                       "remittance_date": (str(data["remittance_date"]).strip() or None) if data.get("remittance_date") not in (None, "") else None,
                       "remittance_utr": (str(data["remittance_utr"]).strip() or None) if data.get("remittance_utr") not in (None, "") else None,
                       "remittance_checked_at": now_iso()}
                await db.shipments.update_one({"_id": s["_id"]}, {"$set": upd})
                res["checked"] += 1
                res["now_remitted" if "success" in str(upd["remittance_status"] or "").lower() else "still_pending"] += 1
            except Exception:
                res["failed"] += 1

    await asyncio.gather(*[one(s) for s in pend])
    await db.reconciliation_cache.delete_many({"_id": {"$regex": "^pop\\|"}})
    return {**res, "pending_total": len(pend), "checked_at": now_iso()}


@cod_router.post("/report-webhook/{token}")
async def report_webhook(token: str, request: Request):
    expected = os.environ["COD_REPORT_WEBHOOK_TOKEN"]
    hdr = request.headers.get("x-api-key")
    if not secrets.compare_digest(token, expected) or (hdr is not None and not secrets.compare_digest(hdr, expected)):
        raise HTTPException(401, "invalid token")
    raw = await request.body()
    eid = hashlib.sha256(raw).hexdigest()
    if await db[EVENTS].find_one({"_id": eid}, {"_id": 1}):
        return {"status": "duplicate_ignored"}
    ev = {"_id": eid, "received_at": now_iso(), "content_type": request.headers.get("content-type"),
          "size": len(raw), "body": raw.decode("utf-8", "replace")[:5_000_000], "status": "received"}
    await db[EVENTS].insert_one(ev)
    try:
        body = json.loads(raw or b"null")
        rows_in = _find_rows(body)
        if rows_in is not None:
            df = pd.DataFrame(rows_in)
        elif _find_url(body):
            df = await _download_rows(_find_url(body))
        else:
            raise ValueError("No report rows or report file link found in payload")
        rows, mapping = parse_rows(df)
        if "awb" not in mapping:
            raise ValueError(f"No AWB field in report. Fields: {list(map(str, df.columns))[:40]}")
        meta = await _store_snapshot(rows, mapping, "scheduled_report_webhook", received_at=ev["received_at"], raw_ref=eid)
        await db[EVENTS].update_one({"_id": eid}, {"$set": {"status": "parsed", "snapshot_id": meta["_id"], "rows": meta["rows"]}})
    except Exception as e:
        logger.warning("COD report webhook parse failed: %s", e)
        await db[EVENTS].update_one({"_id": eid}, {"$set": {"status": "parse_failed", "error": str(e)[:500]}})
    return {"status": "ok"}
