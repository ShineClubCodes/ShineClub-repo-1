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
async def _cogs_history():
    """{sku: sorted[{unit_cogs, effective_date}]} from cogs_config (current + history)."""
    rows = await db.cogs_config.find({}, {"_id": 0}).to_list(5000)
    out = {}
    for r in rows:
        if r.get("unit_cogs") is None:
            continue
        sku = str(r["sku"])
        hist = _normalized_history(r)
        if hist:
            out[sku] = hist
    return out


def _pick_version(hist, dt):
    """Latest version whose period covers dt. Respects end_date; never leaves uncosted."""
    dt = (dt or date.today().isoformat())[:10]
    chosen = None
    for h in hist:
        start = h.get("effective_date") or ""
        end = h.get("end_date") or "9999-12-31"
        if start <= dt <= end:
            chosen = h
            break
        if start <= dt:
            chosen = h
    if chosen is None:
        chosen = hist[0]
    return float(chosen["unit_cogs"]), chosen.get("effective_date")


async def set_cogs(sku, unit_cogs, product_name=None, effective_date=None):
    """Manual COGS entry (the ONLY way COGS changes). Appends an effective-dated version to
    history and backfills snapshots for lines of this SKU that don't yet have one."""
    sku = str(sku or "").strip()
    if not sku:
        raise ValueError("sku required")
    existing = await db.cogs_config.find_one({"sku": sku}) or {}
    eff = effective_date or date.today().isoformat()
    uc = None if unit_cogs in (None, "") else float(unit_cogs)
    history = list(existing.get("history") or [])
    if uc is not None:
        # de-dupe identical (date,value); a new value on an existing date replaces that date's entry
        history = [h for h in history if h.get("effective_date") != eff]
        history.append({"unit_cogs": uc, "effective_date": eff, "set_at": now_iso()})
        history.sort(key=lambda h: h.get("effective_date") or "")
    doc = {"sku": sku,
           "product_name": product_name if product_name is not None else existing.get("product_name"),
           "unit_cogs": (uc if uc is not None else existing.get("unit_cogs")),
           "effective_date": eff, "history": history, "updated_at": now_iso()}
    await db.cogs_config.update_one({"sku": sku}, {"$set": doc}, upsert=True)
    # keep the product catalog name label in sync with a manual rename (never COGS)
    if product_name:
        await db.products.update_one({"_id": sku}, {"$set": {"name": product_name}})
    # backfill: snapshot historical + current lines of this SKU that have no snapshot yet.
    applied = await apply_cogs(only_missing=True, skus={sku})
    return {"sku": sku, "unit_cogs": doc["unit_cogs"], "effective_date": eff,
            "history": history, "backfill": applied}


def _valid_date(d, label):
    try:
        return date.fromisoformat(str(d)).isoformat()
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a valid YYYY-MM-DD date")


def _normalized_history(existing):
    """Seed legacy single-value COGS as a period; close stale open-ended entries at next start."""
    history = [dict(h) for h in (existing.get("history") or []) if h.get("unit_cogs") is not None]
    if not history and existing.get("unit_cogs") is not None:
        history = [{"unit_cogs": float(existing["unit_cogs"]), "effective_date": "2024-01-01",
                    "end_date": None, "reason": "Existing COGS (before date-wise periods)", "set_at": now_iso()}]
    history.sort(key=lambda h: h.get("effective_date") or "")
    for h, nxt in zip(history, history[1:]):
        if not h.get("end_date") or h["end_date"] >= nxt["effective_date"]:
            h["end_date"] = (date.fromisoformat(nxt["effective_date"]) - timedelta(days=1)).isoformat()
    return history


async def _save_history(sku, existing, history):
    history.sort(key=lambda h: h.get("effective_date") or "")
    latest = history[-1] if history else {}
    doc = {"sku": sku, "product_name": existing.get("product_name"), "history": history,
           "unit_cogs": latest.get("unit_cogs", existing.get("unit_cogs")),
           "effective_date": latest.get("effective_date", existing.get("effective_date")),
           "updated_at": now_iso()}
    await db.cogs_config.update_one({"sku": sku}, {"$set": doc}, upsert=True)
    return history


