"use client";

import Link from "next/link";
import { useState } from "react";
import { ArrowUpRight, ChevronDown, Search } from "lucide-react";
import type { Exposure, ImpactBand, VerifiedEvent } from "@/lib/api";
import { TrustBadge } from "./Badges";
import { safeExternalUrl } from "@/lib/safeUrl";

export type Moves = Record<string, {
  change_pct: number | null;
  status: string;
  freshness: string;
  as_of: string;
}>;

const control = "h-8 min-w-0 rounded-md border border-[#303640] bg-[#0d1014] px-2 text-xs text-[#eceef1]";
const pct = (n: number) => `${n > 0 ? "+" : ""}${n.toFixed(2)}%`;
const tone = (n: number) => n > 0 ? "text-[#53d9a9]" : n < 0 ? "text-[#ff8589]" : "text-[#cbd0da]";
const shortName = (name: string) => name.replaceAll("_", " ");
const grid = "grid grid-cols-[20px_minmax(0,1fr)_76px_70px_16px] md:grid-cols-[20px_minmax(120px,1fr)_minmax(128px,1.3fr)_74px_88px_16px] gap-x-2 items-center";

function Range({ band, limit }: { band: ImpactBand; limit: number }) {
  const x = (n: number) => 50 + 50 * n / limit;
  return (
    <div className="relative h-4" aria-hidden>
      <div className="absolute inset-y-0 left-1/2 w-px bg-[#636c79]" />
      <div className="absolute top-[5px] h-[6px] rounded-sm border-x border-[#b5becc] bg-[#414b59]"
        style={{left: x(band.p10_pct) + "%", width: (x(band.p90_pct) - x(band.p10_pct)) + "%"}} />
      <div className={`absolute top-[3px] h-[10px] w-[4px] -translate-x-1/2 rounded-[1px] bg-current ${tone(band.p50_pct)}`}
        style={{left: x(band.p50_pct) + "%"}} />
    </div>
  );
}

