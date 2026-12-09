import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import api from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from "@/components/ui/dialog";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { toast } from "sonner";
import { Loader2, Pencil, Package, Search, TriangleAlert, RefreshCw, History, GitMerge, CheckCircle2 } from "lucide-react";

const inr = (n) => (n === null || n === undefined) ? null : new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n || 0);
const NA = <span className="text-slate-600 italic">Missing</span>;

function CogsBadge({ status }) {
  return status === "set"
    ? <Badge variant="outline" className="bg-emerald-500/15 text-emerald-300 border-emerald-500/25 text-[10px]" data-testid="cogs-status-set"><CheckCircle2 className="h-3 w-3 mr-1" />COGS Set</Badge>
    : <Badge variant="outline" className="bg-amber-500/15 text-amber-300 border-amber-500/25 text-[10px]" data-testid="cogs-status-missing"><TriangleAlert className="h-3 w-3 mr-1" />COGS Missing</Badge>;
}

function PeriodRow({ sku, p, i }) {
  const qc = useQueryClient();
  const [edit, setEdit] = useState(false);
  const [val, setVal] = useState(String(p.unit_cogs ?? ""));
  const [reason, setReason] = useState("");
  const fix = useMutation({
    mutationFn: async () => (await api.put("/finance/cogs/period", { sku, start_date: p.start, unit_cogs: parseFloat(val), reason: reason || undefined })).data,
    onSuccess: (d) => { toast.success(`Corrected — ${d.recosted?.snapshots_updated ?? 0} order line(s) in this period re-costed`); setEdit(false); qc.invalidateQueries(); },
    onError: (e) => toast.error(e.response?.data?.detail || "Correction failed"),
  });
  return (
    <div className="text-xs bg-[#0f1219] rounded-lg px-3 py-2 border-l-2 border-amber-400" data-testid={`timeline-period-${i}`}>
      <div className="flex items-center gap-3">
        <div className="flex-1">
          <p className="text-slate-200 font-medium" data-testid={`timeline-period-cogs-${i}`}>₹{p.unit_cogs} <span className="text-slate-500">/ unit</span></p>
          <p className="text-slate-500 text-[11px]">{p.start} → {p.end || "ongoing"}</p>
          {p.reason && <p className="text-slate-600 text-[10px]">{p.reason}</p>}
        </div>
        {!edit && <Button size="sm" variant="ghost" className="h-7 text-slate-400" onClick={() => setEdit(true)} data-testid={`timeline-correct-btn-${i}`}><Pencil className="h-3 w-3 mr-1" />Correct</Button>}
      </div>
      {edit && (
        <div className="flex flex-wrap items-center gap-2 mt-2">
          <Input type="number" min="0" value={val} onChange={(e) => setVal(e.target.value)} className="h-7 w-24 bg-[#141821] border-white/10 text-xs" data-testid={`timeline-correct-input-${i}`} />
          <Input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason for correction" className="h-7 flex-1 min-w-[140px] bg-[#141821] border-white/10 text-xs" data-testid={`timeline-correct-reason-${i}`} />
          <Button size="sm" className="h-7 bg-amber-400 text-black hover:bg-amber-300" disabled={fix.isPending || val === "" || Number(val) < 0}
            onClick={() => window.confirm(`Change this period's COGS from ₹${p.unit_cogs} to ₹${val}? Only orders dated ${p.start} → ${p.end} are re-costed.`) && fix.mutate()} data-testid={`timeline-correct-save-${i}`}>
            {fix.isPending ? <Loader2 className="h-3 w-3 animate-spin" /> : "Save"}</Button>
          <Button size="sm" variant="ghost" className="h-7 text-slate-400" onClick={() => setEdit(false)} data-testid={`timeline-correct-cancel-${i}`}>Cancel</Button>
        </div>
      )}
      {p.corrections?.length > 0 && (
        <div className="mt-1.5 space-y-0.5" data-testid={`timeline-corrections-${i}`}>
          {p.corrections.map((c, j) => <p key={j} className="text-[10px] text-slate-500">Corrected ₹{c.from} → ₹{c.to} on {(c.at || "").slice(0, 10)}{c.reason ? ` — ${c.reason}` : ""}</p>)}
        </div>
      )}
    </div>
  );
}

function CogsTimeline({ sku, onClose }) {
  const qc = useQueryClient();
  const { data: t, isLoading } = useQuery({
    queryKey: ["cogs-timeline", sku],
    queryFn: async () => (await api.get(`/finance/cogs/timeline/${encodeURIComponent(sku)}`)).data,
    enabled: !!sku,
  });
  const [newPeriod, setNewPeriod] = useState({ unit_cogs: "", start_date: "", end_date: "", reason: "" });
  const add = useMutation({
    mutationFn: async (p) => (await api.post("/finance/cogs/period", p)).data,
    onSuccess: () => { toast.success("COGS period added"); setNewPeriod({ unit_cogs: "", start_date: "", end_date: "", reason: "" }); qc.invalidateQueries(); },
    onError: (e) => toast.error(e.response?.data?.detail || "Failed to add period"),
  });
  if (isLoading) return <div className="flex items-center gap-2 text-slate-400 py-4"><Loader2 className="h-4 w-4 animate-spin" />Loading timeline…</div>;
  const periods = t?.periods || [];
  const gaps = t?.gaps || [];
  const set = (k) => (e) => setNewPeriod((p) => ({ ...p, [k]: e.target.value }));
  return (
    <div className="space-y-4" data-testid="cogs-timeline">
      {periods.length > 0 ? (
        <div className="space-y-2">{periods.map((p, i) => <PeriodRow key={`${p.start}-${i}`} sku={sku} p={p} i={i} />)}</div>
      ) : <p className="text-sm text-slate-500" data-testid="timeline-empty">No COGS periods defined yet.</p>}
      {gaps.length > 0 && (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-3" data-testid="timeline-gaps">
          <p className="text-xs font-medium text-amber-400 mb-1">COGS Gaps Detected</p>
          {gaps.map((g, i) => <p key={i} className="text-[11px] text-amber-300">{g.from} → {g.to}: {g.note}</p>)}
        </div>
      )}
      <div className="border-t border-white/10 pt-3 space-y-2">
        <p className="text-xs font-medium text-slate-300">Add New COGS Period</p>
        <p className="text-[11px] text-slate-500">A new start date automatically closes the current ongoing period the day before. Orders outside the new period keep their existing cost.</p>
        <div className="grid grid-cols-2 gap-2">
          <div><p className="text-[11px] text-slate-500 mb-1">Unit COGS (₹)</p><Input type="number" min="0" value={newPeriod.unit_cogs} onChange={set("unit_cogs")} className="bg-[#0f1219] border-white/10 h-8 text-xs" data-testid="timeline-new-cogs" /></div>
          <div><p className="text-[11px] text-slate-500 mb-1">Start Date</p><Input type="date" value={newPeriod.start_date} onChange={set("start_date")} className="bg-[#0f1219] border-white/10 h-8 text-xs" data-testid="timeline-new-start" /></div>
          <div><p className="text-[11px] text-slate-500 mb-1">End Date (optional)</p><Input type="date" value={newPeriod.end_date} onChange={set("end_date")} className="bg-[#0f1219] border-white/10 h-8 text-xs" data-testid="timeline-new-end" /></div>
          <div><p className="text-[11px] text-slate-500 mb-1">Reason</p><Input value={newPeriod.reason} onChange={set("reason")} placeholder="e.g. Supplier price change" className="bg-[#0f1219] border-white/10 h-8 text-xs" data-testid="timeline-new-reason" /></div>
        </div>
        <div className="flex justify-end gap-2">
          <Button variant="outline" size="sm" onClick={onClose} className="border-white/10" data-testid="timeline-close">Close</Button>
          <Button size="sm" onClick={() => add.mutate({ sku, ...newPeriod, end_date: newPeriod.end_date || undefined, unit_cogs: parseFloat(newPeriod.unit_cogs) })} disabled={add.isPending || !newPeriod.unit_cogs || Number(newPeriod.unit_cogs) < 0 || !newPeriod.start_date} className="bg-amber-400 text-black hover:bg-amber-300" data-testid="timeline-add-period">
            {add.isPending ? <Loader2 className="h-3.5 w-3.5 mr-1 animate-spin" /> : null} Add Period</Button>
        </div>
      </div>
    </div>
  );
}

function CogsCell({ product }) {
  const qc = useQueryClient();
  const [val, setVal] = useState(product.unit_cogs ?? "");
  const [dirty, setDirty] = useState(false);
  const save = useMutation({
    mutationFn: async () => (await api.post("/finance/cogs", { sku: product.sku || product.product_id, product_name: product.name, unit_cogs: val === "" ? null : parseFloat(val) })).data,
    onSuccess: () => { toast.success(`COGS saved for ${product.name} — historical orders backfilled`); setDirty(false); qc.invalidateQueries(); },
    onError: (e) => toast.error(e.response?.data?.detail || "Save failed"),
  });
  return (
    <div className="flex items-center gap-1">
      <span className="text-slate-500 text-xs">₹</span>
      <Input type="number" value={val} onChange={(e) => { setVal(e.target.value); setDirty(true); }}
        onKeyDown={(e) => { if (e.key === "Enter" && dirty) save.mutate(); }}
        placeholder="Set COGS" className="h-7 w-24 bg-[#0f1219] border-white/10 text-xs tabular-nums" data-testid={`product-cogs-input-${product.product_id}`} />
      {dirty && <Button size="sm" onClick={() => save.mutate()} disabled={save.isPending} className="h-7 px-2 bg-amber-400 text-black hover:bg-amber-300" data-testid={`product-cogs-inline-save-${product.product_id}`}>{save.isPending ? <Loader2 className="h-3 w-3 animate-spin" /> : "✓"}</Button>}
    </div>
  );
}

function Sum({ l, v, accent, testid }) {
  return (
    <Card data-testid={testid} className={`p-4 border-white/5 ${accent ? "bg-amber-400/[0.06]" : "bg-[#141821]"}`}>
      <p className="text-[11px] uppercase tracking-wide text-slate-500">{l}</p>
      <p className={`mt-1.5 text-xl font-semibold tabular-nums ${accent ? "text-amber-300" : "text-slate-100"}`}>{v}</p>
    </Card>
  );
}

export default function Products() {
  const qc = useQueryClient();
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState("units");
  const [editing, setEditing] = useState(null);
  const [timeline, setTimeline] = useState(null);

  const [name, setName] = useState("");
  const [cogs, setCogs] = useState("");
  const [effDate, setEffDate] = useState("");
  const [mapping, setMapping] = useState(null);
  const [mergeInto, setMergeInto] = useState("");

  const { data, isLoading } = useQuery({ queryKey: ["products", search, sort], queryFn: async () => (await api.get("/finance/products", { params: { search: search || undefined, sort } })).data });
  const { data: dq } = useQuery({ queryKey: ["products-dq"], queryFn: async () => (await api.get("/finance/products/data-quality")).data });
  const { data: suggestions } = useQuery({ queryKey: ["products-suggested"], queryFn: async () => (await api.get("/finance/products/suggested-merges")).data });

  const applySuggested = useMutation({
    mutationFn: async ({ source, target }) => (await api.post(`/finance/products/${encodeURIComponent(target)}/map`, { source_key: source, action: "merge" })).data,
    onSuccess: () => { toast.success("Products merged"); qc.invalidateQueries(); },
    onError: (e) => toast.error(e.response?.data?.detail || "Merge failed"),
  });
  const dismissSuggested = useMutation({
    mutationFn: async (key) => (await api.post(`/finance/products/${encodeURIComponent(key)}/map`, { action: "resolve_conflict" })).data,
    onSuccess: () => { toast.success("Dismissed"); qc.invalidateQueries(); },
  });

  const save = useMutation({
    mutationFn: async () => (await api.post("/finance/cogs", { sku: editing.sku || editing.product_id, product_name: name, unit_cogs: cogs === "" ? null : parseFloat(cogs), effective_date: effDate || undefined })).data,
    onSuccess: () => { toast.success("COGS saved — flows into every dashboard immediately"); setEditing(null); qc.invalidateQueries(); },
    onError: (e) => toast.error(e.response?.data?.detail || "Save failed"),
  });
  const discover = useMutation({
    mutationFn: async () => (await api.post("/finance/products/discover")).data,
    onSuccess: (d) => { toast.success(`Discovered ${d.discovery.discovered} products (${d.discovery.created} new)`); qc.invalidateQueries(); },
    onError: (e) => toast.error(e.response?.data?.detail || "Discovery failed"),
  });
  const recalc = useMutation({
    mutationFn: async () => (await api.post("/finance/cogs/recalculate")).data,
    onSuccess: (d) => { toast.success(`Historical COGS recalculated — ${d.snapshots_created} line snapshots rebuilt`); qc.invalidateQueries(); },
    onError: (e) => toast.error(e.response?.data?.detail || "Recalc failed"),
  });
  const merge = useMutation({
    mutationFn: async () => (await api.post(`/finance/products/${encodeURIComponent(mergeInto)}/map`, { source_key: mapping.product_id, action: "merge" })).data,
    onSuccess: () => { toast.success("Products merged"); setMapping(null); setMergeInto(""); qc.invalidateQueries(); },
    onError: (e) => toast.error(e.response?.data?.detail || "Merge failed"),
  });

  const s = data?.summary || {};
  const openEdit = (p) => { setEditing(p); setName(p.name || ""); setCogs(p.unit_cogs ?? ""); setEffDate(""); };
  const SORTS = [["units", "Units"], ["total_cogs", "Total COGS"], ["unit_cogs", "Unit COGS"], ["name", "Name"]];
  const allProducts = data?.products || [];

  return (
    <div className="space-y-6" data-testid="products-page">
      <div className="flex items-center gap-3">
        <div className="h-9 w-9 rounded-lg bg-amber-400/15 text-amber-300 grid place-items-center"><Package className="h-5 w-5" /></div>
        <div><h2 className="text-xl font-semibold tracking-tight">Products & COGS</h2>
          <p className="text-sm text-slate-500">Auto-discovered from the full Shiprocket shipment population · manual SKU COGS only · flows into all profitability</p></div>
        <div className="ml-auto flex items-center gap-2">
          <Button size="sm" variant="outline" onClick={() => discover.mutate()} disabled={discover.isPending} className="border-white/10 text-slate-300 h-8" data-testid="products-discover-btn">{discover.isPending ? <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5 mr-1.5" />}Discover Products</Button>
          <Button size="sm" variant="outline" onClick={() => recalc.mutate()} disabled={recalc.isPending} className="border-white/10 text-slate-300 h-8" data-testid="products-recalc-btn">{recalc.isPending ? <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" /> : <History className="h-3.5 w-3.5 mr-1.5" />}Recalculate Historical COGS</Button>
        </div>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3" data-testid="products-summary">
        <Sum l="Total Products" v={s.total_products ?? "—"} testid="sum-total" />
        <Sum l="COGS Set" v={s.with_cogs ?? "—"} testid="sum-set" />
        <Sum l="COGS Missing" v={s.missing_cogs ?? "—"} accent={s.missing_cogs > 0} testid="sum-missing" />
        <Sum l="Total Units" v={s.total_units_sold ?? "—"} testid="sum-units" />
        <Sum l="Total COGS" v={inr(s.total_cogs) ?? "—"} accent testid="sum-cogs" />
        <Sum l="Mapping Conflicts" v={s.mapping_conflicts ?? 0} accent={s.mapping_conflicts > 0} testid="sum-conflicts" />
      </div>

      {s.missing_cogs > 0 && (
        <div className="flex items-start gap-2 rounded-lg border border-amber-500/25 bg-amber-500/[0.08] px-4 py-2.5 text-sm text-amber-200" data-testid="products-missing-banner">
          <TriangleAlert className="h-4 w-4 mt-0.5 shrink-0" /> COGS incomplete — {s.missing_cogs} product(s) / {s.units_missing_cogs} unit(s) have no manual cost. These are NOT ₹0; the shipments still count fully in sales/RTO/population — only the COGS component is flagged.
        </div>
      )}

      {/* Suggested merges — proposals only, never auto-merged */}
      {suggestions?.count > 0 && (
        <Card className="bg-blue-500/[0.06] border-blue-500/20 p-4" data-testid="products-suggested-merges">
          <div className="flex items-center gap-2 mb-2">
            <GitMerge className="h-4 w-4 text-blue-300" />
            <p className="text-sm font-medium text-slate-200">Suggested merges ({suggestions.count})</p>
            <span className="text-[11px] text-slate-500">Proposals only — review each. Nothing is auto-merged.</span>
          </div>
          <div className="space-y-2">
            {suggestions.suggestions.slice(0, 6).map((sg, i) => (
              <div key={i} className="flex items-center gap-2 text-xs bg-[#0f1219] rounded-lg px-3 py-2" data-testid={`suggested-merge-${i}`}>
                <span className="text-slate-300 truncate">Merge <b>{sg.source_name}</b> → <b>{sg.target_name}</b></span>
                <span className="text-slate-500 hidden sm:inline">· {sg.reason}</span>
                <div className="ml-auto flex gap-1.5 shrink-0">
                  <Button size="sm" className="h-6 px-2 bg-blue-500 text-white hover:bg-blue-400 text-[11px]" onClick={() => applySuggested.mutate({ source: sg.source, target: sg.target })} disabled={applySuggested.isPending} data-testid={`suggested-merge-apply-${i}`}>Merge</Button>
                  <Button size="sm" variant="outline" className="h-6 px-2 border-white/10 text-slate-400 text-[11px]" onClick={() => dismissSuggested.mutate(sg.source)} data-testid={`suggested-merge-dismiss-${i}`}>Keep separate</Button>
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}

      {/* COGS Data Quality */}
      {dq && (
        <Card className="bg-[#141821] border-white/5 p-5" data-testid="products-data-quality">
          <div className="flex items-center gap-2 mb-3">
            <p className="text-sm font-medium text-slate-200">COGS Data Quality</p>
            {dq.complete ? <Badge variant="outline" className="bg-emerald-500/15 text-emerald-300 border-emerald-500/25">Complete ✓</Badge>
              : <Badge variant="outline" className="bg-amber-500/15 text-amber-300 border-amber-500/25">Incomplete</Badge>}
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3 text-xs">
            <div><p className="text-slate-500">Total COGS</p><p className="text-slate-100 font-semibold tabular-nums mt-0.5">{inr(dq.total_cogs)}</p></div>
            <div><p className="text-slate-500">Lines w/ COGS</p><p className="text-slate-100 font-semibold tabular-nums mt-0.5">{dq.lines_with_cogs}</p></div>
            <div><p className="text-slate-500">Lines missing</p><p className="text-amber-300 font-semibold tabular-nums mt-0.5">{dq.lines_missing_cogs}</p></div>
            <div><p className="text-slate-500">Orders affected</p><p className="text-amber-300 font-semibold tabular-nums mt-0.5">{dq.orders_affected}</p></div>
            <div><p className="text-slate-500">Units affected</p><p className="text-amber-300 font-semibold tabular-nums mt-0.5">{dq.units_affected}</p></div>
            <div><p className="text-slate-500">Sales affected</p><p className="text-amber-300 font-semibold tabular-nums mt-0.5">{inr(dq.sales_affected)}</p></div>
          </div>
          {dq.missing_by_product?.length > 0 && (
            <p className="text-[11px] text-slate-500 mt-3">Missing COGS: {dq.missing_by_product.map((m) => `${m.name || m.sku} (${m.units_missing_cogs}u)`).join(" · ")}</p>
          )}
        </Card>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <div className="relative"><Search className="h-4 w-4 absolute left-2.5 top-2.5 text-slate-500" />
          <Input placeholder="Search name / SKU / ID…" value={search} onChange={(e) => setSearch(e.target.value)} className="h-9 w-64 pl-8 bg-[#0f1219] border-white/10" data-testid="products-search" /></div>
        <span className="text-xs text-slate-500 ml-2">Sort:</span>
        {SORTS.map(([id, l]) => <Button key={id} size="sm" variant={sort === id ? "default" : "outline"} onClick={() => setSort(id)} className={sort === id ? "bg-slate-200 text-black h-8" : "border-white/10 text-slate-400 h-8"} data-testid={`products-sort-${id}`}>{l}</Button>)}
      </div>

      <Card className="bg-[#141821] border-white/5 overflow-hidden" data-testid="products-table">
        <div className="overflow-x-auto"><Table>
          <TableHeader><TableRow className="border-white/5 hover:bg-transparent">
            {["Product", "SKU", "Source", "Unit COGS", "Units", "Sales", "Total COGS", "Gross Profit", "Margin %", "COGS", "Mapping", "Synced", ""].map((h) => <TableHead key={h} className="text-slate-400 text-xs whitespace-nowrap">{h}</TableHead>)}
          </TableRow></TableHeader>
          <TableBody>
            {isLoading ? <TableRow><TableCell colSpan={13} className="h-24 text-center text-slate-500"><Loader2 className="h-5 w-5 animate-spin inline" /></TableCell></TableRow>
              : allProducts.length === 0 ? <TableRow><TableCell colSpan={13} className="h-16 text-center text-slate-500">No products — run Discover Products or a full Sync</TableCell></TableRow>
                : allProducts.map((p) => (
                  <TableRow key={p.product_id} className="border-white/5 text-sm" data-testid={`product-row-${p.product_id}`}>
                    <TableCell className="text-slate-200 max-w-[220px]">{p.name}{p.name_variants && <span title={`Also seen as: ${p.name_variants.join(", ")}`} className="ml-1 text-[10px] text-amber-400/70">⚑</span>}</TableCell>
                    <TableCell className="text-slate-500 font-mono text-xs">{p.sku || <span className="text-amber-400/70">no-sku</span>}</TableCell>
                    <TableCell className="text-slate-500 text-xs">{p.source}</TableCell>
                    <TableCell className="tabular-nums"><CogsCell product={p} /></TableCell>
                    <TableCell className="tabular-nums">{p.units_sold}</TableCell>
                    <TableCell className="tabular-nums text-slate-300">{inr(p.revenue)}</TableCell>
                    <TableCell className="tabular-nums">{p.total_cogs == null ? NA : inr(p.total_cogs)}</TableCell>
                    <TableCell className="tabular-nums text-emerald-300">{p.revenue_after_cogs == null ? "—" : inr(p.revenue_after_cogs)}</TableCell>
                    <TableCell className="tabular-nums">{p.margin_pct == null ? "—" : `${p.margin_pct}%`}</TableCell>
                    <TableCell><CogsBadge status={p.cogs_status} /></TableCell>
                    <TableCell>{p.mapping_status === "ok" ? <span className="text-slate-600 text-xs">—</span> : <Badge variant="outline" className="bg-blue-500/15 text-blue-300 border-blue-500/25 text-[10px] cursor-pointer" onClick={() => { setMapping(p); setMergeInto(""); }} data-testid={`product-map-${p.product_id}`}>{p.mapping_status === "conflict" ? "Conflict" : "Variants"}</Badge>}</TableCell>
                    <TableCell className="text-slate-500 text-xs">{p.last_synced ? new Date(p.last_synced).toLocaleDateString() : "—"}</TableCell>
                    <TableCell>
                      <div className="flex gap-1">
                        <Button size="sm" variant="outline" className="h-7 border-white/10 text-slate-300" onClick={() => openEdit(p)} data-testid={`product-edit-${p.product_id}`}><Pencil className="h-3.5 w-3.5" /></Button>
                        <Button size="sm" variant="outline" className="h-7 border-white/10 text-slate-300" onClick={() => setTimeline(p)} data-testid={`product-timeline-${p.product_id}`}><History className="h-3.5 w-3.5" /></Button>
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
          </TableBody>
        </Table></div>
      </Card>

      {/* Edit COGS dialog */}
      <Dialog open={!!editing} onOpenChange={(o) => !o && setEditing(null)}>
        <DialogContent className="bg-[#141821] border-white/10 text-slate-100">
          <DialogHeader><DialogTitle>Set / Edit COGS</DialogTitle></DialogHeader>
          <div className="space-y-3">
            <div><p className="text-xs text-slate-500 mb-1">SKU (stable — never changes)</p><Input value={editing?.sku || editing?.product_id || ""} disabled className="bg-[#0f1219] border-white/10 text-slate-400 font-mono" data-testid="product-edit-sku" /></div>
            <div><p className="text-xs text-slate-500 mb-1">Product Name (display only — mapping stays on SKU)</p><Input value={name} onChange={(e) => setName(e.target.value)} className="bg-[#0f1219] border-white/10" data-testid="product-edit-name" /></div>
            <div><p className="text-xs text-slate-500 mb-1">Unit COGS (₹) — product cost only (no ads/shipping/fees)</p><Input type="number" value={cogs} onChange={(e) => setCogs(e.target.value)} placeholder="Not set" className="bg-[#0f1219] border-white/10" data-testid="product-edit-cogs" /></div>
            <div><p className="text-xs text-slate-500 mb-1">Effective from (optional) — earlier orders keep their prior cost</p><Input type="date" value={effDate} onChange={(e) => setEffDate(e.target.value)} className="bg-[#0f1219] border-white/10" data-testid="product-edit-effdate" /></div>
            {editing?.history_versions > 0 && <p className="text-[11px] text-slate-500">{editing.history_versions} historical COGS version(s) on record — past order snapshots stay stable.</p>}
            <Button size="sm" variant="outline" className="w-full border-white/10" onClick={() => { setTimeline(editing); setEditing(null); }} data-testid="product-edit-timeline">
              <History className="h-3.5 w-3.5 mr-1" /> View COGS Timeline</Button>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setEditing(null)} className="border-white/10">Cancel</Button>
            <Button onClick={() => save.mutate()} disabled={save.isPending} className="bg-amber-400 text-black hover:bg-amber-300" data-testid="product-edit-save">{save.isPending ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : null} Save COGS</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* COGS Timeline dialog */}
      <Dialog open={!!timeline} onOpenChange={(o) => !o && setTimeline(null)}>
        <DialogContent className="bg-[#141821] border-white/10 text-slate-100 max-w-2xl max-h-[80vh] overflow-y-auto">
          <DialogHeader><DialogTitle className="flex items-center gap-2"><History className="h-4 w-4" /> COGS Timeline — {timeline?.name}</DialogTitle></DialogHeader>
          <CogsTimeline sku={timeline?.sku || timeline?.product_id} onClose={() => setTimeline(null)} />
        </DialogContent>
      </Dialog>

      {/* Mapping / merge dialog */}
      <Dialog open={!!mapping} onOpenChange={(o) => !o && setMapping(null)}>
        <DialogContent className="bg-[#141821] border-white/10 text-slate-100">
          <DialogHeader><DialogTitle className="flex items-center gap-2"><GitMerge className="h-4 w-4" /> Map / Merge Product</DialogTitle></DialogHeader>
          <div className="space-y-3">
            <p className="text-xs text-slate-400">"{mapping?.name}" (SKU {mapping?.sku}) may be the same product under another SKU. Merge it into the canonical product — its order lines re-point to the target SKU. COGS is never changed automatically.</p>
            <div><p className="text-xs text-slate-500 mb-1">Merge into (target SKU)</p>
              <Select value={mergeInto} onValueChange={setMergeInto}>
                <SelectTrigger className="bg-[#0f1219] border-white/10" data-testid="product-merge-target"><SelectValue placeholder="Choose target product" /></SelectTrigger>
                <SelectContent>{allProducts.filter((x) => x.product_id !== mapping?.product_id).map((x) => <SelectItem key={x.product_id} value={x.product_id}>{x.name} · {x.sku}</SelectItem>)}</SelectContent>
              </Select>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => { setMapping(null); api.post(`/finance/products/${encodeURIComponent(mapping.product_id)}/map`, { action: "resolve_conflict" }).then(() => qc.invalidateQueries()); }} className="border-white/10" data-testid="product-map-keep">Keep separate</Button>
            <Button onClick={() => merge.mutate()} disabled={merge.isPending || !mergeInto} className="bg-blue-500 text-white hover:bg-blue-400" data-testid="product-merge-save">{merge.isPending ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : null} Merge</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
