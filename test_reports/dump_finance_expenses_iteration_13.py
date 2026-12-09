#!/usr/bin/env python3
import json
from collections import defaultdict
import requests

API = "https://bi-dashboard-44--353jhr33.preview.emergentagent.com/api"
s = requests.Session()
r = s.post(f"{API}/auth/login", json={"email":"shop.shineclub@gmail.com","password":"ShineClub@2026"}, timeout=30)
r.raise_for_status()
data = s.get(f"{API}/finance/expenses", timeout=30).json()
by = defaultdict(float)
for e in data["expenses"]:
    by[e["finance_category"]] += e["amount"]
print(json.dumps({"operating_total": data.get("operating_total"), "by_category": data.get("by_category"), "calc_by": dict(by), "expenses": data["expenses"]}, indent=2, ensure_ascii=False))