"use client";

import Link from "next/link";
import { useState } from "react";
import { useFeed } from "@/lib/useFeed";

const selectClass = "cursor-pointer rounded border border-[#333943] bg-[#111317] px-2 py-1.5 text-[#eceef1]";
const panel = "terminal-panel min-w-0 p-4 space-y-3 text-xs text-[#abb2bd] tabular-nums";
const heading = "text-[13px] text-[#eceef1] font-semibold";
const pct = (n: number) => (n > 0 ? "+" : "") + n.toFixed(2) + "%";

interface Calendar {
  sources: Record<string, string>;
  snapshot: string;
  earnings_available: boolean;
  nifty_available: boolean;
  rows: {date: string; events: string[]; collision: boolean}[];
}

function CalendarView() {
  const [days, setDays] = useState("60");
  const [only, setOnly] = useState(false);
  const {data, error} = useFeed<Calendar>("/api/catalysts?days=" + days);
  const rows = data?.rows.filter(r => !only || r.collision);
  return <>
    <div className="flex gap-4 flex-wrap items-center">
      <select className={selectClass} aria-label="Calendar range" value={days} onChange={e => setDays(e.target.value)}>
        {["30","60","180","365"].map(v => <option key={v} value={v}>Next {v} days</option>)}
      </select>
      <label className="cursor-pointer"><input type="checkbox" checked={only} onChange={e => setOnly(e.target.checked)} /> Same-day collisions only</label>
    </div>
    {!data ? <p>{error || "Loading dates…"}</p> : <>
      <div className="max-h-64 overflow-auto">
        <table className="w-full text-left whitespace-nowrap">
          <thead className="sticky top-0 bg-[#171a20]"><tr>
            <th className="p-2">Date</th><th className="p-2">Earnings · est.</th>
            {Object.entries(data.sources).map(([lane, url]) =>
              <th key={lane} className="p-2"><a className="underline underline-offset-4 cursor-pointer" href={url} target="_blank" rel="noreferrer">{lane}</a></th>)}
          </tr></thead>
          <tbody>{rows?.map(row => <tr key={row.date} className="border-b border-[#23272f] font-mono">
            <td className={row.collision ? "p-2 text-[#eab308]" : "p-2"}>{row.date}{row.collision && " · " + row.events.length + " events"}</td>
            <td className="p-2 text-[#eceef1]">{row.events.filter(s => !Object.hasOwn(data.sources,s)).join(", ") || "—"}</td>
            {Object.keys(data.sources).map(lane => <td key={lane} className="p-2 text-[#eceef1]">{row.events.includes(lane) ? lane : ""}</td>)}
          </tr>)}</tbody>
        </table>
      </div>
      {!rows?.length && <p>No scheduled matches in this window.</p>}
      <p className="text-[11px] leading-5">Schedule snapshot {data.snapshot} · Select a heading to verify dates. Partial coverage, dates may change. Earnings estimates use reported UTC dates. Collisions count events on the same date.
        {!data.earnings_available && <span className="text-[#eab308]"> Earnings dates unavailable.</span>}
        {!data.nifty_available && <span className="text-[#eab308]"> Nifty expiries unavailable.</span>}</p>
    </>}
  </>;
}

interface Replay {
  status: string;
  date?: string;
  state: Record<string, number>;
  episodes: {date: string; distance: number; returns: number[]; state: Record<string, number>}[];
  fan: {sessions: number; up_pct: number; band: number[]}[];
}

