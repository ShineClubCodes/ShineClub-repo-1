"""AUTHORITATIVE Product + COGS engine (Phase 22).

ONE source of truth for how product COGS is discovered, versioned, snapshotted
and applied to order lines — consumed by finance.report, the Business Dashboard,
the Product panel and every profitability calculation.

Rules (hard):
  * COGS is ALWAYS manually entered (cogs_config). Shopify/Shiprocket NEVER provide,
    infer or overwrite COGS. Product discovery/enrichment never writes unit_cogs.
  * Product identity key = SKU (stable). Falls back to product_id, then normalized name.
  * Applied COGS is SNAPSHOTTED per order line (order_line_cogs). Changing today's COGS
    does NOT rewrite historical snapshots. Effective-dated versions (cogs_config.history)
    decide which unit cost a line uses (latest version with effective_date <= line date;
    earliest version applies to earlier lines so history is never left uncosted).
  * Line items come from the FULL shipment population (db.shipments.line_items, enriched
    from Shiprocket /orders/show — matched AND unmatched), so unmatched shipments (e.g.
    Twisted Loop Microfibre) are costed too. If a line's SKU has no COGS → flagged missing,
    NEVER fabricated. The shipment still counts fully in sales/RTO/population.
  * COGS is aggregated over the SAME shipped, de-duplicated population as Shipped Sales
    (no double counting across multiple shipments of one order).
"""
import re
from datetime import date, timedelta

from database import db, now_iso

PRODUCTS = "products"
COGS_CFG = "cogs_config"
SNAP = "order_line_cogs"


def _f(v):
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return 0.0


def _norm_name(n):
    return re.sub(r"\s+", " ", (n or "").strip().lower())


def product_key(sku, product_id=None, name=None):
    """Stable product identity. SKU first (authoritative), then product_id, then name."""
    sku = str(sku or "").strip()
    if sku:
        return sku, True
    pid = str(product_id or "").strip()
    if pid:
        return pid, True
    return (_norm_name(name) or "?"), False


# --------------------------------------------------------------------------- #
# Line-item source: the FULL shipment population (authoritative), with a
# matched-order fallback for any shipment whose line items weren't enriched.
# --------------------------------------------------------------------------- #
async def _alias_map():
    """{alias_sku: canonical_sku} — durable product merges so discovery/analytics/COGS
    roll merged SKUs into ONE canonical product permanently (survives re-sync)."""
    rows = await db.product_merges.find({}).to_list(5000)
    return {r["_id"]: r["canonical"] for r in rows}


async def _shipment_lines():
    """Return {shipment_id: {order_date, shipment_date, lines:[{sku,name,product_id,qty,net_total}]}}.
    Line SKUs are resolved through the durable merge alias map (canonical SKU)."""
    aliases = await _alias_map()
    ships = await db.shipments.find(
        {"source_system": "shiprocket"},
        {"shipment_id": 1, "sr_order_id": 1, "order_external_id": 1, "sr_channel_order_id": 1,
         "shipment_date": 1, "line_items": 1}).to_list(300000)
    # order_date lookup (matched orders) + matched-order item fallback
    orders = await db.orders.find(
        {"source_system": "shiprocket"},
        {"shiprocket_order_id": 1, "sr_order_id": 1, "external_order_id": 1,
         "order_date": 1, "items": 1}).to_list(300000)
    od_by_srid, items_by_srid = {}, {}
    for o in orders:
        for k in (o.get("shiprocket_order_id"), o.get("sr_order_id"), o.get("external_order_id")):
            if k not in (None, ""):
                od_by_srid.setdefault(str(k), o.get("order_date"))
                items_by_srid.setdefault(str(k), o.get("items") or [])
    out = {}
    for sh in ships:
        sid = str(sh.get("shipment_id") or "")
        if not sid:
            continue
        srid = str(sh.get("sr_order_id") or "")
        raw = sh.get("line_items")
        if not raw:                                   # fallback to matched-order items
            raw = items_by_srid.get(srid) or []
        lines = []
        for it in raw:
            sku = (str(it.get("sku") or "").strip() or None)
            if sku and sku in aliases:                     # resolve merged SKU → canonical
                sku = aliases[sku]
            lines.append({
                "sku": sku,
                "name": it.get("name"),
                "product_id": (str(it.get("product_id") or "").strip() or None),
                "qty": int(_f(it.get("quantity") or it.get("units") or it.get("qty") or 0)) or 0,
                "net_total": _f(it.get("net_total")),
            })
        out[sid] = {
            "order_date": od_by_srid.get(srid) or sh.get("shipment_date"),
            "shipment_date": sh.get("shipment_date"),
            "lines": lines,
        }
    return out


