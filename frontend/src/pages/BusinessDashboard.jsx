import { useMemo, useState, useEffect } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import api from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ResponsiveContainer, AreaChart, Area, BarChart, Bar, LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, Legend } from "recharts";
import { Loader2, Info, TriangleAlert, RefreshCw, CheckCircle2, XCircle, Clock } from "lucide-react";
import { toast } from "sonner";

const inr = (n) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n || 0);
const num = (n) => new Intl.NumberFormat("en-IN").format(n || 0);
const NA = "N/A";
const money = (v) => (v === null || v === undefined ? NA : inr(v));
const cnt = (v) => (v === null || v === undefined ? NA : num(v));

const RANGES = [["today", "Today"], ["yesterday", "Yesterday"], ["week", "This Week"], ["month", "This Month"], ["last_month", "Last Month"], ["last_3m", "Last 3M"], ["last_6m", "Last 6M"], ["year", "This Year"], ["all", "All Time"], ["custom", "Custom"]];
const iso = (d) => d.toISOString().slice(0, 10);
function toDates(id, cs, ce) {
  const now = new Date(); const t = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const back = (n) => { const s = new Date(t); s.setDate(t.getDate() - n); return iso(s); };
  const mstart = (m) => iso(new Date(now.getFullYear(), now.getMonth() - m, 1));
  if (id === "today") return [iso(t), iso(t)];
  if (id === "yesterday") return [back(1), back(1)];
  if (id === "week") { const wd = (t.getDay() + 6) % 7; return [back(wd), iso(t)]; }
  if (id === "month") return [mstart(0), iso(t)];
  if (id === "last_month") return [mstart(1), iso(new Date(now.getFullYear(), now.getMonth(), 0))];
  if (id === "last_3m") return [back(90), iso(t)];
  if (id === "last_6m") return [back(180), iso(t)];
  if (id === "year") return [iso(new Date(now.getFullYear(), 0, 1)), iso(t)];
  if (id === "all") return ["2015-01-01", iso(t)];
  return [cs || iso(t), ce || iso(t)];
}

function Stat({ l, v, accent, na, testid, big }) {
  const isNa = v === NA || na;
  return (
    <Card data-testid={testid} className={`p-4 border-white/5 ${accent && !isNa ? "bg-amber-400/[0.06]" : "bg-[#141821]"}`}>
      <p className="text-[11px] uppercase tracking-wide text-slate-500">{l}</p>
      <p className={`mt-1.5 font-semibold tabular-nums ${big ? "text-2xl" : "text-lg"} ${isNa ? "text-slate-600 italic text-sm" : accent ? "text-amber-300" : "text-slate-100"}`}>{v}</p>
    </Card>
  );
}
const H = ({ children }) => <p className="text-sm font-semibold text-slate-300 mt-2 mb-2 uppercase tracking-wide">{children}</p>;
const axis = { stroke: "#64748b", fontSize: 11 };
const tip = { contentStyle: { background: "#0f1219", border: "1px solid #ffffff20", borderRadius: 8, fontSize: 12 } };

function OneChart({ title, data, dataKey, color, type = "area", money: m }) {
  const yf = m ? (v) => `₹${Math.round(v / 1000)}k` : (v) => v;
  return (
    <Card className="p-4 bg-[#141821] border-white/5" data-testid={`chart-${dataKey}`}>
      <p className="text-sm font-medium text-slate-200 mb-3">{title}</p>
      <div className="h-52 min-w-[200px]"><ResponsiveContainer width="100%" height="100%" minWidth={200} minHeight={200}>
        {type === "bar" ? (
          <BarChart data={data}><CartesianGrid strokeDasharray="3 3" stroke="#ffffff10" /><XAxis dataKey="date" {...axis} tickFormatter={(d) => d.slice(5)} /><YAxis {...axis} tickFormatter={yf} width={44} /><Tooltip {...tip} formatter={m ? inr : num} /><Bar dataKey={dataKey} fill={color} radius={[3, 3, 0, 0]} /></BarChart>
        ) : (
          <AreaChart data={data}><defs><linearGradient id={`g${dataKey}`} x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor={color} stopOpacity={0.35} /><stop offset="100%" stopColor={color} stopOpacity={0} /></linearGradient></defs><CartesianGrid strokeDasharray="3 3" stroke="#ffffff10" /><XAxis dataKey="date" {...axis} tickFormatter={(d) => d.slice(5)} /><YAxis {...axis} tickFormatter={yf} width={44} /><Tooltip {...tip} formatter={m ? inr : num} /><Area type="monotone" dataKey={dataKey} stroke={color} strokeWidth={2} fill={`url(#g${dataKey})`} /></AreaChart>
        )}
      </ResponsiveContainer></div>
    </Card>
  );
}
function DualChart({ title, data, keys }) {
  return (
    <Card className="p-4 bg-[#141821] border-white/5" data-testid={`chart-${keys[0].k}`}>
      <p className="text-sm font-medium text-slate-200 mb-3">{title}</p>
      <div className="h-52 min-w-[200px]"><ResponsiveContainer width="100%" height="100%" minWidth={200} minHeight={200}>
        <LineChart data={data}><CartesianGrid strokeDasharray="3 3" stroke="#ffffff10" /><XAxis dataKey="date" {...axis} tickFormatter={(d) => d.slice(5)} /><YAxis {...axis} width={44} /><Tooltip {...tip} /><Legend wrapperStyle={{ fontSize: 11 }} />
          {keys.map((kk) => <Line key={kk.k} type="monotone" dataKey={kk.k} name={kk.l} stroke={kk.c} strokeWidth={2} dot={false} />)}
        </LineChart>
      </ResponsiveContainer></div>
    </Card>
  );
}
function MiniTable({ title, cols, rows, testid, empty }) {
  return (
    <Card className="bg-[#141821] border-white/5 overflow-hidden" data-testid={testid}>
      <p className="text-sm font-medium text-slate-200 px-4 pt-4">{title}</p>
      <div className="overflow-x-auto mt-2"><Table>
        <TableHeader><TableRow className="border-white/5 hover:bg-transparent">{cols.map((c) => <TableHead key={c.k} className="text-slate-400 whitespace-nowrap">{c.l}</TableHead>)}</TableRow></TableHeader>
        <TableBody>
          {(rows || []).length === 0 ? <TableRow><TableCell colSpan={cols.length} className="h-16 text-center text-slate-500">{empty || "No data"}</TableCell></TableRow>
            : rows.map((r, i) => <TableRow key={i} className="border-white/5">{cols.map((c) => <TableCell key={c.k} className="whitespace-nowrap text-slate-200">{c.render ? c.render(r[c.k], r) : r[c.k]}</TableCell>)}</TableRow>)}
        </TableBody>
      </Table></div>
    </Card>
  );
}

