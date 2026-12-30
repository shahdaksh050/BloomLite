"use client";

import { useState } from "react";
import { CandlestickChart, Layers, LineChart } from "lucide-react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

export interface SRLevel {
  label?: string;
  price: number;
  distance_pct: number;
  touches: number;
  strength: string;
}

export interface ChartBar {
  label: string;
  price: number;
  open?: number;
  high?: number;
  low?: number;
  close?: number;
}

export interface SupportResistanceData {
  available: boolean;
  pivot: number | null;
  vwap?: number | null;
  supports: SRLevel[];
  resistances: SRLevel[];
  nearest_support: number | null;
  nearest_resistance: number | null;
  range_position_pct: number | null;
  position_label: string;
  chart_bars: ChartBar[];
}

const fmt = (n: number | null | undefined) =>
  n != null && Number.isFinite(n)
    ? n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })
    : "—";

const POS_LABEL_MAP: Record<string, { text: string; tone: string }> = {
  NEAR_SUPPORT: { text: "Near Floor (Support)", tone: "text-[#6ee7b7] border-[#10b981]/35 bg-[#10b981]/10" },
  NEAR_RESISTANCE: { text: "Near Ceiling (Resistance)", tone: "text-[#fca5a5] border-[#e5484d]/35 bg-[#e5484d]/10" },
  MID_RANGE: { text: "Middle of Range", tone: "text-[#eceef1] border-[#323844] bg-[#171a20]" },
  INSUFFICIENT_DATA: { text: "No Levels", tone: "text-[#9aa1ac] border-[#23272f] bg-[#171a20]" },
};

