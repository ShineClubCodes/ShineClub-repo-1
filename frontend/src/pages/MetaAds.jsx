import { useState, useEffect, useRef } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import api from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { toast } from "sonner";
import { AreaChart, Area, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid } from "recharts";
import { Loader2, RefreshCw, Unlink, Info, Facebook, TrendingUp, TriangleAlert } from "lucide-react";

const inr = (n) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n || 0);
const inr2 = (n) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 }).format(n || 0);
const num = (n) => new Intl.NumberFormat("en-IN").format(n || 0);
const START = "2024-01-01";
const END = "2026-12-31";

function Stat({ l, v, accent, big, sub, testid }) {
  return (
    <Card data-testid={testid} className={`p-4 border-white/5 ${accent ? "bg-blue-400/[0.07]" : "bg-[#141821]"}`}>
      <p className="text-[11px] uppercase tracking-wide text-slate-500">{l}</p>
      <p className={`mt-1.5 font-semibold tabular-nums ${big ? "text-2xl" : "text-lg"} ${accent ? "text-blue-300" : "text-slate-100"}`}>{v}</p>
      {sub && <p className="text-[11px] text-slate-500 mt-0.5">{sub}</p>}
    </Card>
  );
}

function LevelTable({ title, rows, idLabel, testid }) {
  return (
    <Card className="bg-[#141821] border-white/5 overflow-hidden" data-testid={testid}>
      <p className="text-sm font-medium text-slate-200 px-4 pt-4">{title} <span className="text-slate-500">· {rows?.length || 0}</span></p>
      <div className="overflow-x-auto mt-2 max-h-[380px]"><Table>
        <TableHeader className="sticky top-0 bg-[#141821]"><TableRow className="border-white/5 hover:bg-transparent">
          {[idLabel, "Spend", "Impr.", "Clicks", "CTR", "CPC", "CPM", "Meta Purch.", "Meta Value", "Meta ROAS"].map((h) => <TableHead key={h} className="text-slate-400 whitespace-nowrap text-xs">{h}</TableHead>)}
        </TableRow></TableHeader>
        <TableBody>
          {(rows || []).length === 0 ? <TableRow><TableCell colSpan={10} className="h-16 text-center text-slate-500">No data — run Sync Meta Ads</TableCell></TableRow>
            : rows.map((r, i) => (
              <TableRow key={i} className="border-white/5 text-xs">
                <TableCell className="text-slate-200 max-w-[220px] truncate">{r.name}</TableCell>
                <TableCell className="tabular-nums text-blue-300 font-medium">{inr(r.spend)}</TableCell>
                <TableCell className="tabular-nums">{num(r.impressions)}</TableCell>
                <TableCell className="tabular-nums">{num(r.clicks)}</TableCell>
                <TableCell className="tabular-nums">{r.ctr}%</TableCell>
                <TableCell className="tabular-nums">{inr2(r.cpc)}</TableCell>
                <TableCell className="tabular-nums">{inr2(r.cpm)}</TableCell>
                <TableCell className="tabular-nums text-slate-400">{num(r.purchases)}</TableCell>
                <TableCell className="tabular-nums text-slate-400">{inr(r.purchase_value)}</TableCell>
                <TableCell className="tabular-nums text-emerald-300">{r.roas}x</TableCell>
              </TableRow>
            ))}
        </TableBody>
      </Table></div>
    </Card>
  );
}

