import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import api from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from "@/components/ui/table";
import {
  ResponsiveContainer, AreaChart, Area, LineChart, Line, BarChart, Bar,
  XAxis, YAxis, CartesianGrid, Tooltip,
} from "recharts";
import { Loader2 } from "lucide-react";

const inr = (n) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n || 0);
const num = (n) => new Intl.NumberFormat("en-IN").format(n || 0);
const pct = (n) => `${(n || 0).toFixed(1)}%`;
const xx = (n) => `${(n || 0).toFixed(2)}x`;

const KPIS = [
  { k: "revenue", l: "Revenue", f: inr, accent: true },
  { k: "net_profit", l: "Net Profit", f: inr, accent: true },
  { k: "orders", l: "Orders", f: num },
  { k: "delivered", l: "Delivered", f: num },
  { k: "cancelled", l: "Cancelled", f: num },
  { k: "rto", l: "RTO Orders", f: num },
  { k: "ad_spend", l: "Ad Spend", f: inr },
  { k: "product_cost", l: "Product Cost", f: inr },
  { k: "shipping_cost", l: "Shipping Cost", f: inr },
  { k: "other_expenses", l: "Other Expenses", f: inr },
  { k: "profit_per_order", l: "Profit / Order", f: inr },
  { k: "cpa", l: "CPA", f: inr },
  { k: "roas", l: "ROAS", f: xx },
  { k: "rto_pct", l: "RTO %", f: pct },
  { k: "cancellation_pct", l: "Cancellation %", f: pct },
];

const CHARTS = [
  { k: "revenue", l: "Revenue by day", type: "area", color: "#fbbf24", money: true },
  { k: "orders", l: "Orders by day", type: "bar", color: "#60a5fa" },
  { k: "ad_spend", l: "Ad spend by day", type: "line", color: "#f472b6", money: true },
  { k: "profit", l: "Profit by day", type: "area", color: "#34d399", money: true },
  { k: "cpa", l: "CPA by day", type: "line", color: "#a78bfa", money: true },
  { k: "rto_rate", l: "RTO rate by day", type: "bar", color: "#fb7185" },
];

const RANGES = [
  { id: "today", l: "Today" },
  { id: "yesterday", l: "Yesterday" },
  { id: "last_7", l: "Last 7 days" },
  { id: "this_month", l: "This month" },
  { id: "last_month", l: "Last month" },
  { id: "custom", l: "Custom" },
];

const iso = (d) => d.toISOString().slice(0, 10);
function rangeToDates(id, cs, ce) {
  const now = new Date();
  const t = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  if (id === "today") return [iso(t), iso(t)];
  if (id === "yesterday") { const y = new Date(t); y.setDate(t.getDate() - 1); return [iso(y), iso(y)]; }
  if (id === "last_7") { const s = new Date(t); s.setDate(t.getDate() - 6); return [iso(s), iso(t)]; }
  if (id === "this_month") return [iso(new Date(now.getFullYear(), now.getMonth(), 1)), iso(t)];
  if (id === "last_month") return [iso(new Date(now.getFullYear(), now.getMonth() - 1, 1)), iso(new Date(now.getFullYear(), now.getMonth(), 0))];
  return [cs || iso(t), ce || iso(t)];
}

function statusTone(s) {
  if (s === "delivered") return "bg-emerald-500/15 text-emerald-300 border-emerald-500/20";
  if (s === "rto" || s === "cancelled") return "bg-red-500/15 text-red-300 border-red-500/20";
  return "bg-amber-500/15 text-amber-300 border-amber-500/20";
}

