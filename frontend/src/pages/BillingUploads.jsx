import { useRef, useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import api from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { toast } from "sonner";
import { Loader2, Upload, FileSpreadsheet, Trash2, Receipt, Banknote, BookOpen } from "lucide-react";
import { UniversalImportDialog } from "@/components/dashboard/UniversalImportDialog";

const inr = (n) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n || 0);

const KINDS = [
  { type: "freight_gst", label: "Freight GST / Tax invoice", icon: Receipt, hint: "Reduces Net Profit as a Freight GST line", accent: "text-amber-300" },
  { type: "cod_remittance", label: "COD Remittance / Settlement", icon: Banknote, hint: "Cash reconciliation only — does not change profit", accent: "text-emerald-300" },
  { type: "passbook", label: "Passbook / Statement ledger", icon: BookOpen, hint: "Stored as reference — no double-counting of freight", accent: "text-slate-300" },
];

function UploadTile({ kind, onUpload, busy }) {
  const ref = useRef(null);
  const Icon = kind.icon;
  return (
    <Card className="bg-[#141821] border-white/5 p-4 flex flex-col gap-2" data-testid={`billing-tile-${kind.type}`}>
      <div className="flex items-center gap-2">
        <div className="h-8 w-8 rounded-lg bg-white/5 grid place-items-center"><Icon className={`h-4 w-4 ${kind.accent}`} /></div>
        <p className="text-sm font-medium text-slate-200 leading-tight">{kind.label}</p>
      </div>
      <p className="text-[11px] text-slate-500 min-h-[28px]">{kind.hint}</p>
      <input ref={ref} type="file" accept=".csv,.xlsx,.xls" className="hidden"
        data-testid={`billing-input-${kind.type}`}
        onChange={(e) => { const f = e.target.files?.[0]; if (f) onUpload(kind.type, f); e.target.value = ""; }} />
      <Button size="sm" variant="outline" className="border-white/10 text-slate-200 mt-auto" disabled={busy}
        onClick={() => ref.current?.click()} data-testid={`billing-upload-btn-${kind.type}`}>
        {busy ? <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" /> : <Upload className="h-3.5 w-3.5 mr-1.5" />} Upload CSV / Excel
      </Button>
    </Card>
  );
}

export default function BillingUploads() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["sr-billing"], queryFn: async () => (await api.get("/shiprocket/billing/uploads")).data });
  const [smart, setSmart] = useState(null); // {file, hintBlock}
  const up = useMutation({
    mutationFn: async ({ type, file }) => {
      const fd = new FormData(); fd.append("file", file); fd.append("type", type);
      return (await api.post("/shiprocket/billing/upload", fd, { headers: { "Content-Type": "multipart/form-data" } })).data;
    },
    onSuccess: (d) => { toast.success(`Uploaded ${d.filename} — ${inr(d.total)}. Ledger: ${d.ledger?.inserted ?? 0} new · ${d.ledger?.skipped_duplicates ?? 0} duplicates · ${d.ledger?.api_reconciled ?? 0} reconciled with API${d.ledger?.conflicts ? ` · ${d.ledger.conflicts} conflicts` : ""}`); qc.invalidateQueries(); },
    onError: (e) => toast.error(e.response?.data?.detail || "Upload failed"),
  });
  const del = useMutation({
    mutationFn: async (id) => (await api.delete(`/shiprocket/billing/uploads/${id}`)).data,
    onSuccess: () => { toast.success("Removed — pipeline updated"); qc.invalidateQueries(); },
  });

  const s = data?.summary || {};
  const uploads = data?.uploads || [];
  const busyType = up.isPending ? up.variables?.type : null;

  return (
    <Card className="bg-[#141821] border-white/5 p-5" data-testid="billing-uploads">
      <div className="mb-1 flex items-center gap-2">
        <FileSpreadsheet className="h-4 w-4 text-slate-300" />
        <p className="text-sm font-medium text-slate-200">Shiprocket Billing Uploads</p>
        <span className="text-[10px] px-2 py-0.5 rounded-full bg-sky-400/10 text-sky-400 border border-sky-400/20" data-testid="billing-provider-badge">Provider: Shiprocket</span>
      </div>
      <p className="text-[11px] text-slate-500 mb-4">Uploads enter the unified financial ledger (same engine as Blitzship) with API cross-deduplication — a charge already imported by the Shiprocket API is reconciled, never counted twice. Corrections and conflicts are flagged with full audit. The intelligent importer detects the provider/report, cross-verifies every row against API data, and holds corrections for your approval.</p>

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 mb-4">
        {KINDS.map((k) => <UploadTile key={k.type} kind={k} onUpload={(type, file) => setSmart({ file, hintBlock: type })} busy={busyType === k.type} />)}
      </div>

      <div className="grid grid-cols-3 gap-3 mb-4 text-xs" data-testid="billing-summary">
        <div className="rounded-lg bg-[#0f1219] px-3 py-2"><p className="text-slate-500">Freight GST (in P&L)</p><p className="text-amber-300 font-semibold tabular-nums mt-0.5">{inr(s.freight_gst_total)}</p></div>
        <div className="rounded-lg bg-[#0f1219] px-3 py-2"><p className="text-slate-500">COD Remitted (cash)</p><p className="text-emerald-300 font-semibold tabular-nums mt-0.5">{inr(s.cod_remitted_total)}</p></div>
        <div className="rounded-lg bg-[#0f1219] px-3 py-2"><p className="text-slate-500">Passbook Net (ref)</p><p className="text-slate-200 font-semibold tabular-nums mt-0.5">{inr(s.passbook_net)}</p></div>
      </div>

      {uploads.length > 0 && (
        <div className="space-y-1.5" data-testid="billing-uploads-list">
          {uploads.map((u) => (
            <div key={u.id} className="flex items-center gap-2 text-xs bg-[#0f1219] rounded-lg px-3 py-2" data-testid={`billing-upload-row-${u.id}`}>
              <span className="px-1.5 py-0.5 rounded bg-white/5 text-slate-400 uppercase text-[10px] tracking-wide">{u.type.replace("_", " ")}</span>
              <span className="text-slate-300 truncate max-w-[220px]">{u.filename}</span>
              <span className="text-slate-500">· {u.row_count} rows · {inr(u.total)}</span>
              <span className="text-slate-600 ml-auto hidden sm:inline">{u.uploaded_at ? new Date(u.uploaded_at).toLocaleDateString() : ""}</span>
              <Button size="sm" variant="ghost" className="h-6 w-6 p-0 text-slate-500 hover:text-red-400" onClick={() => del.mutate(u.id)} data-testid={`billing-delete-${u.id}`}><Trash2 className="h-3.5 w-3.5" /></Button>
            </div>
          ))}
        </div>
      )}

      <UniversalImportDialog
        open={!!smart}
        file={smart?.file}
        hintBlock={smart?.hintBlock}
        hintProvider="shiprocket"
        onClose={() => setSmart(null)}
        onCommitted={() => qc.invalidateQueries()}
      />
    </Card>
  );
}
