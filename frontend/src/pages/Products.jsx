import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import api from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from "@/components/ui/dialog";
import { toast } from "sonner";
import { Loader2, Pencil, Package, Search, TriangleAlert } from "lucide-react";

const inr = (n) => (n === null || n === undefined) ? null : new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n || 0);
const NA = <span className="text-slate-600 italic">Not configured</span>;

function CogsCell({ product }) {
  const qc = useQueryClient();
  const [val, setVal] = useState(product.unit_cogs ?? "");
  const [dirty, setDirty] = useState(false);
  const save = useMutation({
    mutationFn: async () => (await api.post("/finance/cogs", { sku: product.product_id, product_name: product.name, unit_cogs: val === "" ? null : parseFloat(val) })).data,
    onSuccess: () => { toast.success(`Unit COGS saved for ${product.name}`); setDirty(false); qc.invalidateQueries({ queryKey: ["products"] }); qc.invalidateQueries({ queryKey: ["fin-report"] }); qc.invalidateQueries({ queryKey: ["fin-cogs"] }); },
    onError: (e) => toast.error(e.response?.data?.detail || "Save failed"),
  });
  return (
    <div className="flex items-center gap-1">
      <span className="text-slate-500 text-xs">₹</span>
      <Input type="number" value={val} onChange={(e) => { setVal(e.target.value); setDirty(true); }}
        onKeyDown={(e) => { if (e.key === "Enter" && dirty) save.mutate(); }}
        placeholder="Enter cost" className="h-7 w-24 bg-[#0f1219] border-white/10 text-xs tabular-nums" data-testid={`product-cogs-input-${product.product_id}`} />
      {dirty && <Button size="sm" onClick={() => save.mutate()} disabled={save.isPending} className="h-7 px-2 bg-amber-400 text-black hover:bg-amber-300" data-testid={`product-cogs-inline-save-${product.product_id}`}>{save.isPending ? <Loader2 className="h-3 w-3 animate-spin" /> : "✓"}</Button>}
    </div>
  );
}

