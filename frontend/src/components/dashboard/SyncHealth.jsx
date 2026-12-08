import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Archive, Loader2, RotateCcw } from "lucide-react";
import { toast } from "sonner";
import api from "@/lib/api";
import { Button } from "@/components/ui/button";
import { inr, Section } from "@/components/profit/ui";

const fmtTime = (t) => (t ? new Date(t).toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "never");

function Cell({ label, value, sub, testid, tone = "text-slate-200" }) {
  return (
    <div className="rounded-lg border border-white/10 bg-[#0f1219] p-3" data-testid={testid}>
      <p className="text-[11px] uppercase tracking-wider text-slate-500">{label}</p>
      <p className={`text-lg font-semibold tabular-nums ${tone}`}>{value}</p>
      {sub && <p className="text-[11px] text-slate-500">{sub}</p>}
    </div>
  );
}

export function SyncHealth() {
  const qc = useQueryClient();
  const { data: h, isLoading } = useQuery({ queryKey: ["sync-health"], queryFn: async () => (await api.get("/sync/health")).data });
  const full = useMutation({
    mutationFn: async () => (await api.post("/sync/all", null, { params: { full: true } })).data,
    onSuccess: () => { toast.message("FULL historical resync started — this re-checks every record and takes longer."); qc.invalidateQueries({ queryKey: ["sync-all-progress"] }); },
    onError: (e) => toast.error(e?.response?.data?.detail || "Could not start full resync"),
  });
  const startFull = () => {
    if (window.confirm("Run a FULL historical resync? This re-checks every order and shipment (slow). Normal Sync All is incremental and is what you usually need.")) full.mutate();
  };
  const a = h?.active_breakdown || {};
  return (
    <Section title="Sync health — active vs completed records" sub="Completed records are verified-finished journeys: they stay in every report but are skipped by routine per-order API calls. Sync All is incremental; full resync is only for exceptions." testid="sync-health"
      right={<Button size="sm" variant="outline" className="h-8" onClick={startFull} disabled={full.isPending || h?.last_run?.running} data-testid="sync-health-full-resync-btn">
        {full.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin mr-1" /> : <RotateCcw className="h-3.5 w-3.5 mr-1" />}Full historical resync</Button>}>
      {isLoading || !h ? <Loader2 className="h-5 w-5 animate-spin text-slate-500" /> : <div className="space-y-3">
        <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-2">
          <Cell label="Active monitored" value={h.active} testid="sync-health-active" tone="text-amber-500" />
          <Cell label="Completed archived" value={h.completed} sub={`of ${h.shipments_total} shipments`} testid="sync-health-completed" tone="text-emerald-500" />
          <Cell label="Updated last sync" value={h.last_run?.last_run_stats?.scanned ?? "—"} testid="sync-health-updated" />
          <Cell label="Newly completed" value={h.last_run?.last_run_stats?.newly_completed ?? "—"} testid="sync-health-newly-completed" tone="text-emerald-500" />
          <Cell label="Awaiting COD" value={a.awaiting_cod_remittance ?? 0} testid="sync-health-awaiting-cod" tone="text-amber-500" />
          <Cell label="Awaiting settlement" value={h.awaiting_settlement?.payments ?? 0} sub={inr(h.awaiting_settlement?.amount)} testid="sync-health-awaiting-settlement" tone="text-sky-500" />
          <Cell label="Awaiting RTO return" value={a.awaiting_rto_return ?? 0} testid="sync-health-awaiting-rto" tone="text-amber-500" />
          <Cell label="Failed / retry" value={h.failed_records} testid="sync-health-failed" tone={h.failed_records ? "text-red-400" : "text-slate-200"} />
        </div>
        <div className="flex flex-wrap gap-x-6 gap-y-1 text-[11px] text-slate-500" data-testid="sync-health-checkpoints">
          <span>Also active: {a.in_transit ?? 0} in transit · {a.unshipped ?? 0} unshipped · {a.incomplete_lifecycle_data ?? 0} missing lifecycle data{a.other ? ` · ${a.other} other` : ""}</span>
          {h.per_provider && <span data-testid="sync-health-providers">Shiprocket: {h.per_provider.shiprocket?.active} active / {h.per_provider.shiprocket?.completed} archived · Blitzship: {h.per_provider.blitzship?.active} active / {h.per_provider.blitzship?.completed} archived</span>}
          <span>Checkpoints — Shiprocket: {fmtTime(h.checkpoints?.shiprocket)} · Blitzship: {fmtTime(h.checkpoints?.blitzship)} · Razorpay: {fmtTime(h.checkpoints?.razorpay)} · Meta: {fmtTime(h.checkpoints?.meta)}</span>
          <span data-testid="sync-health-last-sync">Last sync: {h.last_run?.finished_at ? `${fmtTime(h.last_run.finished_at)} (${h.last_run.mode || "incremental"}${h.last_run.status ? `, ${h.last_run.status}` : ""})` : h.last_run?.running ? "running now" : "never"}</span>
        </div>
      </div>}
    </Section>
  );
}
