"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { AlertCircle, ArrowUpRight, Zap } from "lucide-react";
import {
  API_BASE,
  apiGet,
  type BellwetherShock,
  type MarketQuote,
  type SectorPulse,
  type TradeSignal,
  type VerifiedEvent,
} from "@/lib/api";
import { Globe3D } from "@/components/Globe3D";
import { HatchedBandChart, type BandPoint } from "@/components/HatchedBandChart";
import { LayeredEventCard } from "@/components/LayeredEventCard";
import { SignalPill } from "@/components/Badges";

interface OverviewData {
  sessions: {
    india: { local_time: string; phase: string; is_live: boolean };
    us: { local_time: string; phase: string; is_live: boolean };
  };
  regime: string;
  middle_east_risk_score: number;
  last_refresh_utc: string | null;
  benchmarks: MarketQuote[];
  top_signals: TradeSignal[];
  shocks: BellwetherShock[];
  events: VerifiedEvent[];
  sectors: SectorPulse[];
  open_ipos_count: number;
  official_telemetry?: {
    fred: { series_id: string; label: string; value: number; delta: number; unit: string; as_of_date: string }[];
    eia: { series_id: string; label: string; value: number; delta: number; change_pct?: number; unit: string; as_of_date: string }[];
    firms: {
      enabled: boolean;
      status?: string;
      total_detections: number;
      high_frp_count: number;
      zones: Record<string, number>;
      hotspots?: { lat: number; lon: number; frp_mw: number; zone: string }[];
    };
  };
  integrations: {
    gemini_enabled: boolean;
    fred_enabled?: boolean;
    eia_enabled?: boolean;
    nasa_firms_enabled?: boolean;
    discord_enabled: boolean;
    smtp_enabled: boolean;
  };
}

