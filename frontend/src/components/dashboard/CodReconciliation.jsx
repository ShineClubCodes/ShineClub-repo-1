import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Upload, Trash2 } from "lucide-react";
import { toast } from "sonner";
import api from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { inr, Section } from "@/components/profit/ui";

const SRC = ({ s }) => <span className="text-[10px] uppercase tracking-wider text-slate-500">Source: {s}</span>;
const TIMING = {
  not_yet_eligible: "Not yet eligible (per Shiprocket report)", eligible_not_remitted: "Eligible, not yet remitted (per report)",
  remittance_initiated: "Remittance initiated (Shiprocket status)", within_plan_window: "Within your plan's remittance window",
  past_plan_window: "Past your plan's remittance window", timing_unavailable: "Timing classification unavailable",
};

function Balance({ b, testid }) {
  return (
    <div className="rounded-lg border border-white/10 bg-[#0f1219] p-4" data-testid={testid}>
      <p className="text-xs uppercase tracking-wider text-slate-400">{b.label}</p>
      <p className="text-2xl font-semibold tabular-nums text-amber-500 mt-1" data-testid={`${testid}-amount`}>{inr(b.pending.amount)}</p>
      <p className="text-xs text-slate-500">{b.pending.orders} delivered COD orders not yet remitted</p>
      <div className="grid grid-cols-3 gap-2 mt-3 text-xs">
        <div><p className="text-slate-500">COD delivered</p><p className="tabular-nums text-slate-200">{inr(b.delivered_total.amount)}</p></div>
        <div><p className="text-slate-500">COD remitted</p><p className="tabular-nums text-emerald-500">{inr(b.remitted.amount)}</p></div>
        <div><p className="text-slate-500">COD pending</p><p className="tabular-nums text-amber-500">{inr(b.pending.amount)}</p></div>
      </div>
      <p className="text-[11px] mt-2 text-slate-500" data-testid={`${testid}-reconciles`}>{b.reconciles ? "✓ delivered = remitted + pending" : "✗ does not reconcile"}{b.remitted_date_unknown?.orders ? ` · ${b.remitted_date_unknown.orders} remitted (date unknown)` : ""}</p>
      <p className="text-[11px] text-slate-500 mt-1">{b.note}</p>
      {b.data_checked_at && <p className="text-[11px] text-slate-500">Remittance status last checked: {new Date(b.data_checked_at).toLocaleString("en-IN")}</p>}
      <SRC s={b.source} />
    </div>
  );
}

function Reported({ r, cmp }) {
  if (!r.available) return (
    <div className="rounded-lg border border-dashed border-white/15 p-4" data-testid="cod-reported">
      <p className="text-xs uppercase tracking-wider text-slate-400">{r.label}</p>
      <p className="text-base font-semibold text-slate-300 mt-1" data-testid="cod-reported-amount">Data unavailable through API</p>
      <p className="text-xs text-slate-500 mt-1">{r.message}</p>
      <SRC s={r.source} />
    </div>);
  return (
    <div className="rounded-lg border border-white/10 bg-[#0f1219] p-4" data-testid="cod-reported">
      <p className="text-xs uppercase tracking-wider text-slate-400">{r.label}</p>
      <p className="text-2xl font-semibold tabular-nums text-sky-600 mt-1" data-testid="cod-reported-amount">{inr(r.amount)}</p>
      <p className="text-xs text-slate-500">{r.orders} pending rows · report received {new Date(r.snapshot.received_at).toLocaleString("en-IN")}</p>
      {r.incomplete && <p className="text-xs text-amber-500 mt-1">{r.incomplete}</p>}
      {cmp && <p className="text-sm mt-3" data-testid="cod-difference">Difference (ours − Shiprocket): <b className="tabular-nums">{inr(cmp.difference)}</b></p>}
      <SRC s={r.source} />
    </div>);
}

