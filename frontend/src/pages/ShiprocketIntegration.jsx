import { useMemo, useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import api, { formatApiErrorDetail } from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { toast } from "sonner";
import { Loader2, Truck, Link2, Unlink, RefreshCw, CheckCircle2, Search, Copy } from "lucide-react";

const inr = (n) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n || 0);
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

const STATUS_FILTERS = [
  ["all", "All"], ["non_rto", "Non-RTO"], ["pending", "Pending"], ["processing", "Processing"],
  ["in_transit", "In Transit"], ["delivered", "Delivered"], ["cancelled", "Cancelled"],
  ["rto", "RTO"], ["rto_initiated", "RTO Initiated"], ["rto_in_transit", "RTO In Transit"], ["rto_received", "RTO Received"],
];

export default function ShiprocketIntegration() {
  const qc = useQueryClient();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [rng, setRng] = useState("all");
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [start, end] = useMemo(() => range(rng), [rng]);

  const { data: status } = useQuery({ queryKey: ["sr-status"], queryFn: async () => (await api.get("/shiprocket/status")).data, refetchInterval: (d) => (d?.sync?.running ? 1500 : false) });
  const connected = status?.status === "connected";
  const syncing = status?.sync?.running;

  const { data } = useQuery({
    queryKey: ["sr-orders", start, end, search, statusFilter],
    enabled: connected,
    queryFn: async () => (await api.get("/shiprocket/orders", { params: { start, end, search: search || undefined, status_filter: statusFilter } })).data,
  });

  const connect = useMutation({
    mutationFn: async () => (await api.post("/shiprocket/connect", { email, password })).data,
    onSuccess: (d) => { toast.success(`Connected: ${d.company_name}`); setPassword(""); qc.invalidateQueries({ queryKey: ["sr-status"] }); },
    onError: (e) => toast.error(formatApiErrorDetail(e.response?.data?.detail)),
  });
  const sync = useMutation({
    mutationFn: async () => (await api.post("/shiprocket/sync")).data,
    onSuccess: () => { toast.success("Sync started — importing all orders…"); qc.invalidateQueries({ queryKey: ["sr-status"] }); },
    onError: (e) => toast.error(formatApiErrorDetail(e.response?.data?.detail)),
  });
  const disconnect = useMutation({
    mutationFn: async () => (await api.post("/shiprocket/disconnect")).data,
    onSuccess: () => { toast.success("Disconnected"); qc.invalidateQueries({ queryKey: ["sr-status"] }); },
  });

  const orders = data?.orders || [];
  const prog = status?.sync || {};
  const pct = prog.total ? Math.min(100, Math.round((prog.done / prog.total) * 100)) : 0;

  return (
    <div className="space-y-6" data-testid="shiprocket-panel">
      <h2 className="text-2xl font-semibold tracking-tight flex items-center gap-2"><Truck className="h-6 w-6 text-emerald-400" /> Shiprocket</h2>

      <Card className="p-5 bg-[#141821] border-white/5">
        <div className="flex items-center justify-between mb-3">
          <p className="text-sm font-medium text-slate-200">Connection</p>
          {connected ? (
            <span className="text-sm text-emerald-400 flex items-center gap-1.5" data-testid="sr-connected"><CheckCircle2 className="h-4 w-4" /> Connected</span>
          ) : <span className="text-sm text-slate-500">Not Connected</span>}
        </div>
        {connected ? (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="text-sm text-slate-300">
                <p>Account: <span className="text-slate-100 font-medium">{status.company_name || status.api_user}</span></p>
                <p className="text-slate-500 mt-0.5">Last synced: {status.last_synced_at_ist || "never"}</p>
              </div>
              <div className="flex gap-2">
                <Button onClick={() => sync.mutate()} disabled={sync.isPending || syncing} className="bg-amber-400 text-black hover:bg-amber-300" data-testid="sr-sync">
                  {syncing ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <RefreshCw className="h-4 w-4 mr-2" />} {syncing ? "Syncing…" : "Sync Now"}
                </Button>
                <Button variant="outline" onClick={() => disconnect.mutate()} className="border-white/10" data-testid="sr-disconnect"><Unlink className="h-4 w-4 mr-2" /> Disconnect</Button>
              </div>
            </div>
            {(syncing || prog.finished) && (
              <div data-testid="sr-progress">
                <div className="flex justify-between text-xs text-slate-400 mb-1"><span>{prog.message}</span>{prog.total ? <span>{prog.done} / {prog.total}</span> : null}</div>
                <div className="h-2 rounded bg-white/5 overflow-hidden"><div className="h-full bg-emerald-500 transition-all" style={{ width: `${pct}%` }} /></div>
              </div>
            )}
            <div className="text-xs text-slate-500 border-t border-white/5 pt-3">
              <p className="flex items-center gap-2">Webhook URL (paste in Shiprocket → Settings → API → Webhooks):</p>
              <div className="flex items-center gap-2 mt-1">
                <code className="bg-black/30 rounded px-2 py-1 text-slate-300 truncate max-w-md">{status.webhook_url}</code>
                <Button size="sm" variant="ghost" onClick={() => { navigator.clipboard.writeText(status.webhook_url); toast.success("Copied"); }}><Copy className="h-3.5 w-3.5" /></Button>
              </div>
              <p className="mt-1">Security token (x-api-key): <code className="text-slate-400">{status.webhook_token}</code></p>
            </div>
          </div>
        ) : (
          <div className="space-y-3 max-w-lg">
            <p className="text-xs text-slate-500">Create an API user in Shiprocket → Settings → API → Configure, then enter its credentials here. Stored encrypted, server-side only.</p>
            <div><Label className="text-slate-300">API User Email</Label><Input value={email} onChange={(e) => setEmail(e.target.value)} className="mt-1 bg-[#0f1219] border-white/10" data-testid="sr-email" /></div>
            <div><Label className="text-slate-300">API User Password</Label><Input type="password" value={password} onChange={(e) => setPassword(e.target.value)} className="mt-1 bg-[#0f1219] border-white/10" data-testid="sr-password" /></div>
            <Button onClick={() => connect.mutate()} disabled={connect.isPending || !email || !password} className="bg-emerald-500 text-black hover:bg-emerald-400" data-testid="sr-connect">
              {connect.isPending ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <Link2 className="h-4 w-4 mr-2" />} Connect Shiprocket
            </Button>
          </div>
        )}
      </Card>

      {connected && (
        <>
          <div className="flex flex-wrap items-center gap-1.5">
            {[["all", "All time"], ["today", "Today"], ["week", "This Week"], ["month", "This Month"], ["last_month", "Last Month"]].map(([id, l]) => (
              <Button key={id} size="sm" variant={rng === id ? "default" : "outline"} onClick={() => setRng(id)} className={rng === id ? "bg-amber-400 text-black" : "border-white/10 text-slate-300"} data-testid={`sr-range-${id}`}>{l}</Button>
            ))}
            <div className="relative"><Search className="h-4 w-4 absolute left-2.5 top-2.5 text-slate-500" /><Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Order ID, AWB, courier…" className="pl-8 w-64 bg-[#141821] border-white/10" data-testid="sr-search" /></div>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {STATUS_FILTERS.map(([id, l]) => (
              <Button key={id} size="sm" variant={statusFilter === id ? "default" : "outline"} onClick={() => setStatusFilter(id)} className={statusFilter === id ? "bg-slate-600 text-white" : "border-white/10 text-slate-400"} data-testid={`sr-filter-${id}`}>{l}</Button>
            ))}
          </div>

          <Card className="bg-[#141821] border-white/5 overflow-hidden" data-testid="sr-orders-table">
            <div className="overflow-x-auto">
              <Table>
                <TableHeader><TableRow className="border-white/5 hover:bg-transparent">
                  {["Order ID", "Date", "Qty", "Payment", "Discount", "Net Revenue", "Status", "Courier", "AWB", "Delivered", "RTO"].map((h) => <TableHead key={h} className="text-slate-400 whitespace-nowrap">{h}</TableHead>)}
                </TableRow></TableHeader>
                <TableBody>
                  {orders.length === 0 ? (
                    <TableRow><TableCell colSpan={11} className="h-24 text-center text-slate-500">{syncing ? "Importing…" : "No orders. Click Sync Now."}</TableCell></TableRow>
                  ) : orders.map((o) => (
                    <TableRow key={o.id} className="border-white/5">
                      <TableCell className="text-slate-200">{o.external_order_id}</TableCell>
                      <TableCell className="text-slate-400 whitespace-nowrap">{(o.order_date || "").slice(0, 10)}</TableCell>
                      <TableCell className="tabular-nums">{o.quantity}</TableCell>
                      <TableCell className="tabular-nums">{inr(o.payment)}</TableCell>
                      <TableCell className="tabular-nums text-slate-400">{inr(o.discount)}</TableCell>
                      <TableCell className="tabular-nums text-slate-100">{inr(o.net_revenue)}</TableCell>
                      <TableCell><Badge variant="outline" className={tone(o.normalized_status)}>{o.normalized_status}</Badge></TableCell>
                      <TableCell className="text-slate-300">{o.courier_name || "—"}</TableCell>
                      <TableCell className="text-slate-400">{o.awb_number || "—"}</TableCell>
                      <TableCell className="text-slate-400 whitespace-nowrap">{o.delivered_date || "—"}</TableCell>
                      <TableCell className="text-slate-400">{o.rto_status}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </Card>
        </>
      )}
    </div>
  );
}
