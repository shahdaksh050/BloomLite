"use client";

import { useEffect, useState } from "react";
import { Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { apiPost } from "@/lib/api";
import { useFeed } from "@/lib/useFeed";

interface Chain {
  symbol: string;
  spot_status: string;
  freshness_label: string;
  spot_price: number;
  atm_iv_pct: number;
  atm_iv_observed: boolean;
  risk_free_rate: number;
  rate_source: string;
  days_to_expiry: number;
  dividend_yield_pct: number | null;
  modeled_prices: boolean;
  skew_rank: {percentile: number | null; samples: number; tenor?: number} | null;
  strikes: {strike: number; call_price: number; put_price: number}[];
}

interface Curve {
  status: string;
  points: {tenor: number; expiry: string; days_to_expiry: number; atm_iv_pct: number;
    skew_25d_pct: number | null; risk_free_rate: number; rate_source: string}[];
}

interface Result {
  pop: number;
  debit: number;
  max_pnl: number;
  min_pnl: number;
  points: {price: number; pnl: number}[];
}

const control = "rounded border border-[#333943] cursor-pointer bg-[#111317] px-2 py-1.5 text-xs text-[#eceef1]";
const label = "text-[13px] font-semibold text-[#eceef1]";

function CurveTable({symbol, choose}: {symbol: string; choose: (n: number) => void}) {
  const {data, error} = useFeed<Curve>("/api/derivatives/" + encodeURIComponent(symbol) + "/curve");
  if (!data) return <p>{error || "Checking listed expiries…"}</p>;
  return <>
    <p>{data.status} · Distinct expiries nearest 14, 30, 60 and 90 days with observed ATM IV. Select an expiry to change the chain.</p>
    {!!data.points.length && <div className="overflow-x-auto">
      <table className="w-full whitespace-nowrap font-mono text-right">
        <thead><tr>{["Expiry", "Days", "ATM IV", "25Δ skew", "Rate", "Source"].map(item =>
          <th key={item} className="p-2">{item}</th>)}</tr></thead>
        <tbody>{data.points.map(p => <tr key={p.expiry} className="border-t border-[#23272f]">
          <td className="p-2"><button className="underline underline-offset-4 cursor-pointer text-[#eceef1]" onClick={() => choose(p.tenor)}>{p.expiry}</button></td>
          <td>{p.days_to_expiry}</td><td className="text-[#eceef1]">{p.atm_iv_pct.toFixed(2)}%</td>
          <td>{p.skew_25d_pct == null ? "—" : p.skew_25d_pct.toFixed(2) + " pts"}</td>
          <td>{(p.risk_free_rate*100).toFixed(2)}%</td><td>{p.rate_source}</td>
        </tr>)}</tbody>
      </table>
    </div>}
  </>;
}

export function OptionLab({chain, choose}: {chain: Chain; choose: (n: number) => void}) {
  const [curve, setCurve] = useState(false);
  const [strategy, setStrategy] = useState("Bull call spread");
  const [width, setWidth] = useState(1);
  const [gap, setGap] = useState(1);
  const [result, setResult] = useState<Result>();
  const [error, setError] = useState("");
  const rows = chain.strikes;
  const mid = rows.reduce((best, r, i) => Math.abs(r.strike - chain.spot_price) < Math.abs(rows[best].strike - chain.spot_price) ? i : best, 0);
  const radius = Math.min(mid, rows.length-1-mid);
  const condor = strategy === "Iron condor";
  const canModel = radius >= 2 && chain.days_to_expiry > 0;
  const g = condor ? Math.min(gap, radius - 1) : 0;
  const w = Math.min(width, radius - g);
  function leg(index: number, kind: "call" | "put", side: number) {
    const row = rows[index];
    return {kind, side, strike: row.strike, premium: kind === "call" ? row.call_price : row.put_price};
  }
  const legs = !canModel ? [] : condor
    ? [leg(mid-g-w,"put",1),leg(mid-g,"put",-1),leg(mid+g,"call",-1),leg(mid+g+w,"call",1)]
    : strategy === "Bull call spread" ? [leg(mid,"call",1),leg(mid+w,"call",-1)] : [leg(mid,"put",1),leg(mid-w,"put",-1)];
  const request = JSON.stringify({legs, spot: chain.spot_price, iv: chain.atm_iv_pct/100,
    rate: chain.risk_free_rate, dividend: (chain.dividend_yield_pct ?? 0)/100, days: chain.days_to_expiry});

  useEffect(() => {
    if (!canModel) return;
    let active = true;
    setResult(undefined);
    setError("");
    const id = window.setTimeout(() => {
      apiPost<Result>("/api/derivatives/payoff", JSON.parse(request))
        .then(r => { if (active) setResult(r); })
        .catch(() => { if (active) setError("Payoff unavailable for these inputs."); });
    }, 120);
    return () => { active = false; window.clearTimeout(id); };
  }, [request, canModel]);

  const rank = chain.skew_rank;
  return <section className="terminal-panel text-xs text-[#abb2bd] p-4 tabular-nums space-y-3">
    <div className="flex flex-wrap items-center gap-3 justify-between">
      <h2 className={label}>IV term structure</h2>
      <button className={control} aria-expanded={curve} onClick={() => setCurve(!curve)}>{curve ? "Hide expiries" : "Compare expiries"}</button>
    </div>
    <p>25Δ skew percentile · {rank?.percentile != null ? rank.percentile + "%" : "—"} · {rank ? (rank.tenor ?? "—") + "d group · " + rank.samples + " prior sessions, 20 required" : "Awaiting eligible observed skew"}</p>
    {curve && <CurveTable symbol={chain.symbol} choose={choose} />}
    <div className="border-t border-[#23272f] pt-4 flex flex-wrap items-center justify-between gap-2">
      <h2 className={label}>Expiry payoff sandbox</h2>
      <select className={control} aria-label="Option strategy" value={strategy} onChange={e => setStrategy(e.target.value)}>
        {["Bull call spread","Bear put spread","Iron condor"].map(s => <option key={s}>{s}</option>)}
      </select>
    </div>
    {!canModel ? <p>More strikes on both sides of spot are needed.</p> : <>
      <p>{chain.freshness_label} · Spot {chain.spot_status} · {chain.days_to_expiry} days · Rate {(chain.risk_free_rate*100).toFixed(2)}% ({chain.rate_source}) · Dividend yield {chain.dividend_yield_pct == null ? "0% assumed" : chain.dividend_yield_pct + "% estimate"}</p>
      <div className="grid lg:grid-cols-2 gap-4">
        <div className="space-y-3">
          {condor && <label className="block">Short strikes from ATM · {g} steps
            <input className="block w-full cursor-pointer accent-[#abb2bd]" type="range" min={1} max={radius-1} value={g} onChange={e => setGap(+e.target.value)}/>
          </label>}
          <label className="block">Wing width · {w} strike steps
            <input className="block w-full cursor-pointer accent-[#abb2bd]" type="range" min={1} max={radius-g} value={w} onChange={e => setWidth(+e.target.value)}/>
          </label>
          {legs.map(l => <div key={l.kind + l.strike} className="flex justify-between font-mono">
            <span>{l.side > 0 ? "Buy" : "Sell"} {l.strike} {l.kind}</span><span>{l.premium.toFixed(2)}</span>
          </div>)}
          {error && <p role="alert">{error}</p>}
          {result && <div className="grid grid-cols-2 gap-2">
            {[[result.debit < 0 ? "Net credit" : "Net debit", Math.abs(result.debit).toFixed(2)], ["Model POP", result.pop+"%"],
              ["Best P&L",result.max_pnl.toFixed(2)],["Worst P&L",result.min_pnl.toFixed(2)]].map(([k,v]) =>
              <div key={k}>{k} <span className="text-[#eceef1] font-mono">{v}</span></div>)}
          </div>}
        </div>
        <div className="min-w-0 h-52" aria-label="Per-unit profit at expiry by price">
          {result && <ResponsiveContainer width="100%" height="100%">
            <LineChart data={result.points} margin={{top:10,right:24,bottom:6,left:0}}>
              <XAxis type="number" dataKey="price" domain={["dataMin","dataMax"]} tick={{fill:"#abb2bd",fontSize:10}} tickFormatter={v => Number(v).toFixed(1)}/>
              <YAxis tick={{fill:"#abb2bd",fontSize:10}} width={52}/>
              <Tooltip contentStyle={{background:"#111317",borderColor:"#23272f"}} labelFormatter={v => "Expiry price " + Number(v).toFixed(2)}/>
              <ReferenceLine y={0} stroke="#646b78"/>
              <ReferenceLine x={chain.spot_price} stroke="#9aa1ac" strokeDasharray="4 4"/>
              <Line type="linear" dataKey="pnl" name="P&L" stroke="#eceef1" dot={{r:2}} isAnimationActive={false}/>
            </LineChart>
          </ResponsiveContainer>}
        </div>
      </div>
      <p className="text-[11px] leading-5">Hypothetical per unit before fees. POP estimates probability of positive P&amp;L under a risk-neutral lognormal model with flat {chain.atm_iv_observed ? "observed" : "estimated"} ATM IV. {chain.modeled_prices && "Some chain premiums are modeled."}</p>
    </>}
  </section>;
}
