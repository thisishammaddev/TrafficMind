type ApproachState = { queue: number; phase: string };
type Intersection = { id: string; name: string; green: string; approaches: Record<string, ApproachState> };
type Vehicle = { id: number; junction: string; approach: string; type: string; position: number; waiting: boolean; emergency: boolean };

const CENTERS: Record<string, { x: number; y: number }> = {
  J1: { x: 200, y: 140 },
  J2: { x: 600, y: 140 },
  J3: { x: 200, y: 420 },
  J4: { x: 600, y: 420 },
};

const PHASE_FILL: Record<string, string> = { green: "#22c55e", amber: "#f59e0b", red: "#ef4444" };
const TYPE_FILL: Record<string, string> = { car: "#2563eb", bus: "#7c3aed", bike: "#0d9488", emergency: "#dc2626" };

function vehicleXY(v: Vehicle) {
  const c = CENTERS[v.junction];
  const back = (1 - v.position) * 118; // distance behind the stop line
  switch (v.approach) {
    case "north": return { x: c.x - 13, y: c.y - 34 - back, vert: true };
    case "south": return { x: c.x + 5, y: c.y + 26 + back, vert: true };
    case "west": return { x: c.x - 34 - back, y: c.y + 5, vert: false };
    default: return { x: c.x + 26 + back, y: c.y - 13, vert: false }; // east
  }
}

function lightPos(junction: string, approach: string) {
  const c = CENTERS[junction];
  switch (approach) {
    case "north": return { x: c.x - 26, y: c.y - 26 };
    case "south": return { x: c.x + 26, y: c.y + 26 };
    case "west": return { x: c.x - 26, y: c.y + 26 };
    default: return { x: c.x + 26, y: c.y - 26 };
  }
}

export default function TrafficView({ intersections, vehicles }: { intersections: Intersection[]; vehicles: Vehicle[] }) {
  return (
    <div className="relative">
      <svg viewBox="0 0 800 560" className="w-full h-auto rounded-xl" role="img" aria-label="Live traffic view">
        <rect x="0" y="0" width="800" height="560" fill="#e8f0e4" />
        {/* grass blocks */}
        <rect x="248" y="188" width="304" height="184" fill="#d5e8cd" rx="10" />
        <rect x="24" y="24" width="128" height="68" fill="#d5e8cd" rx="10" />
        <rect x="648" y="24" width="128" height="68" fill="#d5e8cd" rx="10" />
        <rect x="24" y="468" width="128" height="68" fill="#d5e8cd" rx="10" />
        <rect x="648" y="468" width="128" height="68" fill="#d5e8cd" rx="10" />
        {/* roads: horizontal */}
        {[140, 420].map((y) => (
          <g key={`h${y}`}>
            <rect x="0" y={y - 24} width="800" height="48" fill="#475569" />
            <line x1="0" y1={y} x2="800" y2={y} stroke="#fbbf24" strokeWidth="2" strokeDasharray="14 12" />
          </g>
        ))}
        {/* roads: vertical */}
        {[200, 600].map((x) => (
          <g key={`v${x}`}>
            <rect x={x - 24} y="0" width="48" height="560" fill="#475569" />
            <line x1={x} y1="0" x2={x} y2="560" stroke="#fbbf24" strokeWidth="2" strokeDasharray="14 12" />
          </g>
        ))}
        {/* junction boxes */}
        {Object.entries(CENTERS).map(([id, c]) => (
          <g key={id}>
            <rect x={c.x - 24} y={c.y - 24} width="48" height="48" fill="#64748b" />
            <text x={c.x} y={c.y + 4} textAnchor="middle" fontSize="13" fontWeight="700" fill="#fff">{id}</text>
          </g>
        ))}
        {/* signal lights + queue labels */}
        {intersections.map((inter) =>
          Object.entries(inter.approaches).map(([approach, a]) => {
            const p = lightPos(inter.id, approach);
            return (
              <g key={`${inter.id}-${approach}`}>
                <circle cx={p.x} cy={p.y} r="7" fill={PHASE_FILL[a.phase] || "#ef4444"} stroke="#fff" strokeWidth="2" />
                {a.queue > 0 && (
                  <text x={p.x} y={p.y - 12} textAnchor="middle" fontSize="11" fontWeight="700" fill="#1e293b">
                    {a.queue}
                  </text>
                )}
              </g>
            );
          })
        )}
        {/* vehicles */}
        {vehicles.map((v) => {
          const { x, y, vert } = vehicleXY(v);
          const w = v.type === "bus" ? 22 : v.type === "bike" ? 9 : 15;
          const h = 8;
          return (
            <g key={v.id} className="veh" transform={`translate(${x},${y})`}>
              <rect
                x={vert ? -h / 2 : -w / 2}
                y={vert ? -w / 2 : -h / 2}
                width={vert ? h : w}
                height={vert ? w : h}
                rx="2.5"
                fill={TYPE_FILL[v.type] || "#2563eb"}
                stroke="#fff"
                strokeWidth="1"
                className={v.emergency ? "emergency-pulse" : undefined}
              />
              {v.emergency && (
                <text x="0" y="3" textAnchor="middle" fontSize="8" fontWeight="900" fill="#fff">+</text>
              )}
            </g>
          );
        })}
      </svg>
      {/* legend */}
      <div className="absolute left-3 bottom-3 bg-white/95 rounded-lg shadow px-3 py-2 text-xs text-slate-700 space-y-1">
        <div className="font-semibold">Legend</div>
        <div className="flex items-center gap-2"><span className="inline-block w-3 h-3 rounded" style={{ background: "#2563eb" }} /> Car</div>
        <div className="flex items-center gap-2"><span className="inline-block w-3 h-3 rounded" style={{ background: "#7c3aed" }} /> Bus</div>
        <div className="flex items-center gap-2"><span className="inline-block w-3 h-3 rounded" style={{ background: "#0d9488" }} /> Bike</div>
        <div className="flex items-center gap-2"><span className="inline-block w-3 h-3 rounded" style={{ background: "#dc2626" }} /> Ambulance (red, pulsing)</div>
        <div className="flex items-center gap-2">
          <span className="inline-block w-3 h-3 rounded-full" style={{ background: "#22c55e" }} />
          <span className="inline-block w-3 h-3 rounded-full" style={{ background: "#f59e0b" }} />
          <span className="inline-block w-3 h-3 rounded-full" style={{ background: "#ef4444" }} /> Traffic light + cars in line (number)
        </div>
      </div>
    </div>
  );
}
