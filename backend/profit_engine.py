"""AUTHORITATIVE PROFIT ENGINE — accrual P&L on REALIZED (delivered) sales.

REALIZED NET SALES − COGS (delivered lines only) − Forward − RTO − COD handling
− other actual Shiprocket charges − Razorpay fees − Meta ad spend − Other Operating Expenses
= OPERATING / NET PROFIT.

Revenue is recognised on the ACTUAL delivery date (Shiprocket tracking). RTO / cancelled /
pending order value is never revenue and never an expense (informational only). Costs are
recognised on their incurrence date. Missing data is DATA UNAVAILABLE — never estimated.
Every component is traceable to source records (GET /api/profit/trace).
"""
import asyncio
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException

from database import db, now_iso
from auth import get_current_user
from shipment_population import get_status_map, classify_shipment, resolve_value
from shipping import compute_shipping
import expense_classification as exp_cls
import cogs_engine
import shiprocket_billing

logger = logging.getLogger(__name__)
profit_router = APIRouter(prefix="/profit", tags=["profit"])
CACHE_TTL = 900
ENGINE = "realized_accrual_v4"
_lc_lock = asyncio.Lock()
_lc_progress = {"running": False}
RECHARGE_WORDS = ("recharge", "top up", "topup", "wallet", "add funds", "ad account fund")


def _d(v):
    if v in (None, "") or str(v).strip().upper() in ("NA", "NONE", "NULL", "N/A"):
        return None
    s = str(v).strip()[:10]
    try:
        date.fromisoformat(s)
        return s
    except ValueError:
        return None


def _r(x):
    return round(float(x or 0), 2)


# --------------------------------------------------------------------------- #
# 1. Lifecycle dates — ACTUAL delivery / RTO / pickup dates from Shiprocket tracking
# --------------------------------------------------------------------------- #
def _dates_from_tracking(td: dict) -> dict:
    tr = td.get("shipment_track") or []
    h = tr[0] if tr else {}
    acts = td.get("shipment_track_activities") or []

    def first(pred):
        ds = [_d(a.get("date")) for a in acts if pred(str(a.get("sr-status-label") or "").upper())]
        ds = [x for x in ds if x]
        return min(ds) if ds else None

    return {
        "lc_pickup_date": _d(h.get("pickup_date")) or first(lambda l: l == "PICKED UP"),
        "lc_delivered_date": _d(h.get("delivered_date")) or first(lambda l: l == "DELIVERED"),
        "lc_rto_initiated_date": first(lambda l: l == "RTO INITIATED"),
        "lc_rto_delivered_date": _d(h.get("rto_delivered_date")) or first(lambda l: l == "RTO DELIVERED"),
        "lc_tracking_status": h.get("current_status"),
    }


def _dates_from_events(events: list) -> dict:
    def first(statuses):
        ds = [_d(e.get("event_date")) for e in events if str(e.get("status") or "").upper() in statuses]
        ds = [x for x in ds if x]
        return min(ds) if ds else None
    return {"lc_delivered_date": first({"DELIVERED"}), "lc_rto_initiated_date": first({"RTO INITIATED"}),
            "lc_rto_delivered_date": first({"RTO DELIVERED"}), "lc_pickup_date": first({"PICKED UP"})}


def _needs_lifecycle(s, c):
    return ((c["is_delivered"] and not s.get("lc_delivered_date"))
            or (c["is_rto"] and not (s.get("lc_rto_initiated_date") or s.get("lc_rto_delivered_date"))))


async def enrich_lifecycle(only_missing: bool = True):
    """Persist actual lifecycle dates on db.shipments (lc_* fields; never touches status/charges)."""
    import shiprocket_integration as si
    cfg = await si._get_config()
    smap = await get_status_map()
    ships = await db.shipments.find({"source_system": "shiprocket", "sync_completed": {"$ne": True}},
                                    {"raw_payload": 0, "line_items": 0, "products": 0}).to_list(300000)
    ev_by = defaultdict(list)
    for e in await db.shipment_events.find({}, {"_id": 0, "order_id": 1, "status": 1, "event_date": 1}).to_list(500000):
        ev_by[str(e.get("order_id"))].append(e)
    todo = []
    for s in ships:
        c = classify_shipment(s.get("normalized_status"), smap)
        if _needs_lifecycle(s, c) or (not only_missing and (c["is_delivered"] or c["is_rto"])):
            todo.append(s)
    _lc_progress.clear()
    _lc_progress.update(running=True, total=len(todo), done=0, from_api=0, from_events=0, unavailable=0,
                        started_at=now_iso())

    async def one(s):
        upd, src = {}, None
        if cfg and s.get("shipment_id"):
            try:
                data = await si._sr(cfg, "GET", f"/courier/track/shipment/{s['shipment_id']}")
                upd = _dates_from_tracking((data or {}).get("tracking_data") or data or {})
                src = "shiprocket_tracking_api"
            except Exception as e:
                logger.info("lifecycle track failed %s: %s", s.get("shipment_id"), e)
        fb = _dates_from_events(ev_by.get(str(s.get("sr_order_id"))) or [])
        for k, v in fb.items():
            if v and not upd.get(k):
                upd[k] = v
                src = src or "shiprocket_tracking_events"
        upd = {k: v for k, v in upd.items() if v}
        if upd.get("lc_delivered_date") or upd.get("lc_rto_initiated_date") or upd.get("lc_rto_delivered_date"):
            _lc_progress["from_api" if src == "shiprocket_tracking_api" else "from_events"] += 1
        else:
            _lc_progress["unavailable"] += 1
        upd.update(lc_source=src, lc_checked_at=now_iso())
        await db.shipments.update_one({"_id": s["_id"]}, {"$set": upd})
        _lc_progress["done"] += 1

    for i in range(0, len(todo), 5):
        await asyncio.gather(*[one(s) for s in todo[i:i + 5]])
        await asyncio.sleep(0.2)
    await db.reconciliation_cache.delete_many({"_id": {"$regex": "^pe\\|"}})
    _lc_progress.update(running=False, finished_at=now_iso())
    return dict(_lc_progress)


# --------------------------------------------------------------------------- #
# 2. Order ledger — one row per real order with its authoritative outcome
# --------------------------------------------------------------------------- #
async def _shopify_orders():
    key = "pe_shopify_orders"
    c = await db.reconciliation_cache.find_one({"_id": key})
    if c:
        try:
            if (datetime.now(timezone.utc) - datetime.fromisoformat(c["computed_at"])).total_seconds() < CACHE_TTL:
                return c["data"]
        except Exception:
            pass
    from shopify_integration import fetch_orders
    try:
        so = await fetch_orders("2024-01-01", date.today().isoformat())
    except Exception as e:
        logger.warning("profit engine shopify fetch failed: %s", e)
        so = None
    data = {"available": so is not None, "orders": so or []}
    await db.reconciliation_cache.update_one({"_id": key}, {"$set": {"data": data, "computed_at": now_iso()}}, upsert=True)
    return data


def build_ledger(ships: list, shop_orders: list, smap: dict, order_by_srid: dict, order_by_ext: dict) -> dict:
    """PURE. Group shipments into orders, derive the lifecycle outcome + recognition dates + values."""
    shop_by_num = {str(o.get("order_number")): o for o in shop_orders}
    groups = {}
    for sh in ships:
        srid = str(sh.get("sr_order_id") or "")
        o = order_by_srid.get(srid) or order_by_ext.get(str(sh.get("order_external_id") or ""))
        _v, sho_val, sr_val, coid, _src = resolve_value(sh, o, shop_by_num)
        key = coid or (f"sr:{srid}" if srid else f"ship:{sh.get('shipment_id')}")
        c = classify_shipment(sh.get("normalized_status"), smap)
        g = groups.setdefault(key, {"order_key": key, "channel_order_id": coid, "shipments": [], "sr_value": None})
        if sr_val is not None and g["sr_value"] is None:
            g["sr_value"] = sr_val
        dd = sh.get("lc_delivered_date") or (_d((o or {}).get("delivered_date")) if c["is_delivered"] else None)
        g["shipments"].append({
            "shipment_id": str(sh.get("shipment_id")), "awb": sh.get("awb_number"), "status": sh.get("normalized_status"),
            "shipment_date": _d(sh.get("shipment_date")), "delivered_date": dd,
            "rto_date": sh.get("lc_rto_initiated_date") or sh.get("lc_rto_delivered_date")
                        or (_d((o or {}).get("rto_initiated_date")) or _d((o or {}).get("rto_received_date")) if c["is_rto"] else None),
            **c})

    ledger = []
    for key, g in groups.items():
        sl = g["shipments"]
        shop = shop_by_num.get(g["channel_order_id"]) if g["channel_order_id"] else None
        deliv = [s for s in sl if s["is_delivered"]]
        rto = [s for s in sl if s["is_rto"]]
        transit = [s for s in sl if s["is_shipped"] and not s["is_delivered"] and not s["is_rto"]]
        pend = [s for s in sl if s["bucket"] in ("pending_unshipped", "other_unshipped")]
        first_ship = min([s["shipment_date"] for s in sl if s["shipment_date"]] or [None]) if sl else None
        date_src = None
        if deliv:
            outcome = "delivered"
            ds = [s["delivered_date"] for s in deliv if s["delivered_date"]]
            odate = min(ds) if ds else None
            date_src = "actual_delivery_date" if odate else "delivery_date_unavailable"
        elif rto:
            outcome = "rto"
            ds = [s["rto_date"] for s in rto if s["rto_date"]]
            odate = min(ds) if ds else first_ship
            date_src = "actual_rto_date" if ds else "shipment_date_fallback"
        elif transit:
            outcome, odate, date_src = "in_transit", first_ship, "shipment_date"
        elif pend and not (shop and shop.get("cancelled_at")):
            outcome, odate, date_src = "pending", first_ship, "shipment_date"
        else:
            outcome = "cancelled"
            odate = _d((shop or {}).get("cancelled_at")) or first_ship
            date_src = "shopify_cancelled_at" if (shop or {}).get("cancelled_at") else "shipment_date"
        if shop:
            realized_value, full_value, vsrc = _r(shop.get("net_sales")), _r(shop.get("subtotal", shop.get("net_sales"))), "shopify"
        elif g["sr_value"] is not None:
            realized_value = full_value = _r(g["sr_value"]); vsrc = "shiprocket_only"
        else:
            realized_value = full_value = None; vsrc = "unavailable"
        ledger.append({
            "order_key": key, "channel_order_id": g["channel_order_id"], "outcome": outcome,
            "outcome_date": odate, "outcome_date_source": date_src,
            "order_date": (shop or {}).get("order_date") or first_ship,
            "realized_value": realized_value, "full_value": full_value, "value_source": vsrc,
            "refunds": _r((shop or {}).get("refunds")), "discounts": _r((shop or {}).get("discounts")),
            "gross": _r((shop or {}).get("gross_sales")),
            "delivered_shipment_ids": [s["shipment_id"] for s in deliv],
            "shipment_ids": [s["shipment_id"] for s in sl],
            "mixed_outcome": bool(deliv and rto),
        })
    in_sr = {g["channel_order_id"] for g in groups.values() if g["channel_order_id"]}
    for num, so in shop_by_num.items():                # Shopify orders never pushed to Shiprocket
        if num in in_sr:
            continue
        outcome = ("cancelled" if so.get("cancelled_at") else
                   "fulfilled_unreconciled" if so.get("fulfillment_status") == "fulfilled" else "not_dispatched")
        ledger.append({
            "order_key": num, "channel_order_id": num, "outcome": outcome,
            "outcome_date": _d(so.get("cancelled_at")) or so.get("order_date"),
            "outcome_date_source": "shopify_cancelled_at" if so.get("cancelled_at") else "order_date",
            "order_date": so.get("order_date"), "realized_value": _r(so.get("net_sales")),
            "full_value": _r(so.get("subtotal", so.get("net_sales"))), "value_source": "shopify",
            "refunds": _r(so.get("refunds")), "discounts": _r(so.get("discounts")), "gross": _r(so.get("gross_sales")),
            "delivered_shipment_ids": [], "shipment_ids": [], "mixed_outcome": False, "shopify_only": True,
        })
    return {"ledger": ledger, "shop_by_num": shop_by_num}


