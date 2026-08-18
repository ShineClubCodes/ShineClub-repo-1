import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import api from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ResponsiveContainer, AreaChart, Area, BarChart, Bar, LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip } from "recharts";
import { Loader2, Info } from "lucide-react";

const inr = (n) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n || 0);
const num = (n) => new Intl.NumberFormat("en-IN").format(n || 0);
const fmt = (v, f) => (v === null || v === undefined ? "Not recorded" : f(v));

const SALES = [
  { k: "total_orders", l: "Total Orders", f: num },
  { k: "total_quantity", l: "Total Quantity", f: num },
  { k: "gross_revenue", l: "Gross Revenue", f: inr, accent: true },
  { k: "total_discounts", l: "Total Discounts", f: inr },
  { k: "net_revenue", l: "Net Revenue", f: inr, accent: true },
  { k: "total_expenses", l: "Total Expenses", f: inr },
  { k: "net_profit", l: "Net Profit", f: inr, accent: true },
  { k: "aov", l: "Avg Order Value", f: inr },
  { k: "ad_spend", l: "Ad Spend", f: inr },
  { k: "shipping_cost", l: "Shipping Cost", f: inr },
];
const CHARTS = [
  { k: "net_revenue", l: "Net revenue by day", type: "area", color: "#34d399", money: true },
  { k: "orders", l: "Orders by day", type: "bar", color: "#60a5fa" },
  { k: "rto", l: "RTO orders by day", type: "bar", color: "#fb7185" },
  { k: "profit", l: "Profit by day", type: "area", color: "#22d3ee", money: true },
];
const RANGES = [["today", "Today"], ["yesterday", "Yesterday"], ["last_7", "Last 7"], ["last_30", "Last 30"], ["this_month", "This month"], ["last_month", "Last month"], ["all", "All time"], ["custom", "Custom"]];

const iso = (d) => d.toISOString().slice(0, 10);
function toDates(id, cs, ce) {
  const now = new Date(); const t = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  if (id === "today") return [iso(t), iso(t)];
  if (id === "yesterday") { const y = new Date(t); y.setDate(t.getDate() - 1); return [iso(y), iso(y)]; }
  if (id === "last_7") { const s = new Date(t); s.setDate(t.getDate() - 6); return [iso(s), iso(t)]; }
  if (id === "last_30") { const s = new Date(t); s.setDate(t.getDate() - 29); return [iso(s), iso(t)]; }
  if (id === "this_month") return [iso(new Date(now.getFullYear(), now.getMonth(), 1)), iso(t)];
  if (id === "last_month") return [iso(new Date(now.getFullYear(), now.getMonth() - 1, 1)), iso(new Date(now.getFullYear(), now.getMonth(), 0))];
  if (id === "all") return ["2015-01-01", iso(t)];
  return [cs || iso(t), ce || iso(t)];
}

