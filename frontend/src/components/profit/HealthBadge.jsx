import { useState } from "react";
import { ChevronDown } from "lucide-react";

const TONE = {
  green: { dot: "bg-emerald-400", box: "border-emerald-500/30 bg-emerald-500/[0.07]", text: "text-emerald-300" },
  yellow: { dot: "bg-amber-400", box: "border-amber-500/30 bg-amber-500/[0.07]", text: "text-amber-300" },
  red: { dot: "bg-red-400", box: "border-red-500/30 bg-red-500/[0.07]", text: "text-red-300" },
};

export function HealthBadge({ health, unavailable }) {
  const [open, setOpen] = useState(false);
  if (!health) return null;
  const t = TONE[health.level] || TONE.yellow;
  return (
    <div className={`rounded-xl border p-4 ${t.box}`} data-testid="health-badge" data-level={health.level}>
      <button type="button" onClick={() => setOpen(!open)} className="w-full flex items-center gap-3 text-left" data-testid="health-toggle">
        <span className={`h-3 w-3 rounded-full ${t.dot} shadow-[0_0_12px] shadow-current`} />
        <div className="flex-1">
          <p className={`text-xs font-semibold tracking-wider ${t.text}`}>FINANCIAL DATA HEALTH · {health.label}</p>
          <p className="text-sm text-slate-300 mt-0.5">{health.message}</p>
          {unavailable?.length > 0 && <p className="text-xs text-slate-400 mt-1" data-testid="health-unavailable">Profit below EXCLUDES unavailable data: {unavailable.join(" · ")}</p>}
        </div>
        {health.reasons?.length > 0 && <span className="text-xs text-slate-400 flex items-center gap-1">{health.reasons.length} issue{health.reasons.length > 1 ? "s" : ""}<ChevronDown className={`h-4 w-4 transition-transform ${open ? "rotate-180" : ""}`} /></span>}
      </button>
      {open && (
        <ul className="mt-3 space-y-2 border-t border-white/5 pt-3" data-testid="health-reasons">
          {health.reasons.map((r) => (
            <li key={r.id} className="text-xs" data-testid={`health-reason-${r.id}`}>
              <span className={r.blocking ? "text-red-300 font-medium" : "text-amber-200 font-medium"}>{r.blocking ? "● " : "○ "}{r.label}</span>
              <span className="text-slate-400"> — {r.detail}</span>
            </li>))}
        </ul>)}
    </div>
  );
}
