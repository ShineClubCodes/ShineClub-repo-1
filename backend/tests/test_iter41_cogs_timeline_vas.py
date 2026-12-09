# Iteration 41: Manual VAS/NDR setting, removed audit routes, preserved importer, date-wise COGS periods
import os
import uuid
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"


@pytest.fixture(scope="module")
def s():
    sess = requests.Session()
    r = sess.post(f"{BASE_URL}/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
    if r.status_code != 200:
        pytest.skip("login failed")
    yield sess
    # always reset manual VAS/NDR to 0
    sess.post(f"{BASE_URL}/api/profit/settings", json={"manual_vas_ndr": 0})


@pytest.fixture(scope="module")
def sku(s):
    k = f"TEST_SKU_{uuid.uuid4().hex[:8]}"
    yield k
    s.delete(f"{BASE_URL}/api/finance/cogs/{k}")


# ---- Removed / preserved routes ----
class TestRoutes:
    def test_audit_removed(self, s):
        r = s.post(f"{BASE_URL}/api/audit/analyze")
        assert r.status_code in (404, 405)
        r2 = s.get(f"{BASE_URL}/api/audit/analyze")
        assert r2.status_code == 404

    def test_imports_analyze_exists(self, s):
        r = s.post(f"{BASE_URL}/api/imports/analyze")
        assert r.status_code == 422

    def test_recon_summary_ok(self, s):
        r = s.get(f"{BASE_URL}/api/recon/summary")
        assert r.status_code == 200

    def test_expenses_import_csv(self, s):
        csv = "date,category,description,amount\n2026-01-05,Software,TEST_iter41 expense,1\n"
        r = s.post(f"{BASE_URL}/api/expenses/import",
                   files={"file": ("TEST_exp.csv", csv, "text/csv")})
        print(r.status_code, r.text[:400])
        assert r.status_code == 200


# ---- Manual VAS / NDR ----
class TestManualVas:
    def test_negative_rejected(self, s):
        r = s.post(f"{BASE_URL}/api/profit/settings", json={"manual_vas_ndr": -5})
        assert r.status_code == 400

    def test_non_number_rejected(self, s):
        r = s.post(f"{BASE_URL}/api/profit/settings", json={"manual_vas_ndr": "abc"})
        assert r.status_code == 400

    def test_set_and_engine_includes(self, s):
        r = s.post(f"{BASE_URL}/api/profit/settings", json={"manual_vas_ndr": 1234.5})
        assert r.status_code == 200
        g = s.get(f"{BASE_URL}/api/profit/settings").json()
        assert g["manual_vas_ndr"] == 1234.5
        assert g["manual_vas_ndr_updated_at"]
        r0 = s.post(f"{BASE_URL}/api/profit/settings", json={"manual_vas_ndr": 0})
        assert r0.status_code == 200
        assert s.get(f"{BASE_URL}/api/profit/settings").json()["manual_vas_ndr"] == 0


# ---- COGS periods ----
class TestCogsPeriods:
    def test_flow(self, s, sku):
        u = f"{BASE_URL}/api/finance/cogs/period"
        r = s.post(u, json={"sku": sku, "unit_cogs": 100, "start_date": "2025-01-01", "reason": "TEST initial"})
        assert r.status_code == 200, r.text
        # later start auto-closes ongoing
        r = s.post(u, json={"sku": sku, "unit_cogs": 120, "start_date": "2025-06-01"})
        assert r.status_code == 200, r.text
        tl = s.get(f"{BASE_URL}/api/finance/cogs/timeline/{sku}").json()
        p = tl["periods"]
        assert len(p) == 2
        assert p[0]["end"] == "2025-05-31"
        assert p[1]["end"] == "ongoing" and p[1]["unit_cogs"] == 120
        # overlap rejected
        r = s.post(u, json={"sku": sku, "unit_cogs": 90, "start_date": "2025-03-01", "end_date": "2025-04-01"})
        assert r.status_code == 400 and "overlap" in r.json()["detail"].lower()
        # negative rejected / bad date / end<start
        assert s.post(u, json={"sku": sku, "unit_cogs": -1, "start_date": "2026-01-01"}).status_code == 400
        assert s.post(u, json={"sku": sku, "unit_cogs": 1, "start_date": "bad"}).status_code == 400
        assert s.post(u, json={"sku": sku, "unit_cogs": 1, "start_date": "2024-05-01", "end_date": "2024-04-01"}).status_code == 400
        # historical period with gap before the first period
        r = s.post(u, json={"sku": sku, "unit_cogs": 80, "start_date": "2024-01-01", "end_date": "2024-06-30"})
        assert r.status_code == 200, r.text
        tl = s.get(f"{BASE_URL}/api/finance/cogs/timeline/{sku}").json()
        assert len(tl["periods"]) == 3
        assert tl["gaps"] and tl["gaps"][0]["from"] == "2024-07-01" and tl["gaps"][0]["to"] == "2024-12-31"
        # correct a historical period
        r = s.put(u, json={"sku": sku, "start_date": "2025-01-01", "unit_cogs": 105, "reason": "TEST fix"})
        assert r.status_code == 200, r.text
        tl = s.get(f"{BASE_URL}/api/finance/cogs/timeline/{sku}").json()
        p = [x for x in tl["periods"] if x["start"] == "2025-01-01"][0]
        assert p["unit_cogs"] == 105
        assert p["corrections"][0]["from"] == 100 and p["corrections"][0]["to"] == 105
        assert p["end"] == "2025-05-31"
        # correct missing period
        assert s.put(u, json={"sku": sku, "start_date": "2023-01-01", "unit_cogs": 1}).status_code == 400

    def test_timeline_unknown(self, s):
        r = s.get(f"{BASE_URL}/api/finance/cogs/timeline/TEST_NOPE_{uuid.uuid4().hex[:6]}")
        assert r.status_code == 200 and r.json()["periods"] == []

    def test_delete(self, s, sku):
        r = s.delete(f"{BASE_URL}/api/finance/cogs/{sku}")
        assert r.status_code == 200
        assert s.get(f"{BASE_URL}/api/finance/cogs/timeline/{sku}").json()["periods"] == []
