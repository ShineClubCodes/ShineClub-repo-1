"""Order-level Shopify↔Shiprocket reconciliation tests."""
import sys
sys.path.insert(0, "/app/backend")
from reconciliation import evaluate_order, build_reconciliation, REALIZED_RULES

R = "delivered"


def so(num, net=1000.0, refunds=0.0, fin="paid", cancelled=None):
    return {"order_number": num, "shopify_order_id": f"gid{num}", "name": f"#{num}",
            "net_sales": net, "gross_sales": net, "discounts": 0.0, "refunds": refunds,
            "financial_status": fin, "fulfillment_status": "fulfilled", "cancelled_at": cancelled,
            "order_date": "2026-05-01", "line_items": []}


def sr(status, shipped="2026-05-02"):
    return {"external_order_id": "x", "shiprocket_order_id": "sr", "shipment_id": "s1",
            "normalized_status": status, "shipped_date": shipped, "delivered_date": None,
            "forward_freight": 80.0, "rto_freight": 0.0, "cod_fee": 40.0}


def test_delivered():
    ev = evaluate_order(so(1), sr("Delivered"), R)
    assert ev["is_delivered"] and ev["is_shipped"] and ev["is_realized"]
    assert ev["reconciliation_status"] == "delivered" and ev["realized_revenue"] == 1000.0


def test_cancelled_not_realized():
    ev = evaluate_order(so(2, cancelled="2026-05-03"), sr("Cancelled", shipped=None), R)
    assert ev["is_cancelled"] and not ev["is_realized"]
    assert ev["reconciliation_status"] == "cancelled" and ev["realized_revenue"] == 0.0


def test_rto_not_realized():
    ev = evaluate_order(so(3), sr("RTO Received"), R)
    assert ev["is_rto"] and ev["is_shipped"] and not ev["is_delivered"] and not ev["is_realized"]
    assert ev["reconciliation_status"] == "rto"


def test_refunded_fully():
    # delivered but fully refunded (net already 0) — still delivered status, realized rev = net (0)
    ev = evaluate_order(so(4, net=0.0, refunds=1000.0, fin="refunded"), sr("Delivered"), R)
    assert ev["is_refunded"] and ev["reconciliation_status"] == "delivered_refunded"
    assert ev["realized_revenue"] == 0.0


def test_partially_refunded():
    ev = evaluate_order(so(5, net=700.0, refunds=300.0, fin="partially_refunded"), sr("Delivered"), R)
    assert ev["is_refunded"] and ev["is_delivered"] and ev["is_realized"]
    assert ev["realized_revenue"] == 700.0        # net of the partial refund


def test_pending_in_transit_not_realized():
    ev = evaluate_order(so(6), sr("In Transit"), R)
    assert ev["is_shipped"] and not ev["is_delivered"] and not ev["is_realized"]
    assert ev["reconciliation_status"] == "in_transit"
    ev2 = evaluate_order(so(7), sr("Pending", shipped=None), R)
    assert not ev2["is_shipped"] and ev2["reconciliation_status"] == "pending" and not ev2["is_realized"]


def test_unmatched():
    ev = evaluate_order(so(8), None, R)
    assert not ev["is_matched"] and ev["reconciliation_status"] == "unmatched" and not ev["is_realized"]


def test_three_revenue_metrics_and_funnel():
    orders = [so(1), so(2, cancelled="2026-05-03"), so(3), so(6), so(8)]
    sr_by = {"1": sr("Delivered"), "2": sr("Cancelled", shipped=None), "3": sr("RTO Received"), "6": sr("In Transit")}
    r = build_reconciliation(orders, sr_by, list(sr_by.values()), R)
    m = r["metrics"]
    assert m["shopify_net_sales"] == 5000.0           # 5 orders × 1000
    assert m["shipped_sales"] == 3000.0               # delivered(1) + rto(1) + intransit(1) shipped
    assert m["realized_net_sales"] == 1000.0          # only delivered under 'delivered' rule
    # shipped != realized, shopify != realized — the whole point
    assert m["shipped_sales"] != m["realized_net_sales"]
    assert m["shopify_net_sales"] != m["realized_net_sales"]
    stages = {f["stage"]: f for f in r["funnel"]}
    assert stages["Shopify Orders"]["orders"] == 5
    assert stages["Delivered"]["orders"] == 1
    assert stages["RTO"]["orders"] == 1
    assert stages["Cancelled"]["orders"] == 1


def test_rule_shipped_excl_rto_changes_realized():
    orders = [so(1), so(3), so(6)]
    sr_by = {"1": sr("Delivered"), "3": sr("RTO Received"), "6": sr("In Transit")}
    r = build_reconciliation(orders, sr_by, list(sr_by.values()), "shipped_excl_rto")
    # delivered + in-transit realized (shipped, not rto); rto excluded
    assert r["metrics"]["realized_net_sales"] == 2000.0


def test_rule_ordered_excl_cancel():
    orders = [so(1), so(2, cancelled="2026-05-03"), so(6)]
    sr_by = {"1": sr("Delivered"), "2": sr("Cancelled", shipped=None), "6": sr("In Transit")}
    r = build_reconciliation(orders, sr_by, list(sr_by.values()), "ordered_excl_cancel")
    assert r["metrics"]["realized_net_sales"] == 2000.0   # all except cancelled