export function ExposureComparison({ event, moves, initialSymbol }: {event: VerifiedEvent; moves: Moves; initialSymbol: string}) {
  const [search, setSearch] = useState("");
  const [market, setMarket] = useState("");
  const [sector, setSector] = useState("");
  const [sort, setSort] = useState("default");
  const [pins, setPins] = useState<string[]>(() =>
    (event.exposures ?? event.impacts).some(row => row.symbol === initialSymbol) ? [initialSymbol] : []
  );
  const [focus, setFocus] = useState(false);
  const [open, setOpen] = useState(initialSymbol);
  const p = event.provenance;
  const simulation = p.freshness_label === "SYNTHETIC_FIXTURE";
  const pending = p.status === "CORROBORATING";
  const bands = event.impacts;
  const limit = Math.max(1, Math.ceil(Math.max(...bands.map(b => Math.max(-b.p10_pct, b.p90_pct)))));
  const rows: Exposure[] = pending ? (event.exposures ?? []) : bands;
  const forecasts = new Map(bands.map(b => [b.symbol, b]));
  const median = (row: Exposure) => forecasts.get(row.symbol)?.p50_pct ?? 0;
  const selected = rows.filter(b => pins.includes(b.symbol)).sort((a,b) => median(b) - median(a));
  const visible = rows.filter(b => focus ? pins.includes(b.symbol) : (
    (!market || b.market === market) && (!sector || b.sector === sector)
    && (b.symbol + " " + b.company_name).toLowerCase().includes(search.toLowerCase().trim())
  )).sort((a,b) => {
    if (sort === "default" && pins.includes(initialSymbol)) {
      if (a.symbol === initialSymbol) return -1;
      if (b.symbol === initialSymbol) return 1;
    }
    if (sort === "up") return median(b) - median(a);
    if (sort === "down") return median(a) - median(b);
    if (sort === "session") {
      const x = moves[a.symbol]?.change_pct, y = moves[b.symbol]?.change_pct;
      if (x == null || y == null) return Number(x == null) - Number(y == null);
      return y - x;
    }
    return Math.abs(median(b)) - Math.abs(median(a));
  });
  function toggle(symbol: string) {
    const next = pins.includes(symbol) ? pins.filter(s => s !== symbol) : [...pins, symbol];
    setPins(next);
    if (next.length < 2) setFocus(false);
  }
  const first = selected[0], last = selected[selected.length - 1];
  const comparable = selected.length === 2 && first.market === last.market && first.market !== "GLOBAL"
    && moves[first.symbol]?.change_pct != null && moves[last.symbol]?.change_pct != null
    && moves[first.symbol].freshness === moves[last.symbol].freshness
    && moves[first.symbol].as_of.slice(0,10) === moves[last.symbol].as_of.slice(0,10);
  return (
    <div className="min-w-0 text-xs text-[#aab3c0] tabular-nums">
      <div className="space-y-2 px-4 py-3">
        <div className="flex flex-wrap gap-2 items-center text-[11px]">
          {simulation ? <span className="text-[#f5ca62] font-mono">SYNTHETIC_FIXTURE · Scenario only</span> : <>
            <TrustBadge provenance={p} />
            <a className="inline-flex items-center gap-1 hover:underline" href={safeExternalUrl(p.source_url)} target="_blank" rel="noopener noreferrer">
              {p.source_name} <ArrowUpRight size={12} />
            </a>
            <time dateTime={p.published_at_utc}>{new Date(p.published_at_utc).toLocaleString()}</time>
          </>}
        </div>
        <h2 className="font-semibold text-[15px] leading-5 text-[#eceef1]">{event.summary.headline.replace(/^SIMULATED STRESS TEST: /i, "")}</h2>
        {pending && <p className="text-[#f5ca62]">Awaiting independent confirmation. Only possible connections are shown. Run a stress scenario above for modeled ranges.</p>}
        <p className="leading-5">{pending ? "Exposure paths" : "Five-day stress model"} · {rows.length} {rows.length === 1 ? "stock" : "stocks"}. {simulation ? "Session moves are observed separately." : "Session moves may predate the report and do not establish causation."}</p>
      </div>
      <div className="border-y border-[#272d36] px-3 py-2 flex flex-wrap gap-2">
        {!focus && <>
          <label className="relative flex-1 min-w-[130px]">
            <Search size={13} className="absolute left-2 top-2.5" />
            <input aria-label="Find exposed stocks" placeholder="Stock or company" className={control + " w-full pl-7"} value={search} onChange={e => setSearch(e.target.value)} />
          </label>
          <select className={control} aria-label="Exposure market" value={market} onChange={e => setMarket(e.target.value)}>
            <option value="">All markets</option><option value="IN">India</option><option value="US">US</option><option value="GLOBAL">Global</option>
          </select>
          <select className={control + " max-w-[144px]"} aria-label="Exposure sector" value={sector} onChange={e => setSector(e.target.value)}>
            <option value="">All sectors</option>
            {[...new Set(rows.map(b => b.sector))].sort().map(s => <option value={s} key={s}>{shortName(s)}</option>)}
          </select>
        </>}
        <select className={control} aria-label="Rank exposures" value={sort} onChange={e => setSort(e.target.value)}>
          <option value="default">{pending ? "Symbol" : "Largest impact"}</option>
          {!pending && <><option value="up">Upside first</option><option value="down">Downside first</option></>}<option value="session">Session gain</option>
        </select>
        {pins.length > 0 && <button onClick={() => {setFocus(false); setPins([]);}} className="ml-auto px-2 hover:underline">Clear selection</button>}
      </div>
      <div className="px-4 py-2 flex items-center flex-wrap gap-x-3 gap-y-1 text-[11px] bg-[#151920]">
        <span>{visible.length} shown · {pins.length}/4 selected</span>
        {selected.length < 2 ? <span>Select two to four stocks to compare.</span> : <>
          <span className="text-[#eceef1]">{pending ? selected.map(s => s.symbol).join(" vs ") : `${first.symbol} vs ${last.symbol} · median gap ${(median(first) - median(last)).toFixed(2)} pts`}</span>
          {comparable && <span>Session gap {(moves[first.symbol].change_pct! - moves[last.symbol].change_pct!).toFixed(2)} pts</span>}
          <button className="ml-auto rounded bg-[#e1e6ed] text-[#111317] font-medium py-1 px-2" onClick={() => setFocus(!focus)}>{focus ? "Back to list" : "Compare selected"}</button>
        </>}
      </div>
      <div className="max-h-[465px] overflow-auto">
        <div className={grid + " sticky top-0 z-10 bg-[#101318] px-3 py-2 text-[10px] text-[#aab3c0] uppercase tracking-wide"}>
          <span /><span>Stock</span>
          <div className="hidden md:flex justify-between font-mono">{pending ? "Exposure channel" : <><span>−{limit}%</span><span>0</span><span>+{limit}%</span></>}</div>
          <span className="text-right">{pending ? "Market" : "5D median"}</span><span className="text-right">Session</span>
        </div>
        {visible.map(b => {
          const move = moves[b.symbol];
          const band = !pending ? forecasts.get(b.symbol) : undefined;
          const checked = pins.includes(b.symbol);
          const expanded = focus || open === b.symbol;
          return (
            <div key={b.symbol} className={`border-t border-[#252b33] ${checked ? "bg-[#1a2028]" : "hover:bg-[#15191f]"}`}>
              <div className={grid + " px-3 py-2"}>
                <input type="checkbox" checked={checked} aria-label={`Compare ${b.symbol}`}
                  disabled={!checked && pins.length >= 4} onChange={() => toggle(b.symbol)}
                  className="w-3.5 h-3.5 cursor-pointer accent-[#cfd8e3] disabled:cursor-default" />
                <Link prefetch={false} href={`/stock/${encodeURIComponent(b.symbol)}`} className="min-w-0 hover:underline">
                  <div className="font-mono text-[#eceef1] font-medium truncate">{b.symbol}</div>
                  <div className="text-[10.5px] truncate" title={b.company_name}>{b.company_name}</div>
                </Link>
                <div className="col-span-full mt-1 md:col-span-1 md:mt-0 row-start-2 md:row-auto">
                  {band ? <>
                    <Range band={band} limit={limit} />
                    <div className="text-center font-mono text-[10px]">{pct(band.p10_pct)} to {pct(band.p90_pct)}</div>
                  </> : <p className="text-[11px]">{b.causal_path.slice(0,-1).join(" → ")}</p>}
                </div>
                <div className="text-right font-mono font-semibold">{band ? <span className={tone(band.p50_pct)}>{pct(band.p50_pct)}</span> : b.market}</div>
                <div className="text-right font-mono" title={move && new Date(move.as_of).toLocaleString()}>
                  {move?.change_pct != null ? <span className={tone(move.change_pct)}>{pct(move.change_pct)}</span> : "—"}
                  <div className={`text-[10px] ${move?.status !== "VERIFIED" ? "text-[#edc465]" : ""}`}>
                    {move?.status === "VERIFIED" ? move.freshness : move?.status ?? "No quote"}
                  </div>
                </div>
                {!focus && <button className="justify-self-center p-1" aria-expanded={expanded} aria-label={`Explain ${b.symbol}`}
                  onClick={() => setOpen(expanded ? "" : b.symbol)}>
                  <ChevronDown size={16} className={expanded ? "rotate-180" : ""} />
                </button>}
              </div>
              {expanded && <div className="px-4 pb-3 leading-5">
                <p className="text-[#e0e6ee]">{b.market} · {b.causal_path.join(" → ")}</p>
                {band && <p>{band.plain_english_reason}</p>}
                {band && band.p10_pct <= 0 && band.p90_pct >= 0 && <p className="text-[#f5ca62]">The modeled range crosses zero.</p>}
                {move?.change_pct != null && <p className="text-[11px]">Quote as of {new Date(move.as_of).toLocaleString()}</p>}
              </div>}
            </div>
          );
        })}
        {!visible.length && <div className="p-6 text-center">No mapped stocks match. <button className="underline" onClick={() => {setMarket(""); setSector(""); setSearch("");}}>Reset filters</button></div>}
      </div>
      {!pending && <p className="px-4 py-2 border-t border-[#272d36] text-[11px] leading-5">Bars show modeled p10–p90 ranges. The marker shows the median. All rows use the same scale centered on zero. No historical analogs are used.</p>}
    </div>
  );
}
