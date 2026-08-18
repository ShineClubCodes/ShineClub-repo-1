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
import { Loader2, Store, Link2, Unlink, RefreshCw, CheckCircle2, AlertTriangle, Search, Webhook } from "lucide-react";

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
const tone = (s) => s === "paid" ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/20"
  : ["refunded", "voided", "cancelled"].includes(s) ? "bg-red-500/15 text-red-300 border-red-500/20"
  : "bg-amber-500/15 text-amber-300 border-amber-500/20";

export default function ShopifyIntegration() {
  const qc = useQueryClient();
  const [shop, setShop] = useState("v50cde-7y.myshopify.com");
  const [cid, setCid] = useState("");
  const [secret, setSecret] = useState("");
  const [rng, setRng] = useState("all");
  const [search, setSearch] = useState("");
  const [rtoFilter, setRtoFilter] = useState("all");
  const [start, end] = useMemo(() => range(rng), [rng]);

  const { data: status } = useQuery({ queryKey: ["shopify-status"], queryFn: async () => (await api.get("/shopify/status")).data });
  const connected = ["connected", "scope_error"].includes(status?.status);
  const scopeError = status?.status === "scope_error";
  const { data } = useQuery({
    queryKey: ["shopify-orders", start, end, search],
    enabled: connected,
    queryFn: async () => (await api.get("/shopify/orders", { params: { start, end, search: search || undefined } })).data,
  });

  const connect = useMutation({
    mutationFn: async () => (await api.post("/shopify/connect", { shop_domain: shop, client_id: cid, client_secret: secret })).data,
    onSuccess: (d) => { toast.success(`Connected to ${d.store_name}`); setSecret(""); qc.invalidateQueries({ queryKey: ["shopify-status"] }); },
    onError: (e) => toast.error(formatApiErrorDetail(e.response?.data?.detail)),
  });
  const sync = useMutation({
    mutationFn: async () => (await api.post("/shopify/sync")).data,
    onSuccess: (d) => { toast.success(`Sync ${d.status}: +${d.created} new, ${d.updated} updated${d.failed ? `, ${d.failed} failed` : ""}`); qc.invalidateQueries({ queryKey: ["shopify-orders"] }); qc.invalidateQueries({ queryKey: ["shopify-status"] }); },
    onError: (e) => toast.error(formatApiErrorDetail(e.response?.data?.detail)),
  });
  const disconnect = useMutation({
    mutationFn: async () => (await api.post("/shopify/disconnect")).data,
    onSuccess: () => { toast.success("Disconnected"); qc.invalidateQueries({ queryKey: ["shopify-status"] }); },
  });
  const { data: hooks } = useQuery({
    queryKey: ["shopify-webhooks"],
    enabled: connected && !scopeError,
    retry: false,
    queryFn: async () => (await api.get("/shopify/webhooks")).data,
  });
  const registerHooks = useMutation({
    mutationFn: async () => (await api.post("/shopify/webhooks/register")).data,
    onSuccess: (d) => { toast.success(`Webhooks registered (${d.registered.length} topics)`); qc.invalidateQueries({ queryKey: ["shopify-webhooks"] }); qc.invalidateQueries({ queryKey: ["shopify-status"] }); },
    onError: (e) => toast.error(formatApiErrorDetail(e.response?.data?.detail)),
  });
  const refresh = useMutation({
    mutationFn: async () => (await api.post("/shopify/refresh")).data,
    onSuccess: (d) => { d.has_order_access ? toast.success(d.message) : toast.warning(d.message); qc.invalidateQueries({ queryKey: ["shopify-status"] }); },
    onError: (e) => toast.error(formatApiErrorDetail(e.response?.data?.detail)),
  });

  const s = data?.summary || {};
  let orders = data?.orders || [];
  if (rtoFilter !== "all") orders = orders.filter((o) => (o.rto_status || "Not Available") === rtoFilter);

  return (
    <div className="space-y-6" data-testid="shopify-panel">
      <h2 className="text-2xl font-semibold tracking-tight flex items-center gap-2"><Store className="h-6 w-6 text-emerald-400" /> Shopify</h2>

      {scopeError && (
        <div className="rounded-lg border border-red-500/30 bg-red-500/[0.07] px-4 py-3 text-sm text-red-200 space-y-1.5" data-testid="shopify-scope-error">
          <p className="font-medium flex items-center gap-1.5"><AlertTriangle className="h-4 w-4" /> Shopify needs permission to read your data</p>
          <p className="text-red-200/80">Your store is connected, but the access token currently carries <b>no order scopes</b> (granted: <span className="font-mono">{status?.granted_scopes ? status.granted_scopes : "none"}</span>). Configuring scopes alone is <b>not enough</b> — complete all three steps in the Shopify Dev Dashboard:</p>
          <ol className="list-decimal list-inside text-red-200/80 space-y-0.5">
            <li>Add Admin API scopes: <span className="font-mono text-red-100">read_orders, read_products, read_fulfillments, read_returns, read_all_orders</span></li>
            <li><b>Release a new app version</b> with these scopes.</li>
            <li><b>Click the "Install" (or "Update") button</b> on the app in the Dev Dashboard — this is the step that actually grants the scopes to your store. If it still shows none, <b>Uninstall then Install again</b>.</li>
          </ol>
          <p className="text-red-200/80">Then click <b>Refresh Permissions</b> and <b>Sync Now</b>. (Customer personal data is never stored — only order financials.)</p>
          <Button size="sm" onClick={() => refresh.mutate()} disabled={refresh.isPending} className="mt-1 bg-red-500/80 text-white hover:bg-red-500" data-testid="shopify-refresh">
            {refresh.isPending ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <RefreshCw className="h-4 w-4 mr-2" />} Refresh Permissions
          </Button>
        </div>
      )}

      {/* connection */}
      <Card className="p-5 bg-[#141821] border-white/5">
        <div className="flex items-center justify-between mb-3">
          <p className="text-sm font-medium text-slate-200">Connection</p>
          {scopeError ? (
            <span className="text-sm text-red-400 flex items-center gap-1.5" data-testid="shopify-scope-badge"><AlertTriangle className="h-4 w-4" /> Permission needed</span>
          ) : connected ? (
            <span className="text-sm text-emerald-400 flex items-center gap-1.5" data-testid="shopify-connected"><CheckCircle2 className="h-4 w-4" /> Connected</span>
          ) : status?.status === "auth_error" ? (
            <span className="text-sm text-red-400 flex items-center gap-1.5"><AlertTriangle className="h-4 w-4" /> Authentication Error</span>
          ) : (
            <span className="text-sm text-slate-500">Not Connected</span>
          )}
        </div>
        {connected ? (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="text-sm text-slate-300">
              <p>Store: <span className="text-slate-100 font-medium">{status.store_name}</span> <span className="text-slate-500">({status.shop_domain})</span></p>
              <p className="text-slate-500 mt-0.5">Last synced: {status.last_synced_at_ist || "never"}</p>
            </div>
            <div className="flex gap-2">
              <Button variant="outline" onClick={() => refresh.mutate()} disabled={refresh.isPending} className="border-white/10" data-testid="shopify-refresh-btn"><RefreshCw className="h-4 w-4 mr-2" /> Refresh Permissions</Button>
              <Button onClick={() => sync.mutate()} disabled={sync.isPending} className="bg-amber-400 text-black hover:bg-amber-300" data-testid="shopify-sync">
                {sync.isPending ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <RefreshCw className="h-4 w-4 mr-2" />} Sync Now
              </Button>
              <Button variant="outline" onClick={() => disconnect.mutate()} className="border-white/10" data-testid="shopify-disconnect"><Unlink className="h-4 w-4 mr-2" /> Disconnect</Button>
            </div>
          </div>
        ) : (
          <div className="space-y-3 max-w-lg">
            <div><Label className="text-slate-300">Store domain (.myshopify.com)</Label><Input value={shop} onChange={(e) => setShop(e.target.value)} className="mt-1 bg-[#0f1219] border-white/10" data-testid="shopify-domain" /></div>
            <div><Label className="text-slate-300">Client ID</Label><Input value={cid} onChange={(e) => setCid(e.target.value)} className="mt-1 bg-[#0f1219] border-white/10" data-testid="shopify-clientid" /></div>
            <div><Label className="text-slate-300">Client Secret</Label><Input type="password" value={secret} onChange={(e) => setSecret(e.target.value)} className="mt-1 bg-[#0f1219] border-white/10" data-testid="shopify-secret" /><p className="text-xs text-slate-500 mt-1">Stored encrypted, server-side only. Never sent back to the browser.</p></div>
            <Button onClick={() => connect.mutate()} disabled={connect.isPending || !cid || !secret} className="bg-emerald-500 text-black hover:bg-emerald-400" data-testid="shopify-connect">
              {connect.isPending ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <Link2 className="h-4 w-4 mr-2" />} Connect Shopify
            </Button>
          </div>
        )}
      </Card>

      {connected && (
        <>
          <Card className="p-5 bg-[#141821] border-white/5" data-testid="shopify-webhooks-card">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="text-sm">
                <p className="font-medium text-slate-200 flex items-center gap-1.5"><Webhook className="h-4 w-4 text-emerald-400" /> Real-time Webhooks</p>
                <p className="text-slate-500 mt-0.5">Auto-sync on order created, updated, fulfilled, cancelled & refunded — no manual sync needed.</p>
                {hooks?.webhooks?.length ? (
                  <div className="flex flex-wrap gap-1.5 mt-2" data-testid="shopify-webhook-topics">
                    {hooks.webhooks.map((w) => (
                      <Badge key={w.id} variant="outline" className="bg-emerald-500/10 text-emerald-300 border-emerald-500/20">{w.topic}</Badge>
                    ))}
                  </div>
                ) : (
                  <p className="text-slate-500 mt-1 text-xs">{status?.webhooks_registered ? "Registered" : "Not registered yet"}</p>
                )}
              </div>
              <Button onClick={() => registerHooks.mutate()} disabled={registerHooks.isPending || scopeError} variant="outline" className="border-white/10" data-testid="shopify-register-webhooks">
                {registerHooks.isPending ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <Webhook className="h-4 w-4 mr-2" />} {hooks?.webhooks?.length ? "Re-register" : "Register Webhooks"}
              </Button>
            </div>
          </Card>

          <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
            {[["Total Orders", s.total_orders], ["Paid Orders", s.paid_orders], ["Cancelled", s.cancelled_orders], ["Refunded", s.refunded_orders], ["Total Sales", inr(s.total_sales)], ["Refund Amount", inr(s.refund_amount)]].map(([l, v]) => (
              <Card key={l} className="p-4 bg-[#141821] border-white/5"><p className="text-[11px] uppercase tracking-wide text-slate-500">{l}</p><p className="mt-1.5 text-lg font-semibold tabular-nums">{v ?? 0}</p></Card>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {[["all", "All time"], ["today", "Today"], ["week", "This Week"], ["month", "This Month"], ["last_month", "Last Month"]].map(([id, l]) => (
              <Button key={id} size="sm" variant={rng === id ? "default" : "outline"} onClick={() => setRng(id)} className={rng === id ? "bg-amber-400 text-black" : "border-white/10 text-slate-300"} data-testid={`shopify-range-${id}`}>{l}</Button>
            ))}
            {["all", "Not RTO", "RTO Initiated", "RTO In Transit", "RTO Delivered", "RTO Received"].map((r) => (
              <Button key={r} size="sm" variant={rtoFilter === r ? "default" : "outline"} onClick={() => setRtoFilter(r)} className={rtoFilter === r ? "bg-slate-600 text-white" : "border-white/10 text-slate-400"} data-testid={`rto-${r}`}>{r === "all" ? "RTO: All" : r}</Button>
            ))}
            <div className="relative"><Search className="h-4 w-4 absolute left-2.5 top-2.5 text-slate-500" /><Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Order #, Shopify ID…" className="pl-8 w-64 bg-[#141821] border-white/10" data-testid="shopify-search" /></div>
          </div>

          <Card className="bg-[#141821] border-white/5 overflow-hidden" data-testid="shopify-orders-table">
            <div className="overflow-x-auto">
              <Table>
                <TableHeader><TableRow className="border-white/5 hover:bg-transparent">
                  {["Order #", "Date", "Subtotal", "Discount", "Shipping", "Tax", "Total", "Payment", "Fulfillment", "RTO"].map((h) => <TableHead key={h} className="text-slate-400 whitespace-nowrap">{h}</TableHead>)}
                </TableRow></TableHeader>
                <TableBody>
                  {orders.length === 0 ? (
                    <TableRow><TableCell colSpan={10} className="h-24 text-center text-slate-500">No orders. Click Sync Now.</TableCell></TableRow>
                  ) : orders.map((o) => (
                    <TableRow key={o.id} className="border-white/5">
                      <TableCell className="text-slate-200">{o.order_number}</TableCell>
                      <TableCell className="text-slate-400 whitespace-nowrap">{(o.placed_at || "").slice(0, 10)}</TableCell>
                      <TableCell className="tabular-nums">{inr(o.subtotal)}</TableCell>
                      <TableCell className="tabular-nums">{inr(o.total_discount)}</TableCell>
                      <TableCell className="tabular-nums text-slate-400">{o.shipping_charged == null ? "Not recorded" : inr(o.shipping_charged)}</TableCell>
                      <TableCell className="tabular-nums text-slate-400">{o.total_tax == null ? "Not recorded" : inr(o.total_tax)}</TableCell>
                      <TableCell className="tabular-nums text-slate-100">{inr(o.total_amount)}</TableCell>
                      <TableCell><Badge variant="outline" className={tone(o.financial_status)}>{o.financial_status || "—"}</Badge></TableCell>
                      <TableCell className="text-slate-300">{o.fulfillment_status || "unfulfilled"}</TableCell>
                      <TableCell className="text-slate-500">{o.rto_status || "Not Available"}</TableCell>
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