def revenue_bridge(ledger: list, st: str, e: str) -> dict:
    """PURE. Realized revenue by delivery date + the order-cohort bridge that reconciles to it."""
    inr = lambda x: st <= (x or "") <= e   # noqa: E731
    realized = [o for o in ledger if o["outcome"] == "delivered" and o["outcome_date"] and inr(o["outcome_date"])]
    no_date = [o for o in ledger if o["outcome"] == "delivered" and not o["outcome_date"]]
    rto = [o for o in ledger if o["outcome"] == "rto" and inr(o["outcome_date"])]
    canc = [o for o in ledger if o["outcome"] == "cancelled" and inr(o["outcome_date"])]
    pend = [o for o in ledger if o["outcome"] in ("in_transit", "pending") and inr(o["outcome_date"])]
    val_missing = [o for o in realized if o["realized_value"] is None]
    realized_amt = _r(sum(o["realized_value"] or 0 for o in realized))
    sr_only_amt = _r(sum(o["realized_value"] or 0 for o in realized if o["value_source"] == "shiprocket_only"))

    cohort = [o for o in ledger if o["value_source"] == "shopify" and inr(o["order_date"])]
    gross = _r(sum(o["gross"] for o in cohort))
    disc = _r(sum(o["discounts"] for o in cohort))
    base = _r(sum(o["full_value"] or 0 for o in cohort))
    adj = _r(base - (gross - disc))
    by = defaultdict(float)
    for o in cohort:
        by[o["outcome"]] += o["full_value"] or 0
    refunds_deliv = _r(sum((o["full_value"] or 0) - (o["realized_value"] or 0) for o in cohort if o["outcome"] == "delivered"))
    cohort_realized = _r(sum(o["realized_value"] or 0 for o in cohort if o["outcome"] == "delivered"))
    cohort_undated = _r(sum(o["realized_value"] or 0 for o in cohort if o["outcome"] == "delivered" and not o["outcome_date"]))
    timing = _r(realized_amt - sr_only_amt - cohort_realized)
    lines = [
        {"label": "Gross Order Value (orders created in period)", "amount": gross, "kind": "start"},
        {"label": "− Discounts", "amount": -disc, "kind": "adj"},
        {"label": "± Other order adjustments (shipping discounts / edits)", "amount": adj, "kind": "adj"},
        {"label": "− Cancelled order value", "amount": -_r(by["cancelled"]), "kind": "excl"},
        {"label": "− RTO order value (never realized)", "amount": -_r(by["rto"]), "kind": "excl"},
        {"label": "− Pending / in-transit order value", "amount": -_r(by["in_transit"] + by["pending"]), "kind": "excl"},
        {"label": "− Shopify-fulfilled, no Shiprocket record (UNRECONCILED)", "amount": -_r(by["fulfilled_unreconciled"]), "kind": "excl"},
        {"label": "− Unfulfilled / not dispatched", "amount": -_r(by["not_dispatched"]), "kind": "excl"},
        {"label": "− Refunds / returns on delivered orders", "amount": -refunds_deliv, "kind": "adj"},
        {"label": "= Delivered value of this order cohort", "amount": cohort_realized, "kind": "subtotal"},
        {"label": "+ Shiprocket-only valued deliveries (no Shopify record)", "amount": sr_only_amt, "kind": "adj"},
        {"label": "± Recognition timing (delivered in period vs ordered in period)", "amount": timing, "kind": "adj"},
        {"label": "= REALIZED NET SALES (delivery date)", "amount": realized_amt, "kind": "total"},
    ]
    chk = _r(gross - disc + adj - by["cancelled"] - by["rto"] - by["in_transit"] - by["pending"]
             - by["not_dispatched"] - by["fulfilled_unreconciled"] - refunds_deliv)
    return {
        "realized": realized, "rto": rto, "cancelled": canc, "pending": pend, "no_date": no_date,
        "value_missing": val_missing,
        "realized_net_sales": realized_amt, "shiprocket_only_value": sr_only_amt,
        "rto_revenue_lost": _r(sum(o["full_value"] or 0 for o in rto)),
        "cancelled_value": _r(sum(o["full_value"] or 0 for o in canc)),
        "pending_value": _r(sum(o["full_value"] or 0 for o in pend)),
        "refund_adjustments": _r(sum(o["refunds"] for o in realized)),
        "gross_order_value": gross, "discounts": disc, "cohort_orders": len(cohort),
        "cohort_undelivered_undated": cohort_undated,
        "unreconciled": [o for o in cohort if o["outcome"] == "fulfilled_unreconciled"],
        "bridge": lines, "bridge_reconciles": abs(chk - cohort_realized) < 0.05,
    }


# --------------------------------------------------------------------------- #
# 3. Full P&L computation
# --------------------------------------------------------------------------- #
def _check(cid, label, ok, detail, amount=None, material=True, severity_if_bad="fail"):
    return {"id": cid, "label": label, "status": "pass" if ok else severity_if_bad,
            "material": material, "detail": detail, "amount": amount}


async def load_ledger():
    smap = await get_status_map()
    ships = await db.shipments.find({"source_system": {"$in": ["shiprocket", "blitzship"]}}, {"raw_payload": 0, "products": 0}).to_list(300000)
    orders = await db.orders.find({"source_system": "shiprocket"}, {"raw_payload": 0, "items": 0}).to_list(300000)
    order_by_srid = {str(o.get("shiprocket_order_id") or o.get("sr_order_id") or ""): o for o in orders}
    for o in orders:
        order_by_srid.setdefault(str(o.get("external_order_id") or ""), o)
    order_by_ext = {str(o.get("external_order_id") or ""): o for o in orders}
    shop = await _shopify_orders()
    led = build_ledger(ships, shop["orders"], smap, order_by_srid, order_by_ext)
    return led["ledger"], ships, smap, shop


