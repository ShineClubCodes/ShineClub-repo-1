"""ONE COGS change pipeline: every COGS edit (quick box, edit dialog, timeline add/correct,
missing-COGS fixer, financial dashboard, recalculation) goes preview → explicit approval → apply.

Rules:
  * Shipment date selects the unit-cost period; COGS is recognised with the sale (delivery date)
    by the existing Profit Engine — unchanged.
  * Only lines whose timeline cost changes are rewritten; everything else keeps its snapshot.
  * Uncovered lines are flagged missing, never ₹0 or the latest cost.
  * Cancelled orders are never costed; RTO / in-transit lines are snapshotted but not in profit.
"""
import uuid
from collections import defaultdict
from datetime import date

from database import db, now_iso
import cogs_engine as ce

PREVIEWS = "cogs_previews"
AUDIT = "cogs_audit"


def _uc(v):
    try:
        uc = float(v)
    except (TypeError, ValueError):
        raise ValueError("unit_cogs must be a number")
    if uc < 0:
        raise ValueError("unit_cogs cannot be negative")
    return uc


def _label(h):
    return f"₹{h['unit_cogs']:g} {h['effective_date']} → {h.get('end_date') or 'ongoing'}"


def _insert_period(hist, new, changes):
    s, e = new["effective_date"], new.get("end_date")
    over = [h for h in hist if s <= (h.get("end_date") or "9999-12-31") and h["effective_date"] <= (e or "9999-12-31")]
    if not over:
        hist.append(new)
        changes.append(f"Add {_label(new)}")
        return
    if len(over) == 1:
        p = over[0]
        if p["effective_date"] == s:
            raise ValueError(f"A period already starts on {s} ({_label(p)}). Use Correct on that period instead.")
        if p["effective_date"] < s:
            orig_end = p.get("end_date")
            before = _label(p)
            p["end_date"] = ce._shift(s, -1)
            changes.append(f"Shorten {before} → ends {p['end_date']}")
            hist.append(new)
            changes.append(f"Add {_label(new)}")
            if e and (orig_end is None or e < orig_end):
                cont = {"unit_cogs": p["unit_cogs"], "effective_date": ce._shift(e, 1), "end_date": orig_end,
                        "reason": f"Continuation of ₹{p['unit_cogs']:g} period after inserted period",
                        "set_at": now_iso(), "entered_on": date.today().isoformat()}
                hist.append(cont)
                changes.append(f"Continue previous cost {_label(cont)}")
            return
    raise ValueError("New period overlaps: " + "; ".join(_label(h) for h in over)
                     + ". Choose non-overlapping dates or correct the existing period.")


def build_history(existing, action, payload, user):
    """Return (current_history, proposed_history, changes). Raises ValueError on invalid input."""
    cur = ce.normalized_history(existing)
    hist = [dict(h) for h in cur]
    changes = []
    stamp = {"set_at": now_iso(), "entered_on": date.today().isoformat(), "set_by": user,
             "reason": (payload.get("reason") or None)}
    if action == "recalc":
        return cur, hist, ["Re-apply the saved timeline to order lines whose snapshot differs"]
    uc = _uc(payload.get("unit_cogs"))
    if action == "set_current":
        start = ce._valid_date(payload.get("start_date") or date.today().isoformat(), "start_date")
        same = next((h for h in hist if h["effective_date"] == start), None)
        if same:
            action, payload = "correct", {**payload, "start_date": start}
        else:
            _insert_period(hist, {"unit_cogs": uc, "effective_date": start, "end_date": None, **stamp}, changes)
    if action == "add":
        start = ce._valid_date(payload.get("start_date"), "start_date")
        end = ce._valid_date(payload["end_date"], "end_date") if payload.get("end_date") else None
        if end and end < start:
            raise ValueError("end_date cannot be before start_date")
        _insert_period(hist, {"unit_cogs": uc, "effective_date": start, "end_date": end, **stamp}, changes)
    if action == "correct":
        start = ce._valid_date(payload.get("start_date"), "start_date")
        t = next((h for h in hist if h["effective_date"] == start), None)
        if not t:
            raise ValueError(f"No COGS period starts on {start}")
        if t["unit_cogs"] == uc:
            raise ValueError("New cost equals the existing cost — nothing to change")
        changes.append(f"Correct {_label(t)} → ₹{uc:g}")
        t.setdefault("corrections", [])
        t["corrections"] = list(t["corrections"]) + [{"from": t["unit_cogs"], "to": uc, "reason": stamp["reason"],
                                                       "at": stamp["set_at"], "by": user}]
        t["unit_cogs"] = uc
        if stamp["reason"]:
            t["reason"] = stamp["reason"]
    if action not in ("set_current", "add", "correct"):
        raise ValueError("unknown action")
    hist.sort(key=lambda h: h["effective_date"])
    issues = ce.timeline_issues(hist)
    if issues["overlaps"] or issues["invalid"]:
        raise ValueError(f"Timeline invalid: {issues['overlaps'] or issues['invalid']}")
    return cur, hist, changes


