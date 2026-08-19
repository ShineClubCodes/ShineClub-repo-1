# ShineClub BI & Profitability — PRD

## Original problem statement
Internal BI & profitability dashboard for e-commerce brand ShineClub. Will
eventually connect Shopify, Shiprocket, Razorpay, Meta Ads and Excel/manual
expenses to determine true daily/weekly/monthly performance by reconciling
orders, payments, fulfilment, ad spend, product/shipping costs, refunds, RTO
and expenses. Phase 1: design robust DB architecture + schema first — no
external integrations, no AI, no complex dashboard yet.

## User choices
- Auth: JWT custom (email + password)
- Scale: single brand, INR only
- Deliverable: schema doc + implemented models & CRUD APIs + seeded sample data + simple verification UI
- Seed mock data: yes
- Reconciliation fallback: both (attempt fallback keys, then flag unmatched)

## Architecture
- Backend: FastAPI + Motor (MongoDB). Modular: database.py, models.py (BaseDocument + 13 models), auth.py (JWT httpOnly cookies), crud.py (generic CRUD factory over ENTITIES registry), seed.py, server.py (indexes + startup seed + /api/stats/overview).
- Frontend: React + shadcn/ui + react-query. AuthContext, Login, Dashboard (Overview KPIs + per-collection tables driven by config/entities.js).
- Schema doc: /app/memory/SCHEMA_ARCHITECTURE.md

## Data model (13 collections)
users, orders, order_items, products, payments, refunds, shipments, ad_spend,
expenses, settlements, reconciliation_records, daily_summaries, sync_logs.
Every external record keeps source_system + external_id; shopify_order_id is the
cross-system reconciliation key; match_status/match_method/match_confidence
support fallback matching (order #1006 seeded with missing Shopify ID).

## Implemented (2026-06)
- JWT auth (login/me/logout/refresh/forgot/reset, brute-force lockout, admin seed)
- 13 Pydantic models with ObjectId->id mapping (BaseDocument)
- Generic CRUD (list/get/create/update/delete) for 12 business entities, all auth-protected, with shopify_order_id & source_system filters
- /api/stats/overview (counts, period totals, daily summaries, unmatched count)
- Idempotent sample data seeding (6 orders incl. 1 RTO + 1 fallback-matched)
- Verification UI: login + overview + per-entity tables
- Indexes: unique users.email & daily_summaries.date, shopify_order_id + source_system on all business collections, TTL on reset tokens
- Google Sheets → Expenses sync (secure OAuth): 3-legged OAuth (encrypted tokens), sheet config, historical + incremental sync, duplicate protection (partial unique index on source_system+external_id), edited-row detection (row_hash), soft-delete of removed rows, sync logs, Integrations UI panel. Live connection requires GOOGLE_CLIENT_ID/SECRET env.
- Tested: 35/35 backend + full frontend E2E; Sheets reconciliation logic unit-verified

## Expense Tracker rebuild (2026-08) — Google Sheets removed
- Removed ALL Google Sheets/OAuth expense functionality (backend module, routers, env vars, frontend page, nav) per user request.
- Built a native AI-powered Expense Tracker (default view):
  - Two sources: company_account and partner_personal (paid_by Hamza/Abdullah, extensible via /api/partners).
  - AI auto-categorisation of descriptions into a fixed canonical category set (Emergent universal key, OpenAI gpt-5.4/gpt-5.4-mini) with deterministic keyword fallback; user can override category inline.
  - Excel/CSV import for both the company sheet (item text in Category col, Excel serial dates) and the two-partner sheet (per-partner ₹ columns → one record per partner column); AI re-normalises messy labels on import.
  - Stats: dashboard cards, category breakdown + chart, partner-contribution tracking with difference message (company money excluded), recurring detection, potential-duplicate flags.
  - AI Analysis report + AI Q&A chat grounded only in real data. Filters: source/partner + date ranges + search. Editable/deletable persistent table.
- Data model: expenses{date,description,amount,category,subcategory,source_type,paid_by,notes,ai_category,ai_confidence,expense_type,created_at,updated_at}; partners{name}.
- Tested: 24/24 backend + full frontend E2E, 100%. Sample files at /app/sample_data/.
- Import Replace Mode (2026-08): /api/expenses/import accepts mode=append|replace; replace drops previously-imported rows of the same sheet type (keyed on source_file, preserving manually-added rows) so re-uploads update instead of duplicating. UI checkbox "Replace existing imported rows".
- Monthly Trends (2026-08): /api/expenses/trends returns month-by-month Total/Marketing/Shipping/Inventory; UI shows a "Monthly Spend Trend" line chart. Both tested 100%.

## Data-access layer (2026-08)
- Added /app/backend/db_layer.py: generic async CRUD + idempotent `upsert_external(collection, source_system, external_id, data, raw_payload)` that inserts-or-updates (never duplicates), preserves created_at, updates raw_payload.
- Unique compound index (source_system, external_id) on products/orders/order_items/payments/refunds/shipments/ad_spend/settlements (partial where external_id is a string) — blocks duplicate imports across a source; same external_id allowed across different sources.
- raw_payload:dict stored on documents (BaseDocument) for debugging/reconciliation.
- Timestamps stored UTC (ISO); /app/backend/timeutils.py provides to_ist / to_ist_iso for Asia/Kolkata display (+05:30); db_layer.with_ist attaches *_ist copies.
- Sync-log lifecycle helpers start_sync/finish_sync; SyncLog gained records_processed + errors[]. 
- Tested: /app/backend/tests/test_db_layer.py — 7/7 pass (create, idempotent upsert, unique-index enforcement, cross-source allowed, CRUD, IST conversion, sync-log lifecycle). No integrations/dashboard/AI added.

## Business Dashboard v1 (2026-08) — mock data
- New default "Dashboard" view (`BusinessDashboard.jsx`) backed by `/api/dashboard` (mock service `dashboard.py`).
- Executive overview: 15 KPIs (revenue, orders, delivered, cancelled, rto, ad_spend, product_cost, shipping_cost, other_expenses, net_profit, profit_per_order, cpa, roas, rto_pct, cancellation_pct).
- Time controls: today, yesterday, last 7 days, this month, last month, custom range.
- Charts (recharts): revenue/orders/ad_spend/profit/cpa/rto_rate by day.
- Tables: orders, products, campaign performance, expenses.
- MOCK-only, deterministic (md5(date) seed); response includes mock:true. Architecture seam: swap `_day_metrics`/table builders in dashboard.py for real Mongo aggregations later without changing endpoint or UI. No AI, no external APIs.
- Tested: backend 7/7 + full frontend E2E, 100%.

## Business Dashboard v2 (2026-08) — REAL data (Phase 2)
- `dashboard.py` fully rewritten: mock removed, now aggregates REAL MongoDB data.
  - Orders (source_system=shopify): gross_revenue, refunds, net_revenue, orders count, fulfilled/unfulfilled, cancelled, refunded, aov, tax_collected, shipping_charged.
  - Expenses (Native AI Tracker): total_expenses + category buckets → ad_spend (Marketing & Advertising), shipping_cost (Shipping & Logistics), product_cost/COGS (Inventory / Raw Material), other_expenses.
  - net_profit = net_revenue − total_expenses. roas/cpa derived only when ad expense recorded.
  - Non-fabrication rule enforced: RTO, delivered, rto_pct always null → UI renders "Not recorded" (distinct from real 0). Sales KPIs null when no orders in range (has_orders gate); roas/cpa null when no ad spend (has_ad gate).
  - Daily series (real; zeros genuine): revenue, net_revenue, orders, refunds, expenses, ad_spend, profit.
  - Tables (real): orders (recent 50), product performance (from order_items), expense_categories, expenses.
  - Response: mock:false, shopify_connected, has_orders, not_recorded[]. Works before Shopify connect (expenses-only).
- Frontend `BusinessDashboard.jsx` rewritten: 20 KPI cards with fmt() showing "Not recorded" (italic muted) for null; Shopify-not-connected banner; ranges Today/Yesterday/Last 7/Last 30/This month/Last month/Custom; 6 charts; 4 real tables.
- Tested: backend 12/12 pytest + full frontend E2E, 100% (iteration_7.json). Cosmetic contrast + recharts warnings fixed.

## Shopify integration status (2026-08)
- `shopify_integration.py`: client_credentials token exchange (NO shpat_), Fernet-encrypted client_secret + access_token (server-side only), /connect /status /disconnect /sync /orders. Sync pulls Orders + Line Items + Products; fulfillment_status and refund (return) data captured from order payload; RTO stays "Not Available" until Shiprocket. Idempotent via db_layer.upsert_external.
- PENDING USER ACTION: live end-to-end sync test requires the user to enter their real Store Domain (.myshopify.com), Client ID and Client Secret in the Shopify UI page, then click Connect → Sync Now.

## Shopify sync 403 fix (2026-08)
- Diagnosed real-store sync failure: token valid (shop.json OK) but Shopify returned 403 "requires merchant approval for read_orders/read_products/read_customers scope". Root cause = Dev Dashboard app scopes not granted/approved by merchant (NOT a code bug).
- Code hardening: `_api_get` detects 403 → raises `ShopifyScopeError(scopes)`; `/sync` now returns HTTP 403 with actionable guidance (exact scopes + read_all_orders for >60-day orders + Protected Customer Data approval) instead of a silent 200/failed; config.status set to `scope_error` with `missing_scopes`.
- Products sync now paginated (was single 250-page). Incremental watermark (`last_synced_at`) only advances on success/partial (previously advanced on failure, making retries miss older orders).
- Frontend: red "Permission needed" badge + persistent scope-instructions banner (data-testid shopify-scope-error / shopify-scope-badge) listing missing scopes.
- USER ACTION REQUIRED to complete sync: enable Admin API scopes read_orders, read_products, read_customers, read_fulfillments, read_returns (+ read_all_orders for orders >60 days), approve Protected Customer Data, re-install/approve app, then Sync Now.

## Shopify webhooks (2026-08)
- Order mapping refactored into reusable `_map_order` / `_persist_order` (shared by sync + webhooks).
- Public receiver `POST /api/shopify/webhook`: HMAC-SHA256 verified with app secret (401 on bad sig); handles orders/create, orders/updated, orders/fulfilled, orders/cancelled (upsert order+line items) and refunds/create (refetches order). Verified end-to-end: bad HMAC → 401, valid HMAC → order persisted.
- `POST /api/shopify/webhooks/register` (idempotent) + `GET /api/shopify/webhooks`. Topics: orders/create, orders/updated, orders/fulfilled, orders/cancelled, refunds/create. Address derived from FRONTEND_URL + /api/shopify/webhook.
- Auto-registers webhooks after a successful/partial sync (scopes guaranteed at that point). Manual "Register Webhooks" button in UI; both surface the same clean scope-guidance (403) when read_orders isn't granted yet.
- Frontend: Real-time Webhooks card (data-testid shopify-webhooks-card, shopify-register-webhooks) showing registered topics as badges.
- Note: order webhook topics require read_orders scope — they register automatically once the user grants scopes and runs Sync.

## Shopify scope diagnosis + token robustness + privacy (2026-08)
- ROOT CAUSE proven: even after re-minting a fresh client_credentials token, the token's `scope` is EMPTY ("") and both REST (`403 requires merchant approval for read_orders`) and GraphQL (`Access denied for orders field`) are denied. So NO API/GraphQL workaround exists — the token has zero permissions. Per Shopify: adding scopes in config is insufficient; the app VERSION must be RELEASED with the scopes and the INSTALL updated/re-installed, then the token picks them up. (For a merchant's own custom app, Protected Customer Data is auto-available — the blocker is purely the released-version/install scope grant.)
- Token robustness: client_credentials tokens are short-lived. Added `_get_valid_token(cfg)` that re-exchanges before expiry (stores token_expires_at + granted_scopes); used by sync + all webhook calls. New `POST /api/shopify/refresh` re-mints the token and reports granted_scopes + has_order_access with actionable guidance. `/status` now returns granted_scopes + has_order_access.
- Privacy: `_map_order` no longer stores customer PII (name/email/phone set to None) — order financials only (id, number, dates, totals, discounts, tax, shipping, quantities, line items, fulfillment, refunds). Removed the Customer column from the Shopify orders UI.
- Frontend: scope-error banner rewritten with the real 3-step fix + "Refresh Permissions" button (data-testid shopify-refresh / shopify-refresh-btn) showing currently granted scopes.