# --------------------------------------------------------------------------- #
# Product discovery — persistent catalog, auto-populated on sync. NEVER COGS.
# --------------------------------------------------------------------------- #
async def discover_products():
    src = await _shipment_lines()
    agg = {}
    for sid, sh in src.items():
        for ln in sh["lines"]:
            key, stable = product_key(ln["sku"], ln["product_id"], ln["name"])
            if key == "?":
                continue
            a = agg.setdefault(key, {"key": key, "has_stable_id": stable, "sku": ln["sku"],
                                     "names": {}, "product_ids": set(), "units": 0, "revenue": 0.0})
            nm = ln["name"] or key
            a["names"][nm] = a["names"].get(nm, 0) + 1
            if ln["product_id"]:
                a["product_ids"].add(ln["product_id"])
            a["units"] += ln["qty"]
            a["revenue"] += ln["net_total"]
    created = updated = 0
    for key, a in agg.items():
        names_sorted = sorted(a["names"].items(), key=lambda x: -x[1])
        main_name = names_sorted[0][0]
        variants = [n for n, _ in names_sorted[1:]]
        existing = await db.products.find_one({"_id": key})
        doc = {
            "_id": key, "sku": a["sku"], "has_stable_id": a["has_stable_id"],
            "name": (existing or {}).get("name") or main_name,   # keep manual name override
            "discovered_name": main_name, "name_variants": variants,
            "product_ids": sorted(a["product_ids"]),
            "units_sold": a["units"], "revenue": round(a["revenue"], 2),
            "sources": ["shiprocket"],
            "active": True,
            "mapping_status": ("name_variants" if variants else "ok"),
            "last_synced": now_iso(),
        }
        if existing:
            db_set = {k: v for k, v in doc.items() if k != "_id"}
            await db.products.update_one({"_id": key}, {"$set": db_set})
            updated += 1
        else:
            doc["first_seen"] = now_iso()
            await db.products.insert_one(doc)
            created += 1
    return {"discovered": len(agg), "created": created, "updated": updated}


# --------------------------------------------------------------------------- #
# COGS versioning
# --------------------------------------------------------------------------- #
def _d10(v):
    return str(v)[:10] if v else None


def line_sku(ln):
    return ln["sku"] or ((str(ln["product_id"]) if ln["product_id"] else None) or (_norm_name(ln["name"]) or None))


def cost_basis(sh):
    """Shipment date decides the unit cost. Order date only as a flagged fallback."""
    if sh.get("shipment_date"):
        return _d10(sh["shipment_date"]), "shipment_date"
    if sh.get("order_date"):
        return _d10(sh["order_date"]), "order_date_fallback"
    return None, None


def _valid_date(d, label):
    try:
        return date.fromisoformat(str(d)[:10]).isoformat()
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a valid YYYY-MM-DD date")


def _shift(d, days):
    return (date.fromisoformat(d) + timedelta(days=days)).isoformat()


def normalized_history(existing):
    """Sorted periods. Legacy single-value COGS = one open period from its own effective date
    (no invented earlier start). Legacy open-ended versions end the day before the next starts."""
    history = [dict(h) for h in (existing.get("history") or []) if h.get("unit_cogs") is not None]
    if not history and existing.get("unit_cogs") is not None:
        eff = _d10(existing.get("effective_date")) or _d10(existing.get("updated_at")) or date.today().isoformat()
        history = [{"unit_cogs": float(existing["unit_cogs"]), "effective_date": eff, "end_date": None,
                    "reason": "Existing COGS (single value, before date-wise periods)", "legacy": True}]
    for h in history:
        h["unit_cogs"] = float(h["unit_cogs"])
        h["effective_date"] = _d10(h.get("effective_date"))
        h["end_date"] = _d10(h.get("end_date"))
    history.sort(key=lambda h: h["effective_date"] or "")
    for h, nxt in zip(history, history[1:]):
        if not h.get("end_date") and nxt["effective_date"] > (h["effective_date"] or ""):
            h["end_date"] = _shift(nxt["effective_date"], -1)
    return history


