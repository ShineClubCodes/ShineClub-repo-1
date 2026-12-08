import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import api from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { BUSINESS_PRESETS, periodRange, periodLabel, isoLocal } from "@/lib/periods";
import { useSyncAll, SyncAllButton, SyncAllPanel } from "@/components/dashboard/SyncAll";
import { SyncHealth } from "@/components/dashboard/SyncHealth";
import { CockpitCards } from "@/components/dashboard/CockpitCards";
import { MoneyFlow } from "@/components/dashboard/MoneyFlow";
import { OrderLifecycle } from "@/components/dashboard/OrderLifecycle";
import { Receivables, MoneyLocation } from "@/components/dashboard/Receivables";
import { CodReconciliation } from "@/components/dashboard/CodReconciliation";
import { UpcomingCod } from "@/components/dashboard/UpcomingCod";
import { BlitzshipImports } from "@/components/dashboard/BlitzshipImports";
import { ShippingBlock, AdsBlock, CancelBlock } from "@/components/dashboard/CostBlocks";
import { LegacyBusinessDashboard } from "@/components/dashboard/LegacyBusinessDashboard";
import { HealthBadge } from "@/components/profit/HealthBadge";
import { CogsMissing } from "@/components/profit/CogsMissing";
import { ProfitWaterfall } from "@/components/profit/ProfitWaterfall";
import { MoneyWent, WhyText } from "@/components/profit/MoneyWent";
import { RtoPanel } from "@/components/profit/RtoPanel";
import { OutcomeView } from "@/components/profit/OutcomeView";
import { AcceptancePanel } from "@/components/profit/AcceptancePanel";
import { TraceDialog } from "@/components/ProfitEngine";

function PeriodBar({ preset, setPreset, custom, setCustom, label }) {
  return (
    <div className="space-y-2" data-testid="biz-period-bar">
      <div className="flex flex-wrap gap-1.5">
        {BUSINESS_PRESETS.map(([id, l]) => (
          <Button key={id} size="sm" variant={preset === id ? "default" : "outline"} onClick={() => setPreset(id)} data-testid={`range-${id}`}
            className={preset === id ? "bg-amber-400 text-black hover:bg-amber-300 h-8" : "border-white/10 text-slate-300 h-8"}>{l}</Button>))}
        {preset === "custom" && <>
          <Input type="date" value={custom.start} max={custom.end} onChange={(e) => setCustom({ ...custom, start: e.target.value })} className="w-40 h-8 bg-[#0f1219] border-white/10 text-xs" data-testid="range-custom-start" />
          <Input type="date" value={custom.end} min={custom.start} onChange={(e) => setCustom({ ...custom, end: e.target.value })} className="w-40 h-8 bg-[#0f1219] border-white/10 text-xs" data-testid="range-custom-end" />
        </>}
      </div>
      <p className="text-base font-medium text-slate-100" data-testid="biz-period-label">{label}</p>
    </div>
  );
}

export default function BusinessDashboard() {
  const [preset, setPreset] = useState("all");
  const [custom, setCustom] = useState({ start: isoLocal(new Date(Date.now() - 29 * 864e5)), end: isoLocal(new Date()) });
  const [advanced, setAdvanced] = useState(false);
  const [trace, setTrace] = useState(null);
  const [start, end] = periodRange(preset, custom);
  const label = periodLabel(preset, start, end);
  const sync = useSyncAll();
  const { data: ck, isLoading, isError } = useQuery({
    queryKey: ["cockpit", start, end],
    queryFn: async () => (await api.get("/cockpit", { params: { start, end }, timeout: 120000 })).data,
  });

  return (
    <div className="space-y-5" data-testid="business-dashboard">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight">Business Cockpit</h2>
          <p className="text-xs text-slate-500 mt-0.5">Everything about ShineClub in one look — each number has one meaning</p>
        </div>
        <SyncAllButton sync={sync} />
      </div>
      <PeriodBar preset={preset} setPreset={setPreset} custom={custom} setCustom={setCustom} label={label} />
      <SyncAllPanel sync={sync} />
      <SyncHealth />

      {isLoading ? <div className="grid place-items-center h-64 text-slate-400"><Loader2 className="h-6 w-6 animate-spin" /></div>
        : isError || !ck ? <p className="text-sm text-red-300" data-testid="cockpit-error">Could not load the dashboard.</p> : (
          <>
            <HealthBadge health={ck.health} unavailable={ck.unavailable_components} />
            <CogsMissing cogs={ck.costs.cogs} start={start} end={end} />
            <CockpitCards ck={ck} />
            <MoneyFlow ck={ck} />
            <OrderLifecycle ck={ck} />
            <WhyText r={ck} />
            <div className="grid xl:grid-cols-2 gap-4">
              <ProfitWaterfall r={ck} onTrace={setTrace} />
              <MoneyWent r={ck} onTrace={setTrace} />
            </div>
            <RtoPanel r={ck} onTrace={setTrace} />
            <div className="grid lg:grid-cols-3 gap-4">
              <ShippingBlock ck={ck} onTrace={setTrace} />
              <AdsBlock ck={ck} onTrace={setTrace} />
              <CancelBlock ck={ck} onTrace={setTrace} />
            </div>
            <Receivables ck={ck} />
            <CodReconciliation end={end} />
            <UpcomingCod />
            <BlitzshipImports />
            <MoneyLocation ck={ck} />
            <OutcomeView start={start} end={end} label={label} compact />
            <AcceptancePanel start={start} end={end} path="/cockpit/acceptance" title="Is this dashboard trustworthy? (tests A–Y)" />
            <TraceDialog comp={trace} period={ck.period} onClose={() => setTrace(null)} />
          </>)}

      <div className="pt-2">
        <Button size="sm" variant="ghost" onClick={() => setAdvanced(!advanced)} className="text-slate-400" data-testid="biz-advanced-toggle">
          {advanced ? "Hide advanced ▴" : "Advanced (detailed operational tables & charts) ▾"}
        </Button>
      </div>
      {advanced && <LegacyBusinessDashboard start={start} end={end} />}
    </div>
  );
}