- ShineClub owner/ops (admin): view reconciled data, verify schema correctness

## Sync/billing/margin/alerts + PII fix (2026-08)
- Confirmed Shiprocket account holds 369 orders total (orders meta.total=369) — not 500+. Re-sync imported all 369 (idempotent, 0 dupes).
- Freight: extended capture to freight_charges/freight/rto_freight but account returns 0.00 on all freight fields → shipping shown as N/A with checked-fields note. Also confirmed /shipments & /orders/show expose freight_description only (no numeric amount for this account); settlement endpoints 404.
- PRIVACY FIX: raw_payload was storing customer PII (customer_*/billing_*/phone/address/pincode/geo). Added recursive _strip_pii() on all upserts + webhook; re-migrated all 369 (0 PII keys remain).
- Added KPI net_margin_after_charges (Net Revenue − Shipping − Expenses, labelled not-true-profit).
- Added RTO alerts: dashboard `alerts[]` + `rto_threshold` param (default 20%, min 5 orders) flags couriers & products over threshold; red alerts panel in UI.
- Verified via curl+screenshot: order_count 369, net_margin ₹97,686, alerts (Amazon 25.9%, Blue Dart 21.4%, DTDC 20%, Hyper Foam 22.2%).

## Executive dashboard v3 — Shiprocket authoritative (2026-08)
- Verified data availability against live account: AVAILABLE = order value (`total`), discount, per-item products (name/sku/qty/price/net_total/discount), payment_method, COD flag, status, courier, AWB, delivered/RTO dates. NOT AVAILABLE (returned null + labelled): forward/RTO freight (shipments.cost/shipping_charges/cod_charges/other_charges all "0.00"), settlement (/orders/processing/cod-remittance + /account/details/statements = 404).
- `/api/dashboard` now returns comprehensive real analytics: executive KPIs, revenue-by-status, money-flow (received vs to-be-received vs total order value; COD/prepaid splits), shipping (N/A with note), RTO analytics (rate, by courier, by value-range), courier performance, product analytics (units/revenue/AOV/RTO%), fulfilment %, daily series (revenue/orders/delivered/rto/received/pending). `/dashboard/costs?group=day|week|month` unchanged.
- Shiprocket endpoints added: `/orders/{id}` detail (items + tracking events, no PII), `/orders.csv` export, `/status` extended (order_count, last_sync_log stats, last_webhook_at). Webhook records last_webhook_at.
- Order model enriched: items[] (non-PII), cod_charges/other_charges. Fixed net_total (list payload lacks it → price*qty−discount). Re-migrated 368 orders in place.
- Frontend: BusinessDashboard rebuilt into sections (Executive/Revenue/Money Flow/Shipping/RTO/Courier/Product/Fulfilment/Sync Status) with expanded date filters (Today→All Time+Custom). Orders table: gross/discount/net/received/pending cols, sort, CSV export, status filters, clickable order-detail modal. Shipping cost cols show N/A.
- Verified via curl+screenshot: 368 orders, gross ₹3,58,945, RTO 10.3%, money received ₹1,92,661/pending ₹93,706, products & couriers populated. NOTE: only 368 orders imported (user expects 500+) — a re-sync may pull more; shipping/settlement genuinely unavailable via API.

## Payment + Money/Shipping panels (2026-08)
- Fixed payment=0: Shiprocket has no `sub_total`; order value is in `total`. Also parsed Shiprocket's human date format ("19 Jul 2026, 10:41 AM") + `created_at` fallback to ISO (order_date was null → dashboard filtered everything out). Re-migrated all 368 existing orders in place (no re-sync).
- New fields on orders: payment, payment_method (cod/prepaid), payment_status, is_cod, forward_shipping_charge, rto_charge. Orders "Subtotal" column renamed "Payment".
- Dashboard KPIs added: money_received (prepaid non-cancelled + COD delivered), money_to_be_received (COD in-flight), forward_shipping, rto_charge, total_shipping. New Money panel + Shipping Costs panel with Day/Week/Month toggle via `GET /api/dashboard/costs?group=day|week|month`.
- KNOWN LIMIT: forward/RTO shipping charges = ₹0 because Shiprocket's orders API does not return freight (`shipping_charges`/`cost` empty). Real charges require the Shiprocket billing/passbook API — fields+panels are ready for it.
- Webhook moved to neutral path `/api/hooks/fulfilment` (Shiprocket blocks URLs containing shiprocket/sr/kr/kartrocket).
- Verified via curl + screenshot: 368 orders, gross ₹3,58,945, RTO rate 10.3%, money received ₹1,92,661 / to-be ₹93,706, costs grouping day/week/month.

## Shopify → Shiprocket migration (2026-08)
- Shopify FULLY removed: deleted backend `shopify_integration.py`, frontend `ShopifyIntegration.jsx`, nav item, dashboard references, seeded Shopify orders/order_items, and `shopify_config`. `seed_sample_data` no longer runs (no mock/seed order data).
- Shiprocket is the SINGLE source of truth (`backend/shiprocket_integration.py`, `/api/shiprocket/*`): API-user email+password → bearer token (~240h, Fernet-encrypted, auto re-login); `/connect /status /disconnect /sync (bg full pagination) /sync/progress /orders /webhook (x-api-key)`. Order model has NO customer/PII (external_order_id, shiprocket_order_id, order_date, subtotal, quantity=sum(units), discount, net_revenue, original+normalized status, courier, awb, shipped/delivered/rto dates, rto_status). Idempotent upsert. Status normalized into dashboard categories; background tracking enrichment → `shipment_events`.
- Dashboard rewritten for Shiprocket: Sales + Expenses + Fulfilment buckets + RTO (total/initiated/in-transit/received/rate). "Not recorded" for unavailable; date filters Today→All Time+custom.
- Self-tested: bad-cred connect→400, webhook bad token→401/404, UI renders, nav-shopify gone. LIVE 500+ import acceptance test PENDING user's real Shiprocket API credentials (entered via UI).

## Backlog (later phases)
- P0: Shopify/Razorpay/Shiprocket/Meta ingestion + upsert on (source_system, external_id); reconciliation engine implementing the fallback flow
- P1: charts/dashboard for daily/weekly/monthly P&L, ROAS/NC-ROAS
- P2: AI insights/anomaly detection; role-based team access; alerts on unmatched records

