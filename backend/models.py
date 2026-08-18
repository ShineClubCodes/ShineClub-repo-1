"""Pydantic models for the ShineClub BI / profitability data model.

Design notes
------------
* Every externally-sourced record preserves `source_system` + `external_id`
  (its original identity in the origin system).
* `shopify_order_id` is the canonical cross-system reconciliation key. It is
  stored on every order-linked record so payments, shipments and refunds can be
  joined back to a Shopify order even though they come from different systems.
* When an exact Shopify Order ID is not available, records keep `match_status`
  ("matched" | "fallback" | "partial" | "unmatched") and `match_method`
  (e.g. "exact_shopify_id", "fallback_phone_amount") so a later reconciliation
  job can attempt fuzzy matching and flag anything still unmatched.
* All monetary values are floats in INR. All timestamps are ISO-8601 strings.
"""
from __future__ import annotations

from typing import Optional, List, Annotated

from pydantic import BaseModel, Field, ConfigDict, BeforeValidator


def _coerce_str(v):
    return str(v) if v is not None else v


PyObjectId = Annotated[str, BeforeValidator(_coerce_str)]


class BaseDocument(BaseModel):
    """Base for all stored documents. Maps Mongo `_id` -> `id` string."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    id: Optional[PyObjectId] = Field(default=None, alias="_id")
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    raw_payload: Optional[dict] = None  # original source payload for debugging/reconciliation

    @classmethod
    def from_mongo(cls, doc):
        if not doc:
            return None
        return cls(**doc)


# --------------------------------------------------------------------------- #
# 1. Users
# --------------------------------------------------------------------------- #
class UserPublic(BaseDocument):
    email: str
    name: Optional[str] = None
    role: str = "member"  # admin | member


# --------------------------------------------------------------------------- #
# 4. Products
# --------------------------------------------------------------------------- #
class ProductBase(BaseModel):
    source_system: str = "shopify"
    external_id: Optional[str] = None          # Shopify product id
    shopify_product_id: Optional[str] = None
    shopify_variant_id: Optional[str] = None
    sku: Optional[str] = None
    name: str
    variant_title: Optional[str] = None
    cost_price: float = 0.0                     # COGS per unit (INR)
    selling_price: float = 0.0
    hsn_code: Optional[str] = None
    weight_grams: Optional[float] = None
    status: str = "active"                      # active | archived


class Product(BaseDocument, ProductBase):
    pass


# --------------------------------------------------------------------------- #
# 2. Orders
# --------------------------------------------------------------------------- #
class OrderBase(BaseModel):
    source_system: str = "shopify"
    external_id: Optional[str] = None           # original Shopify order id
    shopify_order_id: Optional[str] = None      # canonical reconciliation key
    order_number: Optional[str] = None          # e.g. #1001
    customer_name: Optional[str] = None
    customer_email: Optional[str] = None
    customer_phone: Optional[str] = None
    financial_status: str = "pending"           # paid|pending|refunded|partially_refunded|voided
    fulfillment_status: str = "unfulfilled"     # fulfilled|unfulfilled|partial|rto
    order_status: str = "open"                  # open|closed|cancelled
    is_cod: bool = False
    payment_gateway: Optional[str] = None       # razorpay|cod|manual
    currency: str = "INR"
    subtotal: float = 0.0
    total_discount: float = 0.0
    total_tax: float = 0.0
    shipping_charged: float = 0.0
    total_amount: float = 0.0
    placed_at: Optional[str] = None
    match_status: str = "unmatched"
    match_method: Optional[str] = None


class Order(BaseDocument, OrderBase):
    pass


# --------------------------------------------------------------------------- #
# 3. Order items
# --------------------------------------------------------------------------- #
class OrderItemBase(BaseModel):
    order_id: Optional[str] = None              # FK -> orders.id
    shopify_order_id: Optional[str] = None
    source_system: str = "shopify"
    external_id: Optional[str] = None           # Shopify line item id
    product_id: Optional[str] = None            # FK -> products.id (nullable)
    sku: Optional[str] = None
    product_name: str
    variant_title: Optional[str] = None
    quantity: int = 1
    unit_price: float = 0.0
    unit_cost: float = 0.0                       # COGS snapshot at order time
    discount: float = 0.0
    tax: float = 0.0
    line_total: float = 0.0


class OrderItem(BaseDocument, OrderItemBase):
    pass


# --------------------------------------------------------------------------- #
# 5. Payments
# --------------------------------------------------------------------------- #
class PaymentBase(BaseModel):
    source_system: str = "razorpay"
    external_id: Optional[str] = None           # Razorpay payment id
    shopify_order_id: Optional[str] = None
    order_id: Optional[str] = None
    gateway_order_id: Optional[str] = None       # Razorpay order id
    payment_gateway: str = "razorpay"
    method: Optional[str] = None                 # upi|card|netbanking|cod|wallet
    amount: float = 0.0
    fee: float = 0.0                             # gateway fee
    tax_on_fee: float = 0.0
    net_amount: float = 0.0                      # amount - fee - tax_on_fee
    status: str = "captured"                     # captured|authorized|failed|refunded
    captured_at: Optional[str] = None
    match_status: str = "unmatched"
    match_method: Optional[str] = None


class Payment(BaseDocument, PaymentBase):
    pass


# --------------------------------------------------------------------------- #
# 6. Refunds
# --------------------------------------------------------------------------- #
class RefundBase(BaseModel):
    source_system: str = "razorpay"
    external_id: Optional[str] = None
    shopify_order_id: Optional[str] = None
    order_id: Optional[str] = None
    payment_id: Optional[str] = None
    amount: float = 0.0
    refund_type: str = "refund"                  # refund|rto|chargeback
    reason: Optional[str] = None
    status: str = "processed"                     # processed|pending|failed
    refunded_at: Optional[str] = None
    match_status: str = "unmatched"
    match_method: Optional[str] = None


class Refund(BaseDocument, RefundBase):
    pass


# --------------------------------------------------------------------------- #
# 7. Shipments
# --------------------------------------------------------------------------- #
class ShipmentBase(BaseModel):
    source_system: str = "shiprocket"
    external_id: Optional[str] = None            # Shiprocket shipment id
    shopify_order_id: Optional[str] = None
    order_id: Optional[str] = None
    awb_code: Optional[str] = None
    courier: Optional[str] = None
    status: str = "in_transit"                   # delivered|rto|in_transit|lost|cancelled
    is_rto: bool = False
    forward_charge: float = 0.0
    rto_charge: float = 0.0
    cod_charge: float = 0.0
    total_shipping_cost: float = 0.0
    weight_grams: Optional[float] = None
    shipped_at: Optional[str] = None
    delivered_at: Optional[str] = None
    rto_at: Optional[str] = None
    match_status: str = "unmatched"
    match_method: Optional[str] = None


class Shipment(BaseDocument, ShipmentBase):
    pass


# --------------------------------------------------------------------------- #
# 8. Advertising spend
# --------------------------------------------------------------------------- #
class AdSpendBase(BaseModel):
    source_system: str = "meta_ads"
    external_id: Optional[str] = None            # campaign / adset / ad id
    level: str = "campaign"                      # account|campaign|adset|ad
    campaign_name: Optional[str] = None
    adset_name: Optional[str] = None
    ad_name: Optional[str] = None
    date: Optional[str] = None                   # spend date YYYY-MM-DD
    spend: float = 0.0
    impressions: int = 0
    clicks: int = 0
    purchases: int = 0
    purchase_value: float = 0.0                  # platform-attributed revenue
    currency: str = "INR"


class AdSpend(BaseDocument, AdSpendBase):
    pass


# --------------------------------------------------------------------------- #
# 9. Expenses
# --------------------------------------------------------------------------- #
class ExpenseBase(BaseModel):
    source_system: str = "manual"                # manual|excel
    external_id: Optional[str] = None
    category: str = "other"                      # salary|rent|software|packaging|logistics|marketing|misc|other
    description: Optional[str] = None
    vendor: Optional[str] = None
    amount: float = 0.0
    expense_date: Optional[str] = None
    is_recurring: bool = False
    recurrence: Optional[str] = None             # weekly|monthly|yearly
    created_by: Optional[str] = None             # user id
    is_deleted: bool = False                     # soft delete (row removed from sheet)
    sheet_row: Optional[int] = None              # source row number (Google Sheets)
    last_synced_at: Optional[str] = None


class Expense(BaseDocument, ExpenseBase):
    pass


# --------------------------------------------------------------------------- #
# 10. Settlements (actual money credited to bank by the gateway)
# --------------------------------------------------------------------------- #
class SettlementBase(BaseModel):
    source_system: str = "razorpay"
    external_id: Optional[str] = None            # settlement id
    utr: Optional[str] = None                    # bank UTR
    amount: float = 0.0                          # gross settled
    fees: float = 0.0
    tax: float = 0.0
    net_amount: float = 0.0                      # actual bank credit
    status: str = "processed"
    settled_at: Optional[str] = None
    payment_ids: List[str] = []                  # payments covered by this settlement
    payment_count: int = 0


class Settlement(BaseDocument, SettlementBase):
    pass


# --------------------------------------------------------------------------- #
# 11. Reconciliation records (one per Shopify order, joins all systems)
# --------------------------------------------------------------------------- #
class ReconciliationRecordBase(BaseModel):
    shopify_order_id: Optional[str] = None
    order_id: Optional[str] = None
    reconciliation_date: Optional[str] = None
    payment_ids: List[str] = []
    shipment_ids: List[str] = []
    refund_ids: List[str] = []
    settlement_ids: List[str] = []
    match_status: str = "unmatched"              # matched|partial|unmatched
    match_method: Optional[str] = None           # exact_shopify_id|fallback_phone_amount|fallback_email_date|manual
    match_confidence: float = 0.0                # 0.0 - 1.0
    order_revenue: float = 0.0
    collected_amount: float = 0.0
    gateway_fees: float = 0.0
    product_cost: float = 0.0
    shipping_cost: float = 0.0
    rto_cost: float = 0.0
    refund_amount: float = 0.0
    net_profit: float = 0.0
    discrepancies: List[dict] = []               # [{type, expected, actual, amount}]
    is_reconciled: bool = False
    notes: Optional[str] = None
    reconciled_by: Optional[str] = None


class ReconciliationRecord(BaseDocument, ReconciliationRecordBase):
    pass


# --------------------------------------------------------------------------- #
# 12. Daily financial summaries
# --------------------------------------------------------------------------- #
class DailySummaryBase(BaseModel):
    date: str                                    # YYYY-MM-DD (unique)
    orders_count: int = 0
    gross_revenue: float = 0.0
    net_revenue: float = 0.0
    cod_revenue: float = 0.0
    prepaid_revenue: float = 0.0
    total_discounts: float = 0.0
    total_tax: float = 0.0
    product_cost: float = 0.0                    # COGS
    shipping_cost: float = 0.0
    rto_cost: float = 0.0
    gateway_fees: float = 0.0
    ad_spend: float = 0.0
    other_expenses: float = 0.0
    refunds: float = 0.0
    gross_profit: float = 0.0
    net_profit: float = 0.0
    roas: float = 0.0
    reconciled_orders: int = 0
    unreconciled_orders: int = 0


class DailySummary(BaseDocument, DailySummaryBase):
    pass


# --------------------------------------------------------------------------- #
# 13. Integration sync logs
# --------------------------------------------------------------------------- #
class SyncLogBase(BaseModel):
    source_system: str = "shopify"               # shopify|shiprocket|razorpay|meta_ads|excel
    sync_type: str = "incremental"               # full|incremental|manual|webhook
    entity: str = "orders"
    status: str = "success"                      # running|success|failed|partial
    records_processed: int = 0
    records_fetched: int = 0
    records_created: int = 0
    records_updated: int = 0
    records_deleted: int = 0
    records_failed: int = 0
    errors: List[str] = []
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    duration_ms: Optional[int] = None
    cursor: Optional[str] = None                 # incremental sync cursor
    error_message: Optional[str] = None
    triggered_by: Optional[str] = None


class SyncLog(BaseDocument, SyncLogBase):
    pass
