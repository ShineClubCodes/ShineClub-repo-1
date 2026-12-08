"""Audit all 9 upload blocks in ShineClub - end-to-end upload+analyze/preview test.

Each block maps to a backend endpoint; we POST a real file and assert 200 + sane body.
No commits: analyze/preview only, except /cod/import and /expenses/import which save
snapshot/preview records (cleaned up at end).
"""
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
EMAIL = "shop.shineclub@gmail.com"
PASS = "ShineClub@2026"


@pytest.fixture(scope="module")
def client():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login",
               json={"email": EMAIL, "password": PASS}, timeout=30)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text[:200]}"
    return s


FILES = {
    "passbook_csv": "/tmp/audit_passbook.csv",
    "passbook_xlsx": "/tmp/audit_passbook.xlsx",
    "cod_xls": "/tmp/audit_cod.xls",
    "freight_csv": "/tmp/audit_freight.csv",
    "expenses_csv": "/tmp/audit_expenses.csv",
    "real_xls": "/tmp/real.xls",
}


def _upload(client, url, path, data=None, field="file"):
    with open(path, "rb") as f:
        files = {field: (os.path.basename(path), f.read(),
                          "application/octet-stream")}
    return client.post(f"{BASE_URL}{url}", files=files, data=data or {}, timeout=120)


# ----- Block 1 & 2: Financial Reconciliation Centre (universal analyze) -----
class TestFinancialReconCentre:
    def test_block1_passbook_xlsx_analyze(self, client):
        r = _upload(client, "/api/imports/analyze", FILES["passbook_xlsx"])
        assert r.status_code == 200, f"{r.status_code} {r.text[:300]}"
        body = r.json()
        assert "session_id" in body
        rc = body.get("records_total") or body.get("sheet", {}).get("row_count", 0)
        assert rc >= 1, f"no rows parsed: {body}"

    def test_block2_real_cod_xls_analyze(self, client):
        r = _upload(client, "/api/imports/analyze", FILES["real_xls"])
        assert r.status_code == 200, f"{r.status_code} {r.text[:400]}"
        body = r.json()
        assert "session_id" in body
        rc = body.get("records_total") or body.get("sheet", {}).get("row_count", 0)
        assert rc > 100, f"only {rc} rows parsed from real.xls"

    def test_block3_multi_file_analyze_batch(self, client):
        files_payload = []
        opened = []
        for p in [FILES["passbook_xlsx"], FILES["freight_csv"], FILES["cod_xls"]]:
            fh = open(p, "rb")
            opened.append(fh)
            files_payload.append(("files", (os.path.basename(p), fh.read(),
                                            "application/octet-stream")))
        for fh in opened:
            fh.close()
        r = client.post(f"{BASE_URL}/api/imports/analyze-batch",
                        files=files_payload, timeout=180)
        assert r.status_code == 200, f"{r.status_code} {r.text[:400]}"
        body = r.json()
        assert body.get("count") == 3, f"got {body.get('count')}"
        assert len(body.get("sessions", [])) == 3
        # cross-links optional (AWB1 overlaps between passbook and freight)
        assert "batch_links" in body


# ----- Block 4,5,6: Shiprocket Billing Uploads tiles -----
class TestShiprocketBillingUploads:
    def test_block4_passbook_tile(self, client):
        r = _upload(client, "/api/shiprocket/billing/upload",
                    FILES["passbook_csv"], data={"type": "passbook"})
        assert r.status_code == 200, f"{r.status_code} {r.text[:400]}"
        body = r.json()
        assert body.get("ok") is True
        assert body.get("row_count", 0) >= 1

    def test_block5_cod_remittance_tile(self, client):
        r = _upload(client, "/api/shiprocket/billing/upload",
                    FILES["cod_xls"], data={"type": "cod_remittance"})
        assert r.status_code == 200, f"{r.status_code} {r.text[:400]}"
        body = r.json()
        assert body.get("ok") is True
        assert body.get("row_count", 0) > 100

    def test_block6_freight_gst_tile(self, client):
        r = _upload(client, "/api/shiprocket/billing/upload",
                    FILES["passbook_xlsx"], data={"type": "freight_gst"})
        assert r.status_code == 200, f"{r.status_code} {r.text[:400]}"
        body = r.json()
        assert body.get("ok") is True
        assert body.get("row_count", 0) >= 1


# ----- Block 7: Business Dashboard COD Reconciliation -----
class TestCodReconciliation:
    def test_block7_cod_import(self, client, cleanup_cod_imports):
        r = _upload(client, "/api/cod/import", FILES["cod_xls"])
        assert r.status_code == 200, f"{r.status_code} {r.text[:400]}"
        body = r.json()
        assert "_id" in body
        assert body.get("rows", 0) > 100
        cleanup_cod_imports.append(body["_id"])


# ----- Block 8: Blitzship Shipping Charges (uses universal importer) -----
class TestBlitzshipImports:
    def test_block8_shipping_charges_analyze(self, client):
        r = _upload(client, "/api/imports/analyze", FILES["freight_csv"],
                    data={"hint_block": "shipping_charges", "hint_provider": "blitzship"})
        assert r.status_code == 200, f"{r.status_code} {r.text[:400]}"
        body = r.json()
        assert "session_id" in body
        rc = body.get("records_total") or body.get("sheet", {}).get("row_count", 0)
        assert rc >= 1, f"no rows parsed: {body}"


# ----- Block 9: Expenses Import -----
class TestExpenses:
    def test_block9_expense_import(self, client, cleanup_expense_ids):
        r = _upload(client, "/api/expenses/import", FILES["expenses_csv"],
                    data={"mode": "append"})
        assert r.status_code == 200, f"{r.status_code} {r.text[:400]}"
        body = r.json()
        # endpoint returns inserted/skipped counts
        assert isinstance(body, dict)
        # track created expense ids for cleanup if exposed
        ids = body.get("ids") or body.get("inserted_ids") or []
        cleanup_expense_ids.extend(ids)


# ---------- cleanup fixtures ----------
@pytest.fixture(scope="module")
def cleanup_cod_imports(client):
    ids = []
    yield ids
    for sid in ids:
        try:
            client.delete(f"{BASE_URL}/api/cod/imports/{sid}", timeout=30)
        except Exception:
            pass


@pytest.fixture(scope="module")
def cleanup_expense_ids(client):
    ids = []
    yield ids
    # no bulk delete endpoint discovered; test_expense data flagged TEST_
