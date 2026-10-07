import { inr, Money, Tip } from "@/components/profit/ui";

const TONE = {
  order: "border-slate-400/20", earned: "border-emerald-400/40", transit: "border-sky-400/40",
  due: "border-amber-400/40", received: "border-teal-400/40", profit: "border-violet-400/40",
};

function Card({ n, title, value, sub, tip, source, tone, children, testid, valueClass = "text-slate-100" }) {
  return (
    <div className={`rounded-xl border-2 ${TONE[tone]} bg-[#141821] p-4 flex flex-col min-w-0 transition-transform duration-200 hover:-translate-y-0.5`} data-testid={testid}>
      <div className="flex items-start justify-between gap-2">
        <p className="text-[11px] uppercase tracking-[0.12em] text-slate-500 font-medium">{n}. {title}</p>
        <Tip text={tip} testid={`${testid}-tip`} />
      </div>
      <p className={`text-2xl sm:text-[1.7rem] font-semibold tabular-nums mt-1.5 ${valueClass}`} data-testid={`${testid}-value`}>{value}</p>
      <p className="text-xs text-slate-500 mt-1 leading-snug">{sub}</p>
      {children && <div className="mt-2 pt-2 border-t border-white/5 space-y-0.5 text-[11px] text-slate-400">{children}</div>}
      <p className="text-[10px] text-slate-600 mt-auto pt-2" data-testid={`${testid}-source`}>Source: {source}</p>
    </div>
  );
}

const Row = ({ l, v, testid }) => <div className="flex justify-between gap-2" data-testid={testid}><span className="truncate">{l}</span><span className="tabular-nums text-slate-300 shrink-0">{v}</span></div>;

export function CockpitCards({ ck }) {
  const h = ck.headline, S = ck.sources;
  const tbr = h.to_be_received, mr = h.money_received;
  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-6 gap-3" data-testid="cockpit-cards">
      <Card n={1} title="Total Order Value" value={inr(h.total_order_value.amount)} tone="order" testid="card-order-value"
        sub={`Value of all orders placed · ${h.total_order_value.orders.toLocaleString("en-IN")} orders`} source={S.total_order_value}
        tip="Value of orders placed. This is not profit and not necessarily realized revenue.">
        <Row l="Gross order value" v={inr(h.total_order_value.amount)} />
        <Row l="− Discounts" v={inr(-h.total_order_value.discounts)} />
        <Row l="= Net order value" v={inr(h.total_order_value.net_order_value)} testid="card-order-value-net" />
      </Card>
      <Card n={2} title="Realized Revenue" value={inr(h.realized_revenue.amount)} tone="earned" testid="card-realized" valueClass="text-emerald-300"
        sub={`Revenue from successfully delivered orders · ${h.realized_revenue.orders.toLocaleString("en-IN")} delivered`} source={S.realized_revenue}
        tip="Value of successfully completed/delivered sales recognized as revenue (actual delivery date)." />
      <Card n={3} title="Revenue In Transit" value={inr(h.revenue_in_transit.amount)} tone="transit" testid="card-transit" valueClass="text-sky-600"
        sub={`Value of shipped orders not yet delivered · ${h.revenue_in_transit.orders} orders`} source={S.revenue_in_transit}
        tip="Potential revenue from shipped orders that have not yet been delivered or marked RTO. It is not included in realized revenue, profit or money to be received.">
        <Row l="All open shipments now" v={`${h.revenue_in_transit.all_open_orders} · ${inr(h.revenue_in_transit.all_open_amount)}`} />
      </Card>
      <Card n={4} title="To Be Received" value={inr(tbr.total)} tone="due" testid="card-to-receive" valueClass="text-amber-300"
        sub={`Balance as of ${tbr.as_of} — due from delivered orders, not yet remitted/settled`} source={S.to_be_received}
        tip="Money already due from completed sales but not yet received/settled. In-transit, RTO and cancelled orders are never included.">
        <Row l="COD pending (our calculation)" v={inr(tbr.cod_pending)} testid="tbr-cod" />
        <Row l="Razorpay settlement pending" v={<Money v={tbr.razorpay_settlement_pending} label="Unavailable" />} testid="tbr-razorpay" />
        <Row l="Other confirmed receivables" v="None recorded" />
      </Card>
      <Card n={5} title="Money Received" value={inr(mr.amount)} tone="received" testid="card-received" valueClass="text-teal-600"
        sub="Money collected / remitted according to payment data" source={S.money_received}
        tip="Money actually collected/remitted according to available payment evidence. Not yet independently confirmed in your bank.">
        <Row l="COD remitted (Shiprocket)" v={inr(mr.cod_remitted.amount)} testid="mr-cod" />
        <Row l="Razorpay settled" v={inr(mr.razorpay_settled.amount)} testid="mr-razorpay" />
        <Row l="Bank receipt confirmed" v={<Money v={mr.bank_confirmed.amount} label="Not confirmed" />} testid="mr-bank" />
      </Card>
      <Card n={6} title="Net Profit" value={inr(h.net_profit.amount)} tone="profit" testid="card-net-profit"
        valueClass={h.net_profit.amount >= 0 ? "text-emerald-300" : "text-red-300"}
        sub={`Realized revenue minus actual business costs · margin ${h.net_profit.margin_pct ?? "—"}%`} source={S.net_profit}
        tip="Realized revenue minus actual business costs. Unavailable cost data is listed, never counted as ₹0.">
        {h.net_profit.excludes_unavailable.length > 0 && <p className="text-amber-300" data-testid="card-net-profit-excludes">Excludes unavailable: {h.net_profit.excludes_unavailable.join(", ")}</p>}
      </Card>
    </div>
  );
}
