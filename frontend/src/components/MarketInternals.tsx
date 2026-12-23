"use client";

import { useMemo, useState } from "react";
import { Activity, ShieldAlert, ShieldCheck } from "lucide-react";
import { useFeed } from "@/lib/useFeed";

interface RRGPoint {
  market: string;
  sector: string;
  count: number;
  rs_ratio: number;
  rs_momentum: number;
  quadrant: "LEADING" | "WEAKENING" | "LAGGING" | "IMPROVING";
  tail: { x: number; y: number }[];
}

interface InternalsData {
  sample_size: number;
  breadth: {
    pct_above_20dma: number | null;
    pct_above_50dma: number | null;
    pct_above_200dma: number | null;
    advancers: number;
    decliners: number;
    near_52w_high: number;
    near_52w_low: number;
  };
  correlation: {
    avg_pairwise_21d: number | null;
    us_21d: number | null;
    in_21d: number | null;
    regime: string;
  };
  risk_posture: {
    label: "FULL" | "REDUCED" | "DEFENSIVE";
    size_multiplier: number;
    guidance: string;
  };
  rrg: RRGPoint[];
}

const QUAD_META: Record<
  RRGPoint["quadrant"],
  { label: string; hint: string; color: string; bg: string }
> = {
  LEADING: {
    label: "Leading",
    hint: "Beating benchmark & rising",
    color: "#10b981",
    bg: "bg-[#10b981]/10 border-[#10b981]/30",
  },
  IMPROVING: {
    label: "Improving",
    hint: "Behind, gaining momentum",
    color: "#94a3b8",
    bg: "bg-[#94a3b8]/10 border-[#94a3b8]/25",
  },
  WEAKENING: {
    label: "Weakening",
    hint: "Ahead, losing steam",
    color: "#eab308",
    bg: "bg-[#eab308]/10 border-[#eab308]/30",
  },
  LAGGING: {
    label: "Lagging",
    hint: "Trailing & falling",
    color: "#e5484d",
    bg: "bg-[#e5484d]/10 border-[#e5484d]/30",
  },
};

const QUAD_ORDER: RRGPoint["quadrant"][] = ["LEADING", "IMPROVING", "WEAKENING", "LAGGING"];

const SECTOR_LABEL: Record<string, string> = {
  TECH_IT: "Tech",
  SEMICONDUCTORS: "Semis",
  ENERGY: "Energy",
  DEFENSE: "Defense",
  AVIATION: "Aviation",
  BANKING: "Banks",
  PHARMA: "Pharma",
  CHEMICALS_PAINTS: "Chemicals",
  AUTO_EV: "Auto",
  METALS_INFRA: "Metals",
  METALS: "Metals",
  FMCG: "FMCG",
  SAFE_HAVEN: "Safe Haven",
  INDEX_ETF: "Index",
  INFRA: "Infra",
};

function sectorName(sec: string): string {
  if (SECTOR_LABEL[sec]) return SECTOR_LABEL[sec];
  return sec
    .split("_")
    .map((w) => w.charAt(0) + w.slice(1).toLowerCase())
    .join(" ");
}

function smoothPath(coords: { x: number; y: number }[]): string {
  if (coords.length < 2) return "";
  let d = `M${coords[0].x.toFixed(1)},${coords[0].y.toFixed(1)}`;
  for (let i = 1; i < coords.length - 1; i++) {
    const mx = (coords[i].x + coords[i + 1].x) / 2;
    const my = (coords[i].y + coords[i + 1].y) / 2;
    d += ` Q${coords[i].x.toFixed(1)},${coords[i].y.toFixed(1)} ${mx.toFixed(1)},${my.toFixed(1)}`;
  }
  const last = coords[coords.length - 1];
  d += ` L${last.x.toFixed(1)},${last.y.toFixed(1)}`;
  return d;
}

