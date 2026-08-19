"""Iteration 27 — Suggested merges + AI Business Analyst.
Grounding assertions: AI numbers must come from the fact pack; no auto-merge.
"""
import os
import time
import pytest
import requests

def _load_url():
    u = os.environ.get("REACT_APP_BACKEND_URL")
    if not u:
        from pathlib import Path
        for line in Path("/app/frontend/.env").read_text().splitlines():
            if line.startswith("REACT_APP_BACKEND_URL="):
                u = line.split("=", 1)[1].strip()
                break
    assert u, "REACT_APP_BACKEND_URL not set"
    return u.rstrip("/")

BASE_URL = _load_url()
EMAIL = "shop.shineclub@gmail.com"
PASSWORD = "ShineClub@2026"


@pytest.fixture(scope="module")
def client():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, f"login failed {r.status_code} {r.text[:200]}"
    return s


# ---------- Suggested merges ----------
class TestSuggestedMerges:
    def test_endpoint_structure(self, client):
        r = client.get(f"{BASE_URL}/api/finance/products/suggested-merges", timeout=60)
        assert r.status_code == 200, r.text[:200]
        data = r.json()
        assert "suggestions" in data and "count" in data and "note" in data
        assert isinstance(data["suggestions"], list)
        for s in data["suggestions"]:
            for k in ("source", "source_name", "target", "target_name", "reason",
                      "confidence", "shared_terms"):
                assert k in s, f"missing key {k} in suggestion {s}"
        pytest.suggestions_data = data

    def test_twisted_loop_500_1500_pair_present(self, client):
        r = client.get(f"{BASE_URL}/api/finance/products/suggested-merges", timeout=60)
        sugg = r.json()["suggestions"]
        pairs = {tuple(sorted([s["source"], s["target"]])) for s in sugg}
        assert ("1500", "500") in pairs or ("500", "1500") in pairs, \
            f"expected 500<->1500 twisted loop pair; got {pairs}"

    def test_calling_endpoint_does_not_auto_merge(self, client):
        # capture product count before
        before = client.get(f"{BASE_URL}/api/finance/products", timeout=60).json()
        n_before = len(before.get("products", []))
        # call suggested-merges a few times
        for _ in range(3):
            client.get(f"{BASE_URL}/api/finance/products/suggested-merges", timeout=60)
        after = client.get(f"{BASE_URL}/api/finance/products", timeout=60).json()
        n_after = len(after.get("products", []))
        assert n_before == n_after == 5, f"product count changed: {n_before} -> {n_after}"


# ---------- AI facts ----------
class TestAIFacts:
    def test_facts_structure(self, client):
        r = client.get(f"{BASE_URL}/api/ai/analyst/facts", timeout=120)
        assert r.status_code == 200, r.text[:300]
        f = r.json()
        for k in ("this_month_pnl", "last_month_pnl", "yesterday_pnl",
                  "product_profitability_this_month", "meta_campaigns_this_month",
                  "periods"):
            assert k in f, f"missing {k}"
        pnl = f["this_month_pnl"]
        for k in ("net_sales_shipped", "cogs", "cogs_complete", "forward_shipping",
                  "rto_shipping", "cod_handling_fee", "advertising_total_ad_cost",
                  "contribution_profit", "net_profit", "shipped_orders",
                  "break_even_cpa", "cpa", "aov"):
            assert k in pnl, f"missing pnl.{k}"
        # Sanity numeric checks
        assert pnl["shipped_orders"] is not None and pnl["shipped_orders"] > 0
        assert pnl["break_even_cpa"] is not None
        assert isinstance(f["product_profitability_this_month"], list)
        pytest.fact_pack = f


# ---------- AI chat ----------
def _chat(client, question, session_id=None):
    payload = {"question": question}
    if session_id:
        payload["session_id"] = session_id
    r = client.post(f"{BASE_URL}/api/ai/analyst/chat", json=payload, timeout=90)
    return r