## Actual Shiprocket billing + RTO/Shipment cost (2026-08) — shipments authoritative
- BREAKTHROUGH: `/orders` API returns 0.00 freight (old "N/A"); the **`/shipments` API carries ACTUAL charges** and is more complete (954 shipments vs 372 orders exposed). Proven live against the account.
- New authoritative `shipments` collection (954 docs, PII-stripped, idempotent upsert on (source_system, external_id)). Each shipment: status, is_rto, courier (via matched order), products, zone, applied/charged weight, forward_freight (charges.charge_weight_amount), rto_freight (charges.charged_weight_amount_rto), cod_fee (charges.cod_charges), matched flag + order_value. Matching to orders by sr_order_id / AWB; UNMATCHED shipments still counted.
- `shiprocket_integration.py`: `_fetch_shipments`, `_map_charges`, `_map_shipment`, `_ship_date`, `_sync_charges` (stores all shipments + enriches matched orders). Runs inside main `/sync`. New: `POST /api/shiprocket/sync-charges` (bg), `GET /api/shiprocket/billing-status` (wallet, discrepancies, statement availability, 15-row FINANCIAL_SOURCE_MAP).
- `dashboard.py`: `_shipment_metrics(start,end)` aggregates the full shipments collection → Total Shipment Cost + RTO Cost + courier logistics. get_dashboard sources cost/RTO from shipments; revenue stays order-based; net_margin uses only matched-order charges (apples-to-apples). New: `GET /api/dashboard/rto-table` (per-shipment RTO cost, filters date/courier/product/rto_status, incl. unmatched) and `GET /api/dashboard/reconciliation` (live vs stored).
- Frontend BusinessDashboard: Total Shipment Cost panel, RTO Cost hero+grid, RtoCostTable (filters), Reconciliation table, Financial Data Source Map. Shiprocket page: Sync Billing button + real freight columns + detail modal (zone/weights/freight/COD).
- ACTUAL numbers (all-time): orders SR 372 / shipments SR 954 / RTO 165; forward freight ₹1,15,363; RTO freight ₹16,061; COD ₹28,905; total shipment cost ₹1,60,329; total RTO cost ₹37,749; avg shipment ₹168; avg RTO ₹229; matched 369 / unmatched 585.
- Not exposed by API (labelled N/A, never faked): VAS, freight-GST, NDR, fuel surcharge, statement/passbook ledger, settlement/COD-remittance list. Source map + `/app/memory/SHIPROCKET_FINANCIAL_SOURCE_MAP.md` document every field.
- No double counting: forward freight vs RTO return freight kept strictly separate; COD shown separately, NOT summed into Total RTO Cost.
- Tested: backend 9/9 pytest + full frontend E2E, 100% (iteration_8.json). PII verified absent across shipments/orders/dashboard/rto-table.

