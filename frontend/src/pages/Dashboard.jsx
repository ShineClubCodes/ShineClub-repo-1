import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import api from "@/lib/api";
import { useAuth } from "@/context/AuthContext";
import { ENTITY_GROUPS, ALL_ENTITIES } from "@/config/entities";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from "@/components/ui/table";
import ExpenseTracker from "@/pages/ExpenseTracker";
import BusinessDashboard from "@/pages/BusinessDashboard";
import ShiprocketIntegration from "@/pages/ShiprocketIntegration";
import MetaAds from "@/pages/MetaAds";
import FinancialDashboard from "@/pages/FinancialDashboard";
import Products from "@/pages/Products";
import Reconciliation from "@/pages/Reconciliation";
import AIAnalyst from "@/pages/AIAnalyst";
import MoneyCash from "@/pages/MoneyCash";
import {
  Gem, LogOut, LayoutDashboard, Loader2, TriangleAlert, Wallet, BarChart3, Truck, Facebook, Calculator, Package, GitCompareArrows, Sparkles, Menu, X, Banknote,
} from "lucide-react";

const inr = (n) =>
  new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n || 0);

function badgeTone(v) {
  const s = String(v || "").toLowerCase();
  if (["matched", "delivered", "paid", "captured", "processed", "success", "active", "fulfilled"].includes(s))
    return "bg-emerald-500/15 text-emerald-300 border-emerald-500/20";
  if (["rto", "failed", "unmatched", "refunded", "voided", "cancelled", "lost"].includes(s))
    return "bg-red-500/15 text-red-300 border-red-500/20";
  if (["fallback", "partial", "pending", "in_transit", "unfulfilled"].includes(s))
    return "bg-amber-500/15 text-amber-300 border-amber-500/20";
  return "bg-slate-500/15 text-slate-300 border-slate-500/20";
}

function renderCell(row, col) {
  const val = row[col.k];
  if (col.money) return <span className="tabular-nums">{inr(val)}</span>;
  if (col.bool)
    return (
      <Badge variant="outline" className={badgeTone(val ? "yes" : "no")}>
        {val ? "Yes" : "No"}
      </Badge>
    );
  if (col.badge && val != null && val !== "")
    return (
      <Badge variant="outline" className={badgeTone(val)}>
        {String(val)}
      </Badge>
    );
  if (val == null || val === "") return <span className="text-slate-600">—</span>;
  return <span className="tabular-nums">{String(val)}</span>;
}

