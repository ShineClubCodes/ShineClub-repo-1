import { useMemo, useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import api, { formatApiErrorDetail } from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter, DialogTrigger,
} from "@/components/ui/dialog";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from "@/components/ui/table";
import { toast } from "sonner";
import { PieChart, Pie, Cell, ResponsiveContainer, Tooltip, LineChart, Line, XAxis, YAxis, CartesianGrid, Legend } from "recharts";
import {
  Plus, Upload, Sparkles, Loader2, Trash2, Search, AlertTriangle, Repeat, Send,
} from "lucide-react";

const inr = (n) =>
  new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n || 0);

const PIE = ["#fbbf24", "#34d399", "#60a5fa", "#f472b6", "#a78bfa", "#fb923c", "#22d3ee", "#facc15", "#4ade80", "#f87171"];

function computeRange(kind, cs, ce) {
  const now = new Date();
  const iso = (d) => d.toISOString().slice(0, 10);
  if (kind === "this_month")
    return [iso(new Date(now.getFullYear(), now.getMonth(), 1)), iso(new Date(now.getFullYear(), now.getMonth() + 1, 0))];
  if (kind === "last_month")
    return [iso(new Date(now.getFullYear(), now.getMonth() - 1, 1)), iso(new Date(now.getFullYear(), now.getMonth(), 0))];
  if (kind === "this_year")
    return [iso(new Date(now.getFullYear(), 0, 1)), iso(new Date(now.getFullYear(), 11, 31))];
  if (kind === "custom") return [cs || null, ce || null];
  return [null, null];
}

