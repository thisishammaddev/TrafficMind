import { useEffect, useRef, useState } from "react";

const API = (import.meta as any).env?.VITE_API_URL || "http://localhost:8000";

type Msg = { from: "user" | "bot"; text: string };

const CHIPS = [
  "Which road is the busiest?",
  "How many cars have passed?",
  "What is the average wait?",
  "Is an ambulance out?",
  "Which roads have the green light?",
];

export default function ChatPanel({
  simId,
  tick,
  provider,
}: {
  simId: string | null;
  tick: number;
  provider: string;
}) {
  const [open, setOpen] = useState(false);
  const [msgs, setMsgs] = useState<Msg[]>([
    { from: "bot", text: "Hi! I am the TrafficMind helper. Ask me about the live traffic, or about how this project works." },
  ]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
  }, [msgs, busy, open]);

  async function send(text: string) {
    const q = text.trim();
    if (!q || busy) return;
    setMsgs((m) => [...m, { from: "user", text: q }]);
    setInput("");
    setBusy(true);
    try {
      const r = await fetch(`${API}/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: q, simulation_id: simId }),
      });
      const d = await r.json();
      setMsgs((m) => [...m, { from: "bot", text: d.reply || "Sorry, I could not answer that." }]);
    } catch {
      setMsgs((m) => [
        ...m,
        { from: "bot", text: "I cannot reach the backend right now. It may be waking up — please try again in a few seconds." },
      ]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <button
        onClick={() => setOpen((o) => !o)}
        className="fixed bottom-5 right-5 z-50 bg-indigo-600 hover:bg-indigo-500 text-white font-semibold px-5 py-3 rounded-full shadow-lg active:scale-95 transition"
      >
        Ask TrafficMind
      </button>
      {open && (
        <div className="chat-in fixed bottom-20 right-5 z-50 w-[min(92vw,380px)] h-[min(70vh,540px)] bg-white rounded-2xl shadow-2xl border border-slate-200 flex flex-col overflow-hidden">
          <div className="bg-slate-900 text-white px-4 py-3 flex items-start justify-between">
            <div>
              <div className="font-bold">TrafficMind Assistant</div>
              <div className="text-xs text-emerald-300">Online • {provider}</div>
              <div className="mt-1 inline-block text-[11px] bg-indigo-600/70 rounded-full px-2 py-0.5">
                Live context: {simId ? `Tick ${tick}` : "no simulation yet"} — answers use the current simulation
              </div>
            </div>
            <button onClick={() => setOpen(false)} className="text-slate-300 hover:text-white text-xl leading-none px-1" aria-label="Close chat">
              ×
            </button>
          </div>
          <div ref={scrollRef} className="flex-1 overflow-y-auto px-3 py-3 space-y-2 bg-slate-50">
            {msgs.map((m, i) => (
              <div key={i} className={`flex ${m.from === "user" ? "justify-end" : "justify-start"}`}>
                <div
                  className={`max-w-[85%] rounded-2xl px-3 py-2 text-sm leading-relaxed ${
                    m.from === "user" ? "bg-indigo-600 text-white" : "bg-white border border-slate-200 text-slate-800"
                  }`}
                >
                  {m.text}
                </div>
              </div>
            ))}
            {busy && (
              <div className="flex justify-start">
                <div className="bg-white border border-slate-200 rounded-2xl px-3 py-2 typing-dots flex gap-1">
                  <span /> <span /> <span />
                </div>
              </div>
            )}
          </div>
          <div className="px-3 pt-2 flex flex-wrap gap-1.5 bg-white border-t border-slate-100">
            {CHIPS.map((c) => (
              <button
                key={c}
                onClick={() => send(c)}
                className="text-[11px] bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-full px-2.5 py-1 active:scale-95 transition"
              >
                {c}
              </button>
            ))}
          </div>
          <div className="p-3 bg-white flex gap-2">
            <input
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && send(input)}
              placeholder="Ask about the project or the live traffic…"
              className="flex-1 border border-slate-300 rounded-full px-3 py-2 text-sm outline-none focus:border-indigo-500"
            />
            <button
              onClick={() => send(input)}
              disabled={busy}
              className="bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white rounded-full w-10 h-10 font-bold active:scale-95 transition"
              aria-label="Send"
            >
              →
            </button>
          </div>
          <div className="px-3 pb-2 text-[10px] text-slate-400 bg-white">Free AI brain (Groq / Gemini / OpenRouter) with simple-rule offline fallback</div>
        </div>
      )}
    </>
  );
}
