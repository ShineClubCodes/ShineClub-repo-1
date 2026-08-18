"""Data-access layer for externally-sourced records.

Guarantees:
* Preserve external IDs + source system on every record.
* Idempotent imports: unique (source_system, external_id) blocks duplicates;
  `upsert_external` inserts or updates in one call.
* Keep raw source payloads for debugging/reconciliation.
* Timestamps stored in UTC (ISO). Use timeutils.to_ist for IST display.
* Integration sync-log lifecycle helpers (start / finish).
"""
from bson import ObjectId
from pymongo import ASCENDING
from pymongo.errors import PyMongoError

from database import db, to_oid
from timeutils import utc_now_iso, to_ist

# collections that carry an external identity
EXTERNAL_COLLECTIONS = [
    "products", "orders", "order_items", "payments",
    "refunds", "shipments", "ad_spend", "settlements",
]


async def ensure_external_indexes():
    """Unique (source_system, external_id) per external collection + helper indexes."""
    for coll in EXTERNAL_COLLECTIONS:
        try:
            await db[coll].create_index(
                [("source_system", ASCENDING), ("external_id", ASCENDING)],
                unique=True,
                partialFilterExpression={"external_id": {"$type": "string"}},
                name="uniq_source_external",
            )
            await db[coll].create_index("shopify_order_id")
        except PyMongoError as e:  # duplicate legacy data shouldn't crash startup
            print(f"[db_layer] index warning on {coll}: {e}")
    await db.sync_logs.create_index([("source_system", ASCENDING), ("entity", ASCENDING)])


# --------------------------------------------------------------------------- #
# generic CRUD
# --------------------------------------------------------------------------- #
async def insert(collection: str, data: dict) -> dict:
    data.setdefault("created_at", utc_now_iso())
    data["updated_at"] = utc_now_iso()
    res = await db[collection].insert_one(data)
    return await db[collection].find_one({"_id": res.inserted_id})


async def get(collection: str, item_id: str) -> dict | None:
    return await db[collection].find_one({"_id": to_oid(item_id)})


async def find(collection: str, query: dict | None = None, limit: int = 200, skip: int = 0):
    cursor = db[collection].find(query or {}).sort("_id", -1).skip(skip).limit(limit)
    return await cursor.to_list(length=limit)


async def update(collection: str, item_id: str, changes: dict) -> dict | None:
    changes = {k: v for k, v in changes.items() if k not in ("id", "_id", "created_at")}
    changes["updated_at"] = utc_now_iso()
    await db[collection].update_one({"_id": to_oid(item_id)}, {"$set": changes})
    return await db[collection].find_one({"_id": to_oid(item_id)})


async def delete(collection: str, item_id: str) -> bool:
    res = await db[collection].delete_one({"_id": to_oid(item_id)})
    return res.deleted_count > 0


# --------------------------------------------------------------------------- #
# idempotent external upsert (prevents duplicate imports)
# --------------------------------------------------------------------------- #
async def upsert_external(collection: str, source_system: str, external_id: str,
                          data: dict, raw_payload: dict | None = None):
    """Insert or update by (source_system, external_id). Returns (action, doc)
    where action is 'created' or 'updated'. Never creates a duplicate."""
    now = utc_now_iso()
    doc = {**data, "source_system": source_system, "external_id": external_id, "updated_at": now}
    if raw_payload is not None:
        doc["raw_payload"] = raw_payload
    res = await db[collection].update_one(
        {"source_system": source_system, "external_id": external_id},
        {"$set": doc, "$setOnInsert": {"created_at": now}},
        upsert=True,
    )
    action = "created" if res.upserted_id else "updated"
    stored = await db[collection].find_one(
        {"source_system": source_system, "external_id": external_id})
    return action, stored


def with_ist(doc: dict, fields=("created_at", "updated_at")) -> dict:
    """Attach IST display copies of timestamp fields (UTC stays canonical)."""
    if not doc:
        return doc
    for f in fields:
        if doc.get(f):
            doc[f"{f}_ist"] = to_ist(doc[f])
    return doc


# --------------------------------------------------------------------------- #
# integration sync-log lifecycle
# --------------------------------------------------------------------------- #
async def start_sync(source_system: str, entity: str, sync_type: str = "manual") -> str:
    res = await db.sync_logs.insert_one({
        "source_system": source_system, "entity": entity, "sync_type": sync_type,
        "status": "running", "started_at": utc_now_iso(), "finished_at": None,
        "records_processed": 0, "records_fetched": 0, "records_created": 0,
        "records_updated": 0, "records_deleted": 0, "records_failed": 0,
        "errors": [], "error_message": None, "created_at": utc_now_iso(),
    })
    return str(res.inserted_id)


async def finish_sync(log_id: str, status: str = "success", processed: int = 0,
                      created: int = 0, updated: int = 0, deleted: int = 0,
                      failed: int = 0, errors: list | None = None) -> dict:
    errors = errors or []
    await db.sync_logs.update_one(
        {"_id": ObjectId(log_id)},
        {"$set": {
            "status": status, "finished_at": utc_now_iso(),
            "records_processed": processed, "records_created": created,
            "records_updated": updated, "records_deleted": deleted,
            "records_failed": failed, "errors": errors,
            "error_message": errors[0] if errors else None,
        }},
    )
    return await db.sync_logs.find_one({"_id": ObjectId(log_id)})
