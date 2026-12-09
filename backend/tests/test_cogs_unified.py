"""Unified COGS engine regression: retrospective allocation by shipment date, recognition by
delivery month, preview/approval, corrections, gaps/overlaps, cancelled/RTO handling."""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env"))

import cogs_engine as ce  # noqa: E402
import cogs_changes as cc  # noqa: E402
from database import db  # noqa: E402

SKU = "TEST_TOWEL_UNIFIED"


def _sh(ship, qty):
    return {"order_date": ship, "shipment_date": ship + "T10:00:00",
            "lines": [{"sku": SKU, "name": "Test Towel", "product_id": None, "qty": qty, "net_total": 0}]}


SRC = {
    "T1": _sh("2026-10-06", 9),   # delivered 10-09
    "T2": _sh("2026-11-20", 5),   # delivered 11-24
    "T3": _sh("2026-10-07", 2),   # cancelled
    "T4": _sh("2026-10-10", 1),   # RTO
    "T5": _sh("2026-12-20", 3),   # delivered 12-22, no period → missing
    "T6": _sh("2026-11-30", 1),   # shipped Nov, delivered 12-02 → Nov cost, Dec reporting
}
DELIV = {"T1": {"order_key": "O1", "delivery_date": "2026-10-09"},
         "T2": {"order_key": "O2", "delivery_date": "2026-11-24"},
         "T5": {"order_key": "O5", "delivery_date": "2026-12-22"},
         "T6": {"order_key": "O6", "delivery_date": "2026-12-02"}}
STATUS = {"T1": "delivered", "T2": "delivered", "T3": "cancelled", "T4": "rto", "T5": "delivered", "T6": "delivered"}


async def _cleanup():
    await db.cogs_config.delete_many({"sku": SKU})
    await db.order_line_cogs.delete_many({"sku": SKU})
    await db.cogs_previews.delete_many({"skus": SKU})
    await db.cogs_audit.delete_many({"skus": SKU})


@pytest.fixture(autouse=True)
def patched(monkeypatch):
    async def lines():
        return SRC

    async def elig():
        return DELIV, {"T3"}, STATUS
    monkeypatch.setattr(ce, "_shipment_lines", lines)
    monkeypatch.setattr(cc, "_eligibility", elig)
    asyncio.get_event_loop().run_until_complete(_cleanup())
    yield
    asyncio.get_event_loop().run_until_complete(_cleanup())


def run(c):
    return asyncio.get_event_loop().run_until_complete(c)


async def snaps():
    return {s["ref_id"]: s for s in await db.order_line_cogs.find({"sku": SKU}).to_list(100)}


def add(cost, start, end=None, action="add"):
    return run(cc.preview(action, {"sku": SKU, "unit_cogs": cost, "start_date": start, "end_date": end}, "tester"))


def test_towel_example_retrospective_allocation():
    p = add(180, "2026-10-01", "2026-10-31")
    imp = p["impact"]
    assert imp["affected_orders"] == 1 and imp["affected_units"] == 9
    assert imp["affected_cogs_after"] == 1620 and imp["profit_impact"] == -1620
    assert imp["by_month"] == [{"month": "2026-10", "cogs_before": 0, "cogs_after": 1620, "profit_impact": -1620, "lines": 1, "units": 9}]
    assert imp["excluded_cancelled_lines"] == 1 and imp["non_profit_lines_updated"] == 1   # T3 excluded, T4 RTO costed
    assert run(snaps()) == {}                                                             # nothing written before approval
    run(cc.apply(p["preview_id"], "tester"))
    s = run(snaps())
    assert s["T1"]["applied_cogs"] == 1620 and "T3" not in s and s["T4"]["applied_cogs"] == 180
    p2 = add(100, "2026-11-01", "2026-11-30")
    i2 = p2["impact"]
    assert i2["affected_cogs_after"] == 600 and i2["affected_units"] == 6
    months = {m["month"]: m["cogs_after"] for m in i2["by_month"]}
    assert months == {"2026-11": 500, "2026-12": 100}           # T6: Nov cost, reported in Dec (delivery)
    assert p2["counts"]["missing"] == 1                          # T5 shipped in uncovered December
    run(cc.apply(p2["preview_id"], "tester"))
    s = run(snaps())
    assert s["T1"]["applied_cogs"] == 1620 and s["T2"]["applied_cogs"] == 500    # Oct preserved
    assert round(s["T1"]["applied_cogs"] + s["T2"]["applied_cogs"], 2) == 2120
    assert "T5" not in s                                                          # never ₹0 / latest
    assert s["T2"]["cost_basis"] == "shipment_date"
    tl = run(ce.get_cogs_timeline(SKU))
    assert any(g["to"] is None for g in tl["gaps"])               # no cost after Nov 30 flagged


