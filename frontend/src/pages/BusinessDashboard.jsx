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
import { Loader2, Info } from "lucide-react";

const inr = (n) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n || 0);
const num = (n) => new Intl.NumberFormat("en-IN").format(n || 0);
const pct = (n) => `${(n || 0).toFixed(1)}%`;
const xx = (n) => `${(n || 0).toFixed(2)}x`;

// null => "Not recorded" (distinct from a real 0)
const NR = "Not recorded";
const fmt = (v, f) => (v === null || v === undefined ? NR : f(v));

const KPIS = [
  { k: "gross_revenue", l: "Gross Revenue", f: inr, accent: true },
  { k: "refunds", l: "Refunds", f: inr },
  { k: "net_revenue", l: "Net Revenue", f: inr, accent: true },
  { k: "total_expenses", l: "Total Expenses", f: inr },
  { k: "net_profit", l: "Net Profit", f: inr, accent: true },
  { k: "orders", l: "Orders", f: num },
  { k: "fulfilled", l: "Fulfilled", f: num },
  { k: "unfulfilled", l: "Unfulfilled", f: num },
  { k: "cancelled", l: "Cancelled", f: num },
  { k: "refunded", l: "Refunded Orders", f: num },
  { k: "rto", l: "RTO Orders", f: num },
  { k: "delivered", l: "Delivered", f: num },
  { k: "aov", l: "Avg Order Value", f: inr },
  { k: "ad_spend", l: "Ad Spend", f: inr },
  { k: "shipping_cost", l: "Shipping Cost", f: inr },
  { k: "product_cost", l: "COGS / Inventory", f: inr },
  { k: "other_expenses", l: "Other Expenses", f: inr },
  { k: "roas", l: "ROAS", f: xx },
  { k: "cpa", l: "CPA", f: inr },
  { k: "cancellation_pct", l: "Cancellation %", f: pct },
];

const CHARTS = [
  { k: "revenue", l: "Gross revenue by day", type: "area", color: "#fbbf24", money: true },
  { k: "net_revenue", l: "Net revenue by day", type: "area", color: "#34d399", money: true },
  { k: "orders", l: "Orders by day", type: "bar", color: "#60a5fa" },
  { k: "expenses", l: "Expenses by day", type: "line", color: "#f472b6", money: true },
  { k: "ad_spend", l: "Ad spend by day", type: "line", color: "#a78bfa", money: true },
  { k: "profit", l: "Profit by day", type: "area", color: "#22d3ee", money: true },
];

const RANGES = [
  { id: "today", l: "Today" },
  { id: "yesterday", l: "Yesterday" },
  { id: "last_7", l: "Last 7 days" },
  { id: "last_30", l: "Last 30 days" },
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
  if (id === "last_30") { const s = new Date(t); s.setDate(t.getDate() - 29); return [iso(s), iso(t)]; }
  if (id === "this_month") return [iso(new Date(now.getFullYear(), now.getMonth(), 1)), iso(t)];
  if (id === "last_month") return [iso(new Date(now.getFullYear(), now.getMonth() - 1, 1)), iso(new Date(now.getFullYear(), now.getMonth(), 0))];
  return [cs || iso(t), ce || iso(t)];
}

function payTone(s) {
  if (s === "paid") return "bg-emerald-500/15 text-emerald-300 border-emerald-500/20";
  if (["refunded", "voided", "cancelled"].includes(s)) return "bg-red-500/15 text-red-300 border-red-500/20";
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
      <div className="h-52 min-w-[200px]">
        <ResponsiveContainer width="100%" height="100%" minWidth={200} minHeight={200}>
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

function DataTable({ title, cols, rows, testid, empty }) {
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
            {rows.length === 0 ? (
              <TableRow><TableCell colSpan={cols.length} className="h-20 text-center text-slate-500">{empty || "No data"}</TableCell></TableRow>
            ) : rows.map((row, i) => (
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
  const [range, setRange] = useState("last_30");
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
  const shopifyConnected = data?.shopify_connected;
  const hasOrders = data?.has_orders;

  return (
    <div className="space-y-6" data-testid="business-dashboard">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight">Business Dashboard</h2>
          <p className="text-xs text-slate-500 mt-0.5">{start} → {end} · live data</p>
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

      {!isLoading && !shopifyConnected && (
        <div className="flex items-start gap-2 rounded-lg border border-amber-500/20 bg-amber-500/[0.06] px-4 py-3 text-sm text-amber-200" data-testid="shopify-notice">
          <Info className="h-4 w-4 mt-0.5 shrink-0" />
          <span>Shopify isn't connected yet — sales KPIs will show <b>Not recorded</b>. Expense metrics below are live from your Expense Tracker. Connect Shopify to populate revenue, orders and fulfillment.</span>
        </div>
      )}

      {isLoading ? (
        <div className="grid place-items-center h-64 text-slate-400"><Loader2 className="h-6 w-6 animate-spin" /></div>
      ) : (
        <>
          {/* KPI grid */}
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3" data-testid="kpi-grid">
            {KPIS.map((kpi) => {
              const v = k[kpi.k];
              const isNR = v === null || v === undefined;
              return (
                <Card key={kpi.k} data-testid={`kpi-${kpi.k}`}
                  className={`p-4 border-white/5 ${kpi.accent && !isNR ? "bg-amber-400/[0.06]" : "bg-[#141821]"}`}>
                  <p className="text-[11px] uppercase tracking-wide text-slate-500">{kpi.l}</p>
                  <p className={`mt-1.5 text-lg font-semibold tabular-nums ${isNR ? "text-slate-600 italic text-sm" : kpi.accent ? "text-amber-300" : "text-slate-100"}`}>
                    {fmt(v, kpi.f)}
                  </p>
                </Card>
              );
            })}
          </div>

          {/* charts */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {CHARTS.map((c) => <DayChart key={c.k} cfg={c} data={series} />)}
          </div>

          {/* tables */}
          <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
            <DataTable title="Recent Orders" testid="table-orders" empty={hasOrders ? "No orders in range" : "Connect Shopify to see orders"} rows={t.orders || []} cols={[
              { k: "order", l: "Order" },
              { k: "date", l: "Date" },
              { k: "customer", l: "Customer" },
              { k: "amount", l: "Amount", render: (v) => inr(v) },
              { k: "payment", l: "Payment", render: (v) => <Badge variant="outline" className={payTone(v)}>{v}</Badge> },
              { k: "fulfillment", l: "Fulfillment" },
            ]} />
            <DataTable title="Product Performance" testid="table-products" empty={hasOrders ? "No product data" : "Connect Shopify to see products"} rows={t.products || []} cols={[
              { k: "name", l: "Product" },
              { k: "sku", l: "SKU" },
              { k: "units", l: "Units", render: (v) => num(v) },
              { k: "revenue", l: "Revenue", render: (v) => inr(v) },
            ]} />
            <DataTable title="Expense Breakdown" testid="table-expense-categories" empty="No expenses in range" rows={t.expense_categories || []} cols={[
              { k: "category", l: "Category" },
              { k: "amount", l: "Amount", render: (v) => inr(v) },
            ]} />
            <DataTable title="Recent Expenses" testid="table-expenses" empty="No expenses in range" rows={t.expenses || []} cols={[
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