## One-click Full Sync (2026-08)
- "Sync Now" is the master action and ALWAYS runs a complete refresh (mode:full, idempotent): [1/5] Orders (/orders, paginated) → [2/5]+[3/5] Shipments & Billing (full /shipments dataset, actual freight/RTO/COD, unmatched kept) → [4/5] RTO & tracking (/courier/track statuses+events) → [5/5] Reconciliation recount.
- Phased progress messages + final summary: "Full Sync Complete — X orders, Y shipments (Z matched), N RTOs, billing updated." Partial-failure honesty (#18): per-component flags (orders/shipments/billing/tracking); if a component fails the summary says PARTIAL and names it while keeping successful components. Tracking is best-effort (statuses also from authoritative /shipments) so it's only flagged when >25% of track calls fail.
- Frontend: coloured progress bar (emerald/amber/red by status) + failed-components line; on sync completion, dashboard/rto-table/reconciliation/billing/orders queries are invalidated so the dashboard reads latest DB values. Separate "Sync Billing" button retained for charges-only refresh (optional).
- Validated live: full sync ran end-to-end, 373 orders / 955 shipments (373 matched) / 165 RTOs, idempotent (no duplicates on repeat), dashboard totals intact.

## Meta Ads integration (2026-08) — authoritative ad-spend source
- `meta_integration.py` (`/api/meta/*`): connect (validates Ad Account via Graph, encrypts token with Fernet(JWT_SECRET)), status, disconnect, settings (tax_rate, default 18% editable), sync (bg; `/act_<id>/insights` level=ad, time_increment=1, date_preset=maximum, full pagination, idempotent upsert on (source_system, external_id) in `meta_insights`), sync/progress, dashboard aggregation. App ID/Secret in backend `.env` (META_APP_ID/META_APP_SECRET/META_API_VERSION=v26.0). Read-only `ads_read`. No FB/IG user PII stored; token never returned to browser.
- Imports: account, campaigns, ad sets, ads, daily spend/impressions/reach/frequency/link_clicks/CTR/CPC/CPM/landing_page_views/Meta purchases (omni_purchase, no double-count)/purchase value.
- Tax accounting: Base Ad Spend (from Meta) + configurable tax% → Total Ad Cost; shown separately; Total Ad Cost used for CAC & True ROAS. Not double-taxed.
- Dashboard (Meta Ads page + nav-meta): Base/Tax/Total Ad Cost, Today/Week/Month/Last-Month spend, CPM/CPC/CTR/Meta-ROAS, campaign/adset/ad tables, daily spend chart. Meta-attributed purchases kept SEPARATE from Shiprocket orders (labelled). CAC = Total Ad Cost / Shiprocket orders; True ROAS = Shiprocket net revenue / Total Ad Cost.
- Live account: ShineClub India (INR). Base spend ₹1,62,718 · tax 18% ₹29,289 · Total Ad Cost ₹1,92,007 · 8 campaigns/18 adsets/25 ads · CAC ₹514.76 · True ROAS 1.89x.
- Shiprocket integration + Sync Now UNCHANGED. Tested: backend 14/14 + frontend E2E, 100% (iteration_9.json). Token/secret + PII security verified.
- PENDING (user said "do not implement until standalone Meta works"): make the main "Sync Now" also refresh Meta Ads together.

## Meta token-expiry alert + Phase 8 Financial Engine (2026-08)
- Meta token expiry: `/api/meta/status` returns token_expires_at/token_days_left/token_alert (null|expiring_soon(<7d)|expired) via Graph debug_token.
- `finance.py` (`/api/finance/*`): settings (bases: cpa/aov/order/roas/mer denominators, date_basis, deduct_discounts; historical_cpa_benchmark=250 DISPLAY-ONLY), cogs (SKU CRUD), gateway-fees (manual CRUD — NOT Razorpay), report, reconciliation-orders. Pure calculators unit-tested.
- Formulas (exact): Contribution = Net Sales − COGS − Forward − RTO − Advertising(Total Ad Cost) − Gateway Fees; Net Profit = Contribution − Other Operating Expenses. CPA = Meta base spend ÷ configurable denom (₹250 never hardcoded). Business ROAS = Shiprocket rev ÷ Meta spend; Meta ROAS = Meta value ÷ Meta spend (kept separate). MER = revenue ÷ Meta spend. AOV = Net Sales ÷ orders. Profit/Order = Net Profit ÷ orders.
- Sources: Shiprocket (orders/value/payments/shipping/RTO), Meta (ad spend/Total Ad Cost), internal (COGS/gateway/other expenses). Shopify & Razorpay EXCLUDED. Date basis explicit (order/delivery/rto), shown on every metric. Missing data flagged (COGS/gateway/shipping) — never silently zeroed to inflate profit; partial_incomplete flag + warnings.
- Reconciliation: Shiprocket-based per-order (matched/partially/fully/unmatched); fully requires shipment matched + payment + shipping cost + terminal status. Live: 214 fully, 159 partial, 0 unmatched (373 orders).
- Frontend Financials page (nav-finance): Dashboard (23 KPIs + waterfall + warnings + period presets + date-basis selector), Reconciliation table, Settings (bases + SKU COGS + gateway fees). Other Operating Expenses = existing Expenses.
- Live snapshot (all-time, order date): Gross/Net ₹3,63,840 · Orders 373 (176 delivered/34 cancelled/38 RTO 10.19%) · Payments recv ₹1,94,458 / pending ₹1,08,817 · Forward ₹46,381 / RTO ₹2,674 · Total Ad Cost ₹1,92,007 · CPA ₹436 · Biz ROAS 2.24x · Meta ROAS 5.11x · MER 2.24x · COGS ₹0 (PARTIAL, 370 SKUs unconfigured) · Gateway N/A · Other exp ₹2,62,308 · Contribution ₹1,22,778 · Net Profit −₹1,39,530.
- COGS & gateway_fees start EMPTY (flagged) — user enters real values. No invented data.
- Tested: 10/10 finance unit tests + 18 API integration tests + 14 frontend E2E = 100% (iteration_10.json). Regression: Shiprocket + Meta intact. One bug fixed (gateway-fees POST ObjectId serialization).

## Phase 9 — Products / COGS management (2026-08)
- `finance.py` GET /api/finance/products: discovers products from REAL Shiprocket order items (name/sku/quantity/net_total), merges cogs_config, returns per-product units_sold/revenue/unit_cogs/total_cogs/margin/margin%/cogs%/status/last_updated + name_variants flag + summary (total/with/missing COGS, units, total COGS). Search (name/sku/id) + sort (units/unit_cogs/total_cogs/name).
- POST /api/finance/cogs upserts by STABLE sku (identifier never changed on rename); product_name + optional unit_cogs (name-only allowed) + effective_date (structured for future cost-history versioning). DELETE /api/finance/cogs/{sku}.
- Mapping priority SKU → product_id → name (name-keyed flagged has_stable_id=false). `_cogs_map` skips null unit_cogs so unconfigured products are flagged, never silently ₹0. report() adds per-product cogs.breakdown.
- Discovered products (real): '1500' Twisted Loop 1200GSM Microfiber (563 u, ₹354,807), '48509743825137' DustLock Ceramic Duster, '48542738841841' GlideWash, '48395760664817' Hyper Foam Wash Premium Shampoo, name-keyed 'Shine & Dry Combo' (no SKU, flagged). Total 5 products / 622 units. All start COGS not-configured (flagged).
- Frontend Products page (nav-products): summary cards, incomplete-COGS banner, search, sort, table (edit per row), edit dialog (SKU disabled/stable, editable name + unit COGS). Saving invalidates the finance report so Financials use it immediately.
- COGS flows into Contribution/Net Profit/Profit-per-order via the Phase 8 report (single source; no duplication).
- Tests: 16/16 finance unit tests (incl. Phase 9 A–G) + 10/10 Phase 9 API tests + frontend E2E = 100% (iteration_11.json). Regression clean (Shiprocket ₹1,60,329 / ₹37,749 / 955 / 165; Meta intact). cogs_config starts empty — no invented data.

## Financial expense-classification bug fix (2026-06) — VERIFIED
- ROOT CAUSE: raw uploaded expense totals and stale `include_in_profit=true` flags could surface in the P&L/UI instead of category-gated operating expenses; profit was numeric even when Shopify Net Sales was missing.
- FIX: `finance.py` computes Other Operating Expenses ONLY from `classify_expense(...) == 'operating'` (i.e. category == ACTUAL_OPERATING_EXPENSE); stale `include_in_profit` flags ignored. Recharges (Shiprocket ₹19,500, Meta ₹1,13,041), inventory purchases (₹53,050), and uncategorized (₹2,33,452) are strictly excluded from P&L.
- Net Sales hard-locked to Shopify: `report()` ignores `net_sales_source` in settings; Contribution Profit / Net Profit / Profit per Order / waterfall are `null` (UI: N/A + INCOMPLETE data-quality warning) until Shopify Net Sales is set. No fallback to Shiprocket order totals.
- Frontend `FinancialDashboard.jsx` renders null amounts as N/A and consumes `r.other_expenses.amount` / `p.waterfall` from the API; stale ₹2,62,308 value gone.
- Verified end-to-end: 28/28 finance unit tests + API script + browser E2E = 100% backend/frontend (iteration_13.json, bug_verification_13.json). Other Operating Expenses = ₹3,465 with Shopify Net Sales unset; setting it recalculates numeric profit.
- Known minor (non-P&L): report `excluded_cash_movements` is date-filtered while `/api/finance/expenses` by_category shows full uploaded totals — cosmetic only, does not affect P&L.

## Phase 10 — Shopify Net Sales integration (2026-06) — VERIFIED
- Shopify added as the AUTHORITATIVE source for NET SALES ONLY. It does NOT import orders/products/COGS/shipping/payments/refunds/expenses — those stay Shiprocket/Meta/internal.
- `shopify_integration.py` (`/api/shopify/*`): connect/status/disconnect + `get_net_sales(start,end)`. Auth = merchant custom-app **client_credentials** (Client ID + API Secret → short-lived shpat_ token, auto re-minted before expiry via `_get_valid_token`; also accepts a static Admin API token). Domain/client_id/secret Fernet-encrypted (JWT_SECRET-derived), server-side only. No customer PII fetched (only financial/status fields).
- Net Sales = Σ `current_subtotal_price` over orders CREATED in the selected period (Shopify's own date basis, shop timezone) = Gross − Discounts − Returns, excl. tax & shipping. Timezone-aware (zoneinfo). REST Orders API with Link-header pagination (cap 200 pages). 15-min cache in `shopify_ns_cache` (busted on connect/disconnect; `?refresh=true` forces recompute).
- `finance.py` report() net-sales priority: (1) LIVE Shopify API for the exact period → (2) manual Shopify entry (`shopify_net_sales` setting) → (3) unavailable. NEVER falls back to Shiprocket. When unavailable → net_sales null, `net_sales_method='not_connected'/'scope_error'/'error'`, Contribution/Net Profit/Profit-per-order = null (UI 'Net Sales unavailable' + N/A), data_quality INCOMPLETE. Response adds `net_sales_method`, revenue.net_sales.{method,label,period,order_count,computed_at,error,unavailable_message}; sources.net_sales='Shopify (Net Sales only)', excluded=['Razorpay'] only.
- Frontend `FinancialDashboard.jsx` Settings: "Shopify Connection" card (fin-shopify-connect-card) with Connected/Not-connected badge, domain+client_id+secret connect form, disconnect, scope-error line; existing manual entry relabeled "Manual Net Sales fallback (Shopify)". Dashboard Net Sales KPI relabeled "Net Sales — Shopify" showing live-API/manual method or "Net Sales unavailable". Header now lists Shopify (Net Sales only).
- LIVE store connected: v50cde-7y.myshopify.com (ShineClub, INR, Asia/Kolkata), scopes read_all_orders,read_orders. Full-year 2026 Net Sales ≈ ₹758,958 / ~939 orders (drifts, live). Verified breakdown: Net Sales ₹758,958 − COGS ₹105,685 − Forward ₹46,381 − RTO ₹2,674 − Meta Ads ₹192,007 − Gateway ₹0 = Contribution ₹412,211; − Operating ₹3,465 = Net Profit ₹408,746. Recharges (Meta ₹98,541 / SR ₹500), inventory ₹53,050, uncategorized ₹106,752 all excluded from operating.
- Tested: 11/11 backend pytest + frontend E2E = 100% (iteration_14.json). Live/manual/unavailable + connect-validation + disconnect all verified; Shopify left connected. Advisory only: consider dedicated FERNET_KEY (JWT_SECRET rotation would invalidate stored token) and a truncation flag at the 200-page cap.

## Backlog after bug fix
- P2: Razorpay integration for accurate payment gateway fees (currently manual gateway-fees CRUD).
- P2: Weekly email digest (orders, net revenue, RTO rate, high-RTO alerts).

## Phase 11 — Shiprocket shipping-cost SINGLE SOURCE OF TRUTH (2026-06) — VERIFIED
- ROOT CAUSE of the reported discrepancy (Business ₹1,60,329/₹37,749 vs Financial ₹46,381/₹2,674): Business Dashboard aggregated the authoritative `shipments` collection (all 955, shipment_date) but bundled COD into the total and used round-trip RTO; Financial Dashboard used ORDER-LEVEL `forward_freight`/`rto_freight` present ONLY on matched orders — ignoring 582 unmatched shipments' ₹68,982 forward + ₹13,387 return freight — on order_date basis. 5 causes: different data subset, COD bundled, round-trip vs return-only RTO, shipment_date vs order_date, different RTO-rate denominators.
- FIX: new `/app/backend/shipping.py` = the ONE authoritative calculation. `compute_shipping(start,end)` → fetch shipments → pure `aggregate_shipping(ships,start,end)`. Sourced from the full `shipments` collection (ALL shipments incl. unmatched), SHIPMENT DATE basis. Forward Shipping = Σ forward_freight; RTO Shipping = Σ rto_freight (return leg); Total = Forward + RTO (reconciles, diff 0). COD = Σ cod_fee kept SEPARATE (not in total, not in P&L). rto_round_trip_cost = analytics only. Recharges/wallet top-ups can never leak (only reads shipments collection). Missing freight flagged PARTIAL (never ₹0); empty range → available=false + shipping_data_incomplete warning.
- Both `finance.py` report() and `dashboard.py` _shipment_metrics() now call compute_shipping (no separate formulas). Both responses expose `shipping_reconciliation` (total/forward/rto/difference/reconciled/cod_excluded/shipments_included/rto_shipments/missing/fields_used/date_basis). Business Dashboard `total_actual_shipment_cost` now = Forward+RTO (COD separate as `total_shipment_cost_with_cod`); `rto.total_rto_cost` = return-leg RTO (₹16,061) with `round_trip_cost` analytics separate.
- Frontend: FinancialDashboard adds "Shiprocket Shipping Reconciliation" card (fin-shipping-recon); forward/rto KPIs relabeled (Shipment Date). BusinessDashboard: "Total Shipping Cost (Fwd+RTO)" + "RTO Shipping" sections relabeled, COD shown separate, new ship-recon-grid, RTO hero shows return-leg (P&L) with round-trip as analytics.
- Live (2024-01-01..2026-12-31): Forward ₹1,15,363 · RTO ₹16,061 · Total ₹1,31,424 · COD ₹28,905 (separate) · 955 shipments (373 matched/582 unmatched) · 165 RTO · 162 missing-freight (PARTIAL). Both dashboards IDENTICAL. Contribution ₹3,30,741 / Net Profit ₹3,27,276 (Contribution dropped correctly since real shipping is ₹1,31,424, not the old undercounted ~₹49k). Shopify Net Sales, Meta Ads and COGS UNCHANGED.
- Tested: 11/11 shipping unit tests + 14/14 integration + frontend E2E = 25/25 (iteration_15.json). Reconciled diff = ₹0 in both endpoints.

## Phase 12 — COD handling fee in P&L + Financial Reconciliation (2026-06) — VERIFIED
- IDENTIFIED the ₹28,905 from actual data: `shipments.cod_fee` ← Shiprocket `/shipments` `charges.cod_charges` = per-shipment COD handling FEE charged BY Shiprocket TO the merchant (679 shipments, ₹26.70–₹71.27, median ₹46, avg ₹42.57; raw sample `cod_charges=47`). NOT gross customer COD (that = orders.payment where is_cod ≈ ₹2.3–2.95L, revenue money-flow).
- Per user rule, COD handling fee is a logistics/payment cost → deducted ONCE in Contribution. `compute_contribution(net_sales, cogs, forward, rto, ad, cod_fee=0.0, gateway_fees=0.0)` now subtracts cod_fee. Final: Contribution = Net Sales − COGS − Forward − RTO − Meta − COD handling fee − Gateway; Net Profit = Contribution − genuine Operating Expenses.
- report() sources cod_handling_fee = ship['cod_charges'] (authoritative shipping service; COD stays OUT of the shipping total → no double count). New response: `cod` {handling_fee vs customer_collection}, `financial_reconciliation` {per-Shiprocket-field mapping: forward_freight, rto_freight, cod_collection (NOT expense), cod_handling_fee (in Contribution once), shiprocket_recharge/meta_recharge/inventory_purchase (EXCLUDED), + date_basis map}. Waterfall adds a single 'COD Handling Fee' line between Advertising and Payment Gateway Fees.
- Frontend FinancialDashboard: new 'COD Handling Fee' KPI (fin-codfee) and 'Financial Reconciliation / Data Quality' card (fin-financial-recon) — a table mapping each Shiprocket field → meaning → P&L treatment → amount, plus a gross-customer-COD note.
- Live (2024-01-01..2026-12-31): Contribution ₹3,30,741 → ₹3,01,836 (drop = exactly ₹28,904.93), Net Profit ₹2,98,371. Gross customer COD ₹2,34,781 kept separate. Recharges (SR ₹500, Meta ₹98,541) + inventory ₹53,050 EXCLUDED. Shopify Net Sales, Meta, COGS, shipping service UNCHANGED.
- Tested: pytest 44/44 (test_cod_fee 5 + shipping 11 + finance 28) + frontend E2E, no issues (iteration_16.json). COD deducted exactly once, not double-counted; every transaction belongs to exactly one category.

## Phase 13 — Shopify↔Shiprocket ORDER-LEVEL reconciliation + Realized Net Sales (2026-06) — VERIFIED
- NEW `reconciliation.py`: matches Shopify order_number ↔ Shiprocket external_order_id (channel_order_id) per order; persists a mapping in `order_reconciliation` (Shopify id/date/gross/discounts/refunds/financial+fulfillment status/cancellation/SKU/qty + Shiprocket channel id/shipment id/status/shipped+delivered dates/RTO status+date/forward+RTO freight/COD handling fee/reconciliation_status). Pure `evaluate_order`/`build_reconciliation` (unit-tested) + `compute_reconciliation` (fetch+match+persist+15-min cache).
- Shopify `fetch_orders(start,end)` added (order-level financials, no PII).
- THREE distinct revenue metrics: Shopify Net Sales (aggregate), Shipped Sales (orders confirmed shipped by SR), Realized Net Sales (orders passing the CONFIGURABLE realized-sale rule, net of refunds). Rules registry: `delivered` (default), `shipped_excl_rto`, `ordered_excl_cancel` — settable via /api/recon/settings and shown prominently.
- Realized Net Sales is now the REVENUE BASIS of the profit engine (finance.report → get_realized_net_sales; net_sales_method='order_level_realized'; revenue.net_sales exposes shopify_net_sales/shipped_sales/realized_rule/difference_explained). Costs remain authoritative (shipping service, COD fee, COGS, Meta) — shipping & COD logic UNCHANGED. No Shiprocket fallback.
- API (prefix /recon to avoid the generic /reconciliation CRUD entity): GET /recon/settings, POST /recon/settings, GET /recon/summary (funnel + metrics + difference_explained), GET /recon/orders?status= (order-level rows).
- Frontend `Reconciliation.jsx` (nav 'Order Reconciliation'): 3 metric cards, configurable rule selector, 8-stage funnel (Shopify→Shiprocket→Matched→Shipped→Delivered→RTO→Cancelled→Refunded with ₹), difference-explained breakdown, click-through order table.
- Live (2024..2026): Shopify ₹7,59,857 (940) / Shipped ₹3,11,461 (312) / Realized ₹1,70,632 (176 delivered); Matched 373, RTO 38/₹36,530, Cancelled 131/₹649, Refunded 130; difference ₹5,89,225 (unmatched ≈₹4,22,271 — many Shopify orders never pushed to SR). Under 'delivered', Contribution/Net Profit go negative (realized-only revenue vs actual period costs) — expected & transparently explained.
- Tested: 63/63 (54 pytest incl. 10 reconciliation cases: delivered/cancelled/RTO/refunded/partial/pending/unmatched/3-metrics/2 alt rules + 9 e2e API) + frontend E2E, no functional issues (iteration_17.json). Shipping (fwd ₹1,15,363/rto ₹16,061/total ₹1,31,424, diff 0) & COD fee ₹28,905-once regression intact.

## Phase 14 — CRITICAL: Shiprocket authoritative SHIPMENT population (fix 373→955) (2026-06) — VERIFIED
- ROOT CAUSE: order population used `db.orders` (373 matched) and silently DROPPED the 582 unmatched shipments. Authoritative population lives in `db.shipments` (955, each with sr_order_id/shipment_id/normalized_status/shipment_date/order_value); db.orders only holds the 373 that carried order value.
- NEW `shipment_population.py`: pure `classify_shipment` + `build_population` (unit-tested) + `compute_population` (fetch ALL shipments by shipment_date, link to db.orders by sr_order_id/external_order_id, cache). EVERY shipment counted — matched or not; matching only enriches value. Shipped Orders = post-dispatch statuses (configurable DEFAULT_STATUS_MAP: Shipped/In Transit/Out for Delivery/Picked Up/Delivered/NDR/RTO*); RTO stays in Shipped. Value = shipment.order_value → linked order.order_value → else flagged 'Shipped — Financial Value Unavailable' (counted, NOT excluded).
- Metrics: Total Shipments, Shipped, Delivered, RTO, Cancelled-before-dispatch, Unshipped/Pending, Unmatched — reconcile (Total = Shipped + Cancelled + Pending + Other, identity checked). Separate sales: Shipped/Delivered/RTO/Cancelled. Data Quality reports shipped-with-value vs value-unavailable.
- API (prefix /recon/population): GET /summary, GET /shipments?bucket=|view=delivered|rto|recon_status=, GET/POST /status-map (configurable, cache-invalidating).
- Frontend: Reconciliation screen leads with authoritative population card + drill-down shipment table (Shipment ID/SR Order ID/Channel Order ID/AWB/Status/dates/Sales Value/Shopify Match/Fin.Value/Reconciliation). Business Dashboard gains a 'Shiprocket Order Population' strip (Total 955 not 373) + data-quality line.
- Live (2024..2026): Total 955-957, Shipped ~781, Delivered ~520, RTO ~165, Cancelled ~143, Pending ~28, Unmatched ~582; Shipped Sales ~₹3.07L (310 with value, 471 flagged unavailable). reconciles=true. Profitability/shipping/COD logic UNCHANGED (shipping fwd ₹1,15,363/rto ₹16,061/total ₹1,31,424, COD ₹28,905-once, order-level Realized Net Sales intact).
- Tested: pytest 62/62 (incl. unmatched-shipped-included, RTO-still-shipped, reconciles) + frontend E2E, iteration_18.json, no functional issues. Post-report fix: /shipments view=delivered(524)/view=rto(166) drill-down (buckets are exclusive; subsets filtered via is_delivered/is_rto) — verified via curl.

## Phase 15 — Shipped financial value reconciliation (Shopify+Shiprocket): 471→0 unavailable (2026-06) — VERIFIED
- ROOT CAUSE of 471 'Financial Value Unavailable': the 582 unmatched shipments had no channel_order_id/order_value (the /shipments payload lacks the channel order number).
- FIX: `enrich_values()` fetches each shipment's Shiprocket order via `/orders/show/{sr_order_id}` → persists `sr_channel_order_id` + `sr_order_total` (+ order_value if missing). Endpoints /recon/population/enrich (background) + /enrich/progress. Enriched 957/957 (0 fail after retry).
- `resolve_value()` reconciles BOTH sources per shipment: Shopify net_sales (via fetch_orders by channel_order_id) + Shiprocket order value; Shopify precedence; 25% tax/shipping tolerance → reconciled vs conflict; fallbacks (shopify_only/shiprocket_only); status 'unavailable' only if BOTH fail. `build_population()` dedups per order (channel_order_id / sr_order_id) so no value counted twice; emits `value_reconciliation` (shopify_only/shiprocket_only/reconciled/conflict/duplicate_suppressed/neither + value_from_shopify/shiprocket/reconciled).
- RESULT (live 2024..2026): shipped_financial_value_unavailable 471→0; 781/781 shipped have value (773 reconciled + 8 Shiprocket-only, 0 conflict, 0 neither); unmatched 582→17; Shipped Sales ≈ ₹7,33,934. Population 957 intact; RTO stays Shipped; cancelled-before-dispatch excluded.
- Frontend: 'Financial Value Reconciliation' panel (counts + value-by-source + '781/781 with value' + 'Re-run enrichment' btn); shipment table adds Value Used / Shopify ₹ / Shiprocket ₹ / Source columns.
- Regression intact: shipping (fwd ₹1,15,810/rto ₹16,288/total ₹1,32,099 live-drift, diff 0), COD fee ₹29,040-once, Realized Net Sales / profitability unchanged; no fabrication, no double count.
- Tested: bug_testing_agent VERIFIED (iteration_19.json) 781/781 valued, 0 unavailable; pytest 65/65 (incl. reconciled/shopify-only/shiprocket-only/no-double-count) + frontend E2E, no issues. Minor: enrich/progress shows total=0 on a re-run when nothing is missing (cosmetic).

## Phase 16 — Shipped Sales as SINGLE-SOURCE revenue everywhere + auto-enrich on sync (2026-06)
- `shipment_population.get_shipped_sales(start,end)` = authoritative Shipped Sales (reconciled shipment population). finance.py profitability now consumes it as the REVENUE BASIS (net_sales_method='shipped_sales_reconciled') instead of realized/aggregate. Contribution = Shipped Sales − COGS − Forward − RTO − Advertising − COD Handling Fee − Gateway; Net Profit = − Other Operating Expenses. Realized/Shopify-aggregate kept as secondary reference fields only.
- AUTO-ENRICH ON SYNC: after each Shiprocket full/charges sync (status success/partial), `enrich_values(only_missing=True)` runs and reconciliation_cache + shopify_ns_cache are cleared, so new shipments are valued and every dashboard rebuilds from fresh reconciled data automatically.
- Frontend: Financial Dashboard Net Sales KPI relabeled 'Net Sales — Shipped' (reconciled shipment population · N shipped). Business Dashboard + Order Reconciliation already consume the population service.
- Verified (curl + screenshot + pytest 44/44 relevant): net_sales_method=shipped_sales_reconciled, Shipped Sales ₹7,33,934 (781/781 valued), Contribution ₹3,70,813, Net Profit ₹3,60,418; shipping ₹1,15,811/₹16,288 (diff 0), COD ₹29,040 intact. NOTE: COGS shows ₹9,975 because cogs_config is EMPTY (0 rows) — 324 orders/2 SKUs flagged 'COGS missing' (data/config, configure in Products tab; not a code regression). testing_agent NOT run for the full app-wide audit (budget) — recommend a full pass.

## Phase 17 — GLOBAL authoritative expense classification + Other Operating Expenses (2026-06) — VERIFIED
- NEW `/app/backend/expense_classification.py` = the SINGLE source of truth for how every expense is treated in profit, dashboards, reports, charts and AI summaries. Buckets: operating (Other Operating Expense, the ONLY one in Net Profit), inventory (COGS), shipping (Shiprocket recharge/cost), meta (Meta/FB ad recharge), transfer (internal/capital movement — not an expense). Policy: every genuine business expense that is NOT inventory / shipping recharge / Meta recharge is Other Operating Expense; money that merely moved (PNB cash, partner capital, bank transfers) is a transfer (excluded). classify(desc, orig_category, notes, override) — description-first keyword rules (specific, so 'Courier charge'→operating, 'Naman video edit'→operating, 'Instagram promo'→operating, samples→operating; 'Shiprocket'/'shipping recharge'→shipping, 'Meta ad'/'Facebook ads'→meta, 'inventory'/'stock'/'raw material'→inventory). Manual override via stored `pnl_bucket`.
- Wired EVERYWHERE (no duplicate expense math): finance.report() other_expenses ← compute_operating; dashboard.get_dashboard operating_expenses + kpis.other_operating_expenses (net_margin_after_charges now uses operating, not raw total); expenses.stats returns pnl_buckets + cards.operating; AI analyze/chat prompts include pnl_buckets. New GET /api/finance/expense-audit (full audit: date|desc|amount|bucket|included|reason, by_bucket, by_source, transfers_excluded).
- Future/import expenses auto-classify (live via service using orig_category); manual override endpoint POST /api/finance/expenses/{id}/classify accepts operating|inventory|shipping|meta|transfer. Date filtering dynamic (respects selected range); undated startup partner expenses estimated to 2026-05-01 (date_estimated=true).
- One-time clean re-import (`reimport_expenses.py` from `/app/backend/data/shineclub_expenses.xlsx`) replaced 329 duplicate-import rows with 109 authoritative rows.
- VERIFIED totals: partner (user's 'Sheet 1') OOE = ₹7,260 (5 entries, EXACT match); company (user's 'Sheet 2') OOE = ₹28,168 (37 entries — matches user's 37-item list exactly). Combined = ₹35,428. NOTE: user expected company ₹39,168 but that mistakenly INCLUDED the ₹11,000 'Cash in PNB account' internal transfer (39,168 = 28,168 + 11,000). Per the user's own rule the PNB transfer is excluded, so the correct company OOE is ₹28,168 / combined ₹35,428.
- Frontend: FinancialDashboard new 'Other Operating Expenses — Classification Audit' card (fin-expense-audit) with bucket chips (respects period) + Settings expense card new bucket dropdown; BusinessDashboard 'Other Operating Expenses' stat (ship-ooe); ExpenseTracker 'Other Operating Exp. (P&L)' KPI (card-operating).
- Regression intact: Shipped Sales ₹7,33,934, shipping fwd/rto (diff 0), COD handling fee, COGS logic unchanged. Net Profit = Contribution − ₹35,428 OOE.
- Tested: testing_agent iteration_20.json — backend 8/8 (100%), frontend 100%, no critical/minor issues (only a pre-existing cosmetic recharts console warning).

## Phase 18 — Financial Dashboard uses AUTHORITATIVE shipment population (fix 373→781) (2026-06) — VERIFIED
- BUG: finance.report() computed Orders/Delivered/RTO/Cancelled and CPA/AOV/profit-per-order denominators from db.orders (373 matched subset) → showed Orders 373 / Delivered 176 / RTO 38, while Order Reconciliation used the authoritative shipment population (957/781/524/166). Two datasets, inconsistent KPIs.
- FIX: report() now sources ALL order/shipment-status KPIs from the SAME service as Order Reconciliation — `shipment_population.get_shipped_sales()` → `compute_population()`. n_orders = shipped_orders (781); delivered/rto/cancelled/pending/total_shipments/unmatched from population. RTO stays inside Shipped. CPA(Shipped)=Meta base ÷ 781, AOV(Shipped)=Shipped Sales ÷ 781, profit-per-order ÷ 781, RTO rate = rto/shipped. db.orders retained ONLY for COGS (item-level) + Shiprocket payment info + `matched_order_subset` (373, labelled). Fully dynamic — tracks the population after any sync; no hardcoded numbers.
- Frontend: FinancialDashboard KPI grid → Total Shipments (957), Shipped Orders (781), Delivered (524, 67%), RTO (166, 21.25%), Cancelled pre-dispatch (145), CPA (Shipped) ₹208, AOV (Shipped) ₹940; removed the 373-based "Gross Order Value" tile. BusinessDashboard executive relabeled 'Shipped Orders' (781) + 'RTO Rate (of shipped)' from the population service.
- Live (all-time): 957/781/524/166/145/31, unmatched 17. Regression intact: Shipped Sales ₹7,33,934, Net Profit ₹2,34,064.89, Other Operating Expenses ₹35,428, shipping/COD/COGS/Meta unchanged.
- Tested: testing_agent iteration_21.json — backend 6/6 (100%), frontend 100%; Financial Dashboard, Order Reconciliation and Business Dashboard all show the SAME unified counts; no stale 373/176/38. Only pre-existing cosmetic recharts console warnings.

## Phase 19 — Global data-integrity: ALL dashboards + integrations on ONE authoritative population (2026-06) — VERIFIED
- Extended the Phase-18 unification to the LAST stale consumers:
  * dashboard.py get_dashboard(): now calls shipment_population.get_shipped_sales() and overrides sm['rto'] (total=166, rate=21.25%, total_orders=781) + sets kpis total_orders/shipped_orders(781)/total_shipments(957)/rto_orders(166)/rto_rate(21.25)/delivered_rate(67.09)/aov(shipped 939.74)/matched_order_subset(373). Business Dashboard RTO analytics cards (rto-total-orders/rto-rate/rc-rate/rc-count) + AOV now authoritative (were 373/17.35%).
  * meta_integration.py /meta/dashboard: shiprocket_ref + CAC + True ROAS now use Shipped Orders (781) / Shipped Sales (733934) → CAC ₹245.85, True ROAS 3.82 (was ÷373).
  * meta_integration.py /meta/status: needs_reauth + token_alert now derived from the persisted failed sync message ("Session has expired") so the reconnect state shows without another sync. Historical Meta insights (227) never deleted (idempotent upsert). MetaAds.jsx renders 'Reconnect Meta required' banner (meta-reauth-banner/meta-reauth-token/meta-reconnect-btn) that reconnects + auto-syncs.
- Security: shiprocket /status no longer returns the raw webhook_token — only webhook_token_masked; new POST /shiprocket/rotate-webhook-token (returns new token once) + 'Rotate token' button. Treat previously-exposed token as compromised → rotate.
- Resilience: Shiprocket tracking is best-effort and NEVER writes db.shipments (authoritative population source), so a tracking failure cannot corrupt counts/financials; sync now persists cfg.tracking_sync {state: ok|stale} and the Shiprocket page shows a non-scary 'tracking stale, last-known retained' note. Sync summary leads with the shipment population ('957 shipments · 373 Shopify-matched · 584 unmatched') instead of '373 orders'.
- Shiprocket /status exposes total_shipments/matched_shipments/unmatched_shipments; ShiprocketIntegration.jsx shows '957 shipments · 373 Shopify-matched · 584 unmatched' (sr-population-line).
- Regression intact: Financial Dashboard 781/524/166, Shipped Sales 733934, Net Profit 234064.89, Other Operating Expenses 35428, CPA(shipped)≈208, AOV(shipped)≈940.
- Tested: bug_testing_agent iteration_23.json — verdict FIXED, backend 100%, frontend 100%, zero issues. (iteration_22 was the interim not_fixed run that surfaced the remaining /api/dashboard + /api/meta consumers.)
- ACTION FOR USER: (1) Reconnect Meta with a fresh access token (banner on Meta Ads page) to refresh ad-spend everywhere. (2) The old Shiprocket webhook token was exposed — click 'Rotate token' and update it in the Shiprocket panel.

## Phase 20 — Production live-sync architecture: ONE "SYNC ALL DATA" button (2026-06) — VERIFIED
- AUDIT finding: the historical framework was already production-shaped — idempotent upserts via db_layer.upsert_external (unique (source_system,external_id) + $setOnInsert → never duplicates), full /shipments population, status-change updates on the SAME record, post-sync value-enrichment + reconciliation-cache bust, tracking best-effort (never writes db.shipments), Meta reauth-safe (insights never deleted). GAPS: no single master orchestrator, no automated lifecycle tests.
- BUILT sync_orchestrator.py: POST /api/sync/all + GET /api/sync/all/progress. 11-step pipeline (Shopify→Shiprocket orders→shipments→tracking→billing→enrichment→reconciliation→Meta→expenses→recalculate→dashboard-refresh) reusing the EXISTING authoritative functions (shiprocket_integration._run_sync, meta_integration._run_sync, shipment_population.compute_population). Per-component status persisted in db.sync_state; _orch_lock prevents concurrent runs (409). Failure isolation: last-known-good preserved, component flagged, others continue. Meta expired → reauth_required (not failure).
- Frontend: green "Sync All Data" button on Business Dashboard (sync-all-btn) + live Sync Pipeline card (sync-all-pipeline, sync-step-*) polling every 1.5s; on finish invalidateQueries() refreshes EVERY panel automatically (no manual page refresh). Renders from server-running state too.
- Tests: tests/test_live_sync_lifecycle.py — 10 lifecycle tests (A–J) PASS: new shipment detection, status transitions In Transit→Delivered→RTO on the SAME record, RTO inside Shipped, cancelled-before-dispatch excluded, freight-arrives-later recalc, financial-value unavailable→enriched, unmatched-never-dropped, Shopify↔Shiprocket precedence, idempotent upsert (3 syncs → 1 doc). All 47 pure unit tests green.
- LIVE PROOF: triggered SYNC ALL end-to-end → completed "SYNC ALL complete — every dashboard is up to date". Population grew 781→789 shipped / 957→959 total from GENUINE new live orders (NOT duplication — unique index guarantees it). other_expenses stayed ₹35,428.
- Data hygiene: removed 110 duplicate expense rows re-imported during testing (company_expenses.xlsx/partner_expenses.xlsx); authoritative set = 109 rows from shineclub_expenses.xlsx (OOE ₹35,428).
- Tested: testing_agent iteration_24.json — backend 100%, frontend 100% (agent also hardened the pipeline-card to render from server-running state).
- PRODUCTION RISKS / NOTES: (1) Full sync tracking loop is per-shipment (~950 calls) → takes several minutes; acceptable (same as existing Sync Now), incremental cursor exists via last_synced_at but the button forces a full reconcile for safety. (2) Meta token must be reconnected by the user when expired (banner provided). (3) Shopify Net Sales is live-per-request (cache busted on sync), not stored locally. (4) For deploy: DB/secrets/webhook URLs come from env (FRONTEND_URL for webhook); rotate the exposed Shiprocket webhook token before go-live.

## Phase 21 — Meta Ads sync accuracy: include TODAY's spend (fix ₹1,995 discrepancy) (2026-06) — VERIFIED
- ROOT CAUSE (proven live, not hardcoded): meta_integration._run_sync() used Graph `/insights?date_preset=maximum`, which returns spend only THROUGH YESTERDAY in the ad-account timezone — it silently drops TODAY's partially-accumulated spend. Live proof: `date_preset=maximum` = ₹1,62,726.50 (2026-04-15→2026-08-18); explicit `time_range` through today = ₹1,64,810.04; the missing ₹2,083.54 was exactly TODAY (2026-08-19). Ad-level daily sum == account-level total (fully paginated) → no double-count, no under-count elsewhere.
- FIX: `_run_sync()` now builds an explicit `time_range` = {since = account created_time date, until = TODAY in the ad account's reporting timezone (Asia/Kolkata via `_today_in_tz`)} instead of date_preset=maximum. Idempotent upsert on external_id `account|ad_id|date` means re-syncs UPDATE today's row as spend accrues (never duplicate). Tracks records_fetched / inserted (result.upserted_id) / updated (modified_count). Uses Meta's authoritative `spend` field only (never reconstructed).
- AUTOMATED RECONCILIATION (#12): after upserts, fetches account-level `/insights` spend for the SAME window and compares to sum(db.meta_insights.spend); tolerance = max(₹1, 0.5% of API spend). Stores cfg['reconciliation'] {meta_api_spend, db_spend, records_fetched/inserted/updated, date_range, reconciled, discrepancy, checked_at}. On mismatch → sync status `reconcile_required` (honest, not silent stale). Exposed on GET /api/meta/status and GET /api/meta/dashboard.
- TAX ONCE: reconciliation compares BASE spend (never Base+18%). Tax_amount = base×rate; total_ad_cost = base+tax (unchanged).
- HONEST TOKEN STATUS: /status token-expiry now uses seconds_left (not days rounded to 0) so a token with <2.4h left is correctly `expiring_soon` (needs_reauth=false) instead of falsely `expired`. Added last_successful_sync_at.
- PROPAGATION: all consumers (finance.report advertising.base_ad_spend, dashboard.py, meta dashboard) already read db.meta_insights by date → the corrected today-inclusive spend flows into Contribution/Net Profit/CPA/CAC/ROAS automatically (one authoritative dataset).
- Frontend MetaAds.jsx: new 'Sync Reconciliation' card (meta-reconciliation-card) — Reconciled badge, Meta API spend vs Database spend, Discrepancy, Records fetched/inserted/updated, date range note. Sync message handles reconcile_required.
- RECONCILIATION (live at fix): Meta API ₹1,64,814.37 · DB/Base Ad Spend ₹1,64,812.70 · diff ₹1.67 (reconciled) · range 2026-04-15→2026-08-19 · act_1654990535644870 (ShineClub India, INR, Asia/Kolkata) · fully paginated · 231 fetched / 4 inserted (today) / 227 updated. Tax 18% ₹29,666 · Total Ad Cost ₹1,94,479. finance report base_ad_spend == ₹1,64,812.70.
- Tests: tests/test_meta_sync_lifecycle.py (6 mocked-Graph lifecycle A–J: today fetched, base==API, idempotent no-dup, today-increase-updates-same-row, reconcile_required on mismatch, expired-token preserves history) + tests/test_meta_sync_iter25.py (6 live) = 12/12. Shiprocket/shipment population/RTO/shipping/COD/COGS/expenses UNCHANGED.
- Tested: testing_agent iteration_25.json — backend 100% (12/12), frontend 100%, zero critical/minor. Note: OLD tests/test_meta_ads.py has stale pre-Phase-18/19 hardcoded numbers (unrelated to this fix).

## Phase 22 — Authoritative Product + COGS system (upgrade existing Product panel) (2026-06) — VERIFIED
- NEW `cogs_engine.py` = THE single source of truth for product discovery, COGS versioning, per-order-line applied-COGS snapshots and application to profitability. Consumed by finance.report, Business Dashboard, Product panel.
- AUTO-DISCOVERY: `discover_products()` scans the FULL shipment population line items → upserts a persistent `products` catalog (idempotent, keyed by stable SKU→product_id→normalized-name). NEVER writes unit_cogs. New SKUs appear automatically as COGS=Missing. Runs standalone (POST /api/finance/products/discover) and inside the master Sync orchestrator (new 'products' step).
- FULL-POPULATION LINE ITEMS: `shipment_population.enrich_values()` now persists real `line_items` (sku/name/qty/net_total) from Shiprocket `/orders/show` onto db.shipments — for MATCHED and UNMATCHED shipments. Confirmed the 582 unmatched shipments ARE mostly Twisted Loop 1200GSM Microfibre (SKU 500) via real data (not fabricated). 942/959 shipments now carry line items; the 17 that return no products are flagged (never faked) and still count fully in sales/RTO/population.
- MANUAL COGS ONLY: `set_cogs()` is the only mutation path. Shopify/Shiprocket/discovery/sync NEVER set or overwrite COGS. Effective-dated versions kept in cogs_config.history; `_pick_version(order_date)` = latest version with effective_date ≤ date (earliest applies to older orders so history is never uncosted).
- SNAPSHOT STABILITY: `apply_cogs(only_missing=True)` creates `order_line_cogs` snapshots (per shipment line) using the version effective at the line's date; existing snapshots are PRESERVED (changing today's COGS does NOT rewrite history). `recalculate_historical()` (POST /api/finance/cogs/recalculate) explicitly rebuilds all snapshots. Backfill: entering a SKU's COGS snapshots its historical lines automatically (no per-order editing).
- AUTHORITATIVE AGGREGATION: `get_cogs_for_period()` sums snapshot applied_cogs over the SAME shipped, de-duplicated population as Shipped Sales (0 duplicates in data → no double count). finance.report `cogs` block + Business Dashboard `cogs` kpi now BOTH source this (was: report used db.orders 374-subset; dashboard used an expense category — now unified). Missing COGS flagged (orders/units/sales affected), never ₹0.
- ENDPOINTS: GET /api/finance/products (catalog + period profitability: units/sales/unit_cogs/total_cogs/gross_profit/margin%/cogs_status/mapping_status), GET /api/finance/products/data-quality (lines/orders/units/sales affected by missing COGS), POST /api/finance/products/discover, POST /api/finance/products/{key}/map (merge/resolve conflict — SKU stays authoritative, re-points snapshots), POST /api/finance/cogs (versioned+backfill), POST /api/finance/cogs/recalculate.
- FRONTEND Products.jsx upgraded (no new page): 6 summary cards, COGS Data Quality card, table (Product/SKU/Source/Unit COGS inline/Units/Sales/Total COGS/Gross Profit/Margin%/COGS Set|Missing badge/Mapping/Synced/Edit), Discover Products + Recalculate Historical COGS buttons, edit dialog with effective-date, mapping/merge dialog for name-variants/conflicts.
- LIVE numbers (all-time, before user sets remaining COGS): 8 products discovered; COGS Set on 500/1500/48509743825137/48395760664817; COGS ~₹2.65L over 790 costed lines; missing on Microfiber variant SKUs (Z9RX1778525, G5T21781867, S42A1777563) + GlideWash = 7 lines / 13 units / ₹10,536 sales affected. Net Profit recomputes to reflect real full-population COGS. NOTE: Twisted Loop appears under multiple SKUs (500/1500/S42A…/Z9RX…/G5T2…) — flagged 'Variants'; merge via mapping UI if desired.
- REGRESSION intact: shipment cost/RTO cost, shipment population (957/781), Shipped Sales, shipping (diff 0), COD handling fee, Meta base spend, Other Operating Expenses ₹35,428 — all unchanged.
- Tested: testing_agent iteration_26.json — backend 11/11 (100%), frontend 100%, zero issues + tests/test_cogs_engine.py 4/4 pure unit tests. (Reset the tester's placeholder GlideWash COGS back to Missing for the user to enter the real value.)


## Phase 22b — Durable product merge + Twisted Loop consolidation (2026-06)
- Made product merges DURABLE: new `product_merges` collection {alias_sku → canonical_sku}; `cogs_engine._shipment_lines()` resolves every line SKU through this alias map at the single choke point, so discovery/analytics/COGS/report/dashboard all roll merged SKUs into the canonical product PERMANENTLY (survives re-sync — re-running discover creates 0 new). POST /api/finance/products/{key}/map now accepts `source_keys[]`, writes aliases, re-points snapshots, drops alias COGS config (canonical COGS applies to all), and rebuilds. POST /api/finance/products/{key}/unmerge reverses it.
- USER DECISION executed: merged Z9RX1778525 + G5T21781867 + S42A1777563 → canonical **SKU 1500 "Twisted Loop 1200GSM Microfiber" @ ₹185** (COGS unchanged, not estimated). **SKU 500 "Shine & Dry Combo" kept SEPARATE** (distinct product; mapping resolved to ok). Product identity uses SHIPROCKET line-item SKUs only — Shopify SKUs are fake placeholders and are NOT used for identity/matching/COGS (Shopify remains Net-Sales-only).
- Result: catalog 8 → 5 products; Twisted Loop 617 units @ ₹185 = ₹1,14,145; only GlideWash (48542738841841) remains COGS-missing (1 unit). Report COGS == Dashboard COGS = ₹1,95,801 (unified). Merge proven durable (re-discover created 0). Verified via curl + UI screenshot (5 rows).


## Phase 23 — Suggested-merge helper + AI Business Analyst (2026-06) — VERIFIED
- SUGGESTED MERGES: `cogs_engine.suggest_merges()` proposes likely-duplicate products (name-token Jaccard ≥0.5 or ≥2 shared product keywords) for the merchant to APPROVE — never auto-merges (safe for the 500-vs-1500 same-name combo case). GET /api/finance/products/suggested-merges. UI: 'products-suggested-merges' card on Products page with per-suggestion Merge / Keep-separate buttons.
- AI BUSINESS ANALYST (`ai_analyst.py`): grounded chatbot. `build_fact_pack()` runs REAL DB queries (finance.report this-month/last-month/yesterday/day-before, cogs_engine.product_analytics, meta dashboard by-campaign) + computes break_even_cpa = (Net Sales − COGS − Forward − RTO − COD − Gateway) ÷ Shipped Orders. Every NUMBER is injected from this verified pack; the LLM (emergentintegrations LlmChat, openai gpt-5.4, EMERGENT_LLM_KEY) may only use the facts, must flag incomplete data (cogs_complete=false, gateway not configured, net_sales_available=false) and never fabricate. Endpoints: POST /api/ai/analyst/chat (session_id multi-turn, persists to ai_chats), GET /api/ai/analyst/history, GET /api/ai/analyst/facts (transparency). Fact pack cached 60s; chat rows store question/answer only (no heavy snapshot). UI: new 'AI Analyst' nav (nav-ai) → AIAnalyst.jsx chat page with 8 suggested questions, 'Verified data only' badge.
- Verified live: break-even CPA answer ₹505.14 (this month) matched fact pack; AI correctly flagged COGS incomplete (1 order) + gateway ₹0.
- Tested: testing_agent iteration_27.json — backend 11/11 (100%), frontend 100%, zero functional issues. Non-blocking notes: pre-existing Recharts console warning; a duplicate 'Products' entry in the secondary entity nav (pre-existing, cosmetic).


## Phase 24 — Global UX/UI polish (Apple-caliber, presentation-only) (2026-06)
- STRICTLY presentation — NO backend/logic/schema/calculation/API/sync/COGS/profitability changes. Data safety guaranteed by construction: only 6 frontend presentation files changed (public/index.html, src/index.css, tailwind.config.js, components/ui/card.jsx, components/ui/sonner.jsx, pages/Dashboard.jsx layout). All KPI values verified identical post-change (COGS ₹1,95,801, Shipped Sales ₹7,42,424, 789 shipped, RTO 21.17%, Meta ₹1,64,833).
- TYPOGRAPHY (biggest uplift): Manrope for UI + JetBrains Mono for all financial figures/tabular data (font-mono & .tabular-nums globally remapped). Tighter heading letter-spacing; optimized rendering.
- GLOBAL CSS tokens: amber focus-visible ring everywhere (accessibility), amber text selection, refined thin unobtrusive scrollbars, prefers-reduced-motion support, `.skeleton` shimmer utility, `.animate-rise` subtle page entrance. Dark --ring set to amber (38 92% 50%).
- SURFACES: softer card shadow (shadow-sm) + transition; premium dark Sonner toasts (bg-#141821, border-white/10, amber action, backdrop-blur).
- MOBILE RESPONSIVENESS: sidebar is now a slide-in drawer on <md (hamburger toggle 'mobile-nav-toggle', backdrop 'mobile-nav-backdrop', auto-closes on nav select); sticky glass header; responsive header/main padding (p-4 md:p-8). Desktop layout unchanged (md:static md:translate-x-0). KPI grids already stack (grid-cols responsive).
- Verified via screenshots: Business Dashboard, Financial Engine, Products, AI Analyst, Meta Ads on desktop (1920) + mobile (390) — consistent premium look, compiles clean, no console errors, values unchanged.


## Phase 25 — Shiprocket panel-only Billing Uploads (2026-06) — self-tested
- NEW `shiprocket_billing.py` (router /api/shiprocket/billing): upload panel exports Shiprocket's API doesn't expose (Freight GST/tax invoice, COD remittance/settlement, passbook/statement ledger). POST /upload (multipart file + type), GET /uploads (+summary), DELETE /uploads/{id}. Parses CSV/XLSX with pandas + fuzzy column detection; idempotent (same type+filename replaces, different files accumulate); busts reconciliation_cache on change.
- INTEGRATION (safe defaults, no double-count): freight_gst → get_freight_gst() summed and subtracted in finance.report as its OWN 'Freight GST (uploaded)' waterfall line reducing Contribution & Net Profit (0 when nothing uploaded). cod_remittance → cash/reconciliation only (exposed as profitability.cod_remitted_uploaded; does NOT change profit). passbook → stored reference + credit/debit/net summary only (freight debits already counted from /shipments — never re-added).
- Frontend: `pages/BillingUploads.jsx` mounted on the Shiprocket page (when connected) — 3 upload tiles (billing-tile/input/upload-btn-{type}), summary (billing-summary), uploads list with delete (billing-upload-row/delete). Verified live: GST CSV parsed ₹630 → Contribution & Net Profit dropped exactly ₹630, freight_gst line = 630; COD file parsed ₹2,147 as cash-only (profit unchanged). Test uploads cleared afterward.
- Self-tested via curl + browser screenshot (not testing_agent). server.py registers billing_router.


## Phase 26 — Light Apple-inspired theme transformation (2026-06) — presentation only
- Inverted the app from dark to a premium LIGHT theme via a single global CSS override layer appended to src/index.css (unlayered rules beat Tailwind utilities), remapping the app's hardcoded dark tokens: page #0d0f14→#f4f5f7, cards #141821→#fff, surfaces #0f1219/#151821→#f1f2f5, borders white/x→slate/x, slate text scale→dark, and -300 semantic accents→readable -700 on white. Glass materials: sidebar (aside) + headers get translucent white + backdrop-blur; dialogs/popovers soft shadows; Recharts gridlines/axes/tooltip lightened; light scrollbars; white focus-ring offset. Kept amber brand accent + colored-button white text (untouched). Login.jsx hero switched to light gradient (Login.jsx is the only page file edited; everything else via the override layer).
- NO logic/data/API/calculation changes. Verified identical values (789 shipped, ₹3,67,288 net rev, ₹1,95,801 COGS) across Dashboard/Financials/Products/Login on desktop + mobile (glass drawer, stacked KPIs). Dark-mode capability not removed; light is now primary.
