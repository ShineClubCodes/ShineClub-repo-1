import { inr, Section } from "./ui";

const Stat = ({ l, v, sub, tone, testid, onClick }) => (
  <button type="button" disabled={!onClick} onClick={onClick} data-testid={testid}
    className="text-left rounded-lg bg-[#0f1219] border border-white/5 p-3 enabled:hover:border-white/15 transition-colors">
    <p className="text-[10px] uppercase tracking-wider text-slate-500">{l}</p>
    <p className={`text-lg font-semibold tabular-nums mt-1 ${tone || "text-slate-100"}`}>{v}</p>
    {sub && <p className="text-[10px] text-slate-500 mt-0.5">{sub}</p>}
  </button>
);
const p = (v) => (v === null || v === undefined ? "—" : `${v}%`);

export function RtoPanel({ r, onTrace }) {
  const x = r.rto;
  return (
    <Section title="What about my RTO?" sub="RTO orders are not counted as completed sales. Their order value is shown separately as revenue lost. Actual shipping and other charges caused by the RTO are counted as business costs." testid="rto-panel">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
        <Stat l="RTO Rate" v={p(x.rto_rate)} sub="RTO ÷ (Delivered + RTO)" testid="rto-rate" />
        <Stat l="RTO Orders" v={x.rto_orders} testid="rto-orders" onClick={() => onTrace("rto_revenue_lost")} />
        <Stat l="RTO Revenue Lost" v={inr(x.rto_revenue_lost)} sub="never became a sale · NOT a cost" tone="text-amber-300" testid="rto-revenue-lost" onClick={() => onTrace("rto_revenue_lost")} />
        <Stat l="RTO Shipping Cost" v={inr(x.rto_shipping_cost)} sub="return freight actually paid" tone="text-red-300" testid="rto-shipping-cost" onClick={() => onTrace("rto_shipping")} />
        <Stat l="Other RTO Costs" v={inr(x.other_rto_costs)} sub={`forward freight ${inr(x.rto_forward_shipping)} + COD ${inr(x.rto_cod_fees)}${x.other_rto_costs_unavailable ? " · NDR/VAS unavailable" : ""}`} tone="text-red-300" testid="rto-other-costs" onClick={() => onTrace("rto_costs")} />
        <Stat l="Total RTO Damage (costs)" v={inr(x.total_rto_cost)} sub="actual money spent on RTOs — lost revenue NOT added" tone="text-red-300" testid="rto-total-damage" onClick={() => onTrace("rto_costs")} />
        <Stat l="Delivered Rate" v={p(x.delivered_rate)} sub={`of ${x.outcomes_in_period} outcomes in period`} tone="text-emerald-300" testid="rate-delivered" />
        <Stat l="Cancelled · Pending" v={`${p(x.cancellation_rate)} · ${p(x.pending_rate)}`} sub="cancellation · pending/in-transit" testid="rate-cancel-pending" />
      </div>
    </Section>
  );
}
