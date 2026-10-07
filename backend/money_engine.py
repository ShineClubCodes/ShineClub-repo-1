"""MONEY & CASH engine — answers "WHERE IS THE BUSINESS MONEY RIGHT NOW?" and
reconciles PROFIT (accrual) vs CASH (actual movement). It does NOT change the
existing Profit engine (finance.py) — it reads Net Profit from it.

CORE HONESTY RULES (never violated):
  * No bank API is connected → true bank balance / "bank received" is DATA UNAVAILABLE
    unless the user manually enters an opening balance or confirms a receipt (auditable).
  * Shiprocket "Remittance success" = REMITTED — BANK RECEIPT NOT CONFIRMED (never "Bank Received").
  * Prepaid delivered = money collected by the gateway, bank settlement UNAVAILABLE.
  * RTO / cancelled-before-dispatch order value is NEVER confirmed cash.
  * Money in transit (shipped, outcome unknown) is its OWN state — never confirmed cash/revenue.
  * Inventory valuation/quantity is OUT OF SCOPE (COGS stays only inside the Profit engine).
  * Missing data is flagged DATA UNAVAILABLE, never silently 0.

Every financial/cash event is persisted (financial_events / cash_events) with a
deterministic fingerprint _id so repeated syncs never duplicate.
"""
import hashlib
import logging
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Body, HTTPException

from database import db, now_iso
from auth import get_current_user
from shipment_population import get_status_map, classify_shipment

logger = logging.getLogger(__name__)
money_router = APIRouter(prefix="/money", tags=["money"])
SETTINGS_ID = "money_settings"

# ---- money states (confidence is the ONLY source of truth about certainty) ----
CONF_CONFIRMED = "CONFIRMED"      # verified from authoritative source / user bank confirmation
CONF_EXPECTED = "EXPECTED"        # expected but not yet settled (receivable)
CONF_SETTLED = "SETTLED"          # Razorpay settled toward bank — bank receipt NOT independently confirmed
CONF_IN_TRANSIT = "IN_TRANSIT"    # shipment/outcome not yet confirmed
CONF_PENDING = "PENDING"          # no confirmed payment yet
CONF_UNAVAILABLE = "UNAVAILABLE"  # source does not provide the information
CONF_LOST = "LOST"                # RTO / cancelled / refunded — not realized cash

STATE_DEF = {
    "ORDER_PENDING":        {"label": "Order / Payment Pending", "confidence": CONF_PENDING},
    "IN_TRANSIT":           {"label": "In Transit — Delivery/RTO Not Confirmed", "confidence": CONF_IN_TRANSIT},
    "DELIVERED_REMIT_PEND": {"label": "Delivered — COD Remittance Pending", "confidence": CONF_EXPECTED},
    "REMITTED_BANK_PEND":   {"label": "Remitted — Bank Receipt Not Confirmed", "confidence": CONF_EXPECTED},
    "PREPAID_SETTLE_NA":    {"label": "Prepaid — Gateway Settlement Unavailable", "confidence": CONF_UNAVAILABLE},
    "RAZORPAY_SETTLEMENT_PENDING": {"label": "Prepaid Captured — Razorpay Settlement Pending", "confidence": CONF_EXPECTED},
    "RAZORPAY_SETTLED":     {"label": "Razorpay Settled — Bank Receipt Not Independently Confirmed", "confidence": CONF_SETTLED},
    "BANK_RECEIVED":        {"label": "Bank Received — Confirmed", "confidence": CONF_CONFIRMED},
    "RTO":                  {"label": "RTO — Not a Realized Sale", "confidence": CONF_LOST},
    "CANCELLED":            {"label": "Cancelled Before Dispatch", "confidence": CONF_LOST},
    "REFUNDED":             {"label": "Refunded", "confidence": CONF_LOST},
}

_REMIT_SUCCESS = ("remittance success", "remitted", "cod remitted", "success", "paid")


def _fp(*parts):
    return hashlib.sha1("|".join("" if p is None else str(p) for p in parts).encode()).hexdigest()


def _f(v):
    try:
        return round(float(str(v).replace(",", "").strip()), 2)
    except (TypeError, ValueError):
        return 0.0


def _is_remit_success(status):
    s = (status or "").strip().lower()
    return bool(s) and any(k in s for k in _REMIT_SUCCESS)


def _rank(cls):
    if cls["is_delivered"] or cls["is_rto"]:
        return 3
    if cls["is_shipped"]:
        return 2
    if cls["is_cancelled_before_dispatch"]:
        return 1
    return 0


async def _settings():
    s = await db[SETTINGS_ID].find_one({"_id": SETTINGS_ID})
    return s or {"_id": SETTINGS_ID, "opening_bank_cash": None, "opening_cash_date": None}


async def _bank_receipts(start=None, end=None):
    q = {}
    if start or end:
        rng = {}
        if start:
            rng["$gte"] = start
        if end:
            rng["$lte"] = end
        q["date"] = rng
    rows = await db.bank_receipts.find(q).sort("date", -1).to_list(5000)
    for r in rows:
        r["id"] = str(r.pop("_id"))
    return rows


async def _wallet_balance():
    """Live Shiprocket wallet balance — a cash-like business ASSET, never profit."""
    try:
        from shiprocket_integration import _get_config, _sr, _charge
        cfg = await _get_config()
        if not cfg:
            return {"amount": None, "confidence": CONF_UNAVAILABLE, "note": "Shiprocket not connected."}
        w = await _sr(cfg, "GET", "/account/details/wallet-balance")
        bal = _charge((w.get("data") or {}).get("balance_amount"))
        return {"amount": bal, "confidence": CONF_CONFIRMED if bal is not None else CONF_UNAVAILABLE,
                "note": "Live Shiprocket wallet balance (business asset — NOT profit)."}
    except Exception as e:
        logger.warning("wallet balance fetch failed: %s", e)
        return {"amount": None, "confidence": CONF_UNAVAILABLE, "note": "Wallet balance could not be fetched."}


