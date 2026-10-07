"""Pure unit tests for the realized-revenue profit engine (no I/O)."""
import sys
sys.path.insert(0, "/app/backend")

from profit_engine import build_ledger, revenue_bridge, _dates_from_tracking
from shipment_population import DEFAULT_STATUS_MAP as SMAP


def ship(sid, status, coid, sdate="2026-06-01", dd=None, rto=None, val=None):
    return {"shipment_id": sid, "sr_order_id": f"sr{sid}", "normalized_status": status, "shipment_date": sdate,
            "sr_channel_order_id": coid, "lc_delivered_date": dd, "lc_rto_initiated_date": rto, "order_value": val}


def shop(num, net, sub=None, odate="2026-06-01", cancelled=None, gross=None, disc=0.0, ful="fulfilled"):
    sub = net if sub is None else sub
    return {"order_number": num, "net_sales": net, "subtotal": sub, "order_date": odate, "cancelled_at": cancelled,
            "gross_sales": gross if gross is not None else sub + disc, "discounts": disc,
            "refunds": round(sub - net, 2), "fulfillment_status": ful}


def run(ships, shops, st="2026-06-01", e="2026-06-30"):
    led = build_ledger(ships, shops, SMAP, {}, {})["ledger"]
    return led, revenue_bridge(led, st, e)


def test_delivered_recognised_on_delivery_date():
    _, rv = run([ship("1", "Delivered", "101", dd="2026-06-05")], [shop(101, 1000)])
    assert rv["realized_net_sales"] == 1000 and len(rv["realized"]) == 1


def test_delivery_outside_period_not_recognised():
    _, rv = run([ship("1", "Delivered", "101", dd="2026-07-02")], [shop(101, 1000)])
    assert rv["realized_net_sales"] == 0
    assert any(l["amount"] == -1000 for l in rv["bridge"] if "timing" in l["label"])


def test_rto_never_revenue_never_expense():
    _, rv = run([ship("1", "RTO Received", "101", rto="2026-06-10")], [shop(101, 800)])
    assert rv["realized_net_sales"] == 0 and rv["rto_revenue_lost"] == 800


def test_cancelled_and_pending_excluded():
    _, rv = run([ship("1", "Cancelled", "101"), ship("2", "In Transit", "102")], [shop(101, 500), shop(102, 700)])
    assert rv["realized_net_sales"] == 0 and rv["cancelled_value"] == 500 and rv["pending_value"] == 700


def test_delivered_without_date_flagged_not_recognised():
    _, rv = run([ship("1", "Delivered", "101")], [shop(101, 900)])
    assert rv["realized_net_sales"] == 0 and len(rv["no_date"]) == 1


def test_refund_netted_once():
    _, rv = run([ship("1", "Delivered", "101", dd="2026-06-03")], [shop(101, 600, sub=1000)])
    assert rv["realized_net_sales"] == 600 and rv["refund_adjustments"] == 400


def test_multi_shipment_order_counted_once():
    _, rv = run([ship("1", "Delivered", "101", dd="2026-06-03"), ship("2", "Delivered", "101", dd="2026-06-04")],
                [shop(101, 1200)])
    assert rv["realized_net_sales"] == 1200 and len(rv["realized"]) == 1


def test_bridge_reconciles():
    ships = [ship("1", "Delivered", "101", dd="2026-06-05"), ship("2", "RTO Initiated", "102", rto="2026-06-09"),
             ship("3", "Cancelled", "103"), ship("4", "In Transit", "104")]
    shops = [shop(101, 900, sub=1000, disc=100), shop(102, 500), shop(103, 300), shop(104, 200), shop(105, 50, ful=None)]
    _, rv = run(ships, shops)
    assert rv["bridge_reconciles"]
    assert rv["bridge"][-1]["amount"] == rv["realized_net_sales"] == 900


def test_shopify_fulfilled_without_shiprocket_unreconciled():
    _, rv = run([], [shop(201, 999)])
    assert rv["realized_net_sales"] == 0 and len(rv["unreconciled"]) == 1


def test_tracking_dates_parse():
    td = {"shipment_track": [{"delivered_date": "2026-05-09 13:08:01", "pickup_date": "2026-05-07 01:58:12",
                              "rto_delivered_date": "NA"}],
          "shipment_track_activities": [{"date": "2026-05-08 10:00:00", "sr-status-label": "RTO INITIATED"}]}
    d = _dates_from_tracking(td)
    assert d["lc_delivered_date"] == "2026-05-09" and d["lc_pickup_date"] == "2026-05-07"
    assert d["lc_rto_delivered_date"] is None and d["lc_rto_initiated_date"] == "2026-05-08"


