import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RotateCcw, Upload } from "lucide-react";
import { toast } from "sonner";
import api from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { inr, Section } from "@/components/profit/ui";
import { UniversalImportDialog } from "@/components/dashboard/UniversalImportDialog";

const BLOCKS = [
  { key: "shipping_charges", title: "Shipping Charges", desc: "Forward freight, shipment-wise shipping/courier charges" },
  { key: "rto_freight", title: "RTO / Return Freight", desc: "Reverse shipping charges and return deductions" },
  { key: "cod_remittance", title: "COD Remittance", desc: "COD collected, remitted amounts, dates, UTR, deductions" },
  { key: "additional_charges", title: "Additional Charges", desc: "COD fees, NDR, weight discrepancy, handling, surcharges" },
  { key: "wallet_billing", title: "Wallet / Passbook / Billing", desc: "Wallet debits & credits, invoices, refunds, adjustments" },
];
const FIELD_LABELS = { awb: "AWB", order_ref: "Blitzship order ref", shopify_order_id: "Shopify order ID", tx_id: "Transaction ID", invoice_ref: "Invoice ref", amount: "Amount", debit: "Debit", credit: "Credit", tx_date: "Date", description: "Description", category: "Category/Type", utr: "UTR", payment_mode: "Payment mode", cod_amount: "COD amount", freight: "Freight", rto_charge: "RTO charge", cod_fee: "COD fee", courier: "Courier", weight: "Weight" };
const CAT_COLORS = { forward_freight: "text-sky-400", rto_freight: "text-amber-500", cod_fee: "text-violet-400", cod_remittance: "text-emerald-500" };

function Stat({ label, value, sub, testid, tone = "text-slate-200" }) {
  return (
    <div className="rounded-lg border border-white/10 bg-[#0f1219] p-3" data-testid={testid}>
      <p className="text-[11px] uppercase tracking-wider text-slate-500">{label}</p>
      <p className={`text-lg font-semibold tabular-nums ${tone}`}>{value ?? "—"}</p>
      {sub && <p className="text-[11px] text-slate-500">{sub}</p>}
    </div>
  );
}

function UploadBlock({ block, onPreview }) {
  const ref = useRef(null);
  return (
    <div className="rounded-lg border border-white/10 bg-[#0f1219] p-3 space-y-2" data-testid={`blitz-block-${block.key}`}>
      <p className="text-sm font-medium text-slate-200">{block.title}</p>
      <p className="text-[11px] text-slate-500">{block.desc}</p>
      <input ref={ref} type="file" accept=".csv,.xlsx,.xls" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) onPreview(block.key, f); e.target.value = ""; }} />
      <Button size="sm" variant="outline" className="h-8 w-full" onClick={() => ref.current?.click()} data-testid={`blitz-upload-${block.key}`}>
        <Upload className="h-3.5 w-3.5 mr-1" />Upload CSV / Excel</Button>
    </div>
  );
}

