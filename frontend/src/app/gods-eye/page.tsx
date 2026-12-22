"use client";

import { useState } from "react";
import { useFeed } from "@/lib/useFeed";
import Link from "next/link";
import { Anchor, Play } from "lucide-react";
import { apiPost, type ImpactBand, type SectorPulse, type VerifiedEvent } from "@/lib/api";
import { LayeredEventCard } from "@/components/LayeredEventCard";
import { Globe3D } from "@/components/Globe3D";

interface GodsEyeData {
  regime: string;
  middle_east_risk_score: number;
  official_telemetry?: {
    firms?: {
      enabled: boolean;
      status?: string;
      total_detections: number;
      high_frp_count: number;
      hotspots?: { lat: number; lon: number; frp_mw: number; zone: string }[];
    };
  };
  chokepoints: {
    node_id: string;
    name: string;
    region: string;
    lat: number;
    lon: number;
    daily_oil_share_pct: number;
    description: string;
    active_events: number;
  }[];
  events: VerifiedEvent[];
  sectors: SectorPulse[];
}

const SCENARIOS = [
  { key: "HORMUZ_CRISIS", label: "Hormuz Oil Shock" },
  { key: "RED_SEA_FREIGHT", label: "Red Sea Reroute" },
  { key: "TAIWAN_SEMI_SHOCK", label: "Taiwan Semi Halt" },
  { key: "FED_HAWKISH_SURPRISE", label: "Fed Hawkish Shock" },
];

