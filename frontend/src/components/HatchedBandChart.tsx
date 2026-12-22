"use client";

import { useState } from "react";
import { X } from "lucide-react";

export interface BandPoint {
  label: string;
  upper: number;
  lower: number;
  note?: string;
}

/** Institutional monochrome forecast corridor chart (p10..p90 diagonal hatch). */
export function HatchedBandChart({
  data,
  unit = "%",
  subtitle = "Projected p10 / p90 impact corridor",
}: {
  data: BandPoint[];
  unit?: string;
  subtitle?: string;
}) {
  const [activeIdx, setActiveIdx] = useState<number | null>(
    data.length >= 3 ? Math.min(data.length - 1, Math.floor(data.length * 0.5)) : null
  );

  if (!data.length) return null;

  const W = 540;
  const H = 180;
  const padL = 20;
  const padR = 20;
  const padT = 26;
  const padB = 30;

  const allVals = data.flatMap((d) => [d.upper, d.lower, 0]);
  const minV = Math.min(...allVals) - 0.8;
  const maxV = Math.max(...allVals) + 0.8;
  const span = Math.max(1, maxV - minV);

  const xOf = (i: number) => padL + (i / Math.max(1, data.length - 1)) * (W - padL - padR);
  const yOf = (v: number) => padT + ((maxV - v) / span) * (H - padT - padB);

  const upperPts = data.map((d, i) => `${xOf(i).toFixed(1)},${yOf(d.upper).toFixed(1)}`);
  const lowerPts = [...data].map((d, i) => `${xOf(i).toFixed(1)},${yOf(d.lower).toFixed(1)}`).reverse();
  const bandPoly = `${upperPts.join(" ")} ${lowerPts.join(" ")}`;
  const active = activeIdx !== null && data[activeIdx] ? data[activeIdx] : null;
  const popX = activeIdx !== null ? Math.min(Math.max(xOf(activeIdx) - 62, 8), W - 148) : 0;

  return (
    <div className="relative w-full select-none">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-[184px] overflow-visible" role="img" aria-label={subtitle}>
        <defs>
          <pattern id="monoHatch" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(42)">
            <line x1="0" y1="0" x2="0" y2="7" stroke="rgba(236,238,241,0.12)" strokeWidth="1.2" />
          </pattern>
        </defs>

        {/* Zero baseline */}
        <line x1={padL} y1={yOf(0)} x2={W - padR} y2={yOf(0)} stroke="#2a2f3a" strokeWidth="1" strokeDasharray="3 3" />

        {data.map((d, i) => (
          <line key={d.label} x1={xOf(i)} y1={padT - 2} x2={xOf(i)} y2={H - padB + 2} stroke="#1a1e25" strokeWidth="1" />
        ))}

        <polygon points={bandPoly} fill="rgba(255,255,255,0.03)" />
        <polygon points={bandPoly} fill="url(#monoHatch)" />
        <polyline fill="none" stroke="#9aa1ac" strokeWidth="1.25" points={upperPts.join(" ")} />
        <polyline fill="none" stroke="#646b78" strokeWidth="1.15" points={data.map((d, i) => `${xOf(i).toFixed(1)},${yOf(d.lower).toFixed(1)}`).join(" ")} />

        {data.map((d, i) => {
          const isAct = i === activeIdx;
          return (
            <g key={`n-${d.label}`} className="cursor-pointer" onClick={() => setActiveIdx(i)}>
              <circle cx={xOf(i)} cy={yOf(d.upper)} r={12} fill="transparent" />
              <circle cx={xOf(i)} cy={yOf(d.upper)} r={isAct ? 3.5 : 2.3} fill={isAct ? "#eceef1" : "#10b981"} />
              <circle cx={xOf(i)} cy={yOf(d.lower)} r={isAct ? 3.2 : 2.1} fill={isAct ? "#9aa1ac" : "#e5484d"} />
            </g>
          );
        })}

        {data.map((d, i) => (
          <text
            key={`t-${d.label}`}
            x={xOf(i)}
            y={H - 10}
            textAnchor="middle"
            fontSize="9.5"
            fill={i === activeIdx ? "#eceef1" : "#646b78"}
            className="tabular-nums font-mono"
          >
            {d.label}
          </text>
        ))}
      </svg>

      {active && (
        <div
          className="absolute top-1 rounded-md border border-[#323844] bg-[#171a20]/95 px-2.5 py-1.5 min-w-[132px] shadow-lg"
          style={{ left: `${(popX / W) * 100}%` }}
        >
          <div className="flex items-center justify-between gap-2 text-[10px] font-mono text-[#9aa1ac]">
            <span>{active.label}</span>
            <button aria-label="Dismiss" onClick={() => setActiveIdx(null)} className="hover:text-white cursor-pointer">
              <X className="h-3 w-3" />
            </button>
          </div>
          <div className="text-xs font-mono text-[#10b981] tabular-nums mt-0.5">
            p90: {active.upper >= 0 ? "+" : ""}{active.upper.toFixed(2)}{unit}
          </div>
          <div className="text-xs font-mono text-[#f87171] tabular-nums">
            p10: {active.lower >= 0 ? "+" : ""}{active.lower.toFixed(2)}{unit}
          </div>
        </div>
      )}

      <div className="text-[10.5px] text-[#929ba9] mt-1">{subtitle}</div>
    </div>
  );
}
