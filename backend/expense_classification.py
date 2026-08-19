"""AUTHORITATIVE expense P&L classification — the SINGLE source of truth for how
every expense is treated in profit, dashboards, reports, charts and AI summaries.

Management-accounting policy (per ShineClub owner):
Every GENUINE business expense that is NOT
  - inventory / stock / raw material,
  - a Shiprocket / shipping recharge or shipping cost,
  - a Meta / Facebook advertising recharge,
is classified as OTHER OPERATING EXPENSE.

Money that merely MOVED (internal transfers, partner capital, bank deposits,
account-to-account moves, owner funding, reversals) is NOT an expense at all.

No double counting:
  - Meta advertising is taken from the authoritative Meta Ads API (recharge
    entries are excluded here).
  - Shiprocket shipping is taken from the authoritative /shipments freight
    (recharge entries are excluded here).
  - Inventory is recognised via COGS when sold (purchase entries excluded here).

Only the OPERATING bucket flows into "Other Operating Expenses" in the P&L.
"""
from collections import defaultdict

# ---- P&L buckets ----------------------------------------------------------- #
INVENTORY = "inventory"   # excluded from OOE — recognised via COGS when sold
SHIPPING = "shipping"     # excluded — actual freight comes from /shipments
META = "meta"             # excluded — actual ad spend comes from the Meta Ads API
OPERATING = "operating"   # INCLUDED in Other Operating Expenses
TRANSFER = "transfer"     # excluded — internal transfer / capital movement (not an expense)

BUCKETS = [OPERATING, INVENTORY, SHIPPING, META, TRANSFER]
INCLUDED_IN_OOE = {OPERATING}

BUCKET_LABELS = {
    OPERATING: "Other Operating Expense",
    INVENTORY: "Inventory / COGS",
    SHIPPING: "Shipping / Shiprocket",
    META: "Meta / Facebook Advertising",
    TRANSFER: "Internal Transfer / Capital Movement",
}

REASONS = {
    OPERATING: "Genuine business expense (not inventory, shipping or Meta advertising) → Other Operating Expense.",
    INVENTORY: "Inventory / stock / raw material purchase → recognised via COGS when sold, not an operating expense.",
    SHIPPING: "Shiprocket / shipping recharge or cost → captured via authoritative /shipments freight; excluded to avoid double counting.",
    META: "Meta / Facebook advertising recharge → captured via authoritative Meta Ads spend; excluded to avoid double counting.",
    TRANSFER: "Internal transfer / capital movement (not a business expense) → excluded.",
}

# ---- keyword rules (checked in priority order) ----------------------------- #
# NOTE: keep these SPECIFIC. Broad category strings like "Marketing & Advertising"
# or "Shipping & Logistics" are intentionally NOT triggers, because genuine
# operating items (video editor, courier charge, Instagram promo) may carry those
# stored categories and must remain OPERATING.
_TRANSFER_KEYS = [
    "cash in pnb", "pnb account", "in pnb", "bank transfer", "account transfer",
    "fund transfer", "capital contribution", "partner contribution", "owner funding",
    "owner contribution", "internal transfer", "cash deposit", "deposited into",
    "deposit into", "self transfer", "transfer between", "capital injection",
]
_META_KEYS = [
    "meta ad", "meta recharge", "meta ads", "meta ad account", "facebook ad",
    "facebook ads", "fb ad", "fb ads", "fb advertising", "facebook recharge",
    "meta account recharge", "meta ad account recharge",
]
_SHIPPING_KEYS = [
    "shiprocket", "ship rocket", "shipping recharge", "shiprocket recharge",
    "shiprocket monthly", "shipping wallet", "shipping fund",
]
_INVENTORY_KEYS = [
    "inventory", "raw material", "stock", "piece towel", "peice towel",
    "piece stock", "peice stock", "bottles inventory", "microfiber inventory",
]


def _blob(*parts) -> str:
    return " ".join(str(p) for p in parts if p).lower()


