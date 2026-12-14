import type { AgentEvent } from "../types";

interface OfficeFloorplanProps {
  events: AgentEvent[];
  wsConnected: boolean;
}

interface DeskConfig {
  role: string;
  label: string;
  subtitle: string;
  x: number;
  y: number;
  accent: string;
}

const DESKS: DeskConfig[] = [
  { role: "tech_lead", label: "Tech Lead", subtitle: "Review & Skills", x: 145, y: 20, accent: "#818cf8" },
  { role: "sse", label: "SSE", subtitle: "Plan & Infra", x: 20, y: 115, accent: "#38bdf8" },
  { role: "se", label: "SE", subtitle: "Code & Tests", x: 270, y: 115, accent: "#34d399" },
  { role: "debugger", label: "Debugger", subtitle: "Live & DB Sync", x: 20, y: 210, accent: "#fb923c" },
  { role: "qa", label: "QA", subtitle: "Gates & Verify", x: 270, y: 210, accent: "#f472b6" },
  { role: "documenter", label: "Documenter", subtitle: "Handbook", x: 20, y: 305, accent: "#a78bfa" },
  { role: "human", label: "You (Owner)", subtitle: "VS Code & Commit", x: 270, y: 305, accent: "#facc15" },
];

export function OfficeFloorplan({ events, wsConnected }: OfficeFloorplanProps) {
  const latestByRole = new Map<string, AgentEvent>();
  for (const ev of events) {
    if (!latestByRole.has(ev.role)) {
      latestByRole.set(ev.role, ev);
    }
  }
  const activeRole = events[0]?.role || null;

  return (
    <div className="flex h-full flex-col">
      <div className="mb-2 flex items-center justify-between text-xs">
        <span className="font-medium text-slate-300">Live Virtual Office</span>
        <span className="flex items-center gap-1.5 text-[11px] text-slate-400">
          <span
            className={`h-2 w-2 rounded-full ${
              wsConnected ? "bg-emerald-400" : "bg-amber-400"
            }`}
          />
          {wsConnected ? "Live WS" : "Polling"}
        </span>
      </div>

      {/* Animated SVG Floorplan */}
      <div className="rounded-xl border border-slate-800 bg-slate-950 p-2">
        <svg viewBox="0 0 420 390" className="h-auto w-full">
          {/* Room floor grid */}
          <defs>
            <pattern id="officeGrid" width="24" height="24" patternUnits="userSpaceOnUse">
              <path
                d="M 24 0 L 0 0 0 24"
                fill="none"
                stroke="#1e293b"
                strokeWidth="0.6"
              />
            </pattern>
          </defs>
          <rect width="420" height="390" rx="12" fill="url(#officeGrid)" />

          {/* Workflow connection lines */}
          <g stroke="#334155" strokeWidth="1.5" strokeDasharray="4 4">
            <line x1="210" y1="88" x2="85" y2="115" />
            <line x1="210" y1="88" x2="335" y2="115" />
            <line x1="85" y1="183" x2="85" y2="210" />
            <line x1="335" y1="183" x2="335" y2="210" />
            <line x1="150" y1="150" x2="270" y2="150" />
            <line x1="150" y1="245" x2="270" y2="245" />
            <line x1="85" y1="278" x2="85" y2="305" />
            <line x1="335" y1="278" x2="335" y2="305" />
          </g>

          {DESKS.map((d) => {
            const ev = latestByRole.get(d.role);
            const isActive = activeRole === d.role;
            return (
              <g key={d.role} transform={`translate(${d.x}, ${d.y})`}>
                {isActive && (
                  <rect
                    x="-4"
                    y="-4"
                    width="138"
                    height="76"
                    rx="12"
                    fill="none"
                    stroke={d.accent}
                    strokeWidth="2"
                    opacity="0.7"
                  >
                    <animate
                      attributeName="opacity"
                      values="0.25;0.95;0.25"
                      dur="1.6s"
                      repeatCount="indefinite"
                    />
                  </rect>
                )}
                <rect
                  width="130"
                  height="68"
                  rx="10"
                  fill="#0f172a"
                  stroke={isActive ? d.accent : "#334155"}
                  strokeWidth={isActive ? "1.8" : "1"}
                />
                {/* Status LED */}
                <circle
                  cx="14"
                  cy="16"
                  r="4"
                  fill={ev ? d.accent : "#475569"}
                />
                <text
                  x="25"
                  y="20"
                  fill="#f8fafc"
                  fontSize="11"
                  fontWeight="600"
                >
                  {d.label}
                </text>
                <text x="12" y="36" fill="#94a3b8" fontSize="9.5">
                  {d.subtitle}
                </text>
                <text x="12" y="54" fill={ev ? d.accent : "#64748b"} fontSize="9">
                  {(ev?.status || "idle").slice(0, 20)}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      {/* Live Activity Feed */}
      <div className="mt-3 flex-1 overflow-y-auto">
        <p className="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-slate-400">
          Live Activity
        </p>
        <div className="space-y-1.5">
          {events.slice(0, 15).map((ev) => (
            <div
              key={ev.id}
              className="rounded-lg border border-slate-800/80 bg-slate-950/70 px-2.5 py-2 text-[11px]"
            >
              <div className="flex items-center justify-between text-[10px] text-slate-400">
                <span className="font-semibold uppercase text-indigo-300">
                  {ev.role.replace("_", " ")} · {ev.status}
                </span>
                {ev.model_tier && (
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[9px] text-emerald-300">
                    {ev.model_tier}
                  </span>
                )}
              </div>
              <p className="mt-0.5 text-slate-200">{ev.message}</p>
            </div>
          ))}
          {events.length === 0 && (
            <p className="text-xs text-slate-500">No office activity yet.</p>
          )}
        </div>
      </div>
    </div>
  );
}
