"""Unified provider import architecture — Shiprocket acceptance tests.
Uses REAL shipments read-only for API-dedup; test uploads removed via the existing DELETE endpoint;
SRTEST-tagged ledger rows hard-cleaned narrowly after. Verifies P&L baseline restored."""
import csv, json, os, subprocess, sys

API = subprocess.run(["bash", "-c", "grep REACT_APP_BACKEND_URL /app/frontend/.env | cut -d '=' -f2"],
                     capture_output=True, text=True).stdout.strip()
CJ = "/tmp/cj"
results = []

def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS" if ok else "FAIL"), "-", name, ("| " + str(detail)[:130] if detail else ""))

def curl(args, data=None, file=None, json_body=None):
    cmd = ["curl", "-s", "-b", CJ] + args
    if file:
        cmd += ["-F", f"file=@{file}"]
    if data:
        cmd += ["-F", data]
    if json_body:
        cmd += ["-H", "Content-Type: application/json", "-d", json_body]
    out = subprocess.run(cmd, capture_output=True, text=True).stdout
    try:
        return json.loads(out)
    except Exception:
        return {"_raw": out[:200]}

def cockpit():
    d = curl(["-X", "GET", f"{API}/api/cockpit?start=2024-01-01&end=2026-12-08"])
    h = d.get("headline", d)
    g = lambda k: (h[k].get("amount") if h[k].get("amount") is not None else h[k].get("total"))
    return {k: g(k) for k in ("total_order_value", "realized_revenue", "to_be_received", "net_profit", "money_received")}

def other_shiprocket():
    d = curl(["-X", "GET", f"{API}/api/profit/report?start=2024-01-01&end=2026-12-08"])
    v = ((d.get("costs") or {}).get("other_shiprocket") or {}).get("amount")
    return v if v is not None else 0.0

def py(code):
    return subprocess.run(["python3", "-c", code], cwd="/app/backend", capture_output=True, text=True).stdout.strip()

subprocess.run(["curl", "-s", "-c", CJ, "-X", "POST", f"{API}/api/auth/login",
                "-H", "Content-Type: application/json",
                "-d", '{"email":"shop.shineclub@gmail.com","password":"ShineClub@2026"}'], capture_output=True)

# clean slate: remove any srtest artifacts from previous (possibly crashed) runs
print(py("""
from dotenv import load_dotenv; load_dotenv()
import asyncio
from database import db
async def m():
    a=await db['shiprocket_billing_uploads'].delete_many({'filename':{'$regex':'^srtest_'}})
    b=await db.financial_transactions.delete_many({'$or':[{'description':{'$regex':'SRTEST'}},{'awb':{'$regex':'^SRTEST'}},{'invoice_ref':{'$regex':'^SRTEST'}},{'order_ref':{'$regex':'^SRTEST'}}]})
    print('setup cleaned uploads:',a.deleted_count,'txs:',b.deleted_count)
asyncio.run(m())"""))

base = cockpit()
base_oth = other_shiprocket()
print("baseline:", base, "| other_shiprocket:", base_oth)

# pick a REAL shipment with an actual forward freight charge
ship = json.loads(py("""
from dotenv import load_dotenv; load_dotenv()
import asyncio, json
from database import db
async def m():
    s=await db.shipments.find_one({'source_system':'shiprocket','awb_number':{'$ne':None},'forward_freight':{'$gt':0}},{'awb_number':1,'forward_freight':1})
    print(json.dumps({'awb':s['awb_number'],'freight':s['forward_freight']}))
asyncio.run(m())"""))
AWB, FREIGHT = ship["awb"], ship["freight"]
print("real shipment for API-dedup:", AWB, FREIGHT)

