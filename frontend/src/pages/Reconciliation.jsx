import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import api from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { toast } from "sonner";
import { Loader2, GitCompareArrows, Info } from "lucide-react";

const inr = (n) => (n === null || n === undefined) ? "—" : new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n || 0);

function period(preset) {
  const t = new Date(); const iso = (d) => d.toISOString().slice(0, 10);
  if (preset === "month") return [iso(new Date(t.getFullYear(), t.getMonth(), 1)), iso(t)];
  if (preset === "last_month") return [iso(new Date(t.getFullYear(), t.getMonth() - 1, 1)), iso(new Date(t.getFullYear(), t.getMonth(), 0))];
  if (preset === "last3") { const s = new Date(t); s.setMonth(t.getMonth() - 3); return [iso(s), iso(t)]; }
  if (preset === "year") return [iso(new Date(t.getFullYear(), 0, 1)), iso(t)];
  return ["2024-01-01", "2026-12-31"];
}
const PRESETS = [["month", "This Month"], ["last_month", "Last Month"], ["last3", "Last 3M"], ["year", "This Year"], ["all", "All"]];

function Metric({ l, v, sub, accent, testid }) {
  return (
    <Card data-testid={testid} className={`p-4 border-white/5 ${accent ? "bg-amber-400/[0.06]" : "bg-[#141821]"}`}>
      <p className="text-[11px] uppercase tracking-wide text-slate-500">{l}</p>
      <p className={`mt-1.5 text-xl font-semibold tabular-nums ${accent ? "text-amber-300" : "text-slate-100"}`}>{v}</p>
      {sub && <p className="text-[10px] text-slate-500 mt-0.5">{sub}</p>}
    </Card>
  );
}

