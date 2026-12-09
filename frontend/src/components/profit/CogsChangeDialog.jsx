import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2, TriangleAlert, CheckCircle2, ArrowRight } from "lucide-react";
import { toast } from "sonner";
import api from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from "@/components/ui/dialog";

const inr = (n) => (n === null || n === undefined) ? "—" : new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 }).format(n);
const today = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
const TITLES = { set_current: "Set product cost", add: "Add cost period", correct: "Correct historical cost", recalc: "Recalculate historical COGS" };

function Stat({ l, v, tone, testid }) {
  return (
    <div className="rounded-lg bg-[#0f1219] px-3 py-2" data-testid={testid}>
      <p className="text-[10px] uppercase tracking-wide text-slate-500">{l}</p>
      <p className={`text-sm font-semibold tabular-nums ${tone || "text-slate-100"}`}>{v}</p>
    </div>
  );
}

function IssueList({ title, rows, count, testid }) {
  if (!count) return null;
  return (
    <div className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-3" data-testid={testid}>
      <p className="text-xs font-medium text-amber-300 mb-1">{title} ({count})</p>
      <div className="max-h-28 overflow-y-auto space-y-0.5">
        {rows.slice(0, 50).map((r, i) => <p key={i} className="text-[11px] text-slate-400">{r.order_key ? `#${r.order_key}` : r.shipment_id} · shipped {r.shipment_date || "—"} · {r.quantity}u — {r.issue}</p>)}
      </div>
    </div>
  );
}

export function CogsPreview({ p }) {
  const imp = p.impact; const tl = Object.entries(p.timelines || {});
  const multi = tl.length > 1;
  return (
    <div className="space-y-3 text-sm" data-testid="cogs-preview">
      {multi && <p className="text-xs text-slate-300">Re-apply the saved timeline to order lines whose snapshot differs · {tl.length} products checked</p>}
      {tl.map(([sku, t], i) => (multi && !t.issues?.gaps?.length) ? null : (
        <div key={sku} className="space-y-1" data-testid={`cogs-preview-changes-${i}`}>
          {multi && <p className="text-[11px] font-medium text-slate-400">SKU {sku}</p>}
          {!multi && t.changes.map((c, j) => <p key={j} className="text-xs text-slate-300 flex items-center gap-1.5"><ArrowRight className="h-3 w-3 text-amber-300" />{c}</p>)}
          {t.issues?.gaps?.map((g, j) => <p key={`g${j}`} className="text-[11px] text-amber-300">Gap {g.from} → {g.to || "onwards"}: {g.note}</p>)}
        </div>))}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
        <Stat l="Affected orders" v={imp.affected_orders} testid="cogs-preview-orders" />
        <Stat l="Affected units" v={imp.affected_units} testid="cogs-preview-units" />
        <Stat l="COGS before" v={inr(imp.affected_cogs_before)} testid="cogs-preview-before" />
        <Stat l="COGS after" v={inr(imp.affected_cogs_after)} testid="cogs-preview-after" />
        <Stat l="Product COGS before (all-time)" v={inr(imp.historical_cogs_before)} testid="cogs-preview-hist-before" />
        <Stat l="Product COGS after (all-time)" v={inr(imp.historical_cogs_after)} testid="cogs-preview-hist-after" />
        <Stat l="Profit impact" v={inr(imp.profit_impact)} tone={imp.profit_impact < 0 ? "text-red-400" : "text-emerald-300"} testid="cogs-preview-profit" />
        <Stat l="Newly costed lines" v={imp.newly_costed_lines} testid="cogs-preview-new" />
      </div>
      {imp.by_month?.length > 0 && (
        <div className="rounded-lg border border-white/10 p-2" data-testid="cogs-preview-months">
          <p className="text-[11px] text-slate-500 mb-1">Reporting periods changed (by delivery month — when the sale is recognised)</p>
          {imp.by_month.map((m) => <p key={m.month} className="text-xs text-slate-300 tabular-nums">{m.month}: {m.units}u · COGS {inr(m.cogs_before)} → {inr(m.cogs_after)} · profit {m.profit_impact >= 0 ? "+" : ""}{inr(m.profit_impact)}</p>)}
        </div>)}
      {imp.non_profit_lines_updated > 0 && <p className="text-[11px] text-slate-500">{imp.non_profit_lines_updated} RTO / in-transit line(s) also re-costed — not in profit until delivered.</p>}
      {imp.excluded_cancelled_lines > 0 && <p className="text-[11px] text-slate-500">{imp.excluded_cancelled_lines} cancelled line(s) excluded — never costed.</p>}
      <IssueList title="Missing cost — no period covers these delivered orders (stay flagged, never ₹0)" rows={imp.missing} count={p.counts?.missing} testid="cogs-preview-missing" />
      <IssueList title="Conflicting — existing snapshot kept unchanged" rows={imp.conflicts} count={p.counts?.conflicts} testid="cogs-preview-conflicts" />
      <IssueList title="Ambiguous — needs review" rows={imp.ambiguous} count={p.counts?.ambiguous} testid="cogs-preview-ambiguous" />
    </div>
  );
}