def pick_period(hist, dt):
    """The ONE period covering dt, else None (gap / before first / no date) → missing, never guessed."""
    dt = _d10(dt)
    if not dt:
        return None
    for h in hist:
        if (h.get("effective_date") or "") <= dt <= (h.get("end_date") or "9999-12-31"):
            return h
    return None


def timeline_issues(hist):
    gaps, overlaps, invalid = [], [], []
    for h in hist:
        if h.get("end_date") and h["end_date"] < h["effective_date"]:
            invalid.append({"start": h["effective_date"], "end": h["end_date"], "note": "End date before start date"})
        if h["unit_cogs"] < 0:
            invalid.append({"start": h["effective_date"], "note": "Negative unit cost"})
    for i, h in enumerate(hist):
        for g in hist[i + 1:]:
            if h["effective_date"] <= (g.get("end_date") or "9999-12-31") and g["effective_date"] <= (h.get("end_date") or "9999-12-31"):
                overlaps.append({"a": [h["effective_date"], h.get("end_date") or "ongoing"],
                                 "b": [g["effective_date"], g.get("end_date") or "ongoing"]})
    for h, nxt in zip(hist, hist[1:]):
        if h.get("end_date") and nxt["effective_date"] > _shift(h["end_date"], 1):
            gaps.append({"from": _shift(h["end_date"], 1), "to": _shift(nxt["effective_date"], -1),
                         "note": "No COGS defined — orders shipped in this window are flagged missing"})
    if hist and hist[-1].get("end_date"):
        gaps.append({"from": _shift(hist[-1]["end_date"], 1), "to": None,
                     "note": "No cost after the last period ends — later orders will be flagged missing"})
    return {"gaps": gaps, "overlaps": overlaps, "invalid": invalid}


async def _cogs_history():
    rows = await db.cogs_config.find({}, {"_id": 0}).to_list(5000)
    out = {}
    for r in rows:
        hist = normalized_history(r)
        if hist:
            out[str(r["sku"])] = hist
    return out


async def save_history(sku, history, product_name=None):
    history.sort(key=lambda h: h.get("effective_date") or "")
    cur = pick_period(history, date.today().isoformat())
    upd = {"sku": sku, "history": history, "unit_cogs": cur["unit_cogs"] if cur else None,
           "effective_date": cur["effective_date"] if cur else None, "updated_at": now_iso()}
    if product_name:
        upd["product_name"] = product_name
    await db.cogs_config.update_one({"sku": sku}, {"$set": upd}, upsert=True)
    return history


async def set_product_name(sku, product_name):
    await db.cogs_config.update_one({"sku": sku}, {"$set": {"sku": sku, "product_name": product_name}}, upsert=True)
    await db.products.update_one({"_id": sku}, {"$set": {"name": product_name}})
    return {"sku": sku, "product_name": product_name}


async def earliest_shipment(sku, src=None):
    src = src or await _shipment_lines()
    earliest = None
    for sh in src.values():
        if any(line_sku(ln) == sku for ln in sh["lines"]):
            bd, _ = cost_basis(sh)
            if bd and (earliest is None or bd < earliest):
                earliest = bd
    return earliest


