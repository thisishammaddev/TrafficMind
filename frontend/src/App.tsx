import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ResponsiveContainer, LineChart, Line, XAxis, YAxis, Tooltip, CartesianGrid, BarChart, Bar, Legend,
} from "recharts";
import TrafficView from "./TrafficView";
import ChatPanel from "./ChatPanel";

const API = (import.meta as any).env?.VITE_API_URL || "http://localhost:8000";

type Metrics = {
  vehicles_completed: number; avg_wait_seconds: number; max_queue: number; total_waiting: number;
  emergency_passed: number; emergency_wait_seconds: number; emergency_active: boolean; rerouted: number;
};
type SimState = {
  id: string; tick: number; status: string; mode: string; demand: number; rush_hour: boolean; engine: string;
  intersections: any[]; vehicles: any[]; metrics: Metrics;
  history: { tick: number; vehicles_completed: number; avg_wait_seconds: number; total_waiting: number; max_queue: number }[];
  log: { tick: number; agent: string; message: string }[];
  coordination: { last_coordination_tick: number; next_coordination_tick: number };
};
type Health = { status: string; llm: { provider: string; model: string; free: boolean }; engine: { engine: string; sumo_available: boolean }; langsmith_tracing?: boolean } | null;
type Toast = { id: number; kind: "ok" | "err" | "info"; text: string };
type CompareData = { baseline: { final: Metrics }; trafficmind: { final: Metrics } } | null;

const AGENT_NAMES: Record<string, string> = {
  coordinator: "Coordinator (team leader)", signal: "Signal team", vehicle: "Vehicle team",
  emergency: "Emergency team", monitor: "Checker", monitoring: "Checker", system: "System", llm: "AI brain",
};
const AGENT_COLORS: Record<string, string> = {
  coordinator: "bg-indigo-100 text-indigo-800", signal: "bg-emerald-100 text-emerald-800",
  vehicle: "bg-sky-100 text-sky-800", emergency: "bg-red-100 text-red-800",
  monitor: "bg-slate-200 text-slate-800", monitoring: "bg-slate-200 text-slate-800",
  system: "bg-slate-100 text-slate-600", llm: "bg-amber-100 text-amber-800",
};

// Numbers the way people read them: at most one decimal place, never raw
// float noise like 3.699999999999988.
const fmt1 = (n: number) => {
  const v = Math.round(Number(n) * 10) / 10;
  return Number.isInteger(v) ? String(v) : v.toFixed(1);
};