def test_correction_only_touches_its_period_and_is_audited():
    run(cc.apply(add(180, "2026-10-01", "2026-10-31")["preview_id"], "tester"))
    run(cc.apply(add(100, "2026-11-01", "2026-11-30")["preview_id"], "tester"))
    p = run(cc.preview("correct", {"sku": SKU, "unit_cogs": 170, "start_date": "2026-10-01", "reason": "invoice"}, "tester"))
    assert p["impact"]["affected_lines"] == 1 and p["impact"]["profit_impact"] == 90
    run(cc.apply(p["preview_id"], "tester"))
    s = run(snaps())
    assert s["T1"]["applied_cogs"] == 1530 and s["T2"]["applied_cogs"] == 500
    log = run(cc.audit_log(SKU))
    assert log[0]["action"] == "correct" and log[0]["impact"]["profit_impact"] == 90 and len(log) == 3


def test_overlap_same_start_and_split_continuation():
    run(cc.apply(add(150, "2026-10-01")["preview_id"], "tester"))     # ongoing
    with pytest.raises(ValueError):
        add(160, "2026-10-01")                                         # same start → use correct
    p = add(120, "2026-11-01", "2026-11-25")                           # bounded inside ongoing → split
    new = p["timelines"][SKU]["new_periods"]
    assert [(h["effective_date"], h["end_date"], h["unit_cogs"]) for h in new] == [
        ("2026-10-01", "2026-10-31", 150), ("2026-11-01", "2026-11-25", 120), ("2026-11-26", None, 150)]
    run(cc.apply(p["preview_id"], "tester"))
    s = run(snaps())
    assert s["T2"]["applied_cogs"] == 600 and s["T6"]["applied_cogs"] == 150 and s["T5"]["applied_cogs"] == 450
    with pytest.raises(ValueError):
        add(99, "2026-10-15", "2026-11-05")                            # spans two periods → rejected


def test_stale_preview_and_double_apply_rejected():
    p1 = add(180, "2026-10-01", "2026-10-31")
    p2 = add(100, "2026-11-01", "2026-11-30")
    run(cc.apply(p1["preview_id"], "tester"))
    with pytest.raises(PermissionError):
        run(cc.apply(p2["preview_id"], "tester"))                      # timeline changed since preview
    with pytest.raises(PermissionError):
        run(cc.apply(p1["preview_id"], "tester"))                      # already applied


def test_set_current_and_background_snapshots_never_guess():
    run(cc.apply(run(cc.preview("set_current", {"sku": SKU, "unit_cogs": 200, "start_date": "2026-11-01"}, "t"))["preview_id"], "t"))
    s = run(snaps())
    assert "T1" not in s and s["T2"]["applied_cogs"] == 1000          # Oct shipment uncovered → missing
    res = run(ce.apply_cogs(only_missing=True, skus={SKU}))
    assert res["snapshots_created"] == 0 and res["uncovered_lines"] >= 1
    p = run(cc.preview("set_current", {"sku": SKU, "unit_cogs": 210, "start_date": "2026-11-01"}, "t"))
    assert p["action"] == "set_current" and "Correct" in p["timelines"][SKU]["changes"][0]