# --------------------------------------------------------------------------- #
# per-order money states (deduped to one per order from the shipment population)
# --------------------------------------------------------------------------- #
async def _order_states(start_iso: str, end_iso: str):
    smap = await get_status_map()
    next_day = (date.fromisoformat(end_iso) + timedelta(days=1)).isoformat()
    ships = await db.shipments.find(
        {"source_system": "shiprocket", "shipment_date": {"$gte": start_iso, "$lt": next_day}},
        {"raw_payload": 0, "products": 0, "line_items": 0}).to_list(300000)

    # manual bank-receipt confirmations keyed by order
    receipts = await db.bank_receipts.find({}).to_list(5000)
    confirmed_keys = {}
    for r in receipts:
        k = str(r.get("order_key") or "").strip()
        if k:
            confirmed_keys[k] = r

    by_order = {}
    for sh in ships:
        coid = sh.get("sr_channel_order_id") or sh.get("order_external_id")
        srid = sh.get("sr_order_id")
        key = str(coid) if coid not in (None, "") else (f"sr:{srid}" if srid else sh.get("shipment_id"))
        cls = classify_shipment(sh.get("normalized_status"), smap)
        prev = by_order.get(key)
        if prev is None or _rank(cls) >= prev["_rank"]:
            val = sh.get("order_value")
            if val is None:
                val = sh.get("sr_order_total")
            by_order[key] = {
                "_rank": _rank(cls), "order_key": key, "coid": str(coid) if coid else None,
                "sr_order_id": srid, "shipment_id": sh.get("shipment_id"), "awb": sh.get("awb_number"),
                "value": _f(val) if val not in (None, "") else None,
                "value_available": val not in (None, ""),
                "is_cod": bool(sh.get("is_cod")),
                "status": sh.get("normalized_status"), "original_status": sh.get("original_status"),
                "shipment_date": sh.get("shipment_date"),
                "delivered_date": sh.get("lc_delivered_date") or sh.get("delivered_date"),
                "remittance_status": sh.get("remittance_status"),
                "remittance_date": sh.get("remittance_date"),
                "remittance_utr": sh.get("remittance_utr"),
                "forward_freight": sh.get("forward_freight"), "rto_freight": sh.get("rto_freight"),
                "cod_handling_fee": sh.get("cod_fee"), "courier": sh.get("courier_name"),
                "cls": cls,
            }

    out = []
    for o in by_order.values():
        cls = o["cls"]
        bank = confirmed_keys.get(o["order_key"])
        if bank:
            state = "BANK_RECEIVED"
        elif cls["is_cancelled_before_dispatch"]:
            state = "CANCELLED"
        elif cls["is_rto"]:
            state = "RTO"
        elif not cls["is_shipped"]:
            state = "ORDER_PENDING"
        elif not cls["is_delivered"]:
            state = "IN_TRANSIT"
        else:  # delivered
            if o["is_cod"]:
                state = "REMITTED_BANK_PEND" if _is_remit_success(o["remittance_status"]) else "DELIVERED_REMIT_PEND"
            else:
                # PREPAID: Razorpay settlement data is authoritative at ACCOUNT level (see the
                # 'razorpay' section). Razorpay's order_receipt is a Shopify CHECKOUT TOKEN, not the
                # order number, so a reliable per-order link is unavailable — never force a match.
                state = "PREPAID_SETTLE_NA"
        o["state"] = state
        o["state_label"] = STATE_DEF[state]["label"]
        o["confidence"] = CONF_CONFIRMED if bank else STATE_DEF[state]["confidence"]
        o["bank_receipt"] = {"amount": bank.get("amount"), "date": bank.get("date"),
                             "reference": bank.get("reference")} if bank else None
        o.pop("cls", None)
        o.pop("_rank", None)
        out.append(o)
    return out


def _sum(states, predicate):
    tot = 0.0
    n = 0
    unavailable = 0
    for o in states:
        if predicate(o):
            n += 1
            if o["value_available"]:
                tot += o["value"] or 0
            else:
                unavailable += 1
    return round(tot, 2), n, unavailable


# --------------------------------------------------------------------------- #
# cash in / out (actual cash movements — different from profit!)
# --------------------------------------------------------------------------- #
async def _cash_flows(start_iso: str, end_iso: str, states):
    import expense_classification as exp_cls
    # Cash OUT = REAL bank outflows (recorded expenses across ALL buckets EXCEPT internal transfers),
    # i.e. operating + inventory purchase + Shiprocket recharge + Meta recharge. These include cash
    # that profit EXCLUDES (recharges/inventory) — this is exactly why cash != profit.
    audit = await exp_cls.audit(db, start_iso, end_iso)
    entries = audit.get("entries") or audit.get("rows") or []
    out_by_cat = {}
    cash_out = 0.0
    for e in entries:
        bucket = e.get("bucket")
        if bucket == "transfer":
            continue  # internal money movement, not a business cash outflow
        amt = _f(e.get("amount"))
        cash_out += amt
        out_by_cat[bucket] = round(out_by_cat.get(bucket, 0.0) + amt, 2)
    # gateway fees (manual, actual cash)
    fee_rows = await db.gateway_fees.find(
        {"date": {"$gte": start_iso, "$lte": end_iso}}, {"_id": 0}).to_list(5000)
    gateway = round(sum(_f(f.get("amount")) for f in fee_rows), 2)
    if gateway:
        out_by_cat["gateway_fees"] = gateway
        cash_out += gateway

    # Cash IN — only CONFIRMED (manual bank receipts) are true cash. Remitted COD is strong
    # evidence but bank receipt is NOT confirmed → shown separately as EXPECTED.
    receipts = await db.bank_receipts.find(
        {"date": {"$gte": start_iso, "$lte": end_iso}}, {"_id": 0}).to_list(5000)
    cash_in_confirmed = round(sum(_f(r.get("amount")) for r in receipts), 2)
    # remitted COD whose remittance_date falls in the window (honours the remittance timeline)
    remitted_expected = 0.0
    for o in states:
        if o["state"] == "REMITTED_BANK_PEND" and o["value_available"]:
            rd = (o.get("remittance_date") or "")[:10]
            if (rd and start_iso <= rd <= end_iso) or not rd:
                remitted_expected += o["value"] or 0
    remitted_expected = round(remitted_expected, 2)

    s = await _settings()
    opening = s.get("opening_bank_cash")
    net_movement = round(cash_in_confirmed - cash_out, 2)
    closing = round((opening or 0) + net_movement, 2) if opening is not None else None
    return {
        "opening_cash": {"amount": opening, "confidence": CONF_CONFIRMED if opening is not None else CONF_UNAVAILABLE,
                         "date": s.get("opening_cash_date"),
                         "note": None if opening is not None else "No opening bank balance entered — set it in Money settings."},
        "cash_in": {
            "confirmed_bank_receipts": {"amount": cash_in_confirmed, "confidence": CONF_CONFIRMED, "count": len(receipts)},
            "remitted_cod_expected": {"amount": remitted_expected, "confidence": CONF_EXPECTED,
                                      "note": "COD marked remitted by Shiprocket — bank receipt NOT confirmed."},
            "total_confirmed": cash_in_confirmed,
        },
        "cash_out": {"total": round(cash_out, 2), "by_category": out_by_cat,
                     "note": "Actual recorded cash outflows incl. Shiprocket/Meta recharges & inventory purchases "
                             "(these are EXCLUDED from profit but DID leave the bank). Internal transfers excluded."},
        "net_cash_movement_confirmed": net_movement,
        "closing_cash": {"amount": closing, "confidence": CONF_CONFIRMED if closing is not None else CONF_UNAVAILABLE,
                         "note": None if closing is not None else "Closing bank cash unavailable — needs an opening balance + bank API/manual confirmations."},
    }


