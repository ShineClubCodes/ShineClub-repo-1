import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import api from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { toast } from "sonner";
import { Loader2, ShieldCheck, ShieldAlert, RefreshCw, CalendarClock, ListTree } from "lucide-react";

const inr = (n) => (n === null || n === undefined) ? null : new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n || 0);
const UNAV = <span className="text-red-300 italic text-sm">DATA UNAVAILABLE</span>;
const pct = (v) => (v === null || v === undefined) ? "—" : `${v}%`;

function Tile({ l, v, sub, tone, testid }) {
  const c = tone === "profit" ? "text-amber-300" : tone === "info" ? "text-slate-400" : tone === "cost" ? "text-red-300" : "text-slate-100";
  return (
    <Card data-testid={testid} className="p-4 bg-[#141821] border-white/5">
      <p className="text-[11px] uppercase tracking-wide text-slate-500">{l}</p>
      <p className={`mt-1.5 text-lg font-semibold tabular-nums ${c}`}>{v ?? UNAV}</p>
      {sub && <p className="text-[10px] text-slate-500 mt-0.5">{sub}</p>}
    </Card>
  );
}

function IntegrityBanner({ integ }) {
  const ok = integ.fully_reconciled;
  return (
    <div data-testid="pe-integrity-banner" className={`flex items-start gap-2 rounded-lg border px-4 py-3 text-sm ${ok ? "border-emerald-500/25 bg-emerald-500/[0.08] text-emerald-200" : "border-red-500/25 bg-red-500/[0.08] text-red-200"}`}>
      {ok ? <ShieldCheck className="h-4 w-4 mt-0.5 shrink-0" /> : <ShieldAlert className="h-4 w-4 mt-0.5 shrink-0" />}
      <span>{ok ? <><b>Financial Integrity: RECONCILED</b> — all automated profit checks passed.</>
        : <><b>Financial Integrity Warning</b> — {integ.material_issues} material issue(s). The profit figure below is <b>not fully reconciled</b>; see the checks.</>}</span>
    </div>
  );
}

function Rows({ title, rows, testid }) {
  return (
    <Card className="bg-[#141821] border-white/5 p-5" data-testid={testid}>
      <p className="text-sm font-medium text-slate-200 mb-3">{title}</p>
      <div className="space-y-1">
        {rows.map((w, i) => {
          const strong = ["total", "subtotal", "start"].includes(w.type || w.kind);
          return (
            <div key={i} className={`flex justify-between items-center px-3 py-1.5 rounded ${(w.type || w.kind) === "total" ? "bg-amber-400/10" : (w.type || w.kind) === "subtotal" ? "bg-blue-500/10" : (w.type || w.kind) === "start" ? "bg-emerald-500/10" : "bg-white/[0.02]"}`}>
              <span className={`text-xs ${strong ? "text-slate-100 font-medium" : "text-slate-400"}`}>{w.label}</span>
              <span className={`text-xs tabular-nums ${w.unavailable ? "text-red-300 italic" : w.amount < 0 ? "text-red-300" : strong ? "text-slate-100 font-semibold" : "text-slate-300"}`}>
                {w.unavailable ? "N/A" : w.amount < 0 ? `− ${inr(-w.amount)}` : inr(w.amount)}
              </span>
            </div>
          );
        })}
      </div>
    </Card>
  );
}

function Checks({ checks }) {
  const cls = { pass: "bg-emerald-500/15 text-emerald-300 border-emerald-500/25", warn: "bg-amber-500/15 text-amber-300 border-amber-500/25", fail: "bg-red-500/15 text-red-300 border-red-500/25" };
  return (
    <Card className="bg-[#141821] border-white/5 overflow-hidden" data-testid="pe-integrity-checks">
      <p className="text-sm font-medium text-slate-200 p-4 border-b border-white/5">Profit Integrity Checks</p>
      <div className="overflow-x-auto"><Table>
        <TableHeader><TableRow className="border-white/5 hover:bg-transparent">{["Check", "Result", "Material", "Detail"].map((h) => <TableHead key={h} className="text-slate-400 text-xs">{h}</TableHead>)}</TableRow></TableHeader>
        <TableBody>{checks.map((c) => (
          <TableRow key={c.id} className="border-white/5 text-xs" data-testid={`pe-check-${c.id}`}>
            <TableCell className="text-slate-200 whitespace-nowrap">{c.label}</TableCell>
            <TableCell><Badge variant="outline" className={`text-[10px] ${cls[c.status]}`}>{c.status.toUpperCase()}</Badge></TableCell>
            <TableCell className="text-slate-500">{c.material ? "yes" : "no"}</TableCell>
            <TableCell className="text-slate-400 max-w-[520px]">{c.detail}</TableCell>
          </TableRow>))}
        </TableBody>
      </Table></div>
    </Card>
  );
}