async def _eligibility():
    """shipment_id → delivered order info (Profit Engine recognition), and cancelled shipment ids."""
    from profit_engine import load_ledger
    ledger, *_ = await load_ledger()
    deliv, cancelled, status = {}, set(), {}
    for o in ledger:
        for sid in o.get("shipment_ids") or []:
            status[str(sid)] = o["outcome"]
            if o["outcome"] == "cancelled":
                cancelled.add(str(sid))
        if o["outcome"] == "delivered" and o.get("outcome_date"):
            for sid in o.get("delivered_shipment_ids") or []:
                deliv[str(sid)] = {"order_key": o["order_key"], "delivery_date": ce._d10(o["outcome_date"])}
    return deliv, cancelled, status


async def compute_impact(hist_pairs, mode):
    """hist_pairs: {sku: (current_hist, proposed_hist)}. Pure read — writes nothing."""
    skus = set(hist_pairs)
    src = await ce._shipment_lines()
    snaps = {s["_id"]: s for s in await db.order_line_cogs.find({"sku": {"$in": list(skus)}}).to_list(500000)}
    deliv, cancelled, status = await _eligibility()
    affected, missing, conflicts, ambiguous = [], [], [], []
    excluded_cancelled = 0
    before_all = after_all = 0.0
    for sid, sh in src.items():
        bd, basis = ce.cost_basis(sh)
        for idx, ln in enumerate(sh["lines"]):
            sku = ce.line_sku(ln)
            if sku not in skus:
                continue
            cur_h, new_h = hist_pairs[sku]
            snap_id = f"{sid}|{idx}"
            snap = snaps.get(snap_id)
            elig = deliv.get(sid)
            qty = ln["qty"] or 0
            base = {"snap_id": snap_id, "shipment_id": sid, "sku": sku, "order_key": (elig or {}).get("order_key"),
                    "shipment_date": bd, "cost_basis": basis, "delivery_date": (elig or {}).get("delivery_date"),
                    "status": status.get(sid, "unknown"), "quantity": qty, "eligible": bool(elig)}
            old_val = float(snap["applied_cogs"]) if snap else None
            if sid in cancelled:
                excluded_cancelled += 1
                continue
            if not bd:
                ambiguous.append({**base, "issue": "No shipment or order date — cannot choose a cost period"})
                continue
            if qty <= 0:
                ambiguous.append({**base, "issue": "Zero quantity on line"})
                continue
            if basis != "shipment_date":
                ambiguous.append({**base, "issue": "No shipment date — order date used to choose the cost period"})
            np, cp = ce.pick_period(new_h, bd), ce.pick_period(cur_h, bd)
            if elig and old_val is not None:
                before_all += old_val
            if np is None:
                if elig:
                    if snap:
                        after_all += old_val
                        conflicts.append({**base, "issue": "Existing snapshot but no cost period covers this date — kept as is",
                                          "snapshot_unit_cogs": snap["unit_cogs_applied"]})
                    else:
                        missing.append({**base, "issue": "No cost period covers the shipment date"})
                continue
            new_val = round(np["unit_cogs"] * qty, 2)
            timeline_changed = (cp is None) or cp["unit_cogs"] != np["unit_cogs"] or cp["effective_date"] != np["effective_date"]
            if snap and abs(old_val - new_val) < 0.005:
                if elig:
                    after_all += old_val
                continue
            if snap and not timeline_changed and mode != "recalc":
                if elig:
                    after_all += old_val
                    conflicts.append({**base, "issue": "Existing snapshot differs from the timeline — kept (use Recalculate to review)",
                                      "snapshot_unit_cogs": snap["unit_cogs_applied"], "timeline_unit_cogs": np["unit_cogs"]})
                continue
            if elig:
                after_all += new_val
            affected.append({**base, "old_unit_cogs": snap["unit_cogs_applied"] if snap else None,
                             "new_unit_cogs": np["unit_cogs"], "old_cogs": old_val, "new_cogs": new_val,
                             "period_start": np["effective_date"], "period_end": np.get("end_date"),
                             "line_index": idx})
    el = [a for a in affected if a["eligible"]]
    by_month = defaultdict(lambda: {"before": 0.0, "after": 0.0, "lines": 0, "units": 0})
    for a in el:
        m = by_month[a["delivery_date"][:7]]
        m["before"] += a["old_cogs"] or 0
        m["after"] += a["new_cogs"]
        m["lines"] += 1
        m["units"] += a["quantity"]
    months = [{"month": k, "cogs_before": round(v["before"], 2), "cogs_after": round(v["after"], 2),
               "profit_impact": round(v["before"] - v["after"], 2), "lines": v["lines"], "units": v["units"]}
              for k, v in sorted(by_month.items())]
    before = round(sum(a["old_cogs"] or 0 for a in el), 2)
    after = round(sum(a["new_cogs"] for a in el), 2)
    return {
        "affected_orders": len({a["order_key"] for a in el}),
        "affected_lines": len(el), "affected_units": sum(a["quantity"] for a in el),
        "newly_costed_lines": sum(1 for a in el if a["old_cogs"] is None),
        "affected_cogs_before": before, "affected_cogs_after": after,
        "profit_impact": round(before - after, 2),
        "historical_cogs_before": round(before_all, 2), "historical_cogs_after": round(after_all, 2),
        "by_month": months,
        "non_profit_lines_updated": sum(1 for a in affected if not a["eligible"]),
        "excluded_cancelled_lines": excluded_cancelled,
        "missing": missing, "conflicts": conflicts, "ambiguous": ambiguous,
        "_affected": affected,
    }


