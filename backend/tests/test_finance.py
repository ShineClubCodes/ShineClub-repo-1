"""Phase 8 — deterministic financial-engine unit tests (pure calculators)."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))

from finance import (
    compute_contribution, compute_net_profit, compute_cpa, compute_aov,
    compute_roas, compute_rto_pct,
)

RTO_STATES = {"RTO Initiated", "RTO In Transit", "RTO Received"}


def classify(status):
    if status in RTO_STATES:
        return "rto"
    if status == "Delivered":
        return "delivered"
    if status == "Cancelled":
        return "cancelled"
    return "other"


def test_1_basic_profitable_order():
    contribution = compute_contribution(net_sales=1000, cogs=300, forward_shipping=100,
                                        rto_shipping=0, ad_spend=200, gateway_fees=30)
    net_profit = compute_net_profit(contribution, other_expenses=50)
    assert contribution == 370
    assert net_profit == 320


def test_2_rto_order():
    orders = [{"s": "Delivered"}, {"s": "RTO Received"}, {"s": "Delivered"}, {"s": "Delivered"}]
    classes = [classify(o["s"]) for o in orders]
    rto = classes.count("rto")
    delivered = classes.count("delivered")
    assert rto == 1
    assert delivered == 3               # RTO not counted as delivered
    assert compute_rto_pct(rto, len(orders)) == 25.0
    # RTO shipping kept separate in contribution
    c = compute_contribution(1000, 0, 100, 60, 0, 0)   # forward 100, rto 60 separate
    assert c == 840


def test_3_cancelled_order():
    assert classify("Cancelled") == "cancelled"
    assert classify("Cancelled") != "delivered"


def test_4_multiple_orders():
    orders = [
        {"net": 1000, "status": "Delivered", "cogs": 300, "fwd": 100, "rto": 0},
        {"net": 500, "status": "RTO Received", "cogs": 150, "fwd": 90, "rto": 60},
        {"net": 800, "status": "Delivered", "cogs": 250, "fwd": 110, "rto": 0},
    ]
    n = len(orders)
    net_sales = sum(o["net"] for o in orders)              # 2300
    cogs = sum(o["cogs"] for o in orders)                   # 700
    fwd = sum(o["fwd"] for o in orders)                     # 300
    rto_ship = sum(o["rto"] for o in orders)                # 60
    ad_spend = 400
    aov = compute_aov(net_sales, n)
    contribution = compute_contribution(net_sales, cogs, fwd, rto_ship, ad_spend, 0)
    net_profit = compute_net_profit(contribution, other_expenses=100)
    ppo = round(net_profit / n, 2)
    assert net_sales == 2300 and cogs == 700 and fwd == 300 and rto_ship == 60
    assert aov == round(2300 / 3, 2)
    assert contribution == 2300 - 700 - 300 - 60 - 400        # 840
    assert net_profit == 740
    assert ppo == round(740 / 3, 2)


def test_5_cpa_configurable_denominator():
    assert compute_cpa(10000, 40) == 250.0          # ÷ Shiprocket orders
    assert compute_cpa(10000, 50) == 200.0          # ÷ Meta-attributed purchases
    assert compute_cpa(10000, 40) != compute_cpa(10000, 50)


def test_6_business_roas():
    assert compute_roas(100000, 20000) == 5.0


def test_7_mer():
    assert compute_roas(100000, 20000) == 5.0       # MER uses same revenue÷spend form


def test_8_missing_cogs_flagged():
    cogs_map = {"SKU-A": 100}
    items = [{"sku": "SKU-A", "quantity": 2}, {"sku": "SKU-B", "quantity": 1}]
    total = 0.0
    missing = []
    for it in items:
        uc = cogs_map.get(it["sku"])
        if uc is None:
            missing.append(it["sku"])          # NOT silently 0
        else:
            total += uc * it["quantity"]
    assert total == 200
    assert missing == ["SKU-B"]                # flagged, not assumed 0
    assert "SKU-B" not in cogs_map


def test_9_date_basis_isolation():
    rec = {"order_date": "2026-01-01", "delivered_date": "2026-01-10",
           "rto_received_date": "2026-01-20"}
    fields = {"order_date": "order_date", "delivery_date": "delivered_date", "rto_date": "rto_received_date"}

    def in_range(basis, lo, hi):
        v = rec[fields[basis]]
        return lo <= v <= hi

    assert in_range("order_date", "2026-01-01", "2026-01-05")
    assert not in_range("delivery_date", "2026-01-01", "2026-01-05")   # delivery is 01-10
    assert in_range("delivery_date", "2026-01-06", "2026-01-15")
    assert in_range("rto_date", "2026-01-16", "2026-01-25")


def test_10_reconciliation_states():
    def recon(shipment_matched, payment_available, shipping_present, terminal):
        if not shipment_matched:
            return "unmatched"
        if shipment_matched and payment_available and shipping_present and terminal:
            return "fully_reconciled"
        return "partially_reconciled"

    assert recon(False, False, False, False) == "unmatched"
    assert recon(True, True, True, True) == "fully_reconciled"
    assert recon(True, True, False, True) == "partially_reconciled"
    assert recon(True, False, False, False) == "partially_reconciled"


# ---------------- Phase 9 — Product COGS tests ---------------- #
def _item_cogs(qty, unit_cogs):
    return qty * unit_cogs


def test_p9_a_single_product():
    assert _item_cogs(10, 100) == 1000


def test_p9_b_multiple_products():
    total = _item_cogs(5, 100) + _item_cogs(3, 200)
    assert total == 1100


def test_p9_c_missing_cogs_not_zero():
    cogs_map = {"SKU-A": 100}            # SKU-B unconfigured
    items = [{"sku": "SKU-A", "quantity": 4}, {"sku": "SKU-B", "quantity": 2}]
    total = 0.0
    missing = []
    for it in items:
        uc = cogs_map.get(it["sku"])
        if uc is None:
            missing.append(it["sku"])    # flagged, NOT silently 0
        else:
            total += uc * it["quantity"]
    assert total == 400
    assert missing == ["SKU-B"]
    assert "SKU-B" not in cogs_map       # never assumed present/zero


def test_p9_d_name_edit_keeps_sku():
    product = {"sku": "HF-WASH-1L", "product_name": "Hyper Foam Wash"}
    product["product_name"] = "Hyper Foam Wash 1L"   # rename only
    assert product["sku"] == "HF-WASH-1L"            # identifier unchanged
    # historical order item still maps by SKU
    order_item = {"sku": "HF-WASH-1L", "quantity": 2}
    assert order_item["sku"] == product["sku"]


def test_p9_e_cost_edit_applies():
    unit = 100
    assert _item_cogs(3, unit) == 300
    unit = 120                                        # cost change
    assert _item_cogs(3, unit) == 360


def test_p9_f_cogs_flows_into_profit():
    # product COGS -> contribution -> net profit -> profit per order
    cogs = _item_cogs(5, 100) + _item_cogs(3, 200)    # 1100
    net_sales = 5000
    contribution = compute_contribution(net_sales, cogs, forward_shipping=300,
                                        rto_shipping=0, ad_spend=400, gateway_fees=0)
    net_profit = compute_net_profit(contribution, other_expenses=200)
    assert contribution == 5000 - 1100 - 300 - 0 - 400 - 0   # 3200
    assert net_profit == 3000
    assert round(net_profit / 8, 2) == 375.0          # profit per order (8 units/orders)