def classify(description, category=None, notes=None, override=None) -> str:
    """Return the P&L bucket for one expense.

    `override` (stored `pnl_bucket`) always wins — this is the manual override.
    Otherwise classify intelligently from description + original category + notes.
    """
    if override in BUCKETS:
        return override
    text = _blob(description, category, notes)
    if any(k in text for k in _TRANSFER_KEYS):
        return TRANSFER
    if any(k in text for k in _META_KEYS):
        return META
    if any(k in text for k in _SHIPPING_KEYS):
        return SHIPPING
    # Samples / R&D are OPERATING even if they mention a raw-material word.
    if "sample" not in text and any(k in text for k in _INVENTORY_KEYS):
        return INVENTORY
    return OPERATING


def bucket_of(doc: dict) -> str:
    """Classify a stored expense document (uses orig_category, never the AI category
    for shipping/meta signals — orig_category is the raw sheet value)."""
    return classify(doc.get("description"),
                    doc.get("orig_category"),
                    doc.get("notes"),
                    override=doc.get("pnl_bucket"))


def included(bucket: str) -> bool:
    return bucket in INCLUDED_IN_OOE


# --------------------------------------------------------------------------- #
# Range aggregation — used everywhere (finance report, dashboards, charts).
# --------------------------------------------------------------------------- #
def _range_query(start_iso, end_iso):
    q = {}
    if start_iso or end_iso:
        d = {}
        if start_iso:
            d["$gte"] = start_iso
        if end_iso:
            d["$lte"] = end_iso
        q["date"] = d
    return q


async def compute_operating(db, start_iso=None, end_iso=None) -> dict:
    """Authoritative Other Operating Expenses for the date range.

    Returns the OOE total (OPERATING bucket only) plus a full per-bucket breakdown
    and the classified entries, so every consumer shows identical numbers.
    """
    docs = await db.expenses.find(_range_query(start_iso, end_iso)).to_list(50000)
    by_bucket = defaultdict(lambda: {"count": 0, "amount": 0.0})
    by_source = defaultdict(lambda: {"count": 0, "amount": 0.0})
    entries = []
    for d in docs:
        b = bucket_of(d)
        amt = d.get("amount") or 0
        by_bucket[b]["count"] += 1
        by_bucket[b]["amount"] += amt
        if b == OPERATING:
            src = d.get("source_type") or "manual"
            by_source[src]["count"] += 1
            by_source[src]["amount"] += amt
        entries.append({
            "id": str(d["_id"]), "date": d.get("date"),
            "date_estimated": bool(d.get("date_estimated")),
            "description": d.get("description"), "amount": round(amt, 2),
            "orig_category": d.get("orig_category") or d.get("category"),
            "category": d.get("category"),
            "source_type": d.get("source_type") or "manual", "paid_by": d.get("paid_by"),
            "bucket": b, "bucket_label": BUCKET_LABELS[b],
            "included_in_ooe": included(b), "reason": REASONS[b],
            "manual_override": d.get("pnl_bucket") in BUCKETS,
        })
    operating_total = round(by_bucket[OPERATING]["amount"], 2)
    return {
        "operating_total": operating_total,
        "operating_count": by_bucket[OPERATING]["count"],
        "by_bucket": {k: {"count": v["count"], "amount": round(v["amount"], 2)}
                      for k, v in by_bucket.items()},
        "by_source": {k: {"count": v["count"], "amount": round(v["amount"], 2)}
                      for k, v in by_source.items()},
        "excluded": {k: round(v["amount"], 2) for k, v in by_bucket.items() if k != OPERATING},
        "entries": entries,
        "count": len(docs),
        "period": {"start": start_iso, "end": end_iso},
    }


async def audit(db, start_iso=None, end_iso=None) -> dict:
    """Full classification audit — every expense with its classification + reason."""
    res = await compute_operating(db, start_iso, end_iso)
    rows = sorted(res["entries"], key=lambda r: (r.get("date") or "", -r["amount"]))
    combined_excluded_transfer = res["by_bucket"].get(TRANSFER, {}).get("amount", 0.0)
    return {
        "rows": rows,
        "operating_total": res["operating_total"],
        "operating_count": res["operating_count"],
        "by_bucket": res["by_bucket"],
        "by_source": res["by_source"],
        "excluded_total": round(sum(v for k, v in res["excluded"].items()), 2),
        "transfers_excluded": round(combined_excluded_transfer, 2),
        "count": res["count"],
        "period": {"start": start_iso, "end": end_iso},
        "policy": REASONS,
        "labels": BUCKET_LABELS,
    }
