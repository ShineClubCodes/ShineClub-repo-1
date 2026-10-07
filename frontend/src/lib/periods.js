const pad = (n) => String(n).padStart(2, "0");
export const isoLocal = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };

export const BUSINESS_PRESETS = [
  ["today", "Today"], ["yesterday", "Yesterday"], ["week", "This Week"], ["last30", "Last 30 Days"], ["month", "This Month"],
  ["last_month", "Last Month"], ["last_3m", "Last 3 Months"], ["last_6m", "Last 6 Months"], ["year", "This Year"],
  ["all", "All Time"], ["custom", "Custom"],
];

export const PERIOD_PRESETS = [
  ["today", "Today"], ["last7", "Last 7 Days"], ["last30", "Last 30 Days"], ["month", "This Month"],
  ["last_month", "Last Month"], ["year", "This Year"], ["all", "All Time"], ["custom", "Custom Range"],
];

// Rolling windows are inclusive of today: Last 30 Days = today-29 … today.
export function periodRange(preset, custom = {}) {
  const t = new Date();
  if (preset === "today") return [isoLocal(t), isoLocal(t)];
  if (preset === "yesterday") return [isoLocal(addDays(t, -1)), isoLocal(addDays(t, -1))];
  if (preset === "week") return [isoLocal(addDays(t, -((t.getDay() + 6) % 7))), isoLocal(t)];
  if (preset === "last_3m") return [isoLocal(addDays(new Date(t.getFullYear(), t.getMonth() - 3, t.getDate()), 1)), isoLocal(t)];
  if (preset === "last_6m") return [isoLocal(addDays(new Date(t.getFullYear(), t.getMonth() - 6, t.getDate()), 1)), isoLocal(t)];
  if (preset === "last7") return [isoLocal(addDays(t, -6)), isoLocal(t)];
  if (preset === "last30") return [isoLocal(addDays(t, -29)), isoLocal(t)];
  if (preset === "month") return [isoLocal(new Date(t.getFullYear(), t.getMonth(), 1)), isoLocal(t)];
  if (preset === "last_month") return [isoLocal(new Date(t.getFullYear(), t.getMonth() - 1, 1)), isoLocal(new Date(t.getFullYear(), t.getMonth(), 0))];
  if (preset === "year") return [isoLocal(new Date(t.getFullYear(), 0, 1)), isoLocal(t)];
  if (preset === "custom" && custom.start && custom.end) return [custom.start, custom.end];
  return ["2024-01-01", isoLocal(t)];
}

const fmt = (iso, withYear) => new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short", ...(withYear ? { year: "numeric" } : {}) });

export function periodLabel(preset, start, end) {
  const name = ([...PERIOD_PRESETS, ...BUSINESS_PRESETS].find(([k]) => k === preset) || [])[1] || "Custom Range";
  if (preset === "all") return `All Time · up to ${fmt(end, true)}`;
  const sameYear = start.slice(0, 4) === end.slice(0, 4);
  return start === end ? `${name} · ${fmt(start, true)}` : `${name} · ${fmt(start, !sameYear)} – ${fmt(end, true)}`;
}
