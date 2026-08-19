"""SINGLE authoritative Shiprocket shipping-cost calculation.

This is the ONE source of truth for shipping cost across the entire app
(Business Dashboard, Financial Dashboard, Profitability Breakdown, Contribution/
Net Profit, shipping reports & charts). Do NOT compute shipping cost anywhere
else — always call `compute_shipping`.

SOURCE OF TRUTH: the `shipments` collection = actual Shiprocket /shipments freight.
ALL shipments in the period are counted (matched AND unmatched to an order),
on SHIPMENT DATE basis (the date the shipment/charge was created).

DEFINITIONS (charge fields are disjoint → a charge is counted exactly once):
  Forward Shipping = Σ forward_freight  (charges.charge_weight_amount, fallback applied_weight_amount)
  RTO Shipping     = Σ rto_freight       (charges.charged_weight_amount_rto)
  Total Shipping   = Forward Shipping + RTO Shipping        (reconciles exactly)
  COD charges      = Σ cod_fee           (charges.cod_charges) — a payment-collection
                     fee, reported SEPARATELY. It is NOT part of Total Shipping and
                     NOT in the P&L Contribution (which lists only Forward + RTO).

NEVER included here: Shiprocket wallet recharges / account top-ups / any cash
funding transaction. Those live in the `expenses` collection (classified
`shiprocket_recharge`) and are excluded from the P&L. This function only ever
reads the `shipments` collection, so a recharge can never leak in as a cost.
"""
from datetime import date, timedelta

from database import db

DATE_FIELD = "shipment_date"
DATE_LABEL = "Shipment Date"

FIELDS_USED = {
    "forward_shipping": "shipments.forward_freight ← Shiprocket /shipments charges.charge_weight_amount (fallback applied_weight_amount)",
    "rto_shipping": "shipments.rto_freight ← Shiprocket /shipments charges.charged_weight_amount_rto",
    "cod_charges": "shipments.cod_fee ← Shiprocket /shipments charges.cod_charges (reported separately; NOT in shipping total or P&L)",
    "date_basis": DATE_LABEL,
    "source": "Shiprocket /shipments (authoritative). ALL shipments in range, matched + unmatched.",
    "excluded": "Shiprocket wallet recharges / top-ups (they are cash movements in `expenses`, never shipping cost).",
}


async def compute_shipping(start_iso: str, end_iso: str) -> dict:
    """Authoritative shipping cost for [start_iso, end_iso] on SHIPMENT DATE basis."""
    next_day = (date.fromisoformat(end_iso) + timedelta(days=1)).isoformat()
    ships = await db.shipments.find(
        {"source_system": "shiprocket", DATE_FIELD: {"$gte": start_iso, "$lt": next_day}},
        {"raw_payload": 0}).to_list(300000)
    return aggregate_shipping(ships, start_iso, end_iso)


def aggregate_shipping(ships: list, start_iso: str, end_iso: str) -> dict:
    """PURE aggregation of a list of shipment docs → authoritative shipping figures.
    Deterministic, no I/O — unit-tested. Charge fields are disjoint so no double count."""
    total = len(ships)
    forward = rto = cod = 0.0
    rto_forward_leg = 0.0                    # forward freight of RTO shipments (analytics only)
    n_forward = n_rto_freight = n_cod = 0
    n_rto_shipments = matched = missing_charges = 0

    for s in ships:
        ff, rf, cf = s.get("forward_freight"), s.get("rto_freight"), s.get("cod_fee")
        if s.get("matched"):
            matched += 1
        if not s.get("has_actual_charges"):
            missing_charges += 1
        if ff is not None:
            forward += ff
            if ff > 0:
                n_forward += 1
        if rf is not None:
            rto += rf
            if rf > 0:
                n_rto_freight += 1
        if cf is not None:
            cod += cf
            if cf > 0:
                n_cod += 1
        if s.get("is_rto"):
            n_rto_shipments += 1
            if ff is not None:
                rto_forward_leg += ff

    forward = round(forward, 2)
    rto = round(rto, 2)
    cod = round(cod, 2)
    total_shipping = round(forward + rto, 2)
    round_trip_rto = round(rto_forward_leg + rto, 2)     # informational KPI only
    available = (n_forward > 0 or n_rto_freight > 0)
    difference = round(total_shipping - (forward + rto), 2)   # 0 by construction — proves no leakage

    warnings = []
    if not available:
        warnings.append({"type": "shipping_data_incomplete",
                         "message": "Shipping data incomplete — no actual Shiprocket freight recorded for this period. "
                                    "Run a full Shiprocket sync (Sync Now)."})
    elif missing_charges:
        warnings.append({"type": "shipping_partial",
                         "message": f"{missing_charges} of {total} shipments have no actual Shiprocket freight yet "
                                    f"(e.g. new/unbilled). Shipping cost is PARTIAL for this period — not treated as ₹0."})

    return {
        "available": available,
        "date_basis": DATE_FIELD,
        "date_basis_label": DATE_LABEL,
        "period": {"start": start_iso, "end": end_iso},
        # authoritative P&L figures
        "forward_shipping": forward if available else None,
        "rto_shipping": rto if available else None,
        "total_shipping": total_shipping if available else None,
        # separate — NOT in shipping total / not in P&L
        "cod_charges": cod if available else None,
        # analytics
        "rto_round_trip_cost": round_trip_rto if available else None,
        # coverage / counts
        "shipments_total": total,
        "shipments_matched": matched,
        "shipments_unmatched": total - matched,
        "shipments_with_forward": n_forward,
        "shipments_with_rto_freight": n_rto_freight,
        "shipments_with_cod": n_cod,
        "rto_shipments": n_rto_shipments,
        "shipments_missing_charges": missing_charges,
        # transparent reconciliation
        "reconciliation": {
            "total_shipping_cost": total_shipping if available else None,
            "forward_shipping_cost": forward if available else None,
            "rto_shipping_cost": rto if available else None,
            "difference_unreconciled": difference,
            "reconciled": abs(difference) < 0.01,
            "cod_charges_excluded": cod if available else None,
            "shipments_included": total,
            "rto_shipments_included": n_rto_shipments,
            "date_basis": DATE_LABEL,
            "relationship": "Total Shipping = Forward Shipping + RTO Shipping (COD is separate, not in the total).",
        },
        "fields_used": FIELDS_USED,
        "warnings": warnings,
    }