const RTO_TSTATUS = [["all", "All RTO"], ["RTO Initiated", "Initiated"], ["RTO In Transit", "In Transit"], ["RTO Received", "Received"]];
const dash = (v) => (v === null || v === undefined ? <span className="text-slate-600 italic">N/A</span> : inr(v));

function RtoCostTable({ data, courier, setCourier, statusF, setStatusF, product, setProduct }) {
  const rows = data?.rows || [];
  return (
    <Card className="bg-[#141821] border-white/5 overflow-hidden" data-testid="rto-cost-table">
      <div className="p-4 flex flex-wrap items-center gap-2 border-b border-white/5">
        <p className="text-sm font-medium text-slate-200 mr-auto">RTO Cost Table <span className="text-slate-500">· {data?.count ?? 0} shipments · total {money(data?.total_rto_cost)}</span></p>
        {RTO_TSTATUS.map(([id, l]) => <Button key={id} size="sm" variant={statusF === id ? "default" : "outline"} onClick={() => setStatusF(id)} className={statusF === id ? "bg-red-500/80 text-white h-7" : "border-white/10 text-slate-400 h-7"} data-testid={`rto-tab-${id}`}>{l}</Button>)}
        <select value={courier} onChange={(e) => setCourier(e.target.value)} className="h-8 rounded-md bg-[#0f1219] border border-white/10 text-slate-300 text-xs px-2" data-testid="rto-courier-filter">
          <option value="">All couriers</option>
          {(data?.couriers || []).map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
        <Input value={product} onChange={(e) => setProduct(e.target.value)} placeholder="Product…" className="h-8 w-36 bg-[#0f1219] border-white/10 text-xs" data-testid="rto-product-filter" />
      </div>
      <div className="overflow-x-auto max-h-[520px]"><Table>
        <TableHeader className="sticky top-0 bg-[#141821] z-10"><TableRow className="border-white/5 hover:bg-transparent">
          {["Order ID", "Order Date", "Order Value", "Qty", "Shipment ID", "AWB", "Courier", "RTO Status", "Fwd Freight", "RTO Freight", "VAS", "Other (COD)", "Taxes", "Total RTO Cost", "RTO Date"].map((h) => <TableHead key={h} className="text-slate-400 whitespace-nowrap text-xs">{h}</TableHead>)}
        </TableRow></TableHeader>
        <TableBody>
          {rows.length === 0 ? <TableRow><TableCell colSpan={15} className="h-16 text-center text-slate-500">No RTO shipments</TableCell></TableRow>
            : rows.map((r, i) => (
              <TableRow key={i} className="border-white/5 text-xs">
                <TableCell className="text-slate-200">{r.order_id}{!r.matched && <span className="ml-1 text-[10px] text-amber-400/70">(unmatched)</span>}</TableCell>
                <TableCell className="text-slate-400">{r.order_date}</TableCell>
                <TableCell className="tabular-nums">{r.order_value === null ? <span className="text-slate-600 italic">N/A</span> : inr(r.order_value)}</TableCell>
                <TableCell className="tabular-nums">{r.quantity}</TableCell>
                <TableCell className="text-slate-500">{r.shipment_id}</TableCell>
                <TableCell className="text-slate-500">{r.awb || "—"}</TableCell>
                <TableCell className="text-slate-300">{r.courier}</TableCell>
                <TableCell><Badge variant="outline" className="bg-red-500/15 text-red-200 border-red-500/25 text-[10px]">{r.rto_status}</Badge></TableCell>
                <TableCell className="tabular-nums">{dash(r.forward_freight)}</TableCell>
                <TableCell className="tabular-nums text-red-300">{dash(r.rto_freight)}</TableCell>
                <TableCell className="text-slate-600 italic">N/A</TableCell>
                <TableCell className="tabular-nums text-slate-400">{dash(r.other_charges)}</TableCell>
                <TableCell className="text-slate-600 italic">N/A</TableCell>
                <TableCell className="tabular-nums font-semibold text-amber-300">{dash(r.total_rto_cost)}</TableCell>
                <TableCell className="text-slate-400">{r.rto_date || "—"}</TableCell>
              </TableRow>
            ))}
        </TableBody>
      </Table></div>
      {data?.note && <p className="text-[11px] text-slate-500 px-4 py-2 border-t border-white/5">{data.note}</p>}
    </Card>
  );
}

export default function BusinessDashboard() {
  const [range, setRange] = useState("all");
  const [cs, setCs] = useState(""); const [ce, setCe] = useState("");
  const [start, end] = useMemo(() => toDates(range, cs, ce), [range, cs, ce]);
  const { data, isLoading } = useQuery({ queryKey: ["dashboard", start, end], queryFn: async () => (await api.get("/dashboard", { params: { start, end } })).data });
  const { data: st } = useQuery({ queryKey: ["sr-status"], queryFn: async () => (await api.get("/shiprocket/status")).data });

  const [rtoCourier, setRtoCourier] = useState("");
  const [rtoStatusF, setRtoStatusF] = useState("all");
  const [rtoProduct, setRtoProduct] = useState("");
  const { data: rtoTable } = useQuery({ queryKey: ["rto-table", start, end, rtoCourier, rtoStatusF, rtoProduct], queryFn: async () => (await api.get("/dashboard/rto-table", { params: { start, end, courier: rtoCourier || undefined, rto_status: rtoStatusF, product: rtoProduct || undefined } })).data });
  const { data: billing } = useQuery({ queryKey: ["sr-billing"], queryFn: async () => (await api.get("/shiprocket/billing-status")).data });
  const { data: recon } = useQuery({ queryKey: ["sr-recon"], queryFn: async () => (await api.get("/dashboard/reconciliation")).data });
  const { data: pop } = useQuery({ queryKey: ["biz-pop", start, end], queryFn: async () => (await api.get("/recon/population/summary", { params: { start, end } })).data });

  // ---- ONE-BUTTON "SYNC ALL DATA" — production reconciliation across every integration ----
  const qc = useQueryClient();
  const [syncing, setSyncing] = useState(false);
  const { data: syncState } = useQuery({
    queryKey: ["sync-all-progress"],
    queryFn: async () => (await api.get("/sync/all/progress")).data,
    refetchInterval: (q) => ((syncing || q?.state?.data?.running) ? 1500 : false),
  });
  useEffect(() => {
    // If a server-side sync is running from a previous trigger, reflect that in local state
    if (!syncing && syncState?.running) setSyncing(true);
    if (syncing && syncState?.finished) {
      setSyncing(false);
      qc.invalidateQueries();   // refresh EVERY dashboard/panel with the freshly-synced data
      const s = syncState.status;
      (s === "success" ? toast.success : s === "partial" ? toast.warning : toast.error)(syncState.summary || "Sync finished");
    }
  }, [syncing, syncState?.finished]);
  const syncAll = useMutation({
    mutationFn: async () => (await api.post("/sync/all")).data,
    onSuccess: () => { setSyncing(true); toast.message("SYNC ALL started — fetching, reconciling & recalculating…"); },
    onError: (e) => toast.error(e.response?.data?.detail || "Could not start sync"),
  });
  const STEP_ICON = { success: <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />, failed: <XCircle className="h-3.5 w-3.5 text-red-400" />, reauth_required: <TriangleAlert className="h-3.5 w-3.5 text-amber-400" />, stale: <TriangleAlert className="h-3.5 w-3.5 text-amber-400" />, running: <Loader2 className="h-3.5 w-3.5 text-blue-400 animate-spin" />, skipped: <Clock className="h-3.5 w-3.5 text-slate-500" />, pending: <Clock className="h-3.5 w-3.5 text-slate-600" /> };

  const k = data?.kpis || {}; const rto = data?.rto || {}; const series = data?.series || []; const sc = data?.shipment_cost || {};
  const has = data?.has_orders;

  return (
    <div className="space-y-5" data-testid="business-dashboard">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div><h2 className="text-2xl font-semibold tracking-tight">Business Dashboard</h2><p className="text-xs text-slate-500 mt-0.5">{start} → {end} · Shiprocket — single source of truth</p></div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Button size="sm" onClick={() => syncAll.mutate()} disabled={syncing || syncAll.isPending} className="bg-emerald-500 text-black hover:bg-emerald-400 font-medium" data-testid="sync-all-btn">
            {syncing ? <Loader2 className="h-4 w-4 mr-1.5 animate-spin" /> : <RefreshCw className="h-4 w-4 mr-1.5" />}{syncing ? "Syncing…" : "Sync All Data"}
          </Button>
          {RANGES.map(([id, l]) => <Button key={id} size="sm" variant={range === id ? "default" : "outline"} data-testid={`range-${id}`} onClick={() => setRange(id)} className={range === id ? "bg-amber-400 text-black hover:bg-amber-300" : "border-white/10 text-slate-300"}>{l}</Button>)}
          {range === "custom" && (<><Input type="date" value={cs} onChange={(e) => setCs(e.target.value)} className="w-36 h-9 bg-[#141821] border-white/10" data-testid="range-custom-start" /><Input type="date" value={ce} onChange={(e) => setCe(e.target.value)} className="w-36 h-9 bg-[#141821] border-white/10" data-testid="range-custom-end" /></>)}
        </div>
      </div>

      {(syncing || syncState?.running || (syncState?.finished && syncState?.components)) && (
        <Card className="bg-[#141821] border-white/5 p-4" data-testid="sync-all-pipeline">
          <div className="flex items-center justify-between mb-2">
            <p className="text-sm font-medium text-slate-200">Sync Pipeline</p>
            <span className={`text-xs ${syncState?.status === "failed" ? "text-red-400" : syncState?.status === "partial" ? "text-amber-400" : "text-slate-400"}`}>{syncState?.summary || "Running…"}</span>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-x-4 gap-y-1.5">
            {(syncState?.steps || []).map((st) => {
              const c = (syncState?.components || {})[st.key] || { status: "pending" };
              return (
                <div key={st.key} className="flex items-center gap-2 text-xs" data-testid={`sync-step-${st.key}`} title={c.message || ""}>
                  {STEP_ICON[c.status] || STEP_ICON.pending}
                  <span className="text-slate-300 truncate">{st.label}</span>
                  {c.status === "reauth_required" && <span className="text-amber-400 text-[10px]">reconnect</span>}
                  {c.status === "stale" && <span className="text-amber-400 text-[10px]">stale</span>}
                </div>
              );
            })}
          </div>
        </Card>
      )}

      {!isLoading && !data?.shiprocket_connected && (
        <div className="flex items-start gap-2 rounded-lg border border-amber-500/20 bg-amber-500/[0.06] px-4 py-3 text-sm text-amber-200" data-testid="sr-notice"><Info className="h-4 w-4 mt-0.5 shrink-0" /><span>Shiprocket isn't connected — metrics show N/A. Connect it from the Shiprocket page.</span></div>
      )}

      {isLoading ? <div className="grid place-items-center h-64 text-slate-400"><Loader2 className="h-6 w-6 animate-spin" /></div> : (
        <>
          {/* EXECUTIVE */}
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3" data-testid="exec-grid">
            <Stat l="Shipped Orders" v={cnt(pop?.population?.shipped_orders ?? k.total_orders)} accent testid="kpi-total_orders" />
            <Stat l="Quantity Sold" v={cnt(k.total_quantity)} testid="kpi-total_quantity" />
            <Stat l="Net Revenue" v={money(k.net_revenue)} accent testid="kpi-net_revenue" />
            <Stat l="Money Received" v={money(k.money_received)} accent testid="kpi-money_received" />
            <Stat l="To Be Received" v={money(k.money_to_be_received)} accent testid="kpi-money_to_be_received" />
            <Stat l="Total Shipping Cost" v={money(k.total_shipping)} na={!data?.shipping_available} testid="kpi-total_shipping" />
            <Stat l="RTO Shipping" v={money(k.rto_charge)} na={!data?.shipping_available} testid="kpi-rto_charge" />
            <Stat l="RTO Rate (of shipped)" v={pop?.population?.shipped_orders ? `${((pop.population.rto_orders / pop.population.shipped_orders) * 100).toFixed(1)}%` : (has ? `${(rto.rate || 0).toFixed(1)}%` : NA)} accent testid="kpi-rto_rate" />
            <Stat l="AOV (Shipped)" v={pop?.population?.shipped_orders ? money((pop.sales.shipped_sales || 0) / pop.population.shipped_orders) : money(k.aov)} testid="kpi-aov" />
            <Stat l="Delivered % (of shipped)" v={pop?.population?.shipped_orders ? `${((pop.population.delivered_orders / pop.population.shipped_orders) * 100).toFixed(1)}%` : NA} testid="kpi-delivered_pct" />
          </div>

          {/* AUTHORITATIVE Shiprocket shipment population — full dataset, not just matched orders */}
          {pop?.population && (
            <>
              <H>Shiprocket Order Population — full shipment dataset (authoritative)</H>
              <p className="text-xs text-slate-500 flex items-start gap-1.5"><Info className="h-3.5 w-3.5 mt-0.5 shrink-0" /> Based on ALL <b className="text-slate-300 mx-1">{cnt(pop.population.total_shipments)}</b> Shiprocket shipments (matched + unmatched). Unmatched shipments are counted, never dropped. RTO orders were shipped, so they remain in Shipped. Shipment-date basis.</p>
              <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-3" data-testid="biz-pop-grid">
                <Stat l="Total Shipments" v={cnt(pop.population.total_shipments)} accent testid="pop-total" />
                <Stat l="Shipped Orders" v={cnt(pop.population.shipped_orders)} accent testid="pop-shipped" />
                <Stat l="Delivered Orders" v={cnt(pop.population.delivered_orders)} testid="pop-delivered" />
                <Stat l="RTO Orders" v={cnt(pop.population.rto_orders)} testid="pop-rto" />
                <Stat l="Cancelled Before Dispatch" v={cnt(pop.population.cancelled_before_dispatch)} testid="pop-cancelled" />
                <Stat l="Unshipped / Pending" v={cnt(pop.population.unshipped_pending)} testid="pop-pending" />
                <Stat l="Unmatched Shipments" v={cnt(pop.population.unmatched_shipments)} testid="pop-unmatched" />
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                <Stat l="Shipped Sales" v={money(pop.sales.shipped_sales)} accent testid="pop-shipped-sales" />
                <Stat l="Delivered Sales" v={money(pop.sales.delivered_sales)} testid="pop-delivered-sales" />
                <Stat l="RTO Sales" v={money(pop.sales.rto_sales)} testid="pop-rto-sales" />
                <Stat l="Cancelled Sales" v={money(pop.sales.cancelled_sales)} testid="pop-cancelled-sales" />
              </div>
              <p className="text-xs text-amber-300/90 flex items-start gap-1.5" data-testid="pop-dq"><TriangleAlert className="h-3.5 w-3.5 mt-0.5 shrink-0" /> Data Quality: {cnt(pop.data_quality.shipped_with_financial_value)} of {cnt(pop.data_quality.shipped_orders)} shipped orders have commercial value ({money(pop.data_quality.shipped_sales_value_available)}); <b className="mx-1">{cnt(pop.data_quality.shipped_financial_value_unavailable)}</b> flagged "Shipped — Financial Value Unavailable" (unmatched), counted but value pending. See Order Reconciliation for details.</p>
            </>
          )}

          {/* CHARTS */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <OneChart title="Net revenue trend" data={series} dataKey="net_revenue" color="#34d399" money />
            <OneChart title="Orders trend" data={series} dataKey="orders" color="#60a5fa" type="bar" />
            <DualChart title="Delivered vs RTO (orders/day)" data={series} keys={[{ k: "delivered", l: "Delivered", c: "#34d399" }, { k: "rto", l: "RTO", c: "#fb7185" }]} />
            <DualChart title="Money received vs pending" data={series} keys={[{ k: "received", l: "Received", c: "#fbbf24" }, { k: "pending", l: "Pending", c: "#a78bfa" }]} />
          </div>

          {/* REVENUE */}
          <H>Revenue</H>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3" data-testid="revenue-grid">
            <Stat l="Gross Revenue" v={money(k.gross_revenue)} accent testid="rev-gross" />
            <Stat l="Total Discounts" v={money(k.total_discounts)} testid="rev-discount" />
            <Stat l="Net Revenue" v={money(k.net_revenue)} accent testid="rev-net" />
            <Stat l="Total Order Value" v={money(k.total_order_value)} testid="rev-order-value" />
            <Stat l="Revenue · Delivered" v={money(k.revenue_delivered)} testid="rev-delivered" />
            <Stat l="Revenue · In Transit" v={money(k.revenue_in_transit)} testid="rev-transit" />
            <Stat l="Revenue · RTO" v={money(k.revenue_rto)} testid="rev-rto" />
            <Stat l="Revenue · Cancelled" v={money(k.revenue_cancelled)} testid="rev-cancelled" />
          </div>

          {/* MONEY FLOW */}
          <H>Money Flow (revenue ≠ money received)</H>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3" data-testid="moneyflow-grid">
            <Stat l="A · Money Received" v={money(k.money_received)} accent testid="mf-received" />
            <Stat l="B · Money To Be Received" v={money(k.money_to_be_received)} accent testid="mf-pending" />
            <Stat l="C · Total Order Value" v={money(k.total_order_value)} testid="mf-total" />
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
            <Stat l="COD Orders" v={cnt(k.cod_orders)} testid="mf-cod-orders" />
            <Stat l="COD Revenue" v={money(k.cod_revenue)} testid="mf-cod-rev" />
            <Stat l="COD Received" v={money(k.cod_received)} testid="mf-cod-recv" />
            <Stat l="COD Pending" v={money(k.cod_pending)} testid="mf-cod-pend" />
            <Stat l="Prepaid Revenue" v={money(k.prepaid_revenue)} testid="mf-prepaid" />
            <Stat l="Settled Amount" v={NA} na testid="mf-settled" />
          </div>
          <p className="text-xs text-slate-500 flex items-center gap-1.5"><Info className="h-3.5 w-3.5" /> Settlement: {data?.settlement_note}</p>

          {/* TOTAL SHIPPING COST */}
          <H>Total Shipping Cost — one authoritative Shiprocket figure</H>
          <p className="text-xs text-slate-500 flex items-start gap-1.5"><Info className="h-3.5 w-3.5 mt-0.5 shrink-0" /> From the full <b className="text-slate-300 mx-1">{cnt(sc.total_shipments)}</b>-shipment dataset (Shiprocket /shipments API) — {cnt(sc.matched_shipments)} matched to orders, {cnt(sc.unmatched_shipments)} unmatched (still counted). <b className="text-slate-300 mx-1">Total = Forward + RTO</b>; COD is a collection fee shown separately (NOT in the total or profit). Same figures power the Financial Dashboard &amp; Contribution/Net Profit. Shipment Date basis.</p>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3" data-testid="shipment-cost-grid">
            <Stat l="Total Shipping Cost (Fwd + RTO)" v={money(sc.total_actual_shipment_cost)} accent big testid="sc-total" />
            <Stat l="Forward Shipping" v={money(sc.total_forward_freight)} testid="sc-forward" />
            <Stat l="RTO Shipping (return leg)" v={money(sc.total_rto_freight)} testid="sc-rto" />
            <Stat l="COD Charges (separate)" v={money(sc.total_cod_charges)} testid="sc-cod" />
            <Stat l="Total Shipments" v={cnt(sc.total_shipments)} testid="sc-count" />
            <Stat l="Forward Shipments" v={cnt(sc.forward_shipments)} testid="sc-fwd-count" />
            <Stat l="RTO Shipments" v={cnt(sc.rto_shipments)} testid="sc-rto-count" />
            <Stat l="Delivered Shipments" v={cnt(sc.delivered_shipments)} testid="sc-delivered-count" />
            <Stat l="Avg Cost / Shipment" v={money(sc.avg_cost_per_shipment)} testid="sc-avg" />
            <Stat l="Avg Forward Freight" v={money(sc.avg_forward_freight)} testid="sc-avg-fwd" />
            <Stat l="Avg RTO Freight" v={money(sc.avg_rto_freight)} testid="sc-avg-rto" />
            <Stat l="NDR / VAS / GST / Adj." v="N/A" na testid="sc-na" />
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <Stat l="Net Revenue After Charges" v={money(k.net_revenue_after_charges)} testid="ship-netafter" />
            <Stat l="Other Operating Expenses" v={money(k.other_operating_expenses)} testid="ship-ooe" />
            <Stat l="Net Margin After Charges" v={money(k.net_margin_after_charges)} accent testid="ship-margin" />
          </div>
          <p className="text-xs text-slate-500">Other Operating Expenses use the single authoritative expense classification (same figure as the Financial Engine) — every genuine business expense that is not inventory, shipping/Meta recharge or an internal transfer. Margin uses only charges attributable to matched orders. NDR, VAS, freight-GST, fuel surcharge & adjustments are not itemised by the Shiprocket API.</p>

          {/* RTO SHIPPING — dedicated */}
          <H>RTO Shipping — the return-leg freight that hits your P&amp;L</H>
          <div className="rounded-xl border border-red-500/25 bg-gradient-to-br from-red-500/[0.10] to-transparent p-5" data-testid="rto-cost-hero">
            <p className="text-[11px] uppercase tracking-wide text-red-300/80">RTO Shipping — return freight ({cnt(rto.total)} RTO shipments)</p>
            <p className="mt-1 text-4xl font-bold tabular-nums text-red-300" data-testid="rto-cost-total">{money(rto.total_rto_cost)}</p>
            <p className="mt-1 text-xs text-slate-400">= Σ RTO return freight (charges.charged_weight_amount_rto). This is the RTO Shipping line used in Contribution Profit. The forward leg of these shipments is already inside Total Forward Shipping (never double-counted).</p>
            <p className="mt-1 text-[11px] text-slate-500">Analytics only — round-trip cost of RTO shipments (forward + return): <b className="text-slate-300">{money(rto.round_trip_cost)}</b> (not used in profit).</p>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3" data-testid="rto-cost-grid">
            <Stat l="Total RTO Shipments" v={cnt(rto.total)} testid="rc-count" />
            <Stat l="RTO Rate" v={rto.total !== undefined ? `${(rto.rate || 0).toFixed(1)}%` : NA} accent testid="rc-rate" />
            <Stat l="RTO Order Value" v={money(rto.order_value)} testid="rc-order-value" />
            <Stat l="Fwd Freight on RTO (analytics)" v={money(rto.forward_freight)} testid="rc-forward" />
            <Stat l="RTO Return Freight" v={money(rto.rto_freight)} testid="rc-return" />
            <Stat l="COD Fee on RTO" v={money(rto.cod_charges)} testid="rc-cod" />
            <Stat l="VAS on RTO" v="N/A" na testid="rc-vas" />
            <Stat l="Taxes on RTO" v="N/A" na testid="rc-tax" />
            <Stat l="RTO Shipping (P&L)" v={money(rto.total_rto_cost)} accent testid="rc-total" />
            <Stat l="Round-trip Cost (analytics)" v={money(rto.round_trip_cost)} testid="rc-avg" />
          </div>
          <p className="text-xs text-slate-500">Actual charges from Shiprocket /shipments for all {cnt(rto.charge_coverage_of)} RTO shipments ({cnt(rto.charge_coverage)} with billing data). Forward freight &amp; RTO return freight are separate fields — no double counting.</p>

          {/* SHIPPING RECONCILIATION */}
          {data?.shipping_reconciliation && (
            <>
              <H>Shiprocket Shipping Reconciliation</H>
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3" data-testid="ship-recon-grid">
                <Stat l="Total Shipping Cost" v={money(data.shipping_reconciliation.total_shipping_cost)} accent testid="sr-total" />
                <Stat l="Forward Shipping" v={money(data.shipping_reconciliation.forward_shipping_cost)} testid="sr-forward" />
                <Stat l="RTO Shipping" v={money(data.shipping_reconciliation.rto_shipping_cost)} testid="sr-rto" />
                <Stat l="Difference / Unreconciled" v={money(data.shipping_reconciliation.difference_unreconciled)} testid="sr-diff" />
                <Stat l="Shipments Included" v={cnt(data.shipping_reconciliation.shipments_included)} testid="sr-ships" />
                <Stat l="RTO Shipments" v={cnt(data.shipping_reconciliation.rto_shipments_included)} testid="sr-rtoships" />
                <Stat l="COD (excluded from total)" v={money(data.shipping_reconciliation.cod_charges_excluded)} testid="sr-cod" />
                <Stat l="Missing Freight Data" v={cnt(data.shipping_reconciliation.shipments_missing_charges)} na={!!data.shipping_reconciliation.shipments_missing_charges} testid="sr-missing" />
              </div>
              <p className="text-xs text-slate-500 flex items-start gap-1.5"><Info className="h-3.5 w-3.5 mt-0.5 shrink-0" /> {data.shipping_reconciliation.relationship} Date basis: {data.shipping_reconciliation.date_basis}. {data.shipping_reconciliation.reconciled ? "✓ Total = Forward + RTO (reconciled)." : "⚠ Not reconciled — see warnings."} Recharges/wallet top-ups excluded (cash movements, never shipping cost).</p>
              {(data.shipping_reconciliation.warnings || []).map((w, i) => (
                <p key={i} className="text-xs text-amber-300 flex items-start gap-1.5"><Info className="h-3.5 w-3.5 mt-0.5 shrink-0" />{w.message}</p>
              ))}
            </>
          )}

          {/* RTO COST TABLE */}
          <RtoCostTable data={rtoTable} courier={rtoCourier} setCourier={setRtoCourier} statusF={rtoStatusF} setStatusF={setRtoStatusF} product={rtoProduct} setProduct={setRtoProduct} />

          {/* RTO ALERTS */}
          {(data?.alerts || []).length > 0 && (
            <div className="rounded-lg border border-red-500/25 bg-red-500/[0.07] px-4 py-3" data-testid="rto-alerts">
              <p className="text-sm font-medium text-red-200 flex items-center gap-1.5"><TriangleAlert className="h-4 w-4" /> High-RTO alerts (RTO ≥ {data.rto_threshold}%)</p>
              <div className="mt-2 flex flex-wrap gap-2">
                {data.alerts.map((a, i) => <Badge key={i} variant="outline" className="bg-red-500/15 text-red-200 border-red-500/25">{a.type}: {a.name} — {a.rto_pct}% ({a.orders} orders)</Badge>)}
              </div>
            </div>
          )}

          {/* RTO */}
          <H>RTO Analytics</H>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3" data-testid="rto-grid">
            <Stat l="Total Orders" v={cnt(k.total_orders)} testid="rto-total-orders" />
            <Stat l="Total RTO" v={has ? num(rto.total) : NA} testid="rto-total" />
            <Stat l="RTO Rate" v={has ? `${(rto.rate || 0).toFixed(1)}%` : NA} accent testid="rto-rate" />
            <Stat l="RTO Initiated" v={has ? num(rto.initiated) : NA} testid="rto-init" />
            <Stat l="RTO In Transit" v={has ? num(rto.in_transit) : NA} testid="rto-transit" />
            <Stat l="RTO Received" v={has ? num(rto.received) : NA} testid="rto-received" />
          </div>
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <OneChart title="RTO orders per day" data={series} dataKey="rto" color="#fb7185" type="bar" />
            <MiniTable title="RTO by order value" testid="rto-by-value" cols={[{ k: "range", l: "Value Range" }, { k: "rto", l: "RTO Orders", render: (v) => num(v) }]} rows={rto.by_value} />
          </div>
          <MiniTable title="RTO by courier" testid="rto-by-courier" cols={[{ k: "courier", l: "Courier" }, { k: "rto", l: "RTO Orders", render: (v) => num(v) }]} rows={rto.by_courier} empty="No RTO in range" />

          {/* COURIER */}
          <H>Courier Performance</H>
          <MiniTable title="Couriers" testid="courier-table" empty="No orders" rows={data?.couriers} cols={[
            { k: "courier", l: "Courier" }, { k: "orders", l: "Orders", render: (v) => num(v) },
            { k: "delivered", l: "Delivered", render: (v) => num(v) }, { k: "rto", l: "RTO", render: (v) => num(v) },
            { k: "rto_pct", l: "RTO %", render: (v) => `${v}%` }, { k: "delivery_pct", l: "Delivery %", render: (v) => `${v}%` },
            { k: "revenue", l: "Net Revenue", render: (v) => inr(v) },
            { k: "avg_forward", l: "Avg Fwd Freight", render: (v) => (v === null || v === undefined ? <span className="text-slate-600 italic">N/A</span> : inr(v)) },
            { k: "total_shipping", l: "Logistics Cost", render: (v) => (v === null || v === undefined ? <span className="text-slate-600 italic">N/A</span> : inr(v)) },
          ]} />

          {/* PRODUCTS */}
          <H>Product Analytics</H>
          <MiniTable title="Products" testid="product-table" empty="No product data" rows={data?.products} cols={[
            { k: "product", l: "Product" }, { k: "units", l: "Units", render: (v) => num(v) },
            { k: "orders", l: "Orders", render: (v) => num(v) }, { k: "revenue", l: "Revenue", render: (v) => inr(v) },
            { k: "aov", l: "AOV", render: (v) => inr(v) }, { k: "delivered", l: "Delivered", render: (v) => num(v) },
            { k: "rto", l: "RTO", render: (v) => num(v) }, { k: "rto_pct", l: "RTO %", render: (v) => `${v}%` },
          ]} />

          {/* RECONCILIATION */}
          <H>Reconciliation — Dashboard vs Live Shiprocket</H>
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <Card className="bg-[#141821] border-white/5 overflow-hidden" data-testid="reconciliation-table">
              {!recon ? <div className="p-6 flex items-center gap-2 text-slate-400 text-sm"><Loader2 className="h-4 w-4 animate-spin" /> Fetching live counts from Shiprocket…</div> : (
              <>
              <div className="overflow-x-auto"><Table>
                <TableHeader><TableRow className="border-white/5 hover:bg-transparent">{["Metric", "Shiprocket (live)", "Dashboard", "Difference"].map((h) => <TableHead key={h} className="text-slate-400">{h}</TableHead>)}</TableRow></TableHeader>
                <TableBody>
                  {[["Orders", recon?.orders], ["Shipments", recon?.shipments], ["RTO shipments", recon?.rto], ["Shipments w/ actual charges", recon?.charges]].map(([label, r]) => (
                    <TableRow key={label} className="border-white/5">
                      <TableCell className="text-slate-200">{label}</TableCell>
                      <TableCell className="tabular-nums text-slate-100">{cnt(r?.shiprocket)}</TableCell>
                      <TableCell className="tabular-nums text-slate-100">{cnt(r?.dashboard)}</TableCell>
                      <TableCell className={`tabular-nums ${r?.difference ? "text-amber-300" : "text-emerald-400"}`}>{r?.difference === 0 ? "✓ match" : cnt(r?.difference)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table></div>
              <div className="px-4 py-2 border-t border-white/5 text-[11px] text-slate-500">
                {recon?.matching?.note} · Matched {cnt(recon?.matching?.matched_to_orders)}/{cnt(recon?.matching?.total_shipments)} shipments.
              </div>
              </>
              )}
            </Card>
            <Card className="bg-[#141821] border-white/5 p-4" data-testid="financial-summary">
              <p className="text-sm font-medium text-slate-200 mb-3">Financial reconciliation status</p>
              <div className="space-y-2 text-sm text-slate-400">
                <p>Shiprocket wallet balance: <span className="text-emerald-300 font-medium">{money(recon?.wallet_balance ?? billing?.wallet_balance)}</span></p>
                <p>Weight discrepancies (billing): <span className="text-slate-200">{cnt(billing?.discrepancy_count)}</span> {billing?.discrepancy_count === 0 && <span className="text-slate-500">(none active)</span>}</p>
                <p>Statement/passbook ledger API: <span className="text-amber-300">{billing?.statement_ledger_available ? "available" : "not exposed"}</span></p>
                <p className="text-xs text-slate-500 border-t border-white/5 pt-2 flex items-start gap-1.5"><Info className="h-3.5 w-3.5 mt-0.5 shrink-0" />{recon?.financial_note}</p>
              </div>
            </Card>
          </div>

          {/* FINANCIAL SOURCE MAP */}
          <H>Financial Data Source Map</H>
          <Card className="bg-[#141821] border-white/5 overflow-hidden" data-testid="source-map-table">
            <div className="overflow-x-auto"><Table>
              <TableHeader><TableRow className="border-white/5 hover:bg-transparent">{["Field", "Source (API / field)", "Status", "Note"].map((h) => <TableHead key={h} className="text-slate-400 whitespace-nowrap">{h}</TableHead>)}</TableRow></TableHeader>
              <TableBody>
                {(billing?.source_map || []).map((r, i) => {
                  const ok = r.status === "AVAILABLE";
                  const partial = r.status.includes("ONLY");
                  return (
                    <TableRow key={i} className="border-white/5 text-xs align-top">
                      <TableCell className="text-slate-200 whitespace-nowrap font-medium">{r.field}</TableCell>
                      <TableCell className="text-slate-400 font-mono text-[11px]">{r.source}</TableCell>
                      <TableCell><Badge variant="outline" className={ok ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/25" : partial ? "bg-amber-500/15 text-amber-300 border-amber-500/25" : "bg-slate-500/15 text-slate-400 border-slate-500/25"}>{r.status}</Badge></TableCell>
                      <TableCell className="text-slate-500 max-w-md whitespace-normal">{r.note}</TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table></div>
          </Card>

          {/* FULFILMENT + SYNC */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <MiniTable title="Fulfilment breakdown" testid="fulfilment-table" rows={data?.fulfilment} cols={[
              { k: "label", l: "Status" }, { k: "count", l: "Orders", render: (v) => num(v) }, { k: "pct", l: "% of total", render: (v) => `${v}%` },
            ]} />
            <Card className="bg-[#141821] border-white/5 p-4" data-testid="sync-status">
              <p className="text-sm font-medium text-slate-200 mb-3">Sync Status</p>
              <div className="space-y-1.5 text-sm text-slate-400">
                <p>API connection: <span className={st?.status === "connected" ? "text-emerald-400" : "text-red-400"}>{st?.status || "unknown"}</span></p>
                <p>Orders imported: <span className="text-slate-200">{num(st?.order_count)}</span></p>
                <p>Last sync: <span className="text-slate-200">{st?.last_synced_at_ist || "never"}</span></p>
                {st?.last_sync_log && <p>Last run: <span className="text-slate-200">{st.last_sync_log.status}</span> — {num(st.last_sync_log.records_created)} new, {num(st.last_sync_log.records_updated)} updated, {num(st.last_sync_log.records_failed)} errors</p>}
                <p>Last webhook: <span className="text-slate-200">{st?.last_webhook_at || "none yet"}</span></p>
                {st?.sync?.running && <p className="text-amber-300">Sync in progress: {st.sync.message}</p>}
              </div>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
