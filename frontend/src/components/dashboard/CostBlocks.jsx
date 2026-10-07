import { inr, Money, Section } from "@/components/profit/ui";

const L = ({ l, v, sub, testid, onClick }) => (
  <button type="button" disabled={!onClick} onClick={onClick} data-testid={testid}
    className="w-full flex items-start justify-between gap-3 py-1.5 border-b border-white/5 last:border-0 text-left enabled:hover:bg-white/[0.02] transition-colors">
    <div className="min-w-0"><p className="text-sm text-slate-300">{l}</p>{sub && <p className="text-[11px] text-slate-500">{sub}</p>}</div>
    <span className="tabular-nums text-sm shrink-0 text-slate-200">{v}</span>
  </button>
);
const NA = ({ t = "Billing Data Unavailable" }) => <span className="text-red-300 italic text-xs">{t}</span>;

export function ShippingBlock({ ck, onTrace }) {
  const c = ck.costs, sd = c.shipping_data, osr = c.other_shiprocket;
  const total = (c.forward_shipping || 0) + (c.rto_shipping || 0);
  return (
    <Section title="Shipping (actual Shiprocket charges)" sub="Source: Shiprocket · shipment date" testid="shipping-block">
      <L l="Total shipping cost" sub="forward + RTO" v={inr(total)} testid="ship-total" />
      <L l="Forward shipping" v={inr(c.forward_shipping)} onClick={() => onTrace("forward_shipping")} testid="ship-forward" />
      <L l="RTO shipping" v={inr(c.rto_shipping)} onClick={() => onTrace("rto_shipping")} testid="ship-rto" />
      <L l="COD handling" v={inr(c.cod_handling)} onClick={() => onTrace("cod_handling")} testid="ship-cod" />
      <L l="Excess weight / differential" sub="already inside forward shipping (charged weight)" v={inr(c.excess_weight_in_forward)} testid="ship-weight" />
      <L l="NDR · VAS / Delivery Boost · Early COD · other" sub="needs Shiprocket passbook upload" v={osr.available ? inr(osr.amount) : <NA t="Shiprocket Billing/Passbook Data Unavailable" />} testid="ship-other" />
      {!sd.complete && <p className="text-xs text-red-300 mt-2" data-testid="ship-incomplete">Shipping Data Incomplete — {sd.dispatched_without_charges} shipments have no actual freight data (not counted as ₹0).</p>}
      <p className="text-[11px] text-slate-500 mt-2">Shiprocket wallet recharges are money moved into the wallet — not a shipping cost.</p>
    </Section>
  );
}

export function AdsBlock({ ck, onTrace }) {
  const m = ck.costs.meta_ads;
  return (
    <Section title="Advertising" sub="Source: Meta · ad spend date" testid="ads-block">
      <L l="Meta ad spend" sub={m.status === "partial" ? `PARTIAL — synced through ${m.synced_through}` : `synced through ${m.synced_through || "—"}`}
        v={<Money v={m.amount} label="Meta Data Unavailable" />} onClick={() => onTrace("meta_ads")} testid="ads-spend" />
      <L l="Meta account recharge / funding" sub="money moved to the ad account — NOT an extra expense" v={inr(m.funding_excluded)} testid="ads-funding" />
      <p className="text-[11px] text-slate-500 mt-2">Ads are counted in the month they were spent, even if the orders they created are delivered later, cancelled or RTO.</p>
    </Section>
  );
}

export function CancelBlock({ ck, onTrace }) {
  const x = ck.cancelled;
  return (
    <Section title="Cancelled before dispatch" sub="Source: Shopify + Shiprocket · cancellation date" testid="cancel-block">
      <L l="Cancelled orders" v={x.orders.toLocaleString("en-IN")} testid="cancel-orders" />
      <L l="Cancelled order value" sub="lost potential revenue — NOT an expense" v={inr(x.value)} onClick={() => onTrace("cancelled")} testid="cancel-value" />
      <p className="text-[11px] text-slate-500 mt-2">{x.note}</p>
    </Section>
  );
}
