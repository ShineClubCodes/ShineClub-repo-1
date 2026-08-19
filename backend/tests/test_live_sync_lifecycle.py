"""Production live-sync lifecycle tests (TEST A–J from the requirement).

Proves the authoritative framework keeps data accurate AFTER publishing as new
orders/shipments arrive and statuses change — WITHOUT hitting live external APIs.
Covers: new shipment detection, idempotent upsert (no duplicates on re-sync),
status transitions updating the SAME record, RTO staying inside Shipped, freight
arriving later, and financial-value enrichment (unavailable → resolved).
"""
import asyncio
import uuid

import pytest

from shipment_population import (build_population, classify_shipment, resolve_value,
                                 DEFAULT_STATUS_MAP)
from shiprocket_integration import _map_shipment, normalize_status
from shipping import aggregate_shipping
import db_layer
from database import db

SMAP = DEFAULT_STATUS_MAP


def raw_shipment(sid, status, order_id="900", awb="AWB1", fwd=None, rto=None, cod=None):
    """A raw /shipments API row (as Shiprocket returns it)."""
    ch = {}
    if fwd is not None:
        ch["charge_weight_amount"] = fwd
    if rto is not None:
        ch["charged_weight_amount_rto"] = rto
    if cod is not None:
        ch["cod_charges"] = cod
    return {"id": sid, "order_id": order_id, "awb": awb, "status": status,
            "created_at": "17th Apr 2026 09:15 PM", "payment_method": "prepaid",
            "channel_id": "c1", "products": [{"name": "X", "sku": "S1", "quantity": 1}],
            "charges": ch}


# --------------------------------------------------------------------------- #
# TEST A/B/C — a NEW shipment is detected and mapped into the population
# --------------------------------------------------------------------------- #
def test_new_shipment_appears_in_population():
    sh = _map_shipment(raw_shipment("NEW1", "In Transit"))
    order_link = {"order_external_id": "1001", "external_order_id": "1001", "order_value": 500.0, "payment": 500.0}
    pop = build_population([{**sh, "order_external_id": "1001", "order_value": 500.0}],
                           {"900": order_link}, {"1001": order_link}, SMAP, {})
    assert pop["population"]["total_shipments"] == 1
    assert pop["population"]["shipped_orders"] == 1          # In Transit = shipped
    assert pop["population"]["delivered_orders"] == 0
    assert pop["sales"]["shipped_sales"] == 500.0


# --------------------------------------------------------------------------- #
# TEST D — status change In Transit → Delivered updates the SAME shipment
# --------------------------------------------------------------------------- #
def test_status_change_to_delivered_same_record():
    sid = "ABC"
    v1 = _map_shipment(raw_shipment(sid, "In Transit"))
    v2 = _map_shipment(raw_shipment(sid, "Delivered"))
    assert v1["shipment_id"] == v2["shipment_id"] == sid     # stable identity
    assert v1["normalized_status"] == "In Transit"
    assert v2["normalized_status"] == "Delivered"
    c1 = classify_shipment(v1["normalized_status"], SMAP)
    c2 = classify_shipment(v2["normalized_status"], SMAP)
    assert c1["is_shipped"] and not c1["is_delivered"]
    assert c2["is_shipped"] and c2["is_delivered"]           # delivered ⊂ shipped


# --------------------------------------------------------------------------- #
# TEST E — status change → RTO: RTO stays INSIDE Shipped; RTO count/rate update
# --------------------------------------------------------------------------- #
def test_rto_stays_in_shipped():
    ships = [
        {**_map_shipment(raw_shipment("S1", "Delivered", order_id="1")), "order_external_id": "1", "order_value": 100.0},
        {**_map_shipment(raw_shipment("S2", "Delivered", order_id="2")), "order_external_id": "2", "order_value": 100.0},
        {**_map_shipment(raw_shipment("S3", "RTO Initiated", order_id="3")), "order_external_id": "3", "order_value": 100.0},
    ]
    links = {str(i): {"external_order_id": str(i), "order_value": 100.0} for i in (1, 2, 3)}
    pop = build_population(ships, {}, links, SMAP, {})["population"]
    assert pop["shipped_orders"] == 3                        # all dispatched
    assert pop["rto_orders"] == 1
    assert pop["delivered_orders"] == 2
    rto_rate = pop["rto_orders"] / pop["shipped_orders"] * 100
    assert abs(rto_rate - 33.33) < 0.1                        # RTO ÷ Shipped, not ÷ total-other


def test_cancelled_before_dispatch_not_shipped_not_rto():
    sh = {**_map_shipment(raw_shipment("C1", "Canceled", order_id="9")), "order_external_id": "9"}
    pop = build_population([sh], {}, {"9": {"external_order_id": "9"}}, SMAP, {})["population"]
    assert pop["shipped_orders"] == 0
    assert pop["rto_orders"] == 0
    assert pop["cancelled_before_dispatch"] == 1
    assert pop["total_shipments"] == 1                        # still counted in total


