import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Brain, CheckCircle2, FileSpreadsheet, GitBranch, Loader2, Upload, X } from "lucide-react";
import { toast } from "sonner";
import api from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { inr, Section } from "@/components/profit/ui";

function Stat({ label, value, sub, testid, tone = "text-slate-200" }) {
  return (
    <div className="rounded-lg border border-white/10 bg-[#0f1219] p-3" data-testid={testid}>
      <p className="text-[10px] uppercase tracking-wider text-slate-500">{label}</p>
      <p className={`text-lg font-semibold tabular-nums ${tone}`}>{value ?? "—"}</p>
      {sub && <p className="text-[11px] text-slate-500 mt-0.5">{sub}</p>}
    </div>
  );
}

export function ReconciliationDashboard() {
  const qc = useQueryClient();
  const fileRef = useRef(null);
  const [pending, setPending] = useState([]);
  const [result, setResult] = useState(null);

  const analyze = useMutation({
    mutationFn: async (files) => {
      const fd = new FormData();
      files.forEach((f) => fd.append("files", f));
      return (await api.post("/recon/analyze", fd)).data;
    },
    onSuccess: (d) => { setResult(d); setPending([]); toast.success(`Analyzed ${d.files.length} files → ${d.records_count} records`); },
    onError: (e) => toast.error(e?.response?.data?.detail || "Analysis failed"),
  });

  return (
    <Section title="Unified Reconciliation Engine" sub="Upload multiple Shiprocket reports together. The engine connects every report with every other report AND with live Shiprocket API data, building one deduplicated shipment + financial dataset." testid="recon-dashboard">
      <div className="space-y-4">
        <div className="rounded-lg border border-dashed border-white/15 bg-[#0f1219] p-4 text-center" data-testid="recon-dropzone">
          <input ref={fileRef} type="file" accept=".csv,.xlsx,.xls,.xlsm" multiple className="hidden" data-testid="recon-file-input"
            onChange={(e) => { const fs = Array.from(e.target.files || []); if (fs.length) setPending((p) => [...p, ...fs]); e.target.value = ""; }} />
          <FileSpreadsheet className="h-6 w-6 mx-auto text-slate-500 mb-2" />
          <p className="text-sm text-slate-300 mb-1">Drop report files here, or</p>
          <Button size="sm" variant="outline" onClick={() => fileRef.current?.click()} data-testid="recon-upload-btn">
            <Upload className="h-3.5 w-3.5 mr-1" />Select files (CSV / Excel)</Button>
          <p className="text-[11px] text-slate-500 mt-2">Passbook · freight · COD remittance · VAS/NDR · invoices · debit/credit notes</p>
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
            <Button onClick={() => analyze.mutate(pending)} disabled={analyze.isPending} data-testid="recon-analyze-btn">
              {analyze.isPending ? <Loader2 className="h-4 w-4 animate-spin mr-1" /> : <Brain className="h-4 w-4 mr-1" />}
              Analyze {pending.length} report{pending.length > 1 ? "s" : ""} together</Button>
          </div>
        )}

        {result && (
          <div className="space-y-4" data-testid="recon-result">
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2">
              <Stat label="Files" value={result.files.length} testid="rd-files" />
              <Stat label="Records" value={result.records_count} testid="rd-records" />
              <Stat label="Shipments" value={result.totals?.shipments?.total} testid="rd-shipments" />
              <Stat label="Delivered" value={result.totals?.shipments?.delivered} testid="rd-delivered" tone="text-emerald-500" />
              <Stat label="RTO" value={result.totals?.shipments?.rto} testid="rd-rto" tone="text-amber-500" />
              <Stat label="Batches" value={result.totals?.batches?.count} testid="rd-batches" tone="text-violet-400" />
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              <Card className="bg-[#0f1219] border-white/10 p-4 space-y-3" data-testid="rd-cod">
                <p className="text-sm font-medium text-slate-200">COD Reconciliation</p>
                <div className="grid grid-cols-2 gap-2 text-xs">
                  <div><p className="text-slate-500">Gross COD Available</p><p className="text-slate-200 font-semibold tabular-nums">{inr(result.totals?.cod?.gross_available)}</p></div>
                  <div><p className="text-slate-500">Net COD Remitted</p><p className="text-emerald-500 font-semibold tabular-nums">{inr(result.totals?.cod?.net_remitted)}</p></div>
                  <div><p className="text-slate-500">Pending COD</p><p className="text-amber-500 font-semibold tabular-nums">{inr(result.totals?.cod?.pending)}</p></div>
                  <div><p className="text-slate-500">UTR Batches</p><p className="text-slate-200 font-semibold tabular-nums">{result.totals?.batches?.with_utr}</p></div>
                </div>
              </Card>

              <Card className="bg-[#0f1219] border-white/10 p-4 space-y-3" data-testid="rd-freight">
                <p className="text-sm font-medium text-slate-200">Freight & Charges</p>
                <div className="grid grid-cols-2 gap-2 text-xs">
                  <div><p className="text-slate-500">API Forward Freight</p><p className="text-slate-200 font-semibold tabular-nums">{inr(result.totals?.freight?.api_forward)}</p></div>
                  <div><p className="text-slate-500">API RTO Freight</p><p className="text-slate-200 font-semibold tabular-nums">{inr(result.totals?.freight?.api_rto)}</p></div>
                  <div><p className="text-slate-500">Report Forward Freight</p><p className="text-slate-200 font-semibold tabular-nums">{inr(result.totals?.freight?.report_forward)}</p></div>
                  <div><p className="text-slate-500">VAS/NDR</p><p className="text-slate-200 font-semibold tabular-nums">{inr(result.totals?.other_charges?.vas_ndr)}</p></div>
                </div>
              </Card>
            </div>

            <Card className="bg-[#0f1219] border-white/10 p-4" data-testid="rd-comparison">
              <p className="text-sm font-medium text-slate-200 mb-3">API vs Uploaded Reports</p>
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead><tr className="text-left text-slate-500 border-b border-white/10">
                    <th className="p-1.5">Metric</th><th className="p-1.5 text-right">Report Total</th><th className="p-1.5 text-right">API Total</th><th className="p-1.5 text-right">Difference</th><th className="p-1.5">Status</th>
                  </tr></thead>
                  <tbody>
                    {result.api_vs_reports?.map((m, i) => (
                      <tr key={i} className="border-b border-white/5" data-testid={`rd-cmp-${i}`}>
                        <td className="p-1.5 text-slate-300">{m.metric}</td>
                        <td className="p-1.5 text-right tabular-nums text-slate-200">{m.report_total != null ? (typeof m.report_total === "number" ? inr(m.report_total) : m.report_total) : "—"}</td>
                        <td className="p-1.5 text-right tabular-nums text-slate-200">{typeof m.api_total === "number" ? inr(m.api_total) : m.api_total}</td>
                        <td className="p-1.5 text-right tabular-nums text-slate-200">{m.difference != null ? inr(m.difference) : "—"}</td>
                        <td className="p-1.5">
                          <span className={`px-2 py-0.5 rounded text-[10px] ${
                            m.status === "exact_match" ? "bg-emerald-500/10 text-emerald-400" :
                            m.status === "partial" ? "bg-amber-500/10 text-amber-400" :
                            "bg-slate-500/10 text-slate-400"}`}>{m.status}</span>
                        </td>
                      </tr>))}
                  </tbody>
                </table>
              </div>
            </Card>

            <div className="flex gap-2">
              <Button variant="outline" onClick={() => setResult(null)} data-testid="rd-clear">Clear</Button>
            </div>
          </div>
        )}
      </div>
    </Section>
  );
}
