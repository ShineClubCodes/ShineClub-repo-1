import { useQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import api from "@/lib/api";
import { inr, Money, Section } from "./ui";

function Step({ l, b, total, tone, testid, indent }) {
  const w = total ? Math.max(2, (b.orders / total) * 100) : 0;
  return (
    <div className={`grid grid-cols-[110px_1fr_36px_76px] sm:grid-cols-[180px_1fr_70px_110px] items-center gap-3 py-1.5 ${indent ? "pl-4" : ""}`} data-testid={testid}>
      <span className="text-xs text-slate-300">{l}</span>
      <span className="h-3 rounded-full bg-white/[0.03] overflow-hidden"><span className={`block h-full rounded-full ${tone}`} style={{ width: `${w}%` }} /></span>
      <span className="text-xs text-right tabular-nums text-slate-200">{b.orders}</span>
      <span className="text-xs text-right tabular-nums text-slate-400">{inr(b.value)}</span>
    </div>
  );
}

export function Funnel({ o }) {
  const f = o.funnel, n = o.orders_generated;
  const pend = { orders: f.in_transit.orders + f.pending.orders, value: f.in_transit.value + f.pending.value };
  return (
    <div data-testid="order-funnel">
      <Step l="All orders" b={{ orders: n, value: o.gross_order_value }} total={n} tone="bg-slate-300/70" testid="funnel-all" />
      <Step l="Cancelled before dispatch" b={f.cancelled} total={n} tone="bg-slate-500" testid="funnel-cancelled" indent />
      <Step l="Shipped" b={o.shipped} total={n} tone="bg-sky-400/80" testid="funnel-shipped" indent />
      <Step l="Delivered" b={f.delivered} total={n} tone="bg-emerald-400" testid="funnel-delivered" indent />
      <Step l="RTO" b={f.rto} total={n} tone="bg-red-400/80" testid="funnel-rto" indent />
      <Step l="Pending / In-transit" b={pend} total={n} tone="bg-amber-400/80" testid="funnel-pending" indent />
      {(f.not_dispatched.orders > 0 || f.fulfilled_unreconciled.orders > 0) && <Step l="Not dispatched / unreconciled" b={{ orders: f.not_dispatched.orders + f.fulfilled_unreconciled.orders, value: f.not_dispatched.value + f.fulfilled_unreconciled.value }} total={n} tone="bg-fuchsia-400/70" testid="funnel-unreconciled" indent />}
      <p className={`text-[11px] mt-2 ${o.funnel_reconciles ? "text-emerald-300" : "text-red-300"}`} data-testid="funnel-reconciles">{o.funnel_reconciles ? "✓ Every order is in exactly one bucket (cancelled + shipped + pending + not dispatched = all orders)." : "✗ Funnel does not reconcile."}</p>
    </div>
  );
}

export function OutcomeView({ start, end, label, compact }) {
  const { data: o, isLoading } = useQuery({ queryKey: ["pe-outcome", start, end], queryFn: async () => (await api.get("/profit/outcome", { params: { start, end } })).data });
  if (isLoading || !o) return <div className="grid place-items-center h-24"><Loader2 className="h-5 w-5 animate-spin text-slate-400" /></div>;
  const ac = o.actual_costs;
  return (
    <Section title={compact ? "Order outcomes" : "Order / Marketing Outcome"} sub={`Order / Marketing Outcome Period · orders CREATED ${label} · this is NOT the accounting P&L`} testid="outcome-view">
      <Funnel o={o} />
      {!compact && (
        <div className="grid grid-cols-2 md:grid-cols-4 gap-2 mt-5" data-testid="outcome-metrics">
          {[["Orders generated", o.orders_generated], ["Gross order value", inr(o.gross_order_value)],
            ["Advertising spend", <Money key="ad" v={o.advertising_spend} label="Meta Data Unavailable" />],
            ["Resulting realized revenue", inr(o.resulting_realized_revenue)],
            ["Actual costs (COGS + shipping + fees)", inr(ac.total)], ["COGS", ac.cogs_missing_orders ? `${inr(ac.cogs)} · ${ac.cogs_missing_orders} missing` : inr(ac.cogs)],
            ["Shipping + RTO + COD", inr(ac.forward_shipping + ac.rto_shipping + ac.cod_fees)],
            [`Eventual contribution (${o.eventual_contribution.status})`, inr(o.eventual_contribution.amount)]].map(([l, v]) => (
            <div key={l} className="rounded-lg bg-[#0f1219] border border-white/5 p-3"><p className="text-[10px] uppercase tracking-wider text-slate-500">{l}</p><p className="text-base font-semibold tabular-nums text-slate-100 mt-1">{v}</p></div>))}
          <p className="col-span-full text-[11px] text-slate-500" data-testid="outcome-attribution">{o.advertising_attribution} {o.eventual_contribution.note}</p>
        </div>)}
    </Section>
  );
}
