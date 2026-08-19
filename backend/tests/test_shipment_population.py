"""Shipment-population tests — the fix: unmatched shipments are NEVER dropped."""
import sys
sys.path.insert(0, "/app/backend")
from shipment_population import build_population, classify_shipment, DEFAULT_STATUS_MAP

SM = DEFAULT_STATUS_MAP


def sh(sid, status, srid, ext=None, value=None):
    return {"shipment_id": sid, "sr_order_id": srid, "order_external_id": ext,
            "normalized_status": status, "order_value": value, "awb_number": f"awb{sid}",
            "shipment_date": "2026-05-01T10:00:00", "forward_freight": 80.0,
            "rto_freight": 0.0, "cod_fee": 40.0, "courier_name": "Delhivery"}


def test_unmatched_shipped_included_in_shipped_orders():
    # UNMATCHED (no order record) + Delivered + no value → still Shipped, flagged value-unavailable
    ships = [sh("S1", "Delivered", "R1")]           # no order link, no value
    r = build_population(ships, {}, {}, SM)
    assert r["population"]["shipped_orders"] == 1
    assert r["population"]["unmatched_shipments"] == 1
    assert r["data_quality"]["shipped_financial_value_unavailable"] == 1
    assert r["rows"][0]["reconciliation_status"] == "financial_value_unavailable"
    assert r["rows"][0]["is_shipped"] is True


def test_unmatched_shipped_with_value_counts_in_shipped_sales():
    ships = [sh("S2", "In Transit", "R2", value=999.0)]   # unmatched but shipment carries value
    r = build_population(ships, {}, {}, SM)
    assert r["population"]["shipped_orders"] == 1
    assert r["sales"]["shipped_sales"] == 999.0
    assert r["rows"][0]["reconciliation_status"] == "shiprocket_only"


def test_rto_is_still_shipped():
    ships = [sh("S3", "RTO Received", "R3", value=500.0)]
    r = build_population(ships, {}, {}, SM)
    assert r["population"]["shipped_orders"] == 1     # RTO was shipped
    assert r["population"]["rto_orders"] == 1
    assert r["sales"]["shipped_sales"] == 500.0
    assert r["sales"]["rto_sales"] == 500.0


def test_cancelled_before_dispatch_not_shipped():
    ships = [sh("S4", "Cancelled", "R4", value=300.0)]
    r = build_population(ships, {}, {}, SM)
    assert r["population"]["shipped_orders"] == 0
    assert r["population"]["cancelled_before_dispatch"] == 1
    assert r["sales"]["shipped_sales"] == 0.0


def test_pending_not_shipped():
    ships = [sh("S5", "Pending", "R5")]
    r = build_population(ships, {}, {}, SM)
    assert r["population"]["shipped_orders"] == 0
    assert r["population"]["unshipped_pending"] == 1


def test_matched_uses_order_value_when_shipment_missing():
    ships = [sh("S6", "Delivered", "R6")]              # shipment has no value
    order_by_srid = {"R6": {"shiprocket_order_id": "R6", "external_order_id": "1573", "order_value": 1200.0, "order_date": "2026-04-30"}}
    r = build_population(ships, order_by_srid, {}, SM)
    row = r["rows"][0]
    assert row["sales_value"] == 1200.0
    assert row["reconciliation_status"] == "fully_matched"
    assert row["channel_order_id"] == "1573"
    assert r["sales"]["shipped_sales"] == 1200.0


def test_full_population_reconciles():
    ships = [sh("A", "Delivered", "1", value=100.0), sh("B", "RTO Received", "2"),
             sh("C", "Cancelled", "3", value=50.0), sh("D", "Pending", "4"),
             sh("E", "In Transit", "5", value=75.0), sh("F", "Other", "6")]
    r = build_population(ships, {}, {}, SM)
    p = r["population"]
    assert p["total_shipments"] == 6
    # shipped: Delivered, RTO, In Transit = 3
    assert p["shipped_orders"] == 3
    # total = shipped(3) + cancelled(1) + pending(1) + other(1) = 6
    assert r["reconciliation_identity"]["reconciles"] is True
    assert p["unmatched_shipments"] == 6           # none linked to an order record


def test_classify_shipment_buckets():
    assert classify_shipment("Delivered", SM)["is_shipped"]
    assert classify_shipment("RTO Received", SM)["is_rto"]
    assert classify_shipment("Cancelled", SM)["is_cancelled_before_dispatch"]
    assert not classify_shipment("Cancelled", SM)["is_shipped"]
    assert classify_shipment("New", SM)["is_pending_unshipped"]