export function CogsChangeDialog({ open, onClose, sku, productName, action, initial = {}, lockStart }) {
  const qc = useQueryClient();
  const [f, setF] = useState({});
  const [prev, setPrev] = useState(null);
  useEffect(() => { if (open) { setF({ unit_cogs: "", start_date: action === "set_current" ? today() : "", end_date: "", reason: "", ...initial }); setPrev(null); } }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
  const set = (k) => (e) => setF((x) => ({ ...x, [k]: e.target.value }));
  const doPreview = useMutation({
    mutationFn: async () => (await api.post("/finance/cogs/preview", { action, sku, product_name: productName, ...f,
      unit_cogs: action === "recalc" ? undefined : parseFloat(f.unit_cogs), end_date: f.end_date || undefined })).data,
    onSuccess: setPrev,
    onError: (e) => toast.error(e.response?.data?.detail || "Preview failed"),
  });
  const approve = useMutation({
    mutationFn: async () => (await api.post("/finance/cogs/apply", { preview_id: prev.preview_id })).data,
    onSuccess: (d) => { toast.success(`Approved — ${d.snapshots_written} order line(s) updated · profit impact ${inr(d.profit_impact)}`); qc.invalidateQueries(); onClose(); },
    onError: (e) => { toast.error(e.response?.data?.detail || "Apply failed"); setPrev(null); },
  });
  const valid = action === "recalc" || (f.unit_cogs !== "" && Number(f.unit_cogs) >= 0 && f.start_date);
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="bg-[#141821] border-white/10 text-slate-100 max-w-2xl max-h-[85vh] overflow-y-auto" data-testid="cogs-change-dialog">
        <DialogHeader>
          <DialogTitle>{TITLES[action]}{productName ? ` — ${productName}` : ""}</DialogTitle>
          <DialogDescription className="text-slate-500">The entry date is not the cost date: the shipment date of each order decides its cost period; COGS is reported with the sale (delivery date). Nothing changes until you approve.</DialogDescription>
        </DialogHeader>
        {!prev && action !== "recalc" && (
          <div className="grid grid-cols-2 gap-2" data-testid="cogs-change-form">
            <div><p className="text-[11px] text-slate-500 mb-1">Unit cost (₹)</p><Input type="number" min="0" value={f.unit_cogs ?? ""} onChange={set("unit_cogs")} className="bg-[#0f1219] border-white/10 h-8" data-testid="cogs-change-cost" /></div>
            <div><p className="text-[11px] text-slate-500 mb-1">Effective from (shipment date)</p><Input type="date" value={f.start_date ?? ""} onChange={set("start_date")} disabled={lockStart} className="bg-[#0f1219] border-white/10 h-8" data-testid="cogs-change-start" /></div>
            {action === "add" && <div><p className="text-[11px] text-slate-500 mb-1">Effective until (blank = ongoing)</p><Input type="date" value={f.end_date ?? ""} onChange={set("end_date")} className="bg-[#0f1219] border-white/10 h-8" data-testid="cogs-change-end" /></div>}
            <div className={action === "add" ? "" : "col-span-2"}><p className="text-[11px] text-slate-500 mb-1">Reason</p><Input value={f.reason ?? ""} onChange={set("reason")} placeholder="e.g. Supplier invoice" className="bg-[#0f1219] border-white/10 h-8" data-testid="cogs-change-reason" /></div>
          </div>)}
        {prev && <CogsPreview p={prev} />}
        <DialogFooter className="gap-2">
          <Button variant="outline" onClick={() => (prev && action !== "recalc" ? setPrev(null) : onClose())} className="border-white/10" data-testid="cogs-change-back">{prev && action !== "recalc" ? "Back" : "Cancel"}</Button>
          {!prev ? (
            <Button onClick={() => doPreview.mutate()} disabled={!valid || doPreview.isPending} className="bg-slate-200 text-black hover:bg-white" data-testid="cogs-change-preview-btn">
              {doPreview.isPending ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <TriangleAlert className="h-4 w-4 mr-2" />} Preview impact</Button>
          ) : (
            <Button onClick={() => approve.mutate()} disabled={approve.isPending} className="bg-amber-400 text-black hover:bg-amber-300" data-testid="cogs-change-approve-btn">
              {approve.isPending ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <CheckCircle2 className="h-4 w-4 mr-2" />} Approve & apply</Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
