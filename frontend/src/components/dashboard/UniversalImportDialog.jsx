import { Fragment, useEffect, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Brain, CheckCircle2, AlertTriangle, HelpCircle, Loader2, GitBranch, ArrowRight } from "lucide-react";
import { toast } from "sonner";
import api from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from "@/components/ui/dialog";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { inr } from "@/components/profit/ui";

export const FIELD_LABELS = { awb: "AWB", order_ref: "Order reference", shopify_order_id: "Shopify order ID", tx_id: "Transaction ID", invoice_ref: "Invoice ref", amount: "Amount", debit: "Debit", credit: "Credit", tx_date: "Date", description: "Description", category: "Category/Type", utr: "UTR", payment_mode: "Payment mode", cod_amount: "COD amount", freight: "Freight", rto_charge: "RTO charge", cod_fee: "COD fee", courier: "Courier", weight: "Weight" };

const VERDICT_STYLE = {
  matched: { label: "Matched — counted once", cls: "text-emerald-500" },
  new: { label: "New", cls: "text-sky-400" },
  correction: { label: "Correction — needs approval", cls: "text-amber-500" },
  pending_correction: { label: "Correction pending", cls: "text-amber-500" },
  correction_applied: { label: "Correction applied", cls: "text-emerald-500" },
  correction_rejected: { label: "Correction rejected", cls: "text-slate-500" },
  review: { label: "Review — excluded from financials", cls: "text-amber-500" },
  conflict: { label: "Conflict", cls: "text-red-400" },
};

function Stat({ label, value, testid, tone = "text-slate-200" }) {
  return (
    <div className="rounded-lg border border-white/10 bg-[#0f1219] p-2.5" data-testid={testid}>
      <p className="text-[10px] uppercase tracking-wider text-slate-500">{label}</p>
      <p className={`text-base font-semibold tabular-nums ${tone}`}>{value ?? "—"}</p>
    </div>
  );
}

