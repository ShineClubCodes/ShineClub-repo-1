import { Info } from "lucide-react";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";

export const inr = (n) => (n === null || n === undefined) ? null : new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n || 0);
export const pctOf = (a, b) => (b ? `${((a / b) * 100).toFixed(1)}%` : "—");
export const Unavailable = ({ label = "Data Unavailable" }) => <span className="text-red-300 italic">{label}</span>;

export const Money = ({ v, unavailable, label }) => (unavailable || v === null || v === undefined) ? <Unavailable label={label} /> : <span className="tabular-nums">{inr(v)}</span>;

export function Tip({ text, testid }) {
  return (
    <TooltipProvider delayDuration={100}>
      <Tooltip>
        <TooltipTrigger asChild><button type="button" className="text-slate-500 hover:text-slate-300 transition-colors" data-testid={testid}><Info className="h-3.5 w-3.5" /></button></TooltipTrigger>
        <TooltipContent className="max-w-xs text-xs leading-relaxed">{text}</TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}

export function Section({ title, sub, right, children, testid }) {
  return (
    <section className="rounded-xl border border-white/5 bg-[#141821] p-4 sm:p-5 min-w-0 overflow-hidden" data-testid={testid}>
      <div className="flex flex-wrap items-start justify-between gap-2 mb-4">
        <div><h3 className="text-sm font-semibold text-slate-100">{title}</h3>{sub && <p className="text-xs text-slate-500 mt-0.5">{sub}</p>}</div>
        {right}
      </div>
      {children}
    </section>
  );
}
