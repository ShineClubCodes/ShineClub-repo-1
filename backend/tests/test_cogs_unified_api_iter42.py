# Iteration 42: HTTP regression for the unified COGS preview -> approve -> apply pipeline,
# VAS/NDR in Profit Engine drill-down, and baseline-profit safety. Never applies to real SKUs.
import os
import uuid

import pytest
import requests
from dotenv import dotenv_values
from pymongo import MongoClient

FE_ENV = dotenv_values("/app/frontend/.env")
BE_ENV = dotenv_values("/app/backend/.env")
BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or FE_ENV["REACT_APP_BACKEND_URL"]).rstrip("/")
DB = MongoClient(BE_ENV["MONGO_URL"])[BE_ENV["DB_NAME"]]
TEST_SKU = f"TEST_HTTP_{uuid.uuid4().hex[:8]}"
REAL_SKU = "500"


@pytest.fixture(scope="module")
def s():
    sess = requests.Session()
    r = sess.post(f"{BASE_URL}/api/auth/login", json={"email": "shop.shineclub@gmail.com", "password": "ShineClub@2026"})
    if r.status_code != 200:
        pytest.skip("login failed")
    yield sess
    # cleanup only the throwaway sku
    for c in ("cogs_config", "order_line_cogs"):
        DB[c].delete_many({"sku": TEST_SKU})
    DB.cogs_previews.delete_many({"skus": TEST_SKU})
    DB.cogs_audit.delete_many({"skus": TEST_SKU})
    DB.products.delete_many({"_id": TEST_SKU})


# --- legacy direct save blocked / rename ---
def test_legacy_direct_save_blocked(s):
    r = s.post(f"{BASE_URL}/api/finance/cogs", json={"sku": TEST_SKU, "unit_cogs": 10, "product_name": "x"})
    assert r.status_code == 400
    assert "preview" in r.json()["detail"].lower()
    assert DB.cogs_config.find_one({"sku": TEST_SKU}) is None


def test_rename_only(s):
    r = s.post(f"{BASE_URL}/api/finance/cogs", json={"sku": TEST_SKU, "product_name": "TEST_Renamed"})
    assert r.status_code == 200, r.text
    assert r.json()["product_name"] == "TEST_Renamed"
    doc = DB.cogs_config.find_one({"sku": TEST_SKU})
    assert doc["product_name"] == "TEST_Renamed"
    assert doc.get("unit_cogs") in (None,)


def test_preview_validation(s):
    for body in ({"action": "set_current", "unit_cogs": 10},
                 {"action": "set_current", "sku": TEST_SKU, "unit_cogs": -1},
                 {"action": "set_current", "sku": TEST_SKU, "unit_cogs": "abc"},
                 {"action": "bogus", "sku": TEST_SKU, "unit_cogs": 5},
                 {"action": "add", "sku": TEST_SKU, "unit_cogs": 5, "start_date": "2026-05-10", "end_date": "2026-05-01"},
                 {"action": "correct", "sku": TEST_SKU, "unit_cogs": 5, "start_date": "2020-01-01"}):
        r = s.post(f"{BASE_URL}/api/finance/cogs/preview", json=body)
        assert r.status_code == 400, (body, r.status_code, r.text)