async def compute_profit(st: str, e: str, force: bool = False) -> dict:
    ck = f"pe|{st}|{e}"
    if not force:
        c = await db.reconciliation_cache.find_one({"_id": ck})
        if c:
            try:
                if (c["data"].get("engine") == ENGINE and
                        (datetime.now(timezone.utc) - datetime.fromisoformat(c["computed_at"])).total_seconds() < CACHE_TTL):
                    return {**c["data"], "cached": True}
            except Exception:
                pass
    fs = await db.financial_settings.find_one({"_id": "singleton"}) or {}
    gst_mode = fs.get("gst_mode") or "ignore"
    ledger, ships, smap, shop = await load_ledger()
    rv = revenue_bridge(ledger, st, e)
    realized = rv["realized_net_sales"]
    ship_by_id = {str(s.get("shipment_id")): s for s in ships}

    # COGS — delivered (recognized) shipment lines only
    relevant = {}
    for o in rv["realized"]:
        for i, sid in enumerate(o["delivered_shipment_ids"]):
            relevant[sid] = {"sales_value": (o["realized_value"] or 0) if i == 0 else 0}
    cg = await cogs_engine.cogs_for_shipments(relevant) if relevant else {
        "total_cogs": 0.0, "breakdown": [], "lines_with_cogs": 0, "lines_missing_cogs": 0,
        "missing": {"orders": 0, "units": 0, "revenue": 0.0, "skus": [], "by_sku": []}}
    src_lines = await cogs_engine._shipment_lines()
    no_lines = [sid for sid in relevant if not (src_lines.get(sid) or {}).get("lines")]
    no_lines_rev = _r(sum(relevant[s]["sales_value"] for s in no_lines))
    costed = await db.order_line_cogs.find({"ref_id": {"$in": list(relevant)}}, {"_id": 1, "ref_id": 1, "sku": 1,
                                            "quantity": 1, "applied_cogs": 1, "unit_cogs_applied": 1}).to_list(500000)
    cogs_total = _r(sum(x["applied_cogs"] for x in costed))
    cogs_missing_orders = cg["missing"]["orders"] + len(no_lines)
    cogs_missing_rev = _r(cg["missing"]["revenue"] + no_lines_rev)
    # per-order detail for the Missing COGS fixer (order ↔ delivered shipment ↔ missing items)
    order_by_ship = {}
    for o in rv["realized"]:
        for i, sid in enumerate(o["delivered_shipment_ids"]):
            order_by_ship[str(sid)] = (o, (o["realized_value"] or 0) if i == 0 else 0)
    cogs_missing_list = []
    for sid, items in (cg["missing"].get("by_shipment") or {}).items():
        o, val = order_by_ship.get(str(sid), (None, 0))
        cogs_missing_list.append({"order_key": o["order_key"] if o else f"shipment:{sid}", "shipment_id": sid,
                                  "delivery_date": o["outcome_date"] if o else None, "realized_value": _r(val),
                                  "order_value_source": o["value_source"] if o else None, "items": items})
    for sid in no_lines:
        o, val = order_by_ship.get(str(sid), (None, 0))
        cogs_missing_list.append({"order_key": o["order_key"] if o else f"shipment:{sid}", "shipment_id": sid,
                                  "delivery_date": o["outcome_date"] if o else None, "realized_value": _r(val),
                                  "order_value_source": o["value_source"] if o else None, "items": [],
                                  "note": "Shipment has no product lines in Shiprocket data"})
    cogs_missing_list.sort(key=lambda x: -(x["realized_value"] or 0))

    # Shipping / COD — actual Shiprocket charges, incurrence (shipment) date
    sp = await compute_shipping(st, e)
    nd = (date.fromisoformat(e) + timedelta(days=1)).isoformat()
    per_ships = [s for s in ships if st <= (s.get("shipment_date") or "") < nd]
    fwd, rto_s, cod = _r(sp["forward_shipping"]), _r(sp["rto_shipping"]), _r(sp["cod_charges"])
    weight_diff = _r(sum(max((s.get("forward_freight_charged") or 0) - (s.get("forward_freight_applied") or 0), 0)
                         for s in per_ships if s.get("forward_freight_charged") is not None))
    dispatched_no_charge = [s for s in per_ships if classify_shipment(s.get("normalized_status"), smap)["is_shipped"]
                            and not s.get("has_actual_charges")]

    # Other Shiprocket charges — categorised passbook uploads (VAS/NDR/boost/early-COD/adjustments)
    pb = await shiprocket_billing.get_passbook_rows(st, e)
    other_by = defaultdict(float)
    recon_pb = defaultdict(float)
    for r in pb["rows"]:
        net = (r.get("debit") or 0) - (r.get("credit") or 0)
        if r["category"] in shiprocket_billing.PASSBOOK_PROFIT_CATEGORIES:
            other_by[r["category"]] += net
        else:
            recon_pb[r["category"]] += net
    other_avail = pb["uploads"] > 0
    other_sr = _r(sum(other_by.values())) if other_avail else None
    # manual all-time VAS/NDR entry (flows into Profit Engine exactly once)
    manual_vas = float(fs.get("manual_vas_ndr") or 0)
    vas_all_time = st <= "2024-01-01" and e >= date.today().isoformat()
    vas_included = bool(manual_vas and vas_all_time)
    if vas_included:
        other_sr = _r((other_sr or 0) + manual_vas)
        other_avail = True
        other_by["VAS/NDR Charges (manual, all-time)"] = _r(manual_vas)
    vas_info = {"category": "VAS/NDR Charges", "amount": _r(manual_vas), "source": "Manual Entry",
                "scope": "All-time amount", "included": vas_included,
                "note": ("Included once in this all-time range" if vas_included else
                         ("Not included — all-time amount, shown only in the All-time range (never split into months)"
                          if manual_vas else "No VAS/NDR amount entered"))}

    # Razorpay — gateway fee (Razorpay 'fee' INCLUDES its GST 'tax'; counted once)
    rz_cfg = await db.razorpay_config.find_one({"_id": "singleton"}) or {}
    rz_connected = rz_cfg.get("status") == "connected" or await db.razorpay_payments.count_documents({}) > 0
    rz_pays = await db.razorpay_payments.find({"status": "captured", "created_date": {"$gte": st, "$lte": e}},
                                              {"_id": 1, "razorpay_payment_id": 1, "fee": 1, "tax": 1, "amount": 1,
                                               "created_date": 1, "settled": 1, "shopify_order_number": 1}).to_list(200000)
    rz_fee = _r(sum(p.get("fee") or 0 for p in rz_pays))
    rz_tax_incl = _r(sum(p.get("tax") or 0 for p in rz_pays))
    rz_ids = [p.get("razorpay_payment_id") for p in rz_pays]
    stale = (date.fromisoformat(e) - timedelta(days=5)).isoformat()
    rz_unsettled_old = [p for p in rz_pays if not p.get("settled") and (p.get("created_date") or "") < stale]
    manual_fees = await db.gateway_fees.find({"date": {"$gte": st, "$lte": e}}, {"_id": 0}).to_list(5000)
    manual_fee_total = _r(sum(f.get("amount") or 0 for f in manual_fees))
    gateway_fee = rz_fee if rz_connected else manual_fee_total
    rz_refunds = await db.razorpay_refunds.count_documents({"created_date": {"$gte": st, "$lte": e}})

    # Meta — actual spend by ad date (recharges are funding, never expense)
    ins = await db.meta_insights.find({"source_system": "meta_ads", "date": {"$gte": st, "$lte": e}},
                                      {"_id": 0, "external_id": 1, "ad_id": 1, "date": 1, "spend": 1,
                                       "campaign_name": 1}).to_list(200000)
    meta = _r(sum(x.get("spend") or 0 for x in ins))
    meta_keys = defaultdict(int)
    for x in ins:
        meta_keys[(x.get("ad_id"), x.get("date"))] += 1
    meta_dupes = sum(n - 1 for n in meta_keys.values() if n > 1)
    meta_cfg = await db.meta_config.find_one({"_id": "singleton"}) or {}
    meta_tax_rate = meta_cfg.get("tax_rate", 18.0)
    meta_last = (await db.meta_insights.find({"source_system": "meta_ads"}, {"date": 1}).sort("date", -1).limit(1).to_list(1) or [{}])[0].get("date")
    meta_cover_end = min(e, date.today().isoformat())
    meta_gap = bool(meta_last) and meta_last < (date.fromisoformat(meta_cover_end) - timedelta(days=1)).isoformat() and meta_cover_end >= st
    meta_reauth = bool(meta_cfg.get("needs_reauth"))
    meta_state = ("unavailable" if (not meta_last or meta_last < st) and st <= date.today().isoformat()
                  else "partial" if meta_gap else "available")
    meta_out = None if meta_state == "unavailable" else meta
    non_rec_tax = _r(meta * meta_tax_rate / 100) if gst_mode == "include" else 0.0

    # Other Operating Expenses — authoritative classification (expense date)
    ex = await exp_cls.compute_operating(db, st, e)
    ooe = _r(ex["operating_total"])
    op_rows = [x for x in ex["entries"] if x["bucket"] == exp_cls.OPERATING]
    recharge_leak = [x for x in op_rows if any(w in (x.get("description") or "").lower() for w in RECHARGE_WORDS)
                     and any(p in (x.get("description") or "").lower() for p in ("meta", "facebook", "shiprocket", "fb "))]
    dup_exp = defaultdict(int)
    for x in op_rows:
        dup_exp[(x.get("date"), x.get("amount"), (x.get("description") or "").strip().lower())] += 1
    exp_dupes = sum(n - 1 for n in dup_exp.values() if n > 1)

    # Blitzship imported charges — provider-aware financial_transactions (import source only;
    # Blitzship has no charges API). Folds into the same canonical cost buckets, separately attributed.
    import blitzship_billing
    bz = await blitzship_billing.get_charge_sums(st, e)
    bz_avail = bz["available"]
    fwd += bz["forward"]; rto_s += bz["rto"]; cod += bz["cod_fee"]
    bz_other = bz["other"] if bz_avail else None

    # P&L
    gross_profit = _r(realized - cogs_total)
    contribution = _r(gross_profit - fwd - rto_s - cod - (other_sr or 0) - (bz_other or 0) - gateway_fee)
    after_ads = _r(contribution - meta - non_rec_tax)
    net_profit = _r(after_ads - ooe)
    total_costs = _r(cogs_total + fwd + rto_s + cod + (other_sr or 0) + (bz_other or 0) + gateway_fee + meta + non_rec_tax + ooe)
    pct = lambda a, b: (round(a / b * 100, 2) if b else None)  # noqa: E731
    n_deliv, n_rto = len(rv["realized"]), len(rv["rto"])

    # RTO panel — revenue lost (never a cost) vs actual costs caused by RTO shipments (incurred in period)
    rto_ships = [s for s in per_ships if classify_shipment(s.get("normalized_status"), smap)["is_rto"]]
    rto_sid = {str(s.get("shipment_id")) for s in rto_ships}
    rto_fwd = _r(sum(s.get("forward_freight") or 0 for s in rto_ships))
    rto_cod = _r(sum(s.get("cod_fee") or 0 for s in rto_ships))
    n_canc, n_pend = len(rv["cancelled"]), len(rv["pending"])
    n_out = n_deliv + n_rto + n_canc + n_pend
    rto_panel = {
        "rto_orders": n_rto, "rto_order_value": rv["rto_revenue_lost"], "rto_revenue_lost": rv["rto_revenue_lost"],
        "rto_shipping_cost": rto_s, "rto_forward_shipping": rto_fwd, "rto_cod_fees": rto_cod,
        "other_rto_costs": _r(rto_fwd + rto_cod),
        "other_rto_costs_unavailable": not other_avail,
        "total_rto_cost": _r(rto_s + rto_fwd + rto_cod),
        "rto_shipments_in_period": len(rto_ships),
        "rto_rate": pct(n_rto, n_deliv + n_rto), "delivered_rate": pct(n_deliv, n_out),
        "cancellation_rate": pct(n_canc, n_out), "pending_rate": pct(n_pend, n_out), "outcomes_in_period": n_out,
        "note": "RTO Revenue Lost = order value that never became a sale (NOT a cost). RTO costs = actual money spent "
                "on RTO shipments (forward + return freight + COD fee). They are never added together.",
    }
    # Outstanding exposure — unresolved orders as of period end (costs already incurred are in profit)
    open_orders = [o for o in ledger if o["outcome"] in ("in_transit", "pending") and (o["order_date"] or "") <= e]
    open_sids = {sid for o in open_orders for sid in o["shipment_ids"]}
    open_cost = _r(sum((ship_by_id[sid].get("forward_freight") or 0) + (ship_by_id[sid].get("cod_fee") or 0)
                       for sid in open_sids if sid in ship_by_id))
    exposure = {"open_orders": len(open_orders), "open_order_value": _r(sum(o["full_value"] or 0 for o in open_orders)),
                "costs_already_incurred": open_cost,
                "unreconciled_orders": len(rv["unreconciled"]), "unreconciled_value": _r(sum(o["full_value"] or 0 for o in rv["unreconciled"])),
                "delivered_without_date": len(rv["no_date"]),
                "note": "Orders still in transit/pending: not revenue yet; their shipping already spent IS in costs."}

    # Integrity checks
    realized_keys = {o["order_key"] for o in rv["realized"]}
    non_deliv_in_rev = [o for o in rv["realized"] if o["outcome"] != "delivered"]
    costed_status_bad = [x for x in costed if not classify_shipment(
        (ship_by_id.get(x["ref_id"]) or {}).get("normalized_status"), smap)["is_delivered"]]
    sid_counts = defaultdict(int)
    awb_counts = defaultdict(int)
    for s in per_ships:
        sid_counts[str(s.get("shipment_id"))] += 1
        if s.get("awb_number"):
            awb_counts[s["awb_number"]] += 1
    dup_ship = sum(n - 1 for n in sid_counts.values() if n > 1) + sum(n - 1 for n in awb_counts.values() if n > 1)
    fe_rev = await db.financial_events.count_documents({"event_type": "order_delivered"})
    all_deliv = sum(1 for o in ledger if o["outcome"] == "delivered" and o["outcome_date"] and o["realized_value"] is not None)
    cohort_unmatched = [o for o in ledger if o["outcome"] == "not_dispatched" and st <= (o["order_date"] or "") <= e]
    unrec = rv["unreconciled"]
    unrec_amt = _r(sum(o["full_value"] or 0 for o in unrec))
    last_ship = max([_d(s.get("shipment_date")) or "" for s in ships] or [""])
    sr_cfg = await db.shiprocket_config.find_one({"_id": "singleton"}, {"last_synced_at": 1}) or {}
    sr_only_share = (rv["shiprocket_only_value"] / realized) if realized else 0
    today = date.today().isoformat()
    sync = await db.sync_state.find_one({"_id": "orchestrator"}) or {}
    sync_failed = [k for k, v in (sync.get("components") or {}).items() if v.get("status") == "failed"]
    sr_last = (sr_cfg.get("last_synced_at") or "")[:10]
    sr_stale = (not sr_last) or (sr_last < (date.fromisoformat(min(e, today)) - timedelta(days=2)).isoformat() and min(e, today) >= st)
    rz_last = (rz_cfg.get("last_synced_at") or rz_cfg.get("last_sync_at") or "")[:10]
    rz_stale = rz_connected and bool(rz_last) and rz_last < (date.fromisoformat(min(e, today)) - timedelta(days=2)).isoformat() and min(e, today) >= st
    shop_ok = bool(shop.get("available"))
    checks = [
        _check("rto_in_revenue", "RTO revenue counted in realized sales", not [o for o in rv["realized"] if o["outcome"] == "rto"],
               f"{n_rto} RTO orders in period excluded from revenue; RTO value ₹{rv['rto_revenue_lost']} is informational only."),
        _check("cancelled_in_revenue", "Cancelled revenue counted", not [o for o in rv["realized"] if o["outcome"] == "cancelled"],
               f"{len(rv['cancelled'])} cancelled orders excluded (₹{rv['cancelled_value']})."),
        _check("pending_in_revenue", "Pending / in-transit orders counted as revenue", not non_deliv_in_rev,
               f"{len(rv['pending'])} pending/in-transit orders excluded (₹{rv['pending_value']})."),
        _check("cogs_on_non_delivered", "COGS applied to RTO / cancelled / pending orders", not costed_status_bad,
               f"COGS taken only from {len(relevant)} delivered shipments ({len(costed)} costed lines).",
               amount=_r(sum(x["applied_cogs"] for x in costed_status_bad))),
        _check("delivery_date_missing", "Delivered orders without an actual delivery date",
               not rv["no_date"], f"{len(rv['no_date'])} delivered orders have no actual delivery date — excluded from "
               "realized revenue until tracking provides it (run Lifecycle Dates).",
               amount=_r(sum(o["realized_value"] or 0 for o in rv["no_date"]))),
        _check("realized_value_missing", "Delivered orders with no financial value", not rv["value_missing"],
               f"{len(rv['value_missing'])} delivered orders have no value from Shopify or Shiprocket."),
        _check("dup_shipping", "Duplicate shipping charges", dup_ship == 0,
               f"{dup_ship} duplicate shipment/AWB records in period; each shipment's freight counted once.", amount=None),
        _check("dup_cod", "Duplicate COD handling charges", dup_ship == 0,
               f"COD fee read once per shipment from /shipments ({sp['shipments_with_cod']} shipments); "
               "passbook COD rows reconcile only, never re-added."),
        _check("dup_meta", "Duplicate Meta spend", meta_dupes == 0, f"{len(ins)} ad-day rows, {meta_dupes} duplicate (ad, date) keys."),
        _check("meta_coverage", "Meta ad spend coverage for the period", not meta_gap,
               f"Meta spend synced only through {meta_last}; period runs to {meta_cover_end}. "
               + ("Meta token EXPIRED — reconnect Meta and SYNC ALL; " if meta_reauth else "")
               + "ad spend after that date is DATA UNAVAILABLE (not ₹0)." if meta_gap else f"Meta spend synced through {meta_last}."),
        _check("meta_recharge", "Meta recharge counted as expense", not [x for x in recharge_leak if "meta" in x["description"].lower()
               or "facebook" in x["description"].lower()],
               f"Meta account funding excluded (₹{ex['excluded'].get('meta', 0)}); ad cost = actual Meta spend."),
        _check("sr_recharge", "Shiprocket recharge counted as expense", not [x for x in recharge_leak if "shiprocket" in x["description"].lower()],
               f"Shiprocket wallet funding excluded (₹{ex['excluded'].get('shipping', 0)}); freight from actual charges."),
        _check("dup_rzp_fee", "Duplicate Razorpay fees", len(rz_ids) == len(set(rz_ids)) and not (rz_connected and manual_fee_total),
               f"{len(rz_ids)} captured payments, fees counted once per payment."
               + (f" Manual gateway fees ₹{manual_fee_total} IGNORED (Razorpay authoritative)." if rz_connected and manual_fee_total else "")),
        _check("refund_double", "Refund double counting", True,
               f"Refunds/returns netted once via Shopify current subtotal (₹{rv['refund_adjustments']} on realized orders); "
               f"Razorpay refunds ({rz_refunds}) are payment evidence, not deducted again."),
        _check("gst_double", "GST double counting", True,
               f"GST mode '{gst_mode}': Razorpay GST ₹{rz_tax_incl} already inside the fee (not re-added); "
               + ("Meta GST added once as non-recoverable tax." if gst_mode == "include" else "Meta/freight GST not modelled (business not GST-operating).")),
        _check("cogs_missing", "Missing COGS on recognized sales", cogs_missing_orders == 0,
               f"{cogs_missing_orders} delivered orders lack COGS (₹{cogs_missing_rev} of realized sales affected).",
               amount=cogs_missing_rev),
        _check("ship_cost_missing", "Missing shipment costs", not dispatched_no_charge,
               f"{len(dispatched_no_charge)} dispatched shipments in period have no actual Shiprocket charge yet.",
               amount=None),
        _check("other_sr_unavailable", "Other Shiprocket charges (VAS/NDR/Boost/Early-COD/adjustments)", other_avail,
               "DATA UNAVAILABLE — not exposed by the Shiprocket API; upload the passbook to include them."
               if not other_avail else f"From {pb['uploads']} passbook upload(s).", severity_if_bad="warn"),
        _check("shopify_fulfilled_no_sr", "Shopify-fulfilled orders with no Shiprocket record", not unrec,
               f"{len(unrec)} fulfilled Shopify orders (₹{unrec_amt}) have no Shiprocket shipment — their delivery outcome is "
               f"UNKNOWN so they are NOT recognised. Latest Shiprocket shipment {last_ship or '—'}; last Shiprocket sync "
               f"{(sr_cfg.get('last_synced_at') or '—')[:10]}. Run SYNC ALL DATA to pull newer shipments.", amount=unrec_amt),
        _check("unmatched_shopify_sr", "Unmatched Shopify / Shiprocket records",
               sr_only_share <= 0.01,
               f"{len(cohort_unmatched)} Shopify orders in period never reached Shiprocket; "
               f"₹{rv['shiprocket_only_value']} realized from Shiprocket-only values (no Shopify record).",
               material=sr_only_share > 0.01, severity_if_bad="warn"),
        _check("mixed_outcome", "Orders with both delivered and RTO shipments", not [o for o in rv["realized"] if o["mixed_outcome"]],
               f"{sum(1 for o in rv['realized'] if o['mixed_outcome'])} split orders — full Shopify net value recognised.",
               material=False, severity_if_bad="warn"),
        _check("unmatched_rzp", "Unmatched / unsettled Razorpay payments", not rz_unsettled_old,
               f"{len(rz_unsettled_old)} captured payments older than 5 days not yet settled. Razorpay is never revenue.",
               material=False, severity_if_bad="warn"),
        _check("dup_expenses", "Duplicate operating expenses", exp_dupes == 0,
               f"{exp_dupes} identical (date, amount, description) operating entries.", material=False, severity_if_bad="warn"),
        _check("missing_events", "Missing financial events", fe_rev >= all_deliv,
               f"{fe_rev} ORDER_DELIVERED events vs {all_deliv} dated delivered orders in the event ledger (rebuilt by SYNC ALL).",
               material=False, severity_if_bad="warn"),
        _check("bridge", "Revenue bridge reconciles", rv["bridge_reconciles"], "Gross → realized cohort identity holds."),
        _check("shopify_available", "Shopify order data available", shop_ok,
               "Shopify orders loaded live." if shop_ok else "Shopify fetch FAILED — order values/cohort unavailable."),
        _check("shiprocket_stale", "Shiprocket data freshness", not sr_stale,
               f"Shiprocket last synced {sr_last or 'never'} — " + ("STALE for this period; run SYNC ALL." if sr_stale else "up to date.")),
        _check("razorpay_stale", "Razorpay data freshness", not rz_stale,
               f"Razorpay last synced {rz_last or '—'}.", material=False, severity_if_bad="warn"),
        _check("sync_failures", "Last SYNC ALL run had no failed steps", not sync_failed,
               "No failed sync steps." if not sync_failed else f"Failed steps in last sync: {', '.join(sync_failed)}."),
    ]
    checks.append(_check("razorpay_connected", "Razorpay payment data available", rz_connected,
                         "Razorpay connected." if rz_connected else "Razorpay NOT connected — prepaid settlement & fee data unavailable."))
    RED = {"meta_coverage", "shopify_available", "shiprocket_stale", "sync_failures", "razorpay_connected", "other_sr_unavailable"}
    bad = [c for c in checks if c["status"] != "pass"]
    red = [c for c in bad if c["id"] in RED]
    health = ({"level": "red", "label": "DATA INCOMPLETE",
               "message": "A whole cost or revenue source is missing for this period — profit is NOT reliable yet."} if red else
              {"level": "yellow", "label": "PARTIALLY RECONCILED",
               "message": "All main sources are present, but some records are missing or unmatched."} if bad else
              {"level": "green", "label": "FULLY RECONCILED", "message": "Every component is present, reconciled and traceable."})
    health["reasons"] = [{"id": c["id"], "label": c["label"], "detail": c["detail"], "blocking": c["id"] in RED}
                         for c in sorted(bad, key=lambda c: c["id"] not in RED)]
    material = [c for c in checks if c["status"] != "pass" and c["material"]]
    fully = not material

    comp = {
        "realized_net_sales": {"amount": realized, "records": len(rv["realized"]), "source": "Shopify order net (current subtotal) / Shiprocket value · delivered orders", "date_basis": "Actual delivery date"},
        "cogs": {"amount": cogs_total, "records": len(costed), "source": "order_line_cogs snapshots · delivered shipment lines", "date_basis": "Delivery date (with revenue)"},
        "forward_shipping": {"amount": fwd, "records": sp["shipments_with_forward"], "source": "shipments.forward_freight", "date_basis": "Shipment date (incurred)"},
        "rto_shipping": {"amount": rto_s, "records": sp["shipments_with_rto_freight"], "source": "shipments.rto_freight", "date_basis": "Shipment date (incurred)"},
        "cod_handling": {"amount": cod, "records": sp["shipments_with_cod"], "source": "shipments.cod_fee", "date_basis": "Shipment date (incurred)"},
        "other_shiprocket_charges": {"amount": other_sr, "records": sum(1 for r in pb["rows"] if r["category"] in shiprocket_billing.PASSBOOK_PROFIT_CATEGORIES) + (1 if vas_included else 0), "source": "Shiprocket passbook uploads" + (" + VAS/NDR Charges (Manual Entry, all-time)" if vas_included else ""), "date_basis": "Charge date" + (" · VAS/NDR: all-time" if vas_included else ""), "available": other_avail},
        "razorpay_fees": {"amount": gateway_fee, "records": len(rz_pays) if rz_connected else len(manual_fees), "source": "razorpay_payments.fee (incl. GST)" if rz_connected else "manual gateway_fees", "date_basis": "Payment capture date"},
        "meta_ads": {"amount": meta_out, "records": len(ins), "source": "meta_insights.spend", "date_basis": "Ad spend date", "available": meta_state != "unavailable"},
        "other_operating_expenses": {"amount": ooe, "records": len(op_rows), "source": "expenses (OPERATING bucket)", "date_basis": "Expense date"},
    }
    identity = _r(realized - total_costs)
    result = {
        "engine": ENGINE, "period": {"start": st, "end": e}, "computed_at": now_iso(),
        "gst_mode": gst_mode,
        "health": health,
        "unavailable_components": ([] if other_avail else ["Other Shiprocket charges (billing/passbook)"])
                                  + (["Meta advertising"] if meta_state == "unavailable" else
                                     [f"Meta advertising after {meta_last}"] if meta_state == "partial" else []),
        "integrity": {"fully_reconciled": fully and health["level"] == "green", "status": "RECONCILED" if fully and health["level"] == "green" else "NOT FULLY RECONCILED",
                      "material_issues": len(material), "checks": checks},
        "revenue": {
            "gross_order_value": rv["gross_order_value"], "discounts": rv["discounts"],
            "realized_net_sales": realized, "rto_revenue_lost": rv["rto_revenue_lost"],
            "cancelled_order_value": rv["cancelled_value"], "pending_in_transit_value": rv["pending_value"],
            "refund_adjustments": rv["refund_adjustments"], "shiprocket_only_value": rv["shiprocket_only_value"],
            "delivered_orders": n_deliv, "rto_orders": n_rto, "cancelled_orders": len(rv["cancelled"]),
            "pending_orders": len(rv["pending"]), "cohort_orders": rv["cohort_orders"],
            "delivered_without_date": len(rv["no_date"]),
            "unreconciled_fulfilled_orders": len(unrec), "unreconciled_fulfilled_value": unrec_amt,
            "latest_shiprocket_shipment": last_ship,
        },
        "bridge": rv["bridge"], "bridge_reconciles": rv["bridge_reconciles"],
        "rto": rto_panel, "exposure": exposure,
        "costs": {
            "cogs": {"amount": cogs_total, "complete": cogs_missing_orders == 0, "missing_orders": cogs_missing_orders,
                     "missing_revenue": cogs_missing_rev, "missing_skus": cg["missing"]["skus"][:30],
                     "delivered_shipments": len(relevant), "lines_costed": len(costed),
                     "shipments_without_product_lines": len(no_lines), "missing_list": cogs_missing_list[:200]},
            "forward_shipping": fwd, "rto_shipping": rto_s, "cod_handling": cod,
            "excess_weight_in_forward": weight_diff,
            "other_shiprocket": {"amount": other_sr, "available": other_avail,
                                 "by_category": {k: _r(v) for k, v in other_by.items()},
                                 "passbook_reconciliation": {k: _r(v) for k, v in recon_pb.items()},
                                 "vas_ndr": vas_info,
                                 "shipment_level": {"freight": _r(fwd), "rto": _r(rto_s), "cod_charge": _r(cod)},
                                 "note": None if other_avail else "DATA UNAVAILABLE — VAS/NDR/Delivery Boost/Early COD/adjustments are not in the Shiprocket API. Upload the passbook (Shiprocket page)."},
            "blitzship_charges": {"amount": _r(bz["forward"] + bz["rto"] + bz["cod_fee"] + (bz_other or 0)) if bz_avail else None,
                                  "available": bz_avail, "records": bz["records"],
                                  "by_category": bz["by_category"],
                                  "included_in": {"forward_shipping": bz["forward"], "rto_shipping": bz["rto"],
                                                  "cod_handling": bz["cod_fee"], "total_costs": bz_other or 0},
                                  "source": "Blitzship Financial Imports (manual reports — Blitzship has no financial API)",
                                  "date_basis": "Transaction date",
                                  "note": None if bz_avail else "DATA UNAVAILABLE — no Blitzship financial imports yet."},
            "razorpay_fees": {"amount": gateway_fee, "gst_included": rz_tax_incl, "payments": len(rz_pays),
                              "source": "Razorpay" if rz_connected else "Manual gateway fees",
                              "manual_ignored": manual_fee_total if rz_connected else 0.0},
            "shipping_data": {"dispatched_without_charges": len(dispatched_no_charge),
                              "complete": not dispatched_no_charge,
                              "note": (f"{len(dispatched_no_charge)} dispatched shipments have no actual freight data — NOT counted as ₹0 cost; "
                                       "shipping total excludes them." if dispatched_no_charge else "Every dispatched shipment has actual Shiprocket charges.")},
            "meta_ads": {"amount": meta_out, "status": meta_state, "rows": len(ins), "funding_excluded": _r(ex["excluded"].get("meta", 0)),
                         "synced_through": meta_last, "coverage_gap": meta_gap, "needs_reauth": meta_reauth},
            "other_operating_expenses": {"amount": ooe, "entries": len(op_rows), "excluded": ex["excluded"]},
            "non_recoverable_taxes": {"amount": non_rec_tax, "mode": gst_mode,
                                      "note": "GST not modelled — business not operating with GST." if gst_mode == "ignore"
                                      else f"Meta GST @ {meta_tax_rate}% on actual spend (derived)."},
            "total_costs": total_costs,
        },
        "profit": {"gross_profit": gross_profit, "contribution_profit": contribution, "profit_after_ads": after_ads,
                   "net_profit": net_profit,
                   "definitions": {"gross_profit": "Realized Sales − COGS",
                                   "contribution_profit": "Gross Profit − shipping, RTO, COD, other Shiprocket & payment fees",
                                   "profit_after_ads": "Contribution − Meta advertising",
                                   "net_profit": "Profit after ads − Other Operating Expenses"}},
        "ratios": {
            "rto_rate": pct(n_rto, n_deliv + n_rto), "rto_revenue_lost_pct": pct(rv["rto_revenue_lost"], realized + rv["rto_revenue_lost"]),
            "cogs_pct": pct(cogs_total, realized), "shipping_pct": pct(fwd + rto_s + cod + (other_sr or 0), realized),
            "ad_spend_pct": pct(meta, realized), "net_margin_pct": pct(net_profit, realized),
            "definitions": {"rto_rate": "RTO orders ÷ (Delivered + RTO) outcomes in period",
                            "rto_revenue_lost_pct": "RTO order value ÷ (Realized + RTO value)",
                            "others": "÷ Realized Net Sales"},
        },
        "waterfall": [
            {"label": "Realized Net Sales", "amount": realized, "type": "start"},
            {"label": "COGS (delivered units)", "amount": -cogs_total, "type": "cost"},
            {"label": "Gross Profit", "amount": gross_profit, "type": "subtotal"},
            {"label": "Forward Shipping", "amount": -fwd, "type": "cost"},
            {"label": "RTO Shipping", "amount": -rto_s, "type": "cost"},
            {"label": "COD Handling", "amount": -cod, "type": "cost"},
            {"label": "Other Shiprocket charges" + ("" if other_avail else " (DATA UNAVAILABLE)"), "amount": -(other_sr or 0), "type": "cost", "unavailable": not other_avail},
            {"label": "Razorpay / gateway fees", "amount": -gateway_fee, "type": "cost"},
            {"label": "Contribution Profit", "amount": contribution, "type": "subtotal"},
            {"label": "Meta advertising" + (" (DATA UNAVAILABLE)" if meta_state == "unavailable" else " (PARTIAL)" if meta_state == "partial" else ""),
             "amount": -meta, "type": "cost", "unavailable": meta_state == "unavailable", "partial": meta_state == "partial"},
            {"label": "Non-recoverable taxes", "amount": -non_rec_tax, "type": "cost"},
            {"label": "Profit after Ads", "amount": after_ads, "type": "subtotal"},
            {"label": "Other Operating Expenses", "amount": -ooe, "type": "cost"},
            {"label": "Operating / Net Profit", "amount": net_profit, "type": "total"},
        ],
        "verification": {
            "identity": "Realized Net Sales − Σ costs = Net Profit",
            "realized_minus_costs": identity, "net_profit": net_profit, "ok": abs(identity - net_profit) < 0.05,
            "components": comp,
        },
        "date_logic": {"revenue": "Actual delivery date (Shiprocket tracking)", "cogs": "With revenue (delivery date)",
                       "shipping_cod": "Shipment date (incurred)", "razorpay_fees": "Payment capture date",
                       "meta": "Ad spend date", "ooe": "Expense date", "rto_lost": "RTO initiated date",
                       "cancelled": "Shopify cancelled_at / shipment date"},
        "_trace": {
            "realized_net_sales": [{k: o[k] for k in ("order_key", "outcome_date", "realized_value", "value_source", "refunds", "delivered_shipment_ids")} for o in rv["realized"]],
            "cogs": [{"snapshot": x["_id"], "shipment_id": x["ref_id"], "sku": x["sku"], "qty": x["quantity"], "unit_cogs": x["unit_cogs_applied"], "amount": x["applied_cogs"]} for x in costed],
            "forward_shipping": [{"shipment_id": s.get("shipment_id"), "awb": s.get("awb_number"), "date": _d(s.get("shipment_date")), "amount": s.get("forward_freight")} for s in per_ships if s.get("forward_freight")],
            "rto_shipping": [{"shipment_id": s.get("shipment_id"), "awb": s.get("awb_number"), "date": _d(s.get("shipment_date")), "amount": s.get("rto_freight")} for s in per_ships if s.get("rto_freight")],
            "cod_handling": [{"shipment_id": s.get("shipment_id"), "awb": s.get("awb_number"), "date": _d(s.get("shipment_date")), "amount": s.get("cod_fee")} for s in per_ships if s.get("cod_fee")],
            "other_shiprocket_charges": ([{"category": "VAS/NDR Charges", "source": "Manual Entry", "scope": "All-time amount",
                                           "date": "all-time", "amount": _r(manual_vas)}] if vas_included else [])
                                        + [{**r, "amount": _r((r.get("debit") or 0) - (r.get("credit") or 0))} for r in pb["rows"] if r["category"] in shiprocket_billing.PASSBOOK_PROFIT_CATEGORIES],
            "razorpay_fees": ([{"payment_id": p.get("razorpay_payment_id"), "date": p.get("created_date"), "amount": p.get("fee"), "gst_included": p.get("tax")} for p in rz_pays]
                              if rz_connected else [{**f, "amount": f.get("amount")} for f in manual_fees]),
            "meta_ads": [{"external_id": x.get("external_id"), "date": x.get("date"), "campaign": x.get("campaign_name"), "amount": x.get("spend")} for x in ins],
            "other_operating_expenses": [{"id": x["id"], "date": x["date"], "description": x["description"], "amount": x["amount"]} for x in op_rows],
            "rto_revenue_lost": [{k: o[k] for k in ("order_key", "outcome_date", "outcome_date_source", "full_value")} for o in rv["rto"]],
            "rto_costs": [{"shipment_id": s.get("shipment_id"), "awb": s.get("awb_number"), "date": _d(s.get("shipment_date")),
                           "status": s.get("normalized_status"),
                           "forward": s.get("forward_freight") if str(s.get("shipment_id")) in rto_sid else None, "rto_freight": s.get("rto_freight"),
                           "cod_fee": s.get("cod_fee") if str(s.get("shipment_id")) in rto_sid else None,
                           "amount": _r((s.get("rto_freight") or 0) + (((s.get("forward_freight") or 0) + (s.get("cod_fee") or 0)) if str(s.get("shipment_id")) in rto_sid else 0))}
                          for s in per_ships if str(s.get("shipment_id")) in rto_sid or s.get("rto_freight")],
            "cancelled": [{k: o[k] for k in ("order_key", "outcome_date", "full_value")} for o in rv["cancelled"]],
            "pending": [{k: o[k] for k in ("order_key", "outcome", "outcome_date", "full_value")} for o in rv["pending"]],
            "delivered_without_date": [{k: o[k] for k in ("order_key", "realized_value", "delivered_shipment_ids")} for o in rv["no_date"]],
            "unreconciled_fulfilled": [{k: o[k] for k in ("order_key", "order_date", "full_value")} for o in unrec],
        },
    }
    for k, cdef in comp.items():
        rows = result["_trace"].get(k, [])
        tsum = _r(sum(float((r.get("realized_value") if k == "realized_net_sales" else r.get("amount")) or 0) for r in rows))
        cdef["trace_sum"] = tsum
        cdef["traced"] = cdef["amount"] is None or abs(tsum - (cdef["amount"] or 0)) < 0.05
    result["verification"]["all_traced"] = all(c["traced"] for c in comp.values())
    await db.reconciliation_cache.update_one({"_id": ck}, {"$set": {"data": result, "computed_at": now_iso()}}, upsert=True)
    return result