# --------------------------------------------------------------------------- #
# the money summary (everything the Money & Cash page needs)
# --------------------------------------------------------------------------- #
async def build_summary(start_iso: str, end_iso: str):
    states = await _order_states(start_iso, end_iso)

    in_transit = _sum(states, lambda o: o["state"] == "IN_TRANSIT")
    cod_remit_pending = _sum(states, lambda o: o["state"] == "DELIVERED_REMIT_PEND")
    remitted_bank_pending = _sum(states, lambda o: o["state"] == "REMITTED_BANK_PEND")
    prepaid_settle = _sum(states, lambda o: o["state"] == "PREPAID_SETTLE_NA")
    rto = _sum(states, lambda o: o["state"] == "RTO")
    cancelled = _sum(states, lambda o: o["state"] == "CANCELLED")
    refunded = _sum(states, lambda o: o["state"] == "REFUNDED")
    pending = _sum(states, lambda o: o["state"] == "ORDER_PENDING")
    bank_received = _sum(states, lambda o: o["state"] == "BANK_RECEIVED")

    # Razorpay prepaid payment/settlement aggregates (AUTHORITATIVE account-level payment side)
    try:
        from razorpay_integration import get_prepaid_summary
        rzp = await get_prepaid_summary(start_iso, end_iso)
    except Exception:
        rzp = {"connected": False}
    rzp_connected = bool(rzp.get("connected"))
    rzp_captured = rzp.get("captured_total") or 0.0
    rzp_settled_amt = rzp.get("settled_total") or 0.0
    rzp_pending_amt = rzp.get("settlement_pending_total") or 0.0

    wallet = await _wallet_balance()
    settings = await _settings()
    opening = settings.get("opening_bank_cash")
    receipts = await _bank_receipts()
    confirmed_receipts_total = round(sum(_f(r.get("amount")) for r in receipts), 2)

    # confirmed bank cash = opening balance (manual) + confirmed receipts (manual). If NEITHER → UNAVAILABLE.
    has_bank = opening is not None or confirmed_receipts_total > 0
    bank_confirmed_amount = round((opening or 0) + confirmed_receipts_total, 2) if has_bank else None

    # Prepaid receivable: when Razorpay connected use its AUTHORITATIVE captured-not-bank-confirmed
    # total; else fall back to the shipment prepaid-delivered proxy.
    prepaid_receivable = rzp_captured if rzp_connected else prepaid_settle[0]
    receivable_total = round(cod_remit_pending[0] + remitted_bank_pending[0] + prepaid_receivable, 2)

    # Net Profit from the EXISTING profit engine (unchanged)
    net_profit = None
    profit_available = False
    try:
        from finance import report as _finance_report
        rep = await _finance_report(start=start_iso, end=end_iso)
        prof = rep.get("profitability") or {}
        net_profit = prof.get("net_profit")
        profit_available = bool(prof.get("net_sales_available"))
    except Exception as e:
        logger.warning("money: finance report call failed: %s", e)

    cashflow = await _cash_flows(start_iso, end_iso, states)

    # ---- PROFIT -> CASH BRIDGE (explains the gap, never forces a match) ----
    excluded = {}
    try:
        import expense_classification as exp_cls
        agg = await exp_cls.compute_operating(db, start_iso, end_iso)
        excluded = agg.get("excluded") or {}
    except Exception:
        excluded = {}
    cash_outside_pl = round((excluded.get("inventory", 0) or 0) + (excluded.get("shipping", 0) or 0)
                            + (excluded.get("meta", 0) or 0), 2)
    revenue_not_collected = round(in_transit[0] + receivable_total + rto[0], 2)
    bridge = {
        "net_profit": {"amount": net_profit, "confidence": CONF_CONFIRMED if profit_available else CONF_UNAVAILABLE,
                       "note": "Accrual profit from the existing Profit engine (unchanged)."},
        "components": [
            {"label": "Revenue recognized but cash NOT yet confirmed (in-transit + receivables + RTO value)",
             "amount": revenue_not_collected, "confidence": CONF_EXPECTED, "direction": "tied_up",
             "note": "Counted in profit's Shipped Sales but not confirmed in the bank."},
            {"label": "Cash spent OUTSIDE profit (Shiprocket/Meta recharges + inventory purchases)",
             "amount": cash_outside_pl, "confidence": CONF_CONFIRMED if cash_outside_pl else CONF_UNAVAILABLE,
             "direction": "cash_out", "note": "Left the bank but is excluded from profit (recharges/inventory)."},
            {"label": "Inventory / working-capital timing", "amount": None, "confidence": CONF_UNAVAILABLE,
             "direction": "unavailable", "note": "Inventory valuation is OUT OF SCOPE — not tracked."},
            {"label": "Confirmed bank cash position", "amount": bank_confirmed_amount,
             "confidence": CONF_CONFIRMED if has_bank else CONF_UNAVAILABLE, "direction": "cash",
             "note": None if has_bank else "No bank API connected — set an opening balance / confirm receipts manually."},
        ],
        "reconciliation_gap": {
            "note": "Profit and confirmed cash cannot be fully reconciled because bank settlement data is "
                    "not available from any connected source. The components above explain the known "
                    "differences; the remainder is DATA UNAVAILABLE, not ₹0.",
            "confidence": CONF_UNAVAILABLE,
        },
    }

    def pack(tpl, label_key):
        amt, n, na = tpl
        return {"amount": amt, "orders": n, "value_unavailable_orders": na}

    return {
        "period": {"start": start_iso, "end": end_iso},
        "generated_at": now_iso(),
        "headline": {
            "net_profit": {"amount": net_profit, "confidence": CONF_CONFIRMED if profit_available else CONF_UNAVAILABLE,
                           "source": "Profit engine (finance.py) — unchanged",
                           "definition": "Accrual Net Profit: did the business economically make money?"},
            "cash_available": {"amount": bank_confirmed_amount,
                               "confidence": CONF_CONFIRMED if has_bank else CONF_UNAVAILABLE,
                               "source": "Manual opening balance + confirmed bank receipts",
                               "definition": "Confirmed money in the bank. DATA UNAVAILABLE unless manually provided (no bank API)."},
            "cash_in_transit": {"amount": in_transit[0], "confidence": CONF_IN_TRANSIT, "orders": in_transit[1],
                                "source": "Shiprocket shipment population",
                                "definition": "Shipped — delivery/RTO outcome NOT yet confirmed. Not revenue, not cash."},
            "receivable_remittance_pending": {"amount": receivable_total, "confidence": CONF_EXPECTED,
                                "orders": cod_remit_pending[1] + remitted_bank_pending[1] + prepaid_settle[1],
                                "source": "Delivered/COD/remittance states",
                                "definition": "Expected but NOT confirmed in the bank (COD pending + remitted + prepaid settlement)."},
        },
        "where_is_my_money": {
            "bank_confirmed_cash": {"amount": bank_confirmed_amount, "confidence": CONF_CONFIRMED if has_bank else CONF_UNAVAILABLE,
                                    "opening_balance": opening, "confirmed_receipts": confirmed_receipts_total,
                                    "note": None if has_bank else "DATA UNAVAILABLE — no bank API. Enter opening balance / confirm receipts."},
            "gateway_settlement_pending": {**pack(prepaid_settle, "prepaid"), "confidence": CONF_UNAVAILABLE,
                                           "note": "Prepaid orders with NO matched Razorpay payment — settlement data unavailable."},
            "razorpay_settlement_pending": {"amount": (rzp_pending_amt if rzp_connected else None),
                                            "orders": rzp.get("payments_count") if rzp_connected else None,
                                            "confidence": CONF_EXPECTED if rzp_connected else CONF_UNAVAILABLE,
                                            "note": "Prepaid payments CAPTURED by Razorpay — settlement to merchant pending (account-level)."},
            "razorpay_settled": {"amount": (rzp_settled_amt if rzp_connected else None),
                                 "net_credit": rzp.get("net_settled_total"),
                                 "confidence": CONF_SETTLED if rzp_connected else CONF_UNAVAILABLE,
                                 "note": "Razorpay SETTLED toward your bank — bank receipt NOT independently confirmed."},
            "cod_remittance_pending": {**pack(cod_remit_pending, "cod"), "confidence": CONF_EXPECTED,
                                       "note": "COD delivered — remittance not yet confirmed by Shiprocket."},
            "remitted_bank_receipt_pending": {**pack(remitted_bank_pending, "remitted"), "confidence": CONF_EXPECTED,
                                              "note": "Shiprocket says remitted — bank receipt NOT confirmed."},
            "money_in_transit": {**pack(in_transit, "transit"), "confidence": CONF_IN_TRANSIT,
                                 "note": "Shipped — delivery/RTO outcome not yet confirmed."},
            "shiprocket_wallet": {"amount": wallet["amount"], "confidence": wallet["confidence"], "note": wallet["note"]},
            "unconfirmed_unavailable": {"confidence": CONF_UNAVAILABLE,
                                        "note": "Bank balance, payment-gateway settlement and bank-receipt confirmation "
                                                "are not provided by any connected source. Inventory is out of scope."},
        },
        "cash_flow": cashflow,
        "profit_to_cash_bridge": bridge,
        "order_pipeline": [
            {"stage": "Order / Payment Pending", "state": "ORDER_PENDING", **pack(pending, "p"), "confidence": CONF_PENDING},
            {"stage": "In Transit — Outcome Unknown", "state": "IN_TRANSIT", **pack(in_transit, "t"), "confidence": CONF_IN_TRANSIT},
            {"stage": "Delivered — Remittance Pending", "state": "DELIVERED_REMIT_PEND", **pack(cod_remit_pending, "d"), "confidence": CONF_EXPECTED},
            {"stage": "Remitted — Bank Receipt Pending", "state": "REMITTED_BANK_PEND", **pack(remitted_bank_pending, "r"), "confidence": CONF_EXPECTED},
            {"stage": "Prepaid — Settlement Unavailable", "state": "PREPAID_SETTLE_NA", **pack(prepaid_settle, "pp"), "confidence": CONF_UNAVAILABLE},
            {"stage": "Bank Received — Confirmed", "state": "BANK_RECEIVED", **pack(bank_received, "b"), "confidence": CONF_CONFIRMED},
            {"stage": "RTO — Not a Sale", "state": "RTO", **pack(rto, "rto"), "confidence": CONF_LOST},
            {"stage": "Cancelled Before Dispatch", "state": "CANCELLED", **pack(cancelled, "c"), "confidence": CONF_LOST},
        ],
        "razorpay": {
            "connected": rzp.get("connected", False),
            "captured_total": rzp.get("captured_total"),
            "settlement_pending_total": rzp.get("settlement_pending_total"),
            "settled_total": rzp.get("settled_total"),
            "net_settled_total": rzp.get("net_settled_total"),
            "razorpay_fees": rzp.get("razorpay_fees"),
            "razorpay_fee_tax": rzp.get("razorpay_fee_tax"),
            "refunds_total": rzp.get("refunds_total"),
            "settlements_amount": rzp.get("settlements_amount"),
            "matched_payments": rzp.get("matched_payments"),
            "unmatched_payments": rzp.get("unmatched_payments"),
            "reconciliation": rzp.get("reconciliation"),
            "note": "Razorpay verifies the PREPAID payment side + settlement timing. It is NOT a revenue source "
                    "(Shopify remains revenue) and 'Settled' is never treated as confirmed bank receipt.",
        },
        "data_completeness": {
            "bank_cash": "UNAVAILABLE — no bank API connected (manual entry only)",
            "payment_gateway": ("CONNECTED — Razorpay (prepaid payments + settlements + fees/GST)"
                                if rzp.get("connected") else "UNAVAILABLE — Razorpay not connected"),
            "cod_remittance": "PARTIAL — per-order remittance_status/date/UTR from Shiprocket /orders/show (bank receipt NOT proven)",
            "shiprocket_passbook": "INCOMPLETE — account-level billing ledger not exposed by the Shiprocket API (upload exports to complete)",
            "inventory": "OUT OF SCOPE — not tracked by design",
            "value_unavailable_orders": sum(o["value_unavailable_orders"] if isinstance(o, dict) and "value_unavailable_orders" in o else 0
                                            for o in [pack(in_transit, ""), pack(cod_remit_pending, ""), pack(remitted_bank_pending, ""),
                                                      pack(prepaid_settle, ""), pack(rto, ""), pack(cancelled, "")]),
        },
        "totals": {"orders_classified": len(states)},
    }