export function TraceDialog({ comp, period, onClose }) {
  const { data, isLoading } = useQuery({ queryKey: ["pe-trace", comp, period.start, period.end], enabled: !!comp,
    queryFn: async () => (await api.get("/profit/trace", { params: { component: comp, start: period.start, end: period.end } })).data });
  const cols = data?.rows?.[0] ? Object.keys(data.rows[0]).slice(0, 7) : [];
  return (
    <Dialog open={!!comp} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-4xl" data-testid="pe-trace-dialog">
        <DialogHeader><DialogTitle>Source records · {comp?.replace(/_/g, " ")}</DialogTitle>
          <DialogDescription>{data ? `${data.count} records · Σ ${inr(data.summary?.trace_sum)} · ${data.summary?.source || ""}` : "Loading…"}</DialogDescription></DialogHeader>
        {isLoading ? <Loader2 className="h-5 w-5 animate-spin mx-auto" /> : (
          <div className="overflow-auto max-h-[480px]"><Table>
            <TableHeader><TableRow>{cols.map((c) => <TableHead key={c} className="text-xs">{c}</TableHead>)}</TableRow></TableHeader>
            <TableBody>{(data?.rows || []).slice(0, 500).map((r, i) => (
              <TableRow key={i} className="text-xs">{cols.map((c) => <TableCell key={c} className="tabular-nums">{Array.isArray(r[c]) ? r[c].join(", ") : String(r[c] ?? "—")}</TableCell>)}</TableRow>))}
            </TableBody>
          </Table></div>)}
      </DialogContent>
    </Dialog>
  );
}