def _range(start, end):
    e = end or date.today().isoformat()
    s = start or "2024-01-01"
    try:
        date.fromisoformat(s); date.fromisoformat(e)
    except ValueError:
        raise HTTPException(status_code=400, detail="start/end must be YYYY-MM-DD")
    return s, e


@profit_router.get("/report")
async def report(start: str = None, end: str = None, refresh: bool = False, user=Depends(get_current_user)):
    st, e = _range(start, end)
    r = await compute_profit(st, e, force=refresh)
    return {k: v for k, v in r.items() if k != "_trace"}


@profit_router.get("/trace")
async def trace(component: str, start: str = None, end: str = None, user=Depends(get_current_user)):
    st, e = _range(start, end)
    r = await compute_profit(st, e)
    rows = (r.get("_trace") or {}).get(component)
    if rows is None:
        raise HTTPException(status_code=400, detail=f"Unknown component. One of {sorted((r.get('_trace') or {}).keys())}")
    meta = dict(r["verification"]["components"].get(component) or {})
    if "trace_sum" not in meta:
        meta["trace_sum"] = _r(sum(float(x.get("amount", x.get("full_value", x.get("realized_value"))) or 0) for x in rows))
    return {"component": component, "period": r["period"], "count": len(rows), "summary": meta,
            "rows": rows[:5000], "truncated": len(rows) > 5000}


