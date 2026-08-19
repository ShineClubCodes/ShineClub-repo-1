import requests, os, json, time
BASE = os.environ["REACT_APP_BACKEND_URL"].rstrip("/")
s = requests.Session()
r = s.post(f"{BASE}/api/auth/login", json={"email":"shop.shineclub@gmail.com","password":"ShineClub@2026"})
print("LOGIN:", r.status_code)

# Sync all POST
r = s.post(f"{BASE}/api/sync/all")
print("POST /api/sync/all:", r.status_code, r.text[:300])

# Progress
r = s.get(f"{BASE}/api/sync/all/progress")
print("GET progress:", r.status_code)
j = r.json()
print("running:", j.get("running"), "finished:", j.get("finished"), "summary:", j.get("summary"))
print("steps count:", len(j.get("steps",[])))
print("steps keys:", [s["key"] for s in j.get("steps",[])])
comps = j.get("components",{})
for k,v in comps.items():
    print(f"  {k}: {v.get('status')}")

# Idempotency: population summary twice
r1 = s.get(f"{BASE}/api/recon/population/summary?start=2015-01-01&end=2035-12-31").json()
print("POP1:", r1.get("total_shipments"), r1.get("shipped_orders"))
time.sleep(10)
r2 = s.get(f"{BASE}/api/recon/population/summary?start=2015-01-01&end=2035-12-31").json()
print("POP2:", r2.get("total_shipments"), r2.get("shipped_orders"))

# Regression
r = s.get(f"{BASE}/api/finance/report?start=2024-01-01&end=2026-12-31").json()
print("FIN orders.count:", r.get("orders",{}).get("count"), "shipped:", r.get("orders",{}).get("shipped"))
print("FIN net_sales:", r.get("net_sales"), "other_expenses:", r.get("other_expenses"))

r = s.get(f"{BASE}/api/dashboard").json()
k = r.get("kpis",{})
print("DASH total_orders:", k.get("total_orders"),"rto_rate:", k.get("rto_rate"),"aov:", k.get("aov"))

r = s.get(f"{BASE}/api/meta/dashboard").json()
print("META shiprocket_ref.orders:", r.get("shiprocket_ref",{}).get("orders"))