export function BlitzshipImports() {
  const qc = useQueryClient();
  const [smart, setSmart] = useState(null); // {file, hintBlock} → universal intelligent import
  const { data: s } = useQuery({ queryKey: ["blitz-imports-summary"], queryFn: async () => (await api.get("/blitzship/imports/summary")).data });
  const { data: imports } = useQuery({ queryKey: ["blitz-imports"], queryFn: async () => (await api.get("/blitzship/imports")).data });
  const { data: unmatched } = useQuery({ queryKey: ["blitz-unmatched"], queryFn: async () => (await api.get("/blitzship/imports/transactions", { params: { matched: "false", limit: 100 } })).data });
  const refresh = () => { ["blitz-imports-summary", "blitz-imports", "blitz-unmatched", "cockpit"].forEach((k) => qc.invalidateQueries({ queryKey: [k] })); };

  const doPreview = (block, file) => setSmart({ file, hintBlock: block });
  const reverse = useMutation({
    mutationFn: async (id) => (await api.post(`/blitzship/imports/${id}/reverse`)).data,
    onSuccess: (d) => { toast.message(`Import reversed — ${d.transactions_reversed} transactions reversed (audit preserved)`); refresh(); },
    onError: (e) => toast.error(e?.response?.data?.detail || "Reverse failed"),
  });
  const match = useMutation({
    mutationFn: async ({ txId, shopifyId }) => (await api.post(`/blitzship/imports/transactions/${txId}/match`, { shopify_order_id: shopifyId })).data,
    onSuccess: () => { toast.success("Matched"); refresh(); },
    onError: (e) => toast.error(e?.response?.data?.detail || "Match failed"),
  });

  const ch = s?.charges || {};
  const cod = s?.cod || {};
  return (
    <Section title="Blitzship Financial Imports" sub="Blitzship has no financial API (verified) — upload its dashboard exports here. Every record enters the unified ledger with deduplication, corrections and a full audit trail. Mappings are auto-detected and editable; unverified against official exports until you share samples." testid="blitzship-imports">
      <div className="space-y-4">
        <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-2">
          <Stat label="Total charges" value={ch.available ? inr((ch.forward || 0) + (ch.rto || 0) + (ch.cod_fee || 0) + (ch.other || 0)) : "Data Unavailable"} sub={ch.available ? `${ch.records} transactions` : "no imports yet"} testid="blitz-total-charges" />
          <Stat label="Forward freight" value={ch.available ? inr(ch.forward) : "—"} testid="blitz-forward" />
          <Stat label="RTO freight" value={ch.available ? inr(ch.rto) : "—"} testid="blitz-rto" />
          <Stat label="COD fees" value={ch.available ? inr(ch.cod_fee) : "—"} testid="blitz-cod-fees" />
          <Stat label="COD remitted" value={cod.remitted != null ? inr(cod.remitted) : "—"} testid="blitz-cod-remitted" tone="text-emerald-500" />
          <Stat label="COD pending" value={cod.pending != null ? inr(cod.pending) : "—"} sub={cod.pending == null ? "needs collected + remitted" : ""} testid="blitz-cod-pending" tone="text-amber-500" />
          <Stat label="Unmatched" value={s?.unmatched ?? "—"} testid="blitz-unmatched-count" tone={s?.unmatched ? "text-amber-500" : "text-slate-200"} />
          <Stat label="Conflicts" value={s?.conflicts ?? "—"} sub={s?.undated ? `${s.undated} undated` : ""} testid="blitz-conflicts" tone={s?.conflicts ? "text-red-400" : "text-slate-200"} />
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2">
          {BLOCKS.map((b) => <UploadBlock key={b.key} block={b} onPreview={doPreview} />)}
        </div>

        {unmatched?.transactions?.length > 0 && (
          <div className="rounded-lg border border-amber-400/30 bg-amber-400/5 p-3 space-y-2" data-testid="blitz-unmatched-queue">
            <p className="text-xs font-medium text-amber-500">Unmatched financial records — never discarded; match them to a Shopify order manually:</p>
            <div className="overflow-x-auto"><table className="w-full text-xs">
              <thead><tr className="text-left text-slate-500 border-b border-white/10"><th className="p-1.5">AWB / Ref</th><th className="p-1.5">Category</th><th className="p-1.5 text-right">Amount</th><th className="p-1.5">Date</th><th className="p-1.5">Match to Shopify order #</th></tr></thead>
              <tbody>{unmatched.transactions.map((t) => (
                <tr key={t.tx_key} className="border-b border-white/5" data-testid={`blitz-unmatched-row-${t.tx_key.slice(-8)}`}>
                  <td className="p-1.5 font-mono text-slate-300">{t.awb || t.order_ref || "—"}</td>
                  <td className={`p-1.5 ${CAT_COLORS[t.category] || "text-slate-300"}`}>{t.category}</td>
                  <td className="p-1.5 text-right tabular-nums text-slate-200">{t.direction === "credit" ? "−" : ""}{inr(t.amount)}</td>
                  <td className="p-1.5 tabular-nums text-slate-400">{t.tx_date || "undated"}</td>
                  <td className="p-1.5"><form className="flex gap-1" onSubmit={(e) => { e.preventDefault(); const v = e.target.elements.shopifyId.value.trim(); if (v) match.mutate({ txId: t.tx_key, shopifyId: v }); }}>
                    <Input name="shopifyId" placeholder="e.g. 3191" className="h-7 w-24 text-xs" data-testid={`blitz-match-input-${t.tx_key.slice(-8)}`} />
                    <Button size="sm" type="submit" className="h-7 text-xs" data-testid={`blitz-match-btn-${t.tx_key.slice(-8)}`}>Match</Button></form></td>
                </tr>))}
              </tbody></table></div>
          </div>)}

        {imports?.imports?.length > 0 && (
          <div className="space-y-1" data-testid="blitz-import-history">
            <p className="text-[11px] uppercase tracking-wider text-slate-500">Import history</p>
            {imports.imports.map((i) => (
              <div key={i.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-400 border-b border-white/5 py-1.5" data-testid={`blitz-import-${i.id}`}>
                <span className="text-slate-300">{i.filename}</span>
                <span className="text-slate-600">{BLOCKS.find((b) => b.key === i.type)?.title}</span>
                <span>{i.inserted} new · {i.skipped_duplicates} dup · {i.corrections} corr{i.status === "reversed" ? " · REVERSED" : ""}</span>
                <span className="text-slate-600">{new Date(i.imported_at).toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" })}</span>
                {i.status !== "reversed" && (
                  <Button size="sm" variant="ghost" className="h-6 text-[11px] text-red-400" disabled={reverse.isPending}
                    onClick={() => { if (window.confirm(`Reverse ALL ${i.inserted} transactions from "${i.filename}"? History is preserved as audit, profit recalculates.`)) reverse.mutate(i.id); }}
                    data-testid={`blitz-reverse-${i.id}`}><RotateCcw className="h-3 w-3 mr-1" />Reverse</Button>)}
              </div>))}
          </div>)}
        <p className="text-[11px] text-slate-600">{cod.note} Sources: API/webhook = tracking only; financial data = your uploads or manual corrections. Uploads now run through the universal intelligent importer — it detects the report, cross-verifies every row against API/ledger records, and holds corrections for your approval.</p>
      </div>

      <UniversalImportDialog
        open={!!smart}
        file={smart?.file}
        hintBlock={smart?.hintBlock}
        hintProvider="blitzship"
        onClose={() => setSmart(null)}
        onCommitted={() => refresh()}
      />
    </Section>
  );
}