export default function ExpenseTracker() {
  const qc = useQueryClient();
  const [dateKind, setDateKind] = useState("all");
  const [customStart, setCustomStart] = useState("");
  const [customEnd, setCustomEnd] = useState("");
  const [source, setSource] = useState("all");
  const [partner, setPartner] = useState("all");
  const [search, setSearch] = useState("");
  const [addOpen, setAddOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [analysisOpen, setAnalysisOpen] = useState(false);

  const [start, end] = useMemo(() => computeRange(dateKind, customStart, customEnd), [dateKind, customStart, customEnd]);

  const params = useMemo(() => {
    const p = { source_type: source, paid_by: partner };
    if (start) p.start = start;
    if (end) p.end = end;
    return p;
  }, [source, partner, start, end]);

  const { data: partners = [] } = useQuery({
    queryKey: ["partners"],
    queryFn: async () => (await api.get("/partners")).data,
  });
  const { data: categories = [] } = useQuery({
    queryKey: ["expense-categories"],
    queryFn: async () => (await api.get("/expenses/categories")).data.categories,
  });
  const { data: expenses = [], isLoading } = useQuery({
    queryKey: ["expenses", params, search],
    queryFn: async () => (await api.get("/expenses", { params: { ...params, search: search || undefined } })).data,
  });
  const { data: stats } = useQuery({
    queryKey: ["expense-stats", params],
    queryFn: async () => (await api.get("/expenses/stats", { params })).data,
  });
  const { data: trends = [] } = useQuery({
    queryKey: ["expense-trends", params],
    queryFn: async () => (await api.get("/expenses/trends", { params })).data.months,
  });

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["expenses"] });
    qc.invalidateQueries({ queryKey: ["expense-stats"] });
  };

  const del = useMutation({
    mutationFn: async (id) => (await api.delete(`/expenses/${id}`)).data,
    onSuccess: () => { toast.success("Expense deleted"); invalidate(); },
  });
  const updateCat = useMutation({
    mutationFn: async ({ id, category }) => (await api.put(`/expenses/${id}`, { category })).data,
    onSuccess: () => { toast.success("Category updated"); invalidate(); },
  });
  const resolveDup = useMutation({
    mutationFn: async ({ ids, action }) => (await api.post("/expenses/duplicates/resolve", { ids, action })).data,
    onSuccess: (_, v) => { toast.success(v.action === "recurring" ? "Marked as recurring expense" : "Dismissed — not a duplicate"); invalidate(); },
    onError: (e) => toast.error(formatApiErrorDetail(e.response?.data?.detail)),
  });

  const cards = stats?.cards || {};
  const pc = stats?.partner_contributions || { partners: [] };
  const kpi = [
    { l: "Total Expenses", v: cards.total, testid: "card-total" },
    { l: "This Month", v: cards.this_month, testid: "card-month" },
    { l: "Company Account", v: cards.company, testid: "card-company" },
    { l: "Partner Expenses", v: cards.partner, testid: "card-partner" },
    { l: "Marketing Spend", v: cards.marketing, testid: "card-marketing" },
    { l: "Inventory Spend", v: cards.inventory, testid: "card-inventory" },
    { l: "Shipping Spend", v: cards.shipping, testid: "card-shipping" },
  ];

  const maxCat = Math.max(1, ...(stats?.category_breakdown || []).map((c) => c.amount));
  const pieData = (stats?.category_breakdown || []).slice(0, 8);

  return (
    <div className="space-y-8" data-testid="expenses-panel">
      {/* header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-2xl font-semibold tracking-tight">Expenses</h2>
        <div className="flex flex-wrap gap-2">
          <Dialog open={addOpen} onOpenChange={setAddOpen}>
            <DialogTrigger asChild>
              <Button data-testid="add-expense-button" className="bg-amber-400 text-black hover:bg-amber-300">
                <Plus className="h-4 w-4 mr-1.5" /> Add Expense
              </Button>
            </DialogTrigger>
            <AddExpenseDialog partners={partners} onDone={() => { setAddOpen(false); invalidate(); }} />
          </Dialog>

          <Dialog open={importOpen} onOpenChange={setImportOpen}>
            <DialogTrigger asChild>
              <Button variant="outline" data-testid="import-button" className="border-white/10">
                <Upload className="h-4 w-4 mr-1.5" /> Import Excel/CSV
              </Button>
            </DialogTrigger>
            <ImportDialog onDone={() => { setImportOpen(false); invalidate(); }} />
          </Dialog>

          <Dialog open={analysisOpen} onOpenChange={setAnalysisOpen}>
            <DialogTrigger asChild>
              <Button variant="outline" data-testid="ai-analysis-button"
                className="border-emerald-500/30 text-emerald-300 hover:bg-emerald-500/10">
                <Sparkles className="h-4 w-4 mr-1.5" /> AI Analysis
              </Button>
            </DialogTrigger>
            <AnalysisDialog params={params} open={analysisOpen} />
          </Dialog>
        </div>
      </div>

      {/* cards */}
      <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-7 gap-3">
        {kpi.map((k) => (
          <Card key={k.l} data-testid={k.testid} className="p-4 bg-[#141821] border-white/5">
            <p className="text-[11px] uppercase tracking-wide text-slate-500">{k.l}</p>
            <p className="mt-1.5 text-lg font-semibold tabular-nums">{inr(k.v)}</p>
          </Card>
        ))}
      </div>

      {/* partner contribution + category chart */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Card className="p-5 bg-[#141821] border-white/5" data-testid="partner-contributions">
          <p className="text-sm font-medium mb-4">Partner Contributions</p>
          {pc.partners.length === 0 ? (
            <p className="text-sm text-slate-500">No partner-paid expenses in this range.</p>
          ) : (
            <div className="space-y-2">
              {pc.partners.map((p) => (
                <div key={p.name} className="flex items-center justify-between" data-testid={`partner-${p.name}`}>
                  <span className="text-slate-300">{p.name}</span>
                  <span className="tabular-nums font-medium">{inr(p.amount)}</span>
                </div>
              ))}
              <div className="pt-2 mt-2 border-t border-white/5 flex items-center justify-between">
                <span className="text-slate-400">Difference</span>
                <span className="tabular-nums font-semibold text-amber-300">{inr(pc.difference)}</span>
              </div>
              {pc.message && (
                <p className="text-xs text-slate-400 pt-1" data-testid="partner-message">{pc.message}</p>
              )}
            </div>
          )}
        </Card>

        <Card className="p-5 bg-[#141821] border-white/5">
          <p className="text-sm font-medium mb-3">Category Breakdown</p>
          <div className="flex gap-4">
            <div className="w-32 h-32 shrink-0">
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie data={pieData} dataKey="amount" nameKey="category" innerRadius={30} outerRadius={60}>
                    {pieData.map((_, i) => <Cell key={i} fill={PIE[i % PIE.length]} />)}
                  </Pie>
                  <Tooltip formatter={(v) => inr(v)} contentStyle={{ background: "#0f1219", border: "1px solid #ffffff20" }} />
                </PieChart>
              </ResponsiveContainer>
            </div>
            <div className="flex-1 space-y-1.5 min-w-0">
              {(stats?.category_breakdown || []).slice(0, 6).map((c, i) => (
                <div key={c.category}>
                  <div className="flex justify-between text-xs">
                    <span className="text-slate-300 truncate">{c.category}</span>
                    <span className="tabular-nums text-slate-400">{inr(c.amount)}</span>
                  </div>
                  <div className="h-1.5 rounded-full bg-white/5 mt-0.5">
                    <div className="h-full rounded-full" style={{ width: `${(c.amount / maxCat) * 100}%`, background: PIE[i % PIE.length] }} />
                  </div>
                </div>
              ))}
            </div>
          </div>
        </Card>
      </div>

      {/* monthly trends */}
      <MonthlyTrends data={trends} />

      {/* recurring + duplicates */}
      {(stats?.recurring?.length > 0 || stats?.duplicates?.length > 0) && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <Card className="p-5 bg-[#141821] border-white/5" data-testid="recurring-section">
            <p className="text-sm font-medium mb-3 flex items-center gap-1.5"><Repeat className="h-4 w-4 text-blue-400" /> Recurring Expenses</p>
            {stats?.recurring?.length ? stats.recurring.map((r, i) => (
              <div key={i} className="flex justify-between text-sm py-1">
                <span className="text-slate-300">{r.description} <span className="text-slate-500">×{r.count}</span></span>
                <span className="tabular-nums text-slate-400">≈ {inr(r.avg_amount)}/time</span>
              </div>
            )) : <p className="text-sm text-slate-500">None detected.</p>}
          </Card>
          <Card className="p-5 bg-[#141821] border-white/5" data-testid="duplicates-section">
            <p className="text-sm font-medium flex items-center gap-1.5"><AlertTriangle className="h-4 w-4 text-amber-400" /> Potential Duplicates</p>
            <p className="text-xs text-slate-500 mb-3">Same description &amp; amount within a week — possible double entries. Nothing is deleted automatically.</p>
            {stats?.duplicates?.length ? stats.duplicates.map((d, i) => (
              <div key={i} className="flex items-center justify-between text-sm py-1.5 gap-2 border-b border-white/5 last:border-0">
                <span className="text-slate-300 truncate">{d.description} — {inr(d.amount)} <span className="text-slate-500">×{d.count}</span></span>
                <div className="flex gap-1 shrink-0">
                  <Button size="sm" variant="ghost" className="h-7 px-2 text-xs text-slate-400 hover:text-emerald-300"
                    data-testid={`dup-notdup-${i}`} disabled={resolveDup.isPending}
                    onClick={() => resolveDup.mutate({ ids: d.ids, action: "dismiss" })}>Not duplicate</Button>
                  <Button size="sm" variant="ghost" className="h-7 px-2 text-xs text-slate-400 hover:text-blue-300"
                    data-testid={`dup-recurring-${i}`} disabled={resolveDup.isPending}
                    onClick={() => resolveDup.mutate({ ids: d.ids, action: "recurring" })}>Recurring</Button>
                </div>
              </div>
            )) : <p className="text-sm text-slate-500">None detected.</p>}
          </Card>
        </div>
      )}

      {/* filters */}
      <div className="flex flex-wrap items-center gap-2">
        <Select value={dateKind} onValueChange={setDateKind}>
          <SelectTrigger className="w-40 bg-[#141821] border-white/10" data-testid="filter-date"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All Time</SelectItem>
            <SelectItem value="this_month">This Month</SelectItem>
            <SelectItem value="last_month">Last Month</SelectItem>
            <SelectItem value="this_year">This Year</SelectItem>
            <SelectItem value="custom">Custom Range</SelectItem>
          </SelectContent>
        </Select>
        {dateKind === "custom" && (
          <>
            <Input type="date" value={customStart} onChange={(e) => setCustomStart(e.target.value)} className="w-40 bg-[#141821] border-white/10" data-testid="filter-custom-start" />
            <Input type="date" value={customEnd} onChange={(e) => setCustomEnd(e.target.value)} className="w-40 bg-[#141821] border-white/10" data-testid="filter-custom-end" />
          </>
        )}
        <Select value={source} onValueChange={(v) => { setSource(v); if (v !== "partner_personal") setPartner("all"); }}>
          <SelectTrigger className="w-44 bg-[#141821] border-white/10" data-testid="filter-source"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All Sources</SelectItem>
            <SelectItem value="company_account">Company Account</SelectItem>
            <SelectItem value="partner_personal">Partner / Personal</SelectItem>
          </SelectContent>
        </Select>
        {source === "partner_personal" && (
          <Select value={partner} onValueChange={setPartner}>
            <SelectTrigger className="w-36 bg-[#141821] border-white/10" data-testid="filter-partner"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All Partners</SelectItem>
              {partners.map((p) => <SelectItem key={p.id} value={p.name}>{p.name}</SelectItem>)}
            </SelectContent>
          </Select>
        )}
        <div className="relative">
          <Search className="h-4 w-4 absolute left-2.5 top-2.5 text-slate-500" />
          <Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search…" className="pl-8 w-52 bg-[#141821] border-white/10" data-testid="filter-search" />
        </div>
      </div>

      {/* table */}
      <Card className="bg-[#141821] border-white/5 overflow-hidden">
        <div className="overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow className="border-white/5 hover:bg-transparent">
                {["Date", "Description", "Category", "Paid From", "Paid By", "Amount", "Notes", ""].map((h) => (
                  <TableHead key={h} className="text-slate-400 whitespace-nowrap">{h}</TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {isLoading ? (
                <TableRow><TableCell colSpan={8} className="h-32 text-center text-slate-500"><Loader2 className="h-5 w-5 animate-spin inline" /></TableCell></TableRow>
              ) : expenses.length === 0 ? (
                <TableRow><TableCell colSpan={8} className="h-32 text-center text-slate-500">No expenses. Add one or import your Excel/CSV.</TableCell></TableRow>
              ) : expenses.map((e) => (
                <TableRow key={e.id} className="border-white/5" data-testid={`expense-row-${e.id}`}>
                  <TableCell className="whitespace-nowrap text-slate-300">{e.date || "—"}</TableCell>
                  <TableCell className="text-slate-200 max-w-[220px] truncate">{e.description}</TableCell>
                  <TableCell>
                    <Select value={e.category} onValueChange={(v) => updateCat.mutate({ id: e.id, category: v })}>
                      <SelectTrigger className="h-7 w-48 bg-transparent border-white/10 text-xs" data-testid={`category-select-${e.id}`}><SelectValue /></SelectTrigger>
                      <SelectContent>{categories.map((c) => <SelectItem key={c} value={c} className="text-xs">{c}</SelectItem>)}</SelectContent>
                    </Select>
                  </TableCell>
                  <TableCell>
                    <Badge variant="outline" className={e.source_type === "company_account" ? "bg-blue-500/15 text-blue-300 border-blue-500/20" : "bg-purple-500/15 text-purple-300 border-purple-500/20"}>
                      {e.source_type === "company_account" ? "Company" : "Partner"}
                    </Badge>
                  </TableCell>
                  <TableCell className="text-slate-300">{e.paid_by || "—"}</TableCell>
                  <TableCell className="tabular-nums text-slate-100">{inr(e.amount)}</TableCell>
                  <TableCell className="text-slate-500 max-w-[160px] truncate">{e.notes || "—"}</TableCell>
                  <TableCell>
                    <Button variant="ghost" size="icon" className="h-7 w-7 text-slate-500 hover:text-red-400" data-testid={`delete-${e.id}`} onClick={() => del.mutate(e.id)}>
                      <Trash2 className="h-4 w-4" />
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      </Card>

      {/* AI chat */}
      <ChatBox params={params} />
    </div>
  );
}

function MonthlyTrends({ data }) {
  if (!data || data.length === 0) return null;
  return (
    <Card className="p-5 bg-[#141821] border-white/5" data-testid="monthly-trends">
      <p className="text-sm font-medium mb-4 text-slate-200">Monthly Spend Trend</p>
      <div className="h-64">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 5, right: 10, left: 0, bottom: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="#ffffff10" />
            <XAxis dataKey="month" stroke="#64748b" fontSize={12} />
            <YAxis stroke="#64748b" fontSize={12} tickFormatter={(v) => `₹${Math.round(v / 1000)}k`} />
            <Tooltip formatter={(v) => inr(v)} contentStyle={{ background: "#0f1219", border: "1px solid #ffffff20", borderRadius: 8 }} />
            <Legend wrapperStyle={{ fontSize: 12 }} />
            <Line type="monotone" dataKey="total" name="Total" stroke="#fbbf24" strokeWidth={2} dot={false} />
            <Line type="monotone" dataKey="marketing" name="Marketing" stroke="#34d399" strokeWidth={2} dot={false} />
            <Line type="monotone" dataKey="shipping" name="Shipping" stroke="#60a5fa" strokeWidth={2} dot={false} />
            <Line type="monotone" dataKey="inventory" name="Inventory" stroke="#f472b6" strokeWidth={2} dot={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </Card>
  );
}

function AddExpenseDialog({ partners, onDone }) {
  const [date, setDate] = useState("");
  const [description, setDescription] = useState("");
  const [amount, setAmount] = useState("");
  const [sourceType, setSourceType] = useState("company_account");
  const [paidBy, setPaidBy] = useState(partners[0]?.name || "Hamza");
  const [notes, setNotes] = useState("");
  const save = useMutation({
    mutationFn: async () => (await api.post("/expenses", {
      date: date || null, description, amount: parseFloat(amount) || 0,
      source_type: sourceType, paid_by: sourceType === "partner_personal" ? paidBy : null,
      notes: notes || null,
    })).data,
    onSuccess: (d) => { toast.success(`Added · AI category: ${d.category}`); onDone(); },
    onError: (e) => toast.error(formatApiErrorDetail(e.response?.data?.detail)),
  });
  return (
    <DialogContent className="bg-[#141821] border-white/10 text-slate-100">
      <DialogHeader><DialogTitle>Add Expense</DialogTitle></DialogHeader>
      <div className="space-y-4">
        <div className="grid grid-cols-2 gap-3">
          <div><Label className="text-slate-300">Date</Label><Input type="date" value={date} onChange={(e) => setDate(e.target.value)} className="mt-1 bg-[#0f1219] border-white/10" data-testid="add-date" /></div>
          <div><Label className="text-slate-300">Amount (₹)</Label><Input type="number" value={amount} onChange={(e) => setAmount(e.target.value)} className="mt-1 bg-[#0f1219] border-white/10" data-testid="add-amount" /></div>
        </div>
        <div><Label className="text-slate-300">Description</Label><Input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="e.g. Shiprocket recharge" className="mt-1 bg-[#0f1219] border-white/10" data-testid="add-description" /></div>
        <div>
          <Label className="text-slate-300">Expense Source</Label>
          <RadioGroup value={sourceType} onValueChange={setSourceType} className="mt-2 flex gap-4">
            <label className="flex items-center gap-2 cursor-pointer"><RadioGroupItem value="company_account" data-testid="src-company" /> Company Account</label>
            <label className="flex items-center gap-2 cursor-pointer"><RadioGroupItem value="partner_personal" data-testid="src-partner" /> Partner / Personal</label>
          </RadioGroup>
        </div>
        {sourceType === "partner_personal" && (
          <div>
            <Label className="text-slate-300">Paid By</Label>
            <Select value={paidBy} onValueChange={setPaidBy}>
              <SelectTrigger className="mt-1 bg-[#0f1219] border-white/10" data-testid="add-paidby"><SelectValue /></SelectTrigger>
              <SelectContent>{partners.map((p) => <SelectItem key={p.id} value={p.name}>{p.name}</SelectItem>)}</SelectContent>
            </Select>
          </div>
        )}
        <div><Label className="text-slate-300">Notes</Label><Input value={notes} onChange={(e) => setNotes(e.target.value)} className="mt-1 bg-[#0f1219] border-white/10" data-testid="add-notes" /></div>
        <p className="text-xs text-slate-500">AI will automatically assign a category from the description. You can change it afterwards.</p>
      </div>
      <DialogFooter>
        <Button disabled={!description || save.isPending} onClick={() => save.mutate()} className="bg-amber-400 text-black hover:bg-amber-300" data-testid="add-save">
          {save.isPending && <Loader2 className="h-4 w-4 mr-2 animate-spin" />} Save
        </Button>
      </DialogFooter>
    </DialogContent>
  );
}

function ImportDialog({ onDone }) {
  const [file, setFile] = useState(null);
  const [replace, setReplace] = useState(false);
  const imp = useMutation({
    mutationFn: async () => {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("mode", replace ? "replace" : "append");
      return (await api.post("/expenses/import", fd, { headers: { "Content-Type": "multipart/form-data" } })).data;
    },
    onSuccess: (d) => {
      toast.success(`Imported ${d.inserted} expenses (${d.file_type})${d.replaced ? `, replaced ${d.replaced}` : ""} — AI categorised`);
      onDone();
    },
    onError: (e) => toast.error(formatApiErrorDetail(e.response?.data?.detail)),
  });
  return (
    <DialogContent className="bg-[#141821] border-white/10 text-slate-100">
      <DialogHeader><DialogTitle>Import Excel / CSV</DialogTitle></DialogHeader>
      <div className="space-y-4">
        <p className="text-sm text-slate-400">Upload a company-account sheet or a two-partner (Hamza/Abdullah) sheet. Categories are normalised by AI on import.</p>
        <Input type="file" accept=".xlsx,.xls,.csv" onChange={(e) => setFile(e.target.files[0])} className="bg-[#0f1219] border-white/10" data-testid="import-file" />
        <label className="flex items-start gap-2.5 cursor-pointer">
          <Checkbox checked={replace} onCheckedChange={(v) => setReplace(!!v)} data-testid="import-replace" className="mt-0.5" />
          <span className="text-sm text-slate-300">
            Replace existing imported rows
            <span className="block text-xs text-slate-500">Removes previously imported rows of this sheet type (company or partner) before importing, so re-uploading updates instead of duplicating. Manually added expenses are kept.</span>
          </span>
        </label>
      </div>
      <DialogFooter>
        <Button disabled={!file || imp.isPending} onClick={() => imp.mutate()} className="bg-amber-400 text-black hover:bg-amber-300" data-testid="import-submit">
          {imp.isPending && <Loader2 className="h-4 w-4 mr-2 animate-spin" />} {replace ? "Replace & Import" : "Import & Categorise"}
        </Button>
      </DialogFooter>
    </DialogContent>
  );
}

function AnalysisDialog({ params, open }) {
  const { data, isFetching, error } = useQuery({
    queryKey: ["expense-analysis", params],
    enabled: open,
    staleTime: 0,
    queryFn: async () => (await api.post("/expenses/analyze", params)).data,
  });
  return (
    <DialogContent className="bg-[#141821] border-white/10 text-slate-100 max-w-2xl">
      <DialogHeader><DialogTitle className="flex items-center gap-2"><Sparkles className="h-5 w-5 text-emerald-400" /> AI Expense Analysis</DialogTitle></DialogHeader>
      <div className="max-h-[60vh] overflow-y-auto" data-testid="analysis-content">
        {isFetching ? (
          <div className="grid place-items-center h-40 text-slate-400"><Loader2 className="h-6 w-6 animate-spin" /> <span className="ml-2">Analysing your expenses…</span></div>
        ) : error ? (
          <p className="text-red-400 text-sm">{formatApiErrorDetail(error.response?.data?.detail) || "Analysis failed."}</p>
        ) : (
          <pre className="whitespace-pre-wrap text-sm text-slate-200 font-sans leading-relaxed">{data?.report}</pre>
        )}
      </div>
    </DialogContent>
  );
}

function ChatBox({ params }) {
  const [q, setQ] = useState("");
  const [messages, setMessages] = useState([]);
  const ask = useMutation({
    mutationFn: async (question) => (await api.post("/expenses/chat", { ...params, question })).data,
    onSuccess: (d, question) => setMessages((m) => [...m, { q: question, a: d.answer }]),
    onError: (e) => toast.error(formatApiErrorDetail(e.response?.data?.detail)),
  });
  const submit = () => { if (!q.trim()) return; const question = q; setQ(""); ask.mutate(question); };
  return (
    <Card className="p-5 bg-[#141821] border-white/5" data-testid="ai-chat">
      <p className="text-sm font-medium mb-3 flex items-center gap-1.5"><Sparkles className="h-4 w-4 text-emerald-400" /> Ask AI about your expenses</p>
      <div className="space-y-3 mb-3 max-h-72 overflow-y-auto">
        {messages.map((m, i) => (
          <div key={i} className="space-y-1">
            <p className="text-sm text-amber-300">You: {m.q}</p>
            <p className="text-sm text-slate-300 whitespace-pre-wrap">{m.a}</p>
          </div>
        ))}
      </div>
      <div className="flex gap-2">
        <Input value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && submit()}
          placeholder="Where are we spending the most money?" className="bg-[#0f1219] border-white/10" data-testid="chat-input" />
        <Button disabled={ask.isPending} onClick={submit} className="bg-emerald-500 text-black hover:bg-emerald-400" data-testid="chat-send">
          {ask.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
        </Button>
      </div>
    </Card>
  );
}