function WhyDiffer({ cmp }) {
  if (!cmp) return null;
  const cats = Object.entries(cmp.categories);
  return (
    <div className="rounded-lg border border-white/10 p-4" data-testid="cod-why-differ">
      <p className="text-sm font-semibold text-slate-200">Why do these differ?</p>
      {!cats.length && <p className="text-xs text-slate-500 mt-1">No AWB-level differences.</p>}
      <div className="mt-2 space-y-1">{cats.map(([k, c]) => (
        <div key={k} className="flex justify-between gap-3 text-sm" data-testid={`cod-diff-${k}`}>
          <span className="text-slate-300">{c.effect === "info" ? "ℹ " : c.effect === "+" ? "+ " : "− "}{c.label} <span className="text-slate-500 text-xs">({c.orders})</span></span>
          <span className="tabular-nums text-slate-200 shrink-0">{inr(c.amount)}</span>
        </div>))}
        <div className="flex justify-between text-sm border-t border-white/10 pt-1" data-testid="cod-diff-unexplained">
          <span className="text-slate-300">Other unexplained difference</span><span className="tabular-nums">{inr(cmp.unexplained)}</span>
        </div>
      </div>
      {cmp.message && <p className="text-xs text-red-500 mt-2">{cmp.message}</p>}
    </div>);
}

function Tools({ plans }) {
  const qc = useQueryClient();
  const file = useRef(null);
  const [p, setP] = useState({ plan: "standard", cycle_days: "", effective_from: "" });
  const { data: hook } = useQuery({ queryKey: ["cod-webhook"], queryFn: async () => (await api.get("/cod/webhook-info")).data });
  const imp = useMutation({
    mutationFn: async (f) => { const fd = new FormData(); fd.append("file", f); return (await api.post("/cod/import", fd)).data; },
    onSuccess: (d) => { toast.success(`Imported ${d.rows} rows${d.has_status_column ? ` · ${d.pending_rows} pending` : " · no status column"}`); qc.invalidateQueries({ queryKey: ["cod-recon"] }); },
    onError: (e) => toast.error(e?.response?.data?.detail || "Import failed"),
  });
  const addPlan = useMutation({
    mutationFn: async () => (await api.post("/cod/plans", { ...p, cycle_days: p.cycle_days || undefined })).data,
    onSuccess: () => { toast.success("Plan saved"); qc.invalidateQueries({ queryKey: ["cod-recon"] }); },
    onError: (e) => toast.error(e?.response?.data?.detail || "Could not save"),
  });
  const delPlan = useMutation({ mutationFn: async (id) => (await api.delete(`/cod/plans/${id}`)).data, onSuccess: () => qc.invalidateQueries({ queryKey: ["cod-recon"] }) });
  const url = hook ? `${process.env.REACT_APP_BACKEND_URL}${hook.path}` : "";
  return (
    <div className="grid lg:grid-cols-3 gap-3 text-xs">
      <div className="rounded-lg border border-white/10 p-3" data-testid="cod-import">
        <p className="font-semibold text-slate-200 text-sm">Import Shiprocket COD Remittance report</p>
        <p className="text-slate-500 mt-1">Shiprocket → Billing → COD Remittance → export (CSV/Excel). Columns are auto-mapped; unknown columns kept raw.</p>
        <input ref={file} type="file" accept=".csv,.xlsx,.xls" className="hidden" onChange={(e) => e.target.files[0] && imp.mutate(e.target.files[0])} data-testid="cod-import-input" />
        <Button size="sm" className="mt-2 h-8 bg-amber-400 text-black" onClick={() => file.current?.click()} disabled={imp.isPending} data-testid="cod-import-btn">
          {imp.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Upload className="h-3.5 w-3.5 mr-1" />}Upload report</Button>
      </div>
      <div className="rounded-lg border border-white/10 p-3" data-testid="cod-webhook">
        <p className="font-semibold text-slate-200 text-sm">Automatic: Scheduled Remittance Report</p>
        <p className="text-slate-500 mt-1">{hook?.setup}</p>
        <code className="block mt-2 break-all text-[11px] text-slate-300 bg-[#0f1219] rounded p-2" data-testid="cod-webhook-url">{url}</code>
        <p className="text-slate-500 mt-1">Last deliveries: {hook?.events?.length ? hook.events.slice(0, 3).map((e) => `${e.received_at.slice(0, 16)} ${e.status}`).join(" · ") : "none yet"}</p>
      </div>
      <div className="rounded-lg border border-white/10 p-3" data-testid="cod-plan">
        <p className="font-semibold text-slate-200 text-sm">Your COD remittance plan (not available via API)</p>
        <div className="flex flex-wrap gap-1.5 mt-2">
          <select value={p.plan} onChange={(e) => setP({ ...p, plan: e.target.value })} className="h-8 rounded-md bg-[#0f1219] border border-white/10 px-2" data-testid="cod-plan-type">
            <option value="standard">Standard (enter days)</option><option value="early_cod_d2">Early COD D+2</option><option value="early_cod_d3">Early COD D+3</option>
            <option value="early_cod_d4">Early COD D+4</option><option value="instant_cod">Instant COD</option></select>
          {p.plan === "standard" && <Input placeholder="days" value={p.cycle_days} onChange={(e) => setP({ ...p, cycle_days: e.target.value })} className="h-8 w-16" data-testid="cod-plan-days" />}
          <Input type="date" value={p.effective_from} onChange={(e) => setP({ ...p, effective_from: e.target.value })} className="h-8 w-36" data-testid="cod-plan-from" />
          <Button size="sm" className="h-8" onClick={() => addPlan.mutate()} disabled={!p.effective_from} data-testid="cod-plan-save">Save</Button>
        </div>
        {plans.map((x) => <p key={x._id} className="mt-1 text-slate-400" data-testid={`cod-plan-row-${x._id}`}>From {x.effective_from}: {x.plan} (D+{x.cycle_days}) <button onClick={() => delPlan.mutate(x._id)} className="text-red-500 ml-1" aria-label="delete" data-testid={`cod-plan-delete-${x._id}`}><Trash2 className="h-3 w-3 inline" /></button></p>)}
        {!plans.length && <p className="mt-1 text-slate-500">None set — timing classification stays "unavailable" (no D+8 assumed).</p>}
      </div>
    </div>);
}