async def add_cogs_period(sku, unit_cogs, start_date, end_date=None, reason=None, user=None):
    """Add a COGS period. Auto-closes an earlier open-ended period; rejects real overlaps.
    Only order lines dated inside the new period are re-costed; all other snapshots stay."""
    sku = str(sku or "").strip()
    if not sku:
        raise ValueError("sku required")
    try:
        uc = float(unit_cogs)
    except (TypeError, ValueError):
        raise ValueError("unit_cogs must be a number")
    if uc < 0:
        raise ValueError("unit_cogs cannot be negative")
    start_date = _valid_date(start_date, "start_date")
    end_date = _valid_date(end_date, "end_date") if end_date else None
    if end_date and end_date < start_date:
        raise ValueError("end_date cannot be before start_date")
    existing = await db.cogs_config.find_one({"sku": sku}) or {}
    history = _normalized_history(existing)
    for h in history:
        h_start = h.get("effective_date") or ""
        if not h.get("end_date") and h_start < start_date:
            h["end_date"] = (date.fromisoformat(start_date) - timedelta(days=1)).isoformat()
    for h in history:
        h_end = h.get("end_date") or "9999-12-31"
        if start_date <= h_end and (end_date or "9999-12-31") >= (h.get("effective_date") or ""):
            raise ValueError(f"Period overlaps with existing period {h.get('effective_date')} to {h.get('end_date') or 'ongoing'}")
    history.append({"unit_cogs": uc, "effective_date": start_date, "end_date": end_date,
                    "reason": reason, "set_at": now_iso(), "set_by": user})
    history = await _save_history(sku, existing, history)
    applied = await apply_cogs(only_missing=False, recalc=True, skus={sku},
                               date_from=start_date, date_to=end_date)
    return {"sku": sku, "history": history, "added": {"start": start_date, "end": end_date, "unit_cogs": uc},
            "recosted": applied}


async def correct_cogs_period(sku, start_date, unit_cogs, reason=None, user=None):
    """Correct the cost of an existing period. Re-costs only the lines inside that period."""
    sku = str(sku or "").strip()
    try:
        uc = float(unit_cogs)
    except (TypeError, ValueError):
        raise ValueError("unit_cogs must be a number")
    if uc < 0:
        raise ValueError("unit_cogs cannot be negative")
    existing = await db.cogs_config.find_one({"sku": sku})
    if not existing:
        raise ValueError("No COGS configured for this product")
    history = _normalized_history(existing)
    target = next((h for h in history if h.get("effective_date") == start_date), None)
    if not target:
        raise ValueError(f"No COGS period starting {start_date}")
    target.setdefault("corrections", []).append(
        {"from": target.get("unit_cogs"), "to": uc, "reason": reason, "at": now_iso(), "by": user})
    target["unit_cogs"] = uc
    if reason:
        target["reason"] = reason
    history = await _save_history(sku, existing, history)
    applied = await apply_cogs(only_missing=False, recalc=True, skus={sku},
                               date_from=start_date, date_to=target.get("end_date"))
    return {"sku": sku, "history": history, "recosted": applied}


async def get_cogs_timeline(sku):
    """Full COGS history for a product with gap detection."""
    doc = await db.cogs_config.find_one({"sku": sku})
    if not doc:
        return {"sku": sku, "periods": [], "gaps": [], "current": None}
    history = _normalized_history(doc)
    periods, gaps = [], []
    prev_end = None
    for h in history:
        start = h.get("effective_date")
        end = h.get("end_date")
        if prev_end and prev_end != "ongoing":
            nxt = (date.fromisoformat(prev_end) + timedelta(days=1)).isoformat()
            if start > nxt:
                gaps.append({"from": nxt, "to": (date.fromisoformat(start) - timedelta(days=1)).isoformat(),
                             "note": "No COGS defined for this period"})
        periods.append({"start": start, "end": end or "ongoing", "unit_cogs": h.get("unit_cogs"),
                        "reason": h.get("reason"), "set_at": h.get("set_at"),
                        "corrections": h.get("corrections") or []})
        prev_end = end
    return {"sku": sku, "periods": periods, "gaps": gaps,
            "current": periods[-1] if periods else None}


