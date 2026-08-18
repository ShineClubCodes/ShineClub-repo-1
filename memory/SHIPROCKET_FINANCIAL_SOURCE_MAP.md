# Shiprocket Financial Data — Source Map (proven live, Aug 2026)

API user: mohd.hamza110035@gmail.com · Base: https://apiv2.shiprocket.in/v1/external

## KEY FINDING
The `/orders` API returns `0.00` for all freight/charge fields (why the previous
build showed "N/A"). The **`/shipments` API** carries the ACTUAL per-shipment
billing `charges` block and is the authoritative logistics source. It is also more
complete than `/orders` (954 shipments vs 372 orders exposed to this API user).

## The /shipments `charges` block (actual, rate-card applied to charged weight)
| Charge field (our name) | /shipments charges.* | Notes |
|---|---|---|
| Forward freight | `charge_weight_amount` (fallback `applied_weight_amount`) | freight on courier-verified charged weight |
| RTO return freight | `charged_weight_amount_rto` (fallback `applied_weight_amount_rto`) | return-leg freight |
| COD fee | `cod_charges` | rate-card; typically waived on actual RTO |
| Zone | `zone` | z_a … z_e |
| Applied / charged weight | `applied_weight`, `charged_weight` | weight-discrepancy visibility |

Total shipment cost = forward freight + RTO return freight + COD fee (no double count).
Total RTO cost = forward freight on RTO + RTO return freight (COD shown separately, NOT summed).

## Availability map
| Field | Source | Status |
|---|---|---|
| Forward freight | /shipments charges.charge_weight_amount | AVAILABLE |
| RTO return freight | /shipments charges.charged_weight_amount_rto | AVAILABLE |
| COD charges | /shipments charges.cod_charges | AVAILABLE |
| Zone / applied+charged weight | /shipments charges.* | AVAILABLE |
| Weight discrepancy | /billing/discrepancy | AVAILABLE (empty — no active disputes) |
| Wallet balance | /account/details/wallet-balance | AVAILABLE (₹729.61) |
| COD remittance (per order) | /orders/show remittance_status/date/utr | AVAILABLE (no bulk list endpoint) |
| VAS charges | orders.other_charges / giftwrap_charges | NOT AVAILABLE (0.00) |
| GST/tax on freight | shipments.tax / orders.tax | NOT AVAILABLE (0.00) |
| NDR charges | — | NOT AVAILABLE (no field) |
| Fuel surcharge | — | NOT AVAILABLE (bundled in freight) |
| Statement/passbook ledger | /account/details/statement | ONLY wallet-balance row via API → EXPORT/REPORT |
| Settlement amounts | /orders/processing/cod-remittance | NOT AVAILABLE (404) → panel report |
| Adjustments/credits/debits | statement ledger | EXPORT/REPORT only |

## Endpoints probed
- 200: /account/details/wallet-balance, /account/details/statement (wallet row only),
  /shipments, /billing/discrepancy (empty)
- 404: /account/details, /billing, /passbook, /wallet/transactions,
  /orders/processing/cod-remittance, /account/details/statements, /settlements, /invoices

## Reconciliation (live)
Orders: SR 372 / dashboard 369. Shipments: SR 954 / dashboard 954. RTO: 165 / 165.
Full money-in/money-out (settlement) reconciliation NOT possible via API — use
Shiprocket panel → Billing → Passbook / COD Remittance export.
