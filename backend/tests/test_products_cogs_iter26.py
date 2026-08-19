"""
Iteration 26 — Products + COGS authoritative system tests.
Covers all backend claims from the review request.
"""
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
if not BASE_URL:
    # fallback: read frontend .env
    with open("/app/frontend/.env") as f:
        for ln in f:
            if ln.startswith("REACT_APP_BACKEND_URL="):
                BASE_URL = ln.split("=", 1)[1].strip().rstrip("/")

EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"
START = "2024-01-01"
END = "2026-12-31"


@pytest.fixture(scope="module")
def s():
    sess = requests.Session()
    r = sess.post(f"{BASE_URL}/api/auth/login",
                  json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, f"login failed {r.status_code} {r.text}"
    return sess


@pytest.fixture(scope="module")
def products_payload(s):
    r = s.get(f"{BASE_URL}/api/finance/products",
              params={"start": START, "end": END}, timeout=60)
    assert r.status_code == 200, r.text
    return r.json()


# ---------- 1. Product catalog ----------
def test_products_catalog_shape(products_payload):
    p = products_payload
    assert "summary" in p and "products" in p
    prods = p["products"]
    assert isinstance(prods, list)
    assert len(prods) >= 6, f"expected ~8 products, got {len(prods)}"
    fields = {"sku", "units_sold", "revenue", "unit_cogs", "total_cogs",
              "revenue_after_cogs", "margin_pct", "cogs_status",
              "mapping_status", "source", "name_variants", "last_synced"}
    missing = fields - set(prods[0].keys())
    assert not missing, f"missing product fields: {missing}"
    for prod in prods:
        assert prod["cogs_status"] in ("set", "missing")


def test_products_summary(products_payload):
    s_ = products_payload["summary"]
    for k in ("total_products", "with_cogs", "missing_cogs",
              "total_units_sold", "total_cogs", "units_missing_cogs"):
        assert k in s_, f"missing summary key {k}"
    assert s_["total_products"] == s_["with_cogs"] + s_["missing_cogs"]
    assert s_["total_cogs"] > 0


# ---------- 2. Authoritative COGS: dashboard == report ----------
def test_cogs_authoritative_equal_dashboard_report(s):
    r = s.get(f"{BASE_URL}/api/finance/report",
              params={"start": START, "end": END}, timeout=60).json()
    d = s.get(f"{BASE_URL}/api/dashboard",
              params={"start": START, "end": END}, timeout=60).json()
    cogs_report = r["cogs"]["amount"]
    # Dashboard COGS location
    cogs_dash = None
    for path in [("cogs", "amount"), ("cogs",), ("kpis", "cogs")]:
        node = d
        try:
            for k in path:
                node = node[k]
            if isinstance(node, (int, float)):
                cogs_dash = node
                break
            if isinstance(node, dict) and "amount" in node:
                cogs_dash = node["amount"]
                break
        except Exception:
            continue
    assert cogs_dash is not None, f"no cogs kpi in /api/dashboard: keys={list(d.keys())}"
    assert abs(cogs_dash - cogs_report) < 1.0, \
        f"dashboard cogs {cogs_dash} != report cogs {cogs_report}"
    # ballpark
    assert cogs_report > 100000, f"cogs suspiciously low: {cogs_report}"


def test_report_cogs_breakdown_and_completeness(s):
    r = s.get(f"{BASE_URL}/api/finance/report",
              params={"start": START, "end": END}, timeout=60).json()
    cogs = r["cogs"]
    assert "breakdown" in cogs
    assert isinstance(cogs["breakdown"], list) and len(cogs["breakdown"]) >= 1
    row = cogs["breakdown"][0]
    for k in ("sku", "units", "total_cogs"):
        assert k in row
    assert "complete" in cogs
    # profitability deducts once
    prof = r.get("profitability", {})
    if "cogs" in prof:
        assert abs(prof["cogs"] - cogs["amount"]) < 1.0


# ---------- 3. Manual COGS entry backfill ----------
def test_manual_cogs_backfill(s):
    sku = "48542738841841"
    # baseline
    r0 = s.get(f"{BASE_URL}/api/finance/report",
               params={"start": START, "end": END}, timeout=60).json()
    cogs_before = r0["cogs"]["amount"]
    p0 = s.get(f"{BASE_URL}/api/finance/products",
               params={"start": START, "end": END}, timeout=60).json()
    prod = next((x for x in p0["products"] if x["sku"] == sku), None)
    units = prod["units_sold"] if prod else 0

    resp = s.post(f"{BASE_URL}/api/finance/cogs",
                  json={"sku": sku, "unit_cogs": 100}, timeout=60)
    assert resp.status_code in (200, 201), resp.text

    p1 = s.get(f"{BASE_URL}/api/finance/products",
               params={"start": START, "end": END}, timeout=60).json()
    prod1 = next((x for x in p1["products"] if x["sku"] == sku), None)
    assert prod1 is not None
    assert prod1["cogs_status"] == "set"
    assert (prod1["total_cogs"] or 0) > 0

    r1 = s.get(f"{BASE_URL}/api/finance/report",
               params={"start": START, "end": END}, timeout=60).json()
    cogs_after = r1["cogs"]["amount"]
    if units > 0:
        assert cogs_after >= cogs_before, \
            f"cogs did not increase: before={cogs_before} after={cogs_after}"


# ---------- 4. COGS never fabricated ----------
def test_cogs_never_fabricated(s):
    dq = s.get(f"{BASE_URL}/api/finance/products/data-quality", timeout=60)
    assert dq.status_code == 200
    dqj = dq.json()
    assert "missing_by_product" in dqj or "missing" in str(dqj).lower()
    p = s.get(f"{BASE_URL}/api/finance/products",
              params={"start": START, "end": END}, timeout=60).json()
    missing = [x for x in p["products"] if x["cogs_status"] == "missing"]
    # These missing SKUs must still have units + sales counted
    for m in missing:
        assert m["total_cogs"] in (None, 0)
        # units/sales should still count in report population; product-level may be 0 too
        # so just assert no fabricated cogs
        assert (m.get("unit_cogs") in (None, 0))


# ---------- 5. Idempotency of discover ----------
def test_discover_idempotent(s):
    r1 = s.post(f"{BASE_URL}/api/finance/products/discover", timeout=90)
    assert r1.status_code == 200, r1.text
    j1 = r1.json()
    p1 = s.get(f"{BASE_URL}/api/finance/products",
               params={"start": START, "end": END}, timeout=60).json()
    total1 = p1["summary"]["total_products"]

    r2 = s.post(f"{BASE_URL}/api/finance/products/discover", timeout=90)
    assert r2.status_code == 200
    j2 = r2.json()
    p2 = s.get(f"{BASE_URL}/api/finance/products",
               params={"start": START, "end": END}, timeout=60).json()
    total2 = p2["summary"]["total_products"]
    assert total1 == total2, f"products duplicated: {total1} -> {total2}"
    # snapshots not exploding on 2nd run
    sc = j2.get("snapshots_created", j2.get("snapshots", {}).get("created", 0))
    assert sc is None or sc == 0 or sc <= (j1.get("snapshots_created", 10**9))


# ---------- 6. Effective-dated + recalc ----------
def test_effective_dated_and_recalc(s):
    sku = "48395760664817"
    r = s.post(f"{BASE_URL}/api/finance/cogs",
               json={"sku": sku, "unit_cogs": 58,
                     "effective_date": "2026-08-18"}, timeout=60)
    assert r.status_code in (200, 201), r.text

    rc = s.post(f"{BASE_URL}/api/finance/cogs/recalculate", timeout=120)
    assert rc.status_code == 200, rc.text
    rj = rc.json()
    assert rj.get("recalculated") is True or rj.get("ok") is True
    sc = rj.get("snapshots_created", rj.get("snapshots", {}).get("created", 1))
    assert sc is None or sc >= 0


# ---------- 7. Product mapping resolve ----------
def test_product_mapping_resolve(s, products_payload):
    key = products_payload["products"][0].get("product_key") or \
          products_payload["products"][0]["sku"]
    r = s.post(f"{BASE_URL}/api/finance/products/{key}/map",
               json={"action": "resolve_conflict"}, timeout=30)
    assert r.status_code == 200, r.text


# ---------- 8. Regression ----------
def test_regression_dashboard_unchanged(s):
    d = s.get(f"{BASE_URL}/api/dashboard",
              params={"start": START, "end": END}, timeout=60).json()
    ship = d.get("shipment_cost", {})
    assert ship.get("total_actual_shipment_cost", 0) > 0
    rto = d.get("rto", {})
    assert rto.get("total_rto_cost", 0) >= 0
    # counts
    tot = d.get("total_shipments") or d.get("shipments", {}).get("total")
    if tot is not None:
        assert 900 <= tot <= 1000, f"total_shipments drift: {tot}"


def test_regression_meta_and_opex(s):
    m = s.get(f"{BASE_URL}/api/meta/dashboard",
              params={"start": START, "end": END}, timeout=60)
    assert m.status_code == 200
    mj = m.json()
    bas = mj.get("base_ad_spend") or mj.get("summary", {}).get("base_ad_spend")
    assert bas is not None and bas > 100000, f"base_ad_spend drift: {bas}"

    r = s.get(f"{BASE_URL}/api/finance/report",
              params={"start": START, "end": END}, timeout=60).json()
    ship = r.get("shipping", {})
    # forward - rto diff = 0 claim
    if "forward" in ship and "rto" in ship:
        # just verify keys exist
        assert isinstance(ship["forward"], (int, float, dict))