async def get_cogs_timeline(sku):
    doc = await db.cogs_config.find_one({"sku": sku}) or {}
    history = normalized_history(doc)
    issues = timeline_issues(history)
    first = history[0]["effective_date"] if history else None
    earliest = await earliest_shipment(sku)
    if earliest and (not first or earliest < first):
        issues["gaps"].insert(0, {"from": earliest, "to": _shift(first, -1) if first else None,
                                  "note": "Orders shipped here have no cost period — flagged missing (existing snapshots kept)"})
    periods = [{"start": h["effective_date"], "end": h.get("end_date") or "ongoing", "unit_cogs": h["unit_cogs"],
                "reason": h.get("reason"), "set_at": h.get("set_at"), "entered_on": h.get("entered_on"),
                "set_by": h.get("set_by"), "corrections": h.get("corrections") or []} for h in history]
    cur = pick_period(history, date.today().isoformat())
    return {"sku": sku, "product_name": doc.get("product_name"), "periods": periods, **issues,
            "earliest_shipment": earliest,
            "current": ({"start": cur["effective_date"], "end": cur.get("end_date") or "ongoing",
                         "unit_cogs": cur["unit_cogs"]} if cur else None)}


# --------------------------------------------------------------------------- #
# Snapshotting — the stable per-order-line applied COGS
# --------------------------------------------------------------------------- #
def snapshot_doc(sid, idx, sh, ln, sku, period, basis_date, basis):
    qty = ln["qty"] or 0
    uc = float(period["unit_cogs"])
    return {"_id": f"{sid}|{idx}", "ref_type": "shipment", "ref_id": sid, "line_index": idx,
            "sku": sku, "name": ln["name"], "quantity": qty,
            "unit_cogs_applied": uc, "applied_cogs": round(uc * qty, 2),
            "cogs_effective_date": period["effective_date"], "cogs_period_end": period.get("end_date"),
            "cost_basis_date": basis_date, "cost_basis": basis,
            "order_date": sh["order_date"], "shipment_date": sh["shipment_date"], "snapshotted_at": now_iso()}


async def apply_cogs(only_missing=True, skus=None, shipment_ids=None):
    """Create snapshots ONLY for lines that have none. Existing snapshots are never rewritten here;
    rewrites happen solely through an approved change (cogs_changes). Uncovered lines → missing."""
    hist = await _cogs_history()
    src = await _shipment_lines()
    q = {"ref_id": {"$in": list(shipment_ids)}} if shipment_ids is not None else {}
    existing = {s["_id"] for s in await db.order_line_cogs.find(q, {"_id": 1}).to_list(500000)}
    created = skipped = missing = 0
    for sid, sh in src.items():
        if shipment_ids is not None and sid not in shipment_ids:
            continue
        bd, basis = cost_basis(sh)
        for idx, ln in enumerate(sh["lines"]):
            sku = line_sku(ln)
            if not sku or sku not in hist or (skus is not None and sku not in skus):
                continue
            if f"{sid}|{idx}" in existing:
                skipped += 1
                continue
            period = pick_period(hist[sku], bd)
            if not period:
                missing += 1
                continue
            await db.order_line_cogs.insert_one(snapshot_doc(sid, idx, sh, ln, sku, period, bd, basis))
            created += 1
    return {"snapshots_created": created, "skipped_existing": skipped, "uncovered_lines": missing}


