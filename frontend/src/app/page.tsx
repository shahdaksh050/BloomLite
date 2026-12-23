"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { AlertCircle, ArrowUpRight, ChevronDown, ChevronUp, LineChart, Zap } from "lucide-react";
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
import { MarketContext, type MarketTelemetry } from "@/components/MarketContext";
import { TodaysPlaybook } from "@/components/TodaysPlaybook";
import { MarketInternals } from "@/components/MarketInternals";
import { ResearchCalendar } from "@/components/ResearchCalendar";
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
  official_telemetry?: MarketTelemetry & {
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
  const [newsFilter, setNewsFilter] = useState<"ALL" | "VERIFIED" | "GEO" | "MACRO">("ALL");
  const [showAllNews, setShowAllNews] = useState(false);
  const [expandedShock, setExpandedShock] = useState<string | null>(null);
  const [sectorMarket, setSectorMarket] = useState<"ALL" | "IN" | "US">("ALL");
  const [showAllMacro, setShowAllMacro] = useState(false);
  const [showAllBenchmarks, setShowAllBenchmarks] = useState(false);
  const [showAllSectors, setShowAllSectors] = useState(false);

  useEffect(() => {
    let mounted = true;
    let latest = 0;
    const load = async () => {
      const request = ++latest;
      try {
        const res = await apiGet<OverviewData>("/api/overview");
        if (mounted && request === latest) {
          setData(res);
          setError("");
        }
      } catch (e) {
        if (mounted && request === latest) setError(e instanceof Error ? e.message : "Backend offline");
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

  const filteredEvents = useMemo(() => {
    if (!data) return [];
    return data.events.filter((ev) => {
      if (newsFilter === "VERIFIED") return ev.provenance.status === "VERIFIED";
      if (newsFilter === "GEO") return ev.category === "GEOPOLITICS";
      if (newsFilter === "MACRO") return ev.category === "MACRO" || ev.category === "COMMODITY" || ev.category === "REGULATORY";
      return true;
    });
  }, [data, newsFilter]);

  const visibleEvents = showAllNews ? filteredEvents.slice(0, 12) : filteredEvents.slice(0, 4);

  const visibleBenchmarks = useMemo(() => {
    if (!data) return [];
    return showAllBenchmarks ? data.benchmarks : data.benchmarks.slice(0, 6);
  }, [data, showAllBenchmarks]);

  const allBenchmarksUniform = useMemo(() => {
    if (!data || !data.benchmarks.length) return false;
    return data.benchmarks.every(
      (q) => q.provenance.freshness_label === "EOD" && q.provenance.status === "VERIFIED"
    );
  }, [data]);

  const visibleSectors = useMemo(() => {
    if (!data) return [];
    return data.sectors.filter((sec) => sectorMarket === "ALL" || sec.market === sectorMarket);
  }, [data, sectorMarket]);

  const sectorHighlights = useMemo(() => {
    if (!data) return { leaders: [] as SectorPulse[], laggards: [] as SectorPulse[] };
    const sorted = [...data.sectors].sort((a, b) => b.change_pct - a.change_pct);
    return { leaders: sorted.slice(0, 3), laggards: sorted.slice(-3).reverse() };
  }, [data]);

  const maxSectorAbs = useMemo(() => {
    return Math.max(0.5, ...visibleSectors.map((s) => Math.abs(s.change_pct)));
  }, [visibleSectors]);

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

      <MarketContext telemetry={data.official_telemetry} />

      <TodaysPlaybook />
      <MarketInternals />
      <ResearchCalendar />

      {data.integrations.fred_enabled && data.official_telemetry?.fred.length !== 7 && (
        <p role="status" className="text-xs text-[#eab308]">FRED · DEGRADED · Some series are unavailable</p>
      )}
      {data.integrations.eia_enabled && data.official_telemetry?.eia.length !== 3 && (
        <p role="status" className="text-xs text-[#eab308]">EIA · DEGRADED · Some series are unavailable</p>
      )}
      {/* Compact Macro & Satellite Summary Bar (expand full 8-tile strip on demand) */}
      {data.official_telemetry &&
        (data.official_telemetry.fred.length > 0 ||
          data.official_telemetry.eia.length > 0 ||
          data.official_telemetry.firms.enabled) && (() => {
          const us10y = data.official_telemetry.fred.find((m) => m.series_id === "DGS10");
          const brent = data.official_telemetry.eia.find((e) => e.series_id === "RBRTE");
          const firms = data.official_telemetry.firms;
          return (
            <div className="space-y-2.5 tabular-nums">
              <div className="terminal-panel px-4 py-2.5 flex flex-wrap items-center justify-between gap-3 text-xs">
                <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5 text-[#9aa1ac]">
                  {us10y && (
                    <span>
                      US 10Y Rate{" "}
                      <span className="font-mono font-semibold text-[#eceef1]">{us10y.value.toFixed(2)}%</span>
                    </span>
                  )}
                  {brent && (
                    <span>
                      Brent Crude{" "}
                      <span className="font-mono font-semibold text-[#eceef1]">${brent.value.toFixed(2)}</span>
                    </span>
                  )}
                  {firms.enabled && (
                    <span>
                      Middle East Heat Signals{" "}
                      <span className="font-mono font-semibold text-[#eceef1]">
                        {firms.status === "VERIFIED" ? `${firms.total_detections} / 24h` : firms.status ?? "DEGRADED"}
                      </span>
                    </span>
                  )}
                </div>
                <button
                  type="button"
                  aria-expanded={showAllMacro}
                  onClick={() => setShowAllMacro((v) => !v)}
                  className="inline-flex items-center gap-1 text-[11px] font-medium text-[#9aa1ac] hover:text-[#eceef1] transition-colors cursor-pointer"
                >
                  {showAllMacro ? "Hide macro details" : "All macro & satellite data"}
                  {showAllMacro ? <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" /> : <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />}
                </button>
              </div>

              {showAllMacro && (
                <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-2.5">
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
                  {firms.enabled && (
                    <Link href="/gods-eye" className="terminal-panel px-3 py-2.5 hover:border-[#404856] transition-colors">
                      <div className="text-[9.5px] font-mono uppercase text-[#929ba9]">NASA FIRMS · ME</div>
                      <div className="text-[14px] font-mono font-semibold text-[#eceef1] mt-0.5">
                        {firms.status === "VERIFIED"
                          ? `${firms.total_detections} / 24h`
                          : <span className="text-xs text-[#eab308]">{firms.status ?? "DEGRADED"}</span>}
                      </div>
                      <div className="text-[10px] font-mono text-[#eab308]">
                        {firms.status === "VERIFIED" && `${firms.high_frp_count} high-heat`}
                      </div>
                    </Link>
                  )}
                </div>
              )}
            </div>
          );
        })()}

      {/* Row 1: Key Markets (Left) + Interactive Three.js 3D Globe (Right) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-stretch">
        <section className="lg:col-span-7 terminal-panel overflow-hidden flex flex-col">
          <div className="px-4 py-3 border-b border-[#23272f] flex items-center justify-between gap-2">
            <h1 className="text-[13px] font-semibold text-[#eceef1]">Key Markets</h1>
            <span className="text-[10.5px] font-mono text-[#929ba9]">
              {allBenchmarksUniform ? "Yahoo daily · EOD VERIFIED" : "Yahoo daily bars"}
            </span>
          </div>
          <div className="overflow-x-auto flex-1">
            <table className="w-full text-[13px] tabular-nums">
              <thead className="text-[10px] uppercase tracking-wider text-[#929ba9] border-b border-[#1c2027]">
                <tr>
                  <th className="text-left font-medium px-4 py-2">Market</th>
                  <th className="text-right font-medium px-3 py-2">Price</th>
                  <th className="text-right font-medium px-4 py-2">Change</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1a1e25]">
                {visibleBenchmarks.map((q) => {
                  const pos = q.change_pct >= 0;
                  const abnormal = q.provenance.status !== "VERIFIED" || q.provenance.freshness_label !== "EOD";
                  return (
                    <tr key={q.symbol} className="hover:bg-[#171a20] transition-colors">
                      <td className="px-4 py-3">
                        <Link href={`/stock/${encodeURIComponent(q.symbol)}`} className="block group">
                          <span className="font-medium text-[#eceef1] group-hover:underline">{q.name}</span>
                          <span className="block text-[10.5px] font-mono text-[#929ba9] mt-0.5">
                            {q.symbol} · {q.market}
                            {abnormal && (
                              <span className="text-[#eab308]"> · {q.provenance.freshness_label} {q.provenance.status}</span>
                            )}
                          </span>
                        </Link>
                      </td>
                      <td className="px-3 py-3 text-right font-mono text-[#eceef1]">{q.price.toLocaleString()}</td>
                      <td className={`px-4 py-3 text-right font-mono font-semibold ${pos ? "text-[#10b981]" : "text-[#f87171]"}`}>
                        {pos ? "+" : ""}{q.change_pct.toFixed(2)}%
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {data.benchmarks.length > 6 && (
            <div className="px-4 py-2 border-t border-[#1c2027] flex justify-center">
              <button
                type="button"
                onClick={() => setShowAllBenchmarks((v) => !v)}
                className="inline-flex items-center gap-1 text-[11px] font-medium text-[#9aa1ac] hover:text-[#eceef1] transition-colors cursor-pointer"
              >
                {showAllBenchmarks ? (
                  <>Show fewer <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" /></>
                ) : (
                  <>Show all {data.benchmarks.length} markets <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" /></>
                )}
              </button>
            </div>
          )}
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

      {/* Row 2: Calm Curated Brief — News & Filings (Left) + Bellwether Shocks & Signals (Right) */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4 items-start">
        <div className="xl:col-span-7 space-y-4">
          <section className="terminal-panel overflow-hidden">
            <div className="px-4 py-3 border-b border-[#23272f] flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-[13px] font-semibold text-[#eceef1]">Latest News &amp; Filings</h2>
                <p className="text-[10.5px] text-[#929ba9]">
                  {filteredEvents.length} items · click Summary / Impact / Source on any story
                </p>
              </div>
              <div className="inline-flex rounded-md border border-[#23272f] bg-[#0e1014] p-0.5 text-[10.5px]">
                {(
                  [
                    ["ALL", "All"],
                    ["VERIFIED", "Verified"],
                    ["GEO", "Geo"],
                    ["MACRO", "Macro"],
                  ] as const
                ).map(([id, label]) => (
                  <button
                    key={id}
                    aria-pressed={newsFilter === id}
                    onClick={() => {
                      setNewsFilter(id);
                      setShowAllNews(false);
                    }}
                    className={`rounded px-2 py-0.5 transition-colors cursor-pointer ${
                      newsFilter === id ? "bg-[#23272f] text-[#eceef1] font-medium" : "text-[#929ba9] hover:text-[#eceef1]"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
            <div>
              {!filteredEvents.length && (
                <p className="p-4 text-xs text-[#9aa1ac]">
                  {data.events.length ? "No items match this filter." : "DEGRADED · No current news available"}
                </p>
              )}
              {visibleEvents.map((ev) => (
                <LayeredEventCard key={ev.event_id} event={ev} />
              ))}
            </div>
            {filteredEvents.length > 4 && (
              <div className="px-4 py-2.5 border-t border-[#1c2027] flex justify-center">
                <button
                  onClick={() => setShowAllNews((prev) => !prev)}
                  className="inline-flex items-center gap-1 text-[11.5px] font-medium text-[#9aa1ac] hover:text-[#eceef1] transition-colors cursor-pointer"
                >
                  {showAllNews ? (
                    <>Show fewer <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" /></>
                  ) : (
                    <>Show {Math.min(12, filteredEvents.length) - 4} more stories <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" /></>
                  )}
                </button>
              </div>
            )}
          </section>
        </div>

        <aside className="xl:col-span-5 space-y-4">
          {/* Compact Bellwether Shocks — charts collapsed by default for calm reading */}
          {data.shocks.length > 0 && (
            <section className="terminal-panel overflow-hidden">
              <div className="px-4 py-3 border-b border-[#23272f] flex items-center justify-between">
                <h2 className="text-[13px] font-semibold text-[#eceef1] flex items-center gap-1.5">
                  <Zap className="h-3.5 w-3.5 text-[#eab308]" aria-hidden="true" /> Big Movers
                </h2>
                <span className="text-[10.5px] font-mono text-[#929ba9]">{data.shocks.length} active</span>
              </div>
              <div className="divide-y divide-[#1a1e25]">
                {data.shocks.slice(0, 6).map((sh) => {
                  const isOpen = expandedShock === sh.shock_id;
                  const up = sh.direction === "SURGE";
                  return (
                    <div key={sh.shock_id} className="px-4 py-3 space-y-2">
                      <div className="flex items-center justify-between gap-2">
                        <Link href={`/stock/${encodeURIComponent(sh.symbol)}`} className="min-w-0 truncate font-medium text-[13px] text-[#eceef1] hover:underline">
                          {sh.company_name}{" "}
                          <span className="text-[#929ba9] font-mono font-normal text-[11px]">{sh.symbol}</span>
                        </Link>
                        <div className="flex items-center gap-2 shrink-0">
                          <span className={`font-mono text-[12px] font-semibold tabular-nums ${up ? "text-[#10b981]" : "text-[#f87171]"}`}>
                            {up ? "▲" : "▼"} {sh.change_pct >= 0 ? "+" : ""}{sh.change_pct.toFixed(2)}%
                          </span>
                          {sh.chart_url && (
                            <button
                              type="button"
                              aria-expanded={isOpen}
                              aria-label={isOpen ? `Hide ${sh.symbol} chart` : `Show ${sh.symbol} chart`}
                              onClick={() => setExpandedShock(isOpen ? null : sh.shock_id)}
                              className="inline-flex items-center gap-1 rounded-md border border-[#23272f] bg-[#0e1014] px-2 py-0.5 text-[10px] font-mono text-[#9aa1ac] hover:text-[#eceef1] hover:border-[#323844] transition-colors cursor-pointer"
                            >
                              <LineChart className="h-3 w-3" aria-hidden="true" />
                              {isOpen ? "Hide" : "Chart"}
                            </button>
                          )}
                        </div>
                      </div>

                      {isOpen && sh.chart_url && (
                        <img
                          src={`${API_BASE}${sh.chart_url}`}
                          alt={`${sh.symbol} shock chart`}
                          className="w-full max-h-[220px] object-contain rounded-md border border-[#23272f] bg-[#0a0b0d]"
                        />
                      )}

                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-[10.5px] text-[#929ba9] mr-0.5">Watch:</span>
                        {sh.domino_impacts.slice(0, 3).map((d) => (
                          <Link
                            key={d.symbol}
                            href={`/stock/${encodeURIComponent(d.symbol)}`}
                            className="rounded-md border border-[#23272f] bg-[#0e1014] px-2 py-0.5 text-[10.5px] font-mono hover:border-[#404856] transition-colors"
                          >
                            {d.symbol}{" "}
                            <span className={d.estimated_ripple_pct >= 0 ? "text-[#10b981]" : "text-[#f87171]"}>
                              {d.estimated_ripple_pct >= 0 ? "+" : ""}{d.estimated_ripple_pct.toFixed(1)}%
                            </span>
                          </Link>
                        ))}
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>
          )}
        </aside>
      </div>

      {/* Row 3: Quick Signal Readout + Projected Impact Corridor */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4 items-stretch">
        <section className="xl:col-span-7 terminal-panel p-4 flex flex-col justify-between">
          <div className="flex items-center justify-between mb-2">
            <div>
              <h2 className="text-[13px] font-semibold text-[#eceef1]">Projected Impact Range (p10 / p90)</h2>
              <p className="text-[10.5px] text-[#929ba9]">Expected downside to upside band for top verified ideas</p>
            </div>
            <Link href="/signals" className="text-[11px] text-[#9aa1ac] hover:text-[#eceef1] inline-flex items-center gap-0.5">
              All signals <ArrowUpRight className="h-3 w-3" />
            </Link>
          </div>
          {!bandData.length && <p className="text-xs text-[#eab308]">Insufficient verified data for projections.</p>}
          <HatchedBandChart data={bandData} unit="%" subtitle="Click any node to inspect upside (p90) and downside (p10) band" />
        </section>

        <section className="xl:col-span-5 terminal-panel overflow-hidden flex flex-col">
          <div className="px-4 py-3 border-b border-[#23272f] flex items-center justify-between">
            <h2 className="text-[13px] font-semibold text-[#eceef1]">Top Research Signals</h2>
            <Link href="/signals" className="text-[11px] text-[#9aa1ac] hover:text-[#eceef1] inline-flex items-center gap-0.5">
              Board <ArrowUpRight className="h-3 w-3" />
            </Link>
          </div>
          <table className="w-full text-[12px] tabular-nums flex-1">
            <thead className="text-[10px] uppercase tracking-wider text-[#929ba9] border-b border-[#1c2027]">
              <tr>
                <th className="text-left font-medium px-4 py-2">Symbol</th>
                <th className="text-left font-medium px-2 py-2">Signal</th>
                <th className="text-right font-medium px-4 py-2">Stop</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1a1e25]">
              {data.top_signals.slice(0, 5).map((s) => (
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
      </div>

      {/* Row 4: Sector Snapshot (Top 3 Leaders & Laggards by default; expand all 22 on demand) */}
      <section className="terminal-panel overflow-hidden">
        <div className="px-4 py-3 border-b border-[#23272f] flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-[13px] font-semibold text-[#eceef1]">Sector Snapshot</h2>
            <p className="text-[10.5px] text-[#929ba9]">
              {showAllSectors
                ? `Relative daily performance & cycle phase across ${visibleSectors.length} sectors`
                : "Today's top 3 leading and bottom 3 lagging sectors"}
            </p>
          </div>
          <div className="flex items-center gap-2">
            {showAllSectors && (
              <div className="inline-flex rounded-md border border-[#23272f] bg-[#0e1014] p-0.5 text-[10.5px]">
                {(
                  [
                    ["ALL", `All (${data.sectors.length})`],
                    ["IN", "India"],
                    ["US", "US"],
                  ] as const
                ).map(([id, label]) => (
                  <button
                    key={id}
                    aria-pressed={sectorMarket === id}
                    onClick={() => setSectorMarket(id)}
                    className={`rounded px-2.5 py-0.5 transition-colors cursor-pointer ${
                      sectorMarket === id ? "bg-[#23272f] text-[#eceef1] font-medium" : "text-[#929ba9] hover:text-[#eceef1]"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            )}
            <button
              type="button"
              aria-expanded={showAllSectors}
              onClick={() => setShowAllSectors((v) => !v)}
              className="inline-flex items-center gap-1 rounded-md border border-[#23272f] bg-[#0e1014] px-2.5 py-1 text-[11px] font-medium text-[#9aa1ac] hover:text-[#eceef1] transition-colors cursor-pointer"
            >
              {showAllSectors ? "Summary view" : `All ${data.sectors.length} sectors`}
              {showAllSectors ? <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" /> : <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />}
            </button>
          </div>
        </div>

        {!showAllSectors ? (
          <div className="grid grid-cols-1 md:grid-cols-2 divide-y md:divide-y-0 md:divide-x divide-[#1c2027]">
            <div className="p-4 space-y-2">
              <div className="text-[10.5px] font-mono uppercase tracking-wider text-[#6ee7b7]">Leading</div>
              <div className="flex flex-wrap gap-2">
                {sectorHighlights.leaders.map((sec) => (
                  <div key={`${sec.market}-${sec.sector_id}`} className="rounded-md border border-[#10b981]/25 bg-[#10b981]/[0.06] px-3 py-1.5 text-xs flex items-center gap-2">
                    <span className="text-[#eceef1] font-medium">{sec.sector_name}</span>
                    <span className="text-[10px] font-mono text-[#929ba9]">{sec.market}</span>
                    <span className="font-mono font-semibold text-[#10b981] tabular-nums">
                      {sec.change_pct >= 0 ? "+" : ""}{sec.change_pct.toFixed(2)}%
                    </span>
                  </div>
                ))}
              </div>
            </div>
            <div className="p-4 space-y-2">
              <div className="text-[10.5px] font-mono uppercase tracking-wider text-[#fca5a5]">Lagging</div>
              <div className="flex flex-wrap gap-2">
                {sectorHighlights.laggards.map((sec) => (
                  <div key={`${sec.market}-${sec.sector_id}`} className="rounded-md border border-[#e5484d]/25 bg-[#e5484d]/[0.06] px-3 py-1.5 text-xs flex items-center gap-2">
                    <span className="text-[#eceef1] font-medium">{sec.sector_name}</span>
                    <span className="text-[10px] font-mono text-[#929ba9]">{sec.market}</span>
                    <span className="font-mono font-semibold text-[#f87171] tabular-nums">
                      {sec.change_pct >= 0 ? "+" : ""}{sec.change_pct.toFixed(2)}%
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-px bg-[#1c2027]">
            {visibleSectors.map((sec) => {
              const pos = sec.change_pct >= 0;
              const barW = Math.min(100, Math.round((Math.abs(sec.change_pct) / maxSectorAbs) * 100));
              const phaseTone =
                sec.rotation_state === "LEADING"
                  ? "text-[#6ee7b7] bg-[#10b981]/10 border-[#10b981]/25"
                  : sec.rotation_state === "IMPROVING"
                  ? "text-[#9aa1ac] bg-[#1e222a] border-[#2a2f3a]"
                  : sec.rotation_state === "WEAKENING"
                  ? "text-[#fcd34d] bg-[#eab308]/10 border-[#eab308]/25"
                  : "text-[#fca5a5] bg-[#e5484d]/10 border-[#e5484d]/25";
              return (
                <div key={`${sec.market}-${sec.sector_id}`} className="bg-[#111317] px-3.5 py-3 flex flex-col gap-2 hover:bg-[#15181e] transition-colors">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="text-[12px] font-medium text-[#eceef1] truncate">{sec.sector_name}</div>
                      <div className="flex items-center gap-1.5 mt-1">
                        <span className="text-[9.5px] font-mono text-[#929ba9] uppercase">{sec.market}</span>
                        <span className={`rounded border px-1.5 py-px text-[9px] font-mono uppercase ${phaseTone}`}>
                          {sec.rotation_state}
                        </span>
                      </div>
                    </div>
                    <span className={`font-mono text-[12px] font-semibold tabular-nums shrink-0 ${pos ? "text-[#10b981]" : "text-[#f87171]"}`}>
                      {pos ? "+" : ""}{sec.change_pct.toFixed(2)}%
                    </span>
                  </div>
                  <div className="h-1 rounded-full bg-[#1a1e25] overflow-hidden">
                    <div
                      className={`h-full rounded-full ${pos ? "bg-[#10b981]/75" : "bg-[#e5484d]/75"}`}
                      style={{ width: `${Math.max(4, barW)}%` }}
                    />
                  </div>
                </div>
              );
            })}
            {visibleSectors.length % 4 !== 0 &&
              Array.from({ length: 4 - (visibleSectors.length % 4) }).map((_, i) => (
                <div key={`pad-${i}`} aria-hidden="true" className="hidden lg:block bg-[#111317]" />
              ))}
          </div>
        )}
      </section>
    </div>
  );
}