function Chart({ cfg, data }) {
  const axis = { stroke: "#64748b", fontSize: 11 };
  const tip = { contentStyle: { background: "#0f1219", border: "1px solid #ffffff20", borderRadius: 8, fontSize: 12 } };
  const yf = cfg.money ? (v) => `₹${Math.round(v / 1000)}k` : (v) => v;
  const tf = cfg.money ? inr : num;
  return (
    <Card className="p-4 bg-[#141821] border-white/5" data-testid={`chart-${cfg.k}`}>
      <p className="text-sm font-medium text-slate-200 mb-3">{cfg.l}</p>
      <div className="h-52 min-w-[200px]">
        <ResponsiveContainer width="100%" height="100%" minWidth={200} minHeight={200}>
          {cfg.type === "bar" ? (
            <BarChart data={data} margin={{ top: 5, right: 8, left: 0, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#ffffff10" /><XAxis dataKey="date" {...axis} tickFormatter={(d) => d.slice(5)} /><YAxis {...axis} tickFormatter={yf} width={44} /><Tooltip {...tip} formatter={tf} />
              <Bar dataKey={cfg.k} fill={cfg.color} radius={[3, 3, 0, 0]} />
            </BarChart>
          ) : (
            <AreaChart data={data} margin={{ top: 5, right: 8, left: 0, bottom: 0 }}>
              <defs><linearGradient id={`g-${cfg.k}`} x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor={cfg.color} stopOpacity={0.35} /><stop offset="100%" stopColor={cfg.color} stopOpacity={0} /></linearGradient></defs>
              <CartesianGrid strokeDasharray="3 3" stroke="#ffffff10" /><XAxis dataKey="date" {...axis} tickFormatter={(d) => d.slice(5)} /><YAxis {...axis} tickFormatter={yf} width={44} /><Tooltip {...tip} formatter={tf} />
              <Area type="monotone" dataKey={cfg.k} stroke={cfg.color} strokeWidth={2} fill={`url(#g-${cfg.k})`} />
            </AreaChart>
          )}
        </ResponsiveContainer>
      </div>
    </Card>
  );
}

function StatCard({ l, v, accent, testid }) {
  const nr = v === null || v === undefined;
  return (
    <Card data-testid={testid} className={`p-4 border-white/5 ${accent && !nr ? "bg-amber-400/[0.06]" : "bg-[#141821]"}`}>
      <p className="text-[11px] uppercase tracking-wide text-slate-500">{l}</p>
      <p className={`mt-1.5 text-lg font-semibold tabular-nums ${nr ? "text-slate-600 italic text-sm" : accent ? "text-amber-300" : "text-slate-100"}`}>{v}</p>
    </Card>
  );
}

export default function BusinessDashboard() {
  const [range, setRange] = useState("last_30");
  const [cs, setCs] = useState(""); const [ce, setCe] = useState("");
  const [start, end] = useMemo(() => toDates(range, cs, ce), [range, cs, ce]);
  const [grp, setGrp] = useState("day");
  const { data, isLoading } = useQuery({ queryKey: ["dashboard", start, end], queryFn: async () => (await api.get("/dashboard", { params: { start, end } })).data });
  const { data: costs } = useQuery({ queryKey: ["costs", grp, start, end], queryFn: async () => (await api.get("/dashboard/costs", { params: { group: grp, start, end } })).data });

  const k = data?.kpis || {}; const ful = data?.fulfilment || {}; const rto = data?.rto || {};
  const series = data?.series || []; const t = data?.tables || {};

  return (
    <div className="space-y-6" data-testid="business-dashboard">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight">Business Dashboard</h2>
          <p className="text-xs text-slate-500 mt-0.5">{start} → {end} · Shiprocket live data</p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {RANGES.map(([id, l]) => (
            <Button key={id} size="sm" variant={range === id ? "default" : "outline"} data-testid={`range-${id}`} onClick={() => setRange(id)} className={range === id ? "bg-amber-400 text-black hover:bg-amber-300" : "border-white/10 text-slate-300"}>{l}</Button>
          ))}
          {range === "custom" && (<><Input type="date" value={cs} onChange={(e) => setCs(e.target.value)} className="w-36 h-9 bg-[#141821] border-white/10" data-testid="range-custom-start" /><Input type="date" value={ce} onChange={(e) => setCe(e.target.value)} className="w-36 h-9 bg-[#141821] border-white/10" data-testid="range-custom-end" /></>)}
        </div>
      </div>

      {!isLoading && !data?.shiprocket_connected && (
        <div className="flex items-start gap-2 rounded-lg border border-amber-500/20 bg-amber-500/[0.06] px-4 py-3 text-sm text-amber-200" data-testid="sr-notice">
          <Info className="h-4 w-4 mt-0.5 shrink-0" /><span>Shiprocket isn't connected yet — sales & fulfilment KPIs show <b>Not recorded</b>. Expense metrics are live from your Expense Tracker. Connect Shiprocket to populate orders, revenue and RTO.</span>
        </div>
      )}

      {isLoading ? (
        <div className="grid place-items-center h-64 text-slate-400"><Loader2 className="h-6 w-6 animate-spin" /></div>
      ) : (
        <>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3" data-testid="kpi-grid">
            {SALES.map((s) => <StatCard key={s.k} l={s.l} v={fmt(k[s.k], s.f)} accent={s.accent} testid={`kpi-${s.k}`} />)}
          </div>

          <div>
            <p className="text-sm font-medium text-slate-400 mb-2">Fulfilment</p>
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3" data-testid="fulfilment-grid">
              {[["Pending", ful.pending], ["Processing", ful.processing], ["Picked Up", ful.picked_up], ["In Transit", ful.in_transit], ["Delivered", ful.delivered], ["Cancelled", ful.cancelled], ["RTO", ful.rto], ["RTO Received", ful.rto_received], ["NDR / Failed", ful.ndr_failed], ["Returned", ful.returned]].map(([l, v]) => <StatCard key={l} l={l} v={data?.has_orders ? num(v) : "Not recorded"} testid={`ful-${l}`} />)}
            </div>
          </div>

          <div>
            <p className="text-sm font-medium text-slate-400 mb-2">RTO</p>
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3" data-testid="rto-grid">
              {[["Total RTO", num(rto.total)], ["RTO Initiated", num(rto.initiated)], ["RTO In Transit", num(rto.in_transit)], ["RTO Received", num(rto.received)], ["RTO Rate", `${(rto.rate || 0).toFixed(1)}%`]].map(([l, v]) => <StatCard key={l} l={l} v={data?.has_orders ? v : "Not recorded"} accent={l === "RTO Rate"} testid={`rto-${l}`} />)}
            </div>
          </div>

          <div>
            <p className="text-sm font-medium text-slate-400 mb-2">Money</p>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3" data-testid="money-grid">
              <StatCard l="Money Received" v={fmt(k.money_received, inr)} accent testid="kpi-money_received" />
              <StatCard l="Money To Be Received" v={fmt(k.money_to_be_received, inr)} accent testid="kpi-money_to_be_received" />
            </div>
          </div>

          <div>
            <div className="flex items-center justify-between mb-2">
              <p className="text-sm font-medium text-slate-400">Shipping Costs</p>
              <div className="flex gap-1">
                {[["day", "Day"], ["week", "Week"], ["month", "Month"]].map(([id, l]) => (
                  <Button key={id} size="sm" variant={grp === id ? "default" : "outline"} onClick={() => setGrp(id)} className={grp === id ? "bg-amber-400 text-black" : "border-white/10 text-slate-300"} data-testid={`grp-${id}`}>{l}</Button>
                ))}
              </div>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 mb-3" data-testid="shipping-grid">
              <StatCard l="Forward Shipping" v={fmt(k.forward_shipping, inr)} testid="kpi-forward_shipping" />
              <StatCard l="RTO Charges" v={fmt(k.rto_charge, inr)} testid="kpi-rto_charge" />
              <StatCard l="Total Shipping" v={fmt(k.total_shipping, inr)} accent testid="kpi-total_shipping" />
            </div>
            <Card className="bg-[#141821] border-white/5 overflow-hidden" data-testid="costs-table">
              <div className="overflow-x-auto"><Table>
                <TableHeader><TableRow className="border-white/5 hover:bg-transparent">{["Period", "Orders", "Money Received", "To Be Received", "Forward Ship", "RTO Charge", "Total Shipping"].map((h) => <TableHead key={h} className="text-slate-400 whitespace-nowrap">{h}</TableHead>)}</TableRow></TableHeader>
                <TableBody>
                  {(costs?.series || []).length === 0 ? <TableRow><TableCell colSpan={7} className="h-20 text-center text-slate-500">No data in range</TableCell></TableRow>
                    : costs.series.map((r, i) => <TableRow key={i} className="border-white/5"><TableCell className="text-slate-200">{r.period}</TableCell><TableCell className="tabular-nums">{num(r.orders)}</TableCell><TableCell className="tabular-nums text-emerald-300">{inr(r.money_received)}</TableCell><TableCell className="tabular-nums text-amber-300">{inr(r.money_to_be_received)}</TableCell><TableCell className="tabular-nums">{inr(r.forward_shipping)}</TableCell><TableCell className="tabular-nums text-red-300">{inr(r.rto_charge)}</TableCell><TableCell className="tabular-nums text-slate-100">{inr(r.total_shipping)}</TableCell></TableRow>)}
                </TableBody>
              </Table></div>
            </Card>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">{CHARTS.map((c) => <Chart key={c.k} cfg={c} data={series} />)}</div>

          <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
            <Card className="bg-[#141821] border-white/5 overflow-hidden" data-testid="table-orders">
              <p className="text-sm font-medium text-slate-200 px-4 pt-4">Recent Orders</p>
              <div className="overflow-x-auto mt-2"><Table>
                <TableHeader><TableRow className="border-white/5 hover:bg-transparent">{["Order", "Date", "Qty", "Net Rev", "Status", "Courier", "RTO"].map((h) => <TableHead key={h} className="text-slate-400 whitespace-nowrap">{h}</TableHead>)}</TableRow></TableHeader>
                <TableBody>
                  {(t.orders || []).length === 0 ? <TableRow><TableCell colSpan={7} className="h-20 text-center text-slate-500">{data?.has_orders ? "No orders in range" : "Connect Shiprocket to see orders"}</TableCell></TableRow>
                  : t.orders.map((o, i) => <TableRow key={i} className="border-white/5"><TableCell className="text-slate-200">{o.order}</TableCell><TableCell className="text-slate-400">{o.date}</TableCell><TableCell className="tabular-nums">{o.quantity}</TableCell><TableCell className="tabular-nums">{inr(o.net_revenue)}</TableCell><TableCell><Badge variant="outline" className="bg-slate-500/15 text-slate-300 border-slate-500/20">{o.status}</Badge></TableCell><TableCell className="text-slate-400">{o.courier}</TableCell><TableCell className="text-slate-400">{o.rto}</TableCell></TableRow>)}
                </TableBody>
              </Table></div>
            </Card>
            <Card className="bg-[#141821] border-white/5 overflow-hidden" data-testid="table-expense-categories">
              <p className="text-sm font-medium text-slate-200 px-4 pt-4">Expense Breakdown</p>
              <div className="overflow-x-auto mt-2"><Table>
                <TableHeader><TableRow className="border-white/5 hover:bg-transparent">{["Category", "Amount"].map((h) => <TableHead key={h} className="text-slate-400">{h}</TableHead>)}</TableRow></TableHeader>
                <TableBody>
                  {(t.expense_categories || []).length === 0 ? <TableRow><TableCell colSpan={2} className="h-20 text-center text-slate-500">No expenses in range</TableCell></TableRow>
                  : t.expense_categories.map((c, i) => <TableRow key={i} className="border-white/5"><TableCell className="text-slate-200">{c.category}</TableCell><TableCell className="tabular-nums">{inr(c.amount)}</TableCell></TableRow>)}
                </TableBody>
              </Table></div>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