export default function CommandCenterPage() {
  const [data, setData] = useState<OverviewData | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let mounted = true;
    const load = async () => {
      try {
        const res = await apiGet<OverviewData>("/api/overview");
        if (mounted) {
          setData(res);
          setError("");
        }
      } catch (e) {
        if (mounted) setError(e instanceof Error ? e.message : "Backend offline");
      }
    };
    load();
    window.addEventListener("bloomlite-refresh", load);
    const id = setInterval(load, 30000);
    return () => {
      mounted = false;
      window.removeEventListener("bloomlite-refresh", load);
      clearInterval(id);
    };
  }, []);

  const bandData: BandPoint[] = useMemo(() => {
    if (!data) return [];
    return data.top_signals.filter((s) => s.action !== "INSUFFICIENT_DATA").slice(0, 7).map((s) => ({
      label: s.symbol.replace(".NS", ""),
      upper: s.expected_range_pct[1],
      lower: s.expected_range_pct[0],
    }));
  }, [data]);

  const activeChokepoints = useMemo(() => {
    if (!data) return [];
    const set = new Set<string>();
    data.events.filter((e) => e.provenance.status === "VERIFIED").forEach((e) => e.chokepoints.forEach((cp) => set.add(cp)));
    return Array.from(set);
  }, [data]);

  if (error) {
    return (
      <div className="terminal-panel p-6 max-w-lg mx-auto mt-12 space-y-2">
        <div className="flex items-center gap-2 text-[#f87171] font-medium text-sm">
          <AlertCircle className="h-4 w-4" /> Backend API unreachable
        </div>
        <p className="text-xs text-[#9aa1ac]">{error}</p>
        <p className="text-xs text-[#929ba9]">
          Run <code className="font-mono text-[#eceef1]">.\scripts\dev.ps1</code> in <code className="font-mono">d:\BloomLite</code>.
        </p>
      </div>
    );
  }

  if (!data) {
    return (
      <div className="min-h-[60vh] flex items-center justify-center text-xs font-mono text-[#929ba9]">
        Loading market telemetry...
      </div>
    );
  }

  const regimeColor =
    data.regime === "CRISIS" ? "text-[#f87171] border-[#e5484d]/30 bg-[#e5484d]/10" :
    data.regime === "ELEVATED" ? "text-[#eab308] border-[#eab308]/30 bg-[#eab308]/10" :
    "text-[#10b981] border-[#10b981]/30 bg-[#10b981]/10";

  return (
    <div className="space-y-5">
      {/* Quiet top summary strip */}
      <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-[#1c2027]">
        <div className="flex flex-wrap items-center gap-3 text-xs text-[#9aa1ac]">
          <span className={`rounded border px-2 py-0.5 font-mono text-[10.5px] font-semibold ${regimeColor}`}>
            {data.regime} REGIME
          </span>
          <span className="tabular-nums">
            IN <span className="text-[#eceef1]">{data.sessions.india.local_time}</span>{" "}
            <span className="text-[#929ba9]">({data.sessions.india.phase.replace(/_/g, " ")})</span>
          </span>
          <span className="text-[#2a2f3a]">|</span>
          <span className="tabular-nums">
            US <span className="text-[#eceef1]">{data.sessions.us.local_time}</span>{" "}
            <span className="text-[#929ba9]">({data.sessions.us.phase.replace(/_/g, " ")})</span>
          </span>
        </div>

        <div className="flex items-center gap-4 text-xs tabular-nums text-[#9aa1ac]">
          <span>
            ME Risk <span className="text-[#eceef1] font-mono font-semibold">{data.middle_east_risk_score.toFixed(0)}/100</span>
          </span>
          <span>
            Shocks <span className="text-[#eceef1] font-mono font-semibold">{data.shocks.length}</span>
          </span>
          <Link href="/ipos" className="hover:text-[#eceef1]">
            IPO Stress Lab
          </Link>
        </div>
      </div>

      {data.integrations.fred_enabled && data.official_telemetry?.fred.length !== 4 && (
        <p role="status" className="text-xs text-[#eab308]">FRED · DEGRADED · Some series are unavailable</p>
      )}
      {data.integrations.eia_enabled && data.official_telemetry?.eia.length !== 3 && (
        <p role="status" className="text-xs text-[#eab308]">EIA · DEGRADED · Some series are unavailable</p>
      )}
      {/* Official Government Macro & Satellite Strip (FRED / EIA / NASA FIRMS) */}
      {data.official_telemetry &&
        (data.official_telemetry.fred.length > 0 ||
          data.official_telemetry.eia.length > 0 ||
          data.official_telemetry.firms.enabled) && (
          <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-2.5 tabular-nums">
            {data.official_telemetry.fred.map((m) => (
              <div key={m.series_id} className="terminal-panel px-3 py-2.5">
                <div className="text-[9.5px] font-mono uppercase text-[#929ba9] truncate">FRED · {m.series_id}</div>
                <div className="text-[14px] font-mono font-semibold text-[#eceef1] mt-0.5">
                  {m.value.toFixed(2)}{m.unit === "%" ? "%" : ""}
                </div>
                <div className={`text-[10px] font-mono ${m.delta >= 0 ? "text-[#eab308]" : "text-[#10b981]"}`}>
                  {m.delta >= 0 ? "+" : ""}{m.delta.toFixed(2)} · {m.as_of_date.slice(5)}
                </div>
              </div>
            ))}
            {data.official_telemetry.eia.map((e) => (
              <div key={e.series_id} className="terminal-panel px-3 py-2.5">
                <div className="text-[9.5px] font-mono uppercase text-[#929ba9] truncate">EIA · {e.series_id}</div>
                <div className="text-[14px] font-mono font-semibold text-[#eceef1] mt-0.5">
                  {e.value.toFixed(2)} <span className="text-[9.5px] text-[#929ba9]">{e.unit}</span>
                </div>
                <div className={`text-[10px] font-mono ${(e.delta ?? 0) >= 0 ? "text-[#10b981]" : "text-[#f87171]"}`}>
                  {e.delta >= 0 ? "+" : ""}{e.delta.toFixed(2)} · {e.as_of_date.slice(5)}
                </div>
              </div>
            ))}
            {data.official_telemetry.firms.enabled && (
              <Link href="/gods-eye" className="terminal-panel px-3 py-2.5 hover:border-[#404856] transition-colors">
                <div className="text-[9.5px] font-mono uppercase text-[#929ba9]">NASA FIRMS · ME</div>
                <div className="text-[14px] font-mono font-semibold text-[#eceef1] mt-0.5">
                  {data.official_telemetry.firms.status === "VERIFIED"
                    ? `${data.official_telemetry.firms.total_detections} / 24h`
                    : <span className="text-xs text-[#eab308]">{data.official_telemetry.firms.status ?? "DEGRADED"}</span>}
                </div>
                <div className="text-[10px] font-mono text-[#eab308]">
                  {data.official_telemetry.firms.status === "VERIFIED" && `${data.official_telemetry.firms.high_frp_count} high-heat`}
                </div>
              </Link>
            )}
          </div>
        )}

      {/* Row 1: Benchmarks Table (Left) + Interactive Three.js 3D Globe (Right) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <section className="lg:col-span-7 terminal-panel overflow-hidden flex flex-col">
          <div className="px-4 py-3 border-b border-[#23272f] flex items-center justify-between">
            <h1 className="text-[13px] font-semibold text-[#eceef1]">Global Benchmarks &amp; Macro</h1>
            <span className="text-[10.5px] font-mono text-[#929ba9]">Yahoo · daily bars</span>
          </div>
          <div className="overflow-x-auto flex-1">
            <table className="w-full text-[12.5px] tabular-nums">
              <thead className="text-[10.5px] uppercase tracking-wider text-[#929ba9] border-b border-[#1c2027]">
                <tr>
                  <th className="text-left font-medium px-4 py-2">Instrument</th>
                  <th className="text-left font-medium px-2 py-2 hidden sm:table-cell">Market</th>
                  <th className="text-right font-medium px-2 py-2">Last</th>
                  <th className="text-right font-medium px-2 py-2">Change</th>
                  <th className="text-right font-medium px-4 py-2 hidden sm:table-cell">RVOL</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1a1e25]">
                {data.benchmarks.map((q) => {
                  const pos = q.change_pct >= 0;
                  return (
                    <tr key={q.symbol} className="hover:bg-[#171a20] transition-colors">
                      <td className="px-4 py-2.5">
                        <Link href={`/stock/${encodeURIComponent(q.symbol)}`} className="block group">
                          <span className="font-mono font-medium text-[#eceef1] group-hover:underline">{q.symbol}</span>
                          <span className="text-[#929ba9] text-[11.5px] ml-2 hidden md:inline">{q.name}</span>
                          <span className="block text-[10px] font-mono text-[#9aa1ac]">{q.provenance.freshness_label} · {q.provenance.status}</span>
                        </Link>
                      </td>
                      <td className="px-2 py-2.5 text-[11px] font-mono text-[#929ba9] hidden sm:table-cell">{q.market}</td>
                      <td className="px-2 py-2.5 text-right font-mono text-[#eceef1]">{q.price.toLocaleString()}</td>
                      <td className={`px-2 py-2.5 text-right font-mono font-medium ${pos ? "text-[#10b981]" : "text-[#f87171]"}`}>
                        {pos ? "+" : ""}{q.change_pct.toFixed(2)}%
                      </td>
                      <td className="px-4 py-2.5 text-right font-mono text-[#9aa1ac] hidden sm:table-cell">{q.rvol.toFixed(1)}x</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>

        <section className="lg:col-span-5 terminal-panel p-4 flex flex-col justify-between min-h-[340px]">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h2 className="text-[13px] font-semibold text-[#eceef1]">Geopolitical Trade Network</h2>
              <p className="text-[11px] text-[#929ba9]">Drag to rotate · Chokepoint overlays</p>
            </div>
            <Link href="/gods-eye" className="text-[11px] text-[#9aa1ac] hover:text-[#eceef1] inline-flex items-center gap-0.5">
              Simulator <ArrowUpRight className="h-3 w-3" />
            </Link>
          </div>

          <Globe3D
            className="w-full h-[280px] my-1"
            activeChokepointIds={activeChokepoints}
            riskScore={data.middle_east_risk_score}
            hotspots={data.official_telemetry?.firms?.hotspots || []}
          />

          <div className="flex flex-wrap items-center gap-1.5 pt-2 border-t border-[#1c2027]">
            {[
              ["STRAIT_OF_HORMUZ", "Hormuz"],
              ["RED_SEA_BAB_EL_MANDEB", "Red Sea"],
              ["SUEZ_CANAL", "Suez"],
              ["TAIWAN_STRAIT", "Taiwan"],
              ["STRAIT_OF_MALACCA", "Malacca"],
            ].map(([id, label]) => {
              const hot = activeChokepoints.includes(id);
              return (
                <Link
                  key={id}
                  href="/gods-eye"
                  className={`inline-flex items-center gap-1.5 rounded border px-2 py-0.5 text-[10.5px] font-mono transition-colors ${
                    hot
                      ? "border-[#e5484d]/35 bg-[#e5484d]/10 text-[#f28b8f]"
                      : "border-[#23272f] bg-[#171a20] text-[#9aa1ac] hover:text-[#eceef1]"
                  }`}
                >
                  <span className={`h-1.5 w-1.5 rounded-full ${hot ? "bg-[#e5484d]" : "bg-[#646b78]"}`} />
                  {label}
                </Link>
              );
            })}
          </div>
        </section>
      </div>

      {/* Row 2: Corridor + Verified Feed (Left) | Signals + Shocks + Sectors (Right) */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
        <div className="xl:col-span-7 space-y-4">
          <section className="terminal-panel p-4">
            <div className="flex items-center justify-between mb-2">
              <h2 className="text-[13px] font-semibold text-[#eceef1]">Projected Impact Corridor (p10 / p90)</h2>
              <Link href="/signals" className="text-[11px] text-[#9aa1ac] hover:text-[#eceef1] inline-flex items-center gap-0.5">
                All signals <ArrowUpRight className="h-3 w-3" />
              </Link>
            </div>
            {!bandData.length && <p className="text-xs text-[#eab308]">Insufficient verified data for projections.</p>}
            <HatchedBandChart data={bandData} unit="%" subtitle="Click any node to inspect upside (p90) and downside (p10) band" />
          </section>

          <section className="terminal-panel overflow-hidden">
            <div className="px-4 py-3 border-b border-[#23272f] flex items-center justify-between">
              <h2 className="text-[13px] font-semibold text-[#eceef1]">News &amp; Filings</h2>
              <span className="text-[10.5px] font-mono text-[#929ba9]">
                {data.integrations.gemini_enabled ? "Gemini + Verifier" : "Deterministic Firewall"}
              </span>
            </div>
            <div>
              {!data.events.length && <p className="p-4 text-xs text-[#eab308]">DEGRADED · No current news available</p>}
              {data.events.slice(0, 6).map((ev) => (
                <LayeredEventCard key={ev.event_id} event={ev} />
              ))}
            </div>
          </section>
        </div>

        <aside className="xl:col-span-5 space-y-4">
          {/* Compact actionable signals table */}
          <section className="terminal-panel overflow-hidden">
            <div className="px-4 py-3 border-b border-[#23272f] flex items-center justify-between">
              <h2 className="text-[13px] font-semibold text-[#eceef1]">Top Research Signals</h2>
              <Link href="/signals" className="text-[11px] text-[#9aa1ac] hover:text-[#eceef1] inline-flex items-center gap-0.5">
                Board <ArrowUpRight className="h-3 w-3" />
              </Link>
            </div>
            <table className="w-full text-[12px] tabular-nums">
              <thead className="text-[10px] uppercase tracking-wider text-[#929ba9] border-b border-[#1c2027]">
                <tr>
                  <th className="text-left font-medium px-4 py-2">Symbol</th>
                  <th className="text-left font-medium px-2 py-2">Signal</th>
                  <th className="text-right font-medium px-4 py-2">Stop</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1a1e25]">
                {data.top_signals.slice(0, 6).map((s) => (
                  <tr key={s.signal_id} className="hover:bg-[#171a20] transition-colors">
                    <td className="px-4 py-2.5">
                      <Link href={`/stock/${encodeURIComponent(s.symbol)}`} className="font-mono font-medium text-[#eceef1] hover:underline">
                        {s.symbol}
                      </Link>
                    </td>
                    <td className="px-2 py-2.5"><SignalPill signal={s} /></td>
                    <td className="px-4 py-2.5 text-right font-mono text-[#9aa1ac]">
                      {s.invalidation_price ? s.invalidation_price.toLocaleString() : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>

          {/* Active bellwether shocks */}
          {data.shocks.length > 0 && (
            <section className="terminal-panel overflow-hidden">
              <div className="px-4 py-3 border-b border-[#23272f] flex items-center justify-between">
                <h2 className="text-[13px] font-semibold text-[#eceef1] flex items-center gap-1.5">
                  <Zap className="h-3.5 w-3.5 text-[#eab308]" /> Bellwether Shocks
                </h2>
                <span className="text-[10.5px] font-mono text-[#929ba9]">{data.shocks.length} active</span>
              </div>
              <div className="divide-y divide-[#1a1e25]">
                {data.shocks.slice(0, 2).map((sh) => (
                  <div key={sh.shock_id} className="p-4 space-y-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <Link href={`/stock/${encodeURIComponent(sh.symbol)}`} className="font-mono font-semibold text-[13px] text-[#eceef1] hover:underline">
                        {sh.symbol} <span className="text-[#929ba9] font-sans font-normal text-xs">{sh.company_name}</span>
                      </Link>
                      <span className={`font-mono text-xs font-semibold tabular-nums ${sh.direction === "SURGE" ? "text-[#10b981]" : "text-[#f87171]"}`}>
                        {sh.change_pct >= 0 ? "+" : ""}{sh.change_pct.toFixed(2)}%
                      </span>
                    </div>
                    {sh.chart_url && (
                      <img
                        src={`${API_BASE}${sh.chart_url}`}
                        alt={`${sh.symbol} shock chart`}
                        className="w-full h-auto object-contain rounded border border-[#23272f]"
                      />
                    )}
                    <p className="text-[11.5px] text-[#9aa1ac] leading-relaxed">{sh.eli10_explanation}</p>
                    <div className="flex flex-wrap gap-1.5">
                      {sh.domino_impacts.slice(0, 3).map((d) => (
                        <Link
                          key={d.symbol}
                          href={`/stock/${encodeURIComponent(d.symbol)}`}
                          className="rounded border border-[#23272f] bg-[#0a0b0d] px-2 py-0.5 text-[10.5px] font-mono hover:border-[#404856]"
                        >
                          {d.symbol}{" "}
                          <span className={d.estimated_ripple_pct >= 0 ? "text-[#10b981]" : "text-[#f87171]"}>
                            {d.estimated_ripple_pct >= 0 ? "+" : ""}{d.estimated_ripple_pct.toFixed(1)}%
                          </span>
                        </Link>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* Sector Pulse */}
          <section className="terminal-panel overflow-hidden">
            <div className="px-4 py-3 border-b border-[#23272f]">
              <h2 className="text-[13px] font-semibold text-[#eceef1]">Sector Rotation</h2>
            </div>
            <div className="grid grid-cols-2 divide-x divide-y divide-[#1a1e25]">
              {data.sectors.map((sec) => (
                <div key={`${sec.market}-${sec.sector_id}`} className="px-3.5 py-2.5 flex items-center justify-between gap-2">
                  <div className="min-w-0">
                    <div className="text-[11.5px] text-[#eceef1] truncate">{sec.sector_name}</div>
                    <div className="text-[10px] font-mono text-[#929ba9]">{sec.market} · {sec.rotation_state}</div>
                  </div>
                  <span className={`font-mono text-[11.5px] font-medium tabular-nums shrink-0 ${sec.change_pct >= 0 ? "text-[#10b981]" : "text-[#f87171]"}`}>
                    {sec.change_pct >= 0 ? "+" : ""}{sec.change_pct.toFixed(2)}%
                  </span>
                </div>
              ))}
            </div>
          </section>
        </aside>
      </div>
    </div>
  );
}
