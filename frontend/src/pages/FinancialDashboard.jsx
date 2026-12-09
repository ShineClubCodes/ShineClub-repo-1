import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import api from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { toast } from "sonner";
import { CogsChangeDialog } from "@/components/profit/CogsChangeDialog";
import { Loader2, TriangleAlert, Info, Trash2, Calculator } from "lucide-react";
import { ProfitEngine } from "@/components/ProfitEngine";
import { SimpleProfit } from "@/components/profit/SimpleProfit";
import { OutcomeView } from "@/components/profit/OutcomeView";
import { EventLedger } from "@/components/profit/EventLedger";
import { PERIOD_PRESETS, periodRange, periodLabel, isoLocal } from "@/lib/periods";

const inr = (n) => (n === null || n === undefined) ? "N/A" : new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n || 0);
const NA = <span className="text-slate-600 italic">N/A</span>;

const BASES = [["order_date", "Order Date"], ["delivery_date", "Delivery Date"], ["rto_date", "RTO Date"]];

function KPI({ l, v, sub, accent, testid }) {
  return (
    <Card data-testid={testid} className={`p-4 border-white/5 ${accent ? "bg-amber-400/[0.06]" : "bg-[#141821]"}`}>
      <p className="text-[11px] uppercase tracking-wide text-slate-500">{l}</p>
      <p className={`mt-1.5 text-lg font-semibold tabular-nums ${accent ? "text-amber-300" : "text-slate-100"}`}>{v}</p>
      {sub && <p className="text-[10px] text-slate-500 mt-0.5">{sub}</p>}
    </Card>
  );
}

