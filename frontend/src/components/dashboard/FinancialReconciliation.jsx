import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Brain, CheckCircle2, FileSpreadsheet, GitBranch, Loader2, Upload, X } from "lucide-react";
import { toast } from "sonner";
import api from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Card } from "@/components/ui/card";
import { inr, Section } from "@/components/profit/ui";
import { UniversalImportDialog } from "@/components/dashboard/UniversalImportDialog";

function Stat({ label, value, testid, tone = "text-slate-200" }) {
  return (
    <div className="rounded-lg border border-white/10 bg-[#0f1219] p-2.5" data-testid={testid}>
      <p className="text-[10px] uppercase tracking-wider text-slate-500">{label}</p>
      <p className={`text-base font-semibold tabular-nums ${tone}`}>{value ?? "—"}</p>
    </div>
  );
}

export function FinancialReconciliation() {
  const qc = useQueryClient();
  const fileRef = useRef(null);
  const [pending, setPending] = useState([]); // File[] staged for batch analyze
  const [batch, setBatch] = useState(null);   // analyze-batch result
  const [active, setActive] = useState(null); // single-file → universal dialog

  const analyzeBatch = useMutation({
    mutationFn: async (files) => {
      const fd = new FormData();
      files.forEach((f) => fd.append("files", f));
      return (await api.post("/imports/analyze-batch", fd)).data;
    },
    onSuccess: (d) => { setBatch(d); setPending([]); },
    onError: (e) => toast.error(e?.response?.data?.detail || "Batch analysis failed"),
  });

  const commitBatch = useMutation({
    mutationFn: async () => (await api.post("/imports/commit-batch", batch.sessions.map((s) => s.session_id))).data,
    onSuccess: (d) => {
      const tot = d.results.reduce((a, r) => ({ new: a.new + (r.inserted || 0), dup: a.dup + (r.skipped_duplicates || 0) }), { new: 0, dup: 0 });
      toast.success(`Committed ${d.count} reports — ${tot.new} new · ${tot.dup} duplicates reconciled`);
      setBatch(null); qc.invalidateQueries();
    },
    onError: (e) => toast.error(e?.response?.data?.detail || "Batch commit failed"),
  });

  const links = batch?.batch_links || {};
  const linkCount = Object.keys(links).length;

  return (
    <Section title="Financial Reconciliation Centre" sub="Upload one or more Shiprocket / Blitzship / Razorpay reports together. The engine identifies each file, cross-verifies against API & ledger data, links shared identifiers across reports, and holds corrections for your approval." testid="financial-reconciliation">
      <div className="space-y-4">
        <div className="rounded-lg border border-dashed border-white/15 bg-[#0f1219] p-4 text-center" data-testid="recon-dropzone">
          <input ref={fileRef} type="file" accept=".csv,.xlsx,.xls,.xlsm" multiple className="hidden" data-testid="recon-file-input"
            onChange={(e) => { const fs = Array.from(e.target.files || []); if (fs.length) setPending((p) => [...p, ...fs]); e.target.value = ""; }} />
          <FileSpreadsheet className="h-6 w-6 mx-auto text-slate-500 mb-2" />
          <p className="text-sm text-slate-300 mb-1">Drop report files here, or</p>
          <Button size="sm" variant="outline" onClick={() => fileRef.current?.click()} data-testid="recon-upload-btn">
            <Upload className="h-3.5 w-3.5 mr-1" />Select files (CSV / Excel)</Button>
          <p className="text-[11px] text-slate-500 mt-2">COD remittance · freight · VAS/NDR · invoices · debit/credit notes · passbook · expenses</p>
        </div>

        {pending.length > 0 && (
          <div className="space-y-2" data-testid="recon-staged">
            <p className="text-[11px] uppercase tracking-wider text-slate-500">Ready to analyze ({pending.length} files)</p>
            {pending.map((f, i) => (
              <div key={i} className="flex items-center gap-2 text-xs bg-[#0f1219] rounded-lg px-3 py-2">
                <FileSpreadsheet className="h-3.5 w-3.5 text-slate-500" />
                <span className="text-slate-300 flex-1 truncate">{f.name}</span>
                <span className="text-slate-600">{(f.size / 1024).toFixed(0)} KB</span>
                <Button size="sm" variant="ghost" className="h-6 w-6 p-0" onClick={() => setPending((p) => p.filter((_, j) => j !== i))}><X className="h-3 w-3" /></Button>
              </div>
            ))}
            <Button onClick={() => analyzeBatch.mutate(pending)} disabled={analyzeBatch.isPending} data-testid="recon-analyze-btn">
              {analyzeBatch.isPending ? <Loader2 className="h-4 w-4 animate-spin mr-1" /> : <Brain className="h-4 w-4 mr-1" />}
              Analyze {pending.length} report{pending.length > 1 ? "s" : ""} together</Button>
          </div>
        )}

        {batch && (
          <div className="space-y-3" data-testid="recon-batch-result">
            <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-2">
              <Stat label="Files" value={batch.count} testid="recon-files" />
              <Stat label="Total rows" value={batch.sessions.reduce((a, s) => a + (s.stats?.total_rows || 0), 0)} testid="recon-rows" />
              <Stat label="Matched" value={batch.sessions.reduce((a, s) => a + (s.stats?.matched || 0), 0)} testid="recon-matched" tone="text-emerald-500" />
              <Stat label="New" value={batch.sessions.reduce((a, s) => a + (s.stats?.new || 0), 0)} testid="recon-new" tone="text-sky-400" />
              <Stat label="Review" value={batch.sessions.reduce((a, s) => a + (s.stats?.review || 0), 0)} testid="recon-review" tone={batch.sessions.some((s) => s.stats?.review) ? "text-amber-500" : "text-slate-200"} />
              <Stat label="Cross-links" value={linkCount} testid="recon-links" tone={linkCount ? "text-violet-400" : "text-slate-200"} />
            </div>

            {batch.sessions.map((s) => (
              <Card key={s.session_id} className="bg-[#0f1219] border-white/10 p-3 space-y-2" data-testid={`recon-session-${s.session_id}`}>
                <div className="flex items-center gap-2 flex-wrap text-xs">
                  <span className="text-slate-300 font-medium">{s.filename}</span>
                  <span className="px-2 py-0.5 rounded bg-violet-500/10 text-violet-300">{s.provider}</span>
                  <span className="px-2 py-0.5 rounded bg-sky-500/10 text-sky-300">{s.report_type || "unknown"}</span>
                  <span className="px-2 py-0.5 rounded bg-white/5 text-slate-400">{s.sheet?.row_count} rows</span>
                  {s.routed && <span className="px-2 py-0.5 rounded bg-amber-500/10 text-amber-400 flex items-center gap-1"><GitBranch className="h-3 w-3" />routed to {s.block}</span>}
                  <Button size="sm" variant="ghost" className="h-6 text-[11px] ml-auto" onClick={() => setActive(s)} data-testid={`recon-open-${s.session_id}`}>Open preview</Button>
                </div>
                <div className="grid grid-cols-3 sm:grid-cols-6 gap-1.5 text-[11px]">
                  <span className="text-slate-500">Matched <span className="text-emerald-500">{s.stats?.matched ?? 0}</span></span>
                  <span className="text-slate-500">New <span className="text-sky-400">{s.stats?.new ?? 0}</span></span>
                  <span className="text-slate-500">Corrections <span className="text-amber-500">{s.stats?.corrections ?? 0}</span></span>
                  <span className="text-slate-500">Review <span className="text-amber-500">{s.stats?.review ?? 0}</span></span>
                  <span className="text-slate-500">Report <span className="text-slate-200">{inr(s.stats?.report_amount || 0)}</span></span>
                  <span className="text-slate-500">New <span className="text-sky-400">{inr(s.stats?.new_amount || 0)}</span></span>
                </div>
              </Card>
            ))}

            {linkCount > 0 && (
              <div className="rounded-lg border border-violet-400/30 bg-violet-400/5 p-3" data-testid="recon-crosslinks">
                <p className="text-xs font-medium text-violet-300 mb-1">Cross-report links found ({linkCount})</p>
                <p className="text-[11px] text-slate-400">Shared AWBs / UTRs / invoice references across the uploaded files — evidence of the same financial event appearing in multiple reports.</p>
                <div className="mt-2 space-y-1 max-h-32 overflow-y-auto">
                  {Object.entries(links).slice(0, 10).map(([k, v]) => (
                    <p key={k} className="text-[11px] text-slate-400"><span className="text-slate-300 font-mono">{k}</span> — {v.map((x) => `${x.filename} (${x.report_type})`).join(" ↔ ")}</p>
                  ))}
                </div>
              </div>
            )}

            <div className="flex gap-2">
              <Button onClick={() => commitBatch.mutate()} disabled={commitBatch.isPending} data-testid="recon-commit-btn">
                {commitBatch.isPending ? <Loader2 className="h-4 w-4 animate-spin mr-1" /> : <CheckCircle2 className="h-4 w-4 mr-1" />}
                Commit all {batch.count} reports</Button>
              <Button variant="outline" onClick={() => setBatch(null)} data-testid="recon-discard-btn">Discard</Button>
            </div>
          </div>
        )}
      </div>

      {active && (
        <UniversalImportDialog
          open={!!active}
          file={{ name: active.filename }}
          hintBlock={active.block}
          hintProvider={active.provider}
          onClose={() => setActive(null)}
          onCommitted={() => { setActive(null); qc.invalidateQueries(); }}
        />
      )}
    </Section>
  );
}
