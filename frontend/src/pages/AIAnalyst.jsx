import { useState, useRef, useEffect } from "react";
import { useMutation } from "@tanstack/react-query";
import api from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { toast } from "sonner";
import { Loader2, Sparkles, Send, ShieldCheck, User } from "lucide-react";

const SUGGESTIONS = [
  "What was my actual net profit last month?",
  "Why did profit change compared with the previous month?",
  "Which product is most profitable this month?",
  "What caused my CPA to change?",
  "How much did RTO cost me this month?",
  "What is my break-even CPA?",
  "Which campaigns generate the best contribution profit?",
  "Why did profit fall yesterday?",
];

export default function AIAnalyst() {
  const [session, setSession] = useState("");
  const [input, setInput] = useState("");
  const [messages, setMessages] = useState([]);
  const endRef = useRef(null);

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth" }); }, [messages]);

  const ask = useMutation({
    mutationFn: async (q) => (await api.post("/ai/analyst/chat", { question: q, session_id: session || undefined })).data,
    onMutate: (q) => { setMessages((m) => [...m, { role: "user", text: q }]); },
    onSuccess: (d) => { setSession(d.session_id); setMessages((m) => [...m, { role: "ai", text: d.answer }]); },
    onError: (e) => { toast.error(e.response?.data?.detail || "AI error"); setMessages((m) => [...m, { role: "ai", text: "⚠️ " + (e.response?.data?.detail || "Something went wrong.") }]); },
  });

  const send = (q) => { const question = (q ?? input).trim(); if (!question || ask.isPending) return; setInput(""); ask.mutate(question); };

  return (
    <div className="space-y-5 max-w-4xl" data-testid="ai-analyst-page">
      <div className="flex items-center gap-3">
        <div className="h-9 w-9 rounded-lg bg-violet-500/15 text-violet-300 grid place-items-center"><Sparkles className="h-5 w-5" /></div>
        <div>
          <h2 className="text-xl font-semibold tracking-tight">AI Business Analyst</h2>
          <p className="text-sm text-slate-500">Answers grounded strictly in your verified financial data — never guesses or fabricates</p>
        </div>
        <Badge variant="outline" className="ml-auto bg-emerald-500/15 text-emerald-300 border-emerald-500/25 gap-1"><ShieldCheck className="h-3.5 w-3.5" />Verified data only</Badge>
      </div>

      <Card className="bg-[#141821] border-white/5 p-0 overflow-hidden flex flex-col" style={{ minHeight: "62vh" }} data-testid="ai-chat">
        <div className="flex-1 overflow-y-auto p-5 space-y-4" style={{ maxHeight: "62vh" }}>
          {messages.length === 0 && (
            <div className="text-center text-slate-500 pt-8" data-testid="ai-empty">
              <Sparkles className="h-8 w-8 mx-auto mb-3 text-violet-400/60" />
              <p className="text-sm">Ask about profit, CPA, RTO cost, product profitability, campaigns and more.</p>
              <p className="text-xs mt-1">Every number is computed from your database. Missing data is flagged, not invented.</p>
            </div>
          )}
          {messages.map((m, i) => (
            <div key={i} className={`flex gap-2.5 ${m.role === "user" ? "justify-end" : ""}`} data-testid={`ai-msg-${m.role}`}>
              {m.role === "ai" && <div className="h-7 w-7 rounded-md bg-violet-500/15 text-violet-300 grid place-items-center shrink-0"><Sparkles className="h-4 w-4" /></div>}
              <div className={`rounded-xl px-4 py-2.5 text-sm whitespace-pre-wrap leading-relaxed ${m.role === "user" ? "bg-amber-400/15 text-amber-100 max-w-[80%]" : "bg-[#0f1219] text-slate-200 border border-white/5 max-w-[85%]"}`}>{m.text}</div>
              {m.role === "user" && <div className="h-7 w-7 rounded-md bg-amber-400/15 text-amber-300 grid place-items-center shrink-0"><User className="h-4 w-4" /></div>}
            </div>
          ))}
          {ask.isPending && (
            <div className="flex gap-2.5" data-testid="ai-thinking">
              <div className="h-7 w-7 rounded-md bg-violet-500/15 text-violet-300 grid place-items-center shrink-0"><Sparkles className="h-4 w-4" /></div>
              <div className="rounded-xl px-4 py-2.5 bg-[#0f1219] border border-white/5 text-slate-400 text-sm flex items-center gap-2"><Loader2 className="h-4 w-4 animate-spin" /> Querying your data…</div>
            </div>
          )}
          <div ref={endRef} />
        </div>

        {messages.length === 0 && (
          <div className="px-5 pb-3 flex flex-wrap gap-2" data-testid="ai-suggestions">
            {SUGGESTIONS.map((q) => (
              <button key={q} onClick={() => send(q)} className="text-xs px-3 py-1.5 rounded-full border border-white/10 text-slate-300 hover:bg-white/5 transition-colors" data-testid="ai-suggestion">{q}</button>
            ))}
          </div>
        )}

        <div className="border-t border-white/5 p-3 flex items-center gap-2">
          <Input value={input} onChange={(e) => setInput(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") send(); }}
            placeholder="Ask about profit, CPA, RTO, products, campaigns…" className="bg-[#0f1219] border-white/10" data-testid="ai-input" />
          <Button onClick={() => send()} disabled={ask.isPending || !input.trim()} className="bg-violet-500 text-white hover:bg-violet-400" data-testid="ai-send">{ask.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}</Button>
        </div>
      </Card>
    </div>
  );
}
