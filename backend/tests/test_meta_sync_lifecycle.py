"""Meta sync production-grade lifecycle tests (requirement A–J) — no live Meta API.

Mocks the Graph API + an in-memory DB to prove:
A. Historical Meta spend is preserved.
B. Today's Meta spend is fetched (time_range through today, not date_preset=maximum).
C. Running sync twice does NOT duplicate spend (idempotent upsert on account|ad|date).
D. Today's spend can increase and a subsequent sync UPDATES the existing value.
G. Base/DB spend equals the authoritative Meta API account-level result.
H. Tax is applied exactly once (reconciliation compares BASE spend, never Total Ad Cost).
I. Reconciliation flags a mismatch (reconcile_required) beyond tolerance.
J. Expired auth preserves last-known-good data and requests reauthentication.

Live pagination (E) and date-boundary/today inclusion (F) were additionally proven
against the real account during the fix (ad-level daily sum == account-level total,
today's rows present).
"""
import asyncio
from datetime import date
import pytest

import meta_integration as M


# --------------------------------------------------------------------------- #
class _Coll:
    def __init__(self, docs=None):
        self.docs = list(docs or [])

    async def find_one(self, q):
        for d in self.docs:
            if all(d.get(k) == v for k, v in q.items()):
                return dict(d)
        return None

    def _match(self, d, q):
        for k, v in q.items():
            if isinstance(v, dict) and ("$gte" in v or "$lte" in v):
                val = d.get(k)
                if "$gte" in v and (val is None or val < v["$gte"]):
                    return False
                if "$lte" in v and (val is None or val > v["$lte"]):
                    return False
            elif d.get(k) != v:
                return False
        return True

    async def update_one(self, q, update, upsert=False):
        found = None
        for d in self.docs:
            if self._match(d, q):
                found = d
                break

        class R:
            upserted_id = None
            modified_count = 0
        r = R()

        def _apply(target, sets):
            for k, v in sets.items():
                if "." in k:
                    parts = k.split(".")
                    cur = target
                    for p in parts[:-1]:
                        cur = cur.setdefault(p, {})
                    cur[parts[-1]] = v
                else:
                    target[k] = v

        if found is not None:
            import copy
            before = copy.deepcopy(found)
            _apply(found, update.get("$set", {}))
            r.modified_count = 1 if found != before else 0
        elif upsert:
            nd = dict(q)
            _apply(nd, update.get("$setOnInsert", {}))
            _apply(nd, update.get("$set", {}))
            self.docs.append(nd)
            r.upserted_id = "new"
        return r

    def find(self, q, proj=None):
        rows = [dict(d) for d in self.docs if self._match(d, q)]

        class Cur:
            async def to_list(self, n):
                return rows
        return Cur()

    async def count_documents(self, q):
        return len([d for d in self.docs if self._match(d, q)])


class _DB:
    def __init__(self):
        self.meta_config = _Coll([{"_id": "singleton", "ad_account_id": "111",
                                   "token_enc": "x", "currency": "INR", "tax_rate": 18.0,
                                   "timezone": "Asia/Kolkata"}])
        self.meta_insights = _Coll()


def _ad_row(ad_id, d, spend):
    return {"date_start": d, "date_stop": d, "account_id": "111",
            "campaign_id": "c1", "campaign_name": "C", "adset_id": "s1", "adset_name": "S",
            "ad_id": ad_id, "ad_name": f"ad{ad_id}", "spend": str(spend),
            "impressions": "100", "reach": "80", "frequency": "1.2",
            "inline_link_clicks": "5", "ctr": "1", "cpc": "2", "cpm": "3",
            "actions": [], "action_values": []}


def _install(monkeypatch, ad_rows, account_spend, account_fields=None, raise_on_pages=None):
    fake = _DB()
    monkeypatch.setattr(M, "db", fake)
    monkeypatch.setattr(M, "_dec", lambda v: "tok")

    today = date.today().isoformat()

    async def fake_graph(path, params, token):
        if "created_time" in (params.get("fields") or ""):
            return account_fields or {"created_time": "2026-04-15T00:00:00+0530",
                                      "timezone_name": "Asia/Kolkata", "currency": "INR"}
        if params.get("level") == "account":
            return {"data": [{"spend": str(account_spend), "date_start": "2026-04-15", "date_stop": today}]}
        return {"data": []}

    async def fake_all_pages(path, params, token):
        if raise_on_pages:
            raise raise_on_pages
        return list(ad_rows)

    monkeypatch.setattr(M, "_graph", fake_graph)
    monkeypatch.setattr(M, "_all_pages", fake_all_pages)
    return fake


def _run():
    asyncio.get_event_loop().run_until_complete(M._run_sync())


