import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileSpreadsheet, Upload } from "lucide-react";
import { toast } from "sonner";
import api from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Section } from "@/components/profit/ui";
import { UniversalImportDialog } from "@/components/dashboard/UniversalImportDialog";

const BLOCKS = [
  { key: "freight_invoice", label: "Freight Bills / Invoices", desc: "Shiprocket freight invoices with GST" },
  { key: "debit_note", label: "Debit Notes", desc: "Additional charges or adjustments" },
  { key: "credit_note", label: "Credit Notes", desc: "Refunds or reductions" },
  { key: "vas_ndr", label: "VAS / NDR Charges", desc: "Value-added services, NDR, delivery boost" },
  { key: "other_adjustments", label: "Other Shiprocket Bills", desc: "Any other Shiprocket financial document" },
];

export function ShiprocketBills() {
  const qc = useQueryClient();
  const [active, setActive] = useState(null); // {file, block}
  const [file, setFile] = useState(null);

  const pick = (block) => {
    const input = document.createElement("input");
    input.type = "file";
    input.accept = ".csv,.xlsx,.xls,.xlsm";
    input.onchange = (e) => {
      const f = e.target.files?.[0];
      if (f) setActive({ file: f, block });
    };
    input.click();
  };

  return (
    <Section title="Shiprocket Bills & Adjustments" sub="Upload invoices, debit notes, credit notes and other Shiprocket financial documents. The AI engine identifies each document type and reconciles it against existing charges." testid="shiprocket-bills">
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
        {BLOCKS.map((b) => (
          <Card key={b.key} className="bg-[#0f1219] border-white/10 p-4 space-y-2" data-testid={`bills-tile-${b.key}`}>
            <div className="flex items-center gap-2">
              <FileSpreadsheet className="h-4 w-4 text-slate-400" />
              <p className="text-sm font-medium text-slate-200">{b.label}</p>
            </div>
            <p className="text-[11px] text-slate-500">{b.desc}</p>
            <Button size="sm" variant="outline" className="w-full" onClick={() => pick(b.key)} data-testid={`bills-upload-${b.key}`}>
              <Upload className="h-3.5 w-3.5 mr-1" />Upload</Button>
          </Card>
        ))}
      </div>

      {active && (
        <UniversalImportDialog
          open={!!active}
          file={active.file}
          hintBlock={active.block}
          hintProvider="shiprocket"
          onClose={() => setActive(null)}
          onCommitted={() => { setActive(null); qc.invalidateQueries(); }}
        />
      )}
    </Section>
  );
}
