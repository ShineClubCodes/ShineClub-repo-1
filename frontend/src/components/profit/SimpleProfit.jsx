import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import api from "@/lib/api";
import { TraceDialog } from "@/components/ProfitEngine";
import { HealthBadge } from "./HealthBadge";
import { CogsMissing } from "./CogsMissing";
import { TopCards } from "./TopCards";
import { ProfitWaterfall } from "./ProfitWaterfall";
import { MoneyWent, WhyText } from "./MoneyWent";
import { RtoPanel } from "./RtoPanel";
import { OutcomeView } from "./OutcomeView";
import { AcceptancePanel } from "./AcceptancePanel";
import { inr, Money, Section } from "./ui";

function CashPanel({ cash }) {
  if (!cash) return null;
  const rows = [
    ["Prepaid captured — Razorpay settlement pending", cash.razorpay_settlement_pending],
    ["Razorpay settled — bank receipt NOT confirmed", cash.razorpay_settled],
    ["Shiprocket COD pending (delivered, not remitted)", cash.cod_remittance_pending],
    ["Shiprocket COD remitted — bank receipt NOT confirmed", cash.remitted_bank_receipt_pending],
    ["Shipped, outcome not known yet (not money yet)", cash.money_in_transit],
    ["Bank receipt confirmed / bank balance", cash.bank_confirmed_cash, "Bank Balance Unavailable"],
  ];
  return (
    <Section title="Where is my money?" sub="Cash View · as of today (all orders) — kept completely separate from profit" testid="cash-panel">
      <div className="space-y-1">
        {rows.map(([l, x, un]) => (
          <div key={l} className="flex justify-between gap-3 text-xs py-1.5 border-b border-white/5 last:border-0">
            <span className="text-slate-400">{l}{x?.orders ? ` · ${x.orders} orders` : ""}</span>
            <span className="text-slate-100 font-medium"><Money v={x?.amount} label={un || "Data Unavailable"} /></span>
          </div>))}
      </div>
    </Section>
  );
}

function Exposure({ x }) {
  return (
    <Section title="Outstanding Financial Exposure" sub="Things that are not finished yet — not counted as revenue" testid="exposure-panel">
      <div className="grid grid-cols-2 gap-2 text-xs">
        <div className="rounded-lg bg-[#0f1219] p-3 border border-white/5"><p className="text-slate-500">Open orders (in transit / pending)</p><p className="text-base font-semibold text-slate-100 mt-1" data-testid="exposure-open">{x.open_orders} · {inr(x.open_order_value)}</p></div>
        <div className="rounded-lg bg-[#0f1219] p-3 border border-white/5"><p className="text-slate-500">Shipping already spent on them</p><p className="text-base font-semibold text-red-300 mt-1" data-testid="exposure-costs">{inr(x.costs_already_incurred)}</p></div>
      </div>
      <p className="text-[11px] text-slate-500 mt-2">{x.note}{x.unreconciled_orders ? ` ${x.unreconciled_orders} Shopify orders (${inr(x.unreconciled_value)}) have no Shiprocket record yet.` : ""}</p>
    </Section>
  );
}

export const SimpleProfit = ({ start, end, label }) => {
  const [trace, setTrace] = useState(null);
  const { data: r, isLoading } = useQuery({ queryKey: ["pe-report", start, end], queryFn: async () => (await api.get("/profit/report", { params: { start, end } })).data });
  const { data: money } = useQuery({ queryKey: ["pe-money-now"], queryFn: async () => (await api.get("/money/summary")).data });
  if (isLoading || !r) return <div className="grid place-items-center h-48"><Loader2 className="h-6 w-6 animate-spin text-slate-400" /></div>;
  return (
    <div className="space-y-4" data-testid="simple-profit">
      <p className="text-xs text-slate-500" data-testid="profit-period-label">Profit Period · <span className="text-slate-200">{label}</span> · revenue on delivery date, costs on the date they were incurred</p>
      <HealthBadge health={r.health} unavailable={r.unavailable_components} />
      <CogsMissing cogs={r.costs.cogs} start={start} end={end} />
      <TopCards r={r} cash={money?.where_is_my_money} onTrace={setTrace} />
      <WhyText r={r} />
      <div className="grid xl:grid-cols-2 gap-4">
        <ProfitWaterfall r={r} onTrace={setTrace} />
        <MoneyWent r={r} onTrace={setTrace} />
      </div>
      <RtoPanel r={r} onTrace={setTrace} />
      <div className="grid xl:grid-cols-2 gap-4">
        <OutcomeView start={start} end={end} label={label} compact />
        <CashPanel cash={money?.where_is_my_money} />
      </div>
      <Exposure x={r.exposure} />
      <AcceptancePanel start={start} end={end} />
      <TraceDialog comp={trace} period={r.period} onClose={() => setTrace(null)} />
    </div>
  );
};