function Overview({ onOpen }) {
  const { data, isLoading } = useQuery({
    queryKey: ["overview"],
    queryFn: async () => (await api.get("/stats/overview")).data,
  });

  if (isLoading)
    return (
      <div className="grid place-items-center h-64 text-slate-400">
        <Loader2 className="h-6 w-6 animate-spin" />
      </div>
    );

  const t = data?.totals || {};
  const kpis = [
    { l: "Net Revenue (period)", v: inr(t.net_revenue) },
    { l: "Net Profit (period)", v: inr(t.net_profit) },
    { l: "Ad Spend", v: inr(t.ad_spend) },
    { l: "RTO Cost", v: inr(t.rto_cost) },
  ];

  return (
    <div className="space-y-8" data-testid="overview-panel">
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {kpis.map((k) => (
          <Card key={k.l} className="p-5 bg-[#141821] border-white/5">
            <p className="text-xs uppercase tracking-wide text-slate-500">{k.l}</p>
            <p className="mt-2 text-2xl font-semibold tabular-nums">{k.v}</p>
          </Card>
        ))}
      </div>

      {data?.unmatched_reconciliations > 0 && (
        <div className="flex items-center gap-2 text-amber-300 text-sm bg-amber-500/10 border border-amber-500/20 rounded-lg px-4 py-3">
          <TriangleAlert className="h-4 w-4" />
          {data.unmatched_reconciliations} record(s) need review (see Reconciliation).
        </div>
      )}

      <div>
        <h3 className="text-sm font-medium text-slate-400 mb-3">Records per collection</h3>
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3">
          {ALL_ENTITIES.map((e) => (
            <button
              key={e.key}
              data-testid={`overview-count-${e.key}`}
              onClick={() => onOpen(e.key)}
              className="text-left rounded-lg border border-white/5 bg-[#141821] hover:border-amber-400/40 transition-colors p-4"
            >
              <p className="text-2xl font-semibold tabular-nums">
                {data?.counts?.[
                  e.endpoint === "reconciliation"
                    ? "reconciliation_records"
                    : e.endpoint.replace(/-/g, "_")
                ] ?? 0}
              </p>
              <p className="text-xs text-slate-500 mt-1">{e.label}</p>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}

function EntityTable({ entity }) {
  const { data, isLoading } = useQuery({
    queryKey: ["entity", entity.endpoint],
    queryFn: async () => (await api.get(`/${entity.endpoint}`)).data,
  });

  return (
    <div data-testid={`entity-panel-${entity.key}`}>
      <div className="flex items-baseline justify-between mb-4">
        <h2 className="text-xl font-semibold tracking-tight">{entity.label}</h2>
        <span className="text-sm text-slate-500">
          {isLoading ? "…" : `${data?.length ?? 0} records`}
        </span>
      </div>
      <Card className="bg-[#141821] border-white/5 overflow-hidden">
        <div className="overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow className="border-white/5 hover:bg-transparent">
                {entity.columns.map((c) => (
                  <TableHead key={c.k} className="text-slate-400 whitespace-nowrap">
                    {c.l}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {isLoading ? (
                <TableRow>
                  <TableCell colSpan={entity.columns.length} className="h-32 text-center text-slate-500">
                    <Loader2 className="h-5 w-5 animate-spin inline" />
                  </TableCell>
                </TableRow>
              ) : (data?.length ?? 0) === 0 ? (
                <TableRow>
                  <TableCell colSpan={entity.columns.length} className="h-32 text-center text-slate-500">
                    No records
                  </TableCell>
                </TableRow>
              ) : (
                data.map((row) => (
                  <TableRow key={row.id} className="border-white/5">
                    {entity.columns.map((c) => (
                      <TableCell key={c.k} className="whitespace-nowrap text-slate-200">
                        {renderCell(row, c)}
                      </TableCell>
                    ))}
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </div>
      </Card>
    </div>
  );
}

export default function Dashboard() {
  const { user, logout } = useAuth();
  const [active, setActive] = useState("dashboard");
  const [mobileNav, setMobileNav] = useState(false);

  const activeEntity = useMemo(
    () => ALL_ENTITIES.find((e) => e.key === active),
    [active]
  );

  const title =
    active === "overview" ? "Overview"
    : active === "dashboard" ? "Business Dashboard"
    : active === "expenses" ? "Expenses"
    : active === "shiprocket" ? "Shiprocket"
    : active === "meta" ? "Meta Ads"
    : active === "finance" ? "Financials"
    : active === "money" ? "Money & Cash"
    : active === "products" ? "Products"
    : active === "ai" ? "AI Business Analyst"
    : active === "reconciliation" ? "Order Reconciliation"
    : activeEntity?.label;

  return (
    <div className="min-h-screen bg-[#0d0f14] text-slate-100 flex">
      {/* mobile backdrop */}
      {mobileNav && (
        <div className="md:hidden fixed inset-0 z-40 bg-black/60 backdrop-blur-sm" onClick={() => setMobileNav(false)} data-testid="mobile-nav-backdrop" />
      )}
      {/* sidebar */}
      <aside className={`w-64 shrink-0 border-r border-white/5 bg-[#0f1219] flex flex-col fixed md:static inset-y-0 left-0 z-50 transform transition-transform duration-300 ease-out md:translate-x-0 ${mobileNav ? "translate-x-0" : "-translate-x-full"}`}>
        <div className="h-16 flex items-center gap-3 px-5 border-b border-white/5">
          <div className="h-8 w-8 rounded-lg bg-amber-400 text-black grid place-items-center">
            <Gem className="h-4 w-4" />
          </div>
          <span className="font-semibold tracking-tight">ShineClub Metrics</span>
        </div>

        <nav onClick={() => setMobileNav(false)} className="flex-1 overflow-y-auto py-4 px-3 space-y-6">
          <div className="space-y-0.5">
            <button
              data-testid="nav-dashboard"
              onClick={() => setActive("dashboard")}
              className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm transition-colors ${
                active === "dashboard"
                  ? "bg-amber-400/10 text-amber-300"
                  : "text-slate-400 hover:text-slate-200 hover:bg-white/5"
              }`}
            >
              <BarChart3 className="h-4 w-4" /> Dashboard
            </button>
            <button
              data-testid="nav-expenses"
              onClick={() => setActive("expenses")}
              className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm transition-colors ${
                active === "expenses"
                  ? "bg-amber-400/10 text-amber-300"
                  : "text-slate-400 hover:text-slate-200 hover:bg-white/5"
              }`}
            >
              <Wallet className="h-4 w-4" /> Expenses
            </button>
            <button
              data-testid="nav-shiprocket"
              onClick={() => setActive("shiprocket")}
              className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm transition-colors ${
                active === "shiprocket"
                  ? "bg-amber-400/10 text-amber-300"
                  : "text-slate-400 hover:text-slate-200 hover:bg-white/5"
              }`}
            >
              <Truck className="h-4 w-4" /> Shiprocket
            </button>
            <button
              data-testid="nav-meta"
              onClick={() => setActive("meta")}
              className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm transition-colors ${
                active === "meta"
                  ? "bg-amber-400/10 text-amber-300"
                  : "text-slate-400 hover:text-slate-200 hover:bg-white/5"
              }`}
            >
              <Facebook className="h-4 w-4" /> Meta Ads
            </button>
            <button
              data-testid="nav-finance"
              onClick={() => setActive("finance")}
              className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm transition-colors ${
                active === "finance"
                  ? "bg-amber-400/10 text-amber-300"
                  : "text-slate-400 hover:text-slate-200 hover:bg-white/5"
              }`}
            >
              <Calculator className="h-4 w-4" /> Financials
            </button>
            <button
              data-testid="nav-money"
              onClick={() => setActive("money")}
              className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm transition-colors ${
                active === "money"
                  ? "bg-amber-400/10 text-amber-300"
                  : "text-slate-400 hover:text-slate-200 hover:bg-white/5"
              }`}
            >
              <Banknote className="h-4 w-4" /> Money &amp; Cash
            </button>
            <button
              data-testid="nav-products"
              onClick={() => setActive("products")}
              className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm transition-colors ${
                active === "products"
                  ? "bg-amber-400/10 text-amber-300"
                  : "text-slate-400 hover:text-slate-200 hover:bg-white/5"
              }`}
            >
              <Package className="h-4 w-4" /> Products
            </button>
            <button
              data-testid="nav-ai"
              onClick={() => setActive("ai")}
              className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm transition-colors ${
                active === "ai"
                  ? "bg-amber-400/10 text-amber-300"
                  : "text-slate-400 hover:text-slate-200 hover:bg-white/5"
              }`}
            >
              <Sparkles className="h-4 w-4" /> AI Analyst
            </button>
            <button
              data-testid="nav-reconciliation"
              onClick={() => setActive("reconciliation")}
              className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm transition-colors ${
                active === "reconciliation"
                  ? "bg-amber-400/10 text-amber-300"
                  : "text-slate-400 hover:text-slate-200 hover:bg-white/5"
              }`}
            >
              <GitCompareArrows className="h-4 w-4" /> Order Reconciliation
            </button>
            <button
              data-testid="nav-overview"
              onClick={() => setActive("overview")}
              className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm transition-colors ${
                active === "overview"
                  ? "bg-amber-400/10 text-amber-300"
                  : "text-slate-400 hover:text-slate-200 hover:bg-white/5"
              }`}
            >
              <LayoutDashboard className="h-4 w-4" /> BI Overview
            </button>
          </div>

          {ENTITY_GROUPS.map((g) => (
            <div key={g.group}>
              <p className="px-3 mb-1.5 text-[11px] uppercase tracking-wider text-slate-600">
                {g.group}
              </p>
              <div className="space-y-0.5">
                {g.items.map((e) => (
                  <button
                    key={e.key}
                    data-testid={`nav-${e.key}`}
                    onClick={() => setActive(e.key)}
                    className={`w-full text-left px-3 py-2 rounded-lg text-sm transition-colors ${
                      active === e.key
                        ? "bg-amber-400/10 text-amber-300"
                        : "text-slate-400 hover:text-slate-200 hover:bg-white/5"
                    }`}
                  >
                    {e.label}
                  </button>
                ))}
              </div>
            </div>
          ))}
        </nav>
      </aside>

      {/* main */}
      <div className="flex-1 flex flex-col min-w-0">
        <header className="h-16 border-b border-white/5 flex items-center justify-between px-4 md:px-8 sticky top-0 z-30 bg-[#0d0f14]/80 backdrop-blur-xl">
          <div className="flex items-center gap-3 min-w-0">
            <button onClick={() => setMobileNav(true)} className="md:hidden text-slate-400 hover:text-white p-1 -ml-1" aria-label="Open navigation" data-testid="mobile-nav-toggle">
              <Menu className="h-5 w-5" />
            </button>
            <div className="min-w-0">
              <p className="text-xs text-slate-500 truncate">ShineClub Metrics</p>
              <p className="text-sm font-medium truncate">{title}</p>
            </div>
          </div>
          <div className="flex items-center gap-2 md:gap-4">
            <span className="text-sm text-slate-400 hidden sm:inline truncate max-w-[200px]" data-testid="current-user">
              {user?.email}
            </span>
            <Button
              variant="ghost"
              size="sm"
              data-testid="logout-button"
              onClick={logout}
              className="text-slate-400 hover:text-white"
            >
              <LogOut className="h-4 w-4 sm:mr-1.5" /> <span className="hidden sm:inline">Logout</span>
            </Button>
          </div>
        </header>

        <main className="flex-1 overflow-y-auto p-4 md:p-8 animate-rise">
          {active === "expenses" ? (
            <ExpenseTracker />
          ) : active === "shiprocket" ? (
            <ShiprocketIntegration />
          ) : active === "meta" ? (
            <MetaAds />
          ) : active === "finance" ? (
            <FinancialDashboard />
          ) : active === "money" ? (
            <MoneyCash />
          ) : active === "products" ? (
            <Products />
          ) : active === "ai" ? (
            <AIAnalyst />
          ) : active === "reconciliation" ? (
            <Reconciliation />
          ) : active === "dashboard" ? (
            <BusinessDashboard />
          ) : active === "overview" ? (
            <Overview onOpen={setActive} />
          ) : (
            activeEntity && <EntityTable entity={activeEntity} />
          )}
        </main>
      </div>
    </div>
  );
}
