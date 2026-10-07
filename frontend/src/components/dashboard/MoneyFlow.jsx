import { inr, Section } from "@/components/profit/ui";

const Box = ({ title, amount, sub, tone, testid }) => (
  <div className={`rounded-lg border px-3 py-2.5 text-center min-w-0 ${tone}`} data-testid={testid}>
    <p className="text-[10px] uppercase tracking-[0.12em] text-slate-500">{title}</p>
    <p className="text-base sm:text-lg font-semibold tabular-nums text-slate-100">{inr(amount)}</p>
    {sub && <p className="text-[11px] text-slate-500 leading-snug">{sub}</p>}
  </div>
);
const Down = () => <div className="text-center text-slate-600 text-sm leading-none py-1" aria-hidden>↓</div>;

export function MoneyFlow({ ck }) {
  const o = ck.orders, b = o.buckets, h = ck.headline;
  const lost = (b.rto.value || 0) + (b.cancelled.value || 0);
  return (
    <Section title="Money flow — from orders to money" testid="money-flow"
      sub="Orders placed in this period, what became of them, and where the earned money is now.">
      <div className="max-w-4xl mx-auto">
        <Box title="Net order value (orders placed)" amount={o.net_order_value} sub={`${o.orders} orders`} tone="border-slate-400/20" testid="flow-total" />
        <Down />
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
          <Box title="Delivered" amount={b.delivered.value} sub={`${b.delivered.orders} → realized revenue`} tone="border-emerald-400/40" testid="flow-delivered" />
          <Box title="In transit" amount={b.in_transit.value} sub={`${b.in_transit.orders} → potential future revenue`} tone="border-sky-400/40" testid="flow-transit" />
          <Box title="RTO + cancelled" amount={lost} sub={`${b.rto.orders + b.cancelled.orders} → revenue lost`} tone="border-red-400/40" testid="flow-lost" />
          <Box title="Not shipped yet" amount={b.unshipped.value} sub={`${b.unshipped.orders} → pending`} tone="border-slate-400/20" testid="flow-unshipped" />
        </div>
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-2"><Down /></div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 lg:max-w-[50%]">
          <Box title="Money received" amount={h.money_received.amount} sub="remitted / settled in this period" tone="border-teal-400/40" testid="flow-received" />
          <Box title="+ To be received" amount={h.to_be_received.total} sub="due from delivered orders" tone="border-amber-400/40" testid="flow-due" />
        </div>
        <div className="mt-4 grid sm:grid-cols-2 gap-2 text-xs" data-testid="flow-notes">
          <p className="rounded-md bg-[#0f1219] px-3 py-2 text-slate-300"><b>Realized revenue ≠ money received.</b> A delivered COD order is earned the day it is delivered, but the cash arrives later when Shiprocket remits it.</p>
          <p className="rounded-md bg-[#0f1219] px-3 py-2 text-slate-300"><b>Revenue in transit ≠ money to be received.</b> In-transit orders are not sales yet — they may still be delivered or come back as RTO.</p>
        </div>
      </div>
    </Section>
  );
}
