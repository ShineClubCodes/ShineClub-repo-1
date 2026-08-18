// Entity display config for the schema-verification UI.
// Each entry maps a backend CRUD endpoint to the columns worth showing.

export const ENTITY_GROUPS = [
  {
    group: "Sales",
    items: [
      {
        key: "orders",
        label: "Orders",
        endpoint: "orders",
        columns: [
          { k: "order_number", l: "Order" },
          { k: "shopify_order_id", l: "Shopify ID" },
          { k: "customer_name", l: "Customer" },
          { k: "total_amount", l: "Total", money: true },
          { k: "is_cod", l: "COD", bool: true },
          { k: "fulfillment_status", l: "Fulfilment", badge: true },
          { k: "financial_status", l: "Payment", badge: true },
          { k: "match_status", l: "Match", badge: true },
        ],
      },
      {
        key: "order-items",
        label: "Order Items",
        endpoint: "order-items",
        columns: [
          { k: "product_name", l: "Product" },
          { k: "sku", l: "SKU" },
          { k: "quantity", l: "Qty" },
          { k: "unit_price", l: "Price", money: true },
          { k: "unit_cost", l: "COGS", money: true },
          { k: "line_total", l: "Line total", money: true },
          { k: "shopify_order_id", l: "Shopify ID" },
        ],
      },
      {
        key: "products",
        label: "Products",
        endpoint: "products",
        columns: [
          { k: "name", l: "Name" },
          { k: "sku", l: "SKU" },
          { k: "variant_title", l: "Variant" },
          { k: "cost_price", l: "Cost", money: true },
          { k: "selling_price", l: "Selling", money: true },
          { k: "status", l: "Status", badge: true },
          { k: "source_system", l: "Source", badge: true },
        ],
      },
    ],
  },
  {
    group: "Money",
    items: [
      {
        key: "payments",
        label: "Payments",
        endpoint: "payments",
        columns: [
          { k: "external_id", l: "Payment ID" },
          { k: "shopify_order_id", l: "Shopify ID" },
          { k: "payment_gateway", l: "Gateway", badge: true },
          { k: "method", l: "Method" },
          { k: "amount", l: "Amount", money: true },
          { k: "fee", l: "Fee", money: true },
          { k: "net_amount", l: "Net", money: true },
          { k: "status", l: "Status", badge: true },
        ],
      },
      {
        key: "refunds",
        label: "Refunds",
        endpoint: "refunds",
        columns: [
          { k: "external_id", l: "Refund ID" },
          { k: "shopify_order_id", l: "Shopify ID" },
          { k: "amount", l: "Amount", money: true },
          { k: "refund_type", l: "Type", badge: true },
          { k: "reason", l: "Reason" },
          { k: "status", l: "Status", badge: true },
        ],
      },
      {
        key: "settlements",
        label: "Settlements",
        endpoint: "settlements",
        columns: [
          { k: "external_id", l: "Settlement ID" },
          { k: "utr", l: "UTR" },
          { k: "amount", l: "Gross", money: true },
          { k: "fees", l: "Fees", money: true },
          { k: "net_amount", l: "Bank credit", money: true },
          { k: "payment_count", l: "# Payments" },
          { k: "status", l: "Status", badge: true },
        ],
      },
    ],
  },
  {
    group: "Fulfilment & Spend",
    items: [
      {
        key: "shipments",
        label: "Shipments",
        endpoint: "shipments",
        columns: [
          { k: "awb_code", l: "AWB" },
          { k: "shopify_order_id", l: "Shopify ID" },
          { k: "courier", l: "Courier" },
          { k: "status", l: "Status", badge: true },
          { k: "is_rto", l: "RTO", bool: true },
          { k: "total_shipping_cost", l: "Ship cost", money: true },
          { k: "match_status", l: "Match", badge: true },
        ],
      },
      {
        key: "ad-spend",
        label: "Ad Spend",
        endpoint: "ad-spend",
        columns: [
          { k: "date", l: "Date" },
          { k: "campaign_name", l: "Campaign" },
          { k: "spend", l: "Spend", money: true },
          { k: "impressions", l: "Impr." },
          { k: "clicks", l: "Clicks" },
          { k: "purchases", l: "Purchases" },
          { k: "purchase_value", l: "Attr. rev", money: true },
        ],
      },
      {
        key: "expenses",
        label: "Expenses",
        endpoint: "expenses",
        columns: [
          { k: "category", l: "Category", badge: true },
          { k: "description", l: "Description" },
          { k: "vendor", l: "Vendor" },
          { k: "amount", l: "Amount", money: true },
          { k: "expense_date", l: "Date" },
          { k: "is_recurring", l: "Recurring", bool: true },
        ],
      },
    ],
  },
  {
    group: "Reconciliation",
    items: [
      {
        key: "reconciliation",
        label: "Reconciliation",
        endpoint: "reconciliation",
        columns: [
          { k: "shopify_order_id", l: "Shopify ID" },
          { k: "match_status", l: "Match", badge: true },
          { k: "match_method", l: "Method" },
          { k: "match_confidence", l: "Conf." },
          { k: "order_revenue", l: "Revenue", money: true },
          { k: "product_cost", l: "COGS", money: true },
          { k: "shipping_cost", l: "Ship", money: true },
          { k: "rto_cost", l: "RTO", money: true },
          { k: "net_profit", l: "Net profit", money: true },
        ],
      },
      {
        key: "daily-summaries",
        label: "Daily Summaries",
        endpoint: "daily-summaries",
        columns: [
          { k: "date", l: "Date" },
          { k: "orders_count", l: "Orders" },
          { k: "net_revenue", l: "Net rev", money: true },
          { k: "product_cost", l: "COGS", money: true },
          { k: "shipping_cost", l: "Ship", money: true },
          { k: "ad_spend", l: "Ad spend", money: true },
          { k: "net_profit", l: "Net profit", money: true },
          { k: "roas", l: "ROAS" },
        ],
      },
      {
        key: "sync-logs",
        label: "Sync Logs",
        endpoint: "sync-logs",
        columns: [
          { k: "source_system", l: "Source", badge: true },
          { k: "entity", l: "Entity" },
          { k: "sync_type", l: "Type" },
          { k: "status", l: "Status", badge: true },
          { k: "records_fetched", l: "Fetched" },
          { k: "records_created", l: "Created" },
          { k: "records_failed", l: "Failed" },
        ],
      },
    ],
  },
];

export const ALL_ENTITIES = ENTITY_GROUPS.flatMap((g) => g.items);
