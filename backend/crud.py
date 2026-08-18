"""Generic CRUD routers for every business collection.

A single factory builds identical list/get/create/update/delete endpoints for
each entity, keeping the code DRY. All endpoints require authentication.
List endpoints support `shopify_order_id` and `source_system` filters, which is
exactly what a reconciliation UI needs.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Body

from database import db, now_iso, to_oid
from auth import get_current_user
from models import (
    Product, ProductBase,
    Order, OrderBase,
    OrderItem, OrderItemBase,
    Payment, PaymentBase,
    Refund, RefundBase,
    Shipment, ShipmentBase,
    AdSpend, AdSpendBase,
    Expense, ExpenseBase,
    Settlement, SettlementBase,
    ReconciliationRecord, ReconciliationRecordBase,
    DailySummary, DailySummaryBase,
    SyncLog, SyncLogBase,
)

# (url_prefix, collection, document_model, create_model)
ENTITIES = [
    ("products", "products", Product, ProductBase),
    ("orders", "orders", Order, OrderBase),
    ("order-items", "order_items", OrderItem, OrderItemBase),
    ("payments", "payments", Payment, PaymentBase),
    ("refunds", "refunds", Refund, RefundBase),
    ("shipments", "shipments", Shipment, ShipmentBase),
    ("ad-spend", "ad_spend", AdSpend, AdSpendBase),
    ("expenses", "expenses", Expense, ExpenseBase),
    ("settlements", "settlements", Settlement, SettlementBase),
    ("reconciliation", "reconciliation_records", ReconciliationRecord, ReconciliationRecordBase),
    ("daily-summaries", "daily_summaries", DailySummary, DailySummaryBase),
    ("sync-logs", "sync_logs", SyncLog, SyncLogBase),
]


def build_crud(url_prefix, collection, model_cls, create_cls) -> APIRouter:
    router = APIRouter(prefix=f"/{url_prefix}", tags=[url_prefix])

    @router.get("")
    async def list_items(
        shopify_order_id: Optional[str] = None,
        source_system: Optional[str] = None,
        limit: int = 200,
        skip: int = 0,
        user=Depends(get_current_user),
    ):
        query = {}
        if shopify_order_id:
            query["shopify_order_id"] = shopify_order_id
        if source_system:
            query["source_system"] = source_system
        cursor = db[collection].find(query).sort("_id", -1).skip(skip).limit(limit)
        docs = await cursor.to_list(length=limit)
        return [model_cls.from_mongo(d).model_dump() for d in docs]

    @router.get("/{item_id}")
    async def get_item(item_id: str, user=Depends(get_current_user)):
        doc = await db[collection].find_one({"_id": to_oid(item_id)})
        if not doc:
            raise HTTPException(status_code=404, detail="Not found")
        return model_cls.from_mongo(doc).model_dump()

    @router.post("")
    async def create_item(payload: create_cls, user=Depends(get_current_user)):
        data = payload.model_dump()
        data["created_at"] = now_iso()
        data["updated_at"] = now_iso()
        res = await db[collection].insert_one(data)
        doc = await db[collection].find_one({"_id": res.inserted_id})
        return model_cls.from_mongo(doc).model_dump()

    @router.put("/{item_id}")
    async def update_item(item_id: str, payload: dict = Body(...), user=Depends(get_current_user)):
        payload.pop("id", None)
        payload.pop("_id", None)
        payload.pop("created_at", None)
        payload["updated_at"] = now_iso()
        result = await db[collection].update_one({"_id": to_oid(item_id)}, {"$set": payload})
        if result.matched_count == 0:
            raise HTTPException(status_code=404, detail="Not found")
        doc = await db[collection].find_one({"_id": to_oid(item_id)})
        return model_cls.from_mongo(doc).model_dump()

    @router.delete("/{item_id}")
    async def delete_item(item_id: str, user=Depends(get_current_user)):
        result = await db[collection].delete_one({"_id": to_oid(item_id)})
        if result.deleted_count == 0:
            raise HTTPException(status_code=404, detail="Not found")
        return {"ok": True}

    return router


def all_crud_routers():
    return [build_crud(*entity) for entity in ENTITIES]
