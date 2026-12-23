"use client";

import { Suspense, useState } from "react";
import { useFeed } from "@/lib/useFeed";
import { useSearchParams } from "next/navigation";
import { ExposureComparison, type Moves } from "@/components/ExposureComparison";
import { Anchor, Play } from "lucide-react";
import { apiPost, type SectorPulse, type VerifiedEvent } from "@/lib/api";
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
  market_moves: Moves;
  events: VerifiedEvent[];
  sectors: SectorPulse[];
}

const SCENARIOS = [
  { key: "HORMUZ_CRISIS", label: "Hormuz Oil Shock" },
  { key: "RED_SEA_FREIGHT", label: "Red Sea Reroute" },
  { key: "TAIWAN_SEMI_SHOCK", label: "Taiwan Semi Halt" },
  { key: "FED_HAWKISH_SURPRISE", label: "Fed Hawkish Shock" },
];


const count = (e: VerifiedEvent) => e.exposures?.length ?? e.impacts.length;
const priority = (e: VerifiedEvent) => (e.chokepoints.length ? 4 : 0)
  + (e.category === "GEOPOLITICS" ? 2 : 0) + Number(e.provenance.status === "VERIFIED");

export default function GodsEyePage() {
  return <Suspense><Geopolitics /></Suspense>;
}