function Verification({ ver, onTrace }) {
  return (
    <Card className="bg-[#141821] border-white/5 overflow-hidden" data-testid="pe-verification">
      <div className="p-4 border-b border-white/5 flex flex-wrap items-center gap-2">
        <span className="text-sm font-medium text-slate-200">Traceability — every component back to source records</span>
        <Badge variant="outline" className={ver.ok && ver.all_traced ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/25 text-[10px]" : "bg-red-500/15 text-red-300 border-red-500/25 text-[10px]"} data-testid="pe-identity-badge">
          {ver.identity}: {ver.ok ? "✓" : "✗"} {inr(ver.realized_minus_costs)}
        </Badge>
      </div>
      <div className="overflow-x-auto"><Table>
        <TableHeader><TableRow className="border-white/5 hover:bg-transparent">{["Component", "Amount", "Σ source records", "Records", "Source", "Date basis", ""].map((h) => <TableHead key={h} className="text-slate-400 text-xs">{h}</TableHead>)}</TableRow></TableHeader>
        <TableBody>{Object.entries(ver.components).map(([k, c]) => (
          <TableRow key={k} className="border-white/5 text-xs" data-testid={`pe-comp-${k}`}>
            <TableCell className="text-slate-200 whitespace-nowrap">{k.replace(/_/g, " ")}</TableCell>
            <TableCell className="tabular-nums">{c.amount === null ? UNAV : inr(c.amount)}</TableCell>
            <TableCell className="tabular-nums">{inr(c.trace_sum)} {c.traced ? <span className="text-emerald-400">✓</span> : <span className="text-red-400">✗</span>}</TableCell>
            <TableCell className="tabular-nums text-slate-400">{c.records}</TableCell>
            <TableCell className="text-slate-500 max-w-[220px]">{c.source}</TableCell>
            <TableCell className="text-slate-500">{c.date_basis}</TableCell>
            <TableCell><Button size="sm" variant="outline" className="h-7 border-white/10 text-slate-300" onClick={() => onTrace(k)} data-testid={`pe-trace-${k}`}><ListTree className="h-3.5 w-3.5 mr-1" />Records</Button></TableCell>
          </TableRow>))}
        </TableBody>
      </Table></div>
    </Card>
  );
}

function LifecycleButton() {
  const qc = useQueryClient();
  const { data: prog } = useQuery({ queryKey: ["pe-lc"], queryFn: async () => (await api.get("/profit/lifecycle/progress")).data, refetchInterval: (q) => (q.state.data?.running ? 2000 : false) });
  const m = useMutation({ mutationFn: async () => (await api.post("/profit/lifecycle/enrich")).data,
    onSuccess: () => { toast.success("Fetching actual delivery / RTO dates from Shiprocket tracking…"); qc.invalidateQueries({ queryKey: ["pe-lc"] }); },
    onError: (e) => toast.error(e?.response?.data?.detail || "Could not start") });
  return (
    <Button size="sm" variant="outline" className="h-8 border-white/10 text-slate-300" disabled={m.isPending || prog?.running} onClick={() => m.mutate()} data-testid="pe-lifecycle-btn">
      <CalendarClock className="h-3.5 w-3.5 mr-1" />{prog?.running ? `Lifecycle dates ${prog.done}/${prog.total}` : "Fetch delivery / RTO dates"}
    </Button>
  );
}

export const ProfitEngine = ({ start, end }) => {
  const [trace, setTrace] = useState(null);
  const [refresh, setRefresh] = useState(0);
  const { data: r, isLoading, isFetching } = useQuery({ queryKey: ["pe-report", start, end, refresh],
    queryFn: async () => (await api.get("/profit/report", { params: { start, end, refresh: refresh > 0 } })).data });
  if (isLoading || !r) return <div className="grid place-items-center h-40 text-slate-400"><Loader2 className="h-6 w-6 animate-spin" /></div>;
  const rv = r.revenue, c = r.costs, p = r.profit, ra = r.ratios;
  return (
    <div className="space-y-5" data-testid="profit-engine">
      <IntegrityBanner integ={r.integrity} />
      <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
        <span>Realized-revenue accrual P&L · {r.period.start} → {r.period.end} · revenue on <b className="text-slate-300">actual delivery date</b>, costs on incurrence date · GST: {r.gst_mode === "ignore" ? "not modelled" : "included"}</span>
        <Button size="sm" variant="outline" className="h-8 border-white/10 text-slate-300 ml-auto" onClick={() => setRefresh((x) => x + 1)} disabled={isFetching} data-testid="pe-refresh-btn"><RefreshCw className={`h-3.5 w-3.5 mr-1 ${isFetching ? "animate-spin" : ""}`} />Recalculate</Button>
        <LifecycleButton />
      </div>
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-3" data-testid="pe-profit-grid">
        <Tile l="Realized Net Sales" v={inr(rv.realized_net_sales)} sub={`${rv.delivered_orders} delivered orders`} testid="pe-realized" />
        <Tile l="Gross Profit" v={inr(p.gross_profit)} tone="profit" sub="Realized − COGS" testid="pe-gross-profit" />
        <Tile l="Contribution Profit" v={inr(p.contribution_profit)} tone="profit" testid="pe-contribution" />
        <Tile l="Operating / Net Profit" v={inr(p.net_profit)} tone="profit" sub={r.integrity.fully_reconciled ? "reconciled" : "NOT fully reconciled"} testid="pe-net-profit" />
        <Tile l="Net Margin" v={pct(ra.net_margin_pct)} tone="profit" testid="pe-net-margin" />
      </div>
      <p className="text-[11px] uppercase tracking-wide text-slate-500">Revenue (informational lines are never deducted from profit)</p>
      <div className="grid grid-cols-2 lg:grid-cols-4 xl:grid-cols-7 gap-3" data-testid="pe-revenue-grid">
        <Tile l="Gross Order Value" v={inr(rv.gross_order_value)} tone="info" sub={`${rv.cohort_orders} orders created`} testid="pe-gross-order-value" />
        <Tile l="Realized Net Sales" v={inr(rv.realized_net_sales)} testid="pe-realized-2" />
        <Tile l="RTO Revenue Lost" v={inr(rv.rto_revenue_lost)} tone="info" sub={`${rv.rto_orders} RTO · not an expense`} testid="pe-rto-lost" />
        <Tile l="Cancelled Order Value" v={inr(rv.cancelled_order_value)} tone="info" sub={`${rv.cancelled_orders} orders`} testid="pe-cancelled" />
        <Tile l="Pending / In-Transit" v={inr(rv.pending_in_transit_value)} tone="info" sub={`${rv.pending_orders} orders`} testid="pe-pending" />
        <Tile l="Refund / Return Adj." v={inr(rv.refund_adjustments)} tone="info" sub="already netted in realized" testid="pe-refunds" />
        <Tile l="Unreconciled (no Shiprocket record)" v={inr(rv.unreconciled_fulfilled_value)} tone="info" sub={`${rv.unreconciled_fulfilled_orders} Shopify-fulfilled · latest SR shipment ${rv.latest_shiprocket_shipment || "—"}`} testid="pe-unreconciled" />
      </div>
      <p className="text-[11px] uppercase tracking-wide text-slate-500">Costs (actual, counted once)</p>
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-3" data-testid="pe-cost-grid">
        <Tile l="COGS" v={inr(c.cogs.amount)} tone="cost" sub={c.cogs.complete ? "delivered units only" : `PARTIAL · ${c.cogs.missing_orders} orders missing COGS`} testid="pe-cogs" />
        <Tile l="Forward Shipping" v={inr(c.forward_shipping)} tone="cost" sub={`incl. excess-weight ${inr(c.excess_weight_in_forward)}`} testid="pe-forward" />
        <Tile l="RTO Shipping" v={inr(c.rto_shipping)} tone="cost" testid="pe-rto-ship" />
        <Tile l="COD Handling" v={inr(c.cod_handling)} tone="cost" testid="pe-cod" />
        <Tile l="Shiprocket VAS/NDR/other" v={c.other_shiprocket.available ? inr(c.other_shiprocket.amount) : null} tone="cost" sub={c.other_shiprocket.vas_ndr?.included ? `incl. VAS/NDR ${inr(c.other_shiprocket.vas_ndr.amount)} · Manual Entry · all-time` : c.other_shiprocket.vas_ndr?.amount ? "VAS/NDR is all-time only — see All-time range" : c.other_shiprocket.available ? "passbook" : "upload passbook to include"} testid="pe-other-sr" />
        <Tile l="Razorpay Fees" v={inr(c.razorpay_fees.amount)} tone="cost" sub={`${c.razorpay_fees.payments} payments · GST ${inr(c.razorpay_fees.gst_included)} included`} testid="pe-razorpay" />
        <Tile l="Meta Ads" v={inr(c.meta_ads.amount)} tone="cost" sub={c.meta_ads.coverage_gap ? `PARTIAL · synced only through ${c.meta_ads.synced_through}${c.meta_ads.needs_reauth ? " · reconnect Meta" : ""}` : `actual spend · funding ${inr(c.meta_ads.funding_excluded)} excluded`} testid="pe-meta" />
        <Tile l="Other Operating Exp." v={inr(c.other_operating_expenses.amount)} tone="cost" sub={`${c.other_operating_expenses.entries} entries`} testid="pe-ooe" />
        <Tile l="Non-recoverable Taxes" v={inr(c.non_recoverable_taxes.amount)} tone="cost" sub={c.non_recoverable_taxes.note} testid="pe-taxes" />
        <Tile l="Total Costs" v={inr(c.total_costs)} tone="cost" testid="pe-total-costs" />
      </div>
      <div className="grid grid-cols-3 lg:grid-cols-6 gap-3" data-testid="pe-ratio-grid">
        <Tile l="RTO Rate" v={pct(ra.rto_rate)} sub="of delivered + RTO" testid="pe-rto-rate" />
        <Tile l="RTO Revenue Lost %" v={pct(ra.rto_revenue_lost_pct)} testid="pe-rto-lost-pct" />
        <Tile l="COGS %" v={pct(ra.cogs_pct)} testid="pe-cogs-pct" />
        <Tile l="Shipping %" v={pct(ra.shipping_pct)} testid="pe-shipping-pct" />
        <Tile l="Ad Spend %" v={pct(ra.ad_spend_pct)} testid="pe-ad-pct" />
        <Tile l="Net Margin %" v={pct(ra.net_margin_pct)} testid="pe-margin-pct" />
      </div>
      <div className="grid lg:grid-cols-2 gap-4">
        <Rows title="Profit Waterfall" rows={r.waterfall} testid="pe-waterfall" />
        <Rows title={`Revenue Bridge ${r.bridge_reconciles ? "✓ reconciles" : "✗ does not reconcile"}`} rows={r.bridge} testid="pe-bridge" />
      </div>
      <Checks checks={r.integrity.checks} />
      <Verification ver={r.verification} onTrace={setTrace} />
      <TraceDialog comp={trace} period={r.period} onClose={() => setTrace(null)} />
    </div>
  );
};