def test_outcome_funnel_reconciles_and_buckets():
    from profit_engine import outcome_funnel
    mk = lambda k, out, d, v: {"order_key": k, "outcome": out, "order_date": d, "realized_value": v, "full_value": v,  # noqa: E731
                               "gross": v, "value_source": "shopify", "shipment_ids": []}
    led = [mk("1", "delivered", "2026-09-10", 100), mk("2", "rto", "2026-09-11", 200), mk("3", "cancelled", "2026-09-12", 50),
           mk("4", "in_transit", "2026-09-13", 70), mk("5", "pending", "2026-09-14", 30), mk("6", "delivered", "2026-08-01", 999)]
    f = outcome_funnel(led, "2026-09-01", "2026-09-30")
    assert f["orders"] == 5 and f["reconciles"]
    assert f["shipped"]["orders"] == 3 and f["shipped"]["value"] == 370
    assert f["buckets"]["cancelled"]["value"] == 50 and f["gross_order_value"] == 450


def test_month_partition_covers_range_exactly():
    from profit_engine import _months
    m = _months("2026-09-08", "2026-10-07")
    assert m == [("2026-09-08", "2026-09-30"), ("2026-10-01", "2026-10-07")]
    assert _months("2026-12-15", "2027-01-02") == [("2026-12-15", "2026-12-31"), ("2027-01-01", "2027-01-02")]


def test_cockpit_order_buckets_reconcile_counts_and_values():
    from cockpit import order_buckets
    mk = lambda k, out, v, g=None: {"order_key": k, "outcome": out, "order_date": "2026-09-10", "realized_value": v,  # noqa: E731
                                    "full_value": v, "gross": g if g is not None else v, "discounts": 0, "value_source": "shopify", "shipment_ids": []}
    led = [mk("1", "delivered", 100, 120), mk("2", "in_transit", 50), mk("3", "rto", 70), mk("4", "cancelled", 30),
           mk("5", "pending", 20), mk("6", "not_dispatched", 10)]
    b = order_buckets(led, "2026-09-01", "2026-09-30")
    assert b["orders"] == 6 and b["count_reconciles"] and b["value_reconciles"]
    assert b["shipped"] == {"orders": 3, "value": 220.0}
    assert b["buckets"]["unshipped"]["orders"] == 2 and b["buckets"]["unshipped"]["value"] == 30
    assert b["gross_order_value"] == 300 and b["net_order_value"] == 280


def test_rolling_last_30_is_30_days_ending_today():
    from datetime import date
    from cockpit import rolling_last_30
    assert rolling_last_30(date(2026, 10, 7)) == ("2026-09-08", "2026-10-07")


def test_cod_as_of_respects_remittance_date():
    from cod_reconciliation import as_of_split
    s = [{"lc_delivered_date": "2026-09-25", "sr_order_total": 500, "remittance_status": "Remittance success", "remittance_date": "2026-10-03"},
         {"lc_delivered_date": "2026-09-10", "sr_order_total": 300, "remittance_status": "Remittance success", "remittance_date": "2026-09-20"},
         {"lc_delivered_date": "2026-10-02", "sr_order_total": 200, "remittance_status": None}]
    sep = as_of_split(s, "2026-09-30")
    assert [x["sr_order_total"] for x in sep["pending"]] == [500] and [x["sr_order_total"] for x in sep["remitted"]] == [300]
    now = as_of_split(s, "2026-10-07")
    assert [x["sr_order_total"] for x in now["pending"]] == [200] and len(now["remitted"]) == 2


def test_cod_compare_residual_zero_and_categories_from_data():
    from cod_reconciliation import compare
    ours = [{"awb_number": "A1", "sr_order_total": 100}, {"awb_number": "A2", "sr_order_total": 200}, {"awb_number": "A3", "sr_order_total": 50}]
    rep = [{"awb": "A1", "status": "pending", "cod_amount": 90}, {"awb": "A2", "status": "remitted", "cod_amount": 200},
           {"awb": "B9", "status": "pending", "cod_amount": 70}]
    c = compare(ours, rep, {"A1": {}, "A2": {}, "A3": {}})
    assert c["ours"] == 350 and c["shiprocket"] == 160 and c["difference"] == 190
    assert c["fully_explained"] and c["unexplained"] == 0
    assert set(c["categories"]) == {"both_pending_amount_diff", "ours_pending_sr_remitted", "ours_pending_not_in_report", "sr_pending_unknown_awb"}


def test_cod_column_mapping_keeps_unknown_raw():
    from cod_reconciliation import map_columns
    m = map_columns(["AWB Number", "Order ID", "COD Amount", "Remittance Date", "UTR", "Status", "Early COD Charges", "Foo"])
    assert m["awb"] == "AWB Number" and m["cod_amount"] == "COD Amount" and m["utr"] == "UTR"
    assert m["deductions"] == ["Early COD Charges"] and m["unmapped"] == ["Foo"]
