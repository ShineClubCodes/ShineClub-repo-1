import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import api from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from "@/components/ui/table";
import { toast } from "sonner";
import {
  Loader2, RefreshCw, Link2, Unlink, CheckCircle2, AlertTriangle, FileSpreadsheet,
} from "lucide-react";

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;

export default function SheetsSync() {
  const qc = useQueryClient();
  const [url, setUrl] = useState("");
  const [tab, setTab] = useState("Sheet1");
  const [hasHeader, setHasHeader] = useState(true);
  const [columns, setColumns] = useState("date, category, description, vendor, amount");

  const { data: status, isLoading } = useQuery({
    queryKey: ["sheets-status"],
    refetchOnWindowFocus: true,
    queryFn: async () => {
      const { data } = await api.get("/sheets/status");
      if (data.config) {
        setUrl(data.config.spreadsheet_url || "");
        setTab(data.config.tab_name || "Sheet1");
        setHasHeader(data.config.has_header ?? true);
        setColumns((data.config.columns || []).join(", "));
      }
      return data;
    },
  });

  const saveConfig = useMutation({
    mutationFn: async () => {
      const cols = columns.split(",").map((c) => c.trim().toLowerCase()).filter(Boolean);
      return (await api.post("/sheets/config", {
        spreadsheet_url: url, tab_name: tab, has_header: hasHeader, columns: cols,
      })).data;
    },
    onSuccess: () => {
      toast.success("Sheet configuration saved");
      qc.invalidateQueries({ queryKey: ["sheets-status"] });
    },
    onError: (e) => toast.error(e.response?.data?.detail || "Failed to save config"),
  });

  const sync = useMutation({
    mutationFn: async () => (await api.post("/sheets/sync")).data,
    onSuccess: (d) => {
      toast.success(
        `Sync complete (${d.sync_type}): +${d.created} new, ${d.updated} updated, ${d.deleted} removed`
      );
      qc.invalidateQueries({ queryKey: ["sheets-status"] });
      qc.invalidateQueries({ queryKey: ["entity", "expenses"] });
      qc.invalidateQueries({ queryKey: ["overview"] });
    },
    onError: (e) => toast.error(e.response?.data?.detail || "Sync failed"),
  });

  const disconnect = useMutation({
    mutationFn: async () => (await api.post("/sheets/disconnect")).data,
    onSuccess: () => {
      toast.success("Google account disconnected");
      qc.invalidateQueries({ queryKey: ["sheets-status"] });
    },
  });

  if (isLoading)
    return (
      <div className="grid place-items-center h-64 text-slate-400">
        <Loader2 className="h-6 w-6 animate-spin" />
      </div>
    );

  const connectGoogle = () => {
    const url = `${API}/oauth/sheets/login`;
    // Break out of the preview iframe so Google's consent screen loads top-level.
    try {
      (window.top || window).location.href = url;
    } catch {
      window.location.href = url;
    }
  };

  return (
    <div className="max-w-4xl space-y-6" data-testid="sheets-sync-panel">
      <div>
        <h2 className="text-xl font-semibold tracking-tight flex items-center gap-2">
          <FileSpreadsheet className="h-5 w-5 text-emerald-400" /> Google Sheets Expense Sync
        </h2>
        <p className="text-sm text-slate-400 mt-1">
          Sync business expenses from a Google Sheet. Supports initial historical sync,
          incremental re-sync, duplicate protection and edited/deleted-row handling.
        </p>
      </div>

      {/* Not configured */}
      {!status?.configured && (
        <Card className="p-5 bg-amber-500/5 border-amber-500/20" data-testid="sheets-not-configured">
          <div className="flex gap-3">
            <AlertTriangle className="h-5 w-5 text-amber-400 shrink-0 mt-0.5" />
            <div className="text-sm text-slate-300 space-y-1">
              <p className="font-medium text-amber-300">Google OAuth not configured yet</p>
              <p>
                Add <code className="text-amber-300">GOOGLE_CLIENT_ID</code> and{" "}
                <code className="text-amber-300">GOOGLE_CLIENT_SECRET</code> from your Google
                Cloud project (OAuth Web client) to enable the connection. Redirect URI to
                whitelist:
              </p>
              <code className="block mt-1 text-xs text-slate-400 break-all">
                {API}/oauth/sheets/callback
              </code>
            </div>
          </div>
        </Card>
      )}

      {/* Connection */}
      <Card className="p-5 bg-[#141821] border-white/5">
        <div className="flex items-center justify-between">
          <div>
            <p className="text-sm font-medium">Connection</p>
            {status?.connected ? (
              <p className="text-sm text-emerald-400 flex items-center gap-1.5 mt-1"
                 data-testid="sheets-connected">
                <CheckCircle2 className="h-4 w-4" /> Connected {status.email && `· ${status.email}`}
              </p>
            ) : (
              <p className="text-sm text-slate-500 mt-1">Not connected</p>
            )}
          </div>
          {status?.connected ? (
            <Button
              variant="outline"
              data-testid="sheets-disconnect-button"
              onClick={() => disconnect.mutate()}
              className="border-white/10"
            >
              <Unlink className="h-4 w-4 mr-2" /> Disconnect
            </Button>
          ) : (
            <Button
              data-testid="sheets-connect-button"
              disabled={!status?.configured}
              onClick={connectGoogle}
              className="bg-emerald-500 text-black hover:bg-emerald-400"
            >
              <Link2 className="h-4 w-4 mr-2" /> Connect Google
            </Button>
          )}
        </div>
      </Card>

      {/* Config */}
      <Card className="p-5 bg-[#141821] border-white/5 space-y-4">
        <p className="text-sm font-medium">Sheet configuration</p>
        <div>
          <Label className="text-slate-300">Spreadsheet URL or ID</Label>
          <Input
            data-testid="sheets-url-input"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://docs.google.com/spreadsheets/d/…"
            className="mt-1.5 bg-[#0f1219] border-white/10"
          />
        </div>
        <div className="grid grid-cols-2 gap-4">
          <div>
            <Label className="text-slate-300">Tab / sheet name</Label>
            <Input
              data-testid="sheets-tab-input"
              value={tab}
              onChange={(e) => setTab(e.target.value)}
              className="mt-1.5 bg-[#0f1219] border-white/10"
            />
          </div>
          <div className="flex items-end gap-2 pb-2">
            <Checkbox
              id="hasHeader"
              checked={hasHeader}
              onCheckedChange={(v) => setHasHeader(!!v)}
              data-testid="sheets-header-checkbox"
            />
            <Label htmlFor="hasHeader" className="text-slate-300">First row is a header</Label>
          </div>
        </div>
        <div>
          <Label className="text-slate-300">Column order (comma-separated)</Label>
          <Input
            data-testid="sheets-columns-input"
            value={columns}
            onChange={(e) => setColumns(e.target.value)}
            className="mt-1.5 bg-[#0f1219] border-white/10"
          />
          <p className="text-xs text-slate-500 mt-1">
            Must include <code>amount</code>. Recognised fields: date, category, description,
            vendor, amount.
          </p>
        </div>
        <div className="flex gap-3">
          <Button
            data-testid="sheets-save-config-button"
            onClick={() => saveConfig.mutate()}
            disabled={saveConfig.isPending}
            variant="outline"
            className="border-white/10"
          >
            {saveConfig.isPending && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
            Save configuration
          </Button>
          <Button
            data-testid="sheets-sync-button"
            onClick={() => sync.mutate()}
            disabled={sync.isPending || !status?.connected || !status?.config}
            className="bg-amber-400 text-black hover:bg-amber-300"
          >
            {sync.isPending ? (
              <Loader2 className="h-4 w-4 mr-2 animate-spin" />
            ) : (
              <RefreshCw className="h-4 w-4 mr-2" />
            )}
            Sync now
          </Button>
        </div>
      </Card>

      {/* Status summary */}
      <div className="grid grid-cols-3 gap-4">
        <Card className="p-4 bg-[#141821] border-white/5">
          <p className="text-xs uppercase tracking-wide text-slate-500">Active synced</p>
          <p className="text-2xl font-semibold mt-1" data-testid="sheets-active-count">
            {status?.synced_active ?? 0}
          </p>
        </Card>
        <Card className="p-4 bg-[#141821] border-white/5">
          <p className="text-xs uppercase tracking-wide text-slate-500">Removed (soft-deleted)</p>
          <p className="text-2xl font-semibold mt-1">{status?.synced_deleted ?? 0}</p>
        </Card>
        <Card className="p-4 bg-[#141821] border-white/5">
          <p className="text-xs uppercase tracking-wide text-slate-500">Last sync</p>
          <p className="text-sm font-medium mt-2">
            {status?.last_sync ? (
              <Badge
                variant="outline"
                className="bg-emerald-500/15 text-emerald-300 border-emerald-500/20"
              >
                {status.last_sync.sync_type} · {status.last_sync.status}
              </Badge>
            ) : (
              <span className="text-slate-500">Never</span>
            )}
          </p>
        </Card>
      </div>

      {/* Sync logs */}
      <SyncLogTable />
    </div>
  );
}

function SyncLogTable() {
  const { data: logs } = useQuery({
    queryKey: ["sheets-logs"],
    queryFn: async () => (await api.get("/sheets/logs")).data,
  });
  if (!logs?.length) return null;
  return (
    <div>
      <p className="text-sm font-medium text-slate-400 mb-3">Sync history</p>
      <Card className="bg-[#141821] border-white/5 overflow-hidden">
        <Table>
          <TableHeader>
            <TableRow className="border-white/5 hover:bg-transparent">
              {["Type", "Status", "Fetched", "Created", "Updated", "Deleted", "Failed", "When"].map((h) => (
                <TableHead key={h} className="text-slate-400">{h}</TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {logs.map((l) => (
              <TableRow key={l.id} className="border-white/5">
                <TableCell className="text-slate-200">{l.sync_type}</TableCell>
                <TableCell>
                  <Badge
                    variant="outline"
                    className={
                      l.status === "success"
                        ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/20"
                        : l.status === "failed"
                        ? "bg-red-500/15 text-red-300 border-red-500/20"
                        : "bg-amber-500/15 text-amber-300 border-amber-500/20"
                    }
                  >
                    {l.status}
                  </Badge>
                </TableCell>
                <TableCell className="text-slate-200">{l.records_fetched}</TableCell>
                <TableCell className="text-emerald-300">{l.records_created}</TableCell>
                <TableCell className="text-amber-300">{l.records_updated}</TableCell>
                <TableCell className="text-red-300">{l.records_deleted}</TableCell>
                <TableCell className="text-slate-400">{l.records_failed}</TableCell>
                <TableCell className="text-slate-500 text-xs">
                  {l.finished_at ? new Date(l.finished_at).toLocaleString() : "—"}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Card>
    </div>
  );
}