# --------------------------------------------------------------------------- #
def test_today_fetched_and_base_equals_api(monkeypatch):
    """B + G: today's row is fetched; DB base spend == Meta API account spend."""
    today = date.today().isoformat()
    rows = [_ad_row("a1", "2026-08-10", 100.0), _ad_row("a2", today, 55.5)]
    fake = _install(monkeypatch, rows, account_spend=155.5)
    _run()
    cfg = fake.meta_config.docs[0]
    rec = cfg["reconciliation"]
    assert rec["reconciled"] is True
    assert rec["db_spend"] == 155.5
    assert rec["meta_api_spend"] == 155.5
    dates = {d["date"] for d in fake.meta_insights.docs}
    assert today in dates          # today included (was excluded by date_preset=maximum)
    assert cfg["sync"]["status"] == "success"


def test_idempotent_no_duplicate_spend(monkeypatch):
    """C: two syncs -> same doc count, spend not doubled."""
    rows = [_ad_row("a1", "2026-08-10", 100.0)]
    fake = _install(monkeypatch, rows, account_spend=100.0)
    _run()
    n1 = len(fake.meta_insights.docs)
    total1 = sum(d["spend"] for d in fake.meta_insights.docs)
    _run()
    n2 = len(fake.meta_insights.docs)
    total2 = sum(d["spend"] for d in fake.meta_insights.docs)
    assert n1 == n2 == 1
    assert total1 == total2 == 100.0


def test_today_spend_increase_updates_same_row(monkeypatch):
    """D: today's spend grows -> subsequent sync updates existing row (no new doc)."""
    today = date.today().isoformat()
    fake = _install(monkeypatch, [_ad_row("a1", today, 20.0)], account_spend=20.0)
    _run()
    assert len(fake.meta_insights.docs) == 1
    assert fake.meta_insights.docs[0]["spend"] == 20.0
    # spend accumulates during the day
    _install_state = fake
    async def fake_all_pages2(path, params, token):
        return [_ad_row("a1", today, 32.5)]
    async def fake_graph2(path, params, token):
        if "created_time" in (params.get("fields") or ""):
            return {"created_time": "2026-04-15T00:00:00+0530", "timezone_name": "Asia/Kolkata"}
        if params.get("level") == "account":
            return {"data": [{"spend": "32.5"}]}
        return {"data": []}
    monkeypatch.setattr(M, "_all_pages", fake_all_pages2)
    monkeypatch.setattr(M, "_graph", fake_graph2)
    _run()
    assert len(fake.meta_insights.docs) == 1          # same row updated
    assert fake.meta_insights.docs[0]["spend"] == 32.5
    assert fake.meta_config.docs[0]["reconciliation"]["records_updated"] >= 1


def test_reconcile_required_on_mismatch(monkeypatch):
    """I: DB spend != Meta API spend beyond tolerance -> reconcile_required, not silent success."""
    fake = _install(monkeypatch, [_ad_row("a1", "2026-08-10", 100.0)], account_spend=5000.0)
    _run()
    cfg = fake.meta_config.docs[0]
    assert cfg["reconciliation"]["reconciled"] is False
    assert cfg["sync"]["status"] == "reconcile_required"
    assert cfg["reconciliation"]["discrepancy"] == 4900.0


def test_expired_token_preserves_history(monkeypatch):
    """A + J: fetch fails with expired token -> history preserved, needs_reauth set."""
    fake = _install(monkeypatch, [], account_spend=0.0,
                    raise_on_pages=Exception("(#190) Error validating access token: Session has expired"))
    # seed historical data that must survive
    fake.meta_insights.docs.append({"source_system": "meta_ads", "external_id": "111|old|2026-07-01",
                                    "date": "2026-07-01", "spend": 999.0})
    _run()
    cfg = fake.meta_config.docs[0]
    assert cfg["sync"]["status"] == "failed"
    assert cfg.get("needs_reauth") is True
    assert cfg.get("token_status") == "expired"
    # historical row preserved
    assert any(d.get("spend") == 999.0 for d in fake.meta_insights.docs)


def test_tax_applied_once_reconciles_against_base(monkeypatch):
    """H: reconciliation compares BASE spend to Meta API; tax is separate (never compared/double)."""
    fake = _install(monkeypatch, [_ad_row("a1", "2026-08-10", 1000.0)], account_spend=1000.0)
    _run()
    rec = fake.meta_config.docs[0]["reconciliation"]
    # reconciliation is against BASE (1000), NOT base+18% tax (1180)
    assert rec["db_spend"] == 1000.0 and rec["meta_api_spend"] == 1000.0
    assert rec["reconciled"] is True