# --- preview on real SKU writes nothing ---
def test_preview_real_sku_writes_nothing(s):
    cfg_before = DB.cogs_config.find_one({"sku": REAL_SKU})
    snaps_before = sorted((x["_id"], x["applied_cogs"]) for x in DB.order_line_cogs.find({"sku": REAL_SKU}))
    for body in ({"action": "set_current", "sku": REAL_SKU, "unit_cogs": 999, "start_date": "2026-11-01", "reason": "TEST preview"},
                 {"action": "add", "sku": REAL_SKU, "unit_cogs": 77, "start_date": "2026-05-01", "end_date": "2026-06-30"},
                 {"action": "correct", "sku": REAL_SKU, "unit_cogs": 150, "start_date": cfg_before["history"][0]["effective_date"]
                  if cfg_before.get("history") else cfg_before["effective_date"]},
                 {"action": "recalc", "sku": REAL_SKU}):
        r = s.post(f"{BASE_URL}/api/finance/cogs/preview", json=body)
        assert r.status_code == 200, (body, r.text)
        d = r.json()
        assert isinstance(d["preview_id"], str)
        DB.cogs_previews.update_one({"_id": d["preview_id"]}, {"$set": {"status": "discarded_by_test"}})
        imp = d["impact"]
        for k in ("affected_orders", "affected_units", "affected_cogs_before", "affected_cogs_after",
                  "historical_cogs_before", "historical_cogs_after", "profit_impact", "by_month",
                  "missing", "conflicts", "ambiguous"):
            assert k in imp, k
        assert set(d["counts"]) == {"missing", "conflicts", "ambiguous"}
        assert REAL_SKU in d["timelines"] and isinstance(d["timelines"][REAL_SKU]["changes"], list)
        assert round(imp["affected_cogs_before"] - imp["affected_cogs_after"], 2) == imp["profit_impact"]
        print(body["action"], {k: imp[k] for k in ("affected_orders", "affected_units", "affected_cogs_before",
              "affected_cogs_after", "historical_cogs_before", "historical_cogs_after", "profit_impact")}, d["counts"])
    cfg_after = DB.cogs_config.find_one({"sku": REAL_SKU})
    snaps_after = sorted((x["_id"], x["applied_cogs"]) for x in DB.order_line_cogs.find({"sku": REAL_SKU}))
    assert cfg_before == cfg_after
    assert snaps_before == snaps_after


def test_preview_set_current_real_sku_counts(s):
    r = s.post(f"{BASE_URL}/api/finance/cogs/preview",
               json={"action": "set_current", "sku": REAL_SKU, "unit_cogs": 130, "start_date": "2026-11-01"})
    d = r.json()
    DB.cogs_previews.update_one({"_id": d["preview_id"]}, {"$set": {"status": "discarded_by_test"}})
    imp = d["impact"]
    # all affected lines must ship on/after 2026-11-01
    for a in imp["affected_sample"]:
        assert a["shipment_date"] >= "2026-11-01", a
        assert a["new_unit_cogs"] == 130


# --- apply flow on throwaway sku ---
def test_apply_flow_throwaway(s):
    r = s.post(f"{BASE_URL}/api/finance/cogs/preview",
               json={"action": "add", "sku": TEST_SKU, "unit_cogs": 100, "start_date": "2025-01-01", "end_date": "2025-12-31",
                     "reason": "TEST add", "product_name": "TEST_Renamed"})
    assert r.status_code == 200, r.text
    pid = r.json()["preview_id"]
    assert DB.cogs_config.find_one({"sku": TEST_SKU}).get("history") in (None, [])
    a = s.post(f"{BASE_URL}/api/finance/cogs/apply", json={"preview_id": pid})
    assert a.status_code == 200, a.text
    assert a.json()["ok"] is True and a.json()["change_id"] == pid
    # double apply -> 409
    assert s.post(f"{BASE_URL}/api/finance/cogs/apply", json={"preview_id": pid}).status_code == 409
    assert s.post(f"{BASE_URL}/api/finance/cogs/apply", json={"preview_id": "nope"}).status_code == 404
    tl = s.get(f"{BASE_URL}/api/finance/cogs/timeline/{TEST_SKU}").json()
    assert tl["periods"] == [p for p in tl["periods"]] and len(tl["periods"]) == 1
    assert tl["periods"][0]["start"] == "2025-01-01" and tl["periods"][0]["end"] == "2025-12-31"
    assert tl["periods"][0]["unit_cogs"] == 100

    # second add: ongoing from 2026-03-01 -> gap between
    r2 = s.post(f"{BASE_URL}/api/finance/cogs/preview",
                json={"action": "add", "sku": TEST_SKU, "unit_cogs": 120, "start_date": "2026-03-01"})
    assert r2.status_code == 200, r2.text
    pid2 = r2.json()["preview_id"]
    # stale: a third preview applied first would invalidate pid2 -> do overlap + stale check
    ov = s.post(f"{BASE_URL}/api/finance/cogs/preview",
                json={"action": "add", "sku": TEST_SKU, "unit_cogs": 1, "start_date": "2025-01-01"})
    assert ov.status_code == 400
    r3 = s.post(f"{BASE_URL}/api/finance/cogs/preview",
                json={"action": "correct", "sku": TEST_SKU, "unit_cogs": 110, "start_date": "2025-01-01", "reason": "TEST fix"})
    pid3 = r3.json()["preview_id"]
    assert s.post(f"{BASE_URL}/api/finance/cogs/apply", json={"preview_id": pid3}).status_code == 200
    stale = s.post(f"{BASE_URL}/api/finance/cogs/apply", json={"preview_id": pid2})
    assert stale.status_code == 409, stale.text
    r2b = s.post(f"{BASE_URL}/api/finance/cogs/preview",
                 json={"action": "add", "sku": TEST_SKU, "unit_cogs": 120, "start_date": "2026-03-01"})
    assert s.post(f"{BASE_URL}/api/finance/cogs/apply", json={"preview_id": r2b.json()["preview_id"]}).status_code == 200
    tl = s.get(f"{BASE_URL}/api/finance/cogs/timeline/{TEST_SKU}").json()
    assert [(p["start"], p["end"], p["unit_cogs"]) for p in tl["periods"]] == [
        ("2025-01-01", "2025-12-31", 110), ("2026-03-01", "ongoing", 120)]
    assert any(g["from"] == "2026-01-01" for g in tl["gaps"]), tl["gaps"]
    assert tl["periods"][0]["corrections"] and tl["periods"][0]["corrections"][0]["from"] == 100
    audit = s.get(f"{BASE_URL}/api/finance/cogs/audit", params={"sku": TEST_SKU}).json()
    assert len(audit) == 3
    assert {x["action"] for x in audit} == {"add", "correct"}
    assert all("id" in x and "_id" not in x for x in audit)
    # delete allowed (no costed orders) -> then gone
    d = s.delete(f"{BASE_URL}/api/finance/cogs/{TEST_SKU}")
    assert d.status_code == 200
    assert DB.cogs_config.find_one({"sku": TEST_SKU}) is None