export function UniversalImportDialog({ open, onClose, file, hintBlock, hintProvider, onCommitted }) {
  const [session, setSession] = useState(null);
  const [mapping, setMapping] = useState(null);
  const [expanded, setExpanded] = useState(null);

  const analyze = useMutation({
    mutationFn: async () => {
      const fd = new FormData(); fd.append("file", file);
      if (hintBlock) fd.append("hint_block", hintBlock);
      if (hintProvider) fd.append("hint_provider", hintProvider);
      return (await api.post("/imports/analyze", fd)).data;
    },
    onSuccess: (d) => { setSession(d); setMapping({ ...(d.mapping || {}) }); },
    onError: (e) => { toast.error(e?.response?.data?.detail || "Could not analyze file"); onClose(); },
  });
  const commit = useMutation({
    mutationFn: async () => (await api.post("/imports/commit", { session_id: session.session_id, mapping })).data,
    onSuccess: (d) => {
      toast.success(`Committed: ${d.inserted ?? 0} new · ${d.skipped_duplicates ?? 0} duplicates reconciled · ${d.corrections ?? 0} corrections · ${d.pending_review_or_correction ?? 0} held for review/approval`);
      setSession(null); onCommitted?.(d); onClose();
    },
    onError: (e) => toast.error(e?.response?.data?.detail || "Commit failed"),
  });
  const decide = useMutation({
    mutationFn: async ({ row, approve }) => (await api.post(`/imports/corrections/${session.session_id}/decide`, { row, approve })).data,
    onSuccess: (d, v) => {
      setSession((s) => ({ ...s, records: s.records.map((r) => r.row === v.row ? { ...r, verdict: d.verdict } : r) }));
      toast.message(d.verdict === "correction_applied" ? "Correction applied (versioned, reversible)" : "Correction rejected — original kept");
    },
    onError: (e) => toast.error(e?.response?.data?.detail || "Decision failed"),
  });

  useEffect(() => {
    if (open && file && !session) analyze.mutate();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, file]);

  const st = session?.stats || {};
  const ident = session?.identification || {};

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) { setSession(null); onClose(); } }}>
      <DialogContent className="max-w-4xl max-h-[86vh] overflow-y-auto" data-testid="universal-import-dialog">
        <DialogHeader><DialogTitle className="flex items-center gap-2"><Brain className="h-4 w-4 text-violet-400" />Intelligent Import — {file?.name}</DialogTitle><DialogDescription className="sr-only">AI-assisted import: provider/report detection, cross-verification preview, and commit into the unified ledger.</DialogDescription></DialogHeader>
        {analyze.isPending && (
          <div className="flex items-center gap-2 text-sm text-slate-400 py-8" data-testid="universal-analyzing">
            <Loader2 className="h-4 w-4 animate-spin" />Understanding the file — detecting provider, report type, columns and cross-verifying against existing records…
          </div>)}
        {session && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2 text-xs" data-testid="universal-identification">
              <span className="px-2 py-1 rounded bg-violet-500/10 text-violet-300">Provider: {session.provider}</span>
              <span className="px-2 py-1 rounded bg-sky-500/10 text-sky-300">Report: {session.report_type || "unknown"}</span>
              <span className="px-2 py-1 rounded bg-white/5 text-slate-400">Confidence: {Math.round((ident.confidence || 0) * 100)}% ({ident.source})</span>
              <span className="px-2 py-1 rounded bg-white/5 text-slate-400">Sheet: {session.sheet?.name} · {session.sheet?.row_count} rows</span>
              {session.routed && (
                <span className="px-2 py-1 rounded bg-amber-500/10 text-amber-400 flex items-center gap-1" data-testid="universal-routed">
                  <GitBranch className="h-3 w-3" />Routed from "{session.hint_block}" to "{session.block}"</span>)}
            </div>
            {ident.reasoning && <p className="text-[11px] text-slate-500" data-testid="universal-reasoning">{ident.reasoning}</p>}
            {session.unsupported_note && <p className="text-xs text-amber-400 bg-amber-400/5 border border-amber-400/20 rounded p-2" data-testid="universal-unsupported">{session.unsupported_note}</p>}

            <div className="grid grid-cols-3 sm:grid-cols-4 lg:grid-cols-7 gap-2" data-testid="universal-stats">
              <Stat label="Rows" value={st.total_rows ?? session.records_total} testid="ustat-rows" />
              <Stat label="Matched" value={st.matched} testid="ustat-matched" tone="text-emerald-500" />
              <Stat label="New" value={st.new} testid="ustat-new" tone="text-sky-400" />
              <Stat label="Corrections" value={st.corrections} testid="ustat-corrections" tone={st.corrections ? "text-amber-500" : "text-slate-200"} />
              <Stat label="Review" value={st.review} testid="ustat-review" tone={st.review ? "text-amber-500" : "text-slate-200"} />
              <Stat label="Report ₹" value={inr(st.report_amount || 0)} testid="ustat-report-amount" />
              <Stat label="New ₹" value={inr(st.new_amount || 0)} testid="ustat-new-amount" tone="text-sky-400" />
            </div>
            <p className="text-[11px] text-slate-500">Already accounted {inr(st.already_accounted || 0)} · Pending review/approval {inr(st.pending_review || 0)} — held amounts never touch profit or cash until you approve.</p>

            <div className="space-y-1">
              <p className="text-[11px] uppercase tracking-wider text-slate-500">Column mapping{session.mapping && Object.keys(session.mapping).length > 0 && <span className="text-emerald-500 normal-case"> (auto-detected{ident.source === "ai" ? " by AI" : ""} — review & confirm; remembered for future {session.provider} {session.report_type || ""} reports)</span>}</p>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                {Object.entries(FIELD_LABELS).map(([field, label]) => (
                  <div key={field} className="space-y-0.5">
                    <p className="text-[10px] text-slate-500">{label}</p>
                    <Select value={mapping?.[field] || "__none__"} onValueChange={(v) => setMapping((m) => ({ ...m, [field]: v === "__none__" ? undefined : v }))}>
                      <SelectTrigger className="h-7 text-xs" data-testid={`universal-map-${field}`}><SelectValue placeholder="—" /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value="__none__">— not present —</SelectItem>
                        {(session.sheet?.columns || []).map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}
                      </SelectContent>
                    </Select>
                  </div>))}
              </div>
            </div>

            {session.records?.length > 0 && (
              <div className="space-y-1" data-testid="universal-records">
                <p className="text-[11px] uppercase tracking-wider text-slate-500">Record-level reconciliation ({session.records_total ?? session.records.length} rows{session.records.length < (session.records_total || 0) ? ` · first ${session.records.length} shown` : ""})</p>
                <div className="rounded-lg border border-white/10 max-h-64 overflow-y-auto">
                  <table className="w-full text-xs">
                    <thead className="sticky top-0 bg-[#0f1219]"><tr className="text-left text-slate-500 border-b border-white/10"><th className="p-1.5">#</th><th className="p-1.5">AWB/Ref</th><th className="p-1.5">Category</th><th className="p-1.5 text-right">Amount</th><th className="p-1.5">Date</th><th className="p-1.5">Verdict</th><th className="p-1.5"></th></tr></thead>
                    <tbody>
                      {session.records.map((r) => {
                        const vs = VERDICT_STYLE[r.verdict] || VERDICT_STYLE.review;
                        return (
                          <Fragment key={r.row}>
                            <tr className="border-b border-white/5 cursor-pointer hover:bg-white/5" onClick={() => setExpanded(expanded === r.row ? null : r.row)} data-testid={`universal-rec-${r.row}`}>
                              <td className="p-1.5 text-slate-500">{r.row}</td>
                              <td className="p-1.5 font-mono text-slate-300">{r.awb || r.order_ref || r.provider_tx_id || "—"}</td>
                              <td className="p-1.5 text-slate-300">{r.category}</td>
                              <td className="p-1.5 text-right tabular-nums text-slate-200">{r.direction === "credit" ? "−" : ""}{inr(r.amount)}</td>
                              <td className="p-1.5 tabular-nums text-slate-400">{r.tx_date || "undated"}</td>
                              <td className={`p-1.5 ${vs.cls}`}>{vs.label}</td>
                              <td className="p-1.5">{r.verdict === "correction" || r.verdict === "pending_correction" ? (
                                <span className="flex gap-1">
                                  <Button size="sm" variant="ghost" className="h-6 px-2 text-[11px] text-emerald-400" onClick={(e) => { e.stopPropagation(); decide.mutate({ row: r.row, approve: true }); }} data-testid={`universal-approve-${r.row}`}><CheckCircle2 className="h-3 w-3" /></Button>
                                  <Button size="sm" variant="ghost" className="h-6 px-2 text-[11px] text-red-400" onClick={(e) => { e.stopPropagation(); decide.mutate({ row: r.row, approve: false }); }} data-testid={`universal-reject-${r.row}`}><AlertTriangle className="h-3 w-3" /></Button>
                                </span>) : <HelpCircle className="h-3 w-3 text-slate-600" />}</td>
                            </tr>
                            {expanded === r.row && (
                              <tr className="border-b border-white/5 bg-white/[0.02]">
                                <td colSpan={7} className="p-2 text-[11px] text-slate-400 space-y-1" data-testid={`universal-explain-${r.row}`}>
                                  <p><span className="text-slate-500">Why:</span> {r.explanation}</p>
                                  {r.evidence && <p><span className="text-slate-500">Evidence:</span> {JSON.stringify(r.evidence)}</p>}
                                  <p><span className="text-slate-500">Affects:</span> {r.verdict === "matched" ? "Nothing — already counted once" : r.verdict === "review" ? "Nothing until confirmed (review queue)" : (r.verdict || "").startsWith("correction") ? "Profit only after your approval (versioned)" : (r.direction === "credit" || r.category === "cod_remittance") ? "Cash/reconciliation only" : "Profit ledger"}</p>
                                </td>
                              </tr>)}
                          </Fragment>);
                      })}
                    </tbody>
                  </table>
                </div>
              </div>)}

            <div className="flex justify-end gap-2">
              <Button variant="outline" onClick={() => { setSession(null); onClose(); }} data-testid="universal-cancel">Cancel</Button>
              <Button onClick={() => commit.mutate()} disabled={commit.isPending || !session.report_type} data-testid="universal-commit">
                {commit.isPending ? <Loader2 className="h-4 w-4 animate-spin mr-1" /> : <ArrowRight className="h-4 w-4 mr-1" />}
                Commit {st.new ?? 0} new · reconcile {st.matched ?? 0} duplicates</Button>
            </div>
          </div>)}
      </DialogContent>
    </Dialog>
  );
}
