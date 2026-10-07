import { inr, Section } from "@/components/profit/ui";

const STATUS = [
  ["delivered", "Delivered", "realized revenue", "text-emerald-300"],
  ["in_transit", "In transit", "potential revenue", "text-sky-600"],
  ["rto", "RTO", "revenue lost", "text-red-300"],
  ["cancelled", "Cancelled before dispatch", "revenue lost", "text-red-300"],
  ["unshipped", "Unshipped / pending", "not shipped yet", "text-slate-300"],
];

const Tile = ({ l, n, v, what, tone, testid }) => (
  <div className="rounded-lg border border-white/5 bg-[#0f1219] p-3 min-w-0" data-testid={testid}>
    <p className="text-[11px] uppercase tracking-wide text-slate-500 truncate">{l}</p>
    <p className={`text-xl font-semibold tabular-nums ${tone}`}>{n.toLocaleString("en-IN")} <span className="text-xs font-normal text-slate-500">orders</span></p>
    <p className="text-xs text-slate-400 tabular-nums">{inr(v)} <span className="text-slate-600">{what}</span></p>
  </div>
);

export function OrderLifecycle({ ck }) {
  const o = ck.orders, b = o.buckets, sp = ck.shipment_population;
  const pct = (n) => (o.orders ? `${((n / o.orders) * 100).toFixed(1)}%` : "—");
  return (
    <Section title="Order lifecycle" sub="Orders placed in this period — every order sits in exactly ONE outcome" testid="order-lifecycle">
      <div className="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-7 gap-2">
        <Tile l="Total orders" n={o.orders} v={o.net_order_value} what="order value" tone="text-slate-100" testid="status-total" />
        <Tile l="Shipped" n={o.shipped.orders} v={o.shipped.value} what="shipped value" tone="text-slate-100" testid="status-shipped" />
        {STATUS.map(([k, l, what, tone]) => <Tile key={k} l={l} n={b[k].orders} v={b[k].value} what={what} tone={tone} testid={`status-${k}`} />)}
      </div>
      <div className="mt-4 space-y-1.5 text-sm" data-testid="lifecycle-funnel">
        <FunnelBar l="All orders" n={o.orders} max={o.orders} c="bg-slate-400" testid="funnel-all" />
        <FunnelBar l="Cancelled before dispatch" n={b.cancelled.orders} max={o.orders} c="bg-red-400/70" testid="funnel-cancelled" />
        <FunnelBar l="Unshipped / pending" n={b.unshipped.orders} max={o.orders} c="bg-slate-500" testid="funnel-unshipped" />
        <FunnelBar l="Shipped" n={o.shipped.orders} max={o.orders} c="bg-slate-300" testid="funnel-shipped" />
        <FunnelBar l="├ Delivered" n={b.delivered.orders} max={o.orders} c="bg-emerald-400" testid="funnel-delivered" />
        <FunnelBar l="├ In transit" n={b.in_transit.orders} max={o.orders} c="bg-sky-400" testid="funnel-transit" />
        <FunnelBar l="└ RTO" n={b.rto.orders} max={o.orders} c="bg-red-400" testid="funnel-rto" />
        {b.unreconciled.orders > 0 && <FunnelBar l="Unreconciled (no Shiprocket record)" n={b.unreconciled.orders} max={o.orders} c="bg-amber-400" testid="funnel-unreconciled" />}
      </div>
      <div className="mt-3 grid sm:grid-cols-2 gap-2 text-xs" data-testid="lifecycle-reconciliation">
        <p className={o.count_reconciles ? "text-emerald-300" : "text-red-300"} data-testid="recon-counts">
          {o.count_reconciles ? "✓" : "✗"} Delivered {b.delivered.orders} + In transit {b.in_transit.orders} + RTO {b.rto.orders} = Shipped {o.shipped.orders};
          Shipped + Cancelled {b.cancelled.orders} + Unshipped {b.unshipped.orders}{b.unreconciled.orders ? ` + Unreconciled ${b.unreconciled.orders}` : ""} = {o.orders} orders
          {!o.count_reconciles && ` · difference ${o.count_difference}`}
        </p>
        <p className={o.value_reconciles ? "text-emerald-300" : "text-red-300"} data-testid="recon-values">
          {o.value_reconciles ? "✓" : "✗"} Order values add up to {inr(o.net_order_value)} · Value Reconciliation Difference {inr(o.value_difference)}
          {sp.each_once ? ` · all ${sp.shipments_total} Shiprocket shipments accounted for` : " · some shipments not mapped to an order"}
        </p>
        <p className="text-slate-500 sm:col-span-2">Rates: delivered {pct(b.delivered.orders)} · in transit {pct(b.in_transit.orders)} · RTO {pct(b.rto.orders)} · cancelled {pct(b.cancelled.orders)} · unshipped {pct(b.unshipped.orders)}</p>
      </div>
    </Section>
  );
}

function FunnelBar({ l, n, max, c, testid }) {
  return (
    <div className="grid grid-cols-[150px_1fr_52px] sm:grid-cols-[230px_1fr_70px] items-center gap-2" data-testid={testid}>
      <span className="text-slate-300 truncate text-xs sm:text-sm">{l}</span>
      <div className="h-3 rounded-full bg-white/5 overflow-hidden"><div className={`h-full ${c} rounded-full transition-[width] duration-500`} style={{ width: `${max ? (n / max) * 100 : 0}%` }} /></div>
      <span className="text-right tabular-nums text-slate-300">{n.toLocaleString("en-IN")}</span>
    </div>
  );
}