def _public(p):
    out = {k: v for k, v in p.items() if k not in ("_affected", "_id")}
    imp = out.get("impact") or {}
    out["counts"] = {k: len(imp.get(k) or []) for k in ("missing", "conflicts", "ambiguous")}
    out["impact"] = {k: (v[:200] if isinstance(v, list) and k in ("missing", "conflicts", "ambiguous") else v)
                     for k, v in imp.items() if k != "_affected"}
    out["impact"]["affected_sample"] = (imp.get("_affected") or [])[:200]
    out["preview_id"] = p["_id"]
    return out


async def preview(action, payload, user):
    if action == "recalc":
        skus = [payload["sku"]] if payload.get("sku") else [r["sku"] for r in await db.cogs_config.find({}, {"sku": 1}).to_list(5000)]
    else:
        sku = str(payload.get("sku") or "").strip()
        if not sku:
            raise ValueError("sku is required")
        skus = [sku]
    pairs, timelines, versions = {}, {}, {}
    for sku in skus:
        existing = await db.cogs_config.find_one({"sku": sku}) or {}
        cur, new, changes = build_history(existing, action, payload, user)
        if not new and action == "recalc":
            continue
        pairs[sku] = (cur, new)
        versions[sku] = existing.get("updated_at")
        timelines[sku] = {"old_periods": cur, "new_periods": new, "changes": changes,
                          "issues": ce.timeline_issues(new),
                          "old_unit_cogs": (ce.pick_period(cur, payload.get("start_date") or date.today().isoformat()) or {}).get("unit_cogs")}
    impact = await compute_impact(pairs, action)
    pid = uuid.uuid4().hex[:16]
    doc = {"_id": pid, "action": action, "payload": payload, "skus": list(pairs), "timelines": timelines,
           "versions": versions, "impact": impact, "status": "pending",
           "created_at": now_iso(), "created_by": user}
    await db[PREVIEWS].insert_one(doc)
    return _public(doc)