# --------------------------------------------------------------------------- #
# persist financial_events + cash_events (deterministic ids — idempotent)
# --------------------------------------------------------------------------- #
EVENT_TYPES = {  # event_type → (canonical type, recognition category)
    "order_created": ("ORDER_CREATED", "informational"),
    "order_delivered": ("ORDER_DELIVERED", "revenue"),
    "order_rto": ("ORDER_RTO", "unrealized_revenue"),
    "order_cancelled": ("ORDER_CANCELLED", "unrealized_revenue"),
    "customer_payment_captured": ("PAYMENT_CAPTURED", "payment_evidence"),
    "forward_freight": ("SHIPMENT_FREIGHT", "cost"),
    "rto_freight": ("RTO_FREIGHT", "cost"),
    "cod_handling_fee": ("COD_FEE", "cost"),
    "razorpay_fee": ("RAZORPAY_FEE", "cost"),
    "razorpay_fee_tax_included": ("RAZORPAY_FEE_GST_INCLUDED", "informational"),
    "razorpay_settlement": ("RAZORPAY_SETTLEMENT", "cash_evidence"),
    "ad_spend": ("META_AD_SPEND", "cost"),
    "operating_expense": ("OTHER_EXPENSE", "cost"),
    "expense_shipping": ("SHIPROCKET_RECHARGE", "funding"),
    "expense_meta": ("META_RECHARGE", "funding"),
    "expense_inventory": ("INVENTORY_PURCHASE", "out_of_scope"),
    "refund": ("REFUND", "payment_evidence"),
}


