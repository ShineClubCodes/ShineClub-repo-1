"""Blitzship Import Centre — acceptance tests (synthetic TESTAWB namespace; fully cleaned after)."""
import csv, io, json, os, subprocess, sys, time

API = subprocess.run(["bash", "-c", "grep REACT_APP_BACKEND_URL /app/frontend/.env | cut -d '=' -f2"],
                     capture_output=True, text=True).stdout.strip()
CJ = "/tmp/cj"

def curl(args, data=None, files=None):
    cmd = ["curl", "-s", "-b", CJ] + args
    if files:
        for k, (fn, content) in files.items():
            cmd += ["-F", f"{k}=@{fn}"]
    if data:
        cmd += ["-F", data]
    out = subprocess.run(cmd, capture_output=True, text=True).stdout
    try:
        return json.loads(out)
    except Exception:
        return {"_raw": out[:200]}

def make_csv(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f); w.writerow(header); w.writerows(rows)

def login():
    subprocess.run(["curl", "-s", "-c", CJ, "-X", "POST", f"{API}/api/auth/login",
                    "-H", "Content-Type: application/json",
                    "-d", '{"email":"shop.shineclub@gmail.com","password":"ShineClub@2026"}'],
                   capture_output=True)

def cockpit():
    d = curl(["-X", "GET", f"{API}/api/cockpit?start=2024-01-01&end=2026-12-08"])
    h = d.get("headline", d)
    g = lambda k: (h[k].get("amount") if h[k].get("amount") is not None else h[k].get("total"))
    return {k: g(k) for k in ("total_order_value", "realized_revenue", "to_be_received", "net_profit", "money_received")}, d

H = ["AWB", "Order Ref", "Transaction ID", "Amount", "Date", "Description", "Payment Mode", "COD Amount"]
def row(awb, ref, txn, amt, dt, desc, pm="COD", cod=None):
    return [awb, ref, txn, amt, dt, desc, pm, cod or ""]

results = []
def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS" if ok else "FAIL"), "-", name, ("| " + str(detail)[:110] if detail else ""))

login()
base, base_full = cockpit()
print("baseline:", base)

# ---- T1: shipping charges import (multiple genuine charges on one AWB + one on another)
r10 = [
    row("TESTAWB9001", "TESTREF1", "TXNT-001", 50, "05-12-2026", "Forward Freight", "COD", 500),
    row("TESTAWB9001", "TESTREF1", "TXNT-002", 10, "05-12-2026", "COD Handling Fee"),
    row("TESTAWB9001", "TESTREF1", "TXNT-003", 15, "06-12-2026", "Weight Discrepancy Charge"),
    row("TESTAWB9002", "TESTREF2", "TXNT-004", 45, "06-12-2026", "Forward Freight", "Prepaid"),
    row("TESTAWB9002", "TESTREF2", "TXNT-005", 30, "07-12-2026", "RTO Reverse Freight"),
]
make_csv("/tmp/bz_ship1.csv", H, r10)
t1 = curl(["-X", "POST", f"{API}/api/blitzship/imports/commit"], files={"file": ("/tmp/bz_ship1.csv", None)}, data="type=shipping_charges")
check("T1 first import inserts 5 charges", t1.get("inserted") == 5, t1)

# ---- T2: same file again → 0 new
t2 = curl(["-X", "POST", f"{API}/api/blitzship/imports/commit"], files={"file": ("/tmp/bz_ship1.csv", None)}, data="type=shipping_charges")
check("T2 re-upload same file → 0 inserted, 5 skipped", t2.get("inserted") == 0 and t2.get("skipped_duplicates") == 5, t2)

# ---- T3: report with 5 old + 5 new
r_new = r10 + [row("TESTAWB9003", "TESTREF3", f"TXNT-1{i:02d}", 20 + i, "08-12-2026", "Forward Freight") for i in range(5)]
make_csv("/tmp/bz_ship2.csv", H, r_new)
t3 = curl(["-X", "POST", f"{API}/api/blitzship/imports/commit"], files={"file": ("/tmp/bz_ship2.csv", None)}, data="type=shipping_charges")
check("T3 5 old + 5 new → 5 inserted, 5 skipped", t3.get("inserted") == 5 and t3.get("skipped_duplicates") == 5, t3)

# ---- T4: correction — same Transaction ID, new amount
make_csv("/tmp/bz_corr.csv", H, [row("TESTAWB9001", "TESTREF1", "TXNT-001", 65, "05-12-2026", "Forward Freight Revised")])
t4 = curl(["-X", "POST", f"{API}/api/blitzship/imports/commit"], files={"file": ("/tmp/bz_corr.csv", None)}, data="type=shipping_charges")
check("T4 changed charge → 1 correction (versioned)", t4.get("corrections") == 1, t4)

# ---- T5: cross-block dedup — same TXN in wallet block
pre = subprocess.run(["python3", "-c", """
from dotenv import load_dotenv; load_dotenv()
import asyncio
from database import db
async def m():
    ex=await db.financial_transactions.find_one({'tx_key':'ptx:TXNT-004','status':'active'})
    print({k:ex.get(k) for k in ('amount','tx_date','direction','category','description','status')} if ex else 'NONE')
asyncio.run(m())"""], cwd="/app/backend", capture_output=True, text=True).stdout.strip()
print("  TXNT-004 before T5:", pre)
make_csv("/tmp/bz_wallet.csv", ["Description", "Transaction ID", "Debit", "Date", "AWB"],
         [["Forward Freight (wallet debit)", "TXNT-004", 45, "06-12-2026", "TESTAWB9002"],
          ["Wallet Recharge", "TXNT-W100", 1000, "07-12-2026", ""]])
