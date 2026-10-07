import { useMemo, useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import api, { formatApiErrorDetail } from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter, DialogTrigger,
} from "@/components/ui/dialog";
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from "@/components/ui/table";
import { toast } from "sonner";
import {
  Loader2, Banknote, Truck, Wallet, Landmark, Clock, HelpCircle, Settings2,
  TrendingUp, ArrowRightLeft, CheckCircle2, CircleDashed, Trash2, Plus, RefreshCw,
} from "lucide-react";

const inr = (n) =>
  new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n || 0);

const fmt = (amt, conf) => {
  if (amt === null || amt === undefined) return <span className="italic text-slate-500">Data unavailable</span>;
  return <span className="tabular-nums">{inr(amt)}</span>;
};

const CONF = {
  CONFIRMED: { label: "Confirmed", c: "bg-emerald-500/15 text-emerald-700 border-emerald-500/30" },
  EXPECTED: { label: "Expected — not confirmed", c: "bg-amber-500/15 text-amber-700 border-amber-500/30" },
  SETTLED: { label: "Razorpay settled — bank not confirmed", c: "bg-violet-500/15 text-violet-700 border-violet-500/30" },
  IN_TRANSIT: { label: "In transit — outcome unknown", c: "bg-sky-500/15 text-sky-700 border-sky-500/30" },
  PENDING: { label: "Pending", c: "bg-slate-500/15 text-slate-600 border-slate-500/30" },
  UNAVAILABLE: { label: "Data unavailable", c: "bg-zinc-400/10 text-zinc-500 border-zinc-400/30 border-dashed" },
  LOST: { label: "Not a sale", c: "bg-red-500/15 text-red-700 border-red-500/30" },
  CONFIRMED_BANK: { label: "Bank received", c: "bg-emerald-500/15 text-emerald-700 border-emerald-500/30" },
};

function ConfBadge({ conf }) {
  const cfg = CONF[conf] || CONF.PENDING;
  return (
    <Badge variant="outline" className={`text-[10px] font-medium ${cfg.c}`} data-testid={`conf-${conf}`}>
      {cfg.label}
    </Badge>
  );
}

const PRESETS = [
  { k: "all", l: "All" },
  { k: "today", l: "Today" },
  { k: "yesterday", l: "Yesterday" },
  { k: "7", l: "7 Days" },
  { k: "30", l: "30 Days" },
  { k: "this_month", l: "This Month" },
  { k: "last_month", l: "Last Month" },
];

function rangeFor(preset) {
  const t = new Date();
  const iso = (d) => d.toISOString().slice(0, 10);
  const s = new Date(t);
  switch (preset) {
    case "today": return { start: iso(t), end: iso(t) };
    case "yesterday": { s.setDate(t.getDate() - 1); return { start: iso(s), end: iso(s) }; }
    case "7": { s.setDate(t.getDate() - 6); return { start: iso(s), end: iso(t) }; }
    case "30": { s.setDate(t.getDate() - 29); return { start: iso(s), end: iso(t) }; }
    case "this_month": return { start: iso(new Date(t.getFullYear(), t.getMonth(), 1)), end: iso(t) };
    case "last_month": return {
      start: iso(new Date(t.getFullYear(), t.getMonth() - 1, 1)),
      end: iso(new Date(t.getFullYear(), t.getMonth(), 0)),
    };
    default: return { start: "2024-01-01", end: iso(t) };
  }
}

function HeadlineCard({ icon: Icon, label, data, tone }) {
  return (
    <Card className="p-5 bg-[#141821] border-white/5" data-testid={`money-headline-${label.replace(/[^a-z]/gi, "-").toLowerCase()}`}>
      <div className="flex items-center justify-between">
        <p className="text-xs uppercase tracking-wide text-slate-500">{label}</p>
        <Icon className={`h-4 w-4 ${tone}`} />
      </div>
      <p className="mt-2 text-2xl font-semibold">{fmt(data?.amount)}</p>
      <div className="mt-2 flex items-center gap-2">
        <ConfBadge conf={data?.confidence} />
        {data?.orders != null && <span className="text-[11px] text-slate-500">{data.orders} orders</span>}
      </div>
      <p className="mt-2 text-[11px] text-slate-500 leading-snug">{data?.definition}</p>
    </Card>
  );
}