async def rebuild_events(start_iso: str = "2015-01-01", end_iso: str = None):
    end_iso = end_iso or date.today().isoformat()
    states = await _order_states(start_iso, end_iso)
    await db.financial_events.delete_many({"event_type": "razorpay_fee_tax"})  # legacy: GST is inside razorpay_fee
    await db.financial_events.delete_many({"event_type": "revenue_recognized"})  # superseded by order_delivered (profit ledger)
    fin_ops = []
    cash_ops = []

    def fin(etype, event_date, accounting_date, amount, source, ref, order_id=None, shipment_id=None,
            status=None, confirmed=False, note=None, payment_id=None, recon=None):
        _id = _fp("fin", etype, source, ref, event_date, amount)
        canon, category = EVENT_TYPES.get(etype, (etype.upper(), "informational"))
        doc = {"_id": _id, "event_type": etype, "canonical_type": canon, "recognition_category": category,
               "event_date": event_date, "accounting_date": accounting_date,
               "amount": round(amount, 2), "currency": "INR", "source": source, "source_reference": ref,
               "source_record_id": ref, "order_id": order_id, "shipment_id": shipment_id, "payment_id": payment_id,
               "status": status, "confirmed": confirmed, "reconciliation_status": recon or ("reconciled" if confirmed else "source_reported"),
               "note": note, "updated_at": now_iso()}
        fin_ops.append(doc)

    def cash(direction, cash_date, amount, source, ref, order_id=None, status=None, confirmed=False, confidence=None):
        _id = _fp("cash", direction, source, ref, cash_date, amount)
        doc = {"_id": _id, "event_type": f"cash_{direction}", "direction": direction, "cash_date": cash_date,
               "amount": round(amount, 2), "currency": "INR", "source": source, "source_reference": ref,
               "order_id": order_id, "status": status, "confirmed": confirmed, "confidence": confidence,
               "updated_at": now_iso()}
        cash_ops.append(doc)

    # order lifecycle events — straight from the profit engine's authoritative order ledger
    import profit_engine
    ledger, _s, _m, _shop = await profit_engine.load_ledger()
    for o in ledger:
        ref, oid = o["order_key"], o["channel_order_id"]
        sid = ",".join(o["shipment_ids"]) or None
        if o.get("order_date"):
            fin("order_created", o["order_date"][:10], o["order_date"][:10], o["full_value"] or 0, o["value_source"], ref,
                order_id=oid, shipment_id=sid, status=o["outcome"], note="Order placed — NOT revenue.")
        if o["outcome"] == "delivered" and o["outcome_date"] and o["realized_value"] is not None:
            fin("order_delivered", o["outcome_date"], o["outcome_date"], o["realized_value"], o["value_source"], ref,
                order_id=oid, shipment_id=",".join(o["delivered_shipment_ids"]), status="delivered", recon="reconciled",
                note="Realized revenue — actual delivery date.")
        elif o["outcome"] == "rto" and o["outcome_date"]:
            fin("order_rto", o["outcome_date"], o["outcome_date"], o["full_value"] or 0, o["value_source"], ref,
                order_id=oid, shipment_id=sid, status="rto", note="RTO — revenue lost (NOT an expense).")
        elif o["outcome"] == "cancelled" and o["outcome_date"]:
            fin("order_cancelled", o["outcome_date"], o["outcome_date"], o["full_value"] or 0, o["value_source"], ref,
                order_id=oid, shipment_id=sid, status="cancelled", note="Cancelled — not revenue, not an expense.")

    for o in states:
        od = (o.get("shipment_date") or "")[:10] or None
        ref = o["order_key"]
        dd = (o.get("delivered_date") or "")[:10] or od
        for fld, etype in (("forward_freight", "forward_freight"), ("rto_freight", "rto_freight"),
                           ("cod_handling_fee", "cod_handling_fee")):
            v = o.get(fld)
            if v:
                fin(etype, od, od, _f(v), "shiprocket_shipments", f"{ref}:{fld}",
                    order_id=o["coid"], shipment_id=o["shipment_id"])
        if o["state"] == "REMITTED_BANK_PEND" and o["value_available"]:
            rd = (o.get("remittance_date") or "")[:10] or dd
            cash("in", rd, o["value"], "shiprocket_remittance", f"{ref}:remit", order_id=o["coid"],
                 status="remitted", confirmed=False, confidence=CONF_EXPECTED)

    # company-level ad spend (actual spend date)
    ad_rows = await db.meta_insights.find(
        {"source_system": "meta_ads", "date": {"$gte": start_iso, "$lte": end_iso}},
        {"_id": 0, "date": 1, "spend": 1, "ad_id": 1}).to_list(200000)
    for a in ad_rows:
        sp = _f(a.get("spend"))
        if sp:
            fin("ad_spend", a.get("date"), a.get("date"), sp, "meta_ads", f"{a.get('ad_id')}|{a.get('date')}")
            cash("out", a.get("date"), sp, "meta_ads", f"{a.get('ad_id')}|{a.get('date')}", confirmed=True, confidence=CONF_CONFIRMED)

    # expenses (cash out, actual) — all real outflows except internal transfers
    try:
        import expense_classification as exp_cls
        audit = await exp_cls.audit(db, start_iso, end_iso)
        for e in (audit.get("entries") or audit.get("rows") or []):
            if e.get("bucket") == "transfer":
                continue
            amt = _f(e.get("amount"))
            if amt:
                ed = (e.get("date") or "")[:10]
                fin("operating_expense" if e.get("bucket") == "operating" else f"expense_{e.get('bucket')}",
                    ed, ed, amt, e.get("source_type") or "expense", e.get("id"))
                cash("out", ed, amt, f"expense_{e.get('bucket')}", e.get("id"), confirmed=True, confidence=CONF_CONFIRMED)
    except Exception as e:
        logger.warning("money events: expense pass failed: %s", e)

    # manual bank receipts (confirmed cash in)
    for r in await db.bank_receipts.find({}).to_list(5000):
        cash("in", (r.get("date") or "")[:10], _f(r.get("amount")), "manual_bank_receipt", str(r["_id"]),
             order_id=r.get("order_key"), status="bank_received", confirmed=True, confidence=CONF_CONFIRMED)

    # Razorpay events: captured payments, fees, GST, settlements (cash toward bank), refunds
    rz_pays = await db.razorpay_payments.find(
        {"status": "captured", "created_date": {"$gte": start_iso[:10], "$lte": end_iso}},
        {"_id": 0}).to_list(200000)
    for p in rz_pays:
        pid = p.get("razorpay_payment_id")
        pd = p.get("created_date")
        on = p.get("shopify_order_number")
        fin("customer_payment_captured", pd, pd, _f(p.get("amount")), "razorpay", pid, order_id=on, payment_id=pid,
            status="captured", confirmed=True, note="Prepaid payment captured (not bank receipt).")
        if p.get("fee"):
            fin("razorpay_fee", pd, pd, _f(p.get("fee")), "razorpay", f"{pid}:fee", order_id=on)
        if p.get("tax"):
            fin("razorpay_fee_tax_included", pd, pd, _f(p.get("tax")), "razorpay", f"{pid}:tax", order_id=on,
                note="GST component ALREADY INCLUDED in razorpay_fee — informational, never an additional cost.")
        if p.get("settled") and p.get("net_credit"):
            cash("in", p.get("settled_date") or pd, _f(p.get("net_credit")), "razorpay_settlement",
                 f"{pid}:settle", order_id=on, status="razorpay_settled", confirmed=False, confidence=CONF_SETTLED)
    for st_ in await db.razorpay_settlements.find({"created_date": {"$gte": start_iso[:10], "$lte": end_iso}}).to_list(100000):
        fin("razorpay_settlement", st_.get("created_date"), st_.get("created_date"), _f(st_.get("amount")), "razorpay",
            st_["_id"], status=st_.get("status"), note=f"Settled toward bank (UTR {st_.get('utr') or '—'}) — bank receipt NOT confirmed.")
    for r in await db.razorpay_refunds.find(
            {"created_date": {"$gte": start_iso[:10], "$lte": end_iso}}, {"_id": 0}).to_list(200000):
        fin("refund", r.get("created_date"), r.get("created_date"), _f(r.get("amount")), "razorpay",
            r.get("razorpay_refund_id"), status=r.get("status"),
            note="Refund — adjusts customer payment/revenue, not a new expense.")

    # bulk idempotent upserts
    from pymongo import UpdateOne
    if fin_ops:
        await db.financial_events.bulk_write([UpdateOne({"_id": d["_id"]}, {"$set": d}, upsert=True) for d in fin_ops])
    if cash_ops:
        await db.cash_events.bulk_write([UpdateOne({"_id": d["_id"]}, {"$set": d}, upsert=True) for d in cash_ops])
    if start_iso <= "2015-01-01":  # full rebuild → prune superseded events (amount/date changed upstream)
        await db.financial_events.delete_many({"_id": {"$nin": [d["_id"] for d in fin_ops]}})
        await db.cash_events.delete_many({"_id": {"$nin": [d["_id"] for d in cash_ops]}})
    return {"financial_events": len(fin_ops), "cash_events": len(cash_ops),
            "financial_events_total": await db.financial_events.count_documents({}),
            "cash_events_total": await db.cash_events.count_documents({})}