# --------------------------------------------------------------------------- #
# TEST F — freight/billing arrives LATER; shipping cost recalculates
# --------------------------------------------------------------------------- #
def test_freight_arrives_later_updates_cost():
    before = _map_shipment(raw_shipment("F1", "Delivered", fwd=None))
    after = _map_shipment(raw_shipment("F1", "Delivered", fwd=45.0, rto=None))
    assert before["forward_freight"] is None                 # billing not yet available
    assert after["forward_freight"] == 45.0                  # populated on a later sync
    s_before = aggregate_shipping([before], "2026-01-01", "2026-12-31")
    s_after = aggregate_shipping([after], "2026-01-01", "2026-12-31")
    assert s_before["available"] is False                    # no actual freight yet → not ₹0, flagged
    assert s_after["available"] is True
    assert s_after["forward_shipping"] == 45.0                # profit inputs recalc automatically


# --------------------------------------------------------------------------- #
# TEST G — financial value unavailable → still counted → later enriched
# --------------------------------------------------------------------------- #
def test_financial_value_unavailable_then_enriched():
    # unmatched shipment with NO value: still shipped, flagged unavailable, NEVER excluded
    sh_missing = {**_map_shipment(raw_shipment("G1", "Delivered", order_id="777")),
                  "order_external_id": None, "order_value": None}
    p1 = build_population([sh_missing], {}, {}, SMAP, {})
    assert p1["population"]["shipped_orders"] == 1
    assert p1["value_reconciliation"]["shipped_financial_value_unavailable"] == 1
    assert p1["sales"]["shipped_sales"] == 0.0

    # after enrichment: Shiprocket order value resolved → counted in shipped sales
    sh_enriched = {**sh_missing, "sr_order_total": 650.0}
    p2 = build_population([sh_enriched], {}, {}, SMAP, {})
    assert p2["population"]["shipped_orders"] == 1
    assert p2["value_reconciliation"]["shipped_financial_value_unavailable"] == 0
    assert p2["sales"]["shipped_sales"] == 650.0


def test_unmatched_shipment_never_dropped():
    sh = {**_map_shipment(raw_shipment("U1", "In Transit", order_id="55555")),
          "order_external_id": None}
    pop = build_population([sh], {}, {}, SMAP, {})["population"]
    assert pop["total_shipments"] == 1
    assert pop["shipped_orders"] == 1
    assert pop["unmatched_shipments"] == 1                    # matching is enrichment, not filtering


def test_shopify_shiprocket_reconciliation_precedence():
    sh = {**_map_shipment(raw_shipment("R1", "Delivered", order_id="7")),
          "sr_channel_order_id": "2001", "order_value": 500.0}
    shopify = {"2001": {"order_number": "2001", "net_sales": 480.0}}
    val, sho, sr, coid, source = resolve_value(sh, None, shopify)
    assert source == "shopify_shiprocket_reconciled"          # within tolerance
    assert val == 480.0                                       # Shopify precedence for Net Sales


# --------------------------------------------------------------------------- #
# TEST H — idempotency: re-sync the SAME shipment id → NO duplicate (real DB)
# --------------------------------------------------------------------------- #
def test_idempotent_upsert_no_duplicates():
    async def _run():
        sid = f"TESTLIFE-{uuid.uuid4().hex[:8]}"
        try:
            a1, _ = await db_layer.upsert_external("shipments", "shiprocket", sid,
                                                   _map_shipment(raw_shipment(sid, "In Transit")))
            a2, _ = await db_layer.upsert_external("shipments", "shiprocket", sid,
                                                   _map_shipment(raw_shipment(sid, "Delivered")))
            a3, doc = await db_layer.upsert_external("shipments", "shiprocket", sid,
                                                     _map_shipment(raw_shipment(sid, "RTO Initiated")))
            assert a1 == "created" and a2 == "updated" and a3 == "updated"
            n = await db.shipments.count_documents({"source_system": "shiprocket", "external_id": sid})
            assert n == 1                                     # never duplicated across 3 syncs
            assert doc["normalized_status"] == "RTO Initiated"  # latest status wins
            assert doc["is_rto"] is True
        finally:
            await db.shipments.delete_many({"source_system": "shiprocket", "external_id": sid})
    asyncio.run(_run())


def test_normalize_status_lifecycle():
    assert normalize_status("IN TRANSIT") == "In Transit"
    assert normalize_status("DELIVERED") == "Delivered"
    assert normalize_status("RTO Initiated") == "RTO Initiated"
    assert normalize_status("CANCELED") == "Cancelled"