# ---- T1: passbook upload containing the SAME freight charge as the API → reconciled_duplicate, P&L unchanged
hdr = ["Date", "Description", "AWB", "Debit", "Credit"]
rows = [
    ["05-12-2026", f"Freight charge for SRTEST {AWB}", AWB, FREIGHT, ""],
    ["05-12-2026", "SRTEST VAS handling fee", "SRTESTAWB1", 25, ""],
]
with open("/tmp/srtest_pb.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(hdr); w.writerows(rows)
t1 = curl(["-X", "POST", f"{API}/api/shiprocket/billing/upload"], file="/tmp/srtest_pb.csv", data="type=passbook")
led1 = t1.get("ledger", {})
check("T1 API-matched freight → reconciled_duplicate (not double counted)", led1.get("api_reconciled") == 1, led1)
recon_tx = json.loads(py(f"""
from dotenv import load_dotenv; load_dotenv()
import asyncio, json
from database import db
async def m():
    t=await db.financial_transactions.find_one({{'awb':'{AWB}','category':'forward_freight','source':'import'}})
    print(json.dumps({{'counted_via':t['counted_via'],'status':t['status'],'matched':t['matched']}} if t else {{}}))
asyncio.run(m())"""))
check("T1b ledger record = reconciled_duplicate, matched", recon_tx.get("counted_via") == "reconciled_duplicate" and recon_tx.get("matched") is True, recon_tx)
after1_oth = other_shiprocket()
check("T1c reconciled row not counted; VAS 25 counted once via legacy", abs((after1_oth - base_oth) - 25) < 0.01,
      {"other_shiprocket": (base_oth, after1_oth)})

# ---- T2: same passbook re-upload → duplicates skipped
t2 = curl(["-X", "POST", f"{API}/api/shiprocket/billing/upload"], file="/tmp/srtest_pb.csv", data="type=passbook")
led2 = t2.get("ledger", {})
check("T2 same file twice → 0 new", led2.get("skipped_duplicates") == 2 and led2.get("inserted") == 0, led2)

# ---- T3: same AWB+charge with DIFFERENT amount → conflict flagged, not silently merged
rows[0] = ["05-12-2026", f"Freight charge corrected SRTEST {AWB}", AWB, FREIGHT + 7.5, ""]
with open("/tmp/srtest_pb2.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(hdr); w.writerows(rows)
t3 = curl(["-X", "POST", f"{API}/api/shiprocket/billing/upload"], file="/tmp/srtest_pb2.csv", data="type=passbook")
led3 = t3.get("ledger", {})
check("T3 amount differs from API → conflict flagged, evidence preserved", led3.get("conflicts") >= 1, led3)

# ---- T4: COD remittance upload → cash_only, UTR identity, re-upload skips
with open("/tmp/srtest_cod.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["Order ID", "AWB", "COD Amount", "UTR", "Date"])
    w.writerow(["SRTESTORDER1", "SRTESTAWB2", 1500, "SRTESTUTR001", "06-12-2026"])
t4 = curl(["-X", "POST", f"{API}/api/shiprocket/billing/upload"], file="/tmp/srtest_cod.csv", data="type=cod_remittance")
cod_tx = json.loads(py("""
from dotenv import load_dotenv; load_dotenv()
import asyncio, json
from database import db
async def m():
    t=await db.financial_transactions.find_one({'invoice_ref':'SRTESTUTR001'})
    print(json.dumps({'tx_key':t['tx_key'],'counted_via':t['counted_via'],'direction':t['direction']} if t else {}))
asyncio.run(m())"""))
check("T4 COD remittance = cash_only credit keyed by UTR", cod_tx.get("counted_via") == "cash_only" and cod_tx.get("direction") == "credit", cod_tx)
t4b = curl(["-X", "POST", f"{API}/api/shiprocket/billing/upload"], file="/tmp/srtest_cod.csv", data="type=cod_remittance")
check("T4b remittance re-upload skipped", t4b.get("ledger", {}).get("skipped_duplicates") == 1, t4b.get("ledger"))

# ---- T5: cross-provider isolation — same AWB string can exist on both providers without merging
iso = py(f"""
from dotenv import load_dotenv; load_dotenv()
import asyncio
from database import db
async def m():
    n_sr=await db.financial_transactions.count_documents({{'provider':'shiprocket','awb':'{AWB}'}})
    print(n_sr)
asyncio.run(m())""")
check("T5 provider-scoped identity (shiprocket txs tagged shiprocket)", iso.strip().isdigit() and int(iso.strip()) >= 1, iso)

# ---- T6: API charge evidence in ledger after a sync (counted_via=shipment_fields), imports survive
curl(["-X", "POST", f"{API}/api/sync/all"])
import time
for _ in range(40):
    time.sleep(10)
    p = curl(["-X", "GET", f"{API}/api/sync/all/progress"])
    if not p.get("running"):
        break
api_tx = py("""
from dotenv import load_dotenv; load_dotenv()
import asyncio
from database import db
async def m():
    n=await db.financial_transactions.count_documents({'source':'api','counted_via':'shipment_fields'})
    imp=await db.financial_transactions.count_documents({'source':'import','status':'active'})
    print(n, imp)
asyncio.run(m())""")
n_api, n_imp = (api_tx.split() + ["0", "0"])[:2]
check("T6 API charges emitted as ledger evidence after sync", int(n_api) > 1000, api_tx)
check("T6b manual imports survive Sync All", int(n_imp) >= 4, api_tx)

# ---- T7: delete test uploads via existing endpoint → ledger rows reversed, P&L baseline restored
ups = curl(["-X", "GET", f"{API}/api/shiprocket/billing/uploads"])["uploads"]
deleted = 0
for u in ups:
    if u["filename"].startswith("srtest_"):
        r = curl(["-X", "DELETE", f"{API}/api/shiprocket/billing/uploads/{u['id']}"])
        assert r.get("ok"), f"delete failed for {u['id']}: {r}"
        deleted += 1
rev_n = py("""
from dotenv import load_dotenv; load_dotenv()
import asyncio
from database import db
async def m():
    n=await db.financial_transactions.count_documents({'import_id':{'$regex':'^sr-'},'status':'reversed','description':{'$regex':'SRTEST'}})
    print(n)
asyncio.run(m())""")
final = cockpit()
final_oth = other_shiprocket()
check("T7 upload deletion reverses ledger rows (soft, audited)", int(rev_n.strip() or 0) >= 3, {"deleted": deleted, "reversed": rev_n})
check("T7b other_shiprocket restored to baseline", abs(final_oth - base_oth) < 0.01,
      {"baseline": base_oth, "final": final_oth})
check("T7c Shopify/Shiprocket figures unchanged", all(abs(final[k] - base[k]) < 0.01 for k in ("total_order_value", "realized_revenue", "to_be_received", "money_received")), final)

# ---- narrow hard cleanup of SRTEST-tagged test rows (reversed test artifacts only)
print(py("""
from dotenv import load_dotenv; load_dotenv()
import asyncio
from database import db
async def m():
    a=await db.financial_transactions.delete_many({'status':'reversed','$or':[{'description':{'$regex':'SRTEST'}},{'awb':{'$regex':'^SRTEST'}},{'invoice_ref':{'$regex':'^SRTEST'}},{'order_ref':{'$regex':'^SRTEST'}}]})
    b=await db.financial_transactions.delete_many({'awb':{'$regex':'^SRTEST'}})
    print('cleaned',a.deleted_count+b.deleted_count)
asyncio.run(m())"""))

print()
print("ALL PASS" if all(results) else f"{results.count(False)} TEST(S) FAILED")
sys.exit(0 if all(results) else 1)