# --------------------------------------------------------------------------- #
# endpoints
# --------------------------------------------------------------------------- #
def _range(start, end):
    return (start or "2024-01-01"), (end or date.today().isoformat())


@money_router.get("/summary")
async def summary(start: str = None, end: str = None, user=Depends(get_current_user)):
    st, e = _range(start, end)
    return await build_summary(st, e)


@money_router.get("/orders")
async def orders(state: str = None, start: str = None, end: str = None, user=Depends(get_current_user)):
    st, e = _range(start, end)
    states = await _order_states(st, e)
    if state:
        states = [o for o in states if o["state"] == state]
    states.sort(key=lambda o: -(o["value"] or 0))
    return {"count": len(states), "period": {"start": st, "end": e}, "states": STATE_DEF, "orders": states[:5000]}


@money_router.get("/order/{order_key:path}")
async def order_timeline(order_key: str, user=Depends(get_current_user)):
    states = await _order_states("2015-01-01", date.today().isoformat())
    o = next((x for x in states if x["order_key"] == order_key or x["coid"] == order_key
              or str(x["sr_order_id"]) == order_key), None)
    if not o:
        raise HTTPException(status_code=404, detail="Order not found in the money population")
    # order-level COGS from snapshots (accrual)
    cogs = 0.0
    try:
        snaps = await db.order_line_cogs.find(
            {"$or": [{"channel_order_id": o["coid"]}, {"sr_order_id": str(o["sr_order_id"])}]},
            {"_id": 0, "applied_cogs": 1}).to_list(200)
        cogs = round(sum(_f(s.get("applied_cogs")) for s in snaps), 2)
    except Exception:
        cogs = 0.0
    timeline = []
    if o.get("shipment_date"):
        timeline.append({"date": o["shipment_date"][:10], "event": "Order placed / shipment created",
                         "amount": o["value"], "confidence": CONF_IN_TRANSIT})
    if o.get("forward_freight"):
        timeline.append({"date": (o.get("shipment_date") or "")[:10], "event": "Forward freight (actual Shiprocket)",
                         "amount": -_f(o["forward_freight"]), "confidence": CONF_CONFIRMED})
    if o.get("delivered_date"):
        timeline.append({"date": o["delivered_date"][:10], "event": "Delivered — revenue recognized",
                         "amount": o["value"], "confidence": CONF_CONFIRMED})
    if cogs:
        timeline.append({"date": (o.get("delivered_date") or o.get("shipment_date") or "")[:10],
                         "event": "COGS (effective-dated snapshot)", "amount": -cogs, "confidence": CONF_CONFIRMED})
    if o.get("cod_handling_fee"):
        timeline.append({"date": (o.get("shipment_date") or "")[:10], "event": "COD handling fee (Shiprocket)",
                         "amount": -_f(o["cod_handling_fee"]), "confidence": CONF_CONFIRMED})
    if o.get("rto_freight"):
        timeline.append({"date": (o.get("shipment_date") or "")[:10], "event": "RTO return freight (Shiprocket)",
                         "amount": -_f(o["rto_freight"]), "confidence": CONF_CONFIRMED})
    if o.get("remittance_status"):
        timeline.append({"date": (o.get("remittance_date") or "")[:10] or None,
                         "event": f"COD remittance: {o['remittance_status']}",
                         "reference": o.get("remittance_utr"), "amount": None,
                         "confidence": CONF_EXPECTED if _is_remit_success(o["remittance_status"]) else CONF_PENDING})
    if o.get("bank_receipt"):
        timeline.append({"date": o["bank_receipt"]["date"], "event": "Bank receipt confirmed (manual)",
                         "amount": o["bank_receipt"]["amount"], "reference": o["bank_receipt"].get("reference"),
                         "confidence": CONF_CONFIRMED})
    timeline = [t for t in timeline if t.get("date")]
    timeline.sort(key=lambda t: t["date"])
    order_costs = round(_f(o.get("forward_freight")) + _f(o.get("rto_freight")) + _f(o.get("cod_handling_fee")) + cogs, 2)
    revenue = o["value"] if o["state"] not in ("RTO", "CANCELLED", "REFUNDED") and o["value_available"] else 0.0
    return {
        "order": o, "timeline": timeline,
        "order_revenue": revenue if o["value_available"] else None,
        "order_costs": order_costs,
        "order_profit": round((revenue or 0) - order_costs, 2) if o["value_available"] else None,
        "cash_status": o["state_label"], "confidence": o["confidence"],
        "ad_note": "Meta ad spend is authoritative at the account/campaign level and is NOT allocated to individual orders (no fabricated per-order ad cost).",
    }