function Geopolitics() {
  const params = useSearchParams();
  const [selected, setSelected] = useState("");
  const [simulation, setSimulation] = useState<VerifiedEvent | null>(null);
  const [simming, setSimming] = useState("");
  const [failure, setFailure] = useState(false);
  const [query, setQuery] = useState(params.get("stock") ?? "");
  const [browse, setBrowse] = useState(false);
  const [verified, setVerified] = useState(false);
  const { data, error } = useFeed<GodsEyeData>("/api/gods-eye?comparison=true");

  async function runScenario(key: string) {
    setBrowse(false);
    setSimming(key);
    setSimulation(null);
    setFailure(false);
    try {
      const res = await apiPost<{event: VerifiedEvent}>(`/api/events/simulate-shock?scenario=${key}`);
      setSimulation(res.event);
    } catch {
      setFailure(true);
    } finally {
      setSimming("");
    }
  }

  if (error) return <p role="alert">{error}</p>;
  if (!data) return <div className="text-xs font-mono text-[#929ba9] py-16 text-center">Loading geopolitical graph...</div>;
  const activeIds = data.chokepoints.filter(c => c.active_events > 0).map(c => c.node_id);
  const mapped = data.events.filter(count).sort((a, b) => priority(b) - priority(a)
    || Date.parse(b.provenance.published_at_utc) - Date.parse(a.provenance.published_at_utc));
  const reports = mapped.filter(e => (!verified || e.provenance.status === "VERIFIED") &&
    [e.summary.headline, e.region, ...e.chokepoints, ...(e.exposures ?? e.impacts).map(row => row.symbol)]
      .join(" ").replaceAll("_", " ").toLowerCase().includes(query.trim().toLowerCase()));
  const requested = selected || (query || verified ? "" : params.get("event"));
  const current = simulation ?? (requested ? reports.find(e => e.event_id === requested) : reports[0]);
  function showReport(id = "") {
    setSimulation(null);
    setSelected(id);
    if (id) setBrowse(false);
    setFailure(false);
  }
  function reset() {
    setQuery("");
    setVerified(false);
    showReport(mapped[0]?.event_id);
  }

  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Geopolitics &amp; stock exposure</h1>
          <p className="hidden sm:block text-xs mt-1 text-[#aab3c0]">Follow a report through oil, freight, currencies and other channels to individual companies.</p>
        </div>
        <div className="flex gap-4 text-xs text-[#aab3c0]">
          <span>Middle East risk <strong className="text-[#eceef1] font-mono">{data.middle_east_risk_score.toFixed(0)}/100</strong></span>
          <span>Regime <strong className="font-mono text-[#eceef1]">{data.regime}</strong></span>
        </div>
      </header>
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-[11px] mr-1 text-[#aab3c0]">Stress scenarios · SYNTHETIC_FIXTURE</span>
        {SCENARIOS.map(sc => <button key={sc.key} onClick={() => runScenario(sc.key)} disabled={!!simming}
          className="inline-flex items-center gap-1.5 rounded-md border border-[#303741] bg-[#15191f] hover:border-[#758091] px-3 py-1.5 text-xs disabled:opacity-50">
          <Play size={12} /> {simming === sc.key ? "Running…" : sc.label}
        </button>)}
        {simulation && <button className="text-xs hover:underline px-2" onClick={reset}>Return to reports</button>}
      </div>
      {failure && <p className="text-xs text-[#f5ca62]" role="alert">The simulation failed. Try again or select a report.</p>}
      <section id="comparison" className="terminal-panel grid grid-cols-1 min-w-0 lg:grid-cols-[285px_minmax(0,1fr)] overflow-hidden">
        <div className="border-b lg:border-b-0 lg:border-r border-[#272d36] min-w-0">
          <button className="w-full flex justify-between p-3 text-xs lg:hidden" aria-expanded={browse} onClick={() => setBrowse(!browse)}>
            <span>Mapped reports · {reports.length}</span><span>{browse ? "Close list" : "Browse reports"}</span>
          </button>
          <div className={browse ? "block" : "hidden lg:block"}>
          <div className="p-3 space-y-2">
            <div className="flex items-center justify-between">
              <h2 className="font-semibold text-[13px]">Mapped reports <span className="font-mono text-[#aab3c0]">{reports.length}</span></h2>
              <label className="text-[11px] flex gap-1 items-center cursor-pointer">
                <input type="checkbox" className="accent-[#d7dfea] cursor-pointer" checked={verified} onChange={e => {setVerified(e.target.checked);showReport();}} />Verified only
              </label>
            </div>
            <input aria-label="Search mapped reports" placeholder="Headline, route or ticker" value={query}
              onChange={e => {setQuery(e.target.value);showReport();}}
              className="w-full bg-[#0c0f13] border border-[#303741] text-xs h-8 rounded-md px-2" />
          </div>
          <div className="max-h-[160px] lg:max-h-[584px] overflow-y-auto">
            {reports.map(e => (
              <button key={e.event_id} disabled={!!simming} aria-pressed={current?.event_id === e.event_id}
                onClick={() => showReport(e.event_id)}
                className="block w-full text-left border-t border-[#242830] px-3 py-3 hover:bg-[#191e25] aria-pressed:bg-[#20262f] aria-pressed:shadow-[inset_2px_0_#d3dce8]">
                <div className="flex justify-between gap-2 mb-1 font-mono text-[10px] text-[#abb5c5]">
                  <span className={e.provenance.status === "VERIFIED" ? "text-[#6ee7b7]" : "text-[#f5ca62]"}>{e.provenance.status}</span>
                  <span>{count(e)} {count(e) === 1 ? "stock" : "stocks"}</span>
                </div>
                <p className="text-xs leading-5 line-clamp-2">{e.summary.headline}</p>
                <p className="text-[11px] text-[#abb5c5] truncate mt-1">{e.provenance.source_name} · {e.region}</p>
              </button>
            ))}
          </div>
          </div>
        </div>
        {simming ? <p className="text-xs p-6" role="status">Calculating stock exposures…</p>
          : current ? <ExposureComparison key={current.event_id + current.provenance.status} event={current} moves={data.market_moves ?? {}} initialSymbol={params.get("stock") ?? ""} />
          : <div className="p-6 text-sm text-[#aab3c0] leading-6">
            <p>{requested ? "That report has expired or is unavailable for comparison."
              : verified ? "No verified reports match the current filters. Unconfirmed reports show connections only."
              : "No current reports match these filters."}</p>
            <button className="underline" onClick={reset}>Show all mapped reports</button> or run a stress scenario above.
          </div>}
      </section>

      <div className="grid lg:grid-cols-2 gap-4">
        <div className="terminal-panel p-4 min-w-0">
          {data.official_telemetry?.firms?.enabled && data.official_telemetry.firms.status !== "VERIFIED" && (
            <p className="text-xs text-[#eab308]">NASA FIRMS · {data.official_telemetry.firms.status ?? "DEGRADED"}</p>
          )}
          <Globe3D className="w-full h-[340px]" activeChokepointIds={activeIds}
            riskScore={data.middle_east_risk_score} hotspots={data.official_telemetry?.firms?.hotspots || []} defaultMode="2d" />
        </div>
        <section className="terminal-panel px-4 py-3">
          <h2 className="font-semibold text-sm">Shipping routes</h2>
          {data.chokepoints.map(cp => {
            const matches = mapped.filter(e => e.chokepoints.includes(cp.node_id));
            return <div key={cp.node_id} className="border-t border-[#242830] mt-2 py-2 space-y-1">
              <div className="flex gap-2 items-center justify-between">
                <h3 className="text-xs font-medium flex items-center gap-2"><Anchor size={13} />{cp.name}</h3>
                <span className="text-[11px] font-mono text-[#aab3c0]">{cp.active_events} verified</span>
              </div>
              <p className="text-xs text-[#aab3c0]">{cp.description}</p>
              {matches.length > 0 && <button className="text-xs underline" onClick={() => {
                setVerified(false);setQuery(cp.node_id.replaceAll("_"," "));showReport(matches[0].event_id);
                document.getElementById("comparison")?.scrollIntoView({block:"start"});
              }}>Compare stocks · {matches.length} {matches.length === 1 ? "report" : "reports"}</button>}
            </div>;
          })}
        </section>
      </div>
      <section className="terminal-panel overflow-hidden">
        <h2 className="px-4 py-3 border-b border-[#23272f] text-[13px] font-semibold">Geopolitical &amp; market reports</h2>
        {data.events.slice(0,12).map(ev => <LayeredEventCard key={ev.event_id} event={ev} onCompare={() => {
          setQuery("");setVerified(false);showReport(ev.event_id);
          document.getElementById("comparison")?.scrollIntoView({block:"start"});
        }} />)}
      </section>
    </div>
  );
}