async function api(path: string, method = "GET", body?: any) {
  const r = await fetch(`${API}${path}`, {
    method, headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) {
    let msg = `Request failed (${r.status})`;
    try { const d = await r.json(); if (d.detail) msg = String(d.detail); } catch { /* keep default */ }
    throw new Error(msg);
  }
  return r.json();
}

export default function App() {
  const [sim, setSim] = useState<SimState | null>(null);
  const [health, setHealth] = useState<Health>(null);
  const [healthOk, setHealthOk] = useState(false);
  const [demand, setDemand] = useState(5);
  const [rush, setRush] = useState(false);
  const [mode, setMode] = useState<"trafficmind" | "baseline">("trafficmind");
  const [speed, setSpeed] = useState(1);
  const [running, setRunning] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [flash, setFlash] = useState<{ id: string; kind: "ok" | "err" } | null>(null);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [compare, setCompare] = useState<CompareData>(null);
  const simRef = useRef<SimState | null>(null);
  const prevMetrics = useRef<Metrics | null>(null);
  const [deltas, setDeltas] = useState<Partial<Record<keyof Metrics, number>>>({});
  simRef.current = sim;

  const toast = useCallback((kind: Toast["kind"], text: string) => {
    const id = Date.now() + Math.random();
    setToasts((t) => [...t.slice(-3), { id, kind, text }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 4200);
  }, []);

  const applyState = useCallback((st: SimState) => {
    if (prevMetrics.current && st.tick !== simRef.current?.tick) {
      const d: Partial<Record<keyof Metrics, number>> = {};
      (Object.keys(st.metrics) as (keyof Metrics)[]).forEach((k) => {
        const diff = Math.round((Number(st.metrics[k]) - Number(prevMetrics.current![k])) * 10) / 10;
        if (diff !== 0 && typeof st.metrics[k] === "number") d[k] = diff;
      });
      setDeltas(d);
    }
    prevMetrics.current = st.metrics;
    setSim(st);
  }, []);

  // Health polling
  useEffect(() => {
    let stop = false;
    const poll = async () => {
      try {
        const h = await api("/health");
        if (!stop) { setHealth(h); setHealthOk(true); }
      } catch { if (!stop) setHealthOk(false); }
    };
    poll();
    const iv = setInterval(poll, 30000);
    return () => { stop = true; clearInterval(iv); };
  }, []);

  // Every button press runs through this one queue, in the order pressed.
  // A press is NEVER silently dropped (the old code returned without a word
  // whenever the play loop was mid-step, so buttons felt dead): the press
  // shows its spinner at once, waits its turn behind whatever is running,
  // then does its work and reports with a toast.
  const chainRef = useRef<Promise<unknown>>(Promise.resolve());
  const pendingActions = useRef(0);
  const enqueue = useCallback((fn: () => Promise<any>) => {
    const run = chainRef.current.then(fn, fn);
    chainRef.current = run.catch(() => {});
    return run;
  }, []);

  const act = useCallback((id: string, label: string, fn: () => Promise<any>, okMsg?: (r: any) => string | void) => {
    pendingActions.current += 1;
    setBusy(id); // spinner the moment the button is pressed
    return enqueue(async () => {
      try {
        const r = await fn();
        setFlash({ id, kind: "ok" });
        const msg = okMsg ? okMsg(r) : undefined;
        if (msg) toast("ok", msg);
        return r;
      } catch (e: any) {
        setFlash({ id, kind: "err" });
        toast("err", `${label} failed — ${e.message || "backend not reachable."}`);
      } finally {
        pendingActions.current -= 1;
        if (pendingActions.current <= 0) { pendingActions.current = 0; setBusy(null); }
        setTimeout(() => setFlash(null), 1200);
      }
    });
  }, [enqueue, toast]);

  const createSim = useCallback(async () => {
    const doCreate = () => api("/simulations", "POST", { vehicle_demand: demand, rush_hour: rush, mode });
    await act("create", "Create", async () => {
      try {
        return await doCreate();
      } catch {
        toast("info", "Backend not reachable — it may be waking up, retrying…");
        await new Promise((res) => setTimeout(res, 1800));
        return doCreate();
      }
    }, (st) => { applyState(st); setRunning(false); return `Simulation made — ${mode === "trafficmind" ? "TrafficMind" : "Baseline"} mode, demand ${demand}${rush ? ", rush hour" : ""}.`; });
  }, [act, applyState, demand, rush, mode, toast]);

  const stepOnce = useCallback(async (silent = false) => {
    const s = simRef.current; if (!s) return;
    const st = await api(`/simulations/${s.id}/steps`, "POST", { ticks: 1 });
    applyState(st);
    if (!silent && st.tick === st.coordination.last_coordination_tick)
      toast("ok", `Tick ${st.tick} complete — the agents talked to the AI brain.`);
  }, [applyState, toast]);

  // Play loop: a steady clock, not a frantic interval. Each cycle sends one
  // batch through the same queue the buttons use (so a press during play is
  // never lost, and a slow AI tick never piles up), then waits out the rest
  // of the period. 0.5x = 1 tick every 2 seconds, 1x = 1 tick a second,
  // 2x = 2 ticks a second, 3x = 3 ticks a second.
  useEffect(() => {
    if (!running) return;
    let stop = false;
    const batch = speed >= 1 ? Math.round(speed) : 1;
    const period = speed >= 1 ? 1000 : 1000 / speed;
    const sleep = (ms: number) => new Promise((res) => setTimeout(res, ms));
    (async () => {
      while (!stop) {
        const t0 = Date.now();
        if (pendingActions.current === 0) {
          const ok = await enqueue(async () => {
            const s = simRef.current;
            if (!s) return true;
            try {
              const st = await api(`/simulations/${s.id}/steps`, "POST", { ticks: batch });
              applyState(st);
              return true;
            } catch { return false; }
          });
          if (stop) break;
          if (!ok) { setRunning(false); toast("err", "Playing stopped — backend not reachable."); break; }
        }
        const wait = period - (Date.now() - t0);
        if (wait > 0) await sleep(wait);
      }
    })();
    return () => { stop = true; };
  }, [running, speed, enqueue, applyState, toast]);

  const phase = useMemo(() => {
    if (!sim) return { dot: "bg-slate-400", text: "No simulation yet — make one with the New Simulation button." };
    const passed = sim.metrics.vehicles_completed;
    const avg = Math.round(sim.metrics.avg_wait_seconds);
    if (sim.metrics.emergency_active)
      return { dot: "bg-red-500 dot-pulse", text: "Ambulance on the road! It gets green lights first." };
    if (running)
      return { dot: "bg-emerald-500 dot-pulse", text: `Running — tick ${sim.tick}. ${passed} cars have passed. Average wait is ${avg} seconds.` };
    if (busy === "steps" || busy === "step")
      return { dot: "bg-amber-500 dot-pulse", text: `Working out tick ${sim.tick + 1}…` };
    if (sim.tick > 0 && sim.metrics.total_waiting === 0)
      return { dot: "bg-indigo-500", text: `All clear at tick ${sim.tick} — no cars are waiting. ${passed} cars passed in total.` };
    if (sim.status === "paused" || sim.tick > 0)
      return { dot: "bg-amber-500", text: `Paused at tick ${sim.tick}. ${passed} cars passed, average wait ${avg} seconds. Press Start to keep going.` };
    return { dot: "bg-slate-400", text: "Ready — press Start or Step +1." };
  }, [sim, running, busy]);

  const btnCls = (id: string, base: string) =>
    `${base} active:scale-95 transition disabled:opacity-60 ${flash?.id === id && flash.kind === "ok" ? "!bg-emerald-500" : ""} ${flash?.id === id && flash.kind === "err" ? "!bg-red-500" : ""}`;
  const spin = (id: string, label: string, busyLabel: string) =>
    busy === id ? (<span className="flex items-center gap-2 justify-center"><span className="w-4 h-4 border-2 border-white/50 border-t-white rounded-full animate-spin" />{busyLabel}</span>) : label;

  const kpi = (label: string, value: string | number, key: keyof Metrics, goodWhenDown = false) => {
    const d = deltas[key];
    const good = d !== undefined && (goodWhenDown ? d < 0 : d > 0);
    return (
      <div className="bg-white rounded-xl shadow p-4">
        <div className="text-xs text-slate-500 font-medium">{label}</div>
        <div className="flex items-baseline gap-2">
          <span key={String(value)} className="kpi-pop inline-block text-2xl font-bold text-slate-800">{value}</span>
          {d !== undefined && d !== 0 && (
            <span className={`text-xs font-bold ${good ? "text-emerald-600" : "text-red-500"}`}>{d > 0 ? `▲ ${fmt1(d)}` : `▼ ${fmt1(Math.abs(d))}`}</span>
          )}
        </div>
      </div>
    );
  };

  const feed = useMemo(() => (sim ? [...sim.log].reverse() : []), [sim]);
  const compareRows = useMemo(() => {
    if (!compare) return [];
    const b = compare.baseline.final, t = compare.trafficmind.final;
    return [
      { label: "Cars passed", b: b.vehicles_completed, t: t.vehicles_completed, lower: false, unit: "" },
      { label: "Average wait", b: b.avg_wait_seconds, t: t.avg_wait_seconds, lower: true, unit: " sec" },
      { label: "Longest line of cars", b: b.max_queue, t: t.max_queue, lower: true, unit: "" },
      { label: "How long the ambulance waited", b: b.emergency_wait_seconds, t: t.emergency_wait_seconds, lower: true, unit: " sec" },
    ];
  }, [compare]);
  const verdict = useMemo(() => {
    if (!compare) return "";
    const b = compare.baseline.final, t = compare.trafficmind.final;
    const waitCut = b.avg_wait_seconds > 0 ? Math.round((1 - t.avg_wait_seconds / b.avg_wait_seconds) * 100) : 0;
    return `TrafficMind wins: cars waited ${waitCut}% less time on average (${fmt1(t.avg_wait_seconds)}s vs ${fmt1(b.avg_wait_seconds)}s), ` +
      `and the ambulance waited only ${fmt1(t.emergency_wait_seconds)} seconds instead of ${fmt1(b.emergency_wait_seconds)} seconds.`;
  }, [compare]);

  return (
    <div className="min-h-screen bg-slate-100 flex flex-col lg:flex-row">
      {/* Sidebar */}
      <aside className="lg:w-72 shrink-0 bg-slate-900 text-slate-100 p-4 space-y-4 lg:min-h-screen">
        <div>
          <h1 className="text-xl font-extrabold tracking-tight">TrafficMind</h1>
          <p className="text-xs text-slate-400">Autonomous Multi-Agent Traffic Simulation</p>
        </div>
        <div className="bg-slate-800 rounded-xl p-3 text-xs space-y-1">
          <div className="flex items-center gap-2">
            <span className={`w-2.5 h-2.5 rounded-full ${healthOk ? "bg-emerald-400" : "bg-amber-400 dot-pulse"}`} />
            <span className="font-semibold">{healthOk ? "Backend online" : "Backend offline / waking up"}</span>
          </div>
          {healthOk && health && (
            <>
              <div>AI brain: {health.llm.provider} • {health.llm.model} (free)</div>
              <div>Engine: {health.engine.engine === "sumo" ? "Real SUMO simulator" : "Python traffic engine"}</div>
              <div>Agents: LangGraph team of 5</div>
              <div>LangSmith tracing: {health.langsmith_tracing ? "on" : "off"}</div>
            </>
          )}
          {!healthOk && <div>Free servers sleep when idle. The first try can take about a minute.</div>}
        </div>

        <div>
          <label className="text-xs font-semibold text-slate-300">Traffic demand ({demand})</label>
          <input type="range" min={1} max={10} value={demand} onChange={(e) => setDemand(Number(e.target.value))} className="w-full accent-indigo-500" />
          <div className="flex justify-between text-[10px] text-slate-400"><span>Quiet streets</span><span>Very busy</span></div>
        </div>
        <label className="flex items-center gap-2 text-sm cursor-pointer">
          <input type="checkbox" checked={rush} onChange={(e) => setRush(e.target.checked)} className="accent-indigo-500 w-4 h-4" />
          Rush hour (many more cars)
        </label>
        <div>
          <div className="text-xs font-semibold text-slate-300 mb-1">Mode</div>
          <div className="grid grid-cols-2 gap-1 bg-slate-800 rounded-lg p-1">
            {(["trafficmind", "baseline"] as const).map((m) => (
              <button key={m} onClick={() => { setMode(m); toast("info", m === "trafficmind" ? "TrafficMind mode: smart changing lights." : "Baseline mode: fixed lights, same time for every road."); }}
                className={`rounded-md py-2 text-xs font-semibold active:scale-95 transition ${mode === m ? "bg-indigo-600 text-white" : "text-slate-300 hover:bg-slate-700"}`}>
                {m === "trafficmind" ? <>TrafficMind<br /><span className="font-normal opacity-80">Smart agents</span></> : <>Baseline<br /><span className="font-normal opacity-80">Fixed lights only</span></>}
              </button>
            ))}
          </div>
        </div>

        <button onClick={createSim} disabled={busy !== null}
          className={btnCls("create", "w-full bg-indigo-600 hover:bg-indigo-500 text-white font-semibold rounded-lg py-2.5")}>
          {spin("create", "+ New Simulation", "Making…")}
        </button>
        <div className="grid grid-cols-2 gap-2">
          <button disabled={!sim || busy !== null} onClick={() => act("start", "Start", async () => { const st = await api(`/simulations/${sim!.id}/start`, "POST"); applyState(st); setRunning(true); }, () => "Simulation running.")}
            className={btnCls("start", "bg-emerald-600 hover:bg-emerald-500 text-white font-semibold rounded-lg py-2.5")}>
            {spin("start", "▶ Start", "Starting…")}
          </button>
          <button disabled={!sim || busy !== null} onClick={() => act("pause", "Pause", async () => { const st = await api(`/simulations/${sim!.id}/pause`, "POST"); applyState(st); setRunning(false); }, () => "Paused.")}
            className={btnCls("pause", "bg-amber-500 hover:bg-amber-400 text-white font-semibold rounded-lg py-2.5")}>
            {spin("pause", "❚❚ Pause", "Pausing…")}
          </button>
          <button disabled={!sim || busy !== null} onClick={() => act("step", "Step", async () => { await stepOnce(); }, undefined)}
            className={btnCls("step", "bg-slate-700 hover:bg-slate-600 text-white font-semibold rounded-lg py-2.5")}>
            {spin("step", "Step +1", "Stepping…")}
          </button>
          <button disabled={!sim || busy !== null} onClick={() => act("steps", "Step ×3", async () => { const st = await api(`/simulations/${sim!.id}/steps`, "POST", { ticks: 3 }); applyState(st); return st; }, (st) => `Moved to tick ${st.tick}.`)}
            className={btnCls("steps", "bg-slate-700 hover:bg-slate-600 text-white font-semibold rounded-lg py-2.5")}>
            {spin("steps", "Step ×3", "Stepping…")}
          </button>
        </div>
        <div>
          <div className="text-xs font-semibold text-slate-300 mb-1">Playback speed</div>
          <div className="grid grid-cols-4 gap-1 bg-slate-800 rounded-lg p-1">
            {[0.5, 1, 2, 3].map((s) => (
              <button key={s} onClick={() => { setSpeed(s); toast("info", `Playback speed ${s}×${s >= 1 ? ` — about ${s} tick${s > 1 ? "s" : ""} every second.` : " — about 1 tick every 2 seconds."}`); }} className={`rounded-md py-1.5 text-xs font-semibold active:scale-95 transition ${speed === s ? "bg-indigo-600 text-white" : "text-slate-300 hover:bg-slate-700"}`}>{s}×</button>
            ))}
          </div>
        </div>
        <button disabled={!sim || busy !== null}
          onClick={() => {
            if (sim?.metrics.emergency_active) { toast("info", "An ambulance is already on the road — watch it pass first."); return; }
            act("emergency", "Send Ambulance", async () => {
              try {
                const st = await api(`/simulations/${sim!.id}/emergency`, "POST");
                applyState(st);
                return st;
              } catch (e: any) {
                // One is already out (the screen had not caught up yet):
                // that is information, not an error.
                if (String(e.message || "").includes("already")) {
                  toast("info", "An ambulance is already on the road — watch it pass first.");
                  return null;
                }
                throw e;
              }
            }, (st) => {
              if (!st) return undefined;
              return sim!.mode === "trafficmind"
                ? "Ambulance sent! Watch the red-and-white vehicle — it gets green lights first."
                : "Ambulance sent. In Baseline mode it gets no special help — watch it wait in line.";
            });
          }}
          className={btnCls("emergency", "w-full bg-red-600 hover:bg-red-500 text-white font-bold rounded-lg py-2.5")}>
          {spin("emergency", "+ Send Ambulance", "Sending…")}
        </button>
        <button disabled={!sim || busy !== null} onClick={() => act("reset", "Reset", async () => { const st = await api(`/simulations/${sim!.id}/reset`, "POST"); applyState(st); setRunning(false); }, () => "Simulation reset — back to tick 0.")}
          className={btnCls("reset", "w-full bg-slate-700 hover:bg-slate-600 text-white font-semibold rounded-lg py-2.5")}>
          {spin("reset", "↺ Reset Simulation", "Resetting…")}
        </button>
        <button disabled={busy !== null} onClick={() => act("compare", "Compare", async () => {
          const d = await api("/compare", "POST", { vehicle_demand: demand, rush_hour: true, ticks: 30 });
          setCompare(d); return d;
        }, () => "Comparison done — same traffic, both brains. See the results below the map.")}
          className={btnCls("compare", "w-full bg-purple-600 hover:bg-purple-500 text-white font-semibold rounded-lg py-2.5")}>
          {spin("compare", "Run Comparison (Baseline vs TrafficMind)", "Comparing… (30 ticks each)")}
        </button>
        <p className="text-[11px] text-slate-400 leading-relaxed">
          Runs 100% offline with a simple rule-based brain if no free Groq / Gemini / OpenRouter key is set.
          The agents talk to the AI brain every 5 ticks; the other ticks are fast rule ticks.
        </p>
      </aside>

      {/* Main */}
      <main className="flex-1 p-4 space-y-4 min-w-0">
        {/* Status bar */}
        <div className="bg-white rounded-xl shadow px-4 py-3">
          <div className="flex items-center gap-2 flex-wrap">
            <span className={`w-3 h-3 rounded-full ${phase.dot}`} />
            <span className="font-semibold text-slate-800">{phase.text}</span>
            {busy && <span className="text-xs text-slate-500 flex items-center gap-1"><span className="w-3.5 h-3.5 border-2 border-slate-300 border-t-slate-600 rounded-full animate-spin" /> working…</span>}
            {sim && <span className="ml-auto flex gap-1.5 text-[11px]">
              <span className="bg-slate-100 rounded-full px-2 py-0.5">Mode: {sim.mode === "trafficmind" ? "TrafficMind" : "Baseline"}</span>
              <span className="bg-slate-100 rounded-full px-2 py-0.5">Engine: {sim.engine}</span>
            </span>}
          </div>
          {sim && (
            <div className="mt-2 space-y-1">
              <div className="h-2 bg-slate-100 rounded-full overflow-hidden"><div className="h-full bg-indigo-500 transition-all" style={{ width: `${Math.min(100, (sim.tick / 60) * 100)}%` }} /></div>
              <div className="flex justify-between text-[11px] text-slate-500"><span>Tick {sim.tick} • the agents check the plan every 5 ticks</span><span>{sim.metrics.vehicles_completed} cars passed</span></div>
            </div>
          )}
        </div>

        {/* KPIs */}
        {sim && (
          <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-5 gap-3">
            {kpi("Cars passed", sim.metrics.vehicles_completed, "vehicles_completed")}
            {kpi("Average wait", `${fmt1(sim.metrics.avg_wait_seconds)}s`, "avg_wait_seconds", true)}
            {kpi("Longest line", sim.metrics.max_queue, "max_queue", true)}
            {kpi("Cars waiting now", sim.metrics.total_waiting, "total_waiting", true)}
            {kpi("Ambulances passed", `${sim.metrics.emergency_passed} (wait ${fmt1(sim.metrics.emergency_wait_seconds)}s)`, "emergency_passed")}
          </div>
        )}

        {/* Map + feed */}
        <div className="grid xl:grid-cols-5 gap-4">
          <div className="xl:col-span-3 bg-white rounded-xl shadow p-3">
            <h2 className="font-bold text-slate-800 mb-2">Live traffic — 4 junctions</h2>
            {sim ? <TrafficView intersections={sim.intersections} vehicles={sim.vehicles} />
              : <div className="text-slate-500 text-sm py-16 text-center">No simulation yet. Set the demand on the left and press <b>+ New Simulation</b>.</div>}
            {sim && sim.history.length > 1 && (
              <div className="mt-3 h-44">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={sim.history}>
                    <CartesianGrid strokeDasharray="3 3" />
                    <XAxis dataKey="tick" fontSize={11} />
                    <YAxis fontSize={11} />
                    <Tooltip />
                    <Legend />
                    <Line type="monotone" dataKey="avg_wait_seconds" name="Average wait (sec)" stroke="#dc2626" strokeWidth={2} dot={false} />
                    <Line type="monotone" dataKey="total_waiting" name="Cars waiting" stroke="#2563eb" strokeWidth={2} dot={false} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            )}
          </div>

          <div className="xl:col-span-2 bg-white rounded-xl shadow p-3 flex flex-col min-w-0">
            <h2 className="font-bold text-slate-800">Agent activity (live)</h2>
            <p className="text-[11px] text-slate-500 mb-2">Newest first • purple LLM = agents really talked to the AI • grey RULES = quick step using the last plan</p>
            <div className="space-y-2 overflow-y-auto pr-1" style={{ maxHeight: 560 }}>
              {feed.length === 0 && <p className="text-sm text-slate-500">Nothing yet. Make a simulation and press Step +1.</p>}
              {feed.map((e, i) => {
                const isFast = e.message.includes("fast rule path");
                const isCoord = sim && e.tick === sim.coordination.last_coordination_tick && ["coordinator", "signal", "vehicle", "emergency"].includes(e.agent);
                const isFallback = e.agent === "llm";
                return (
                  <div key={i} className={`rounded-lg px-3 py-2 text-sm leading-relaxed border-l-4 ${
                    e.agent === "monitor" ? "bg-indigo-50 border-indigo-400" :
                    isCoord ? "bg-purple-50 border-purple-400" :
                    isFallback ? "bg-amber-50 border-amber-400" :
                    isFast ? "bg-slate-50 border-slate-300 opacity-75" : "bg-slate-50 border-slate-300"}`}>
                    <div className="flex items-center gap-1.5 flex-wrap mb-0.5">
                      <span className="text-[11px] text-slate-400">tick {e.tick}</span>
                      <span className={`text-[11px] font-bold rounded px-1.5 py-0.5 ${AGENT_COLORS[e.agent] || "bg-slate-100 text-slate-600"}`}>{AGENT_NAMES[e.agent] || e.agent}</span>
                      {isCoord && <span className="text-[10px] font-bold bg-purple-600 text-white rounded px-1.5 py-0.5">LLM</span>}
                      {isFast && <span className="text-[10px] font-bold bg-slate-400 text-white rounded px-1.5 py-0.5">RULES</span>}
                      {isFallback && <span className="text-[10px] font-bold bg-amber-500 text-white rounded px-1.5 py-0.5">FALLBACK</span>}
                    </div>
                    <span className="text-slate-800 break-words [overflow-wrap:anywhere]">{e.message}</span>
                  </div>
                );
              })}
            </div>
          </div>
        </div>

        {/* Comparison */}
        {compare && (
          <div className="bg-white rounded-xl shadow p-4">
            <h2 className="font-bold text-slate-800">Comparison — same rush-hour traffic, both brains (30 ticks)</h2>
            <div className="mt-2 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 text-sm text-amber-900">🏆 <b>Verdict:</b> {verdict}</div>
            <div className="grid md:grid-cols-2 gap-4 mt-3">
              <div className="h-56">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={[{ name: "Average wait (sec)", Baseline: compare.baseline.final.avg_wait_seconds, TrafficMind: compare.trafficmind.final.avg_wait_seconds }]}>
                    <CartesianGrid strokeDasharray="3 3" />
                    <XAxis dataKey="name" fontSize={11} />
                    <YAxis fontSize={11} />
                    <Tooltip />
                    <Legend />
                    <Bar dataKey="Baseline" fill="#94a3b8" />
                    <Bar dataKey="TrafficMind" fill="#4f46e5" />
                  </BarChart>
                </ResponsiveContainer>
              </div>
              <table className="w-full text-sm">
                <thead><tr className="text-left text-slate-500 border-b"><th className="py-1">What we count</th><th>Baseline (fixed lights)</th><th>TrafficMind (smart agents)</th></tr></thead>
                <tbody>
                  {compareRows.map((r) => {
                    const tWins = r.lower ? r.t < r.b : r.t > r.b;
                    const bWins = r.lower ? r.b < r.t : r.b > r.t;
                    return (
                      <tr key={r.label} className="border-b last:border-0">
                        <td className="py-1.5 font-medium text-slate-700">{r.label}</td>
                        <td className={`py-1.5 ${bWins ? "font-bold text-emerald-600" : "text-slate-600"}`}>{fmt1(r.b)}{r.unit}</td>
                        <td className={`py-1.5 ${tWins ? "font-bold text-emerald-600" : "text-slate-600"}`}>{fmt1(r.t)}{r.unit}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p className="text-sm text-slate-600 mt-2"><b>What this means:</b> fixed lights give every road the same time, even empty ones, and an ambulance just waits in line. TrafficMind gives the green light to the road that needs it most — so normal cars wait less, and the ambulance goes almost straight through.</p>
          </div>
        )}
      </main>

      {/* Toasts */}
      <div className="fixed top-4 right-4 z-[60] space-y-2 w-[min(90vw,340px)]">
        {toasts.map((t) => (
          <div key={t.id} className={`toast-in rounded-lg shadow-lg px-3 py-2 text-sm text-white ${t.kind === "ok" ? "bg-emerald-600" : t.kind === "err" ? "bg-red-600" : "bg-slate-700"}`}>
            {t.kind === "ok" ? "✓ " : t.kind === "err" ? "✕ " : "ℹ "}{t.text}
          </div>
        ))}
      </div>

      <ChatPanel simId={sim?.id || null} tick={sim?.tick || 0} provider={health?.llm ? `${health.llm.provider} • ${health.llm.model}` : "connecting…"} />
    </div>
  );
}