# --------------------------------------------------------------------------- #
# Snapshotting — the stable per-order-line applied COGS
# --------------------------------------------------------------------------- #
async def apply_cogs(only_missing=True, recalc=False, skus=None, shipment_ids=None,
                     date_from=None, date_to=None):
    """Create/refresh order-line COGS snapshots. Idempotent.
      only_missing=True  → only snapshot lines that have NO snapshot (stable history preserved)
      recalc=True        → rebuild ALL snapshots from current effective-dated versions
      skus / shipment_ids → optional restriction (efficiency / targeted backfill)
    NEVER invents COGS: lines whose SKU has no configured cost get no snapshot."""
    hist = await _cogs_history()
    src = await _shipment_lines()
    existing = {}
    snap_q = {}
    if shipment_ids is not None:
        snap_q["ref_id"] = {"$in": list(shipment_ids)}
    for s in await db.order_line_cogs.find(snap_q, {"_id": 1}).to_list(500000):
        existing[s["_id"]] = True
    created = updated = skipped = 0
    ops_ids = shipment_ids if shipment_ids is not None else None
    for sid, sh in src.items():
        if ops_ids is not None and sid not in ops_ids:
            continue
        dt = sh["order_date"] or sh["shipment_date"]
        if date_from and (dt or "") < date_from:
            continue
        if date_to and (dt or "") > date_to + "T23:59:59":
            continue
        for idx, ln in enumerate(sh["lines"]):
            sku = ln["sku"] or ((str(ln["product_id"]) if ln["product_id"] else None)
                                or (_norm_name(ln["name"]) or None))
            if not sku or sku not in hist:
                continue                          # no manual COGS → flagged missing, never snapshotted
            if skus is not None and sku not in skus:
                continue
            snap_id = f"{sid}|{idx}"
            if snap_id in existing and only_missing and not recalc:
                skipped += 1
                continue
            unit_cogs, eff = _pick_version(hist[sku], dt)
            qty = ln["qty"] or 0
            doc = {"_id": snap_id, "ref_type": "shipment", "ref_id": sid, "line_index": idx,
                   "sku": sku, "name": ln["name"], "quantity": qty,
                   "unit_cogs_applied": unit_cogs, "applied_cogs": round(unit_cogs * qty, 2),
                   "cogs_effective_date": eff, "order_date": dt,
                   "shipment_date": sh["shipment_date"], "snapshotted_at": now_iso()}
            if snap_id in existing:
                await db.order_line_cogs.update_one({"_id": snap_id}, {"$set": doc})
                updated += 1
            else:
                await db.order_line_cogs.insert_one(doc)
                created += 1
    return {"snapshots_created": created, "snapshots_updated": updated, "skipped": skipped,
            "skus": sorted(skus) if skus else None}


async def recalculate_historical():
    """Explicit user action: rebuild ALL snapshots from current effective-dated versions."""
    await db.order_line_cogs.delete_many({})
    res = await apply_cogs(only_missing=False, recalc=True)
    return {"recalculated": True, **res}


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
        total_cogs = round(a["cogs"], 2) if unit_cogs is not None else None
        sales = round(a["sales"], 2)
        gp = round(sales - total_cogs, 2) if total_cogs is not None else None
        out.append({
            "product_key": key, "sku": a["sku"], "name": c.get("product_name") or a["name"],
            "units": a["units"], "sales": sales,
            "unit_cogs": unit_cogs, "total_cogs": total_cogs,
            "gross_profit": gp, "gross_margin_pct": (round(gp / sales * 100, 1) if (gp is not None and sales) else None),
            "cogs_pct": (round(total_cogs / sales * 100, 1) if (total_cogs is not None and sales) else None),
            "cogs_status": "set" if unit_cogs is not None else "missing",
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