class TestAIChat:
    def test_break_even_cpa_grounded(self, client):
        r = _chat(client, "What is my break-even CPA?")
        assert r.status_code == 200, r.text[:300]
        d = r.json()
        assert d.get("grounded") is True
        assert "session_id" in d and d["session_id"]
        assert "answer" in d and isinstance(d["answer"], str) and len(d["answer"]) > 10
        assert "facts" in d
        be = d["facts"]["this_month_pnl"]["break_even_cpa"]
        # be will be like 505.xx; answer should contain some form of the integer part
        assert be is not None
        # Check the integer part of the number appears in the answer (grounded, not fabricated)
        int_part = str(int(round(be)))
        assert int_part in d["answer"] or f"{be:.0f}" in d["answer"] or f"{be:.2f}" in d["answer"], \
            f"break-even CPA {be} not found in answer: {d['answer'][:400]}"
        pytest.session_id = d["session_id"]

    def test_most_profitable_product(self, client):
        r = _chat(client, "Which product is most profitable this month?")
        assert r.status_code == 200, r.text[:300]
        d = r.json()
        assert d.get("grounded") is True
        prods = d["facts"]["product_profitability_this_month"]
        # pick product with highest gross_profit that has one set
        set_prods = [p for p in prods if p.get("gross_profit") is not None]
        assert set_prods, "no products with computed gross_profit"
        top = max(set_prods, key=lambda p: p["gross_profit"])
        # the answer should mention that product name (substring, case-insensitive)
        ans = d["answer"].lower()
        # accept mention of any of the top-3 in case AI chose different aggregate
        top3 = sorted(set_prods, key=lambda p: -p["gross_profit"])[:3]
        assert any((p["product"] or "").lower().split()[0] in ans for p in top3), \
            f"top product names {[p['product'] for p in top3]} not in answer: {d['answer'][:400]}"

    def test_rto_cost_grounded(self, client):
        r = _chat(client, "How much did RTO cost me this month?")
        assert r.status_code == 200, r.text[:300]
        d = r.json()
        rto = d["facts"]["this_month_pnl"]["rto_shipping"] or 0
        int_part = str(int(round(rto)))
        # for small values, ensure at least the digits appear
        assert int_part in d["answer"].replace(",", "") or f"{rto:.2f}" in d["answer"], \
            f"RTO {rto} missing from answer: {d['answer'][:400]}"

    def test_honesty_incompleteness_flagged(self, client):
        r = _chat(client, "What is my net profit last month and is it complete?")
        assert r.status_code == 200, r.text[:300]
        d = r.json()
        pnl = d["facts"]["last_month_pnl"]
        answer_l = d["answer"].lower()
        # If cogs_complete is False OR gateway not configured, the answer should flag it.
        needs_flag = (pnl.get("cogs_complete") is False) or (pnl.get("gateway_configured") is False)
        if needs_flag:
            flags = ["incomplete", "missing", "not available", "not configured",
                     "estimate", "unavailable", "n/a", "gateway"]
            assert any(k in answer_l for k in flags), \
                f"incompleteness not flagged. cogs_complete={pnl.get('cogs_complete')} gw={pnl.get('gateway_configured')} answer={d['answer'][:400]}"

    def test_multi_turn_session_and_history(self, client):
        # first message
        r1 = _chat(client, "What is my break-even CPA?")
        assert r1.status_code == 200
        sid = r1.json()["session_id"]
        # follow up on the same session
        r2 = _chat(client, "And how does that compare to my current CPA?", session_id=sid)
        assert r2.status_code == 200
        assert r2.json()["session_id"] == sid
        # history endpoint
        h = client.get(f"{BASE_URL}/api/ai/analyst/history", params={"session_id": sid}, timeout=30)
        assert h.status_code == 200
        msgs = h.json().get("messages", [])
        assert len(msgs) >= 2, f"expected >=2 messages in history, got {len(msgs)}"
        assert any("break-even" in (m.get("question", "").lower()) for m in msgs)


# ---------- Regression ----------
class TestRegression:
    def test_products_unchanged(self, client):
        r = client.get(f"{BASE_URL}/api/finance/products", timeout=60)
        assert r.status_code == 200
        data = r.json()
        prods = data.get("products", [])
        assert len(prods) == 5, f"expected 5 products, got {len(prods)}"
        summary = data.get("summary") or {}
        # allow drift ±5% since data is live
        tc = summary.get("total_cogs")
        assert tc is not None
        assert 180000 <= tc <= 210000, f"total_cogs drift too large: {tc}"
        # Twisted Loop SKU 1500 -> 617 units, 185 unit_cogs (allow drift on units)
        p1500 = next((p for p in prods if str(p.get("sku")) == "1500" or p.get("product_key") == "1500"), None)
        assert p1500 is not None, "Twisted Loop SKU 1500 not found"
        assert p1500.get("unit_cogs") == 185
        # GlideWash cogs missing
        gw = next((p for p in prods if "glide" in (p.get("name") or "").lower()), None)
        if gw:
            assert gw.get("cogs_status") == "missing" or gw.get("unit_cogs") in (None, 0)

    def test_report_matches_dashboard_cogs(self, client):
        dash = client.get(f"{BASE_URL}/api/dashboard", timeout=60).json()
        start, end = dash.get("start"), dash.get("end")
        rep = client.get(f"{BASE_URL}/api/finance/report",
                         params={"start": start, "end": end}, timeout=60).json()
        rep_cogs = (rep.get("cogs") or {}).get("amount")
        dash_cogs = (dash.get("kpis") or {}).get("cogs")
        assert rep_cogs is not None and dash_cogs is not None
        assert abs(float(rep_cogs) - float(dash_cogs)) < 1.0, \
            f"cogs mismatch on same range {start}..{end}: report={rep_cogs} dash={dash_cogs}"
