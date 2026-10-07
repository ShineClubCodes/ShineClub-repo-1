import { inr, Money, Tip } from "./ui";

function Card({ title, value, sub, tone = "default", onClick, testid, tip }) {
  const toneCls = { profit: "text-emerald-300", loss: "text-red-300", warn: "text-amber-300", default: "text-slate-100" }[tone];
  return (
    <div role={onClick ? "button" : undefined} tabIndex={onClick ? 0 : undefined} onClick={onClick} data-testid={testid}
      onKeyDown={(e) => onClick && (e.key === "Enter" || e.key === " ") && onClick()}
      className={`text-left rounded-xl border border-white/5 bg-[#141821] p-4 transition-[transform,border-color] duration-200 ${onClick ? "cursor-pointer hover:-translate-y-0.5 hover:border-white/15" : ""}`}>
      <div className="flex items-center gap-1.5"><p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">{title}</p>{tip && <Tip text={tip} />}</div>
      <p className={`mt-2 text-2xl font-semibold tabular-nums ${toneCls}`}>{value}</p>
      <p className="text-xs text-slate-500 mt-1 leading-snug">{sub}</p>
    </div>
  );
}

export function TopCards({ r, cash, onTrace }) {
  const np = r.profit.net_profit;
  const toCollect = cash ? (cash.razorpay_settlement_pending?.amount || 0) + (cash.razorpay_settled?.amount || 0)
    + (cash.cod_remittance_pending?.amount || 0) + (cash.remitted_bank_receipt_pending?.amount || 0) : null;
  const unav = r.unavailable_components?.length > 0;
  return (
    <div className="grid grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-3" data-testid="top-cards">
      <Card title="Realized Sales" value={inr(r.revenue.realized_net_sales)} sub={`Money earned from completed sales · ${r.revenue.delivered_orders} delivered orders`} onClick={() => onTrace("realized_net_sales")} testid="card-realized-sales" />
      <Card title="Total Costs" value={inr(r.costs.total_costs)} sub={unav ? "Actual business costs · some data unavailable (excluded)" : "Actual business costs"} tone={unav ? "warn" : "default"} testid="card-total-costs" />
      <Card title="Net Profit" value={inr(np)} sub="Realized Sales − Total Costs" tone={np >= 0 ? "profit" : "loss"} testid="card-net-profit" />
      <Card title="Net Margin" value={r.ratios.net_margin_pct === null ? "—" : `${r.ratios.net_margin_pct}%`} sub="Profit as % of Realized Sales" tone={np >= 0 ? "profit" : "loss"} testid="card-net-margin" />
      <Card title="RTO Revenue Lost" value={inr(r.revenue.rto_revenue_lost)} sub={`Order value that did not become completed sales · ${r.revenue.rto_orders} RTO orders`} tone="warn" onClick={() => onTrace("rto_revenue_lost")} testid="card-rto-lost"
        tip="RTO orders are not counted as completed sales. Their order value is shown separately as revenue lost. Actual shipping and other charges caused by the RTO are counted as business costs." />
      <Card title="Money To Collect" value={toCollect === null ? "…" : inr(toCollect)} sub="Captured / remitted but not yet confirmed in bank · as of today" testid="card-money-to-collect"
        tip="Razorpay pending + Razorpay settled + COD pending + COD remitted. None of this is confirmed in your bank until you confirm receipts. Bank balance stays unavailable without bank data." />
      {cash?.bank_confirmed_cash?.amount === null && <p className="col-span-full text-[11px] text-slate-500 -mt-1" data-testid="bank-unavailable-note">Bank Balance: <Money v={null} label="Bank Balance Unavailable" /> — no bank connected; add an opening balance / confirm receipts on the Money &amp; Cash page.</p>}
    </div>
  );
}