function DayChart({ cfg, data }) {
  const axis = { stroke: "#64748b", fontSize: 11 };
  const tip = { contentStyle: { background: "#0f1219", border: "1px solid #ffffff20", borderRadius: 8, fontSize: 12 } };
  const yfmt = cfg.money ? (v) => `₹${Math.round(v / 1000)}k` : (v) => v;
  const tfmt = cfg.money ? (v) => inr(v) : (v) => num(v);
  return (
    <Card className="p-4 bg-[#141821] border-white/5" data-testid={`chart-${cfg.k}`}>
      <p className="text-sm font-medium text-slate-200 mb-3">{cfg.l}</p>
      <div className="h-52">
        <ResponsiveContainer width="100%" height="100%">
          {cfg.type === "bar" ? (
            <BarChart data={data} margin={{ top: 5, right: 8, left: 0, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#ffffff10" />
              <XAxis dataKey="date" {...axis} tickFormatter={(d) => d.slice(5)} />
              <YAxis {...axis} tickFormatter={yfmt} width={44} />
              <Tooltip {...tip} formatter={tfmt} />
              <Bar dataKey={cfg.k} fill={cfg.color} radius={[3, 3, 0, 0]} />
            </BarChart>
          ) : cfg.type === "area" ? (
            <AreaChart data={data} margin={{ top: 5, right: 8, left: 0, bottom: 0 }}>
              <defs>
                <linearGradient id={`g-${cfg.k}`} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor={cfg.color} stopOpacity={0.35} />
                  <stop offset="100%" stopColor={cfg.color} stopOpacity={0} />
                </linearGradient>
              </defs>
              <CartesianGrid strokeDasharray="3 3" stroke="#ffffff10" />
              <XAxis dataKey="date" {...axis} tickFormatter={(d) => d.slice(5)} />
              <YAxis {...axis} tickFormatter={yfmt} width={44} />
              <Tooltip {...tip} formatter={tfmt} />
              <Area type="monotone" dataKey={cfg.k} stroke={cfg.color} strokeWidth={2} fill={`url(#g-${cfg.k})`} />
            </AreaChart>
          ) : (
            <LineChart data={data} margin={{ top: 5, right: 8, left: 0, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#ffffff10" />
              <XAxis dataKey="date" {...axis} tickFormatter={(d) => d.slice(5)} />
              <YAxis {...axis} tickFormatter={yfmt} width={44} />
              <Tooltip {...tip} formatter={tfmt} />
              <Line type="monotone" dataKey={cfg.k} stroke={cfg.color} strokeWidth={2} dot={false} />
            </LineChart>
          )}
        </ResponsiveContainer>
      </div>
    </Card>
  );
}

function DataTable({ title, cols, rows, testid }) {
  return (
    <Card className="bg-[#141821] border-white/5 overflow-hidden" data-testid={testid}>
      <p className="text-sm font-medium text-slate-200 px-4 pt-4">{title}</p>
      <div className="overflow-x-auto mt-2">
        <Table>
          <TableHeader>
            <TableRow className="border-white/5 hover:bg-transparent">
              {cols.map((c) => <TableHead key={c.k} className="text-slate-400 whitespace-nowrap">{c.l}</TableHead>)}
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((row, i) => (
              <TableRow key={i} className="border-white/5">
                {cols.map((c) => (
                  <TableCell key={c.k} className="whitespace-nowrap text-slate-200">
                    {c.render ? c.render(row[c.k], row) : row[c.k]}
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </Card>
  );
}

export default function BusinessDashboard() {
  const [range, setRange] = useState("last_7");
  const [cs, setCs] = useState("");
  const [ce, setCe] = useState("");
  const [start, end] = useMemo(() => rangeToDates(range, cs, ce), [range, cs, ce]);

  const { data, isLoading } = useQuery({
    queryKey: ["dashboard", start, end],
    queryFn: async () => (await api.get("/dashboard", { params: { start, end } })).data,
  });

  const k = data?.kpis || {};
  const series = data?.series || [];
  const t = data?.tables || {};

  return (
    <div className="space-y-6" data-testid="business-dashboard">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight">Business Dashboard</h2>
          <p className="text-xs text-slate-500 mt-0.5">{start} → {end} · demo data</p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {RANGES.map((r) => (
            <Button key={r.id} size="sm" variant={range === r.id ? "default" : "outline"}
              data-testid={`range-${r.id}`}
              onClick={() => setRange(r.id)}
              className={range === r.id ? "bg-amber-400 text-black hover:bg-amber-300" : "border-white/10 text-slate-300"}>
              {r.l}
            </Button>
          ))}
          {range === "custom" && (
            <>
              <Input type="date" value={cs} onChange={(e) => setCs(e.target.value)} className="w-36 h-9 bg-[#141821] border-white/10" data-testid="range-custom-start" />
              <Input type="date" value={ce} onChange={(e) => setCe(e.target.value)} className="w-36 h-9 bg-[#141821] border-white/10" data-testid="range-custom-end" />
            </>
          )}
        </div>
      </div>

      {isLoading ? (
        <div className="grid place-items-center h-64 text-slate-400"><Loader2 className="h-6 w-6 animate-spin" /></div>
      ) : (
        <>
          {/* KPI grid */}
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3" data-testid="kpi-grid">
            {KPIS.map((kpi) => (
              <Card key={kpi.k} data-testid={`kpi-${kpi.k}`}
                className={`p-4 border-white/5 ${kpi.accent ? "bg-amber-400/[0.06]" : "bg-[#141821]"}`}>
                <p className="text-[11px] uppercase tracking-wide text-slate-500">{kpi.l}</p>
                <p className={`mt-1.5 text-lg font-semibold tabular-nums ${kpi.accent ? "text-amber-300" : "text-slate-100"}`}>
                  {kpi.f(k[kpi.k])}
                </p>
              </Card>
            ))}
          </div>

          {/* charts */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {CHARTS.map((c) => <DayChart key={c.k} cfg={c} data={series} />)}
          </div>

          {/* tables */}
          <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
            <DataTable title="Orders" testid="table-orders" rows={t.orders || []} cols={[
              { k: "order_id", l: "Order" },
              { k: "date", l: "Date" },
              { k: "customer", l: "Customer" },
              { k: "product", l: "Product" },
              { k: "amount", l: "Amount", render: (v) => inr(v) },
              { k: "payment", l: "Pay" },
              { k: "status", l: "Status", render: (v) => <Badge variant="outline" className={statusTone(v)}>{v}</Badge> },
            ]} />
            <DataTable title="Products" testid="table-products" rows={t.products || []} cols={[
              { k: "name", l: "Product" },
              { k: "sku", l: "SKU" },
              { k: "units_sold", l: "Units", render: (v) => num(v) },
              { k: "revenue", l: "Revenue", render: (v) => inr(v) },
              { k: "cost", l: "Cost", render: (v) => inr(v) },
              { k: "margin_pct", l: "Margin", render: (v) => `${v}%` },
            ]} />
            <DataTable title="Campaign Performance" testid="table-campaigns" rows={t.campaigns || []} cols={[
              { k: "campaign", l: "Campaign" },
              { k: "spend", l: "Spend", render: (v) => inr(v) },
              { k: "clicks", l: "Clicks", render: (v) => num(v) },
              { k: "purchases", l: "Purchases", render: (v) => num(v) },
              { k: "cpa", l: "CPA", render: (v) => inr(v) },
              { k: "roas", l: "ROAS", render: (v) => xx(v) },
            ]} />
            <DataTable title="Expenses" testid="table-expenses" rows={t.expenses || []} cols={[
              { k: "date", l: "Date" },
              { k: "category", l: "Category" },
              { k: "description", l: "Description" },
              { k: "amount", l: "Amount", render: (v) => inr(v) },
            ]} />
          </div>
        </>
      )}
    </div>
  );
}
