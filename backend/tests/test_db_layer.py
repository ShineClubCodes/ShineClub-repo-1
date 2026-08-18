"""Standalone DB-layer test. Run: python /app/backend/tests/test_db_layer.py"""
import asyncio
import sys

sys.path.insert(0, "/app/backend")
from dotenv import load_dotenv
load_dotenv("/app/backend/.env")

from pymongo import ASCENDING
from pymongo.errors import DuplicateKeyError

from database import db
import db_layer
from timeutils import to_ist, to_ist_iso, utc_now_iso

TEST = "_test_dblayer"


async def main():
    await db[TEST].drop()
    # mirror the unique (source_system, external_id) index on the test collection
    await db[TEST].create_index(
        [("source_system", ASCENDING), ("external_id", ASCENDING)],
        unique=True, partialFilterExpression={"external_id": {"$type": "string"}},
        name="uniq_source_external",
    )

    # 1. upsert creates
    action, doc = await db_layer.upsert_external(
        TEST, "shopify", "SC-1", {"total": 100.0}, raw_payload={"gid": "SC-1", "raw": True})
    assert action == "created", action
    assert doc["total"] == 100.0 and doc["raw_payload"]["raw"] is True
    created_at = doc["created_at"]
    print("1. upsert create: OK")

    # 2. re-upsert same external id -> updates, no duplicate, created_at preserved
    action2, doc2 = await db_layer.upsert_external(
        TEST, "shopify", "SC-1", {"total": 250.0}, raw_payload={"gid": "SC-1", "raw": False})
    count = await db[TEST].count_documents({"source_system": "shopify", "external_id": "SC-1"})
    assert action2 == "updated", action2
    assert count == 1, f"duplicate created! count={count}"
    assert doc2["total"] == 250.0
    assert doc2["created_at"] == created_at, "created_at must be preserved"
    assert doc2["raw_payload"]["raw"] is False, "raw_payload must update"
    print("2. upsert idempotency (no duplicate, created_at kept, payload updated): OK")

    # 3. unique index blocks a raw duplicate insert
    try:
        await db[TEST].insert_one({"source_system": "shopify", "external_id": "SC-1"})
        print("3. unique index: FAIL (duplicate allowed)"); sys.exit(1)
    except DuplicateKeyError:
        print("3. unique index blocks duplicate: OK")

    # 4. different source, same external id is allowed (cross-system)
    action3, _ = await db_layer.upsert_external(TEST, "razorpay", "SC-1", {"total": 99.0})
    assert action3 == "created"
    print("4. same external_id across different source_system allowed: OK")

    # 5. generic CRUD
    ins = await db_layer.insert(TEST, {"source_system": "manual", "external_id": "M-1", "x": 1})
    got = await db_layer.get(TEST, str(ins["_id"]))
    assert got["x"] == 1
    upd = await db_layer.update(TEST, str(ins["_id"]), {"x": 2})
    assert upd["x"] == 2 and upd["updated_at"] >= got["updated_at"]
    assert await db_layer.delete(TEST, str(ins["_id"])) is True
    print("5. generic insert/get/update/delete: OK")

    # 6. UTC -> IST display
    assert to_ist("2026-06-01T00:00:00+00:00") == "2026-06-01 05:30:00 IST", to_ist("2026-06-01T00:00:00+00:00")
    assert to_ist_iso("2026-06-01T00:00:00+00:00").startswith("2026-06-01T05:30:00+05:30")
    d = db_layer.with_ist({"created_at": "2026-06-01T00:00:00+00:00"})
    assert d["created_at_ist"] == "2026-06-01 05:30:00 IST"
    print("6. UTC stored, IST display (+05:30): OK")

    # 7. sync-log lifecycle
    log_id = await db_layer.start_sync("shopify", "orders", "manual")
    running = await db.sync_logs.find_one({"_id": __import__("bson").ObjectId(log_id)})
    assert running["status"] == "running" and running["started_at"]
    finished = await db_layer.finish_sync(log_id, status="partial", processed=10,
                                          created=7, updated=2, failed=1,
                                          errors=["row 5: bad amount"])
    assert finished["status"] == "partial"
    assert finished["records_processed"] == 10 and finished["records_created"] == 7
    assert finished["records_updated"] == 2 and finished["records_failed"] == 1
    assert finished["errors"] == ["row 5: bad amount"] and finished["finished_at"]
    await db.sync_logs.delete_one({"_id": __import__("bson").ObjectId(log_id)})
    print("7. sync-log start/finish with counts + errors: OK")

    await db[TEST].drop()
    print("\nALL DB-LAYER TESTS PASSED")


asyncio.run(main())