@money_router.get("/settings")
async def read_money_settings(user=Depends(get_current_user)):
    s = await _settings()
    s.pop("_id", None)
    s["bank_receipts"] = await _bank_receipts()
    return s


@money_router.post("/settings")
async def update_money_settings(payload: dict = Body(...), user=Depends(get_current_user)):
    v = payload.get("opening_bank_cash")
    await db[SETTINGS_ID].update_one({"_id": SETTINGS_ID}, {"$set": {
        "opening_bank_cash": (None if v in (None, "") else _f(v)),
        "opening_cash_date": payload.get("opening_cash_date"),
        "updated_at": now_iso()}}, upsert=True)
    return await _settings()


@money_router.post("/bank-receipt")
async def add_bank_receipt(payload: dict = Body(...), user=Depends(get_current_user)):
    """Explicit, auditable manual confirmation that money reached the bank."""
    amt = payload.get("amount")
    if amt in (None, ""):
        raise HTTPException(status_code=400, detail="amount is required")
    doc = {"amount": _f(amt), "date": (payload.get("date") or date.today().isoformat())[:10],
           "reference": payload.get("reference"), "note": payload.get("note"),
           "order_key": (str(payload.get("order_key")).strip() if payload.get("order_key") else None),
           "confirmed": True, "source": "manual_bank_confirmation",
           "created_by": user.get("email") if isinstance(user, dict) else None, "created_at": now_iso()}
    r = await db.bank_receipts.insert_one(doc)
    return {"id": str(r.inserted_id), **{k: doc[k] for k in ("amount", "date", "reference", "order_key")}}


@money_router.get("/bank-receipts")
async def list_bank_receipts(user=Depends(get_current_user)):
    return {"receipts": await _bank_receipts()}


@money_router.delete("/bank-receipt/{rid}")
async def delete_bank_receipt(rid: str, user=Depends(get_current_user)):
    from bson import ObjectId
    from bson.errors import InvalidId
    try:
        oid = ObjectId(rid)
    except (InvalidId, TypeError):
        raise HTTPException(status_code=400, detail="Invalid bank-receipt id")
    await db.bank_receipts.delete_one({"_id": oid})
    return {"ok": True}


@money_router.post("/rebuild")
async def rebuild(user=Depends(get_current_user)):
    return await rebuild_events()


@money_router.get("/events")
async def list_events(kind: str = "financial", limit: int = 100, user=Depends(get_current_user)):
    coll = "cash_events" if kind == "cash" else "financial_events"
    rows = await db[coll].find({}).sort("updated_at", -1).to_list(min(limit, 1000))
    for r in rows:
        r["id"] = r.pop("_id")
    return {"kind": kind, "count": await db[coll].count_documents({}), "events": rows}