function Sum({ l, v, accent }) {
  return (
    <Card className={`p-4 border-white/5 ${accent ? "bg-amber-400/[0.06]" : "bg-[#141821]"}`}>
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
  const [name, setName] = useState("");
  const [cogs, setCogs] = useState("");

  const { data, isLoading } = useQuery({ queryKey: ["products", search, sort], queryFn: async () => (await api.get("/finance/products", { params: { search: search || undefined, sort } })).data });
  const save = useMutation({
    mutationFn: async () => (await api.post("/finance/cogs", { sku: editing.product_id, product_name: name, unit_cogs: cogs === "" ? null : parseFloat(cogs) })).data,
    onSuccess: () => { toast.success("Product saved — Financials will use it immediately"); setEditing(null); qc.invalidateQueries({ queryKey: ["products"] }); qc.invalidateQueries({ queryKey: ["fin-report"] }); qc.invalidateQueries({ queryKey: ["fin-cogs"] }); },
    onError: (e) => toast.error(e.response?.data?.detail || "Save failed"),
  });

  const s = data?.summary || {};
  const openEdit = (p) => { setEditing(p); setName(p.name || ""); setCogs(p.unit_cogs ?? ""); };
  const SORTS = [["units", "Units Sold"], ["total_cogs", "Total COGS"], ["unit_cogs", "Unit COGS"], ["name", "Name"]];

  return (
    <div className="space-y-6" data-testid="products-page">
      <div className="flex items-center gap-3">
        <div className="h-9 w-9 rounded-lg bg-amber-400/15 text-amber-300 grid place-items-center"><Package className="h-5 w-5" /></div>
        <div><h2 className="text-xl font-semibold tracking-tight">Products & COGS</h2>
          <p className="text-sm text-slate-500">Discovered from real Shiprocket order items · edit name & unit cost · flows into Financials</p></div>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3" data-testid="products-summary">
        <Sum l="Total Products" v={s.total_products ?? "—"} />
        <Sum l="With COGS" v={s.with_cogs ?? "—"} />
        <Sum l="Missing COGS" v={s.missing_cogs ?? "—"} accent={s.missing_cogs > 0} />
        <Sum l="Total Units Sold" v={s.total_units_sold ?? "—"} />
        <Sum l="Total COGS" v={inr(s.total_cogs) ?? "—"} accent />
      </div>

      {s.missing_cogs > 0 && (
        <div className="flex items-start gap-2 rounded-lg border border-amber-500/25 bg-amber-500/[0.08] px-4 py-2.5 text-sm text-amber-200" data-testid="products-missing-banner">
          <TriangleAlert className="h-4 w-4 mt-0.5 shrink-0" /> COGS incomplete — {s.missing_cogs} product(s) / {s.units_missing_cogs} unit(s) have no configured cost. These are NOT counted as ₹0; they're flagged in Financials.
        </div>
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
            {["Product", "SKU / ID", "Unit COGS", "Units Sold", "Revenue", "Total COGS", "Margin", "Margin %", "Status", "Last Updated", ""].map((h) => <TableHead key={h} className="text-slate-400 text-xs whitespace-nowrap">{h}</TableHead>)}
          </TableRow></TableHeader>
          <TableBody>
            {isLoading ? <TableRow><TableCell colSpan={11} className="h-24 text-center text-slate-500"><Loader2 className="h-5 w-5 animate-spin inline" /></TableCell></TableRow>
              : (data?.products || []).length === 0 ? <TableRow><TableCell colSpan={11} className="h-16 text-center text-slate-500">No products</TableCell></TableRow>
                : data.products.map((p) => (
                  <TableRow key={p.product_id} className="border-white/5 text-sm" data-testid={`product-row-${p.product_id}`}>
                    <TableCell className="text-slate-200 max-w-[240px]">{p.name}{p.name_variants && <span title={`Name variants: ${p.name_variants.join(", ")}`} className="ml-1 text-[10px] text-amber-400/70">⚑</span>}</TableCell>
                    <TableCell className="text-slate-500 font-mono text-xs">{p.sku || <span className="text-amber-400/70">no-sku</span>}</TableCell>
                    <TableCell className="tabular-nums"><CogsCell product={p} /></TableCell>
                    <TableCell className="tabular-nums">{p.units_sold}</TableCell>
                    <TableCell className="tabular-nums text-slate-300">{inr(p.revenue)}</TableCell>
                    <TableCell className="tabular-nums">{p.total_cogs == null ? NA : inr(p.total_cogs)}</TableCell>
                    <TableCell className="tabular-nums text-emerald-300">{p.revenue_after_cogs == null ? "—" : inr(p.revenue_after_cogs)}</TableCell>
                    <TableCell className="tabular-nums">{p.margin_pct == null ? "—" : `${p.margin_pct}%`}</TableCell>
                    <TableCell><Badge variant="outline" className={p.status === "configured" ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/25 text-[10px]" : "bg-amber-500/15 text-amber-300 border-amber-500/25 text-[10px]"}>{p.status === "configured" ? "configured" : "not configured"}</Badge></TableCell>
                    <TableCell className="text-slate-500 text-xs">{p.last_updated ? new Date(p.last_updated).toLocaleDateString() : "—"}</TableCell>
                    <TableCell><Button size="sm" variant="outline" className="h-7 border-white/10 text-slate-300" onClick={() => openEdit(p)} data-testid={`product-edit-${p.product_id}`}><Pencil className="h-3.5 w-3.5" /></Button></TableCell>
                  </TableRow>
                ))}
          </TableBody>
        </Table></div>
      </Card>

      <Dialog open={!!editing} onOpenChange={(o) => !o && setEditing(null)}>
        <DialogContent className="bg-[#141821] border-white/10 text-slate-100">
          <DialogHeader><DialogTitle>Edit Product</DialogTitle></DialogHeader>
          <div className="space-y-3">
            <div><p className="text-xs text-slate-500 mb-1">SKU / Identifier (stable — never changes)</p><Input value={editing?.product_id || ""} disabled className="bg-[#0f1219] border-white/10 text-slate-400 font-mono" data-testid="product-edit-sku" /></div>
            <div><p className="text-xs text-slate-500 mb-1">Product Name (display only — mapping stays on SKU)</p><Input value={name} onChange={(e) => setName(e.target.value)} className="bg-[#0f1219] border-white/10" data-testid="product-edit-name" /></div>
            <div><p className="text-xs text-slate-500 mb-1">Unit COGS (₹) — product cost only (no ads/shipping/fees)</p><Input type="number" value={cogs} onChange={(e) => setCogs(e.target.value)} placeholder="Not configured" className="bg-[#0f1219] border-white/10" data-testid="product-edit-cogs" /></div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setEditing(null)} className="border-white/10">Cancel</Button>
            <Button onClick={() => save.mutate()} disabled={save.isPending} className="bg-amber-400 text-black hover:bg-amber-300" data-testid="product-edit-save">{save.isPending ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : null} Save</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
