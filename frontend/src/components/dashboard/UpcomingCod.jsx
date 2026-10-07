import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Loader2, RefreshCw, Search } from "lucide-react";
import { toast } from "sonner";
import api from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { inr, Section } from "@/components/profit/ui";

const BUCKET_ORDER = ["0_7", "8_15", "16_30", "31_plus"];

export function UpcomingCod() {
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [bucket, setBucket] = useState(null);
  const { data, isLoading } = useQuery({ queryKey: ["cod-upcoming"], queryFn: async () => (await api.get("/cod/upcoming")).data });
  const recheck = useMutation({
    mutationFn: async () => (await api.post("/cod/recheck")).data,
    onSuccess: (d) => {
      toast.success(`Live re-check done: ${d.checked} AWBs checked · ${d.now_remitted} now remitted · ${d.still_pending} still pending${d.failed ? ` · ${d.failed} failed` : ""}`);
      qc.invalidateQueries({ queryKey: ["cod-upcoming"] });
      qc.invalidateQueries({ queryKey: ["cod-recon"] });
      qc.invalidateQueries({ queryKey: ["cockpit"] });
    },
    onError: (e) => toast.error(e?.response?.data?.detail || "Live re-check failed"),
  });

  const rows = useMemo(() => {
    if (!data) return [];
    const needle = q.trim().toLowerCase();
    return data.rows.filter((r) =>
      (!bucket || r.bucket === bucket) &&
      (!needle || (r.awb || "").toLowerCase().includes(needle) || String(r.order || "").toLowerCase().includes(needle)));
  }, [data, q, bucket]);

  const exportCsv = () => {
    if (!data) return;
    const head = ["AWB", "Order", "Courier", "Delivered On", "Days Since Delivery", "COD Amount", "Remittance Status", "Expected Remittance", "Status Last Checked"];
    const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const lines = [head.join(",")].concat(data.rows.map((r) =>
      [r.awb, r.order, r.courier, r.delivered_date, r.days_since_delivery, r.amount, r.remittance_status, r.expected_remittance_date, r.checked_at].map(esc).join(",")));
    const url = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: `upcoming-cod-remittance-${data.as_of}.csv` });
    a.click(); URL.revokeObjectURL(url);
  };

  return (
    <Section title="Upcoming COD remittance — AWB wise" sub="Every delivered COD order whose payment Shiprocket has not remitted yet, verified by AWB. Use live re-check to pull the latest status from Shiprocket." testid="upcoming-cod"
      right={<div className="flex gap-2">
        <Button size="sm" variant="outline" className="h-8" onClick={exportCsv} disabled={!data?.rows?.length} data-testid="upcoming-cod-export">
          <Download className="h-3.5 w-3.5 mr-1" />CSV</Button>
        <Button size="sm" className="h-8 bg-amber-400 text-black" onClick={() => recheck.mutate()} disabled={recheck.isPending || !data?.rows?.length} data-testid="upcoming-cod-recheck">
          {recheck.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin mr-1" /> : <RefreshCw className="h-3.5 w-3.5 mr-1" />}Re-check AWBs live</Button>
      </div>}>
      {isLoading || !data ? <Loader2 className="h-5 w-5 animate-spin text-slate-500" /> : <div className="space-y-3">
        <div className="grid grid-cols-2 lg:grid-cols-6 gap-2">
          <div className="rounded-lg border border-white/10 bg-[#0f1219] p-3" data-testid="upcoming-cod-total">
            <p className="text-[11px] uppercase tracking-wider text-slate-500">Total upcoming</p>
            <p className="text-xl font-semibold tabular-nums text-amber-500">{inr(data.total.amount)}</p>
            <p className="text-[11px] text-slate-500">{data.total.orders} orders</p>
          </div>
          <div className="rounded-lg border border-white/10 bg-[#0f1219] p-3" data-testid="upcoming-cod-overdue">
            <p className="text-[11px] uppercase tracking-wider text-slate-500">Overdue</p>
            <p className="text-xl font-semibold tabular-nums text-red-400">{inr(data.overdue.amount)}</p>
            <p className="text-[11px] text-slate-500">{data.overdue.orders} past expected date</p>
          </div>
          {BUCKET_ORDER.map((k) => data.buckets[k] && (
            <button key={k} onClick={() => setBucket(bucket === k ? null : k)}
              className={`rounded-lg border p-3 text-left transition-colors ${bucket === k ? "border-amber-400 bg-amber-400/10" : "border-white/10 bg-[#0f1219] hover:border-white/25"}`}
              data-testid={`upcoming-cod-bucket-${k}`}>
              <p className="text-[11px] uppercase tracking-wider text-slate-500">{data.buckets[k].label}</p>
              <p className="text-lg font-semibold tabular-nums text-slate-200">{inr(data.buckets[k].amount)}</p>
              <p className="text-[11px] text-slate-500">{data.buckets[k].orders} orders</p>
            </button>))}
        </div>

        <div className="flex items-center gap-2">
          <div className="relative w-64">
            <Search className="absolute left-2 top-2 h-3.5 w-3.5 text-slate-500" />
            <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search AWB or order no." className="h-8 pl-7 text-xs" data-testid="upcoming-cod-search" />
          </div>
          {bucket && <Button size="sm" variant="ghost" className="h-8 text-xs" onClick={() => setBucket(null)} data-testid="upcoming-cod-clear-filter">Clear filter</Button>}
          <p className="text-[11px] text-slate-500 ml-auto">{rows.length} of {data.total.orders} shown{bucket ? ` · ${data.buckets[bucket]?.label}` : ""}</p>
        </div>

        {!rows.length ? (
          <p className="text-sm text-slate-500 py-4" data-testid="upcoming-cod-empty">
            {data.total.orders ? "No orders match this filter." : "No upcoming COD remittance — every delivered COD order is remitted."}</p>
        ) : (
          <div className="rounded-lg border border-white/10 overflow-x-auto" data-testid="upcoming-cod-table">
            <table className="w-full text-xs">
              <thead><tr className="text-left text-slate-500 border-b border-white/10">
                <th className="p-2">AWB</th><th className="p-2">Order</th><th className="p-2">Courier</th><th className="p-2">Delivered</th>
                <th className="p-2 text-right">Days</th><th className="p-2">Expected remittance</th><th className="p-2">Shiprocket status</th><th className="p-2 text-right">COD amount</th>
              </tr></thead>
              <tbody>{rows.map((r) => (
                <tr key={r.awb} className="border-b border-white/5 hover:bg-white/[0.02]" data-testid={`upcoming-cod-row-${r.awb}`}>
                  <td className="p-2 font-mono text-slate-200">{r.awb}</td>
                  <td className="p-2 text-slate-300">{r.order || "—"}</td>
                  <td className="p-2 text-slate-400">{r.courier || "—"}</td>
                  <td className="p-2 tabular-nums text-slate-300">{r.delivered_date}</td>
                  <td className={`p-2 text-right tabular-nums ${r.days_since_delivery > 15 ? "text-red-400" : r.days_since_delivery > 7 ? "text-amber-500" : "text-slate-300"}`}>{r.days_since_delivery}</td>
                  <td className="p-2 tabular-nums text-slate-300">{r.expected_remittance_date || <span className="text-slate-600">unknown</span>}
                    {r.expected_remittance_date && r.expected_remittance_date < data.as_of && <span className="text-red-400 ml-1">overdue</span>}</td>
                  <td className="p-2 text-slate-400">{r.remittance_status || "not set"}</td>
                  <td className="p-2 text-right tabular-nums text-amber-500">{inr(r.amount)}{r.amount_basis === "partial COD value" && <span className="text-slate-500"> *</span>}</td>
                </tr>))}
              </tbody>
            </table>
          </div>)}
        <p className="text-[11px] text-slate-500" data-testid="upcoming-cod-note">{data.note} * partial COD collected. Source: {data.source}</p>
      </div>}
    </Section>
  );
}
