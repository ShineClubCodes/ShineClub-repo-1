"""COD handling-fee accounting tests.

Verifies the Shiprocket COD handling FEE (shipments.cod_fee ← charges.cod_charges)
is deducted ONCE in Contribution, is NOT the gross customer COD, and is NOT part
of the shipping total (no double counting).
"""
import sys
sys.path.insert(0, "/app/backend")
from finance import compute_contribution, compute_net_profit
from shipping import aggregate_shipping

S, E = "2026-01-01", "2026-12-31"


def test_cod_fee_deducted_once_in_contribution():
    # Net 1000, cod handling fee 50 → contribution reduced by exactly 50
    without = compute_contribution(1000, 100, 200, 30, 300, 0.0, 0.0)
    with_cod = compute_contribution(1000, 100, 200, 30, 300, 50.0, 0.0)
    assert round(without - with_cod, 2) == 50.0


def test_cod_fee_not_double_counted_with_gateway():
    c = compute_contribution(1000, 0, 0, 0, 0, 40.0, 10.0)  # cod 40 + gateway 10
    assert c == 950.0                                       # 1000 - 40 - 10, each once


def test_cod_fee_separate_from_shipping_total():
    ships = [
        {"forward_freight": 100.0, "rto_freight": 0.0, "cod_fee": 40.0, "is_rto": False, "matched": True, "has_actual_charges": True},
        {"forward_freight": 120.0, "rto_freight": 50.0, "cod_fee": 45.0, "is_rto": True, "matched": True, "has_actual_charges": True},
    ]
    r = aggregate_shipping(ships, S, E)
    # shipping total excludes COD; COD reported separately
    assert r["total_shipping"] == 270.0            # 100+120+50
    assert r["cod_charges"] == 85.0                # 40+45, NOT in total
    # contribution deducts forward+rto+cod exactly once each
    c = compute_contribution(1000, 0, r["forward_shipping"], r["rto_shipping"], 0, r["cod_charges"], 0)
    assert c == round(1000 - 220 - 50 - 85, 2)     # forward 220, rto 50, cod 85


def test_gross_customer_cod_is_not_a_cost():
    # Gross COD collected (huge, e.g. order values) must NEVER enter contribution.
    handling_fee = 85.0
    gross_cod = 295346.0
    c = compute_contribution(1000, 0, 0, 0, 0, handling_fee, 0)
    assert c == 915.0                              # only the fee, not the gross collection
    assert c != round(1000 - gross_cod, 2)


def test_net_profit_after_cod():
    c = compute_contribution(1000, 100, 200, 30, 300, 50.0, 0.0)   # = 320
    assert c == 320.0
    assert compute_net_profit(c, 20) == 300.0