async def apply(preview_id, user):
    p = await db[PREVIEWS].find_one({"_id": preview_id})
    if not p:
        raise LookupError("Preview not found")
    if p["status"] != "pending":
        raise PermissionError(f"Preview already {p['status']}")
    for sku, ver in p["versions"].items():
        cur = await db.cogs_config.find_one({"sku": sku}) or {}
        if cur.get("updated_at") != ver:
            raise PermissionError("COGS for this product changed since the preview — preview again")
    pairs = {sku: (t["old_periods"], t["new_periods"]) for sku, t in p["timelines"].items()}
    fresh = await compute_impact(pairs, p["action"])
    if (fresh["affected_lines"], fresh["affected_cogs_after"]) != (p["impact"]["affected_lines"], p["impact"]["affected_cogs_after"]):
        raise PermissionError("Order data changed since the preview — preview again")
    if p["action"] != "recalc":
        for sku, t in p["timelines"].items():
            await ce.save_history(sku, t["new_periods"], product_name=p["payload"].get("product_name"))
    src = await ce._shipment_lines()
    written = 0
    for a in fresh["_affected"]:
        sh = src[a["shipment_id"]]
        ln = sh["lines"][a["line_index"]]
        period = {"unit_cogs": a["new_unit_cogs"], "effective_date": a["period_start"], "end_date": a["period_end"]}
        doc = ce.snapshot_doc(a["shipment_id"], a["line_index"], sh, ln, a["sku"], period, a["shipment_date"], a["cost_basis"])
        doc["change_id"] = preview_id
        await db.order_line_cogs.replace_one({"_id": doc["_id"]}, doc, upsert=True)
        written += 1
    await db.reconciliation_cache.delete_many({})
    imp = {k: v for k, v in fresh.items() if k != "_affected"}
    audit = {"_id": preview_id, "action": p["action"], "skus": p["skus"], "payload": p["payload"],
             "timelines": p["timelines"], "impact": imp,
             "affected_lines": [{k: a[k] for k in ("snap_id", "order_key", "shipment_date", "delivery_date", "quantity",
                                                   "old_unit_cogs", "new_unit_cogs", "old_cogs", "new_cogs", "eligible")}
                                for a in fresh["_affected"]],
             "entered_at": now_iso(), "entered_by": user, "previewed_by": p["created_by"]}
    await db[AUDIT].insert_one(audit)
    await db[PREVIEWS].update_one({"_id": preview_id}, {"$set": {"status": "applied", "applied_at": now_iso(), "applied_by": user}})
    return {"ok": True, "change_id": preview_id, "snapshots_written": written,
            "profit_impact": imp["profit_impact"], "affected_orders": imp["affected_orders"]}


async def resnapshot_skus(skus, reason, user):
    """Used by product merge/unmerge (an explicit user action): re-snapshot only these SKUs, audited."""
    skus = [s for s in skus if s]
    old = await db.order_line_cogs.find({"sku": {"$in": skus}}).to_list(500000)
    before = round(sum(s["applied_cogs"] for s in old), 2)
    await db.order_line_cogs.delete_many({"sku": {"$in": skus}})
    res = await ce.apply_cogs(only_missing=True)
    new = await db.order_line_cogs.find({"sku": {"$in": skus}}, {"applied_cogs": 1}).to_list(500000)
    after = round(sum(s["applied_cogs"] for s in new), 2)
    await db[AUDIT].insert_one({"_id": uuid.uuid4().hex[:16], "action": reason, "skus": skus,
                                "impact": {"historical_cogs_before": before, "historical_cogs_after": after,
                                           "lines_before": len(old), "lines_after": len(new)},
                                "entered_at": now_iso(), "entered_by": user})
    return res


async def audit_log(sku=None, limit=50):
    q = {"skus": sku} if sku else {}
    rows = await db[AUDIT].find(q, {"affected_lines": 0, "timelines.old_periods": 0}).sort("entered_at", -1).to_list(limit)
    for r in rows:
        r["id"] = r.pop("_id")
    return rows