t5 = curl(["-X", "POST", f"{API}/api/blitzship/imports/commit"], files={"file": ("/tmp/bz_wallet.csv", None)}, data="type=wallet_billing")
check("T5 same tx in other block → skipped (one expense only)", t5.get("skipped_duplicates") == 1 and t5.get("inserted") == 1, t5)
sup = subprocess.run(["python3", "-c", """
from dotenv import load_dotenv; load_dotenv()
import asyncio
from database import db
async def m():
    async for t in db.financial_transactions.find({'status':'superseded'},{'tx_key':1,'amount':1,'category':1,'direction':1,'description':1,'superseded_by':1}):
        print('SUPERSEDED:',t)
asyncio.run(m())"""], cwd="/app/backend", capture_output=True, text=True).stdout.strip()
print("  after T5:", sup)

# ---- T6: reversal entry
make_csv("/tmp/bz_rev.csv", H, [row("TESTAWB9001", "TESTREF1", "TXNT-200", 65, "08-12-2026", "Reversal of Forward Freight")])
t6 = curl(["-X", "POST", f"{API}/api/blitzship/imports/commit"], files={"file": ("/tmp/bz_rev.csv", None)}, data="type=additional_charges")
txs = curl(["-X", "GET", f"{API}/api/blitzship/imports/transactions?limit=300"])
rev = [t for t in txs.get("transactions", []) if t.get("tx_key") == "ptx:blitzship:TXNT-200"]
check("T6 reversal recorded as reversal linked to original", rev and rev[0]["kind"] == "reversal" and rev[0].get("reverses"), rev[:1])

# ---- T7: unmatched queue + manual match
un = curl(["-X", "GET", f"{API}/api/blitzship/imports/transactions?matched=false&limit=100"])
check("T7 unmatched AWBs visible in queue", any(t.get("awb") == "TESTAWB9001" for t in un.get("transactions", [])), un.get("count"))
t7 = curl(["-X", "POST", f"{API}/api/blitzship/imports/transactions/ptx:blitzship:TXNT-001/match", "-H", "Content-Type: application/json", "-d", '{"shopify_order_id":"3191"}'])
check("T7b manual match with audit", t7.get("ok") is True, t7)

# ---- T8: profit engine integration
after, after_full = cockpit()
bz = (after_full.get("costs") or {}).get("blitzship_charges") or {}
exp_forward = 65 + 45 + sum(20 + i for i in range(5))  # corrected 65 (was 50) + 45 + 5 new
check("T8 blitzship_charges in profit engine", bz.get("available") and abs((bz.get("included_in") or {}).get("forward_shipping", 0) - exp_forward) < 0.01,
      {"forward": (bz.get("included_in") or {}).get("forward_shipping"), "expected": exp_forward})
check("T8b profit moved by imported net expense", abs((base["net_profit"] - after["net_profit"]) - (65 + 10 + 15 + 45 + 30 + 110 - 65)) < 0.02,
      {"before": base["net_profit"], "after": after["net_profit"]})

# ---- T9: Shiprocket figures unchanged (realized, TOV, money)
same = all(abs(after[k] - base[k]) < 0.01 for k in ("total_order_value", "realized_revenue", "to_be_received", "money_received"))
check("T9 Shiprocket/Shopify figures unchanged", same, {k: (base[k], after[k]) for k in base if k != "net_profit"})

# ---- T10: reverse import → transactions reversed, profit restored
imp_list = curl(["-X", "GET", f"{API}/api/blitzship/imports"])["imports"]
rev_results = []
for i in imp_list:
    if i["filename"].startswith("bz_"):
        rev_results.append(curl(["-X", "POST", f"{API}/api/blitzship/imports/{i['id']}/reverse"]))
restored, _ = cockpit()
check("T10 reverse imports → profit restored to baseline", abs(restored["net_profit"] - base["net_profit"]) < 0.01,
      {"baseline": base["net_profit"], "restored": restored["net_profit"], "reversed": len(rev_results)})

# ---- cleanup test artifacts (TESTAWB/TXNT namespace only)
cleanup = subprocess.run(["python3", "-c", """
from dotenv import load_dotenv; load_dotenv()
import asyncio
from database import db
async def m():
    a=await db.financial_transactions.delete_many({'provider':'blitzship','awb':{'$regex':'^TESTAWB'}})
    a2=await db.financial_transactions.delete_many({'provider':'blitzship','tx_key':{'$regex':'TXNT'}})
    b=await db.blitzship_financial_imports.delete_many({'filename':{'$regex':'^bz_'}})
    print('cleaned txs:',a.deleted_count,'imports:',b.deleted_count)
asyncio.run(m())"""], cwd="/app/backend", capture_output=True, text=True)
print(cleanup.stdout.strip())
final, _ = cockpit()
check("T11 cleanup complete, profit at baseline", abs(final["net_profit"] - base["net_profit"]) < 0.01, final)

print()
print("ALL PASS" if all(results) else f"{results.count(False)} TEST(S) FAILED")
sys.exit(0 if all(results) else 1)