function LocationRow({ icon: Icon, label, item, testid }) {
  return (
    <div className="flex items-start justify-between gap-3 py-3 border-b border-white/5 last:border-0" data-testid={testid}>
      <div className="flex items-start gap-3 min-w-0">
        <div className="h-8 w-8 rounded-lg bg-white/5 grid place-items-center shrink-0 mt-0.5">
          <Icon className="h-4 w-4 text-slate-400" />
        </div>
        <div className="min-w-0">
          <p className="text-sm font-medium text-slate-200">{label}</p>
          {item?.note && <p className="text-[11px] text-slate-500 leading-snug mt-0.5">{item.note}</p>}
          <div className="mt-1"><ConfBadge conf={item?.confidence} /></div>
        </div>
      </div>
      <div className="text-right shrink-0">
        <p className="text-base font-semibold">{fmt(item?.amount)}</p>
        {item?.orders != null && <p className="text-[11px] text-slate-500">{item.orders} orders</p>}
      </div>
    </div>
  );
}

function OrderTimeline({ orderKey, onClose }) {
  const { data, isLoading } = useQuery({
    queryKey: ["money-order", orderKey],
    queryFn: async () => (await api.get(`/money/order/${encodeURIComponent(orderKey)}`)).data,
  });
  return (
    <DialogContent className="bg-[#141821] border-white/10 max-w-lg" data-testid="money-order-modal">
      <DialogHeader>
        <DialogTitle>Order money timeline</DialogTitle>
        <DialogDescription>Every financial event for this order on its own date, with confidence.</DialogDescription>
      </DialogHeader>
      {isLoading ? (
        <div className="h-40 grid place-items-center"><Loader2 className="h-5 w-5 animate-spin text-slate-400" /></div>
      ) : (
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-xs text-slate-500">Order</p>
              <p className="font-medium">{data?.order?.coid || data?.order?.order_key}</p>
            </div>
            <ConfBadge conf={data?.confidence} />
          </div>
          <div className="grid grid-cols-3 gap-3">
            <Card className="p-3 bg-white/5 border-white/5"><p className="text-[10px] text-slate-500">Revenue</p><p className="font-semibold">{fmt(data?.order_revenue)}</p></Card>
            <Card className="p-3 bg-white/5 border-white/5"><p className="text-[10px] text-slate-500">Costs</p><p className="font-semibold">{fmt(data?.order_costs)}</p></Card>
            <Card className="p-3 bg-white/5 border-white/5"><p className="text-[10px] text-slate-500">Profit</p><p className="font-semibold">{fmt(data?.order_profit)}</p></Card>
          </div>
          <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
            {(data?.timeline || []).map((t, i) => (
              <div key={i} className="flex items-start gap-3">
                <div className="text-[11px] text-slate-500 w-20 shrink-0 tabular-nums mt-0.5">{t.date}</div>
                <div className="flex-1 min-w-0">
                  <p className="text-sm text-slate-200">{t.event}</p>
                  {t.reference && <p className="text-[11px] text-slate-500">Ref: {t.reference}</p>}
                </div>
                {t.amount != null && (
                  <div className={`text-sm font-medium tabular-nums ${t.amount < 0 ? "text-red-600" : "text-emerald-600"}`}>
                    {t.amount < 0 ? "−" : "+"}{inr(Math.abs(t.amount))}
                  </div>
                )}
              </div>
            ))}
          </div>
          <p className="text-[11px] text-slate-500 leading-snug bg-amber-500/10 border border-amber-500/20 rounded-lg p-2">{data?.ad_note}</p>
          <p className="text-xs text-slate-400">Cash status: <span className="font-medium text-slate-200">{data?.cash_status}</span></p>
        </div>
      )}
    </DialogContent>
  );
}