export default function Reconciliation() {
  const qc = useQueryClient();
  const [preset, setPreset] = useState("all");
  const [statusFilter, setStatusFilter] = useState("");
  const [start, end] = period(preset);
  const { data: settings } = useQuery({ queryKey: ["recon-settings"], queryFn: async () => (await api.get("/recon/settings")).data });
  const { data: pop } = useQuery({ queryKey: ["recon-pop", start, end], queryFn: async () => (await api.get("/recon/population/summary", { params: { start, end } })).data });
  const [shipBucket, setShipBucket] = useState("");
  const { data: shipRows } = useQuery({ queryKey: ["recon-pop-ships", start, end, shipBucket], queryFn: async () => { const p = { start, end }; if (shipBucket === "delivered" || shipBucket === "rto") p.view = shipBucket; else p.bucket = shipBucket; return (await api.get("/recon/population/shipments", { params: p })).data; }, enabled: !!shipBucket });
  const { data, isLoading } = useQuery({ queryKey: ["recon-summary", start, end], queryFn: async () => (await api.get("/recon/summary", { params: { start, end } })).data });
  const { data: orders } = useQuery({ queryKey: ["recon-orders", start, end, statusFilter], queryFn: async () => (await api.get("/recon/orders", { params: { start, end, status: statusFilter || undefined } })).data, enabled: !!statusFilter });
  const setRule = useMutation({ mutationFn: async (rule) => (await api.post("/recon/settings", { realized_rule: rule })).data, onSuccess: () => { toast.success("Realized-sale rule updated"); qc.invalidateQueries({ queryKey: ["recon-settings"] }); qc.invalidateQueries({ queryKey: ["recon-summary"] }); qc.invalidateQueries({ queryKey: ["recon-orders"] }); qc.invalidateQueries({ queryKey: ["fin-report"] }); } });
  const enrich = useMutation({ mutationFn: async () => (await api.post("/recon/population/enrich?background=true")).data, onSuccess: () => toast.success("Value enrichment started — refresh in ~1 min") });

  const m = data?.metrics || {};
  const diff = data?.difference_explained || {};

  return (
    <div className="space-y-6" data-testid="reconciliation-page">
      <div className="flex items-center gap-3">
        <div className="h-9 w-9 rounded-lg bg-amber-400/15 text-amber-300 grid place-items-center"><GitCompareArrows className="h-5 w-5" /></div>
        <div><h2 className="text-xl font-semibold tracking-tight">Order Reconciliation</h2>
          <p className="text-sm text-slate-500">Shopify (commercial) ↔ Shiprocket (logistics), matched per order · Realized Net Sales drives profit</p></div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {PRESETS.map(([id, l]) => <Button key={id} size="sm" variant={preset === id ? "default" : "outline"} onClick={() => setPreset(id)} className={preset === id ? "bg-slate-200 text-black h-8" : "border-white/10 text-slate-400 h-8"} data-testid={`recon-period-${id}`}>{l}</Button>)}
      </div>

      {/* AUTHORITATIVE Shiprocket shipment population (the fix) */}
      {pop?.population && (
        <Card className="bg-[#141821] border-white/5 p-5" data-testid="recon-population">
          <p className="text-sm font-medium text-slate-200 mb-1">Shiprocket Shipment Population (authoritative)</p>
          <p className="text-[11px] text-slate-500 mb-3">Every Shiprocket shipment is counted — matched or not. Matching only enriches value; no shipment is dropped. RTO orders were shipped, so they stay in Shipped. Shipment-date basis.</p>
          <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-3" data-testid="recon-pop-grid">
            <Metric l="Total Shipments" v={pop.population.total_shipments} accent testid="pop-total" />
            <button onClick={() => setShipBucket("shipped")} className="text-left" data-testid="pop-shipped-btn"><Metric l="Shipped Orders" v={pop.population.shipped_orders} sub="click for list" testid="pop-shipped" /></button>
            <button onClick={() => setShipBucket("delivered")} className="text-left"><Metric l="Delivered" v={pop.population.delivered_orders} testid="pop-delivered" /></button>
            <button onClick={() => setShipBucket("rto")} className="text-left"><Metric l="RTO" v={pop.population.rto_orders} testid="pop-rto" /></button>
            <button onClick={() => setShipBucket("cancelled_before_dispatch")} className="text-left"><Metric l="Cancelled Before Dispatch" v={pop.population.cancelled_before_dispatch} testid="pop-cancelled" /></button>
            <button onClick={() => setShipBucket("pending_unshipped")} className="text-left"><Metric l="Unshipped / Pending" v={pop.population.unshipped_pending} testid="pop-pending" /></button>
            <Metric l="Unmatched Shipments" v={pop.population.unmatched_shipments} sub="kept in population" testid="pop-unmatched" />
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mt-3">
            <Metric l="Shipped Sales" v={inr(pop.sales.shipped_sales)} accent sub="primary metric" testid="pop-shipped-sales" />
            <Metric l="Delivered Sales" v={inr(pop.sales.delivered_sales)} testid="pop-delivered-sales" />
            <Metric l="RTO Sales" v={inr(pop.sales.rto_sales)} testid="pop-rto-sales" />
            <Metric l="Cancelled Sales" v={inr(pop.sales.cancelled_sales)} testid="pop-cancelled-sales" />
          </div>
          <div className="mt-3 rounded bg-amber-400/[0.06] border border-amber-400/15 px-3 py-3" data-testid="pop-data-quality">
            <div className="flex items-center gap-2 mb-2">
              <p className="text-xs font-medium text-amber-200">Financial Value Reconciliation (both Shopify + Shiprocket)</p>
              <Button size="sm" variant="outline" onClick={() => enrich.mutate()} disabled={enrich.isPending} className="h-7 ml-auto border-amber-400/30 text-amber-200" data-testid="pop-enrich-btn">Re-run enrichment</Button>
            </div>
            {pop.value_reconciliation && (
              <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2 text-center">
                {[["Shopify+SR reconciled", pop.value_reconciliation.shopify_shiprocket_reconciled], ["Shopify only", pop.value_reconciliation.shopify_only], ["Shiprocket only", pop.value_reconciliation.shiprocket_only], ["Conflict", pop.value_reconciliation.shopify_shiprocket_conflict], ["Duplicate suppressed", pop.value_reconciliation.duplicate_suppressed], ["Neither (unavailable)", pop.value_reconciliation.neither_source_available], ["Shipped w/ value", `${pop.value_reconciliation.shipped_with_financial_value}/${pop.value_reconciliation.total_shipped_shipments}`]].map(([l, v]) => (
                  <div key={l} className="rounded bg-black/20 px-2 py-1.5"><p className="text-[9px] uppercase tracking-wide text-slate-400">{l}</p><p className="text-sm tabular-nums text-slate-100">{v}</p></div>
                ))}
              </div>
            )}
            <p className="text-[11px] text-amber-200/80 mt-2">{pop.data_quality.shipped_financial_value_unavailable === 0 ? "✓ All shipped orders have a reconciled financial value." : `${pop.data_quality.shipped_financial_value_unavailable} shipped orders still lack value after both sources — see list.`} Value used: Shopify net (precedence) ₹{Number(pop.value_reconciliation?.value_reconciled_both||0).toLocaleString("en-IN")} reconciled + ₹{Number(pop.value_reconciliation?.value_from_shiprocket||0).toLocaleString("en-IN")} Shiprocket-only.</p>
          </div>
          <p className="text-[11px] text-slate-500 mt-2">{pop.reconciliation_identity?.formula} · {pop.reconciliation_identity?.reconciles ? "✓ reconciles" : "⚠ does not reconcile"}</p>

          {shipBucket && (
            <div className="mt-4 rounded-lg border border-white/5 overflow-hidden" data-testid="recon-ship-table">
              <div className="p-3 border-b border-white/5 flex items-center gap-2 text-sm text-slate-200">Shipments · <b className="text-amber-300">{shipBucket}</b> · {shipRows?.count ?? 0}
                <Button size="sm" variant="outline" onClick={() => setShipBucket("")} className="h-7 border-white/10 text-slate-400 ml-auto">Clear</Button></div>
              <div className="overflow-x-auto max-h-[440px]"><Table>
                <TableHeader className="sticky top-0 bg-[#141821]"><TableRow className="border-white/5 hover:bg-transparent">{["Shipment ID", "SR Order ID", "Channel Order ID", "AWB", "Status", "Shipment Date", "Value Used", "Shopify ₹", "Shiprocket ₹", "Source"].map((h) => <TableHead key={h} className="text-slate-400 text-xs whitespace-nowrap">{h}</TableHead>)}</TableRow></TableHeader>
                <TableBody>
                  {(shipRows?.rows || []).map((x, i) => (
                    <TableRow key={i} className="border-white/5 text-xs">
                      <TableCell className="text-slate-200">{x.shipment_id}</TableCell>
                      <TableCell className="text-slate-400">{x.sr_order_id}</TableCell>
                      <TableCell className="text-slate-400">{x.channel_order_id || "—"}</TableCell>
                      <TableCell className="text-slate-400">{x.awb || "—"}</TableCell>
                      <TableCell className="text-slate-300">{x.shipment_status}</TableCell>
                      <TableCell className="text-slate-500">{(x.shipment_date || "").slice(0, 10)}</TableCell>
                      <TableCell className="tabular-nums">{x.sales_value == null ? <span className="text-amber-400 italic">unavailable</span> : inr(x.sales_value)}</TableCell>
                      <TableCell className="tabular-nums text-slate-400">{x.shopify_value == null ? "—" : inr(x.shopify_value)}</TableCell>
                      <TableCell className="tabular-nums text-slate-400">{x.shiprocket_value == null ? "—" : inr(x.shiprocket_value)}</TableCell>
                      <TableCell><Badge variant="outline" className="bg-slate-500/15 text-slate-300 border-slate-500/25 text-[10px]">{x.value_source}</Badge></TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table></div>
            </div>
          )}
        </Card>
      )}

      {/* Realized-sale rule — prominent + configurable */}
      <Card className="bg-[#141821] border-amber-400/20 p-4" data-testid="recon-rule-card">
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-sm font-medium text-amber-300">Realized-sale rule:</span>
          <select value={settings?.realized_rule || "delivered"} onChange={(e) => setRule.mutate(e.target.value)} className="h-8 rounded-md bg-[#0f1219] border border-white/10 text-slate-200 text-xs px-2" data-testid="recon-rule-select">
            {(settings?.available_rules || []).map((r) => <option key={r.id} value={r.id}>{r.id}</option>)}
          </select>
          <span className="text-xs text-slate-400 flex-1 min-w-[240px]">{settings?.rule_label}</span>
        </div>
      </Card>

      {isLoading ? <div className="grid place-items-center h-40 text-slate-400"><Loader2 className="h-6 w-6 animate-spin" /></div>
        : !data?.available ? (
          <Card className="bg-red-500/[0.08] border-red-500/25 p-5 text-red-200 text-sm" data-testid="recon-unavailable">{data?.reason || "Reconciliation unavailable — connect Shopify."}</Card>
        ) : (
          <>
            {/* Three revenue metrics */}
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3" data-testid="recon-metrics">
              <Metric l="Shopify Net Sales" v={inr(m.shopify_net_sales)} sub="Aggregate — all Shopify orders" testid="recon-shopify-net" />
              <Metric l="Shipped Sales (Shopify-matched)" v={inr(m.shipped_sales)} sub="matched orders shipped by SR" testid="recon-shipped" />
              <Metric l="Realized Net Sales" v={inr(m.realized_net_sales)} accent sub={`Rule: ${data.rule} · drives profit`} testid="recon-realized" />
            </div>

            {/* Funnel */}
            <Card className="bg-[#141821] border-white/5 p-5" data-testid="recon-funnel">
              <p className="text-sm font-medium text-slate-200 mb-3">Reconciliation Funnel</p>
              <div className="space-y-1.5">
                {(data.funnel || []).map((f, i) => (
                  <button key={i} onClick={() => setStatusFilter(({ "Delivered": "delivered", "RTO": "rto", "Cancelled": "cancelled", "Refunded": "refunded", "Shipped": "in_transit" })[f.stage] || "")} className="w-full flex items-center justify-between px-3 py-2 rounded bg-white/[0.02] hover:bg-white/[0.05] transition-colors" data-testid={`recon-stage-${f.stage.replace(/\s+/g, '-').toLowerCase()}`}>
                    <span className="text-sm text-slate-300">{f.stage}</span>
                    <span className="flex items-center gap-3">
                      <Badge variant="outline" className="bg-slate-500/15 text-slate-300 border-slate-500/25 text-[10px]">{f.orders} orders</Badge>
                      <span className="text-sm tabular-nums text-slate-100 w-28 text-right">{f.amount === null ? "—" : inr(f.amount)}</span>
                    </span>
                  </button>
                ))}
              </div>
            </Card>

            {/* Difference explained */}
            <Card className="bg-[#141821] border-white/5 p-5" data-testid="recon-diff">
              <p className="text-sm font-medium text-slate-200 mb-1">Shopify Net Sales − Realized Net Sales = {inr(diff.shopify_minus_realized)}</p>
              <p className="text-[11px] text-slate-500 mb-3">{diff.note}</p>
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3">
                {Object.entries(diff.components || {}).map(([k, v]) => (
                  <div key={k} className="rounded bg-white/[0.02] px-3 py-2"><p className="text-[10px] uppercase tracking-wide text-slate-500">{k.replace(/_/g, " ")}</p><p className="text-sm tabular-nums text-slate-200">{inr(v)}</p></div>
                ))}
              </div>
            </Card>

            {/* Order-level table (on funnel click) */}
            {statusFilter && (
              <Card className="bg-[#141821] border-white/5 overflow-hidden" data-testid="recon-orders-table">
                <div className="p-4 border-b border-white/5 flex items-center gap-2">
                  <span className="text-sm text-slate-200">Orders · <b className="text-amber-300">{statusFilter}</b> · {orders?.count ?? 0}</span>
                  <Button size="sm" variant="outline" onClick={() => setStatusFilter("")} className="h-7 border-white/10 text-slate-400 ml-auto">Clear</Button>
                </div>
                <div className="overflow-x-auto max-h-[520px]"><Table>
                  <TableHeader className="sticky top-0 bg-[#141821]"><TableRow className="border-white/5 hover:bg-transparent">{["Shopify #", "Date", "Net Sales", "Refunds", "Fin.", "SR Channel ID", "Shipment", "Fwd", "RTO", "COD Fee", "Status", "Realized"].map((h) => <TableHead key={h} className="text-slate-400 text-xs whitespace-nowrap">{h}</TableHead>)}</TableRow></TableHeader>
                  <TableBody>
                    {(orders?.rows || []).map((x, i) => (
                      <TableRow key={i} className="border-white/5 text-xs">
                        <TableCell className="text-slate-200">{x.name || x.order_number}</TableCell>
                        <TableCell className="text-slate-500">{x.shopify_order_date}</TableCell>
                        <TableCell className="tabular-nums">{inr(x.net_sales)}</TableCell>
                        <TableCell className="tabular-nums text-red-300">{x.refunds ? inr(x.refunds) : "—"}</TableCell>
                        <TableCell className="text-slate-400">{x.financial_status || "—"}</TableCell>
                        <TableCell className="text-slate-400">{x.shiprocket_channel_order_id || "—"}</TableCell>
                        <TableCell className="text-slate-400">{x.shipment_status || "—"}</TableCell>
                        <TableCell className="tabular-nums">{x.forward_freight == null ? "—" : inr(x.forward_freight)}</TableCell>
                        <TableCell className="tabular-nums">{x.rto_freight ? inr(x.rto_freight) : "—"}</TableCell>
                        <TableCell className="tabular-nums">{x.cod_handling_fee == null ? "—" : inr(x.cod_handling_fee)}</TableCell>
                        <TableCell><Badge variant="outline" className="bg-slate-500/15 text-slate-300 border-slate-500/25 text-[10px]">{x.reconciliation_status}</Badge></TableCell>
                        <TableCell>{x.is_realized ? <span className="text-emerald-400">YES</span> : <span className="text-slate-500">no</span>}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table></div>
              </Card>
            )}
            <p className="text-[11px] text-slate-500 flex items-start gap-1.5"><Info className="h-3.5 w-3.5 mt-0.5 shrink-0" /> Realized Net Sales (rule: <b className="text-slate-300 mx-1">{data.rule}</b>) is the revenue basis in Financials. Costs (forward/RTO freight, COD handling fee, COGS, Meta) come from their authoritative sources. Click any funnel stage for the order list.</p>
          </>
        )}
    </div>
  );
}