def test_delete_refused_real_sku(s):
    r = s.delete(f"{BASE_URL}/api/finance/cogs/{REAL_SKU}")
    assert r.status_code == 400
    assert DB.cogs_config.find_one({"sku": REAL_SKU}) is not None


def test_timeline_real_sku_gap_before_first(s):
    tl = s.get(f"{BASE_URL}/api/finance/cogs/timeline/{REAL_SKU}").json()
    assert tl["periods"]
    assert tl["earliest_shipment"] < tl["periods"][0]["start"]
    assert tl["gaps"][0]["from"] == tl["earliest_shipment"]


# --- profit engine VAS/NDR + baseline ---
def test_profit_all_time_baseline_and_vas(s):
    r = s.get(f"{BASE_URL}/api/profit/report", params={"start": "2024-01-01", "refresh": "true"}, timeout=180).json()
    assert r["profit"]["net_profit"] == 60798.41
    assert r["costs"]["cogs"]["amount"] == 363820.0
    v = r["costs"]["other_shiprocket"].get("vas_ndr")
    assert v and v["category"] == "VAS/NDR Charges" and v["source"] == "Manual Entry"
    assert v["included"] is True and v["amount"] == 14574
    cats = r["costs"]["other_shiprocket"]["by_category"]
    assert sum(1 for k in cats if "vas" in k.lower()) == 1, cats


def test_profit_trace_vas(s):
    t = s.get(f"{BASE_URL}/api/profit/trace", params={"component": "other_shiprocket_charges", "start": "2024-01-01"},
              timeout=180).json()
    rows = t.get("rows") or t.get("records") or []
    assert any("VAS" in str(x) for x in rows), str(t)[:800]
    ver = t.get("verification") or t.get("summary") or {}
    assert ver.get("traced") is True, ver


def test_profit_monthly_excludes_vas(s):
    r = s.get(f"{BASE_URL}/api/profit/report", params={"start": "2026-10-01", "end": "2026-10-31"}, timeout=180).json()
    v = r["costs"]["other_shiprocket"].get("vas_ndr") or {}
    assert v.get("included") is False, v
    assert "manual_vas_ndr" not in (r["costs"]["other_shiprocket"].get("by_category") or {})


def test_money_summary_net_profit(s):
    m = s.get(f"{BASE_URL}/api/money/summary", timeout=180)
    assert m.status_code == 200
    assert "60798.41" in m.text, m.text[:1500]
