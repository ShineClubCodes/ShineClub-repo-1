import { inr, Section, Tip } from "./ui";

export function buildSteps(r) {
  const c = r.costs, p = r.profit;
  const osr = c.other_shiprocket;
  return [
    { key: "realized", label: "Realized Sales", amount: r.revenue.realized_net_sales, kind: "start", trace: "realized_net_sales" },
    { key: "cogs", label: "Product cost (COGS)", amount: -c.cogs.amount, kind: "cost", trace: "cogs", warn: c.cogs.missing_orders ? `COGS Missing on ${c.cogs.missing_orders} orders` : null },
    { key: "gross", label: "Gross Profit", amount: p.gross_profit, kind: "sub" },
    { key: "fwd", label: "Shipping", amount: -c.forward_shipping, kind: "cost", trace: "forward_shipping" },
    { key: "rto", label: "RTO shipping", amount: -c.rto_shipping, kind: "cost", trace: "rto_shipping" },
    { key: "cod", label: "COD charges", amount: -c.cod_handling, kind: "cost", trace: "cod_handling" },
    { key: "fees", label: "Payment fees (Razorpay)", amount: -c.razorpay_fees.amount, kind: "cost", trace: "razorpay_fees" },
    { key: "osr", label: "Other Shiprocket charges", amount: osr.available ? -osr.amount : null, kind: "cost", trace: osr.available ? "other_shiprocket_charges" : null, unavailable: !osr.available, unavailableLabel: "Billing Data Unavailable" },
    { key: "contrib", label: "Contribution Profit (before Ads & Other Expenses)", amount: p.contribution_profit, kind: "sub" },
    { key: "meta", label: "Meta Ads", amount: c.meta_ads.amount === null ? null : -c.meta_ads.amount, kind: "cost", trace: "meta_ads", unavailable: c.meta_ads.amount === null, unavailableLabel: "Meta Data Unavailable", warn: c.meta_ads.status === "partial" ? `Partial — synced only through ${c.meta_ads.synced_through}` : null },
    { key: "ooe", label: "Other operating expenses", amount: -c.other_operating_expenses.amount, kind: "cost", trace: "other_operating_expenses" },
    { key: "net", label: "Net Profit", amount: p.net_profit, kind: "total" },
  ];
}

function Bar({ s, max, onTrace }) {
  const w = s.amount === null ? 0 : Math.max(2, (Math.abs(s.amount) / max) * 100);
  const color = s.kind === "cost" ? "bg-red-400/70" : s.kind === "total" ? (s.amount >= 0 ? "bg-emerald-400" : "bg-red-500") : s.kind === "sub" ? "bg-sky-400/70" : "bg-emerald-400/80";
  const Row = s.trace ? "button" : "div";
  return (
    <Row type={s.trace ? "button" : undefined} onClick={s.trace ? () => onTrace(s.trace) : undefined} data-testid={`wf-${s.key}`}
      className={`w-full grid grid-cols-[120px_1fr_96px] sm:grid-cols-[210px_1fr_130px] items-center gap-3 py-1.5 px-2 rounded-md text-left ${s.trace ? "hover:bg-white/[0.04] cursor-pointer" : ""} ${s.kind !== "cost" ? "font-medium" : ""}`}>
      <span className={`text-xs ${s.kind === "cost" ? "text-slate-400 pl-3" : "text-slate-100"}`}>{s.kind === "cost" ? "− " : ""}{s.label}{s.warn && <span className="block text-[10px] text-amber-300">{s.warn}</span>}</span>
      <span className="h-3 rounded-full bg-white/[0.03] overflow-hidden">{!s.unavailable && <span className={`block h-full rounded-full ${color} transition-[width] duration-700`} style={{ width: `${w}%` }} />}</span>
      <span className={`text-right text-xs tabular-nums ${s.unavailable ? "text-red-300 italic" : s.kind === "cost" ? "text-red-300" : "text-slate-100"}`}>{s.unavailable ? s.unavailableLabel : inr(s.amount)}</span>
    </Row>
  );
}

export function ProfitWaterfall({ r, onTrace }) {
  const steps = buildSteps(r);
  const max = Math.max(...steps.map((s) => Math.abs(s.amount || 0)), 1);
  return (
    <Section title="Why is my profit this number?" sub="Click any line to see the exact records behind it." testid="profit-waterfall"
      right={<Tip testid="tip-monthly" text="Monthly profit uses when revenue and costs were actually recognized/incurred. Advertising may generate orders that are delivered later. Those future sales are not moved backward into the advertising month." />}>
      <div className="space-y-0.5">{steps.map((s) => <Bar key={s.key} s={s} max={max} onTrace={onTrace} />)}</div>
    </Section>
  );
}