export function CodReconciliation({ end }) {
  const { data, isLoading } = useQuery({ queryKey: ["cod-recon", end], queryFn: async () => (await api.get("/cod/reconciliation", { params: { end } })).data });
  return (
    <Section title="COD money to be received — our calculation vs Shiprocket" sub="A receivable is cash due from delivered COD orders — NOT revenue, NOT in-transit value." testid="cod-reconciliation">
      {isLoading || !data ? <Loader2 className="h-5 w-5 animate-spin text-slate-500" /> : <div className="space-y-3">
        <div className="grid lg:grid-cols-3 gap-3">
          <Balance b={data.current} testid="cod-current" />
          {data.as_of_period_end ? <Balance b={data.as_of_period_end} testid="cod-asof" /> : null}
          <Reported r={data.shiprocket_reported} cmp={data.comparison} />
        </div>
        {data.current.timing && <div className="rounded-lg border border-white/10 p-3" data-testid="cod-timing">
          <p className="text-sm font-semibold text-slate-200">Current pending — timing (only from data)</p>
          {Object.entries(data.current.timing).map(([k, t]) => <div key={k} className="flex justify-between text-sm mt-1" data-testid={`cod-timing-${k}`}>
            <span className="text-slate-300">{TIMING[k] || k} <span className="text-xs text-slate-500">({t.orders}) · {t.basis.join("; ")}</span></span>
            <span className="tabular-nums">{inr(t.amount)}</span></div>)}
        </div>}
        <WhyDiffer cmp={data.comparison} />
        <Tools plans={data.plans} />
        <p className="text-[11px] text-slate-500" data-testid="cod-api-limitation">API limitation: {data.api_limitation}</p>
      </div>}
    </Section>
  );
}
