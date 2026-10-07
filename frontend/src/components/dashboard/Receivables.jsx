import { inr, Money, Section } from "@/components/profit/ui";

const L = ({ l, v, sub, tone = "text-slate-200", testid }) => (
  <div className="flex items-start justify-between gap-3 py-1.5 border-b border-white/5 last:border-0" data-testid={testid}>
    <div className="min-w-0"><p className="text-sm text-slate-300">{l}</p>{sub && <p className="text-[11px] text-slate-500">{sub}</p>}</div>
    <span className={`tabular-nums text-sm shrink-0 ${tone}`}>{v}</span>
  </div>
);

export function Receivables({ ck }) {
  const cod = ck.cod, rz = ck.razorpay;
  return (
    <div className="grid lg:grid-cols-2 gap-4">
      <Section title="Shiprocket COD — delivered vs remitted" sub={`Delivered in this period · source: ${cod.source}`} testid="cod-block">
        <L l="COD delivered" sub={`${cod.delivered.orders} orders · collectible amount`} v={inr(cod.delivered.amount)} testid="cod-delivered" />
        <L l="COD remitted / received" sub={`${cod.remitted.orders} orders · status "Remittance success"`} v={inr(cod.remitted.amount)} tone="text-teal-600" testid="cod-remitted" />
        <L l="COD pending — to be received" sub={`${cod.pending.orders} orders${cod.pending.initiated_orders ? ` · ${cod.pending.initiated_orders} remittance initiated` : ""}`} v={inr(cod.pending.amount)} tone="text-amber-300" testid="cod-pending" />
        <p className={`text-xs mt-2 ${cod.reconciles ? "text-emerald-300" : "text-red-300"}`} data-testid="cod-reconciles">{cod.reconciles ? "✓" : "✗"} Delivered = Remitted + Pending</p>
        {!cod.complete && <p className="text-xs text-red-300 mt-1" data-testid="cod-incomplete">Shiprocket COD Receivable Data Incomplete — {cod.value_unavailable_orders} without amount, {cod.status_possibly_stale} with old remittance status.</p>}
        <p className="text-[11px] text-slate-500 mt-2">RTO, cancelled and in-transit COD orders are never collectible, so they are not here.</p>
      </Section>
      <Section title="Razorpay prepaid — captured vs settled" sub={`Captured in this period · source: ${rz.source}`} testid="razorpay-block">
        {!rz.connected ? <p className="text-sm text-red-300">Razorpay not connected — Data Unavailable</p> : <>
          <L l="Prepaid captured" sub={`${rz.captured.payments} payments`} v={inr(rz.captured.amount)} testid="rz-captured" />
          <L l="Settled by Razorpay" sub={`${rz.settled.payments} payments`} v={inr(rz.settled.amount)} tone="text-teal-600" testid="rz-settled" />
          <L l="Settlement pending — to be received" sub={`${rz.pending.payments} payments`} v={inr(rz.pending.amount)} tone="text-amber-300" testid="rz-pending" />
          <p className={`text-xs mt-2 ${rz.reconciles ? "text-emerald-300" : "text-red-300"}`} data-testid="rz-reconciles">{rz.reconciles ? "✓" : "✗"} Captured = Settled + Pending</p>
          <p className="text-[11px] text-slate-500 mt-2">Razorpay is payment evidence only — never extra revenue. Its fees are counted as costs.</p>
        </>}
      </Section>
    </div>
  );
}

export function MoneyLocation({ ck }) {
  const m = ck.money_location, bank = m.bank_receipt_confirmed;
  return (
    <Section title="Where is my money?" sub="Kept completely separate from profit · cash events by remittance / settlement date" testid="money-location">
      <div className="grid sm:grid-cols-2 gap-x-6">
        <div>
          <L l="COD pending (with Shiprocket)" v={inr(m.cod_pending)} tone="text-amber-300" testid="ml-cod-pending" />
          <L l="Prepaid settlement pending (with Razorpay)" v={<Money v={m.prepaid_settlement_pending} />} tone="text-amber-300" testid="ml-rz-pending" />
          <L l="Shiprocket remitted" sub="Bank Receipt Not Independently Confirmed" v={inr(m.shiprocket_remitted.amount)} testid="ml-sr-remitted" />
          <L l="Razorpay settled" sub="Bank Receipt Not Independently Confirmed" v={inr(m.razorpay_settled.amount)} testid="ml-rz-settled" />
        </div>
        <div>
          <L l="Bank receipt confirmed" sub="manual, auditable confirmations only" v={bank.confirmed_receipts ? inr(bank.confirmed_receipts) : <span className="text-slate-500 italic">None confirmed</span>} testid="ml-bank-confirmed" />
          <L l="Bank balance" v={m.bank_balance ? inr(m.bank_balance.amount) : <span className="text-red-300 italic">DATA UNAVAILABLE</span>} testid="ml-bank-balance" />
          <p className="text-[11px] text-slate-500 mt-2">No bank is connected. Add an opening bank cash amount or confirm receipts on the Money &amp; Cash page — both are logged for audit.</p>
        </div>
      </div>
    </Section>
  );
}