# --------------------------------------------------------------------------- #
# AUTHORITATIVE aggregation for a period — aligned 1:1 with Shipped Sales
# --------------------------------------------------------------------------- #
async def product_analytics(start, end):
    """Per-product units / sales / COGS / gross profit for a period, over the shipped
    de-duplicated population. Includes products whose COGS is missing (units/sales complete,
    COGS flagged). Consumed by the Product panel."""
    from shipment_population import compute_population
    pop = await compute_population(start, end)
    rows = {str(r["shipment_id"]): r for r in (pop.get("rows") or [])
            if r.get("is_shipped") and not r.get("is_duplicate") and r.get("shipment_id") is not None}
    ids = set(rows.keys())
    if ids:
        await apply_cogs(only_missing=True, shipment_ids=ids)
    snaps = await db.order_line_cogs.find({"ref_id": {"$in": list(ids)}}, {"_id": 0}).to_list(500000)
    snap = {(s["ref_id"], s["line_index"]): s for s in snaps}
    src = await _shipment_lines()
    cfg = {str(r["sku"]): r for r in await db.cogs_config.find({}, {"_id": 0}).to_list(5000)}
    agg = {}
    for sid in ids:
        sh = src.get(sid) or {"lines": []}
        for idx, ln in enumerate(sh["lines"]):
            key, _ = product_key(ln["sku"], ln["product_id"], ln["name"])
            if key == "?":
                continue
            a = agg.setdefault(key, {"sku": ln["sku"] or key, "name": ln["name"] or key,
                                     "units": 0, "sales": 0.0, "cogs": 0.0,
                                     "units_missing": 0, "has_missing": False})
            a["units"] += ln["qty"]
            a["sales"] += ln["net_total"]
            sn = snap.get((sid, idx))
            if sn:
                a["cogs"] += sn["applied_cogs"]
            else:
                a["units_missing"] += ln["qty"]
                a["has_missing"] = True
    out = []
    for key, a in agg.items():
        c = cfg.get(a["sku"]) or cfg.get(key) or {}
        unit_cogs = c.get("unit_cogs")
        configured = unit_cogs is not None and not a["has_missing"]
        has_periods = bool(normalized_history(c))
        total_cogs = round(a["cogs"], 2) if (unit_cogs is not None or has_periods or a["cogs"]) else None
        sales = round(a["sales"], 2)
        gp = round(sales - total_cogs, 2) if total_cogs is not None else None
        out.append({
            "product_key": key, "sku": a["sku"], "name": c.get("product_name") or a["name"],
            "units": a["units"], "sales": sales,
            "unit_cogs": unit_cogs, "total_cogs": total_cogs,
            "gross_profit": gp, "gross_margin_pct": (round(gp / sales * 100, 1) if (gp is not None and sales) else None),
            "cogs_pct": (round(total_cogs / sales * 100, 1) if (total_cogs is not None and sales) else None),
            "cogs_status": "set" if unit_cogs is not None else ("no_current" if has_periods else "missing"),
            "units_missing_cogs": a["units_missing"],
            "effective_date": c.get("effective_date"),
            "cogs_updated_at": c.get("updated_at"),
            "history_versions": len(c.get("history") or []),
        })
    out.sort(key=lambda p: -p["units"])
    return {"products": out, "period": {"start": start, "end": end}}


# --------------------------------------------------------------------------- #
async def suggest_merges():
    """Propose likely-duplicate products for the merchant to APPROVE (never auto-merge).
    Heuristic: normalized-name token overlap + shared product keyword. Returns pairs with a
    reason + confidence; the user confirms each. Excludes already-merged aliases."""
    prods = await db.products.find({}).to_list(20000)
    def toks(p):
        names = [p.get("name"), p.get("discovered_name")] + list(p.get("name_variants") or [])
        s = set()
        for n in names:
            for t in re.findall(r"[a-z0-9]+", (n or "").lower()):
                if len(t) >= 3 or t.isdigit():
                    s.add(t)
        return s
    tk = {p["_id"]: toks(p) for p in prods}
    suggestions = []
    seen = set()
    for i, a in enumerate(prods):
        for b in prods[i + 1:]:
            ka, kb = a["_id"], b["_id"]
            ta, tb = tk[ka], tk[kb]
            if not ta or not tb:
                continue
            inter = ta & tb
            union = ta | tb
            jac = len(inter) / len(union) if union else 0
            shared_kw = inter & {"microfiber", "twisted", "loop", "gsm", "1200", "shampoo", "duster", "wash"}
            if jac >= 0.5 or (len(shared_kw) >= 2):
                pair = tuple(sorted([ka, kb]))
                if pair in seen:
                    continue
                seen.add(pair)
                # suggest merging the lower-units / COGS-missing one INTO the richer one
                src, tgt = (b, a) if (a.get("units_sold", 0) >= b.get("units_sold", 0)) else (a, b)
                suggestions.append({
                    "source": src["_id"], "source_name": src.get("name"),
                    "target": tgt["_id"], "target_name": tgt.get("name"),
                    "shared_terms": sorted(inter)[:8],
                    "confidence": round(jac, 2),
                    "reason": f"Names share {sorted(shared_kw) or sorted(inter)[:3]} (similarity {round(jac*100)}%)",
                })
    suggestions.sort(key=lambda x: -x["confidence"])
    return {"suggestions": suggestions, "count": len(suggestions),
            "note": "Suggestions only — approve each merge manually. Nothing is auto-merged (e.g. a combo "
                    "sharing a name with a component stays separate unless you confirm)."}


