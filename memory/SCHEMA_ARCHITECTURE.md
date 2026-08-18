# ShineClub BI & Profitability — Database Architecture

This document explains the schema **before** any integrations or dashboards are
built. The goal is a robust, source-agnostic data model that can later ingest
Shopify, Shiprocket, Razorpay, Meta Ads and manual/Excel data and reconcile them
into true daily/weekly/monthly profitability.

## 1. Core design principles

1. **Preserve external identity.** Every externally-sourced record stores:
   - `source_system` — where it came from (`shopify`, `shiprocket`, `razorpay`,
     `meta_ads`, `manual`, `excel`).
   - `external_id` — its original primary key in that system (never overwritten).
   This guarantees idempotent re-syncs (`upsert` on `source_system + external_id`)
   and full traceability back to the source.

2. **Shopify Order ID is the canonical cross-system key.** Orders, order items,
   payments, refunds and shipments all carry `shopify_order_id`. That single key
   lets us join a Razorpay payment, a Shiprocket shipment and a Shopify order
   even though each originates in a different system.

3. **Graceful fallback when the key is missing.** Not every record will arrive
   with a clean Shopify Order ID (e.g. a COD payment recorded only in Shiprocket,
   or a manual Excel row). Every order-linked record therefore also carries:
   - `match_status` — `matched` | `fallback` | `partial` | `unmatched`
   - `match_method` — `exact_shopify_id` | `fallback_phone_amount` |
     `fallback_email_date` | `manual`
   A future reconciliation job first tries the exact Shopify ID; if absent it
   falls back to `customer_phone + amount + date-window` or
   `customer_email + date`, records the method + a `match_confidence`, and flags
   anything still unmatched for manual review.

4. **Money & time conventions.** All amounts are floats in **INR**. All
   timestamps are **ISO-8601 strings** (UTC). Dates for aggregation are
   `YYYY-MM-DD` strings.

5. **Mongo id handling.** Every document maps Mongo `_id` → `id` (string) via a
   shared `BaseDocument`. APIs never return raw `ObjectId`.

## 2. Collections & key fields

| # | Collection | Purpose | External keys | Cross-system key |
|---|------------|---------|---------------|------------------|
| 1 | `users` | Internal team auth (JWT) | — | — |
| 2 | `orders` | Shopify orders (revenue source of truth) | `external_id` | `shopify_order_id` |
| 3 | `order_items` | Line items with COGS snapshot | `external_id` | `shopify_order_id` + `order_id` |
| 4 | `products` | Catalog + cost/selling price | `external_id`, `shopify_variant_id` | — |
| 5 | `payments` | Razorpay/COD payments + fees | `external_id` | `shopify_order_id` + `order_id` |
| 6 | `refunds` | Refunds / chargebacks | `external_id` | `shopify_order_id` |
| 7 | `shipments` | Shiprocket fulfilment, RTO, ship cost | `external_id` | `shopify_order_id` |
| 8 | `ad_spend` | Meta ad spend (by date/campaign) | `external_id` | — (joined by `date`) |
| 9 | `expenses` | Manual/Excel operating expenses | `external_id` | — (joined by `date`) |
| 10 | `settlements` | Actual bank credit from gateway | `external_id`, `utr` | via `payment_ids` |
| 11 | `reconciliation_records` | One row per order joining all systems | — | `shopify_order_id` |
| 12 | `daily_summaries` | Rolled-up P&L per day | — | `date` |
| 13 | `sync_logs` | Integration run audit trail | — | — |

## 3. Relationships

```
products 1───* order_items *───1 orders
                                   │  (shopify_order_id / order_id)
                 ┌─────────────────┼─────────────────┐
              payments          shipments          refunds
                 │                                     
             settlements (payment_ids[])              
                                   │
                    reconciliation_records  (one per order, links payment_ids,
                                             shipment_ids, refund_ids, settlement_ids)
                                   │
                          daily_summaries  (aggregated by date)
                                   ▲
                 ad_spend / expenses (joined into the day's P&L by date)
```

- **orders → order_items**: one-to-many. Items snapshot `unit_cost` (COGS at
  order time) so historical profit stays correct even if product cost changes.
- **orders ↔ payments / shipments / refunds**: linked by both `order_id`
  (internal FK) and `shopify_order_id` (cross-system). Both are stored so a
  record can be attached even before we know the internal `order_id`.
- **payments → settlements**: a settlement references the `payment_ids` it paid
  out, reconciling "captured" money against "money actually in the bank".
- **reconciliation_records**: the heart of the model — exactly one per order,
  aggregating linked payment/shipment/refund/settlement ids plus computed
  `order_revenue`, `collected_amount`, `gateway_fees`, `product_cost`,
  `shipping_cost`, `rto_cost`, `refund_amount`, `net_profit`, a list of
  `discrepancies`, and the `match_status`/`match_method`/`match_confidence`.
- **daily_summaries**: pre-aggregated per-day P&L (revenue, COGS, shipping, RTO,
  gateway fees, ad spend, expenses, refunds → gross/net profit, ROAS). Ad spend
  and expenses roll in by `date`.

## 4. True profit formula (how the schema supports it)

```
Net revenue      = Σ order.subtotal - discounts        (excl. RTO/cancelled)
Gross profit     = Net revenue - COGS - shipping - RTO cost - gateway fees - refunds
Net profit       = Gross profit - ad spend - other expenses
ROAS             = Net revenue / ad spend
```

Every input above has a dedicated, source-traceable field, so the number can be
audited back to the originating Shopify/Razorpay/Shiprocket/Meta record.

## 5. Reconciliation fallback flow (to be implemented later)

1. Match by `shopify_order_id` (exact) → `match_method = exact_shopify_id`,
   `confidence = 1.0`.
2. Else match by `customer_phone + amount + date±2d` →
   `fallback_phone_amount`, `confidence ≈ 0.75`.
3. Else match by `customer_email + date` → `fallback_email_date`.
4. Else `match_status = unmatched` and surfaced for manual linking.

The seeded sample includes order **#1006 with a deliberately missing Shopify
Order ID** to exercise this fallback path.

## 6. Indexes

- `users.email` (unique), `daily_summaries.date` (unique)
- `shopify_order_id` and `source_system` on every business collection
- `orders.external_id`, TTL on `password_reset_tokens.expires_at`

## 7. Out of scope (by request)

External API integrations, AI features and a complex dashboard are intentionally
**not** built yet. This phase delivers the schema, CRUD APIs, seeded sample data
and a minimal UI to verify the data model.
