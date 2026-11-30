import type { ReactNode } from "react";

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

// Vehicle size along its road (length) and across it (width).
const DIMS: Record<string, { len: number; wid: number }> = {
  car: { len: 16, wid: 9 },
  bus: { len: 25, wid: 10 },
  bike: { len: 9, wid: 5 },
  emergency: { len: 17, wid: 10 },
};

// How much road an approach has for its line of cars before it runs into
// the next junction or the edge of the map.
function approachRoom(junction: string, approach: string) {
  const c = CENTERS[junction];
  switch (approach) {
    case "north": return c.y === 140 ? 106 : 228;
    case "south": return c.y === 140 ? 228 : 106;
    case "west": return c.x === 200 ? 166 : 348;
    default: return c.x === 200 ? 348 : 166; // east
  }
}

// Heading of travel per approach, as a CSS rotation (the car shape is drawn
// pointing east, +x). North-approach cars drive south, and so on.
const HEADING: Record<string, number> = { west: 0, north: 90, east: 180, south: 270 };

function lightPos(junction: string, approach: string) {
  const c = CENTERS[junction];
  switch (approach) {
    case "north": return { x: c.x - 26, y: c.y - 26 };
    case "south": return { x: c.x + 26, y: c.y + 26 };
    case "west": return { x: c.x - 26, y: c.y + 26 };
    default: return { x: c.x + 26, y: c.y - 26 };
  }
}

type Placed = { v: Vehicle; x: number; y: number; deg: number };

function placeVehicles(vehicles: Vehicle[]): Placed[] {
  const groups = new Map<string, Vehicle[]>();
  for (const v of vehicles) {
    const key = `${v.junction}|${v.approach}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(v);
  }
  const out: Placed[] = [];
  for (const [key, list] of groups) {
    const [junction, approach] = key.split("|");
    const c = CENTERS[junction];
    // Front of the line first (highest position = closest to the stop line).
    const sorted = [...list].sort((a, b) => b.position - a.position);
    const room = approachRoom(junction, approach);
    // Normal spacing is a car length + a small gap. A very long line squeezes
    // closer together (bumper to bumper) so every car still fits on its road.
    const pitch = Math.max(10.5, Math.min(19, room / Math.max(1, sorted.length)));
    sorted.forEach((v, i) => {
      const { len } = DIMS[v.type] || DIMS.car;
      // Distance of this car's centre behind the stop line.
      let back = 24 + 3 + len / 2 + i * pitch;
      if (!v.waiting) back -= 42; // green light: it is driving through the junction
      let x = 0, y = 0;
      switch (approach) {
        case "north": x = c.x - 12; y = c.y - back; break;
        case "south": x = c.x + 12; y = c.y + back; break;
        case "west": x = c.x - back; y = c.y + 12; break;
        default: x = c.x + back; y = c.y - 12; break; // east
      }
      out.push({ v, x, y, deg: HEADING[approach] ?? 0 });
    });
  }
  return out;
}

function VehicleShape({ v }: { v: Vehicle }) {
  const { len, wid } = DIMS[v.type] || DIMS.car;
  if (v.type === "emergency" || v.emergency) {
    // White ambulance with a red stripe and a red cross, pulsing.
    return (
      <g>
        <rect x={-len / 2} y={-wid / 2} width={len} height={wid} rx="3" fill="#f8fafc" stroke="#dc2626" strokeWidth="1.4" className="emergency-pulse" />
        <rect x={-len / 2} y={-1.1} width={len} height={2.2} fill="#dc2626" />
        <rect x={-1} y={-3.2} width={2} height={6.4} fill="#dc2626" />
        <rect x={-3.2} y={-1} width={6.4} height={2} fill="#dc2626" />
      </g>
    );
  }
  const fill = TYPE_FILL[v.type] || TYPE_FILL.car;
  return (
    <g>
      <rect x={-len / 2} y={-wid / 2} width={len} height={wid} rx="3" fill={fill} stroke="#fff" strokeWidth="0.75" />
      {v.type !== "bike" && (
        // Lighter roof / windows block, a little behind the middle.
        <rect x={-len * 0.16} y={-wid / 2 + 1.6} width={len * (v.type === "bus" ? 0.52 : 0.34)} height={wid - 3.2} rx="1.8" fill="rgba(255,255,255,0.38)" />
      )}
    </g>
  );
}

function StopLines() {
  // One white stop line across each incoming lane, right at the junction edge.
  const lines: ReactNode[] = [];
  for (const [id, c] of Object.entries(CENTERS)) {
    lines.push(
      <rect key={`${id}-n`} x={c.x - 22} y={c.y - 26.5} width={20} height={2.6} fill="#fff" opacity={0.85} />,
      <rect key={`${id}-s`} x={c.x + 2} y={c.y + 23.9} width={20} height={2.6} fill="#fff" opacity={0.85} />,
      <rect key={`${id}-w`} x={c.x - 26.5} y={c.y + 2} width={2.6} height={20} fill="#fff" opacity={0.85} />,
      <rect key={`${id}-e`} x={c.x + 23.9} y={c.y - 22} width={2.6} height={20} fill="#fff" opacity={0.85} />,
    );
  }
  return <g>{lines}</g>;
}

const LEGEND: { fill: string; label: string; round?: boolean }[] = [
  { fill: "#2563eb", label: "Car" },
  { fill: "#7c3aed", label: "Bus" },
  { fill: "#0d9488", label: "Bike" },
  { fill: "#dc2626", label: "Ambulance (red, pulsing)" },
  { fill: "#22c55e", label: "Green light", round: true },
  { fill: "#f59e0b", label: "Amber light", round: true },
  { fill: "#ef4444", label: "Red light — cars stop at the white line", round: true },
];

export default function TrafficView({ intersections, vehicles }: { intersections: Intersection[]; vehicles: Vehicle[] }) {
  const placed = placeVehicles(vehicles);
  return (
    <div>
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
        <StopLines />
        {/* signal lights + queue labels, at the stop line corners */}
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
        {/* vehicles — CSS transform so they glide between ticks like real traffic */}
        {placed.map(({ v, x, y, deg }) => (
          <g
            key={v.id}
            className="veh"
            style={{ transform: `translate(${x}px, ${y}px) rotate(${deg}deg)` }}
          >
            <VehicleShape v={v} />
          </g>
        ))}
      </svg>
      {/* legend — always BELOW the map, never covering roads or cars */}
      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1.5 rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-700">
        <span className="font-semibold">Legend:</span>
        {LEGEND.map((item) => (
          <span key={item.label} className="flex items-center gap-1.5">
            <span className={`inline-block w-3 h-3 ${item.round ? "rounded-full" : "rounded"}`} style={{ background: item.fill }} />
            {item.label}
          </span>
        ))}
        <span className="text-slate-500">The number by a light = cars in line on that road. Cars stop at the white line on red and drive through on green.</span>
      </div>
    </div>
  );
}
