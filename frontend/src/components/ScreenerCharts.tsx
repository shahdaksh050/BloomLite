"use client";

import {
  PolarAngleAxis,
  PolarGrid,
  Radar,
  RadarChart,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
  ZAxis,
  CartesianGrid,
  ReferenceLine,
  Cell,
} from "recharts";
import type { ScreenerRow } from "@/lib/api";

/** Crisp inline 20-day micro sparkline for table rows & cards. */
export function Sparkline({ points, positive }: { points: number[]; positive: boolean }) {
  if (!points || points.length < 2) {
    return <span className="text-[10px] font-mono text-[#929ba9]">—</span>;
  }
  const w = 78;
  const h = 24;
  const min = Math.min(...points);
  const max = Math.max(...points);
  const span = Math.max(max - min, 1e-6);
  const coords = points.map((v, i) => {
    const x = (i / (points.length - 1)) * w;
    const y = h - 2 - ((v - min) / span) * (h - 4);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  const base = h - 2 - ((points[0] - min) / span) * (h - 4);
  const stroke = positive ? "#10b981" : "#e5484d";
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} className="overflow-visible shrink-0" aria-hidden="true">
      <line x1={0} y1={base} x2={w} y2={base} stroke="#2a2f3a" strokeWidth="1" strokeDasharray="2 2" />
      <polyline fill="none" stroke={stroke} strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" points={coords.join(" ")} />
    </svg>
  );
}

/** Simply Wall St style 5-axis Snowflake / Quality Radar. */
export function SnowflakeRadar({ snowflake }: { snowflake: ScreenerRow["snowflake"] }) {
  const data = [
    { axis: "Value", score: snowflake.valuation },
    { axis: "Growth", score: snowflake.growth },
    { axis: "Profit", score: snowflake.profitability },
    { axis: "Health", score: snowflake.health },
    { axis: "Trend", score: snowflake.momentum },
  ];
  const avg = data.reduce((s, d) => s + d.score, 0) / data.length;
  const color = avg >= 66 ? "#10b981" : avg >= 45 ? "#eab308" : "#e5484d";

  return (
    <div className="h-[190px] w-full">
      <ResponsiveContainer width="100%" height="100%">
        <RadarChart data={data} outerRadius="68%">
          <PolarGrid stroke="#23272f" />
          <PolarAngleAxis dataKey="axis" tick={{ fill: "#9aa1ac", fontSize: 11 }} />
          <Radar isAnimationActive={false} dataKey="score" stroke={color} fill={color} fillOpacity={0.22} strokeWidth={1.6} />
        </RadarChart>
      </ResponsiveContainer>
    </div>
  );
}

