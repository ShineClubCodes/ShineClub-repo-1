import { useMemo, useState, useEffect, useRef } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import api, { formatApiErrorDetail } from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { toast } from "sonner";
import { Loader2, Truck, Link2, Unlink, RefreshCw, CheckCircle2, Search, Copy, Download, ArrowUpDown, TriangleAlert } from "lucide-react";
import BillingUploads from "@/pages/BillingUploads";
import { FinancialReconciliation } from "@/components/dashboard/FinancialReconciliation";
import { ReconciliationDashboard } from "@/components/dashboard/ReconciliationDashboard";
import { ShiprocketBills } from "@/components/dashboard/ShiprocketBills";

const inr = (n) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n || 0);
const LIVE = ["Pending", "Processing", "Pickup Pending", "Picked Up", "In Transit"];
const iso = (d) => d.toISOString().slice(0, 10);
function range(id) {
  const now = new Date(); const t = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  if (id === "today") return [iso(t), iso(t)];
  if (id === "week") { const s = new Date(t); s.setDate(t.getDate() - 6); return [iso(s), iso(t)]; }
  if (id === "month") return [iso(new Date(now.getFullYear(), now.getMonth(), 1)), iso(t)];
  if (id === "last_month") return [iso(new Date(now.getFullYear(), now.getMonth() - 1, 1)), iso(new Date(now.getFullYear(), now.getMonth(), 0))];
  return [null, null];
}
const tone = (s) => {
  const x = (s || "").toLowerCase();
  if (x === "delivered") return "bg-emerald-500/15 text-emerald-300 border-emerald-500/20";
  if (x.includes("rto") || x.includes("cancel") || x.includes("fail") || x.includes("return")) return "bg-red-500/15 text-red-300 border-red-500/20";
  if (x.includes("transit") || x.includes("picked") || x.includes("processing") || x.includes("ndr")) return "bg-amber-500/15 text-amber-300 border-amber-500/20";
  return "bg-slate-500/15 text-slate-300 border-slate-500/20";
};
// amount received / pending per order using real status + payment method
function received(o) {
  if (o.is_cod) return o.normalized_status === "Delivered" ? (o.payment || 0) : 0;
  return ["Cancelled", "Returned"].includes(o.normalized_status) ? 0 : (o.payment || 0);
}
function pending(o) { return o.is_cod && LIVE.includes(o.normalized_status) ? (o.payment || 0) : 0; }

const STATUS_FILTERS = [
  ["all", "All"], ["non_rto", "Non-RTO"], ["pending", "New"], ["processing", "Processing"],
  ["in_transit", "In Transit"], ["delivered", "Delivered"], ["cancelled", "Cancelled"],
  ["rto", "RTO"], ["rto_initiated", "RTO Initiated"], ["rto_in_transit", "RTO In Transit"], ["rto_received", "RTO Received"],
];
const SORTS = [
  ["order_date", "Date"], ["payment", "Gross"], ["discount", "Discount"], ["net_revenue", "Net Rev"], ["quantity", "Qty"],
];