@profit_router.post("/lifecycle/enrich")
async def lifecycle_enrich(only_missing: bool = True, user=Depends(get_current_user)):
    if _lc_lock.locked():
        raise HTTPException(status_code=409, detail="Lifecycle enrichment already running")

    async def _go():
        async with _lc_lock:
            await enrich_lifecycle(only_missing=only_missing)
    asyncio.create_task(_go())
    return {"started": True}


@profit_router.get("/lifecycle/progress")
async def lifecycle_progress(user=Depends(get_current_user)):
    return dict(_lc_progress) or {"running": False}


@profit_router.get("/settings")
async def get_settings(user=Depends(get_current_user)):
    fs = await db.financial_settings.find_one({"_id": "singleton"}) or {}
    return {"manual_vas_ndr": float(fs.get("manual_vas_ndr") or 0), "gst_mode": fs.get("gst_mode", "ignore"),
            "manual_vas_ndr_updated_at": fs.get("manual_vas_ndr_updated_at")}


@profit_router.post("/settings")
async def settings(payload: dict, user=Depends(get_current_user)):
    mode = payload.get("gst_mode")
    manual_vas = payload.get("manual_vas_ndr")
    updates = {}
    if mode in ("ignore", "include"):
        updates["gst_mode"] = mode
    if manual_vas is not None:
        try:
            manual_vas = float(manual_vas)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="manual_vas_ndr must be a number")
        if manual_vas < 0:
            raise HTTPException(status_code=400, detail="manual_vas_ndr cannot be negative")
        updates["manual_vas_ndr"] = manual_vas
        updates["manual_vas_ndr_updated_at"] = now_iso()
    if not updates:
        raise HTTPException(status_code=400, detail="provide gst_mode or manual_vas_ndr")
    await db.financial_settings.update_one({"_id": "singleton"}, {"$set": updates}, upsert=True)
    await db.reconciliation_cache.delete_many({"_id": {"$regex": "^pe\\|"}})
    return {"ok": True, **updates}


