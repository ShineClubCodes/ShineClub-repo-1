import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, RefreshCw, CheckCircle2, XCircle, TriangleAlert, Clock } from "lucide-react";
import { toast } from "sonner";
import api from "@/lib/api";
import { Button } from "@/components/ui/button";

const ICON = {
  success: <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />, failed: <XCircle className="h-3.5 w-3.5 text-red-400" />,
  reauth_required: <TriangleAlert className="h-3.5 w-3.5 text-amber-400" />, stale: <TriangleAlert className="h-3.5 w-3.5 text-amber-400" />,
  running: <Loader2 className="h-3.5 w-3.5 text-blue-400 animate-spin" />, skipped: <Clock className="h-3.5 w-3.5 text-slate-500" />,
  pending: <Clock className="h-3.5 w-3.5 text-slate-600" />,
};

export function useSyncAll() {
  const qc = useQueryClient();
  const [syncing, setSyncing] = useState(false);
  const [showResult, setShowResult] = useState(false);
  const { data: state } = useQuery({
    queryKey: ["sync-all-progress"],
    queryFn: async () => (await api.get("/sync/all/progress")).data,
    refetchInterval: (q) => ((syncing || q?.state?.data?.running) ? 1500 : false),
  });
  useEffect(() => {
    if (!syncing && state?.running) setSyncing(true);
    if (syncing && state?.finished) {
      setSyncing(false);
      setShowResult(true);
      qc.invalidateQueries();
      (state.status === "success" ? toast.success : state.status === "partial" ? toast.warning : toast.error)(state.summary || "Sync finished");
    }
  }, [syncing, state?.finished]); // eslint-disable-line react-hooks/exhaustive-deps
  const start = useMutation({
    mutationFn: async () => (await api.post("/sync/all")).data,
    onSuccess: () => { setSyncing(true); toast.message("SYNC ALL started — fetching, reconciling & recalculating…"); },
    onError: (e) => toast.error(e.response?.data?.detail || "Could not start sync"),
  });
  return { syncing, state, start, showResult };
}

export function SyncAllButton({ sync }) {
  return (
    <Button size="sm" onClick={() => sync.start.mutate()} disabled={sync.syncing || sync.start.isPending}
      className="bg-emerald-500 text-black hover:bg-emerald-400 font-medium" data-testid="sync-all-btn">
      {sync.syncing ? <Loader2 className="h-4 w-4 mr-1.5 animate-spin" /> : <RefreshCw className="h-4 w-4 mr-1.5" />}
      {sync.syncing ? "Syncing…" : "Sync All Data"}
    </Button>
  );
}

export function SyncAllPanel({ sync }) {
  const s = sync.state;
  if (!(sync.syncing || s?.running || (sync.showResult && s?.components))) return null;
  return (
    <div className="rounded-xl border border-white/5 bg-[#141821] p-4" data-testid="sync-all-pipeline">
      <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
        <p className="text-sm font-medium text-slate-200">Sync Pipeline</p>
        <span className={`text-xs ${s?.status === "failed" ? "text-red-400" : s?.status === "partial" ? "text-amber-400" : "text-slate-400"}`}>{s?.summary || "Running…"}</span>
      </div>
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-x-4 gap-y-1.5">
        {(s?.steps || []).map((st) => {
          const c = (s?.components || {})[st.key] || { status: "pending" };
          return (
            <div key={st.key} className="flex items-center gap-2 text-xs min-w-0" data-testid={`sync-step-${st.key}`} title={c.message || ""}>
              {ICON[c.status] || ICON.pending}<span className="text-slate-300 truncate">{st.label}</span>
              {c.status === "reauth_required" && <span className="text-amber-400 text-[10px]">reconnect</span>}
            </div>);
        })}
      </div>
    </div>
  );
}