export default function ShiprocketIntegration() {
  const qc = useQueryClient();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [rng, setRng] = useState("all");
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [sortKey, setSortKey] = useState("order_date");
  const [sortDir, setSortDir] = useState(-1);
  const [detailId, setDetailId] = useState(null);
  const [start, end] = useMemo(() => range(rng), [rng]);

  const { data: status } = useQuery({ queryKey: ["sr-status"], queryFn: async () => (await api.get("/shiprocket/status")).data, refetchInterval: (d) => (d?.sync?.running ? 1500 : false) });
  const connected = status?.status === "connected";
  const syncing = status?.sync?.running;

  // when a sync finishes, refresh all dashboard-derived data so it reads latest DB values
  const wasSyncing = useRef(false);
  useEffect(() => {
    if (wasSyncing.current && !syncing) {
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["rto-table"] });
      qc.invalidateQueries({ queryKey: ["sr-recon"] });
      qc.invalidateQueries({ queryKey: ["sr-billing"] });
      qc.invalidateQueries({ queryKey: ["sr-orders"] });
    }
    wasSyncing.current = syncing;
  }, [syncing, qc]);

  const { data } = useQuery({
    queryKey: ["sr-orders", start, end, search, statusFilter],
    enabled: connected,
    queryFn: async () => (await api.get("/shiprocket/orders", { params: { start, end, search: search || undefined, status_filter: statusFilter } })).data,
  });
  const { data: detail } = useQuery({ queryKey: ["sr-order", detailId], enabled: !!detailId, queryFn: async () => (await api.get(`/shiprocket/orders/${detailId}`)).data });

  const connect = useMutation({ mutationFn: async () => (await api.post("/shiprocket/connect", { email, password })).data, onSuccess: (d) => { toast.success(`Connected: ${d.company_name}`); setPassword(""); qc.invalidateQueries({ queryKey: ["sr-status"] }); }, onError: (e) => toast.error(formatApiErrorDetail(e.response?.data?.detail)) });
  const sync = useMutation({ mutationFn: async () => (await api.post("/shiprocket/sync")).data, onSuccess: () => { toast.success("Sync started — importing all orders…"); qc.invalidateQueries({ queryKey: ["sr-status"] }); }, onError: (e) => toast.error(formatApiErrorDetail(e.response?.data?.detail)) });
  const rotateToken = useMutation({ mutationFn: async () => (await api.post("/shiprocket/rotate-webhook-token")).data, onSuccess: (d) => { toast.success("Token rotated — copy the new value into Shiprocket"); if (d?.webhook_token) { navigator.clipboard.writeText(d.webhook_token); toast.message("New token copied to clipboard"); } qc.invalidateQueries({ queryKey: ["sr-status"] }); }, onError: (e) => toast.error(formatApiErrorDetail(e.response?.data?.detail)) });
  const syncCharges = useMutation({ mutationFn: async () => (await api.post("/shiprocket/sync-charges")).data, onSuccess: () => { toast.success("Refreshing actual billing charges from Shiprocket…"); qc.invalidateQueries({ queryKey: ["sr-status"] }); }, onError: (e) => toast.error(formatApiErrorDetail(e.response?.data?.detail)) });
  const disconnect = useMutation({ mutationFn: async () => (await api.post("/shiprocket/disconnect")).data, onSuccess: () => { toast.success("Disconnected"); qc.invalidateQueries({ queryKey: ["sr-status"] }); } });

  const orders = useMemo(() => {
    const arr = [...(data?.orders || [])];
    arr.sort((a, b) => { const x = a[sortKey] ?? ""; const y = b[sortKey] ?? ""; return (x < y ? -1 : x > y ? 1 : 0) * sortDir; });
    return arr;
  }, [data, sortKey, sortDir]);
  const prog = status?.sync || {};
  const pct = prog.total ? Math.min(100, Math.round((prog.done / prog.total) * 100)) : 0;
  const setSort = (k) => { if (sortKey === k) setSortDir(-sortDir); else { setSortKey(k); setSortDir(-1); } };

  const exportCsv = () => {
    const base = process.env.REACT_APP_BACKEND_URL;
    const p = new URLSearchParams({ status_filter: statusFilter, ...(start ? { start } : {}), ...(end ? { end } : {}) });
    window.open(`${base}/api/shiprocket/orders.csv?${p.toString()}`, "_blank");
  };

  return (
    <div className="space-y-6" data-testid="shiprocket-panel">
      <h2 className="text-2xl font-semibold tracking-tight flex items-center gap-2"><Truck className="h-6 w-6 text-emerald-400" /> Shiprocket</h2>

      <Card className="p-5 bg-[#141821] border-white/5">
        <div className="flex items-center justify-between mb-3">
          <p className="text-sm font-medium text-slate-200">Connection</p>
          {connected ? <span className="text-sm text-emerald-400 flex items-center gap-1.5" data-testid="sr-connected"><CheckCircle2 className="h-4 w-4" /> Connected</span> : <span className="text-sm text-slate-500">Not Connected</span>}
        </div>
        {connected ? (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="text-sm text-slate-300"><p>Account: <span className="text-slate-100 font-medium">{status.company_name || status.api_user}</span></p><p className="text-slate-500 mt-0.5" data-testid="sr-population-line"><b className="text-slate-300">{status.total_shipments ?? 0}</b> shipments · <b className="text-slate-400">{status.matched_shipments ?? status.matched_order_subset ?? 0}</b> Shopify-matched · <b className="text-slate-400">{status.unmatched_shipments ?? 0}</b> unmatched · last synced {status.last_synced_at_ist || "never"}</p></div>
              <div className="flex gap-2">
                <Button onClick={() => sync.mutate()} disabled={sync.isPending || syncing} className="bg-amber-400 text-black hover:bg-amber-300" data-testid="sr-sync">{syncing ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <RefreshCw className="h-4 w-4 mr-2" />} {syncing ? "Syncing…" : "Sync Now"}</Button>
                <Button variant="outline" onClick={() => syncCharges.mutate()} disabled={syncCharges.isPending || syncing} className="border-emerald-500/30 text-emerald-300 hover:bg-emerald-500/10" data-testid="sr-sync-charges">{syncCharges.isPending ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <RefreshCw className="h-4 w-4 mr-2" />} Sync Billing</Button>
                <Button variant="outline" onClick={() => disconnect.mutate()} className="border-white/10" data-testid="sr-disconnect"><Unlink className="h-4 w-4 mr-2" /> Disconnect</Button>
              </div>
            </div>
            {(syncing || prog.finished) && (<div data-testid="sr-progress"><div className="flex justify-between text-xs mb-1"><span className={prog.status === "failed" ? "text-red-400" : prog.status === "partial" ? "text-amber-400" : "text-slate-400"} data-testid="sr-progress-message">{prog.message}</span>{prog.total ? <span className="text-slate-400">{prog.done} / {prog.total}</span> : null}</div><div className="h-2 rounded bg-white/5 overflow-hidden"><div className={`h-full transition-all ${prog.status === "failed" ? "bg-red-500" : prog.status === "partial" ? "bg-amber-500" : "bg-emerald-500"}`} style={{ width: `${prog.finished ? 100 : pct}%` }} /></div>{prog.finished && (prog.failed_components || []).length > 0 && <p className="text-[11px] text-red-400 mt-1">Failed components: {prog.failed_components.join(", ")}. Other components remain updated.</p>}</div>)}
            <p className="text-[11px] text-slate-500 -mt-2">One click runs the complete refresh: Orders → Shipments → Billing → RTO → Reconciliation → Dashboard. Idempotent (no duplicates). "Sync Billing" is optional for a charges-only refresh.</p>
            <div className="text-xs text-slate-500 border-t border-white/5 pt-3">
              <p>Webhook URL (Shiprocket → Settings → API → Webhooks):</p>
              <div className="flex items-center gap-2 mt-1"><code className="bg-black/30 rounded px-2 py-1 text-slate-300 truncate max-w-md">{status.webhook_url}</code><Button size="sm" variant="ghost" onClick={() => { navigator.clipboard.writeText(status.webhook_url); toast.success("Copied"); }}><Copy className="h-3.5 w-3.5" /></Button></div>
              <p className="mt-1 flex items-center gap-2">Security token (x-api-key): <code className="text-slate-400" data-testid="sr-webhook-token-masked">{status.webhook_token_masked || "••••••"}</code>
                <Button size="sm" variant="outline" className="h-6 border-red-500/30 text-red-300 text-[11px]" data-testid="sr-rotate-token" onClick={() => rotateToken.mutate()} disabled={rotateToken.isPending}>Rotate token</Button>
              </p>
              <p className="mt-1 text-[11px] text-slate-500">The token is stored server-side and masked here. If it was exposed, rotate it and update the new value in your Shiprocket webhook config.</p>
              {status.tracking_sync?.state === "stale" && (
                <p className="mt-2 text-[11px] text-amber-300 flex items-start gap-1.5" data-testid="sr-tracking-stale"><TriangleAlert className="h-3.5 w-3.5 mt-0.5 shrink-0" />Tracking refresh incomplete ({status.tracking_sync.failed_calls}/{status.tracking_sync.total_calls} courier-track calls failed). Last-known shipment statuses are retained — authoritative counts (from /shipments) are unaffected. Re-run Sync Now to retry.</p>
              )}
            </div>
          </div>
        ) : (
          <div className="space-y-3 max-w-lg">
            <p className="text-xs text-slate-500">Create an API user in Shiprocket → Settings → API → Configure, then enter its credentials. Stored encrypted, server-side only.</p>
            <div><Label className="text-slate-300">API User Email</Label><Input value={email} onChange={(e) => setEmail(e.target.value)} className="mt-1 bg-[#0f1219] border-white/10" data-testid="sr-email" /></div>
            <div><Label className="text-slate-300">API User Password</Label><Input type="password" value={password} onChange={(e) => setPassword(e.target.value)} className="mt-1 bg-[#0f1219] border-white/10" data-testid="sr-password" /></div>
            <Button onClick={() => connect.mutate()} disabled={connect.isPending || !email || !password} className="bg-emerald-500 text-black hover:bg-emerald-400" data-testid="sr-connect">{connect.isPending ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <Link2 className="h-4 w-4 mr-2" />} Connect Shiprocket</Button>
          </div>
        )}
      </Card>

      {connected && (
        <>
          <ShiprocketBills />
          <FinancialReconciliation />
          <BillingUploads />
          <div className="flex flex-wrap items-center gap-1.5">
            {[["all", "All time"], ["today", "Today"], ["week", "This Week"], ["month", "This Month"], ["last_month", "Last Month"]].map(([id, l]) => <Button key={id} size="sm" variant={rng === id ? "default" : "outline"} onClick={() => setRng(id)} className={rng === id ? "bg-amber-400 text-black" : "border-white/10 text-slate-300"} data-testid={`sr-range-${id}`}>{l}</Button>)}
            <div className="relative"><Search className="h-4 w-4 absolute left-2.5 top-2.5 text-slate-500" /><Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Order ID, AWB, courier…" className="pl-8 w-56 bg-[#141821] border-white/10" data-testid="sr-search" /></div>
            <Button size="sm" variant="outline" onClick={exportCsv} className="border-white/10 text-slate-200" data-testid="sr-export-csv"><Download className="h-4 w-4 mr-1.5" /> Export CSV</Button>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {STATUS_FILTERS.map(([id, l]) => <Button key={id} size="sm" variant={statusFilter === id ? "default" : "outline"} onClick={() => setStatusFilter(id)} className={statusFilter === id ? "bg-slate-600 text-white" : "border-white/10 text-slate-400"} data-testid={`sr-filter-${id}`}>{l}</Button>)}
          </div>
          <div className="flex flex-wrap items-center gap-1.5 text-xs text-slate-500">Sort:{SORTS.map(([k, l]) => <Button key={k} size="sm" variant="ghost" onClick={() => setSort(k)} className={`h-7 ${sortKey === k ? "text-amber-300" : "text-slate-400"}`} data-testid={`sr-sort-${k}`}>{l} <ArrowUpDown className="h-3 w-3 ml-1" /></Button>)}</div>

          <Card className="bg-[#141821] border-white/5 overflow-hidden" data-testid="sr-orders-table">
            <div className="overflow-x-auto"><Table>
              <TableHeader><TableRow className="border-white/5 hover:bg-transparent">{["Order ID", "Date", "Qty", "Gross", "Discount", "Net Rev", "Received", "Pending", "Status", "Fwd Ship", "RTO Cost", "Courier", "AWB", "Delivered", "RTO"].map((h) => <TableHead key={h} className="text-slate-400 whitespace-nowrap">{h}</TableHead>)}</TableRow></TableHeader>
              <TableBody>
                {orders.length === 0 ? <TableRow><TableCell colSpan={15} className="h-24 text-center text-slate-500">{syncing ? "Importing…" : "No orders. Click Sync Now."}</TableCell></TableRow>
                  : orders.map((o) => (
                    <TableRow key={o.id} className="border-white/5 cursor-pointer hover:bg-white/5" onClick={() => setDetailId(o.external_order_id || o.shiprocket_order_id)} data-testid={`sr-order-row-${o.external_order_id}`}>
                      <TableCell className="text-slate-200">{o.external_order_id}</TableCell>
                      <TableCell className="text-slate-400 whitespace-nowrap">{(o.order_date || "").slice(0, 10)}</TableCell>
                      <TableCell className="tabular-nums">{o.quantity}</TableCell>
                      <TableCell className="tabular-nums">{inr(o.payment)}</TableCell>
                      <TableCell className="tabular-nums text-slate-400">{inr(o.discount)}</TableCell>
                      <TableCell className="tabular-nums text-slate-100">{inr(o.net_revenue)}</TableCell>
                      <TableCell className="tabular-nums text-emerald-300">{inr(received(o))}</TableCell>
                      <TableCell className="tabular-nums text-amber-300">{inr(pending(o))}</TableCell>
                      <TableCell><Badge variant="outline" className={tone(o.normalized_status)}>{o.normalized_status}</Badge></TableCell>
                      <TableCell className="tabular-nums text-slate-300">{o.forward_freight != null ? inr(o.forward_freight) : <span className="text-slate-600 italic">N/A</span>}</TableCell>
                      <TableCell className="tabular-nums text-red-300">{o.rto_freight ? inr(o.rto_freight) : <span className="text-slate-600 italic">—</span>}</TableCell>
                      <TableCell className="text-slate-300">{o.courier_name || "—"}</TableCell>
                      <TableCell className="text-slate-400">{o.awb_number || "—"}</TableCell>
                      <TableCell className="text-slate-400 whitespace-nowrap">{(o.delivered_date || "").slice(0, 10) || "—"}</TableCell>
                      <TableCell className="text-slate-400">{o.rto_status}</TableCell>
                    </TableRow>
                  ))}
              </TableBody>
            </Table></div>
          </Card>
        </>
      )}

      <Dialog open={!!detailId} onOpenChange={(v) => !v && setDetailId(null)}>
        <DialogContent className="bg-[#141821] border-white/10 max-w-2xl max-h-[85vh] overflow-y-auto" data-testid="sr-order-detail">
          <DialogHeader><DialogTitle className="text-slate-100">Order {detail?.external_order_id}</DialogTitle></DialogHeader>
          {!detail ? <div className="py-8 grid place-items-center"><Loader2 className="h-5 w-5 animate-spin text-slate-400" /></div> : (
            <div className="space-y-3 text-sm">
              <div className="grid grid-cols-2 gap-2">
                {[["Date", (detail.order_date || "").slice(0, 10)], ["Status", detail.normalized_status], ["Shiprocket status", detail.original_status], ["Quantity", detail.quantity], ["Gross value", inr(detail.payment)], ["Discount", inr(detail.discount)], ["Net revenue", inr(detail.net_revenue)], ["Payment method", detail.payment_method], ["Courier", detail.courier_name || "—"], ["AWB", detail.awb_number || "—"], ["Zone", detail.sr_zone || "—"], ["Applied wt (kg)", detail.applied_weight ?? "—"], ["Charged wt (kg)", detail.charged_weight ?? "—"], ["Shipped", (detail.shipped_date || "").slice(0, 10) || "—"], ["Delivered", (detail.delivered_date || "").slice(0, 10) || "—"], ["RTO status", detail.rto_status], ["Forward freight", detail.forward_freight != null ? inr(detail.forward_freight) : <span className="italic text-slate-600">N/A</span>], ["RTO return freight", detail.rto_freight ? inr(detail.rto_freight) : <span className="italic text-slate-600">—</span>], ["COD fee", detail.cod_fee != null ? inr(detail.cod_fee) : <span className="italic text-slate-600">—</span>]].map(([l, v]) => <div key={l} className="flex justify-between border-b border-white/5 py-1"><span className="text-slate-500">{l}</span><span className="text-slate-200">{v}</span></div>)}
              </div>
              <div>
                <p className="text-slate-400 font-medium mt-2 mb-1">Items</p>
                {(detail.items || []).map((it, i) => <div key={i} className="flex justify-between text-slate-300 border-b border-white/5 py-1"><span>{it.name} <span className="text-slate-500">×{it.quantity}</span></span><span className="tabular-nums">{inr(it.net_total)}</span></div>)}
              </div>
              {(detail.events || []).length > 0 && (<div><p className="text-slate-400 font-medium mt-2 mb-1">Tracking events</p>{detail.events.map((e, i) => <div key={i} className="flex justify-between text-slate-400 text-xs py-0.5"><span>{e.status}</span><span>{(e.event_date || "").slice(0, 10)}</span></div>)}</div>)}
            </div>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}