function CandlestickSVG({
  bars,
  domain,
  currency,
  mode,
  sr,
  showPlanLines,
  stopPrice,
  targetPrice,
}: {
  bars: ChartBar[];
  domain: [number, number];
  currency: string;
  mode: "swing" | "intraday";
  sr: SupportResistanceData;
  showPlanLines: boolean;
  stopPrice?: number | null;
  targetPrice?: number | null;
}) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const W = 900;
  const H = 288;
  const padL = 58;
  const padR = 88;
  const padT = 14;
  const padB = 26;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const [yMin, yMax] = domain;
  const ySpan = Math.max(yMax - yMin, 1e-6);

  const yPos = (val: number) => {
    if (!Number.isFinite(val)) return padT + plotH / 2;
    return Math.max(padT, Math.min(H - padB, padT + ((yMax - val) / ySpan) * plotH));
  };
  const stepX = plotW / Math.max(bars.length, 1);
  const bodyW = Math.max(2.2, Math.min(9.5, stepX * 0.62));

  // Grid ticks
  const yTicks = Array.from({ length: 5 }, (_, i) => yMin + (ySpan * i) / 4);
  const xTickStep = Math.max(1, Math.floor(bars.length / 7));

  const active = hoverIdx != null ? bars[hoverIdx] : null;
  const hOpen = active ? (active.open ?? active.price) : 0;
  const hClose = active ? (active.close ?? active.price) : 0;
  const hHigh = active ? (active.high ?? Math.max(hOpen, hClose)) : 0;
  const hLow = active ? (active.low ?? Math.min(hOpen, hClose)) : 0;
  const hUp = hClose >= hOpen;

  const refLines: { y: number; label: string; color: string; dash: string; opacity?: number }[] = [
    ...sr.resistances.map((r, i) => ({
      y: r.price,
      label: `${r.label || `R${i + 1}`} ${fmt(r.price)}`,
      color: "#fca5a5",
      dash: i === 0 ? "5 4" : "2 4",
      opacity: i === 0 ? 0.9 : 0.55,
    })),
    ...sr.supports.map((s, i) => ({
      y: s.price,
      label: `${s.label || `S${i + 1}`} ${fmt(s.price)}`,
      color: "#6ee7b7",
      dash: i === 0 ? "5 4" : "2 4",
      opacity: i === 0 ? 0.9 : 0.55,
    })),
  ];
  if (mode === "intraday" && sr.vwap != null) {
    refLines.push({ y: sr.vwap, label: `VWAP ${fmt(sr.vwap)}`, color: "#fde047", dash: "3 3", opacity: 0.95 });
  } else if (mode === "swing" && sr.pivot != null) {
    refLines.push({ y: sr.pivot, label: `Pivot ${fmt(sr.pivot)}`, color: "#fde047", dash: "3 3", opacity: 0.75 });
  }

  // De-collide right-axis labels vertically so adjacent levels never overlap
  const placedLabels = refLines
    .map((rl, i) => ({ ...rl, idx: i, rawY: yPos(rl.y), labelY: yPos(rl.y) }))
    .sort((a, b) => a.rawY - b.rawY);
  for (let i = 1; i < placedLabels.length; i++) {
    if (placedLabels[i].labelY - placedLabels[i - 1].labelY < 12) {
      placedLabels[i].labelY = placedLabels[i - 1].labelY + 12;
    }
  }
  const maxLabelY = H - padB - 4;
  for (let i = placedLabels.length - 1; i >= 0; i--) {
    if (placedLabels[i].labelY > maxLabelY) {
      placedLabels[i].labelY = maxLabelY;
      if (i > 0 && placedLabels[i].labelY - placedLabels[i - 1].labelY < 12) {
        placedLabels[i - 1].labelY = placedLabels[i].labelY - 12;
      }
    }
  }

  return (
    <div className="relative h-72 w-full">
      <svg
        role="img"
        aria-label={`Candlestick chart with support and resistance levels (${mode})`}
        viewBox={`0 0 ${W} ${H}`}
        className="w-full h-full select-none"
        onMouseLeave={() => setHoverIdx(null)}
      >
        {/* Horizontal grid */}
        {yTicks.map((t, i) => {
          const y = yPos(t);
          return (
            <g key={`yt-${i}`}>
              <line x1={padL} x2={W - padR} y1={y} y2={y} stroke="#1e222a" strokeDasharray="3 3" />
              <text x={padL - 8} y={y + 3} textAnchor="end" fill="#929ba9" fontSize="10" fontFamily="monospace">
                {t.toLocaleString("en-US", { maximumFractionDigits: 1 })}
              </text>
            </g>
          );
        })}

        {/* Stop / Target plan overlays */}
        {showPlanLines && stopPrice != null && stopPrice >= yMin && stopPrice <= yMax && (
          <line x1={padL} x2={W - padR} y1={yPos(stopPrice)} y2={yPos(stopPrice)} stroke="#f87171" strokeWidth="1.2" strokeDasharray="2 2" />
        )}
        {showPlanLines && targetPrice != null && targetPrice >= yMin && targetPrice <= yMax && (
          <line x1={padL} x2={W - padR} y1={yPos(targetPrice)} y2={yPos(targetPrice)} stroke="#34d399" strokeWidth="1.2" strokeDasharray="2 2" />
        )}

        {/* S/R + VWAP/Pivot reference lines (de-collided labels) */}
        {placedLabels.map((rl) => (
          <g key={`rl-${rl.idx}`} opacity={rl.opacity ?? 0.9}>
            <line x1={padL} x2={W - padR} y1={rl.rawY} y2={rl.rawY} stroke={rl.color} strokeDasharray={rl.dash} strokeWidth="1.15" />
            <text x={W - padR + 6} y={rl.labelY + 3} fill={rl.color} fontSize="9.5" fontFamily="monospace">
              {rl.label}
            </text>
          </g>
        ))}

        {/* Hover crosshair */}
        {hoverIdx != null && (
          <line
            x1={padL + hoverIdx * stepX + stepX / 2}
            x2={padL + hoverIdx * stepX + stepX / 2}
            y1={padT}
            y2={H - padB}
            stroke="#404856"
            strokeDasharray="3 3"
          />
        )}

        {/* Candles */}
        {bars.map((b, i) => {
          const cx = padL + i * stepX + stepX / 2;
          const o = b.open ?? b.price;
          const c = b.close ?? b.price;
          const h = b.high ?? Math.max(o, c);
          const l = b.low ?? Math.min(o, c);
          const up = c >= o;
          const color = up ? "#10b981" : "#e5484d";
          const yTop = yPos(Math.max(o, c));
          const yBot = yPos(Math.min(o, c));
          const bodyH = Math.max(1.5, yBot - yTop);
          return (
            <g key={`c-${i}`} onMouseEnter={() => setHoverIdx(i)} className="cursor-crosshair">
              {/* Invisible wide hit target for smooth hovering */}
              <rect x={padL + i * stepX} y={padT} width={stepX} height={plotH} fill="transparent" />
              {/* Wick */}
              <line x1={cx} x2={cx} y1={yPos(h)} y2={yPos(l)} stroke={color} strokeWidth="1.15" />
              {/* Body */}
              <rect
                x={cx - bodyW / 2}
                y={yTop}
                width={bodyW}
                height={bodyH}
                fill={up ? "#10b981" : "#e5484d"}
                rx="0.6"
              />
            </g>
          );
        })}

        {/* X-axis labels */}
        {bars.map((b, i) => {
          if (i % xTickStep !== 0 && i !== bars.length - 1) return null;
          return (
            <text
              key={`xt-${i}`}
              x={padL + i * stepX + stepX / 2}
              y={H - 8}
              textAnchor="middle"
              fill="#929ba9"
              fontSize="9.5"
              fontFamily="monospace"
            >
              {b.label}
            </text>
          );
        })}
      </svg>

      {/* Clean O/H/L/C readout tooltip */}
      {active && (
        <div className="pointer-events-none absolute top-2 left-16 rounded-md border border-[#2a2f3a] bg-[#171a20]/95 px-2.5 py-1.5 text-[10.5px] font-mono text-[#eceef1] flex flex-wrap items-center gap-3 shadow-lg">
          <span className="text-[#9aa1ac]">{active.label}</span>
          <span>O {fmt(hOpen)}</span>
          <span>H {fmt(hHigh)}</span>
          <span>L {fmt(hLow)}</span>
          <span className={hUp ? "text-[#6ee7b7] font-semibold" : "text-[#fca5a5] font-semibold"}>
            C {fmt(hClose)} {currency}
          </span>
        </div>
      )}
    </div>
  );
}

