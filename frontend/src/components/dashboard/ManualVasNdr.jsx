import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import api, { formatApiErrorDetail } from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent,
  AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { toast } from "sonner";
import { Loader2, IndianRupee, Pencil } from "lucide-react";

const inr = (n) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 }).format(n || 0);

export const ManualVasNdr = () => {
  const qc = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState("");
  const [confirm, setConfirm] = useState(false);
  const { data, isLoading } = useQuery({ queryKey: ["profit-settings"], queryFn: async () => (await api.get("/profit/settings")).data });
  const current = data?.manual_vas_ndr ?? 0;
  const num = Number(value);
  const valid = value !== "" && Number.isFinite(num) && num >= 0;

  const save = useMutation({
    mutationFn: async () => (await api.post("/profit/settings", { manual_vas_ndr: num })).data,
    onSuccess: () => { toast.success(`VAS / NDR charges set to ${inr(num)} — Profit Engine updated`); setEditing(false); setConfirm(false); qc.invalidateQueries(); },
    onError: (e) => { toast.error(formatApiErrorDetail(e.response?.data?.detail) || "Save failed"); setConfirm(false); },
  });

  return (
    <Card className="bg-[#141821] border-white/5 p-5" data-testid="manual-vas-ndr">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex items-start gap-3">
          <div className="h-9 w-9 rounded-lg bg-amber-400/10 grid place-items-center"><IndianRupee className="h-4 w-4 text-amber-300" /></div>
          <div>
            <p className="text-sm font-medium text-slate-200">VAS / NDR Charges (all-time, manual)</p>
            <p className="text-[11px] text-slate-500 max-w-md">Total Shiprocket value-added-service and NDR charges. Counted once in the all-time Profit Engine under Other Shiprocket costs.</p>
          </div>
        </div>
        {!editing ? (
          <div className="flex items-center gap-3">
            <span className="text-xl font-semibold text-slate-100 tabular-nums" data-testid="manual-vas-ndr-current">{isLoading ? "…" : inr(current)}</span>
            <Button size="sm" variant="outline" className="border-white/10 text-slate-200" onClick={() => { setValue(String(current)); setEditing(true); }} data-testid="manual-vas-ndr-edit-btn"><Pencil className="h-3.5 w-3.5 mr-1.5" /> Edit</Button>
          </div>
        ) : (
          <div className="flex items-center gap-2">
            <Input type="number" min="0" step="0.01" value={value} onChange={(e) => setValue(e.target.value)} className="w-40 bg-[#0f1219] border-white/10" placeholder="Amount in ₹" data-testid="manual-vas-ndr-input" />
            <Button size="sm" disabled={!valid} onClick={() => setConfirm(true)} className="bg-amber-400 text-black hover:bg-amber-300" data-testid="manual-vas-ndr-save-btn">Save</Button>
            <Button size="sm" variant="ghost" className="text-slate-400" onClick={() => setEditing(false)} data-testid="manual-vas-ndr-cancel-btn">Cancel</Button>
          </div>
        )}
      </div>
      <AlertDialog open={confirm} onOpenChange={setConfirm}>
        <AlertDialogContent data-testid="manual-vas-ndr-confirm-dialog">
          <AlertDialogHeader>
            <AlertDialogTitle>Update VAS / NDR charges?</AlertDialogTitle>
            <AlertDialogDescription>Change from {inr(current)} to {inr(num)}. This changes the all-time Net Profit.</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel data-testid="manual-vas-ndr-confirm-cancel">Cancel</AlertDialogCancel>
            <AlertDialogAction onClick={(e) => { e.preventDefault(); save.mutate(); }} disabled={save.isPending} data-testid="manual-vas-ndr-confirm-ok">
              {save.isPending && <Loader2 className="h-4 w-4 mr-2 animate-spin" />} Confirm
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Card>
  );
};