export function MarketInternals() {
  const { data, error } = useFeed<InternalsData>("/api/internals");
  const [mkt, setMkt] = useState<"US" | "IN" | "ALL">("US");
  const [activeKey, setActiveKey] = useState<string | null>(null);

  const svgW = 580;
  const svgH = 260;
  const padX = 44;
  const padTop = 30;
  const padBottom = 34;

  const filtered = useMemo(() => {
    if (!data) return [];
    return mkt === "ALL" ? data.rrg : data.rrg.filter((p) => p.market === mkt);
  }, [data, mkt]);

  const bounds = useMemo(() => {
    let maxDx = 1.8;
    let maxDy = 1.8;
    for (const p of filtered) {
      maxDx = Math.max(maxDx, Math.abs(p.rs_ratio - 100));
      maxDy = Math.max(maxDy, Math.abs(p.rs_momentum - 100));
    }
    return { dx: maxDx * 1.32, dy: maxDy * 1.32 };
  }, [filtered]);

  const mapX = (val: number) =>
    padX + ((val - (100 - bounds.dx)) / (2 * bounds.dx)) * (svgW - padX * 2);
  const mapY = (val: number) =>
    svgH - padBottom - ((val - (100 - bounds.dy)) / (2 * bounds.dy)) * (svgH - padTop - padBottom);

  const midX = mapX(100);
  const midY = mapY(100);

  // Greedy collision avoidance for readable sector names.
  const laidOut = useMemo(() => {
    const placed: { x1: number; y1: number; x2: number; y2: number }[] = [];
    return filtered.map((pt) => {
      const cx = mapX(pt.rs_ratio);
      const cy = mapY(pt.rs_momentum);
      const label = `${sectorName(pt.sector)}${mkt === "ALL" ? ` (${pt.market})` : ""}`;
      const w = Math.max(36, label.length * 6.0);
      const h = 13;
      const offsets: [number, number, "start" | "end"][] = [
        [8, 3, "start"],
        [-8, 3, "end"],
        [8, -9, "start"],
        [-8, -9, "end"],
        [8, 14, "start"],
        [-8, 14, "end"],
        [0, -13, "start"],
        [0, 17, "start"],
      ];
      let lx = cx + 8;
      let ly = cy + 3;
      let anchor: "start" | "end" = "start";
      for (const [ox, oy, anc] of offsets) {
        const tx = cx + ox;
        const ty = cy + oy;
        const x1 = anc === "start" ? tx : tx - w;
        const x2 = x1 + w;
        const y1 = ty - h + 2;
        const y2 = ty + 2;
        if (x1 < padX || x2 > svgW - padX + 20 || y1 < padTop + 14 || y2 > svgH - padBottom - 4) {
          continue;
        }
        const clash = placed.some((b) => !(x2 < b.x1 - 3 || x1 > b.x2 + 3 || y2 < b.y1 - 2 || y1 > b.y2 + 2));
        if (!clash) {
          lx = tx;
          ly = ty;
          anchor = anc;
          placed.push({ x1, y1, x2, y2 });
          break;
        }
      }
      return { pt, key: `${pt.market}-${pt.sector}`, label, cx, cy, lx, ly, anchor };
    });
  }, [filtered, mkt, bounds.dx, bounds.dy]);

  const activePoint = laidOut.find((item) => item.key === activeKey)?.pt ?? null;
  const activeTrail = useMemo(() => {
    if (!activePoint || activePoint.tail.length < 2) return [];
    const pts = [...activePoint.tail, { x: activePoint.rs_ratio, y: activePoint.rs_momentum }];
    return pts.map((t) => ({ x: mapX(t.x), y: mapY(t.y) }));
  }, [activePoint, bounds.dx, bounds.dy]);

  const benchLabel = mkt === "IN" ? "NIFTY 50" : mkt === "US" ? "S&P 500 (SPY)" : "Domestic Benchmark";

  return (
    <section className="rounded-xl border border-[#23272f] bg-[#111317] p-4 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex items-center gap-2">
          <Activity className="h-4 w-4 text-[#9aa1ac]" aria-hidden="true" />
          <div>
            <h2 className="text-sm font-semibold text-[#eceef1]">Market Internals &amp; Sector Rotation</h2>
            <p className="text-[11px] text-[#929ba9]">
              Which sectors are outperforming {benchLabel} right now, and whether their momentum is rising or fading.
            </p>
          </div>
        </div>
        {data && (
          <span
            className={`inline-flex items-center gap-1.5 rounded border px-2.5 py-1 text-[10.5px] font-mono tabular-nums ${
              data.risk_posture.label === "DEFENSIVE"
                ? "border-[#e5484d]/40 bg-[#e5484d]/10 text-[#f4a4a7]"
                : data.risk_posture.label === "REDUCED"
                ? "border-[#eab308]/40 bg-[#eab308]/10 text-[#fde047]"
                : "border-[#10b981]/40 bg-[#10b981]/10 text-[#6ee7b7]"
            }`}
          >
            {data.risk_posture.label === "FULL" ? (
              <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            POSTURE: {data.risk_posture.label} ({data.risk_posture.size_multiplier.toFixed(2)}x)
          </span>
        )}
      </div>

      {error && <p className="text-xs text-[#f4a4a7]">Internals unavailable: {error}</p>}

      {data && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
          {/* Left: Market Breadth & Risk Guidance */}
          <div className="lg:col-span-4 space-y-3">
            <div className="grid grid-cols-3 gap-2 text-xs">
              {(
                [
                  ["% > 20 DMA", data.breadth.pct_above_20dma],
                  ["% > 50 DMA", data.breadth.pct_above_50dma],
                  ["% > 200 DMA", data.breadth.pct_above_200dma],
                ] as const
              ).map(([label, val]) => (
                <div key={label} className="rounded-lg border border-[#23272f] bg-[#0e1014] p-2.5">
                  <div className="text-[10px] text-[#929ba9]">{label}</div>
                  <div
                    className={`mt-1 text-base font-mono tabular-nums ${
                      val === null
                        ? "text-[#646b78]"
                        : val >= 60
                        ? "text-[#10b981]"
                        : val <= 35
                        ? "text-[#e5484d]"
                        : "text-[#eceef1]"
                    }`}
                  >
                    {val !== null ? `${val.toFixed(0)}%` : "—"}
                  </div>
                </div>
              ))}
            </div>

            <div className="grid grid-cols-2 gap-2 text-xs">
              <div className="rounded-lg border border-[#23272f] bg-[#0e1014] p-2.5">
                <div className="text-[10px] text-[#929ba9]">Adv / Dec (1D)</div>
                <div className="mt-1 font-mono tabular-nums text-sm">
                  <span className="text-[#10b981]">{data.breadth.advancers}</span>
                  <span className="text-[#646b78]"> / </span>
                  <span className="text-[#e5484d]">{data.breadth.decliners}</span>
                </div>
                <div className="text-[10px] font-mono tabular-nums text-[#646b78]">
                  52W H/L: {data.breadth.near_52w_high} / {data.breadth.near_52w_low}
                </div>
              </div>
              <div className="rounded-lg border border-[#23272f] bg-[#0e1014] p-2.5">
                <div className="text-[10px] text-[#929ba9]">21D Pairwise Corr</div>
                <div className="mt-1 font-mono tabular-nums text-sm text-[#eceef1]">
                  {data.correlation.avg_pairwise_21d !== null ? data.correlation.avg_pairwise_21d.toFixed(2) : "—"}
                </div>
                <div className="text-[10px] font-mono text-[#646b78]">
                  {data.correlation.regime.replace(/_/g, " ")}
                </div>
              </div>
            </div>

            <div className="rounded-lg border border-[#23272f] bg-[#0e1014] p-3 text-[11px] leading-relaxed text-[#9aa1ac]">
              {data.risk_posture.guidance}
            </div>
            <div className="text-[10px] font-mono tabular-nums text-[#646b78]">
              Sample: {data.sample_size} equities · US corr {data.correlation.us_21d?.toFixed(2) ?? "—"} · IN corr{" "}
              {data.correlation.in_21d?.toFixed(2) ?? "—"}
            </div>
          </div>

          {/* Right: Clean, human-readable Sector Rotation Map */}
          <div className="lg:col-span-8 rounded-lg border border-[#23272f] bg-[#0e1014] p-3 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-[#1c2028]">
              <div className="text-[11px] min-w-0">
                {activePoint ? (
                  <span className="text-[#eceef1]">
                    <span className="font-semibold">{sectorName(activePoint.sector)} ({activePoint.market})</span>
                    <span className="mx-1.5 text-[#646b78]">·</span>
                    <span style={{ color: QUAD_META[activePoint.quadrant].color }} className="font-mono text-[10.5px]">
                      {QUAD_META[activePoint.quadrant].label}
                    </span>
                    <span className="text-[#929ba9]"> — {QUAD_META[activePoint.quadrant].hint}</span>
                    <span className="ml-2 font-mono tabular-nums text-[10px] text-[#929ba9]">
                      (Strength {activePoint.rs_ratio.toFixed(1)}, Trend {activePoint.rs_momentum.toFixed(1)})
                    </span>
                  </span>
                ) : (
                  <span className="text-[#929ba9]">
                    Hover any dot or sector pill below to see its recent path <span className="font-mono text-[10px] text-[#646b78]">(○ past → ● today)</span>
                  </span>
                )}
              </div>
              <div className="inline-flex rounded border border-[#23272f] bg-[#111317] p-0.5 text-[10px] font-mono shrink-0">
                {(["US", "IN", "ALL"] as const).map((m) => (
                  <button
                    key={m}
                    type="button"
                    onClick={() => {
                      setMkt(m);
                      setActiveKey(null);
                    }}
                    className={`rounded px-2.5 py-0.5 cursor-pointer transition-colors ${
                      mkt === m ? "bg-[#23272f] text-[#eceef1]" : "text-[#929ba9] hover:text-[#eceef1]"
                    }`}
                  >
                    {m}
                  </button>
                ))}
              </div>
            </div>

            <svg
              viewBox={`0 0 ${svgW} ${svgH}`}
              className="w-full h-64 select-none"
              role="img"
              aria-label="Sector Relative Rotation Graph"
            >
              {/* Subtle quadrant tints */}
              <rect x={midX} y={padTop} width={svgW - padX - midX} height={midY - padTop} fill="#10b981" fillOpacity="0.045" />
              <rect x={padX} y={midY} width={midX - padX} height={svgH - padBottom - midY} fill="#e5484d" fillOpacity="0.045" />
              <rect x={padX} y={padTop} width={svgW - padX * 2} height={svgH - padTop - padBottom} fill="none" stroke="#1f242d" />

              {/* Center crosshairs (100, 100 = matching benchmark) */}
              <line x1={midX} y1={padTop} x2={midX} y2={svgH - padBottom} stroke="#2e3542" strokeDasharray="4 4" />
              <line x1={padX} y1={midY} x2={svgW - padX} y2={midY} stroke="#2e3542" strokeDasharray="4 4" />

              {/* Clear quadrant titles + 1-line meanings */}
              <text x={padX + 8} y={padTop + 14} fill="#cbd5e1" fontSize="9.5" fontWeight="600" fontFamily="sans-serif">
                IMPROVING
              </text>
              <text x={padX + 8} y={padTop + 24} fill="#646b78" fontSize="8" fontFamily="sans-serif">
                Behind, turning up
              </text>

              <text x={svgW - padX - 8} y={padTop + 14} textAnchor="end" fill="#10b981" fontSize="9.5" fontWeight="600" fontFamily="sans-serif">
                LEADING
              </text>
              <text x={svgW - padX - 8} y={padTop + 24} textAnchor="end" fill="#646b78" fontSize="8" fontFamily="sans-serif">
                Outperforming &amp; rising
              </text>

              <text x={padX + 8} y={svgH - padBottom - 16} fill="#e5484d" fontSize="9.5" fontWeight="600" fontFamily="sans-serif">
                LAGGING
              </text>
              <text x={padX + 8} y={svgH - padBottom - 6} fill="#646b78" fontSize="8" fontFamily="sans-serif">
                Trailing &amp; falling
              </text>

              <text x={svgW - padX - 8} y={svgH - padBottom - 16} textAnchor="end" fill="#eab308" fontSize="9.5" fontWeight="600" fontFamily="sans-serif">
                WEAKENING
              </text>
              <text x={svgW - padX - 8} y={svgH - padBottom - 6} textAnchor="end" fill="#646b78" fontSize="8" fontFamily="sans-serif">
                Ahead, losing steam
              </text>

              {/* Plain-English Axis Labels */}
              <text x={svgW / 2} y={svgH - 10} textAnchor="middle" fill="#7c8594" fontSize="9" fontFamily="sans-serif">
                ← Weaker than {benchLabel}     ·     Relative Strength     ·     Stronger than {benchLabel} →
              </text>
              <text
                x={14}
                y={svgH / 2}
                textAnchor="middle"
                fill="#7c8594"
                fontSize="9"
                fontFamily="sans-serif"
                transform={`rotate(-90 14 ${svgH / 2})`}
              >
                ← Falling   Momentum   Rising →
              </text>

              {/* Smooth curved path with hollow start marker when a sector is hovered/selected */}
              {activePoint && activeTrail.length > 1 && (
                <g pointerEvents="none">
                  <path
                    d={smoothPath(activeTrail)}
                    fill="none"
                    stroke={QUAD_META[activePoint.quadrant].color}
                    strokeWidth="2"
                    strokeDasharray="4 3"
                    strokeOpacity="0.8"
                  />
                  <circle
                    cx={activeTrail[0].x}
                    cy={activeTrail[0].y}
                    r="3.5"
                    fill="#0e1014"
                    stroke={QUAD_META[activePoint.quadrant].color}
                    strokeWidth="1.5"
                  />
                </g>
              )}

              {/* Sector Dots & Readable Labels */}
              {laidOut.map(({ pt, key, label, cx, cy, lx, ly, anchor }) => {
                const col = QUAD_META[pt.quadrant].color;
                const isActive = activeKey === key;
                const dimmed = activeKey !== null && !isActive;
                return (
                  <g
                    key={key}
                    opacity={dimmed ? 0.25 : 1}
                    className="cursor-pointer transition-opacity"
                    onMouseEnter={() => setActiveKey(key)}
                    onMouseLeave={() => setActiveKey(null)}
                    onClick={() => setActiveKey((prev) => (prev === key ? null : key))}
                  >
                    <circle cx={cx} cy={cy} r={isActive ? 6.5 : 4.5} fill={col} stroke="#0e1014" strokeWidth="1.4" />
                    <text
                      x={lx}
                      y={ly}
                      textAnchor={anchor}
                      fill={isActive ? "#ffffff" : "#d8dee6"}
                      fontWeight={isActive ? "600" : "400"}
                      fontSize="9.5"
                      fontFamily="sans-serif"
                    >
                      {label}
                    </text>
                  </g>
                );
              })}
            </svg>

            {/* Interactive 4-Column Quadrant Board (clickable chips synced to the map) */}
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2 pt-2 border-t border-[#1c2028]">
              {QUAD_ORDER.map((q) => {
                const meta = QUAD_META[q];
                const items = filtered.filter((p) => p.quadrant === q);
                return (
                  <div key={q} className="space-y-1.5">
                    <div className="flex items-center justify-between text-[10.5px]">
                      <span style={{ color: meta.color }} className="font-semibold">
                        {meta.label}
                      </span>
                      <span className="font-mono text-[#646b78]">{items.length}</span>
                    </div>
                    <div className="flex flex-wrap gap-1">
                      {items.length ? (
                        items.map((item) => {
                          const k = `${item.market}-${item.sector}`;
                          const isAct = activeKey === k;
                          return (
                            <button
                              key={k}
                              type="button"
                              onMouseEnter={() => setActiveKey(k)}
                              onMouseLeave={() => setActiveKey(null)}
                              onClick={() => setActiveKey((prev) => (prev === k ? null : k))}
                              className={`rounded border px-1.5 py-0.5 text-[10px] cursor-pointer transition-colors ${
                                isAct
                                  ? `${meta.bg} text-[#ffffff]`
                                  : "border-[#23272f] bg-[#14171d] text-[#cbd5e1] hover:border-[#384152]"
                              }`}
                            >
                              {sectorName(item.sector)}
                              {mkt === "ALL" ? ` · ${item.market}` : ""}
                            </button>
                          );
                        })
                      ) : (
                        <span className="text-[10px] text-[#646b78]">None</span>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
