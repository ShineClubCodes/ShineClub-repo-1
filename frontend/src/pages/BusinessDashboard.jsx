import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import api from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ResponsiveContainer, AreaChart, Area, BarChart, Bar, LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, Legend } from "recharts";
import { Loader2, Info, TriangleAlert } from "lucide-react";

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

function Stat({ l, v, accent, na, testid }) {
  const isNa = v === NA || na;
  return (
    <Card data-testid={testid} className={`p-4 border-white/5 ${accent && !isNa ? "bg-amber-400/[0.06]" : "bg-[#141821]"}`}>
      <p className="text-[11px] uppercase tracking-wide text-slate-500">{l}</p>
      <p className={`mt-1.5 text-lg font-semibold tabular-nums ${isNa ? "text-slate-600 italic text-sm" : accent ? "text-amber-300" : "text-slate-100"}`}>{v}</p>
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

export default function BusinessDashboard() {
  const [range, setRange] = useState("all");
  const [cs, setCs] = useState(""); const [ce, setCe] = useState("");
  const [start, end] = useMemo(() => toDates(range, cs, ce), [range, cs, ce]);
  const { data, isLoading } = useQuery({ queryKey: ["dashboard", start, end], queryFn: async () => (await api.get("/dashboard", { params: { start, end } })).data });
  const { data: st } = useQuery({ queryKey: ["sr-status"], queryFn: async () => (await api.get("/shiprocket/status")).data });

  const k = data?.kpis || {}; const rto = data?.rto || {}; const series = data?.series || [];
  const has = data?.has_orders;

  return (
    <div className="space-y-5" data-testid="business-dashboard">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div><h2 className="text-2xl font-semibold tracking-tight">Business Dashboard</h2><p className="text-xs text-slate-500 mt-0.5">{start} → {end} · Shiprocket — single source of truth</p></div>
        <div className="flex flex-wrap items-center gap-1.5">
          {RANGES.map(([id, l]) => <Button key={id} size="sm" variant={range === id ? "default" : "outline"} data-testid={`range-${id}`} onClick={() => setRange(id)} className={range === id ? "bg-amber-400 text-black hover:bg-amber-300" : "border-white/10 text-slate-300"}>{l}</Button>)}
          {range === "custom" && (<><Input type="date" value={cs} onChange={(e) => setCs(e.target.value)} className="w-36 h-9 bg-[#141821] border-white/10" data-testid="range-custom-start" /><Input type="date" value={ce} onChange={(e) => setCe(e.target.value)} className="w-36 h-9 bg-[#141821] border-white/10" data-testid="range-custom-end" /></>)}
        </div>
      </div>

      {!isLoading && !data?.shiprocket_connected && (
        <div className="flex items-start gap-2 rounded-lg border border-amber-500/20 bg-amber-500/[0.06] px-4 py-3 text-sm text-amber-200" data-testid="sr-notice"><Info className="h-4 w-4 mt-0.5 shrink-0" /><span>Shiprocket isn't connected — metrics show N/A. Connect it from the Shiprocket page.</span></div>
      )}

      {isLoading ? <div className="grid place-items-center h-64 text-slate-400"><Loader2 className="h-6 w-6 animate-spin" /></div> : (
        <>
          {/* EXECUTIVE */}
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3" data-testid="exec-grid">
            <Stat l="Total Orders" v={cnt(k.total_orders)} testid="kpi-total_orders" />
            <Stat l="Quantity Sold" v={cnt(k.total_quantity)} testid="kpi-total_quantity" />
            <Stat l="Net Revenue" v={money(k.net_revenue)} accent testid="kpi-net_revenue" />
            <Stat l="Money Received" v={money(k.money_received)} accent testid="kpi-money_received" />
            <Stat l="To Be Received" v={money(k.money_to_be_received)} accent testid="kpi-money_to_be_received" />
            <Stat l="Total Shipping Cost" v={money(k.total_shipping)} na={!data?.shipping_available} testid="kpi-total_shipping" />
            <Stat l="Total RTO Cost" v={money(k.rto_charge)} na={!data?.shipping_available} testid="kpi-rto_charge" />
            <Stat l="RTO Rate" v={has ? `${(rto.rate || 0).toFixed(1)}%` : NA} accent testid="kpi-rto_rate" />
            <Stat l="Avg Order Value" v={money(k.aov)} testid="kpi-aov" />
            <Stat l="Avg Quantity" v={has ? (k.avg_quantity ?? NA) : NA} testid="kpi-avg_quantity" />
          </div>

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

          {/* SHIPPING */}
          <H>Shipping Cost</H>
          {!data?.shipping_available && (
            <div className="flex items-start gap-2 rounded-lg border border-slate-500/20 bg-slate-500/[0.06] px-4 py-3 text-sm text-slate-300" data-testid="shipping-note"><TriangleAlert className="h-4 w-4 mt-0.5 shrink-0 text-amber-400" /><span>{data?.shipping_note}</span></div>
          )}
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3" data-testid="shipping-grid">
            <Stat l="Forward Shipping" v={money(k.forward_shipping)} na={!data?.shipping_available} testid="ship-forward" />
            <Stat l="RTO Shipping" v={money(k.rto_charge)} na={!data?.shipping_available} testid="ship-rto" />
            <Stat l="Total Shipping" v={money(k.total_shipping)} na={!data?.shipping_available} testid="ship-total" />
            <Stat l="COD Charges" v={money(k.cod_charges)} na={!data?.shipping_available} testid="ship-cod" />
            <Stat l="Net Rev After Charges" v={money(k.net_revenue_after_charges)} na={!data?.shipping_available} testid="ship-netafter" />
            <Stat l="Net Margin After Charges" v={money(k.net_margin_after_charges)} accent testid="ship-margin" />
          </div>
          <p className="text-xs text-slate-500">Net Margin After Charges = Net Revenue − Shipping − Expenses (excludes product COGS/ads — not true profit).</p>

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
            { k: "avg_forward", l: "Avg Fwd Ship", render: () => <span className="text-slate-600 italic">N/A</span> },
          ]} />

          {/* PRODUCTS */}
          <H>Product Analytics</H>
          <MiniTable title="Products" testid="product-table" empty="No product data" rows={data?.products} cols={[
            { k: "product", l: "Product" }, { k: "units", l: "Units", render: (v) => num(v) },
            { k: "orders", l: "Orders", render: (v) => num(v) }, { k: "revenue", l: "Revenue", render: (v) => inr(v) },
            { k: "aov", l: "AOV", render: (v) => inr(v) }, { k: "delivered", l: "Delivered", render: (v) => num(v) },
            { k: "rto", l: "RTO", render: (v) => num(v) }, { k: "rto_pct", l: "RTO %", render: (v) => `${v}%` },
          ]} />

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
