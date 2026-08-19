"""Authoritative Shiprocket shipping-cost tests (single source of truth).

Covers the 10 required cases:
1 total shipping, 2 forward, 3 rto, 4 total=fwd+rto, 5 recharges excluded,
6 no duplicate charges, 7 same range identical numbers, 8 rto classification,
9 missing data flagged (not ₹0), 10 finance & business use same values.
"""
import sys
sys.path.insert(0, "/app/backend")
from shipping import aggregate_shipping

S, E = "2026-01-01", "2026-12-31"


def ship(fwd=None, rto=None, cod=None, is_rto=False, matched=True, has_charges=True):
    return {"forward_freight": fwd, "rto_freight": rto, "cod_fee": cod,
            "is_rto": is_rto, "matched": matched, "has_actual_charges": has_charges}


def _sample():
    # 3 forward-only, 2 RTO (forward + return), 1 unmatched forward, 1 missing-charges
    return [
        ship(fwd=100.0, rto=0.0, cod=10.0),
        ship(fwd=120.0, rto=0.0, cod=0.0),
        ship(fwd=90.0, rto=0.0, cod=15.0, matched=False),          # unmatched still counted
        ship(fwd=110.0, rto=55.0, cod=0.0, is_rto=True),           # RTO: fwd leg + return leg
        ship(fwd=130.0, rto=65.0, cod=0.0, is_rto=True),           # RTO
        ship(fwd=None, rto=None, cod=None, has_charges=False),     # missing charges
    ]


def test_1_total_shipping():
    r = aggregate_shipping(_sample(), S, E)
    # forward = 100+120+90+110+130 = 550 ; rto = 55+65 = 120 ; total = 670
    assert r["total_shipping"] == 670.0


def test_2_forward_shipping():
    r = aggregate_shipping(_sample(), S, E)
    assert r["forward_shipping"] == 550.0   # includes the unmatched shipment (90)


def test_3_rto_shipping():
    r = aggregate_shipping(_sample(), S, E)
    assert r["rto_shipping"] == 120.0       # Σ rto_freight (return leg only)


def test_4_total_equals_forward_plus_rto():
    r = aggregate_shipping(_sample(), S, E)
    assert r["total_shipping"] == round(r["forward_shipping"] + r["rto_shipping"], 2)
    assert r["reconciliation"]["difference_unreconciled"] == 0.0
    assert r["reconciliation"]["reconciled"] is True


def test_5_recharges_excluded():
    # A wallet recharge is NOT a shipment — it never appears in the shipments list.
    # Adding non-shipment noise (e.g. a recharge dict) must not change shipping cost.
    base = aggregate_shipping(_sample(), S, E)
    # aggregate only ever reads shipment charge fields; a recharge has none of them
    recharge = {"description": "Shiprocket wallet recharge", "amount": 19500}
    with_noise = aggregate_shipping(_sample() + [recharge], S, E)
    assert with_noise["forward_shipping"] == base["forward_shipping"]
    assert with_noise["rto_shipping"] == base["rto_shipping"]
    assert with_noise["total_shipping"] == base["total_shipping"]


def test_6_no_duplicate_charges():
    # Each shipment contributes forward once and (if RTO) return once — disjoint fields.
    r = aggregate_shipping(_sample(), S, E)
    # COD is separate and must NOT be inside the shipping total
    assert r["cod_charges"] == 25.0
    assert r["total_shipping"] == 670.0            # COD (25) not added
    assert r["total_shipping"] != round(r["total_shipping"] + r["cod_charges"], 2)


def test_7_same_range_identical():
    a = aggregate_shipping(_sample(), S, E)
    b = aggregate_shipping(_sample(), S, E)
    for k in ("forward_shipping", "rto_shipping", "total_shipping", "cod_charges"):
        assert a[k] == b[k]


def test_8_rto_classification():
    r = aggregate_shipping(_sample(), S, E)
    assert r["rto_shipments"] == 2
    # round-trip (analytics) = fwd legs of RTO (110+130) + returns (120) = 360
    assert r["rto_round_trip_cost"] == 360.0


def test_9_missing_data_flagged_not_zero():
    r = aggregate_shipping(_sample(), S, E)
    assert r["shipments_missing_charges"] == 1
    assert any(w["type"] == "shipping_partial" for w in r["warnings"])
    # empty dataset → unavailable, values None (NOT 0), incomplete warning
    empty = aggregate_shipping([], S, E)
    assert empty["available"] is False
    assert empty["forward_shipping"] is None and empty["total_shipping"] is None
    assert any(w["type"] == "shipping_data_incomplete" for w in empty["warnings"])


def test_10_single_source_reused():
    # finance.py and dashboard.py both import compute_shipping/aggregate_shipping.
    import finance, dashboard
    assert finance.compute_shipping.__module__ == "shipping"
    assert dashboard.compute_shipping.__module__ == "shipping"


def test_reconciliation_block_shape():
    r = aggregate_shipping(_sample(), S, E)
    rc = r["reconciliation"]
    for key in ("total_shipping_cost", "forward_shipping_cost", "rto_shipping_cost",
                "difference_unreconciled", "reconciled", "cod_charges_excluded",
                "shipments_included", "rto_shipments_included", "date_basis"):
        assert key in rc
    assert rc["date_basis"] == "Shipment Date"