function Settings() {
  const qc = useQueryClient();
  const { data: s } = useQuery({ queryKey: ["fin-settings"], queryFn: async () => (await api.get("/finance/settings")).data });
  const { data: cogs } = useQuery({ queryKey: ["fin-cogs"], queryFn: async () => (await api.get("/finance/cogs")).data });
  const { data: fees } = useQuery({ queryKey: ["fin-fees"], queryFn: async () => (await api.get("/finance/gateway-fees")).data });
  const save = useMutation({ mutationFn: async (p) => (await api.post("/finance/settings", p)).data, onSuccess: () => { toast.success("Settings saved"); qc.invalidateQueries({ queryKey: ["fin-settings"] }); qc.invalidateQueries({ queryKey: ["fin-report"] }); } });
  const [cogsChange, setCogsChange] = useState(null);
  const delCogs = useMutation({ mutationFn: async (sku) => (await api.delete(`/finance/cogs/${encodeURIComponent(sku)}`)).data, onSuccess: () => { qc.invalidateQueries({ queryKey: ["fin-cogs"] }); qc.invalidateQueries({ queryKey: ["fin-report"] }); }, onError: (e) => toast.error(e.response?.data?.detail || "Delete failed") });
  const addFee = useMutation({ mutationFn: async (p) => (await api.post("/finance/gateway-fees", p)).data, onSuccess: () => { toast.success("Fee added"); qc.invalidateQueries({ queryKey: ["fin-fees"] }); qc.invalidateQueries({ queryKey: ["fin-report"] }); } });
  const [sku, setSku] = useState(""); const [uc, setUc] = useState("");
  const [famt, setFamt] = useState(""); const [fdate, setFdate] = useState(new Date().toISOString().slice(0, 10)); const [fdesc, setFdesc] = useState("");
  const [shopifyNs, setShopifyNs] = useState("");
  const { data: exp } = useQuery({ queryKey: ["fin-expenses"], queryFn: async () => (await api.get("/finance/expenses")).data });
  const setShopify = useMutation({ mutationFn: async () => (await api.post("/finance/shopify-net-sales", { net_sales: shopifyNs === "" ? null : parseFloat(shopifyNs), source: "shopify" })).data, onSuccess: () => { toast.success("Shopify Net Sales saved"); qc.invalidateQueries({ queryKey: ["fin-report"] }); qc.invalidateQueries({ queryKey: ["fin-settings"] }); } });
  const { data: shopifyStatus } = useQuery({ queryKey: ["shopify-status"], queryFn: async () => (await api.get("/shopify/status")).data });
  const [shopDomain, setShopDomain] = useState(""); const [shopClientId, setShopClientId] = useState(""); const [shopClientSecret, setShopClientSecret] = useState("");
  const connectShopify = useMutation({ mutationFn: async () => (await api.post("/shopify/connect", { store_domain: shopDomain, client_id: shopClientId, client_secret: shopClientSecret })).data, onSuccess: (d) => { toast.success(`Shopify connected: ${d.shop_name || "store"}`); setShopClientSecret(""); qc.invalidateQueries({ queryKey: ["shopify-status"] }); qc.invalidateQueries({ queryKey: ["fin-report"] }); }, onError: (e) => toast.error(e?.response?.data?.detail || "Connect failed") });
  const disconnectShopify = useMutation({ mutationFn: async () => (await api.post("/shopify/disconnect")).data, onSuccess: () => { toast.success("Shopify disconnected"); qc.invalidateQueries({ queryKey: ["shopify-status"] }); qc.invalidateQueries({ queryKey: ["fin-report"] }); } });
  const reclass = useMutation({ mutationFn: async ({ id, cat }) => (await api.post(`/finance/expenses/${id}/classify`, { finance_category: cat })).data, onSuccess: () => { toast.success("Reclassified"); qc.invalidateQueries({ queryKey: ["fin-expenses"] }); qc.invalidateQueries({ queryKey: ["fin-report"] }); } });
  const CATS = [["operating", "Other Operating Expense"], ["inventory", "Inventory / COGS"], ["shipping", "Shipping / Shiprocket"], ["meta", "Meta / Facebook Ads"], ["transfer", "Internal Transfer (not an expense)"]];
  const sel = (key, opts) => (
    <select value={s?.[key] ?? ""} onChange={(e) => save.mutate({ [key]: e.target.value })} className="h-8 rounded-md bg-[#0f1219] border border-white/10 text-slate-300 text-xs px-2" data-testid={`fin-set-${key}`}>
      {opts.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
    </select>
  );
  return (
    <div className="space-y-4" data-testid="fin-settings">
      <Card className="bg-[#141821] border-white/5 p-4">
        <p className="text-sm font-medium text-slate-200 mb-3">Calculation Bases (active definitions shown on every metric)</p>
        <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 text-xs text-slate-400">
          <label className="flex flex-col gap-1">CPA denominator {sel("cpa_denominator", [["orders", "Shiprocket Orders"], ["delivered", "Delivered Orders"], ["meta_purchases", "Meta-attributed Purchases"]])}</label>
          <label className="flex flex-col gap-1">AOV denominator {sel("aov_denominator", [["orders", "Orders"], ["delivered", "Delivered"]])}</label>
          <label className="flex flex-col gap-1">Profit-per-order basis {sel("order_basis", [["orders", "Orders"], ["delivered", "Delivered"]])}</label>
          <label className="flex flex-col gap-1">Business ROAS revenue {sel("roas_revenue_basis", [["net_sales", "Net Sales"], ["gross", "Gross Order Value"]])}</label>
          <label className="flex flex-col gap-1">MER revenue {sel("mer_revenue_basis", [["net_sales", "Net Sales"], ["gross", "Gross Order Value"]])}</label>
          <label className="flex flex-col gap-1">Default date basis {sel("date_basis", BASES)}</label>
        </div>
      </Card>
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <CogsChangeDialog open={!!cogsChange} onClose={() => { setCogsChange(null); setSku(""); setUc(""); }} sku={cogsChange?.sku} action="set_current" initial={{ unit_cogs: cogsChange?.unit_cogs ?? "" }} />
        <Card className="bg-[#141821] border-white/5 p-4" data-testid="fin-cogs-card">
          <p className="text-sm font-medium text-slate-200 mb-2">Product / SKU COGS (internal input)</p>
          <div className="flex gap-2 mb-3">
            <Input placeholder="SKU" value={sku} onChange={(e) => setSku(e.target.value)} className="h-8 bg-[#0f1219] border-white/10 text-xs" data-testid="fin-cogs-sku" />
            <Input placeholder="Unit COGS ₹" type="number" value={uc} onChange={(e) => setUc(e.target.value)} className="h-8 w-28 bg-[#0f1219] border-white/10 text-xs" data-testid="fin-cogs-value" />
            <Button size="sm" disabled={!sku || uc === ""} onClick={() => setCogsChange({ sku, unit_cogs: uc })} className="h-8 bg-amber-400 text-black" data-testid="fin-cogs-add">Add</Button>
          </div>
          <div className="max-h-40 overflow-auto text-xs">
            {(cogs || []).length === 0 ? <p className="text-slate-500">No COGS configured — COGS will be flagged as missing.</p> :
              (cogs || []).map((c) => <div key={c.sku} className="flex justify-between border-b border-white/5 py-1"><span className="text-slate-300">{c.sku}</span><span className="tabular-nums">{inr(c.unit_cogs)} <button onClick={() => delCogs.mutate(c.sku)} className="ml-2 text-red-400"><Trash2 className="h-3 w-3 inline" /></button></span></div>)}
          </div>
        </Card>
        <Card className="bg-[#141821] border-white/5 p-4" data-testid="fin-fees-card">
          <p className="text-sm font-medium text-slate-200 mb-2">Payment Gateway Fees (internal — NOT Razorpay)</p>
          <div className="flex flex-wrap gap-2 mb-3">
            <Input placeholder="Amount ₹" type="number" value={famt} onChange={(e) => setFamt(e.target.value)} className="h-8 w-24 bg-[#0f1219] border-white/10 text-xs" data-testid="fin-fee-amount" />
            <Input type="date" value={fdate} onChange={(e) => setFdate(e.target.value)} className="h-8 w-36 bg-[#0f1219] border-white/10 text-xs" />
            <Input placeholder="Description" value={fdesc} onChange={(e) => setFdesc(e.target.value)} className="h-8 flex-1 bg-[#0f1219] border-white/10 text-xs" />
            <Button size="sm" onClick={() => { addFee.mutate({ amount: parseFloat(famt), date: fdate, description: fdesc }); setFamt(""); setFdesc(""); }} className="h-8 bg-amber-400 text-black" data-testid="fin-fee-add">Add</Button>
          </div>
          <div className="max-h-40 overflow-auto text-xs">
            {(fees || []).length === 0 ? <p className="text-slate-500">Not configured — excluded from profit (shown as N/A, not silently ₹0).</p> :
              (fees || []).map((f) => <div key={f.id} className="flex justify-between border-b border-white/5 py-1"><span className="text-slate-400">{f.date} · {f.description || "—"}</span><span className="tabular-nums">{inr(f.amount)}</span></div>)}
          </div>
        </Card>
      </div>
      <Card className="bg-[#141821] border-white/5 p-4" data-testid="fin-shopify-connect-card">
        <div className="flex items-center justify-between mb-1">
          <p className="text-sm font-medium text-slate-200">Shopify Connection — Net Sales source (authoritative)</p>
          {shopifyStatus?.status === "connected"
            ? <Badge className="bg-emerald-500/15 text-emerald-300 border-emerald-500/25" data-testid="shopify-connected-badge">Connected</Badge>
            : <Badge variant="outline" className="bg-slate-500/15 text-slate-400 border-slate-500/25" data-testid="shopify-disconnected-badge">Not connected</Badge>}
        </div>
        <p className="text-xs text-slate-500 mb-3">Shopify is used <b className="text-slate-300">only</b> for Net Sales (Gross − Discounts − Returns, excl. tax &amp; shipping), for the selected period on Shopify's order-created date. Orders, products, COGS, shipping, payments &amp; expenses are <b className="text-slate-300">not</b> imported from Shopify. If unavailable, Net Sales shows "unavailable" and Net Profit stays N/A — no fallback.</p>
        {shopifyStatus?.status === "connected" ? (
          <div className="space-y-2 text-xs text-slate-400">
            <div>Store: <b className="text-slate-200">{shopifyStatus.shop_name}</b> · {shopifyStatus.domain} · {shopifyStatus.currency} · {shopifyStatus.iana_timezone}</div>
            {shopifyStatus.orders_access === false && <div className="text-red-300" data-testid="shopify-scope-error">⚠ {shopifyStatus.scope_error}</div>}
            <Button size="sm" variant="outline" onClick={() => disconnectShopify.mutate()} className="h-8 border-red-500/30 text-red-300" data-testid="shopify-disconnect-btn">Disconnect</Button>
          </div>
        ) : (
          <div className="flex flex-wrap gap-2 items-center">
            <Input placeholder="your-store.myshopify.com" value={shopDomain} onChange={(e) => setShopDomain(e.target.value)} className="h-8 w-56 bg-[#0f1219] border-white/10 text-xs" data-testid="shopify-domain-input" />
            <Input placeholder="Client ID" value={shopClientId} onChange={(e) => setShopClientId(e.target.value)} className="h-8 w-56 bg-[#0f1219] border-white/10 text-xs" data-testid="shopify-clientid-input" />
            <Input placeholder="API Secret key (shpss_…)" type="password" value={shopClientSecret} onChange={(e) => setShopClientSecret(e.target.value)} className="h-8 w-64 bg-[#0f1219] border-white/10 text-xs" data-testid="shopify-secret-input" />
            <Button size="sm" onClick={() => connectShopify.mutate()} disabled={connectShopify.isPending} className="h-8 bg-amber-400 text-black" data-testid="shopify-connect-btn">{connectShopify.isPending ? "Connecting…" : "Connect"}</Button>
          </div>
        )}
      </Card>
      <Card className="bg-[#141821] border-white/5 p-4" data-testid="fin-shopify-card">
        <p className="text-sm font-medium text-slate-200 mb-1">Manual Net Sales fallback (Shopify)</p>
        <p className="text-xs text-slate-500 mb-3">Used ONLY when Shopify is not connected. Enter the exact Shopify Net Sales figure (Gross − Discounts − Reversals). Still a Shopify value — never a Shiprocket fallback. Leave blank to force "unavailable".</p>
        <div className="flex items-center gap-2">
          <span className="text-xs text-slate-400">Shopify Net Sales (₹) for the selected period</span>
          <Input type="number" value={shopifyNs} onChange={(e) => setShopifyNs(e.target.value)} placeholder={s?.shopify_net_sales ?? "e.g. 758958"} className="w-40 h-8 bg-[#0f1219] border-white/10" data-testid="fin-shopify-input" />
          <Button size="sm" onClick={() => setShopify.mutate()} disabled={setShopify.isPending} className="h-8 bg-amber-400 text-black" data-testid="fin-shopify-save">Save</Button>
          <span className="text-xs text-slate-500">Current: {s?.shopify_net_sales != null ? inr(s.shopify_net_sales) : "unavailable"}</span>
        </div>
      </Card>
      <Card className="bg-[#141821] border-white/5 p-4" data-testid="fin-expense-classify">
        <p className="text-sm font-medium text-slate-200 mb-1">Expense Classification — only "Other Operating Expense" hits Net Profit</p>
        <p className="text-xs text-slate-500 mb-2">Every genuine business expense that is <b className="text-slate-300">not</b> inventory, a Shiprocket/shipping recharge, or a Meta/Facebook advertising recharge is an <b className="text-amber-300">Other Operating Expense</b>. Internal transfers / capital movements are not expenses at all. Override any row below.</p>
        <div className="flex flex-wrap gap-3 mb-3 text-xs">
          {Object.entries(exp?.by_bucket || {}).map(([b, v]) => (
            <span key={b} className={`px-2 py-1 rounded ${b === "operating" ? "bg-amber-400/10 text-amber-300" : "bg-white/[0.03] text-slate-400"}`} data-testid={`fin-bucket-${b}`}>
              {(exp?.labels?.[b] || b)}: <b>{inr(v.amount)}</b> ({v.count})
            </span>
          ))}
        </div>
        <div className="max-h-80 overflow-auto"><Table>
          <TableHeader><TableRow className="border-white/5 hover:bg-transparent">{["Date", "Description", "Amount", "Classified As", "In Profit?"].map((h) => <TableHead key={h} className="text-slate-400 text-xs">{h}</TableHead>)}</TableRow></TableHeader>
          <TableBody>
            {(exp?.expenses || []).slice(0, 300).map((x) => (
              <TableRow key={x.id} className="border-white/5 text-xs">
                <TableCell className="text-slate-500">{(x.date || "").slice(0, 10)}{x.date_estimated && <span className="ml-1 text-[9px] text-amber-400/70">est.</span>}</TableCell>
                <TableCell className="text-slate-300 max-w-[260px] truncate" title={x.description}>{x.description}</TableCell>
                <TableCell className="tabular-nums">{inr(x.amount)}</TableCell>
                <TableCell>
                  <select value={x.finance_category} onChange={(e) => reclass.mutate({ id: x.id, cat: e.target.value })} className="h-7 rounded bg-[#0f1219] border border-white/10 text-slate-300 text-xs px-1" data-testid={`fin-expense-cat-${x.id}`}>
                    {CATS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                  </select>{x.auto ? <span className="ml-1 text-[10px] text-slate-500">auto</span> : <span className="ml-1 text-[10px] text-amber-400">manual</span>}
                </TableCell>
                <TableCell>{x.include_in_profit ? <span className="text-emerald-400">YES</span> : <span className="text-slate-500">NO</span>}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table></div>
      </Card>
    </div>
  );
}

export default function FinancialDashboard() {
  const [preset, setPreset] = useState("all");
  const [custom, setCustom] = useState({ start: isoLocal(new Date(Date.now() - 29 * 864e5)), end: isoLocal(new Date()) });
  const [basis, setBasis] = useState("order_date");
  const [tab, setTab] = useState("profit");
  const [advanced, setAdvanced] = useState(false);
  const [start, end] = periodRange(preset, custom);
  const label = periodLabel(preset, start, end);
  const ADV = ["engine", "dashboard", "reconciliation", "events", "settings"];
  const TAB_LABEL = { profit: "Profit", outcome: "Order / Marketing Outcome", engine: "Profit Engine (detail)", dashboard: "Dashboard", reconciliation: "Reconciliation", events: "Event Ledger", settings: "Settings" };
  const { data, isLoading } = useQuery({ queryKey: ["fin-report", start, end, basis], queryFn: async () => (await api.get("/finance/report", { params: { start, end, date_basis: basis } })).data, enabled: ["dashboard", "reconciliation"].includes(tab) });
  const { data: recon } = useQuery({ queryKey: ["fin-recon", start, end], queryFn: async () => (await api.get("/finance/reconciliation-orders", { params: { start, end } })).data, enabled: tab === "reconciliation" });
  const { data: audit } = useQuery({ queryKey: ["fin-audit", start, end], queryFn: async () => (await api.get("/finance/expense-audit", { params: { start, end } })).data, enabled: tab === "dashboard" });

  const r = data || {};
  const rev = r.revenue || {}; const o = r.orders || {}; const pay = r.payments || {}; const m = r.metrics || {}; const p = r.profitability || {};

  return (
    <div className="space-y-6" data-testid="financial-dashboard">
      <div className="flex items-center gap-3">
        <div className="h-9 w-9 rounded-lg bg-amber-400/15 text-amber-300 grid place-items-center"><Calculator className="h-5 w-5" /></div>
        <div><h2 className="text-xl font-semibold tracking-tight">Financial Engine</h2>
          <p className="text-sm text-slate-500">Realized (delivered) sales · Shopify + Shiprocket lifecycle · actual Shiprocket, Razorpay & Meta costs · internal COGS & expenses</p></div>
      </div>

      <div className="space-y-2" data-testid="fin-period-bar">
        <div className="flex flex-wrap items-center gap-2">
          {PERIOD_PRESETS.map(([id, l]) => <Button key={id} size="sm" variant={preset === id ? "default" : "outline"} onClick={() => setPreset(id)} className={preset === id ? "bg-slate-200 text-black h-8" : "border-white/10 text-slate-400 h-8"} data-testid={`fin-period-${id}`}>{l}</Button>)}
          {preset === "custom" && <>
            <Input type="date" value={custom.start} max={custom.end} onChange={(e) => setCustom({ ...custom, start: e.target.value })} className="h-8 w-40 bg-[#0f1219] border-white/10 text-xs" data-testid="fin-custom-start" />
            <span className="text-slate-500 text-xs">to</span>
            <Input type="date" value={custom.end} min={custom.start} onChange={(e) => setCustom({ ...custom, end: e.target.value })} className="h-8 w-40 bg-[#0f1219] border-white/10 text-xs" data-testid="fin-custom-end" />
          </>}
        </div>
        <p className="text-sm font-medium text-slate-100" data-testid="fin-period-label">{label}</p>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {["profit", "outcome"].map((t) => <Button key={t} size="sm" variant={tab === t ? "default" : "outline"} onClick={() => setTab(t)} className={tab === t ? "bg-amber-400 text-black h-8" : "border-white/10 text-slate-400 h-8"} data-testid={`fin-tab-${t}`}>{TAB_LABEL[t]}</Button>)}
        <Button size="sm" variant="ghost" onClick={() => { setAdvanced(!advanced); if (advanced && ADV.includes(tab)) setTab("profit"); }} className="h-8 text-slate-400" data-testid="fin-advanced-toggle">{advanced ? "Hide advanced ▴" : "Advanced ▾"}</Button>
        {advanced && ADV.map((t) => <Button key={t} size="sm" variant={tab === t ? "default" : "outline"} onClick={() => setTab(t)} className={tab === t ? "bg-amber-400 text-black h-8" : "border-white/10 text-slate-400 h-8"} data-testid={`fin-tab-${t}`}>{TAB_LABEL[t]}</Button>)}
        {["dashboard", "reconciliation"].includes(tab) && <><span className="mx-1 text-xs text-slate-500">Date basis:</span>
        <select value={basis} onChange={(e) => setBasis(e.target.value)} className="h-8 rounded-md bg-[#0f1219] border border-white/10 text-slate-300 text-xs px-2" data-testid="fin-date-basis">
          {BASES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select></>}
      </div>

      {tab === "profit" ? <SimpleProfit start={start} end={end} label={label} />
        : tab === "outcome" ? <OutcomeView start={start} end={end} label={label} />
        : tab === "engine" ? <ProfitEngine start={start} end={end} />
        : tab === "events" ? <EventLedger start={start} end={end} />
        : tab === "settings" ? <Settings /> : isLoading || !data ? (
        <div className="grid place-items-center h-40 text-slate-400"><Loader2 className="h-6 w-6 animate-spin" /></div>
      ) : tab === "reconciliation" ? (
        <Card className="bg-[#141821] border-white/5 overflow-hidden" data-testid="fin-recon-table">
          <div className="p-4 border-b border-white/5 flex flex-wrap gap-2 items-center">
            <span className="text-sm text-slate-200">Order Reconciliation · {recon?.count ?? 0}</span>
            {Object.entries(recon?.summary || {}).map(([k, v]) => <Badge key={k} variant="outline" className="bg-slate-500/15 text-slate-300 border-slate-500/25 text-[10px]">{k}: {v}</Badge>)}
          </div>
          <div className="overflow-x-auto max-h-[560px]"><Table>
            <TableHeader className="sticky top-0 bg-[#141821]"><TableRow className="border-white/5 hover:bg-transparent">{["Order ID", "AWB", "Payment", "Shipment", "Delivery", "RTO", "Order Value", "Received", "Shipping", "RTO Cost", "Status"].map((h) => <TableHead key={h} className="text-slate-400 text-xs whitespace-nowrap">{h}</TableHead>)}</TableRow></TableHeader>
            <TableBody>
              {(recon?.rows || []).map((x, i) => (
                <TableRow key={i} className="border-white/5 text-xs">
                  <TableCell className="text-slate-200">{x.order_id}</TableCell><TableCell className="text-slate-500">{x.awb || "—"}</TableCell>
                  <TableCell>{x.payment_status}</TableCell><TableCell className="text-slate-400">{x.shipment_status}</TableCell>
                  <TableCell>{x.delivery_status}</TableCell><TableCell>{x.rto_status}</TableCell>
                  <TableCell className="tabular-nums">{inr(x.order_value)}</TableCell><TableCell className="tabular-nums">{inr(x.payment_received)}</TableCell>
                  <TableCell className="tabular-nums">{x.shipping_cost == null ? NA : inr(x.shipping_cost)}</TableCell><TableCell className="tabular-nums text-red-300">{x.rto_cost ? inr(x.rto_cost) : "—"}</TableCell>
                  <TableCell><Badge variant="outline" className={x.reconciliation_status === "fully_reconciled" ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/25 text-[10px]" : x.reconciliation_status === "unmatched" ? "bg-red-500/15 text-red-300 border-red-500/25 text-[10px]" : "bg-amber-500/15 text-amber-300 border-amber-500/25 text-[10px]"}>{x.reconciliation_status}</Badge></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table></div>
          {recon?.note && <p className="text-[11px] text-slate-500 px-4 py-2 border-t border-white/5">{recon.note}</p>}
        </Card>
      ) : (
        <>
          {(r.partial_incomplete || r.data_quality !== "COMPLETE") && (
            <div className={`flex items-start gap-2 rounded-lg border px-4 py-2.5 text-sm ${r.data_quality === "INCOMPLETE" ? "border-red-500/25 bg-red-500/[0.08] text-red-200" : "border-amber-500/25 bg-amber-500/[0.08] text-amber-200"}`} data-testid="fin-partial-banner">
              <TriangleAlert className="h-4 w-4 mt-0.5 shrink-0" /> Data Quality: <b>{r.data_quality}</b> — {r.profitability?.net_profit_note || "some components are missing (see warnings). Profit figures are not final."}
            </div>
          )}
          <p className="text-xs text-slate-500">Showing <b className="text-slate-300">{r.period?.start} → {r.period?.end}</b> · Order/shipment KPIs use the <b className="text-slate-300">authoritative Shiprocket shipment population</b> (same source as Order Reconciliation, shipment-date basis). Advertising = Meta ad-spend date; expenses = expense date (labelled per section).</p>

          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3" data-testid="fin-kpi-grid">
            <KPI l="Total Shipments" v={o.total_shipments} sub="authoritative population" testid="fin-total-shipments" />
            <KPI l="Realized Net Sales" v={inr(rev.net_sales?.amount)} sub="delivered orders · actual delivery date" testid="fin-netsales" />
            <KPI l="Customer Payments Received" v={inr(pay.received?.amount)} sub="Shiprocket · not revenue" testid="fin-recv" />
            <KPI l="Customer Payments Pending" v={inr(pay.pending?.amount)} testid="fin-pending" />
            <KPI l="Shipped Orders" v={o.count} sub="dispatched (incl. RTO) · population" testid="fin-orders" />
            <KPI l="Delivered" v={`${o.delivered} (${o.delivered_pct}%)`} sub="of shipped" testid="fin-delivered" />
            <KPI l="Cancelled (pre-dispatch)" v={o.cancelled} sub={`Pending/Unshipped ${o.pending_unshipped ?? 0}`} testid="fin-cancelled" />
            <KPI l="RTO Orders" v={`${o.rto} (${o.rto_pct}%)`} sub="of shipped · in Shipped" testid="fin-rto" />
            <KPI l="Meta Ad Spend (in profit)" v={inr(p.advertising)} sub="actual Meta spend · GST not modelled" testid="fin-adspend" />
            <KPI l="CPA (Shipped)" v={m.cpa?.value == null ? NA : inr(m.cpa.value)} sub={m.cpa?.basis} testid="fin-cpa" />
            <KPI l="AOV (Shipped)" v={inr(m.aov?.value)} sub={`Shipped Sales ÷ ${m.aov?.order_basis}`} testid="fin-aov" />
            <KPI l="Business ROAS" v={m.business_roas?.value == null ? NA : `${m.business_roas.value}x`} sub="Shipped Sales ÷ Meta spend" testid="fin-bizroas" />
            <KPI l="Meta ROAS" v={m.meta_roas?.value == null ? NA : `${m.meta_roas.value}x`} sub="Meta-reported" testid="fin-metaroas" />
            <KPI l="MER" v={m.mer?.value == null ? NA : `${m.mer.value}x`} sub={`${m.mer?.revenue_basis} ÷ Meta spend`} testid="fin-mer" />
            <KPI l="COGS" v={r.cogs?.complete ? inr(r.cogs?.amount) : `${inr(r.cogs?.amount)} ⚠`} sub={r.cogs?.complete ? "complete" : `PARTIAL · ${r.cogs?.missing_orders} missing`} testid="fin-cogs" />
            <KPI l="Forward Shipping" v={inr(r.shipping?.forward?.amount)} sub="Shiprocket /shipments · Shipment Date" testid="fin-forward" />
            <KPI l="RTO Shipping" v={inr(r.shipping?.rto?.amount)} sub="Σ RTO return freight · all shipments" testid="fin-rtoship" />
            <KPI l="Razorpay / Gateway Fees" v={inr(r.gateway_fees?.amount)} sub="Razorpay fee (GST included, once)" testid="fin-gateway" />
            <KPI l="COD Handling Fee" v={inr(r.cod?.handling_fee?.amount)} sub={`Shiprocket fee · ${r.cod?.handling_fee?.shipments_charged ?? 0} shipments`} testid="fin-codfee" />
            <KPI l="Other Expenses" v={inr(r.other_expenses?.amount)} sub="expense date" testid="fin-otherexp" />
            <KPI l="Contribution Profit" v={inr(p.contribution_profit)} accent testid="fin-contribution" />
            <KPI l="Net Profit" v={inr(p.net_profit)} accent testid="fin-netprofit" />
            <KPI l="Profit / Order" v={m.profit_per_order?.value == null ? NA : inr(m.profit_per_order.value)} sub={`÷ ${m.profit_per_order?.order_basis}`} testid="fin-ppo" />
            <KPI l="Historical CPA Benchmark" v={inr(m.historical_cpa_benchmark)} sub="display only — not used in calc" testid="fin-benchmark" />
          </div>

          {/* Waterfall */}
          <Card className="bg-[#141821] border-white/5 p-5" data-testid="fin-waterfall">
            <p className="text-sm font-medium text-slate-200 mb-3">Profitability Breakdown</p>
            <div className="space-y-1">
              {(p.waterfall || []).map((w, i) => (
                <div key={i} className={`flex justify-between items-center px-3 py-2 rounded ${w.type === "subtotal" ? "bg-blue-500/10" : w.type === "total" ? "bg-amber-400/10" : w.type === "start" ? "bg-emerald-500/10" : "bg-white/[0.02]"}`}>
                  <span className={`text-sm ${w.type === "total" ? "text-amber-300 font-semibold" : w.type === "subtotal" ? "text-blue-300 font-medium" : "text-slate-300"}`}>{w.label}</span>
                  <span className={`text-sm tabular-nums ${w.amount < 0 ? "text-red-300" : w.type === "total" ? "text-amber-300 font-semibold" : "text-slate-100"}`}>{w.amount < 0 ? `− ${inr(-w.amount)}` : inr(w.amount)}</span>
                </div>
              ))}
            </div>
          </Card>

          {/* Expense Classification Audit — authoritative, respects the selected period */}
          {audit && (
            <Card className="bg-[#141821] border-white/5 p-5" data-testid="fin-expense-audit">
              <div className="flex flex-wrap items-center justify-between gap-2 mb-1">
                <p className="text-sm font-medium text-slate-200">Other Operating Expenses — Classification Audit</p>
                <span className="text-xs text-slate-400">Total in profit: <b className="text-amber-300">{inr(audit.operating_total)}</b> · {audit.operating_count} entries</span>
              </div>
              <p className="text-[11px] text-slate-500 mb-3">Single authoritative classification used across every dashboard, report and chart. Every genuine business expense that is not inventory / shipping recharge / Meta recharge / internal transfer is an Other Operating Expense. Period {r.period?.start} → {r.period?.end}.</p>
              <div className="flex flex-wrap gap-2 mb-3 text-[11px]">
                {Object.entries(audit.by_bucket || {}).map(([b, v]) => (
                  <span key={b} className={`px-2 py-1 rounded ${b === "operating" ? "bg-amber-400/10 text-amber-300" : "bg-white/[0.03] text-slate-400"}`} data-testid={`audit-bucket-${b}`}>
                    {(audit.labels?.[b] || b)}: <b>{inr(v.amount)}</b> ({v.count})
                  </span>
                ))}
              </div>
              <div className="overflow-x-auto max-h-[420px]"><Table>
                <TableHeader className="sticky top-0 bg-[#141821]"><TableRow className="border-white/5 hover:bg-transparent">{["Date", "Description / Category", "Amount", "Classified As", "In OOE?", "Reason"].map((h) => <TableHead key={h} className="text-slate-400 text-xs whitespace-nowrap">{h}</TableHead>)}</TableRow></TableHeader>
                <TableBody>
                  {(audit.rows || []).map((x) => (
                    <TableRow key={x.id} className="border-white/5 text-xs">
                      <TableCell className="text-slate-500 whitespace-nowrap">{(x.date || "—").slice(0, 10)}{x.date_estimated && <span className="ml-1 text-[9px] text-amber-400/70">est.</span>}</TableCell>
                      <TableCell className="text-slate-300 max-w-[240px] truncate" title={`${x.description}${x.orig_category ? " · " + x.orig_category : ""}`}>{x.description}{x.orig_category && <span className="text-slate-500"> · {x.orig_category}</span>}</TableCell>
                      <TableCell className="tabular-nums">{inr(x.amount)}</TableCell>
                      <TableCell><Badge variant="outline" className={x.bucket === "operating" ? "bg-amber-500/15 text-amber-300 border-amber-500/25 text-[10px]" : "bg-slate-500/15 text-slate-400 border-slate-500/25 text-[10px]"}>{x.bucket_label}</Badge>{x.manual_override && <span className="ml-1 text-[9px] text-amber-400">manual</span>}</TableCell>
                      <TableCell>{x.included_in_ooe ? <span className="text-emerald-400">YES</span> : <span className="text-slate-500">NO</span>}</TableCell>
                      <TableCell className="text-slate-500 max-w-[280px]">{x.reason}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table></div>
              {audit.transfers_excluded > 0 && <p className="text-[11px] text-slate-500 mt-2">Internal transfers / capital movements excluded (not expenses): <b className="text-slate-300">{inr(audit.transfers_excluded)}</b>.</p>}
            </Card>
          )}
          {r.shipping_reconciliation && (
            <Card className="bg-[#141821] border-white/5 p-5" data-testid="fin-shipping-recon">
              <p className="text-sm font-medium text-slate-200 mb-1">Shiprocket Shipping Reconciliation</p>
              <p className="text-[11px] text-slate-500 mb-3">One authoritative source — the Shiprocket <b className="text-slate-300">/shipments</b> dataset (all shipments, matched + unmatched), on <b className="text-slate-300">{r.shipping_reconciliation.date_basis}</b> basis. The Business Dashboard uses these exact numbers.</p>
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3">
                <KPI l="Total Shipping Cost" v={inr(r.shipping_reconciliation.total_shipping_cost)} accent testid="recon-total" />
                <KPI l="Forward Shipping" v={inr(r.shipping_reconciliation.forward_shipping_cost)} testid="recon-forward" />
                <KPI l="RTO Shipping" v={inr(r.shipping_reconciliation.rto_shipping_cost)} testid="recon-rto" />
                <KPI l="Difference / Unreconciled" v={inr(r.shipping_reconciliation.difference_unreconciled)} sub={r.shipping_reconciliation.reconciled ? "✓ reconciled (Total = Forward + RTO)" : "⚠ not reconciled"} testid="recon-diff" />
                <KPI l="Shipments Included" v={r.shipping_reconciliation.shipments_included} sub={`${r.shipping_reconciliation.shipments_matched} matched · ${r.shipping_reconciliation.shipments_unmatched} unmatched`} testid="recon-ships" />
                <KPI l="RTO Shipments" v={r.shipping_reconciliation.rto_shipments_included} testid="recon-rtoships" />
                <KPI l="COD Charges (excluded)" v={inr(r.shipping_reconciliation.cod_charges_excluded)} sub="separate — not in shipping total / P&L" testid="recon-cod" />
                <KPI l="Missing Freight Data" v={r.shipping_reconciliation.shipments_missing_charges} sub={r.shipping_reconciliation.shipments_missing_charges ? "PARTIAL — not treated as ₹0" : "complete"} testid="recon-missing" />
              </div>
              <p className="text-[11px] text-slate-500 mt-3">{r.shipping_reconciliation.relationship} Fields: {r.shipping_reconciliation.fields_used?.forward_shipping}; {r.shipping_reconciliation.fields_used?.rto_shipping}. Recharges/wallet top-ups are excluded (cash movements, never shipping cost).</p>
              {(r.shipping_reconciliation.warnings || []).map((w, i) => (
                <div key={i} className="mt-2 flex items-start gap-1.5 text-xs text-amber-300"><TriangleAlert className="h-3.5 w-3.5 mt-0.5 shrink-0" />{w.message}</div>
              ))}
            </Card>
          )}

          {/* Financial Reconciliation / Data Quality — Shiprocket field mapping */}
          {r.financial_reconciliation && (
            <Card className="bg-[#141821] border-white/5 p-5" data-testid="fin-financial-recon">
              <p className="text-sm font-medium text-slate-200 mb-1">Financial Reconciliation / Data Quality</p>
              <p className="text-[11px] text-slate-500 mb-3">{r.financial_reconciliation.note} Exact Shiprocket field → financial treatment:</p>
              <div className="overflow-x-auto"><Table>
                <TableHeader><TableRow className="border-white/5 hover:bg-transparent">{["Item", "Shiprocket / source field", "Meaning", "Treatment in P&L", "Amount"].map((h) => <TableHead key={h} className="text-slate-400 text-xs">{h}</TableHead>)}</TableRow></TableHeader>
                <TableBody>
                  {Object.entries(r.financial_reconciliation.shiprocket_fields).map(([k, v]) => (
                    <TableRow key={k} className="border-white/5 text-xs" data-testid={`finrecon-${k}`}>
                      <TableCell className="text-slate-200 whitespace-nowrap">{k.replace(/_/g, " ")}</TableCell>
                      <TableCell className="text-slate-400 font-mono text-[10px] max-w-[280px]">{v.field}</TableCell>
                      <TableCell className="text-slate-400 max-w-[220px]">{v.meaning}</TableCell>
                      <TableCell className={`max-w-[240px] ${String(v.in_pl).startsWith("EXCLUDED") || String(v.in_pl).startsWith("NOT") ? "text-slate-500" : "text-emerald-300"}`}>{v.in_pl}</TableCell>
                      <TableCell className="tabular-nums text-slate-200">{inr(v.amount)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table></div>
              <p className="text-[11px] text-slate-500 mt-3">Date basis — Shipping: <b className="text-slate-300">{r.financial_reconciliation.date_basis?.shipping}</b> · Orders/COGS/Payments: <b className="text-slate-300">{r.financial_reconciliation.date_basis?.orders_cogs_payments}</b> · Advertising: <b className="text-slate-300">{r.financial_reconciliation.date_basis?.advertising}</b> · Net Sales: <b className="text-slate-300">{r.financial_reconciliation.date_basis?.net_sales}</b>.</p>
              {r.cod?.customer_collection && (
                <p className="text-[11px] text-slate-500 mt-1">Gross COD collected from customers = <b className="text-slate-300">{inr(r.cod.customer_collection.amount)}</b> (received {inr(r.cod.customer_collection.received)} · pending {inr(r.cod.customer_collection.pending)}) — revenue money-flow, <b className="text-slate-300">not</b> an expense, never deducted.</p>
              )}
            </Card>
          )}

          {/* Warnings */}
          {(r.warnings || []).length > 0 && (
            <Card className="bg-[#141821] border-white/5 p-5" data-testid="fin-warnings">
              <p className="text-sm font-medium text-slate-200 mb-2 flex items-center gap-1.5"><TriangleAlert className="h-4 w-4 text-amber-400" /> Data Quality</p>
              <ul className="space-y-1.5 text-xs text-slate-400">
                {r.warnings.map((w, i) => <li key={i} className="flex items-start gap-1.5"><Info className="h-3.5 w-3.5 mt-0.5 shrink-0 text-amber-400/70" />{w.message}</li>)}
              </ul>
            </Card>
          )}
          <p className="text-[11px] text-slate-500">Sources — Operational: {r.sources?.operational} · Advertising: {r.sources?.advertising} · Internal: {r.sources?.internal} · Excluded: {(r.sources?.excluded || []).join(", ")}.</p>
        </>
      )}
    </div>
  );
}
