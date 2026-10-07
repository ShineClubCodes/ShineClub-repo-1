import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Loader2, CheckCircle2, XCircle, ShieldCheck } from "lucide-react";
import api from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Section } from "./ui";

export function AcceptancePanel({ start, end, path = "/profit/acceptance", title }) {
  const [run, setRun] = useState(false);
  const { data, isFetching, refetch } = useQuery({ queryKey: ["pe-acceptance", path, start, end], enabled: run,
    queryFn: async () => (await api.get(path, { params: { start, end }, timeout: 120000 })).data });
  return (
    <Section title={title || "Is this number trustworthy?"} sub="Runs the 18 accounting acceptance tests (A–R) live against your database for this period." testid="acceptance-panel"
      right={<Button size="sm" onClick={() => (run ? refetch() : setRun(true))} disabled={isFetching} className="h-8 bg-slate-200 text-black hover:bg-white" data-testid="acceptance-run-btn">
        {isFetching ? <Loader2 className="h-4 w-4 animate-spin" /> : <ShieldCheck className="h-4 w-4" />}<span className="ml-1.5">{data ? "Re-run tests" : "Run acceptance tests"}</span></Button>}>
      {data && (
        <>
          <p className={`text-sm font-medium mb-3 ${data.all_pass ? "text-emerald-300" : "text-red-300"}`} data-testid="acceptance-score">{data.passed}/{data.total} tests passed</p>
          <ul className="grid md:grid-cols-2 gap-2">
            {data.tests.map((t) => (
              <li key={t.id} className="flex gap-2 rounded-lg bg-[#0f1219] border border-white/5 p-2.5" data-testid={`acceptance-${t.id}`}>
                {t.pass ? <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0 mt-0.5" /> : <XCircle className="h-4 w-4 text-red-400 shrink-0 mt-0.5" />}
                <div><p className="text-xs text-slate-100"><b>{t.id}.</b> {t.title}</p><p className="text-[11px] text-slate-500 mt-0.5">{t.evidence}</p></div>
              </li>))}
          </ul>
        </>)}
    </Section>
  );
}