function ReplayView() {
  const [target, setTarget] = useState("SPY");
  const [date, setDate] = useState("");
  const {data, error} = useFeed<Replay>("/api/replay?target=" + encodeURIComponent(target) + (date ? "&as_of=" + date : ""));
  const extent = Math.max(1, ...data?.fan.flatMap(f => f.band.map(Math.abs)) ?? []);
  return <>
    <div className="flex flex-wrap gap-3 items-center">
      <select className={selectClass} aria-label="Replay index" value={target} onChange={e => setTarget(e.target.value)}>
        <option>SPY</option><option value="^NSEI">Nifty 50</option>
      </select>
      <label>Replay through <input type="date" className={selectClass} value={date} onChange={e => setDate(e.target.value)} /></label>
      <button className={selectClass} onClick={() => setDate("")}>Latest close</button>
    </div>
    {!data ? <p>{error || "Loading historical closes…"}</p> : !data.episodes.length ?
      <p className="text-[#eab308]">{data.status} · No complete macro comparison for this date.</p> : <>
      <p>Last shared session · {data.date} · {Object.entries(data.state).map(([k,v]) => k + " " + v).join(" · ")}</p>
      {target === "^NSEI" && <p>Nifty returns start at the next Indian close after US data became available.</p>}
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="space-y-3">
          <h3 className={heading}>Return distribution · 10th / median / 90th</h3>
          {data.fan.map(f => <div key={f.sessions}>
            <p className="flex flex-wrap justify-between gap-1 font-mono"><span>{f.sessions}d</span>
              <span className="text-[#eceef1]">{f.band.map(pct).join(" / ")}</span><span>{f.up_pct}% up</span></p>
            <div className="relative h-3 mt-1 bg-[#0a0b0d]">
              <div className="absolute left-1/2 h-full border-l border-[#9aa1ac]" />
              <div className="absolute top-0.5 h-2 bg-[#596574]" style={{left: (50+50*f.band[0]/extent)+"%",width: (50*(f.band[2]-f.band[0])/extent)+"%"}} />
              <div className="absolute h-full border-l-2 border-[#eceef1]" style={{left:(50+50*f.band[1]/extent)+"%"}} />
            </div>
          </div>)}
        </div>
        <div className="overflow-x-auto">
          <table className="w-full whitespace-nowrap text-right font-mono">
            <thead><tr>{["Episode","Distance","5d","21d","63d"].map(k => <th key={k} className="p-1">{k}</th>)}</tr></thead>
            <tbody>{data.episodes.map(e => <tr key={e.date} className="border-t border-[#23272f]">
              <td className="p-1.5">{e.date}</td><td>{e.distance}</td>
              {e.returns.map((r,i) => <td className={r >= 0 ? "p-1 text-[#10b981]" : "p-1 text-[#f87171]"} key={i}>{pct(r)}</td>)}
            </tr>)}</tbody>
          </table>
        </div>
      </div>
      <p className="text-[11px]">{data.episodes.length} non-overlapping historical windows · Yahoo daily closes · Lower distance means closer standardized macro readings. Small samples describe past outcomes only.</p>
    </>}
  </>;
}

export function ResearchCalendar() {
  const [replay, setReplay] = useState(false);
  return <section className={panel}>
    <div className="flex gap-2 flex-wrap">
      {["Catalyst calendar", "Crisis replay"].map((name,i) => <button type="button" key={name} aria-pressed={replay === !!i}
        onClick={() => setReplay(!!i)} className={"cursor-pointer px-3 py-2 rounded " + (replay === !!i ? "bg-[#23272f] text-[#eceef1]" : "")}>{name}</button>)}
    </div>
    {replay ? <ReplayView /> : <CalendarView />}
  </section>;
}

interface Pairs {
  benchmark: string;
  status: string;
  spot_status: string;
  rows: {symbol: string; ratio: number; correlation: number; spread_z: number; half_life: number | null; sessions: number; date: string}[];
}

export function HedgeFinder({symbol}: {symbol: string}) {
  const {data,error} = useFeed<Pairs>("/api/stock/" + encodeURIComponent(symbol) + "/hedges");
  return <section className={panel}>
    <h2 className={heading}>Beta-matched hedges</h2>
    {!data ? <p>{error || "Comparing daily returns…"}</p> : <>
      <p>{data.status} · Spot {data.spot_status} · Hedge notional per unit of {symbol}, opposite side · Benchmark {data.benchmark}</p>
      {!!data.rows.length && <div className="overflow-x-auto">
        <table className="text-right w-full whitespace-nowrap font-mono">
          <thead><tr>{["Peer","β ratio","Correlation","Spread z","Half-life","Sessions","As of"].map(k => <th key={k} className="p-2">{k}</th>)}</tr></thead>
          <tbody>{data.rows.map(r => <tr key={r.symbol} className="border-t border-[#23272f]">
            <td className="p-2"><Link href={"/stock/"+encodeURIComponent(r.symbol)} className="underline cursor-pointer">{r.symbol}</Link></td>
            {[r.ratio, r.correlation, r.spread_z, r.half_life == null ? "—" : r.half_life + "d", r.sessions, r.date].map((v,i) => <td key={i} className="p-2 text-[#eceef1]">{v}</td>)}
          </tr>)}</tbody>
        </table>
      </div>}
      <p>Uses at least 63 common returns. Half-life is shown only for a positive mean-reverting AR(1) fit to the log spread. Correlations can change.</p>
    </>}
  </section>;
}