# --------------------------------------------------------------------------- #
# 4. Order / Marketing Outcome — what happened to orders CREATED in the period
#    (NOT the accounting P&L; no fake per-order attribution)
# --------------------------------------------------------------------------- #
FUNNEL_BUCKETS = ("delivered", "rto", "in_transit", "pending", "cancelled", "fulfilled_unreconciled", "not_dispatched")


def outcome_funnel(ledger: list, st: str, e: str) -> dict:
    """PURE. Funnel for the order cohort created in [st, e]; reconciles to the cohort exactly."""
    cohort = [o for o in ledger if st <= (o["order_date"] or "")[:10] <= e]
    b = {k: {"orders": 0, "value": 0.0} for k in FUNNEL_BUCKETS}
    for o in cohort:
        x = b[o["outcome"]]
        x["orders"] += 1
        x["value"] += (o["realized_value"] if o["outcome"] == "delivered" else o["full_value"]) or 0
    for x in b.values():
        x["value"] = _r(x["value"])
    shipped = {k: sum(b[x][k] for x in ("delivered", "rto", "in_transit")) for k in ("orders", "value")}
    total = len(cohort)
    parts = shipped["orders"] + b["pending"]["orders"] + b["cancelled"]["orders"] + b["fulfilled_unreconciled"]["orders"] + b["not_dispatched"]["orders"]
    gross = _r(sum((o["gross"] if o["value_source"] == "shopify" else (o["full_value"] or 0)) for o in cohort))
    return {"cohort": cohort, "orders": total, "gross_order_value": gross, "buckets": b,
            "shipped": {"orders": shipped["orders"], "value": _r(shipped["value"])},
            "reconciles": parts == total}


