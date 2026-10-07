import { inr, pctOf, Section } from "./ui";

export function explainProfit(r) {
  const c = r.costs;
  const ship = c.forward_shipping + (c.other_shiprocket.amount || 0);
  const parts = [
    `${inr(c.cogs.amount)} on products`, `${inr(ship)} on shipping`, `${inr(c.rto_shipping)} on RTO`,
    `${inr(c.cod_handling + c.razorpay_fees.amount)} on COD/payment fees`,
    c.meta_ads.amount === null ? "advertising data unavailable" : `${inr(c.meta_ads.amount)} on advertising`,
    `${inr(c.other_operating_expenses.amount)} on other expenses`,
  ];
  return { sales: inr(r.revenue.realized_net_sales), parts, profit: inr(r.profit.net_profit) };
}

export function WhyText({ r }) {
  const x = explainProfit(r);
  return (
    <div className="rounded-xl border border-white/5 bg-[#0f1219] p-4 text-sm text-slate-300 leading-relaxed" data-testid="why-profit-text">
      Your profit is calculated from <b className="text-slate-100">{x.sales}</b> of realized sales (delivered orders only).
      You spent {x.parts.slice(0, -1).join(", ")} and {x.parts[x.parts.length - 1]}.
      This resulted in <b className={r.profit.net_profit >= 0 ? "text-emerald-300" : "text-red-300"}>{x.profit}</b> net profit.
      {r.unavailable_components?.length > 0 && <span className="text-amber-300"> Not included because the data is unavailable: {r.unavailable_components.join(", ")}.</span>}
    </div>
  );
}

export function MoneyWent({ r, onTrace }) {
  const c = r.costs, base = r.revenue.realized_net_sales;
  const rows = [
    ["COGS (products)", c.cogs.amount, "cogs"],
    ["Shipping", c.forward_shipping, "forward_shipping"],
    ["Other Shiprocket charges", c.other_shiprocket.available ? c.other_shiprocket.amount : null, "other_shiprocket_charges"],
    ["RTO costs (return freight)", c.rto_shipping, "rto_shipping"],
    ["COD fees", c.cod_handling, "cod_handling"],
    ["Payment fees (Razorpay)", c.razorpay_fees.amount, "razorpay_fees"],
    ["Advertising (Meta)", c.meta_ads.amount, "meta_ads"],
    ["Other expenses", c.other_operating_expenses.amount, "other_operating_expenses"],
  ];
  return (
    <Section title="Where did my money go?" sub="Every cost as ₹ and as % of realized sales" testid="money-went">
      <div className="text-xs">
        <div className="grid grid-cols-[1fr_96px_52px] sm:grid-cols-[1fr_110px_70px] py-2 border-b border-white/5 font-medium text-slate-100"><span>Realized Sales</span><span className="text-right tabular-nums">{inr(base)}</span><span className="text-right text-slate-400">100%</span></div>
        {rows.map(([l, v, t]) => (
          <button key={l} type="button" disabled={v === null} onClick={() => onTrace(t)} data-testid={`went-${t}`}
            className="w-full grid grid-cols-[1fr_96px_52px] sm:grid-cols-[1fr_110px_70px] py-2 border-b border-white/5 text-left enabled:hover:bg-white/[0.03] transition-colors">
            <span className="text-slate-400">− {l}</span>
            <span className={`text-right tabular-nums ${v === null ? "text-red-300 italic" : "text-red-300"}`}>{v === null ? "Unavailable" : inr(v)}</span>
            <span className="text-right text-slate-400">{v === null ? "—" : pctOf(v, base)}</span>
          </button>))}
        <div className="grid grid-cols-[1fr_96px_52px] sm:grid-cols-[1fr_110px_70px] py-2 font-semibold" data-testid="went-net"><span className="text-slate-100">= Net Profit</span><span className={`text-right tabular-nums ${r.profit.net_profit >= 0 ? "text-emerald-300" : "text-red-300"}`}>{inr(r.profit.net_profit)}</span><span className="text-right text-slate-300">{pctOf(r.profit.net_profit, base)}</span></div>
      </div>
    </Section>
  );
}