function MoneySettings() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["money-settings"], queryFn: async () => (await api.get("/money/settings")).data });
  const [opening, setOpening] = useState("");
  const [rc, setRc] = useState({ amount: "", date: "", reference: "", order_key: "", note: "" });

  const saveOpening = useMutation({
    mutationFn: async () => (await api.post("/money/settings", { opening_bank_cash: opening === "" ? null : Number(opening), opening_cash_date: new Date().toISOString().slice(0, 10) })).data,
    onSuccess: () => { toast.success("Opening bank cash saved"); qc.invalidateQueries(); },
    onError: (e) => toast.error(formatApiErrorDetail(e?.response?.data?.detail)),
  });
  const addReceipt = useMutation({
    mutationFn: async () => (await api.post("/money/bank-receipt", { ...rc, amount: Number(rc.amount) })).data,
    onSuccess: () => { toast.success("Bank receipt confirmed"); setRc({ amount: "", date: "", reference: "", order_key: "", note: "" }); qc.invalidateQueries(); },
    onError: (e) => toast.error(formatApiErrorDetail(e?.response?.data?.detail)),
  });
  const delReceipt = useMutation({
    mutationFn: async (id) => (await api.delete(`/money/bank-receipt/${id}`)).data,
    onSuccess: () => { toast.success("Removed"); qc.invalidateQueries(); },
  });

  return (
    <DialogContent className="bg-[#141821] border-white/10 max-w-lg" data-testid="money-settings-modal">
      <DialogHeader><DialogTitle>Bank cash — manual entries</DialogTitle>
        <DialogDescription>Manually record bank cash the connected APIs cannot prove. Kept separate from API data.</DialogDescription>
      </DialogHeader>
      <p className="text-[11px] text-slate-500 -mt-2">No bank API is connected, so bank cash can only come from you. These entries are kept strictly separate from API data and never overwrite it.</p>
      <div className="space-y-2">
        <Label className="text-xs">Opening bank cash (starting balance)</Label>
        <div className="flex gap-2">
          <Input data-testid="money-opening-input" type="number" placeholder={data?.opening_bank_cash ?? "e.g. 50000"} value={opening} onChange={(e) => setOpening(e.target.value)} className="bg-white/5 border-white/10" />
          <Button data-testid="money-opening-save" onClick={() => saveOpening.mutate()} disabled={saveOpening.isPending}>Save</Button>
        </div>
        {data?.opening_bank_cash != null && <p className="text-[11px] text-slate-500">Current: {inr(data.opening_bank_cash)}</p>}
      </div>
      <div className="border-t border-white/10 pt-3 space-y-2">
        <Label className="text-xs">Confirm a bank receipt (money that actually reached your bank)</Label>
        <div className="grid grid-cols-2 gap-2">
          <Input data-testid="money-receipt-amount" type="number" placeholder="Amount" value={rc.amount} onChange={(e) => setRc({ ...rc, amount: e.target.value })} className="bg-white/5 border-white/10" />
          <Input type="date" value={rc.date} onChange={(e) => setRc({ ...rc, date: e.target.value })} className="bg-white/5 border-white/10" />
          <Input placeholder="Reference / UTR" value={rc.reference} onChange={(e) => setRc({ ...rc, reference: e.target.value })} className="bg-white/5 border-white/10" />
          <Input placeholder="Order # (optional)" value={rc.order_key} onChange={(e) => setRc({ ...rc, order_key: e.target.value })} className="bg-white/5 border-white/10" />
        </div>
        <Button data-testid="money-receipt-add" className="w-full" variant="secondary" onClick={() => addReceipt.mutate()} disabled={!rc.amount || addReceipt.isPending}>
          <Plus className="h-4 w-4 mr-1" /> Confirm bank receipt
        </Button>
      </div>
      {(data?.bank_receipts || []).length > 0 && (
        <div className="max-h-40 overflow-y-auto border-t border-white/10 pt-2">
          {data.bank_receipts.map((r) => (
            <div key={r.id} className="flex items-center justify-between text-sm py-1.5">
              <span className="tabular-nums">{inr(r.amount)} <span className="text-slate-500 text-xs">· {r.date} {r.reference ? `· ${r.reference}` : ""}</span></span>
              <button onClick={() => delReceipt.mutate(r.id)} className="text-slate-500 hover:text-red-500" data-testid={`money-receipt-del-${r.id}`}><Trash2 className="h-3.5 w-3.5" /></button>
            </div>
          ))}
        </div>
      )}
    </DialogContent>
  );
}