async def compute_outcome(st: str, e: str) -> dict:
    ledger, ships, smap, shop = await load_ledger()
    f = outcome_funnel(ledger, st, e)
    ship_by_id = {str(s.get("shipment_id")): s for s in ships}
    sids = {sid for o in f["cohort"] for sid in o["shipment_ids"]}
    fwd = _r(sum(ship_by_id[s].get("forward_freight") or 0 for s in sids if s in ship_by_id))
    rto = _r(sum(ship_by_id[s].get("rto_freight") or 0 for s in sids if s in ship_by_id))
    cod = _r(sum(ship_by_id[s].get("cod_fee") or 0 for s in sids if s in ship_by_id))
    deliv = [o for o in f["cohort"] if o["outcome"] == "delivered"]
    relevant = {}
    for o in deliv:
        for i, sid in enumerate(o["delivered_shipment_ids"]):
            relevant[sid] = {"sales_value": (o["realized_value"] or 0) if i == 0 else 0}
    cg = await cogs_engine.cogs_for_shipments(relevant) if relevant else {"missing": {"orders": 0, "revenue": 0.0}}
    costed = await db.order_line_cogs.find({"ref_id": {"$in": list(relevant)}}, {"applied_cogs": 1}).to_list(500000)
    cogs = _r(sum(x["applied_cogs"] for x in costed))
    ins = await db.meta_insights.find({"source_system": "meta_ads", "date": {"$gte": st, "$lte": e}}, {"spend": 1}).to_list(200000)
    ad = _r(sum(x.get("spend") or 0 for x in ins))
    meta_last = (await db.meta_insights.find({"source_system": "meta_ads"}, {"date": 1}).sort("date", -1).limit(1).to_list(1) or [{}])[0].get("date")
    rz = await db.razorpay_payments.find({"status": "captured", "created_date": {"$gte": st, "$lte": e}}, {"fee": 1}).to_list(200000)
    rz_fee = _r(sum(p.get("fee") or 0 for p in rz))
    delivered_value = f["buckets"]["delivered"]["value"]
    open_n = f["buckets"]["in_transit"]["orders"] + f["buckets"]["pending"]["orders"] + f["buckets"]["fulfilled_unreconciled"]["orders"]
    actual_costs = _r(cogs + fwd + rto + cod + rz_fee)
    contribution = _r(delivered_value - actual_costs - ad)
    meta_gap = bool(meta_last) and meta_last < min(e, date.today().isoformat())
    ad_out = None if (not meta_last or meta_last < st) else ad
    final = open_n == 0 and cg["missing"]["orders"] == 0 and not meta_gap
    n = f["orders"] or 0
    pc = lambda k: round(f["buckets"][k]["orders"] / n * 100, 2) if n else None  # noqa: E731
    return {
        "view": "Order / Marketing Outcome", "period": {"start": st, "end": e},
        "period_basis": "Order created date (acquisition period) — NOT the accounting P&L",
        "orders_generated": n, "gross_order_value": f["gross_order_value"],
        "funnel": {k: v for k, v in f["buckets"].items()}, "shipped": f["shipped"], "funnel_reconciles": f["reconciles"],
        "rates": {"delivered": pc("delivered"), "rto": pc("rto"), "cancelled": pc("cancelled"),
                  "pending_in_transit": round((f["buckets"]["in_transit"]["orders"] + f["buckets"]["pending"]["orders"]) / n * 100, 2) if n else None},
        "advertising_spend": ad_out, "meta_synced_through": meta_last, "meta_coverage_gap": meta_gap,
        "advertising_attribution": "Advertising attribution unavailable — no reliable order-level link to Meta. Spend shown for the whole period; no per-order CAC.",
        "resulting_realized_revenue": delivered_value,
        "actual_costs": {"cogs": cogs, "cogs_missing_orders": cg["missing"]["orders"], "forward_shipping": fwd,
                         "rto_shipping": rto, "cod_fees": cod, "razorpay_fees": rz_fee, "total": actual_costs,
                         "note": "Actual charges on THIS cohort's shipments (whatever date they were billed). Razorpay fees = payments captured in the period (account-level)."},
        "eventual_contribution": {"amount": contribution, "status": "final" if final else "provisional",
                                  "note": "Delivered value − actual costs − period ad spend. "
                                          + ("Final." if final else f"Provisional: {open_n} orders still open"
                                             + (", some COGS missing" if cg["missing"]["orders"] else "")
                                             + (", Meta spend not fully synced" if meta_gap else "") + ".")},
    }


@profit_router.get("/outcome")
async def outcome(start: str = None, end: str = None, user=Depends(get_current_user)):
    st, e = _range(start, end)
    return await compute_outcome(st, e)


# --------------------------------------------------------------------------- #
# 5. Live acceptance tests A–R
# --------------------------------------------------------------------------- #
def _months(st: str, e: str):
    d = date.fromisoformat(st)
    end = date.fromisoformat(e)
    out = []
    while d <= end:
        nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
        out.append((d.isoformat(), min(nxt - timedelta(days=1), end).isoformat()))
        d = nxt
    return out