export default function GodsEyePage() {
  const [simResult, setSimResult] = useState<{ top_positive: ImpactBand[]; top_negative: ImpactBand[] } | null>(null);
  const [simming, setSimming] = useState("");

  const { data, error } = useFeed<GodsEyeData>("/api/gods-eye");

  async function runScenario(key: string) {
    setSimming(key);
    try {
      const res = await apiPost<{ top_positive: ImpactBand[]; top_negative: ImpactBand[] }>(
        `/api/events/simulate-shock?scenario=${encodeURIComponent(key)}`
      );
      setSimResult(res);

    } finally {
      setSimming("");
    }
  }

  if (error) return <p role="alert">{error}</p>;
  if (!data) return <div className="text-xs font-mono text-[#929ba9] py-16 text-center">Loading geopolitical graph...</div>;

  const activeIds = data.chokepoints.filter((c) => c.active_events > 0).map((c) => c.node_id);

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <div className="lg:col-span-6 terminal-panel p-5 flex flex-col justify-between gap-4">
          <div className="space-y-1">
            <div className="text-[10.5px] font-mono uppercase tracking-wider text-[#929ba9]">Geopolitical Contagion Engine</div>
            <h1 className="text-xl font-semibold text-[#eceef1]">Global Chokepoints &amp; Scenario Stress</h1>
            <p className="text-[12.5px] text-[#9aa1ac]">
              2-hop propagation from maritime chokepoints through crude, freight, FX, and defense into India &amp; US stock impact bands.
            </p>
          </div>

          <div className="flex items-end gap-6 pt-3 border-t border-[#1c2027] tabular-nums">
            <div>
              <div className="text-[10px] uppercase tracking-wider text-[#929ba9]">Middle East Risk</div>
              <div className="text-3xl font-mono font-semibold text-[#eceef1]">
                {data.middle_east_risk_score.toFixed(0)}<span className="text-sm text-[#929ba9]">/100</span>
              </div>
            </div>
            <div>
              <div className="text-[10px] uppercase tracking-wider text-[#929ba9]">Regime</div>
              <div className={`text-sm font-mono font-semibold ${data.regime === "CRISIS" ? "text-[#f87171]" : "text-[#eab308]"}`}>
                {data.regime}
              </div>
            </div>
          </div>

          <div className="space-y-2 pt-2 border-t border-[#1c2027]">
            <div className="text-[11px] font-medium text-[#9aa1ac]">Run stress scenario · SYNTHETIC_FIXTURE</div>
            <div className="flex flex-wrap gap-2">
              {SCENARIOS.map((sc) => (
                <button
                  key={sc.key}
                  onClick={() => runScenario(sc.key)}
                  disabled={Boolean(simming)}
                  className="inline-flex items-center gap-1.5 rounded-md border border-[#2a2f3a] bg-[#171a20] hover:border-[#525b6d] hover:text-white px-3 py-1.5 text-xs text-[#eceef1] transition-colors cursor-pointer disabled:opacity-50"
                >
                  <Play className="h-3 w-3 text-[#9aa1ac]" /> {simming === sc.key ? "Running..." : sc.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="lg:col-span-6 terminal-panel p-4">
          {data.official_telemetry?.firms?.enabled && data.official_telemetry.firms.status !== "VERIFIED" && (
            <p className="text-xs text-[#eab308]">NASA FIRMS · {data.official_telemetry.firms.status ?? "DEGRADED"}</p>
          )}
          <Globe3D
            className="w-full h-[340px]"
            activeChokepointIds={activeIds}
            riskScore={data.middle_east_risk_score}
            hotspots={data.official_telemetry?.firms?.hotspots || []}
            defaultMode="2d"
          />
        </div>
      </div>

      {simResult && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="terminal-panel p-4 space-y-2">
            <div className="text-[11px] font-mono uppercase tracking-wider text-[#10b981]">Projected Tailwinds</div>
            {simResult.top_positive.map((b) => (
              <Link key={b.symbol} href={`/stock/${encodeURIComponent(b.symbol)}`} className="block py-1.5 border-t border-[#1a1e25] text-xs hover:bg-[#171a20] px-1">
                <div className="flex justify-between font-mono tabular-nums">
                  <span className="text-[#eceef1]">{b.symbol}</span>
                  <span className="text-[#10b981]">+{b.p50_pct.toFixed(1)}% ({b.p10_pct.toFixed(1)}%..+{b.p90_pct.toFixed(1)}%)</span>
                </div>
                <div className="text-[10.5px] text-[#929ba9]">{b.causal_path.join(" → ")}</div>
              </Link>
            ))}
          </div>
          <div className="terminal-panel p-4 space-y-2">
            <div className="text-[11px] font-mono uppercase tracking-wider text-[#f87171]">Projected Headwinds</div>
            {simResult.top_negative.map((b) => (
              <Link key={b.symbol} href={`/stock/${encodeURIComponent(b.symbol)}`} className="block py-1.5 border-t border-[#1a1e25] text-xs hover:bg-[#171a20] px-1">
                <div className="flex justify-between font-mono tabular-nums">
                  <span className="text-[#eceef1]">{b.symbol}</span>
                  <span className="text-[#f87171]">{b.p50_pct.toFixed(1)}% ({b.p10_pct.toFixed(1)}%..{b.p90_pct.toFixed(1)}%)</span>
                </div>
                <div className="text-[10.5px] text-[#929ba9]">{b.causal_path.join(" → ")}</div>
              </Link>
            ))}
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
        {data.chokepoints.map((cp) => (
          <div key={cp.node_id} className="terminal-panel p-4 space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[#eceef1]">
                <Anchor className="h-3.5 w-3.5 text-[#9aa1ac]" /> {cp.name}
              </span>
              <span className={`font-mono text-[10px] px-1.5 py-0.5 rounded border ${cp.active_events > 0 ? "border-[#e5484d]/35 text-[#f87171] bg-[#e5484d]/10" : "border-[#23272f] text-[#929ba9]"}`}>
                {cp.active_events} active
              </span>
            </div>
            <div className="text-[11px] font-mono text-[#929ba9]">
              {cp.region} · {cp.daily_oil_share_pct > 0 ? `${cp.daily_oil_share_pct}% global oil` : "trade / semi lane"}
            </div>
            <p className="text-[12px] text-[#9aa1ac] leading-relaxed">{cp.description}</p>
          </div>
        ))}
      </div>

      <section className="terminal-panel overflow-hidden">
        <div className="px-4 py-3 border-b border-[#23272f]">
          <h2 className="text-[13px] font-semibold text-[#eceef1]">Active Geopolitical &amp; Market Events</h2>
        </div>
        {data.events.slice(0, 12).map((ev) => (
          <LayeredEventCard key={ev.event_id} event={ev} />
        ))}
      </section>
    </div>
  );
}
