import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import api from "@/lib/api";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { inr, Section } from "./ui";

export function EventLedger({ start, end }) {
  const [type, setType] = useState("");
  const { data, isLoading } = useQuery({ queryKey: ["pe-events", start, end, type],
    queryFn: async () => (await api.get("/profit/events", { params: { start, end, type: type || undefined, limit: 300 } })).data });
  return (
    <Section title="Financial Event Ledger" sub="Every event with source, record ID, date, amount, recognition category and reconciliation status" testid="event-ledger"
      right={<select value={type} onChange={(e) => setType(e.target.value)} className="h-8 rounded-md bg-[#0f1219] border border-white/10 text-slate-300 text-xs px-2" data-testid="event-type-filter">
        <option value="">All event types</option>{(data?.types || []).map((t) => <option key={t.type} value={t.type}>{`${t.type} (${t.count})`}</option>)}</select>}>
      {isLoading ? <Loader2 className="h-5 w-5 animate-spin mx-auto text-slate-400" /> : (
        <>
          <div className="flex flex-wrap gap-1.5 mb-3">{(data?.types || []).map((t) => <span key={t.type} className="text-[10px] px-2 py-0.5 rounded bg-white/5 text-slate-300">{t.type}: {t.count} · {inr(t.amount)}</span>)}</div>
          <div className="overflow-auto max-h-[480px]"><Table>
            <TableHeader><TableRow>{["Date", "Type", "Category", "Amount", "Source", "Source ID", "Order", "Reconciliation"].map((h) => <TableHead key={h} className="text-xs text-slate-400">{h}</TableHead>)}</TableRow></TableHeader>
            <TableBody>{(data?.rows || []).map((r, i) => (
              <TableRow key={i} className="text-xs border-white/5">
                <TableCell>{r.event_date}</TableCell><TableCell className="text-slate-200">{r.canonical_type}</TableCell>
                <TableCell className="text-slate-400">{r.recognition_category}</TableCell><TableCell className="tabular-nums">{inr(r.amount)}</TableCell>
                <TableCell className="text-slate-400">{r.source}</TableCell><TableCell className="text-slate-500 max-w-[160px] truncate">{r.source_record_id}</TableCell>
                <TableCell className="text-slate-400">{r.order_id || "—"}</TableCell><TableCell className="text-slate-400">{r.reconciliation_status}</TableCell>
              </TableRow>))}</TableBody>
          </Table></div>
        </>)}
    </Section>
  );
}