export default function MetaAds() {
  const qc = useQueryClient();
  const [acc, setAcc] = useState("");
  const [token, setToken] = useState("");
  const [taxInput, setTaxInput] = useState("");

  const { data: status } = useQuery({ queryKey: ["meta-status"], queryFn: async () => (await api.get("/meta/status")).data, refetchInterval: (d) => (d?.sync?.running ? 1500 : false) });
  const connected = status?.status === "connected";
  const syncing = status?.sync?.running;
  const { data, isLoading } = useQuery({ queryKey: ["meta-dashboard"], queryFn: async () => (await api.get("/meta/dashboard", { params: { start: START, end: END } })).data, enabled: connected });

  useEffect(() => { if (status?.tax_rate != null && taxInput === "") setTaxInput(String(status.tax_rate)); }, [status?.tax_rate]);

  const wasSyncing = useRef(false);
  useEffect(() => {
    if (wasSyncing.current && !syncing) { qc.invalidateQueries({ queryKey: ["meta-dashboard"] }); qc.invalidateQueries({ queryKey: ["meta-status"] }); }
    wasSyncing.current = syncing;
  }, [syncing, qc]);

  const connect = useMutation({ mutationFn: async () => (await api.post("/meta/connect", { ad_account_id: acc, access_token: token })).data, onSuccess: (d) => { toast.success(`Connected — ${d.account_name}`); setToken(""); qc.invalidateQueries({ queryKey: ["meta-status"] }); }, onError: (e) => toast.error(e.response?.data?.detail || "Connect failed") });
  const reconnect = useMutation({ mutationFn: async () => { await api.post("/meta/connect", { ad_account_id: acc || status?.ad_account_id, access_token: token }); return (await api.post("/meta/sync")).data; }, onSuccess: () => { toast.success("Reconnected — fresh Meta sync started"); setToken(""); qc.invalidateQueries({ queryKey: ["meta-status"] }); }, onError: (e) => toast.error(e.response?.data?.detail || "Reconnect failed") });
  const sync = useMutation({ mutationFn: async () => (await api.post("/meta/sync")).data, onSuccess: () => { toast.success("Meta Ads sync started…"); qc.invalidateQueries({ queryKey: ["meta-status"] }); }, onError: (e) => toast.error(e.response?.data?.detail || "Sync failed") });
  const disconnect = useMutation({ mutationFn: async () => (await api.post("/meta/disconnect")).data, onSuccess: () => { toast.success("Disconnected"); qc.invalidateQueries({ queryKey: ["meta-status"] }); } });
  const saveTax = useMutation({ mutationFn: async () => (await api.post("/meta/settings", { tax_rate: parseFloat(taxInput) })).data, onSuccess: (d) => { toast.success(`Tax rate set to ${d.tax_rate}%`); qc.invalidateQueries({ queryKey: ["meta-status"] }); qc.invalidateQueries({ queryKey: ["meta-dashboard"] }); }, onError: (e) => toast.error(e.response?.data?.detail || "Failed") });

  const prog = status?.sync || {};
  const t = data?.totals || {};

  return (
    <div className="space-y-8" data-testid="meta-ads-page">
      <div className="flex items-center gap-3">
        <div className="h-9 w-9 rounded-lg bg-blue-500/15 text-blue-400 grid place-items-center"><Facebook className="h-5 w-5" /></div>
        <div>
          <h2 className="text-xl font-semibold tracking-tight">Meta Ads</h2>
          <p className="text-sm text-slate-500">Authoritative source for Facebook & Instagram ad spend & performance</p>
        </div>
      </div>

      {!connected ? (
        <Card className="bg-[#141821] border-white/5 p-6 max-w-xl space-y-3" data-testid="meta-connect-card">
          <p className="text-sm font-medium text-slate-200">Connect your Meta Ad Account</p>
          <p className="text-xs text-slate-500">Read-only (ads_read). Your token is encrypted server-side and never shown in the browser. No Facebook/Instagram user data is stored.</p>
          <Input placeholder="Ad Account ID (act_… or numeric)" value={acc} onChange={(e) => setAcc(e.target.value)} className="bg-[#0f1219] border-white/10" data-testid="meta-account-input" />
          <Input type="password" placeholder="Long-lived access token (ads_read)" value={token} onChange={(e) => setToken(e.target.value)} className="bg-[#0f1219] border-white/10" data-testid="meta-token-input" />
          <Button onClick={() => connect.mutate()} disabled={connect.isPending} className="bg-blue-500 text-white hover:bg-blue-400" data-testid="meta-connect-btn">{connect.isPending ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : null} Securely Connect</Button>
        </Card>
      ) : (
        <>
          {(status?.needs_reauth || status?.token_alert === "expired") && (
            <div className="flex items-start gap-2 rounded-lg border border-red-500/25 bg-red-500/[0.08] text-red-200 px-4 py-3 text-sm" data-testid="meta-reauth-banner">
              <TriangleAlert className="h-4 w-4 mt-0.5 shrink-0" />
              <div>
                <b>Reconnect Meta required</b> — the access token has expired ({status?.last_sync_error || "Session has expired"}). Your previously synced Meta spend is <b>preserved</b> and still powers CAC/ROAS/profit. Paste a fresh access token below and click Reconnect — a fresh sync runs automatically and all dashboards update.
                <div className="flex flex-wrap gap-2 items-center mt-2">
                  <Input placeholder="New access token" value={token} onChange={(e) => setToken(e.target.value)} className="h-8 w-72 bg-[#0f1219] border-white/10 text-xs" data-testid="meta-reauth-token" />
                  <Button size="sm" onClick={() => reconnect.mutate()} disabled={reconnect.isPending} className="h-8 bg-blue-500 text-white" data-testid="meta-reconnect-btn">{reconnect.isPending ? "Reconnecting…" : "Reconnect & Sync"}</Button>
                </div>
              </div>
            </div>
          )}
          <Card className="bg-[#141821] border-white/5 p-5" data-testid="meta-connected-card">
            <div className="flex flex-wrap items-center gap-3">
              <Badge variant="outline" className="bg-emerald-500/15 text-emerald-300 border-emerald-500/25">Connected</Badge>
              <span className="text-sm text-slate-200">{status?.account_name} · {status?.currency} · {status?.insight_count} records</span>
              <span className="text-xs text-slate-500">{status?.last_synced_at ? `Last synced ${new Date(status.last_synced_at).toLocaleString()}` : "Not yet synced"}</span>
              <div className="ml-auto flex items-center gap-2">
                <Button onClick={() => sync.mutate()} disabled={sync.isPending || syncing} className="bg-blue-500 text-white hover:bg-blue-400" data-testid="meta-sync-btn">{syncing ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <RefreshCw className="h-4 w-4 mr-2" />} {syncing ? "Syncing…" : "Sync Meta Ads"}</Button>
                <Button variant="outline" onClick={() => disconnect.mutate()} className="border-white/10" data-testid="meta-disconnect-btn"><Unlink className="h-4 w-4 mr-2" /> Disconnect</Button>
              </div>
            </div>
            {(syncing || prog.finished) && (
              <p className={`mt-3 text-xs ${prog.status === "failed" ? "text-red-400" : prog.status === "partial" ? "text-amber-400" : prog.status === "reconcile_required" ? "text-amber-400" : "text-slate-400"}`} data-testid="meta-sync-message">{prog.message}</p>
            )}
          </Card>

          {/* Sync reconciliation — honest status (#11/#12) */}
          {status?.reconciliation && (
            <Card className="bg-[#141821] border-white/5 p-5" data-testid="meta-reconciliation-card">
              <div className="flex items-center gap-2 mb-3">
                <p className="text-sm font-medium text-slate-200">Sync Reconciliation</p>
                {status.reconciliation.reconciled
                  ? <Badge variant="outline" className="bg-emerald-500/15 text-emerald-300 border-emerald-500/25" data-testid="meta-recon-badge">Reconciled ✓</Badge>
                  : <Badge variant="outline" className="bg-amber-500/15 text-amber-300 border-amber-500/25" data-testid="meta-recon-badge">Reconciliation required</Badge>}
                {status.last_successful_sync_at && <span className="text-[11px] text-slate-500">Last successful sync {new Date(status.last_successful_sync_at).toLocaleString()}</span>}
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3 text-xs">
                <div data-testid="meta-recon-api"><p className="text-slate-500">Meta API spend</p><p className="text-slate-100 font-semibold tabular-nums mt-0.5">{inr2(status.reconciliation.meta_api_spend)}</p></div>
                <div data-testid="meta-recon-db"><p className="text-slate-500">Database spend</p><p className="text-slate-100 font-semibold tabular-nums mt-0.5">{inr2(status.reconciliation.db_spend)}</p></div>
                <div data-testid="meta-recon-diff"><p className="text-slate-500">Discrepancy</p><p className={`font-semibold tabular-nums mt-0.5 ${status.reconciliation.reconciled ? "text-emerald-300" : "text-amber-300"}`}>{inr2(status.reconciliation.discrepancy)}</p></div>
                <div data-testid="meta-recon-fetched"><p className="text-slate-500">Records fetched</p><p className="text-slate-100 font-semibold tabular-nums mt-0.5">{num(status.reconciliation.records_fetched)}</p></div>
                <div data-testid="meta-recon-inserted"><p className="text-slate-500">Inserted</p><p className="text-slate-100 font-semibold tabular-nums mt-0.5">{num(status.reconciliation.records_inserted)}</p></div>
                <div data-testid="meta-recon-updated"><p className="text-slate-500">Updated</p><p className="text-slate-100 font-semibold tabular-nums mt-0.5">{num(status.reconciliation.records_updated)}</p></div>
              </div>
              {status.reconciliation.date_range && (
                <p className="text-[11px] text-slate-500 mt-3 flex items-start gap-1.5"><Info className="h-3.5 w-3.5 mt-0.5 shrink-0" />
                  Range {status.reconciliation.date_range.since} → {status.reconciliation.date_range.until} (ad account timezone, includes today). Base Ad Spend reconciles against Meta API account-level spend within tolerance; tax is applied once on top.</p>
              )}
            </Card>
          )}

          {/* Tax setting */}
          <Card className="bg-[#141821] border-white/5 p-5" data-testid="meta-tax-settings">
            <p className="text-sm font-medium text-slate-200 mb-1">Ad Cost Accounting (Settings)</p>
            <p className="text-xs text-slate-500 mb-3">Total Ad Cost = Base Ad Spend + tax. This Total Ad Cost is used for profit, expense & CAC/ROAS math. Not applied twice if Meta ever returns tax-inclusive billing.</p>
            <div className="flex items-center gap-2">
              <span className="text-xs text-slate-400">Meta Ads tax rate (%)</span>
              <Input type="number" value={taxInput} onChange={(e) => setTaxInput(e.target.value)} className="w-24 h-8 bg-[#0f1219] border-white/10" data-testid="meta-tax-input" />
              <Button size="sm" onClick={() => saveTax.mutate()} disabled={saveTax.isPending} className="h-8 bg-amber-400 text-black hover:bg-amber-300" data-testid="meta-tax-save">Save</Button>
            </div>
          </Card>

          {isLoading || !data ? <div className="grid place-items-center h-40 text-slate-400"><Loader2 className="h-6 w-6 animate-spin" /></div> : (
            <>
              {/* Cost breakdown */}
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-3 gap-3" data-testid="meta-cost-grid">
                <Stat l="Base Ad Spend" v={inr(data.base_ad_spend)} sub="imported from Meta" testid="meta-base-spend" />
                <Stat l={`Tax Amount (${data.tax_rate}%)`} v={inr(data.tax_amount)} testid="meta-tax-amount" />
                <Stat l="Total Ad Cost" v={inr(data.total_ad_cost)} accent big sub="base + tax · used in profit math" testid="meta-total-cost" />
              </div>

              {/* Spend windows */}
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3" data-testid="meta-spend-grid">
                <Stat l="Total Ad Spend" v={inr(data.base_ad_spend)} testid="meta-total-spend" />
                <Stat l="Today" v={inr(data.today_spend)} testid="meta-today" />
                <Stat l="This Week" v={inr(data.week_spend)} testid="meta-week" />
                <Stat l="This Month" v={inr(data.month_spend)} testid="meta-month" />
                <Stat l="Last Month" v={inr(data.last_month_spend)} testid="meta-last-month" />
              </div>

              {/* Efficiency + ROAS */}
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3" data-testid="meta-efficiency-grid">
                <Stat l="CPM" v={inr2(t.cpm)} testid="meta-cpm" />
                <Stat l="CPC" v={inr2(t.cpc)} testid="meta-cpc" />
                <Stat l="CTR" v={`${t.ctr || 0}%`} testid="meta-ctr" />
                <Stat l="Meta ROAS" v={`${t.roas || 0}x`} accent sub="Meta value ÷ base spend" testid="meta-roas" />
              </div>

              {/* Separation of sources: CAC & True ROAS */}
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                <Card className="bg-[#141821] border-white/5 p-5" data-testid="meta-attributed-card">
                  <p className="text-sm font-medium text-blue-300 mb-2 flex items-center gap-1.5"><Facebook className="h-4 w-4" /> Meta-attributed (advertising view)</p>
                  <div className="space-y-1.5 text-sm text-slate-300">
                    <p className="flex justify-between"><span className="text-slate-500">Meta purchases</span><span>{num(data.meta_attributed.purchases)}</span></p>
                    <p className="flex justify-between"><span className="text-slate-500">Meta purchase value</span><span>{inr(data.meta_attributed.purchase_value)}</span></p>
                    <p className="text-[11px] text-slate-500 border-t border-white/5 pt-2 flex items-start gap-1.5"><Info className="h-3.5 w-3.5 mt-0.5 shrink-0" />{data.meta_attributed.source}</p>
                  </div>
                </Card>
                <Card className="bg-[#141821] border-white/5 p-5" data-testid="meta-truth-card">
                  <p className="text-sm font-medium text-amber-300 mb-2 flex items-center gap-1.5"><TrendingUp className="h-4 w-4" /> Business truth (Shiprocket authoritative)</p>
                  <div className="space-y-1.5 text-sm text-slate-300">
                    <p className="flex justify-between"><span className="text-slate-500">Shiprocket orders</span><span>{num(data.shiprocket_ref.orders)}</span></p>
                    <p className="flex justify-between"><span className="text-slate-500">Shiprocket net revenue</span><span>{inr(data.shiprocket_ref.net_revenue)}</span></p>
                    <p className="flex justify-between"><span className="text-slate-500">CAC (Total Ad Cost ÷ orders)</span><span className="text-amber-300 font-medium">{data.cac != null ? inr2(data.cac) : "—"}</span></p>
                    <p className="flex justify-between"><span className="text-slate-500">True ROAS (revenue ÷ Total Ad Cost)</span><span className="text-emerald-300 font-medium">{data.true_roas != null ? `${data.true_roas}x` : "—"}</span></p>
                    <p className="text-[11px] text-slate-500 border-t border-white/5 pt-2">Meta-attributed purchases are NOT mixed with Shiprocket orders. CAC & True ROAS use Total Ad Cost (incl. tax).</p>
                  </div>
                </Card>
              </div>

              {/* Spend trend */}
              {data.series?.length > 0 && (
                <Card className="bg-[#141821] border-white/5 p-4" data-testid="meta-trend">
                  <p className="text-sm font-medium text-slate-200 mb-3">Daily Ad Spend</p>
                  <div className="h-56"><ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={data.series}>
                      <defs><linearGradient id="ms" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#3b82f6" stopOpacity={0.5} /><stop offset="100%" stopColor="#3b82f6" stopOpacity={0} /></linearGradient></defs>
                      <CartesianGrid strokeDasharray="3 3" stroke="#ffffff10" />
                      <XAxis dataKey="date" tick={{ fill: "#64748b", fontSize: 10 }} tickFormatter={(d) => (d || "").slice(5)} minTickGap={30} />
                      <YAxis tick={{ fill: "#64748b", fontSize: 10 }} tickFormatter={(v) => `₹${Math.round(v / 1000)}k`} />
                      <Tooltip contentStyle={{ background: "#0f1219", border: "1px solid #ffffff15", borderRadius: 8 }} formatter={(v) => inr(v)} />
                      <Area type="monotone" dataKey="spend" stroke="#3b82f6" fill="url(#ms)" strokeWidth={2} />
                    </AreaChart>
                  </ResponsiveContainer></div>
                </Card>
              )}

              {/* Level tables */}
              <LevelTable title="Campaign-level spend" rows={data.by_campaign} idLabel="Campaign" testid="meta-campaigns" />
              <LevelTable title="Ad-set-level spend" rows={data.by_adset} idLabel="Ad Set" testid="meta-adsets" />
              <LevelTable title="Ad-level spend" rows={data.by_ad} idLabel="Ad" testid="meta-ads-table" />

              <p className="text-xs text-slate-500 flex items-start gap-1.5"><Info className="h-3.5 w-3.5 mt-0.5 shrink-0" />{data.note}</p>
            </>
          )}
        </>
      )}
    </div>
  );
}
