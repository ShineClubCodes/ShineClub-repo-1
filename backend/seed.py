"""Idempotent sample-data seeding so reconciliation logic can be tested later.

Seeds a small but realistic slice of ShineClub operations across June 2026:
products, 6 Shopify orders (COD + prepaid, one RTO, one with a MISSING Shopify
Order ID to exercise fallback matching), their items, Razorpay payments,
Shiprocket shipments, refunds, Meta ad spend, expenses, settlements,
reconciliation records, daily summaries and integration sync logs.
"""
from database import db, now_iso


async def seed_sample_data():
    if await db.orders.count_documents({}) > 0:
        return  # already seeded

    # ---- products ---- #
    products = [
        {"source_system": "shopify", "external_id": "gid://shopify/Product/501",
         "shopify_product_id": "501", "shopify_variant_id": "9001", "sku": "SC-GLOW-30",
         "name": "ShineClub Glow Serum", "variant_title": "30ml",
         "cost_price": 180.0, "selling_price": 699.0, "hsn_code": "3304",
         "weight_grams": 120, "status": "active", "created_at": now_iso()},
        {"source_system": "shopify", "external_id": "gid://shopify/Product/502",
         "shopify_product_id": "502", "shopify_variant_id": "9002", "sku": "SC-CLEAN-100",
         "name": "ShineClub Face Cleanser", "variant_title": "100ml",
         "cost_price": 95.0, "selling_price": 449.0, "hsn_code": "3401",
         "weight_grams": 150, "status": "active", "created_at": now_iso()},
        {"source_system": "shopify", "external_id": "gid://shopify/Product/503",
         "shopify_product_id": "503", "shopify_variant_id": "9003", "sku": "SC-KIT-COMBO",
         "name": "ShineClub Radiance Combo", "variant_title": "Kit",
         "cost_price": 260.0, "selling_price": 999.0, "hsn_code": "3304",
         "weight_grams": 320, "status": "active", "created_at": now_iso()},
    ]
    res = await db.products.insert_many(products)
    pid = {p["sku"]: str(_id) for p, _id in zip(products, res.inserted_ids)}

    # ---- order specs ---- #
    # each: (num, date, cod?, sku, qty, price, cost, gateway, status)
    specs = [
        ("1001", "2026-06-01", False, "SC-GLOW-30", 1, 699.0, 180.0, "razorpay", "delivered"),
        ("1002", "2026-06-01", True, "SC-CLEAN-100", 2, 449.0, 95.0, "cod", "delivered"),
        ("1003", "2026-06-02", False, "SC-KIT-COMBO", 1, 999.0, 260.0, "razorpay", "delivered"),
        ("1004", "2026-06-03", True, "SC-GLOW-30", 1, 699.0, 180.0, "cod", "rto"),          # RTO
        ("1005", "2026-06-04", False, "SC-CLEAN-100", 1, 449.0, 95.0, "razorpay", "delivered"),
        ("1006", "2026-06-05", False, "SC-KIT-COMBO", 2, 999.0, 260.0, "razorpay", "in_transit"),
    ]

    sync_logs = []
    daily = {}

    for i, (num, date, is_cod, sku, qty, price, cost, gateway, ship_status) in enumerate(specs):
        ts = f"{date}T10:0{i}:00+00:00"
        subtotal = price * qty
        discount = 0.0 if i % 2 else 50.0
        tax = round(subtotal * 0.05, 2)
        shipping = 0.0
        total = subtotal - discount + tax + shipping

        # Order #1006 intentionally has NO Shopify order id -> fallback matching demo
        has_shopify_id = num != "1006"
        shopify_order_id = num if has_shopify_id else None

        order = {
            "source_system": "shopify", "external_id": num,
            "shopify_order_id": shopify_order_id, "order_number": f"#{num}",
            "customer_name": f"Customer {num}",
            "customer_email": f"customer{num}@example.com",
            "customer_phone": f"+9198000000{i}0",
            "financial_status": "paid" if not is_cod else ("refunded" if ship_status == "rto" else "pending"),
            "fulfillment_status": "rto" if ship_status == "rto" else ("fulfilled" if ship_status == "delivered" else "unfulfilled"),
            "order_status": "closed" if ship_status == "delivered" else "open",
            "is_cod": is_cod, "payment_gateway": gateway, "currency": "INR",
            "subtotal": subtotal, "total_discount": discount, "total_tax": tax,
            "shipping_charged": shipping, "total_amount": total, "placed_at": ts,
            "match_status": "matched" if has_shopify_id else "fallback",
            "match_method": "exact_shopify_id" if has_shopify_id else "fallback_phone_amount",
            "created_at": ts,
        }
        order_id = str((await db.orders.insert_one(order)).inserted_id)

        await db.order_items.insert_one({
            "order_id": order_id, "shopify_order_id": shopify_order_id,
            "source_system": "shopify", "external_id": f"li_{num}",
            "product_id": pid[sku], "sku": sku, "product_name": sku,
            "quantity": qty, "unit_price": price, "unit_cost": cost,
            "discount": discount, "tax": tax, "line_total": total, "created_at": ts,
        })

        # payment
        payment_id = None
        if not is_cod:
            fee = round(total * 0.02, 2)
            tax_on_fee = round(fee * 0.18, 2)
            net = round(total - fee - tax_on_fee, 2)
            pay = {
                "source_system": "razorpay", "external_id": f"pay_{num}",
                "shopify_order_id": shopify_order_id, "order_id": order_id,
                "gateway_order_id": f"order_{num}", "payment_gateway": "razorpay",
                "method": "upi", "amount": total, "fee": fee, "tax_on_fee": tax_on_fee,
                "net_amount": net, "status": "captured", "captured_at": ts,
                "match_status": "matched" if has_shopify_id else "fallback",
                "match_method": "exact_shopify_id" if has_shopify_id else "fallback_phone_amount",
                "created_at": ts,
            }
            payment_id = str((await db.payments.insert_one(pay)).inserted_id)
        else:
            # COD collected on delivery (not RTO)
            if ship_status != "rto":
                pay = {
                    "source_system": "shiprocket", "external_id": f"cod_{num}",
                    "shopify_order_id": shopify_order_id, "order_id": order_id,
                    "payment_gateway": "cod", "method": "cod", "amount": total,
                    "fee": 0.0, "tax_on_fee": 0.0, "net_amount": total,
                    "status": "captured", "captured_at": ts,
                    "match_status": "matched", "match_method": "exact_shopify_id",
                    "created_at": ts,
                }
                payment_id = str((await db.payments.insert_one(pay)).inserted_id)

        # shipment
        is_rto = ship_status == "rto"
        fwd = 65.0
        rto_charge = 65.0 if is_rto else 0.0
        cod_charge = 25.0 if is_cod else 0.0
        ship_cost = fwd + rto_charge + cod_charge
        shipment = {
            "source_system": "shiprocket", "external_id": f"srship_{num}",
            "shopify_order_id": shopify_order_id, "order_id": order_id,
            "awb_code": f"AWB{num}0011", "courier": "Delhivery Surface",
            "status": ship_status, "is_rto": is_rto,
            "forward_charge": fwd, "rto_charge": rto_charge, "cod_charge": cod_charge,
            "total_shipping_cost": ship_cost, "weight_grams": 200,
            "shipped_at": ts,
            "delivered_at": ts if ship_status == "delivered" else None,
            "rto_at": ts if is_rto else None,
            "match_status": "matched" if has_shopify_id else "fallback",
            "match_method": "exact_shopify_id" if has_shopify_id else "fallback_phone_amount",
            "created_at": ts,
        }
        shipment_id = str((await db.shipments.insert_one(shipment)).inserted_id)

        # refund on RTO order (prepaid would be refunded; here COD RTO => revenue lost, no cash refund)
        refund_id = None
        refund_amount = 0.0

        # reconciliation record
        collected = total if payment_id else 0.0
        gateway_fee = round(total * 0.02 * 1.18, 2) if (payment_id and not is_cod) else 0.0
        rto_cost_val = ship_cost if is_rto else 0.0
        product_cost = cost * qty
        rev = 0.0 if is_rto else subtotal - discount
        net_profit = round(rev - product_cost - ship_cost - gateway_fee - refund_amount, 2)

        recon = {
            "shopify_order_id": shopify_order_id, "order_id": order_id,
            "reconciliation_date": date,
            "payment_ids": [payment_id] if payment_id else [],
            "shipment_ids": [shipment_id],
            "refund_ids": [refund_id] if refund_id else [],
            "settlement_ids": [],
            "match_status": "matched" if has_shopify_id else "partial",
            "match_method": "exact_shopify_id" if has_shopify_id else "fallback_phone_amount",
            "match_confidence": 1.0 if has_shopify_id else 0.75,
            "order_revenue": rev, "collected_amount": collected,
            "gateway_fees": gateway_fee, "product_cost": product_cost,
            "shipping_cost": fwd + cod_charge, "rto_cost": rto_cost_val,
            "refund_amount": refund_amount, "net_profit": net_profit,
            "discrepancies": ([] if has_shopify_id else
                              [{"type": "missing_shopify_id", "expected": "shopify_order_id",
                                "actual": None, "amount": 0.0}]),
            "is_reconciled": has_shopify_id, "notes": None,
            "reconciled_by": "system", "created_at": ts,
        }
        await db.reconciliation_records.insert_one(recon)

        # accumulate daily summary
        d = daily.setdefault(date, {
            "orders_count": 0, "gross_revenue": 0.0, "net_revenue": 0.0,
            "cod_revenue": 0.0, "prepaid_revenue": 0.0, "total_discounts": 0.0,
            "total_tax": 0.0, "product_cost": 0.0, "shipping_cost": 0.0,
            "rto_cost": 0.0, "gateway_fees": 0.0, "refunds": 0.0,
            "reconciled_orders": 0, "unreconciled_orders": 0,
        })
        d["orders_count"] += 1
        d["gross_revenue"] += total
        d["net_revenue"] += rev
        d["cod_revenue"] += total if is_cod else 0.0
        d["prepaid_revenue"] += 0.0 if is_cod else total
        d["total_discounts"] += discount
        d["total_tax"] += tax
        d["product_cost"] += product_cost
        d["shipping_cost"] += fwd + cod_charge
        d["rto_cost"] += rto_cost_val
        d["gateway_fees"] += gateway_fee
        d["refunds"] += refund_amount
        d["reconciled_orders"] += 1 if has_shopify_id else 0
        d["unreconciled_orders"] += 0 if has_shopify_id else 1

    # ---- ad spend (per day) ---- #
    ad_by_date = {"2026-06-01": 1800.0, "2026-06-02": 1200.0, "2026-06-03": 1500.0,
                  "2026-06-04": 900.0, "2026-06-05": 2100.0}
    for date, spend in ad_by_date.items():
        await db.ad_spend.insert_one({
            "source_system": "meta_ads", "external_id": f"camp_{date}",
            "level": "campaign", "campaign_name": "ShineClub - Prospecting",
            "adset_name": "IN - Skincare 18-34", "ad_name": "Glow Serum UGC",
            "date": date, "spend": spend, "impressions": int(spend * 40),
            "clicks": int(spend * 0.6), "purchases": 2,
            "purchase_value": 1400.0, "currency": "INR", "created_at": now_iso(),
        })
        if date in daily:
            daily[date]["ad_spend"] = spend

    # ---- expenses ---- #
    expenses = [
        {"category": "salary", "description": "Ops team payroll", "amount": 45000.0,
         "expense_date": "2026-06-01", "is_recurring": True, "recurrence": "monthly", "vendor": "Payroll"},
        {"category": "software", "description": "Shopify + apps subscription", "amount": 6500.0,
         "expense_date": "2026-06-01", "is_recurring": True, "recurrence": "monthly", "vendor": "Shopify"},
        {"category": "packaging", "description": "Boxes & mailers", "amount": 3200.0,
         "expense_date": "2026-06-02", "is_recurring": False, "recurrence": None, "vendor": "PackMart"},
    ]
    for e in expenses:
        e.update({"source_system": "manual", "external_id": None, "created_by": "system",
                  "created_at": now_iso()})
        await db.expenses.insert_one(e)

    # ---- settlements ---- #
    razorpay_payments = await db.payments.find({"source_system": "razorpay"}).to_list(100)
    if razorpay_payments:
        gross = round(sum(p["amount"] for p in razorpay_payments), 2)
        fees = round(sum(p["fee"] for p in razorpay_payments), 2)
        tax = round(sum(p["tax_on_fee"] for p in razorpay_payments), 2)
        await db.settlements.insert_one({
            "source_system": "razorpay", "external_id": "setl_JUN0601",
            "utr": "UTR2026060112345", "amount": gross, "fees": fees, "tax": tax,
            "net_amount": round(gross - fees - tax, 2), "status": "processed",
            "settled_at": "2026-06-06T09:00:00+00:00",
            "payment_ids": [str(p["_id"]) for p in razorpay_payments],
            "payment_count": len(razorpay_payments), "created_at": now_iso(),
        })

    # ---- daily summaries ---- #
    for date, d in daily.items():
        gross_profit = round(d["net_revenue"] - d["product_cost"] - d["shipping_cost"]
                             - d["rto_cost"] - d["gateway_fees"] - d["refunds"], 2)
        ad = d.get("ad_spend", 0.0)
        net_profit = round(gross_profit - ad, 2)
        roas = round(d["net_revenue"] / ad, 2) if ad else 0.0
        await db.daily_summaries.insert_one({
            "date": date, **d, "ad_spend": ad, "other_expenses": 0.0,
            "gross_profit": gross_profit, "net_profit": net_profit, "roas": roas,
            "created_at": now_iso(),
        })

    # ---- sync logs ---- #
    for src, entity, fetched in [("shopify", "orders", 6), ("razorpay", "payments", 4),
                                 ("shiprocket", "shipments", 6), ("meta_ads", "ad_spend", 5)]:
        await db.sync_logs.insert_one({
            "source_system": src, "sync_type": "incremental", "entity": entity,
            "status": "success", "records_fetched": fetched, "records_created": fetched,
            "records_updated": 0, "records_failed": 0,
            "started_at": "2026-06-06T08:00:00+00:00",
            "finished_at": "2026-06-06T08:00:12+00:00", "duration_ms": 12000,
            "cursor": "2026-06-06", "error_message": None, "triggered_by": "system",
            "created_at": now_iso(),
        })