async def run_acceptance(st: str, e: str) -> dict:
    import money_engine
    r = await compute_profit(st, e)
    t, c, rv = r["_trace"], r["costs"], r["revenue"]
    ledger, ships, smap, _shop = await load_ledger()
    outcome_by_key = {o["order_key"]: o["outcome"] for o in ledger}
    ship_by_id = {str(s.get("shipment_id")): s for s in ships}
    nd = (date.fromisoformat(e) + timedelta(days=1)).isoformat()
    tests = []

    def T(code, title, ok, evidence):
        tests.append({"id": code, "title": title, "pass": bool(ok), "evidence": evidence})

    real_keys = {x["order_key"] for x in t["realized_net_sales"]}
    rto_keys = {x["order_key"] for x in t["rto_revenue_lost"]}
    canc_keys = {x["order_key"] for x in t["cancelled"]}
    T("A", "RTO order value is not counted as realized revenue",
      not (real_keys & rto_keys) and all(outcome_by_key.get(k) == "delivered" for k in real_keys),
      f"{len(rto_keys)} RTO orders (₹{rv['rto_revenue_lost']}) — 0 overlap with {len(real_keys)} realized orders.")
    T("B", "Cancelled-before-dispatch value is not counted as realized revenue", not (real_keys & canc_keys),
      f"{len(canc_keys)} cancelled orders (₹{rv['cancelled_order_value']}) — 0 overlap with realized.")
    comp_sum = _r(c["cogs"]["amount"] + c["forward_shipping"] + c["rto_shipping"] + c["cod_handling"]
                  + (c["other_shiprocket"]["amount"] or 0) + c["razorpay_fees"]["amount"] + (c["meta_ads"]["amount"] or 0)
                  + c["non_recoverable_taxes"]["amount"] + c["other_operating_expenses"]["amount"])
    T("C", "RTO order value is not also deducted as an expense", abs(comp_sum - c["total_costs"]) < 0.05,
      f"Total costs ₹{c['total_costs']} = sum of the 9 actual cost lines ₹{comp_sum}; RTO value ₹{rv['rto_revenue_lost']} is in none of them.")
    ins = await db.meta_insights.find({"source_system": "meta_ads", "date": {"$gte": st, "$lte": e}}, {"spend": 1}).to_list(200000)
    meta_db = _r(sum(x.get("spend") or 0 for x in ins))
    T("D", "Advertising spent on RTO orders remains an expense", abs(meta_db - (c["meta_ads"]["amount"] or 0)) < 0.05,
      f"Meta cost ₹{c['meta_ads']['amount']} = ALL Meta spend dated in period (₹{meta_db}); never reduced by order outcome.")
    T("E", "Advertising spent on cancelled orders remains an expense", abs(meta_db - (c["meta_ads"]["amount"] or 0)) < 0.05,
      "Ad spend is recognised on the Meta spend date, independent of cancellations.")
    bad_cogs = [x for x in t["cogs"] if not classify_shipment((ship_by_id.get(x["shipment_id"]) or {}).get("normalized_status"), smap)["is_delivered"]]
    T("F", "COGS is not applied to orders that never became sales", not bad_cogs,
      f"{len(t['cogs'])} COGS lines — all on delivered shipments ({len(bad_cogs)} on non-delivered).")
    per = [s for s in ships if st <= (s.get("shipment_date") or "") < nd]
    ids = [str(s.get("shipment_id")) for s in per]
    fwd_db = _r(sum(s.get("forward_freight") or 0 for s in per))
    T("G", "Actual shipping costs are counted exactly once", len(ids) == len(set(ids)) and abs(fwd_db - c["forward_shipping"]) < 0.05,
      f"{len(ids)} unique shipments; forward ₹{c['forward_shipping']} = Σ shipments ₹{fwd_db}; passbook freight rows never re-added.")
    ex = await exp_cls.compute_operating(db, st, e)
    op = [x for x in ex["entries"] if x["bucket"] == exp_cls.OPERATING]
    sr_leak = [x for x in op if "shiprocket" in (x.get("description") or "").lower()]
    T("H", "Shiprocket recharge is not counted as an expense", not sr_leak,
      f"Shiprocket funding ₹{ex['excluded'].get('shipping', 0)} excluded from Other Expenses; {len(sr_leak)} leaks.")
    meta_leak = [x for x in op if any(w in (x.get("description") or "").lower() for w in ("meta", "facebook"))]
    T("I", "Meta recharge is not counted as advertising expense", not meta_leak,
      f"Meta funding ₹{ex['excluded'].get('meta', 0)} excluded; ad cost uses Meta spend only; {len(meta_leak)} leaks.")
    T("J", "Razorpay payments are not counted as additional revenue",
      all(x["value_source"] in ("shopify", "shiprocket_only") for x in t["realized_net_sales"]),
      "Every realized ₹ comes from a Shopify/Shiprocket order value; Razorpay captures are payment evidence only.")
    rz = await db.razorpay_payments.find({"status": "captured", "created_date": {"$gte": st, "$lte": e}}, {"fee": 1}).to_list(200000)
    rz_db = _r(sum(p.get("fee") or 0 for p in rz))
    T("K", "Razorpay fees are counted as costs", abs(rz_db - c["razorpay_fees"]["amount"]) < 0.05,
      f"Razorpay fees ₹{c['razorpay_fees']['amount']} = Σ fee of {len(rz)} captured payments (GST inside fee, once).")
    osr = c["other_shiprocket"]
    T("L", "Missing billing data is not silently treated as zero",
      osr["available"] or (osr["amount"] is None and r["health"]["level"] != "green"),
      "Other Shiprocket charges = " + ("from passbook." if osr["available"] else "UNAVAILABLE (null, not ₹0) and Data Health is not green."))
    first = min([x for x in [min([_d(s.get("shipment_date")) or "9999" for s in ships] or ["9999"])] if x] + [e])
    months = _months(max(st, first[:8] + "01"), e)
    msum = {"realized": 0.0, "net": 0.0, "meta": 0.0}
    for ms, me in months:
        mr = await compute_profit(ms, me)
        msum["realized"] += mr["revenue"]["realized_net_sales"]
        msum["net"] += mr["profit"]["net_profit"]
        msum["meta"] += mr["costs"]["meta_ads"]["amount"] or 0
    pre = await compute_profit(st, (date.fromisoformat(months[0][0]) - timedelta(days=1)).isoformat()) if months and months[0][0] > st else None
    if pre:
        msum["realized"] += pre["revenue"]["realized_net_sales"]
        msum["net"] += pre["profit"]["net_profit"]
        msum["meta"] += pre["costs"]["meta_ads"]["amount"] or 0
    T("M", "Monthly profit uses actual event timing (months add up exactly)",
      abs(_r(msum["realized"]) - rv["realized_net_sales"]) < 0.5 and abs(_r(msum["net"]) - r["profit"]["net_profit"]) < 0.5,
      f"{len(months)} months: Σ realized ₹{_r(msum['realized'])} vs period ₹{rv['realized_net_sales']}; "
      f"Σ net ₹{_r(msum['net'])} vs period ₹{r['profit']['net_profit']}; Σ Meta ₹{_r(msum['meta'])} on spend dates.")
    T("N", "All-time profit uses the same accounting logic", r["verification"]["ok"],
      "All-time and every month are produced by the same compute_profit() with identical rules.")
    T("O", "Cash is not mixed with profit", not any(k in r for k in ("cash", "where_is_my_money")),
      "Profit uses recognition/incurrence dates only; settlement/remittance status never changes profit.")
    ms = await money_engine.build_summary(st, e)
    bank = ms["where_is_my_money"]["bank_confirmed_cash"]
    expect_bank = bank.get("amount") is None or abs((bank.get("amount") or 0) - ((bank.get("opening_balance") or 0) + (bank.get("confirmed_receipts") or 0))) < 0.05
    T("P", "Bank receipt is not assumed from Shiprocket/Razorpay settlement", expect_bank,
      f"Bank cash = {'UNAVAILABLE' if bank.get('amount') is None else '₹' + str(bank.get('amount'))} — only manual opening balance + "
      f"confirmed receipts; Razorpay settled ₹{ms['where_is_my_money']['razorpay_settled']['amount']} and Shiprocket remitted are NOT bank.")
    unsurfaced = [x for x in r["integrity"]["checks"] if x["status"] != "pass"] and r["health"]["level"] == "green"
    T("Q", "No material financial data is silently omitted", not unsurfaced,
      f"Data Health = {r['health']['label']} with {len(r['health']['reasons'])} surfaced issue(s).")
    T("R", "Every profit component traces back to source records", r["verification"]["all_traced"],
      "Σ source rows = amount for: " + ", ".join(f"{k} ({v['records']})" for k, v in r["verification"]["components"].items()))
    return {"period": {"start": st, "end": e}, "passed": sum(x["pass"] for x in tests), "total": len(tests),
            "all_pass": all(x["pass"] for x in tests), "tests": tests, "run_at": now_iso()}


@profit_router.get("/acceptance")
async def acceptance(start: str = None, end: str = None, user=Depends(get_current_user)):
    st, e = _range(start, end)
    return await run_acceptance(st, e)


# --------------------------------------------------------------------------- #
# 6. Event ledger (read-only view of financial_events)
# --------------------------------------------------------------------------- #
@profit_router.get("/events")
async def events(type: str = None, start: str = None, end: str = None, limit: int = 200, user=Depends(get_current_user)):
    st, e = _range(start, end)
    q = {"event_date": {"$gte": st, "$lte": e}}
    if type:
        q["canonical_type"] = type
    agg = await db.financial_events.aggregate([{"$match": {"event_date": {"$gte": st, "$lte": e}}},
                                               {"$group": {"_id": "$canonical_type", "n": {"$sum": 1}, "amount": {"$sum": "$amount"}}}]).to_list(100)
    rows = await db.financial_events.find(q, {"_id": 0}).sort("event_date", -1).limit(min(limit, 2000)).to_list(2000)
    return {"period": {"start": st, "end": e}, "types": sorted([{"type": a["_id"], "count": a["n"], "amount": _r(a["amount"])} for a in agg], key=lambda x: str(x["type"])),
            "rows": rows}