/** Finviz / TradingView style sector-grouped tile heatmap. */
export function SectorHeatmap({
  rows,
  metric,
  onSelect,
}: {
  rows: ScreenerRow[];
  metric: "perf_1d_pct" | "perf_1m_pct" | "tech_score" | "oil_beta";
  onSelect: (row: ScreenerRow) => void;
}) {
  const grouped = new Map<string, ScreenerRow[]>();
  rows.forEach((r) => {
    const key = r.sector_name || r.sector;
    grouped.set(key, [...(grouped.get(key) || []), r]);
  });

  const tileColor = (val: number | null | undefined) => {
    if (val == null) return "bg-[#171a20] border-[#23272f] text-[#9aa1ac]";
    if (metric === "tech_score") {
      if (val >= 40) return "bg-[#10b981]/25 border-[#10b981]/45 text-[#d1fae5]";
      if (val >= 10) return "bg-[#10b981]/12 border-[#10b981]/25 text-[#a7f3d0]";
      if (val <= -40) return "bg-[#e5484d]/25 border-[#e5484d]/45 text-[#fee2e2]";
      if (val <= -10) return "bg-[#e5484d]/12 border-[#e5484d]/25 text-[#fecaca]";
      return "bg-[#171a20] border-[#23272f] text-[#eceef1]";
    }
    if (metric === "oil_beta") {
      if (val >= 0.4) return "bg-[#10b981]/25 border-[#10b981]/40 text-[#d1fae5]";
      if (val >= 0.1) return "bg-[#10b981]/10 border-[#10b981]/20 text-[#a7f3d0]";
      if (val <= -0.4) return "bg-[#e5484d]/25 border-[#e5484d]/40 text-[#fee2e2]";
      if (val <= -0.1) return "bg-[#e5484d]/10 border-[#e5484d]/20 text-[#fecaca]";
      return "bg-[#171a20] border-[#23272f] text-[#9aa1ac]";
    }
    if (val >= 3) return "bg-[#10b981]/30 border-[#10b981]/50 text-[#d1fae5]";
    if (val >= 0.4) return "bg-[#10b981]/14 border-[#10b981]/30 text-[#a7f3d0]";
    if (val <= -3) return "bg-[#e5484d]/30 border-[#e5484d]/50 text-[#fee2e2]";
    if (val <= -0.4) return "bg-[#e5484d]/14 border-[#e5484d]/30 text-[#fecaca]";
    return "bg-[#171a20] border-[#23272f] text-[#eceef1]";
  };

  return (
    <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
      {Array.from(grouped.entries()).map(([sector, items]) => (
        <div key={sector} className="terminal-panel p-3 space-y-2">
          <div className="flex items-center justify-between text-[11px]">
            <span className="font-medium text-[#eceef1] truncate">{sector}</span>
            <span className="font-mono text-[#929ba9]">{items.length}</span>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5">
            {items.map((r) => {
              const raw = r[metric];
              const display =
                raw == null
                  ? "—"
                  : metric === "tech_score"
                  ? `${raw > 0 ? "+" : ""}${raw}`
                  : metric === "oil_beta"
                  ? `${raw >= 0 ? "+" : ""}${raw.toFixed(2)}`
                  : `${raw >= 0 ? "+" : ""}${raw.toFixed(2)}%`;
              return (
                <button
                  key={r.symbol}
                  onClick={() => onSelect(r)}
                  className={`rounded border p-2 text-left transition hover:brightness-125 cursor-pointer ${tileColor(raw)}`}
                >
                  <div className="text-[11px] font-mono font-semibold truncate">{r.symbol.replace(".NS", "")}</div>
                  <div className="text-[11px] font-mono tabular-nums">{display}</div>
                  <div className="text-[10px] font-mono break-all">{r.freshness_label} · {r.data_status}</div>
                </button>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}

const AXIS_LABELS: Record<string, string> = {
  rsi_14: "RSI (14)",
  perf_1m_pct: "1M Return %",
  perf_1d_pct: "1D Return %",
  pe_ttm: "P/E (TTM)",
  roe_pct: "ROE %",
  oil_beta: "Oil Beta",
  conviction: "Signal Conviction",
  rvol: "Relative Volume",
  quality_score: "Quality Score",
};

/** Interactive Finviz-style Bubble / Scatter Quadrant Explorer. */
export function ScreenerScatter({
  rows,
  xKey,
  yKey,
  onSelect,
}: {
  rows: ScreenerRow[];
  xKey: string;
  yKey: string;
  onSelect: (row: ScreenerRow) => void;
}) {
  const pts = rows
    .map((r) => {
      const xv = (r as unknown as Record<string, unknown>)[xKey];
      const yv = (r as unknown as Record<string, unknown>)[yKey];
      if (typeof xv !== "number" || typeof yv !== "number") return null;
      return {
        symbol: r.symbol,
        name: r.name,
        x: xv,
        y: yv,
        z: Math.max(40, Math.min(260, (r.conviction || 40) * 2.2)),
        bull: r.perf_1d_pct >= 0,
        row: r,
      };
    })
    .filter(Boolean) as { symbol: string; name: string; x: number; y: number; z: number; bull: boolean; row: ScreenerRow }[];

  return (
    <div className="terminal-panel p-4">
      <div className="flex items-center justify-between text-xs text-[#9aa1ac] mb-3">
        <span>
          <span className="font-mono text-[#eceef1]">{AXIS_LABELS[xKey] || xKey}</span> vs.{" "}
          <span className="font-mono text-[#eceef1]">{AXIS_LABELS[yKey] || yKey}</span>
        </span>
        <span className="text-[10.5px] font-mono text-[#929ba9]">{pts.length} plotted · click bubble to inspect</span>
      </div>
      <div className="h-[340px] w-full">
        <ResponsiveContainer width="100%" height="100%">
          <ScatterChart margin={{ top: 10, right: 16, bottom: 10, left: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="#1e222a" />
            <XAxis type="number" dataKey="x" name={AXIS_LABELS[xKey] || xKey} tick={{ fill: "#929ba9", fontSize: 10 }} />
            <YAxis type="number" dataKey="y" name={AXIS_LABELS[yKey] || yKey} tick={{ fill: "#929ba9", fontSize: 10 }} />
            <ZAxis type="number" dataKey="z" range={[50, 260]} />
            <ReferenceLine y={0} stroke="#2a2f3a" strokeDasharray="3 3" />
            <Tooltip
              cursor={{ strokeDasharray: "3 3", stroke: "#404856" }}
              content={({ payload }) => {
                const item = payload?.[0]?.payload;
                if (!item) return null;
                return (
                  <div className="rounded border border-[#323844] bg-[#171a20] px-2.5 py-1.5 text-[11px] font-mono text-[#eceef1]">
                    <div className="font-semibold">{item.symbol}</div>
                    <div>{item.row.freshness_label} · {item.row.data_status}</div>
                    <div className="text-[#9aa1ac]">
                      {AXIS_LABELS[xKey] || xKey}: {item.x}
                    </div>
                    <div className="text-[#9aa1ac]">
                      {AXIS_LABELS[yKey] || yKey}: {item.y}
                    </div>
                  </div>
                );
              }}
            />
            <Scatter isAnimationActive={false} data={pts} onClick={(node) => node?.payload?.row && onSelect(node.payload.row)}>
              {pts.map((p, idx) => (
                <Cell key={idx} fill={p.bull ? "#10b981" : "#e5484d"} fillOpacity={0.78} className="cursor-pointer" />
              ))}
            </Scatter>
          </ScatterChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}