async def get_cogs_for_period(start, end):
    """Authoritative COGS for the profit engine. Aggregated over the SAME shipped,
    de-duplicated shipment population as Shipped Sales (no double count). Snapshot-based
    (stable). Returns total, per-product breakdown and a missing-COGS data-quality block."""
    from shipment_population import compute_population
    pop = await compute_population(start, end)
    rows = pop.get("rows") or []
    # the set that contributes to Shipped Sales: shipped, non-duplicate
    relevant = {str(r["shipment_id"]): r for r in rows
                if r.get("is_shipped") and not r.get("is_duplicate") and r.get("shipment_id") is not None}
    return await cogs_for_shipments(relevant)


async def cogs_for_shipments(relevant: dict):
    """Applied COGS over an explicit set {shipment_id: {"sales_value": ..}} (snapshot-based)."""
    ids = set(relevant.keys())
    # ensure new lines are snapshotted (idempotent; preserves existing snapshots)
    if ids:
        await apply_cogs(only_missing=True, shipment_ids=ids)
    snaps = await db.order_line_cogs.find({"ref_id": {"$in": list(ids)}}, {"_id": 0}).to_list(500000)
    snap_by_ship = {}
    for s in snaps:
        snap_by_ship.setdefault(s["ref_id"], []).append(s)

    src = await _shipment_lines()
    total = 0.0
    breakdown = {}
    missing_skus, missing_units = {}, 0
    missing_orders = 0
    missing_revenue = 0.0
    missing_detail = {}
    lines_with = lines_missing = 0

    for sid, row in relevant.items():
        costed = snap_by_ship.get(sid, [])
        costed_idx = {s["line_index"] for s in costed}
        for s in costed:
            total += s["applied_cogs"]
            b = breakdown.setdefault(s["sku"], {"sku": s["sku"], "product": s.get("name") or s["sku"],
                                                "units": 0, "total_cogs": 0.0})
            b["units"] += s["quantity"]; b["total_cogs"] += s["applied_cogs"]
            lines_with += 1
        # missing lines = shipment lines with no snapshot
        sh = src.get(sid) or {"lines": []}
        order_had_missing = False
        m_lines = []
        for idx, ln in enumerate(sh["lines"]):
            if idx in costed_idx:
                continue
            # a line is 'missing' only if it has an identifiable product but no COGS
            key = ln["sku"] or ln["product_id"] or (_norm_name(ln["name"]) or None)
            if not key:
                continue
            lines_missing += 1
            order_had_missing = True
            mk = ln["sku"] or ln["name"] or "?"
            missing_skus[mk] = missing_skus.get(mk, 0) + (ln["qty"] or 0)
            missing_units += (ln["qty"] or 0)
            m_lines.append({"sku": ln["sku"] or ln["product_id"], "name": ln["name"], "units": ln["qty"] or 0})
        if order_had_missing:
            missing_orders += 1
            missing_revenue += (row.get("sales_value") or 0)
            missing_detail[sid] = m_lines

    bl = sorted(breakdown.values(), key=lambda x: -x["total_cogs"])
    for b in bl:
        b["total_cogs"] = round(b["total_cogs"], 2)
    return {
        "total_cogs": round(total, 2),
        "breakdown": bl,
        "shipments_included": len(ids),
        "lines_with_cogs": lines_with,
        "lines_missing_cogs": lines_missing,
        "complete": lines_missing == 0,
        "missing": {
            "by_shipment": missing_detail,
            "orders": missing_orders,
            "units": missing_units,
            "revenue": round(missing_revenue, 2),
            "skus": sorted(missing_skus.keys())[:100],
            "by_sku": [{"sku": k, "units": v} for k, v in sorted(missing_skus.items(), key=lambda x: -x[1])],
        },
        "basis": "Authoritative shipment population (shipped, de-duplicated) · snapshot-based applied COGS",
    }