/**
 * Interactive Support & Resistance chart showing:
 *   - Toggleable Line/Area or OHLC Candlestick view
 *   - Observed intraday 5m or 90-day daily price action
 *   - Clustered Support (S1/S2) floor & Resistance (R1/R2) ceiling lines
 *   - Session VWAP (intraday) or Pivot (swing)
 *   - Optional Stop-Loss / Profit Target overlays from the Trade Plan
 */
export function SupportResistanceChart({
  symbol,
  currency,
  mode,
  spot,
  sr,
  stopPrice,
  targetPrice,
}: {
  symbol: string;
  currency: string;
  mode: "swing" | "intraday";
  spot: number;
  sr: SupportResistanceData;
  stopPrice?: number | null;
  targetPrice?: number | null;
}) {
  const [showPlanLines, setShowPlanLines] = useState(true);
  const [chartType, setChartType] = useState<"candles" | "line">("candles");

  if (!sr.available || sr.chart_bars.length < 4) {
    return (
      <section className="terminal-panel p-4 text-xs text-[#9aa1ac]">
        Support &amp; Resistance levels are unavailable for {symbol} right now (not enough historical bars).
      </section>
    );
  }

  const bars = sr.chart_bars;
  const barExtremes = bars.flatMap((b) => [b.high ?? b.price, b.low ?? b.price, b.price]);
  const overlayVals = [
    ...sr.supports.map((s) => s.price),
    ...sr.resistances.map((r) => r.price),
    ...(sr.vwap ? [sr.vwap] : []),
    ...(sr.pivot && mode === "swing" ? [sr.pivot] : []),
    ...(showPlanLines && stopPrice ? [stopPrice] : []),
    ...(showPlanLines && targetPrice ? [targetPrice] : []),
  ];
  const minY = Math.min(...barExtremes, ...overlayVals);
  const maxY = Math.max(...barExtremes, ...overlayVals);
  const pad = Math.max((maxY - minY) * 0.08, spot * 0.005);
  const domain: [number, number] = [Number((minY - pad).toFixed(2)), Number((maxY + pad).toFixed(2))];
  const positive = bars[bars.length - 1].price >= bars[0].price;
  const posMeta = POS_LABEL_MAP[sr.position_label] || POS_LABEL_MAP.MID_RANGE;

  return (
    <section className="terminal-panel p-5 space-y-4 tabular-nums">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-[13.5px] font-semibold text-[#eceef1] flex items-center gap-2">
            <Layers className="h-4 w-4 text-[#9aa1ac]" aria-hidden="true" />
            Support &amp; Resistance Map · {mode === "intraday" ? "Intraday 5-min" : "Daily Swing (90D)"}
          </h2>
          <p className="text-[11px] text-[#9aa1ac] mt-0.5">
            Green floors (Support) show where buyers stepped in before. Red ceilings (Resistance) show where sellers pushed back.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div role="group" aria-label="Chart type" className="inline-flex rounded-md border border-[#23272f] bg-[#0e1014] p-0.5 text-[10.5px]">
            <button
              type="button"
              onClick={() => setChartType("candles")}
              className={`inline-flex items-center gap-1 rounded px-2 py-0.5 cursor-pointer transition-colors ${
                chartType === "candles" ? "bg-[#23272f] text-[#eceef1] font-medium" : "text-[#929ba9] hover:text-[#eceef1]"
              }`}
            >
              <CandlestickChart className="h-3 w-3" aria-hidden="true" /> Candles
            </button>
            <button
              type="button"
              onClick={() => setChartType("line")}
              className={`inline-flex items-center gap-1 rounded px-2 py-0.5 cursor-pointer transition-colors ${
                chartType === "line" ? "bg-[#23272f] text-[#eceef1] font-medium" : "text-[#929ba9] hover:text-[#eceef1]"
              }`}
            >
              <LineChart className="h-3 w-3" aria-hidden="true" /> Line
            </button>
          </div>
          <span className={`rounded-full border px-2.5 py-0.5 text-[10.5px] font-medium ${posMeta.tone}`}>
            {posMeta.text}
            {sr.range_position_pct != null ? ` (${sr.range_position_pct.toFixed(0)}%)` : ""}
          </span>
          {(stopPrice != null || targetPrice != null) && (
            <button
              type="button"
              onClick={() => setShowPlanLines((v) => !v)}
              className={`rounded-md border px-2.5 py-1 text-[10.5px] cursor-pointer transition-colors ${
                showPlanLines
                  ? "border-[#323844] bg-[#171a20] text-[#eceef1]"
                  : "border-[#23272f] bg-[#0e1014] text-[#929ba9]"
              }`}
            >
              {showPlanLines ? "Hide Stop/Target" : "Show Stop/Target"}
            </button>
          )}
        </div>
      </div>

      {/* Price Chart (Candles or Line/Area) */}
      {chartType === "candles" ? (
        <CandlestickSVG
          bars={bars}
          domain={domain}
          currency={currency}
          mode={mode}
          sr={sr}
          showPlanLines={showPlanLines}
          stopPrice={stopPrice}
          targetPrice={targetPrice}
        />
      ) : (
        <div className="h-72 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={bars} margin={{ top: 10, right: 68, left: 4, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1e222a" />
              <XAxis dataKey="label" tick={{ fill: "#929ba9", fontSize: 10 }} minTickGap={28} />
              <YAxis
                domain={domain}
                tick={{ fill: "#929ba9", fontSize: 10 }}
                tickFormatter={(v) => Number(v).toLocaleString("en-US", { maximumFractionDigits: 1 })}
                width={56}
              />
              <Tooltip
                contentStyle={{ backgroundColor: "#171a20", borderColor: "#2a2f3a", color: "#eceef1", borderRadius: 6, fontSize: 11 }}
                formatter={(v) => [`${fmt(Number(v))} ${currency}`, "Price"]}
              />
              {sr.resistances.map((r, i) => (
                <ReferenceLine
                  key={`r-${i}`}
                  y={r.price}
                  stroke="#e5484d"
                  strokeDasharray={i === 0 ? "5 4" : "2 4"}
                  strokeOpacity={i === 0 ? 0.9 : 0.55}
                  label={{ value: `${r.label || `R${i + 1}`} ${fmt(r.price)}`, position: "right", fill: "#fca5a5", fontSize: 10 }}
                />
              ))}
              {sr.supports.map((s, i) => (
                <ReferenceLine
                  key={`s-${i}`}
                  y={s.price}
                  stroke="#10b981"
                  strokeDasharray={i === 0 ? "5 4" : "2 4"}
                  strokeOpacity={i === 0 ? 0.9 : 0.55}
                  label={{ value: `${s.label || `S${i + 1}`} ${fmt(s.price)}`, position: "right", fill: "#6ee7b7", fontSize: 10 }}
                />
              ))}
              {mode === "intraday" && sr.vwap != null && (
                <ReferenceLine
                  y={sr.vwap}
                  stroke="#eab308"
                  strokeDasharray="3 3"
                  strokeWidth={1.4}
                  label={{ value: `VWAP ${fmt(sr.vwap)}`, position: "right", fill: "#fde047", fontSize: 10 }}
                />
              )}
              {mode === "swing" && sr.pivot != null && (
                <ReferenceLine
                  y={sr.pivot}
                  stroke="#eab308"
                  strokeDasharray="3 3"
                  strokeOpacity={0.75}
                  label={{ value: `Pivot ${fmt(sr.pivot)}`, position: "right", fill: "#fde047", fontSize: 10 }}
                />
              )}
              {showPlanLines && stopPrice != null && (
                <ReferenceLine y={stopPrice} stroke="#f87171" strokeWidth={1.2} strokeDasharray="2 2" />
              )}
              {showPlanLines && targetPrice != null && (
                <ReferenceLine y={targetPrice} stroke="#34d399" strokeWidth={1.2} strokeDasharray="2 2" />
              )}
              <Area
                isAnimationActive={false}
                type="monotone"
                dataKey="price"
                stroke={positive ? "#10b981" : "#e5484d"}
                fill={positive ? "rgba(16,185,129,0.12)" : "rgba(229,72,77,0.12)"}
                strokeWidth={1.7}
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      )}

      {/* Plain-English Key Levels Strip */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2 text-xs">
        {[
          ...sr.supports.slice().reverse().map((s) => ({
            title: `${s.label || "S"} Floor (${s.strength.toLowerCase()})`,
            val: fmt(s.price),
            sub: `${s.distance_pct.toFixed(1)}% · ${s.touches} touch${s.touches === 1 ? "" : "es"}`,
            cls: "border-[#10b981]/25 bg-[#10b981]/[0.04] text-[#6ee7b7]",
          })),
          {
            title: mode === "intraday" && sr.vwap != null ? "Session VWAP" : "Key Pivot",
            val: fmt(mode === "intraday" && sr.vwap != null ? sr.vwap : sr.pivot),
            sub: `Now: ${fmt(spot)}`,
            cls: "border-[#eab308]/25 bg-[#eab308]/[0.04] text-[#fde047]",
          },
          ...sr.resistances.map((r) => ({
            title: `${r.label || "R"} Ceiling (${r.strength.toLowerCase()})`,
            val: fmt(r.price),
            sub: `+${r.distance_pct.toFixed(1)}% · ${r.touches} touch${r.touches === 1 ? "" : "es"}`,
            cls: "border-[#e5484d]/25 bg-[#e5484d]/[0.04] text-[#fca5a5]",
          })),
        ].map((item) => (
          <div key={item.title} className={`rounded-md border px-3 py-2 ${item.cls}`}>
            <div className="text-[10px] uppercase tracking-wider opacity-90">{item.title}</div>
            <div className="font-mono text-[13px] font-semibold text-[#eceef1] mt-0.5">{item.val}</div>
            <div className="font-mono text-[10px] opacity-80">{item.sub}</div>
          </div>
        ))}
      </div>
    </section>
  );
}