# --------------------------------------------------------------------------- #
# Receivables — Shiprocket-derived COD + Razorpay prepaid (used by the cockpit)
# --------------------------------------------------------------------------- #
async def receivables(st: str, e: str) -> dict:
    """COD: delivered COD shipments (actual delivery date in period) split by Shiprocket remittance status.
    Prepaid: Razorpay captured payments (capture date in period) split by settlement evidence.
    Money received: remittances / settlements DATED in the period (cash-event dates)."""
    from shipment_population import get_status_map, classify_shipment
    smap = await get_status_map()
    ships = await db.shipments.find({"source_system": "shiprocket", "is_cod": True},
                                    {"raw_payload": 0, "line_items": 0, "products": 0}).to_list(300000)
    r2 = lambda x: round(x or 0, 2)  # noqa: E731
    deliv = [s for s in ships if classify_shipment(s.get("normalized_status"), smap)["is_delivered"]]
    in_p = [s for s in deliv if s.get("lc_delivered_date") and st <= s["lc_delivered_date"] <= e]
    undated = [s for s in deliv if not s.get("lc_delivered_date")]
    amt = lambda s: s.get("sr_order_total") if s.get("sr_order_total") is not None else s.get("order_value")  # noqa: E731
    ok = lambda s: "success" in str(s.get("remittance_status") or "").lower()  # noqa: E731
    no_val = [s for s in in_p if amt(s) is None]
    rem = [s for s in in_p if ok(s) and amt(s) is not None]
    pend = [s for s in in_p if not ok(s) and amt(s) is not None]
    initiated = [s for s in pend if "initiat" in str(s.get("remittance_status") or "").lower()]
    stale = [s for s in pend if (s.get("value_enriched_at") or "")[:10] < (s.get("lc_delivered_date") or "")]
    cod_deliv = r2(sum(amt(s) for s in in_p if amt(s) is not None))
    cod_rem = r2(sum(amt(s) for s in rem))
    cod_pend = r2(sum(amt(s) for s in pend))
    rem_in_period = [s for s in deliv if ok(s) and amt(s) is not None and st <= (s.get("remittance_date") or "")[:10] <= e]
    pays = await db.razorpay_payments.find({"status": "captured", "created_date": {"$gte": st, "$lte": e}},
                                           {"amount": 1, "fee": 1}).to_list(200000)
    rc = await db.razorpay_recon.find({"type": "payment"}, {"payment_id": 1, "net_credit": 1, "amount": 1, "settled_date": 1}).to_list(300000)
    settled_ids = {x["payment_id"] for x in rc}
    cap = r2(sum(p.get("amount") or 0 for p in pays))
    p_set = [p for p in pays if p["_id"] in settled_ids]
    p_pend = [p for p in pays if p["_id"] not in settled_ids]
    set_in_period = [x for x in rc if st <= (x.get("settled_date") or "") <= e]
    rz_conn = bool(await db.razorpay_payments.count_documents({}))
    cod_complete = not no_val and not stale
    # receivable BALANCE as of period end (event-dated): delivered by E, not remitted by E
    from cod_reconciliation import as_of_split, collectible
    asof_d = min(e, date.today().isoformat())
    ao = as_of_split(deliv, asof_d)
    ao_pend = ao["pending"]
    ao_amt = r2(sum(collectible(x)[0] for x in ao_pend))
    rz_ao = await db.razorpay_payments.find({"status": "captured", "created_date": {"$lte": asof_d}}, {"amount": 1}).to_list(300000)
    settled_by = {x["payment_id"] for x in rc if (x.get("settled_date") or "") <= asof_d}
    rz_ao_pend = [p for p in rz_ao if p["_id"] not in settled_by]
    rz_ao_amt = r2(sum(p.get("amount") or 0 for p in rz_ao_pend))
    return {
        "period": {"start": st, "end": e},
        "cod": {
            "delivered": {"orders": len(in_p), "amount": cod_deliv},
            "remitted": {"orders": len(rem), "amount": cod_rem},
            "pending": {"orders": len(pend), "amount": cod_pend, "initiated_orders": len(initiated)},
            "value_unavailable_orders": len(no_val), "status_possibly_stale": len(stale),
            "delivered_without_date": len(undated),
            "reconciles": abs(cod_deliv - cod_rem - cod_pend) < 0.01,
            "complete": cod_complete,
            "note": "COD collectible of delivered COD shipments (actual delivery date). Remitted = Shiprocket status "
                    "'Remittance success' (date + UTR); per-order remitted ₹ is not exposed, so the COD collectible is used. "
                    + ("" if cod_complete else "Shiprocket COD Receivable Data Incomplete — "
                       f"{len(no_val)} without COD amount, {len(stale)} with remittance status older than delivery."),
            "source": "Shiprocket order details (remittance status/date/UTR)"},
        "razorpay": {
            "connected": rz_conn,
            "captured": {"payments": len(pays), "amount": cap},
            "settled": {"payments": len(p_set), "amount": r2(sum(p.get("amount") or 0 for p in p_set))},
            "pending": {"payments": len(p_pend), "amount": r2(sum(p.get("amount") or 0 for p in p_pend))},
            "reconciles": abs(cap - sum(p.get("amount") or 0 for p in p_set) - sum(p.get("amount") or 0 for p in p_pend)) < 0.01,
            "source": "Razorpay payments + settlement recon"},
        "money_received": {
            "cod_remitted": {"orders": len(rem_in_period), "amount": r2(sum(amt(s) for s in rem_in_period)),
                             "label": "Shiprocket Remitted — Bank Receipt Not Independently Confirmed", "date_basis": "Remittance date"},
            "razorpay_settled": {"payments": len(set_in_period), "amount": r2(sum(x.get("net_credit") or 0 for x in set_in_period)),
                                 "label": "Razorpay Settled — Bank Receipt Not Independently Confirmed", "date_basis": "Settlement date"},
        },
        "to_be_received": {
            "as_of": asof_d,
            "cod_pending": ao_amt, "cod_pending_orders": len(ao_pend),
            "cod_remitted_date_unknown": len(ao["remitted_date_unknown"]),
            "razorpay_settlement_pending": rz_ao_amt if rz_conn else None, "razorpay_pending_payments": len(rz_ao_pend),
            "other_confirmed_receivables": None,
            "total": r2(ao_amt + (rz_ao_amt if rz_conn else 0)),
            "basis": f"Balance as of {asof_d}: delivered/captured on or before it and not remitted/settled by it.",
            "source": "CALCULATED FROM SHIPROCKET ORDER DATA + RAZORPAY",
            "excludes": "In-transit, RTO, cancelled and unshipped order value are NOT receivables.",
        },
        "_ids": {"cod_pending": [str(x.get("shipment_id")) for x in ao_pend], "cod_remitted": [str(x.get("shipment_id")) for x in rem_in_period]},
    }
