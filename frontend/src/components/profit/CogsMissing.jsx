import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2, ChevronDown, PackageOpen } from "lucide-react";
import { toast } from "sonner";
import api from "@/lib/api";
import { inr, Section } from "@/components/profit/ui";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

export function CogsMissing({ cogs, start, end }) {
  const list = cogs.missing_list || [];
  const [open, setOpen] = useState(false);
  const [inputs, setInputs] = useState({});
  const qc = useQueryClient();
  const save = useMutation({
    mutationFn: async ({ sku, unit_cogs, product_name }) =>
      (await api.post("/finance/cogs", { sku, unit_cogs, product_name })).data,
    onSuccess: (r, v) => {
      toast.success(`COGS set for ${v.product_name || v.sku} — recalculating profit…`);
      setInputs((x) => ({ ...x, [v.sku]: "" }));
      ["pe-report", "profit-report", "cockpit", "pe-acceptance"].forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
    },
    onError: (e) => toast.error(e.response?.data?.detail || "Could not save"),
  });
  if (cogs.complete || !list.length) return null;
  // unique missing products with total units (not a cost estimate — just what needs pricing)
  const bySku = {};
  for (const o of list) for (const it of o.items || []) {
    if (!it.sku) continue;
    bySku[it.sku] = bySku[it.sku] || { sku: it.sku, name: it.name, units: 0 };
    bySku[it.sku].units += it.units || 0;
  }
  const skus = Object.values(bySku).sort((a, b) => b.units - a.units);
  return (
    <Section title="Product cost missing — profit is understated for these sales" testid="cogs-missing"
      sub={`${cogs.missing_orders} delivered orders (₹${Math.round(cogs.missing_revenue).toLocaleString("en-IN")} of realized sales) have products with no cost set. COGS is NOT guessed — set the real cost per unit below.`}>
      <div className="space-y-1.5" data-testid="cogs-missing-skus">
        {skus.map((x) => (
          <div key={x.sku} className="flex flex-wrap items-center gap-2 rounded-lg border border-white/5 bg-[#0f1219] px-3 py-2" data-testid={`cogs-missing-${x.sku}`}>
            <PackageOpen className="h-3.5 w-3.5 text-amber-300 shrink-0" />
            <div className="min-w-0 flex-1">
              <p className="text-sm text-slate-200 truncate">{x.name || x.sku}</p>
              <p className="text-[11px] text-slate-500">{x.units} units sold</p>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="text-xs text-slate-500">₹ / unit</span>
              <Input type="number" min="0" step="0.01" value={inputs[x.sku] ?? ""} onChange={(e) => setInputs({ ...inputs, [x.sku]: e.target.value })}
                placeholder="cost" className="h-7 w-24 bg-[#0f1219] border-white/10 text-xs tabular-nums" data-testid={`cogs-input-${x.sku}`} />
              <Button size="sm" className="h-7 px-2.5 bg-amber-400 text-black hover:bg-amber-300" disabled={inputs[x.sku] === "" || inputs[x.sku] == null || save.isPending}
                onClick={() => save.mutate({ sku: x.sku, unit_cogs: parseFloat(inputs[x.sku]), product_name: x.name })} data-testid={`cogs-save-${x.sku}`}>
                {save.isPending ? <Loader2 className="h-3 w-3 animate-spin" /> : "Set"}</Button>
            </div>
          </div>))}
      </div>
      <button type="button" onClick={() => setOpen(!open)} className="flex items-center gap-1.5 text-xs text-slate-500 hover:text-slate-300 mt-3 transition-colors" data-testid="cogs-missing-toggle">
        <ChevronDown className={`h-3.5 w-3.5 transition-transform ${open ? "rotate-180" : ""}`} /> Affected orders ({list.length})
      </button>
      {open && <div className="mt-2 max-h-60 overflow-y-auto space-y-1" data-testid="cogs-missing-orders">
        {list.map((o) => (
          <div key={`${o.shipment_id}`} className="flex items-center justify-between gap-3 rounded-md border border-white/5 px-3 py-1.5 text-xs" data-testid={`cogs-order-${o.order_key}`}>
            <span className="text-slate-300 truncate">#{o.order_key} · delivered {o.delivery_date || "—"}{o.note ? ` · ${o.note}` : ""}</span>
            <span className="tabular-nums text-slate-200 shrink-0">{inr(o.realized_value)}</span>
          </div>))}
      </div>}
    </Section>
  );
}