export default function MoneyCash() {
  const qc = useQueryClient();
  const [preset, setPreset] = useState("all");
  const { start, end } = useMemo(() => rangeFor(preset), [preset]);
  const [openOrder, setOpenOrder] = useState(null);
  const [drillState, setDrillState] = useState(null);

  const { data, isLoading, isFetching } = useQuery({
    queryKey: ["money-summary", start, end],
    queryFn: async () => (await api.get(`/money/summary?start=${start}&end=${end}`)).data,
  });

  const { data: ordersData } = useQuery({
    queryKey: ["money-orders", drillState, start, end],
    queryFn: async () => (await api.get(`/money/orders?state=${drillState}&start=${start}&end=${end}`)).data,
    enabled: !!drillState,
  });

  const rebuild = useMutation({
    mutationFn: async () => (await api.post("/money/rebuild")).data,
    onSuccess: (d) => { toast.success(`Rebuilt ${d.financial_events} financial + ${d.cash_events} cash events`); qc.invalidateQueries(); },
    onError: (e) => toast.error(formatApiErrorDetail(e?.response?.data?.detail)),
  });

  if (isLoading)
    return <div className="grid place-items-center h-64 text-slate-400"><Loader2 className="h-6 w-6 animate-spin" /></div>;

  const h = data?.headline || {};
  const w = data?.where_is_my_money || {};
  const cf = data?.cash_flow || {};
  const br = data?.profit_to_cash_bridge || {};

  return (
    <div className="space-y-8" data-testid="money-cash-panel">
      {/* header + period */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold tracking-tight">Money & Cash</h2>
          <p className="text-sm text-slate-500">Where is the business money right now — and how it reconciles to profit. Honest about what the connected sources can and cannot prove.</p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={() => rebuild.mutate()} disabled={rebuild.isPending} data-testid="money-rebuild-btn" className="border-white/10">
            {rebuild.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />} <span className="ml-1.5 hidden sm:inline">Rebuild events</span>
          </Button>
          <Dialog>
            <DialogTrigger asChild>
              <Button variant="outline" size="sm" data-testid="money-settings-btn" className="border-white/10"><Settings2 className="h-4 w-4 sm:mr-1.5" /><span className="hidden sm:inline">Bank cash</span></Button>
            </DialogTrigger>
            <MoneySettings />
          </Dialog>
        </div>
      </div>

      <div className="flex flex-wrap gap-2">
        {PRESETS.map((p) => (
          <button key={p.k} data-testid={`money-preset-${p.k}`} onClick={() => setPreset(p.k)}
            className={`px-3 py-1.5 rounded-lg text-sm transition-colors ${preset === p.k ? "bg-amber-400/15 text-amber-300" : "text-slate-400 hover:text-slate-200 hover:bg-white/5"}`}>
            {p.l}
          </button>
        ))}
        {isFetching && <Loader2 className="h-4 w-4 animate-spin text-slate-500 self-center" />}
      </div>

      {/* headline KPIs */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <HeadlineCard icon={TrendingUp} tone="text-emerald-400" label="Net Profit" data={h.net_profit} />
        <HeadlineCard icon={Landmark} tone="text-sky-400" label="Cash Available" data={h.cash_available} />
        <HeadlineCard icon={Truck} tone="text-amber-400" label="Cash In Transit" data={h.cash_in_transit} />
        <HeadlineCard icon={Clock} tone="text-amber-400" label="Receivable / Remittance Pending" data={h.receivable_remittance_pending} />
      </div>

      {/* where is my money */}
      <Card className="p-6 bg-[#141821] border-white/5" data-testid="money-location-card">
        <h3 className="text-sm font-semibold text-slate-300 mb-1">Where is my money?</h3>
        <p className="text-[11px] text-slate-500 mb-3">Each figure shows its confidence. Unverified money is never shown as confirmed cash.</p>
        <LocationRow icon={Landmark} label="Bank / Confirmed Cash" item={w.bank_confirmed_cash} testid="loc-bank" />
        <LocationRow icon={Banknote} label="Payment Gateway Settlement Pending (prepaid, no Razorpay match)" item={w.gateway_settlement_pending} testid="loc-gateway" />
        <LocationRow icon={Landmark} label="Razorpay — Settlement Pending" item={w.razorpay_settlement_pending} testid="loc-rzp-pending" />
        <LocationRow icon={Landmark} label="Razorpay — Settled (bank receipt not confirmed)" item={w.razorpay_settled} testid="loc-rzp-settled" />
        <LocationRow icon={Truck} label="COD Remittance Pending" item={w.cod_remittance_pending} testid="loc-cod" />
        <LocationRow icon={ArrowRightLeft} label="Remitted — Bank Receipt Pending" item={w.remitted_bank_receipt_pending} testid="loc-remitted" />
        <LocationRow icon={Truck} label="Money in Transit" item={w.money_in_transit} testid="loc-transit" />
        <LocationRow icon={Wallet} label="Shiprocket Wallet" item={w.shiprocket_wallet} testid="loc-wallet" />
        <LocationRow icon={HelpCircle} label="Unconfirmed / Data Unavailable" item={w.unconfirmed_unavailable} testid="loc-unavailable" />
      </Card>

      {/* cash flow */}
      <Card className="p-6 bg-[#141821] border-white/5" data-testid="money-cashflow-card">
        <h3 className="text-sm font-semibold text-slate-300 mb-3">Cash Flow <span className="text-[11px] font-normal text-slate-500">(actual money movement — not profit)</span></h3>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          <div className="space-y-2">
            <div className="flex justify-between text-sm"><span className="text-slate-400">Opening Cash</span><span>{fmt(cf.opening_cash?.amount)}</span></div>
            <div className="flex justify-between text-sm"><span className="text-emerald-600">+ Confirmed bank receipts</span><span className="tabular-nums">{inr(cf.cash_in?.confirmed_bank_receipts?.amount)}</span></div>
            <div className="flex justify-between text-sm"><span className="text-amber-600">+ Remitted COD (expected, not confirmed)</span><span className="tabular-nums">{inr(cf.cash_in?.remitted_cod_expected?.amount)}</span></div>
            <div className="flex justify-between text-sm"><span className="text-red-600">− Cash out (all real outflows)</span><span className="tabular-nums">−{inr(cf.cash_out?.total)}</span></div>
            <div className="flex justify-between text-sm font-semibold border-t border-white/10 pt-2"><span>Net cash movement (confirmed)</span><span className="tabular-nums">{inr(cf.net_cash_movement_confirmed)}</span></div>
            <div className="flex justify-between text-sm font-semibold"><span>Closing Cash</span><span>{fmt(cf.closing_cash?.amount)}</span></div>
          </div>
          <div>
            <p className="text-[11px] text-slate-500 mb-2">Cash out by category (incl. recharges & inventory that profit excludes):</p>
            <div className="space-y-1.5">
              {Object.entries(cf.cash_out?.by_category || {}).map(([k, v]) => (
                <div key={k} className="flex justify-between text-sm"><span className="capitalize text-slate-400">{k.replace(/_/g, " ")}</span><span className="tabular-nums">{inr(v)}</span></div>
              ))}
            </div>
            <p className="text-[11px] text-slate-500 mt-3 leading-snug">{cf.cash_out?.note}</p>
          </div>
        </div>
      </Card>

      {/* razorpay settlement reconciliation */}
      {data?.razorpay?.connected && (
        <Card className="p-6 bg-[#141821] border-white/5" data-testid="money-razorpay-card">
          <h3 className="text-sm font-semibold text-slate-300 mb-1">Razorpay — Prepaid Payments & Settlement Reconciliation</h3>
          <p className="text-[11px] text-slate-500 mb-3">Authoritative payment side for prepaid orders. Razorpay is not a revenue source and "Settled" is not a confirmed bank receipt. Linked at account level (Razorpay exposes a Shopify checkout token, not the order number).</p>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mb-4">
            {[
              ["Prepaid Captured", data.razorpay.captured_total, "EXPECTED"],
              ["Settlement Pending", data.razorpay.settlement_pending_total, "EXPECTED"],
              ["Razorpay Settled", data.razorpay.settled_total, "SETTLED"],
              ["Net Settled (after fees)", data.razorpay.net_settled_total, "SETTLED"],
            ].map(([l, v, c]) => (
              <div key={l} className="rounded-xl border border-white/5 bg-white/5 p-4">
                <p className="text-lg font-semibold tabular-nums">{fmt(v)}</p>
                <p className="text-[11px] text-slate-500 mt-1">{l}</p>
                <div className="mt-1.5"><ConfBadge conf={c} /></div>
              </div>
            ))}
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-6">
            <div className="space-y-1.5 text-sm">
              <div className="flex justify-between"><span className="text-slate-400">Razorpay fees</span><span className="tabular-nums">{inr(data.razorpay.razorpay_fees)}</span></div>
              <div className="flex justify-between"><span className="text-slate-400">GST on fees</span><span className="tabular-nums">{inr(data.razorpay.razorpay_fee_tax)}</span></div>
              <div className="flex justify-between"><span className="text-slate-400">Refunds</span><span className="tabular-nums">{inr(data.razorpay.refunds_total)}</span></div>
              <div className="flex justify-between"><span className="text-slate-400">Matched to Shopify / Unmatched</span><span className="tabular-nums">{data.razorpay.matched_payments} / {data.razorpay.unmatched_payments}</span></div>
            </div>
            <div className="rounded-xl border border-white/5 bg-white/5 p-4 text-sm">
              <p className="text-[11px] text-slate-500 mb-2">Settlement reconciliation</p>
              <div className="flex justify-between"><span className="text-slate-400">Expected (captured − refunds − fees − GST)</span><span className="tabular-nums">{inr(data.razorpay.reconciliation?.expected_settlement)}</span></div>
              <div className="flex justify-between"><span className="text-slate-400">Actual Razorpay net settled</span><span className="tabular-nums">{inr(data.razorpay.reconciliation?.actual_settled_net)}</span></div>
              <p className="text-[11px] text-slate-500 mt-2 leading-snug">{data.razorpay.note}</p>
            </div>
          </div>
        </Card>
      )}

      {/* profit -> cash bridge */}
      <Card className="p-6 bg-[#141821] border-white/5" data-testid="money-bridge-card">
        <h3 className="text-sm font-semibold text-slate-300 mb-1">Where did the profit go?</h3>
        <p className="text-[11px] text-slate-500 mb-3">Profit ≠ Cash. This explains the difference with verified movements — the rest is honestly flagged unavailable.</p>
        <div className="flex justify-between text-base font-semibold mb-3"><span>Net Profit (accrual)</span><span>{fmt(br.net_profit?.amount)}</span></div>
        <div className="space-y-3">
          {(br.components || []).map((c, i) => (
            <div key={i} className="flex items-start justify-between gap-3 border-t border-white/5 pt-2.5">
              <div className="min-w-0">
                <p className="text-sm text-slate-300">{c.label}</p>
                <p className="text-[11px] text-slate-500 leading-snug">{c.note}</p>
                <div className="mt-1"><ConfBadge conf={c.confidence} /></div>
              </div>
              <span className="shrink-0 font-medium">{fmt(c.amount)}</span>
            </div>
          ))}
        </div>
        <div className="mt-3 text-[11px] text-amber-700 bg-amber-500/10 border border-amber-500/20 rounded-lg p-3 leading-snug" data-testid="money-recon-gap">
          {br.reconciliation_gap?.note}
        </div>
      </Card>

      {/* order pipeline */}
      <Card className="p-6 bg-[#141821] border-white/5" data-testid="money-pipeline-card">
        <h3 className="text-sm font-semibold text-slate-300 mb-3">Order money pipeline</h3>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          {(data?.order_pipeline || []).map((p) => (
            <button key={p.state} data-testid={`pipeline-${p.state}`} onClick={() => setDrillState(p.state)}
              className="text-left rounded-xl border border-white/5 bg-white/5 hover:border-amber-400/40 transition-colors p-4">
              <p className="text-lg font-semibold tabular-nums">{fmt(p.amount)}</p>
              <p className="text-[11px] text-slate-400 mt-0.5">{p.orders} orders</p>
              <p className="text-[11px] text-slate-500 mt-1.5 leading-snug">{p.stage}</p>
              <div className="mt-1.5"><ConfBadge conf={p.confidence} /></div>
            </button>
          ))}
        </div>
      </Card>

      {/* data completeness */}
      <Card className="p-6 bg-[#141821] border-white/5" data-testid="money-completeness-card">
        <h3 className="text-sm font-semibold text-slate-300 mb-3">Data completeness & honesty</h3>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-2.5">
          {Object.entries(data?.data_completeness || {}).filter(([k]) => k !== "value_unavailable_orders").map(([k, v]) => (
            <div key={k} className="flex items-start gap-2 text-sm">
              {String(v).startsWith("UNAVAILABLE") || String(v).startsWith("OUT OF SCOPE") ? <CircleDashed className="h-4 w-4 text-zinc-500 mt-0.5 shrink-0" /> : <CheckCircle2 className="h-4 w-4 text-emerald-500 mt-0.5 shrink-0" />}
              <div>
                <p className="text-slate-300 capitalize">{k.replace(/_/g, " ")}</p>
                <p className="text-[11px] text-slate-500 leading-snug">{v}</p>
              </div>
            </div>
          ))}
        </div>
      </Card>

      {/* drill-down dialog */}
      <Dialog open={!!drillState} onOpenChange={(o) => !o && setDrillState(null)}>
        <DialogContent className="bg-[#141821] border-white/10 max-w-3xl" data-testid="money-drill-modal">
          <DialogHeader><DialogTitle>{data?.order_pipeline?.find((p) => p.state === drillState)?.stage} — {ordersData?.count ?? 0} orders</DialogTitle>
            <DialogDescription>Orders currently in this money state. Click a row for its full timeline.</DialogDescription>
          </DialogHeader>
          <div className="max-h-[60vh] overflow-y-auto">
            <Table>
              <TableHeader>
                <TableRow className="border-white/5 hover:bg-transparent">
                  <TableHead className="text-slate-400">Order</TableHead>
                  <TableHead className="text-slate-400">Status</TableHead>
                  <TableHead className="text-slate-400">COD</TableHead>
                  <TableHead className="text-slate-400 text-right">Value</TableHead>
                  <TableHead className="text-slate-400">Remittance</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(ordersData?.orders || []).map((o) => (
                  <TableRow key={o.order_key} className="border-white/5 cursor-pointer" onClick={() => setOpenOrder(o.order_key)} data-testid={`money-order-row-${o.order_key}`}>
                    <TableCell className="text-slate-200">{o.coid || o.order_key}</TableCell>
                    <TableCell className="text-slate-400 text-xs">{o.status}</TableCell>
                    <TableCell>{o.is_cod ? <Badge variant="outline" className="text-[10px] bg-amber-500/15 text-amber-700 border-amber-500/30">COD</Badge> : <span className="text-xs text-slate-500">Prepaid</span>}</TableCell>
                    <TableCell className="text-right">{o.value_available ? <span className="tabular-nums">{inr(o.value)}</span> : <span className="italic text-slate-500 text-xs">unavailable</span>}</TableCell>
                    <TableCell className="text-xs text-slate-400">{o.remittance_status || "—"}</TableCell>
                  </TableRow>
                ))}
                {(ordersData?.orders || []).length === 0 && (
                  <TableRow><TableCell colSpan={5} className="h-24 text-center text-slate-500">No orders</TableCell></TableRow>
                )}
              </TableBody>
            </Table>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={!!openOrder} onOpenChange={(o) => !o && setOpenOrder(null)}>
        {openOrder && <OrderTimeline orderKey={openOrder} onClose={() => setOpenOrder(null)} />}
      </Dialog>
    </div>
  );
}
